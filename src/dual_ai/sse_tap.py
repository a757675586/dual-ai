"""Bounded side-car SSE usage tap, cross-protocol TokenUsage normalization, and 400 fingerprinting."""
from __future__ import annotations

import json
from typing import Any

from dual_ai.types import TokenUsage


MAX_SSE_LINE_BYTES = 65_536

_REJECTION_CUES = (
    "unsupported",
    "unknown",
    "unrecognized",
    "extra_forbidden",
    "not supported",
    "not allowed",
    "unexpected",
    "cannot be used",
    "invalid",
    "additional properties",
    "does not support",
)
_NON_PARAM_ERROR_CUES = (
    "rate limit",
    "quota",
    "context length",
    "context_length_exceeded",
    "maximum context",
    "overloaded",
    "insufficient_quota",
    "billing",
    "unauthorized",
    "authentication",
)


def is_param_rejection_400(
    status: int,
    body: Any,
    raw: str,
    param_keywords: tuple[str, ...],
) -> bool:
    """Precisely fingerprint HTTP 400 caused by an unsupported parameter (never rate/context errors)."""
    if status != 400:
        return False
    parts: list[str] = []
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            parts.extend([
                str(err.get("code") or ""),
                str(err.get("type") or ""),
                str(err.get("param") or ""),
                str(err.get("message") or ""),
            ])
        elif isinstance(err, str):
            parts.append(err)
        if isinstance(body.get("message"), str):
            parts.append(body["message"])
    if raw:
        parts.append(raw[:600])
    combined = " ".join(parts).lower()
    if not combined:
        return False
    if any(nc in combined for nc in _NON_PARAM_ERROR_CUES):
        return False
    has_param = any(kw.lower() in combined for kw in param_keywords)
    if not has_param:
        return False
    # Exact match on structured error.param is authoritative
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        err_param = str(body["error"].get("param") or "").lower()
        if err_param and any(kw.lower() in err_param for kw in param_keywords):
            return True
    return any(cue in combined for cue in _REJECTION_CUES)


def _safe_int(val: Any) -> int:
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def normalize_openai_usage(usage: Any, *, source: str = "openai") -> TokenUsage | None:
    """Normalize OpenAI Chat Completions, Responses API, or Codex CLI usage object."""
    if not isinstance(usage, dict):
        return None
    inp = _safe_int(_first_present(usage, "prompt_tokens", "input_tokens"))
    out = _safe_int(_first_present(usage, "completion_tokens", "output_tokens"))
    total = _safe_int(_first_present(usage, "total_tokens"))

    prompt_details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    comp_details = usage.get("completion_tokens_details") or usage.get("output_tokens_details") or {}
    cached_raw = _first_present(
        prompt_details if isinstance(prompt_details, dict) else {},
        "cached_tokens",
    )
    if cached_raw is None:
        cached_raw = _first_present(usage, "cached_input_tokens", "cached_tokens")
    cached = _safe_int(cached_raw)

    reasoning_raw = _first_present(
        comp_details if isinstance(comp_details, dict) else {},
        "reasoning_tokens",
    )
    if reasoning_raw is None:
        reasoning_raw = _first_present(usage, "reasoning_tokens", "reasoning_output_tokens", "thinking_tokens")
    reasoning = _safe_int(reasoning_raw)
    if inp == 0 and out == 0 and total == 0:
        return None
    return TokenUsage(
        input_tokens=inp,
        output_tokens=out,
        reasoning_tokens=reasoning,
        cached_tokens=cached,
        total_tokens=total,
        estimated=False,
        source=source,
    )


def normalize_anthropic_usage(usage: Any, *, source: str = "anthropic") -> TokenUsage | None:
    """Normalize Anthropic usage (input_tokens excludes cache -> add cache_read + cache_creation)."""
    if not isinstance(usage, dict):
        return None
    raw_in = _safe_int(usage.get("input_tokens"))
    cache_read = _safe_int(usage.get("cache_read_input_tokens"))
    cache_create = _safe_int(usage.get("cache_creation_input_tokens"))
    total_in = raw_in + cache_read + cache_create
    out = _safe_int(usage.get("output_tokens"))
    reasoning = _safe_int(usage.get("thinking_tokens") or usage.get("reasoning_tokens"))
    if total_in == 0 and out == 0:
        return None
    return TokenUsage(
        input_tokens=total_in,
        output_tokens=out,
        reasoning_tokens=reasoning,
        cached_tokens=cache_read,
        total_tokens=total_in + out,
        estimated=False,
        source=source,
    )


