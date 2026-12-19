"""Tests for localhost HUD Server security & SSE, stdio MCP Server, and 4-host safe installer rollback."""
from __future__ import annotations

import http.client
import json
from pathlib import Path

from dual_ai.hud.server import HudServer
from dual_ai.installer import install_hosts, uninstall_hosts
from dual_ai.mcp_server import handle_mcp_request
from dual_ai.orchestrator import DualAIOrchestrator


def test_hud_server_security_guards_and_event_publish(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    received = []
    srv = HudServer(port=0, on_event=received.append).start()
    try:
        # 1. Health check works on localhost without token, returns minimal payload
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        conn.request("GET", "/api/health", headers={"Host": f"127.0.0.1:{srv.port}"})
        r = conn.getresponse()
        assert r.status == 200
        assert json.loads(r.read()) == {"ok": True}

        # 1b. Sensitive GET routes (/ and /api/history) require session token!
        conn.request("GET", "/", headers={"Host": f"127.0.0.1:{srv.port}"})
        r = conn.getresponse()
        assert r.status == 401
        assert srv.token.encode() not in r.read()

        conn.request("GET", "/api/history", headers={"Host": f"127.0.0.1:{srv.port}"})
        r = conn.getresponse()
        assert r.status == 401
        r.read()

        # 1c. Tokenized GET / and /api/history succeed
        conn.request("GET", f"/?token={srv.token}", headers={"Host": f"127.0.0.1:{srv.port}"})
        r = conn.getresponse()
        assert r.status == 200
        r.read()

        conn.request("GET", "/api/history", headers={"Host": f"127.0.0.1:{srv.port}", "X-DualAI-Token": srv.token})
        r = conn.getresponse()
        assert r.status == 200
        r.read()

        # 2. Evil Host header rejected (DNS rebinding guard)
        conn.request("GET", "/api/health", headers={"Host": "evil.attacker.com"})
        r = conn.getresponse()
        assert r.status == 403
        r.read()

        # 3. Evil Origin rejected (CSRF guard)
        conn.request("GET", "/api/health", headers={"Host": f"127.0.0.1:{srv.port}", "Origin": "https://evil.com"})
        r = conn.getresponse()
        assert r.status == 403
        r.read()

        # 4. POST /api/event without valid session token rejected (401)
        conn.request(
            "POST",
            "/api/event",
            body=b'{"type":"run.started"}',
            headers={"Host": f"127.0.0.1:{srv.port}", "Content-Type": "application/json"},
        )
        r = conn.getresponse()
        assert r.status == 401
        r.read()

        # 5. POST /api/event WITH valid session token succeeds & redacts secrets
        ev = {"run_id": "r1", "type": "run.started", "phase": "plan", "summary": "leak sk-1234567890abcdefghijklmnop"}
        conn.request(
            "POST",
            "/api/event",
            body=json.dumps(ev).encode("utf-8"),
            headers={
                "Host": f"127.0.0.1:{srv.port}",
                "Content-Type": "application/json",
                "X-DualAI-Token": srv.token,
            },
        )
        r = conn.getresponse()
        assert r.status == 200
        r.read()
        assert len(received) == 1
        assert "sk-1234567890" not in received[0]["summary"]
        assert "[REDACTED]" in received[0]["summary"]
        conn.close()
    finally:
        srv.stop()


def test_mcp_server_initialize_list_and_status(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    init_resp = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp["result"]["serverInfo"]["name"] == "dual-ai-swarm"
    assert "resources" in init_resp["result"]["capabilities"]

    res_list = handle_mcp_request({"jsonrpc": "2.0", "id": 11, "method": "resources/list"})
    assert res_list["result"]["resources"][0]["uri"] == "ui://dual-ai/swarm.html"
    assert res_list["result"]["resources"][0]["mimeType"] == "text/html;profile=mcp-app"

    res_read = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 12, "method": "resources/read", "params": {"uri": "ui://dual-ai/swarm.html"}}
    )
    html_text = res_read["result"]["contents"][0]["text"]
    assert "Dual AI" in html_text and len(html_text) > 1000

    list_resp = handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = {t["name"]: t for t in list_resp["result"]["tools"]}
    assert {"dual_ai_open_swarm", "dual_ai_status", "dual_ai_consult", "dual_ai_debate", "dual_ai_swarm"}.issubset(tools)
    assert tools["dual_ai_open_swarm"]["_meta"]["ui"]["resourceUri"] == "ui://dual-ai/swarm.html"
    assert len(tools["dual_ai_open_swarm"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]) == 2
    assert tools["dual_ai_app_snapshot"]["_meta"]["ui"]["visibility"] == ["app"]
    # Regression guard: tools/list MUST NEVER redact parameter schema definitions (e.g. api_key / clear_secret)
    for tname, tdef in tools.items():
        props = (tdef.get("inputSchema") or {}).get("properties") or {}
        assert isinstance(props, dict), f"{tname} inputSchema.properties must be dict"
        for pname, pschema in props.items():
            assert isinstance(pschema, dict) and "type" in pschema, (
                f"{tname}.inputSchema.properties.{pname} corrupted: {pschema!r}"
            )
    assert tools["dual_ai_app_save_provider"]["inputSchema"]["properties"]["api_key"]["type"] == "string"
    assert tools["dual_ai_app_save_provider"]["inputSchema"]["properties"]["clear_secret"]["type"] == "boolean"
    assert tools["dual_ai_app_test_provider"]["inputSchema"]["properties"]["api_key"]["type"] == "string"

    orch = DualAIOrchestrator({"hud": {"enabled": False}, "providers": []}, adapters={})
    call_resp = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "dual_ai_status", "arguments": {}}},
        orchestrator=orch,
    )
    parsed = json.loads(call_resp["result"]["content"][0]["text"])
    assert parsed["leader"] == "mcp"
    assert parsed["provider_count"] == 0

    # Non-dict JSON-RPC payload rejected cleanly without raising
    bad = handle_mcp_request(["not", "an", "object"])
    assert bad["error"]["code"] == -32600


