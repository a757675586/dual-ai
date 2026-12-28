"""Pure-stdlib resilience, safety, and compatibility primitives for Dual AI Local Proxy Gateway.

Provides zero-dependency building blocks kept cleanly decoupled from HTTP server plumbing:
- Per-candidate tiered cooldown & anti-deadlock ordering (CandidateCooldownBook)
- Semantic HTTP 400 and pre-commit SSE error retry classification
- Cross-chunk sliding-window streaming secret redactor (StreamSecretRedactor)
- Pre-commit SSE payload detection for First-Byte Commit Gate
- max_completion_tokens -> max_tokens compatibility downgrade
- Anthropic /v1/messages/count_tokens heuristic estimator
- Channel-isolated Prompt Cache affinity key derivation
"""
from __future__ import annotations

from dataclasses import dataclass
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
import re
import threading
import time
from typing import Any, Iterable, Sequence
from urllib.parse import urlsplit


# ---- Semantic HTTP 400 & SSE Error Classification ----

_NON_RETRYABLE_400_RE = re.compile(
    r"(?:"
    r"context[_\s-]?length[_\s-]?exceeded|"
    r"maximum\s+context\s+length|"
    r"prompt\s+is\s+too\s+long|"
    r"too\s+many\s+tokens|"
    r"json\s*schema|"
    r"invalid\s+json|"
    r"malformed\s+json|"
    r"content[_\s-]?policy|"
    r"safety\s+(?:settings|filter|block)|"
    r"previous_response_not_found|"
    r"invalid_image|"
    r"unsupported\s+media\s+type|"
    r"messages\s*:\s*.*required|"
    r"invalid\s+tool"
    r")",
    re.IGNORECASE,
)

_RETRYABLE_400_QUOTA_RE = re.compile(
    r"(?:"
    r"insufficient[_\s-]?quota|"
    r"insufficient[_\s-]?balance|"
    r"quota[_\s-]?exceeded|"
    r"credit\s+balance\s+is\s+too\s+low|"
    r"billing\s+hard\s+limit|"
    r"exceeded\s+your\s+current\s+quota|"
    r"out\s+of\s+credits|"
    r"余额不足|额度不足|额度耗尽|配额不足|配额已用完|欠费"
    r")",
    re.IGNORECASE,
)

_RETRYABLE_400_RATE_RE = re.compile(
    r"(?:"
    r"rate[_\s-]?limit|"
    r"too\s+many\s+requests|"
    r"concurrency\s+limit|"
    r"overloaded|"
    r"server\s+is\s+busy|"
    r"temporarily\s+unavailable|"
    r"capacity\s+exceeded|"
    r"并发超限|请求过于频繁|系统繁忙|限流"
    r")",
    re.IGNORECASE,
)

_RETRYABLE_400_MODEL_RE = re.compile(
    r"(?:"
    r"model[_\s-]?not[_\s-]?found|"
    r"does\s+not\s+exist|"
    r"no\s+available\s+channel|"
    r"channel\s+not\s+found|"
    r"model\s+is\s+not\s+available|"
    r"模型已下线|无可用渠道|暂无可用渠道|渠道不可用"
    r")",
    re.IGNORECASE,
)

_RETRYABLE_SSE_ERROR_RE = re.compile(
    r"(?:"
    r"overloaded(?:_error)?|"
    r"rate_limit(?:_error)?|"
    r"api_error|"
    r"server_error|"
    r"service_unavailable|"
    r"upstream_error|"
    r"insufficient[_\s-]?quota|"
    r"insufficient[_\s-]?balance|"
    r"temporarily\s+unavailable|"
    r"bad\s+gateway|"
    r"gateway\s+timeout|"
    r"too\s+many\s+requests|"
    r"\b(?:429|500|502|503|504|529)\b|"
    r"余额不足|额度耗尽|并发超限|系统繁忙|服务过载"
    r")",
    re.IGNORECASE,
)

