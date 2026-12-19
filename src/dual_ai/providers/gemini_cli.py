"""Official Gemini CLI (`gemini`) adapter supporting Google OAuth or GEMINI_API_KEY."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dual_ai.config import detect_cli_binary
from dual_ai.providers.base import (
    ProviderAdapter,
    ProviderUnavailable,
    classify_error,
    effort_timeout,
    run_isolated_cli,
)
from dual_ai.sse_tap import extract_usage_from_json
from dual_ai.types import InvokeResult, ModelCapabilities, ProviderConfig, ProviderStatus


class GeminiCLIAdapter(ProviderAdapter):
    """Runs official Gemini CLI in headless read-only JSON mode."""

    def _binary(self) -> str:
        explicit = self.config.cli_path.strip()
        if explicit and Path(explicit).is_file():
            return explicit
        found = detect_cli_binary("gemini")
        if not found:
            raise ProviderUnavailable("未找到 Gemini CLI（gemini）。")
        return found

    def _probe_cli_capabilities(self, binary: str) -> dict[str, bool]:
        try:
            help_res = run_isolated_cli([binary, "--help"], timeout_sec=8)
            out = (help_res.stdout or "") + "\n" + (help_res.stderr or "")
            return {"supports_effort_flag": "--effort" in out}
        except Exception:
            return {"supports_effort_flag": False}

    def check_status(self) -> ProviderStatus:
        try:
            binary = self._binary()
            res = run_isolated_cli([binary, "--version"], timeout_sec=10)
            if res.returncode != 0:
                raise ProviderUnavailable("Gemini CLI 无法正常运行。")
            cli_caps = self._probe_cli_capabilities(binary)
            auth_mode = "api_key" if os.environ.get(self.config.api_key_env or "GEMINI_API_KEY") else "oauth"
            default_model = self.config.default_model or "gemini-2.5-pro"
            fast_model = str(self.config.extra.get("fast_model") or "gemini-2.5-flash")
            caps = [
                ModelCapabilities(
                    slug=default_model,
                    provider_id=self.provider_id,
                    family="gemini",
                    alias="neon",
                    display_name=f"{default_model} (Gemini CLI)",
                    tier="flagship",
                    priority=22,
                    default_effort="high",
                    supported_efforts=("low", "medium", "high"),
                    auto_efforts=("low", "medium", "high"),
                    verified=True,
                ),
                ModelCapabilities(
                    slug=fast_model,
                    provider_id=self.provider_id,
                    family="gemini",
                    alias="hydrogen",
                    display_name=f"{fast_model} (Gemini CLI)",
                    tier="fast",
                    priority=25,
                    default_effort="low",
                    supported_efforts=("low", "medium", "high"),
                    auto_efforts=("low", "medium", "high"),
                    verified=True,
                ),
            ]
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Gemini CLI",
                available=True,
                auth_mode=auth_mode,
                discovery_source="gemini_cli",
                models=caps,
                flagship=default_model,
                fast=fast_model,
                large_context=default_model,
                metadata={"cli_capabilities": cli_caps},
            )
        except ProviderUnavailable as exc:
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Gemini CLI",
                available=False,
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
        binary = self._binary()
        effective_timeout = timeout_sec or effort_timeout(effort, self.config.timeout_sec)
        cmd = [binary, "-m", model, "--output-format", "json"]
        cli_caps = (capability_hints or {}).get("cli_capabilities") or {}
        if effort and effort != "default" and cli_caps.get("supports_effort_flag"):
            mapped_eff = "high" if effort in ("xhigh", "max") else effort
            if mapped_eff in ("low", "medium", "high"):
                cmd.extend(["--effort", mapped_eff])
        pass_keys = (self.config.api_key_env or "GEMINI_API_KEY", "GOOGLE_API_KEY")
        res = run_isolated_cli(cmd, prompt, timeout_sec=effective_timeout, pass_env_keys=pass_keys)
        reply = ""
        usage = None
        try:
            data = json.loads(res.stdout)
            if isinstance(data, dict):
                reply = str(data.get("response") or data.get("text") or "").strip()
                usage = extract_usage_from_json(data, "gemini_cli")
        except ValueError:
            reply = res.stdout.strip()
        if res.returncode != 0 or not reply:
            classify_error(res.stderr + " " + res.stdout, "Gemini CLI")
        return InvokeResult(model=model, text=reply, usage=usage)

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
