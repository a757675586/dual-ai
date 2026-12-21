"""Regression & adversarial tests for Dual AI Swarm v1.4.0:
- Lossless SQLite v1 -> v2 schema migration
- Two-layer scope isolation (workspace_hash + global; zero sibling leakage; no plaintext path stored; no auto-global promotion)
- Habit signal whitelist & poison-signal rejection
- Low-noise inbox admission (>=3 distinct calendar days AND >=2 distinct sessions, max 3 pending, 7d TTL, 30d mute)
- 3-tier lexicographic deterministic routing (Hard Constraints > Confirmed Preference > Verified-Only Capability) + single-line route_why
- Learning pause switch, privilege separation (MCP read-only + CLI HOST_EXEC/WORKER guard), and 4 honest acceptance metrics
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from dual_ai.experience_store import (
    apply_habit_candidate,
    compute_feedback_adjustment,
    compute_workspace_scope,
    forget_user_method,
    get_evolution_stats,
    list_active_preferences,
    list_habit_inbox,
    lookup_confirmed_preference,
    mute_habit_candidate,
    record_habit_signal,
    record_model_outcome,
    record_routing_telemetry,
    retrieve_active_lesson_hints,
    add_candidate_lesson,
    promote_lesson,
    set_confirmed_preference,
)
from dual_ai.router import select_candidates
from dual_ai.types import ModelCapabilities, ProviderStatus


def _make_status(pid: str, alias: str, family: str, model: str, *, available: bool = True, quota: float = 95.0, kind: str = "codex_cli") -> ProviderStatus:
    cap = ModelCapabilities(
        slug=model,
        provider_id=pid,
        family=family,
        alias=alias,
        display_name=model,
        version_key=(6, 3),
        tier="flagship",
        priority=10,
        default_effort="high",
        supported_efforts=("low", "medium", "high", "xhigh"),
        auto_efforts=("low", "medium", "high", "xhigh"),
    )
    return ProviderStatus(
        provider_id=pid,
        kind=kind,
        available=available,
        auth_mode="oauth",
        display_name=pid,
        remaining_percent={f"{family}.5h": quota},
        models=[cap],
        flagship=model,
        family=family,
        enabled=True,
    )


def test_v140_sqlite_v1_to_v2_lossless_migration_and_salted_workspace_scope(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)

    # Seed a legacy v1.3.0 database (user_version=1, no scope_key columns)
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE goal_runs (
            goal_id TEXT PRIMARY KEY, contract_hash TEXT NOT NULL, task_class TEXT NOT NULL,
            status TEXT NOT NULL, verify_state TEXT NOT NULL DEFAULT 'unverified',
            capability_level TEXT NOT NULL DEFAULT 'L1', rounds_used INTEGER NOT NULL DEFAULT 0,
            calls_used INTEGER NOT NULL DEFAULT 0, tokens_used INTEGER NOT NULL DEFAULT 0,
            wall_ms INTEGER NOT NULL DEFAULT 0, exec_criteria_ratio REAL NOT NULL DEFAULT 0.0,
            dissent_count INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0,
            contract_json TEXT NOT NULL, summary_json TEXT NOT NULL DEFAULT '{}',
            created_ts REAL NOT NULL, updated_ts REAL NOT NULL
        );
        CREATE TABLE goal_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id TEXT NOT NULL, round INTEGER NOT NULL, stage TEXT NOT NULL, role TEXT NOT NULL, provider_id TEXT NOT NULL, model TEXT NOT NULL, family TEXT NOT NULL, effort TEXT NOT NULL DEFAULT '', verdict TEXT NOT NULL DEFAULT '', p0_count INTEGER NOT NULL DEFAULT 0, p1_count INTEGER NOT NULL DEFAULT 0, tokens INTEGER NOT NULL DEFAULT 0, latency_ms INTEGER NOT NULL DEFAULT 0, timed_out INTEGER NOT NULL DEFAULT 0, created_ts REAL NOT NULL);
        CREATE TABLE goal_evidences (verification_id TEXT PRIMARY KEY, goal_id TEXT NOT NULL, contract_hash TEXT NOT NULL, criterion_id TEXT NOT NULL, source TEXT NOT NULL, command_hash TEXT NOT NULL, command_redacted TEXT NOT NULL, exit_code INTEGER NOT NULL, tree_digest TEXT NOT NULL, stdout_tail TEXT NOT NULL DEFAULT '', duration_ms INTEGER NOT NULL DEFAULT 0, started_at REAL NOT NULL);
        CREATE TABLE model_outcomes (model TEXT NOT NULL, family TEXT NOT NULL, task_class TEXT NOT NULL, role TEXT NOT NULL, alpha REAL NOT NULL DEFAULT 3.0, beta REAL NOT NULL DEFAULT 3.0, verified_samples INTEGER NOT NULL DEFAULT 0, observation_samples INTEGER NOT NULL DEFAULT 0, review_tp INTEGER NOT NULL DEFAULT 0, review_fp INTEGER NOT NULL DEFAULT 0, timeouts INTEGER NOT NULL DEFAULT 0, updated_ts REAL NOT NULL, PRIMARY KEY (model, task_class, role));
        CREATE TABLE lessons (id TEXT PRIMARY KEY, task_class TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'heuristic', text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'candidate', support INTEGER NOT NULL DEFAULT 1, contradict INTEGER NOT NULL DEFAULT 0, last_used_ts REAL NOT NULL DEFAULT 0.0, created_ts REAL NOT NULL, updated_ts REAL NOT NULL);
        CREATE TABLE lesson_supports (lesson_id TEXT NOT NULL, goal_id TEXT NOT NULL, created_ts REAL NOT NULL, PRIMARY KEY (lesson_id, goal_id));
        CREATE TABLE user_methods (id TEXT PRIMARY KEY, title TEXT NOT NULL, task_class TEXT NOT NULL, template_json TEXT NOT NULL, uses INTEGER NOT NULL DEFAULT 0, created_ts REAL NOT NULL, updated_ts REAL NOT NULL);
        INSERT INTO model_outcomes (model, family, task_class, role, alpha, beta, verified_samples, observation_samples, updated_ts)
        VALUES ('gpt-6.3-astra', 'codex', 'build', 'solver', 12.0, 3.0, 9, 2, 1700000000.0);
        PRAGMA user_version = 1;
        """
    )
    conn.commit()
    conn.close()

    # Trigger v1 -> v2 migration via a write op and verify existing v1 data is quarantined in 'legacy'
    # (NEVER auto-promoted to 'global', preventing cross-project leakage from legacy v1.3.0 runs!)
    assert record_routing_telemetry(scope_key="global", task_class="build", chosen_model="gpt-6.3-astra", db_path=db) is True
    adj_legacy = compute_feedback_adjustment(model="gpt-6.3-astra", task_class="build", role="solver", scope_key="legacy", db_path=db)
    assert adj_legacy["verified_samples"] == 9
    ws_new = compute_workspace_scope(tmp_path / "brand_new_web_repo")
    adj_new_ws = compute_feedback_adjustment(model="gpt-6.3-astra", task_class="build", role="solver", scope_key=ws_new, db_path=db)
    assert adj_new_ws["verified_samples"] == 0 and adj_new_ws["delta"] == 0.0

    # Privacy-preserving workspace scope hashing: never leaks plaintext path segments
    ws_secret = tmp_path / "top_secret_client_firmware"
    ws_secret.mkdir()
    scope_a = compute_workspace_scope(ws_secret)
    assert scope_a.startswith("ws:") and len(scope_a) == 19
    assert "secret" not in scope_a and "firmware" not in scope_a
    # Deterministic on same machine
    assert compute_workspace_scope(ws_secret) == scope_a