_MAX_COMPLETION_TOKENS_ERR_RE = re.compile(
    r"max_completion_tokens",
    re.IGNORECASE,
)


def _extract_searchable_error_text(err_body: str) -> str:
    raw = str(err_body or "").strip()
    if not raw:
        return ""
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
        except ValueError:
            return raw
        if isinstance(obj, dict):
            parts: list[str] = [raw]
            err_val = obj.get("error")
            if isinstance(err_val, dict):
                for k in ("type", "code", "status", "message", "detail"):
                    v = err_val.get(k)
                    if v:
                        parts.append(str(v))
            elif err_val:
                parts.append(str(err_val))
            for k in ("message", "detail", "code", "type"):
                v = obj.get(k)
                if v:
                    parts.append(str(v))
            return " ".join(parts)
    return raw


def classify_http_400_retryable(status: int, err_body: str) -> tuple[bool, str]:
    """Classify whether an HTTP 400 response carries a relay-style retryable fault.

    Returns `(is_retryable, category)` where `category` is one of:
    `"quota"`, `"rate_limit"`, `"model_unavailable"`, `"non_retryable"`, or `""`.
    """
    if int(status) != 400:
        return False, ""
    text = _extract_searchable_error_text(err_body)
    if not text:
        return False, ""
    if _NON_RETRYABLE_400_RE.search(text):
        return False, "non_retryable"
    if _RETRYABLE_400_QUOTA_RE.search(text):
        return True, "quota"
    if _RETRYABLE_400_RATE_RE.search(text):
        return True, "rate_limit"
    if _RETRYABLE_400_MODEL_RE.search(text):
        return True, "model_unavailable"
    return False, ""


def maybe_downgrade_max_completion_tokens(payload: dict[str, Any], err_body: str) -> bool:
    """Downgrade OpenAI `max_completion_tokens` -> `max_tokens` on 400 incompatibility.

    Mutates `payload` in place and returns True when a downgrade was performed.
    """
    if not isinstance(payload, dict) or "max_completion_tokens" not in payload:
        return False
    text = str(err_body or "")
    if not _MAX_COMPLETION_TOKENS_ERR_RE.search(text):
        return False
    val = payload.pop("max_completion_tokens", None)
    if val is not None and "max_tokens" not in payload:
        payload["max_tokens"] = val
    return True


def parse_retry_after_seconds(header_value: str | None, *, now_epoch: float | None = None) -> float | None:
    """Parse HTTP `Retry-After` (delta-seconds or HTTP-date) clamped to [2.0, 300.0]."""
    raw = str(header_value or "").strip()
    if not raw:
        return None
    try:
        secs = float(raw)
        if math.isfinite(secs):
            return max(2.0, min(300.0, secs))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            now_val = time.time() if now_epoch is None else float(now_epoch)
            delta = dt.timestamp() - now_val
            if math.isfinite(delta):
                return max(2.0, min(300.0, delta))
    except Exception:
        pass
    return None


# ---- Per-Candidate Tiered Cooldown Book (with Anti-Deadlock Probe) ----


@dataclass
class _CooldownEntry:
    until_monotonic: float
    last_failure_monotonic: float
    streak: int
    reason: str


