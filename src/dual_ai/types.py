"""Core typed data models for Dual AI Swarm (zero external dependencies)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")
WORKFLOW_PHASES: tuple[str, ...] = ("plan", "route", "review", "verify")


@dataclass(frozen=True)
class ModelCapabilities:
    """Explicit capability declaration for a discovered model."""

    slug: str
    provider_id: str
    family: str  # "codex" | "openai" | "gemini" | "claude" | "custom"
    alias: str  # e.g. "codex", "carbon", "neon", "hydrogen", "opus", "sonnet", or provider_id
    display_name: str = ""
    version_key: tuple[int, ...] = (0,)
    version_str: str = ""
    tier: str = "general"  # "flagship" | "fast" | "large_context" | "general"
    priority: int = 500
    context_window: int | None = None
    default_effort: str = "medium"
    supported_efforts: tuple[str, ...] = ("low", "medium", "high")
    auto_efforts: tuple[str, ...] = ("low", "medium", "high")
    effort_model_map: dict[str, str] = field(default_factory=dict)
    supports_responses_api: bool = False
    supports_thinking: bool = True
    verified: bool = True
    description: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "provider_id": self.provider_id,
            "family": self.family,
            "alias": self.alias,
            "display_name": self.display_name or self.slug,
            "version": self.version_str,
            "tier": self.tier,
            "context_window": self.context_window,
            "default_effort": self.default_effort,
            "supported_efforts": list(self.supported_efforts),
            "verified": self.verified,
        }


@dataclass
class ProviderConfig:
    """Declarative configuration for a CLI, relay/API, or local gateway provider."""

    id: str
    kind: str  # codex_cli | antigravity_cli | claude_cli | gemini_cli | openai_compat | anthropic_compat | gemini_api
    enabled: bool = True
    display_name: str = ""
    family: str = ""  # codex | gemini | claude | custom
    auth_mode: str = "auto"  # auto | oauth | api_key | custom_gateway | local_gateway
    base_url: str = ""
    api_key_env: str = ""
    wire_api: str = "chat_completions"  # chat_completions | responses | messages | generate_content
    default_model: str = ""
    model_allowlist: list[str] = field(default_factory=list)
    extra_headers: dict[str, str] = field(default_factory=dict)
    cli_path: str = ""
    usage_path: str = ""
    secret_ref: str = ""
    allow_paid_fallback: bool = False
    timeout_sec: int = 200
    priority: int = 50
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProviderConfig:
        known = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in (data or {}).items() if k in known}
        return cls(**filtered)


@dataclass
class ProviderStatus:
    """Live availability, quota, and discovered capability catalog for a provider."""

    provider_id: str
    kind: str
    available: bool
    auth_mode: str = "unknown"
    display_name: str = ""
    remaining_percent: dict[str, float] = field(default_factory=dict)
    balance_usd: float | None = None
    discovery_source: str = "none"
    models: list[ModelCapabilities] = field(default_factory=list)
    flagship: str | None = None
    fast: str | None = None
    large_context: str | None = None
    notices: list[str] = field(default_factory=list)
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    latency_ms: int | None = None
    has_key: bool = False
    key_source: str = ""
    key_hint: str = ""
    base_url: str = ""
    api_key_env: str = ""
    wire_api: str = ""
    usage_path: str = ""
    priority: int = 50
    allow_paid_fallback: bool = False
    default_model: str = ""
    family: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "kind": self.kind,
            "display_name": self.display_name or self.provider_id,
            "enabled": self.enabled,
            "available": self.available,
            "auth_mode": self.auth_mode,
            "remaining_percent": self.remaining_percent,
            "balance_usd": self.balance_usd,
            "latency_ms": self.latency_ms,
            "has_key": self.has_key,
            "key_source": self.key_source,
            "key_hint": self.key_hint,
            "base_url": self.base_url,
            "api_key_env": self.api_key_env,
            "wire_api": self.wire_api,
            "usage_path": self.usage_path,
            "priority": self.priority,
            "allow_paid_fallback": self.allow_paid_fallback,
            "default_model": self.default_model,
            "family": self.family,
            "discovery_source": self.discovery_source,
            "flagship": self.flagship,
            "fast": self.fast,
            "large_context": self.large_context,
            "model_count": len(self.models),
            "models": [m.to_public_dict() for m in self.models[:32]],
            "notices": list(self.notices),
            "error": self.error,
        }


@dataclass
class RouteDecision:
    """Resolved model, provider, effort, and transparent rationale for a single worker hop."""

    alias: str
    provider_id: str
    model: str
    effort: str
    tier: str
    reason: str
    clamped: bool = False
    family: str = ""
    role_tag: str = ""
    display_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WorkerResult:
    """Normalized read-only worker execution outcome."""

    alias: str
    provider_id: str
    model: str
    effort: str
    response: str
    duration_ms: int
    role_tag: str = ""
    stage: str = "review"
    routing_reason: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RunEvent:
    """Event emitted to the HUD SSE bus and persisted to JSONL history."""

    run_id: str
    seq: int
    ts: float
    elapsed_sec: float
    type: str
    phase: str  # plan | route | review | verify
    node: str = ""  # hub | codex | carbon | neon | hydrogen | opus | sonnet | <custom>
    model: str = ""
    effort: str = ""
    summary: str = ""
    files: list[str] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
