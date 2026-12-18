"""Provider registry mapping declarative ProviderConfig entries to concrete adapters."""
from __future__ import annotations

from dual_ai.providers.anthropic_compat import AnthropicCompatAdapter
from dual_ai.providers.antigravity_cli import AntigravityCLIAdapter
from dual_ai.providers.base import ProviderAdapter, ProviderLimitReached, ProviderUnavailable
from dual_ai.providers.claude_cli import ClaudeCodeCLIAdapter
from dual_ai.providers.codex_cli import CodexCLIAdapter
from dual_ai.providers.gemini_api import GeminiAPIAdapter
from dual_ai.providers.gemini_cli import GeminiCLIAdapter
from dual_ai.providers.openai_compat import OpenAICompatAdapter
from dual_ai.types import ProviderConfig


ADAPTER_CLASSES: dict[str, type[ProviderAdapter]] = {
    "codex_cli": CodexCLIAdapter,
    "antigravity_cli": AntigravityCLIAdapter,
    "claude_cli": ClaudeCodeCLIAdapter,
    "gemini_cli": GeminiCLIAdapter,
    "openai_compat": OpenAICompatAdapter,
    "anthropic_compat": AnthropicCompatAdapter,
    "gemini_api": GeminiAPIAdapter,
}


def create_adapter(config: ProviderConfig) -> ProviderAdapter:
    cls = ADAPTER_CLASSES.get(config.kind)
    if cls is None:
        raise ProviderUnavailable(f"未知的渠道适配器类型：{config.kind}")
    return cls(config)


def build_adapters(configs: list[ProviderConfig]) -> dict[str, ProviderAdapter]:
    adapters: dict[str, ProviderAdapter] = {}
    for cfg in sorted(configs, key=lambda c: c.priority):
        if not cfg.enabled:
            continue
        if cfg.kind in ADAPTER_CLASSES:
            adapters[cfg.id] = create_adapter(cfg)
    return adapters


__all__ = [
    "ADAPTER_CLASSES",
    "ProviderAdapter",
    "ProviderLimitReached",
    "ProviderUnavailable",
    "build_adapters",
    "create_adapter",
]
