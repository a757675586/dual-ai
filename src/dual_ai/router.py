"""Intent classification, adaptive complexity routing, and policy-aware effort selection."""
from __future__ import annotations

import re
from typing import Any

from dual_ai.complexity import assess_complexity
from dual_ai.discovery import ALIAS_FAMILY, clamp_effort
from dual_ai.types import ComplexityAssessment, ModelCapabilities, ProviderStatus, RouteDecision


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
_EFFORT_STEP_DOWN: dict[str, str] = {
    "max": "xhigh",
    "xhigh": "high",
    "high": "medium",
    "medium": "low",
    "low": "low",
}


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
    policy: str = "balanced",
    return_assessment: bool = False,
) -> tuple[str, str, str] | tuple[str, str, str, ComplexityAssessment]:
    """Compute (desired_effort, preferred_tier, reason) from task mode, policy & bounded complexity."""
    files = files or {}
    payload_chars = len(brief or "") + sum(len(v) for v in files.values())
    file_count = len(files)
    head = (brief or "")[:600]
    needs_large_ctx = payload_chars >= LARGE_CONTEXT_THRESHOLD_CHARS

    assessment = assess_complexity(
        brief,
        mode=mode,
        files=list(files.keys()),
        policy=policy,
        explicit_effort=requested_effort,
    )

    # Preserve exact high-stakes & large-payload semantics while honoring eco/balanced/quality policy
    if policy == "balanced":
        if mode in ("architecture", "review", "debate", "verify"):
            tier = "large_context" if needs_large_ctx else "flagship"
            if payload_chars >= 60_000 or file_count >= 4 or DEEP_CUE_RE.search(head) or assessment.score >= 82:
                effort = "xhigh"
                reason = f"{mode}+deep(s={assessment.score},{file_count}f,{payload_chars}c)"
            else:
                effort = "high"
                reason = f"{mode}:high_stakes(s={assessment.score})"
        elif mode in ("build", "debug", "research"):
            tier = "large_context" if needs_large_ctx else "flagship"
            if payload_chars >= 24_000 or file_count >= 3 or COMPLEX_CUE_RE.search(head) or assessment.score >= 66:
                effort = "high"
                reason = f"{mode}+complex(s={assessment.score},{file_count}f,{payload_chars}c)"
            else:
                effort = "medium"
                reason = f"{mode}:balanced(s={assessment.score})"
        else:
            tier = "fast"
            if payload_chars >= 12_000 or file_count >= 2 or (mode == "write" and len(brief or "") >= 300) or assessment.score >= 42:
                effort = "medium"
                reason = f"{mode}+extended(s={assessment.score},{file_count}f,{payload_chars}c)"
            else:
                effort = "low"
                reason = f"{mode}:lightweight(s={assessment.score})"
    else:
        tier = "large_context" if needs_large_ctx else assessment.tier
        effort = assessment.effort
        reason = assessment.reason

    if needs_large_ctx and tier == "large_context" and "large_context" not in reason:
        reason += "+large_context"
    if requested_effort:
        final_effort = requested_effort
        final_reason = f"manual_effort={requested_effort}({reason})"
    else:
        final_effort = effort
        final_reason = reason

    if return_assessment:
        final_assessment = ComplexityAssessment(
            mode=assessment.mode,
            score=assessment.score,
            tier=tier,
            effort=final_effort,
            factors=assessment.factors,
            estimated_input_tokens=max(assessment.estimated_input_tokens, payload_chars // 4),
            reason=final_reason,
        )
        return final_effort, tier, final_reason, final_assessment
    return final_effort, tier, final_reason


def _remaining_quota(status: ProviderStatus, family: str) -> float:
    if not status.remaining_percent:
        if status.balance_usd is not None:
            return 100.0 if status.balance_usd > 0 else 0.0
        return 100.0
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
            if cap.provider_id != cap.alias:
                table.setdefault(cap.provider_id, []).append((st, cap))
            if cap.family in ("codex", "openai") and cap.alias != "codex":
                table.setdefault("codex", []).append((st, cap))
            elif cap.family == "claude" and cap.alias not in ("opus", "sonnet", "haiku"):
                if "opus" in cap.slug.lower():
                    table.setdefault("opus", []).append((st, cap))
                elif "sonnet" in cap.slug.lower():
                    table.setdefault("sonnet", []).append((st, cap))
                elif "haiku" in cap.slug.lower():
                    table.setdefault("haiku", []).append((st, cap))
            elif cap.family == "gemini" and cap.alias not in ("carbon", "neon", "hydrogen"):
                if cap.alias == "flash" or "flash" in cap.slug.lower():
                    table.setdefault("hydrogen", []).append((st, cap))
                else:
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


def _provider_allowed_in_pool(
    st: ProviderStatus,
    *,
    pool_mode: str,
    mode: str,
    target: str | None,
    exact_model: str | None,
    allow_paid_fallback: bool,
) -> bool:
    """Enforce pool_mode & per-provider/global allow_paid_fallback boundaries strictly."""
    if target or exact_model:
        return True
    if not _is_paid_api_provider(st):
        return True
    if pool_mode == "unified":
        return True
    if pool_mode == "subscription_only":
        return False
    # subscription_first (also legacy default when routing_config is omitted)
    if allow_paid_fallback or st.allow_paid_fallback:
        return True
    if st.kind == "codex_cli" and st.auth_mode == "custom_gateway" and mode in ("build", "debug"):
        return True
    return False


def _pref_matches_candidate(pref: dict[str, Any] | None, *, alias: str, model_id: str, family: str, provider_id: str) -> bool:
    if not pref:
        return False
    pm = str(pref.get("preferred_model") or "").strip().lower()
    if not pm:
        return False
    candidates = {
        str(alias or "").strip().lower(),
        str(model_id or "").strip().lower(),
        str(family or "").strip().lower(),
        str(provider_id or "").strip().lower(),
    }
    return pm in candidates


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
    routing_config: dict[str, Any] | None = None,
    scope_key: str | None = None,
    ignore_preference: bool = False,
    experience_db_path: Any = None,
) -> list[RouteDecision]:
    """Produce strictly deterministic 3-tier lexicographic RouteDecisions:
      Tier 1: Hard constraints (availability, exclusions, billing pool, quota hysteresis, cross-family independence)
      Tier 2: User-confirmed preference for current workspace (fallback: global; NEVER sibling workspaces)
      Tier 3: Verified-only capability score (bounded ±0.20 in active mode; zero random exploration)
    """
    rt_cfg = routing_config if isinstance(routing_config, dict) else {}
    rt_enabled = bool(rt_cfg.get("enabled", True))
    policy = str(rt_cfg.get("policy") or "balanced").strip().lower() if rt_enabled else "balanced"
    # Preserve legacy subscription_first behavior when callers omit routing_config
    pool_mode = str(rt_cfg.get("pool_mode") or ("unified" if routing_config is not None else "subscription_first")).strip().lower()
    low_quota_pct = float(rt_cfg.get("low_quota_threshold_pct", 15))
    recover_quota_pct = min(95.0, low_quota_pct + 5.0)

    eff_scope = "global"
    confirmed_pref: dict[str, Any] | None = None
    try:
        from dual_ai.experience_store import lookup_confirmed_preference, normalize_scope_key

        eff_scope = normalize_scope_key(scope_key)
        if not ignore_preference and not target and not exact_model:
            confirmed_pref = lookup_confirmed_preference(eff_scope, mode, db_path=experience_db_path)
    except Exception:
        confirmed_pref = None

    alias_table = index_available_aliases(statuses)
    desired_effort, tier, reason, assessment = recommend_effort_and_tier(
        mode,
        brief,
        files,
        requested_effort=requested_effort,
        policy=policy,
        return_assessment=True,
    )

    if exact_model and not target:
        target = infer_alias_from_exact_model(exact_model)

    base_order = list(ROUTES.get(mode, ROUTES["ask"])[0])
    target_norm = target.strip().lower() if target else None
    if target_norm:
        if target_norm in ("openai", "codex"):
            requested = ["codex"]
        elif target_norm == "claude":
            requested = ["sonnet", "opus"] if mode in ("write", "extract", "ask") else ["opus", "sonnet"]
        elif target_norm == "gemini":
            requested = list(dict.fromkeys([a for a in base_order if ALIAS_FAMILY.get(a) == "gemini"] + ["neon", "carbon", "hydrogen"]))
        else:
            requested = [target_norm]
    else:
        requested = list(base_order)
        for alias in alias_table:
            if alias not in requested:
                requested.append(alias)

    non_model_hosts = {"antigravity", "cli", "hud", "mcp"}
    leader_low = str(leader or "").strip().lower()
    leader_block = None if leader_low in non_model_hosts else leader_low
    blocked: set[str] = set()
    for raw_b in (*(excluded or ()), current, leader_block):
        if not raw_b:
            continue
        b_low = str(raw_b).strip().lower()
        if not b_low:
            continue
        blocked.add(b_low)
        for prefix in ("gemini-", "claude-", "openai-", "codex-"):
            if b_low.startswith(prefix) and len(b_low) > len(prefix):
                blocked.add(b_low[len(prefix) :])
    # Determine current caller's model family so cross-family collaborators (e.g. Codex/Claude when Gemini leads)
    # are strictly preferred over same-family peers on independent review/architecture/debate/verify tasks.
    current_family = ""
    if current:
        cur_low = str(current).strip().lower()
        for alias_k, fam_v in ALIAS_FAMILY.items():
            if cur_low == alias_k or cur_low.endswith(f"-{alias_k}") or f"-{alias_k}-" in cur_low:
                current_family = fam_v
                break
        if not current_family:
            if "gemini" in cur_low:
                current_family = "gemini"
            elif "claude" in cur_low or "opus" in cur_low or "sonnet" in cur_low:
                current_family = "claude"
            elif "codex" in cur_low or "gpt" in cur_low or "openai" in cur_low:
                current_family = "codex"
    prefer_cross_family = bool(
        current_family
        and not target
        and not exact_model
        and mode in ("architecture", "review", "debate", "verify", "research")
    )
    decisions: list[tuple[tuple[Any, ...], RouteDecision]] = []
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
            if not _provider_allowed_in_pool(
                st,
                pool_mode=pool_mode,
                mode=mode,
                target=target,
                exact_model=exact_model,
                allow_paid_fallback=allow_paid_fallback,
            ):
                continue

            eligible_caps = [
                c
                for c in caps
                if c.alias.lower() not in blocked
                and c.provider_id.lower() not in blocked
                and c.slug.lower() not in blocked
                and (bool(exact_model) or c.family.lower() not in blocked)
            ]
            if not eligible_caps or provider_id.lower() in blocked:
                continue

            # Check remaining quota with hysteresis band: < low_quota_pct downgrades cleanly
            probe_family = eligible_caps[0].family
            rem = _remaining_quota(st, probe_family)
            is_low_quota = rem < low_quota_pct
            is_healthy_quota = rem >= recover_quota_pct

            eff_tier = tier
            eff_desired = desired_effort
            eff_reason = reason
            if is_low_quota and not requested_effort and not exact_model:
                eff_desired = _EFFORT_STEP_DOWN.get(desired_effort, desired_effort)
                if eff_tier == "flagship":
                    eff_tier = "fast"
                eff_reason = f"{reason}+low_quota({int(rem)}%->downgrade:{eff_tier}/{eff_desired})"

            try:
                cap, model_id, effort, clamped = _pick_model_from_provider(
                    st,
                    eligible_caps,
                    eff_tier,
                    eff_desired,
                    exact_model=exact_model,
                    explicit_effort=bool(requested_effort),
                )
            except KeyError:
                continue

            canonical_alias = cap.alias if cap.alias in ROLE_META else alias
            # Tier 2: Lexicographic user-confirmed preference resolved BEFORE block/dedup checks!
            matched_pref = (
                confirmed_pref
                if _pref_matches_candidate(
                    confirmed_pref,
                    alias=canonical_alias,
                    model_id=model_id,
                    family=cap.family,
                    provider_id=provider_id,
                )
                else None
            )
            pref_penalty = 0 if matched_pref is not None else 1
            pref_id = str(matched_pref["id"]) if matched_pref is not None else ""
            if matched_pref is not None and not requested_effort and not is_low_quota:
                pref_eff = str(matched_pref.get("preferred_effort") or "").strip().lower()
                if pref_eff:
                    if cap.effort_model_map:
                        effort, clamped = clamp_effort(pref_eff, list(cap.effort_model_map.keys()))
                        model_id = cap.effort_model_map.get(effort, model_id)
                    else:
                        effort, clamped = clamp_effort(pref_eff, cap.supported_efforts, allow_extra=False)

            if (
                cap.alias.lower() in blocked
                or cap.provider_id.lower() in blocked
                or model_id.lower() in blocked
                or (not exact_model and cap.family.lower() in blocked)
            ):
                continue
            dedup_key = (provider_id, model_id)
            if dedup_key in seen_provider_model:
                continue
            seen_provider_model.add(dedup_key)

            # Hard billing layer comes FIRST in subscription_first mode (paid_penalty=0 for all in unified mode,
            # and 0 for explicitly authorized codex_cli custom_gateway on build/debug), preventing
            # same_family_penalty or low-quota downgrade from silently escalating generic paid APIs ahead of subscriptions.
            quota_bucket = 2 if is_low_quota else (0 if is_healthy_quota else 1)
            same_family_penalty = 1 if (prefer_cross_family and cap.family == current_family) else 0
            is_authorized_codex_dev = (
                st.kind == "codex_cli"
                and st.auth_mode == "custom_gateway"
                and mode in ("build", "debug")
            )
            paid_penalty = (
                1
                if (pool_mode == "subscription_first" and _is_paid_api_provider(st) and not is_authorized_codex_dev)
                else 0
            )
            latency_bucket = 1 if (st.latency_ms is not None and st.latency_ms > 5000) else 0
            neg_ver = tuple(-x for x in (cap.version_key or (0,)))

            # Verified-only posterior feedback (shadow mode logs delta without altering ranking;
            # active mode applies bounded [-0.20, +0.20] nudge strictly AFTER hard billing/quota/family & confirmed preference!)
            fb_mode = str((routing_config or {}).get("feedback_mode") or "shadow").strip().lower()
            if fb_mode not in ("shadow", "active", "off"):
                fb_mode = "shadow"
            shadow_delta = 0.0
            if fb_mode != "off":
                try:
                    from dual_ai.experience_store import compute_feedback_adjustment

                    adj = compute_feedback_adjustment(
                        model=model_id,
                        task_class=mode,
                        role="solver",
                        scope_key=eff_scope,
                        db_path=experience_db_path,
                    )
                    shadow_delta = float(adj.get("delta") or 0.0)
                except Exception:
                    shadow_delta = 0.0

            # Tier 3: Bounded verified-only capability score within same tier
            active_rank_score = round(idx - (shadow_delta * 5.0), 4) if fb_mode == "active" else float(idx)

            # Single-line transparent routing rationale (`route_why`)
            label = cap.display_name or canonical_alias or model_id
            if target or exact_model:
                decision_tier = "explicit"
                route_why = f"选用 {label} · 按本次显式指定"
            elif matched_pref is not None:
                decision_tier = "preference"
                scope_zh = "当前项目" if matched_pref.get("scope_kind") == "workspace" else "全局"
                route_why = f"选用 {label} · 命中{scope_zh}已确认偏好"
            elif fb_mode == "active" and shadow_delta > 0.02:
                decision_tier = "capability"
                route_why = f"选用 {label} · 实测验证胜率领先 ({shadow_delta:+.2f})"
            elif prefer_cross_family and same_family_penalty == 0:
                decision_tier = "default"
                route_why = f"选用 {label} · 跨家族独立复核"
            else:
                decision_tier = "default"
                route_why = f"选用 {label} · {mode} 任务默认首选"

            meta = ROLE_META.get(canonical_alias, {"tag": ROUTES.get(mode, ROUTES["ask"])[2]})
            decisions.append(
                (
                    (
                        paid_penalty,
                        quota_bucket,
                        same_family_penalty,
                        pref_penalty,
                        active_rank_score,
                        latency_bucket,
                        cap.priority,
                        st.priority,
                        neg_ver,
                    ),
                    RouteDecision(
                        alias=canonical_alias,
                        provider_id=provider_id,
                        model=model_id,
                        effort=effort,
                        tier=eff_tier,
                        reason=eff_reason + (f"+fb({shadow_delta:+.2f})" if fb_mode == "active" and shadow_delta != 0.0 else ""),
                        clamped=clamped,
                        family=cap.family,
                        role_tag=meta.get("tag", "COLLAB"),
                        display_name=cap.display_name or model_id,
                        complexity_score=assessment.score,
                        complexity_factors=list(assessment.factors),
                        shadow_delta=shadow_delta,
                        feedback_mode=fb_mode,
                        decision_tier=decision_tier,
                        route_why=route_why,
                        preference_id=pref_id,
                        scope_key=eff_scope,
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
    routing_config: dict[str, Any] | None = None,
    scope_key: str | None = None,
    ignore_preference: bool = False,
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
        routing_config=routing_config,
        scope_key=scope_key,
        ignore_preference=ignore_preference,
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
