"""Official Antigravity (`agy`) CLI adapter with dynamic model parsing and strict credit guard."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dual_ai.config import detect_cli_binary
from dual_ai.discovery import parse_antigravity_models
from dual_ai.providers.base import (
    ProviderAdapter,
    ProviderUnavailable,
    classify_error,
    effort_timeout,
    run_isolated_cli,
)
from dual_ai.types import ProviderConfig, ProviderStatus


AGY_STRICT_SETTINGS: dict[str, Any] = {
    "modelProvider": "",
    "useG1Credits": False,
    "allowNonWorkspaceAccess": False,
    "permissions": {
        "deny": [
            "command(*)",
            "read_file(*)",
            "write_file(*)",
            "mcp(*)",
            "read_url(*)",
            "execute_url(*)",
        ]
    },
}


class AntigravityCLIAdapter(ProviderAdapter):
    """Discovers latest Gemini & Claude models from `agy models` and enforces useG1Credits=false."""

    def _binary(self) -> str:
        explicit = self.config.cli_path.strip()
        if explicit and Path(explicit).is_file():
            return explicit
        found = detect_cli_binary("agy")
        if not found:
            raise ProviderUnavailable("未找到 Antigravity CLI（agy）。")
        return found

    def _query_usage(self, binary: str) -> tuple[dict[str, float], list[str]]:
        remaining: dict[str, float] = {}
        notices: list[str] = []
        try:
            res = run_isolated_cli([binary, "usage", "--json"], timeout_sec=25)
            data = json.loads(res.stdout)
            if res.returncode != 0 or data.get("status") != "SUCCESS":
                notices.append("Google/Claude 额度查询未返回，本次仍严格禁用额外积分。")
                return remaining, notices
            seen_families: set[str] = set()
            for group in data.get("command", {}).get("data", {}).get("groups", []):
                for bucket in group.get("buckets", []):
                    prefix = str(bucket.get("id") or "").split("-")[0]
                    family = {"gemini": "gemini", "3p": "claude"}.get(prefix)
                    frac = bucket.get("remaining_fraction")
                    window = str(bucket.get("window") or "default")
                    if family and frac is not None:
                        seen_families.add(family)
                        remaining[f"{family}.{window}"] = round(100.0 * float(frac), 2)
            if not {"gemini", "claude"}.issubset(seen_families):
                notices.append("部分 Antigravity 额度未知，本次仍禁用额外积分。")
        except Exception:
            notices.append("部分 Antigravity 额度查询失败，本次仍禁用额外积分。")
        return remaining, notices

    def _query_models(self, binary: str) -> set[str]:
        res = run_isolated_cli([binary, "models"], timeout_sec=25)
        if res.returncode != 0:
            raise ProviderUnavailable("Antigravity 模型列表不可用，请检查 `agy login --status`。")
        out: set[str] = set()
        for line in res.stdout.splitlines():
            parts = line.strip().split()
            if parts and (parts[0].startswith("gemini-") or parts[0].startswith("claude-")):
                out.add(parts[0])
        return out

    def check_status(self) -> ProviderStatus:
        try:
            binary = self._binary()
            raw_ids = self._query_models(binary)
            remaining, notices = self._query_usage(binary)
            caps = parse_antigravity_models(raw_ids, provider_id=self.provider_id)
            flagship = next((c.slug for c in caps if c.alias == "neon"), caps[0].slug if caps else None)
            fast = next((c.slug for c in caps if c.alias == "hydrogen"), flagship)
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Antigravity CLI",
                available=bool(caps),
                auth_mode="oauth",
                remaining_percent=remaining,
                discovery_source="agy_models",
                models=caps,
                flagship=flagship,
                fast=fast,
                large_context=flagship,
                notices=notices,
                metadata={"raw_model_ids": sorted(raw_ids)},
            )
        except ProviderUnavailable as exc:
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Antigravity CLI",
                available=False,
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
        binary = self._binary()
        effective_timeout = timeout_sec or effort_timeout(effort, self.config.timeout_sec)
        print_timeout = f"{max(180, effective_timeout - 20)}s"
        cmd = [
            binary,
            "--model",
            model,
            "--disable-slash-commands",
            "--sandbox",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--settings",
            json.dumps(AGY_STRICT_SETTINGS, ensure_ascii=True),
            "--print-timeout",
            print_timeout,
        ]
        payload = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
        res = run_isolated_cli(cmd, payload, timeout_sec=effective_timeout)
        actual: str | None = None
        result: dict[str, Any] = {}
        for line in res.stdout.splitlines():
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("event") == "init":
                actual = (ev.get("init") or {}).get("model")
            elif ev.get("event") == "result":
                result = ev.get("result") or {}
        reply = str(result.get("response") or "").strip()
        if res.returncode != 0 or result.get("status") != "SUCCESS" or not reply:
            classify_error(res.stderr + " " + str(result.get("error") or ""), "Antigravity")
        if actual != model:
            raise RuntimeError(f"返回的 Antigravity 型号 ({actual}) 与请求 ({model}) 不一致，未采纳响应。")
        return actual, reply