class CandidateCooldownBook:
    """Thread-safe in-memory cooldown tracker preventing repeated hammering of failed relays."""

    def __init__(self, *, max_entries: int = 512, min_probe_interval_sec: float = 2.0) -> None:
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str], _CooldownEntry] = {}
        self._max_entries = max(32, int(max_entries))
        self._min_probe_interval_sec = max(0.0, float(min_probe_interval_sec))
        self._last_probe_monotonic: float = -1e9

    @staticmethod
    def _key(provider_id: str, model: str) -> tuple[str, str]:
        return (str(provider_id or "").strip().lower(), str(model or "*").strip().lower())

    def _prune_unlocked(self, now: float) -> None:
        if len(self._entries) <= self._max_entries:
            return
        expired = [k for k, v in self._entries.items() if v.until_monotonic <= now]
        for k in expired:
            self._entries.pop(k, None)
        while len(self._entries) > self._max_entries:
            oldest_k = min(self._entries.items(), key=lambda kv: kv[1].last_failure_monotonic)[0]
            self._entries.pop(oldest_k, None)

    def record_success(self, provider_id: str, model: str) -> None:
        p_key = self._key(provider_id, "*")
        m_key = self._key(provider_id, model)
        with self._lock:
            self._entries.pop(m_key, None)
            self._entries.pop(p_key, None)

    def record_failure(
        self,
        provider_id: str,
        model: str,
        *,
        status: int = 0,
        category: str = "",
        retry_after_header: str | None = None,
        now: float | None = None,
    ) -> float:
        """Record a failure and return the computed cooldown duration in seconds."""
        t = time.monotonic() if now is None else float(now)
        cat = str(category or "").strip().lower()
        code = int(status or 0)

        # Auth errors apply provider-wide so every model on a broken key cools down together.
        scope_model = "*" if code in (401, 403) or cat == "auth" else model
        key = self._key(provider_id, scope_model)

        with self._lock:
            prev = self._entries.get(key)
            streak = (prev.streak + 1) if (prev is not None and (t - prev.last_failure_monotonic) < 600.0) else 1

            exp = min(max(0, streak - 1), 10)
            if code in (401, 403) or cat == "auth":
                cooldown_sec = 180.0
                reason = f"auth_{code or 401}"
            elif code == 429 or cat == "rate_limit":
                parsed_ra = parse_retry_after_seconds(retry_after_header)
                if parsed_ra is not None:
                    cooldown_sec = parsed_ra
                else:
                    cooldown_sec = min(300.0, 15.0 * (2 ** exp))
                reason = "rate_limit"
            elif code == 402 or cat == "quota":
                cooldown_sec = min(300.0, 60.0 * (2 ** exp))
                reason = "quota"
            elif code == 404 or cat == "model_unavailable":
                cooldown_sec = min(300.0, 90.0 * (2 ** exp))
                reason = "model_unavailable"
            else:
                cooldown_sec = min(120.0, 10.0 * (2 ** exp))
                reason = cat or (f"http_{code}" if code else "transient")

            self._entries[key] = _CooldownEntry(
                until_monotonic=t + cooldown_sec,
                last_failure_monotonic=t,
                streak=streak,
                reason=reason,
            )
            self._prune_unlocked(t)
            return cooldown_sec

    def get_active_cooldown(self, provider_id: str, model: str, *, now: float | None = None) -> _CooldownEntry | None:
        t = time.monotonic() if now is None else float(now)
        p_key = self._key(provider_id, "*")
        m_key = self._key(provider_id, model)
        with self._lock:
            p_ent = self._entries.get(p_key)
            m_ent = self._entries.get(m_key)
            active: list[_CooldownEntry] = []
            if p_ent is not None and p_ent.until_monotonic > t:
                active.append(p_ent)
            if m_ent is not None and m_ent.until_monotonic > t:
                active.append(m_ent)
            if not active:
                return None
            return max(active, key=lambda e: e.until_monotonic)

    def select_candidates(
        self,
        candidates: Sequence[Any],
        *,
        now: float | None = None,
    ) -> tuple[list[Any], list[tuple[Any, str, float]]]:
        """Partition ranked candidates into `(active_candidates, skipped_cooling)`.

        - Preserves ranking order among ready candidates.
        - Anti-deadlock: if EVERY candidate is cooling down, promotes the single candidate
          with the earliest `last_failure_monotonic` as a probe so traffic never stalls.
        """
        t = time.monotonic() if now is None else float(now)
        ready: list[Any] = []
        cooling: list[tuple[Any, _CooldownEntry]] = []
        with self._lock:
            for cand in candidates:
                p_key = self._key(cand.provider.id, "*")
                m_key = self._key(cand.provider.id, cand.model)
                p_ent = self._entries.get(p_key)
                m_ent = self._entries.get(m_key)
                active: list[_CooldownEntry] = []
                if p_ent is not None and p_ent.until_monotonic > t:
                    active.append(p_ent)
                if m_ent is not None and m_ent.until_monotonic > t:
                    active.append(m_ent)
                if not active:
                    ready.append(cand)
                else:
                    cooling.append((cand, max(active, key=lambda e: e.until_monotonic)))

            if ready:
                skipped = [(c, ent.reason, max(0.0, ent.until_monotonic - t)) for c, ent in cooling]
                return ready, skipped

            if not cooling:
                return [], []

            # Anti-deadlock with probe lease: pick the soonest-recovering candidate (`until_monotonic`),
            # and throttle concurrent all-cooling probes so a 429 storm doesn't hammer a single upstream 100x!
            if (t - self._last_probe_monotonic) < self._min_probe_interval_sec:
                skipped = [(c, ent.reason, max(0.0, ent.until_monotonic - t)) for c, ent in cooling]
                return [], skipped
            self._last_probe_monotonic = t
            probe_idx = min(range(len(cooling)), key=lambda i: (cooling[i][1].last_failure_monotonic, cooling[i][1].until_monotonic))
            probe_cand = cooling[probe_idx][0]
            skipped = [
                (c, ent.reason, max(0.0, ent.until_monotonic - t))
                for i, (c, ent) in enumerate(cooling)
                if i != probe_idx
            ]
            return [probe_cand], skipped

    def snapshot_active(self, *, now: float | None = None) -> list[dict[str, Any]]:
        """Return currently active cooldown entries for diagnostics/health output."""
        t = time.monotonic() if now is None else float(now)
        out: list[dict[str, Any]] = []
        with self._lock:
            for (prov, model), ent in self._entries.items():
                if ent.until_monotonic > t:
                    out.append(
                        {
                            "provider_id": prov,
                            "model": model,
                            "reason": ent.reason,
                            "streak": ent.streak,
                            "remaining_sec": round(ent.until_monotonic - t, 1),
                        }
                    )
        return out


