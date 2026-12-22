"""Hardening & anti-echo-chamber regression tests for Evolution & Memory v1.5.x:
- P0 bitwise anti-echo-chamber invariance under 1,000+ weight=0 observations & unverified timeouts
- P0 legacy v1 signal/telemetry isolation & read-only zero-mutation guarantee on v2 DB
- P0 store-layer write guards under DUAL_AI_WORKER=1 and DUAL_AI_HOST_EXEC=1
- P0 pin_habit_progress server-side resolution, forgery rejection, and MCP read-only boundary
- P1 3-key habit aggregation with >=60% dominant effort inference
- P1 consult/debate/swarm honest telemetry, model-vs-effort override split, abort recording, run_id idempotency
- P1 goal_engine scope_key persistence across create/load/verify/lesson lifecycle
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from dual_ai.experience_store import (
    add_candidate_lesson,
    compute_feedback_adjustment,
    compute_workspace_scope,
    create_goal_run,
    finalize_goal_run,
    get_evolution_stats,
    list_active_preferences,
    list_habit_inbox,
    list_habit_progress,
    load_goal_run,
    lookup_confirmed_preference,
    pin_habit_progress,
    purge_experience_store,
    record_goal_step,
    record_habit_signal,
    record_model_outcome,
    record_routing_telemetry,
    request_goal_cancel,
    save_goal_evidence,
    set_confirmed_preference,
    update_goal_verification,
)
from dual_ai.goal_contract import EvidenceSource, ExecEvidence, VerifyState, draft_goal_contract
from dual_ai.mcp_server import handle_mcp_request
from dual_ai.orchestrator import DualAIOrchestrator
from dual_ai.providers import ProviderAdapter, ProviderUnavailable
from dual_ai.types import ModelCapabilities, ProviderConfig, ProviderStatus


class _StubAdapter(ProviderAdapter):
    def __init__(self, pid: str, alias: str, family: str, model: str, *, reply: str = "ok", fail: bool = False):
        super().__init__(
            ProviderConfig(
                id=pid,
                kind="codex_cli" if family == "codex" else "antigravity_cli",
                enabled=True,
                display_name=pid,
                family=family,
                default_model=model,
            )
        )
        self._alias = alias
        self._family = family
        self._model = model
        self._reply = reply
        self._fail = fail

    def check_status(self) -> ProviderStatus:
        cap = ModelCapabilities(
            slug=self._model,
            provider_id=self.config.id,
            family=self._family,
            alias=self._alias,
            display_name=self._model,
            version_key=(6, 3),
            tier="flagship",
            priority=10,
            default_effort="high",
            supported_efforts=("low", "medium", "high", "xhigh"),
            auto_efforts=("low", "medium", "high", "xhigh"),
        )
        return ProviderStatus(
            provider_id=self.config.id,
            kind=self.config.kind,
            available=True,
            auth_mode="oauth",
            display_name=self.config.id,
            remaining_percent={f"{self._family}.5h": 95.0},
            models=[cap],
            flagship=self._model,
            family=self._family,
            enabled=True,
        )

    def invoke(self, prompt: str, *, model: str, effort: str | None = None, timeout_sec: int | None = None) -> tuple[str, str]:
        if self._fail:
            raise ProviderUnavailable(f"{self._alias} unavailable")
        return model or self._model, self._reply


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_p0_anti_echo_chamber_bitwise_invariance_under_observations(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    ws = compute_workspace_scope(tmp_path / "repo_inv")

    # Seed verified ground truth (6 passes + 1 verified fail with timeout)
    for _ in range(6):
        assert record_model_outcome(
            model="gpt-6.3-astra",
            family="codex",
            task_class="build",
            role="solver",
            verified_success=True,
            scope_key=ws,
            db_path=db,
        )
    assert record_model_outcome(
        model="gpt-6.3-astra",
        family="codex",
        task_class="build",
        role="solver",
        verified_success=False,
        timed_out=True,
        scope_key=ws,
        db_path=db,
    )

    # Pin verified_updated_ts into the past to verify observation writes never refresh decay age!
    past_ts = 1790000000.0
    conn = sqlite3.connect(str(db))
    conn.execute("UPDATE model_outcomes SET verified_updated_ts = ?, updated_ts = ?", (past_ts, past_ts))
    conn.commit()
    conn.close()

    eval_now = past_ts + 15 * 86400
    before = compute_feedback_adjustment(
        model="gpt-6.3-astra", task_class="build", role="solver", scope_key=ws, db_path=db, now_ts=eval_now
    )
    assert before["active"] is True
    assert before["verified_samples"] == 7

    # Flood 1,000 weight=0 observations (including unverified timeouts)
    for i in range(1000):
        assert record_model_outcome(
            model="gpt-6.3-astra",
            family="codex",
            task_class="build",
            role="solver",
            verified_success=None,
            timed_out=(i % 10 == 0),
            scope_key=ws,
            db_path=db,
        )

    after = compute_feedback_adjustment(
        model="gpt-6.3-astra", task_class="build", role="solver", scope_key=ws, db_path=db, now_ts=eval_now
    )
    assert after["observation_samples"] == 1000
    assert after["verified_samples"] == before["verified_samples"]
    assert after["posterior_mean"] == before["posterior_mean"]
    assert after["delta"] == before["delta"]
    assert after["active"] == before["active"]

    # Also verify exact SQLite verified columns remained untouched by 1,000 observations!
    conn = sqlite3.connect(str(db))
    mo_raw = conn.execute(
        "SELECT alpha, beta, verified_samples, verified_timeouts, verified_updated_ts FROM model_outcomes WHERE model='gpt-6.3-astra'"
    ).fetchone()
    conn.close()
    assert mo_raw == (9.0, 4.0, 7, 1, past_ts)


def test_p0_v2_readonly_zero_mutation_and_legacy_v1_signal_isolation(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    ws = compute_workspace_scope(tmp_path / "repo_v2")

    # Build a realistic v1.4.0 (user_version=2) DB lacking v3 columns
    conn = sqlite3.connect(str(db))
    conn.executescript(
        f"""
        CREATE TABLE goal_runs (goal_id TEXT PRIMARY KEY, contract_hash TEXT NOT NULL, task_class TEXT NOT NULL, status TEXT NOT NULL, verify_state TEXT NOT NULL DEFAULT 'unverified', capability_level TEXT NOT NULL DEFAULT 'L1', rounds_used INTEGER NOT NULL DEFAULT 0, calls_used INTEGER NOT NULL DEFAULT 0, tokens_used INTEGER NOT NULL DEFAULT 0, wall_ms INTEGER NOT NULL DEFAULT 0, exec_criteria_ratio REAL NOT NULL DEFAULT 0.0, dissent_count INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0, contract_json TEXT NOT NULL, summary_json TEXT NOT NULL DEFAULT '{{}}', scope_key TEXT NOT NULL DEFAULT 'legacy', created_ts REAL NOT NULL, updated_ts REAL NOT NULL);
        CREATE TABLE goal_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id TEXT NOT NULL, round INTEGER NOT NULL, stage TEXT NOT NULL, role TEXT NOT NULL, provider_id TEXT NOT NULL, model TEXT NOT NULL, family TEXT NOT NULL, effort TEXT NOT NULL DEFAULT '', verdict TEXT NOT NULL DEFAULT '', p0_count INTEGER NOT NULL DEFAULT 0, p1_count INTEGER NOT NULL DEFAULT 0, tokens INTEGER NOT NULL DEFAULT 0, latency_ms INTEGER NOT NULL DEFAULT 0, timed_out INTEGER NOT NULL DEFAULT 0, created_ts REAL NOT NULL);
        CREATE TABLE goal_evidences (verification_id TEXT PRIMARY KEY, goal_id TEXT NOT NULL, contract_hash TEXT NOT NULL, criterion_id TEXT NOT NULL, source TEXT NOT NULL, command_hash TEXT NOT NULL, command_redacted TEXT NOT NULL, exit_code INTEGER NOT NULL, tree_digest TEXT NOT NULL, stdout_tail TEXT NOT NULL DEFAULT '', duration_ms INTEGER NOT NULL DEFAULT 0, started_at REAL NOT NULL);
        CREATE TABLE model_outcomes (scope_key TEXT NOT NULL DEFAULT 'global', model TEXT NOT NULL, family TEXT NOT NULL, task_class TEXT NOT NULL, role TEXT NOT NULL, alpha REAL NOT NULL DEFAULT 3.0, beta REAL NOT NULL DEFAULT 3.0, verified_samples INTEGER NOT NULL DEFAULT 0, observation_samples INTEGER NOT NULL DEFAULT 0, review_tp INTEGER NOT NULL DEFAULT 0, review_fp INTEGER NOT NULL DEFAULT 0, timeouts INTEGER NOT NULL DEFAULT 0, updated_ts REAL NOT NULL, PRIMARY KEY (scope_key, model, task_class, role));
        CREATE TABLE lessons (id TEXT PRIMARY KEY, scope_key TEXT NOT NULL DEFAULT 'legacy', task_class TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'heuristic', text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'candidate', support INTEGER NOT NULL DEFAULT 1, contradict INTEGER NOT NULL DEFAULT 0, last_used_ts REAL NOT NULL DEFAULT 0.0, created_ts REAL NOT NULL, updated_ts REAL NOT NULL);
        CREATE TABLE lesson_supports (lesson_id TEXT NOT NULL, goal_id TEXT NOT NULL, created_ts REAL NOT NULL, PRIMARY KEY (lesson_id, goal_id));
        CREATE TABLE user_methods (id TEXT PRIMARY KEY, scope_key TEXT NOT NULL DEFAULT 'global', task_class TEXT NOT NULL, title TEXT NOT NULL, preferred_model TEXT NOT NULL, preferred_effort TEXT NOT NULL DEFAULT '', constraints_json TEXT NOT NULL DEFAULT '[]', verify_cmd_hint TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'candidate', support_days INTEGER NOT NULL DEFAULT 0, support_sessions INTEGER NOT NULL DEFAULT 0, uses INTEGER NOT NULL DEFAULT 0, expires_ts REAL NOT NULL DEFAULT 0.0, muted_until_ts REAL NOT NULL DEFAULT 0.0, created_ts REAL NOT NULL, updated_ts REAL NOT NULL);
        CREATE TABLE habit_signals (id INTEGER PRIMARY KEY AUTOINCREMENT, scope_key TEXT NOT NULL, task_class TEXT NOT NULL, signal_type TEXT NOT NULL, chosen_model TEXT NOT NULL, chosen_effort TEXT NOT NULL DEFAULT '', prev_model TEXT NOT NULL DEFAULT '', day_key TEXT NOT NULL, session_key TEXT NOT NULL, created_ts REAL NOT NULL);
        CREATE TABLE routing_telemetry (id INTEGER PRIMARY KEY AUTOINCREMENT, scope_key TEXT NOT NULL DEFAULT 'global', task_class TEXT NOT NULL, chosen_model TEXT NOT NULL, decision_tier TEXT NOT NULL DEFAULT 'default', was_override INTEGER NOT NULL DEFAULT 0, aborted INTEGER NOT NULL DEFAULT 0, verified_pass INTEGER, created_ts REAL NOT NULL);
        INSERT INTO habit_signals (scope_key, task_class, signal_type, chosen_model, chosen_effort, prev_model, day_key, session_key, created_ts)
        VALUES
            ('{ws}', 'review', 'manual_override', 'codex', 'high', '', '2026-12-10', 's1', 1797000000.0),
            ('{ws}', 'review', 'manual_override', 'codex', 'medium', '', '2026-12-11', 's2', 1797086400.0),
            ('{ws}', 'review', 'manual_override', 'codex', 'low', '', '2026-12-12', 's3', 1797172800.0),
            ('{ws}', 'review', 'manual_override', 'codex', 'low', '', '2026-12-13', 's4', 1797259200.0);
        INSERT INTO routing_telemetry (scope_key, task_class, chosen_model, decision_tier, was_override, aborted, verified_pass, created_ts)
        VALUES ('{ws}', 'review', 'gpt-6.3-astra', 'explicit', 1, 0, NULL, 1797259200.0);
        PRAGMA user_version = 2;
        """
    )
    conn.commit()
    conn.close()

    # 1. Read-only stats call MUST NOT modify DB bytes and MUST isolate legacy v1 records!
    hash_before = _file_sha256(db)
    stats_ro = get_evolution_stats(db_path=db)
    assert _file_sha256(db) == hash_before
    assert stats_ro["legacy_signals_total"] == 4
    assert stats_ro["eligible_signals_total"] == 0
    assert stats_ro["habit_progress"] == []
    assert stats_ro["habit_inbox"] == []
    assert stats_ro["metrics"]["consult_routed_v2"] == 0
    assert stats_ro["metrics"]["legacy_routed_v1"] == 1
    assert stats_ro["metrics"]["override_rate_pct"] == 0.0

    # 2. Recording a single new v2 signal triggers v2->v3 migration, yet old v1 rows NEVER count toward inbox!
    r1 = record_habit_signal(
        scope_key=ws,
        task_class="review",
        signal_type="manual_override",
        chosen_model="codex",
        chosen_effort="high",
        session_key="s_new_1",
        day_key="2026-12-14",
        now_ts=1797345600.0,
        db_path=db,
    )
    assert r1["ok"] is True and r1["candidate_created"] is False
    assert list_habit_inbox(scope_key=ws, now_ts=1797345700.0, db_path=db) == []

    # 3. 3-key aggregation across mixed high/medium/low reaches inbox cleanly with empty preferred_effort (<60%)
    record_habit_signal(
        scope_key=ws, task_class="review", signal_type="manual_override", chosen_model="codex", chosen_effort="medium",
        session_key="s_new_2", day_key="2026-12-15", now_ts=1797432000.0, db_path=db,
    )
    r3 = record_habit_signal(
        scope_key=ws, task_class="review", signal_type="manual_override", chosen_model="codex", chosen_effort="low",
        session_key="s_new_3", day_key="2026-12-16", now_ts=1797518400.0, db_path=db,
    )
    assert r3["ok"] is True and r3["candidate_created"] is True
    inbox = list_habit_inbox(scope_key=ws, now_ts=1797518500.0, db_path=db)
    assert len(inbox) == 1
    assert inbox[0]["preferred_model"] == "codex"
    assert inbox[0]["preferred_effort"] == ""  # Mixed high/medium/low -> no false effort lock!

    # 4. Dominant effort (>=60% and >=2 votes) IS inferred cleanly
    for idx, eff in enumerate(("high", "high", "low", "high")):
        record_habit_signal(
            scope_key=ws, task_class="debug", signal_type="manual_override", chosen_model="opus", chosen_effort=eff,
            session_key=f"dbg_{idx}", day_key=f"2026-12-1{idx}", now_ts=1797000000.0 + idx * 86400, db_path=db,
        )
    dbg_inbox = [x for x in list_habit_inbox(scope_key=ws, now_ts=1797345600.0, db_path=db) if x["task_class"] == "debug"]
    assert len(dbg_inbox) == 1 and dbg_inbox[0]["preferred_effort"] == "high"


def test_p0_store_write_guards_and_pin_habit_security(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    ws_a = compute_workspace_scope(tmp_path / "ws_a")
    ws_b = compute_workspace_scope(tmp_path / "ws_b")

    # 1. Store-layer write guard blocks ALL writes under DUAL_AI_WORKER=1 and DUAL_AI_HOST_EXEC=1
    for env_key in ("DUAL_AI_WORKER", "DUAL_AI_HOST_EXEC"):
        monkeypatch.setenv(env_key, "1")
        assert record_routing_telemetry(scope_key=ws_a, task_class="build", chosen_model="codex", db_path=db) is False
        assert record_model_outcome(model="codex", family="codex", task_class="build", role="solver", verified_success=True, db_path=db) is False
        assert record_habit_signal(scope_key=ws_a, task_class="build", signal_type="manual_override", chosen_model="codex", db_path=db)["recorded"] is False
        assert add_candidate_lesson(task_class="build", text="必须检查空指针边界避免崩溃", goal_id="g1", scope_key=ws_a, db_path=db)["ok"] is False
        assert create_goal_run("g_blocked", draft_goal_contract("test"), scope_key=ws_a, db_path=db) is False
        assert set_confirmed_preference(scope_key=ws_a, task_class="build", preferred_model="codex", db_path=db)["ok"] is False
        assert pin_habit_progress("prog_deadbeef0000", db_path=db)["ok"] is False
        assert purge_experience_store(db_path=db)["ok"] is False
        monkeypatch.delenv(env_key, raising=False)
    assert not db.exists()

    # 2. Record 1 valid v2 signal (below 3-day inbox threshold) -> appears in habit_progress
    now_t = 1797600000.0
    record_habit_signal(
        scope_key=ws_a, task_class="architecture", signal_type="manual_override",
        chosen_model="opus", chosen_effort="high", session_key="sess_1", day_key="2026-12-20", now_ts=now_t, db_path=db,
    )
    prog = list_habit_progress(scope_key=ws_a, now_ts=now_t + 10, db_path=db)
    assert prog["habit_progress_total"] == 1
    pid = prog["items"][0]["id"]
    assert pid.startswith("prog_")

    # 3. Forged / arbitrary model strings rejected by pin_habit_progress
    assert pin_habit_progress("codex", now_ts=now_t + 20, db_path=db)["ok"] is False
    assert pin_habit_progress("prog_000000000000", now_ts=now_t + 20, db_path=db)["ok"] is False

    # 4. Model-visible MCP dual_ai_memory MUST reject pin_pref / pin_pref_global (zero DB mutation)
    hash_before = _file_sha256(db)
    for bad_act in ("pin_pref", "pin_pref_global"):
        resp = handle_mcp_request({
            "jsonrpc": "2.0",
            "id": 401,
            "method": "tools/call",
            "params": {"name": "dual_ai_memory", "arguments": {"action": bad_act}},
        })
        assert resp["result"]["isError"] is True
    assert _file_sha256(db) == hash_before

    # 5. Trusted App-only tool succeeds and pins strictly to ws_a (zero leak to ws_b!)
    app_pin = handle_mcp_request({
        "jsonrpc": "2.0",
        "id": 402,
        "method": "tools/call",
        "params": {"name": "dual_ai_app_memory_action", "arguments": {"action": "pin_pref", "lesson_id": pid}},
    })
    assert app_pin["result"]["isError"] is False
    assert lookup_confirmed_preference(ws_a, "architecture", db_path=db)["preferred_model"] == "opus"
    assert lookup_confirmed_preference(ws_b, "architecture", db_path=db) is None
    assert len(list_active_preferences(scope_key=ws_a, db_path=db)) == 1
    # Once pinned, the group leaves habit_progress
    assert list_habit_progress(scope_key=ws_a, now_ts=now_t + 30, db_path=db)["habit_progress_total"] == 0


def test_p1_orchestrator_consult_debate_swarm_honest_telemetry_and_idempotency(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    ws = tmp_path / "proj_orch"
    ws.mkdir()

    orch = DualAIOrchestrator(config={"providers": [], "routing": {"feedback_mode": "shadow"}}, persist_telemetry=True)
    orch.adapters = {
        "codex": _StubAdapter("codex", "codex", "codex", "gpt-6.3-astra", reply="codex ok"),
        "antigravity": _StubAdapter("antigravity", "opus", "claude", "claude-opus-5-5-high", reply="opus ok"),
    }

    # 1. consult with ONLY requested_effort='high' -> was_override=0, effort_override=1, 0 habit_signals, +1 obs
    res_eff = orch.consult("分析并发锁竞争", mode="review", requested_effort="high", emit_hud=False, cwd=ws)
    assert res_eff.get("response")
    st1 = get_evolution_stats(db_path=db)
    assert st1["metrics"]["consult_routed_v2"] == 1
    assert st1["metrics"]["override_rate_pct"] == 0.0
    assert st1["metrics"]["effort_override_count"] == 1
    assert st1["habit_signals_total"] == 0
    assert st1["model_outcomes"]["observation_samples"] == 1
    assert st1["model_outcomes"]["verified_samples"] == 0

    # 2. consult with explicit target='opus' -> was_override=1 (1/2 = 50%), +1 v2 habit_signal
    res_ovr = orch.consult("审查锁顺序", mode="review", target="opus", requested_effort="high", emit_hud=False, cwd=ws)
    assert res_ovr.get("selected") == "opus"
    st2 = get_evolution_stats(db_path=db)
    assert st2["metrics"]["consult_routed_v2"] == 2
    assert st2["metrics"]["override_rate_pct"] == 50.0
    assert st2["eligible_signals_total"] == 1
    assert st2["habit_progress_total"] == 1

    # 3. debate across 2 families -> +1 debate telemetry, +2 obs samples, 0 habit signals, consult override_rate STILL 50.0%!
    res_deb = orch.debate("比较 WAL 与回滚日志", max_members=2, emit_hud=False, cwd=ws)
    assert len(res_deb.get("results") or []) == 2
    st3 = get_evolution_stats(db_path=db)
    assert st3["metrics"]["routed_by_entry"]["debate"] == 1
    assert st3["metrics"]["consult_routed_v2"] == 2
    assert st3["metrics"]["override_rate_pct"] == 50.0  # Not diluted by debate!
    assert st3["eligible_signals_total"] == 1  # Debate never creates habit signals!
    assert st3["model_outcomes"]["observation_samples"] == 4  # 2 consult + 2 debate

    # 4. swarm pipeline -> +1 swarm telemetry, +4 stage obs samples, 0 habit signals
    res_sw = orch.swarm("设计限流中间件", emit_hud=False, cwd=ws)
    assert len(res_sw.get("stages") or []) == 4
    st4 = get_evolution_stats(db_path=db)
    assert st4["metrics"]["routed_by_entry"]["swarm"] == 1
    assert st4["metrics"]["override_rate_pct"] == 50.0
    assert st4["eligible_signals_total"] == 1
    assert st4["model_outcomes"]["observation_samples"] == 8

    # 5. consult failure path -> records aborted=True, adds 0 obs and 0 habit signals
    orch_fail = DualAIOrchestrator(config={"providers": [], "routing": {}}, persist_telemetry=True)
    orch_fail.adapters = {"codex": _StubAdapter("codex", "codex", "codex", "gpt-6.3-astra", fail=True)}
    res_fail = orch_fail.consult("测试失败路径", mode="debug", target="codex", emit_hud=False, cwd=ws)
    assert res_fail.get("error")
    st5 = get_evolution_stats(db_path=db)
    assert st5["metrics"]["consult_routed_v2"] == 3
    assert st5["metrics"]["abort_rate_pct"] > 0.0
    assert st5["eligible_signals_total"] == 1  # Failed target override MUST NOT write habit signal!
    assert st5["model_outcomes"]["observation_samples"] == 8

    # 6. Idempotent run_id deduplication on routing_telemetry
    assert record_routing_telemetry(
        scope_key=compute_workspace_scope(ws), task_class="build", chosen_model="gpt-6.3-astra",
        entry="consult", run_id="run_idem_001", db_path=db,
    )
    assert record_routing_telemetry(
        scope_key=compute_workspace_scope(ws), task_class="build", chosen_model="gpt-6.3-astra",
        entry="consult", run_id="run_idem_001", db_path=db,
    )
    st6 = get_evolution_stats(db_path=db)
    assert st6["metrics"]["consult_routed_v2"] == 4  # Incremented exactly once!


def test_p1_goal_run_persists_workspace_scope_key(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    ws_a = compute_workspace_scope(tmp_path / "goal_ws_a")

    c = draft_goal_contract("验证目标作用域持久化")
    assert create_goal_run("goal_scope_1", c, scope_key=ws_a, db_path=db) is True
    loaded = load_goal_run("goal_scope_1", db_path=db)
    assert loaded is not None
    assert loaded["scope_key"] == ws_a


def test_p1_opus_audit_fixes_goal_write_guards_attached_runs_and_v2_migration_timeouts(monkeypatch, tmp_path: Path):
    """Covers P1-1, P1-2, and P1-3 findings from Claude Opus source-level final audit."""
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    ws = compute_workspace_scope(tmp_path / "opus_p1_ws")

    # P1-1: ALL 5 goal mutation helpers blocked under BOTH DUAL_AI_HOST_EXEC=1 and DUAL_AI_WORKER=1
    c = draft_goal_contract("验证 HOST_EXEC 禁止篡改目标与证据")
    assert create_goal_run("goal_guard_1", c, scope_key=ws, db_path=db) is True
    hash_before = _file_sha256(db)
    for env_key in ("DUAL_AI_HOST_EXEC", "DUAL_AI_WORKER"):
        monkeypatch.setenv(env_key, "1")
        try:
            assert record_goal_step("goal_guard_1", round_num=1, stage="solve", role="solver", provider_id="p", model="m", family="codex", db_path=db) is False
            assert request_goal_cancel("goal_guard_1", db_path=db)["ok"] is False
            assert finalize_goal_run("goal_guard_1", status="DONE", verify_state="verified", capability_level="L3", rounds_used=1, calls_used=1, tokens_used=10, wall_ms=10, dissent_count=0, summary={}, db_path=db) == "RESTRICTED"
            ev = ExecEvidence(
                verification_id="v_forged", contract_hash=c.contract_hash, criterion_id="c1",
                source=EvidenceSource.HOST_EXEC, command="pytest", exit_code=0, tree_digest="abc",
                stdout_tail="ok", started_at=1790000000.0, duration_ms=10,
            )
            assert save_goal_evidence("goal_guard_1", ev, db_path=db) is False
            assert update_goal_verification("goal_guard_1", verify_state=VerifyState.VERIFIED, capability_level="L3", crit_states={}, db_path=db) is False
        finally:
            monkeypatch.delenv(env_key, raising=False)
    assert _file_sha256(db) == hash_before
    loaded = load_goal_run("goal_guard_1", db_path=db)
    assert loaded is not None and loaded["verify_state"] == "unverified" and loaded["steps"] == []

    # P1-3: Unmigrated v2 DB MUST return active=False, delta=0.0; migrating v2->v3 keeps verified_timeouts=0
    db_v2 = tmp_path / "dual_home" / "legacy_v2_mo.sqlite3"
    conn = sqlite3.connect(str(db_v2))
    conn.executescript(
        f"""
        CREATE TABLE goal_runs (goal_id TEXT PRIMARY KEY, contract_hash TEXT NOT NULL, task_class TEXT NOT NULL, status TEXT NOT NULL, verify_state TEXT NOT NULL DEFAULT 'unverified', capability_level TEXT NOT NULL DEFAULT 'L1', rounds_used INTEGER NOT NULL DEFAULT 0, calls_used INTEGER NOT NULL DEFAULT 0, tokens_used INTEGER NOT NULL DEFAULT 0, wall_ms INTEGER NOT NULL DEFAULT 0, exec_criteria_ratio REAL NOT NULL DEFAULT 0.0, dissent_count INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0, contract_json TEXT NOT NULL, summary_json TEXT NOT NULL DEFAULT '{{}}', scope_key TEXT NOT NULL DEFAULT 'legacy', created_ts REAL NOT NULL, updated_ts REAL NOT NULL);
        CREATE TABLE goal_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id TEXT NOT NULL, round INTEGER NOT NULL, stage TEXT NOT NULL, role TEXT NOT NULL, provider_id TEXT NOT NULL, model TEXT NOT NULL, family TEXT NOT NULL, effort TEXT NOT NULL DEFAULT '', verdict TEXT NOT NULL DEFAULT '', p0_count INTEGER NOT NULL DEFAULT 0, p1_count INTEGER NOT NULL DEFAULT 0, tokens INTEGER NOT NULL DEFAULT 0, latency_ms INTEGER NOT NULL DEFAULT 0, timed_out INTEGER NOT NULL DEFAULT 0, created_ts REAL NOT NULL);
        CREATE TABLE goal_evidences (verification_id TEXT PRIMARY KEY, goal_id TEXT NOT NULL, contract_hash TEXT NOT NULL, criterion_id TEXT NOT NULL, source TEXT NOT NULL, command_hash TEXT NOT NULL, command_redacted TEXT NOT NULL, exit_code INTEGER NOT NULL, tree_digest TEXT NOT NULL, stdout_tail TEXT NOT NULL DEFAULT '', duration_ms INTEGER NOT NULL DEFAULT 0, started_at REAL NOT NULL);
        CREATE TABLE model_outcomes (scope_key TEXT NOT NULL DEFAULT 'global', model TEXT NOT NULL, family TEXT NOT NULL, task_class TEXT NOT NULL, role TEXT NOT NULL, alpha REAL NOT NULL DEFAULT 3.0, beta REAL NOT NULL DEFAULT 3.0, verified_samples INTEGER NOT NULL DEFAULT 0, observation_samples INTEGER NOT NULL DEFAULT 0, review_tp INTEGER NOT NULL DEFAULT 0, review_fp INTEGER NOT NULL DEFAULT 0, timeouts INTEGER NOT NULL DEFAULT 0, updated_ts REAL NOT NULL, PRIMARY KEY (scope_key, model, task_class, role));
        CREATE TABLE lessons (id TEXT PRIMARY KEY, scope_key TEXT NOT NULL DEFAULT 'legacy', task_class TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'heuristic', text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'candidate', support INTEGER NOT NULL DEFAULT 1, contradict INTEGER NOT NULL DEFAULT 0, last_used_ts REAL NOT NULL DEFAULT 0.0, created_ts REAL NOT NULL, updated_ts REAL NOT NULL);
        CREATE TABLE lesson_supports (lesson_id TEXT NOT NULL, goal_id TEXT NOT NULL, created_ts REAL NOT NULL, PRIMARY KEY (lesson_id, goal_id));
        CREATE TABLE user_methods (id TEXT PRIMARY KEY, scope_key TEXT NOT NULL DEFAULT 'global', task_class TEXT NOT NULL, title TEXT NOT NULL, preferred_model TEXT NOT NULL, preferred_effort TEXT NOT NULL DEFAULT '', constraints_json TEXT NOT NULL DEFAULT '[]', verify_cmd_hint TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'candidate', support_days INTEGER NOT NULL DEFAULT 0, support_sessions INTEGER NOT NULL DEFAULT 0, uses INTEGER NOT NULL DEFAULT 0, expires_ts REAL NOT NULL DEFAULT 0.0, muted_until_ts REAL NOT NULL DEFAULT 0.0, created_ts REAL NOT NULL, updated_ts REAL NOT NULL);
        CREATE TABLE habit_signals (id INTEGER PRIMARY KEY AUTOINCREMENT, scope_key TEXT NOT NULL, task_class TEXT NOT NULL, signal_type TEXT NOT NULL, chosen_model TEXT NOT NULL, chosen_effort TEXT NOT NULL DEFAULT '', prev_model TEXT NOT NULL DEFAULT '', day_key TEXT NOT NULL, session_key TEXT NOT NULL, created_ts REAL NOT NULL);
        CREATE TABLE routing_telemetry (id INTEGER PRIMARY KEY AUTOINCREMENT, scope_key TEXT NOT NULL DEFAULT 'global', task_class TEXT NOT NULL, chosen_model TEXT NOT NULL, decision_tier TEXT NOT NULL DEFAULT 'default', was_override INTEGER NOT NULL DEFAULT 0, aborted INTEGER NOT NULL DEFAULT 0, verified_pass INTEGER, created_ts REAL NOT NULL);
        INSERT INTO model_outcomes (scope_key, model, family, task_class, role, alpha, beta, verified_samples, observation_samples, timeouts, updated_ts)
        VALUES ('{ws}', 'gpt-6.3-astra', 'codex', 'build', 'solver', 9.0, 3.0, 6, 10, 6, 1790000000.0);
        PRAGMA user_version = 2;
        """
    )
    conn.commit()
    conn.close()

    # Before migration: read-only returns active=False, delta=0.0
    adj_pre = compute_feedback_adjustment(model="gpt-6.3-astra", task_class="build", role="solver", scope_key=ws, db_path=db_v2)
    assert adj_pre["active"] is False and adj_pre["delta"] == 0.0 and adj_pre["verified_samples"] == 6

    # Trigger migration -> verified_timeouts MUST stay 0 (unverified legacy timeouts not copied!)
    assert record_model_outcome(model="gpt-6.3-astra", family="codex", task_class="build", role="solver", verified_success=None, scope_key=ws, db_path=db_v2) is True
    conn = sqlite3.connect(str(db_v2))
    vt_row = conn.execute("SELECT verified_timeouts FROM model_outcomes WHERE model='gpt-6.3-astra'").fetchone()
    conn.close()
    assert vt_row is not None and int(vt_row[0]) == 0

    # P1-2: Attached chat run executing fail then success consult records BOTH rows (abort_rate == 50%)
    ws_dir = tmp_path / "attached_ws"
    ws_dir.mkdir()
    from dual_ai.events import RunEventBus

    shared_rid = "chat_20261221_183000_aaaaaa"
    RunEventBus(shared_rid, persist_history=True, emit_hud=False, wake_hud=False).emit(
        "run.started", phase="plan", node="hub", summary="chat turn", payload={"source": "chat"}
    )
    orch_a = DualAIOrchestrator(config={"providers": [], "routing": {}}, persist_telemetry=True)
    orch_a.adapters = {"codex": _StubAdapter("codex", "codex", "codex", "gpt-6.3-astra", fail=True)}
    r_fail = orch_a.consult("第一次失败", mode="debug", target="codex", run_id=shared_rid, emit_hud=False, cwd=ws_dir)
    assert r_fail.get("error")

    orch_a.adapters = {"codex": _StubAdapter("codex", "codex", "codex", "gpt-6.3-astra", reply="second ok")}
    r_ok = orch_a.consult("第二次成功", mode="debug", target="codex", run_id=shared_rid, emit_hud=False, cwd=ws_dir)
    assert r_ok.get("response") == "second ok"

    st_att = get_evolution_stats(db_path=db)
    assert st_att["metrics"]["consult_routed_v2"] == 2
    assert st_att["metrics"]["abort_rate_pct"] == 50.0


def test_p1_codex_audit_fixes_verify_attribution_idempotency_cross_ws_and_zero_test_regex(monkeypatch, tmp_path: Path):
    """Covers all 4 P1 findings from Codex source-level audit of goal_engine.py."""
    import sys
    from dual_ai.goal_contract import Criterion
    from dual_ai.goal_engine import GoalEngine, _ZERO_TEST_RE

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    ws_a = tmp_path / "ws_goal_a"
    ws_b = tmp_path / "ws_goal_b"
    ws_a.mkdir()
    ws_b.mkdir()
    scope_a = compute_workspace_scope(ws_a)

    # 1. Zero-test regex MUST NOT false-positive on "10 passed in 0.5s" or "20 passed in 1.2s", yet MUST catch "0 passed in"
    assert _ZERO_TEST_RE.search("10 passed in 0.50s") is None
    assert _ZERO_TEST_RE.search("20 passed in 1.20s") is None
    assert _ZERO_TEST_RE.search("0 passed in 0.01s") is not None
    assert _ZERO_TEST_RE.search("collected 0 items") is not None

    # 2. Timed-out solver MUST NOT get verified credit; successful solver gets credited EXACTLY ONCE across repeated verify!
    contract = draft_goal_contract("验证超时归因、重复验证幂等与跨区隔离")
    contract.criteria = [Criterion(id="C1", desc="run check", kind="exec", check="pytest", severity="P0")]
    assert create_goal_run("goal_codex_p1", contract, scope_key=scope_a, db_path=db) is True
    assert record_goal_step(
        "goal_codex_p1", round_num=1, stage="solve", role="solver",
        provider_id="p1", model="model-timed-out", family="codex", verdict="TIMEOUT", timed_out=True, db_path=db,
    ) is True
    assert record_goal_step(
        "goal_codex_p1", round_num=1, stage="solve", role="solver",
        provider_id="p2", model="model-succeeded", family="claude", verdict="OK", timed_out=False, db_path=db,
    ) is True

    orch = DualAIOrchestrator(config={"providers": [], "routing": {}}, persist_telemetry=True)
    engine = GoalEngine(orch, db_path=db)

    # 3. Cross-workspace verify (running in ws_b for goal created in ws_a) MUST NOT pollute ws_a outcomes!
    sim_script = tmp_path / "pytest_sim_10.py"
    sim_script.write_text('print("10 passed in 0.5s")\n', encoding="utf-8")
    cmd_10 = f'"{sys.executable}" "{sim_script}"'
    res_cross = engine.verify_criterion("goal_codex_p1", criterion_id="C1", command=cmd_10, cwd=ws_b)
    assert res_cross["ok"] is True
    assert compute_feedback_adjustment(model="model-succeeded", task_class=contract.task_class, role="solver", scope_key=scope_a, db_path=db)["verified_samples"] == 0

    # 4. Same-workspace verify in ws_a credits model-succeeded once, ignores model-timed-out, and handles "10 passed in" without fail-closed error!
    res_a1 = engine.verify_criterion("goal_codex_p1", criterion_id="C1", command=cmd_10, cwd=ws_a)
    assert res_a1["ok"] is True and res_a1["zero_test_detected"] is False
    # Repeat verify on same goal_id -> MUST NOT double-count verified_samples!
    res_a2 = engine.verify_criterion("goal_codex_p1", criterion_id="C1", command=cmd_10, cwd=ws_a)
    assert res_a2["ok"] is True

    adj_ok = compute_feedback_adjustment(model="model-succeeded", task_class=contract.task_class, role="solver", scope_key=scope_a, db_path=db)
    adj_to = compute_feedback_adjustment(model="model-timed-out", task_class=contract.task_class, role="solver", scope_key=scope_a, db_path=db)
    assert adj_ok["verified_samples"] == 1  # Credited once, not twice!
    assert adj_to["verified_samples"] == 0  # Timed-out solver NEVER rewarded!


def test_evolution_ux_workspace_labels_everyday_verify_run_and_shadow_previews(monkeypatch, tmp_path: Path):
    """Covers the 3 evolution UX improvements:
    1. Distinct workspace labels (never two identical '当前项目' rows for different workspaces);
    2. Everyday HOST_EXEC verify-run outcome recording (idempotent, blocked in worker/HOST_EXEC, advances ladder to L3);
    3. Shadow routing previews showing exact ±20% impact once verified_samples >= 5.
    """
    from dual_ai.experience_store import (
        list_shadow_routing_previews,
        record_everyday_verified_outcome,
    )

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    ws_alpha = tmp_path / "project-alpha"
    ws_beta = tmp_path / "project-beta"
    ws_alpha.mkdir()
    ws_beta.mkdir()
    sk_a = compute_workspace_scope(ws_alpha)
    sk_b = compute_workspace_scope(ws_beta)

    # Record habit signals in two different workspaces
    monkeypatch.chdir(ws_alpha)
    assert record_habit_signal(scope_key=sk_a, task_class="review", signal_type="manual_override", chosen_model="codex", session_key="s1", db_path=db)["ok"]
    assert record_habit_signal(scope_key=sk_b, task_class="review", signal_type="manual_override", chosen_model="codex", session_key="s2", db_path=db)["ok"]

    st_before = get_evolution_stats(db_path=db)
    labels_by_scope = {item["scope_key"]: item for item in st_before["habit_progress"]}
    assert labels_by_scope[sk_a]["is_current_workspace"] is True
    assert "project-alpha" in labels_by_scope[sk_a]["scope_label"]
    assert labels_by_scope[sk_b]["is_current_workspace"] is False
    assert "project-beta" in labels_by_scope[sk_b]["scope_label"]
    assert labels_by_scope[sk_a]["scope_label"] != labels_by_scope[sk_b]["scope_label"]

    # Worker / HOST_EXEC privilege guard blocks everyday verified writes
    monkeypatch.setenv("DUAL_AI_HOST_EXEC", "1")
    blocked = record_everyday_verified_outcome(model="gpt-6.3-astra", task_class="review", passed=True, scope_key=sk_a, run_id="r_block", db_path=db)
    assert blocked["ok"] is False
    monkeypatch.delenv("DUAL_AI_HOST_EXEC", raising=False)

    # Record 5 genuine everyday verified passes (plus 1 duplicate run_id -> must stay idempotent at 5!)
    for idx in range(5):
        r = record_everyday_verified_outcome(
            model="gpt-6.3-astra",
            task_class="review",
            passed=True,
            role="solver",
            scope_key=sk_a,
            run_id=f"everyday_run_{idx}",
            verify_cmd="pytest -q",
            exit_code=0,
            db_path=db,
        )
        assert r["ok"] is True and r["already_recorded"] is False

    dup = record_everyday_verified_outcome(
        model="gpt-6.3-astra",
        task_class="review",
        passed=True,
        role="solver",
        scope_key=sk_a,
        run_id="everyday_run_0",
        db_path=db,
    )
    assert dup["ok"] is True and dup["already_recorded"] is True

    # Ladder advances to L3 on verified evidence and shadow preview exposes positive delta_pct!
    st_after = get_evolution_stats(db_path=db)
    assert st_after["highest_level"] == "L3"
    assert st_after["model_outcomes"]["verified_samples"] == 5
    previews = list_shadow_routing_previews(current_scope_key=sk_a, db_path=db)
    assert len(previews) >= 1
    sp = previews[0]
    assert sp["model"] == "gpt-6.3-astra"
    assert sp["verified_samples"] == 5
    assert sp["ready"] is True
    assert sp["delta_pct"] > 0
    assert any("影子预览已就绪" in h for h in st_after["next_step_hints"])



