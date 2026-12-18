"""Configuration loader, auto-detector, and interactive initializer for Dual AI Swarm.

Uses JSON (~/.dual-ai/config.json) for full Python 3.10+ standard-library compatibility.
Reads ~/.codex/config.toml read-only when present without ever mutating it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any

from dual_ai.security import compute_provider_fingerprint, validate_endpoint, write_provider_binding
from dual_ai.types import ProviderConfig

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


def detect_cli_binary(name: str) -> str | None:
    """Locate official CLI binaries across Windows/macOS/Linux."""
    found = shutil.which(name)
    if found:
        return found
    if name == "agy":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            cand = Path(local_app) / "agy" / "bin" / "agy.exe"
            if cand.is_file():
                return str(cand)
    if name == "codex":
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            pkg = Path(appdata) / "npm" / "node_modules" / "@openai" / "codex"
            matches = list(pkg.glob("node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"))
            if len(matches) == 1:
                return str(matches[0])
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
    """Load ~/.dual-ai/config.json merged with defaults and auto-detected providers."""
    path = config_path or get_config_path()
    hud = default_hud_config()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            raw = {}
        if isinstance(raw, dict):
            hud.update({k: v for k, v in (raw.get("hud") or {}).items() if k in hud})
            raw_providers = raw.get("providers")
            if isinstance(raw_providers, list) and raw_providers:
                providers = [ProviderConfig.from_dict(p) for p in raw_providers if isinstance(p, dict) and p.get("id")]
            else:
                providers = auto_detect_providers()
            return {
                "version": int(raw.get("version") or 1),
                "default_leader": str(raw.get("default_leader") or "cli"),
                "allow_paid_fallback": bool(raw.get("allow_paid_fallback", False)),
                "hud": hud,
                "providers": providers,
                "source": str(path),
            }

    return {
        "version": 1,
        "default_leader": "cli",
        "allow_paid_fallback": False,
        "hud": hud,
        "providers": auto_detect_providers(),
        "source": "auto_detected",
    }


def save_config(cfg: dict[str, Any], config_path: Path | None = None) -> Path:
    path = config_path or get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = {
        "version": int(cfg.get("version") or 1),
        "default_leader": str(cfg.get("default_leader") or "cli"),
        "allow_paid_fallback": bool(cfg.get("allow_paid_fallback", False)),
        "hud": cfg.get("hud") or default_hud_config(),
        "providers": [
            p.to_dict() if isinstance(p, ProviderConfig) else dict(p)
            for p in (cfg.get("providers") or [])
        ],
    }
    path.write_text(json.dumps(serialized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def bind_http_provider(provider: ProviderConfig) -> str:
    """Create/update the model-agnostic provider fingerprint for an HTTP relay provider."""
    validate_endpoint(provider.base_url, allow_path=True)
    settings = {
        "kind": provider.kind,
        "base_url": provider.base_url.rstrip("/"),
        "api_key_env": provider.api_key_env,
        "wire_api": provider.wire_api,
    }
    binding_file = get_bindings_dir() / f"{provider.id}.sha256"
    return write_provider_binding(binding_file, provider.id, settings)


def provider_binding_settings(provider: ProviderConfig) -> dict[str, Any]:
    return {
        "kind": provider.kind,
        "base_url": provider.base_url.rstrip("/"),
        "api_key_env": provider.api_key_env,
        "wire_api": provider.wire_api,
    }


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
        pid = provider_id or "relay-openai"
        providers = [
            ProviderConfig(
                id=pid,
                kind="openai_compat",
                display_name="OpenAI Compatible Relay",
                family="codex",
                auth_mode="api_key",
                base_url=base_url or "https://api.openai.com/v1",
                api_key_env=api_key_env or "OPENAI_API_KEY",
                wire_api=wire_api or "chat_completions",
                default_model=default_model,
                priority=10,
            )
        ]
    elif preset == "anthropic-relay":
        pid = provider_id or "relay-anthropic"
        providers = [
            ProviderConfig(
                id=pid,
                kind="anthropic_compat",
                display_name="Anthropic Compatible Relay",
                family="claude",
                auth_mode="api_key",
                base_url=base_url or "https://api.anthropic.com",
                api_key_env=api_key_env or "ANTHROPIC_API_KEY",
                wire_api="messages",
                default_model=default_model,
                priority=10,
            )
        ]
    elif preset == "ollama":
        providers = [
            ProviderConfig(
                id=provider_id or "ollama-local",
                kind="openai_compat",
                display_name="Ollama Local",
                family="custom",
                auth_mode="local_gateway",
                base_url=base_url or "http://127.0.0.1:11434/v1",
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
        "providers": providers,
    }
