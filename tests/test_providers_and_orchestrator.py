"""HTTP relay adapter tests (mock local server) and Orchestrator consult/debate/swarm tests."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from typing import Any

from dual_ai.orchestrator import DualAIOrchestrator
from dual_ai.providers.anthropic_compat import AnthropicCompatAdapter
from dual_ai.providers.base import ProviderAdapter
from dual_ai.providers.gemini_api import GeminiAPIAdapter
from dual_ai.providers.openai_compat import OpenAICompatAdapter
from dual_ai.types import ModelCapabilities, ProviderConfig, ProviderStatus


class _MockRelayHandler(BaseHTTPRequestHandler):
    received_headers: list[dict[str, str]] = []
    received_paths: list[str] = []

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _reply(self, status: int, body: dict[str, Any]) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        self.received_paths.append(self.path)
        self.received_headers.append(dict(self.headers))
        if self.path == "/v1/models":
            self._reply(200, {"data": [{"id": "gpt-6.3-astra"}, {"id": "gpt-6.2-sol"}]})
        elif self.path == "/v1beta/models":
            self._reply(200, {"models": [{"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"]}]})
        else:
            self._reply(404, {"error": "not_found"})

    def do_POST(self) -> None:
        self.received_paths.append(self.path)
        self.received_headers.append(dict(self.headers))
        length = int(self.headers.get("Content-Length") or "0")
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        if self.path == "/v1/chat/completions":
            self._reply(200, {"model": body["model"], "choices": [{"message": {"content": f"openai:{body['model']}"}}]})
        elif self.path == "/v1/responses":
            self._reply(200, {"model": body["model"], "output_text": f"resp:{body['model']}"})
        elif self.path == "/v1/messages":
            self._reply(200, {"model": body["model"], "content": [{"type": "text", "text": f"anth:{body['model']}"}]})
        elif self.path.startswith("/v1beta/models/"):
            self._reply(200, {"candidates": [{"content": {"parts": [{"text": "gemini-ok"}]}}]})
        else:
            self._reply(404, {"error": "not_found"})


def _start_mock_server():
    _MockRelayHandler.received_headers = []
    _MockRelayHandler.received_paths = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockRelayHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_http_relay_adapters_end_to_end(monkeypatch, tmp_path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    monkeypatch.setenv("TEST_OAI_KEY", "k-oai")
    monkeypatch.setenv("TEST_ANT_KEY", "k-ant")
    monkeypatch.setenv("TEST_GEM_KEY", "k-gem")
    srv, base = _start_mock_server()
    try:
        # 1. OpenAI chat_completions + dynamic /v1/models discovery
        oai = OpenAICompatAdapter(
            ProviderConfig(id="relay1", kind="openai_compat", base_url=base, api_key_env="TEST_OAI_KEY", wire_api="chat_completions")
        )
        st = oai.check_status()
        assert st.available and st.flagship == "gpt-6.3-astra"
        m, txt = oai.invoke("hello", model=st.flagship, effort="high")
        assert m == "gpt-6.3-astra" and txt == "openai:gpt-6.3-astra"

        # 2. OpenAI responses wire API
        oai_resp = OpenAICompatAdapter(
            ProviderConfig(id="relay2", kind="openai_compat", base_url=base, api_key_env="TEST_OAI_KEY", wire_api="responses")
        )
        m2, txt2 = oai_resp.invoke("hello", model="gpt-6.3-astra", effort="xhigh")
        assert txt2 == "resp:gpt-6.3-astra"

        # 3. Anthropic messages API
        ant = AnthropicCompatAdapter(
            ProviderConfig(id="anth1", kind="anthropic_compat", base_url=base, api_key_env="TEST_ANT_KEY", default_model="claude-opus-5-5")
        )
        m3, txt3 = ant.invoke("hello", model="claude-opus-5-5", effort="high")
        assert txt3 == "anth:claude-opus-5-5"

        # 4. Gemini REST API strictly uses x-goog-api-key header (never query param!)
        gem = GeminiAPIAdapter(
            ProviderConfig(id="gem1", kind="gemini_api", base_url=base, api_key_env="TEST_GEM_KEY")
        )
        gst = gem.check_status()
        assert gst.available and gst.flagship == "gemini-2.5-pro"
        m4, txt4 = gem.invoke("hello", model="gemini-2.5-pro", effort="medium")
        assert txt4 == "gemini-ok"
        assert all("key=" not in p for p in _MockRelayHandler.received_paths)
        assert any(h.get("x-goog-api-key") == "k-gem" for h in _MockRelayHandler.received_headers)
    finally:
        srv.shutdown()
        srv.server_close()


class _FakeAdapter(ProviderAdapter):
    def __init__(self, pid: str, alias: str, family: str, slug: str) -> None:
        super().__init__(ProviderConfig(id=pid, kind="openai_compat", family=family))
        self._alias = alias
        self._family = family
        self._slug = slug
        self.calls: list[tuple[str, str]] = []

    def check_status(self) -> ProviderStatus:
        cap = ModelCapabilities(
            slug=self._slug,
            provider_id=self.provider_id,
            family=self._family,
            alias=self._alias,
            display_name=self._slug,
            priority=10,
            auto_efforts=("low", "medium", "high", "xhigh"),
        )
        return ProviderStatus(
            provider_id=self.provider_id,
            kind="openai_compat",
            available=True,
            auth_mode="oauth",
            models=[cap],
            flagship=self._slug,
            fast=self._slug,
        )

    def invoke(self, prompt: str, *, model: str, effort: str | None = None, timeout_sec: int | None = None) -> tuple[str, str]:
        self.calls.append((model, effort or ""))
        return model, f"[{self._alias}:{model}:{effort}] ok"


def test_orchestrator_consult_debate_and_swarm(monkeypatch, tmp_path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    adapters = {
        "codex": _FakeAdapter("codex", "codex", "codex", "gpt-6.3-astra"),
        "neon": _FakeAdapter("neon", "neon", "gemini", "gemini-4-neon-high"),
        "opus": _FakeAdapter("opus", "opus", "claude", "claude-opus-5-5-high"),
    }
    orch = DualAIOrchestrator({"hud": {"enabled": False}, "providers": []}, adapters=adapters)

    # Consult
    res = orch.consult("实现一个队列", mode="build", leader="cli", emit_hud=False)
    assert res["selected"] == "codex"
    assert res["model"] == "gpt-6.3-astra"
    assert res["effort"] == "medium"

    # Blind parallel debate across 3 distinct families
    deb = orch.debate("选型 PostgreSQL 还是 SQLite", leader="cli", emit_hud=False)
    assert len(deb["results"]) == 3
    assert {r["alias"] for r in deb["results"]} == {"codex", "neon", "opus"}

    # 4-stage Swarm pipeline (adjacent stages use distinct models!)
    sw = orch.swarm("给登录接口增加限流", leader="cli", emit_hud=False)
    assert len(sw["stages"]) == 4
    stage_aliases = [s["alias"] for s in sw["stages"]]
    for prev, nxt in zip(stage_aliases, stage_aliases[1:]):
        assert prev != nxt


def test_unbound_remote_http_relay_blocked_with_zero_requests(monkeypatch, tmp_path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    monkeypatch.setenv("TEST_REMOTE_KEY", "k-remote")
    called = []
    monkeypatch.setattr("dual_ai.providers.openai_compat.safe_http_json", lambda *a, **kw: called.append(a))
    oai = OpenAICompatAdapter(
        ProviderConfig(
            id="remote-relay",
            kind="openai_compat",
            base_url="https://remote.example.com/v1",
            api_key_env="TEST_REMOTE_KEY",
        )
    )
    st = oai.check_status()
    assert st.available is False
    assert "尚未完成安全绑定" in (st.error or "")
    assert called == []


def test_swarm_stage_failure_returns_error_and_emits_run_error(monkeypatch, tmp_path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))

    class _FailingSecond(_FakeAdapter):
        def invoke(self, prompt: str, *, model: str, effort: str | None = None, timeout_sec: int | None = None):
            raise RuntimeError("boom at stage 2")

    adapters = {
        "codex": _FailingSecond("codex", "codex", "codex", "gpt-6.3-astra"),
        "carbon": _FakeAdapter("carbon", "carbon", "gemini", "gemini-4-carbon-high"),
    }
    orch = DualAIOrchestrator({"hud": {"enabled": False}, "providers": []}, adapters=adapters)
    sw = orch.swarm("实现高可用限流", leader="cli", emit_hud=False)
    assert sw.get("error")
    assert sw["failed_stage"]["phase"] == "route"
    hist_files = list((tmp_path / "history").glob("swarm_*.jsonl"))
    assert hist_files
    last_ev = json.loads(hist_files[0].read_text(encoding="utf-8").splitlines()[-1])
    assert last_ev["type"] == "run.error"
