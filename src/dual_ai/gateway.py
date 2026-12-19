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

from dual_ai import __version__
from dual_ai.config import (
    DEFAULT_GATEWAY_PORT,
    cross_process_lock,
    default_gateway_config,
    default_sync_config,
    get_bindings_dir,
    get_dual_ai_home,
    get_gateway_state_path,
    load_config,
    provider_binding_settings,
    update_runtime_config,
)
from dual_ai.events import RunEventBus, _atomic_write_text
from dual_ai.hooks import is_antigravity_hooks_installed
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
from dual_ai.types import ProviderConfig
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


def _write_gateway_state(state: dict[str, Any]) -> None:
    path = get_gateway_state_path()
    _atomic_write_text(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    try:
        if os.name != "nt":
            os.chmod(path, 0o600)
    except OSError:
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
    if mode == "vault":
        try:
            return load_secret(provider.id) or ""
        except Exception:
            return ""
    if provider.api_key_env:
        val = os.environ.get(provider.api_key_env, "").strip()
        if val:
            return val
    # Graceful fallback to vault if stored; isolate vault failures per provider
    try:
        return load_secret(provider.id) or ""
    except Exception:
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


def _cli_default_model(provider: ProviderConfig, requested_model: str, protocol: str) -> str:
    req = str(requested_model or "").strip()
    low = req.lower()
    if provider.kind == "antigravity_cli":
        if low in ("neon", "gemini-4-neon", "gemini-4-neon-high", "gemini-auto", "auto", ""):
            return "gemini-4-neon-high"
        if low in ("carbon", "gemini-4-carbon", "gemini-4-carbon-high"):
            return "gemini-4-carbon-high"
        if low in ("hydrogen", "gemini-4-hydrogen", "gemini-4-hydrogen-medium"):
            return "gemini-4-hydrogen-medium"
        if "gemini" in low or "claude" in low:
            return req
        return provider.default_model or ("claude-sonnet-4-5" if protocol == "anthropic" else "gemini-4-neon-high")
    if provider.kind == "codex_cli":
        return req if req and req.lower() != "auto" else (provider.default_model or "gpt-5.4")
    if provider.kind == "gemini_cli":
        return req if req and req.lower() != "auto" else (provider.default_model or "gemini-2.5-pro")
    if provider.kind == "claude_cli":
        return req if req and req.lower() != "auto" else (provider.default_model or "claude-sonnet-4-5")
    return req or provider.default_model


def rank_gateway_candidates(
    *,
    protocol: str,
    requested_model: str,
    cfg: dict[str, Any],
) -> list[GatewayCandidate]:
    """Select and rank enabled providers for a gateway request (HTTP native first, then cross-protocol, then CLI bridge)."""
    gw_cfg = cfg.get("gateway") or default_gateway_config()
    allow_cli = bool(gw_cfg.get("allow_cli_bridge", True))
    providers: list[ProviderConfig] = [p for p in (cfg.get("providers") or []) if isinstance(p, ProviderConfig) and p.enabled]

    raw_model = str(requested_model or gw_cfg.get("default_model") or "").strip()
    explicit_pid = ""
    effective_model = raw_model
    if "/" in raw_model:
        head, tail = raw_model.split("/", 1)
        if any(p.id == head for p in providers):
            explicit_pid = head
            effective_model = tail.strip()

    req_family = _infer_family(effective_model)
    if req_family == "custom":
        if protocol == "gemini":
            req_family = "gemini"
        elif protocol == "anthropic":
            req_family = "claude"

    native_kind = {
        "openai": "openai_compat",
        "gemini": "gemini_api",
        "anthropic": "anthropic_compat",
    }.get(protocol, "openai_compat")

    ranked: list[GatewayCandidate] = []
    for p in providers:
        if explicit_pid and p.id != explicit_pid:
            continue
        is_cli = p.kind in ("codex_cli", "antigravity_cli", "claude_cli", "gemini_cli")
        if is_cli and not allow_cli and not explicit_pid:
            continue
        if not _provider_has_usable_credentials(p):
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

        # Family compatibility filtering & scoring
        p_fam = str(p.family or "custom").lower()
        exact_default = bool(effective_model and p.default_model and p.default_model.lower() == effective_model.lower())
        if exact_default:
            score += 140
            reasons.append("精确匹配默认模型")
            reason_codes.append("exact_model")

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
            # HTTP provider matching
            if p_fam == req_family:
                score += 80
                reasons.append(f"匹配 {req_family} 家族")
                reason_codes.append("family_match")
            elif p_fam == "custom" or p.kind == "openai_compat":
                # OpenRouter / custom relays can serve multi-family models
                score += 35
                reasons.append("多模型中转/兼容渠道")
                reason_codes.append("relay_compat")
            elif not explicit_pid and not exact_default:
                # Skip mismatched dedicated official endpoints (e.g. don't send gpt-* to official gemini_api)
                if p.kind == "gemini_api" and req_family != "gemini":
                    continue
                if p.kind == "anthropic_compat" and req_family != "claude":
                    continue

        # Honor provider priority (lower number = preferred)
        score -= max(0, min(100, int(p.priority or 50))) // 2

        chosen_model = _cli_default_model(p, effective_model, protocol) if is_cli else (effective_model or p.default_model or "gemini-2.5-pro")
        ranked.append(
            GatewayCandidate(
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
                },
            )
        )

    ranked.sort(key=lambda c: (-c.score, c.provider.priority, c.provider.id))
    return ranked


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


