"""Comprehensive tests for v1.1.0: Antigravity/Gemini Hooks, Tri-Protocol Gateway, and SHA-256 Updater."""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
from pathlib import Path
import threading
from typing import Any

import pytest

from dual_ai.config import load_config, save_config, update_runtime_config
from dual_ai.events import compute_run_metrics, emit_session_event, list_run_history, load_run_events, read_current_run
from dual_ai.gateway import (
    DualAIGatewayServer,
    generate_gateway_auth_token,
    get_gateway_runtime_status,
)
from dual_ai.hooks import process_hook_payload, resolve_hook_model
from dual_ai.installer import install_hosts, uninstall_hosts
from dual_ai.mcp_server import handle_mcp_request
from dual_ai.security import SecurityError
from dual_ai.types import ProviderConfig
from dual_ai.updater import (
    _validate_github_url,
    _verify_file_sha256,
    check_for_updates,
    is_newer_version,
    parse_semver,
    parse_sha256sums,
    select_platform_assets,
)


@pytest.fixture
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / ".dual-ai"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DUAL_AI_HOME", str(home))
    return home


# ---------------------------------------------------------------------------
# 1. Antigravity & Gemini CLI Everyday Chat Hooks
# ---------------------------------------------------------------------------

def test_resolve_hook_model_variants() -> None:
    neon = resolve_hook_model("Gemini 4 Neon Extra High")
    assert neon["node"] == "gemini-neon"
    assert neon["display_model"] == "Gemini 4 Neon"
    assert neon["effort"] == "xhigh"

    carbon = resolve_hook_model("gemini-4-carbon-high")
    assert carbon["node"] == "gemini-carbon"
    assert carbon["display_model"] == "Gemini 4 Carbon"
    assert carbon["effort"] == "high"

    claude = resolve_hook_model("Claude 5.5 Opus (High)")
    assert claude["node"] == "claude-opus"
    assert claude["family"] == "claude"
    assert claude["effort"] == "high"

    auto_m = resolve_hook_model("auto")
    assert auto_m["is_auto"] == "1"


def test_antigravity_hook_full_turn_and_redaction(isolated_home: Path) -> None:
    # PreInvocation starts everyday Gemini chat run and redacts secrets from prompt
    out1 = process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-gemini-01",
            "invocationNum": 0,
            "modelName": "Gemini 4 Neon Extra High",
            "lastUserInput": "帮我看看 token sk-proj-abcdefghijklmnopqrstuvwxyz123456 为何报错",
            "workspacePaths": ["E:/demo/my-project"],
        }
    )
    assert out1 == {}

    cur = read_current_run()
    assert cur is not None
    assert cur["status"] == "running"
    assert cur["source"] == "chat"
    assert cur["mode"] == "chat"
    run_id = cur["run_id"]

    evs = load_run_events(run_id)
    assert len(evs) == 2
    assert evs[0]["type"] == "run.started"
    assert "sk-proj-" not in evs[0]["payload"]["brief"]
    assert evs[1]["type"] == "worker.started"
    assert evs[1]["model"] == "Gemini 4 Neon"

    # PreToolUse emits strict {"decision": "allow"} and logs concise stage
    out2 = process_hook_payload(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-gemini-01",
            "modelName": "Gemini 4 Neon Extra High",
            "toolCall": {"id": "t1", "name": "edit_file", "args": {"Path": "foo.py"}},
        }
    )
    assert out2 == {"decision": "allow"}
    evs_after_tool = load_run_events(run_id)
    assert any(e["type"] == "phase.changed" and "代码编辑" in e["summary"] for e in evs_after_tool)

    # Stop closes the run cleanly
    out3 = process_hook_payload(
        {
            "hookEventName": "Stop",
            "conversationId": "conv-gemini-01",
            "modelName": "Gemini 4 Neon Extra High",
            "terminationReason": "NO_TOOL_CALL",
        }
    )
    assert out3 == {"decision": "allow"}
    cur_done = read_current_run()
    assert cur_done is not None and cur_done["status"] == "completed"

    # Second Stop is an idempotent no-op
    before_len = len(load_run_events(run_id))
    assert process_hook_payload({"hookEventName": "Stop", "conversationId": "conv-gemini-01"}) == {"decision": "allow"}
    assert len(load_run_events(run_id)) == before_len


