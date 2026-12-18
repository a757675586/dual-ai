"""Intent classification, capability-first model routing, and adaptive effort selection."""
from __future__ import annotations

import re
from typing import Any

from dual_ai.discovery import ALIAS_FAMILY, clamp_effort
from dual_ai.types import ModelCapabilities, ProviderStatus, RouteDecision


ROUTES: dict[str, tuple[tuple[str, ...], str, str]] = {
    "ask": (("hydrogen", "neon", "sonnet", "codex"), "给出简短的第二意见及其限制。", "EXTRACT"),
    "extract": (("hydrogen", "neon", "sonnet", "codex"), "按材料编号归类、提取信息，保留关键数字和例外。", "EXTRACT"),
    "research": (("neon", "carbon", "opus", "codex"), "比较证据，列出冲突和待核事实，不编造来源。", "ANALYZE"),
    "architecture": (("carbon", "neon", "opus", "codex"), "分析模块边界、依赖、实施顺序与回退方案。", "ARCHITECT"),
    "build": (("codex", "neon", "carbon", "opus"), "给出精简实现、边界用例和验收方法。", "IMPLEMENT"),
    "debug": (("codex", "neon", "opus", "carbon"), "定位可能根因，给出复现步骤和最小修复。", "IMPLEMENT"),
    "review": (("opus", "neon", "carbon", "codex"), "审查关键缺陷，按严重程度给出依据、反例和验证方式。", "REVIEW"),
    "debate": (("opus", "carbon", "neon", "codex"), "独立形成判断，列出能改变结论的证据与取舍。", "REVIEW"),
    "verify": (("neon", "opus", "carbon", "codex"), "重新推导关键结论，区分成立、不成立和信息不足。", "ANALYZE"),
    "write": (("sonnet", "opus", "neon", "codex"), "围绕受众、准确性和可读性提出可直接使用的文案或设计。", "WRITE"),
}

INTENT_PATTERNS: dict[str, str] = {
    "architecture": r"架构|长期规划|跨模块|大型迁移|architect|roadmap",
    "review": r"审[查核]|评审|复核|找漏洞|review|audit",
    "debate": r"决策|权衡|辩论|取舍|trade.?off|debate",
    "debug": r"调试|排查|报错|故障|修复|debug|traceback|bug",
    "build": r"实现|开发|编程|自动化|单元测试|重构|implement|refactor|code|build",
    "write": r"写作|创作|文案|润色|排版|界面|设计稿|演示文稿|幻灯片|PPT|UX|copywriting",
    "extract": r"摘[录要]|提取|归类|批量|分类|extract|summari[sz]e",
    "verify": r"核实|核验|核算|校验|验算|verify",
    "research": r"研究|分析|调研|比较|技术|方案|analys|research",
}

DEEP_CUE_RE = re.compile(
    r"深度|彻底|严苛|全面审计|全链路|疑难|极端边界|deep|thorough|exhaustive|critical",
    re.IGNORECASE,
)
COMPLEX_CUE_RE = re.compile(
    r"复杂|根因|并发|竞态|死锁|架构|重构|矛盾|交叉验证|multi|race|deadlock|refactor|complex",
    re.IGNORECASE,
)

ROLE_META: dict[str, dict[str, str]] = {
    "codex": {"tag": "IMPLEMENT", "label_zh": "工程实现", "label_en": "Engineering"},
    "carbon": {"tag": "ARCHITECT", "label_zh": "架构设计", "label_en": "Architecture"},
    "neon": {"tag": "ANALYZE", "label_zh": "推理核验", "label_en": "Deep Analysis"},
    "hydrogen": {"tag": "EXTRACT", "label_zh": "高速整理", "label_en": "Fast Extract"},
    "sonnet": {"tag": "WRITE", "label_zh": "交互文案", "label_en": "Writing & UX"},
    "opus": {"tag": "REVIEW", "label_zh": "独立审查", "label_en": "Critical Review"},
}

LARGE_CONTEXT_THRESHOLD_CHARS = 220_000


