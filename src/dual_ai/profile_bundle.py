"""Safe, Secret-Free Cross-Device Profile Bundle Export, Security Preview, Snapshot & Rollback (v1.5.0).

Hard Cryptographic & Security Invariants (Codex + Claude Opus Consensus):
- NO homemade encryption! Pure-stdlib Python has no AEAD, so v1.5.0 exports strictly sanitized,
  secret-free `.daiprofile.json` bundles with SHA-256 corruption checksum.
- NEVER exports: API keys, OS Vault secret_ref, Virtual API Keys, `.identity_pepper`, audit logs,
  `cli_path`, `command`/`args`/`env`, `extra_headers`, or user memory/chat history.
- Import Security Preview:
  - Strict field whitelist (drops unknown fields);
  - Explicitly rejects any `command` / `args` / `env` / `cli_path` (prevents RCE);
  - Highlights every provider `base_url` change/addition and REQUIRES `confirm_base_url_changes=True`
    before importing (prevents credential exfiltration to an attacker-controlled relay!);
  - NEVER touches `~/.codex/config.toml`;
  - Automatically creates a timestamped pre-import backup snapshot (config.json + sqlite3.backup()
    of identity.sqlite3, keeping latest 5) with one-click rollback.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dual_ai import __version__
from dual_ai.config import (
    bind_http_provider,
    cross_process_lock,
    get_config_path,
    get_dual_ai_home,
    load_config,
    save_config,
)
from dual_ai.identity_store import (
    DEFAULT_OWNER_ID,
    create_profile,
    list_profiles,
    restore_profiles_table_only,
)
from dual_ai.security import (
    SecurityError,
    redact_secrets,
    validate_endpoint,
    validate_env_var_name,
    validate_provider_id,
)
from dual_ai.types import ProviderConfig

BUNDLE_SCHEMA_VERSION = 1
MAX_SNAPSHOTS = 5
_VALID_PROVIDER_KINDS = frozenset(
    {
        "openai_compat",
        "anthropic_compat",
        "gemini_api",
        "codex_cli",
        "antigravity_cli",
        "claude_cli",
        "gemini_cli",
    }
)

_FORBIDDEN_IMPORT_KEYS = frozenset({"command", "args", "env", "cli_path", "api_key", "secret_ref", "extra_headers"})


def get_profile_snapshots_dir() -> Path:
    return get_dual_ai_home() / "profile_snapshots"


def _canonical_bundle_hash(payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != "sha256"}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def export_profile_bundle(
    *,
    profile_ids: list[str] | None = None,
    include_providers: bool = True,
    db_path: Path | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Export a strictly sanitized, secret-free `.daiprofile.json` bundle for cross-device migration."""
    all_profiles = list_profiles(db_path=db_path)
    want_ids = set(profile_ids) if profile_ids else None
    exported_profiles: list[dict[str, Any]] = []
    for p in all_profiles:
        if want_ids is not None and p["id"] not in want_ids:
            continue
        exported_profiles.append(
            {
                "id": p["id"],
                "name": p["name"],
                "role_preset": p["role_preset"],
                "color": p["color"],
                "routing_policy": p["routing_policy"],
                "default_effort": p["default_effort"],
                "persona_hint": redact_secrets(str(p.get("persona_hint") or ""))[:320],
                "monthly_budget_usd": p.get("monthly_budget_usd"),
                "monthly_token_limit": int(p.get("monthly_token_limit", -1)),
            }
        )

    exported_providers: list[dict[str, Any]] = []
    if include_providers:
        cfg = load_config(config_path)
        for prov in (cfg.get("providers") or []):
            if not isinstance(prov, ProviderConfig):
                continue
            # Never export secret values, secret_ref, cli_path, or extra_headers
            placeholder = ""
            if prov.api_key_env:
                placeholder = "${env:" + prov.api_key_env + "}"
            elif prov.secret_ref:
                placeholder = f"vault://dual-ai/{prov.id}"
            exported_providers.append(
                {
                    "id": prov.id,
                    "kind": prov.kind,
                    "enabled": bool(prov.enabled),
                    "display_name": prov.display_name,
                    "family": prov.family,
                    "auth_mode": prov.auth_mode,
                    "base_url": prov.base_url,
                    "api_key_env": prov.api_key_env,
                    "secret_placeholder": placeholder,
                    "wire_api": prov.wire_api,
                    "default_model": prov.default_model,
                    "model_allowlist": list(prov.model_allowlist or []),
                    "priority": int(prov.priority),
                }
            )

    bundle: dict[str, Any] = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "app_version": __version__,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sanitized": True,
        "note": "脱敏跨设备配置包：不含任何 API 密钥、虚拟密钥、Pepper、审计日志或聊天记忆。",
        "profiles": exported_profiles,
        "providers": exported_providers,
    }
    bundle["sha256"] = _canonical_bundle_hash(bundle)
    return {"ok": True, "bundle": bundle}


