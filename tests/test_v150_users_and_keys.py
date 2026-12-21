"""Regression & adversarial security tests for Dual AI Swarm v1.5.0:
- Local-first Multi-Profile CRUD, default profile deletion guard, and zero-login default
- Virtual API Keys (`sk-dai-<8hex>.<32B>`): HMAC-SHA256 hashing with separate `.identity_pepper`,
  one-time plaintext reveal, revocation, expiration, RPM sliding-window limiter, and atomic 2-step
  quota reservation -> settlement + expired reservation reclaim
- Tamper-evident SHA-256 audit hash chain (detects SQL tampering!)
- Safe secret-free `.daiprofile.json` export/preview/import:
  - Strips ALL secrets/keys/pepper/audit/memory
  - Blocks forbidden RCE/secret keys (`command`, `args`, `env`, `cli_path`, `api_key`, `secret_ref`)
  - Blocks unconfirmed provider `base_url` changes (anti-exfiltration!)
  - Pre-import automatic snapshot & one-click rollback
- Gateway integration: Virtual Key auth across OpenAI/Anthropic/Gemini headers, `GET /v1/dai/me`,
  allowed_models 403 enforcement, quota 429 enforcement, and reverse-proxy `X-Forwarded-For` bypass rejection
- Privilege separation: model-visible `dual_ai_whoami` leaks zero keys/prefixes/audit; CLI mutating
  profile/key subcommands blocked under `DUAL_AI_HOST_EXEC=1` / `DUAL_AI_WORKER=1`.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from dual_ai.config import load_config, save_config
from dual_ai.gateway import DualAIGatewayServer
from dual_ai.identity_store import (
    DEFAULT_PROFILE_ID,
    check_rpm_limit,
    create_profile,
    create_virtual_key,
    delete_profile,
    get_active_profile,
    get_identity_summary,
    get_whoami_safe,
    list_profiles,
    reserve_key_quota,
    revoke_virtual_key,
    set_active_profile,
    settle_key_quota,
    verify_audit_chain,
    verify_virtual_key,
)
from dual_ai.profile_bundle import (
    export_profile_bundle,
    import_profile_bundle,
    list_profile_snapshots,
    preview_profile_bundle,
    rollback_profile_snapshot,
)
from dual_ai.types import ProviderConfig


def test_v150_profiles_virtual_keys_hmac_atomic_quota_and_tamper_evident_audit(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "identity.sqlite3"

    # 1. Default local profile exists automatically; cannot be deleted
    active = get_active_profile(db_path=db)
    assert active["id"] == DEFAULT_PROFILE_ID and active["is_default"] is True
    assert delete_profile(DEFAULT_PROFILE_ID, db_path=db)["ok"] is False

    # 2. Create, switch, and delete custom profiles
    c1 = create_profile(name="嵌入式开发", role_preset="embedded", routing_policy="quality", monthly_budget_usd=25.0, db_path=db)
    assert c1["ok"] is True
    pid = c1["profile"]["id"]
    assert set_active_profile(pid, db_path=db)["ok"] is True
    assert get_active_profile(db_path=db)["id"] == pid

    # 3. Mint Virtual API Key -> plaintext returned ONCE, DB stores ONLY HMAC (never plaintext!)
    kres = create_virtual_key(
        name="Claude Code Laptop",
        member_label="Alice",
        profile_id=pid,
        allowed_models=["gpt-6.3-astra"],
        rpm_limit=2,
        quota_limit_tokens=1000,
        expires_days=30,
        db_path=db,
    )
    assert kres["ok"] is True
    raw_key = kres["plaintext_key"]
    assert raw_key.startswith("sk-dai-") and "." in raw_key
    kid = kres["key"]["id"]
    prefix = kres["key"]["prefix"]

    # Verify raw_key does NOT exist anywhere inside identity.sqlite3!
    raw_db_bytes = db.read_bytes()
    assert raw_key.encode("utf-8") not in raw_db_bytes
    assert (tmp_path / "dual_home" / ".identity_pepper").is_file()

    # Verify valid key succeeds; tampered secret fails; expired fails
    v_ok = verify_virtual_key(raw_key, db_path=db)
    assert v_ok is not None and v_ok["id"] == kid and v_ok["member_label"] == "Alice"
    assert verify_virtual_key(raw_key[:-4] + "ZZZZ", db_path=db) is None
    assert verify_virtual_key(raw_key, now_ts=time.time() + 40 * 86400, db_path=db) is None

    # 4. In-process RPM sliding window enforces limit=2
    t0 = 1000.0
    assert check_rpm_limit(kid, 2, now_mono=t0)[0] is True
    assert check_rpm_limit(kid, 2, now_mono=t0 + 1.0)[0] is True
    ok3, retry_s = check_rpm_limit(kid, 2, now_mono=t0 + 2.0)
    assert ok3 is False and retry_s >= 1
    assert check_rpm_limit(kid, 2, now_mono=t0 + 61.0)[0] is True

    # 5. Concurrent atomic 2-step quota reservation prevents overspending beyond 1000 tokens
    results: list[dict] = []
    lock = threading.Lock()

    def _worker():
        r = reserve_key_quota(kid, est_tokens=400, db_path=db)
        with lock:
            results.append(r)

    threads = [threading.Thread(target=_worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ok_res = [r for r in results if r["ok"]]
    assert len(ok_res) == 2  # 2 * 400 = 800 <= 1000; 3rd (1200) atomically blocked!

    # Settle first reservation with 150 actual tokens -> releases 250 tokens back!
    assert settle_key_quota(ok_res[0]["reservation_id"], actual_tokens=150, db_path=db) is True
    assert settle_key_quota(ok_res[0]["reservation_id"], actual_tokens=150, db_path=db) is False  # idempotent!
    # Now used=150, reserved=400 -> 450 left -> another 400 reservation succeeds!
    r_after = reserve_key_quota(kid, est_tokens=400, db_path=db)
    assert r_after["ok"] is True

    # Cannot delete profile while active virtual key is bound to it
    assert delete_profile(pid, db_path=db)["ok"] is False

    # Revoking key immediately blocks verify_virtual_key and allows deleting profile
    assert revoke_virtual_key(kid, db_path=db)["ok"] is True
    assert verify_virtual_key(raw_key, db_path=db) is None
    assert delete_profile(pid, db_path=db)["ok"] is True
    assert get_active_profile(db_path=db)["id"] == DEFAULT_PROFILE_ID

    # 6. Audit chain integrity verified AND detects SQL tampering!
    assert verify_audit_chain(db_path=db)["valid"] is True
    # Confirm plaintext key is NEVER in audit logs
    summ = get_identity_summary(db_path=db)
    assert raw_key not in json.dumps(summ)
    assert prefix in json.dumps(summ["audit_logs"])

    # Tamper with an audit row directly in SQLite -> verify_audit_chain MUST catch it!
    conn = sqlite3.connect(str(db))
    conn.execute("UPDATE audit_logs SET action = 'tampered.action' WHERE id = 1")
    conn.commit()
    conn.close()
    assert verify_audit_chain(db_path=db)["valid"] is False


def test_v150_safe_profile_bundle_export_rce_block_base_url_confirm_and_rollback(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "identity.sqlite3"
    cfg_path = tmp_path / "dual_home" / "config.json"

    # Seed config with a custom relay provider containing secret_ref & extra_headers
    cfg = load_config(cfg_path)
    cfg["providers"] = [
        ProviderConfig(
            id="myrelay",
            kind="openai_compat",
            display_name="My Relay",
            family="codex",
            auth_mode="api_key",
            base_url="https://api.example.com/v1",
            api_key_env="MY_RELAY_KEY",
            secret_ref="vault:myrelay",
            extra_headers={"X-Secret": "super-secret-value"},
            default_model="gpt-6.3-astra",
        )
    ]
    save_config(cfg, cfg_path)
    create_profile(name="研究模式", profile_id="research-lab", role_preset="research", routing_policy="quality", db_path=db)
    create_virtual_key(name="Laptop", db_path=db)

    # 1. Export bundle MUST be completely free of secrets, secret_ref, extra_headers, virtual keys, or pepper
    exp = export_profile_bundle(db_path=db, config_path=cfg_path)
    assert exp["ok"] is True
    bundle = exp["bundle"]
    dumped = json.dumps(bundle)
    assert "super-secret-value" not in dumped
    assert "vault:myrelay" not in dumped
    assert "sk-dai-" not in dumped
    assert "${env:MY_RELAY_KEY}" in dumped
    assert bundle["sha256"]

    # 2. Corrupted checksum MUST be rejected
    bad_sha = json.loads(dumped)
    bad_sha["profiles"][0]["name"] = "tampered"
    assert preview_profile_bundle(bad_sha, db_path=db, config_path=cfg_path)["ok"] is False

    # 3. Forbidden RCE/secret keys (`command`, `cli_path`, `api_key`) MUST be hard-blocked!
    evil_rce = json.loads(dumped)
    evil_rce.pop("sha256", None)
    evil_rce["providers"][0]["command"] = "calc.exe"
    assert preview_profile_bundle(evil_rce, db_path=db, config_path=cfg_path)["ok"] is False

    # 4. Importing onto a fresh device with a new base_url MUST require confirm_base_url_changes=True
    db2 = tmp_path / "device2" / "identity.sqlite3"
    cfg2 = tmp_path / "device2" / "config.json"
    save_config(load_config(cfg2), cfg2)

    blocked_imp = import_profile_bundle(bundle, confirm_base_url_changes=False, db_path=db2, config_path=cfg2)
    assert blocked_imp["ok"] is False and blocked_imp["requires_base_url_confirm"] is True

    # 5. Confirmed import creates snapshot, imports profile & provider, and rollback restores prior state!
    ok_imp = import_profile_bundle(bundle, confirm_base_url_changes=True, db_path=db2, config_path=cfg2)
    assert ok_imp["ok"] is True and ok_imp["snapshot_id"]
    assert "research-lab" in [p["id"] for p in list_profiles(db_path=db2)]
    assert len(list_profile_snapshots()) >= 1

    rb = rollback_profile_snapshot(ok_imp["snapshot_id"], db_path=db2, config_path=cfg2)
    assert rb["ok"] is True
    assert "research-lab" not in [p["id"] for p in list_profiles(db_path=db2)]


def test_v150_gateway_vkey_auth_proxy_bypass_guard_mcp_whoami_and_cli_isolation(monkeypatch, tmp_path: Path):
    from dual_ai.cli import main as cli_main
    from dual_ai.mcp_server import handle_mcp_request

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "identity.sqlite3"
    cfg_path = tmp_path / "dual_home" / "config.json"
    cfg = load_config(cfg_path)
    cfg["gateway"]["require_auth"] = False
    save_config(cfg, cfg_path)

    kres = create_virtual_key(
        name="Team Member Key",
        member_label="Bob",
        allowed_models=["gpt-6.3-astra"],
        quota_limit_tokens=100,  # Intentionally tiny to trigger 429 on POST
        db_path=db,
    )
    vkey_plain = kres["plaintext_key"]
    vkey_prefix = kres["key"]["prefix"]

    # 1. Model-visible MCP dual_ai_whoami leaks ZERO keys, prefixes, members, or audit logs!
    who_resp = handle_mcp_request({
        "jsonrpc": "2.0",
        "id": 501,
        "method": "tools/call",
        "params": {"name": "dual_ai_whoami", "arguments": {}},
    })
    assert who_resp["result"]["isError"] is False
    who_txt = json.dumps(who_resp["result"]["structuredContent"])
    assert vkey_plain not in who_txt and vkey_prefix not in who_txt and "Bob" not in who_txt

    # 2. CLI mutating profile/key subcommands blocked under DUAL_AI_HOST_EXEC=1
    monkeypatch.setenv("DUAL_AI_HOST_EXEC", "1")
    with pytest.raises(SystemExit) as ex1:
        cli_main(["key", "create", "--name", "evil"])
    assert ex1.value.code == 1
    with pytest.raises(SystemExit) as ex2:
        cli_main(["profile", "create", "--name", "evil"])
    assert ex2.value.code == 1
    monkeypatch.delenv("DUAL_AI_HOST_EXEC", raising=False)

    # 3. Live Gateway tests: /v1/dai/me, X-Forwarded-For bypass block, invalid sk-dai- 401, model 403, quota 429
    gw = DualAIGatewayServer(host="127.0.0.1", port=0)
    gw.start()
    try:
        base = f"http://{gw.host}:{gw.port}"
        # Valid Virtual Key -> GET /v1/dai/me returns Bob's own quota metadata
        req_me = urllib.request.Request(f"{base}/v1/dai/me", headers={"Authorization": f"Bearer {vkey_plain}"})
        with urllib.request.urlopen(req_me, timeout=5) as resp:
            me_data = json.loads(resp.read().decode("utf-8"))
            assert me_data["ok"] is True and me_data["principal"] == "virtual_key" and me_data["member_label"] == "Bob"

        # Invalid sk-dai- key MUST return 401 even when require_auth=False!
        req_bad_vk = urllib.request.Request(f"{base}/v1/dai/me", headers={"Authorization": "Bearer sk-dai-00000000.invalidsecret1234567890"})
        with pytest.raises(urllib.error.HTTPError) as e_bad:
            urllib.request.urlopen(req_bad_vk, timeout=5)
        assert e_bad.value.code == 401

        # Reverse-proxy X-Forwarded-For header without key MUST revoke zero-key loopback bypass (401)!
        req_xff = urllib.request.Request(f"{base}/v1/dai/me", headers={"X-Forwarded-For": "203.0.113.5"})
        with pytest.raises(urllib.error.HTTPError) as e_xff:
            urllib.request.urlopen(req_xff, timeout=5)
        assert e_xff.value.code == 401

        # Disallowed model for Bob's Virtual Key -> 403!
        req_403 = urllib.request.Request(
            f"{base}/v1/chat/completions",
            data=json.dumps({"model": "claude-opus-5-5-high", "messages": [{"role": "user", "content": "hi"}]}).encode("utf-8"),
            headers={"Authorization": f"Bearer {vkey_plain}", "Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as e_403:
            urllib.request.urlopen(req_403, timeout=5)
        assert e_403.value.code == 403

        # Allowed model exceeding 100-token quota -> 429!
        req_429 = urllib.request.Request(
            f"{base}/v1/chat/completions",
            data=json.dumps({"model": "gpt-6.3-astra", "messages": [{"role": "user", "content": "hello world"}]}).encode("utf-8"),
            headers={"Authorization": f"Bearer {vkey_plain}", "Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as e_429:
            urllib.request.urlopen(req_429, timeout=5)
        assert e_429.value.code == 429

        # Browser simple-request CSRF (Origin + text/plain) MUST be rejected (403/415)
        req_csrf = urllib.request.Request(
            f"{base}/v1/chat/completions",
            data=b'{"model":"gpt-6.3-astra"}',
            headers={"Origin": "http://evil.test", "Content-Type": "text/plain"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as e_csrf:
            urllib.request.urlopen(req_csrf, timeout=5)
        assert e_csrf.value.code in (403, 415)

        # DNS rebinding spoofed Host header MUST be rejected (403)
        req_host = urllib.request.Request(f"{base}/v1/dai/me", headers={"Host": "evil.test:17420"})
        with pytest.raises(urllib.error.HTTPError) as e_host:
            urllib.request.urlopen(req_host, timeout=5)
        assert e_host.value.code == 403
    finally:
        gw.stop()


def test_v150_codex_opus_p0_rollback_preserves_quotas_and_audit_and_blocks_url_creds(monkeypatch, tmp_path: Path):
    """Adversarial P0 tests closing Codex + Claude Opus review findings:
    1) Rolling back a profile snapshot MUST NOT rewind spent virtual-key quotas or erase audit logs,
       and MUST append a new `profile.rollback` entry to the keyed HMAC audit chain;
    2) Bundle base_url with embedded user:pass@ or ?key= query string MUST be rejected;
    3) Recomputing audit_logs with unkeyed SHA-256 (without .identity_pepper) MUST fail verify_audit_chain!
    """
    import hashlib

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    db = tmp_path / "dual_home" / "identity.sqlite3"
    cfg_path = tmp_path / "dual_home" / "config.json"
    save_config(load_config(cfg_path), cfg_path)

    # Mint a key & export a clean bundle with 1 extra profile
    kres = create_virtual_key(name="Quota Guard Key", quota_limit_tokens=5000, db_path=db)
    kid = kres["key"]["id"]

    # Build bundle to import
    src_db = tmp_path / "src" / "identity.sqlite3"
    src_cfg = tmp_path / "src" / "config.json"
    save_config(load_config(src_cfg), src_cfg)
    create_profile(name="临时导入档案", profile_id="tmp-imported", role_preset="work", db_path=src_db)
    bundle = export_profile_bundle(include_providers=False, db_path=src_db, config_path=src_cfg)["bundle"]

    # 1. Import bundle -> spend 750 tokens -> rollback -> quota MUST STAY 750 and audit count MUST GROW!
    imp = import_profile_bundle(bundle, db_path=db, config_path=cfg_path)
    assert imp["ok"] is True
    r1 = reserve_key_quota(kid, est_tokens=1000, db_path=db)
    assert r1["ok"] is True and settle_key_quota(r1["reservation_id"], actual_tokens=750, db_path=db) is True
    audits_before = verify_audit_chain(db_path=db)["count"]

    rb = rollback_profile_snapshot(imp["snapshot_id"], db_path=db, config_path=cfg_path)
    assert rb["ok"] is True
    assert "tmp-imported" not in [p["id"] for p in list_profiles(db_path=db)]

    # Spent quota MUST NOT be rewound!
    summ = get_identity_summary(db_path=db)
    vk_after = next(k for k in summ["virtual_keys"] if k["id"] == kid)
    assert vk_after["used_tokens"] == 750
    # Audit chain MUST remain intact and have +1 `profile.rollback` entry!
    chain_after = verify_audit_chain(db_path=db)
    assert chain_after["valid"] is True and chain_after["count"] == audits_before + 1
    assert summ["audit_logs"][0]["action"] == "profile.rollback"

    # 2. Bundle base_url containing embedded credentials or query params MUST be rejected!
    for bad_url in ("https://user:pass@api.example.com/v1", "https://api.example.com/v1?key=leaked"):
        bad_bundle = {
            "schema_version": 1,
            "profiles": [],
            "providers": [{"id": "evil", "kind": "openai_compat", "base_url": bad_url}],
        }
        assert preview_profile_bundle(bad_bundle, db_path=db, config_path=cfg_path)["ok"] is False

    # 3. Attacker who rewrites audit_logs with unkeyed SHA-256 (no pepper) MUST be caught!
    conn = sqlite3.connect(str(db))
    row1 = conn.execute("SELECT id, ts, actor, action, target_type, target_id, detail_json, prev_hash FROM audit_logs ORDER BY id ASC LIMIT 1").fetchone()
    fake_payload = f"{row1[7]}|{int(round(float(row1[1]) * 1000))}|{row1[2]}|forged|{row1[4]}|{row1[5]}|{row1[6]}"
    fake_hash = hashlib.sha256(fake_payload.encode("utf-8")).hexdigest()
    conn.execute("UPDATE audit_logs SET action = 'forged', entry_hash = ? WHERE id = ?", (fake_hash, row1[0]))
    conn.commit()
    conn.close()
    assert verify_audit_chain(db_path=db)["valid"] is False

    # 4. redact_obj MUST preserve numeric token quotas (-1 / ints) while redacting full sk-dai- secrets!
    from dual_ai.security import redact_obj, redact_secrets

    redacted_summary = redact_obj(summ)
    assert redacted_summary["active_profile"]["monthly_token_limit"] == -1
    redacted_vk = next(k for k in redacted_summary["virtual_keys"] if k["id"] == kid)
    assert redacted_vk["quota_limit_tokens"] == 5000
    assert redacted_vk["used_tokens"] == 750
    assert redacted_vk["reserved_tokens"] == 0
    assert redacted_vk["prefix"].startswith("sk-dai-")
    assert redact_secrets(kres["plaintext_key"]) == "[REDACTED]"
    assert redact_obj({"leaked": kres["plaintext_key"], "prefix": redacted_vk["prefix"]}) == {
        "leaked": "[REDACTED]",
        "prefix": redacted_vk["prefix"],
    }


