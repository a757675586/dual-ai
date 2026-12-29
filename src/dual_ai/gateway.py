"""Magpie-style loopback-only Tri-Protocol Local Proxy Gateway for Dual AI Swarm.

Exposes OpenAI (/v1), Google Gemini (/v1beta), and Anthropic (/v1/messages) endpoints
strictly on 127.0.0.1 (default port 17420), with:
- Real-time RunEventBus telemetry (lights up the Liquid Glass observatory on every call)
- Automatic 429/5xx/network failover ("改道" / reroute) across matching enabled providers
- Direct HTTP/SSE streaming pass-through for native protocol matches
- Bidirectional cross-protocol translation (OpenAI <-> Gemini <-> Anthropic)
- Optional local CLI bridge (Antigravity agy / Codex / Claude / Gemini CLI)
- Strict loopback binding, optional local auth token, zero upstream key leakage
"""
from __future__ import annotations

from dataclasses import dataclass
import gzip
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit
from urllib.request import proxy_bypass
import uuid
import zlib

from dual_ai import __version__
from dual_ai.complexity import VIRTUAL_MODEL_PROFILES, assess_complexity, is_virtual_auto_model
from dual_ai.config import (
    DEFAULT_GATEWAY_PORT,
    cross_process_lock,
    default_gateway_config,
    default_routing_config,
    default_sync_config,
    get_bindings_dir,
    get_dual_ai_home,
    get_gateway_state_path,
    load_config,
    provider_binding_settings,
    update_runtime_config,
)
from dual_ai.discovery import clamp_effort, infer_model_thinking_support, parse_model_slug
from dual_ai.events import RunEventBus, _atomic_write_text
from dual_ai.hooks import is_antigravity_hooks_installed
from dual_ai.model_registry import (
    build_registry_summary,
    get_cached_provider_models,
    is_capability_suppressed,
    load_registry,
    record_negative_capability,
    start_background_refresh_loop,
)
from dual_ai.providers import create_adapter
from dual_ai.security import (
    LOCAL_HOSTS,
    SecurityError,
    is_safe_local_host,
    is_safe_local_origin,
    mask_secret_hint,
    redact_secrets,
    validate_endpoint,
    verify_provider_binding,
)
from dual_ai.gateway_resilience import (
    CandidateCooldownBook,
    StreamSecretRedactor,
    classify_http_400_retryable,
    derive_channel_prompt_cache_key,
    detect_retryable_sse_error,
    estimate_anthropic_input_tokens,
    extract_client_cache_affinity,
    has_meaningful_sse_payload,
    is_official_openai_base_url,
    maybe_downgrade_max_completion_tokens,
)
from dual_ai.gateway_translate import (
    CapabilityRejectionError,
    CrossProtocolStreamTranslator,
    ResponseStateStore,
    ThoughtSignatureCache,
    canonical_protocol_id,
    decode_request,
    decode_response,
    encode_request,
    encode_response,
)
from dual_ai.sse_tap import BoundedSSETap, extract_usage_from_json, is_param_rejection_400
from dual_ai.types import InvokeResult, ProviderConfig, TokenUsage
from dual_ai.usage_store import record_usage
from dual_ai.vault import load_secret, save_secret, vault_supported


GATEWAY_TOKEN_VAULT_ID = "gateway-local-auth"
_RETRYABLE_STATUSES = frozenset({402, 408, 429, 500, 502, 503, 504, 529})
_GEMINI_PATH_RE = re.compile(r"^/v1beta/models/([^/:]+):(generateContent|streamGenerateContent)$")
_MAX_REQUEST_BYTES = 16 * 1024 * 1024  # 16 MiB cap for safety


class _ExclusiveLocalHTTPServer(ThreadingHTTPServer):
    """Loopback-only HTTP server with SO_EXCLUSIVEADDRUSE on Windows to prevent port hijacking."""

    allow_reuse_address = False

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


@dataclass
class GatewayCandidate:
    provider: ProviderConfig
    model: str
    node_id: str
    display_name: str
    reason: str
    score: int
    is_cli: bool
    reason_i18n: dict[str, Any] | None = None
    effort: str = ""
    tier: str = ""
    complexity_score: int | None = None
    supports_thinking: bool = True
    effort_model_map: dict[str, str] | None = None
    cli_capabilities: dict[str, Any] | None = None


def _fallback_token_path() -> Path:
    return get_dual_ai_home() / "gateway.token"


def get_gateway_auth_token() -> str:
    """Resolve optional local gateway auth token from OS vault (or 0o600 local token file)."""
    if vault_supported():
        val = load_secret(GATEWAY_TOKEN_VAULT_ID)
        if val:
            return val
    fpath = _fallback_token_path()
    if fpath.is_file():
        try:
            return fpath.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return ""


def generate_gateway_auth_token() -> dict[str, str]:
    """Generate and persist a fresh local gateway access token (never written to config.json)."""
    token = "dk-" + secrets.token_urlsafe(24)
    if vault_supported():
        save_secret(GATEWAY_TOKEN_VAULT_ID, token)
    else:
        fpath = _fallback_token_path()
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(token + "\n", encoding="utf-8")
        try:
            os.chmod(fpath, 0o600)
        except OSError:
            pass
    return {"token": token, "hint": mask_secret_hint(token)}


def get_gateway_auth_hint() -> str:
    tok = get_gateway_auth_token()
    return mask_secret_hint(tok) if tok else ""


def read_gateway_state() -> dict[str, Any] | None:
    path = get_gateway_state_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _restrict_owner_only_file(path: Path) -> None:
    """Restrict a sensitive local state/token file to the current OS user (POSIX 0600 / Windows ACL)."""
    try:
        if os.name != "nt":
            os.chmod(path, 0o600)
            return
        user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
        if not user:
            return
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass


