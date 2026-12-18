"""Dynamic model discovery, future-version auto-upgrade, effort scaling, and paid-guard routing tests."""
from __future__ import annotations

from dual_ai.discovery import build_ranked_catalog, parse_antigravity_models
from dual_ai.router import (
    classify_intent,
    recommend_effort_and_tier,
    select_candidates,
    select_diverse_debate_panel,
)
from dual_ai.types import ModelCapabilities, ProviderStatus


def test_parse_antigravity_models_auto_upgrades_versions():
    raw = {
        "gemini-4-neon-low",
        "gemini-4-neon-high",
        "gemini-4-neon-xhigh",
        "gemini-5-neon-medium",
        "gemini-5-neon-high",
        "gemini-4-carbon-high",
        "gemini-pro-orchestrator-neon",
        "claude-opus-5-5-high",
        "claude-opus-6-0-medium",
        "claude-opus-6-0-high",
    }
    caps = {c.alias: c for c in parse_antigravity_models(raw)}
    assert set(caps.keys()) == {"neon", "carbon", "opus"}
    assert caps["neon"].version_str == "5"
    assert caps["neon"].effort_model_map["high"] == "gemini-5-neon-high"
    assert caps["opus"].version_str == "6"
    assert caps["opus"].effort_model_map["high"] == "claude-opus-6-0-high"


def test_ranked_catalog_filters_non_chat_and_promotes_newest_flagship():
    live = {
        "gpt-image-2.6-flare",
        "gpt-4o-audio-preview",
        "gpt-reserve",
        "codex-auto-review",
        "gpt-5.4",
        "gpt-5.4-2026-03-05",
        "gpt-6.2-sol",
        "gpt-6.3-astra",
    }
    cache = {
        "gpt-6.3-astra": {
            "slug": "gpt-6.3-astra",
            "display_name": "GPT-6.3 Astra",
            "priority": 1,
            "visibility": "list",
            "context_window": 272000,
            "default_effort": "medium",
            "supported_efforts": ("low", "medium", "high", "xhigh", "ultra"),
            "description": "Most capable model",
        },
        "gpt-6.2-sol": {
            "slug": "gpt-6.2-sol",
            "display_name": "GPT-6.2 Sol",
            "priority": 2,
            "visibility": "list",
            "context_window": 500000,
            "default_effort": "low",
            "supported_efforts": ("low", "medium", "high", "xhigh", "ultra"),
            "description": "Fast model",
        },
    }
    caps, flagship, fast, large_ctx, source = build_ranked_catalog(
        live, provider_id="codex", default_family="codex", alias_override="codex", cache_map=cache
    )
    slugs = {c.slug for c in caps}
    assert flagship == "gpt-6.3-astra"
    assert fast == "gpt-6.2-sol"
    assert large_ctx == "gpt-6.2-sol"
    assert source == "live_api+cache"
    assert "gpt-image-2.6-flare" not in slugs
    assert "gpt-5.4-2026-03-05" not in slugs
    assert "ultra" not in next(c for c in caps if c.slug == "gpt-6.3-astra").auto_efforts

    # Future gpt-6.4-astra automatically becomes flagship even before cache updates
    _, future_flag, _, _, _ = build_ranked_catalog(
        live | {"gpt-6.4-astra"}, provider_id="codex", default_family="codex", alias_override="codex", cache_map=cache
    )
    assert future_flag == "gpt-6.4-astra"


def test_adaptive_effort_and_large_context_routing():
    assert classify_intent("请深度审查这段锁代码有没有竞态") == "review"
    assert recommend_effort_and_tier("ask", "这是什么")[0:2] == ("low", "fast")
    assert recommend_effort_and_tier("build", "写一个函数")[0:2] == ("medium", "flagship")
    assert recommend_effort_and_tier("debug", "排查并发竞态死锁")[0:2] == ("high", "flagship")
    assert recommend_effort_and_tier("review", "深度彻底审计全链路")[0:2] == ("xhigh", "flagship")
    assert recommend_effort_and_tier("review", "检查", {"big.py": "a" * 230_000})[0:2] == ("xhigh", "large_context")


