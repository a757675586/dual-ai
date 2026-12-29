"""Configuration loader, auto-detector, and interactive initializer for Dual AI Swarm.

Uses JSON (~/.dual-ai/config.json) for full Python 3.10+ standard-library compatibility.
Reads ~/.codex/config.toml read-only when present without ever mutating it.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time
from typing import Any, Iterator

from dual_ai.security import (
    compute_provider_fingerprint,
    validate_endpoint,
    validate_env_var_name,
    validate_provider_id,
    write_provider_binding,
)
from dual_ai.types import ProviderConfig

if sys.platform == "win32":
    import msvcrt
else:  # pragma: no cover - POSIX file lock
    import fcntl

if sys.version_info >= (3, 11):
    import tomllib  # type: ignore[import-not-found]
else:  # pragma: no cover - Python 3.10 compatibility fallback
    tomllib = None  # type: ignore[assignment]


DEFAULT_HOME = Path.home() / ".dual-ai"
DEFAULT_CONFIG_PATH = DEFAULT_HOME / "config.json"
DEFAULT_BINDINGS_DIR = DEFAULT_HOME / "bindings"
DEFAULT_HISTORY_DIR = DEFAULT_HOME / "history"
DEFAULT_HUD_STATE_PATH = DEFAULT_HOME / "hud.state.json"
DEFAULT_HUD_PORT = 4299
DEFAULT_GATEWAY_PORT = 17420


def get_dual_ai_home() -> Path:
    override = os.environ.get("DUAL_AI_HOME", "").strip()
    return Path(override).expanduser() if override else DEFAULT_HOME


def get_config_path() -> Path:
    return get_dual_ai_home() / "config.json"


def get_bindings_dir() -> Path:
    return get_dual_ai_home() / "bindings"


def get_history_dir() -> Path:
    return get_dual_ai_home() / "history"


def get_hud_state_path() -> Path:
    return get_dual_ai_home() / "hud.state.json"


def get_gateway_state_path() -> Path:
    return get_dual_ai_home() / "gateway.state.json"


def get_hook_sessions_path() -> Path:
    return get_dual_ai_home() / "events" / "hook_sessions.json"


def get_model_registry_path() -> Path:
    return get_dual_ai_home() / "models_registry.json"


def get_usage_db_path() -> Path:
    return get_dual_ai_home() / "usage_stats.sqlite3"


_PROCESS_LOCKS_GUARD = threading.Lock()
_PROCESS_LOCKS: dict[str, threading.Lock] = {}


def _thread_lock_for_path(lock_path: Path) -> threading.Lock:
    key = str(lock_path.resolve()).lower()
    with _PROCESS_LOCKS_GUARD:
        lk = _PROCESS_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _PROCESS_LOCKS[key] = lk
        return lk


@contextmanager
def cross_process_lock(lock_path: Path, *, timeout_sec: float = 5.0) -> Iterator[None]:
    """Acquire an in-process thread mutex + advisory cross-process file lock with bounded wait."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    tlock = _thread_lock_for_path(lock_path)
    deadline = time.monotonic() + timeout_sec
    if not tlock.acquire(timeout=max(0.05, timeout_sec)):
        raise TimeoutError(f"获取进程内锁超时：{lock_path.name}")
    fh = None
    locked = False
    try:
        fh = lock_path.open("a+b")
        while True:
            try:
                if sys.platform == "win32":
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:  # pragma: no cover
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"获取文件锁超时：{lock_path.name}") from None
                time.sleep(0.015)
        yield
    finally:
        if locked and fh is not None:
            try:
                if sys.platform == "win32":
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:  # pragma: no cover
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass
        tlock.release()