def _write_gateway_state(state: dict[str, Any]) -> None:
    path = get_gateway_state_path()
    _atomic_write_text(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    _restrict_owner_only_file(path)
    # Orca-inspired self-healing endpoint files so long-lived shells/hooks never lose gateway port after restarts
    try:
        host = str(state.get("host") or "127.0.0.1")
        port = int(state.get("port") or DEFAULT_GATEWAY_PORT)
        base = f"http://{host}:{port}"
        home = get_dual_ai_home()
        _atomic_write_text(
            home / "endpoint.env",
            f"DUAL_AI_GATEWAY_HOST={host}\nDUAL_AI_GATEWAY_PORT={port}\nDUAL_AI_GATEWAY_URL={base}\n",
        )
        _atomic_write_text(
            home / "endpoint.cmd",
            f"@echo off\r\nset DUAL_AI_GATEWAY_HOST={host}\r\nset DUAL_AI_GATEWAY_PORT={port}\r\nset DUAL_AI_GATEWAY_URL={base}\r\n",
        )
    except Exception:
        pass


def _gateway_lock_path() -> Path:
    return get_dual_ai_home() / "gateway.lock"


def probe_gateway_health(host: str = "127.0.0.1", port: int = DEFAULT_GATEWAY_PORT, *, timeout_sec: float = 0.25) -> dict[str, Any] | None:
    if host not in ("127.0.0.1", "localhost"):
        return None
    conn = http.client.HTTPConnection(host, int(port), timeout=timeout_sec)
    try:
        conn.request("GET", "/health", headers={"Host": f"{host}:{port}"})
        resp = conn.getresponse()
        raw = resp.read(8192)
        if resp.status == 200:
            data = json.loads(raw.decode("utf-8", errors="replace"))
            if isinstance(data, dict) and data.get("service") == "dual-ai-gateway":
                return data
    except Exception:
        return None
    finally:
        conn.close()
    return None


def _resolve_provider_api_key(provider: ProviderConfig) -> str:
    mode = str(provider.auth_mode or "").lower()
    if mode in ("none", "local_gateway", "oauth"):
        return ""
    has_vault_ref = str(provider.secret_ref or "").startswith("vault:")
    if mode == "vault":
        if not has_vault_ref:
            return ""
        try:
            return load_secret(provider.id) or ""
        except Exception:
            return ""
    if provider.api_key_env:
        val = os.environ.get(provider.api_key_env, "").strip()
        if val:
            return val
    # Only fall back to OS Vault when provider.secret_ref explicitly authorizes vault:<id>
    # (prevents exfiltrating old Vault key after profile_bundle base_url change clears secret_ref!)
    if has_vault_ref:
        try:
            return load_secret(provider.id) or ""
        except Exception:
            return ""
    return ""


def _provider_has_usable_credentials(provider: ProviderConfig) -> bool:
    if provider.kind in ("codex_cli", "antigravity_cli", "claude_cli", "gemini_cli"):
        return True
    mode = str(provider.auth_mode or "").lower()
    if mode in ("none", "local_gateway"):
        return True
    if _resolve_provider_api_key(provider):
        return True
    # Allow keyless local loopback relays (Ollama / LM Studio)
    try:
        parsed = validate_endpoint(provider.base_url, allow_path=True)
        if (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1"):
            return True
    except Exception:
        pass
    return False


def _infer_family(model_name: str) -> str:
    low = str(model_name or "").strip().lower()
    if any(k in low for k in ("gemini", "neon", "carbon", "hydrogen")):
        return "gemini"
    if any(k in low for k in ("claude", "opus", "sonnet", "haiku")):
        return "claude"
    if any(k in low for k in ("gpt", "codex", "o1", "o3", "o4")):
        return "codex"
    return "custom"


def _node_id_for_candidate(provider: ProviderConfig, model: str) -> str:
    low = model.lower()
    if "neon" in low:
        return "gemini-neon"
    if "carbon" in low:
        return "gemini-carbon"
    if "hydrogen" in low:
        return "gemini-hydrogen"
    if "gemini" in low or provider.family == "gemini":
        return f"gemini-{provider.id}"
    if "opus" in low:
        return "claude-opus"
    if "sonnet" in low:
        return "claude-sonnet"
    if provider.kind == "codex_cli" or provider.family in ("codex", "openai"):
        return f"codex-{provider.id}" if provider.id != "codex" else "codex"
    return f"gw-{provider.id}"


def _is_paid_gateway_provider(provider: ProviderConfig, reg_entry: dict[str, Any] | None = None) -> bool:
    if provider.auth_mode in ("oauth", "local_gateway", "none"):
        return False
    if provider.kind in ("antigravity_cli", "claude_cli", "gemini_cli") and not provider.api_key_env and not provider.secret_ref:
        return False
    if provider.kind == "codex_cli" and not provider.api_key_env and not provider.secret_ref:
        reg_auth = str((reg_entry or {}).get("auth_mode") or "").strip().lower()
        if reg_auth == "custom_gateway":
            return True
        if reg_auth in ("oauth", "local_gateway"):
            return False
        if not (Path.home() / ".codex" / "dual-ai" / "sub2api.sha256").is_file():
            return False
    return True


def _registry_remaining_pct(reg_entry: dict[str, Any] | None, family: str) -> float:
    if not isinstance(reg_entry, dict):
        return 100.0
    rem_map = reg_entry.get("remaining_percent")
    if isinstance(rem_map, dict) and rem_map:
        scoped = [float(v) for k, v in rem_map.items() if k.startswith(f"{family}.") or "." not in k]
        if scoped:
            return min(scoped)
    bal = reg_entry.get("balance_usd")
    if isinstance(bal, (int, float)):
        return 100.0 if float(bal) > 0 else 0.0
    return 100.0


def _resolve_provider_model_from_registry(
    provider: ProviderConfig,
    *,
    requested_model: str,
    protocol: str,
    tier: str,
    desired_effort: str,
    registry: dict[str, Any] | None,
) -> tuple[str, bool, dict[str, str] | None]:
    """Resolve concrete model slug, supports_thinking, and optional effort_model_map using models_registry.json."""
    req = str(requested_model or "").strip()
    low = req.lower()
    is_auto_req = (not req) or is_virtual_auto_model(req)
    reg_entry = ((registry or {}).get("providers") or {}).get(provider.id)
    cached_caps = get_cached_provider_models(provider.id, registry=registry) if isinstance(reg_entry, dict) else []

    if provider.model_allowlist and cached_caps:
        allowed = set(provider.model_allowlist)
        cached_caps = [c for c in cached_caps if c.slug in allowed]

    # Explicit concrete model name requested
    if not is_auto_req:
        # Check alias match in cached caps (e.g. "neon", "carbon", "opus", "sonnet", "hydrogen")
        for cap in cached_caps:
            if cap.slug.lower() == low or cap.alias.lower() == low or low in {v.lower() for v in cap.effort_model_map.values()}:
                if cap.effort_model_map and cap.slug.lower() != low and low not in {v.lower() for v in cap.effort_model_map.values()}:
                    eff, _ = clamp_effort(desired_effort or cap.default_effort, list(cap.effort_model_map.keys()))
                    return cap.effort_model_map.get(eff, cap.slug), cap.supports_thinking, dict(cap.effort_model_map)
                return (
                    cap.slug if cap.alias.lower() == low else req,
                    cap.supports_thinking,
                    dict(cap.effort_model_map) if cap.effort_model_map else None,
                )
        if provider.kind in ("codex_cli", "antigravity_cli", "claude_cli", "gemini_cli"):
            mdl = _cli_default_model(provider, req, protocol, registry=registry, tier=tier, desired_effort=desired_effort)
            return mdl, infer_model_thinking_support(mdl), None
        return req, infer_model_thinking_support(req), None

    # Virtual auto* or empty model -> pick latest tier model from persisted registry first!
    if cached_caps:
        preferred_slug = ""
        if isinstance(reg_entry, dict):
            if tier == "large_context" and reg_entry.get("large_context"):
                preferred_slug = str(reg_entry["large_context"])
            elif tier == "fast" and reg_entry.get("fast"):
                preferred_slug = str(reg_entry["fast"])
            elif reg_entry.get("flagship"):
                preferred_slug = str(reg_entry["flagship"])
        chosen_cap = next((c for c in cached_caps if c.slug == preferred_slug), None)
        if chosen_cap is None:
            if tier == "fast":
                chosen_cap = next((c for c in cached_caps if c.tier == "fast"), cached_caps[0])
            elif tier == "large_context":
                chosen_cap = next((c for c in cached_caps if c.tier == "large_context"), cached_caps[0])
            else:
                chosen_cap = next((c for c in cached_caps if c.tier == "flagship"), cached_caps[0])
        if chosen_cap.effort_model_map:
            eff, _ = clamp_effort(desired_effort or chosen_cap.default_effort, list(chosen_cap.effort_model_map.keys()))
            return chosen_cap.effort_model_map.get(eff, chosen_cap.slug), chosen_cap.supports_thinking, dict(chosen_cap.effort_model_map)
        return chosen_cap.slug, chosen_cap.supports_thinking, None

    # Registry empty fallback: use provider.default_model or clean CLI fallback
    if provider.kind in ("codex_cli", "antigravity_cli", "claude_cli", "gemini_cli"):
        mdl = _cli_default_model(provider, req, protocol, registry=registry, tier=tier, desired_effort=desired_effort)
        return mdl, infer_model_thinking_support(mdl), None
    fallback = provider.default_model or ("claude-sonnet-4-5" if provider.kind == "anthropic_compat" else ("gemini-2.5-pro" if provider.kind == "gemini_api" else "gpt-4o"))
    return fallback, infer_model_thinking_support(fallback), None


def _cli_default_model(
    provider: ProviderConfig,
    requested_model: str,
    protocol: str,
    *,
    registry: dict[str, Any] | None = None,
    tier: str = "flagship",
    desired_effort: str = "medium",
) -> str:
    req = str(requested_model or "").strip()
    low = req.lower()
    is_auto_req = (not req) or is_virtual_auto_model(req)
    reg_entry = ((registry or {}).get("providers") or {}).get(provider.id)
    if is_auto_req and isinstance(reg_entry, dict):
        pick = (
            reg_entry.get("fast")
            if tier == "fast" and reg_entry.get("fast")
            else (
                reg_entry.get("large_context")
                if tier == "large_context" and reg_entry.get("large_context")
                else reg_entry.get("flagship")
            )
        )
        if pick:
            return str(pick)

    if provider.kind == "antigravity_cli":
        if low in ("neon", "gemini-4-neon", "gemini-4-neon-high", "gemini-auto") or is_auto_req:
            return provider.default_model or ("claude-sonnet-5-5-high" if protocol == "anthropic" else "gemini-4-neon-high")
        if low in ("carbon", "gemini-4-carbon", "gemini-4-carbon-high"):
            return "gemini-4-carbon-high"
        if low in ("hydrogen", "gemini-4-hydrogen", "gemini-4-hydrogen-medium"):
            return "gemini-4-hydrogen-medium"
        if low in ("opus", "claude-opus"):
            return "claude-opus-5-5-high"
        if low in ("sonnet", "claude-sonnet"):
            return "claude-sonnet-5-5-high"
        if "gemini" in low or "claude" in low:
            return req
        return provider.default_model or ("claude-sonnet-5-5-high" if protocol == "anthropic" else "gemini-4-neon-high")
    if provider.kind == "codex_cli":
        return req if not is_auto_req else (provider.default_model or "codex-default")
    if provider.kind == "gemini_cli":
        return req if not is_auto_req else (provider.default_model or "gemini-2.5-pro")
    if provider.kind == "claude_cli":
        return req if not is_auto_req else (provider.default_model or "sonnet")
    return req or provider.default_model


def _split_acl_model_ref(raw: str, provider_ids: set[str] | None = None) -> tuple[str, str]:
    """Return (provider_scope, bare_model) in lowercase.

    Strips leading ``models/``. If ``raw`` starts with ``<head>/<tail>`` where ``head`` is a known
    provider ID (or looks like an explicit provider prefix), preserve ``head`` as provider scope so
    provider-scoped allowlists like ``openai/gpt-4o`` never widen to ``openrouter/gpt-4o``.
    """
    s = str(raw or "").strip().lower()
    if s.startswith("models/"):
        s = s.split("/", 1)[1].strip()
    if "/" in s:
        head, tail = s.split("/", 1)
        head = head.strip()
        tail = tail.strip()
        if head and tail and (not provider_ids or head in provider_ids):
            return head, tail
    return "", s


def _normalize_model_id_for_acl(raw: str, provider_ids: set[str] | None = None) -> str:
    _, bare = _split_acl_model_ref(raw, provider_ids)
    return bare


def _is_model_allowed_by_acl(
    allowed_models: list[str],
    candidate_model: str,
    provider_ids: set[str] | None = None,
    *,
    candidate_provider_id: str = "",
) -> bool:
    if not allowed_models:
        return True
    cand_raw = str(candidate_model or "").strip().lower()
    cand_prov, cand_bare = _split_acl_model_ref(candidate_model, provider_ids)
    eff_cand_prov = str(candidate_provider_id or "").strip().lower() or cand_prov
    if not cand_bare:
        return False
    for allow in allowed_models:
        a_raw = str(allow or "").strip().lower()
        if not a_raw:
            continue
        if a_raw == cand_raw:
            return True
        a_prov, a_bare = _split_acl_model_ref(allow, provider_ids)
        if not a_bare:
            continue
        if a_prov:
            # Provider-scoped allow entry: NEVER widen to a different provider!
            if eff_cand_prov:
                if eff_cand_prov == a_prov and cand_bare == a_bare:
                    return True
            else:
                # Pre-ranking bare request (e.g. "gpt-4o") may proceed only if model matches;
                # post-ranking check passes candidate_provider_id to enforce exact provider scope.
                if cand_bare == a_bare:
                    return True
        else:
            # Unscoped bare model allow entry: match normalized bare model name
            if cand_bare == a_bare:
                return True
    return False


def rank_gateway_candidates(
    *,
    protocol: str,
    requested_model: str,
    cfg: dict[str, Any],
    body: dict[str, Any] | None = None,
    registry: dict[str, Any] | None = None,
    profile_id: str | None = None,
) -> list[GatewayCandidate]:
    """Select and rank enabled providers with live registry catalog, adaptive complexity & pool guard."""
    gw_cfg = cfg.get("gateway") or default_gateway_config()
    rt_cfg = cfg.get("routing") or default_routing_config()
    rt_enabled = bool(rt_cfg.get("enabled", True))
    policy = str(rt_cfg.get("policy") or "balanced").strip().lower()
    profile_default_effort = ""
    if profile_id:
        try:
            from dual_ai.identity_store import get_profile_by_id

            prof = get_profile_by_id(profile_id)
            p_pol = str((prof or {}).get("routing_policy") or "").strip().lower()
            if p_pol in ("eco", "balanced", "quality"):
                policy = p_pol
            p_eff = str((prof or {}).get("default_effort") or "").strip().lower()
            if p_eff in ("low", "medium", "high", "xhigh"):
                profile_default_effort = p_eff
        except Exception:
            pass
    pool_mode = str(rt_cfg.get("pool_mode") or "unified").strip().lower()
    low_quota_pct = float(rt_cfg.get("low_quota_threshold_pct", 15))
    allow_paid_global = bool(cfg.get("allow_paid_fallback", False))
    allow_cli = bool(gw_cfg.get("allow_cli_bridge", True))
    providers: list[ProviderConfig] = [p for p in (cfg.get("providers") or []) if isinstance(p, ProviderConfig) and p.enabled]
    reg = registry if isinstance(registry, dict) else load_registry()

    raw_model = str(requested_model or gw_cfg.get("default_model") or "").strip()
    explicit_pid = ""
    effective_model = raw_model
    if "/" in raw_model:
        head, tail = raw_model.split("/", 1)
        if any(p.id == head for p in providers):
            explicit_pid = head
            effective_model = tail.strip()

    is_auto_req = (not effective_model) or is_virtual_auto_model(effective_model)
    assessment = (
        assess_complexity(
            raw_payload=body if isinstance(body, dict) else None,
            brief=raw_model if body is None else "",
            protocol=protocol,
            policy=policy,
            virtual_model=effective_model if is_virtual_auto_model(effective_model) else None,
        )
        if rt_enabled
        else assess_complexity(brief="", protocol=protocol, policy="balanced")
    )

    if profile_default_effort and not is_virtual_auto_model(effective_model):
        assessment.effort = profile_default_effort

    req_family = "custom" if is_auto_req else _infer_family(effective_model)
    if req_family == "custom" and not is_auto_req:
        if protocol == "gemini":
            req_family = "gemini"
        elif protocol == "anthropic":
            req_family = "claude"

    native_kind = {
        "openai": "openai_compat",
        "gemini": "gemini_api",
        "anthropic": "anthropic_compat",
    }.get(protocol, "openai_compat")

    _effort_down = {"max": "xhigh", "xhigh": "high", "high": "medium", "medium": "low", "low": "low"}
    ranked: list[tuple[int, int, int, str, GatewayCandidate]] = []

    for p in providers:
        if explicit_pid and p.id != explicit_pid:
            continue
        is_cli = p.kind in ("codex_cli", "antigravity_cli", "claude_cli", "gemini_cli")
        if is_cli and not allow_cli:
            continue
        if not _provider_has_usable_credentials(p):
            continue

        reg_entry = (reg.get("providers") or {}).get(p.id)
        # Hard billing pool filter BEFORE scoring (Claude Opus P0-1)
        is_paid = _is_paid_gateway_provider(p, reg_entry if isinstance(reg_entry, dict) else None)
        if not explicit_pid and is_paid:
            if pool_mode == "subscription_only":
                continue
            if pool_mode == "subscription_first" and not (allow_paid_global or p.allow_paid_fallback):
                # Allow non-auto explicit model matches on configured HTTP endpoints for backward compat
                if is_auto_req:
                    continue

        if isinstance(reg_entry, dict) and reg_entry.get("available") is False and reg_entry.get("synced_ts"):
            # Demote offline/exhausted channels if healthy alternatives exist, skip if balance <= 0
            bal = reg_entry.get("balance_usd")
            if isinstance(bal, (int, float)) and float(bal) <= 0 and not explicit_pid:
                continue

        score = 0
        reasons: list[str] = []
        reason_codes: list[str] = []

        if explicit_pid and p.id == explicit_pid:
            score += 500
            reasons.append(f"显式指定渠道 {p.id}")
            reason_codes.append("explicit")

        if not is_cli:
            score += 120
            if p.kind == native_kind:
                score += 60
                reasons.append(f"原生 {protocol.upper()} 协议直通")
                reason_codes.append("native")
            else:
                reasons.append(f"HTTP 协议转换 ({p.kind})")
                reason_codes.append("translate")
        else:
            score += 30
            reasons.append("本机 CLI 订阅桥接")
            reason_codes.append("cli_bridge")

        p_fam = str(p.family or "custom").lower()
        exact_default = bool(not is_auto_req and effective_model and p.default_model and p.default_model.lower() == effective_model.lower())
        if exact_default:
            score += 140
            reasons.append("精确匹配默认模型")
            reason_codes.append("exact_model")

        if not is_auto_req:
            if p.kind == "antigravity_cli":
                if req_family in ("gemini", "claude") or explicit_pid:
                    score += 55
                    if any(k in effective_model.lower() for k in ("neon", "carbon", "hydrogen")):
                        score += 160
                        reasons.append("Antigravity 专属模型")
                        reason_codes.append("agy_exclusive")
                else:
                    continue
            elif p.kind == "gemini_cli":
                if req_family == "gemini" or explicit_pid:
                    score += 45
                else:
                    continue
            elif p.kind == "codex_cli":
                if req_family in ("codex", "openai", "custom") or explicit_pid:
                    score += 45
                else:
                    continue
            elif p.kind == "claude_cli":
                if req_family == "claude" or explicit_pid:
                    score += 45
                else:
                    continue
            else:
                if p_fam == req_family:
                    score += 80
                    reasons.append(f"匹配 {req_family} 家族")
                    reason_codes.append("family_match")
                elif p_fam == "custom" or p.kind == "openai_compat":
                    score += 35
                    reasons.append("多模型中转/兼容渠道")
                    reason_codes.append("relay_compat")
                elif not explicit_pid and not exact_default:
                    if p.kind == "gemini_api" and req_family != "gemini":
                        continue
                    if p.kind == "anthropic_compat" and req_family != "claude":
                        continue
        else:
            # Virtual auto* mode: reward discovered fresh catalogs matching complexity tier
            if isinstance(reg_entry, dict) and reg_entry.get("models"):
                score += 65
                reasons.append(f"智能路由 {policy}·s={assessment.score} ({assessment.tier}/{assessment.effort})")
                reason_codes.append("auto_smart")
            else:
                reasons.append(f"智能路由 {policy} ({assessment.tier}/{assessment.effort})")
                reason_codes.append("auto_smart")

        # Quota check & low-quota graceful downgrade
        eff_tier = assessment.tier
        eff_effort = assessment.effort
        quota_fam = req_family if (req_family and req_family != "custom") else p_fam
        rem_pct = _registry_remaining_pct(reg_entry, quota_fam)
        if rem_pct <= 0 and not explicit_pid:
            continue
        if rem_pct < low_quota_pct:
            score -= 110
            eff_effort = _effort_down.get(eff_effort, eff_effort)
            if eff_tier == "flagship":
                eff_tier = "fast"
            reasons.append(f"低余量降档({int(rem_pct)}%)")

        chosen_model, supports_thinking, effort_map = _resolve_provider_model_from_registry(
            p,
            requested_model=effective_model,
            protocol=protocol,
            tier=eff_tier,
            desired_effort=eff_effort,
            registry=reg,
        )
        if p.model_allowlist and chosen_model not in p.model_allowlist and not explicit_pid:
            continue

        # Reward thinking-capable models when complexity demands high/xhigh effort
        if is_auto_req and eff_effort in ("high", "xhigh", "max") and supports_thinking:
            score += 40
        # Reward fresher model versions slightly
        ver_key, _, _ = parse_model_slug(chosen_model)
        score += min(25, ver_key[1] * 3 + ver_key[2])
        score -= max(0, min(100, int(p.priority or 50))) // 2

        paid_layer = 1 if (pool_mode == "subscription_first" and is_paid and is_auto_req) else 0
        cli_caps = dict(reg_entry.get("cli_capabilities") or {}) if isinstance(reg_entry, dict) else None
        cand = GatewayCandidate(
            provider=p,
            model=chosen_model,
            node_id=_node_id_for_candidate(p, chosen_model),
            display_name=p.display_name or p.id,
            reason=" · ".join(reasons[:2]) or "优先级排序",
            score=score,
            is_cli=is_cli,
            reason_i18n={
                "key": "gw.reason",
                "codes": reason_codes[:2],
                "protocol": protocol.upper(),
                "kind": p.kind,
                "family": req_family,
                "provider_id": p.id,
                "policy": policy,
                "score": assessment.score,
                "effort": eff_effort,
            },
            effort=eff_effort,
            tier=eff_tier,
            complexity_score=assessment.score,
            supports_thinking=supports_thinking,
            effort_model_map=effort_map,
            cli_capabilities=cli_caps,
        )
        ranked.append((paid_layer, -score, p.priority, p.id, cand))

    ranked.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return [item[4] for item in ranked]


# ---------------------------------------------------------------------------
# Protocol Conversion Helpers (OpenAI <-> Gemini <-> Anthropic <-> CLI)
# ---------------------------------------------------------------------------

def _flatten_content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return content["text"]
        if "content" in content:
            return _flatten_content_to_text(content.get("content"))
        return ""
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif "content" in item:
                    nested = _flatten_content_to_text(item.get("content"))
                    if nested:
                        parts.append(nested)
        return "\n".join(p for p in parts if p)
    return str(content or "")


def _extract_brief_from_body(protocol: str, body: dict[str, Any], model: str) -> str:
    text = ""
    if protocol == "openai":
        msgs = body.get("messages")
        if isinstance(msgs, list):
            for m in reversed(msgs):
                if isinstance(m, dict) and str(m.get("role") or "") == "user":
                    text = _flatten_content_to_text(m.get("content"))
                    if text.strip():
                        break
        elif isinstance(body.get("input"), str):
            text = body["input"]
        elif isinstance(body.get("input"), list):
            text = _flatten_content_to_text(body["input"])
    elif protocol == "gemini":
        contents = body.get("contents")
        if isinstance(contents, list):
            for c in reversed(contents):
                if isinstance(c, dict):
                    parts = c.get("parts") or []
                    joined = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("text"))
                    if joined.strip():
                        text = joined
                        break
    elif protocol == "anthropic":
        msgs = body.get("messages")
        if isinstance(msgs, list):
            for m in reversed(msgs):
                if isinstance(m, dict) and str(m.get("role") or "") == "user":
                    text = _flatten_content_to_text(m.get("content"))
                    if text.strip():
                        break
    cleaned = " ".join(text.split()).strip()
    if cleaned:
        return redact_secrets(cleaned)[:200]
    return f"{protocol.upper()} 代理请求 · {model or 'auto'}"


def _body_to_canonical_messages(protocol: str, body: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
    """Convert OpenAI / Gemini / Anthropic request body into (system_text, [{role, content}])."""
    sys_parts: list[str] = []
    messages: list[dict[str, str]] = []

    if protocol == "openai":
        if isinstance(body.get("instructions"), str) and body["instructions"].strip():
            sys_parts.append(body["instructions"].strip())
        raw_msgs = body.get("messages")
        if isinstance(raw_msgs, list):
            for m in raw_msgs:
                if not isinstance(m, dict):
                    continue
                role = str(m.get("role") or "user").lower()
                text = _flatten_content_to_text(m.get("content"))
                if role in ("system", "developer"):
                    if text.strip():
                        sys_parts.append(text.strip())
                else:
                    messages.append({"role": "assistant" if role == "assistant" else "user", "content": text})
        elif body.get("input") is not None:
            raw_in = body.get("input")
            if isinstance(raw_in, list) and all(isinstance(x, dict) and "role" in x for x in raw_in):
                for m in raw_in:
                    role = str(m.get("role") or "user").lower()
                    text = _flatten_content_to_text(m.get("content"))
                    if role in ("system", "developer"):
                        if text.strip():
                            sys_parts.append(text.strip())
                    else:
                        messages.append({"role": "assistant" if role == "assistant" else "user", "content": text})
            else:
                messages.append({"role": "user", "content": _flatten_content_to_text(raw_in)})
    elif protocol == "gemini":
        si = body.get("systemInstruction") or body.get("system_instruction")
        if isinstance(si, dict):
            parts = si.get("parts") or []
            st = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("text"))
            if st.strip():
                sys_parts.append(st.strip())
        for c in (body.get("contents") or []):
            if not isinstance(c, dict):
                continue
            role = "assistant" if str(c.get("role") or "").lower() == "model" else "user"
            parts = c.get("parts") or []
            text = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("text"))
            messages.append({"role": role, "content": text})
    elif protocol == "anthropic":
        if body.get("system"):
            sys_parts.append(_flatten_content_to_text(body.get("system")).strip())
        for m in (body.get("messages") or []):
            if not isinstance(m, dict):
                continue
            role = "assistant" if str(m.get("role") or "").lower() == "assistant" else "user"
            messages.append({"role": role, "content": _flatten_content_to_text(m.get("content"))})

    if not messages:
        messages.append({"role": "user", "content": ""})
    return "\n\n".join(p for p in sys_parts if p), messages