def test_everyday_chat_merges_seamlessly_with_dual_ai(isolated_home: Path) -> None:
    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-merge-01",
            "invocationNum": 0,
            "modelName": "gemini-4-neon-high",
            "lastUserInput": "请用 /dual-ai 架构评审一下网关模块",
        }
    )
    chat_cur = read_current_run()
    assert chat_cur is not None
    # Explicit /dual-ai prompt already marks source=dual; test non-/dual chat escalating via emit_session_event too
    process_hook_payload({"hookEventName": "Stop", "conversationId": "conv-merge-01"})

    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-merge-02",
            "invocationNum": 0,
            "modelName": "gemini-4-carbon-high",
            "lastUserInput": "检查一下数据库锁",
        }
    )
    cur2 = read_current_run()
    assert cur2 is not None and cur2["source"] == "chat"
    chat_run_id = cur2["run_id"]

    # Calling emit_session_event("start") without explicit run_id attaches to active chat run!
    em = emit_session_event("start", brief="深度交叉复核数据库锁", node="codex", model="gpt-6.3-astra", emit_hud=False)
    assert em["run_id"] == chat_run_id
    cur_upgraded = read_current_run()
    assert cur_upgraded is not None and cur_upgraded["source"] == "dual"
    hist = list_run_history(limit=10)
    matched = next(h for h in hist if h["run_id"] == chat_run_id)
    assert matched["source"] == "dual"


def test_hook_toggle_off_is_noop(isolated_home: Path) -> None:
    update_runtime_config(sync_patch={"antigravity_hooks": False})
    out = process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-disabled",
            "invocationNum": 0,
            "modelName": "Gemini 4 Neon",
            "lastUserInput": "hello",
        }
    )
    assert out == {}
    assert read_current_run() is None


def test_gemini_cli_hook_translation(isolated_home: Path) -> None:
    out1 = process_hook_payload(
        {"event": "BeforeAgent", "session_id": "gem-1", "model": "gemini-2.5-pro", "prompt": "解释 TCP 拥塞控制"},
        host="gemini-cli",
    )
    assert out1 == {}
    cur = read_current_run()
    assert cur is not None and cur["source"] == "chat"
    out2 = process_hook_payload({"event": "AfterAgent", "session_id": "gem-1"}, host="gemini-cli")
    assert out2 == {"decision": "allow"}
    assert read_current_run()["status"] == "completed"


# ---------------------------------------------------------------------------
# 2. Tri-Protocol Local Proxy Gateway (OpenAI / Gemini / Anthropic + Reroute)
# ---------------------------------------------------------------------------