def _format_text_as_protocol_json(protocol: str, *, model: str, text: str, response_endpoint: str = "chat") -> dict[str, Any]:
    now = int(time.time())
    req_id = f"dualai-{uuid.uuid4().hex[:12]}"
    if protocol == "gemini":
        return {
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": text}]},
                    "finishReason": "STOP",
                    "index": 0,
                }
            ],
            "modelVersion": model,
        }
    if protocol == "anthropic":
        return {
            "id": f"msg_{uuid.uuid4().hex[:16]}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 0, "output_tokens": max(1, len(text) // 4)},
        }
    if response_endpoint == "responses":
        return {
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
        "usage": {"prompt_tokens": 0, "completion_tokens": max(1, len(text) // 4), "total_tokens": max(1, len(text) // 4)},
    }


def _format_text_as_protocol_sse(protocol: str, *, model: str, text: str, response_endpoint: str = "chat") -> list[bytes]:
    now = int(time.time())
    if protocol == "gemini":
        chunk = {
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": text}]},
                    "finishReason": "STOP",
                    "index": 0,
                }
            ],
            "modelVersion": model,
        }
        return [f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8")]
    if protocol == "anthropic":
        msg_id = f"msg_{uuid.uuid4().hex[:16]}"
        events = [
            ("message_start", {"type": "message_start", "message": {"id": msg_id, "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None, "usage": {"input_tokens": 0, "output_tokens": 0}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": max(1, len(text) // 4)}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        return [f"event: {ev}\ndata: {json.dumps(pl, ensure_ascii=False)}\n\n".encode("utf-8") for ev, pl in events]
    if response_endpoint == "responses":
        final = _format_text_as_protocol_json("openai", model=model, text=text, response_endpoint="responses")
        return [
            f"event: response.output_text.delta\ndata: {json.dumps({'type': 'response.output_text.delta', 'delta': text}, ensure_ascii=False)}\n\n".encode("utf-8"),
            f"event: response.completed\ndata: {json.dumps({'type': 'response.completed', 'response': final}, ensure_ascii=False)}\n\n".encode("utf-8"),
        ]
    cid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    c1 = {"id": cid, "object": "chat.completion.chunk", "created": now, "model": model, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]}
    c2 = {"id": cid, "object": "chat.completion.chunk", "created": now, "model": model, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
    return [
        f"data: {json.dumps(c1, ensure_ascii=False)}\n\n".encode("utf-8"),
        f"data: {json.dumps(c2, ensure_ascii=False)}\n\n".encode("utf-8"),
        b"data: [DONE]\n\n",
    ]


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
    req_headers = {"Host": parsed.netloc, "Content-Type": "application/json", "Accept-Encoding": "identity"}
    req_headers.update(headers)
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


def _build_upstream_request(
    *,
    candidate: GatewayCandidate,
    in_protocol: str,
    in_endpoint: str,
    in_body: dict[str, Any],
    stream: bool,
    alt_sse: bool = True,
    inbound_headers: dict[str, str] | None = None,
) -> tuple[str, dict[str, str], dict[str, Any], bool]:
    """Return (rel_path, headers, payload_dict, is_native_passthrough)."""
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
    if p.kind == "openai_compat":
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if in_protocol == "openai":
            target_body = dict(in_body)
            target_body["model"] = candidate.model
            if in_endpoint == "responses" and p.wire_api == "responses":
                return "/v1/responses", headers, target_body, True
            if in_endpoint == "chat":
                return "/v1/chat/completions", headers, target_body, True
        # Cross-protocol translation -> OpenAI Chat Completions
        sys_text, msgs = _body_to_canonical_messages(in_protocol, in_body)
        oai_msgs: list[dict[str, Any]] = []
        if sys_text:
            oai_msgs.append({"role": "system", "content": sys_text})
        oai_msgs.extend(msgs)
        payload: dict[str, Any] = {"model": candidate.model, "messages": oai_msgs, "stream": False}
        if "temperature" in in_body:
            payload["temperature"] = in_body["temperature"]
        if "max_tokens" in in_body:
            payload["max_tokens"] = in_body["max_tokens"]
        return "/v1/chat/completions", headers, payload, False

    if p.kind == "gemini_api":
        if api_key:
            headers["x-goog-api-key"] = api_key
        enc_model = quote(candidate.model, safe="-_.")
        if in_protocol == "gemini":
            if stream:
                action = "streamGenerateContent?alt=sse" if alt_sse else "streamGenerateContent"
            else:
                action = "generateContent"
            return f"/v1beta/models/{enc_model}:{action}", headers, dict(in_body), True
        # Cross-protocol translation -> Gemini generateContent
        sys_text, msgs = _body_to_canonical_messages(in_protocol, in_body)
        contents = [
            {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
            for m in msgs
        ]
        payload = {"contents": contents}
        if sys_text:
            payload["systemInstruction"] = {"parts": [{"text": sys_text}]}
        gen_cfg: dict[str, Any] = {}
        if "temperature" in in_body:
            gen_cfg["temperature"] = in_body["temperature"]
        if "max_tokens" in in_body:
            gen_cfg["maxOutputTokens"] = in_body["max_tokens"]
        if gen_cfg:
            payload["generationConfig"] = gen_cfg
        return f"/v1beta/models/{enc_model}:generateContent", headers, payload, False

    if p.kind == "anthropic_compat":
        if api_key:
            headers["x-api-key"] = api_key
        headers.setdefault("anthropic-version", "2023-06-01")
        if inbound_headers and inbound_headers.get("anthropic-beta"):
            headers["anthropic-beta"] = inbound_headers["anthropic-beta"]
        if in_protocol == "anthropic":
            target_body = dict(in_body)
            target_body["model"] = candidate.model
            return "/v1/messages", headers, target_body, True
        sys_text, msgs = _body_to_canonical_messages(in_protocol, in_body)
        payload = {
            "model": candidate.model,
            "max_tokens": int(in_body.get("max_tokens") or 4096),
            "messages": msgs,
            "stream": False,
        }
        if sys_text:
            payload["system"] = sys_text
        if "temperature" in in_body:
            payload["temperature"] = in_body["temperature"]
        return "/v1/messages", headers, payload, False

    raise RuntimeError(f"不支持的 HTTP 渠道类型：{p.kind}")


class DualAIGatewayServer:
    """Loopback-only Tri-Protocol Proxy Gateway driving live Dual AI Swarm telemetry."""

    def __init__(self, *, host: str = "127.0.0.1", port: int = DEFAULT_GATEWAY_PORT) -> None:
        if host not in ("127.0.0.1", "localhost"):
            raise SecurityError("本地代理网关仅允许绑定回环地址 127.0.0.1。")
        self.host = "127.0.0.1"
        self.port = int(port)
        self.control_token = secrets.token_urlsafe(24)
        self.started_at = time.time()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._request_count = 0
        self._lock = threading.Lock()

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
                "version": __version__,
            }
        )
        if background:
            t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True)
            t.start()
            self._thread = t
        else:
            try:
                httpd.serve_forever(poll_interval=0.25)
            except KeyboardInterrupt:
                pass
            finally:
                self.stop()

    def stop(self) -> None:
        self._stop_event.set()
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
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-API-Key, X-Goog-Api-Key, Anthropic-Version, Anthropic-Beta")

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

        def _check_auth(self, cfg: dict[str, Any], query: dict[str, list[str]]) -> bool:
            gw_cfg = cfg.get("gateway") or default_gateway_config()
            if not bool(gw_cfg.get("require_auth", False)):
                return True
            expected = get_gateway_auth_token()
            if not expected:
                return False  # Fail closed when require_auth is enabled but no token is stored!
            auth = str(self.headers.get("Authorization") or "").strip()
            provided = ""
            if auth.lower().startswith("bearer "):
                provided = auth[7:].strip()
            elif self.headers.get("x-api-key"):
                provided = str(self.headers.get("x-api-key") or "").strip()
            elif self.headers.get("x-goog-api-key"):
                provided = str(self.headers.get("x-goog-api-key") or "").strip()
            elif query.get("key"):
                provided = str(query["key"][0] or "").strip()
            return bool(provided) and hmac.compare_digest(provided, expected)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length < 0 or length > _MAX_REQUEST_BYTES:
                raise ValueError("请求体体积超出安全上限（16 MiB）。")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                raise ValueError("请求体必须是 JSON 对象。")
            return data

        def _collect_models(self, cfg: dict[str, Any]) -> list[dict[str, Any]]:
            gw_cfg = cfg.get("gateway") or default_gateway_config()
            allow_cli = bool(gw_cfg.get("allow_cli_bridge", True))
            items: list[dict[str, Any]] = []
            seen: set[str] = set()
            for p in (cfg.get("providers") or []):
                if not isinstance(p, ProviderConfig) or not p.enabled:
                    continue
                is_cli = p.kind in ("codex_cli", "antigravity_cli", "claude_cli", "gemini_cli")
                if is_cli and not allow_cli:
                    continue
                if not _provider_has_usable_credentials(p):
                    continue
                models: list[str] = []
                if p.default_model:
                    models.append(p.default_model)
                if p.kind == "antigravity_cli":
                    models.extend(["gemini-4-neon-high", "gemini-4-carbon-high", "gemini-4-hydrogen-medium", "claude-sonnet-4-5", "claude-opus-4-6"])
                elif p.kind == "gemini_cli" and not models:
                    models.append("gemini-2.5-pro")
                elif p.kind == "codex_cli" and not models:
                    models.append("gpt-5.4")
                elif p.kind == "claude_cli" and not models:
                    models.append("claude-sonnet-4-5")
                elif not models:
                    models.append(p.id)
                for mid in models:
                    if mid in seen:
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
            if not self._check_auth(cfg, query):
                self._send_json(401, _format_error_envelope("openai", 401, "未授权：请提供正确的 Dual AI 本地网关访问令牌。"))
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
                if not tok or not hmac.compare_digest(tok, gw.control_token):
                    self._send_json(403, {"ok": False, "error": "forbidden"})
                    return
                self._send_json(200, {"ok": True, "stopping": True})
                threading.Thread(target=gw.stop, daemon=True).start()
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
            elif gem_m:
                protocol = "gemini"
                requested_model = unquote(gem_m.group(1))
                endpoint = gem_m.group(2)
                stream = endpoint == "streamGenerateContent"
                alt_sse = any(str(v).lower() == "sse" for v in query.get("alt", []))
            else:
                self._send_json(404, _format_error_envelope("openai", 404, f"未知网关接口：{path}"))
                return

            if not self._check_auth(cfg, query):
                self._send_json(401, _format_error_envelope(protocol, 401, "未授权：本地代理网关令牌校验失败。"))
                return

            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json(400, _format_error_envelope(protocol, 400, f"请求 JSON 解析失败：{exc}"))
                return

            if protocol != "gemini":
                requested_model = str(body.get("model") or "").strip()
                stream = bool(body.get("stream", False))

            inbound_hdrs: dict[str, str] = {}
            if self.headers.get("anthropic-beta"):
                inbound_hdrs["anthropic-beta"] = str(self.headers.get("anthropic-beta") or "").strip()

            self._handle_proxy_request(
                cfg=cfg,
                protocol=protocol,
                endpoint=endpoint,
                requested_model=requested_model,
                body=body,
                stream=stream,
                alt_sse=alt_sse,
                inbound_headers=inbound_hdrs,
            )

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
        ) -> None:
            gw._inc_requests()
            gw_cfg = cfg.get("gateway") or default_gateway_config()
            auto_reroute = bool(gw_cfg.get("auto_reroute", True))
            timeout_sec = int(gw_cfg.get("timeout_sec") or 180)
            hud_cfg = cfg.get("hud") or {}

            candidates = rank_gateway_candidates(protocol=protocol, requested_model=requested_model, cfg=cfg)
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
                bus.emit(
                    "worker.started",
                    phase="route" if idx == 0 else "review",
                    node=cand.node_id,
                    model=cand.model,
                    summary=f"{'改道重试' if idx > 0 else '正在转发'}：{cand.display_name} · {cand.model}",
                    payload={
                        "provider_id": cand.provider.id,
                        "provider_label": cand.display_name,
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
                        actual_model, reply_text = adapter.invoke(prompt, model=cand.model, timeout_sec=timeout_sec)
                        dur_ms = int((time.monotonic() - t0) * 1000)
                        used_model = actual_model or cand.model
                        if stream:
                            chunks = _format_text_as_protocol_sse(protocol, model=used_model, text=reply_text, response_endpoint=endpoint)
                            response_started = True
                            self.send_response(200)
                            self._send_cors_headers()
                            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                            self.send_header("Cache-Control", "no-cache")
                            self.send_header("Connection", "close")
                            self.end_headers()
                            for ch in chunks:
                                self.wfile.write(ch)
                                self.wfile.flush()
                        else:
                            resp_obj = _format_text_as_protocol_json(protocol, model=used_model, text=reply_text, response_endpoint=endpoint)
                            response_started = True
                            self._send_json(200, resp_obj)
                        bus.emit(
                            "worker.completed",
                            phase="verify",
                            node=cand.node_id,
                            model=used_model,
                            summary=f"{cand.display_name} · {used_model} 已响应（{dur_ms}ms）",
                            payload={
                                "duration_ms": dur_ms,
                                "response": reply_text[:1200],
                                "status_code": 200,
                                "i18n": {"key": "gw.worker_done", "provider": cand.display_name, "model": used_model, "ms": dur_ms},
                            },
                        )
                        bus.emit(
                            "run.completed",
                            phase="verify",
                            node="hub",
                            model=used_model,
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
                try:
                    rel_path, up_headers, up_payload, is_native = _build_upstream_request(
                        candidate=cand,
                        in_protocol=protocol,
                        in_endpoint=endpoint,
                        in_body=body,
                        stream=stream,
                        alt_sse=alt_sse,
                        inbound_headers=inbound_headers,
                    )
                    body_bytes = json.dumps(up_payload, ensure_ascii=False).encode("utf-8")
                    conn, up_resp = _open_upstream_http(
                        cand.provider.base_url,
                        rel_path,
                        headers=up_headers,
                        body_bytes=body_bytes,
                        timeout_sec=timeout_sec,
                    )
                    status = int(up_resp.status)

                    if 200 <= status < 300:
                        if is_native and stream:
                            ct = up_resp.getheader("Content-Type") or "text/event-stream; charset=utf-8"
                            response_started = True
                            self.send_response(status)
                            self._send_cors_headers()
                            self.send_header("Content-Type", ct)
                            self.send_header("Cache-Control", "no-cache")
                            self.send_header("Connection", "close")
                            self.end_headers()
                            total_bytes = 0
                            read_chunk = getattr(up_resp, "read1", up_resp.read)
                            while True:
                                chunk = read_chunk(4096)
                                if not chunk:
                                    break
                                total_bytes += len(chunk)
                                self.wfile.write(chunk)
                                self.wfile.flush()
                            dur_ms = int((time.monotonic() - t0) * 1000)
                            bus.emit(
                                "worker.completed",
                                phase="verify",
                                node=cand.node_id,
                                model=cand.model,
                                summary=f"{cand.display_name} 流式透传完成（{dur_ms}ms · {total_bytes}B）",
                                payload={
                                    "duration_ms": dur_ms,
                                    "status_code": status,
                                    "bytes": total_bytes,
                                    "i18n": {"key": "gw.stream_done", "provider": cand.display_name, "ms": dur_ms, "bytes": total_bytes},
                                },
                            )
                            bus.emit(
                                "run.completed",
                                phase="verify",
                                node="hub",
                                model=cand.model,
                                summary=f"网关流式响应完成：{cand.display_name} · {cand.model}",
                                payload={"i18n": {"key": "gw.done", "provider": cand.display_name, "model": cand.model}},
                            )
                            return

                        raw_up = up_resp.read(_MAX_REQUEST_BYTES)
                        dur_ms = int((time.monotonic() - t0) * 1000)
                        if is_native:
                            ct = up_resp.getheader("Content-Type") or "application/json; charset=utf-8"
                            response_started = True
                            self.send_response(status)
                            self._send_cors_headers()
                            self.send_header("Content-Type", ct)
                            self.send_header("Content-Length", str(len(raw_up)))
                            self.send_header("Cache-Control", "no-store")
                            self.end_headers()
                            self.wfile.write(raw_up)
                            preview = ""
                            try:
                                preview = _extract_text_from_upstream_json(cand.provider.kind, json.loads(raw_up.decode("utf-8", errors="replace")))[:1000]
                            except Exception:
                                pass
                        else:
                            up_json = json.loads(raw_up.decode("utf-8", errors="replace"))
                            reply_text = _extract_text_from_upstream_json(cand.provider.kind, up_json)
                            preview = reply_text[:1000]
                            if stream:
                                chunks = _format_text_as_protocol_sse(protocol, model=cand.model, text=reply_text, response_endpoint=endpoint)
                                response_started = True
                                self.send_response(200)
                                self._send_cors_headers()
                                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                                self.send_header("Cache-Control", "no-cache")
                                self.send_header("Connection", "close")
                                self.end_headers()
                                for ch in chunks:
                                    self.wfile.write(ch)
                                    self.wfile.flush()
                            else:
                                translated = _format_text_as_protocol_json(protocol, model=cand.model, text=reply_text, response_endpoint=endpoint)
                                response_started = True
                                self._send_json(200, translated)

                        bus.emit(
                            "worker.completed",
                            phase="verify",
                            node=cand.node_id,
                            model=cand.model,
                            summary=f"{cand.display_name} · {cand.model} 响应成功（HTTP {status} · {dur_ms}ms）",
                            payload={
                                "duration_ms": dur_ms,
                                "status_code": status,
                                "response": preview,
                                "i18n": {"key": "gw.worker_done", "provider": cand.display_name, "model": cand.model, "ms": dur_ms},
                            },
                        )
                        bus.emit(
                            "run.completed",
                            phase="verify",
                            node="hub",
                            model=cand.model,
                            summary=f"网关转发完成：{cand.display_name} · {cand.model}",
                            payload={"i18n": {"key": "gw.done", "provider": cand.display_name, "model": cand.model}},
                        )
                        return

                    # Non-2xx upstream status
                    err_body = up_resp.read(4096).decode("utf-8", errors="replace")
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    err_tag = f"HTTP {status}" + (" 限流" if status == 429 else "")
                    safe_err = redact_secrets(err_body.strip())[:180] or err_tag
                    last_status = status
                    last_error = f"{cand.display_name} 返回 {err_tag}: {safe_err}"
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
                    if status not in _RETRYABLE_STATUSES and not (status in (401, 403, 404) and idx + 1 < max_attempts):
                        break
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError) as io_exc:
                    if response_started:
                        # Client disconnected mid-stream: immediately terminate upstream connection to stop billing & never reroute!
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
                    last_status = 502
                    last_error = redact_secrets(str(io_exc))
                    bus.emit(
                        "worker.failed",
                        phase="review",
                        node=cand.node_id,
                        model=cand.model,
                        summary=f"{cand.display_name} 连接异常：{last_error[:140]}",
                        payload={"duration_ms": dur_ms, "error_tag": "NET_ERR", "i18n": {"key": "gw.net_err", "provider": cand.display_name, "detail": last_error[:140]}},
                    )
                except Exception as exc:
                    if response_started:
                        return
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    last_status = 502
                    last_error = redact_secrets(str(exc))
                    bus.emit(
                        "worker.failed",
                        phase="review",
                        node=cand.node_id,
                        model=cand.model,
                        summary=f"{cand.display_name} 连接异常：{last_error[:140]}",
                        payload={"duration_ms": dur_ms, "error_tag": "NET_ERR", "i18n": {"key": "gw.net_err", "provider": cand.display_name, "detail": last_error[:140]}},
                    )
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
            popen_kwargs["creationflags"] = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        else:
            popen_kwargs["start_new_session"] = True

        try:
            subprocess.Popen(cmd, **popen_kwargs)
        except Exception as exc:
            status = get_gateway_runtime_status(cfg=cfg)
            status["error"] = f"启动本地网关失败：{exc}"
            return status

        deadline = time.monotonic() + max(0.3, wait_ready_sec)
        while time.monotonic() < deadline:
            health = probe_gateway_health(host, port, timeout_sec=0.15)
            if health is not None:
                return get_gateway_runtime_status(cfg=cfg, health=health)
            time.sleep(0.08)

        status = get_gateway_runtime_status(cfg=cfg)
        status["error"] = f"端口 {port} 启动超时或已被其他程序占用，请在设置中更换端口。"
        return status


def get_gateway_runtime_status(
    *,
    cfg: dict[str, Any] | None = None,
    health: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return unified runtime state (gateway + everyday chat hooks) for MCP App, Desktop, and Web HUD."""
    conf = cfg if cfg is not None else load_config()
    gw_cfg = dict(conf.get("gateway") or default_gateway_config())
    sync_cfg = dict(conf.get("sync") or default_sync_config())
    host = str(gw_cfg.get("host") or "127.0.0.1")
    port = int(gw_cfg.get("port") or DEFAULT_GATEWAY_PORT)
    live_health = health if health is not None else probe_gateway_health(host, port, timeout_sec=0.18)
    running = live_health is not None
    active_port = int((live_health or {}).get("port") or port)
    active_host = str((live_health or {}).get("host") or host)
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
        "hooks_installed": is_antigravity_hooks_installed(),
    }


def apply_runtime_settings(payload: dict[str, Any]) -> dict[str, Any]:
    """Persist gateway & hook-sync preferences and apply live gateway start/stop/restart."""
    if not isinstance(payload, dict):
        raise ValueError("设置参数必须是 JSON 对象。")
    prev_cfg = load_config()
    prev_gw = prev_cfg.get("gateway") or default_gateway_config()
    old_port = int(prev_gw.get("port") or DEFAULT_GATEWAY_PORT)

    gw_patch = payload.get("gateway") if isinstance(payload.get("gateway"), dict) else None
    sync_patch = payload.get("sync") if isinstance(payload.get("sync"), dict) else None
    saved = update_runtime_config(gateway_patch=gw_patch, sync_patch=sync_patch)

    new_gw = saved["gateway"]
    new_enabled = bool(new_gw.get("enabled", True))
    new_port = int(new_gw.get("port") or DEFAULT_GATEWAY_PORT)
    if bool(new_gw.get("require_auth", False)) and not get_gateway_auth_token():
        generate_gateway_auth_token()

    err_msg = ""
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
