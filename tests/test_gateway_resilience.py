"""Unit and live loopback E2E tests for P0 Gateway Resilience features."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
from pathlib import Path
import threading
import time
from typing import Any

from dual_ai import config as cfg_mod
from dual_ai import gateway as gw_mod
from dual_ai.gateway_resilience import (
    CandidateCooldownBook,
    StreamSecretRedactor,
    classify_http_400_retryable,
    derive_channel_prompt_cache_key,
    detect_retryable_sse_error,
    estimate_anthropic_input_tokens,
    extract_client_cache_affinity,
    has_meaningful_sse_payload,
    is_official_openai_base_url,
    maybe_downgrade_max_completion_tokens,
    parse_retry_after_seconds,
)
from dual_ai.types import ProviderConfig


def _dummy_cand(pid: str, model: str) -> Any:
    return gw_mod.GatewayCandidate(
        provider=ProviderConfig(
            id=pid,
            display_name=pid,
            kind="openai_compat",
            base_url="http://127.0.0.1:9999/v1",
            default_model=model,
        ),
        model=model,
        node_id=pid,
        display_name=pid,
        reason="test",
        score=100,
        is_cli=False,
    )


def test_cooldown_book_tiered_durations_recovery_and_anti_deadlock():
    book = CandidateCooldownBook()
    c1 = _dummy_cand("relay-a", "gpt-5")
    c2 = _dummy_cand("relay-b", "gpt-5")
    c3 = _dummy_cand("relay-a", "gpt-4o")

    # 401 cools down provider-wide (both models on relay-a) for 180s
    d_auth = book.record_failure("relay-a", "gpt-5", status=401, now=100.0)
    assert d_auth == 180.0
    assert book.get_active_cooldown("relay-a", "gpt-5", now=200.0) is not None
    assert book.get_active_cooldown("relay-a", "gpt-4o", now=200.0) is not None

    # Ready candidate c2 is preferred; c1 & c3 are skipped while cooling
    ready, skipped = book.select_candidates([c1, c2, c3], now=200.0)
    assert [c.provider.id for c in ready] == ["relay-b"]
    assert len(skipped) == 2

    # 429 respects Retry-After seconds (clamped) and exponential backoff without header
    d_ra = book.record_failure("relay-b", "gpt-5", status=429, retry_after_header="42", now=205.0)
    assert d_ra == 42.0

    # Anti-deadlock: when EVERY candidate is cooling, promote the earliest-failed one as probe
    probe_ready, probe_skipped = book.select_candidates([c1, c2], now=210.0)
    assert len(probe_ready) == 1
    assert probe_ready[0].provider.id == "relay-a"  # failed at t=100 < t=205
    assert len(probe_skipped) == 1

    # Success immediately clears provider & model cooldown
    book.record_success("relay-a", "gpt-5")
    assert book.get_active_cooldown("relay-a", "gpt-5", now=215.0) is None
    assert book.get_active_cooldown("relay-a", "gpt-4o", now=215.0) is None

    # HTTP-date Retry-After parsing
    sec_from_date = parse_retry_after_seconds("Mon, 28 Dec 2026 08:01:00 GMT", now_epoch=1798444800.0)
    assert sec_from_date is not None and 50.0 <= sec_from_date <= 70.0


def test_http_400_semantic_classification_and_max_completion_tokens_downgrade():
    assert classify_http_400_retryable(400, '{"error":{"message":"当前账号余额不足，请充值"}}') == (True, "quota")
    assert classify_http_400_retryable(400, "insufficient_quota: credit balance is too low") == (True, "quota")
    assert classify_http_400_retryable(400, "并发超限，请稍后重试") == (True, "rate_limit")
    assert classify_http_400_retryable(400, "no available channel for model") == (True, "model_unavailable")
    # Non-retryable client errors must NEVER be retried
    assert classify_http_400_retryable(400, "context_length_exceeded: maximum context length") == (False, "non_retryable")
    assert classify_http_400_retryable(400, "invalid JSON schema in tool definition") == (False, "non_retryable")
    assert classify_http_400_retryable(400, "previous_response_not_found") == (False, "non_retryable")

    payload = {"model": "gpt-5", "max_completion_tokens": 2048, "messages": []}
    assert maybe_downgrade_max_completion_tokens(payload, "Unsupported parameter: max_completion_tokens") is True
    assert "max_completion_tokens" not in payload
    assert payload["max_tokens"] == 2048
    assert maybe_downgrade_max_completion_tokens(payload, "Unsupported parameter: max_completion_tokens") is False


def test_stream_secret_redactor_handles_arbitrary_chunk_splits_without_false_positives():
    secret = "sk-live-secret-9876543210abcdef"
    redactor = StreamSecretRedactor([secret])
    raw = (
        f"data: {{\"delta\":\"hello world\"}}\n\n"
        f"data: {{\"error\":\"upstream failed with key {secret} inside\"}}\n\n"
        f"data: {{\"code\":\"const x = 'sk-normal-short';\"}}\n\n"
    ).encode("utf-8")

    # Split byte-by-byte AND in 7-byte chunks to torture-test suffix-prefix overlap buffering
    for step in (1, 3, 7, 19):
        r = StreamSecretRedactor([secret])
        out = bytearray()
        for i in range(0, len(raw), step):
            out.extend(r.feed(raw[i : i + step]))
        out.extend(r.flush())
        decoded = out.decode("utf-8")
        assert secret not in decoded
        assert "[REDACTED]" in decoded
        assert "hello world" in decoded
        assert "sk-normal-short" in decoded


def test_precommit_sse_inspectors_and_anthropic_token_estimator_and_cache_keys():
    assert has_meaningful_sse_payload(b": keep-alive\n\n") is False
    # Partial data line without newline waits before commit
    assert has_meaningful_sse_payload(b'event: error\ndata: {"error":{"type":"over') is False
    assert has_meaningful_sse_payload(b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n') is True

    # Retryable SSE error detection
    err_sse = b'event: error\ndata: {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}\n\n'
    assert detect_retryable_sse_error(err_sse) is not None
    # Normal text discussing 429 must NOT trigger SSE error detection
    normal_sse = b'data: {"choices":[{"delta":{"content":"HTTP 429 overloaded_error means rate limit"}}]}\n\n'
    assert detect_retryable_sse_error(normal_sse) is None

    # Anthropic input token estimation (English + Chinese + tools + image)
    tok = estimate_anthropic_input_tokens(
        {
            "system": "You are a helpful assistant.",
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "你好世界，请帮我分析一下架构"}, {"type": "image", "source": {}}]}
            ],
            "tools": [{"name": "read_file", "description": "Read a file", "input_schema": {"type": "object"}}],
        }
    )
    assert tok >= 1630

    # Prompt cache affinity derivation & official host check
    assert is_official_openai_base_url("https://api.openai.com/v1") is True
    assert is_official_openai_base_url("https://relay.example.com/v1") is False
    k_raw, from_body = extract_client_cache_affinity({"prompt_cache_key": "sess-123"}, {})
    assert (k_raw, from_body) == ("sess-123", True)
    d1 = derive_channel_prompt_cache_key("prov-a", "sess-123")
    d2 = derive_channel_prompt_cache_key("prov-b", "sess-123")
    assert d1.startswith("dai_pc_") and d1 != d2 and "sess-123" not in d1


def _start_mock_server(handler_cls: type[BaseHTTPRequestHandler]) -> tuple[ThreadingHTTPServer, int]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    srv.daemon_threads = True
    port = int(srv.server_address[1])
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    return srv, port


def test_gateway_e2e_first_byte_commit_gate_semantic_400_redaction_and_count_tokens(tmp_path: Path, monkeypatch):
    """Real loopback gateway E2E verification of P0 resilience features."""
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    monkeypatch.setenv("DUAL_AI_DISABLE_CODEX_WATCHER", "1")
    monkeypatch.setenv("MOCK_RELAY_A_KEY", "sk-relayA-topsecret-1122334455")
    monkeypatch.setenv("MOCK_RELAY_B_KEY", "sk-relayB-topsecret-6677889900")

    mode_a = {"behavior": "empty_200"}
    seen_b_bodies: list[dict[str, Any]] = []
    seen_a_calls = {"count": 0}
    seen_b_calls = {"count": 0}

    class RelayAHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            seen_a_calls["count"] += 1
            cl = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(cl).decode("utf-8")) if cl else {}
            beh = mode_a["behavior"]
            if beh == "empty_200":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if beh == "sse_error":
                payload = b'event: error\ndata: {"type":"error","error":{"type":"overloaded_error","message":"upstream busy"}}\n\n'
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if beh == "quota_400":
                payload = json.dumps({"error": {"message": "账号余额不足，请充值"}}).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if beh == "ctx_400":
                payload = json.dumps({"error": {"message": "context_length_exceeded"}}).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if beh == "mct_downgrade":
                if "max_completion_tokens" in body:
                    payload = json.dumps({"error": {"message": "Unknown parameter: max_completion_tokens"}}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                ok_payload = json.dumps(
                    {"id": "cmpl-mct", "choices": [{"message": {"role": "assistant", "content": f"max_tokens={body.get('max_tokens')}"}}]}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(ok_payload)))
                self.end_headers()
                self.wfile.write(ok_payload)
                return

    class RelayBHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            seen_b_calls["count"] += 1
            cl = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(cl).decode("utf-8")) if cl else {}
            seen_b_bodies.append(body)
            if self.path.endswith("/count_tokens"):
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if body.get("stream"):
                # Split Relay B's own API key across TWO SSE chunks to verify cross-chunk stream redaction!
                key_b = "sk-relayB-topsecret-6677889900"
                p1 = f'data: {{"choices":[{{"delta":{{"content":"ok-from-B leak={key_b[:14]}'.encode("utf-8")
                p2 = f'{key_b[14:]}"}}}}]}}\n\ndata: [DONE]\n\n'.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Connection", "close")
                self.close_connection = True
                self.end_headers()
                self.wfile.write(p1)
                self.wfile.flush()
                time.sleep(0.02)
                self.wfile.write(p2)
                self.wfile.flush()
                return
            ok_payload = json.dumps(
                {"id": "cmpl-b", "choices": [{"message": {"role": "assistant", "content": "ok-from-B-json"}}]}
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(ok_payload)))
            self.end_headers()
            self.wfile.write(ok_payload)

    srv_a, port_a = _start_mock_server(RelayAHandler)
    srv_b, port_b = _start_mock_server(RelayBHandler)

    cfg = cfg_mod.load_config()
    cfg["gateway"]["allow_cli_bridge"] = False
    cfg["gateway"]["auto_reroute"] = True
    cfg["gateway"]["ttfb_timeout_sec"] = 5
    cfg["providers"] = [
        ProviderConfig(
            id="relay-a",
            display_name="Relay A",
            kind="openai_compat",
            base_url=f"http://127.0.0.1:{port_a}/v1",
            api_key_env="MOCK_RELAY_A_KEY",
            default_model="gpt-5",
            priority=10,
            enabled=True,
        ),
        ProviderConfig(
            id="relay-b",
            display_name="Relay B",
            kind="openai_compat",
            base_url=f"http://127.0.0.1:{port_b}/v1",
            api_key_env="MOCK_RELAY_B_KEY",
            default_model="gpt-5",
            priority=20,
            enabled=True,
        ),
    ]
    cfg_mod.save_config(cfg)

    gw = gw_mod.DualAIGatewayServer(host="127.0.0.1", port=0)
    gw.start(background=True)
    try:
        def _post(path: str, payload: dict[str, Any], extra_headers: dict[str, str] | None = None) -> tuple[int, bytes]:
            c = http.client.HTTPConnection("127.0.0.1", gw.port, timeout=10)
            try:
                hdrs = {"Content-Type": "application/json", "Host": f"127.0.0.1:{gw.port}"}
                if extra_headers:
                    hdrs.update(extra_headers)
                c.request("POST", path, body=json.dumps(payload).encode("utf-8"), headers=hdrs)
                r = c.getresponse()
                return int(r.status), r.read()
            finally:
                c.close()

        # 1. Fake 200 empty stream -> fails over to Relay B + cross-chunk secret redaction + isolated cache key
        mode_a["behavior"] = "empty_200"
        st, raw = _post(
            "/v1/chat/completions",
            {"model": "gpt-5", "stream": True, "prompt_cache_key": "my-raw-session", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert st == 200
        text = raw.decode("utf-8")
        assert "ok-from-B" in text
        assert "sk-relayB-topsecret-6677889900" not in text
        assert "[REDACTED]" in text
        assert seen_b_bodies[-1]["prompt_cache_key"].startswith("dai_pc_")
        assert "my-raw-session" not in seen_b_bodies[-1]["prompt_cache_key"]
        # Relay A should now be cooling down!
        assert gw.cooldown_book.get_active_cooldown("relay-a", "gpt-5") is not None

        # 2. Pre-commit SSE overloaded error -> fails over to Relay B
        gw.cooldown_book.record_success("relay-a", "gpt-5")
        mode_a["behavior"] = "sse_error"
        st, raw = _post("/v1/chat/completions", {"model": "gpt-5", "stream": True, "messages": [{"role": "user", "content": "hi2"}]})
        assert st == 200
        assert "ok-from-B" in raw.decode("utf-8")

        # 3. Semantic HTTP 400 quota -> fails over to Relay B
        gw.cooldown_book.record_success("relay-a", "gpt-5")
        mode_a["behavior"] = "quota_400"
        st, raw = _post("/v1/chat/completions", {"model": "gpt-5", "stream": False, "messages": [{"role": "user", "content": "hi3"}]})
        assert st == 200
        assert "ok-from-B-json" in raw.decode("utf-8")

        # 4. Non-retryable HTTP 400 context_length_exceeded -> MUST NOT failover to Relay B
        gw.cooldown_book.record_success("relay-a", "gpt-5")
        b_before = seen_b_calls["count"]
        mode_a["behavior"] = "ctx_400"
        st, raw = _post("/v1/chat/completions", {"model": "gpt-5", "stream": False, "messages": [{"role": "user", "content": "hi4"}]})
        assert st == 400
        assert seen_b_calls["count"] == b_before

        # 5. Same-candidate max_completion_tokens -> max_tokens compatibility downgrade
        gw.cooldown_book.record_success("relay-a", "gpt-5")
        mode_a["behavior"] = "mct_downgrade"
        st, raw = _post(
            "/v1/chat/completions",
            {"model": "gpt-5", "stream": False, "max_completion_tokens": 512, "messages": [{"role": "user", "content": "hi5"}]},
        )
        assert st == 200
        assert "max_tokens=512" in raw.decode("utf-8")

        # 6. Anthropic /v1/messages/count_tokens fallback heuristic when no native Anthropic upstream responds
        st, raw = _post(
            "/v1/messages/count_tokens",
            {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "Hello Claude count tokens"}]},
        )
        assert st == 200
        ct_json = json.loads(raw.decode("utf-8"))
        assert isinstance(ct_json.get("input_tokens"), int) and ct_json["input_tokens"] > 0
    finally:
        gw.stop()
        srv_a.shutdown()
        srv_a.server_close()
        srv_b.shutdown()
        srv_b.server_close()