# ---- First-Byte Commit Gate SSE Inspectors ----


_SSE_PREAMBLE_TYPES = frozenset({"message_start", "ping", "response.created", "response.in_progress"})


def has_meaningful_sse_payload(raw: bytes) -> bool:
    """Return True once buffered SSE/body bytes contain a complete substantive payload line."""
    if not raw:
        return False
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    for line in lines:
        has_nl = line.endswith(("\n", "\r"))
        s = line.strip()
        if not s:
            continue
        if s.startswith(":"):
            # SSE keep-alive comment (e.g. `: ping`) is not committed content yet.
            continue
        if s.startswith("data:"):
            if not has_nl:
                # Wait for the full `data:` line before deciding commit vs pre-commit SSE error.
                continue
            payload = s[5:].strip()
            if not payload:
                continue
            if payload.startswith("{"):
                try:
                    p_obj = json.loads(payload)
                    if isinstance(p_obj, dict) and str(p_obj.get("type") or "") in _SSE_PREAMBLE_TYPES:
                        continue
                except ValueError:
                    pass
            return True
        if s.startswith(("event:", "id:", "retry:")):
            continue
        if not has_nl and not s.startswith(("{", "[")):
            # Partial SSE field name prefix (e.g. `b"dat"`, `b"eve"`) — wait for newline/colon!
            continue
        # Non-SSE payload (e.g. JSON object/array on Gemini streamGenerateContent without alt=sse)
        return True
    return False