def normalize_gemini_usage(meta: Any, *, source: str = "gemini") -> TokenUsage | None:
    """Normalize Gemini usageMetadata (ensure output_tokens includes thoughtsTokenCount)."""
    if not isinstance(meta, dict):
        return None
    prompt = _safe_int(meta.get("promptTokenCount") or meta.get("prompt_tokens") or meta.get("prompt"))
    cand = _safe_int(meta.get("candidatesTokenCount") or meta.get("candidates") or meta.get("completion_tokens"))
    thoughts = _safe_int(meta.get("thoughtsTokenCount") or meta.get("thoughts") or meta.get("reasoning_tokens"))
    cached = _safe_int(meta.get("cachedContentTokenCount") or meta.get("cached"))
    raw_total = _safe_int(meta.get("totalTokenCount") or meta.get("total"))

    if raw_total > 0 and raw_total >= prompt + cand + thoughts:
        out = cand + thoughts
    elif raw_total > prompt + cand:
        out = raw_total - prompt
    else:
        out = max(cand + thoughts, cand)

    if prompt == 0 and out == 0 and raw_total == 0:
        return None
    return TokenUsage(
        input_tokens=prompt,
        output_tokens=out,
        reasoning_tokens=min(thoughts, out) if out > 0 else thoughts,
        cached_tokens=cached,
        total_tokens=prompt + out if (prompt + out) > 0 else raw_total,
        estimated=False,
        source=source,
    )


def extract_usage_from_json(body: Any, protocol: str = "openai") -> TokenUsage | None:
    """Extract normalized TokenUsage from a completed JSON response across all protocols & CLIs."""
    if not isinstance(body, dict):
        return None
    proto = str(protocol or "openai").lower()
    if proto in ("anthropic", "claude_cli"):
        u = body.get("usage")
        if isinstance(u, dict):
            return normalize_anthropic_usage(u, source=proto)
        # Claude CLI also sometimes reports modelUsage dict
        mu = body.get("modelUsage")
        if isinstance(mu, dict):
            agg_in = agg_out = agg_cr = agg_cc = 0
            for item in mu.values():
                if isinstance(item, dict):
                    agg_in += _safe_int(item.get("inputTokens") or item.get("input_tokens"))
                    agg_out += _safe_int(item.get("outputTokens") or item.get("output_tokens"))
                    agg_cr += _safe_int(item.get("cacheReadInputTokens") or item.get("cache_read_input_tokens"))
                    agg_cc += _safe_int(item.get("cacheCreationInputTokens") or item.get("cache_creation_input_tokens"))
            if (agg_in + agg_cr + agg_cc + agg_out) > 0:
                return TokenUsage(
                    input_tokens=agg_in + agg_cr + agg_cc,
                    output_tokens=agg_out,
                    cached_tokens=agg_cr,
                    estimated=False,
                    source=proto,
                )
        return None

    if proto in ("gemini", "gemini_api"):
        meta = body.get("usageMetadata") or body.get("usage_metadata")
        if isinstance(meta, dict):
            return normalize_gemini_usage(meta, source=proto)
        return None

    if proto == "gemini_cli":
        stats = body.get("stats")
        if isinstance(stats, dict):
            models = stats.get("models")
            if isinstance(models, dict):
                p_sum = c_sum = t_sum = ca_sum = tot_sum = 0
                for item in models.values():
                    toks = (item.get("tokens") if isinstance(item, dict) else None) or {}
                    if isinstance(toks, dict):
                        p_sum += _safe_int(toks.get("prompt") or toks.get("input"))
                        c_sum += _safe_int(toks.get("candidates") or toks.get("output"))
                        t_sum += _safe_int(toks.get("thoughts"))
                        ca_sum += _safe_int(toks.get("cached"))
                        tot_sum += _safe_int(toks.get("total"))
                if (p_sum + c_sum + t_sum + tot_sum) > 0:
                    return normalize_gemini_usage(
                        {
                            "promptTokenCount": p_sum,
                            "candidatesTokenCount": c_sum,
                            "thoughtsTokenCount": t_sum,
                            "cachedContentTokenCount": ca_sum,
                            "totalTokenCount": tot_sum,
                        },
                        source="gemini_cli",
                    )
        return None

    if proto == "antigravity_cli":
        u = (
            body.get("usage")
            or body.get("token_usage")
            or body.get("usageMetadata")
            or body.get("usage_metadata")
            or body.get("stats")
        )
        if isinstance(u, dict):
            if "models" in u and isinstance(u.get("models"), dict):
                return extract_usage_from_json({"stats": u}, "gemini_cli")
            if "promptTokenCount" in u or "candidatesTokenCount" in u:
                return normalize_gemini_usage(u, source="antigravity_cli")
            if "cache_read_input_tokens" in u:
                return normalize_anthropic_usage(u, source="antigravity_cli")
            return normalize_openai_usage(u, source="antigravity_cli")
        return None

    # OpenAI Chat / Responses / Codex CLI
    u = body.get("usage")
    if isinstance(u, dict):
        return normalize_openai_usage(u, source=proto)
    resp_obj = body.get("response")
    if isinstance(resp_obj, dict) and isinstance(resp_obj.get("usage"), dict):
        return normalize_openai_usage(resp_obj["usage"], source=proto)
    return None