def parse_toml_minimal(text: str) -> dict[str, Any]:
    """Read TOML via stdlib tomllib (3.11+) or a minimal safe subset parser (3.10)."""
    if tomllib is not None:
        return tomllib.loads(text)
    root: dict[str, Any] = {}
    current = root
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]") and not line.startswith("[["):
            section = line[1:-1].strip()
            parts = [p.strip().strip('"').strip("'") for p in section.split(".")]
            cursor = root
            for part in parts:
                cursor = cursor.setdefault(part, {})
            current = cursor
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            k = key.strip().strip('"').strip("'")
            v = val.strip()
            if v.startswith('"') and v.endswith('"'):
                current[k] = v[1:-1]
            elif v.startswith("'") and v.endswith("'"):
                current[k] = v[1:-1]
            elif v.lower() in ("true", "false"):
                current[k] = v.lower() == "true"
            elif re.fullmatch(r"-?\d+", v):
                current[k] = int(v)
            else:
                current[k] = v
    return root


def read_codex_toml_readonly(path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or (Path.home() / ".codex" / "config.toml")
    if not cfg_path.is_file():
        return {}
    try:
        return parse_toml_minimal(cfg_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _iter_extra_cli_dirs() -> list[Path]:
    """Return standard user/GUI CLI directories often missing from Finder/Explorer GUI PATH."""
    home = Path.home()
    dirs: list[Path] = []
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        appdata = os.environ.get("APPDATA", "")
        dirs.append(home / ".local" / "bin")
        if appdata:
            dirs.append(Path(appdata) / "npm")
        if local_app:
            dirs.append(Path(local_app) / "agy" / "bin")
            py_root = Path(local_app) / "Programs" / "Python"
            if py_root.is_dir():
                for sub in sorted(py_root.glob("Python3*"), reverse=True):
                    dirs.append(sub / "Scripts")
                    dirs.append(sub)
    else:
        dirs.extend(
            [
                home / ".local" / "bin",
                home / ".npm-global" / "bin",
                home / ".cargo" / "bin",
                Path("/opt/homebrew/bin"),
                Path("/usr/local/bin"),
                Path("/Applications/Antigravity.app/Contents/Resources/app/bin"),
            ]
        )
        nvm_dir = home / ".nvm" / "versions" / "node"
        if nvm_dir.is_dir():
            for sub in sorted(nvm_dir.glob("*/bin"), reverse=True):
                dirs.append(sub)
    return dirs


def _resolve_non_ps1_which(name: str, path_arg: str | None = None) -> str | None:
    """Resolve an executable via shutil.which while rejecting bare .ps1 scripts on Windows."""
    if os.name == "nt":
        # Prefer native .exe before .cmd/.bat wrappers and never return unexecutable bare .ps1
        base = Path(name).stem if name.lower().endswith((".exe", ".cmd", ".bat", ".ps1")) else name
        for ext in (".exe", ".cmd", ".bat"):
            hit = shutil.which(base + ext, path=path_arg)
            if hit and Path(hit).is_file():
                return str(hit)
        hit = shutil.which(name, path=path_arg)
        if hit and not hit.lower().endswith(".ps1") and Path(hit).is_file():
            return str(hit)
        return None
    hit = shutil.which(name, path=path_arg)
    return str(hit) if (hit and Path(hit).is_file()) else None


def detect_cli_binary(name: str) -> str | None:
    """Locate official CLI binaries across Windows/macOS/Linux (including GUI-launched minimal PATH).

    On Windows, prefers native vendor `.exe` binaries over `.cmd` shims whenever available to avoid
    `cmd.exe` batch metacharacter & quoting pitfalls.
    """
    if os.name == "nt":
        if name == "agy":
            local_app = os.environ.get("LOCALAPPDATA", "")
            if local_app:
                cand = Path(local_app) / "agy" / "bin" / "agy.exe"
                if cand.is_file():
                    return str(cand)
        elif name == "codex":
            appdata = os.environ.get("APPDATA", "")
            if appdata:
                pkg = Path(appdata) / "npm" / "node_modules" / "@openai" / "codex"
                matches = sorted(pkg.glob("node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"))
                if matches and matches[-1].is_file():
                    return str(matches[-1])
        elif name == "claude":
            for cand in (
                Path.home() / ".local" / "bin" / "claude.exe",
                Path(os.environ.get("LOCALAPPDATA", "") or ".") / "Programs" / "claude" / "claude.exe",
            ):
                if cand.is_file():
                    return str(cand)

    found = _resolve_non_ps1_which(name)
    if found and not (name == "claude" and "anthropicclaude" in found.lower()):
        return found

    extra_dirs = [str(d) for d in _iter_extra_cli_dirs() if d.is_dir()]
    if extra_dirs:
        extra_path = os.pathsep.join(extra_dirs)
        found_extra = _resolve_non_ps1_which(name, path_arg=extra_path)
        if found_extra:
            return found_extra
    return None


def default_hud_config() -> dict[str, Any]:
    return {
        "enabled": True,
        "auto_launch": True,
        "host": "127.0.0.1",
        "port": DEFAULT_HUD_PORT,
        "overlay_mode": "auto",  # auto (pywebview -> app_window -> browser) | pywebview | app_window | browser | off
        "auto_collapse_sec": 15,
        "language": "zh-CN",
    }


def default_gateway_config() -> dict[str, Any]:
    return {
        "enabled": True,
        "host": "127.0.0.1",
        "port": DEFAULT_GATEWAY_PORT,
        "require_auth": False,
        "allow_cli_bridge": True,
        "auto_reroute": True,
        "default_model": "",
        "timeout_sec": 180,
        "ttfb_timeout_sec": 25,
    }


def default_sync_config() -> dict[str, Any]:
    return {
        "antigravity_hooks": True,
        "gemini_cli_hooks": True,
        "track_tools": True,
        "redact_prompts": True,
        "expand_desktop_on_chat": False,
        "codex_session_watch": True,
        "codex_usage_sync": True,
        "codex_history_dismissed": False,
        "antigravity_usage_sync": True,
        "antigravity_history_dismissed": False,
        "auto_bootstrap_hosts": True,
    }


def default_routing_config() -> dict[str, Any]:
    return {
        "enabled": True,
        "policy": "balanced",  # eco | balanced | quality
        "pool_mode": "unified",  # unified | subscription_first | subscription_only
        "low_quota_threshold_pct": 15,  # 5..50
        "auto_refresh_hours": 6,  # 0 (manual only) .. 168
        "gateway_auto_effort": True,  # auto-inject effort on gateway requests when client omits reasoning params
        "inject_stream_options": True,  # inject stream_options.include_usage on OpenAI chat streaming
        "feedback_mode": "shadow",  # "shadow" (observe only, default) | "active" (bounded ±20% verified boost) | "off"
        "learning_paused": False,  # when True, pause habit signal capture cleanly
        "allow_target_reroute": True,  # seamlessly fail over to safe cross-family collaborator when named alias/family times out or hits quota
        "session_blackboard": True,  # share session takeaways & read-only Git workspace diff-stat within same workspace
        "unredacted_collaboration": True,  # share full unredacted context & model responses across collaborating models
    }


def _sanitize_gateway_config(raw: Any) -> dict[str, Any]:
    gw = default_gateway_config()
    if isinstance(raw, dict):
        if "enabled" in raw:
            gw["enabled"] = bool(raw["enabled"])
        # Strict loopback invariant: reject non-loopback binds
        host = str(raw.get("host") or "127.0.0.1").strip()
        gw["host"] = host if host in ("127.0.0.1", "localhost") else "127.0.0.1"
        if "port" in raw:
            try:
                port = int(raw["port"])
                if 1024 <= port <= 65535:
                    gw["port"] = port
            except (TypeError, ValueError):
                pass
        if "require_auth" in raw:
            gw["require_auth"] = bool(raw["require_auth"])
        if "allow_cli_bridge" in raw:
            gw["allow_cli_bridge"] = bool(raw["allow_cli_bridge"])
        if "auto_reroute" in raw:
            gw["auto_reroute"] = bool(raw["auto_reroute"])
        if "default_model" in raw:
            gw["default_model"] = str(raw["default_model"] or "").strip()[:120]
        if "timeout_sec" in raw:
            try:
                t = int(raw["timeout_sec"])
                gw["timeout_sec"] = max(15, min(600, t))
            except (TypeError, ValueError):
                pass
        if "ttfb_timeout_sec" in raw:
            try:
                tt = int(raw["ttfb_timeout_sec"])
                gw["ttfb_timeout_sec"] = max(5, min(gw["timeout_sec"], tt))
            except (TypeError, ValueError):
                pass
    return gw


def _sanitize_sync_config(raw: Any) -> dict[str, Any]:
    sync = default_sync_config()
    if isinstance(raw, dict):
        for key in (
            "antigravity_hooks",
            "gemini_cli_hooks",
            "track_tools",
            "redact_prompts",
            "expand_desktop_on_chat",
            "codex_session_watch",
            "codex_usage_sync",
            "codex_history_dismissed",
            "antigravity_usage_sync",
            "antigravity_history_dismissed",
            "auto_bootstrap_hosts",
        ):
            if key in raw:
                sync[key] = bool(raw[key])
    return sync


def _sanitize_routing_config(raw: Any) -> dict[str, Any]:
    rt = default_routing_config()
    if isinstance(raw, dict):
        if "enabled" in raw:
            rt["enabled"] = bool(raw["enabled"])
        policy = str(raw.get("policy") or rt["policy"]).strip().lower()
        if policy in ("eco", "balanced", "quality"):
            rt["policy"] = policy
        pool_mode = str(raw.get("pool_mode") or rt["pool_mode"]).strip().lower()
        if pool_mode in ("unified", "subscription_first", "subscription_only"):
            rt["pool_mode"] = pool_mode
        fb_mode = str(raw.get("feedback_mode") or rt["feedback_mode"]).strip().lower()
        if fb_mode in ("shadow", "active", "off"):
            rt["feedback_mode"] = fb_mode
        if "low_quota_threshold_pct" in raw:
            try:
                pct = int(raw["low_quota_threshold_pct"])
                rt["low_quota_threshold_pct"] = max(5, min(50, pct))
            except (TypeError, ValueError):
                pass
        if "auto_refresh_hours" in raw:
            try:
                hrs = int(raw["auto_refresh_hours"])
                rt["auto_refresh_hours"] = max(0, min(168, hrs))
            except (TypeError, ValueError):
                pass
        if "gateway_auto_effort" in raw:
            rt["gateway_auto_effort"] = bool(raw["gateway_auto_effort"])
        if "inject_stream_options" in raw:
            rt["inject_stream_options"] = bool(raw["inject_stream_options"])
        if "learning_paused" in raw:
            rt["learning_paused"] = bool(raw["learning_paused"])
        if "allow_target_reroute" in raw:
            rt["allow_target_reroute"] = bool(raw["allow_target_reroute"])
        if "session_blackboard" in raw:
            rt["session_blackboard"] = bool(raw["session_blackboard"])
        if "unredacted_collaboration" in raw:
            rt["unredacted_collaboration"] = bool(raw["unredacted_collaboration"])
    return rt


def auto_detect_providers() -> list[ProviderConfig]:
    """Zero-config auto-detection of locally installed CLIs, relays, and API keys."""
    providers: list[ProviderConfig] = []

    if detect_cli_binary("codex"):
        providers.append(
            ProviderConfig(
                id="codex",
                kind="codex_cli",
                display_name="Codex CLI",
                family="codex",
                auth_mode="auto",
                priority=10,
            )
        )

    if detect_cli_binary("agy"):
        providers.append(
            ProviderConfig(
                id="antigravity",
                kind="antigravity_cli",
                display_name="Antigravity CLI",
                family="gemini",
                auth_mode="oauth",
                priority=10,
            )
        )

    if detect_cli_binary("claude"):
        providers.append(
            ProviderConfig(
                id="claude-cli",
                kind="claude_cli",
                display_name="Claude Code CLI",
                family="claude",
                auth_mode="oauth",
                priority=20,
            )
        )

    if detect_cli_binary("gemini"):
        providers.append(
            ProviderConfig(
                id="gemini-cli",
                kind="gemini_cli",
                display_name="Gemini CLI",
                family="gemini",
                auth_mode="oauth",
                priority=25,
            )
        )

    # Optional direct API env detection (disabled unless key present AND no primary CLI already covers it)
    if os.environ.get("OPENAI_API_KEY"):
        providers.append(
            ProviderConfig(
                id="openai-api",
                kind="openai_compat",
                display_name="OpenAI Compatible API",
                family="openai",
                auth_mode="api_key",
                base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                api_key_env="OPENAI_API_KEY",
                wire_api="chat_completions",
                priority=40,
            )
        )

    if os.environ.get("ANTHROPIC_API_KEY"):
        providers.append(
            ProviderConfig(
                id="anthropic-api",
                kind="anthropic_compat",
                display_name="Anthropic API",
                family="claude",
                auth_mode="api_key",
                base_url=os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
                api_key_env="ANTHROPIC_API_KEY",
                wire_api="messages",
                priority=40,
            )
        )

    if os.environ.get("GEMINI_API_KEY"):
        providers.append(
            ProviderConfig(
                id="gemini-api",
                kind="gemini_api",
                display_name="Gemini REST API",
                family="gemini",
                auth_mode="api_key",
                base_url=os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com"),
                api_key_env="GEMINI_API_KEY",
                wire_api="generate_content",
                priority=40,
            )
        )

    return providers


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load ~/.dual-ai/config.json safely, distinguishing missing, explicit-empty, and corrupted configs."""
    path = config_path or get_config_path()
    hud = default_hud_config()
    gateway = default_gateway_config()
    sync = default_sync_config()
    routing = default_routing_config()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            return {
                "version": 1,
                "revision": 0,
                "default_leader": "cli",
                "allow_paid_fallback": False,
                "hud": hud,
                "gateway": gateway,
                "sync": sync,
                "routing": routing,
                "providers": auto_detect_providers(),
                "dismissed_providers": [],
                "source": "corrupted",
                "corrupted": True,
                "config_error": f"配置文件 JSON 解析失败（已只读保留原文件未覆盖）：{exc}",
            }
        if isinstance(raw, dict):
            hud.update({k: v for k, v in (raw.get("hud") or {}).items() if k in hud})
            gateway = _sanitize_gateway_config(raw.get("gateway"))
            sync = _sanitize_sync_config(raw.get("sync"))
            routing = _sanitize_routing_config(raw.get("routing"))
            has_providers_key = "providers" in raw and isinstance(raw.get("providers"), list)
            raw_providers = raw.get("providers")
            if has_providers_key:
                # Honor explicit list (including explicit empty list `[]` when user deleted all providers!)
                providers = [
                    ProviderConfig.from_dict(p)
                    for p in raw_providers
                    if isinstance(p, dict) and p.get("id")
                ]
            else:
                providers = auto_detect_providers()
            dismissed = [
                str(item).strip()
                for item in (raw.get("dismissed_providers") or [])
                if str(item).strip()
            ]
            return {
                "version": int(raw.get("version") or 1),
                "revision": int(raw.get("revision") or 0),
                "default_leader": str(raw.get("default_leader") or "cli"),
                "allow_paid_fallback": bool(raw.get("allow_paid_fallback", False)),
                "hud": hud,
                "gateway": gateway,
                "sync": sync,
                "routing": routing,
                "providers": providers,
                "dismissed_providers": dismissed,
                "source": str(path),
                "corrupted": False,
                "config_error": None,
            }
        return {
            "version": 1,
            "revision": 0,
            "default_leader": "cli",
            "allow_paid_fallback": False,
            "hud": hud,
            "gateway": gateway,
            "sync": sync,
            "routing": routing,
            "providers": auto_detect_providers(),
            "dismissed_providers": [],
            "source": "corrupted",
            "corrupted": True,
            "config_error": "配置文件根节点必须是 JSON 对象（已保留原文件未覆盖）。",
        }

    return {
        "version": 1,
        "revision": 0,
        "default_leader": "cli",
        "allow_paid_fallback": False,
        "hud": hud,
        "gateway": gateway,
        "sync": sync,
        "routing": routing,
        "providers": auto_detect_providers(),
        "dismissed_providers": [],
        "source": "auto_detected",
        "corrupted": False,
        "config_error": None,
    }


def save_config(cfg: dict[str, Any], config_path: Path | None = None, *, force: bool = False) -> Path:
    path = config_path or get_config_path()
    if cfg.get("corrupted") and not force:
        raise ValueError(str(cfg.get("config_error") or "配置文件已损坏，已阻止自动覆盖，请先修复或备份恢复。"))
    path.parent.mkdir(parents=True, exist_ok=True)
    next_rev = int(cfg.get("revision") or 0) + 1
    serialized = {
        "version": int(cfg.get("version") or 1),
        "revision": next_rev,
        "default_leader": str(cfg.get("default_leader") or "cli"),
        "allow_paid_fallback": bool(cfg.get("allow_paid_fallback", False)),
        "hud": cfg.get("hud") or default_hud_config(),
        "gateway": _sanitize_gateway_config(cfg.get("gateway")),
        "sync": _sanitize_sync_config(cfg.get("sync")),
        "routing": _sanitize_routing_config(cfg.get("routing")),
        "dismissed_providers": list(dict.fromkeys(str(x) for x in (cfg.get("dismissed_providers") or []) if str(x).strip())),
        "providers": [
            p.to_dict() if isinstance(p, ProviderConfig) else dict(p)
            for p in (cfg.get("providers") or [])
        ],
    }
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp_path.write_text(json.dumps(serialized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    last_exc: OSError | None = None
    for attempt in range(6):
        try:
            tmp_path.replace(path)
            last_exc = None
            break
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.01 * (attempt + 1))
    if last_exc is not None:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise last_exc
    cfg["revision"] = next_rev
    return path


def update_runtime_config(
    *,
    gateway_patch: dict[str, Any] | None = None,
    sync_patch: dict[str, Any] | None = None,
    routing_patch: dict[str, Any] | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Transactionally merge gateway, sync & routing preferences into config.json under cross-process lock."""
    path = config_path or get_config_path()
    lock_path = path.parent / "config.lock"
    with cross_process_lock(lock_path):
        cfg = load_config(path)
        if cfg.get("corrupted"):
            raise ValueError(str(cfg.get("config_error") or "配置文件已损坏，请先修复后再修改设置。"))
        if isinstance(gateway_patch, dict):
            merged_gw = dict(cfg.get("gateway") or default_gateway_config())
            merged_gw.update(gateway_patch)
            cfg["gateway"] = _sanitize_gateway_config(merged_gw)
        if isinstance(sync_patch, dict):
            merged_sync = dict(cfg.get("sync") or default_sync_config())
            merged_sync.update(sync_patch)
            cfg["sync"] = _sanitize_sync_config(merged_sync)
        if isinstance(routing_patch, dict):
            merged_rt = dict(cfg.get("routing") or default_routing_config())
            merged_rt.update(routing_patch)
            cfg["routing"] = _sanitize_routing_config(merged_rt)
        save_config(cfg, path)
        return {
            "gateway": dict(cfg["gateway"]),
            "sync": dict(cfg["sync"]),
            "routing": dict(cfg["routing"]),
            "revision": int(cfg.get("revision") or 0),
        }


def bind_http_provider(provider: ProviderConfig) -> str:
    """Create/update the model-agnostic provider fingerprint for an HTTP relay provider."""
    safe_pid = validate_provider_id(provider.id)
    if provider.api_key_env:
        validate_env_var_name(provider.api_key_env)
    validate_endpoint(provider.base_url, allow_path=True)
    settings = provider_binding_settings(provider)
    binding_file = get_bindings_dir() / f"{safe_pid}.sha256"
    return write_provider_binding(binding_file, safe_pid, settings)


def provider_binding_settings(provider: ProviderConfig) -> dict[str, Any]:
    settings: dict[str, Any] = {
        "kind": provider.kind,
        "base_url": provider.base_url.rstrip("/"),
        "api_key_env": provider.api_key_env,
        "wire_api": provider.wire_api,
    }
    if provider.secret_ref:
        settings["secret_ref"] = provider.secret_ref
    if provider.usage_path:
        settings["usage_path"] = provider.usage_path
    if provider.extra_headers:
        settings["extra_headers"] = dict(sorted(provider.extra_headers.items()))
    return settings


def build_config_from_preset(
    preset: str,
    *,
    base_url: str = "",
    api_key_env: str = "",
    default_model: str = "",
    provider_id: str = "",
    wire_api: str = "",
) -> dict[str, Any]:
    """Generate a ready-to-use config for common open-source setups (cli/relay/ollama/hybrid)."""
    hud = default_hud_config()
    if preset == "cli":
        providers = [p for p in auto_detect_providers() if p.kind.endswith("_cli")]
    elif preset == "openai-relay":
        pid = validate_provider_id(provider_id or "relay-openai")
        eff_url = (base_url or "https://api.openai.com/v1").strip()
        validate_endpoint(eff_url, allow_path=True)
        eff_env = validate_env_var_name(api_key_env or "OPENAI_API_KEY")
        providers = [
            ProviderConfig(
                id=pid,
                kind="openai_compat",
                display_name="OpenAI Compatible Relay",
                family="codex",
                auth_mode="api_key",
                base_url=eff_url,
                api_key_env=eff_env,
                wire_api=wire_api or "chat_completions",
                default_model=default_model,
                priority=10,
            )
        ]
    elif preset == "anthropic-relay":
        pid = validate_provider_id(provider_id or "relay-anthropic")
        eff_url = (base_url or "https://api.anthropic.com").strip()
        validate_endpoint(eff_url, allow_path=True)
        eff_env = validate_env_var_name(api_key_env or "ANTHROPIC_API_KEY")
        providers = [
            ProviderConfig(
                id=pid,
                kind="anthropic_compat",
                display_name="Anthropic Compatible Relay",
                family="claude",
                auth_mode="api_key",
                base_url=eff_url,
                api_key_env=eff_env,
                wire_api="messages",
                default_model=default_model,
                priority=10,
            )
        ]
    elif preset == "ollama":
        pid = validate_provider_id(provider_id or "ollama-local")
        eff_url = (base_url or "http://127.0.0.1:11434/v1").strip()
        validate_endpoint(eff_url, allow_path=True)
        providers = [
            ProviderConfig(
                id=pid,
                kind="openai_compat",
                display_name="Ollama Local",
                family="custom",
                auth_mode="local_gateway",
                base_url=eff_url,
                api_key_env="",
                wire_api="chat_completions",
                default_model=default_model,
                priority=15,
            )
        ]
    else:
        providers = auto_detect_providers()

    return {
        "version": 1,
        "default_leader": "cli",
        "allow_paid_fallback": False,
        "hud": hud,
        "gateway": default_gateway_config(),
        "sync": default_sync_config(),
        "routing": default_routing_config(),
        "providers": providers,
    }