def detect_retryable_sse_error(raw: bytes) -> str | None:
    """Inspect pre-commit buffered SSE bytes for an immediate upstream transient error frame.

    Only returns a reason string when an error frame is explicitly present and matches a
    transient/retryable fault (never falsely flags normal model text talking about errors).
    """
    if not raw:
        return None
    text = raw.decode("utf-8", errors="replace")
    saw_error_event = False
    for line in text.splitlines():
        s = line.strip()
        if not s:
            saw_error_event = False
            continue
        if s.startswith("event:"):
            ev_name = s[6:].strip().lower()
            saw_error_event = ev_name == "error"
            continue
        payload_str = ""
        if s.startswith("data:"):
            payload_str = s[5:].strip()
        elif s.startswith("{") and s.endswith("}"):
            payload_str = s
        if not payload_str or payload_str == "[DONE]":
            continue
        try:
            obj = json.loads(payload_str)
        except ValueError:
            if saw_error_event and _RETRYABLE_SSE_ERROR_RE.search(payload_str):
                return payload_str[:160]
            continue
        if not isinstance(obj, dict):
            continue
        resp_sub = obj.get("response") if isinstance(obj.get("response"), dict) else {}
        nested_resp_err = resp_sub.get("error") if isinstance(resp_sub, dict) else None
        is_err_frame = (
            saw_error_event
            or str(obj.get("type") or "").lower() in ("error", "response.failed")
            or isinstance(obj.get("error"), (dict, str))
            or isinstance(nested_resp_err, (dict, str))
        )
        if not is_err_frame:
            continue
        err_obj = obj.get("error") if obj.get("error") is not None else nested_resp_err
        if isinstance(err_obj, dict):
            parts = [
                str(err_obj.get("type") or ""),
                str(err_obj.get("code") or ""),
                str(err_obj.get("status") or ""),
                str(err_obj.get("message") or ""),
            ]
            combined = " ".join(p for p in parts if p).strip()
        else:
            combined = str(err_obj or obj.get("message") or payload_str).strip()
        if combined and _RETRYABLE_SSE_ERROR_RE.search(combined) and not _NON_RETRYABLE_400_RE.search(combined):
            return combined[:160]
    return None


# ---- Cross-Chunk Sliding-Window Streaming Secret Redactor ----


class StreamSecretRedactor:
    """Byte-accurate streaming secret redactor with suffix-prefix overlap buffering.

    Prevents upstream API keys split across arbitrary TCP chunk boundaries from leaking
    during native SSE pass-through, while adding zero latency on normal non-matching chunks.
    """

    def __init__(self, secrets: Iterable[str], *, replacement: bytes = b"[REDACTED]") -> None:
        uniq: list[bytes] = []
        seen: set[bytes] = set()
        for s in secrets:
            val = str(s or "").strip()
            if len(val) < 8:
                continue
            b = val.encode("utf-8", errors="ignore")
            if len(b) >= 8 and b not in seen:
                seen.add(b)
                uniq.append(b)
        # Longest first so overlapping secrets redact cleanly.
        uniq.sort(key=len, reverse=True)
        self._secrets: tuple[bytes, ...] = tuple(uniq)
        self._max_secret_len = max((len(s) for s in uniq), default=0)
        self._replacement = replacement
        self._pending = b""

    @property
    def active(self) -> bool:
        return bool(self._secrets)

    def _suffix_prefix_overlap(self, data: bytes) -> int:
        if not data or not self._secrets:
            return 0
        max_check = min(len(data), self._max_secret_len - 1)
        if max_check <= 0:
            return 0
        best = 0
        for sec in self._secrets:
            limit = min(len(sec) - 1, max_check)
            if limit <= best:
                continue
            for n in range(limit, best, -1):
                if data.endswith(sec[:n]):
                    best = n
                    break
        return best

    def _redact_complete(self, data: bytes) -> bytes:
        out = data
        for sec in self._secrets:
            if sec in out:
                out = out.replace(sec, self._replacement)
        return out

    def feed(self, chunk: bytes) -> bytes:
        if not chunk:
            return b""
        if not self._secrets:
            return chunk
        buf = self._pending + chunk
        buf = self._redact_complete(buf)
        hold = self._suffix_prefix_overlap(buf)
        if hold > 0:
            self._pending = buf[-hold:]
            return buf[:-hold]
        self._pending = b""
        return buf

    def flush(self) -> bytes:
        if not self._pending:
            return b""
        out = self._redact_complete(self._pending)
        self._pending = b""
        return out