def test_router_respects_quota_paid_guard_and_diverse_debate():
    codex_status = ProviderStatus(
        provider_id="codex",
        kind="codex_cli",
        available=True,
        auth_mode="custom_gateway",
        balance_usd=500.0,
        flagship="gpt-6.3-astra",
        fast="gpt-6.2-sol",
        large_context="gpt-6.2-sol",
        models=[
            ModelCapabilities(slug="gpt-6.3-astra", provider_id="codex", family="codex", alias="codex", context_window=272000, priority=1, auto_efforts=("low", "medium", "high", "xhigh")),
            ModelCapabilities(slug="gpt-6.2-sol", provider_id="codex", family="codex", alias="codex", context_window=500000, priority=2, auto_efforts=("low", "medium", "high", "xhigh")),
        ],
    )
    agy_status = ProviderStatus(
        provider_id="antigravity",
        kind="antigravity_cli",
        available=True,
        auth_mode="oauth",
        remaining_percent={"gemini.weekly": 50.0, "claude.weekly": 0.0},
        models=parse_antigravity_models(
            {"gemini-4-neon-high", "gemini-4-neon-xhigh", "gemini-4-carbon-high", "claude-opus-5-5-high"}
        ),
    )

    # Review without --model skips exhausted claude (0%) AND skips paid codex -> chooses free neon!
    cands = select_candidates("review", "深度彻底审计代码", {}, [codex_status, agy_status], leader="cli")
    assert cands[0].alias == "neon"
    assert cands[0].model == "gemini-4-neon-xhigh"
    assert all(c.alias != "opus" for c in cands)
    assert all(c.alias != "codex" for c in cands)

    # Build routes to codex flagship (gpt-6.3-astra / medium), and huge build auto-switches to 500K gpt-6.2-sol!
    b_cands = select_candidates("build", "实现排序", {}, [codex_status, agy_status], leader="antigravity", current="neon")
    assert b_cands[0].alias == "codex" and b_cands[0].model == "gpt-6.3-astra" and b_cands[0].effort == "medium"

    huge_cands = select_candidates(
        "build", "重构大文件", {"huge.py": "x" * 230_000}, [codex_status, agy_status], leader="antigravity", current="neon"
    )
    assert huge_cands[0].model == "gpt-6.2-sol"

    # Diverse debate respects allow_paid_fallback=False by default (only free gemini selected)
    panel_free = select_diverse_debate_panel("架构选型权衡", {}, [codex_status, agy_status], leader="cli", allow_paid_fallback=False)
    assert [p.family for p in panel_free] == ["gemini"]
    # With allow_paid_fallback=True, picks 1 candidate per distinct family (gemini + codex)
    panel = select_diverse_debate_panel("架构选型权衡", {}, [codex_status, agy_status], leader="cli", allow_paid_fallback=True)
    assert len(panel) == 2
    assert {p.family for p in panel} == {"gemini", "codex"}

    # Unknown-balance paid API provider is NEVER auto-selected even on build/debug
    unknown_paid = ProviderStatus(
        provider_id="paid-relay",
        kind="openai_compat",
        available=True,
        auth_mode="api_key",
        balance_usd=None,
        flagship="gpt-6.3-astra",
        models=[ModelCapabilities(slug="gpt-6.3-astra", provider_id="paid-relay", family="codex", alias="paid-relay", priority=1)],
    )
    auto_cands = select_candidates("build", "实现函数", {}, [unknown_paid, agy_status], leader="cli", allow_paid_fallback=False)
    assert all(c.provider_id != "paid-relay" for c in auto_cands)

    # Self-exclusion cannot be bypassed via provider_id alias when current="neon",
    # while host label leader="antigravity" MUST still allow other models (e.g. carbon) on antigravity!
    no_self = select_candidates("research", "分析对比", {}, [agy_status], leader="antigravity", current="neon")
    assert all(c.alias != "neon" for c in no_self)
    assert any(c.alias == "carbon" for c in no_self)

    # Debate launched from Antigravity with current="neon" selects BOTH carbon (gemini) and codex!
    agy_debate = select_diverse_debate_panel(
        "架构选型权衡", {}, [codex_status, agy_status], leader="antigravity", current="neon", allow_paid_fallback=True
    )
    assert {p.alias for p in agy_debate} == {"carbon", "codex"}
