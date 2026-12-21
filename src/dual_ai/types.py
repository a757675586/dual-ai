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
            "supports_thinking": self.supports_thinking,
            "verified": self.verified,
        }

    def to_cache_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "provider_id": self.provider_id,
            "family": self.family,
            "alias": self.alias,
            "display_name": self.display_name or self.slug,
            "version_key": list(self.version_key),
            "version_str": self.version_str,
            "tier": self.tier,
            "priority": self.priority,
            "context_window": self.context_window,
            "default_effort": self.default_effort,
            "supported_efforts": list(self.supported_efforts),
            "auto_efforts": list(self.auto_efforts),
            "effort_model_map": dict(self.effort_model_map),
            "supports_responses_api": self.supports_responses_api,
            "supports_thinking": self.supports_thinking,
            "verified": self.verified,
            "description": self.description,
        }

    @classmethod
    def from_cache_dict(cls, data: dict[str, Any], *, provider_id: str = "") -> ModelCapabilities:
        raw = data if isinstance(data, dict) else {}
        ver_raw = raw.get("version_key")
        if isinstance(ver_raw, (list, tuple)) and ver_raw:
            ver_key = tuple(int(x) for x in ver_raw if isinstance(x, (int, float))) or (0,)
        else:
            ver_key = (0,)
        sup = tuple(str(x).strip().lower() for x in (raw.get("supported_efforts") or ()) if str(x).strip()) or (
            "low",
            "medium",
            "high",
        )
        auto = tuple(str(x).strip().lower() for x in (raw.get("auto_efforts") or ()) if str(x).strip()) or sup
        emap_raw = raw.get("effort_model_map")
        emap = (
            {str(k).strip().lower(): str(v).strip() for k, v in emap_raw.items() if str(k).strip() and str(v).strip()}
            if isinstance(emap_raw, dict)
            else {}
        )
        ctx = raw.get("context_window")
        return cls(
            slug=str(raw.get("slug") or "").strip(),
            provider_id=str(raw.get("provider_id") or provider_id).strip(),
            family=str(raw.get("family") or "custom").strip(),
            alias=str(raw.get("alias") or raw.get("provider_id") or provider_id).strip(),
            display_name=str(raw.get("display_name") or raw.get("slug") or "").strip(),
            version_key=ver_key,
            version_str=str(raw.get("version_str") or raw.get("version") or "").strip(),
            tier=str(raw.get("tier") or "general").strip(),
            priority=int(raw.get("priority") or 500),
            context_window=int(ctx) if isinstance(ctx, (int, float)) and ctx > 0 else None,
            default_effort=str(raw.get("default_effort") or "medium").strip().lower(),
            supported_efforts=sup,
            auto_efforts=auto,
            effort_model_map=emap,
            supports_responses_api=bool(raw.get("supports_responses_api", False)),
            supports_thinking=bool(raw.get("supports_thinking", True)),
            verified=bool(raw.get("verified", True)),
            description=str(raw.get("description") or ""),
        )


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
    pin_flagship: str = ""
    pin_fast: str = ""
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
class TokenUsage:
    """Normalized cross-protocol token accounting.

    Invariants:
    - input_tokens includes cached_tokens (and Anthropic cache_creation_input_tokens).
    - output_tokens includes reasoning_tokens.
    - total_tokens == input_tokens + output_tokens.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    estimated: bool = False
    source: str = ""

    def __post_init__(self) -> None:
        self.input_tokens = max(0, int(self.input_tokens or 0))
        self.output_tokens = max(0, int(self.output_tokens or 0))
        self.reasoning_tokens = max(0, int(self.reasoning_tokens or 0))
        self.cached_tokens = max(0, int(self.cached_tokens or 0))
        if self.cached_tokens > self.input_tokens and self.input_tokens > 0:
            self.cached_tokens = self.input_tokens
        elif self.cached_tokens > self.input_tokens and self.input_tokens == 0:
            self.input_tokens = self.cached_tokens
        if self.reasoning_tokens > self.output_tokens and self.output_tokens > 0:
            self.reasoning_tokens = self.output_tokens
        elif self.reasoning_tokens > self.output_tokens and self.output_tokens == 0:
            self.output_tokens = self.reasoning_tokens
        summed = self.input_tokens + self.output_tokens
        raw_total = max(0, int(self.total_tokens or 0))
        self.total_tokens = summed if summed > 0 else raw_total
        self.estimated = bool(self.estimated)
        self.source = str(self.source or "")

    def is_empty(self) -> bool:
        return self.total_tokens <= 0 and self.input_tokens <= 0 and self.output_tokens <= 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cached_tokens": self.cached_tokens,
            "total_tokens": self.total_tokens,
            "estimated": self.estimated,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> TokenUsage | None:
        if not isinstance(raw, dict):
            return None
        return cls(
            input_tokens=int(raw.get("input_tokens") or 0),
            output_tokens=int(raw.get("output_tokens") or 0),
            reasoning_tokens=int(raw.get("reasoning_tokens") or 0),
            cached_tokens=int(raw.get("cached_tokens") or 0),
            total_tokens=int(raw.get("total_tokens") or 0),
            estimated=bool(raw.get("estimated", False)),
            source=str(raw.get("source") or ""),
        )


@dataclass
class InvokeResult:
    """Stateless provider invocation output carrying optional normalized token usage."""

    model: str
    text: str
    usage: TokenUsage | None = None
    downgraded_capability: str | None = None


@dataclass(frozen=True)
class ComplexityAssessment:
    """Deterministic bounded complexity scoring output."""

    mode: str
    score: int
    tier: str  # "fast" | "flagship" | "large_context"
    effort: str  # "low" | "medium" | "high" | "xhigh" | "max"
    factors: tuple[str, ...] = ()
    estimated_input_tokens: int = 0
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "score": self.score,
            "tier": self.tier,
            "effort": self.effort,
            "factors": list(self.factors),
            "estimated_input_tokens": self.estimated_input_tokens,
            "reason": self.reason,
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
    complexity_score: int | None = None
    complexity_factors: list[str] = field(default_factory=list)
    shadow_delta: float = 0.0
    feedback_mode: str = "shadow"
    decision_tier: str = "default"  # "explicit" | "preference" | "capability" | "default"
    route_why: str = ""
    preference_id: str = ""
    scope_key: str = "global"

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
    usage: dict[str, Any] | None = None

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