# ---- Anthropic /v1/messages/count_tokens Heuristic Estimator ----


def _estimate_text_tokens(text: str) -> int:
    if not text:
        return 0
    ascii_chars = 0
    non_ascii_chars = 0
    for ch in text:
        if ord(ch) < 128:
            ascii_chars += 1
        else:
            non_ascii_chars += 1
    return int(math.ceil(ascii_chars / 4.0 + non_ascii_chars / 1.5))


def _estimate_anthropic_content_tokens(content: Any) -> int:
    if isinstance(content, str):
        return _estimate_text_tokens(content)
    if not isinstance(content, list):
        return _estimate_text_tokens(json.dumps(content, ensure_ascii=False)) if content is not None else 0
    total = 0
    for block in content:
        if isinstance(block, str):
            total += _estimate_text_tokens(block)
            continue
        if not isinstance(block, dict):
            continue
        btype = str(block.get("type") or "").lower()
        if btype == "text":
            total += _estimate_text_tokens(str(block.get("text") or ""))
        elif btype == "thinking":
            total += _estimate_text_tokens(str(block.get("thinking") or ""))
        elif btype == "image":
            total += 1600
        elif btype == "document":
            total += 1200
        elif btype == "tool_use":
            total += _estimate_text_tokens(str(block.get("name") or "")) + 8
            total += _estimate_text_tokens(json.dumps(block.get("input") or {}, ensure_ascii=False))
        elif btype == "tool_result":
            total += 8 + _estimate_anthropic_content_tokens(block.get("content"))
        else:
            total += _estimate_text_tokens(json.dumps(block, ensure_ascii=False))
    return total


def estimate_anthropic_input_tokens(body: dict[str, Any]) -> int:
    """Estimate Anthropic `input_tokens` locally when upstream lacks `/v1/messages/count_tokens`."""
    if not isinstance(body, dict):
        return 1
    total = 0
    if "system" in body and body["system"] is not None:
        total += 6 + _estimate_anthropic_content_tokens(body["system"])
    msgs = body.get("messages")
    if isinstance(msgs, list):
        for msg in msgs:
            if not isinstance(msg, dict):
                continue
            total += 4 + _estimate_anthropic_content_tokens(msg.get("content"))
    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        total += 12
        for tool in tools:
            if isinstance(tool, dict):
                total += 8 + _estimate_text_tokens(json.dumps(tool, ensure_ascii=False))
    return max(1, total)


# ---- Channel-Isolated Prompt Cache Affinity Key ----

_OFFICIAL_OPENAI_HOSTS = frozenset({"api.openai.com", "chatgpt.com"})


def is_official_openai_base_url(base_url: str) -> bool:
    try:
        host = (urlsplit(str(base_url or "")).hostname or "").lower()
    except ValueError:
        return False
    return host in _OFFICIAL_OPENAI_HOSTS


def extract_client_cache_affinity(body: dict[str, Any], inbound_headers: dict[str, str] | None = None) -> tuple[str, bool]:
    """Return `(raw_key, came_from_body)` from request body or safe session affinity headers."""
    if isinstance(body, dict):
        raw_body_key = str(body.get("prompt_cache_key") or "").strip()
        if raw_body_key:
            return raw_body_key[:256], True
    if isinstance(inbound_headers, dict):
        for hdr in ("x-prompt-cache-key", "x-session-id", "session-id"):
            val = str(inbound_headers.get(hdr) or "").strip()
            if val:
                return val[:256], False
    return "", False


def derive_channel_prompt_cache_key(provider_id: str, raw_key: str) -> str:
    """Derive a deterministic channel-local Prompt Cache key without leaking raw client IDs."""
    digest = hashlib.sha256(f"{provider_id}\0{raw_key}".encode("utf-8")).hexdigest()[:32]
    return f"dai_pc_{digest}"
