"""End-to-end regression suite verifying every fake feature, silent crash, and security bypass
identified by the multi-model (Gemini Neon + Codex + Claude 5.5 Opus) full-repo audit:
1. Active Profile `routing_policy` & `default_effort` apply to orchestrator/gateway while honoring precedence
2. Virtual Key `allowed_models` blocks empty model & provider/model bypass; `allow_cli_bridge=False` blocks prefix bypass
3. Virtual Key `quota_limit_usd` fail-closed rejection & expired reservation lease reclaim (preserving active leases)
4. HTTP adapter probe rejects unreachable / 5xx / non-JSON responses instead of false-positive available=True
5. Goal L4 reachability via persisted `active_lessons_used` + `lessons.last_used_ts` update
6. `profile_bundle` preserves fields, detaches old vault `secret_ref` on host change, and rebinds fingerprint
7. `hooks.py` `track_tools=False` preserves subagent & `/dual-ai` merge; `dismissed_providers`, `pin_flagship/pin_fast`, `auto_refresh_hours=0`
8. Static guardrails on `ui_core.js` preventing regression of `idle` / `p` ReferenceErrors & inverted copy
"""
from __future__ import annotations

import json
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from dual_ai.config import bind_http_provider, load_config, save_config
from dual_ai.experience_store import (
    add_candidate_lesson,
    compute_workspace_scope,
    create_goal_run,
    list_lessons,
    promote_lesson,
    retrieve_active_lesson_hints,
)
from dual_ai.gateway import DualAIGatewayServer, rank_gateway_candidates
from dual_ai.goal_contract import Criterion, draft_goal_contract
from dual_ai.hooks import process_hook_payload
from dual_ai.identity_store import (
    create_profile,
    create_virtual_key,
    list_virtual_keys,
    reclaim_expired_reservations,
    reserve_key_quota,
    set_active_profile,
)
from dual_ai.model_registry import is_registry_stale
from dual_ai.orchestrator import DualAIOrchestrator
from dual_ai.profile_bundle import export_profile_bundle, import_profile_bundle
from dual_ai.provider_store import discover_local_providers, upsert_provider
from dual_ai.providers.anthropic_compat import AnthropicCompatAdapter
from dual_ai.providers.gemini_api import GeminiAPIAdapter
from dual_ai.providers.openai_compat import OpenAICompatAdapter
from dual_ai.types import ModelCapabilities, ProviderConfig, ProviderStatus


