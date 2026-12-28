"""Persistent cross-process model catalog registry with sentinel locking & TTL negative cache."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable

from dual_ai.config import cross_process_lock, default_routing_config, get_model_registry_path
from dual_ai.types import ModelCapabilities, ProviderConfig, ProviderStatus


SCHEMA_VERSION = 1
DEFAULT_NEGATIVE_TTL_SEC = 3600
_REPLACE_RETRIES = 8


def _registry_lock_path(path: Path) -> Path:
    return path.with_suffix(".lock")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Opportunistically prune stale orphaned .tmp files (>300s old) left by killed processes
    try:
        now_ts = time.time()
        prefix = f".{path.name}."
        for cand in path.parent.iterdir():
            if cand.name.startswith(prefix) and cand.name.endswith(".tmp"):
                try:
                    if (now_ts - cand.stat().st_mtime) > 300.0:
                        cand.unlink(missing_ok=True)
                except OSError:
                    pass
    except OSError:
        pass

    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    last_exc: OSError | None = None
    for attempt in range(_REPLACE_RETRIES):
        try:
            tmp.replace(path)
            last_exc = None
            break
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.015 * (2**min(attempt, 4)))
    if last_exc is not None:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise last_exc


def _empty_registry() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_ts": 0.0,
        "next_refresh_lease_ts": 0.0,
        "providers": {},
    }


def _prune_negative_cache(neg: Any, now: float) -> dict[str, dict[str, float]]:
    if not isinstance(neg, dict):
        return {}
    cleaned: dict[str, dict[str, float]] = {}
    for cap, mapping in neg.items():
        if not isinstance(mapping, dict):
            continue
        live = {
            str(model): float(exp)
            for model, exp in mapping.items()
            if isinstance(exp, (int, float)) and float(exp) > now
        }
        if live:
            cleaned[str(cap)] = live
    return cleaned


def load_registry(path: Path | None = None) -> dict[str, Any]:
    """Fail-open load of ~/.dual-ai/models_registry.json (never blocks data plane on corruption)."""
    reg_path = path or get_model_registry_path()
    if not reg_path.is_file():
        return _empty_registry()
    last_exc: Exception | None = None
    for attempt in range(4):
        try:
            raw = json.loads(reg_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict) and int(raw.get("schema_version") or 0) == SCHEMA_VERSION:
                providers = raw.get("providers")
                if isinstance(providers, dict):
                    return {
                        "schema_version": SCHEMA_VERSION,
                        "updated_ts": float(raw.get("updated_ts") or 0.0),
                        "next_refresh_lease_ts": float(raw.get("next_refresh_lease_ts") or 0.0),
                        "providers": dict(providers),
                    }
            # Schema mismatch or non-dict: quarantine corrupt file safely
            try:
                corrupt = reg_path.with_name(f"{reg_path.name}.corrupt.{int(time.time())}")
                reg_path.replace(corrupt)
            except OSError:
                pass
            return _empty_registry()
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.01 * (attempt + 1))
        except Exception:
            try:
                corrupt = reg_path.with_name(f"{reg_path.name}.corrupt.{int(time.time())}")
                reg_path.replace(corrupt)
            except OSError:
                pass
            return _empty_registry()
    if last_exc is not None:
        return _empty_registry()
    return _empty_registry()


def merge_provider_snapshot(
    status: ProviderStatus,
    *,
    path: Path | None = None,
    clear_negative_cache: bool = False,
    lease_hours: float | None = None,
) -> dict[str, Any]:
    """Atomically merge a single provider's live catalog into registry under sentinel lock."""
    reg_path = path or get_model_registry_path()
    lock_path = _registry_lock_path(reg_path)
    now = time.time()
    with cross_process_lock(lock_path, timeout_sec=3.0):
        reg = load_registry(reg_path)
        prev = reg["providers"].get(status.provider_id)
        prev_dict = prev if isinstance(prev, dict) else {}

        # Preserve stale cached models on transient failure (stale-while-revalidate)
        has_live_models = bool(status.models)
        if has_live_models:
            cached_models = [m.to_cache_dict() for m in status.models]
            flagship = status.flagship
            fast = status.fast
            large_context = status.large_context
            discovery_source = status.discovery_source
            synced_ts = now
        else:
            cached_models = list(prev_dict.get("models") or [])
            flagship = status.flagship or prev_dict.get("flagship")
            fast = status.fast or prev_dict.get("fast")
            large_context = status.large_context or prev_dict.get("large_context")
            discovery_source = (
                f"cached({prev_dict.get('discovery_source') or 'stale'})"
                if cached_models
                else status.discovery_source
            )
            synced_ts = float(prev_dict.get("synced_ts") or 0.0)

        neg_cache = {} if clear_negative_cache else _prune_negative_cache(prev_dict.get("negative_cache"), now)
        cli_caps = dict(prev_dict.get("cli_capabilities") or {})
        if isinstance(status.metadata, dict) and isinstance(status.metadata.get("cli_capabilities"), dict):
            cli_caps.update(status.metadata["cli_capabilities"])

        reg["providers"][status.provider_id] = {
            "provider_id": status.provider_id,
            "kind": status.kind,
            "display_name": status.display_name or status.provider_id,
            "family": status.family,
            "available": bool(status.available),
            "auth_mode": status.auth_mode,
            "synced_ts": synced_ts,
            "checked_ts": now,
            "discovery_source": discovery_source,
            "flagship": flagship,
            "fast": fast,
            "large_context": large_context,
            "remaining_percent": dict(status.remaining_percent or {}),
            "balance_usd": status.balance_usd,
            "latency_ms": status.latency_ms,
            "error": status.error,
            "models": cached_models,
            "cli_capabilities": cli_caps,
            "negative_cache": neg_cache,
        }
        reg["updated_ts"] = now
        if lease_hours is not None and lease_hours > 0:
            reg["next_refresh_lease_ts"] = max(float(reg.get("next_refresh_lease_ts") or 0.0), now + lease_hours * 3600.0)
        _atomic_write_json(reg_path, reg)
        return reg


