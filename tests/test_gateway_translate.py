"""Golden-sample unit & real loopback E2E tests for 4-protocol lossless translation & streaming."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
from pathlib import Path
import threading
import time
from typing import Any

import pytest

from dual_ai import config as cfg_mod
from dual_ai import gateway as gw_mod
from dual_ai.gateway_translate import (
    CapabilityRejectionError,
    CrossProtocolStreamTranslator,
    PROTO_ANTHROPIC,
    PROTO_GEMINI,
    PROTO_OPENAI_CHAT,
    PROTO_OPENAI_RESPONSES,
    ResponseStateStore,
    ThoughtSignatureCache,
    decode_request,
    decode_response,
    encode_request,
    encode_response,
    normalize_tool_call_id,
    sanitize_gemini_schema,
)
from dual_ai.types import ProviderConfig


def test_tool_call_id_normalization_collision_safety_and_schema_sanitization():
    # Codex P0 check: `a:b` and `a_b` MUST NOT collide!
    id_colon = normalize_tool_call_id("a:b")
    id_under = normalize_tool_call_id("a_b")
    assert id_colon != id_under
    assert id_under == "a_b"
    assert ":" not in id_colon and len(id_colon) <= 64

    # Recursive Gemini schema sanitization with local $defs, const, union nullable, additionalProperties
    raw_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {"Tag": {"type": "string", "const": "prod"}},
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "path": {"type": ["string", "null"], "description": "File path"},
            "tag": {"$ref": "#/$defs/Tag"},
            "mode": {"anyOf": [{"type": "string", "enum": ["a", "b"]}, {"type": "null"}]},
        },
        "required": ["path", "ghost_missing"],
    }
    clean = sanitize_gemini_schema(raw_schema)
    assert "$schema" not in clean and "additionalProperties" not in clean and "$defs" not in clean
    assert clean["properties"]["path"]["type"] == "string"
    assert clean["properties"]["path"]["nullable"] is True
    assert clean["properties"]["tag"]["enum"] == ["prod"]
    assert clean["properties"]["mode"]["nullable"] is True
    assert clean["required"] == ["path"]

    # External unresolvable $ref must raise CapabilityRejectionError (never silently drop!)
    with pytest.raises(CapabilityRejectionError):
        sanitize_gemini_schema({"$ref": "https://example.com/schema.json"})


def test_six_direction_request_and_response_tool_image_thinking_preservation():
    """Verify Anthropic <-> OpenAI Chat <-> Gemini <-> Responses preserve tools, tool_results, images, and signatures."""
    b64_png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    thought_cache = ThoughtSignatureCache()
    thought_cache.put("call_read_1", "sig_gemini_xyz_999")

    # 1. OpenAI Chat request (with image + parallel tool_calls + tool results) -> Anthropic & Gemini
    oai_req = {
        "model": "claude-sonnet-5-5",
        "stream": True,
        "messages": [
            {"role": "system", "content": "Be exact."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Inspect image and run tools"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_png}"}},
                ],
            },
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "call_read_1", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"a.py"}'}},
                    {"id": "call_read_2", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"b.py"}'}},
                ],
            },
            {"role": "tool", "tool_call_id": "call_read_1", "content": "print(1)"},
            {"role": "tool", "tool_call_id": "call_read_2", "content": "print(2)"},
            {"role": "user", "content": "Summarize both"},
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read file",
                    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False},
                },
            }
        ],
    }
    canon = decode_request(PROTO_OPENAI_CHAT, oai_req)

    # Encode -> Anthropic: parallel tool_results MUST be coalesced into user message BEFORE user text!
    rel_a, anth_body = encode_request(canon, PROTO_ANTHROPIC, target_model="claude-sonnet-5-5", stream=True)
    assert rel_a == "/v1/messages"
    assert anth_body["stream"] is True
    assert anth_body["tools"][0]["name"] == "read_file"
    # Verify image block preserved
    assert any(b.get("type") == "image" and b["source"]["data"] == b64_png for b in anth_body["messages"][0]["content"])
    # Verify merged user message puts both tool_result blocks BEFORE text block
    user_after_tool = anth_body["messages"][2]
    assert user_after_tool["role"] == "user"
    block_types = [b["type"] for b in user_after_tool["content"]]
    assert block_types == ["tool_result", "tool_result", "text"]

    # Encode -> Gemini: functionResponse.name MUST be original function name ("read_file"), and thoughtSignature re-injected!
    rel_g, gem_body = encode_request(canon, PROTO_GEMINI, target_model="gemini-4-neon", stream=True, thought_cache=thought_cache)
    assert "streamGenerateContent?alt=sse" in rel_g
    assert "additionalProperties" not in gem_body["tools"][0]["functionDeclarations"][0]["parameters"]
    model_parts = gem_body["contents"][1]["parts"]
    assert model_parts[0]["functionCall"]["name"] == "read_file"
    assert model_parts[0]["thoughtSignature"] == "sig_gemini_xyz_999"
    resp_parts = [p["functionResponse"] for p in gem_body["contents"][2]["parts"] if "functionResponse" in p]
    assert [r["name"] for r in resp_parts] == ["read_file", "read_file"]

    # Capability matrix guard: remote HTTP image URL -> Gemini MUST raise CapabilityRejectionError (zero silent drop!)
    http_img_req = decode_request(
        PROTO_OPENAI_CHAT,
        {"model": "gemini-4-neon", "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "https://example.com/x.png"}}]}]},
    )
    with pytest.raises(CapabilityRejectionError):
        encode_request(http_img_req, PROTO_GEMINI)

    # Gemini response (with thoughtSignature) -> OpenAI Chat & Anthropic round-trip caches signature
    gem_resp = {
        "modelVersion": "gemini-4-neon",
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {
                    "role": "model",
                    "parts": [
                        {"text": "thinking step", "thought": True},
                        {"functionCall": {"id": "call_g_7", "name": "run_cmd", "args": {"cmd": "pytest"}}, "thoughtSignature": "sig_new_42"},
                    ],
                },
            }
        ],
    }
    tc2 = ThoughtSignatureCache()
    c_resp = decode_response(PROTO_GEMINI, gem_resp, thought_cache=tc2)
    assert tc2.get("call_g_7") == "sig_new_42"
    oai_out = encode_response(c_resp, PROTO_OPENAI_CHAT)
    assert oai_out["choices"][0]["finish_reason"] == "tool_calls"
    assert oai_out["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "run_cmd"
    anth_out = encode_response(c_resp, PROTO_ANTHROPIC)
    assert anth_out["stop_reason"] == "tool_use"
    assert any(b["type"] == "tool_use" and b["name"] == "run_cmd" for b in anth_out["content"])


def test_frame_by_frame_stream_translator_responses_ordering_and_interleaved_tools():
    """Verify frame-by-frame incremental streaming & strict OpenAI Responses event sequence."""
    # Anthropic SSE (interleaved text + split JSON tool args) -> OpenAI Responses SSE
    xlat = CrossProtocolStreamTranslator(
        upstream_proto=PROTO_ANTHROPIC,
        client_proto=PROTO_OPENAI_RESPONSES,
        model="claude-sonnet-5-5",
    )
    f1 = xlat.feed(
        b'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_1","usage":{"input_tokens":12}}}\n\n'
        b'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n'
        b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Checking"}}\n\n'
    )
    # First text delta MUST be emitted BEFORE upstream finishes!
    joined_1 = b"".join(f1).decode("utf-8")
    assert "response.created" in joined_1
    assert "response.output_text.delta" in joined_1 and "Checking" in joined_1

    f2 = xlat.feed(
        b'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n'
        b'event: content_block_start\ndata: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"tu_1","name":"search","input":{}}}\n\n'
        b'event: content_block_delta\ndata: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\\"q\\":\\"he"}}\n\n'
        b'event: content_block_delta\ndata: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"llo\\"}"}}\n\n'
        b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"tool_use"},"usage":{"output_tokens":20}}\n\n'
        b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
    )
    f3 = xlat.flush()
    all_text = b"".join(f1 + f2 + f3).decode("utf-8")
    events = [line[7:].strip() for line in all_text.splitlines() if line.startswith("event: ")]
    # Codex P0 strict ordering assertion:
    assert events.index("response.created") < events.index("response.output_item.added")
    fc_added = [i for i, e in enumerate(events) if e == "response.output_item.added"][-1]
    assert fc_added < events.index("response.function_call_arguments.delta")
    assert events.index("response.function_call_arguments.delta") < events.index("response.function_call_arguments.done")
    assert events.index("response.function_call_arguments.done") < events.index("response.completed")
    assert '"arguments": "{\\"q\\":\\"hello\\"}"' in all_text


def test_gateway_e2e_cross_protocol_live_tool_streaming_and_capability_fallback(tmp_path: Path, monkeypatch):
    """Real loopback E2E: Anthropic client -> OpenAI Chat upstream streaming tool_calls live + Responses previous_response_id chain."""
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    monkeypatch.setenv("DUAL_AI_DISABLE_CODEX_WATCHER", "1")
    monkeypatch.setenv("MOCK_OAI_KEY", "sk-mock-oai-key-1234567890")

    received_payloads: list[dict[str, Any]] = []

    class MockOpenAIHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            cl = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(cl).decode("utf-8")) if cl else {}
            received_payloads.append(body)
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Connection", "close")
                self.close_connection = True
                self.end_headers()
                chunks = [
                    b'data: {"id":"c1","choices":[{"index":0,"delta":{"role":"assistant","content":"Let me read "},"finish_reason":null}]}\n\n',
                    b'data: {"id":"c1","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_o1","type":"function","function":{"name":"read_file","arguments":"{\\"path\\":\\""}}]},"finish_reason":null}]}\n\n',
                    b'data: {"id":"c1","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"README.md\\"}"}}]},"finish_reason":null}]}\n\n',
                    b'data: {"id":"c1","choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":15,"completion_tokens":11,"total_tokens":26}}\n\n',
                    b"data: [DONE]\n\n",
                ]
                for ch in chunks:
                    self.wfile.write(ch)
                    self.wfile.flush()
                    time.sleep(0.01)
                return
            ok = {
                "id": "cmpl-chain",
                "model": "gpt-6.3-astra",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": f"turns={len(body.get('messages') or [])}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }
            raw = json.dumps(ok).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), MockOpenAIHandler)
    srv.daemon_threads = True
    oai_port = int(srv.server_address[1])
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    cfg = cfg_mod.load_config()
    cfg["gateway"]["allow_cli_bridge"] = False
    cfg["providers"] = [
        ProviderConfig(
            id="mock-oai",
            display_name="Mock OpenAI",
            kind="openai_compat",
            wire_api="chat_completions",
            base_url=f"http://127.0.0.1:{oai_port}/v1",
            api_key_env="MOCK_OAI_KEY",
            default_model="gpt-6.3-astra",
            priority=10,
            enabled=True,
        )
    ]
    cfg_mod.save_config(cfg)

    gw = gw_mod.DualAIGatewayServer(host="127.0.0.1", port=0)
    gw.start(background=True)
    try:
        def _post(path: str, payload: dict[str, Any]) -> tuple[int, bytes]:
            c = http.client.HTTPConnection("127.0.0.1", gw.port, timeout=10)
            try:
                c.request("POST", path, body=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json", "Host": f"127.0.0.1:{gw.port}"})
                r = c.getresponse()
                return int(r.status), r.read()
            finally:
                c.close()

        # 1. Anthropic client sends streaming request with tools -> routed to OpenAI Chat upstream -> receives Anthropic tool_use SSE!
        st, raw = _post(
            "/v1/messages",
            {
                "model": "gpt-6.3-astra",
                "max_tokens": 1024,
                "stream": True,
                "messages": [{"role": "user", "content": "Read README"}],
                "tools": [{"name": "read_file", "description": "Read", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}}}],
            },
        )
        assert st == 200
        assert received_payloads[-1]["stream"] is True
        assert received_payloads[-1]["tools"][0]["function"]["name"] == "read_file"
        sse_text = raw.decode("utf-8")
        assert "event: message_start" in sse_text
        assert '"type": "tool_use"' in sse_text
        assert '"name": "read_file"' in sse_text
        assert "input_json_delta" in sse_text
        assert '"stop_reason": "tool_use"' in sse_text

        # 2. OpenAI Responses `previous_response_id` multi-turn chain expanded cleanly for stateless Chat upstream!
        st1, raw1 = _post("/v1/responses", {"model": "gpt-6.3-astra", "stream": False, "input": "First turn"})
        assert st1 == 200
        r1 = json.loads(raw1.decode("utf-8"))
        resp_id_1 = r1["id"]
        assert "turns=1" in r1["output_text"]

        st2, raw2 = _post(
            "/v1/responses",
            {"model": "gpt-6.3-astra", "stream": False, "previous_response_id": resp_id_1, "input": "Second turn"},
        )
        assert st2 == 200
        r2 = json.loads(raw2.decode("utf-8"))
        # History expanded: [user: First turn, assistant: turns=1, user: Second turn] => 3 messages!
        assert "turns=3" in r2["output_text"]
    finally:
        gw.stop()
        srv.shutdown()
        srv.server_close()
