"""Goal-Directed Closed-Loop Multi-Model Engine (v1.3.0): Contract -> Blind Solve -> Cross-Family Critique -> Bounded Revision -> HOST_EXEC Verify."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from dual_ai.budget import BudgetExhaustedError, BudgetLedger
from dual_ai.events import RunEventBus, sanitize_run_id
from dual_ai.experience_store import (
    add_candidate_lesson,
    claim_goal_outcome_feedback,
    compute_workspace_scope,
    create_goal_run,
    finalize_goal_run,
    is_goal_cancel_requested,
    load_goal_run,
    record_goal_step,
    record_model_outcome,
    record_routing_telemetry,
    request_goal_cancel,
    retrieve_active_lesson_hints,
    save_goal_evidence,
    update_goal_verification,
)
from dual_ai.goal_contract import (
    Criterion,
    EvidenceSource,
    ExecEvidence,
    GoalContract,
    GoalStatus,
    ReviewFinding,
    ReviewParseStatus,
    VerifyState,
    assess_goal_gate,
    build_disclosure_envelope,
    compute_capability_level,
    compute_verify_state,
    draft_goal_contract,
    evaluate_convergence,
    parse_review_findings,
)
from dual_ai.providers import ProviderLimitReached, ProviderUnavailable
from dual_ai.router import classify_intent, select_candidates, select_diverse_debate_panel
from dual_ai.security import SecurityError, load_safe_materials, redact_secrets

_CANCEL_LOCK = threading.Lock()
_ACTIVE_CANCEL_EVENTS: dict[str, threading.Event] = {}

_FORBIDDEN_VERIFY_TOKENS = (
    "rm -rf",
    "del /f",
    "format ",
    "shutdown",
    "reboot",
    "git push",
    "git reset --hard",
    "curl ",
    "wget ",
    "invoke-webrequest",
    "powershell -enc",
    "config.toml",
    "dual-ai ",
    "dual_ai ",
    "-m dual_ai",
    "experience.sqlite3",
    "usage.sqlite3",
    "/api/memory",
)

_TEST_RUNNER_TOKENS = ("pytest", "unittest", "cargo", "vitest", "jest", "go test", "mocha", "npm test")
_ZERO_TEST_RE = re.compile(
    r"(?:collected\s+0\s+items|no\s+tests\s+ran|ran\s+0\s+tests|running\s+0\s+tests|(?<!\d)0\s+passed\s+in\b|no\s+test\s+files)",
    re.IGNORECASE,
)


def _register_cancel_event(goal_id: str) -> threading.Event:
    ev = threading.Event()
    with _CANCEL_LOCK:
        _ACTIVE_CANCEL_EVENTS[goal_id] = ev
    return ev


def _unregister_cancel_event(goal_id: str) -> None:
    with _CANCEL_LOCK:
        _ACTIVE_CANCEL_EVENTS.pop(goal_id, None)


def signal_goal_cancel(goal_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    """Signal both in-process cancel event and cross-process SQLite CANCEL_REQUESTED."""
    with _CANCEL_LOCK:
        ev = _ACTIVE_CANCEL_EVENTS.get(goal_id)
        if ev is not None:
            ev.set()
    return request_goal_cancel(goal_id, db_path=db_path)


def compute_workspace_tree_digest(cwd: str | Path | None = None) -> str:
    """Compute a lightweight, deterministic digest of the working tree to detect STALE evidence."""
    root = Path(cwd).resolve() if cwd else Path.cwd().resolve()
    git_kw: dict[str, Any] = {
        "cwd": str(root),
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 3,
    }
    if os.name == "nt":
        git_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], **git_kw)
        head = subprocess.run(["git", "rev-parse", "HEAD"], **git_kw)
        stat = subprocess.run(["git", "status", "--porcelain=v1", "-uall"], **git_kw)
        if top.returncode == 0 and head.returncode == 0 and stat.returncode == 0:
            git_top = Path(top.stdout.strip()).resolve()
            raw = f"{head.stdout.strip()}\n{stat.stdout}"
            dirty_meta: list[str] = []
            for ln in stat.stdout.splitlines()[:64]:
                rel = ln[3:].strip()
                if " -> " in rel and (ln.startswith("R") or ln.startswith("C") or "R" in ln[:2] or "C" in ln[:2]):
                    rel = rel.split(" -> ", 1)[1].strip()
                rel = rel.strip('"')
                if not rel:
                    continue
                p = git_top / rel
                try:
                    st = p.stat()
                    dirty_meta.append(f"{rel}:{st.st_size}:{st.st_mtime_ns}")
                except OSError:
                    dirty_meta.append(f"{rel}:missing")
            raw += "\n" + "\n".join(dirty_meta)
            return "git:" + hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:20]
    except Exception:
        pass
    # Fallback for non-git workspaces: hash top-level file sizes & mtimes (skip transient test/bytecode caches!)
    skip_caches = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox"}
    items: list[str] = []
    try:
        for p in sorted(root.iterdir())[:100]:
            if p.name in skip_caches:
                continue
            try:
                st = p.stat()
                items.append(f"{p.name}:{st.st_size}:{st.st_mtime_ns}")
            except OSError:
                continue
    except OSError:
        pass
    return "fs:" + hashlib.sha256("\n".join(items).encode("utf-8")).hexdigest()[:20]


def _build_solver_prompt(
    contract: GoalContract,
    *,
    leader: str,
    round_num: int,
    materials: dict[str, str],
    hint_block: str,
    revision_context: str = "",
) -> str:
    criteria_txt = "\n".join(
        f"- [{c.id} | {c.severity} | {c.kind}] {c.desc}" + (f" (验证: {c.check})" if c.check else "")
        for c in contract.criteria
    )
    assump_txt = "\n".join(f"- [{a.id}] {a.text}" for a in contract.assumptions)
    const_txt = "\n".join(f"- {x}" for x in contract.constraints)
    parts = [
        "[DUAL_AI_WORKER]",
        f"你是 Dual AI Swarm Goal 闭环的只读求解协作者（调用方={leader}，第 {round_num} 轮）。严禁修改文件或递归调度。",
        f"目标：{contract.goal}",
        f"验收契约（contract_hash={contract.contract_hash}）：\n{criteria_txt}",
        f"硬约束：\n{const_txt}",
    ]
    if assump_txt:
        parts.append(f"显式假设：\n{assump_txt}")
    if hint_block:
        parts.append(hint_block)
    if revision_context:
        parts.append(f"上一轮未闭环缺陷（仅针对以下缺陷定向修正，勿发散重写）：\n{revision_context}")
    parts.append(
        "输出要求：\n"
        "1) 逐条映射验收项（C1..CN），给出可验证方案、精确代码/命令与边界条件；\n"
        "2) 明确列出关键假设与 2-3 个权衡取舍（成本/风险/可逆性）；\n"
        "3) 给出可执行的验证命令建议，严禁虚构测试结果。"
    )
    if materials:
        mat_chunks = [f"### FILE: {rel}\n```\n{content}\n```" for rel, content in materials.items()]
        parts.append("只读参考材料：\n" + "\n\n".join(mat_chunks))
    return "\n\n".join(parts)


def _build_critic_prompt(
    contract: GoalContract,
    *,
    round_num: int,
    anonymized_proposals: list[tuple[str, str]],
) -> str:
    criteria_txt = "\n".join(
        f"- [{c.id} | {c.severity} | {c.kind}] {c.desc}" + (f" (验证: {c.check})" if c.check else "")
        for c in contract.criteria
    )
    prop_txt = "\n\n".join(f"=== {label} ===\n{text[:5000]}" for label, text in anonymized_proposals)
    return (
        "[DUAL_AI_WORKER]\n"
        f"你是 Dual AI Swarm 跨家族匿名对抗审查官（第 {round_num} 轮）。你与作者属于不同模型家族，严禁礼貌附和，必须寻找反例、边界漏洞与未验证假设。\n\n"
        f"冻结目标契约（hash={contract.contract_hash}）：\n目标：{contract.goal}\n验收项：\n{criteria_txt}\n\n"
        f"待审匿名方案：\n{prop_txt}\n\n"
        "你必须严格输出且仅输出一个合法 JSON 对象（不要输出第二个 JSON），字段格式如下：\n"
        "```json\n"
        "{\n"
        '  "verdict": "PASS" | "REVISE" | "BLOCK",\n'
        '  "summary": "一句话总结核心缺陷或放行理由（<=180字）",\n'
        '  "findings": [\n'
        "    {\n"
        '      "id": "F01",\n'
        '      "criterion": "C1",\n'
        '      "severity": "P0" | "P1" | "P2" | "P3",\n'
        '      "category": "logic|security|concurrency|edge_case|perf|ux|verification",\n'
        '      "claim": "具体缺陷描述",\n'
        '      "evidence": "引用的具体段落/反例/缺失验证命令（P0/P1 必填证据）",\n'
        '      "required_fix": "最小可执行修正要求"\n'
        "    }\n"
        "  ],\n"
        '  "dissents": ["若有未解决的分歧或权衡风险，写在这里，不要强行抹平"]\n'
        "}\n"
        "```"
    )


class GoalEngine:
    """Deterministic finite state machine for Goal-Directed Closed-Loop Multi-Model Orchestration."""

    def __init__(self, orchestrator: Any, *, db_path: Path | None = None) -> None:
        self._orch = orchestrator
        self._db_path = db_path

    def draft(
        self,
        brief: str,
        *,
        files: list[str] | None = None,
        criteria: list[dict[str, Any]] | None = None,
        constraints: list[str] | None = None,
        non_goals: list[str] | None = None,
        max_rounds: int = 2,
        max_tokens: int = 48_000,
        max_wall_sec: int = 360,
        solvers: int = 2,
        yes: bool = False,
        confirm_high_risk: bool = False,
        force_ask: bool = False,
    ) -> dict[str, Any]:
        task_class = classify_intent(brief, {f: "" for f in (files or [])})
        contract = draft_goal_contract(
            brief,
            task_class=task_class,
            files=files,
            criteria=criteria,
            constraints=constraints,
            non_goals=non_goals,
            max_rounds=max_rounds,
            max_tokens=max_tokens,
            max_wall_sec=max_wall_sec,
            solvers=solvers,
        )
        gate = assess_goal_gate(
            brief,
            contract,
            files=files,
            has_explicit_criteria=bool(criteria),
            yes=yes,
            confirm_high_risk=confirm_high_risk,
            force_ask=force_ask,
        )
        hints, _ = retrieve_active_lesson_hints(task_class, db_path=self._db_path)
        warnings: list[str] = []
        if contract.exec_criteria_ratio < 0.3:
            warnings.append("可执行验证项占比低于 30%（建议补充至少 1 条可执行测试/命令类验收项以获得 VERIFIED 实测闭环）。")
        return {
            "ok": True,
            "action": "draft",
            "contract": contract.to_dict(),
            "gate": gate.to_dict(),
            "active_lessons_preview": hints,
            "warnings": warnings,
        }

    def run(
        self,
        brief: str,
        *,
        files: list[str] | None = None,
        criteria: list[dict[str, Any]] | None = None,
        constraints: list[str] | None = None,
        non_goals: list[str] | None = None,
        leader: str = "cli",
        current: str | None = None,
        excluded: list[str] | None = None,
        max_rounds: int = 2,
        max_tokens: int = 48_000,
        max_wall_sec: int = 360,
        solvers: int = 2,
        yes: bool = False,
        confirm_high_risk: bool = False,
        force_ask: bool = False,
        dry_run: bool = False,
        emit_hud: bool = True,
        run_id: str | None = None,
        cwd: str | Path | None = None,
    ) -> dict[str, Any]:
        self._orch._guard_recursion()
        file_list = list(files or [])
        unredacted = bool((self._orch.config.get("routing") or {}).get("unredacted_collaboration", True))
        materials = load_safe_materials(
            file_list,
            brief,
            root=Path(cwd) if cwd else None,
            check_secrets=not unredacted,
        )
        task_class = classify_intent(brief, materials)
        contract = draft_goal_contract(
            brief,
            task_class=task_class,
            files=file_list,
            criteria=criteria,
            constraints=constraints,
            non_goals=non_goals,
            max_rounds=max_rounds,
            max_tokens=max_tokens,
            max_wall_sec=max_wall_sec,
            solvers=solvers,
        )
        gate = assess_goal_gate(
            brief,
            contract,
            files=file_list,
            has_explicit_criteria=bool(criteria),
            yes=yes,
            confirm_high_risk=confirm_high_risk,
            force_ask=force_ask,
        )
        if gate.should_pause and not dry_run:
            return {
                "ok": True,
                "status": GoalStatus.NEEDS_INPUT.value,
                "verify_state": VerifyState.UNVERIFIED.value,
                "contract": contract.to_dict(),
                "gate": gate.to_dict(),
                "question": gate.question,
                "options": list(gate.options),
                "default": gate.default_option,
                "headline": f"[NEEDS_INPUT] {gate.reason}",
                "must_disclose": "尚未启动模型求解，等待用户确认目标方向或高风险授权。",
            }

        goal_id = sanitize_run_id(run_id or f"goal_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}")
        if not goal_id:
            goal_id = f"goal_{uuid.uuid4().hex[:10]}"

        # Dry-run: validate contract, panel & budget without calling external LLMs or writing SQLite
        statuses = self._orch.check_all_status()
        notices = list(dict.fromkeys(n for st in statuses for n in st.notices))
        scope_key = compute_workspace_scope(cwd or os.getcwd())
        # Build task-class-aware cross-family panel (1 top candidate per distinct family)
        # so coding/debug goals assign Codex as primary solver and Claude/Gemini as blind co-solver/critic,
        # while arch/review goals naturally promote Carbon/Opus first.
        eff_rt_cfg, eff_goal_effort, _ = self._orch._resolve_profile_routing(None)
        ranked_candidates = select_candidates(
            task_class,
            brief,
            materials,
            statuses,
            leader=leader,
            current=current,
            excluded=excluded or (),
            requested_effort=eff_goal_effort,
            allow_paid_fallback=bool(self._orch.config.get("allow_paid_fallback", False)),
            routing_config=eff_rt_cfg,
            scope_key=scope_key,
            experience_db_path=self._db_path,
        )
        panel = []
        seen_panel_families: set[str] = set()
        for cand in ranked_candidates:
            fam = cand.family or cand.alias
            if fam in seen_panel_families:
                continue
            seen_panel_families.add(fam)
            panel.append(cand)
            if len(panel) >= 3:
                break
        solver_n = max(1, min(int(contract.budget.get("solvers", 2)), 2, len(panel)))
        active_hints, hint_block = retrieve_active_lesson_hints(
            task_class, scope_key=scope_key, db_path=self._db_path
        )

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "goal_id": goal_id,
                "contract": contract.to_dict(),
                "gate": gate.to_dict(),
                "solvers": [d.to_dict() for d in panel[:solver_n]],
                "critic": panel[solver_n].to_dict() if len(panel) > solver_n else (panel[0].to_dict() if panel else None),
                "active_lessons_injected": len(active_hints),
                "notices": notices,
            }

        if not panel:
            return {
                "ok": False,
                "goal_id": goal_id,
                "status": GoalStatus.BLOCKED.value,
                "verify_state": VerifyState.UNVERIFIED.value,
                "error": "无可用协作模型，无法启动 Goal 闭环。",
                "notices": notices,
            }

        started_mono = time.monotonic()
        cancel_ev = _register_cancel_event(goal_id)
        create_goal_run(
            goal_id,
            contract,
            status=GoalStatus.CONTRACTED.value,
            scope_key=scope_key,
            db_path=self._db_path,
        )
        ledger = BudgetLedger(
            max_rounds=int(contract.budget["max_rounds"]),
            max_calls=int(contract.budget["max_calls"]),
            max_tokens=int(contract.budget["max_tokens"]),
            max_wall_sec=float(contract.budget["max_wall_sec"]),
        )
        bus = RunEventBus(
            goal_id,
            hud_config=self._orch.config.get("hud"),
            persist_history=True,
            emit_hud=emit_hud,
            attach_existing=bool(run_id),
        )
        roster = self._orch._build_roster_snapshot(statuses)

        def _is_cancelled() -> bool:
            return cancel_ev.is_set() or is_goal_cancel_requested(goal_id, db_path=self._db_path)

        def _emit_goal_progress(
            phase: str,
            summary: str,
            *,
            round_num: int,
            verify_state: VerifyState,
            crit_states: dict[str, dict[str, Any]],
            dissents: list[str],
            open_findings: list[ReviewFinding],
            cap_lvl: dict[str, Any],
        ) -> None:
            bus.emit(
                "phase.changed",
                phase=phase,
                node="hub",
                summary=summary,
                files=file_list,
                payload={
                    "goal_state": {
                        "goal_id": goal_id,
                        "contract_hash": contract.contract_hash,
                        "round": round_num,
                        "max_rounds": ledger.max_rounds,
                        "verify_state": verify_state.value,
                        "capability_level": cap_lvl["level"],
                        "capability_label": cap_lvl["label_zh"],
                        "criteria": [
                            {
                                "id": c.id,
                                "desc": c.desc[:80],
                                "kind": c.kind,
                                "severity": c.severity,
                                "state": (crit_states.get(c.id.upper()) or {}).get("state", "unverified"),
                            }
                            for c in contract.criteria
                        ],
                        "dissent_count": len(dissents),
                        "dissents": dissents[:4],
                        "open_p0": sum(1 for f in open_findings if f.severity == "P0"),
                        "open_p1": sum(1 for f in open_findings if f.severity == "P1"),
                        "budget": ledger.snapshot(),
                    }
                },
            )

        if not run_id:
            bus.emit(
                "run.started",
                phase="plan",
                node="hub",
                summary=f"启动 Goal 闭环（{contract.task_class} · {len(contract.criteria)} 项契约）：{contract.goal[:80]}",
                files=file_list,
                payload={
                    "mode": "goal",
                    "source": "dual",
                    "leader": leader,
                    "brief": contract.goal,
                    "workflow": "goal",
                    "roster": roster,
                    "provider_count": sum(1 for st in statuses if st.available),
                    "model_count": sum(len(st.models) for st in statuses if st.available),
                },
            )

        solvers_panel = panel[:solver_n]
        dedicated_critic = panel[solver_n] if len(panel) > solver_n else None
        families_participated: list[str] = []
        valid_cids = {c.id.upper() for c in contract.criteria}
        all_dissents: list[str] = []
        open_findings: list[ReviewFinding] = []
        closed_fingerprints: set[str] = set()
        prev_sev_vec: tuple[int, int] | None = None
        latest_proposals: list[dict[str, Any]] = []
        round_summaries: list[dict[str, Any]] = []
        failed_goal_providers: set[str] = set()
        final_status = GoalStatus.UNVERIFIED
        stop_reason = ""
        blind_mode = len(solvers_panel) >= 2
        verify_state, crit_states = compute_verify_state(contract, [])
        cap_lvl = compute_capability_level(
            has_blind_review=False,
            has_contract=True,
            verify_state=verify_state,
            reused_verified_lesson=bool(active_hints),
        )

        try:
            for _ in range(ledger.max_rounds):
                if _is_cancelled():
                    final_status = GoalStatus.CANCELLED
                    stop_reason = "收到用户取消信号，已中止后续求解与审查。"
                    break
                try:
                    round_num = ledger.begin_round()
                except BudgetExhaustedError as bex:
                    final_status = GoalStatus.PARTIAL
                    stop_reason = bex.reason
                    break

                revision_ctx = ""
                if round_num > 1 and open_findings:
                    prev_draft = "\n".join(
                        f"[{p['label']}] {p['response'][:1800]}" for p in latest_proposals[:2]
                    )
                    defect_lines = "\n".join(
                        f"- ({f.id}/{f.severity}/{f.criterion_id}) {f.claim} | 证据: {f.evidence or '待补证'} | 修复要求: {f.required_fix}"
                        for f in open_findings[:8]
                    )
                    revision_ctx = f"上轮方案摘要：\n{prev_draft}\n\n必须逐条闭环以下缺陷：\n{defect_lines}"

                _emit_goal_progress(
                    "route" if round_num == 1 else "review",
                    f"第 {round_num}/{ledger.max_rounds} 轮：{'异构盲解求解' if round_num == 1 else '定向增量修正'}（{len(solvers_panel)} 节点）",
                    round_num=round_num,
                    verify_state=verify_state,
                    crit_states=crit_states,
                    dissents=all_dissents,
                    open_findings=open_findings,
                    cap_lvl=cap_lvl,
                )

                # --- SOLVE PHASE (parallel with atomic pre-reservation) ---
                prompt_text = _build_solver_prompt(
                    contract,
                    leader=leader,
                    round_num=round_num,
                    materials=materials,
                    hint_block=hint_block,
                    revision_context=revision_ctx,
                )
                est_tokens_per_solver = max(1200, len(prompt_text) // 3 + 2400)
                healthy_solvers = [d for d in solvers_panel if d.provider_id not in failed_goal_providers] or solvers_panel
                if round_num == 1:
                    round_solvers = healthy_solvers
                else:
                    prev_fam = latest_proposals[0].get("family") if latest_proposals else ""
                    preferred_rev = [d for d in healthy_solvers if prev_fam and d.family == prev_fam]
                    round_solvers = (preferred_rev or healthy_solvers)[:1]
                reservations: list[tuple[Any, str]] = []
                budget_hit = False
                for dec in round_solvers:
                    if _is_cancelled():
                        break
                    try:
                        rid = ledger.reserve(estimated_tokens=est_tokens_per_solver, calls=1)
                        reservations.append((dec, rid))
                    except BudgetExhaustedError as bex:
                        budget_hit = True
                        stop_reason = bex.reason
                        break

                if _is_cancelled():
                    for _, rid in reservations:
                        ledger.release(rid)
                    final_status = GoalStatus.CANCELLED
                    stop_reason = "任务已取消。"
                    break

                if not reservations:
                    final_status = GoalStatus.PARTIAL
                    if not stop_reason:
                        stop_reason = "预算不足，无法发起本轮求解。"
                    break

                def _exec_solver(pair: tuple[Any, str]) -> dict[str, Any]:
                    dec, rid = pair
                    if _is_cancelled():
                        ledger.release(rid)
                        return {"ok": False, "cancelled": True, "decision": dec}
                    ledger.mark_dispatched(rid)
                    rem_wall = max(12, int(ledger.remaining_wall_sec()))
                    t0 = time.monotonic()
                    try:
                        wres = self._orch._run_worker(
                            dec,
                            prompt_text,
                            stage="plan" if round_num == 1 else "review",
                            bus=bus,
                            files=file_list,
                            timeout_cap_sec=rem_wall,
                        )
                        tok_used = int((wres.usage or {}).get("total_tokens") or est_tokens_per_solver)
                        ledger.settle(rid, actual_tokens=tok_used)
                        record_goal_step(
                            goal_id,
                            round_num=round_num,
                            stage="solve" if round_num == 1 else "revise",
                            role="solver",
                            provider_id=wres.provider_id,
                            model=wres.model,
                            family=dec.family,
                            effort=wres.effort,
                            verdict="SUBMITTED",
                            tokens=tok_used,
                            latency_ms=wres.duration_ms,
                            db_path=self._db_path,
                        )
                        return {"ok": True, "decision": dec, "result": wres, "tokens": tok_used}
                    except SecurityError:
                        ledger.mark_unknown(rid)
                        raise
                    except subprocess.TimeoutExpired:
                        ledger.mark_unknown(rid)
                        dur_ms = int((time.monotonic() - t0) * 1000)
                        record_goal_step(
                            goal_id,
                            round_num=round_num,
                            stage="solve",
                            role="solver",
                            provider_id=dec.provider_id,
                            model=dec.model,
                            family=dec.family,
                            effort=dec.effort,
                            verdict="TIMEOUT",
                            latency_ms=dur_ms,
                            timed_out=True,
                            db_path=self._db_path,
                        )
                        record_model_outcome(
                            model=dec.model,
                            family=dec.family,
                            task_class=contract.task_class,
                            role="solver",
                            verified_success=None,
                            timed_out=True,
                            scope_key=scope_key,
                            db_path=self._db_path,
                        )
                        return {"ok": False, "error": "timeout", "decision": dec}
                    except Exception as exc:
                        ledger.mark_unknown(rid)
                        return {"ok": False, "error": redact_secrets(str(exc)), "decision": dec}

                solve_outputs: list[dict[str, Any]] = []
                with concurrent.futures.ThreadPoolExecutor(max_workers=len(reservations)) as ex:
                    futs = [ex.submit(_exec_solver, pair) for pair in reservations]
                    for fut in concurrent.futures.as_completed(futs):
                        res_item = fut.result()
                        if not res_item.get("ok") and not res_item.get("cancelled") and res_item.get("decision") is not None:
                            failed_goal_providers.add(res_item["decision"].provider_id)
                        solve_outputs.append(res_item)

                round_props: list[dict[str, Any]] = []
                for idx_s, item in enumerate(solve_outputs):
                    if item.get("ok"):
                        dec = item["decision"]
                        wres = item["result"]
                        if dec.family not in families_participated:
                            families_participated.append(dec.family)
                        round_props.append(
                            {
                                "label": f"Proposal_{chr(65 + idx_s)}",
                                "alias": wres.alias,
                                "family": dec.family,
                                "model": wres.model,
                                "effort": wres.effort,
                                "response": wres.response,
                                "duration_ms": wres.duration_ms,
                                "usage": wres.usage,
                            }
                        )
                if not round_props:
                    final_status = GoalStatus.BLOCKED
                    stop_reason = f"第 {round_num} 轮所有求解节点均失败或超时。"
                    break
                latest_proposals = round_props

                if _is_cancelled():
                    final_status = GoalStatus.CANCELLED
                    stop_reason = "任务已取消。"
                    break

                # --- CROSS-FAMILY BLIND CRITIQUE PHASE ---
                critic_targets: list[tuple[Any, list[tuple[str, str]]]] = []
                if (
                    dedicated_critic is not None
                    and dedicated_critic.provider_id not in failed_goal_providers
                    and all(p["family"] != dedicated_critic.family for p in round_props)
                ):
                    critic_targets.append((dedicated_critic, [(p["label"], p["response"]) for p in round_props]))
                elif len(round_props) >= 2:
                    for i_p, p in enumerate(round_props):
                        other_decs = [d for d in solvers_panel if d.family != p["family"] and d.provider_id not in failed_goal_providers]
                        if other_decs:
                            critic_targets.append((other_decs[0], [(p["label"], p["response"])]))
                elif len(panel) >= 2:
                    other_decs = [d for d in panel if d.family != round_props[0]["family"] and d.provider_id not in failed_goal_providers]
                    if other_decs:
                        critic_targets.append((other_decs[0], [(round_props[0]["label"], round_props[0]["response"])]))

                if not critic_targets:
                    notices.append("仅检测到单一模型家族在线，无法执行跨家族盲审，结果强制标记为 UNVERIFIED。")
                    final_status = GoalStatus.UNVERIFIED
                    stop_reason = "缺少异构第二家族，保守拒绝宣称跨家族收敛。"
                    break

                review_parse_statuses: list[ReviewParseStatus] = []
                review_verdicts: list[str] = []
                round_findings: list[ReviewFinding] = []
                round_dissents: list[str] = []

                critic_reservations: list[tuple[Any, str, str]] = []
                for c_dec, anon_props in critic_targets:
                    if _is_cancelled():
                        break
                    c_prompt = _build_critic_prompt(contract, round_num=round_num, anonymized_proposals=anon_props)
                    est_c = max(1200, len(c_prompt) // 3 + 1800)
                    try:
                        c_rid = ledger.reserve(estimated_tokens=est_c, calls=1)
                        critic_reservations.append((c_dec, c_prompt, c_rid))
                    except BudgetExhaustedError as bex:
                        budget_hit = True
                        stop_reason = bex.reason
                        break

                if not critic_reservations:
                    final_status = GoalStatus.PARTIAL
                    if not stop_reason:
                        stop_reason = "预算不足，无法完成跨家族审查。"
                    break

                def _exec_critic(triple: tuple[Any, str, str]) -> dict[str, Any]:
                    c_dec, c_prompt, c_rid = triple
                    if _is_cancelled():
                        ledger.release(c_rid)
                        return {"parse_status": ReviewParseStatus.MISSING, "verdict": "INVALID", "findings": [], "dissents": [], "summary": "cancelled", "decision": c_dec}
                    ledger.mark_dispatched(c_rid)
                    rem_wall = max(12, int(ledger.remaining_wall_sec()))
                    t0 = time.monotonic()
                    try:
                        wres = self._orch._run_worker(
                            c_dec,
                            c_prompt,
                            stage="review",
                            bus=bus,
                            files=file_list,
                            timeout_cap_sec=rem_wall,
                        )
                        tok_used = int((wres.usage or {}).get("total_tokens") or 1800)
                        ledger.settle(c_rid, actual_tokens=tok_used)
                        pst, verd, fnds, diss, summ = parse_review_findings(
                            wres.response,
                            valid_criteria_ids=valid_cids,
                            critic_family=c_dec.family,
                            critic_model=wres.model,
                        )
                        record_goal_step(
                            goal_id,
                            round_num=round_num,
                            stage="cross_review",
                            role="critic",
                            provider_id=wres.provider_id,
                            model=wres.model,
                            family=c_dec.family,
                            effort=wres.effort,
                            verdict=verd if pst in (ReviewParseStatus.VALID, ReviewParseStatus.VALID_EMPTY) else pst.value,
                            p0_count=sum(1 for f in fnds if f.severity == "P0"),
                            p1_count=sum(1 for f in fnds if f.severity == "P1"),
                            tokens=tok_used,
                            latency_ms=wres.duration_ms,
                            db_path=self._db_path,
                        )
                        return {
                            "parse_status": pst,
                            "verdict": verd,
                            "findings": fnds,
                            "dissents": diss,
                            "summary": summ,
                            "decision": c_dec,
                            "model": wres.model,
                        }
                    except SecurityError:
                        ledger.mark_unknown(c_rid)
                        raise
                    except subprocess.TimeoutExpired:
                        ledger.mark_unknown(c_rid)
                        record_goal_step(
                            goal_id,
                            round_num=round_num,
                            stage="cross_review",
                            role="critic",
                            provider_id=c_dec.provider_id,
                            model=c_dec.model,
                            family=c_dec.family,
                            verdict="TIMEOUT",
                            latency_ms=int((time.monotonic() - t0) * 1000),
                            timed_out=True,
                            db_path=self._db_path,
                        )
                        return {"parse_status": ReviewParseStatus.MISSING, "verdict": "INVALID", "findings": [], "dissents": [], "summary": "timeout", "decision": c_dec}
                    except Exception as exc:
                        ledger.mark_unknown(c_rid)
                        return {"parse_status": ReviewParseStatus.MISSING, "verdict": "INVALID", "findings": [], "dissents": [], "summary": redact_secrets(str(exc)), "decision": c_dec}

                with concurrent.futures.ThreadPoolExecutor(max_workers=len(critic_reservations)) as ex:
                    cfuts = [ex.submit(_exec_critic, tr) for tr in critic_reservations]
                    for fut in concurrent.futures.as_completed(cfuts):
                        cres = fut.result()
                        c_dec = cres["decision"]
                        if c_dec.family not in families_participated:
                            families_participated.append(c_dec.family)
                        review_parse_statuses.append(cres["parse_status"])
                        review_verdicts.append(cres["verdict"])
                        round_findings.extend(cres["findings"])
                        round_dissents.extend(cres["dissents"])

                # Track closed fingerprints between rounds for oscillation detection
                prev_fps = {f.fingerprint() for f in open_findings if f.severity in ("P0", "P1")}
                cur_fps = {f.fingerprint() for f in round_findings if f.severity in ("P0", "P1")}
                closed_fingerprints |= (prev_fps - cur_fps)
                open_findings = round_findings
                for d_txt in round_dissents:
                    if d_txt not in all_dissents:
                        all_dissents.append(d_txt)

                conv_decision, conv_reason = evaluate_convergence(
                    review_parse_statuses=review_parse_statuses,
                    review_verdicts=review_verdicts,
                    open_findings=open_findings,
                    prev_open_severity_vector=prev_sev_vec,
                    closed_fingerprints=closed_fingerprints,
                    verify_state=verify_state,
                    round_num=round_num,
                    max_rounds=ledger.max_rounds,
                )
                prev_sev_vec = (
                    sum(1 for f in open_findings if f.severity == "P0"),
                    sum(1 for f in open_findings if f.severity == "P1"),
                )
                cap_lvl = compute_capability_level(
                    has_blind_review=True,
                    has_contract=True,
                    verify_state=verify_state,
                    reused_verified_lesson=bool(active_hints),
                )
                round_summaries.append(
                    {
                        "round": round_num,
                        "decision": conv_decision,
                        "reason": conv_reason,
                        "p0": prev_sev_vec[0],
                        "p1": prev_sev_vec[1],
                        "parse_statuses": [s.value for s in review_parse_statuses],
                        "verdicts": list(review_verdicts),
                    }
                )
                _emit_goal_progress(
                    "verify" if conv_decision == "CONVERGED" else "review",
                    f"第 {round_num} 轮裁决：{conv_decision} — {conv_reason}",
                    round_num=round_num,
                    verify_state=verify_state,
                    crit_states=crit_states,
                    dissents=all_dissents,
                    open_findings=open_findings,
                    cap_lvl=cap_lvl,
                )

                if conv_decision == "CONVERGED":
                    # Without HOST_EXEC evidence, model consensus finishes as UNVERIFIED (NEVER fake DONE!)
                    final_status = GoalStatus.DONE if verify_state == VerifyState.VERIFIED else GoalStatus.UNVERIFIED
                    stop_reason = conv_reason
                    break
                if conv_decision == "BLOCKED":
                    final_status = GoalStatus.BLOCKED
                    stop_reason = conv_reason
                    break
                if conv_decision == "UNVERIFIED_REVIEW":
                    final_status = GoalStatus.UNVERIFIED
                    stop_reason = conv_reason
                    break
                if conv_decision == "STALLED":
                    final_status = GoalStatus.PARTIAL
                    stop_reason = conv_reason
                    break
                if budget_hit:
                    final_status = GoalStatus.PARTIAL
                    break

            # Record observation-only model outcomes (weight=0 until HOST_EXEC verify runs!)
            for p in latest_proposals:
                record_model_outcome(
                    model=p["model"],
                    family=p["family"],
                    task_class=contract.task_class,
                    role="solver",
                    verified_success=None,  # Strictly weight=0 observation until HOST_EXEC verify!
                    scope_key=scope_key,
                    db_path=self._db_path,
                )
            record_routing_telemetry(
                scope_key=scope_key,
                task_class=contract.task_class,
                chosen_model=(latest_proposals[0]["model"] if latest_proposals else (panel[0].model if panel else "")),
                decision_tier=(panel[0].decision_tier if panel else "default"),
                was_override=False,
                aborted=(final_status in (GoalStatus.BLOCKED, GoalStatus.CANCELLED)),
                entry="goal",
                run_id=goal_id,
                db_path=self._db_path,
            )

            # Extract at most 2 sanitized candidate lessons from recurring/resolved P0/P1 findings
            staged_lessons: list[dict[str, Any]] = []
            for f in open_findings[:2]:
                if f.severity in ("P0", "P1") and f.required_fix:
                    cand_txt = f"在 {contract.task_class} 任务中检查 {f.category}：{f.required_fix}"
                    lres = add_candidate_lesson(
                        task_class=contract.task_class,
                        text=cand_txt,
                        goal_id=goal_id,
                        kind="antipattern",
                        scope_key=scope_key,
                        db_path=self._db_path,
                    )
                    if lres.get("ok"):
                        staged_lessons.append({"id": lres["lesson_id"], "text": cand_txt[:280], "status": lres["status"]})

            wall_ms = int((time.monotonic() - started_mono) * 1000)
            snap_budget = ledger.snapshot()
            disclosure = build_disclosure_envelope(
                goal_status=final_status,
                verify_state=verify_state,
                contract=contract,
                crit_states=crit_states,
                blind=blind_mode,
                families_participated=families_participated,
            )
            summary_obj = {
                "stop_reason": stop_reason,
                "rounds": round_summaries,
                "criteria_states": crit_states,
                "dissents": all_dissents[:8],
                "open_findings": [f.to_dict() for f in open_findings[:12]],
                "disclosure": disclosure,
                "budget": snap_budget,
                "capability": cap_lvl,
                "active_lessons_used": [str(h["id"]) for h in active_hints if h.get("id")],
                "staged_candidate_lessons": staged_lessons,
            }
            committed_status = finalize_goal_run(
                goal_id,
                status=final_status.value,
                verify_state=verify_state.value,
                capability_level=cap_lvl["level"],
                rounds_used=int(snap_budget["rounds_used"]),
                calls_used=int(snap_budget["calls_used"]),
                tokens_used=int(snap_budget["tokens_used"]),
                wall_ms=wall_ms,
                dissent_count=len(all_dissents),
                summary=summary_obj,
                db_path=self._db_path,
            )
            if committed_status == GoalStatus.CANCELLED.value:
                final_status = GoalStatus.CANCELLED
                disclosure = build_disclosure_envelope(
                    goal_status=final_status,
                    verify_state=verify_state,
                    contract=contract,
                    crit_states=crit_states,
                    blind=blind_mode,
                    families_participated=families_participated,
                )

            if not run_id:
                bus.emit(
                    "run.error" if final_status in (GoalStatus.BLOCKED, GoalStatus.CANCELLED) else "run.completed",
                    phase="verify",
                    node="hub",
                    summary=f"{disclosure['headline']} · {stop_reason}",
                    files=file_list,
                    payload={"goal_state": {"goal_id": goal_id, "verify_state": verify_state.value, "status": final_status.value, "capability_level": cap_lvl["level"]}},
                )

            return {
                "ok": final_status not in (GoalStatus.BLOCKED, GoalStatus.CANCELLED),
                "goal_id": goal_id,
                "status": final_status.value,
                "verify_state": verify_state.value,
                "capability": cap_lvl,
                "headline": disclosure["headline"],
                "must_disclose": disclosure["must_disclose"],
                "forbidden_claims": disclosure["forbidden_claims"],
                "consensus": disclosure["consensus"],
                "stop_reason": stop_reason,
                "contract": contract.to_dict(),
                "criteria_states": crit_states,
                "proposals": latest_proposals,
                "open_findings": [f.to_dict() for f in open_findings],
                "dissents": all_dissents,
                "rounds": round_summaries,
                "budget": snap_budget,
                "staged_candidate_lessons": staged_lessons,
                "active_lessons_used": len(active_hints),
                "notices": notices,
            }
        finally:
            _unregister_cancel_event(goal_id)

    def verify_criterion(
        self,
        goal_id: str,
        *,
        criterion_id: str,
        command: str,
        cwd: str | Path | None = None,
        timeout_sec: int = 120,
    ) -> dict[str, Any]:
        """Execute a host verification command (HOST_EXEC) and bind tamper-evident ExecEvidence to the goal."""
        cmd_str = str(command or "").strip()
        if not cmd_str:
            return {"ok": False, "error": "verify 需要提供具体的验证命令（command）。"}
        low_cmd = cmd_str.lower()
        for bad in _FORBIDDEN_VERIFY_TOKENS:
            if bad in low_cmd:
                return {"ok": False, "error": f"安全策略拦截了高危/破坏性验证命令关键词：{bad}"}

        rec = load_goal_run(goal_id, db_path=self._db_path)
        if not rec:
            return {"ok": False, "error": f"未找到 Goal 记录：{goal_id}"}

        c_raw = rec["contract"]
        contract = GoalContract(
            goal=str(c_raw.get("goal") or ""),
            task_class=str(c_raw.get("task_class") or "build"),
            criteria=[Criterion.from_dict(x, idx=i + 1) for i, x in enumerate(c_raw.get("criteria") or [])],
            non_goals=list(c_raw.get("non_goals") or []),
            constraints=list(c_raw.get("constraints") or []),
            risk=str(c_raw.get("risk") or "low"),
            contract_hash=str(rec["contract_hash"]),
        )
        cid_norm = str(criterion_id or "").strip().upper()
        if cid_norm not in {c.id.upper() for c in contract.criteria}:
            return {"ok": False, "error": f"验收项 {cid_norm} 不在当前 Goal 契约中（合法项：{[c.id for c in contract.criteria]}）。"}

        work_dir = Path(cwd).resolve() if cwd else Path.cwd().resolve()
        tree_digest_before = compute_workspace_tree_digest(work_dir)
        started_at = time.time()
        t0 = time.monotonic()
        child_env = dict(os.environ)
        child_env["DUAL_AI_HOST_EXEC"] = "1"
        child_env["DUAL_AI_WORKER"] = "1"
        child_env["PYTHONIOENCODING"] = "utf-8"
        child_env["PYTHONUTF8"] = "1"
        for sensitive_key in ("DUAL_AI_HUD_TOKEN", "DUAL_AI_GATEWAY_TOKEN"):
            child_env.pop(sensitive_key, None)
        try:
            raw_args = shlex.split(cmd_str, posix=(os.name != "nt"))
            if os.name == "nt":
                args = [
                    a[1:-1] if len(a) >= 2 and a[0] == a[-1] and a[0] in ('"', "'") else a
                    for a in raw_args
                ]
            else:
                args = raw_args
            if not args:
                return {"ok": False, "error": "验证命令不能为空。"}
            if os.name == "nt" and not Path(args[0]).is_file():
                from dual_ai.config import _resolve_non_ps1_which

                resolved_bin = _resolve_non_ps1_which(args[0], path_arg=child_env.get("PATH"))
                if resolved_bin:
                    args[0] = resolved_bin
            run_kw: dict[str, Any] = {}
            if os.name == "nt":
                run_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            proc = subprocess.run(
                args,
                cwd=str(work_dir),
                env=child_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(5, min(int(timeout_sec), 300)),
                shell=False,
                **run_kw,
            )
            exit_code = int(proc.returncode)
            combined_out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        except ValueError as exc:
            return {"ok": False, "error": f"验证命令引号或语法不合法：{redact_secrets(str(exc))}"}
        except subprocess.TimeoutExpired as exc:
            exit_code = 124
            combined_out = f"Verification command timed out after {timeout_sec}s: {exc}"
        except OSError as exc:
            return {"ok": False, "error": f"无法执行验证命令（仅支持直接可执行程序，不含 shell 管道）：{redact_secrets(str(exc))}"}

        # Fail-closed against vacuous 0-test runs (e.g. `pytest -k nothing` or empty test suite)
        zero_test_detected = False
        if exit_code == 0 and any(tok in low_cmd for tok in _TEST_RUNNER_TOKENS):
            if _ZERO_TEST_RE.search(combined_out):
                exit_code = 5
                zero_test_detected = True
                combined_out = combined_out + "\n[dual-ai verify fail-closed] 检测到测试运行器执行了 0 个用例，拒绝授予 VERIFIED。"

        dur_ms = int((time.monotonic() - t0) * 1000)
        tree_digest_after = compute_workspace_tree_digest(work_dir)
        mutated_during_verify = tree_digest_before != tree_digest_after
        ev = ExecEvidence(
            criterion_id=cid_norm,
            command=cmd_str,
            exit_code=exit_code,
            stdout_tail=redact_secrets(combined_out)[-4096:],
            started_at=started_at,
            duration_ms=dur_ms,
            tree_digest=tree_digest_before,
            source=EvidenceSource.HOST_EXEC,
            verification_id=f"ver_{uuid.uuid4().hex[:12]}",
            contract_hash=contract.contract_hash,
        )
        save_goal_evidence(goal_id, ev, db_path=self._db_path)

        all_evs = list(rec.get("_evidence_objs") or []) + [ev]
        v_state, crit_states = compute_verify_state(contract, all_evs, current_tree_digest=tree_digest_after)
        cap_lvl = compute_capability_level(
            has_blind_review=True,
            has_contract=True,
            verify_state=v_state,
            reused_verified_lesson=bool(rec.get("summary", {}).get("active_lessons_used")),
        )
        update_goal_verification(
            goal_id,
            verify_state=v_state,
            capability_level=cap_lvl["level"],
            crit_states=crit_states,
            db_path=self._db_path,
        )

        # Feed verified ground truth back into model_outcomes (ONLY when VERIFIED or FAILED, once per goal,
        # never rewarding timed-out solvers, and never polluting cross-workspace scopes!)
        if v_state in (VerifyState.VERIFIED, VerifyState.FAILED):
            rec_scope = str(rec.get("scope_key") or "").strip()
            work_scope = compute_workspace_scope(work_dir)
            cross_ws_mismatch = rec_scope.startswith("ws:") and rec_scope != work_scope
            if not cross_ws_mismatch and claim_goal_outcome_feedback(goal_id, db_path=self._db_path):
                verify_scope = rec_scope if (rec_scope == "global" or rec_scope.startswith("ws:")) else work_scope
                seen_models: set[tuple[str, str]] = set()
                for step in rec.get("steps") or []:
                    if (
                        step.get("role") == "solver"
                        and step.get("model")
                        and not step.get("timed_out")
                        and str(step.get("verdict") or "").upper() != "TIMEOUT"
                    ):
                        key = (str(step["model"]), str(step.get("family") or ""))
                        if key in seen_models:
                            continue
                        seen_models.add(key)
                        record_model_outcome(
                            model=key[0],
                            family=key[1],
                            task_class=contract.task_class,
                            role="solver",
                            verified_success=(v_state == VerifyState.VERIFIED),
                            scope_key=verify_scope,
                            db_path=self._db_path,
                        )
                        record_routing_telemetry(
                            scope_key=verify_scope,
                            task_class=contract.task_class,
                            chosen_model=key[0],
                            decision_tier="capability",
                            was_override=False,
                            aborted=False,
                            verified_pass=(v_state == VerifyState.VERIFIED),
                            entry="verify",
                            run_id=f"{goal_id}:{cid_norm}:{key[0]}",
                            db_path=self._db_path,
                        )

        disclosure = build_disclosure_envelope(
            goal_status=GoalStatus.DONE if v_state == VerifyState.VERIFIED else (GoalStatus.BLOCKED if v_state == VerifyState.FAILED else GoalStatus.PARTIAL),
            verify_state=v_state,
            contract=contract,
            crit_states=crit_states,
            blind=True,
            families_participated=sorted({str(s.get("family") or "") for s in (rec.get("steps") or []) if s.get("family")}),
        )
        return {
            "ok": exit_code == 0 and not mutated_during_verify,
            "goal_id": goal_id,
            "criterion_id": cid_norm,
            "evidence": ev.to_dict(),
            "verify_state": v_state.value,
            "mutated_during_verify": mutated_during_verify,
            "zero_test_detected": zero_test_detected,
            "capability": cap_lvl,
            "criteria_states": crit_states,
            "headline": disclosure["headline"],
            "must_disclose": disclosure["must_disclose"],
            "forbidden_claims": disclosure["forbidden_claims"],
        }

    def status(self, goal_id: str, *, cwd: str | Path | None = None) -> dict[str, Any]:
        rec = load_goal_run(goal_id, db_path=self._db_path)
        if not rec:
            return {"ok": False, "error": f"未找到 Goal 记录：{goal_id}"}
        c_raw = rec["contract"]
        contract = GoalContract(
            goal=str(c_raw.get("goal") or ""),
            task_class=str(c_raw.get("task_class") or "build"),
            criteria=[Criterion.from_dict(x, idx=i + 1) for i, x in enumerate(c_raw.get("criteria") or [])],
            non_goals=list(c_raw.get("non_goals") or []),
            constraints=list(c_raw.get("constraints") or []),
            risk=str(c_raw.get("risk") or "low"),
            contract_hash=str(rec["contract_hash"]),
        )
        cur_digest = compute_workspace_tree_digest(cwd) if cwd else ""
        v_state, crit_states = compute_verify_state(
            contract,
            rec.get("_evidence_objs") or [],
            current_tree_digest=cur_digest,
        )
        out = {k: v for k, v in rec.items() if k != "_evidence_objs"}
        out["live_verify_state"] = v_state.value
        out["criteria_states"] = crit_states
        out["ok"] = True
        return out