def _neg_key(model_id: str, base_url: str = "") -> str:
    clean_url = str(base_url or "").strip().rstrip("/").lower()
    return f"{clean_url}|{model_id}" if clean_url else model_id


def record_negative_capability(
    provider_id: str,
    model_id: str,
    capability: str,
    *,
    base_url: str = "",
    ttl_sec: float = DEFAULT_NEGATIVE_TTL_SEC,
    path: Path | None = None,
) -> None:
    """Record a TTL-bounded negative capability cache entry scoped by (provider_id, base_url, model_id)."""
    if not provider_id or not model_id or not capability:
        return
    reg_path = path or get_model_registry_path()
    lock_path = _registry_lock_path(reg_path)
    now = time.time()
    nkey = _neg_key(model_id, base_url)
    try:
        with cross_process_lock(lock_path, timeout_sec=1.5):
            reg = load_registry(reg_path)
            entry = reg["providers"].setdefault(
                provider_id,
                {"provider_id": provider_id, "models": [], "negative_cache": {}},
            )
            neg = _prune_negative_cache(entry.get("negative_cache"), now)
            neg.setdefault(capability, {})[nkey] = now + max(60.0, float(ttl_sec))
            entry["negative_cache"] = neg
            _atomic_write_json(reg_path, reg)
    except Exception:
        # Best-effort cache write must never interrupt data plane
        pass


def is_capability_suppressed(
    provider_id: str,
    model_id: str,
    capability: str,
    *,
    base_url: str = "",
    registry: dict[str, Any] | None = None,
    path: Path | None = None,
) -> bool:
    """Return True if (provider_id, base_url, model_id) has an active unexpired negative cache."""
    reg = registry if isinstance(registry, dict) else load_registry(path)
    entry = (reg.get("providers") or {}).get(provider_id)
    if not isinstance(entry, dict):
        return False
    neg = entry.get("negative_cache")
    if not isinstance(neg, dict):
        return False
    cap_map = neg.get(capability)
    if not isinstance(cap_map, dict):
        return False
    nkey = _neg_key(model_id, base_url)
    exp = cap_map.get(nkey) if nkey in cap_map else cap_map.get(model_id)
    return isinstance(exp, (int, float)) and float(exp) > time.time()


def get_cached_provider_models(
    provider_id: str,
    *,
    registry: dict[str, Any] | None = None,
    path: Path | None = None,
) -> list[ModelCapabilities]:
    """Deserialize cached ModelCapabilities for a provider."""
    reg = registry if isinstance(registry, dict) else load_registry(path)
    entry = (reg.get("providers") or {}).get(provider_id)
    if not isinstance(entry, dict):
        return []
    out: list[ModelCapabilities] = []
    for item in entry.get("models") or ():
        if isinstance(item, dict) and item.get("slug"):
            out.append(ModelCapabilities.from_cache_dict(item, provider_id=provider_id))
    return out


