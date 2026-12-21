"""Universal OpenAI-compatible HTTP Relay / Direct API / Ollama / vLLM adapter."""
from __future__ import annotations

import math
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


class OpenAICompatAdapter(ProviderAdapter):
    """Adapter for Sub2API, OneAPI, NewAPI, OpenRouter, DeepSeek, OpenAI, Ollama, vLLM."""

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
        headers = dict(self.config.extra_headers or {})
        need_key = bool(self.config.secret_ref or self.config.api_key_env or self._transient_api_key)
        key = resolve_provider_api_key(
            self.config,
            transient_key=self._transient_api_key,
            required=need_key,
        )
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _fetch_models(self, base_url: str, headers: dict[str, str]) -> set[str] | None:
        try:
            status, body, _ = safe_http_json("GET", base_url, "/v1/models", headers=headers, timeout_sec=10)
            if status in (401, 403):
                raise ProviderUnavailable(f"{self.provider_id} API 密钥鉴权失败 ({status})。")
            if status in (404, 405):
                # Host is reachable, but relay does not expose /v1/models (allow configured fallback_model)
                return None
            if status == 429:
                raise ProviderUnavailable(f"{self.provider_id} 探测受限流 (429)。")
            if status >= 500:
                raise ProviderUnavailable(f"{self.provider_id} 上游服务异常 (HTTP {status})。")
            if status != 200 or not isinstance(body, dict):
                raise ProviderUnavailable(f"{self.provider_id} /v1/models 返回非预期响应 (HTTP {status})。")
            items = body.get("data") or body.get("models") or []
            if not isinstance(items, list):
                raise ProviderUnavailable(f"{self.provider_id} /v1/models 返回结构异常（缺少模型列表）。")
            ids = {
                str(item.get("id") or item.get("slug") or "").strip()
                for item in items
                if isinstance(item, dict)
            }
            ids.discard("")
            return ids or None
        except SecurityError as exc:
            raise ProviderUnavailable(redact_secrets(str(exc))) from None
        except ProviderUnavailable:
            raise
        except Exception as exc:
            raise ProviderUnavailable(f"{self.provider_id} 无法连接或探测超时：{redact_secrets(str(exc))}") from None

    def _fetch_balance(self, base_url: str, headers: dict[str, str]) -> float | None:
        usage_path = self.config.usage_path.strip()
        if not usage_path:
            return None
        try:
            status, body, _ = safe_http_json("GET", base_url, usage_path, headers=headers, timeout_sec=8)
            if status != 200 or not isinstance(body, dict):
                return None
            candidates = [
                body.get("balance"),
                body.get("remaining_balance"),
                body.get("total_available"),
                (body.get("data") or {}).get("balance") if isinstance(body.get("data"), dict) else None,
                (body.get("data") or {}).get("total_available") if isinstance(body.get("data"), dict) else None,
            ]
            for amt in candidates:
                if isinstance(amt, (int, float)) and math.isfinite(amt):
                    return float(amt)
        except SecurityError as exc:
            raise ProviderUnavailable(str(exc)) from None
        except Exception:
            return None
        return None

    def check_status(self) -> ProviderStatus:
        t0 = time.monotonic()
        try:
            base_url = self._verify_channel()
            headers = self._headers()
            live_ids = self._fetch_models(base_url, headers)
            latency_ms = int((time.monotonic() - t0) * 1000)
            balance = self._fetch_balance(base_url, headers)
            caps, flagship, fast, large_ctx, source = build_ranked_catalog(
                live_ids,
                provider_id=self.provider_id,
                default_family=self.config.family or "codex",
                alias_override=self.provider_id,
                fallback_model=self.config.default_model or None,
                allowlist=self.config.model_allowlist or None,
                supports_responses_api=self.config.wire_api == "responses",
                pin_flagship=self.config.pin_flagship or None,
                pin_fast=self.config.pin_fast or None,
            )
            notices: list[str] = []
            available = bool(caps)
            if balance is not None and balance <= 0:
                available = False
                notices.append(f"{self.provider_id} API 余额不足，已暂停调用。")
            if not caps:
                notices.append(f"{self.provider_id} 未发现可用模型，请检查中转站 /v1/models 或配置 default_model。")
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or self.provider_id,
                available=available,
                auth_mode=self.config.auth_mode or ("api_key" if (self.config.secret_ref or self.config.api_key_env) else "local_gateway"),
                balance_usd=balance,
                latency_ms=latency_ms,
                discovery_source=source,
                models=caps,
                flagship=flagship,
                fast=fast,
                large_context=large_ctx,
                notices=notices,
            )
        except ProviderUnavailable as exc:
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or self.provider_id,
                available=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=str(exc),
                notices=[str(exc)],
            )

    def _extract_responses_text(self, body: Any) -> str:
        if not isinstance(body, dict):
            return ""
        if isinstance(body.get("output_text"), str) and body["output_text"].strip():
            return body["output_text"].strip()
        chunks: list[str] = []
        for item in body.get("output") or ():
            if not isinstance(item, dict):
                continue
            for part in item.get("content") or ():
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    chunks.append(part["text"])
        return "\n".join(c for c in chunks if c).strip()

    def _extract_chat_text(self, body: Any) -> str:
        if not isinstance(body, dict):
            return ""
        choices = body.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return ""
        msg = choices[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts = [str(p.get("text") or "") for p in content if isinstance(p, dict)]
            return "\n".join(p for p in parts if p).strip()
        return ""

    @staticmethod
    def _is_unsupported_param_400(status: int, body: Any, param_name: str, raw: str = "") -> bool:
        return is_param_rejection_400(status, body, raw, (param_name,))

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

        if self.config.wire_api == "responses":
            payload: dict[str, Any] = {"model": model, "input": prompt}
            if effort and effort != "default" and not suppress_thinking:
                payload["reasoning"] = {"effort": effort}
            status, body, raw = safe_http_json(
                "POST", base_url, "/v1/responses", headers=headers, body=payload, timeout_sec=eff_timeout
            )
            if "reasoning" in payload and self._is_unsupported_param_400(status, body, "reasoning", raw):
                payload.pop("reasoning", None)
                downgraded = "thinking"
                status, body, raw = safe_http_json(
                    "POST", base_url, "/v1/responses", headers=headers, body=payload, timeout_sec=eff_timeout
                )
            if status != 200:
                classify_error(f"HTTP {status} {raw[:300]}", self.provider_id, http_status=status)
            text = self._extract_responses_text(body)
            if not text:
                classify_error("empty responses payload", self.provider_id)
            actual = str((body or {}).get("model") or model)
            usage = extract_usage_from_json(body, "openai_responses")
            return InvokeResult(model=actual, text=text, usage=usage, downgraded_capability=downgraded)

        chat_payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
        }
        if effort and effort != "default" and not suppress_thinking:
            # Chat Completions natively accepts low/medium/high; gracefully map xhigh/max -> high
            mapped_eff = "high" if effort in ("xhigh", "max") else effort
            if mapped_eff in ("low", "medium", "high"):
                chat_payload["reasoning_effort"] = mapped_eff
        status, body, raw = safe_http_json(
            "POST", base_url, "/v1/chat/completions", headers=headers, body=chat_payload, timeout_sec=eff_timeout
        )
        if "reasoning_effort" in chat_payload and self._is_unsupported_param_400(status, body, "reasoning_effort", raw):
            chat_payload.pop("reasoning_effort", None)
            downgraded = "thinking"
            status, body, raw = safe_http_json(
                "POST", base_url, "/v1/chat/completions", headers=headers, body=chat_payload, timeout_sec=eff_timeout
            )
        if status != 200:
            classify_error(f"HTTP {status} {raw[:300]}", self.provider_id, http_status=status)
        text = self._extract_chat_text(body)
        if not text:
            classify_error("empty chat completions payload", self.provider_id)
        actual = str((body or {}).get("model") or model)
        usage = extract_usage_from_json(body, "openai")
        return InvokeResult(model=actual, text=text, usage=usage, downgraded_capability=downgraded)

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