class BoundedSSETap:
    """Zero-blocking side-car SSE parser extracting exact cross-protocol token usage.

    Handles arbitrary TCP chunk splits, CRLF/LF/CR endings, multi-line `data:` events,
    and split UTF-8 sequences with a strict 64KB per-event/line cap.
    """

    def __init__(self, protocol: str = "openai") -> None:
        self.protocol = str(protocol or "openai").lower()
        self._line_buf = bytearray()
        self._event_data: list[bytes] = []
        self._event_bytes = 0
        self._skipping_line = False
        self._skipping_event = False
        self._saw_cr = False
        self._total_bytes = 0
        # OpenAI / Gemini latest captured usage
        self._usage: TokenUsage | None = None
        # Anthropic split-frame accumulator (message_start + final message_delta)
        self._anth_raw_in = 0
        self._anth_cache_read = 0
        self._anth_cache_create = 0
        self._anth_out = 0
        self._anth_reasoning = 0
        self._anth_seen = False

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        self._total_bytes += len(chunk)
        mv = memoryview(chunk)
        n = len(mv)
        i = 0
        if self._saw_cr and n > 0 and mv[0] == 10:  # '\n' following trailing '\r'
            i = 1
        self._saw_cr = False

        while i < n:
            b = mv[i]
            if b == 10 or b == 13:  # '\n' or '\r'
                if b == 13:
                    if i + 1 < n and mv[i + 1] == 10:
                        i += 2
                    else:
                        if i + 1 == n:
                            self._saw_cr = True
                        i += 1
                else:
                    i += 1
                if self._skipping_line:
                    self._skipping_line = False
                    self._line_buf.clear()
                    self._skipping_event = True
                else:
                    line = bytes(self._line_buf)
                    self._line_buf.clear()
                    self._handle_line(line)
                continue

            # Scan contiguous non-newline slice in bulk for speed
            j = i + 1
            while j < n and mv[j] != 10 and mv[j] != 13:
                j += 1
            if not self._skipping_line:
                seg_len = j - i
                if len(self._line_buf) + seg_len > MAX_SSE_LINE_BYTES:
                    self._line_buf.clear()
                    self._skipping_line = True
                else:
                    self._line_buf.extend(mv[i:j])
            i = j

    def _handle_line(self, raw_line: bytes) -> None:
        if not raw_line:
            # Blank line marks end of an SSE event
            self._flush_event()
            return
        if raw_line.startswith(b":"):  # SSE comment heartbeat
            return
        if self._skipping_event:
            return
        if raw_line.startswith(b"data:"):
            payload = raw_line[5:]
            if payload.startswith(b" "):
                payload = payload[1:]
            if self._event_bytes + len(payload) > MAX_SSE_LINE_BYTES:
                self._event_data.clear()
                self._event_bytes = 0
                self._skipping_event = True
                return
            self._event_data.append(payload)
            self._event_bytes += len(payload)

    def _flush_event(self) -> None:
        if self._skipping_event:
            self._skipping_event = False
            self._event_data.clear()
            self._event_bytes = 0
            return
        if not self._event_data:
            return
        payload_bytes = b"\n".join(self._event_data).strip()
        self._event_data.clear()
        self._event_bytes = 0
        self._process_payload(payload_bytes)

    def _process_payload(self, payload_bytes: bytes) -> None:
        if not payload_bytes or payload_bytes == b"[DONE]":
            return
        if (
            b"usage" not in payload_bytes
            and b"message_start" not in payload_bytes
            and b"message_delta" not in payload_bytes
            and b"response.completed" not in payload_bytes
        ):
            return
        try:
            obj = json.loads(payload_bytes.decode("utf-8", errors="strict"))
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(obj, dict):
            return

        if self.protocol == "anthropic":
            etype = str(obj.get("type") or "")
            if etype == "message_start":
                msg = obj.get("message")
                u = msg.get("usage") if isinstance(msg, dict) else None
                if isinstance(u, dict):
                    self._anth_seen = True
                    self._anth_raw_in = _safe_int(u.get("input_tokens"))
                    self._anth_cache_read = _safe_int(u.get("cache_read_input_tokens"))
                    self._anth_cache_create = _safe_int(u.get("cache_creation_input_tokens"))
                    self._anth_out = max(self._anth_out, _safe_int(u.get("output_tokens")))
            elif etype == "message_delta":
                u = obj.get("usage")
                if isinstance(u, dict):
                    self._anth_seen = True
                    if "output_tokens" in u:
                        self._anth_out = _safe_int(u.get("output_tokens"))
                    if "input_tokens" in u and _safe_int(u.get("input_tokens")) > 0:
                        self._anth_raw_in = _safe_int(u.get("input_tokens"))
                    if "cache_read_input_tokens" in u:
                        self._anth_cache_read = _safe_int(u.get("cache_read_input_tokens"))
                    if "cache_creation_input_tokens" in u:
                        self._anth_cache_create = _safe_int(u.get("cache_creation_input_tokens"))
                    if "thinking_tokens" in u or "reasoning_tokens" in u:
                        self._anth_reasoning = _safe_int(u.get("thinking_tokens") or u.get("reasoning_tokens"))
            return

        if self.protocol == "gemini":
            meta = obj.get("usageMetadata") or obj.get("usage_metadata")
            if isinstance(meta, dict):
                parsed = normalize_gemini_usage(meta, source="gemini_sse")
                if parsed is not None:
                    self._usage = parsed
            return

        # OpenAI Responses SSE (`response.completed` -> `response.usage`)
        resp_obj = obj.get("response")
        if isinstance(resp_obj, dict) and isinstance(resp_obj.get("usage"), dict):
            parsed = normalize_openai_usage(resp_obj["usage"], source="openai_responses_sse")
            if parsed is not None:
                self._usage = parsed
            return

        # OpenAI Chat Completions SSE (final chunk with `choices: []` and `usage`)
        u = obj.get("usage")
        if isinstance(u, dict):
            parsed = normalize_openai_usage(u, source=f"{self.protocol}_sse")
            if parsed is not None:
                self._usage = parsed

    def finalize(self, *, fallback_input_tokens: int = 0) -> TokenUsage | None:
        if self._line_buf and not self._skipping_line:
            self._handle_line(bytes(self._line_buf))
            self._line_buf.clear()
        self._flush_event()

        if self.protocol == "anthropic" and self._anth_seen:
            total_in = self._anth_raw_in + self._anth_cache_read + self._anth_cache_create
            if total_in > 0 or self._anth_out > 0:
                return TokenUsage(
                    input_tokens=total_in,
                    output_tokens=self._anth_out,
                    reasoning_tokens=self._anth_reasoning,
                    cached_tokens=self._anth_cache_read,
                    estimated=False,
                    source="anthropic_sse",
                )

        if self._usage is not None and not self._usage.is_empty():
            return self._usage

        if self._total_bytes > 0 or fallback_input_tokens > 0:
            est_out = max(1, self._total_bytes // 10) if self._total_bytes > 0 else 0
            return TokenUsage(
                input_tokens=max(0, int(fallback_input_tokens)),
                output_tokens=est_out,
                estimated=True,
                source=f"{self.protocol}_sse_est",
            )
        return None
