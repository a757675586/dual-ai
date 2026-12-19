"""Official Claude Code CLI (`claude`) adapter supporting Pro/Max OAuth or ANTHROPIC_API_KEY."""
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


class ClaudeCodeCLIAdapter(ProviderAdapter):
    """Runs official Claude Code CLI in strict read-only single-turn JSON mode."""

    def _binary(self) -> str:
        explicit = self.config.cli_path.strip()
        if explicit and Path(explicit).is_file():
            return explicit
        found = detect_cli_binary("claude")
        if not found:
            raise ProviderUnavailable("未找到 Claude Code CLI（claude）。")
        return found

    def _probe_cli_capabilities(self, binary: str) -> dict[str, bool]:
        """Probe CLI flags once during discovery/warmup, never on the hot invoke path."""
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
                raise ProviderUnavailable("Claude Code CLI 无法正常运行。")
            cli_caps = self._probe_cli_capabilities(binary)
            auth_mode = "api_key" if os.environ.get(self.config.api_key_env or "ANTHROPIC_API_KEY") else "oauth"
            caps = [
                ModelCapabilities(
                    slug="opus",
                    provider_id=self.provider_id,
                    family="claude",
                    alias="opus",
                    display_name="Claude Opus (CLI Latest)",
                    tier="flagship",
                    priority=15,
                    default_effort="high",
                    supported_efforts=("low", "medium", "high"),
                    auto_efforts=("low", "medium", "high"),
                    verified=True,
                ),
                ModelCapabilities(
                    slug="sonnet",
                    provider_id=self.provider_id,
                    family="claude",
                    alias="sonnet",
                    display_name="Claude Sonnet (CLI Latest)",
                    tier="fast",
                    priority=20,
                    default_effort="medium",
                    supported_efforts=("low", "medium", "high"),
                    auto_efforts=("low", "medium", "high"),
                    verified=True,
                ),
            ]
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Claude Code CLI",
                available=True,
                auth_mode=auth_mode,
                discovery_source="claude_cli_aliases",
                models=caps,
                flagship="opus",
                fast="sonnet",
                large_context="sonnet",
                metadata={"cli_capabilities": cli_caps},
            )
        except ProviderUnavailable as exc:
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Claude Code CLI",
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
        cmd = [
            binary,
            "-p",
            "--output-format",
            "json",
            "--model",
            model,
            "--max-turns",
            "1",
            "--tools",
            "",
        ]
        cli_caps = (capability_hints or {}).get("cli_capabilities") or {}
        if effort and effort != "default" and cli_caps.get("supports_effort_flag"):
            mapped_eff = "high" if effort in ("xhigh", "max") else effort
            if mapped_eff in ("low", "medium", "high"):
                cmd.extend(["--effort", mapped_eff])
        pass_keys = (self.config.api_key_env or "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL")
        res = run_isolated_cli(cmd, prompt, timeout_sec=effective_timeout, pass_env_keys=pass_keys)
        reply = ""
        actual_model = model
        usage = None
        try:
            data = json.loads(res.stdout)
            if isinstance(data, dict):
                reply = str(data.get("result") or data.get("content") or "").strip()
                if isinstance(data.get("model"), str):
                    actual_model = data["model"]
                usage = extract_usage_from_json(data, "claude_cli")
        except ValueError:
            reply = res.stdout.strip()
        if res.returncode != 0 or not reply:
            classify_error(res.stderr + " " + res.stdout, "Claude Code CLI")
        return InvokeResult(model=actual_model, text=reply, usage=usage)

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