def classify_intent(brief: str, files: dict[str, str] | None = None) -> str:
    head = (brief or "")[:600]
    mode = next((name for name, pat in INTENT_PATTERNS.items() if re.search(pat, head, re.I)), "ask")
    files = files or {}
    if mode in ("ask", "extract"):
        if re.search(r"跨系统|迁移策略|大型工程|多年规划", head):
            return "architecture"
        if re.search(r"复杂|深入|多来源|推理|矛盾|相互冲突|权威来源|交叉验证|in.depth|multi.source", head, re.I):
            return "research"
        if mode == "ask" and (len(files) > 2 or len(brief) + sum(map(len, files.values())) > 16000):
            return "research"
    return mode


def infer_alias_from_exact_model(exact_model: str) -> str | None:
    low = str(exact_model or "").strip().lower()
    if not low:
        return None
    if low.startswith(("gpt-", "codex-")) or re.match(r"^o\d+", low):
        return "codex"
    for alias in ALIAS_FAMILY:
        if f"-{alias}" in low or low.startswith(f"{alias}-"):
            return alias
    return None


def recommend_effort_and_tier(
    mode: str,
    brief: str,
    files: dict[str, str] | None = None,
    *,
    requested_effort: str | None = None,
) -> tuple[str, str, str]:
    """Compute (desired_effort, preferred_tier, reason) from task mode & payload complexity."""
    files = files or {}
    payload_chars = len(brief or "") + sum(len(v) for v in files.values())
    file_count = len(files)
    head = (brief or "")[:600]
    needs_large_ctx = payload_chars >= LARGE_CONTEXT_THRESHOLD_CHARS

    if mode in ("architecture", "review", "debate", "verify"):
        tier = "large_context" if needs_large_ctx else "flagship"
        if payload_chars >= 60_000 or file_count >= 4 or DEEP_CUE_RE.search(head):
            effort = "xhigh"
            reason = f"{mode}+deep({file_count}f,{payload_chars}c)"
        else:
            effort = "high"
            reason = f"{mode}:high_stakes"
    elif mode in ("build", "debug", "research"):
        tier = "large_context" if needs_large_ctx else "flagship"
        if payload_chars >= 24_000 or file_count >= 3 or COMPLEX_CUE_RE.search(head):
            effort = "high"
            reason = f"{mode}+complex({file_count}f,{payload_chars}c)"
        else:
            effort = "medium"
            reason = f"{mode}:balanced"
    else:
        tier = "fast"
        if payload_chars >= 12_000 or file_count >= 2 or (mode == "write" and len(brief or "") >= 300):
            effort = "medium"
            reason = f"{mode}+extended({file_count}f,{payload_chars}c)"
        else:
            effort = "low"
            reason = f"{mode}:lightweight"

    if needs_large_ctx and tier == "large_context":
        reason += "+large_context"
    if requested_effort:
        return requested_effort, tier, f"manual_effort={requested_effort}({reason})"
    return effort, tier, reason


def _remaining_quota(status: ProviderStatus, family: str) -> float:
    if not status.remaining_percent:
        if status.balance_usd is not None:
            return 100.0 if status.balance_usd > 0 else 0.0
        return 100.0
    # Antigravity stores nested or prefixed windows (e.g. "gemini.weekly", "claude.5h")
    scoped = [
        val for key, val in status.remaining_percent.items()
        if key.startswith(f"{family}.") or "." not in key
    ]
    return min(scoped) if scoped else 100.0


def index_available_aliases(statuses: list[ProviderStatus]) -> dict[str, list[tuple[ProviderStatus, ModelCapabilities]]]:
    """Build alias -> [(ProviderStatus, ModelCapabilities)] ordered by provider availability & capability."""
    table: dict[str, list[tuple[ProviderStatus, ModelCapabilities]]] = {}
    for st in statuses:
        if not st.available:
            continue
        for cap in st.models:
            if _remaining_quota(st, cap.family) <= 0:
                continue
            table.setdefault(cap.alias, []).append((st, cap))
            # Also allow addressing directly by provider_id (e.g. custom relay name)
            if cap.provider_id != cap.alias:
                table.setdefault(cap.provider_id, []).append((st, cap))
            # Allow family-level fallback if standard alias isn't matched (e.g. openai-api -> codex)
            if cap.family in ("codex", "openai") and cap.alias != "codex":
                table.setdefault("codex", []).append((st, cap))
            elif cap.family == "claude" and cap.alias not in ("opus", "sonnet", "haiku"):
                if "opus" in cap.slug.lower():
                    table.setdefault("opus", []).append((st, cap))
                elif "sonnet" in cap.slug.lower():
                    table.setdefault("sonnet", []).append((st, cap))
            elif cap.family == "gemini" and cap.alias not in ("carbon", "neon", "hydrogen"):
                table.setdefault("neon", []).append((st, cap))
    return table


