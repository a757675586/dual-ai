"""Security, privilege-separation, and latency benchmark tests for /__dual_ai__/admin/rpc."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import time
from typing import Any

from dual_ai import config as cfg_mod
from dual_ai import gateway as gw_mod
from dual_ai.admin_rpc import is_admin_rpc_eligible


def test_admin_rpc_allowlist_blocks_dangerous_or_self_killing_commands():
    assert is_admin_rpc_eligible(["gateway", "status"]) is True
    assert is_admin_rpc_eligible(["provider", "presets"]) is True
    assert is_admin_rpc_eligible(["usage", "stats", "--source", "all"]) is True
    assert is_admin_rpc_eligible(["memory", "stats"]) is True
    assert is_admin_rpc_eligible(["profile", "summary"]) is True
    assert is_admin_rpc_eligible(["update", "--check", "--desktop-version", "1.6.0"]) is True

    # Must block lifecycle/upgrade/arbitrary-shell commands from in-process Admin RPC
    assert is_admin_rpc_eligible(["gateway", "stop"]) is False
    assert is_admin_rpc_eligible(["gateway", "restart"]) is False
    assert is_admin_rpc_eligible(["upgrade", "--apply"]) is False
    assert is_admin_rpc_eligible(["update", "--apply"]) is False
    assert is_admin_rpc_eligible(["memory", "verify-run", "--cmd", "echo hi"]) is False
    assert is_admin_rpc_eligible(["auto"]) is False
    assert is_admin_rpc_eligible([]) is False


def test_admin_rpc_privilege_separation_and_sub_100ms_p95_benchmark(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    monkeypatch.setenv("DUAL_AI_DISABLE_CODEX_WATCHER", "1")
    cfg = cfg_mod.load_config()
    cfg_mod.save_config(cfg)

    gw = gw_mod.DualAIGatewayServer(host="127.0.0.1", port=0)
    gw.start(background=True)
    try:
        state = gw_mod.read_gateway_state()
        assert state is not None
        assert state.get("admin_token") == gw.admin_token
        assert gw.admin_token != gw.control_token

        def _post_admin(payload: dict[str, Any], headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
            c = http.client.HTTPConnection("127.0.0.1", gw.port, timeout=5)
            try:
                base_h = {"Content-Type": "application/json", "Host": f"127.0.0.1:{gw.port}"}
                base_h.update(headers)
                c.request("POST", "/__dual_ai__/admin/rpc", body=json.dumps(payload).encode("utf-8"), headers=base_h)
                r = c.getresponse()
                return int(r.status), json.loads(r.read().decode("utf-8"))
            finally:
                c.close()

        # 1. Missing token -> 403
        st, _ = _post_admin({"args": ["gateway", "status"]}, {})
        assert st == 403

        # 2. Control token or Proxy Bearer token CANNOT access Admin RPC -> 403 (strict privilege separation!)
        st, _ = _post_admin({"args": ["gateway", "status"]}, {"X-DualAI-Admin-Token": gw.control_token})
        assert st == 403
        proxy_tok = gw_mod.generate_gateway_auth_token()["token"]
        st, _ = _post_admin({"args": ["gateway", "status"]}, {"Authorization": f"Bearer {proxy_tok}", "X-DualAI-Admin-Token": proxy_tok})
        assert st == 403

        # 3. Browser Origin header or X-Forwarded-For MUST be rejected even with valid admin_token -> 403
        st, _ = _post_admin({"args": ["gateway", "status"]}, {"X-DualAI-Admin-Token": gw.admin_token, "Origin": "http://127.0.0.1:17420"})
        assert st == 403
        st, _ = _post_admin({"args": ["gateway", "status"]}, {"X-DualAI-Admin-Token": gw.admin_token, "X-Forwarded-For": "1.2.3.4"})
        assert st == 403

        # 4. Disallowed command even with valid admin_token -> 403
        st, body = _post_admin({"args": ["gateway", "stop"]}, {"X-DualAI-Admin-Token": gw.admin_token})
        assert st == 403 and body.get("ok_rpc") is False

        # 5. Valid Admin RPC works cleanly & meets Codex P95 < 100ms benchmark across 50 rapid refreshes!
        latencies_ms: list[float] = []
        for _ in range(50):
            t0 = time.monotonic()
            st, body = _post_admin({"args": ["gateway", "status"]}, {"X-DualAI-Admin-Token": gw.admin_token})
            latencies_ms.append((time.monotonic() - t0) * 1000.0)
            assert st == 200 and body.get("ok_rpc") is True
            assert body["data"]["gateway"]["running"] is True
        latencies_ms.sort()
        p95 = latencies_ms[int(len(latencies_ms) * 0.95)]
        assert p95 < 100.0, f"Expected Admin RPC P95 < 100ms, got {p95:.2f}ms"

        # 6. Fast-path reads for presets, usage, memory, profile summary
        for args in (["provider", "presets"], ["usage", "stats", "--source", "all"], ["memory", "stats"], ["profile", "summary"]):
            st, body = _post_admin({"args": args}, {"X-DualAI-Admin-Token": gw.admin_token})
            assert st == 200 and body.get("ok_rpc") is True and isinstance(body.get("data"), dict)
    finally:
        gw.stop()