def _canonical_to_prompt(system_text: str, messages: list[dict[str, str]]) -> str:
    chunks: list[str] = []
    if system_text:
        chunks.append(f"[System]\n{system_text}")
    if len(messages) == 1 and messages[0]["role"] == "user":
        chunks.append(messages[0]["content"])
    else:
        for m in messages:
            tag = "Assistant" if m["role"] == "assistant" else "User"
            chunks.append(f"[{tag}]\n{m['content']}")
    return "\n\n".join(chunks).strip()


def _format_text_as_protocol_json(
    protocol: str,
    *,
    model: str,
    text: str,
    response_endpoint: str = "chat",
    usage: TokenUsage | None = None,
) -> dict[str, Any]:
    now = int(time.time())
    req_id = f"dualai-{uuid.uuid4().hex[:12]}"
    in_tok = usage.input_tokens if usage else 0
    out_tok = usage.output_tokens if usage else max(1, len(text) // 4)
    tot_tok = usage.total_tokens if usage else (in_tok + out_tok)
    if protocol == "gemini":
        res: dict[str, Any] = {
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": text}]},
                    "finishReason": "STOP",
                    "index": 0,
                }
            ],
            "modelVersion": model,
        }
        if usage and not usage.is_empty():
            res["usageMetadata"] = {
                "promptTokenCount": usage.input_tokens,
                "candidatesTokenCount": max(0, usage.output_tokens - usage.reasoning_tokens),
                "thoughtsTokenCount": usage.reasoning_tokens,
                "cachedContentTokenCount": usage.cached_tokens,
                "totalTokenCount": usage.total_tokens,
            }
        return res
    if protocol == "anthropic":
        return {
            "id": f"msg_{uuid.uuid4().hex[:16]}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {
                "input_tokens": max(0, in_tok - (usage.cached_tokens if usage else 0)),
                "cache_read_input_tokens": usage.cached_tokens if usage else 0,
                "output_tokens": out_tok,
            },
        }
    if response_endpoint == "responses":
        resp_out: dict[str, Any] = {
            "id": f"resp_{uuid.uuid4().hex[:16]}",
            "object": "response",
            "created_at": now,
            "status": "completed",
            "model": model,
            "output_text": text,
            "output": [
                {
                    "id": f"msg_{uuid.uuid4().hex[:12]}",
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": text, "annotations": []}],
                }
            ],
        }
        if usage and not usage.is_empty():
            resp_out["usage"] = {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "total_tokens": usage.total_tokens,
                "input_tokens_details": {"cached_tokens": usage.cached_tokens},
                "output_tokens_details": {"reasoning_tokens": usage.reasoning_tokens},
            }
        return resp_out
    return {
        "id": f"chatcmpl-{req_id}",
        "object": "chat.completion",
        "created": now,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": in_tok,
            "completion_tokens": out_tok,
            "total_tokens": tot_tok,
            "prompt_tokens_details": {"cached_tokens": usage.cached_tokens if usage else 0},
            "completion_tokens_details": {"reasoning_tokens": usage.reasoning_tokens if usage else 0},
        },
    }


def _format_text_as_protocol_sse(
    protocol: str,
    *,
    model: str,
    text: str,
    response_endpoint: str = "chat",
    usage: TokenUsage | None = None,
) -> list[bytes]:
    now = int(time.time())
    in_tok = usage.input_tokens if usage else 0
    out_tok = usage.output_tokens if usage else max(1, len(text) // 4)
    if protocol == "gemini":
        chunk: dict[str, Any] = {
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": text}]},
                    "finishReason": "STOP",
                    "index": 0,
                }
            ],
            "modelVersion": model,
        }
        if usage and not usage.is_empty():
            chunk["usageMetadata"] = {
                "promptTokenCount": usage.input_tokens,
                "candidatesTokenCount": max(0, usage.output_tokens - usage.reasoning_tokens),
                "thoughtsTokenCount": usage.reasoning_tokens,
                "cachedContentTokenCount": usage.cached_tokens,
                "totalTokenCount": usage.total_tokens,
            }
        return [f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8")]
    if protocol == "anthropic":
        msg_id = f"msg_{uuid.uuid4().hex[:16]}"
        events = [
            ("message_start", {"type": "message_start", "message": {"id": msg_id, "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None, "usage": {"input_tokens": max(0, in_tok - (usage.cached_tokens if usage else 0)), "cache_read_input_tokens": usage.cached_tokens if usage else 0, "output_tokens": 0}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": out_tok}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        return [f"event: {ev}\ndata: {json.dumps(pl, ensure_ascii=False)}\n\n".encode("utf-8") for ev, pl in events]
    if response_endpoint == "responses":
        final = _format_text_as_protocol_json("openai", model=model, text=text, response_endpoint="responses", usage=usage)
        return [
            f"event: response.output_text.delta\ndata: {json.dumps({'type': 'response.output_text.delta', 'delta': text}, ensure_ascii=False)}\n\n".encode("utf-8"),
            f"event: response.completed\ndata: {json.dumps({'type': 'response.completed', 'response': final}, ensure_ascii=False)}\n\n".encode("utf-8"),
        ]
    cid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    c1 = {"id": cid, "object": "chat.completion.chunk", "created": now, "model": model, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]}
    c2 = {"id": cid, "object": "chat.completion.chunk", "created": now, "model": model, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
    frames = [
        f"data: {json.dumps(c1, ensure_ascii=False)}\n\n".encode("utf-8"),
        f"data: {json.dumps(c2, ensure_ascii=False)}\n\n".encode("utf-8"),
    ]
    if usage and not usage.is_empty():
        c3 = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": now,
            "model": model,
            "choices": [],
            "usage": {
                "prompt_tokens": usage.input_tokens,
                "completion_tokens": usage.output_tokens,
                "total_tokens": usage.total_tokens,
            },
        }
        frames.append(f"data: {json.dumps(c3, ensure_ascii=False)}\n\n".encode("utf-8"))
    frames.append(b"data: [DONE]\n\n")
    return frames


def _format_error_envelope(protocol: str, status: int, message: str) -> dict[str, Any]:
    safe_msg = redact_secrets(message)
    if protocol == "gemini":
        return {"error": {"code": int(status), "message": safe_msg, "status": "UNAVAILABLE" if status >= 500 else "INVALID_ARGUMENT"}}
    if protocol == "anthropic":
        return {"type": "error", "error": {"type": "api_error" if status >= 500 else "invalid_request_error", "message": safe_msg}}
    return {"error": {"message": safe_msg, "type": "gateway_error", "code": int(status)}}


def _resolve_proxy_for_url(scheme: str, host: str) -> tuple[str, int] | None:
    if (host or "").lower() in LOCAL_HOSTS:
        return None
    try:
        if proxy_bypass(host):
            return None
    except Exception:
        pass
    env_keys = ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy") if scheme == "https" else ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")
    for k in env_keys:
        raw = os.environ.get(k, "").strip()
        if not raw:
            continue
        parsed = urlsplit(raw if "://" in raw else f"http://{raw}")
        if parsed.scheme in ("http", "https") and parsed.hostname:
            return parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
    return None


def _open_upstream_http(
    base_url: str,
    rel_path: str,
    *,
    headers: dict[str, str],
    body_bytes: bytes,
    timeout_sec: int,
) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    parsed = validate_endpoint(base_url, allow_path=True)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    base_path = parsed.path.rstrip("/")
    norm_rel = rel_path if rel_path.startswith("/") else (f"/{rel_path}" if rel_path else "")
    if re.search(r"/v\d+$", base_path) and (norm_rel == "/v1" or norm_rel.startswith("/v1/")):
        full_path = base_path + norm_rel[3:]
    elif base_path.endswith("/v1beta") and norm_rel.startswith("/v1beta/"):
        full_path = base_path + norm_rel[7:]
    else:
        full_path = f"{base_path}{norm_rel}" if norm_rel else (base_path or "/")

    proxy_addr = _resolve_proxy_for_url(parsed.scheme, host)
    if parsed.scheme == "https":
        if proxy_addr is not None:
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                proxy_addr[0], proxy_addr[1], timeout=timeout_sec, context=ssl.create_default_context()
            )
            conn.set_tunnel(host, port)
        else:
            conn = http.client.HTTPSConnection(
                host, port, timeout=timeout_sec, context=ssl.create_default_context()
            )
    else:
        if proxy_addr is not None:
            conn = http.client.HTTPConnection(proxy_addr[0], proxy_addr[1], timeout=timeout_sec)
            conn.set_tunnel(host, port)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout_sec)
    req_headers = {"Host": parsed.netloc, "Content-Type": "application/json"}
    for hk, hv in headers.items():
        if str(hk).lower() != "accept-encoding":
            req_headers[hk] = hv
    req_headers["Accept-Encoding"] = "identity"
    conn.request("POST", full_path, body=body_bytes, headers=req_headers)
    resp = conn.getresponse()
    return conn, resp


def _extract_text_from_upstream_json(kind: str, data: Any) -> str:
    if not isinstance(data, dict):
        return str(data or "")
    if kind == "gemini_api":
        cands = data.get("candidates") or []
        if cands and isinstance(cands[0], dict):
            parts = ((cands[0].get("content") or {}).get("parts") or [])
            return "".join(
                str(p.get("text") or "")
                for p in parts
                if isinstance(p, dict) and not bool(p.get("thought"))
            )
        return ""
    if kind == "anthropic_compat":
        blocks = data.get("content") or []
        return "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    # openai_compat (chat_completions or responses)
    if isinstance(data.get("output_text"), str) and data["output_text"]:
        return data["output_text"]
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        return _flatten_content_to_text(msg.get("content"))
    out = data.get("output") or []
    parts: list[str] = []
    for item in out:
        if isinstance(item, dict):
            for c in (item.get("content") or []):
                if isinstance(c, dict) and isinstance(c.get("text"), str):
                    parts.append(c["text"])
    return "\n".join(parts)


_ANTHROPIC_BUDGETS = {"low": 1024, "medium": 4096, "high": 10240, "xhigh": 16384, "max": 24576}
_GEMINI_BUDGETS = {"low": 1024, "medium": 4096, "high": 12288, "xhigh": 24576, "max": 32768}
_GEMINI_LEVELS = {"low": "LOW", "medium": "MEDIUM", "high": "HIGH", "xhigh": "HIGH", "max": "HIGH"}


def _safe_nonneg_int(val: Any) -> int:
    try:
        if isinstance(val, bool):
            return 0
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def _extract_client_explicit_effort(in_protocol: str, in_body: dict[str, Any]) -> tuple[bool, str | None]:
    """Return (has_explicit_reasoning_param, normalized_effort) from client request."""
    if not isinstance(in_body, dict):
        return False, None
    if in_protocol == "openai":
        if "reasoning" in in_body and isinstance(in_body["reasoning"], dict):
            eff = str(in_body["reasoning"].get("effort") or "").strip().lower()
            return True, eff if eff in ("low", "medium", "high", "xhigh", "max") else None
        if "reasoning_effort" in in_body and in_body["reasoning_effort"] is not None:
            eff = str(in_body["reasoning_effort"]).strip().lower()
            return True, eff if eff in ("low", "medium", "high", "xhigh", "max") else None
    elif in_protocol == "anthropic":
        if "thinking" in in_body and isinstance(in_body["thinking"], dict):
            b = _safe_nonneg_int(in_body["thinking"].get("budget_tokens"))
            if b >= 16000:
                return True, "xhigh"
            if b >= 8000:
                return True, "high"
            if b >= 3000:
                return True, "medium"
            return True, "low" if b > 0 else None
        if "output_config" in in_body and isinstance(in_body["output_config"], dict) and "effort" in in_body["output_config"]:
            eff = str(in_body["output_config"].get("effort") or "").strip().lower()
            return True, eff if eff in ("low", "medium", "high", "xhigh", "max") else None
    elif in_protocol == "gemini":
        gcfg = in_body.get("generationConfig")
        if isinstance(gcfg, dict) and isinstance(gcfg.get("thinkingConfig"), dict):
            tc = gcfg["thinkingConfig"]
            lvl = str(tc.get("thinkingLevel") or "").strip().lower()
            if lvl in ("low", "medium", "high"):
                return True, lvl
            b = _safe_nonneg_int(tc.get("thinkingBudget"))
            if b >= 20000:
                return True, "xhigh"
            if b >= 8000:
                return True, "high"
            if b >= 3000:
                return True, "medium"
            return True, "low" if b > 0 else None
    return False, None


def _anthropic_has_thinking_conflict(payload: dict[str, Any], budget: int) -> bool:
    """Strictly respect Anthropic invariants without ever mutating or deleting user-specified params."""
    if not isinstance(payload, dict):
        return True
    temp = payload.get("temperature")
    if temp is not None:
        try:
            if abs(float(temp) - 1.0) > 1e-6:
                return True
        except (TypeError, ValueError):
            return True
    if payload.get("top_k") is not None:
        return True
    tc = payload.get("tool_choice")
    if isinstance(tc, dict) and str(tc.get("type") or "").lower() in ("tool", "any"):
        return True
    msgs = payload.get("messages")
    if isinstance(msgs, list) and msgs and isinstance(msgs[-1], dict):
        if str(msgs[-1].get("role") or "").lower() == "assistant":
            return True  # Assistant prefill is incompatible with extended thinking
    if "max_tokens" in payload and payload["max_tokens"] is not None:
        try:
            if int(payload["max_tokens"]) <= budget:
                return True  # Never silently inflate client's explicit max_tokens ceiling
        except (TypeError, ValueError):
            return True
    return False


def _inject_effort_into_payload(
    *,
    target_kind: str,
    target_endpoint: str,
    payload: dict[str, Any],
    model: str,
    effort: str,
    is_auto_injected: bool,
) -> bool:
    """Safely inject protocol-native reasoning parameter. Returns True if injected."""
    if not effort or effort == "default":
        return False
    if target_kind == "openai_compat":
        if target_endpoint == "/v1/responses":
            if "reasoning" in payload:
                return False
            payload["reasoning"] = {"effort": effort}
            return True
        if "reasoning_effort" in payload:
            return False
        mapped = "high" if effort in ("xhigh", "max") else effort
        if mapped in ("low", "medium", "high"):
            payload["reasoning_effort"] = mapped
            return True
        return False

    if target_kind == "anthropic_compat":
        if "thinking" in payload or "output_config" in payload:
            return False
        budget = _ANTHROPIC_BUDGETS.get(effort)
        if not budget:
            return False
        if _anthropic_has_thinking_conflict(payload, budget):
            return False
        if "max_tokens" not in payload or payload["max_tokens"] is None:
            payload["max_tokens"] = max(4096, budget + 4096)
        elif int(payload["max_tokens"]) <= budget:
            return False
        payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
        return True

    if target_kind == "gemini_api":
        gcfg = dict(payload.get("generationConfig") or {}) if isinstance(payload.get("generationConfig"), dict) else {}
        if "thinkingConfig" in gcfg:
            return False
        ver_key, _, _ = parse_model_slug(model)
        if ver_key[1] >= 3:
            lvl = _GEMINI_LEVELS.get(effort)
            if not lvl:
                return False
            gcfg["thinkingConfig"] = {"thinkingLevel": lvl}
        else:
            budget = _GEMINI_BUDGETS.get(effort)
            if not budget:
                return False
            gcfg["thinkingConfig"] = {"thinkingBudget": budget}
        payload["generationConfig"] = gcfg
        return True

    return False


def _collect_upstream_secrets(headers: dict[str, str]) -> list[str]:
    """Extract active upstream credential tokens from outbound headers for stream redaction."""
    secrets_out: list[str] = []
    for hk, hv in (headers or {}).items():
        lk = str(hk or "").strip().lower()
        val = str(hv or "").strip()
        if not val:
            continue
        if lk == "authorization":
            if val.lower().startswith("bearer "):
                tok = val[7:].strip()
                if len(tok) >= 8:
                    secrets_out.append(tok)
            elif len(val) >= 8:
                secrets_out.append(val)
        elif lk in ("x-api-key", "x-goog-api-key", "api-key") or "token" in lk or "secret" in lk or "key" in lk:
            if len(val) >= 8:
                secrets_out.append(val)
    return secrets_out