def _pick_model_from_provider(
    st: ProviderStatus,
    caps: list[ModelCapabilities],
    tier: str,
    desired_effort: str,
    *,
    exact_model: str | None = None,
    explicit_effort: bool = False,
) -> tuple[ModelCapabilities, str, str, bool]:
    if exact_model:
        for cap in caps:
            if cap.slug == exact_model or exact_model in cap.effort_model_map.values():
                if cap.effort_model_map:
                    eff = next((k for k, v in cap.effort_model_map.items() if v == exact_model), desired_effort)
                    return cap, exact_model, eff, False
                supported = cap.supported_efforts if explicit_effort else cap.auto_efforts
                chosen_eff, clamped = clamp_effort(desired_effort, supported, allow_extra=explicit_effort)
                return cap, exact_model, chosen_eff, clamped
        raise KeyError(exact_model)

    # Prefer provider-designated tier slug when present
    target_slug: str | None = None
    if tier == "large_context" and st.large_context:
        flag_cap = next((c for c in caps if c.slug == st.flagship), None)
        large_cap = next((c for c in caps if c.slug == st.large_context), None)
        if large_cap and ((large_cap.context_window or 0) > (flag_cap.context_window or 0) if flag_cap else True):
            target_slug = st.large_context
    if not target_slug and tier == "fast" and st.fast:
        target_slug = st.fast
    if not target_slug and st.flagship:
        target_slug = st.flagship

    chosen_cap = next((c for c in caps if c.slug == target_slug), caps[0])
    if chosen_cap.effort_model_map:
        chosen_eff, clamped = clamp_effort(desired_effort, list(chosen_cap.effort_model_map.keys()))
        return chosen_cap, chosen_cap.effort_model_map[chosen_eff], chosen_eff, clamped
    supported = chosen_cap.supported_efforts if explicit_effort else chosen_cap.auto_efforts
    chosen_eff, clamped = clamp_effort(desired_effort, supported, allow_extra=explicit_effort)
    return chosen_cap, chosen_cap.slug, chosen_eff, clamped


def _is_paid_api_provider(st: ProviderStatus) -> bool:
    """Explicit billing classification: OAuth subscriptions & local loopback gateways are non-paid APIs."""
    if st.auth_mode in ("oauth", "local_gateway"):
        return False
    return True