def test_v140_habit_signal_whitelist_inbox_admission_ttl_mute_and_cap(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    ws_a = compute_workspace_scope(tmp_path / "repo_a")
    t0 = 1790000000.0

    # 1. Poison signals MUST be rejected unconditionally
    for poison in ("auto_retry", "quota_fallback", "system_default", "silence", "timeout", "rate_limit", "network_error"):
        r = record_habit_signal(
            scope_key=ws_a, task_class="build", signal_type=poison, chosen_model="codex", db_path=db, now_ts=t0
        )
        assert r["ok"] is False and r["recorded"] is False

    # 2. Paused learning MUST no-op cleanly
    rp = record_habit_signal(
        scope_key=ws_a, task_class="build", signal_type="manual_override", chosen_model="codex", paused=True, db_path=db, now_ts=t0
    )
    assert rp["ok"] is True and rp["recorded"] is False

    # 3. Anti-noise rule: 5 overrides on the SAME calendar day MUST NOT create an inbox candidate!
    for i in range(5):
        r = record_habit_signal(
            scope_key=ws_a,
            task_class="build",
            signal_type="manual_override",
            chosen_model="opus",
            chosen_effort="high",
            session_key=f"s_{i}",
            day_key="2026-12-01",
            now_ts=t0 + i * 60,
            db_path=db,
        )
        assert r["ok"] is True and r["candidate_created"] is False
    assert list_habit_inbox(scope_key=ws_a, now_ts=t0 + 600, db_path=db) == []

    # 4. Spanning >=3 distinct calendar days AND >=2 distinct sessions -> creates 1 inbox candidate!
    record_habit_signal(
        scope_key=ws_a, task_class="build", signal_type="manual_override", chosen_model="opus", chosen_effort="high",
        session_key="s_day2", day_key="2026-12-02", now_ts=t0 + 86400, db_path=db,
    )
    r_day3 = record_habit_signal(
        scope_key=ws_a, task_class="build", signal_type="manual_override", chosen_model="opus", chosen_effort="high",
        session_key="s_day3", day_key="2026-12-03", now_ts=t0 + 2 * 86400, db_path=db,
    )
    assert r_day3["ok"] is True and r_day3["candidate_created"] is True
    cid = r_day3["candidate_id"]
    inbox = list_habit_inbox(scope_key=ws_a, now_ts=t0 + 2 * 86400 + 10, db_path=db)
    assert len(inbox) == 1 and inbox[0]["id"] == cid and inbox[0]["support_days"] == 3

    # 5. 7-day auto-expiry enters 14-day cooldown (no Day-8 bounce-back loop!)
    assert list_habit_inbox(scope_key=ws_a, now_ts=t0 + 10 * 86400, db_path=db) == []
    r_day10 = record_habit_signal(
        scope_key=ws_a, task_class="build", signal_type="manual_override", chosen_model="opus", chosen_effort="high",
        session_key="s_day10", day_key="2026-12-11", now_ts=t0 + 10 * 86400, db_path=db,
    )
    assert r_day10["candidate_created"] is False

    # 6. Explicit 30-day mute suppresses re-suggestion on a fresh task_class too!
    for d in range(3):
        record_habit_signal(
            scope_key=ws_a, task_class="verify", signal_type="manual_override", chosen_model="neon",
            session_key=f"vm_{d}", day_key=f"2026-12-0{d+1}", now_ts=t0 + d * 86400, db_path=db,
        )
    v_inbox = [x for x in list_habit_inbox(scope_key=ws_a, now_ts=t0 + 2 * 86400 + 10, db_path=db) if x["task_class"] == "verify"]
    assert len(v_inbox) == 1
    assert mute_habit_candidate(v_inbox[0]["id"], mute_days=30, now_ts=t0 + 2 * 86400 + 20, db_path=db)["ok"] is True
    r_again = record_habit_signal(
        scope_key=ws_a, task_class="verify", signal_type="manual_override", chosen_model="neon",
        session_key="vm_4", day_key="2026-12-05", now_ts=t0 + 4 * 86400, db_path=db,
    )
    assert r_again["candidate_created"] is False

    # 7. Global inbox cap <= 3 pending candidates
    for idx, tc in enumerate(("debug", "review", "architecture", "write")):
        for d in range(3):
            record_habit_signal(
                scope_key=ws_a, task_class=tc, signal_type="manual_override", chosen_model="codex",
                session_key=f"cap_{idx}_{d}", day_key=f"2026-12-1{d}", now_ts=t0 + (10 + d) * 86400, db_path=db,
            )
    assert len(list_habit_inbox(now_ts=t0 + 13 * 86400, db_path=db)) == 3


def test_v140_workspace_isolation_lexicographic_routing_and_zero_leak(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    ws_mcu = compute_workspace_scope(tmp_path / "embedded_mcu")
    ws_web = compute_workspace_scope(tmp_path / "web_dashboard")

    # Apply a workspace preference in ws_mcu ONLY (prefer opus/high for build)
    saved = set_confirmed_preference(
        scope_key=ws_mcu, task_class="build", preferred_model="opus", preferred_effort="high", db_path=db
    )
    assert saved["ok"] is True

    # Verify zero cross-workspace leakage: ws_web MUST NOT see ws_mcu preference!
    assert lookup_confirmed_preference(ws_mcu, "build", db_path=db)["preferred_model"] == "opus"
    assert lookup_confirmed_preference(ws_web, "build", db_path=db) is None

    # Verify lesson isolation too: ws_mcu active lesson MUST NOT leak into ws_web!
    les = add_candidate_lesson(
        task_class="build", text="嵌入式 ISR 严禁调用 malloc 或阻塞 printf", goal_id="g_mcu", scope_key=ws_mcu, db_path=db
    )
    assert promote_lesson(les["lesson_id"], db_path=db)["ok"] is True
    mcu_hints, _ = retrieve_active_lesson_hints("build", scope_key=ws_mcu, db_path=db)
    web_hints, _ = retrieve_active_lesson_hints("build", scope_key=ws_web, db_path=db)
    assert len(mcu_hints) == 1 and len(web_hints) == 0

    # Even if codex has 10 verified wins in active feedback mode, Tier 2 confirmed preference (opus) MUST win
    # strictly lexicographically (NEVER weighted-summed away!) in ws_mcu, while ws_web picks codex!
    for _ in range(10):
        record_model_outcome(
            model="gpt-6.3-astra", family="codex", task_class="build", role="solver",
            verified_success=True, scope_key=ws_mcu, db_path=db,
        )
    statuses = [
        _make_status("codex", "codex", "codex", "gpt-6.3-astra", kind="codex_cli"),
        _make_status("antigravity", "opus", "claude", "claude-opus-5-5-high", kind="antigravity_cli"),
    ]
    c_mcu = select_candidates(
        "build", "实现环形缓冲区驱动", {}, statuses,
        routing_config={"feedback_mode": "active"}, scope_key=ws_mcu, experience_db_path=db,
    )
    c_web = select_candidates(
        "build", "实现前端表格组件", {}, statuses,
        routing_config={"feedback_mode": "active"}, scope_key=ws_web, experience_db_path=db,
    )
    assert c_mcu[0].alias == "opus"
    assert c_mcu[0].decision_tier == "preference"
    assert "当前项目已确认偏好" in c_mcu[0].route_why
    assert c_web[0].alias == "codex"
    assert c_web[0].decision_tier != "preference"

    # Tier 1 Hard Constraint MUST still beat Tier 2 Confirmed Preference (e.g. opus low quota -> codex wins!)
    statuses_low_opus = [
        _make_status("codex", "codex", "codex", "gpt-6.3-astra", quota=95.0, kind="codex_cli"),
        _make_status("antigravity", "opus", "claude", "claude-opus-5-5-high", quota=5.0, kind="antigravity_cli"),
    ]
    c_hard = select_candidates(
        "build", "实现环形缓冲区驱动", {}, statuses_low_opus,
        routing_config={"feedback_mode": "active", "low_quota_threshold_pct": 15},
        scope_key=ws_mcu, experience_db_path=db,
    )
    assert c_hard[0].alias == "codex"

    # ignore_preference=True bypasses Tier 2 cleanly for this single run
    c_ign = select_candidates(
        "build", "实现环形缓冲区驱动", {}, statuses,
        routing_config={"feedback_mode": "shadow"}, scope_key=ws_mcu, ignore_preference=True, experience_db_path=db,
    )
    assert c_ign[0].alias == "codex"

    # Explicit global promotion works ONLY when user explicitly requests target_scope="global"
    assert apply_habit_candidate(saved["method_id"], target_scope="global", db_path=db)["scope_kind"] == "global"
    assert lookup_confirmed_preference(ws_web, "build", db_path=db)["scope_kind"] == "global"
    assert forget_user_method(saved["method_id"], db_path=db)["deleted"] is True
    assert list_active_preferences(db_path=db) == []


def test_v140_privilege_separation_and_honest_acceptance_metrics(monkeypatch, tmp_path: Path):
    from dual_ai.cli import main as cli_main
    from dual_ai.mcp_server import handle_mcp_request

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"

    # 1. Model-visible dual_ai_memory MUST reject apply_pref / mute_pref / forget_pref!
    for bad_act in ("apply_pref", "apply_pref_global", "mute_pref", "forget_pref", "purge"):
        resp = handle_mcp_request({
            "jsonrpc": "2.0",
            "id": 301,
            "method": "tools/call",
            "params": {"name": "dual_ai_memory", "arguments": {"action": bad_act}},
        })
        assert resp["result"]["isError"] is True

    # 2. Read-only inbox & prefs queries succeed via dual_ai_memory
    ok_inbox = handle_mcp_request({
        "jsonrpc": "2.0",
        "id": 302,
        "method": "tools/call",
        "params": {"name": "dual_ai_memory", "arguments": {"action": "inbox"}},
    })
    assert ok_inbox["result"]["isError"] is False

    # 3. CLI read-only stats/inbox/prefs succeed; mutating preference actions blocked under DUAL_AI_HOST_EXEC=1
    for ok_cmd in (["memory", "stats"], ["memory", "inbox"], ["memory", "prefs"]):
        with pytest.raises(SystemExit) as ex_ok:
            cli_main(ok_cmd)
        assert ex_ok.value.code == 0

    monkeypatch.setenv("DUAL_AI_HOST_EXEC", "1")
    with pytest.raises(SystemExit) as ex:
        cli_main(["memory", "apply_pref", "pref_123"])
    assert ex.value.code == 1
    monkeypatch.delenv("DUAL_AI_HOST_EXEC", raising=False)

    # 4. Honest 4 acceptance metrics (override rate, abort rate, verified Pass@1)
    record_routing_telemetry(task_class="build", chosen_model="gpt-6.3-astra", was_override=True, aborted=False, verified_pass=True, db_path=db)
    record_routing_telemetry(task_class="build", chosen_model="gpt-6.3-astra", was_override=False, aborted=False, verified_pass=True, db_path=db)
    record_routing_telemetry(task_class="build", chosen_model="gpt-6.3-astra", was_override=False, aborted=True, verified_pass=False, db_path=db)
    record_routing_telemetry(task_class="build", chosen_model="gpt-6.3-astra", was_override=False, aborted=False, verified_pass=None, db_path=db)

    stats = get_evolution_stats(db_path=db)
    m = stats["metrics"]
    assert m["total_routed"] == 4
    assert m["override_rate_pct"] == 25.0
    assert m["abort_rate_pct"] == 25.0
    assert m["verified_total"] == 3
    assert m["verified_pass1_pct"] == 66.7