def get_cached_provider_statuses(
    cfg: dict[str, Any],
    *,
    registry: dict[str, Any] | None = None,
    path: Path | None = None,
) -> dict[str, ProviderStatus]:
    """Construct lightweight ProviderStatus map directly from disk cache without network I/O."""
    reg = registry if isinstance(registry, dict) else load_registry(path)
    reg_providers = reg.get("providers") or {}
    out: dict[str, ProviderStatus] = {}
    for p in cfg.get("providers") or ():
        pc = p if isinstance(p, ProviderConfig) else ProviderConfig.from_dict(p)
        if not pc.enabled:
            continue
        entry = reg_providers.get(pc.id)
        if not isinstance(entry, dict):
            continue
        models = get_cached_provider_models(pc.id, registry=reg)
        if not models and not pc.default_model:
            continue
        out[pc.id] = ProviderStatus(
            provider_id=pc.id,
            kind=pc.kind,
            available=bool(entry.get("available", True)),
            auth_mode=str(entry.get("auth_mode") or pc.auth_mode),
            display_name=pc.display_name or pc.id,
            remaining_percent=dict(entry.get("remaining_percent") or {}),
            balance_usd=entry.get("balance_usd"),
            discovery_source=str(entry.get("discovery_source") or "registry_cache"),
            models=models,
            flagship=entry.get("flagship") or (models[0].slug if models else pc.default_model or None),
            fast=entry.get("fast"),
            large_context=entry.get("large_context"),
            error=entry.get("error"),
            metadata={"cli_capabilities": dict(entry.get("cli_capabilities") or {}), "from_registry": True},
            enabled=pc.enabled,
            latency_ms=entry.get("latency_ms"),
            base_url=pc.base_url,
            api_key_env=pc.api_key_env,
            wire_api=pc.wire_api,
            usage_path=pc.usage_path,
            priority=pc.priority,
            allow_paid_fallback=pc.allow_paid_fallback,
            default_model=pc.default_model,
            family=pc.family,
        )
    return out


def is_registry_stale(
    cfg: dict[str, Any],
    *,
    registry: dict[str, Any] | None = None,
    path: Path | None = None,
) -> bool:
    """Return True if registry is empty, missing enabled providers, or past auto_refresh_hours."""
    reg = registry if isinstance(registry, dict) else load_registry(path)
    routing = cfg.get("routing") or default_routing_config()
    raw_hours = routing.get("auto_refresh_hours", 6)
    refresh_hours = float(6 if raw_hours is None else raw_hours)
    if refresh_hours <= 0:
        return False
    now = time.time()
    updated = float(reg.get("updated_ts") or 0.0)
    if updated <= 0:
        return True
    enabled_ids = [
        (p.id if isinstance(p, ProviderConfig) else str(p.get("id") or ""))
        for p in (cfg.get("providers") or ())
        if (p.enabled if isinstance(p, ProviderConfig) else bool(p.get("enabled", True)))
    ]
    reg_provs = reg.get("providers") or {}
    if any(pid and pid not in reg_provs for pid in enabled_ids):
        return True
    lease = float(reg.get("next_refresh_lease_ts") or 0.0)
    if lease > now and (now - updated) < refresh_hours * 3600.0:
        return False
    return (now - updated) >= refresh_hours * 3600.0


def sync_all_providers(
    cfg: dict[str, Any],
    *,
    fetcher: Callable[[ProviderConfig], ProviderStatus],
    force: bool = False,
    path: Path | None = None,
) -> dict[str, Any]:
    """Refresh all enabled providers outside lock and merge incrementally under sentinel lock."""
    reg_path = path or get_model_registry_path()
    routing = cfg.get("routing") or default_routing_config()
    refresh_hours = float(routing.get("auto_refresh_hours", 6))
    reg = load_registry(reg_path)
    now = time.time()

    if not force:
        lease = float(reg.get("next_refresh_lease_ts") or 0.0)
        if lease > now and not is_registry_stale(cfg, registry=reg):
            return build_registry_summary(cfg, registry=reg)

    # Claim short refresh lease immediately so concurrent daemons skip duplicate storm
    lock_path = _registry_lock_path(reg_path)
    try:
        with cross_process_lock(lock_path, timeout_sec=1.0):
            cur = load_registry(reg_path)
            if not force and float(cur.get("next_refresh_lease_ts") or 0.0) > now and not is_registry_stale(cfg, registry=cur):
                return build_registry_summary(cfg, registry=cur)
            cur["next_refresh_lease_ts"] = now + 90.0
            _atomic_write_json(reg_path, cur)
    except Exception:
        pass

    providers = [
        p if isinstance(p, ProviderConfig) else ProviderConfig.from_dict(p)
        for p in (cfg.get("providers") or ())
    ]
    enabled = [p for p in providers if p.enabled]
    if not enabled:
        return build_registry_summary(cfg, registry=load_registry(reg_path))

    # Network probing strictly OUTSIDE file lock
    results: list[ProviderStatus] = []
    with ThreadPoolExecutor(max_workers=min(6, len(enabled))) as pool:
        future_map = {pool.submit(fetcher, pc): pc for pc in enabled}
        for fut in as_completed(future_map):
            pc = future_map[fut]
            try:
                st = fut.result()
            except Exception as exc:
                st = ProviderStatus(
                    provider_id=pc.id,
                    kind=pc.kind,
                    available=False,
                    auth_mode=pc.auth_mode,
                    display_name=pc.display_name or pc.id,
                    family=pc.family,
                    error=str(exc),
                )
            results.append(st)

    lease_hrs = refresh_hours if refresh_hours > 0 else 6.0
    latest_reg = reg
    for st in results:
        latest_reg = merge_provider_snapshot(
            st,
            path=reg_path,
            clear_negative_cache=force,
            lease_hours=lease_hrs,
        )
    return build_registry_summary(cfg, registry=latest_reg)