def select_candidates(
    mode: str,
    brief: str,
    files: dict[str, str],
    statuses: list[ProviderStatus],
    *,
    leader: str = "cli",
    current: str | None = None,
    target: str | None = None,
    excluded: list[str] | tuple[str, ...] = (),
    requested_effort: str | None = None,
    exact_model: str | None = None,
    allow_paid_fallback: bool = False,
) -> list[RouteDecision]:
    """Produce ordered RouteDecisions respecting capabilities, quota, paid-API guard, and exclusions."""
    alias_table = index_available_aliases(statuses)
    desired_effort, tier, reason = recommend_effort_and_tier(
        mode, brief, files, requested_effort=requested_effort
    )

    if exact_model and not target:
        target = infer_alias_from_exact_model(exact_model)

    base_order = list(ROUTES.get(mode, ROUTES["ask"])[0])
    if target:
        if target == "claude":
            requested = ["sonnet", "opus"] if mode in ("write", "extract", "ask") else ["opus", "sonnet"]
        elif target == "gemini":
            requested = list(dict.fromkeys([a for a in base_order if ALIAS_FAMILY.get(a) == "gemini"] + ["neon", "carbon", "hydrogen"]))
        else:
            requested = [target]
    else:
        requested = list(base_order)
        for alias in alias_table:
            if alias not in requested:
                requested.append(alias)

    # Host wrappers like "antigravity"/"cli"/"hud"/"mcp" host multiple distinct models;
    # exclude self via `current` (model alias) rather than blocking the entire host provider.
    non_model_hosts = {"antigravity", "cli", "hud", "mcp"}
    leader_block = None if leader in non_model_hosts else leader
    blocked = {b for b in (*excluded, current, leader_block) if b}
    decisions: list[tuple[tuple[int, int, int], RouteDecision]] = []
    seen_provider_model: set[tuple[str, str]] = set()

    for idx, alias in enumerate(requested):
        if not alias or alias in blocked:
            continue
        entries = alias_table.get(alias)
        if not entries:
            continue
        by_provider: dict[str, tuple[ProviderStatus, list[ModelCapabilities]]] = {}
        for st, cap in entries:
            by_provider.setdefault(st.provider_id, (st, []))[1].append(cap)

        for provider_id, (st, caps) in by_provider.items():
            # Strict paid-API guard: paid / unknown-billing APIs never auto-selected unless
            # explicitly targeted, globally opted in, or authorized codex_cli custom gateway on build/debug.
            if _is_paid_api_provider(st) and not target and not exact_model and not allow_paid_fallback:
                is_authorized_codex_dev = (
                    st.kind == "codex_cli"
                    and st.auth_mode == "custom_gateway"
                    and mode in ("build", "debug")
                )
                if not is_authorized_codex_dev:
                    continue
            # Filter out caps whose true identity is blocked (prevents alias/provider-id self-review bypass!)
            eligible_caps = [
                c for c in caps
                if c.alias not in blocked and c.provider_id not in blocked and c.slug not in blocked
            ]
            if not eligible_caps or provider_id in blocked:
                continue
            try:
                cap, model_id, effort, clamped = _pick_model_from_provider(
                    st,
                    eligible_caps,
                    tier,
                    desired_effort,
                    exact_model=exact_model,
                    explicit_effort=bool(requested_effort),
                )
            except KeyError:
                continue
            if cap.alias in blocked or cap.provider_id in blocked or model_id in blocked:
                continue
            dedup_key = (provider_id, model_id)
            if dedup_key in seen_provider_model:
                continue
            seen_provider_model.add(dedup_key)
            rem = _remaining_quota(st, cap.family)
            low_quota_penalty = 1 if rem < 10.0 else 0
            canonical_alias = cap.alias if cap.alias in ROLE_META else alias
            meta = ROLE_META.get(canonical_alias, {"tag": ROUTES.get(mode, ROUTES["ask"])[2]})
            decisions.append(
                (
                    (low_quota_penalty, idx, cap.priority),
                    RouteDecision(
                        alias=canonical_alias,
                        provider_id=provider_id,
                        model=model_id,
                        effort=effort,
                        tier=tier,
                        reason=reason,
                        clamped=clamped,
                        family=cap.family,
                        role_tag=meta.get("tag", "COLLAB"),
                        display_name=cap.display_name or model_id,
                    ),
                )
            )

    decisions.sort(key=lambda item: item[0])
    return [d for _, d in decisions]


def select_diverse_debate_panel(
    brief: str,
    files: dict[str, str],
    statuses: list[ProviderStatus],
    *,
    leader: str = "cli",
    current: str | None = None,
    excluded: list[str] | tuple[str, ...] = (),
    requested_effort: str | None = None,
    max_members: int = 3,
    allow_paid_fallback: bool = False,
) -> list[RouteDecision]:
    """Pick 1 top candidate per distinct model family (codex, gemini, claude, custom) for blind debate."""
    all_candidates = select_candidates(
        "debate",
        brief,
        files,
        statuses,
        leader=leader,
        current=current,
        excluded=excluded,
        requested_effort=requested_effort,
        allow_paid_fallback=allow_paid_fallback,
    )
    panel: list[RouteDecision] = []
    seen_families: set[str] = set()
    for decision in all_candidates:
        fam = decision.family or decision.alias
        if fam in seen_families:
            continue
        seen_families.add(fam)
        panel.append(decision)
        if len(panel) >= max_members:
            break
    return panel