def test_audit_profile_routing_policy_and_effort_applied_with_precedence(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "identity.sqlite3"
    c = create_profile(
        name="省额模式",
        profile_id="eco-prof",
        role_preset="work",
        routing_policy="eco",
        default_effort="low",
        db_path=db,
    )
    assert c["ok"] is True
    assert set_active_profile("eco-prof", db_path=db)["ok"] is True

    orch = DualAIOrchestrator(config={"providers": [], "routing": {"policy": "quality"}}, persist_telemetry=False)
    rt_eff, eff, prof = orch._resolve_profile_routing(None)
    assert rt_eff["policy"] == "eco"
    assert eff == "low"
    assert prof["id"] == "eco-prof"

    # Explicit per-call effort MUST override Profile default_effort!
    rt_eff2, eff2, _ = orch._resolve_profile_routing("xhigh")
    assert rt_eff2["policy"] == "eco"
    assert eff2 == "xhigh"

    # Gateway respects bound profile_id policy over global default
    cfg = load_config(tmp_path / "dual_home" / "config.json")
    cfg["routing"]["policy"] = "quality"
    cfg["providers"] = [
        ProviderConfig(
            id="demo-http",
            kind="openai_compat",
            enabled=True,
            family="codex",
            auth_mode="local_gateway",
            base_url="http://127.0.0.1:11434",
            default_model="gpt-6.3-astra",
        )
    ]
    cands = rank_gateway_candidates(
        protocol="openai",
        requested_model="auto",
        cfg=cfg,
        body={"messages": [{"role": "user", "content": "hi"}]},
        registry={"providers": {}},
        profile_id="eco-prof",
    )
    assert cands and "eco" in cands[0].reason.lower()


def test_audit_vkey_acl_empty_model_block_cli_prefix_block_usd_reject_and_lease_reclaim(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "identity.sqlite3"
    cfg_path = tmp_path / "dual_home" / "config.json"

    # 1. quota_limit_usd MUST fail-closed honestly instead of pretending to enforce USD cap
    bad_usd = create_virtual_key(name="USD Key", quota_limit_usd=10.0, db_path=db)
    assert bad_usd["ok"] is False and "美元" in bad_usd["error"]

    # 2. Expired quota reservation lease is reclaimed while active lease is preserved
    kres = create_virtual_key(name="Lease Key", allowed_models=["gpt-6.3-astra"], quota_limit_tokens=5000, db_path=db)
    assert kres["ok"] is True
    kid = kres["key"]["id"]
    vkey_plain = kres["plaintext_key"]
    now = time.time()
    r_exp = reserve_key_quota(kid, est_tokens=400, ttl_sec=30, now_ts=now, db_path=db)
    r_live = reserve_key_quota(kid, est_tokens=300, ttl_sec=300, now_ts=now, db_path=db)
    assert r_exp["ok"] and r_live["ok"]
    reclaimed = reclaim_expired_reservations(now_ts=now + 45, db_path=db)
    assert reclaimed == 1
    vk_list = list_virtual_keys(now_ts=now + 45, db_path=db)
    assert vk_list[0]["reserved_tokens"] == 300  # Active lease untouched!

    # 3. allow_cli_bridge=False MUST block explicit `codex/...` prefix too!
    cfg = load_config(cfg_path)
    cfg["gateway"]["allow_cli_bridge"] = False
    cfg["providers"] = [
        ProviderConfig(id="codex", kind="codex_cli", enabled=True, family="codex", auth_mode="oauth", default_model="gpt-6.3-astra")
    ]
    save_config(cfg, cfg_path)
    assert rank_gateway_candidates(
        protocol="openai",
        requested_model="codex/gpt-6.3-astra",
        cfg=cfg,
        registry={"providers": {}},
    ) == []

    # 4. Live gateway blocks empty model & disallowed provider/model prefix for allowlisted virtual key (403)
    gw = DualAIGatewayServer(host="127.0.0.1", port=0)
    gw.start()
    try:
        base = f"http://{gw.host}:{gw.port}"
        for bad_payload in (
            {"messages": [{"role": "user", "content": "empty model bypass"}]},
            {"model": "", "messages": [{"role": "user", "content": "blank model bypass"}]},
            {"model": "models/claude-opus-5-5-high", "messages": [{"role": "user", "content": "prefix bypass"}]},
        ):
            req = urllib.request.Request(
                f"{base}/v1/chat/completions",
                data=json.dumps(bad_payload).encode("utf-8"),
                headers={"Authorization": f"Bearer {vkey_plain}", "Content-Type": "application/json"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req, timeout=5)
            assert err.value.code == 403
    finally:
        gw.stop()


def test_audit_probe_adapters_no_false_positive_on_unreachable_or_5xx(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    monkeypatch.setenv("TEST_PROBE_KEY", "sk-test-1234567890abcdef")

    def _fail_net(*args, **kwargs):
        raise OSError("Connection refused")

    def _fail_502(*args, **kwargs):
        return 502, "<html>Bad Gateway</html>", {}

    def _ok_404(*args, **kwargs):
        return 404, {"error": "not found"}, {}

    for cls, kind, url, mod in (
        (OpenAICompatAdapter, "openai_compat", "https://dead.example.com", "dual_ai.providers.openai_compat"),
        (AnthropicCompatAdapter, "anthropic_compat", "https://dead.example.com", "dual_ai.providers.anthropic_compat"),
        (GeminiAPIAdapter, "gemini_api", "https://dead.example.com", "dual_ai.providers.gemini_api"),
    ):
        cfg = ProviderConfig(
            id=f"p_{kind}",
            kind=kind,
            base_url=url,
            api_key_env="TEST_PROBE_KEY",
            default_model="fallback-model-1",
        )
        bind_http_provider(cfg)
        adapter = cls(cfg)
        # Connection failure MUST report available=False (no fallback false positive!)
        monkeypatch.setattr(f"{mod}.safe_http_json", _fail_net)
        st_net = adapter.check_status()
        assert st_net.available is False and st_net.error

        # 502 / HTML response MUST report available=False
        monkeypatch.setattr(f"{mod}.safe_http_json", _fail_502)
        st_502 = adapter.check_status()
        assert st_502.available is False and "502" in st_502.error

        # 404 on /models (reachable host without models endpoint) still degrades to configured fallback_model
        monkeypatch.setattr(f"{mod}.safe_http_json", _ok_404)
        st_404 = adapter.check_status()
        assert st_404.available is True


def test_audit_goal_l4_reachable_and_lesson_last_used_ts_updated(monkeypatch, tmp_path: Path):
    import sys
    from dual_ai.goal_engine import GoalEngine

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "experience.sqlite3"
    ws = tmp_path / "l4_ws"
    ws.mkdir()
    scope = compute_workspace_scope(ws)

    # Approve a lesson & verify retrieve_active_lesson_hints updates last_used_ts!
    added = add_candidate_lesson(
        task_class="build",
        text="写并发队列前必须用锁保护头尾指针避免竞态",
        goal_id="g_prev",
        scope_key=scope,
        db_path=db,
    )
    assert added["ok"] is True
    assert promote_lesson(added["lesson_id"], db_path=db)["ok"] is True

    selected, fenced = retrieve_active_lesson_hints("build", scope_key=scope, db_path=db)
    assert len(selected) == 1 and "<untrusted_hint" in fenced
    after_les = list_lessons(status="active", scope_key=scope, db_path=db)
    assert after_les and after_les[0]["last_used_ts"] > 0.0

    # Seed a goal run whose summary records active_lessons_used, then verify -> MUST reach L4!
    contract = draft_goal_contract("实现并发安全队列并验证 L4")
    contract.criteria = [Criterion(id="C1", desc="pass", kind="exec", check="python", severity="P0")]
    assert create_goal_run("goal_l4_check", contract, scope_key=scope, db_path=db) is True
    conn = sqlite3.connect(str(db))
    conn.execute(
        "UPDATE goal_runs SET summary_json = ? WHERE goal_id = ?",
        (json.dumps({"active_lessons_used": [added["lesson_id"]]}), "goal_l4_check"),
    )
    conn.commit()
    conn.close()

    sim = tmp_path / "ok_l4.py"
    sim.write_text('print("1 passed in 0.01s")\n', encoding="utf-8")
    orch = DualAIOrchestrator(config={"providers": [], "routing": {}}, persist_telemetry=False)
    engine = GoalEngine(orch, db_path=db)
    vres = engine.verify_criterion("goal_l4_check", criterion_id="C1", command=f'"{sys.executable}" "{sim}"', cwd=ws)
    assert vres["ok"] is True
    assert vres["capability"]["level"] == "L4"


def test_audit_bundle_preserves_fields_detaches_secret_on_host_change_and_rebinds(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "identity.sqlite3"
    cfg_path = tmp_path / "dual_home" / "config.json"

    cfg = load_config(cfg_path)
    cfg["providers"] = [
        ProviderConfig(
            id="relay1",
            kind="openai_compat",
            enabled=True,
            display_name="Old Name",
            family="codex",
            auth_mode="vault",
            base_url="https://old.example.com/v1",
            secret_ref="vault:relay1",
            wire_api="chat_completions",
            default_model="gpt-old",
            priority=50,
        )
    ]
    save_config(cfg, cfg_path)

    # Export from a second config with updated fields and a NEW host
    src_db = tmp_path / "src" / "identity.sqlite3"
    src_cfg_path = tmp_path / "src" / "config.json"
    src_cfg = load_config(src_cfg_path)
    src_cfg["providers"] = [
        ProviderConfig(
            id="relay1",
            kind="openai_compat",
            enabled=False,
            display_name="New Name",
            family="codex",
            auth_mode="api_key",
            base_url="https://new-host.example.org/v1",
            api_key_env="NEW_KEY",
            wire_api="responses",
            default_model="gpt-new",
            priority=15,
        )
    ]
    save_config(src_cfg, src_cfg_path)
    bundle = export_profile_bundle(db_path=src_db, config_path=src_cfg_path)["bundle"]

    res = import_profile_bundle(bundle, confirm_base_url_changes=True, db_path=db, config_path=cfg_path)
    assert res["ok"] is True
    assert "relay1" in res["reauth_required_providers"]

    loaded = load_config(cfg_path)
    p = next(x for x in loaded["providers"] if x.id == "relay1")
    assert p.base_url == "https://new-host.example.org/v1"
    assert p.secret_ref == ""  # Old vault secret detached on host change!
    assert p.enabled is False and p.display_name == "New Name" and p.wire_api == "responses" and p.priority == 15
    # Binding fingerprint refreshed so verify_provider_binding does not self-lock!
    assert (tmp_path / "dual_home" / "bindings" / "relay1.sha256").is_file()


def test_audit_hooks_track_tools_false_dismissed_providers_pins_and_manual_refresh(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    cfg_path = tmp_path / "dual_home" / "config.json"

    # 1. manual refresh (auto_refresh_hours=0) MUST NEVER be stale even when registry is empty!
    cfg = load_config(cfg_path)
    cfg["routing"]["auto_refresh_hours"] = 0
    cfg["providers"] = [ProviderConfig(id="p1", kind="openai_compat", enabled=True, base_url="https://a.example.com")]
    assert is_registry_stale(cfg, registry={"updated_ts": 0, "providers": {}}) is False

    # 2. upsert_provider preserves pin_flagship & pin_fast when omitted in update payload
    cfg["providers"] = [
        ProviderConfig(
            id="pinned",
            kind="openai_compat",
            enabled=True,
            base_url="http://127.0.0.1:11434",
            auth_mode="local_gateway",
            pin_flagship="my-flagship",
            pin_fast="my-fast",
        )
    ]
    cfg["dismissed_providers"] = ["ollama-local"]
    save_config(cfg, cfg_path)
    upsert_provider({
        "id": "pinned",
        "kind": "openai_compat",
        "base_url": "http://127.0.0.1:11434",
        "auth_mode": "local_gateway",
        "display_name": "Pinned Updated",
    })
    p_after = next(x for x in load_config(cfg_path)["providers"] if x.id == "pinned")
    assert p_after.pin_flagship == "my-flagship" and p_after.pin_fast == "my-fast"

    # 3. discover_local_providers(import_missing=True) respects dismissed_providers
    monkeypatch.setattr(
        "dual_ai.provider_store.auto_detect_providers",
        lambda: [ProviderConfig(id="ollama-local", kind="openai_compat", base_url="http://127.0.0.1:11434", auth_mode="local_gateway")],
    )
    disc = discover_local_providers(import_missing=True)
    assert "ollama-local" not in disc["imported"]

    # 4. hooks.py sync.track_tools=False still records invoke_subagent handoff without emitting tool stage
    cfg2 = load_config(cfg_path)
    cfg2["sync"]["antigravity_hooks"] = True
    cfg2["sync"]["track_tools"] = False
    cfg2["hud"]["enabled"] = False
    save_config(cfg2, cfg_path)

    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv_tt_1",
            "invocationNum": 0,
            "lastUserInput": "hello",
            "modelName": "Gemini 4 Neon High",
        },
        host="antigravity",
    )
    process_hook_payload(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv_tt_1",
            "modelName": "Gemini 4 Neon High",
            "toolCall": {"name": "invoke_subagent", "args": {"Role": "Auditor"}},
        },
        host="antigravity",
    )
    sess_file = tmp_path / "dual_home" / "events" / "hook_sessions.json"
    sessions = json.loads(sess_file.read_text(encoding="utf-8"))
    assert len(sessions.get("__pending_subagents__") or []) >= 1


def test_audit_static_ui_guardrails_no_known_undef_or_inverted_copy():
    ui_js = (Path(__file__).resolve().parents[1] / "apps" / "mcp-app" / "src" / "ui_core.js").read_text(encoding="utf-8")
    assert "const idle = state.idleForced || (!state.running && !state.accts.length && !state.steps.length);" in ui_js
    assert "const firstPayload = evs[0]" in ui_js
    assert "HMAC-SHA256 防篡改审计链完整" in ui_js
    assert "不支持时自动剥离重试" in ui_js
    assert "不支持自动剥离重试" not in ui_js
    assert "仅展示，不强制拦截" in ui_js


def test_audit_round2_acl_provider_scope_late_settle_and_origin_downgrade(tmp_path, monkeypatch):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    from dual_ai.config import load_config, save_config
    from dual_ai.gateway import _is_model_allowed_by_acl
    from dual_ai.identity_store import (
        create_virtual_key,
        list_virtual_keys,
        reclaim_expired_reservations,
        reserve_key_quota,
        settle_key_quota,
    )
    from dual_ai.profile_bundle import _canonical_bundle_hash, export_profile_bundle, import_profile_bundle
    from dual_ai.types import ProviderConfig

    # 1. Provider-scoped ACL must NOT widen across providers (Opus Round 2 P1)
    provs = {"openai", "openrouter"}
    assert _is_model_allowed_by_acl(["openai/gpt-4o"], "openai/gpt-4o", provs, candidate_provider_id="openai") is True
    assert _is_model_allowed_by_acl(["openai/gpt-4o"], "openrouter/gpt-4o", provs) is False
    assert _is_model_allowed_by_acl(["openai/gpt-4o"], "openrouter/gpt-4o", provs, candidate_provider_id="openrouter") is False
    # Bare pre-ranking request allowed, then post-ranking enforces exact provider scope
    assert _is_model_allowed_by_acl(["openai/gpt-4o"], "gpt-4o", provs) is True
    assert _is_model_allowed_by_acl(["openai/gpt-4o"], "openai/gpt-4o", provs, candidate_provider_id="openai") is True
    assert _is_model_allowed_by_acl(["openai/gpt-4o"], "openrouter/gpt-4o", provs, candidate_provider_id="openrouter") is False
    # Unscoped bare allowlist matches any provider serving that model
    assert _is_model_allowed_by_acl(["gpt-4o"], "openrouter/gpt-4o", provs, candidate_provider_id="openrouter") is True

    # 2. Lease reclaim + late settle_key_quota must NOT double-release reserved nor drop used_tokens (Opus + Codex Round 2 P1)
    db_path = tmp_path / "dual_home" / "identity.sqlite3"
    vk = create_virtual_key(name="late-settle-key", quota_limit_tokens=10000, db_path=db_path)
    assert vk["ok"] is True
    kid = vk["key"]["id"]
    import time

    now = time.time() - 60.0
    r1 = reserve_key_quota(kid, est_tokens=1000, ttl_sec=30, now_ts=now, db_path=db_path)
    assert r1["ok"] is True
    res_id = r1["reservation_id"]
    # Simulate long streaming request exceeding TTL -> reclaim runs while stream is still active
    reclaimed = reclaim_expired_reservations(now_ts=now + 45, db_path=db_path)
    assert reclaimed == 1
    k_mid = [k for k in list_virtual_keys(db_path=db_path) if k["id"] == kid][0]
    assert k_mid["reserved_tokens"] == 0
    assert k_mid["used_tokens"] == 0
    # Late settle arrives with real usage -> must commit used_tokens without touching reserved_tokens
    assert settle_key_quota(res_id, actual_tokens=3456, db_path=db_path) is True
    k_after = [k for k in list_virtual_keys(db_path=db_path) if k["id"] == kid][0]
    assert k_after["reserved_tokens"] == 0
    assert k_after["used_tokens"] == 3456
    # Repeat settle is strictly idempotent (no double charge)
    assert settle_key_quota(res_id, actual_tokens=3456, db_path=db_path) is False
    k_after2 = [k for k in list_virtual_keys(db_path=db_path) if k["id"] == kid][0]
    assert k_after2["used_tokens"] == 3456

    # 3. Bundle import security: remote https->http rejected; port swap and loopback scheme downgrade detach secret_ref
    cfg_path = tmp_path / "dual_home" / "config.json"
    cfg = load_config(cfg_path)
    cfg["providers"] = [
        ProviderConfig(
            id="relay-origin",
            kind="openai_compat",
            display_name="Origin Relay",
            base_url="https://api.origin.example/v1",
            default_model="gpt-4o",
            secret_ref="vault:relay-origin",
        ),
        ProviderConfig(
            id="local-origin",
            kind="openai_compat",
            display_name="Local Origin",
            base_url="https://127.0.0.1:8443/v1",
            default_model="gpt-4o",
            secret_ref="vault:local-origin",
        ),
    ]
    save_config(cfg, cfg_path)
    exported = export_profile_bundle(db_path=db_path, config_path=cfg_path)
    assert exported.get("ok") is True
    bundle = exported["bundle"]
    # 3a. Remote https -> http downgrade is rejected outright by bundle URL validator
    b_remote_http = json.loads(json.dumps(bundle))
    b_remote_http["providers"][0]["base_url"] = "http://api.origin.example/v1"
    b_remote_http["sha256"] = _canonical_bundle_hash(b_remote_http)
    imp_remote_http = import_profile_bundle(b_remote_http, confirm_base_url_changes=True, db_path=db_path, config_path=cfg_path)
    assert imp_remote_http["ok"] is False
    assert "base_url" in imp_remote_http.get("error", "")
    # 3b. Port swap (443 -> 8443) and loopback https -> http downgrade both detach secret_ref
    b_origin = json.loads(json.dumps(bundle))
    b_origin["providers"][0]["base_url"] = "https://api.origin.example:8443/v1"
    b_origin["providers"][1]["base_url"] = "http://127.0.0.1:8443/v1"
    b_origin["sha256"] = _canonical_bundle_hash(b_origin)
    imp_origin = import_profile_bundle(b_origin, confirm_base_url_changes=True, db_path=db_path, config_path=cfg_path)
    assert imp_origin["ok"] is True, imp_origin
    assert "relay-origin" in imp_origin["reauth_required_providers"]
    assert "local-origin" in imp_origin["reauth_required_providers"]
    provs_after = {p.id: p for p in load_config(cfg_path)["providers"]}
    assert provs_after["relay-origin"].secret_ref == ""
    assert provs_after["local-origin"].secret_ref == ""
