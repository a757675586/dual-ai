"""Comprehensive tests for icons/MCP negotiation, Vault/ProviderStore transactions, concurrent live events, and roster ranking."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import threading
import time
from typing import Any

import pytest

from dual_ai.config import load_config, save_config
from dual_ai.events import RunEventBus, read_current_run, read_live_events
from dual_ai.mcp_server import handle_mcp_request, serve_mcp_stdio
from dual_ai.orchestrator import DualAIOrchestrator
from dual_ai.provider_store import (
    delete_provider,
    list_presets,
    list_providers_public,
    probe_provider,
    toggle_provider,
    upsert_provider,
)
from dual_ai.security import SecurityError
from dual_ai.types import ModelCapabilities, ProviderConfig, ProviderStatus
from dual_ai.vault import load_secret, vault_supported


def test_mcp_protocol_negotiation_and_sep973_icons(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))

    # 1. Legacy client requesting 2024-11-05 gets exact version without 2025-11-25 icons fields
    sess_old: dict[str, Any] = {}
    init_old = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        session=sess_old,
    )
    assert init_old["result"]["protocolVersion"] == "2024-11-05"
    assert "icons" not in init_old["result"]["serverInfo"]
    tools_old = handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, session=sess_old)
    assert "icons" not in tools_old["result"]["tools"][0]

    # 2. Modern client requesting 2025-11-25 gets negotiated 2025-11-25 + uncorrupted base64 PNG & SVG icons
    sess_new: dict[str, Any] = {}
    init_new = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 3, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        session=sess_new,
    )
    assert init_new["result"]["protocolVersion"] == "2025-11-25"
    srv_icons = init_new["result"]["serverInfo"]["icons"]
    assert any(ic["mimeType"] == "image/png" and "[REDACTED]" not in ic["src"] for ic in srv_icons)
    assert any(ic["mimeType"] == "image/svg+xml" and "[REDACTED]" not in ic["src"] for ic in srv_icons)

    res_new = handle_mcp_request({"jsonrpc": "2.0", "id": 4, "method": "resources/list"}, session=sess_new)
    assert len(res_new["result"]["resources"][0]["icons"]) >= 1
    tools_new = handle_mcp_request({"jsonrpc": "2.0", "id": 5, "method": "tools/list"}, session=sess_new)
    open_tool = next(t for t in tools_new["result"]["tools"] if t["name"] == "dual_ai_open_swarm")
    assert len(open_tool["icons"]) >= 1

    # 3. Plugin manifest uses valid relative PNG asset without unknown top-level fields
    repo_root = Path(__file__).resolve().parent.parent
    pjson = json.loads((repo_root / "plugins" / "antigravity" / "plugin.json").read_text(encoding="utf-8"))
    allowed_fields = {"name", "description", "logo", "suggestedPrompts", "displayName", "version", "author", "homepage", "repository", "disabled"}
    assert set(pjson.keys()).issubset(allowed_fields)
    assert pjson["logo"] == "assets/logo.png"
    assert (repo_root / "plugins" / "antigravity" / "assets" / "logo.png").is_file()


def test_mcp_stdio_concurrent_snapshot_not_blocked_by_slow_tool(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    monkeypatch.setattr(
        "dual_ai.orchestrator.DualAIOrchestrator.consult",
        lambda self, *a, **kw: (time.sleep(0.35), {"run_id": "r_slow", "response": "done"})[1],
    )
    monkeypatch.setattr(
        "dual_ai.orchestrator.DualAIOrchestrator.build_status_report",
        lambda self, **kw: {"provider_count": 1, "model_count": 1, "providers": [], "roster": []},
    )

    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "dual_ai_consult", "arguments": {"brief": "slow task"}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "dual_ai_app_snapshot", "arguments": {}}},
    ]
    raw_in = "".join(json.dumps(r) + "\n" for r in reqs).encode("utf-8")

    class _FakeStream:
        def __init__(self, buf: bytes) -> None:
            self.buffer = io.BytesIO(buf)

    out_buf = io.BytesIO()

    class _OutStream:
        def __init__(self, b: io.BytesIO) -> None:
            self.buffer = b

    monkeypatch.setattr("sys.stdin", _FakeStream(raw_in))
    monkeypatch.setattr("sys.stdout", _OutStream(out_buf))
    serve_mcp_stdio()

    lines = [json.loads(ln) for ln in out_buf.getvalue().decode("utf-8").splitlines() if ln.strip()]
    ids = [m["id"] for m in lines]
    # Fast snapshot (id=3) MUST finish before slow consult (id=2)!
    assert set(ids) == {1, 2, 3}
    assert ids.index(3) < ids.index(2)


def test_events_concurrent_runs_and_large_timeline(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))

    # 1. Dry-run (persist_history=False) writes zero files
    dry_bus = RunEventBus("dry_01", persist_history=False, emit_hud=False)
    dry_bus.emit("run.started", phase="plan", summary="dry")
    assert not (tmp_path / "history").exists()
    assert not (tmp_path / "events" / "current_run.json").exists()

    # 2. 10 concurrent runs never interleave per-run histories or corrupt current_run.json
    def _worker(idx: int) -> None:
        bus = RunEventBus(f"run_conc_{idx:02d}", persist_history=True, emit_hud=False)
        bus.emit("run.started", phase="plan", summary=f"start {idx}", payload={"leader": "cli", "mode": "consult"})
        time.sleep(0.01)
        bus.emit("phase.route", phase="route", summary=f"route {idx}")
        bus.emit("worker.started", phase="review", node="codex", model="gpt-6.3-astra")
        bus.emit("worker.completed", phase="review", node="codex", model="gpt-6.3-astra")
        bus.emit("run.completed", phase="verify", summary=f"done {idx}")

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    cur = read_current_run()
    assert cur is not None and int(cur["generation"]) == 10
    for i in range(10):
        evs = read_live_events(limit=None, run_id=f"run_conc_{i:02d}")
        assert [e["type"] for e in evs] == ["run.started", "phase.route", "worker.started", "worker.completed", "run.completed"]
        assert all(e["run_id"] == f"run_conc_{i:02d}" for e in evs)

    # 3. Single run > 1000 events stays intact without truncating head/tail
    big_bus = RunEventBus("run_big_1050", persist_history=True, emit_hud=False)
    big_bus.emit("run.started", phase="plan", summary="big start")
    for k in range(2, 1050):
        big_bus.emit("worker.started", phase="review", node="codex", summary=f"step {k}")
    big_bus.emit("run.completed", phase="verify", summary="big end")
    loaded_big = read_live_events(limit=None, run_id="run_big_1050")
    assert len(loaded_big) == 1050
    assert loaded_big[0]["type"] == "run.started"
    assert loaded_big[-1]["type"] == "run.completed"


def test_vault_provider_store_and_security_boundaries(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    save_config({"providers": []})

    class _ProbeHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            auth = self.headers.get("Authorization") or ""
            if auth != "Bearer sk-vault-secret-9876543210":
                self.send_response(401)
                self.end_headers()
                return
            if self.path == "/v1/models":
                body = json.dumps({"data": [{"id": "gpt-6.3-astra"}, {"id": "gpt-6.2-sol"}]}).encode("utf-8")
            elif self.path == "/v1/usage":
                body = json.dumps({"balance": 88.5}).encode("utf-8")
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _ProbeHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/v1"

    try:
        presets = list_presets()
        assert len(presets["presets"]) >= 10

        # 1. Unsaved draft probe works & returns models + latency + balance without leaking secret
        draft = probe_provider(
            {
                "id": "my-relay",
                "kind": "openai_compat",
                "base_url": base,
                "api_key": "sk-vault-secret-9876543210",
                "usage_path": "/v1/usage",
            }
        )
        assert draft["ok"] is True
        assert draft["flagship"] == "gpt-6.3-astra"
        assert draft["balance_usd"] == 88.5
        assert "sk-vault-secret-9876543210" not in json.dumps(draft)

        # 2. Save into OS vault (if supported on this OS, e.g. Windows DPAPI)
        if vault_supported():
            saved = upsert_provider(
                {
                    "id": "my-relay",
                    "kind": "openai_compat",
                    "display_name": "My Relay",
                    "base_url": base,
                    "api_key": "sk-vault-secret-9876543210",
                    "usage_path": "/v1/usage",
                    "wire_api": "chat_completions",
                }
            )
            assert saved["ok"] is True
            assert saved["key_source"] == "vault"
            assert "sk-vault-secret-9876543210" not in json.dumps(saved)

            cfg_raw = (tmp_path / "config.json").read_text(encoding="utf-8")
            assert "sk-vault-secret-9876543210" not in cfg_raw
            assert load_secret("my-relay") == "sk-vault-secret-9876543210"

            pub = list_providers_public()
            assert pub["providers"][0]["has_key"] is True
            assert "sk-vault-secret-9876543210" not in json.dumps(pub)

            # Credential boundary guard: changing base_url without confirm_endpoint_change MUST fail!
            with pytest.raises(SecurityError):
                upsert_provider(
                    {
                        "id": "my-relay",
                        "kind": "openai_compat",
                        "base_url": "https://other-relay.example.com/v1",
                    }
                )

            # Saved provider probe uses vault secret cleanly
            live_probe = probe_provider({"id": "my-relay", "kind": "openai_compat"})
            assert live_probe["ok"] is True and live_probe["balance_usd"] == 88.5

            # Toggle & Delete last provider leaves providers=[] persistently (no auto-resurrection!)
            tog = toggle_provider("my-relay", False)
            assert tog["enabled"] is False
            my_prov = next(p for p in load_config()["providers"] if p.id == "my-relay")
            assert my_prov.enabled is False

            deleted = delete_provider("my-relay")
            assert deleted["remaining_count"] == 0
            assert load_config()["providers"] == []
            assert load_secret("my-relay") is None

        # 3. Corrupted config.json MUST NOT be overwritten
        cfg_file = tmp_path / "config.json"
        cfg_file.write_text("{corrupted_json", encoding="utf-8")
        bad_cfg = load_config(cfg_file)
        assert bad_cfg["corrupted"] is True
        with pytest.raises(ValueError):
            save_config(bad_cfg, cfg_file)
        assert cfg_file.read_text(encoding="utf-8") == "{corrupted_json"
    finally:
        srv.shutdown()
        srv.server_close()


def test_roster_preserves_codex_flagship_and_custom_providers(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))

    codex_models = [
        ModelCapabilities(slug="gpt-6.3-astra", provider_id="codex", family="codex", alias="codex", display_name="GPT-6.3-Astra", tier="flagship", priority=1),
        ModelCapabilities(slug="gpt-6.2-sol", provider_id="codex", family="codex", alias="codex", display_name="GPT-6.2-Sol", tier="fast", priority=2),
        *[
            ModelCapabilities(slug=f"gpt-5.{i}-mini", provider_id="codex", family="codex", alias="codex", display_name=f"gpt-5.{i}-mini", priority=10 + i)
            for i in range(15)
        ],
        ModelCapabilities(slug="gpt-5.2-pro", provider_id="codex", family="codex", alias="codex", display_name="gpt-5.2-pro", priority=99),
    ]

    class _MockAdapter:
        def __init__(self, status: ProviderStatus, prio: int = 10) -> None:
            self._status = status
            self.config = ProviderConfig(id=status.provider_id, kind=status.kind, priority=prio)

        def check_status(self) -> ProviderStatus:
            return self._status

    adapters = {
        "codex": _MockAdapter(
            ProviderStatus(
                provider_id="codex",
                kind="codex_cli",
                display_name="Codex CLI",
                available=True,
                auth_mode="custom_gateway",
                flagship="gpt-6.3-astra",
                fast="gpt-6.2-sol",
                models=codex_models,
            ),
            prio=10,
        ),
        "openrouter": _MockAdapter(
            ProviderStatus(
                provider_id="openrouter",
                kind="openai_compat",
                display_name="OpenRouter",
                available=True,
                auth_mode="vault",
                flagship="deepseek-r1",
                models=[
                    ModelCapabilities(slug="deepseek-r1", provider_id="openrouter", family="custom", alias="openrouter", display_name="DeepSeek R1", priority=1)
                ],
            ),
            prio=30,
        ),
    }

    orch = DualAIOrchestrator({"hud": {"enabled": False}, "providers": []}, adapters=adapters)  # type: ignore[arg-type]
    report = orch.build_status_report(leader="mcp")
    roster = {entry["id"]: entry for entry in report["roster"]}
    # MUST show flagship GPT-6.3-Astra, NEVER overwritten by trailing gpt-5.2-pro!
    assert roster["codex"]["model"] == "gpt-6.3-astra"
    assert roster["codex"]["display_name"] == "GPT-6.3-Astra"
    # Custom provider beyond 6 core slots MUST be preserved in roster!
    assert "openrouter" in roster
    assert roster["openrouter"]["display_name"] == "DeepSeek R1"


def test_mcp_app_dispatch_defaults_allow_paid_false_and_cli_provider_exit_codes(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    save_config({"providers": []})

    captured: list[bool] = []
    monkeypatch.setattr(
        "dual_ai.orchestrator.DualAIOrchestrator.consult",
        lambda self, *a, **kw: (captured.append(bool(self.config.get("allow_paid_fallback", False))), {"run_id": "r1"})[1],
    )
    resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": "dual_ai_app_dispatch", "arguments": {"brief": "hello"}},
        }
    )
    assert resp["result"]["structuredContent"]["ok"] is True
    assert resp["result"]["structuredContent"]["run_id"]
    time.sleep(0.1)
    assert captured == [False]

    # App presets & error reporting in structuredContent
    presets_resp = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "dual_ai_app_presets", "arguments": {}}}
    )
    assert len(presets_resp["result"]["structuredContent"]["presets"]) >= 10

    bad_save = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "dual_ai_app_save_provider",
                "arguments": {"id": "../evil", "kind": "openai_compat", "base_url": "https://api.openai.com/v1", "api_key": "sk-secret12345678901234567890"},
            },
        }
    )
    assert bad_save["result"]["isError"] is True
    assert bad_save["result"]["structuredContent"]["ok"] is False
    assert "sk-secret12345678901234567890" not in json.dumps(bad_save)

    # CLI provider handler returns non-zero on invalid input
    from dual_ai.cli import _handle_provider
    assert _handle_provider(["delete", "nonexistent"]) == 1


def test_codex_final_security_invariants(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))

    # 1. Unavailable OS vault MUST refuse saving secrets (zero plaintext fallback!)
    monkeypatch.setattr("dual_ai.vault.vault_backend_name", lambda: "unavailable")
    from dual_ai.vault import save_secret
    with pytest.raises(SecurityError):
        save_secret("my-relay", "sk-never-plaintext-fallback-123456")
    assert not (tmp_path / "vault").exists()

    # 2. Older run completing/emitting AFTER newer run started MUST NOT overwrite current_run.json or live.jsonl
    bus_old = RunEventBus("run_old_01", persist_history=True, emit_hud=False)
    bus_old.emit("run.started", phase="plan", summary="old start")
    bus_new = RunEventBus("run_new_02", persist_history=True, emit_hud=False)
    bus_new.emit("run.started", phase="plan", summary="new start")

    # Old run finishes later
    bus_old.emit("run.completed", phase="verify", summary="old finished late")
    cur = read_current_run()
    assert cur is not None
    assert cur["run_id"] == "run_new_02"
    assert cur["status"] == "running"
    live_evs = read_live_events(limit=None)
    assert all(e["run_id"] == "run_new_02" for e in live_evs)

    # 3. Revision conflict & secret scrubbing on upsert failure
    save_config({"providers": []})
    payload = {
        "id": "r-conflict",
        "kind": "openai_compat",
        "base_url": "https://api.openai.com/v1",
        "api_key": "sk-secret-value-never-returned-98765",
        "expected_revision": 999,
    }
    with pytest.raises(ValueError) as exc_info:
        upsert_provider(payload)
    assert payload["api_key"] == ""
    assert "sk-secret-value" not in str(exc_info.value)


def test_mcp_stale_status_cache_does_not_deadlock(monkeypatch, tmp_path: Path):
    import dual_ai.mcp_server as mcp_mod

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    save_config({"providers": []})
    cfg_rev = int(load_config().get("revision") or 0)

    # Seed an expired (>45s) cache entry to exercise the stale non-blocking branch
    stale_payload = {
        "leader": "mcp",
        "revision": cfg_rev,
        "provider_count": 1,
        "model_count": 1,
        "providers": [],
        "roster": [{"id": "codex", "model": "stale-model"}],
        "notices": [],
    }
    fresh_payload = {
        "leader": "mcp",
        "revision": cfg_rev,
        "provider_count": 1,
        "model_count": 2,
        "providers": [],
        "roster": [{"id": "codex", "model": "gpt-6.3-astra"}],
        "notices": [],
    }

    def _slow_status(self, *, leader: str = "cli"):
        time.sleep(0.25)
        return dict(fresh_payload)

    monkeypatch.setattr("dual_ai.orchestrator.DualAIOrchestrator.build_status_report", _slow_status)

    with mcp_mod._STATUS_CACHE_LOCK:
        mcp_mod._STATUS_CACHE["data"] = stale_payload
        mcp_mod._STATUS_CACHE["ts"] = time.monotonic() - 120.0
        mcp_mod._STATUS_CACHE["revision"] = cfg_rev
        mcp_mod._STATUS_CACHE["refreshing"] = False

    assert mcp_mod._is_fast_lane({"method": "tools/call", "params": {"name": "dual_ai_open_swarm"}}) is True
    assert mcp_mod._is_fast_lane({"method": "tools/call", "params": {"name": "dual_ai_hud"}}) is True

    t0 = time.monotonic()
    resp_open = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 101, "method": "tools/call", "params": {"name": "dual_ai_open_swarm", "arguments": {}}}
    )
    resp_snap = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 102, "method": "tools/call", "params": {"name": "dual_ai_app_snapshot", "arguments": {}}}
    )
    elapsed = time.monotonic() - t0
    assert elapsed < 0.2, f"Expected immediate non-blocking return, took {elapsed:.3f}s"
    assert resp_open["result"]["isError"] is False
    assert resp_open["result"]["structuredContent"]["status"]["roster"][0]["model"] == "stale-model"
    assert resp_snap["result"]["structuredContent"]["status"]["roster"][0]["model"] == "stale-model"

    # Wait for background refresh thread to finish and populate fresh cache
    deadline = time.monotonic() + 2.0
    updated_model = ""
    while time.monotonic() < deadline:
        time.sleep(0.05)
        snap2 = handle_mcp_request(
            {"jsonrpc": "2.0", "id": 103, "method": "tools/call", "params": {"name": "dual_ai_app_snapshot", "arguments": {}}}
        )
        updated_model = snap2["result"]["structuredContent"]["status"]["roster"][0]["model"]
        if updated_model == "gpt-6.3-astra":
            break
    assert updated_model == "gpt-6.3-astra"
    mcp_mod._invalidate_status_cache()


def test_cli_outputs_valid_utf8_json_without_pythonutf8_env(tmp_path: Path):
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env["DUAL_AI_HOME"] = str(tmp_path)
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "dual_ai", "provider", "presets"],
        capture_output=True,
        env=env,
        timeout=15,
        check=True,
    )
    # Must decode cleanly as strict UTF-8 even under Windows default CP936/GBK locale
    text = proc.stdout.decode("utf-8")
    assert "\ufffd" not in text
    data = json.loads(text)
    names = {p["preset_id"]: p["label"] for p in data["presets"]}
    assert names["zhipu"] == "智谱 GLM"
    assert names["qwen"] == "通义千问 Qwen"
    assert names["ollama"] == "Ollama 本地"
    assert names["custom-openai"] == "自定义 OpenAI 中转"


def test_emit_session_event_chains_with_consult_and_mcp(monkeypatch, tmp_path: Path):
    import dual_ai.mcp_server as mcp_mod

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    save_config({"providers": [], "hud": {"enabled": False}})
    mcp_mod._invalidate_status_cache()

    # 1. Instant frame-1 telemetry via dual_ai_emit_event
    start_resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 201,
            "method": "tools/call",
            "params": {
                "name": "dual_ai_emit_event",
                "arguments": {
                    "action": "start",
                    "brief": "诊断星图同步问题",
                    "leader": "antigravity",
                    "node": "gemini-neon",
                    "summary": "负责人开始分析问题",
                },
            },
        }
    )
    sc = start_resp["result"]["structuredContent"]
    assert sc["ok"] is True
    run_id = sc["run_id"]
    cur = read_current_run()
    assert cur is not None and cur["run_id"] == run_id and cur["status"] == "running"

    # 2. Chain external worker execution on same run_id; run stays running until explicit complete!
    monkeypatch.setattr(
        "dual_ai.orchestrator.DualAIOrchestrator.check_all_status",
        lambda self, provider_filter=None: [
            ProviderStatus(
                provider_id="codex",
                kind="codex_cli",
                display_name="Codex CLI",
                available=True,
                auth_mode="oauth",
                flagship="gpt-6.3-astra",
                models=[
                    ModelCapabilities(
                        slug="gpt-6.3-astra",
                        provider_id="codex",
                        family="codex",
                        alias="codex",
                        display_name="GPT-6.3-Astra",
                        tier="flagship",
                        priority=1,
                        auto_efforts=("low", "medium", "high", "xhigh"),
                    )
                ],
            )
        ],
    )

    class _DummyWorker:
        def __init__(self) -> None:
            self.config = ProviderConfig(id="codex", kind="codex_cli", family="codex")

        def invoke(self, prompt, *, model, effort, timeout_sec=180):
            return (model, "独立复核意见：补丁通过边界测试。")

    orch = DualAIOrchestrator(load_config(), adapters={"codex": _DummyWorker()})  # type: ignore[dict-item]
    res = orch.consult("复核补丁", mode="review", leader="antigravity", run_id=run_id, emit_hud=False)
    assert res["run_id"] == run_id
    assert res.get("error") is None
    assert res["selected"] == "codex"
    cur_mid = read_current_run()
    assert cur_mid is not None and cur_mid["status"] == "running"

    # 3. Complete run cleanly
    done_resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 202,
            "method": "tools/call",
            "params": {
                "name": "dual_ai_emit_event",
                "arguments": {"action": "complete", "run_id": run_id, "summary": "已完成修复"},
            },
        }
    )
    assert done_resp["result"]["structuredContent"]["ok"] is True
    cur_end = read_current_run()
    assert cur_end is not None and cur_end["status"] == "completed"
    from dual_ai.events import load_run_events

    evs = load_run_events(run_id)
    assert [e["seq"] for e in evs] == list(range(1, len(evs) + 1))
    assert evs[0]["type"] == "run.started"
    assert evs[-1]["type"] == "run.completed"


def test_run_metrics_reroute_and_error_counts(monkeypatch, tmp_path: Path):
    from dual_ai.events import compute_run_metrics, list_run_history

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    save_config({"providers": [], "hud": {"enabled": False}})

    # Run 1: worker.failed followed by fallback worker.started -> 1 reroute, 0 errors
    b1 = RunEventBus("run_reroute_01", persist_history=True, emit_hud=False)
    b1.emit("run.started", phase="plan", summary="start 1", payload={"brief": "b1", "mode": "review", "leader": "cli"})
    b1.emit("worker.started", phase="review", node="opus", summary="try 1")
    b1.emit("worker.failed", phase="review", node="opus", summary="429 rate limit")
    b1.emit("worker.started", phase="review", node="codex", summary="fallback try 2")
    b1.emit("worker.completed", phase="verify", node="codex", summary="done 2")
    b1.emit("run.completed", phase="verify", summary="ok")

    # Run 2: terminal worker.failed with NO subsequent fallback -> 0 reroutes, 1 error
    b2 = RunEventBus("run_err_02", persist_history=True, emit_hud=False)
    b2.emit("run.started", phase="plan", summary="start 2", payload={"brief": "b2", "mode": "review", "leader": "cli"})
    b2.emit("worker.started", phase="review", node="opus", summary="try 1")
    b2.emit("worker.failed", phase="review", node="opus", summary="offline")
    b2.emit("run.error", phase="verify", summary="all failed")

    hist = list_run_history(limit=20)
    by_id = {h["run_id"]: h for h in hist}
    assert by_id["run_reroute_01"]["reroutes"] == 1
    assert by_id["run_reroute_01"]["status"] == "completed"
    assert by_id["run_err_02"]["reroutes"] == 0
    assert by_id["run_err_02"]["status"] == "error"

    metrics = compute_run_metrics(hist)
    assert metrics["requests"] == 2
    assert metrics["reroutes"] == 1
    assert metrics["errors"] == 1
    assert metrics["last_error_run_id"] == "run_err_02"

    snap_resp = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 301, "method": "tools/call", "params": {"name": "dual_ai_app_snapshot", "arguments": {}}}
    )
    sc = snap_resp["result"]["structuredContent"]
    assert sc["metrics"]["requests"] == 2
    assert sc["metrics"]["reroutes"] == 1
    assert sc["metrics"]["errors"] == 1


def test_three_liquid_glass_html_targets_clean_and_safe():
    root = Path(__file__).resolve().parent.parent
    targets = [
        root / "src" / "dual_ai" / "hud" / "static" / "mcp_app.html",
        root / "desktop" / "dist" / "index.html",
        root / "src" / "dual_ai" / "hud" / "static" / "index.html",
    ]
    for path in targets:
        html = path.read_text(encoding="utf-8")
        assert "\ufffd" not in html
        assert 'data-theme="dark"' in html
        assert "backdrop-filter" in html
        assert "等待请求" in html
        assert "还没有请求" in html
        assert "Agent 收到的错误" in html
        assert "innerHTML" not in html
        assert "账号打码" not in html
        assert "SIMULATION" not in html