def test_installer_dry_run_install_and_lossless_rollback(monkeypatch, tmp_path: Path):
    fake_home = tmp_path / "home"
    monkeypatch.setenv("DUAL_AI_HOME", str(fake_home / ".dual-ai"))

    # Pre-existing user skill file that MUST be backed up and restored on rollback
    existing_skill = fake_home / ".codex" / "skills" / "dual-ai" / "SKILL.md"
    existing_skill.parent.mkdir(parents=True, exist_ok=True)
    existing_skill.write_text("USER_ORIGINAL_SKILL_CONTENT", encoding="utf-8")

    # 1. Dry-run does not modify disk
    dry = install_hosts(["antigravity", "codex", "mcp"], dry_run=True, home=fake_home)
    assert dry["dry_run"] is True
    assert existing_skill.read_text(encoding="utf-8") == "USER_ORIGINAL_SKILL_CONTENT"

    # 2. Real install overwrites cleanly and writes backup + manifest (including antigravity-plugin!)
    inst = install_hosts(["antigravity", "antigravity-plugin", "codex", "claude", "gemini", "mcp"], dry_run=False, home=fake_home)
    assert inst["ok"] is True
    assert "Dual AI Swarm" in existing_skill.read_text(encoding="utf-8")
    assert (fake_home / ".gemini" / "config" / "plugins" / "dual-ai-swarm" / "plugin.json").is_file()
    assert (fake_home / ".dual-ai" / "mcp-snippet.json").is_file()

    # 3. Rollback refuses to delete user's file if backup was deleted!
    manifest_path = fake_home / ".dual-ai" / "install_manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    codex_rec = next(r for r in manifest_data["records"] if r["path"] == str(existing_skill))
    saved_backup_bytes = Path(codex_rec["backup"]).read_bytes()
    Path(codex_rec["backup"]).unlink()
    fail_rb = uninstall_hosts(rollback=True, home=fake_home)
    assert fail_rb["ok"] is False
    assert existing_skill.is_file()  # MUST NOT be deleted!
    # Restore backup and verify lossless rollback succeeds
    Path(codex_rec["backup"]).write_bytes(saved_backup_bytes)

    rb = uninstall_hosts(rollback=True, home=fake_home)
    assert rb["ok"] is True
    assert existing_skill.read_text(encoding="utf-8") == "USER_ORIGINAL_SKILL_CONTENT"
    assert not (fake_home / ".claude" / "skills" / "dual-ai" / "SKILL.md").exists()

    # 4. Tampered out-of-scope manifest path is rejected with zero filesystem changes
    outside = tmp_path / "do_not_touch.txt"
    outside.write_text("SACRED", encoding="utf-8")
    manifest_path.write_text(
        json.dumps({"records": [{"target": "codex", "path": str(outside), "existed": False, "backup": None}]}),
        encoding="utf-8",
    )
    bad_rb = uninstall_hosts(rollback=True, home=fake_home)
    assert bad_rb["ok"] is False
    assert outside.read_text(encoding="utf-8") == "SACRED"