def _build_upstream_request(
    *,
    candidate: GatewayCandidate,
    in_protocol: str,
    in_endpoint: str,
    in_body: dict[str, Any],
    stream: bool,
    alt_sse: bool = True,
    inbound_headers: dict[str, str] | None = None,
    routing_cfg: dict[str, Any] | None = None,
    requested_model: str = "",
    registry: dict[str, Any] | None = None,
    thought_cache: ThoughtSignatureCache | None = None,
    response_store: ResponseStateStore | None = None,
) -> tuple[str, dict[str, str], dict[str, Any], bool, set[str], str]:
    """Return (rel_path, headers, payload_dict, is_native_passthrough, auto_injected_fields, applied_effort)."""
    p = candidate.provider
    parsed_ep = validate_endpoint(p.base_url, allow_path=True)
    is_local = (parsed_ep.hostname or "").lower() in LOCAL_HOSTS
    verify_provider_binding(
        get_bindings_dir() / f"{p.id}.sha256",
        p.id,
        provider_binding_settings(p),
        require_binding=not is_local,
    )
    api_key = _resolve_provider_api_key(p)
    headers: dict[str, str] = dict(p.extra_headers or {})
    rt_cfg = routing_cfg if isinstance(routing_cfg, dict) else default_routing_config()
    has_client_effort, client_effort = _extract_client_explicit_effort(in_protocol, in_body)
    auto_injected: set[str] = set()
    applied_effort = client_effort or ""
    in_proto_id = canonical_protocol_id(in_protocol, in_endpoint)

    if p.kind == "openai_compat":
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if in_protocol == "openai" and (
            (in_endpoint == "responses" and p.wire_api == "responses")
            or (in_endpoint == "chat" and p.wire_api != "responses")
        ):
            target_body = dict(in_body)
            target_body["model"] = candidate.model
            rel_path = "/v1/responses" if (in_endpoint == "responses" and p.wire_api == "responses") else "/v1/chat/completions"
            payload, is_native = target_body, True
        else:
            target_proto_id = canonical_protocol_id("openai_compat", wire_api=p.wire_api)
            canon_req = decode_request(
                in_proto_id,
                in_body,
                model=candidate.model,
                stream=stream,
                response_store=response_store,
            )
            rel_path, payload = encode_request(
                canon_req,
                target_proto_id,
                target_model=candidate.model,
                stream=stream,
                thought_cache=thought_cache,
            )
            is_native = False

        # Preserve client effort across cross-protocol translation OR auto-inject when omitted
        if has_client_effort and not is_native and client_effort:
            _inject_effort_into_payload(
                target_kind=p.kind,
                target_endpoint=rel_path,
                payload=payload,
                model=candidate.model,
                effort=client_effort,
                is_auto_injected=False,
            )
        elif (
            not has_client_effort
            and candidate.effort
            and candidate.supports_thinking
            and (is_virtual_auto_model(requested_model) or bool(rt_cfg.get("gateway_auto_effort", True)))
            and not is_capability_suppressed(p.id, candidate.model, "thinking", base_url=p.base_url, registry=registry)
        ):
            if _inject_effort_into_payload(
                target_kind=p.kind,
                target_endpoint=rel_path,
                payload=payload,
                model=candidate.model,
                effort=candidate.effort,
                is_auto_injected=True,
            ):
                auto_injected.add("thinking")
                applied_effort = candidate.effort

        # Channel-isolated Prompt Cache affinity key (never leak raw client session IDs across relays)
        raw_cache_key, cache_from_body = extract_client_cache_affinity(in_body, inbound_headers)
        if raw_cache_key and is_native:
            derived_cache_key = derive_channel_prompt_cache_key(p.id, raw_cache_key)
            if cache_from_body:
                payload["prompt_cache_key"] = derived_cache_key
            elif is_official_openai_base_url(p.base_url):
                payload["prompt_cache_key"] = derived_cache_key
                auto_injected.add("prompt_cache_key")

        # Inject stream_options.include_usage on OpenAI chat streaming for accurate token accounting
        if (
            stream
            and rel_path == "/v1/chat/completions"
            and bool(rt_cfg.get("inject_stream_options", True))
            and not is_capability_suppressed(p.id, candidate.model, "stream_options", base_url=p.base_url, registry=registry)
        ):
            existing_so = payload.get("stream_options")
            if not (isinstance(existing_so, dict) and existing_so.get("include_usage") is True):
                merged_so = dict(existing_so) if isinstance(existing_so, dict) else {}
                merged_so["include_usage"] = True
                payload["stream_options"] = merged_so
                auto_injected.add("stream_options")

        return rel_path, headers, payload, is_native, auto_injected, applied_effort

    if p.kind == "gemini_api":
        if api_key:
            headers["x-goog-api-key"] = api_key
        enc_model = quote(candidate.model, safe="-_.")
        if in_protocol == "gemini":
            action = ("streamGenerateContent?alt=sse" if alt_sse else "streamGenerateContent") if stream else "generateContent"
            rel_path, payload, is_native = f"/v1beta/models/{enc_model}:{action}", dict(in_body), True
        else:
            canon_req = decode_request(
                in_proto_id,
                in_body,
                model=candidate.model,
                stream=stream,
                response_store=response_store,
            )
            rel_path, payload = encode_request(
                canon_req,
                "gemini",
                target_model=candidate.model,
                stream=stream,
                thought_cache=thought_cache,
            )
            is_native = False

        if has_client_effort and not is_native and client_effort:
            _inject_effort_into_payload(
                target_kind=p.kind,
                target_endpoint=rel_path,
                payload=payload,
                model=candidate.model,
                effort=client_effort,
                is_auto_injected=False,
            )
        elif (
            not has_client_effort
            and candidate.effort
            and candidate.supports_thinking
            and (is_virtual_auto_model(requested_model) or bool(rt_cfg.get("gateway_auto_effort", True)))
            and not is_capability_suppressed(p.id, candidate.model, "thinking", base_url=p.base_url, registry=registry)
        ):
            if _inject_effort_into_payload(
                target_kind=p.kind,
                target_endpoint=rel_path,
                payload=payload,
                model=candidate.model,
                effort=candidate.effort,
                is_auto_injected=True,
            ):
                auto_injected.add("thinking")
                applied_effort = candidate.effort

        return rel_path, headers, payload, is_native, auto_injected, applied_effort

    if p.kind == "anthropic_compat":
        if api_key:
            headers["x-api-key"] = api_key
        headers.setdefault("anthropic-version", "2023-06-01")
        if inbound_headers and inbound_headers.get("anthropic-beta"):
            headers["anthropic-beta"] = inbound_headers["anthropic-beta"]
        if in_protocol == "anthropic":
            target_body = dict(in_body)
            target_body["model"] = candidate.model
            rel_path, payload, is_native = "/v1/messages", target_body, True
        else:
            canon_req = decode_request(
                in_proto_id,
                in_body,
                model=candidate.model,
                stream=stream,
                response_store=response_store,
            )
            rel_path, payload = encode_request(
                canon_req,
                "anthropic",
                target_model=candidate.model,
                stream=stream,
                thought_cache=thought_cache,
            )
            is_native = False

        if has_client_effort and not is_native and client_effort:
            _inject_effort_into_payload(
                target_kind=p.kind,
                target_endpoint=rel_path,
                payload=payload,
                model=candidate.model,
                effort=client_effort,
                is_auto_injected=False,
            )
        elif (
            not has_client_effort
            and candidate.effort
            and candidate.supports_thinking
            and (is_virtual_auto_model(requested_model) or bool(rt_cfg.get("gateway_auto_effort", True)))
            and not is_capability_suppressed(p.id, candidate.model, "thinking", base_url=p.base_url, registry=registry)
        ):
            if _inject_effort_into_payload(
                target_kind=p.kind,
                target_endpoint=rel_path,
                payload=payload,
                model=candidate.model,
                effort=candidate.effort,
                is_auto_injected=True,
            ):
                auto_injected.add("thinking")
                applied_effort = candidate.effort

        return rel_path, headers, payload, is_native, auto_injected, applied_effort

    raise RuntimeError(f"不支持的 HTTP 渠道类型：{p.kind}")


class DualAIGatewayServer:
    """Loopback-only Tri-Protocol Proxy Gateway driving live Dual AI Swarm telemetry."""

    def __init__(self, *, host: str = "127.0.0.1", port: int = DEFAULT_GATEWAY_PORT) -> None:
        if host not in ("127.0.0.1", "localhost"):
            raise SecurityError("本地代理网关仅允许绑定回环地址 127.0.0.1。")
        self.host = "127.0.0.1"
        self.port = int(port)
        self.control_token = secrets.token_urlsafe(24)
        self.admin_token = secrets.token_urlsafe(32)
        self.started_at = time.time()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._request_count = 0
        self._lock = threading.Lock()
        self.cooldown_book = CandidateCooldownBook()
        self.thought_sig_cache = ThoughtSignatureCache(maxsize=1000)
        self.response_state_store = ResponseStateStore(maxsize=500)
        self._codex_watcher: Any = None
        self._agy_watcher: Any = None

    def _inc_requests(self) -> int:
        with self._lock:
            self._request_count += 1
            return self._request_count

    def start(self, *, background: bool = True) -> None:
        handler_cls = _make_gateway_handler(self)
        httpd = _ExclusiveLocalHTTPServer((self.host, self.port), handler_cls)
        httpd.daemon_threads = True
        self.port = int(httpd.server_address[1])
        self._httpd = httpd
        _write_gateway_state(
            {
                "service": "dual-ai-gateway",
                "host": self.host,
                "port": self.port,
                "pid": os.getpid(),
                "started_at": self.started_at,
                "control_token": self.control_token,
                "admin_token": self.admin_token,
                "version": __version__,
            }
        )
        if background:
            t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True)
            t.start()
            self._thread = t
            self._start_model_sync_loop()
        else:
            self._start_model_sync_loop()
            try:
                httpd.serve_forever(poll_interval=0.25)
            except KeyboardInterrupt:
                pass
            finally:
                self.stop()

    def _start_model_sync_loop(self) -> None:
        """Warmup and periodically refresh ~/.dual-ai/models_registry.json in the background."""
        try:
            from dual_ai.identity_store import reclaim_expired_reservations

            reclaim_expired_reservations()
        except Exception:
            pass
        def _fetch_one(pc: ProviderConfig):
            adapter = create_adapter(pc)
            return adapter.check_status()

        try:
            start_background_refresh_loop(load_config, _fetch_one, stop_event=self._stop_event)
        except Exception:
            pass
        if os.environ.get("DUAL_AI_DISABLE_CODEX_WATCHER") != "1":
            try:
                from dual_ai.codex_watcher import CodexSessionWatcher

                self._codex_watcher = CodexSessionWatcher(gateway_port=self.port)
                self._codex_watcher.start()
            except Exception:
                self._codex_watcher = None
            try:
                from dual_ai.antigravity_watcher import AntigravityTranscriptWatcher

                self._agy_watcher = AntigravityTranscriptWatcher()
                self._agy_watcher.start()
            except Exception:
                self._agy_watcher = None

    def stop(self) -> None:
        self._stop_event.set()
        if self._codex_watcher is not None:
            try:
                self._codex_watcher.stop()
            except Exception:
                pass
            self._codex_watcher = None
        if self._agy_watcher is not None:
            try:
                self._agy_watcher.stop()
            except Exception:
                pass
            self._agy_watcher = None
        httpd = self._httpd
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:
                pass
            self._httpd = None
        st = read_gateway_state()
        if st and int(st.get("pid") or 0) == os.getpid():
            try:
                get_gateway_state_path().unlink(missing_ok=True)
            except OSError:
                pass


