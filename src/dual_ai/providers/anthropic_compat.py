"""Universal Anthropic-compatible HTTP API / Relay adapter (`/v1/messages`)."""
from __future__ import annotations

import time
from typing import Any

from dual_ai.config import get_bindings_dir, provider_binding_settings
from dual_ai.discovery import build_ranked_catalog
from dual_ai.providers.base import (
    ProviderAdapter,
    ProviderUnavailable,
    classify_error,
    effort_timeout,
    resolve_provider_api_key,
    safe_http_json,
)
from dual_ai.security import LOCAL_HOSTS, SecurityError, redact_secrets, validate_endpoint, verify_provider_binding
from dual_ai.sse_tap import extract_usage_from_json, is_param_rejection_400
from dual_ai.types import InvokeResult, ProviderConfig, ProviderStatus


THINKING_BUDGETS: dict[str, int] = {
    "low": 1024,
    "medium": 4096,
    "high": 10240,
    "xhigh": 16384,
    "max": 24576,
}


class AnthropicCompatAdapter(ProviderAdapter):
    """Adapter for official Anthropic API and Anthropic-compatible relay gateways."""

    def _verify_channel(self) -> str:
        try:
            parsed = validate_endpoint(self.config.base_url, allow_path=True)
            if self._verify_binding:
                is_local = (parsed.hostname or "").lower() in LOCAL_HOSTS
                binding_file = get_bindings_dir() / f"{self.provider_id}.sha256"
                verify_provider_binding(
                    binding_file,
                    self.provider_id,
                    provider_binding_settings(self.config),
                    require_binding=not is_local,
                )
        except SecurityError as exc:
            raise ProviderUnavailable(str(exc)) from None
        return self.config.base_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        key = resolve_provider_api_key(
            self.config,
            default_env="ANTHROPIC_API_KEY",
            transient_key=self._transient_api_key,
            required=True,
        )
        headers = {
            "x-api-key": key,
            "anthropic-version": str(self.config.extra.get("anthropic_version") or "2023-06-01"),
        }
        headers.update(self.config.extra_headers or {})
        return headers

    def _fetch_models(self, base_url: str, headers: dict[str, str]) -> set[str] | None:
        try:
            status, body, _ = safe_http_json("GET", base_url, "/v1/models", headers=headers, timeout_sec=10)
            if status in (401, 403):
                raise ProviderUnavailable(f"{self.provider_id} API 密钥鉴权失败 ({status})。")
            if status in (404, 405):
                # Many Anthropic-compatible relays do not implement GET /v1/models even when reachable
                return None
            if status == 429:
                raise ProviderUnavailable(f"{self.provider_id} 探测受限流 (429)。")
            if status >= 500:
                raise ProviderUnavailable(f"{self.provider_id} 上游服务异常 (HTTP {status})。")
            if status != 200 or not isinstance(body, dict):
                raise ProviderUnavailable(f"{self.provider_id} /v1/models 返回非预期响应 (HTTP {status})。")
            items = body.get("data") or []
            if not isinstance(items, list):
                raise ProviderUnavailable(f"{self.provider_id} /v1/models 返回结构异常。")
            ids = {str(item.get("id") or "").strip() for item in items if isinstance(item, dict)}
            ids.discard("")
            return ids or None
        except SecurityError as exc:
            raise ProviderUnavailable(redact_secrets(str(exc))) from None
        except ProviderUnavailable:
            raise
        except Exception as exc:
            raise ProviderUnavailable(f"{self.provider_id} 无法连接或探测超时：{redact_secrets(str(exc))}") from None

    def check_status(self) -> ProviderStatus:
        t0 = time.monotonic()
        try:
            base_url = self._verify_channel()
            headers = self._headers()
            live_ids = self._fetch_models(base_url, headers)
            latency_ms = int((time.monotonic() - t0) * 1000)
            caps, flagship, fast, large_ctx, source = build_ranked_catalog(
                live_ids,
                provider_id=self.provider_id,
                default_family="claude",
                alias_override=self.provider_id,
                fallback_model=self.config.default_model or "claude-sonnet-4-5",
                allowlist=self.config.model_allowlist or None,
                pin_flagship=self.config.pin_flagship or None,
                pin_fast=self.config.pin_fast or None,
            )
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Anthropic API",
                available=bool(caps),
                auth_mode=self.config.auth_mode or "api_key",
                latency_ms=latency_ms,
                discovery_source=source,
                models=caps,
                flagship=flagship,
                fast=fast,
                large_context=large_ctx,
            )
        except ProviderUnavailable as exc:
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Anthropic API",
                available=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=str(exc),
                notices=[str(exc)],
            )

    def invoke_with_usage(
        self,
        prompt: str,
        *,
        model: str,
        effort: str | None = None,
        timeout_sec: int | None = None,
        capability_hints: dict[str, Any] | None = None,
    ) -> InvokeResult:
        base_url = self._verify_channel()
        headers = self._headers()
        eff_timeout = timeout_sec or effort_timeout(effort, self.config.timeout_sec)
        hints = capability_hints or {}
        suppress_thinking = bool(hints.get("suppress_thinking", False))
        downgraded: str | None = None

        budget = None if suppress_thinking else THINKING_BUDGETS.get(effort or "")
        max_tokens = (budget + 4096) if budget else 4096
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if budget:
            payload["thinking"] = {"type": "enabled", "budget_tokens": budget}

        status, body, raw = safe_http_json(
            "POST", base_url, "/v1/messages", headers=headers, body=payload, timeout_sec=eff_timeout
        )
        if "thinking" in payload and is_param_rejection_400(status, body, raw, ("thinking", "budget_tokens")):
            payload.pop("thinking", None)
            payload["max_tokens"] = 4096
            downgraded = "thinking"
            status, body, raw = safe_http_json(
                "POST", base_url, "/v1/messages", headers=headers, body=payload, timeout_sec=eff_timeout
            )
        if status != 200 or not isinstance(body, dict):
            classify_error(f"HTTP {status} {raw[:300]}", self.provider_id, http_status=status)

        parts = [
            str(block.get("text") or "")
            for block in (body.get("content") or ())
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        reply = "\n".join(p for p in parts if p).strip()
        if not reply:
            classify_error("empty anthropic response", self.provider_id)
        usage = extract_usage_from_json(body, "anthropic")
        return InvokeResult(
            model=str(body.get("model") or model),
            text=reply,
            usage=usage,
            downgraded_capability=downgraded,
        )

    def invoke(
        self,
        prompt: str,
        *,
        model: str,
        effort: str | None = None,
        timeout_sec: int | None = None,
    ) -> tuple[str, str]:
        res = self.invoke_with_usage(prompt, model=model, effort=effort, timeout_sec=timeout_sec)
        return res.model, res.text