def _start_mock_upstream():
    state: dict[str, Any] = {"fail_429_once": False, "calls": []}

    class MockHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            state["calls"].append({"path": self.path, "headers": dict(self.headers), "body": body})

            if self.path.startswith("/fail429"):
                raw = json.dumps({"error": {"message": "rate limited"}}).encode("utf-8")
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if ":streamGenerateContent" in self.path:
                chunk = {"candidates": [{"content": {"role": "model", "parts": [{"text": "gemini-stream-ok"}]}, "finishReason": "STOP"}]}
                raw = f"data: {json.dumps(chunk)}\n\n".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if ":generateContent" in self.path:
                raw = json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": "gemini-native-ok"}]}, "finishReason": "STOP"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if self.path.endswith("/v1/messages"):
                raw = json.dumps({"id": "msg_1", "type": "message", "role": "assistant", "model": body.get("model", "claude"), "content": [{"type": "text", "text": "anthropic-ok"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            # OpenAI chat/completions (stream or json)
            if body.get("stream"):
                c1 = {"id": "c1", "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {"content": "oai-stream-ok"}, "finish_reason": None}]}
                raw = f"data: {json.dumps(c1)}\n\ndata: [DONE]\n\n".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            raw = json.dumps({"id": "c1", "object": "chat.completion", "model": body.get("model", "gpt"), "choices": [{"index": 0, "message": {"role": "assistant", "content": "openai-ok"}, "finish_reason": "stop"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, state


def _gw_req(port: int, method: str, path: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        hdrs = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def test_gateway_rejects_non_loopback_bind() -> None:
    with pytest.raises(SecurityError):
        DualAIGatewayServer(host="0.0.0.0", port=0)


def test_gateway_tri_protocol_streaming_reroute_and_auth(isolated_home: Path) -> None:
    up_srv, up_state = _start_mock_upstream()
    up_port = up_srv.server_address[1]
    gw = DualAIGatewayServer(host="127.0.0.1", port=0)
    try:
        cfg = load_config()
        cfg["providers"] = [
            ProviderConfig(
                id="gem-fail",
                kind="gemini_api",
                display_name="Gemini Primary (429)",
                family="gemini",
                auth_mode="none",
                base_url=f"http://127.0.0.1:{up_port}/fail429",
                wire_api="generate_content",
                default_model="gemini-2.5-pro",
                priority=5,
            ),
            ProviderConfig(
                id="gem-ok",
                kind="gemini_api",
                display_name="Gemini Backup",
                family="gemini",
                auth_mode="none",
                base_url=f"http://127.0.0.1:{up_port}",
                wire_api="generate_content",
                default_model="gemini-2.5-pro",
                priority=10,
            ),
            ProviderConfig(
                id="oai-ok",
                kind="openai_compat",
                display_name="OpenAI Local",
                family="openai",
                auth_mode="none",
                base_url=f"http://127.0.0.1:{up_port}/v1",
                wire_api="chat_completions",
                default_model="gpt-5.4",
                priority=10,
            ),
            ProviderConfig(
                id="ant-ok",
                kind="anthropic_compat",
                display_name="Anthropic Local",
                family="claude",
                auth_mode="none",
                base_url=f"http://127.0.0.1:{up_port}",
                wire_api="messages",
                default_model="claude-sonnet-4-5",
                priority=10,
            ),
        ]
        cfg["gateway"]["allow_cli_bridge"] = False
        cfg["gateway"]["auto_reroute"] = True
        save_config(cfg)

        gw.start(background=True)

        # 1. Health & Models
        st, raw = _gw_req(gw.port, "GET", "/health")
        assert st == 200
        assert json.loads(raw)["service"] == "dual-ai-gateway"

        st, raw = _gw_req(gw.port, "GET", "/v1/models")
        assert st == 200
        mids = {m["id"] for m in json.loads(raw)["data"]}
        assert {"gemini-2.5-pro", "gpt-5.4", "claude-sonnet-4-5"}.issubset(mids)

        st, raw = _gw_req(gw.port, "GET", "/v1beta/models")
        assert st == 200
        assert any(m["name"] == "models/gemini-2.5-pro" for m in json.loads(raw)["models"])

        # 2. Gemini native with 429 automatic reroute ("改道")!
        st, raw = _gw_req(
            gw.port,
            "POST",
            "/v1beta/models/gemini-2.5-pro:generateContent",
            {"contents": [{"role": "user", "parts": [{"text": "hello gemini"}]}]},
        )
        assert st == 200
        assert json.loads(raw)["candidates"][0]["content"]["parts"][0]["text"] == "gemini-native-ok"
        metrics = compute_run_metrics()
        assert metrics["reroutes"] >= 1

        # 3. Gemini native SSE stream
        st, raw = _gw_req(
            gw.port,
            "POST",
            "/v1beta/models/gemini-2.5-pro:streamGenerateContent?alt=sse",
            {"contents": [{"role": "user", "parts": [{"text": "stream gemini"}]}]},
        )
        assert st == 200
        assert b"gemini-stream-ok" in raw

        # 4. OpenAI native JSON + SSE + cross-protocol OpenAI client -> Gemini upstream!
        st, raw = _gw_req(
            gw.port,
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-5.4", "messages": [{"role": "user", "content": "hi openai"}]},
        )
        assert st == 200
        assert json.loads(raw)["choices"][0]["message"]["content"] == "openai-ok"

        st, raw = _gw_req(
            gw.port,
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-5.4", "stream": True, "messages": [{"role": "user", "content": "stream oai"}]},
        )
        assert st == 200
        assert b"oai-stream-ok" in raw

        st, raw = _gw_req(
            gw.port,
            "POST",
            "/v1/chat/completions",
            {"model": "gem-ok/gemini-2.5-pro", "messages": [{"role": "user", "content": "cross proto"}]},
        )
        assert st == 200
        assert json.loads(raw)["choices"][0]["message"]["content"] == "gemini-native-ok"

        # 5. Anthropic native
        st, raw = _gw_req(
            gw.port,
            "POST",
            "/v1/messages",
            {"model": "claude-sonnet-4-5", "max_tokens": 128, "messages": [{"role": "user", "content": "hi claude"}]},
        )
        assert st == 200
        assert json.loads(raw)["content"][0]["text"] == "anthropic-ok"

        # 6. Optional local auth gate
        tok = generate_gateway_auth_token()["token"]
        update_runtime_config(gateway_patch={"require_auth": True})
        st_unauth, _ = _gw_req(gw.port, "GET", "/v1/models")
        assert st_unauth == 401
        st_auth, _ = _gw_req(gw.port, "GET", "/v1/models", headers={"Authorization": f"Bearer {tok}"})
        assert st_auth == 200
        st_goog, _ = _gw_req(gw.port, "GET", f"/v1beta/models?key={tok}")
        assert st_goog == 200
    finally:
        gw.stop()
        up_srv.shutdown()
        up_srv.server_close()


# ---------------------------------------------------------------------------
# 3. Secure Self-Updater (SHA-256 + Host Allowlist + SemVer)
# ---------------------------------------------------------------------------

def test_updater_semver_assets_and_security() -> None:
    assert parse_semver("v1.2.3") == (1, 2, 3)
    assert is_newer_version("1.2.0", "1.1.0") is True
    assert is_newer_version("1.1.0", "1.1.0") is False
    assert is_newer_version("1.0.9", "1.1.0") is False

    assets = [
        {"name": "dual_ai_swarm-1.2.0-py3-none-any.whl", "browser_download_url": "https://github.com/a757675586/dual-ai/releases/download/v1.2.0/dual_ai_swarm-1.2.0-py3-none-any.whl", "size": 1000},
        {"name": "dual-ai-swarm_1.2.0_x64-setup.exe", "browser_download_url": "https://github.com/a757675586/dual-ai/releases/download/v1.2.0/dual-ai-swarm_1.2.0_x64-setup.exe", "size": 5000},
        {"name": "dual-ai-swarm_1.2.0_aarch64.dmg", "browser_download_url": "https://github.com/a757675586/dual-ai/releases/download/v1.2.0/dual-ai-swarm_1.2.0_aarch64.dmg", "size": 6000},
        {"name": "SHA256SUMS.txt", "browser_download_url": "https://github.com/a757675586/dual-ai/releases/download/v1.2.0/SHA256SUMS.txt", "size": 200},
    ]
    win = select_platform_assets(assets, platform_key="windows-x64")
    assert win["desktop"]["name"].endswith("-setup.exe")
    assert win["wheel"]["name"].endswith(".whl")
    assert win["checksums"]["name"] == "SHA256SUMS.txt"

    mac = select_platform_assets(assets, platform_key="macos-arm64")
    assert mac["desktop"]["name"].endswith("aarch64.dmg")

    # Host allowlist rejects non-GitHub or plain HTTP
    with pytest.raises(SecurityError):
        _validate_github_url("http://github.com/a757675586/dual-ai")
    with pytest.raises(SecurityError):
        _validate_github_url("https://evil.example.com/dual.whl")
    assert _validate_github_url("https://api.github.com/repos/a757675586/dual-ai/releases/latest")[0] == "api.github.com"

    # SHA-256 verification catches tampering and matches GitHub dot-normalized filenames with spaces
    payload = b"dual-ai-swarm-wheel-bytes"
    digest = hashlib.sha256(payload).hexdigest()
    sums = parse_sha256sums(
        f"{digest}  dual_ai_swarm-1.2.0-py3-none-any.whl\n"
        f"{digest}  Dual AI Swarm_1.2.0_x64-setup.exe\n"
    )
    _verify_file_sha256(payload, sums["dual_ai_swarm-1.2.0-py3-none-any.whl"], "wheel")
    _verify_file_sha256(payload, sums["Dual.AI.Swarm_1.2.0_x64-setup.exe"], "setup")
    _verify_file_sha256(payload, sums["Dual AI Swarm_1.2.0_x64-setup.exe"], "setup")
    with pytest.raises(SecurityError):
        _verify_file_sha256(b"tampered", digest, "wheel")

    chk = check_for_updates(
        release_data={
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/a757675586/dual-ai/releases/tag/v9.9.9",
            "body": "## Highlights\n- Everyday Gemini hooks\n- Tri-protocol gateway",
            "assets": assets,
        }
    )
    assert chk["ok"] is True
    assert chk["update_available"] is True
    assert chk["latest_version"] == "9.9.9"


# ---------------------------------------------------------------------------
# 4. Installer (hooks.json) & MCP Tools Parity
# ---------------------------------------------------------------------------

def test_installer_installs_and_rolls_back_antigravity_hooks(isolated_home: Path, tmp_path: Path) -> None:
    fake_user_home = tmp_path / "userhome"
    fake_user_home.mkdir()
    res = install_hosts(["antigravity-plugin", "gemini"], home=fake_user_home)
    assert res["ok"] is True

    hooks_json = fake_user_home / ".gemini" / "config" / "plugins" / "dual-ai-swarm" / "hooks.json"
    runner = fake_user_home / ".gemini" / "config" / "plugins" / "dual-ai-swarm" / "scripts" / "hook_runner.py"
    assert hooks_json.is_file()
    assert runner.is_file()

    parsed = json.loads(hooks_json.read_text(encoding="utf-8"))
    cmd = parsed["dual-ai-telemetry"]["PreInvocation"][0]["command"]
    assert "scripts/hook_runner.py" in cmd
    # Ensure Windows cmd /c CreateProcess quoting cannot break execution
    assert not cmd.endswith('"')
    if __import__("os").name == "nt":
        assert '"' not in cmd

    un = uninstall_hosts(rollback=True, home=fake_user_home)
    assert un["ok"] is True
    assert not hooks_json.exists()
    assert not runner.exists()


def test_mcp_exposes_runtime_and_update_tools(isolated_home: Path) -> None:
    resp = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    names = {t["name"] for t in resp["result"]["tools"]}
    assert {
        "dual_ai_app_save_runtime",
        "dual_ai_app_gateway_action",
        "dual_ai_app_check_update",
        "dual_ai_app_run_upgrade",
    }.issubset(names)

    rt = get_gateway_runtime_status()
    assert rt["gateway"]["host"] == "127.0.0.1"
    assert rt["sync"]["antigravity_hooks"] is True


# ---------------------------------------------------------------------------
# 5. Multi-Session Concurrency, Security Hardening & Regression Suite
# ---------------------------------------------------------------------------

def test_multi_session_concurrent_active_runs_and_no_hijack(isolated_home: Path) -> None:
    from dual_ai.events import emit_session_event, list_run_history, read_active_runs, read_active_runs_state, sanitize_run_id

    assert sanitize_run_id("../evil.run/id") == "evilrunid"

    # Launch 3 simultaneous Antigravity conversations across different workspaces
    for idx, ws in enumerate(("Sub2api", "dailyOperate", "QuantDinger"), start=1):
        r = process_hook_payload(
            {
                "hookEventName": "PreInvocation",
                "conversationId": f"conv-multi-{idx}",
                "invocationNum": 0,
                "modelName": "Gemini 4 Neon (Extra High)",
                "lastUserInput": f"concurrent task {idx}",
                "workspacePaths": [f"E:/work/{ws}"],
            },
            host="antigravity",
        )
        assert r == {}

    running = read_active_runs(running_only=True)
    assert len(running) == 3
    workspaces = {r.get("workspace") for r in running}
    assert workspaces == {"Sub2api", "dailyOperate", "QuantDinger"}

    # History must mark ALL 3 concurrent sessions as running (not falsely orphaned!)
    hist = list_run_history(limit=20)
    running_hist = [h for h in hist if h.get("status") == "running"]
    assert len(running_hist) == 3

    # emit_session_event("start") must NOT hijack any single chat when >1 chats run concurrently
    dual_res = emit_session_event("start", brief="standalone dual task", emit_hud=False)
    assert dual_res["ok"] is True
    assert dual_res["run_id"].startswith("session_")
    assert len(read_active_runs(running_only=True)) == 4

    # Stopping the focused conversation hands focus cleanly to a remaining still-running session
    st_before = read_active_runs_state()
    focused_before = st_before["focused_run_id"]
    emit_session_event("complete", run_id=focused_before, emit_hud=False)
    st_after = read_active_runs_state()
    assert st_after["focused_run_id"] != focused_before
    assert st_after["running_count"] == 3


def test_gateway_cli_unpack_order_and_security_guards(isolated_home: Path, monkeypatch) -> None:
    import dual_ai.gateway as gw_mod
    from dual_ai.providers.base import ProviderAdapter
    from dual_ai.types import ProviderStatus

    class _FakeCliAdapter(ProviderAdapter):
        def check_status(self) -> ProviderStatus:
            return ProviderStatus(provider_id=self.provider_id, kind="codex_cli", available=True)

        def invoke(self, prompt: str, *, model: str, effort: str | None = None, timeout_sec: int | None = None) -> tuple[str, str]:
            return ("gpt-6.3-astra", "HELLO_FROM_CLI_BRIDGE")

    monkeypatch.setattr(gw_mod, "create_adapter", lambda cfg: _FakeCliAdapter(cfg))

    gw = DualAIGatewayServer(host="127.0.0.1", port=0)
    try:
        cfg = load_config()
        cfg["providers"] = [
            ProviderConfig(
                id="codex",
                kind="codex_cli",
                display_name="Codex CLI",
                family="codex",
                auth_mode="oauth",
                default_model="gpt-6.3-astra",
                priority=5,
            )
        ]
        cfg["gateway"]["allow_cli_bridge"] = True
        cfg["gateway"]["require_auth"] = False
        save_config(cfg)
        gw.start(background=True)

        # 1. Verify CLI adapter (actual_model, reply_text) tuple unpack order!
        st, raw = _gw_req(
            gw.port,
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-6.3-astra", "messages": [{"role": "user", "content": "ping"}]},
        )
        assert st == 200
        body = json.loads(raw)
        assert body["model"] == "gpt-6.3-astra"
        assert body["choices"][0]["message"]["content"] == "HELLO_FROM_CLI_BRIDGE"

        # 2. Host & Origin DNS-rebinding / CSRF guards
        st_bad_host, _ = _gw_req(gw.port, "GET", "/health", headers={"Host": f"evil.com:{gw.port}"})
        assert st_bad_host == 403
        st_bad_origin, _ = _gw_req(gw.port, "GET", "/health", headers={"Origin": "http://localhost.evil.com"})
        assert st_bad_origin == 403
        st_null_origin, _ = _gw_req(gw.port, "GET", "/health", headers={"Origin": "null"})
        assert st_null_origin == 403
        st_csrf_ct, _ = _gw_req(
            gw.port,
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-6.3-astra", "messages": []},
            headers={"Origin": "http://localhost:3000", "Content-Type": "text/plain"},
        )
        assert st_csrf_ct == 415

        # 3. Fail-closed when require_auth=True and no token exists!
        monkeypatch.setattr(gw_mod, "get_gateway_auth_token", lambda: "")
        update_runtime_config(gateway_patch={"require_auth": True})
        st_fail_closed, _ = _gw_req(gw.port, "GET", "/v1/models")
        assert st_fail_closed == 401
    finally:
        gw.stop()


def test_provider_store_loopback_guard_and_gemini_thought_filter(isolated_home: Path) -> None:
    from dual_ai.gateway import _extract_text_from_upstream_json
    from dual_ai.provider_store import probe_provider, upsert_provider
    from dual_ai.security import redact_secrets

    # Keyless local_gateway MUST be rejected on non-loopback remote hosts
    with pytest.raises(SecurityError):
        upsert_provider(
            {
                "id": "bad-remote-local",
                "kind": "openai_compat",
                "auth_mode": "local_gateway",
                "base_url": "https://remote.example.com/v1",
            }
        )
    with pytest.raises(SecurityError):
        probe_provider(
            {
                "id": "bad-remote-local",
                "kind": "openai_compat",
                "auth_mode": "local_gateway",
                "base_url": "https://remote.example.com/v1",
            }
        )

    # Gemini thought parts filtered in cross-protocol text extraction
    gem_json = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"text": "secret internal reasoning", "thought": True},
                        {"text": "Final clean answer"},
                    ]
                }
            }
        ]
    }
    assert _extract_text_from_upstream_json("gemini_api", gem_json) == "Final clean answer"

    # Query-string API key redaction
    assert "AIza" not in redact_secrets("https://generativelanguage.googleapis.com/v1beta/models?key=AIzaSyDummyKey123456789012345678901234")


def test_updater_mandatory_sha256_and_repeat_install_baseline(isolated_home: Path, tmp_path: Path) -> None:
    from dual_ai.updater import download_desktop_update

    # Missing SHA256SUMS.txt MUST raise SecurityError (fail-closed)
    fake_release = {
        "ok": True,
        "latest_version": "9.9.9",
        "assets": {
            "desktop": {"name": "dual-ai-swarm_9.9.9_x64-setup.exe", "url": "https://github.com/a757675586/dual-ai/releases/download/v9.9.9/dual-ai-swarm_9.9.9_x64-setup.exe"},
            "checksums": None,
        },
    }
    with pytest.raises(SecurityError):
        download_desktop_update(check_result=fake_release, dest_dir=tmp_path)

    # Repeated install_hosts MUST preserve original pre-Dual-AI baseline for lossless uninstall
    fake_home = tmp_path / "repeat_home"
    skill_md = fake_home / ".gemini" / "skills" / "dual-ai" / "SKILL.md"
    skill_md.parent.mkdir(parents=True, exist_ok=True)
    skill_md.write_text("# Original User Skill\nKeep me intact.\n", encoding="utf-8")

    install_hosts(["gemini"], home=fake_home)
    install_hosts(["gemini"], home=fake_home)  # Second upgrade install!
    assert "dual-ai" in skill_md.read_text(encoding="utf-8").lower()
    assert "# Original User Skill" not in skill_md.read_text(encoding="utf-8")

    uninstall_hosts(rollback=True, home=fake_home)
    assert skill_md.read_text(encoding="utf-8") == "# Original User Skill\nKeep me intact.\n"


def test_mcp_app_gateway_token_and_active_runs_snapshot(isolated_home: Path) -> None:
    # 1. has_auth_token must remain boolean (not "[REDACTED]") and active_runs included
    snap_resp = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "dual_ai_app_snapshot", "arguments": {}}}
    )
    sc = snap_resp["result"]["structuredContent"]
    assert isinstance(sc["runtime"]["gateway"]["has_auth_token"], bool)
    assert isinstance(sc["active_runs"], list)

    # 2. App-only generate_token returns real dk- token (not wiped by ok() redact_obj!)
    tok_resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "dual_ai_app_gateway_action", "arguments": {"action": "generate_token"}},
        }
    )
    tok_sc = tok_resp["result"]["structuredContent"]
    assert tok_sc["ok"] is True
    assert str(tok_sc.get("token") or "").startswith("dk-")