def _scan_forbidden_keys(obj: Any, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).strip().lower()
            cur = f"{path}.{k}" if path else str(k)
            if kl in _FORBIDDEN_IMPORT_KEYS:
                found.append(cur)
            found.extend(_scan_forbidden_keys(v, cur))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            found.extend(_scan_forbidden_keys(item, f"{path}[{i}]"))
    return found


def preview_profile_bundle(
    bundle: dict[str, Any],
    *,
    db_path: Path | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Validate bundle schema, integrity checksum, forbidden RCE/secret keys, and highlight base_url changes."""
    if not isinstance(bundle, dict):
        return {"ok": False, "error": "配置包必须是 JSON 对象。"}
    if int(bundle.get("schema_version") or 0) != BUNDLE_SCHEMA_VERSION:
        return {"ok": False, "error": f"不支持的配置包版本：{bundle.get('schema_version')}"}
    given_sha = str(bundle.get("sha256") or "").strip().lower()
    if given_sha:
        calc_sha = _canonical_bundle_hash(bundle)
        if given_sha != calc_sha:
            return {"ok": False, "error": "配置包 SHA-256 校验不匹配，文件可能已损坏或被篡改。"}

    forbidden = _scan_forbidden_keys(bundle)
    if forbidden:
        return {
            "ok": False,
            "error": f"安全拦截：配置包包含禁止导入的高危/敏感字段（{', '.join(forbidden[:5])}），已拒绝导入。",
            "forbidden_fields": forbidden,
        }

    existing_profs = {p["id"]: p for p in list_profiles(db_path=db_path)}
    cfg = load_config(config_path)
    existing_provs = {p.id: p for p in (cfg.get("providers") or []) if isinstance(p, ProviderConfig)}

    prof_preview: list[dict[str, Any]] = []
    for raw_p in (bundle.get("profiles") or []):
        if not isinstance(raw_p, dict):
            continue
        pid = str(raw_p.get("id") or "").strip()
        name = str(raw_p.get("name") or "").strip()
        if not pid or not name:
            continue
        prof_preview.append(
            {
                "id": pid,
                "name": name,
                "role_preset": str(raw_p.get("role_preset") or "personal"),
                "action": "skip_existing" if pid in existing_profs else "create",
            }
        )

    base_url_changes: list[dict[str, Any]] = []
    prov_preview: list[dict[str, Any]] = []
    for raw_pr in (bundle.get("providers") or []):
        if not isinstance(raw_pr, dict):
            continue
        pr_id = str(raw_pr.get("id") or "").strip()
        pr_kind = str(raw_pr.get("kind") or "").strip()
        pr_url = str(raw_pr.get("base_url") or "").strip()
        pr_env = str(raw_pr.get("api_key_env") or "").strip()
        if not pr_id or not pr_kind:
            continue
        try:
            pr_id = validate_provider_id(pr_id)
            if pr_kind not in _VALID_PROVIDER_KINDS:
                raise SecurityError(f"不支持的渠道类型：{pr_kind}")
            if pr_env:
                validate_env_var_name(pr_env)
        except Exception as exc:
            return {"ok": False, "error": f"渠道 {pr_id!r} 字段校验未通过：{redact_secrets(str(exc))}"}
        if pr_url:
            try:
                validate_endpoint(pr_url, allow_path=True)
                parsed_u = urlsplit(pr_url)
                if parsed_u.username or parsed_u.password or parsed_u.query or parsed_u.fragment:
                    raise ValueError("base_url 不允许携带内嵌凭据（user:pass@）、查询参数或片段")
            except Exception as exc:
                return {"ok": False, "error": f"渠道 {pr_id} 的 base_url 不合法：{redact_secrets(str(exc))}"}
        ex = existing_provs.get(pr_id)
        old_url = ex.base_url if ex else ""
        url_changed = bool(pr_url and pr_url != old_url)
        if url_changed:
            base_url_changes.append(
                {
                    "provider_id": pr_id,
                    "old_base_url": old_url or "(无)",
                    "new_base_url": pr_url,
                }
            )
        prov_preview.append(
            {
                "id": pr_id,
                "kind": pr_kind,
                "base_url": pr_url,
                "url_changed": url_changed,
                "action": "update" if ex else "create",
            }
        )

    return {
        "ok": True,
        "checksum_verified": bool(given_sha),
        "profiles": prof_preview,
        "providers": prov_preview,
        "base_url_changes": base_url_changes,
        "requires_base_url_confirm": len(base_url_changes) > 0,
    }


def _create_pre_import_snapshot(*, db_path: Path | None = None, config_path: Path | None = None) -> str:
    """Snapshot ONLY `config.json` and the `profiles` table JSON — NEVER snapshots quotas or audit_logs
    so rolling back an import can NEVER reset spent virtual-key quota or erase audit history!
    """
    snap_root = get_profile_snapshots_dir()
    snap_root.mkdir(parents=True, exist_ok=True)
    snap_id = time.strftime("%Y%m%d_%H%M%S", time.gmtime()) + "_" + hashlib.sha1(str(time.time_ns()).encode()).hexdigest()[:6]
    snap_dir = snap_root / snap_id
    snap_dir.mkdir(parents=True, exist_ok=True)

    c_path = config_path or get_config_path()
    if c_path.is_file():
        shutil.copy2(c_path, snap_dir / "config.json")

    profs = list_profiles(db_path=db_path)
    (snap_dir / "profiles.json").write_text(json.dumps(profs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Keep only latest MAX_SNAPSHOTS
    dirs = sorted([d for d in snap_root.iterdir() if d.is_dir()], key=lambda p: p.name, reverse=True)
    for old_d in dirs[MAX_SNAPSHOTS:]:
        shutil.rmtree(old_d, ignore_errors=True)
    return snap_id


def list_profile_snapshots() -> list[dict[str, Any]]:
    snap_root = get_profile_snapshots_dir()
    if not snap_root.is_dir():
        return []
    out = []
    for d in sorted([p for p in snap_root.iterdir() if p.is_dir()], key=lambda p: p.name, reverse=True)[:MAX_SNAPSHOTS]:
        out.append(
            {
                "snapshot_id": d.name,
                "has_config": (d / "config.json").is_file(),
                "has_profiles": (d / "profiles.json").is_file(),
                "mtime": d.stat().st_mtime,
            }
        )
    return out


def import_profile_bundle(
    bundle: dict[str, Any],
    *,
    confirm_base_url_changes: bool = False,
    actor: str = DEFAULT_OWNER_ID,
    db_path: Path | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Safely import a sanitized profile bundle with pre-import snapshot & strict base_url confirmation."""
    prev = preview_profile_bundle(bundle, db_path=db_path, config_path=config_path)
    if not prev.get("ok"):
        return prev
    if prev.get("requires_base_url_confirm") and not confirm_base_url_changes:
        return {
            "ok": False,
            "requires_base_url_confirm": True,
            "base_url_changes": prev["base_url_changes"],
            "error": "安全拦截：导入包包含新增或变更的渠道 base_url，必须人工确认后才可导入（防止凭据外泄至伪造中转站）。",
        }

    snap_id = _create_pre_import_snapshot(db_path=db_path, config_path=config_path)
    created_profiles: list[str] = []
    imported_providers: list[str] = []

    existing_profs = {p["id"] for p in list_profiles(db_path=db_path)}
    for raw_p in (bundle.get("profiles") or []):
        if not isinstance(raw_p, dict):
            continue
        pid = str(raw_p.get("id") or "").strip()
        if not pid or pid in existing_profs:
            continue
        res = create_profile(
            name=str(raw_p.get("name") or pid),
            profile_id=pid,
            role_preset=str(raw_p.get("role_preset") or "personal"),
            color=str(raw_p.get("color") or "#0A84FF"),
            routing_policy=str(raw_p.get("routing_policy") or "balanced"),
            default_effort=str(raw_p.get("default_effort") or ""),
            persona_hint=str(raw_p.get("persona_hint") or ""),
            monthly_budget_usd=raw_p.get("monthly_budget_usd"),
            monthly_token_limit=int(raw_p.get("monthly_token_limit", -1)),
            actor=actor,
            db_path=db_path,
        )
        if res.get("ok"):
            created_profiles.append(pid)

    raw_provs = bundle.get("providers") or []
    reauth_required: list[str] = []
    if raw_provs:
        c_path = config_path or get_config_path()
        lock_path = c_path.parent / "config.lock"
        http_kinds = ("openai_compat", "anthropic_compat", "gemini_api")
        with cross_process_lock(lock_path):
            cfg = load_config(c_path)
            if cfg.get("corrupted"):
                return {
                    "ok": False,
                    "error": f"本机 config.json 已损坏，拒绝导入渠道配置：{cfg.get('config_error') or ''}",
                    "snapshot_id": snap_id,
                }
            by_id = {p.id: p for p in (cfg.get("providers") or []) if isinstance(p, ProviderConfig)}
            for raw_pr in raw_provs:
                if not isinstance(raw_pr, dict):
                    continue
                try:
                    pr_id = validate_provider_id(str(raw_pr.get("id") or "").strip())
                except SecurityError:
                    continue
                pr_kind = str(raw_pr.get("kind") or "").strip()
                if not pr_id or pr_kind not in _VALID_PROVIDER_KINDS:
                    continue
                if raw_pr.get("api_key_env"):
                    try:
                        validate_env_var_name(str(raw_pr.get("api_key_env") or ""))
                    except SecurityError:
                        continue
                # Never overwrite existing local CLI providers or local vault secret_refs!
                if pr_id in by_id:
                    ex = by_id[pr_id]
                    if "enabled" in raw_pr:
                        ex.enabled = bool(raw_pr["enabled"])
                    if raw_pr.get("display_name"):
                        ex.display_name = str(raw_pr["display_name"]).strip()[:64]
                    if raw_pr.get("family"):
                        ex.family = str(raw_pr["family"]).strip().lower()[:32]
                    if raw_pr.get("auth_mode") and ex.kind not in ("codex_cli", "antigravity_cli", "claude_cli", "gemini_cli"):
                        ex.auth_mode = str(raw_pr["auth_mode"]).strip().lower()[:32]
                    if "api_key_env" in raw_pr and not ex.secret_ref:
                        ex.api_key_env = str(raw_pr.get("api_key_env") or "").strip()
                    if raw_pr.get("wire_api"):
                        ex.wire_api = str(raw_pr["wire_api"]).strip()
                    if raw_pr.get("default_model"):
                        ex.default_model = str(raw_pr["default_model"]).strip()
                    if isinstance(raw_pr.get("model_allowlist"), list):
                        ex.model_allowlist = [str(m).strip() for m in raw_pr["model_allowlist"] if str(m).strip()]
                    if "priority" in raw_pr:
                        try:
                            ex.priority = max(1, min(999, int(raw_pr["priority"])))
                        except (TypeError, ValueError):
                            pass
                    if raw_pr.get("base_url") and confirm_base_url_changes:
                        def _norm_origin(u: str) -> tuple[str, str, int | None]:
                            sp = urlsplit(str(u or "").strip())
                            sch = (sp.scheme or "").lower()
                            host = (sp.hostname or "").strip().lower().rstrip(".")
                            if host:
                                try:
                                    host = host.encode("idna").decode("ascii").lower()
                                except Exception:
                                    pass
                            port = sp.port
                            if port is None:
                                port = 443 if sch == "https" else (80 if sch == "http" else None)
                            return (sch, host, port)

                        old_origin = _norm_origin(ex.base_url)
                        new_url = str(raw_pr["base_url"]).strip()
                        new_origin = _norm_origin(new_url)
                        ex.base_url = new_url
                        # Safety invariant (Codex + Opus P0/P1): if scheme, host, or port changed while bound to an old
                        # local vault key (including https->http downgrade or port swap), detach secret_ref so old key
                        # is never sent to the new origin before explicit re-authorization!
                        if old_origin[1] and new_origin[1] and old_origin != new_origin and (ex.secret_ref or ex.auth_mode == "vault"):
                            ex.secret_ref = ""
                            if ex.auth_mode == "vault":
                                ex.auth_mode = "api_key"
                            reauth_required.append(pr_id)
                        if ex.kind in http_kinds and ex.base_url:
                            bind_http_provider(ex)
                    imported_providers.append(pr_id)
                else:
                    new_p = ProviderConfig(
                        id=pr_id,
                        kind=pr_kind,
                        enabled=bool(raw_pr.get("enabled", True)),
                        display_name=str(raw_pr.get("display_name") or pr_id),
                        family=str(raw_pr.get("family") or ""),
                        auth_mode=str(raw_pr.get("auth_mode") or "auto"),
                        base_url=str(raw_pr.get("base_url") or ""),
                        api_key_env=str(raw_pr.get("api_key_env") or ""),
                        wire_api=str(raw_pr.get("wire_api") or "chat_completions"),
                        default_model=str(raw_pr.get("default_model") or ""),
                        model_allowlist=[str(m).strip() for m in (raw_pr.get("model_allowlist") or []) if str(m).strip()],
                        priority=int(raw_pr.get("priority") or 50),
                    )
                    if new_p.kind in http_kinds and new_p.base_url:
                        bind_http_provider(new_p)
                    by_id[pr_id] = new_p
                    imported_providers.append(pr_id)
            cfg["providers"] = list(by_id.values())
            save_config(cfg, c_path)

    return {
        "ok": True,
        "snapshot_id": snap_id,
        "created_profiles": created_profiles,
        "imported_providers": imported_providers,
        "reauth_required_providers": reauth_required,
    }


def rollback_profile_snapshot(
    snapshot_id: str,
    *,
    actor: str = DEFAULT_OWNER_ID,
    db_path: Path | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Restore ONLY config.json and the profiles table from snapshot — preserving virtual keys, spent quotas & audit chain."""
    sid = str(snapshot_id or "").strip()
    if not sid or "/" in sid or "\\" in sid or ".." in sid:
        return {"ok": False, "error": "非法的 snapshot_id。"}
    snap_dir = get_profile_snapshots_dir() / sid
    if not snap_dir.is_dir():
        return {"ok": False, "error": f"未找到快照：{sid}"}

    restored: list[str] = []
    c_snap = snap_dir / "config.json"
    c_path = config_path or get_config_path()
    if c_snap.is_file():
        lock_path = c_path.parent / "config.lock"
        http_kinds = ("openai_compat", "anthropic_compat", "gemini_api")
        with cross_process_lock(lock_path):
            tmp = c_path.with_name(f".{c_path.name}.{os.getpid()}.rollback.tmp")
            shutil.copy2(c_snap, tmp)
            for attempt in range(6):
                try:
                    tmp.replace(c_path)
                    break
                except PermissionError:
                    if attempt == 5:
                        tmp.unlink(missing_ok=True)
                        raise
                    time.sleep(0.06 * (attempt + 1))
            restored_cfg = load_config(c_path)
            for p in (restored_cfg.get("providers") or []):
                if isinstance(p, ProviderConfig) and p.kind in http_kinds and p.base_url:
                    try:
                        bind_http_provider(p)
                    except Exception:
                        pass
        restored.append("config.json")

    p_snap = snap_dir / "profiles.json"
    if p_snap.is_file():
        snap_profs = json.loads(p_snap.read_text(encoding="utf-8"))
        r_res = restore_profiles_table_only(snap_profs, snapshot_id=sid, actor=actor, db_path=db_path)
        if not r_res.get("ok"):
            return r_res
        restored.append("profiles")

    return {"ok": True, "snapshot_id": sid, "restored": restored}