def _make_gateway_handler(gw: DualAIGatewayServer):
    class GatewayHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _check_local_security(self) -> bool:
            if not is_safe_local_host(self.headers.get("Host", ""), expected_port=gw.port):
                self._send_json(403, _format_error_envelope("openai", 403, "Forbidden Host"))
                return False
            origin = str(self.headers.get("Origin") or "").strip()
            if origin and not is_safe_local_origin(origin, allow_tauri=True):
                self._send_json(403, _format_error_envelope("openai", 403, "Forbidden Origin"))
                return False
            return True

        def _send_cors_headers(self) -> None:
            origin = str(self.headers.get("Origin") or "").strip()
            if origin and is_safe_local_origin(origin, allow_tauri=True):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-API-Key, X-Goog-Api-Key, Anthropic-Version, Anthropic-Beta, X-Session-Id, Session-Id, X-Prompt-Cache-Key")

        def _send_json(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(int(status))
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass

        def _extract_provided_key(self, query: dict[str, list[str]]) -> str:
            auth = str(self.headers.get("Authorization") or "").strip()
            if auth.lower().startswith("bearer "):
                return auth[7:].strip()
            if self.headers.get("x-api-key"):
                return str(self.headers.get("x-api-key") or "").strip()
            if self.headers.get("x-goog-api-key"):
                return str(self.headers.get("x-goog-api-key") or "").strip()
            if query.get("key"):
                return str(query["key"][0] or "").strip()
            return ""

        def _has_forwarding_headers(self) -> bool:
            return bool(
                self.headers.get("X-Forwarded-For")
                or self.headers.get("Forwarded")
                or self.headers.get("X-Real-IP")
            )

        def _resolve_principal(self, cfg: dict[str, Any], query: dict[str, list[str]]) -> dict[str, Any] | None:
            """Authenticate caller as either a verified Virtual API Key (`sk-dai-...`) or `local_owner`.

            Security invariants:
            - If a `sk-dai-` key is provided, it MUST verify cleanly (never silently downgrade invalid/revoked keys).
            - Loopback zero-key bypass is REVOKED if reverse-proxy forwarding headers are present.
            - When `require_auth=True`, either a valid master gateway token or a valid Virtual Key is mandatory.
            """
            from dual_ai.identity_store import DEFAULT_OWNER_ID, VIRTUAL_KEY_PREFIX, get_active_profile, verify_virtual_key

            gw_cfg = cfg.get("gateway") or default_gateway_config()
            require_auth = bool(gw_cfg.get("require_auth", False))
            provided = self._extract_provided_key(query)

            if provided.startswith(VIRTUAL_KEY_PREFIX):
                vkey = verify_virtual_key(provided)
                if not vkey:
                    return None
                return {"kind": "virtual_key", "key": vkey, "profile_id": vkey["profile_id"]}

            expected_master = get_gateway_auth_token()
            if provided and expected_master and hmac.compare_digest(
                provided.encode("utf-8", errors="surrogatepass"),
                expected_master.encode("utf-8", errors="surrogatepass"),
            ):
                prof = get_active_profile()
                return {"kind": "local_owner", "owner_id": DEFAULT_OWNER_ID, "profile_id": prof["id"]}

            if require_auth:
                return None

            # Reverse-proxy bypass defense: never grant zero-key loopback owner if proxied!
            if self._has_forwarding_headers():
                return None

            prof = get_active_profile()
            return {"kind": "local_owner", "owner_id": DEFAULT_OWNER_ID, "profile_id": prof["id"]}

        def _check_auth(self, cfg: dict[str, Any], query: dict[str, list[str]]) -> bool:
            return self._resolve_principal(cfg, query) is not None

        def _read_json_body(self) -> dict[str, Any]:
            if self.headers.get("Transfer-Encoding"):
                self.close_connection = True
                raise ValueError("不支持 Transfer-Encoding 分块请求体，请提供明确 Content-Length。")
            cl_values = self.headers.get_all("Content-Length") or []
            if len(cl_values) > 1 and len({str(v).strip() for v in cl_values}) > 1:
                self.close_connection = True
                raise ValueError("存在冲突的 Content-Length 请求头。")
            raw_cl = str(cl_values[0]).strip() if cl_values else "0"
            try:
                length = int(raw_cl)
            except (TypeError, ValueError) as exc:
                self.close_connection = True
                raise ValueError("非法 Content-Length 请求头。") from exc
            if length < 0 or length > _MAX_REQUEST_BYTES:
                self.close_connection = True
                raise ValueError("请求体体积超出安全上限（16 MiB）。")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                raise ValueError("请求体必须是 JSON 对象。")
            return data

        def _collect_models(self, cfg: dict[str, Any]) -> list[dict[str, Any]]:
            gw_cfg = cfg.get("gateway") or default_gateway_config()
            allow_cli = bool(gw_cfg.get("allow_cli_bridge", True))
            reg = load_registry()
            items: list[dict[str, Any]] = []
            seen: set[str] = set()

            # Expose adaptive virtual auto-routing models first
            for vmodel in VIRTUAL_MODEL_PROFILES:
                seen.add(vmodel)
                items.append(
                    {
                        "id": vmodel,
                        "object": "model",
                        "created": int(gw.started_at),
                        "owned_by": "Dual AI Swarm (Auto)",
                        "dual_ai_provider": "auto",
                        "dual_ai_kind": "virtual_auto",
                    }
                )

            for p in (cfg.get("providers") or []):
                if not isinstance(p, ProviderConfig) or not p.enabled:
                    continue
                is_cli = p.kind in ("codex_cli", "antigravity_cli", "claude_cli", "gemini_cli")
                if is_cli and not allow_cli:
                    continue
                if not _provider_has_usable_credentials(p):
                    continue
                models: list[str] = []
                cached = get_cached_provider_models(p.id, registry=reg)
                if cached:
                    allowset = set(p.model_allowlist) if p.model_allowlist else None
                    for cap in cached:
                        if allowset and cap.slug not in allowset:
                            continue
                        models.append(cap.slug)
                if p.default_model and p.default_model not in models:
                    models.insert(0, p.default_model)
                if not models:
                    fallback = _cli_default_model(p, "", "openai", registry=reg) if is_cli else p.id
                    if fallback:
                        models.append(fallback)
                for mid in models:
                    if not mid or mid in seen:
                        continue
                    seen.add(mid)
                    items.append(
                        {
                            "id": mid,
                            "object": "model",
                            "created": int(gw.started_at),
                            "owned_by": p.display_name or p.id,
                            "dual_ai_provider": p.id,
                            "dual_ai_kind": p.kind,
                        }
                    )
            return items

        def do_OPTIONS(self) -> None:
            if not self._check_local_security():
                return
            self.send_response(HTTPStatus.NO_CONTENT)
            self._send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            if not self._check_local_security():
                return
            parts = urlsplit(self.path)
            path = parts.path
            query = parse_qs(parts.query)

            if path in ("/health", "/api/gateway/health"):
                cfg = load_config()
                enabled_count = sum(1 for p in (cfg.get("providers") or []) if isinstance(p, ProviderConfig) and p.enabled)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "service": "dual-ai-gateway",
                        "version": __version__,
                        "host": gw.host,
                        "port": gw.port,
                        "pid": os.getpid(),
                        "uptime_sec": round(time.time() - gw.started_at, 1),
                        "requests_served": gw._request_count,
                        "providers_enabled": enabled_count,
                        "cooling_candidates": len(gw.cooldown_book.snapshot_active()),
                        "protocols": ["openai", "gemini", "anthropic"],
                        "endpoints": {
                            "openai": f"http://{gw.host}:{gw.port}/v1",
                            "gemini": f"http://{gw.host}:{gw.port}/v1beta",
                            "anthropic": f"http://{gw.host}:{gw.port}",
                        },
                    },
                )
                return

            cfg = load_config()
            principal = self._resolve_principal(cfg, query)
            if principal is None:
                self._send_json(401, _format_error_envelope("openai", 401, "未授权：请提供正确的 Dual AI 网关访问令牌或有效虚拟密钥。"))
                return

            if path == "/v1/dai/me":
                if principal["kind"] == "virtual_key":
                    vk = principal["key"]
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "principal": "virtual_key",
                            "prefix": vk["prefix"],
                            "name": vk["name"],
                            "member_label": vk["member_label"],
                            "profile_id": vk["profile_id"],
                            "allowed_models": vk["allowed_models"],
                            "rpm_limit": vk["rpm_limit"],
                            "quota_limit_tokens": vk["quota_limit_tokens"],
                            "used_tokens": vk["used_tokens"],
                            "reserved_tokens": vk["reserved_tokens"],
                            "period_ym": vk["period_ym"],
                            "status": vk["status"],
                        },
                    )
                else:
                    from dual_ai.identity_store import get_whoami_safe

                    self._send_json(200, {"principal": "local_owner", **get_whoami_safe()})
                return

            if path in ("/v1/models", "/models"):
                self._send_json(200, {"object": "list", "data": self._collect_models(cfg)})
                return

            if path == "/v1beta/models":
                models = [
                    {
                        "name": f"models/{m['id']}",
                        "displayName": m["id"],
                        "description": f"Routed via Dual AI Swarm ({m['owned_by']})",
                        "supportedGenerationMethods": ["generateContent", "streamGenerateContent"],
                    }
                    for m in self._collect_models(cfg)
                ]
                self._send_json(200, {"models": models})
                return

            self._send_json(404, _format_error_envelope("openai", 404, f"未知网关路径：{path}"))

        def do_POST(self) -> None:
            if not self._check_local_security():
                return
            parts = urlsplit(self.path)
            path = parts.path
            query = parse_qs(parts.query)

            if path == "/__dual_ai__/shutdown":
                tok = str(self.headers.get("X-DualAI-Control-Token") or "")
                if not tok or not hmac.compare_digest(
                    tok.encode("utf-8", errors="surrogatepass"),
                    gw.control_token.encode("utf-8", errors="surrogatepass"),
                ):
                    self._send_json(403, {"ok": False, "error": "forbidden"})
                    return
                self._send_json(200, {"ok": True, "stopping": True})
                threading.Thread(target=gw.stop, daemon=True).start()
                return

            if path == "/__dual_ai__/admin/rpc":
                # Strict privilege separation: NEVER accept browser Origins, proxied requests, proxy Bearer tokens, or Virtual Keys!
                if self.headers.get("Origin") or self._has_forwarding_headers():
                    self._send_json(403, {"ok_rpc": False, "error": "forbidden"})
                    return
                admin_tok = str(self.headers.get("X-DualAI-Admin-Token") or "")
                if not admin_tok or not hmac.compare_digest(
                    admin_tok.encode("utf-8", errors="surrogatepass"),
                    gw.admin_token.encode("utf-8", errors="surrogatepass"),
                ):
                    self._send_json(403, {"ok_rpc": False, "error": "invalid admin token"})
                    return
                try:
                    rpc_body = self._read_json_body()
                except Exception as exc:
                    self._send_json(400, {"ok_rpc": False, "error": f"invalid rpc json: {redact_secrets(str(exc))}"})
                    return
                rpc_args = rpc_body.get("args")
                if not isinstance(rpc_args, list) or not all(isinstance(x, str) for x in rpc_args):
                    self._send_json(400, {"ok_rpc": False, "error": "args must be a string list"})
                    return
                from dual_ai.admin_rpc import execute_admin_rpc

                stdin_val = rpc_body.get("stdin")
                live_health = {
                    "ok": True,
                    "service": "dual-ai-gateway",
                    "version": __version__,
                    "host": gw.host,
                    "port": gw.port,
                    "pid": os.getpid(),
                    "uptime_sec": round(time.time() - gw.started_at, 1),
                    "requests_served": gw._request_count,
                }
                res = execute_admin_rpc(
                    rpc_args,
                    stdin_payload=str(stdin_val) if stdin_val is not None else None,
                    allow_code_2=bool(rpc_body.get("allow_code_2", False)),
                    live_health=live_health,
                )
                http_code = 200 if res.get("ok_rpc") else int(res.get("code") or 500)
                self._send_json(http_code, res)
                return

            # Block browser simple-request CSRF (text/plain / form-urlencoded with Origin header)
            if self.headers.get("Origin"):
                raw_ct = str(self.headers.get("Content-Type") or "")
                media_type = raw_ct.split(";", 1)[0].strip().lower()
                if media_type != "application/json":
                    self._send_json(415, _format_error_envelope("openai", 415, "Content-Type must be application/json"))
                    return

            cfg = load_config()
            protocol = ""
            endpoint = "chat"
            requested_model = ""
            stream = False
            alt_sse = False

            gem_m = _GEMINI_PATH_RE.match(path)
            if path in ("/v1/chat/completions", "/chat/completions"):
                protocol = "openai"
                endpoint = "chat"
            elif path in ("/v1/responses", "/responses"):
                protocol = "openai"
                endpoint = "responses"
            elif path in ("/v1/messages", "/messages"):
                protocol = "anthropic"
                endpoint = "messages"
            elif path in ("/v1/messages/count_tokens", "/messages/count_tokens"):
                protocol = "anthropic"
                endpoint = "count_tokens"
            elif gem_m:
                protocol = "gemini"
                requested_model = unquote(gem_m.group(1))
                endpoint = gem_m.group(2)
                stream = endpoint == "streamGenerateContent"
                alt_sse = any(str(v).lower() == "sse" for v in query.get("alt", []))
            else:
                self._send_json(404, _format_error_envelope("openai", 404, f"未知网关接口：{path}"))
                return

            principal = self._resolve_principal(cfg, query)
            if principal is None:
                self._send_json(401, _format_error_envelope(protocol, 401, "未授权：本地代理网关令牌或虚拟密钥校验失败。"))
                return

            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json(400, _format_error_envelope(protocol, 400, f"请求 JSON 解析失败：{exc}"))
                return

            if protocol != "gemini":
                requested_model = str(body.get("model") or "").strip()
                stream = bool(body.get("stream", False))

            if endpoint == "count_tokens":
                vk_allowed_ct: list[str] = []
                if principal["kind"] == "virtual_key":
                    vk_ct = principal["key"]
                    vk_allowed_ct = list(vk_ct.get("allowed_models") or [])
                    prov_ids_ct = {
                        p.id.lower()
                        for p in (cfg.get("providers") or [])
                        if isinstance(p, ProviderConfig) and p.enabled
                    }
                    gw_cfg_ct = cfg.get("gateway") or default_gateway_config()
                    eff_req_ct = requested_model or str(gw_cfg_ct.get("default_model") or "").strip()
                    if vk_allowed_ct and not _is_model_allowed_by_acl(vk_allowed_ct, eff_req_ct, prov_ids_ct):
                        self._send_json(
                            403,
                            _format_error_envelope(
                                "anthropic",
                                403,
                                f"虚拟密钥 {vk_ct['prefix']} 未获授权访问模型：{eff_req_ct or '(empty)'}",
                            ),
                        )
                        return
                self._handle_anthropic_count_tokens(
                    cfg=cfg,
                    requested_model=requested_model,
                    body=body,
                    profile_id=str(principal.get("profile_id") or ""),
                    allowed_models=vk_allowed_ct,
                )
                return

            reservation_id = ""
            est_req_tok = 0
            vk_allowed_models: list[str] = []
            if principal["kind"] == "virtual_key":
                from dual_ai.identity_store import check_rpm_limit, reserve_key_quota

                vk = principal["key"]
                vk_allowed_models = list(vk.get("allowed_models") or [])
                prov_ids = {
                    p.id.lower()
                    for p in (cfg.get("providers") or [])
                    if isinstance(p, ProviderConfig) and p.enabled
                }
                gw_cfg_acl = cfg.get("gateway") or default_gateway_config()
                eff_req_model = requested_model or str(gw_cfg_acl.get("default_model") or "").strip()
                if vk_allowed_models and not _is_model_allowed_by_acl(vk_allowed_models, eff_req_model, prov_ids):
                    self._send_json(
                        403,
                        _format_error_envelope(
                            protocol,
                            403,
                            f"虚拟密钥 {vk['prefix']} 未获授权访问模型：{eff_req_model or '(empty)'}",
                        ),
                    )
                    return
                rpm_ok, retry_after = check_rpm_limit(vk["id"], int(vk.get("rpm_limit") or 60))
                if not rpm_ok:
                    self._send_json(
                        429,
                        _format_error_envelope(
                            protocol,
                            429,
                            f"虚拟密钥请求频率超限（RPM={vk.get('rpm_limit')}），请 {retry_after}s 后重试。",
                        ),
                    )
                    return
                est_req_tok = max(256, len(json.dumps(body, ensure_ascii=False)) // 4 + 512)
                qres = reserve_key_quota(vk["id"], est_tokens=est_req_tok)
                if not qres.get("ok"):
                    code = int(qres.get("code") or 429)
                    self._send_json(code, _format_error_envelope(protocol, code, str(qres.get("error") or "配额不足。")))
                    return
                reservation_id = str(qres.get("reservation_id") or "")

            inbound_hdrs: dict[str, str] = {}
            for hdr_name in ("anthropic-beta", "x-session-id", "session-id", "x-prompt-cache-key"):
                hv = str(self.headers.get(hdr_name) or "").strip()
                if hv:
                    inbound_hdrs[hdr_name] = hv

            usage_tracker: dict[str, Any] = {"tokens": 0, "started": False, "out_bytes": 0}
            try:
                self._handle_proxy_request(
                    cfg=cfg,
                    protocol=protocol,
                    endpoint=endpoint,
                    requested_model=requested_model,
                    body=body,
                    stream=stream,
                    alt_sse=alt_sse,
                    inbound_headers=inbound_hdrs,
                    usage_tracker=usage_tracker,
                    profile_id=str(principal.get("profile_id") or ""),
                    allowed_models=vk_allowed_models,
                )
            finally:
                if reservation_id:
                    from dual_ai.identity_store import settle_key_quota

                    recorded_tok = int(usage_tracker.get("tokens") or 0)
                    # Fail-closed anti-bypass: if upstream streaming/dispatch started but client disconnected
                    # before final usage arrived (or upstream omitted usage), settle conservatively against
                    # request estimate plus forwarded output bytes.
                    est_out_tok = max(0, int(usage_tracker.get("out_bytes") or 0) // 4)
                    settle_tok = recorded_tok if recorded_tok > 0 else ((est_req_tok + est_out_tok) if usage_tracker.get("started") else 0)
                    settle_key_quota(reservation_id, actual_tokens=settle_tok)

        def _detect_client_label(self, protocol: str) -> str:
            ua = str(self.headers.get("User-Agent") or "").lower()
            if "cursor" in ua:
                return "Cursor"
            if "cherry" in ua:
                return "Cherry Studio"
            if "cline" in ua:
                return "Cline"
            if "openai" in ua:
                return "OpenAI SDK"
            if "anthropic" in ua:
                return "Anthropic SDK"
            if "google" in ua or "genai" in ua or "gemini" in ua:
                return "Gemini SDK"
            if "curl" in ua:
                return "curl"
            return {"openai": "OpenAI 客户端", "gemini": "Gemini 客户端", "anthropic": "Anthropic 客户端"}.get(protocol, "外部客户端")

        def _handle_anthropic_count_tokens(
            self,
            *,
            cfg: dict[str, Any],
            requested_model: str,
            body: dict[str, Any],
            profile_id: str = "",
            allowed_models: list[str] | None = None,
        ) -> None:
            """Serve Anthropic POST /v1/messages/count_tokens via native passthrough or local heuristic."""
            gw_cfg = cfg.get("gateway") or default_gateway_config()
            timeout_sec = max(5, min(15, int(gw_cfg.get("ttfb_timeout_sec") or 15)))
            reg = load_registry()
            cands = rank_gateway_candidates(
                protocol="anthropic",
                requested_model=requested_model,
                cfg=cfg,
                body=body,
                registry=reg,
                profile_id=profile_id or None,
            )
            acl_list = list(allowed_models or [])
            if acl_list:
                prov_ids = {c.provider.id.lower() for c in cands}
                cands = [
                    c
                    for c in cands
                    if _is_model_allowed_by_acl(
                        acl_list,
                        f"{c.provider.id}/{c.model}",
                        prov_ids,
                        candidate_provider_id=c.provider.id,
                    )
                ]
            ready_cands, _ = gw.cooldown_book.select_candidates(cands)
            for cand in ready_cands:
                if cand.is_cli or cand.provider.kind != "anthropic_compat":
                    continue
                conn: http.client.HTTPConnection | None = None
                resp: http.client.HTTPResponse | None = None
                try:
                    p = cand.provider
                    parsed_ep = validate_endpoint(p.base_url, allow_path=True)
                    is_local = (parsed_ep.hostname or "").lower() in LOCAL_HOSTS
                    verify_provider_binding(
                        get_bindings_dir() / f"{p.id}.sha256",
                        p.id,
                        provider_binding_settings(p),
                        require_binding=not is_local,
                    )
                    api_key = _resolve_provider_api_key(p)
                    hdrs: dict[str, str] = dict(p.extra_headers or {})
                    if api_key:
                        hdrs["x-api-key"] = api_key
                    hdrs.setdefault("anthropic-version", "2023-06-01")
                    if self.headers.get("anthropic-beta"):
                        hdrs["anthropic-beta"] = str(self.headers.get("anthropic-beta") or "").strip()
                    up_body = dict(body)
                    up_body["model"] = cand.model
                    conn, resp = _open_upstream_http(
                        p.base_url,
                        "/v1/messages/count_tokens",
                        headers=hdrs,
                        body_bytes=json.dumps(up_body, ensure_ascii=False).encode("utf-8"),
                        timeout_sec=timeout_sec,
                    )
                    if 200 <= int(resp.status) < 300:
                        raw = resp.read(65536)
                        data = json.loads(raw.decode("utf-8", errors="replace"))
                        if isinstance(data, dict) and isinstance(data.get("input_tokens"), int):
                            self._send_json(200, data)
                            return
                except Exception:
                    pass
                finally:
                    if resp is not None:
                        try:
                            resp.close()
                        except Exception:
                            pass
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass
                break
            self._send_json(200, {"input_tokens": estimate_anthropic_input_tokens(body)})

        def _handle_proxy_request(
            self,
            *,
            cfg: dict[str, Any],
            protocol: str,
            endpoint: str,
            requested_model: str,
            body: dict[str, Any],
            stream: bool,
            alt_sse: bool = False,
            inbound_headers: dict[str, str] | None = None,
            usage_tracker: dict[str, Any] | None = None,
            profile_id: str = "",
            allowed_models: list[str] | None = None,
        ) -> None:
            def _record_and_track(provider_id: str, model: str, usage: TokenUsage, *, effort: str = "", tier: str = "") -> None:
                record_usage(provider_id=provider_id, model=model, usage=usage, source="gateway", effort=effort, tier=tier)
                if usage_tracker is not None:
                    usage_tracker["tokens"] = int(usage_tracker.get("tokens") or 0) + int(usage.total_tokens or 0)
            gw._inc_requests()
            gw_cfg = cfg.get("gateway") or default_gateway_config()
            rt_cfg = cfg.get("routing") or default_routing_config()
            auto_reroute = bool(gw_cfg.get("auto_reroute", True))
            timeout_sec = max(5, int(gw_cfg.get("timeout_sec") or 180))
            ttfb_timeout_sec = max(5, min(timeout_sec, int(gw_cfg.get("ttfb_timeout_sec") or 25)))
            hud_cfg = cfg.get("hud") or {}
            reg = load_registry()

            candidates = rank_gateway_candidates(
                protocol=protocol,
                requested_model=requested_model,
                cfg=cfg,
                body=body,
                registry=reg,
                profile_id=profile_id or None,
            )
            acl_list = list(allowed_models or [])
            if acl_list:
                prov_ids = {c.provider.id.lower() for c in candidates}
                candidates = [
                    c
                    for c in candidates
                    if _is_model_allowed_by_acl(
                        acl_list,
                        f"{c.provider.id}/{c.model}",
                        prov_ids,
                        candidate_provider_id=c.provider.id,
                    )
                ]
                if not candidates:
                    self._send_json(
                        403,
                        _format_error_envelope(
                            protocol,
                            403,
                            f"虚拟密钥模型白名单已拦截：无允许访问的候选模型（requested={requested_model or 'auto'}）。",
                        ),
                    )
                    return
            cooling_skipped: list[tuple[Any, str, float]] = []
            if candidates:
                candidates, cooling_skipped = gw.cooldown_book.select_candidates(candidates)
            est_in_tokens = max(0, len(json.dumps(body, ensure_ascii=False)) // 6)
            run_id = f"gw_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
            client_label = self._detect_client_label(protocol)
            brief = _extract_brief_from_body(protocol, body, requested_model)

            bus = RunEventBus(
                run_id,
                hud_config=hud_cfg,
                persist_history=True,
                emit_hud=True,
                wake_hud=False,
            )
            bus.emit(
                "run.started",
                phase="plan",
                node="hub",
                model=requested_model or (candidates[0].model if candidates else ""),
                summary=f"{client_label} 经本地网关请求 {requested_model or 'auto'}（{protocol.upper()}）",
                payload={
                    "mode": "gateway",
                    "source": "gateway",
                    "protocol": protocol,
                    "leader": client_label,
                    "brief": brief,
                    "requested_model": requested_model,
                    "stream": stream,
                    "gateway_addr": f"{gw.host}:{gw.port}",
                    "i18n": {
                        "key": "gw.started",
                        "client": client_label,
                        "model": requested_model or "auto",
                        "protocol": protocol.upper(),
                    },
                    "candidates": [
                        {
                            "node": c.node_id,
                            "provider_id": c.provider.id,
                            "provider_label": c.display_name,
                            "model": c.model,
                            "reason": c.reason,
                            "reason_i18n": c.reason_i18n,
                        }
                        for c in candidates[:6]
                    ],
                },
            )

            if not candidates:
                if cooling_skipped:
                    min_rem_cd = max(1, int(min((float(c.get("remaining_sec") or 2.0) for c in cooling_skipped), default=2.0)))
                    msg_cd = f"所有可用上游渠道当前均处于短暂限流冷却中（预计 {min_rem_cd}s 后恢复探测），请稍后重试。"
                    bus.emit(
                        "run.error",
                        phase="route",
                        node="hub",
                        summary=msg_cd,
                        payload={"error_tag": "COOLING", "retry_after_sec": min_rem_cd},
                    )
                    self._send_json(429, _format_error_envelope(protocol, 429, msg_cd))
                    return
                msg = f"未找到可承接 {requested_model or protocol} 的已启用渠道，请在 Dual AI 设置页配置渠道或开启本机 CLI 桥接。"
                bus.emit(
                    "run.error",
                    phase="route",
                    node="hub",
                    summary=msg,
                    payload={"i18n": {"key": "gw.no_cand", "model": requested_model or protocol}},
                )
                self._send_json(503, _format_error_envelope(protocol, 503, msg))
                return

            first = candidates[0]
            route_summary = f"首位路由：{first.display_name} · {first.model}（{first.reason}）"
            fallback_cnt = max(0, len(candidates) - 1) if auto_reroute else 0
            if fallback_cnt > 0:
                route_summary += f"，备选 {fallback_cnt} 个渠道"
            if cooling_skipped:
                route_summary += f"（已跳过 {len(cooling_skipped)} 个冷却中渠道）"
            bus.emit(
                "phase.route",
                phase="route",
                node="hub",
                model=first.model,
                summary=route_summary,
                payload={
                    "i18n": {
                        "key": "gw.route",
                        "provider": first.display_name,
                        "model": first.model,
                        "fallbacks": fallback_cnt,
                    },
                    "candidates": [
                        {
                            "node": c.node_id,
                            "provider_id": c.provider.id,
                            "provider_label": c.display_name,
                            "model": c.model,
                            "reason": c.reason,
                            "reason_i18n": c.reason_i18n,
                        }
                        for c in candidates[:6]
                    ],
                },
            )

            last_status = 502
            last_error = "所有上游渠道均未能成功响应。"
            max_attempts = len(candidates) if auto_reroute else 1

            for idx, cand in enumerate(candidates[:max_attempts]):
                t0 = time.monotonic()
                has_client_eff, client_eff = _extract_client_explicit_effort(protocol, body)
                effective_effort = client_eff or (cand.effort if (is_virtual_auto_model(requested_model) or bool(rt_cfg.get("gateway_auto_effort", True))) else "")
                bus.emit(
                    "worker.started",
                    phase="route" if idx == 0 else "review",
                    node=cand.node_id,
                    model=cand.model,
                    effort=effective_effort,
                    summary=f"{'改道重试' if idx > 0 else '正在转发'}：{cand.display_name} · {cand.model}",
                    payload={
                        "provider_id": cand.provider.id,
                        "provider_label": cand.display_name,
                        "complexity_score": cand.complexity_score,
                        "reason": cand.reason if idx == 0 else f"自动改道第 {idx + 1} 顺位 · {cand.reason}",
                        "reason_i18n": (
                            cand.reason_i18n
                            if idx == 0
                            else {"key": "gw.reroute_reason", "attempt": idx + 1, "base": cand.reason_i18n}
                        ),
                        "i18n": {
                            "key": "gw.reroute" if idx > 0 else "gw.forward",
                            "provider": cand.display_name,
                            "model": cand.model,
                            "attempt": idx + 1,
                        },
                    },
                )

                if cand.is_cli:
                    response_started = False
                    try:
                        sys_text, msgs = _body_to_canonical_messages(protocol, body)
                        prompt = _canonical_to_prompt(sys_text, msgs)
                        adapter = create_adapter(cand.provider)
                        hints: dict[str, Any] = {}
                        if cand.effort_model_map:
                            hints["effort_model_map"] = cand.effort_model_map
                        if cand.cli_capabilities:
                            hints["cli_capabilities"] = cand.cli_capabilities
                        if hasattr(adapter, "invoke_with_usage"):
                            inv_res = adapter.invoke_with_usage(
                                prompt,
                                model=cand.model,
                                effort=effective_effort or None,
                                timeout_sec=timeout_sec,
                                capability_hints=hints,
                            )
                        else:
                            m_out, txt_out = adapter.invoke(
                                prompt,
                                model=cand.model,
                                effort=effective_effort or None,
                                timeout_sec=timeout_sec,
                            )
                            inv_res = InvokeResult(model=m_out, text=txt_out, usage=None)
                        dur_ms = int((time.monotonic() - t0) * 1000)
                        used_model = inv_res.model or cand.model
                        reply_text = inv_res.text
                        cli_usage = inv_res.usage
                        if cli_usage is None and reply_text:
                            cli_usage = TokenUsage(
                                input_tokens=max(1, len(prompt) // 4),
                                output_tokens=max(1, len(reply_text) // 4),
                                estimated=True,
                                source="cli_est",
                            )
                        if cli_usage and not cli_usage.is_empty():
                            _record_and_track(
                                cand.provider.id,
                                used_model,
                                cli_usage,
                                effort=str(effective_effort or cand.effort or ""),
                                tier=str(cand.tier or ""),
                            )
                        if stream:
                            chunks = _format_text_as_protocol_sse(protocol, model=used_model, text=reply_text, response_endpoint=endpoint, usage=cli_usage)
                        if stream and not (protocol == "gemini" and not alt_sse):
                            response_started = True
                            self.send_response(200)
                            self._send_cors_headers()
                            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                            if usage_tracker is not None:
                                usage_tracker["started"] = True
                            self.send_header("Cache-Control", "no-cache")
                            self.send_header("Connection", "close")
                            self.close_connection = True
                            self.end_headers()
                            for ch in chunks:
                                if usage_tracker is not None:
                                    usage_tracker["out_bytes"] = int(usage_tracker.get("out_bytes") or 0) + len(ch)
                                self.wfile.write(ch)
                                self.wfile.flush()
                        else:
                            resp_obj = _format_text_as_protocol_json(protocol, model=used_model, text=reply_text, response_endpoint=endpoint, usage=cli_usage)
                            response_started = True
                            self._send_json(200, [resp_obj] if (protocol == "gemini" and stream) else resp_obj)
                        gw.cooldown_book.record_success(cand.provider.id, cand.model)
                        ev_done_payload: dict[str, Any] = {
                            "duration_ms": dur_ms,
                            "response": reply_text[:1200],
                            "status_code": 200,
                            "i18n": {"key": "gw.worker_done", "provider": cand.display_name, "model": used_model, "ms": dur_ms},
                        }
                        if cli_usage and not cli_usage.is_empty():
                            ev_done_payload["usage"] = cli_usage.to_dict()
                        bus.emit(
                            "worker.completed",
                            phase="verify",
                            node=cand.node_id,
                            model=used_model,
                            effort=effective_effort,
                            summary=f"{cand.display_name} · {used_model} 已响应（{dur_ms}ms）",
                            payload=ev_done_payload,
                        )
                        bus.emit(
                            "run.completed",
                            phase="verify",
                            node="hub",
                            model=used_model,
                            effort=effective_effort,
                            summary=f"网关转发完成：{cand.display_name} · {used_model}",
                            payload={"i18n": {"key": "gw.done", "provider": cand.display_name, "model": used_model}},
                        )
                        return
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError) as disc_exc:
                        if response_started:
                            dur_ms = int((time.monotonic() - t0) * 1000)
                            bus.emit(
                                "worker.completed",
                                phase="verify",
                                node=cand.node_id,
                                model=cand.model,
                                summary="客户端已断开连接",
                                payload={"duration_ms": dur_ms, "i18n": {"key": "gw.client_closed"}},
                            )
                            bus.emit("run.completed", phase="verify", node="hub", model=cand.model, summary="客户端已断开连接", payload={"i18n": {"key": "gw.client_closed"}})
                            return
                        dur_ms = int((time.monotonic() - t0) * 1000)
                        err_msg = redact_secrets(str(disc_exc))
                        last_status = 502
                        last_error = err_msg
                        gw.cooldown_book.record_failure(cand.provider.id, cand.model, status=502, category="cli_error")
                        bus.emit(
                            "worker.failed",
                            phase="review",
                            node=cand.node_id,
                            model=cand.model,
                            summary=f"{cand.display_name} 桥接失败：{err_msg[:140]}",
                            payload={"duration_ms": dur_ms, "error_tag": "CLI_ERROR", "i18n": {"key": "gw.cli_fail", "provider": cand.display_name, "detail": err_msg[:140]}},
                        )
                        continue
                    except Exception as exc:
                        dur_ms = int((time.monotonic() - t0) * 1000)
                        err_msg = redact_secrets(str(exc))
                        last_status = 502
                        last_error = err_msg
                        gw.cooldown_book.record_failure(cand.provider.id, cand.model, status=502, category="cli_error")
                        bus.emit(
                            "worker.failed",
                            phase="review",
                            node=cand.node_id,
                            model=cand.model,
                            summary=f"{cand.display_name} 桥接失败：{err_msg[:140]}",
                            payload={"duration_ms": dur_ms, "error_tag": "CLI_ERROR", "i18n": {"key": "gw.cli_fail", "provider": cand.display_name, "detail": err_msg[:140]}},
                        )
                        continue

                # HTTP Upstream Request (native pass-through or cross-protocol translation)
                conn: http.client.HTTPConnection | None = None
                up_resp: http.client.HTTPResponse | None = None
                response_started = False
                sse_tap: BoundedSSETap | None = None
                xlat: CrossProtocolStreamTranslator | None = None
                applied_effort = ""
                try:
                    rel_path, up_headers, up_payload, is_native, auto_injected, applied_effort = _build_upstream_request(
                        candidate=cand,
                        in_protocol=protocol,
                        in_endpoint=endpoint,
                        in_body=body,
                        stream=stream,
                        alt_sse=alt_sse,
                        inbound_headers=inbound_headers,
                        routing_cfg=rt_cfg,
                        requested_model=requested_model,
                        registry=reg,
                        thought_cache=gw.thought_sig_cache,
                        response_store=gw.response_state_store,
                    )
                    in_proto_id = canonical_protocol_id(protocol, endpoint)
                    up_proto_id = canonical_protocol_id(cand.provider.kind, wire_api=cand.provider.wire_api)
                    body_bytes = json.dumps(up_payload, ensure_ascii=False).encode("utf-8")
                    # Use independent TTFB timeout for TCP connect + headers + first meaningful byte
                    conn, up_resp = _open_upstream_http(
                        cand.provider.base_url,
                        rel_path,
                        headers=up_headers,
                        body_bytes=body_bytes,
                        timeout_sec=ttfb_timeout_sec,
                    )
                    status = int(up_resp.status)
                    prefetched_err_body: str | None = None
                    upstream_redactor = StreamSecretRedactor(_collect_upstream_secrets(up_headers))

                    # Pre-header-commit single retry if upstream 400 rejects an auto-injected or newer field
                    if status == 400 and (auto_injected or "max_completion_tokens" in up_payload):
                        raw_err_400 = up_resp.read(4096).decode("utf-8", errors="replace")
                        prefetched_err_body = raw_err_400
                        try:
                            err_json_400 = json.loads(raw_err_400) if raw_err_400.strip() else None
                        except ValueError:
                            err_json_400 = None
                        stripped_any = False
                        if "stream_options" in auto_injected and is_param_rejection_400(
                            400, err_json_400, raw_err_400, ("stream_options", "include_usage")
                        ):
                            up_payload.pop("stream_options", None)
                            auto_injected.discard("stream_options")
                            record_negative_capability(cand.provider.id, cand.model, "stream_options", base_url=cand.provider.base_url)
                            stripped_any = True
                        if "prompt_cache_key" in auto_injected and is_param_rejection_400(
                            400, err_json_400, raw_err_400, ("prompt_cache_key",)
                        ):
                            up_payload.pop("prompt_cache_key", None)
                            auto_injected.discard("prompt_cache_key")
                            stripped_any = True
                        if "thinking" in auto_injected and is_param_rejection_400(
                            400,
                            err_json_400,
                            raw_err_400,
                            ("reasoning", "reasoning_effort", "thinking", "thinkingConfig", "thinkingLevel", "thinkingBudget", "budget_tokens"),
                        ):
                            up_payload.pop("reasoning", None)
                            up_payload.pop("reasoning_effort", None)
                            up_payload.pop("thinking", None)
                            if isinstance(up_payload.get("generationConfig"), dict):
                                up_payload["generationConfig"].pop("thinkingConfig", None)
                                if not up_payload["generationConfig"]:
                                    up_payload.pop("generationConfig", None)
                            auto_injected.discard("thinking")
                            applied_effort = ""
                            record_negative_capability(cand.provider.id, cand.model, "thinking", base_url=cand.provider.base_url)
                            stripped_any = True
                        if maybe_downgrade_max_completion_tokens(up_payload, raw_err_400):
                            stripped_any = True
                        if stripped_any:
                            prefetched_err_body = None
                            try:
                                up_resp.close()
                                conn.close()
                            except Exception:
                                pass
                            body_bytes = json.dumps(up_payload, ensure_ascii=False).encode("utf-8")
                            conn, up_resp = _open_upstream_http(
                                cand.provider.base_url,
                                rel_path,
                                headers=up_headers,
                                body_bytes=body_bytes,
                                timeout_sec=ttfb_timeout_sec,
                            )
                            status = int(up_resp.status)

                    if 200 <= status < 300:
                        if stream:
                            gemini_json_stream = bool(not is_native and protocol == "gemini" and not alt_sse)
                            ct = (
                                (up_resp.getheader("Content-Type") or "text/event-stream; charset=utf-8")
                                if is_native
                                else ("application/json; charset=utf-8" if gemini_json_stream else "text/event-stream; charset=utf-8")
                            )
                            ce = str(up_resp.getheader("Content-Encoding") or "").strip().lower()
                            is_compressed = bool(ce and ce != "identity")
                            tap_proto = (
                                "anthropic"
                                if cand.provider.kind == "anthropic_compat"
                                else ("gemini" if cand.provider.kind == "gemini_api" else "openai")
                            )
                            sse_tap = None if (is_compressed or not is_native) else BoundedSSETap(tap_proto)
                            xlat = (
                                None
                                if is_native
                                else CrossProtocolStreamTranslator(
                                    upstream_proto=up_proto_id,
                                    client_proto=in_proto_id,
                                    model=cand.model,
                                    thought_cache=gw.thought_sig_cache,
                                )
                            )
                            read_chunk = getattr(up_resp, "read1", up_resp.read)

                            # First-Byte Commit Gate: inspect initial bytes under TTFB timeout BEFORE committing HTTP 200!
                            pre_chunks: list[bytes] = []
                            pre_raw = bytearray()
                            pre_eof = False
                            pre_sse_err: str | None = None
                            commit_gate_start = time.monotonic()
                            while True:
                                if (time.monotonic() - commit_gate_start) >= float(ttfb_timeout_sec):
                                    raise TimeoutError(f"TTFB 首包提交门禁超时（>{ttfb_timeout_sec}s，上游仅发送心跳无有效正文）")
                                chunk = read_chunk(4096)
                                if not chunk:
                                    pre_eof = True
                                    break
                                pre_chunks.append(chunk)
                                pre_raw.extend(chunk)
                                if is_compressed:
                                    break
                                pre_sse_err = detect_retryable_sse_error(bytes(pre_raw))
                                if pre_sse_err is not None:
                                    break
                                if has_meaningful_sse_payload(bytes(pre_raw)) or len(pre_raw) >= 65536:
                                    break

                            if not pre_raw:
                                dur_ms = int((time.monotonic() - t0) * 1000)
                                last_status = 502
                                last_error = f"{cand.display_name} 返回空流（HTTP {status} · 0 字节）"
                                gw.cooldown_book.record_failure(cand.provider.id, cand.model, status=502, category="empty_stream")
                                bus.emit(
                                    "worker.failed",
                                    phase="review",
                                    node=cand.node_id,
                                    model=cand.model,
                                    summary=f"{cand.display_name} 返回空流，自动改道",
                                    payload={"duration_ms": dur_ms, "error_tag": "EMPTY_STREAM", "status_code": status},
                                )
                                continue

                            if pre_sse_err is not None:
                                dur_ms = int((time.monotonic() - t0) * 1000)
                                safe_sse_err = redact_secrets(pre_sse_err)[:160]
                                last_status = 502
                                last_error = f"{cand.display_name} 流首帧错误: {safe_sse_err}"
                                gw.cooldown_book.record_failure(cand.provider.id, cand.model, status=503, category="sse_error")
                                bus.emit(
                                    "worker.failed",
                                    phase="review",
                                    node=cand.node_id,
                                    model=cand.model,
                                    summary=f"{cand.display_name} 流首帧异常，自动改道：{safe_sse_err[:100]}",
                                    payload={"duration_ms": dur_ms, "error_tag": "SSE_ERR", "status_code": status},
                                )
                                continue

                            # First meaningful payload verified: expand socket timeout for full long-stream transfer
                            if conn is not None and getattr(conn, "sock", None) is not None:
                                try:
                                    conn.sock.settimeout(timeout_sec)
                                except OSError:
                                    pass

                            response_started = True
                            self.send_response(200 if not is_native else status)
                            self._send_cors_headers()
                            self.send_header("Content-Type", ct)
                            if is_native and is_compressed:
                                self.send_header("Content-Encoding", ce)
                            if usage_tracker is not None:
                                usage_tracker["started"] = True
                            self.send_header("Cache-Control", "no-cache")
                            self.send_header("Connection", "close")
                            self.close_connection = True
                            self.end_headers()
                            total_bytes = 0
                            gem_arr_opened = False

                            def _write_out_bytes(out_part: bytes) -> None:
                                nonlocal total_bytes, gem_arr_opened
                                if not out_part:
                                    return
                                if gemini_json_stream:
                                    for ln in out_part.decode("utf-8", errors="replace").splitlines():
                                        s_ln = ln.strip()
                                        if s_ln.startswith("data:"):
                                            j_payload = s_ln[5:].strip()
                                            if j_payload and j_payload != "[DONE]":
                                                prefix = b"[" if not gem_arr_opened else b","
                                                gem_arr_opened = True
                                                piece = prefix + j_payload.encode("utf-8")
                                                total_bytes += len(piece)
                                                if usage_tracker is not None:
                                                    usage_tracker["out_bytes"] = int(usage_tracker.get("out_bytes") or 0) + len(piece)
                                                self.wfile.write(piece)
                                                self.wfile.flush()
                                    return
                                total_bytes += len(out_part)
                                if usage_tracker is not None:
                                    usage_tracker["out_bytes"] = int(usage_tracker.get("out_bytes") or 0) + len(out_part)
                                if sse_tap is not None:
                                    sse_tap.feed(out_part)
                                self.wfile.write(out_part)
                                self.wfile.flush()

                            def _emit_stream_chunk(raw_part: bytes) -> None:
                                out_part = raw_part if is_compressed else upstream_redactor.feed(raw_part)
                                if not out_part:
                                    return
                                if xlat is not None:
                                    for frame in xlat.feed(out_part):
                                        _write_out_bytes(frame)
                                else:
                                    _write_out_bytes(out_part)

                            for pre_ch in pre_chunks:
                                _emit_stream_chunk(pre_ch)
                            if not pre_eof:
                                while True:
                                    chunk = read_chunk(4096)
                                    if not chunk:
                                        break
                                    _emit_stream_chunk(chunk)
                            if not is_compressed:
                                tail_part = upstream_redactor.flush()
                                if tail_part:
                                    if xlat is not None:
                                        for frame in xlat.feed(tail_part):
                                            _write_out_bytes(frame)
                                    else:
                                        _write_out_bytes(tail_part)
                            if xlat is not None:
                                for frame in xlat.flush():
                                    _write_out_bytes(frame)
                                if gemini_json_stream:
                                    closing = b"]" if gem_arr_opened else b"[]"
                                    total_bytes += len(closing)
                                    self.wfile.write(closing)
                                    self.wfile.flush()
                                if in_proto_id == "openai_responses":
                                    try:
                                        creq = decode_request(in_proto_id, body, model=cand.model, stream=True, response_store=gw.response_state_store)
                                        gw.response_state_store.save(xlat.response_id, creq.messages + [xlat.build_assistant_message()])
                                    except Exception:
                                        pass

                            gw.cooldown_book.record_success(cand.provider.id, cand.model)
                            dur_ms = int((time.monotonic() - t0) * 1000)
                            if xlat is not None:
                                stream_usage = xlat.finalize_usage(fallback_input_tokens=est_in_tokens)
                            elif sse_tap is not None:
                                stream_usage = sse_tap.finalize(fallback_input_tokens=est_in_tokens)
                            elif total_bytes > 0 or est_in_tokens > 0:
                                stream_usage = TokenUsage(
                                    input_tokens=est_in_tokens,
                                    output_tokens=max(1, total_bytes // 6),
                                    estimated=True,
                                    source=f"{tap_proto}_compressed_est",
                                )
                            else:
                                stream_usage = None
                            if stream_usage and not stream_usage.is_empty():
                                _record_and_track(
                                    cand.provider.id,
                                    cand.model,
                                    stream_usage,
                                    effort=str(applied_effort or cand.effort or ""),
                                    tier=str(cand.tier or ""),
                                )
                            ev_stream_payload: dict[str, Any] = {
                                "duration_ms": dur_ms,
                                "status_code": status,
                                "bytes": total_bytes,
                                "i18n": {"key": "gw.stream_done", "provider": cand.display_name, "ms": dur_ms, "bytes": total_bytes},
                            }
                            if stream_usage and not stream_usage.is_empty():
                                ev_stream_payload["usage"] = stream_usage.to_dict()
                            bus.emit(
                                "worker.completed",
                                phase="verify",
                                node=cand.node_id,
                                model=cand.model,
                                effort=applied_effort,
                                summary=f"{cand.display_name} {'流式透传' if is_native else '跨协议流式转码'}完成（{dur_ms}ms · {total_bytes}B）",
                                payload=ev_stream_payload,
                            )
                            bus.emit(
                                "run.completed",
                                phase="verify",
                                node="hub",
                                model=cand.model,
                                effort=applied_effort,
                                summary=f"网关流式响应完成：{cand.display_name} · {cand.model}",
                                payload={"i18n": {"key": "gw.done", "provider": cand.display_name, "model": cand.model}},
                            )
                            return

                        # Expand socket timeout before reading full non-streaming body
                        if conn is not None and getattr(conn, "sock", None) is not None:
                            try:
                                conn.sock.settimeout(timeout_sec)
                            except OSError:
                                pass
                        raw_up = up_resp.read(_MAX_REQUEST_BYTES)
                        if not raw_up:
                            dur_ms = int((time.monotonic() - t0) * 1000)
                            last_status = 502
                            last_error = f"{cand.display_name} 返回空响应体（HTTP {status} · 0 字节）"
                            gw.cooldown_book.record_failure(cand.provider.id, cand.model, status=502, category="empty_body")
                            bus.emit(
                                "worker.failed",
                                phase="review",
                                node=cand.node_id,
                                model=cand.model,
                                summary=f"{cand.display_name} 返回空响应，自动改道",
                                payload={"duration_ms": dur_ms, "error_tag": "EMPTY_BODY", "status_code": status},
                            )
                            continue
                        up_ce = str(up_resp.getheader("Content-Encoding") or "").strip().lower()
                        if up_ce == "gzip" and raw_up[:2] == b"\x1f\x8b":
                            try:
                                raw_up = gzip.decompress(raw_up)
                            except Exception:
                                pass
                        elif up_ce == "deflate" and raw_up:
                            try:
                                raw_up = zlib.decompress(raw_up)
                            except Exception:
                                try:
                                    raw_up = zlib.decompress(raw_up, -zlib.MAX_WBITS)
                                except Exception:
                                    pass
                        if upstream_redactor.active:
                            raw_up = upstream_redactor.feed(raw_up) + upstream_redactor.flush()
                        dur_ms = int((time.monotonic() - t0) * 1000)
                        up_proto = (
                            "anthropic"
                            if cand.provider.kind == "anthropic_compat"
                            else ("gemini" if cand.provider.kind == "gemini_api" else "openai")
                        )
                        up_json_parsed: Any = None
                        try:
                            up_json_parsed = json.loads(raw_up.decode("utf-8", errors="replace"))
                        except Exception:
                            up_json_parsed = None
                        http_usage = extract_usage_from_json(up_json_parsed, up_proto)
                        if is_native:
                            ct = up_resp.getheader("Content-Type") or "application/json; charset=utf-8"
                            preview = _extract_text_from_upstream_json(cand.provider.kind, up_json_parsed)[:1000] if isinstance(up_json_parsed, dict) else ""
                            if http_usage is None and (raw_up or est_in_tokens > 0):
                                http_usage = TokenUsage(input_tokens=est_in_tokens, output_tokens=max(1, len(raw_up) // 6), estimated=True, source=f"{up_proto}_est")
                            if http_usage and not http_usage.is_empty():
                                _record_and_track(
                                    cand.provider.id,
                                    cand.model,
                                    http_usage,
                                    effort=str(applied_effort or cand.effort or ""),
                                    tier=str(cand.tier or ""),
                                )
                            response_started = True
                            self.send_response(status)
                            self._send_cors_headers()
                            self.send_header("Content-Type", ct)
                            self.send_header("Content-Length", str(len(raw_up)))
                            self.send_header("Cache-Control", "no-store")
                            self.end_headers()
                            self.wfile.write(raw_up)
                        else:
                            canon_resp = decode_response(
                                up_proto_id,
                                up_json_parsed if isinstance(up_json_parsed, dict) else {},
                                fallback_model=cand.model,
                                usage=http_usage,
                                thought_cache=gw.thought_sig_cache,
                            )
                            reply_text = "".join(b.text for b in canon_resp.blocks if b.kind == "text")
                            preview = reply_text[:1000]
                            if http_usage is None and (reply_text or raw_up or est_in_tokens > 0):
                                est_out_tok = max(1, len(reply_text) // 4) if reply_text else max(1, len(raw_up) // 6)
                                http_usage = TokenUsage(input_tokens=est_in_tokens, output_tokens=est_out_tok, estimated=True, source=f"{up_proto}_est")
                                canon_resp.usage = http_usage
                            if http_usage and not http_usage.is_empty():
                                _record_and_track(
                                    cand.provider.id,
                                    cand.model,
                                    http_usage,
                                    effort=str(applied_effort or cand.effort or ""),
                                    tier=str(cand.tier or ""),
                                )
                            translated = encode_response(canon_resp, in_proto_id)
                            if in_proto_id == "openai_responses":
                                try:
                                    from dual_ai.gateway_translate import CanonicalMessage

                                    creq = decode_request(in_proto_id, body, model=cand.model, stream=False, response_store=gw.response_state_store)
                                    gw.response_state_store.save(
                                        str(translated.get("id") or canon_resp.response_id),
                                        creq.messages + [CanonicalMessage(role="assistant", blocks=list(canon_resp.blocks))],
                                    )
                                except Exception:
                                    pass
                            response_started = True
                            self._send_json(200, translated)

                        gw.cooldown_book.record_success(cand.provider.id, cand.model)
                        ev_http_payload: dict[str, Any] = {
                            "duration_ms": dur_ms,
                            "status_code": status,
                            "response": preview,
                            "i18n": {"key": "gw.worker_done", "provider": cand.display_name, "model": cand.model, "ms": dur_ms},
                        }
                        if http_usage and not http_usage.is_empty():
                            ev_http_payload["usage"] = http_usage.to_dict()
                        bus.emit(
                            "worker.completed",
                            phase="verify",
                            node=cand.node_id,
                            model=cand.model,
                            effort=applied_effort,
                            summary=f"{cand.display_name} · {cand.model} 响应成功（HTTP {status} · {dur_ms}ms）",
                            payload=ev_http_payload,
                        )
                        bus.emit(
                            "run.completed",
                            phase="verify",
                            node="hub",
                            model=cand.model,
                            effort=applied_effort,
                            summary=f"网关转发完成：{cand.display_name} · {cand.model}",
                            payload={"i18n": {"key": "gw.done", "provider": cand.display_name, "model": cand.model}},
                        )
                        return

                    # Non-2xx upstream status
                    err_body = (
                        prefetched_err_body
                        if prefetched_err_body is not None
                        else up_resp.read(4096).decode("utf-8", errors="replace")
                    )
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    retryable_400, cat_400 = classify_http_400_retryable(status, err_body)
                    retry_after_hdr = up_resp.getheader("Retry-After")
                    err_tag = f"HTTP {status}" + (" 限流" if status == 429 else (f" {cat_400}" if retryable_400 else ""))
                    safe_err = redact_secrets(err_body.strip())[:180] or err_tag
                    last_status = status
                    last_error = f"{cand.display_name} 返回 {err_tag}: {safe_err}"
                    is_5xx = 500 <= status <= 599
                    should_cooldown = (status in _RETRYABLE_STATUSES) or is_5xx or (status in (401, 403, 404)) or retryable_400
                    if should_cooldown:
                        gw.cooldown_book.record_failure(
                            cand.provider.id,
                            cand.model,
                            status=status,
                            category=cat_400,
                            retry_after_header=retry_after_hdr,
                        )
                    bus.emit(
                        "worker.failed",
                        phase="review",
                        node=cand.node_id,
                        model=cand.model,
                        summary=f"{cand.display_name} 失败（{err_tag}）",
                        payload={
                            "duration_ms": dur_ms,
                            "error_tag": err_tag,
                            "status_code": status,
                            "i18n": {"key": "gw.http_fail", "provider": cand.display_name, "status": status},
                        },
                    )
                    if (
                        status not in _RETRYABLE_STATUSES
                        and not is_5xx
                        and not retryable_400
                        and not (status in (401, 403, 404) and idx + 1 < max_attempts)
                    ):
                        break
                except CapabilityRejectionError as cap_exc:
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    last_status = cap_exc.status_code
                    last_error = str(cap_exc)
                    bus.emit(
                        "worker.failed",
                        phase="review",
                        node=cand.node_id,
                        model=cand.model,
                        summary=f"{cand.display_name} 能力不匹配，拒绝静默降级：{last_error[:120]}",
                        payload={"duration_ms": dur_ms, "error_tag": "CAPABILITY_MISMATCH", "feature": cap_exc.feature},
                    )
                    continue
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError) as io_exc:
                    if response_started:
                        # Client disconnected mid-stream: immediately terminate upstream connection & record partial usage!
                        partial_usage = None
                        if sse_tap is not None:
                            partial_usage = sse_tap.finalize(fallback_input_tokens=est_in_tokens)
                        elif xlat is not None:
                            partial_usage = xlat.finalize_usage(fallback_input_tokens=est_in_tokens)
                        if partial_usage and not partial_usage.is_empty():
                            _record_and_track(
                                cand.provider.id,
                                cand.model,
                                partial_usage,
                                effort=str(applied_effort or cand.effort or ""),
                                tier=str(cand.tier or ""),
                            )
                        if up_resp is not None:
                            try:
                                up_resp.close()
                            except Exception:
                                pass
                        if conn is not None:
                            try:
                                conn.close()
                            except Exception:
                                pass
                            conn = None
                        dur_ms = int((time.monotonic() - t0) * 1000)
                        bus.emit(
                            "worker.completed",
                            phase="verify",
                            node=cand.node_id,
                            model=cand.model,
                            summary="客户端已断开流式连接",
                            payload={"duration_ms": dur_ms, "i18n": {"key": "gw.client_closed"}},
                        )
                        bus.emit(
                            "run.completed",
                            phase="verify",
                            node="hub",
                            model=cand.model,
                            summary="客户端已断开流式连接",
                            payload={"i18n": {"key": "gw.client_closed"}},
                        )
                        return
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    is_ttfb_to = isinstance(io_exc, (TimeoutError, socket.timeout))
                    last_status = 504 if is_ttfb_to else 502
                    last_error = redact_secrets(str(io_exc))
                    gw.cooldown_book.record_failure(
                        cand.provider.id,
                        cand.model,
                        status=last_status,
                        category="ttfb_timeout" if is_ttfb_to else "net_err",
                    )
                    bus.emit(
                        "worker.failed",
                        phase="review",
                        node=cand.node_id,
                        model=cand.model,
                        summary=f"{cand.display_name} {'首字节超时' if is_ttfb_to else '连接异常'}：{last_error[:140]}",
                        payload={"duration_ms": dur_ms, "error_tag": "TTFB_TIMEOUT" if is_ttfb_to else "NET_ERR", "i18n": {"key": "gw.net_err", "provider": cand.display_name, "detail": last_error[:140]}},
                    )
                except Exception as exc:
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    last_status = 502
                    last_error = redact_secrets(str(exc))
                    if not response_started:
                        gw.cooldown_book.record_failure(cand.provider.id, cand.model, status=502, category="net_err")
                    bus.emit(
                        "worker.failed",
                        phase="review",
                        node=cand.node_id,
                        model=cand.model,
                        summary=f"{cand.display_name} 连接异常：{last_error[:140]}",
                        payload={"duration_ms": dur_ms, "error_tag": "NET_ERR", "i18n": {"key": "gw.net_err", "provider": cand.display_name, "detail": last_error[:140]}},
                    )
                    if response_started:
                        bus.emit(
                            "run.error",
                            phase="verify",
                            node="hub",
                            model=cand.model,
                            summary=f"流式响应中途异常终止：{last_error[:140]}",
                            payload={"error_tag": "STREAM_ERR"},
                        )
                        return
                finally:
                    if up_resp is not None:
                        try:
                            up_resp.close()
                        except Exception:
                            pass
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass

            bus.emit("run.error", phase="verify", node="hub", summary=last_error[:200], payload={"i18n": {"key": "gw.all_failed", "detail": last_error[:160]}})
            self._send_json(last_status, _format_error_envelope(protocol, last_status, last_error))

    return GatewayHandler


def _stop_gateway_daemon_unlocked() -> dict[str, Any]:
    st = read_gateway_state()
    if not st:
        return {"ok": True, "stopped": False, "message": "本地代理网关未运行。"}
    host = str(st.get("host") or "127.0.0.1")
    port = int(st.get("port") or DEFAULT_GATEWAY_PORT)
    ctrl_tok = str(st.get("control_token") or "")
    stopped = False
    if host in ("127.0.0.1", "localhost") and ctrl_tok:
        conn = http.client.HTTPConnection(host, port, timeout=1.0)
        try:
            conn.request(
                "POST",
                "/__dual_ai__/shutdown",
                body=b"{}",
                headers={"Host": f"{host}:{port}", "X-DualAI-Control-Token": ctrl_tok, "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            resp.read(256)
            stopped = 200 <= resp.status < 300
        except Exception:
            stopped = False
        finally:
            conn.close()
    # Wait briefly for port release
    if stopped:
        for _ in range(15):
            if probe_gateway_health(host, port, timeout_sec=0.1) is None:
                break
            time.sleep(0.08)
    try:
        if probe_gateway_health(host, port, timeout_sec=0.1) is None:
            get_gateway_state_path().unlink(missing_ok=True)
    except OSError:
        pass
    return {"ok": True, "stopped": stopped, "host": host, "port": port}


def stop_gateway_daemon() -> dict[str, Any]:
    """Gracefully stop a running Dual AI local proxy gateway daemon via its authenticated loopback control endpoint."""
    with cross_process_lock(_gateway_lock_path(), timeout_sec=5.0):
        return _stop_gateway_daemon_unlocked()


def ensure_gateway_running(*, force: bool = False, wait_ready_sec: float = 2.0) -> dict[str, Any]:
    """Ensure the loopback proxy gateway is running if enabled (or forced), spawning a detached background daemon."""
    with cross_process_lock(_gateway_lock_path(), timeout_sec=5.0):
        cfg = load_config()
        gw_cfg = cfg.get("gateway") or default_gateway_config()
        if not force and not bool(gw_cfg.get("enabled", True)):
            return get_gateway_runtime_status(cfg=cfg)

        host = str(gw_cfg.get("host") or "127.0.0.1")
        port = int(gw_cfg.get("port") or DEFAULT_GATEWAY_PORT)
        health = probe_gateway_health(host, port)
        if health is not None:
            return get_gateway_runtime_status(cfg=cfg, health=health)

        # Check if an older gateway is running on a different port; stop it first on restart/port-change
        st = read_gateway_state()
        if st and int(st.get("port") or 0) != port:
            _stop_gateway_daemon_unlocked()

        env = os.environ.copy()
        src_dir = str(Path(__file__).resolve().parent.parent)
        existing_pp = env.get("PYTHONPATH", "")
        if src_dir not in existing_pp.split(os.pathsep):
            env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing_pp}" if existing_pp else src_dir
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        cmd = [sys.executable, "-B", "-X", "utf8", "-m", "dual_ai", "gateway", "serve", "--host", host, "--port", str(port), "--quiet"]
        popen_kwargs: dict[str, Any] = {
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            base_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
            )
            # Detach from short-lived IDE tool/hook Windows Job Objects (`KILL_ON_JOB_CLOSE`) when permitted
            breakaway_flags = base_flags | 0x01000000 | 0x00000008  # CREATE_BREAKAWAY_FROM_JOB | DETACHED_PROCESS
            popen_kwargs["creationflags"] = breakaway_flags
        else:
            base_flags = 0
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
        except OSError as exc:
            if os.name == "nt" and base_flags:
                popen_kwargs["creationflags"] = base_flags
                try:
                    proc = subprocess.Popen(cmd, **popen_kwargs)
                except Exception as exc2:
                    status = get_gateway_runtime_status(cfg=cfg)
                    status["error"] = f"启动本地网关失败：{exc2}"
                    return status
            else:
                status = get_gateway_runtime_status(cfg=cfg)
                status["error"] = f"启动本地网关失败：{exc}"
                return status
        except Exception as exc:
            status = get_gateway_runtime_status(cfg=cfg)
            status["error"] = f"启动本地网关失败：{exc}"
            return status

        deadline = time.monotonic() + max(4.5, wait_ready_sec)
        while time.monotonic() < deadline:
            health = probe_gateway_health(host, port, timeout_sec=0.15)
            if health is not None:
                try:
                    from dual_ai.installer import write_gateway_endpoint_files

                    write_gateway_endpoint_files(host=host, port=port)
                except Exception:
                    pass
                return get_gateway_runtime_status(cfg=cfg, health=health)
            if proc.poll() is not None:
                break
            time.sleep(0.08)

        status = get_gateway_runtime_status(cfg=cfg)
        status["error"] = f"端口 {port} 启动超时或已被其他程序占用，请在设置中更换端口。"
        return status


_LINKAGE_CACHE_LOCK = threading.Lock()
_LINKAGE_CACHE: dict[str, Any] = {"ts": 0.0, "port": 0, "codex": {}, "antigravity": {}}


def invalidate_linkage_cache() -> None:
    with _LINKAGE_CACHE_LOCK:
        _LINKAGE_CACHE["ts"] = 0.0
        _LINKAGE_CACHE["codex"] = {}
        _LINKAGE_CACHE["antigravity"] = {}


def _get_cached_linkage_info(active_port: int, *, probe_live: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    now = time.monotonic()
    with _LINKAGE_CACHE_LOCK:
        if _LINKAGE_CACHE["ts"] > 0 and _LINKAGE_CACHE["port"] == active_port and (now - _LINKAGE_CACHE["ts"]) < 20.0:
            return dict(_LINKAGE_CACHE["codex"]), dict(_LINKAGE_CACHE["antigravity"])
    if not probe_live:
        return {}, {}
    codex_link: dict[str, Any] = {}
    agy_link: dict[str, Any] = {}
    try:
        from dual_ai.codex_watcher import get_codex_linkage_status

        codex_link = get_codex_linkage_status(gateway_port=active_port)
    except Exception:
        codex_link = {}
    try:
        from dual_ai.antigravity_watcher import get_antigravity_usage_status

        agy_link = get_antigravity_usage_status()
    except Exception:
        agy_link = {}
    with _LINKAGE_CACHE_LOCK:
        _LINKAGE_CACHE["ts"] = time.monotonic()
        _LINKAGE_CACHE["port"] = active_port
        _LINKAGE_CACHE["codex"] = dict(codex_link)
        _LINKAGE_CACHE["antigravity"] = dict(agy_link)
    return codex_link, agy_link


def get_gateway_runtime_status(
    *,
    cfg: dict[str, Any] | None = None,
    health: dict[str, Any] | None = None,
    probe_live: bool = True,
) -> dict[str, Any]:
    """Return unified runtime state (gateway + everyday chat hooks + routing/registry) for all UIs."""
    conf = cfg if cfg is not None else load_config()
    gw_cfg = dict(conf.get("gateway") or default_gateway_config())
    sync_cfg = dict(conf.get("sync") or default_sync_config())
    routing_cfg = dict(conf.get("routing") or default_routing_config())
    host = str(gw_cfg.get("host") or "127.0.0.1")
    port = int(gw_cfg.get("port") or DEFAULT_GATEWAY_PORT)
    if health is not None:
        live_health = health
    elif probe_live:
        live_health = probe_gateway_health(host, port, timeout_sec=0.18)
    else:
        live_health = None
    running = live_health is not None
    active_port = int((live_health or {}).get("port") or port)
    active_host = str((live_health or {}).get("host") or host)
    codex_link, agy_link = _get_cached_linkage_info(active_port, probe_live=probe_live)
    return {
        "gateway": {
            "enabled": bool(gw_cfg.get("enabled", True)),
            "running": running,
            "host": active_host,
            "port": active_port,
            "configured_port": port,
            "addr": f"{active_host}:{active_port}",
            "pid": int((live_health or {}).get("pid") or 0),
            "requests_served": int((live_health or {}).get("requests_served") or 0),
            "require_auth": bool(gw_cfg.get("require_auth", False)),
            "has_auth_token": bool(get_gateway_auth_token()),
            "auth_hint": get_gateway_auth_hint(),
            "allow_cli_bridge": bool(gw_cfg.get("allow_cli_bridge", True)),
            "auto_reroute": bool(gw_cfg.get("auto_reroute", True)),
            "default_model": str(gw_cfg.get("default_model") or ""),
            "timeout_sec": int(gw_cfg.get("timeout_sec") or 180),
            "endpoints": {
                "openai": f"http://{active_host}:{active_port}/v1",
                "gemini": f"http://{active_host}:{active_port}/v1beta",
                "anthropic": f"http://{active_host}:{active_port}",
                "health": f"http://{active_host}:{active_port}/health",
            },
        },
        "sync": sync_cfg,
        "routing": routing_cfg,
        "registry": build_registry_summary(conf),
        "hooks_installed": is_antigravity_hooks_installed(),
        "codex_linkage": codex_link,
        "antigravity_linkage": agy_link,
    }


def apply_runtime_settings(payload: dict[str, Any]) -> dict[str, Any]:
    """Persist gateway, sync & routing preferences and apply gateway lifecycle changes only when needed."""
    if not isinstance(payload, dict):
        raise ValueError("设置参数必须是 JSON 对象。")
    prev_cfg = load_config()
    prev_gw = prev_cfg.get("gateway") or default_gateway_config()
    old_port = int(prev_gw.get("port") or DEFAULT_GATEWAY_PORT)

    gw_patch = payload.get("gateway") if isinstance(payload.get("gateway"), dict) else None
    sync_patch = payload.get("sync") if isinstance(payload.get("sync"), dict) else None
    routing_patch = payload.get("routing") if isinstance(payload.get("routing"), dict) else None
    saved = update_runtime_config(gateway_patch=gw_patch, sync_patch=sync_patch, routing_patch=routing_patch)

    new_gw = saved["gateway"]
    new_enabled = bool(new_gw.get("enabled", True))
    new_port = int(new_gw.get("port") or DEFAULT_GATEWAY_PORT)
    if bool(new_gw.get("require_auth", False)) and not get_gateway_auth_token():
        generate_gateway_auth_token()

    err_msg = ""
    if gw_patch is not None:
        if not new_enabled:
            stop_gateway_daemon()
        else:
            if new_port != old_port:
                stop_gateway_daemon()
            rt = ensure_gateway_running(force=True)
            if rt.get("error"):
                err_msg = str(rt["error"])

    runtime = get_gateway_runtime_status()
    out: dict[str, Any] = {"ok": not bool(err_msg), "runtime": runtime, "revision": saved["revision"]}
    if err_msg:
        out["error"] = err_msg
    return out


def run_gateway_action(action: str) -> dict[str, Any]:
    """Execute one lifecycle action on the local proxy gateway or Antigravity hooks."""
    act = str(action or "status").strip().lower()
    if act == "status":
        return {"ok": True, "runtime": get_gateway_runtime_status()}
    if act in ("start", "ensure"):
        rt = ensure_gateway_running(force=(act == "start"))
        err = str(rt.pop("error", "") or "")
        out: dict[str, Any] = {"ok": not bool(err), "runtime": rt}
        if err:
            out["error"] = err
        return out
    if act == "stop":
        stop_gateway_daemon()
        return {"ok": True, "runtime": get_gateway_runtime_status()}
    if act == "restart":
        stop_gateway_daemon()
        rt = ensure_gateway_running(force=True)
        err = str(rt.pop("error", "") or "")
        out = {"ok": not bool(err), "runtime": rt}
        if err:
            out["error"] = err
        return out
    if act == "generate_token":
        tok = generate_gateway_auth_token()
        return {"ok": True, "token": tok["token"], "hint": tok["hint"], "runtime": get_gateway_runtime_status()}
    if act == "get_token":
        tok_val = get_gateway_auth_token()
        if not tok_val:
            tok_val = generate_gateway_auth_token()["token"]
        return {"ok": True, "token": tok_val, "hint": get_gateway_auth_hint(), "runtime": get_gateway_runtime_status()}
    if act == "install_hooks":
        from dual_ai.installer import install_hosts

        install_hosts(["antigravity-plugin"])
        return {"ok": True, "runtime": get_gateway_runtime_status()}
    raise ValueError(f"不支持的网关操作：{action}")
