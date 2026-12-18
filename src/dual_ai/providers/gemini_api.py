"""Google Gemini REST API adapter (`/v1beta/models` via header auth, never query-string keys)."""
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
from dual_ai.security import LOCAL_HOSTS, SecurityError, validate_endpoint, verify_provider_binding
from dual_ai.types import ProviderConfig, ProviderStatus


GEMINI_THINKING_BUDGETS: dict[str, int] = {
    "low": 1024,
    "medium": 4096,
    "high": 12288,
    "xhigh": 24576,
    "max": 24576,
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
            if status != 200 or not isinstance(body, dict):
                return None
            ids: set[str] = set()
            for item in body.get("models") or ():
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
            raise ProviderUnavailable(str(exc)) from None
        except ProviderUnavailable:
            raise
        except Exception:
            return None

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

    def invoke(
        self,
        prompt: str,
        *,
        model: str,
        effort: str | None = None,
        timeout_sec: int | None = None,
    ) -> tuple[str, str]:
        base_url = self._verify_channel()
        headers = self._headers()
        eff_timeout = timeout_sec or effort_timeout(effort, self.config.timeout_sec)

        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        }
        budget = GEMINI_THINKING_BUDGETS.get(effort or "")
        if budget:
            payload["generationConfig"] = {"thinkingConfig": {"thinkingBudget": budget}}

        path = f"/v1beta/models/{model}:generateContent"
        status, body, raw = safe_http_json("POST", base_url, path, headers=headers, body=payload, timeout_sec=eff_timeout)
        if status == 400 and "generationConfig" in payload and "thinking" in raw.lower():
            payload.pop("generationConfig", None)
            status, body, raw = safe_http_json("POST", base_url, path, headers=headers, body=payload, timeout_sec=eff_timeout)
        if status != 200 or not isinstance(body, dict):
            classify_error(f"HTTP {status} {raw[:300]}", self.provider_id, http_status=status)

        candidates = body.get("candidates") or []
        parts = (((candidates[0] if candidates else {}) or {}).get("content") or {}).get("parts") or []
        reply = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
        if not reply:
            classify_error("empty gemini response", self.provider_id)
        return model, reply
