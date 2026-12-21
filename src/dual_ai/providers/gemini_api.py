"""Google Gemini REST API adapter (`/v1beta/models` via header auth, never query-string keys)."""
from __future__ import annotations

import time
from typing import Any

from dual_ai.config import get_bindings_dir, provider_binding_settings
from dual_ai.discovery import build_ranked_catalog, parse_model_slug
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


GEMINI_THINKING_BUDGETS: dict[str, int] = {
    "low": 1024,
    "medium": 4096,
    "high": 12288,
    "xhigh": 24576,
    "max": 32768,
}
GEMINI_THINKING_LEVELS: dict[str, str] = {
    "low": "LOW",
    "medium": "MEDIUM",
    "high": "HIGH",
    "xhigh": "HIGH",
    "max": "HIGH",
}


class GeminiAPIAdapter(ProviderAdapter):
    """Adapter for official Google Gemini REST API or Gemini-compatible relays."""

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
            default_env="GEMINI_API_KEY",
            transient_key=self._transient_api_key,
            required=True,
        )
        # Strictly send key in HTTP header, NEVER in URL query params!
        headers = {"x-goog-api-key": key}
        headers.update(self.config.extra_headers or {})
        return headers

    def _fetch_models(self, base_url: str, headers: dict[str, str]) -> set[str] | None:
        try:
            status, body, _ = safe_http_json("GET", base_url, "/v1beta/models", headers=headers, timeout_sec=10)
            if status in (401, 403):
                raise ProviderUnavailable(f"{self.provider_id} API 密钥鉴权失败 ({status})。")
            if status in (404, 405):
                return None
            if status == 429:
                raise ProviderUnavailable(f"{self.provider_id} 探测受限流 (429)。")
            if status >= 500:
                raise ProviderUnavailable(f"{self.provider_id} 上游服务异常 (HTTP {status})。")
            if status != 200 or not isinstance(body, dict):
                raise ProviderUnavailable(f"{self.provider_id} /v1beta/models 返回非预期响应 (HTTP {status})。")
            models_raw = body.get("models")
            if models_raw is not None and not isinstance(models_raw, list):
                raise ProviderUnavailable(f"{self.provider_id} /v1beta/models 返回结构异常。")
            ids: set[str] = set()
            for item in models_raw or ():
                if not isinstance(item, dict):
                    continue
                methods = item.get("supportedGenerationMethods") or ()
                if methods and "generateContent" not in methods:
                    continue
                raw_name = str(item.get("name") or "").strip()
                slug = raw_name.split("/", 1)[-1] if raw_name.startswith("models/") else raw_name
                if slug:
                    ids.add(slug)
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
                default_family="gemini",
                alias_override=self.provider_id,
                fallback_model=self.config.default_model or "gemini-2.5-pro",
                allowlist=self.config.model_allowlist or None,
                pin_flagship=self.config.pin_flagship or None,
                pin_fast=self.config.pin_fast or None,
            )
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Gemini REST API",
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
                display_name=self.config.display_name or "Gemini REST API",
                available=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=str(exc),
                notices=[str(exc)],
            )

    @staticmethod
    def _build_thinking_config(model: str, effort: str | None) -> dict[str, Any] | None:
        if not effort or effort == "default":
            return None
        ver_key, _, _ = parse_model_slug(model)
        # Gemini 3+ supports thinkingLevel; Gemini 2.5 uses thinkingBudget
        if ver_key[1] >= 3:
            lvl = GEMINI_THINKING_LEVELS.get(effort)
            return {"thinkingLevel": lvl} if lvl else None
        budget = GEMINI_THINKING_BUDGETS.get(effort)
        return {"thinkingBudget": budget} if budget else None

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

        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        }
        tcfg = None if suppress_thinking else self._build_thinking_config(model, effort)
        if tcfg:
            payload["generationConfig"] = {"thinkingConfig": tcfg}

        path = f"/v1beta/models/{model}:generateContent"
        status, body, raw = safe_http_json("POST", base_url, path, headers=headers, body=payload, timeout_sec=eff_timeout)
        if (
            "generationConfig" in payload
            and is_param_rejection_400(status, body, raw, ("thinking", "thinkingLevel", "thinkingBudget", "thinkingConfig"))
        ):
            # If Gemini 3+ relay rejects thinkingLevel, try thinkingBudget once before stripping completely
            if "thinkingLevel" in (payload.get("generationConfig", {}).get("thinkingConfig") or {}):
                budget = GEMINI_THINKING_BUDGETS.get(effort or "")
                if budget:
                    payload["generationConfig"] = {"thinkingConfig": {"thinkingBudget": budget}}
                    status, body, raw = safe_http_json(
                        "POST", base_url, path, headers=headers, body=payload, timeout_sec=eff_timeout
                    )
            if (
                status == 400
                and is_param_rejection_400(status, body, raw, ("thinking", "thinkingBudget", "thinkingConfig"))
            ):
                payload.pop("generationConfig", None)
                downgraded = "thinking"
                status, body, raw = safe_http_json(
                    "POST", base_url, path, headers=headers, body=payload, timeout_sec=eff_timeout
                )
        if status != 200 or not isinstance(body, dict):
            classify_error(f"HTTP {status} {raw[:300]}", self.provider_id, http_status=status)

        candidates = body.get("candidates") or []
        parts = (((candidates[0] if candidates else {}) or {}).get("content") or {}).get("parts") or []
        reply = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
        if not reply:
            classify_error("empty gemini response", self.provider_id)
        usage = extract_usage_from_json(body, "gemini_api")
        return InvokeResult(model=model, text=reply, usage=usage, downgraded_capability=downgraded)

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