def build_registry_summary(
    cfg: dict[str, Any],
    *,
    registry: dict[str, Any] | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    """Return a clean UI/CLI-ready catalog summary of discovered latest models per provider."""
    reg = registry if isinstance(registry, dict) else load_registry(path)
    routing = cfg.get("routing") or default_routing_config()
    reg_providers = reg.get("providers") or {}
    items: list[dict[str, Any]] = []
    total_models = 0
    unique_slugs: set[str] = set()

    for p in cfg.get("providers") or ():
        pc = p if isinstance(p, ProviderConfig) else ProviderConfig.from_dict(p)
        entry = reg_providers.get(pc.id) if isinstance(reg_providers.get(pc.id), dict) else {}
        models_raw = entry.get("models") if isinstance(entry.get("models"), list) else []
        if pc.enabled:
            total_models += len(models_raw)
            for m in models_raw:
                if isinstance(m, dict) and m.get("slug"):
                    unique_slugs.add(str(m["slug"]).strip().lower())
        top_models = []
        for m in models_raw[:12]:
            if not isinstance(m, dict):
                continue
            top_models.append({
                "slug": m.get("slug"),
                "display_name": m.get("display_name") or m.get("slug"),
                "family": m.get("family") or pc.family or "custom",
                "tier": m.get("tier") or "general",
                "version": m.get("version_str") or m.get("version") or "",
                "supported_efforts": list(m.get("supported_efforts") or []),
                "supports_thinking": bool(m.get("supports_thinking", True)),
            })
        is_cli_sub = pc.kind in ("antigravity_cli", "codex_cli", "claude_cli", "gemini_cli")
        items.append({
            "provider_id": pc.id,
            "display_name": pc.display_name or pc.id,
            "kind": pc.kind,
            "billing_type": "subscription" if is_cli_sub else ("local" if "ollama" in pc.kind else "api"),
            "enabled": pc.enabled,
            "available": bool(entry.get("available", False)),
            "synced_ts": float(entry.get("synced_ts") or 0.0),
            "discovery_source": str(entry.get("discovery_source") or "none"),
            "flagship": entry.get("flagship") or pc.default_model or "",
            "fast": entry.get("fast") or "",
            "large_context": entry.get("large_context") or "",
            "model_count": len(models_raw),
            "models": top_models,
            "error": entry.get("error"),
        })

    return {
        "schema_version": SCHEMA_VERSION,
        "updated_ts": float(reg.get("updated_ts") or 0.0),
        "auto_refresh_hours": int(routing.get("auto_refresh_hours", 6)),
        "total_models": total_models,
        "unique_models": len(unique_slugs),
        "providers": items,
    }


def start_background_refresh_loop(
    get_cfg_fn: Callable[[], dict[str, Any]],
    fetcher_fn: Callable[[ProviderConfig], ProviderStatus],
    *,
    stop_event: threading.Event | None = None,
    poll_interval_sec: float = 300.0,
) -> threading.Thread:
    """Start a non-blocking daemon thread for startup warmup + periodic model catalog sync."""
    evt = stop_event or threading.Event()

    def _loop() -> None:
        # Short initial delay so HTTP/MCP server binds immediately before warmup
        if evt.wait(1.5):
            return
        while not evt.is_set():
            try:
                cfg = get_cfg_fn()
                if is_registry_stale(cfg):
                    sync_all_providers(cfg, fetcher=fetcher_fn, force=False)
            except Exception:
                pass
            if evt.wait(poll_interval_sec):
                break

    t = threading.Thread(target=_loop, name="dual-ai-model-sync", daemon=True)
    t.start()
    return t
