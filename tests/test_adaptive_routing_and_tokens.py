"""Comprehensive tests for adaptive latest-model discovery, routing policy, SSE tap, SQLite WAL usage & gateway."""
from __future__ import annotations

import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import threading
import time

from dual_ai.complexity import assess_complexity
from dual_ai.config import bind_http_provider, load_config, save_config, update_runtime_config
from dual_ai.discovery import (
    build_ranked_catalog,
    infer_model_thinking_support,
    parse_antigravity_models,
    parse_model_slug,
)
from dual_ai.gateway import DualAIGatewayServer, rank_gateway_candidates
from dual_ai.mcp_server import handle_mcp_request
from dual_ai.model_registry import (
    is_capability_suppressed,
    load_registry,
    merge_provider_snapshot,
    record_negative_capability,
    sync_all_providers,
)
from dual_ai.router import select_candidates
from dual_ai.security import redact_obj
from dual_ai.sse_tap import BoundedSSETap, extract_usage_from_json, is_param_rejection_400
from dual_ai.types import ModelCapabilities, ProviderConfig, ProviderStatus, TokenUsage
from dual_ai.usage_store import (
    get_compact_usage_counters,
    get_usage_summary,
    record_usage,
    reset_usage,
)


def test_universal_discovery_strips_noise_and_ranks_future_models():
    # Parameter counts (72b), dates (20250514), context suffixes (128k) must not corrupt semantic version
    ver_qwen, var_qwen, fam_qwen = parse_model_slug("qwen/qwen2.5-72b-instruct-20250514")
    assert fam_qwen == "qwen"
    assert ver_qwen == (2, 2, 5)
    assert "instruct" in var_qwen

    ver_ds_r, var_ds_r, fam_ds_r = parse_model_slug("deepseek/deepseek-reasoner")
    ver_ds_c, _, _ = parse_model_slug("deepseek/deepseek-chat")
    assert fam_ds_r == "deepseek"
    assert ver_ds_r > ver_ds_c and var_ds_r == "reasoner"

    ver_glm, _, fam_glm = parse_model_slug("z-ai/glm-5-plus")
    assert fam_glm == "glm" and ver_glm == (2, 5, 0)

    ver_kimi, _, fam_kimi = parse_model_slug("moonshotai/kimi-k2.5-thinking")
    assert fam_kimi == "kimi" and ver_kimi == (2, 2, 5)

    ver_grok, _, fam_grok = parse_model_slug("x-ai/grok-4-heavy")
    assert fam_grok == "grok" and ver_grok == (3, 4, 0)

    # Thinking support distinguishes o4-mini vs gpt-4o-mini accurately
    assert infer_model_thinking_support("o4-mini") is True
    assert infer_model_thinking_support("gpt-4o-mini") is False
    assert infer_model_thinking_support("gpt-4o") is False
    assert infer_model_thinking_support("gpt-6.3-astra") is True
    assert infer_model_thinking_support("claude-opus-5-5") is True
    assert infer_model_thinking_support("claude-3-5-haiku") is False
    assert infer_model_thinking_support("gemini-2.5-pro") is True
    assert infer_model_thinking_support("gemini-1.5-pro") is False

    # Antigravity parser preserves gemini-*-pro/flash alongside carbon/neon/hydrogen
    agy_caps = parse_antigravity_models(
        {"gemini-2.5-pro", "gemini-2.5-flash", "gemini-4-neon-high", "claude-opus-5-5-high"}
    )
    aliases = {c.alias for c in agy_caps}
    assert {"pro", "flash", "neon", "opus"}.issubset(aliases)

    # :free variant ranked below official model; pin_flagship / pin_fast override honored
    caps, flagship, fast, _, _ = build_ranked_catalog(
        ["openai/gpt-6.3-astra:free", "openai/gpt-6.3-astra", "openai/gpt-6.2-mini"],
        provider_id="openrouter",
        default_family="custom",
    )
    assert flagship == "openai/gpt-6.3-astra"
    assert fast == "openai/gpt-6.2-mini"

    _, pinned_f, pinned_fast, _, _ = build_ranked_catalog(
        ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-5.4"],
        provider_id="custom",
        pin_flagship="gpt-5.4",
        pin_fast="gpt-6.2-sol",
    )
    assert pinned_f == "gpt-5.4" and pinned_fast == "gpt-6.2-sol"


def test_bounded_complexity_skips_multimodal_base64_and_respects_policies():
    huge_b64 = "data:image/png;base64," + ("A" * 2_000_000)
    payload = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "你好，一句话解释什么是 HTTP 429"},
                    {"type": "image_url", "image_url": {"url": huge_b64}},
                ],
            }
        ]
    }
    t0 = time.monotonic()
    a_simple = assess_complexity(raw_payload=payload, protocol="openai", policy="balanced")
    elapsed_ms = (time.monotonic() - t0) * 1000
    assert elapsed_ms < 50.0
    assert a_simple.estimated_input_tokens < 100
    assert a_simple.tier == "fast"
    assert a_simple.effort == "low"

    # High-complexity architecture + concurrency prompt scales across eco/balanced/quality
    deep_text = "请对多进程 SQLite WAL 并发竞态与分布式死锁做深度安全审计与架构设计，附 traceback 修复方案。"
    a_eco = assess_complexity(deep_text, files=["a.py", "b.py", "c.py"], policy="eco")
    a_bal = assess_complexity(deep_text, files=["a.py", "b.py", "c.py"], policy="balanced")
    a_qual = assess_complexity(deep_text, files=["a.py", "b.py", "c.py"], policy="quality")
    assert a_eco.score == a_bal.score == a_qual.score >= 75
    assert a_eco.effort in ("medium", "high")
    assert a_bal.effort in ("high", "xhigh")
    assert a_qual.effort == "xhigh"
    assert a_qual.tier == "flagship"

    # Virtual model overrides
    a_vfast = assess_complexity(deep_text, virtual_model="auto-fast", policy="quality")
    assert a_vfast.tier == "fast" and a_vfast.effort in ("low", "medium")
    a_vdeep = assess_complexity("hi", virtual_model="auto-deep", policy="eco")
    assert a_vdeep.tier == "flagship" and a_vdeep.effort in ("high", "xhigh")


def test_router_pool_modes_cross_family_priority_and_low_quota_downgrade():
    codex_paid = ProviderStatus(
        provider_id="codex",
        kind="codex_cli",
        available=True,
        auth_mode="custom_gateway",
        balance_usd=500.0,
        flagship="gpt-6.3-astra",
        fast="gpt-6.2-sol",
        models=[
            ModelCapabilities(slug="gpt-6.3-astra", provider_id="codex", family="codex", alias="codex", priority=1, auto_efforts=("low", "medium", "high", "xhigh")),
            ModelCapabilities(slug="gpt-6.2-sol", provider_id="codex", family="codex", alias="codex", tier="fast", priority=2, auto_efforts=("low", "medium", "high")),
        ],
    )
    agy_sub = ProviderStatus(
        provider_id="antigravity",
        kind="antigravity_cli",
        available=True,
        auth_mode="oauth",
        remaining_percent={"gemini.weekly": 80.0, "claude.weekly": 80.0},
        models=parse_antigravity_models(
            {"gemini-4-carbon-high", "gemini-4-neon-high", "gemini-4-hydrogen-medium", "claude-opus-5-5-high"}
        ),
    )
    relay_paid = ProviderStatus(
        provider_id="openai-relay",
        kind="openai_compat",
        available=True,
        auth_mode="api_key",
        allow_paid_fallback=True,
        flagship="gpt-6.3-astra",
        models=[
            ModelCapabilities(slug="gpt-6.3-astra", provider_id="openai-relay", family="codex", alias="openai-relay", priority=5, auto_efforts=("low", "medium", "high", "xhigh")),
        ],
    )

    # 1. Unified mode + Gemini leader -> cross-family (Claude Opus / Codex) strictly beats same-family Gemini Carbon!
    c_uni = select_candidates(
        "architecture",
        "设计跨进程分布式架构",
        {},
        [codex_paid, agy_sub],
        leader="antigravity",
        current="gemini-neon",
        routing_config={"policy": "balanced", "pool_mode": "unified"},
    )
    assert c_uni[0].family in ("claude", "codex")
    assert any(c.provider_id == "codex" for c in c_uni)

    # 2. subscription_only hard-blocks paid relays even if per-provider allow_paid_fallback=True
    c_sub_only = select_candidates(
        "review",
        "深度安全审计",
        {},
        [codex_paid, relay_paid, agy_sub],
        leader="antigravity",
        current="gemini-neon",
        allow_paid_fallback=True,
        routing_config={"policy": "balanced", "pool_mode": "subscription_only"},
    )
    assert all(c.provider_id == "antigravity" for c in c_sub_only)

    # 3. subscription_first keeps subscriptions ahead of generic paid relay even when same_family_penalty applies
    agy_gemini_only = ProviderStatus(
        provider_id="antigravity",
        kind="antigravity_cli",
        available=True,
        auth_mode="oauth",
        remaining_percent={"gemini.weekly": 80.0},
        models=parse_antigravity_models({"gemini-4-carbon-high"}),
    )
    c_sub_first = select_candidates(
        "review",
        "审查并发边界",
        {},
        [relay_paid, agy_gemini_only],
        leader="antigravity",
        current="gemini-neon",
        allow_paid_fallback=True,
        routing_config={"policy": "balanced", "pool_mode": "subscription_first"},
    )
    assert c_sub_first[0].provider_id == "antigravity"
    assert c_sub_first[1].provider_id == "openai-relay"

    # 4. Low quota (<15%) downgrades tier & effort gracefully
    low_agy = ProviderStatus(
        provider_id="antigravity",
        kind="antigravity_cli",
        available=True,
        auth_mode="oauth",
        remaining_percent={"gemini.weekly": 10.0},
        flagship="gemini-4-neon-xhigh",
        fast="gemini-4-neon-medium",
        models=parse_antigravity_models({"gemini-4-neon-low", "gemini-4-neon-medium", "gemini-4-neon-high", "gemini-4-neon-xhigh"}),
    )
    c_low = select_candidates(
        "review",
        "深度彻底并发审计",
        {},
        [low_agy],
        leader="cli",
        routing_config={"policy": "balanced", "pool_mode": "subscription_only", "low_quota_threshold_pct": 15},
    )
    assert c_low[0].effort == "high"  # downgraded from xhigh -> high
    assert "low_quota" in c_low[0].reason


def test_security_numeric_whitelist_blocks_canary_injections():
    canary = "sk-proj-CANARYSECRET99887766554433221100"
    payload = {
        "input_tokens": 1200,
        "output_tokens": 450,
        "reasoning_tokens": 300,
        "cached_tokens": 800,
        "today_tokens": 1650,
        # Attacks: string, dict, list, bytes, memoryview, bool, NaN, giant/encoded int, key-name canary
        "cache_read_input_tokens": canary,
        "all_time_tokens": {"api_key": canary},
        "thoughts_token_count": [canary],
        "prompt_tokens": True,
        "completion_tokens": float("nan"),
        "max_tokens": 10**400,
        "token_count": int.from_bytes(b"sk-live-secret99", "big"),
        "raw_bytes": b"Bearer " + canary.encode(),
        "raw_mem": memoryview(b"secret-payload"),
        f"https://relay.example/?key={canary}": 123,
    }
    safe = redact_obj(payload)
    assert safe["input_tokens"] == 1200
    assert safe["reasoning_tokens"] == 300
    assert safe["cached_tokens"] == 800
    assert safe["today_tokens"] == 1650
    assert safe["cache_read_input_tokens"] == "[REDACTED]"
    assert safe["all_time_tokens"] == "[REDACTED]"
    assert safe["thoughts_token_count"] == "[REDACTED]"
    assert safe["prompt_tokens"] == "[REDACTED]"
    assert safe["completion_tokens"] == "[REDACTED]"
    assert safe["max_tokens"] == "[REDACTED]"
    assert safe["token_count"] == "[REDACTED]"
    assert safe["raw_bytes"] == "[REDACTED:BYTES]"
    assert safe["raw_mem"] == "[REDACTED:BYTES]"
    serialized = json.dumps(safe, ensure_ascii=False)
    assert canary not in serialized


def test_sse_tap_byte_by_byte_splits_all_protocols_and_oversized_recovery():
    # 1. OpenAI Chat SSE with CRLF, split UTF-8 Chinese/Emoji, and final empty-choices usage frame
    oai_stream = (
        'data: {"choices":[{"delta":{"content":"你好🚀"}}]}\r\n\r\n'
        'data: {"choices":[],"usage":{"prompt_tokens":1200,"completion_tokens":350,"total_tokens":1550,'
        '"prompt_tokens_details":{"cached_tokens":400},"completion_tokens_details":{"reasoning_tokens":150}}}\r\n\r\n'
        "data: [DONE]\r\n\r\n"
    ).encode("utf-8")
    tap_oai = BoundedSSETap("openai")
    for idx in range(len(oai_stream)):
        tap_oai.feed(oai_stream[idx : idx + 1])  # 1-byte chunks!
    u_oai = tap_oai.finalize()
    assert u_oai is not None and not u_oai.estimated
    assert (u_oai.input_tokens, u_oai.output_tokens, u_oai.reasoning_tokens, u_oai.cached_tokens, u_oai.total_tokens) == (
        1200,
        350,
        150,
        400,
        1550,
    )

    # 2. Anthropic SSE merging message_start (input+cache) + message_delta (output) with normalized input_tokens
    anth_stream = (
        'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":500,"cache_read_input_tokens":1500,"cache_creation_input_tokens":200,"output_tokens":1}}}\n\n'
        'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"text":"ok"}}\n\n'
        'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":280}}\n\n'
    ).encode("utf-8")
    tap_anth = BoundedSSETap("anthropic")
    for idx in range(0, len(anth_stream), 3):
        tap_anth.feed(anth_stream[idx : idx + 3])
    u_anth = tap_anth.finalize()
    assert u_anth is not None and not u_anth.estimated
    assert u_anth.input_tokens == 2200  # 500 + 1500 + 200
    assert u_anth.cached_tokens == 1500
    assert u_anth.output_tokens == 280
    assert u_anth.total_tokens == 2480
    assert u_anth.cached_tokens <= u_anth.input_tokens

    # 3. Gemini SSE cumulative overwrite (must NOT sum intermediate frames!) + oversized event recovery
    oversized = b"data: " + (b"x" * 70_000) + b"\n\n"
    gem_stream = oversized + (
        'data: {"usageMetadata":{"promptTokenCount":300,"candidatesTokenCount":50,"thoughtsTokenCount":20,"totalTokenCount":370}}\n\n'
        'data: {"usageMetadata":{"promptTokenCount":300,"candidatesTokenCount":120,"thoughtsTokenCount":40,"cachedContentTokenCount":100,"totalTokenCount":460}}\n\n'
    ).encode("utf-8")
    tap_gem = BoundedSSETap("gemini")
    tap_gem.feed(gem_stream)
    u_gem = tap_gem.finalize()
    assert u_gem is not None and not u_gem.estimated
    assert (u_gem.input_tokens, u_gem.output_tokens, u_gem.reasoning_tokens, u_gem.cached_tokens, u_gem.total_tokens) == (
        300,
        160,
        40,
        100,
        460,
    )

    # 4. OpenAI Responses SSE (`response.completed` -> `response.usage`)
    resp_stream = (
        'event: response.completed\ndata: {"type":"response.completed","response":{"usage":{"input_tokens":900,"output_tokens":210,"total_tokens":1110,"input_tokens_details":{"cached_tokens":300},"output_tokens_details":{"reasoning_tokens":80}}}}\n\n'
    ).encode("utf-8")
    tap_resp = BoundedSSETap("openai")
    tap_resp.feed(resp_stream)
    u_resp = tap_resp.finalize()
    assert u_resp is not None and u_resp.total_tokens == 1110 and u_resp.reasoning_tokens == 80 and u_resp.cached_tokens == 300

    # 5. Precise 400 parameter rejection fingerprinting
    assert is_param_rejection_400(400, {"error": {"param": "reasoning_effort", "message": "Unknown parameter"}}, "", ("reasoning_effort",)) is True
    assert is_param_rejection_400(400, {"error": {"message": "context_length_exceeded for thinking prompt"}}, "", ("thinking",)) is False
    assert is_param_rejection_400(429, {"error": {"message": "rate limit"}}, "", ("thinking",)) is False


def test_usage_store_concurrent_wal_pruning_and_reset(tmp_path: Path):
    db = tmp_path / "usage_stats.sqlite3"
    now = time.time()
    old_ts = now - 100 * 86400  # >90 days ago -> must archive cleanly into meta!

    assert record_usage(
        provider_id="codex",
        model="gpt-6.3-astra",
        usage=TokenUsage(input_tokens=1000, output_tokens=500, reasoning_tokens=100, cached_tokens=200),
        source="dual",
        db_path=db,
        now_ts=old_ts,
    )

    # 8 concurrent threads × 25 writes = 200 atomic increments
    errors: list[Exception] = []

    def _worker(tid: int) -> None:
        try:
            for _ in range(25):
                ok = record_usage(
                    provider_id=f"p{tid % 2}",
                    model="gpt-6.3-astra",
                    usage=TokenUsage(input_tokens=100, output_tokens=50, reasoning_tokens=10, cached_tokens=40),
                    source="gateway",
                    db_path=db,
                    now_ts=now,
                )
                assert ok is True
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors

    summary = get_usage_summary(db_path=db, now_ts=now)
    assert summary["today"]["requests"] == 200
    assert summary["today"]["input_tokens"] == 20_000
    assert summary["today"]["output_tokens"] == 10_000
    assert summary["today"]["reasoning_tokens"] == 2_000
    assert summary["today"]["cached_tokens"] == 8_000
    assert summary["today"]["total_tokens"] == 30_000
    assert summary["today"]["cache_hit_pct"] == 40.0
    # All-time includes pruned 100-day-old archived record (1500 tokens + 1 request)
    assert summary["all_time"]["requests"] == 201
    assert summary["all_time"]["total_tokens"] == 31_500

    compact = get_compact_usage_counters(db_path=db, now_ts=now)
    assert compact["today_tokens"] == 30_000
    assert compact["all_time_tokens"] == 31_500
    assert (tmp_path / "usage_compact.json").is_file()

    # Reset clears cleanly without resurrecting history on next write
    cleared = reset_usage(db_path=db)
    assert cleared["today"]["total_tokens"] == 0
    assert cleared["all_time"]["total_tokens"] == 0
    record_usage(provider_id="codex", model="gpt-6.3-astra", usage=TokenUsage(input_tokens=10, output_tokens=5), db_path=db, now_ts=now)
    after = get_usage_summary(db_path=db, now_ts=now)
    assert after["all_time"]["total_tokens"] == 15


def test_model_registry_incremental_merge_corrupt_recovery_and_scoped_negative_cache(tmp_path: Path):
    reg_path = tmp_path / "models_registry.json"
    reg_path.write_text("{corrupt json!!!", encoding="utf-8")
    loaded = load_registry(reg_path)
    assert loaded["providers"] == {}
    assert any(".corrupt." in p.name for p in tmp_path.iterdir())

    st_a = ProviderStatus(
        provider_id="p1",
        kind="openai_compat",
        available=True,
        flagship="gpt-6.3-astra",
        fast="gpt-6.2-sol",
        models=[
            ModelCapabilities(slug="gpt-6.3-astra", provider_id="p1", family="codex", alias="p1", tier="flagship"),
            ModelCapabilities(slug="gpt-6.2-sol", provider_id="p1", family="codex", alias="p1", tier="fast"),
        ],
    )
    merge_provider_snapshot(st_a, path=reg_path)
    record_negative_capability("p1", "gpt-4o", "thinking", base_url="https://relay-a.test/v1", ttl_sec=3600, path=reg_path)

    # Merging another snapshot for p1 preserves unexpired negative cache unless force-cleared
    merge_provider_snapshot(st_a, path=reg_path, clear_negative_cache=False)
    assert is_capability_suppressed("p1", "gpt-4o", "thinking", base_url="https://relay-a.test/v1", path=reg_path) is True
    # Scoped by base_url -> relay-b is NOT polluted!
    assert is_capability_suppressed("p1", "gpt-4o", "thinking", base_url="https://relay-b.test/v1", path=reg_path) is False

    # Force sync clears negative cache
    cfg = {"providers": [ProviderConfig(id="p1", kind="openai_compat", enabled=True)], "routing": {"auto_refresh_hours": 6}}
    summary = sync_all_providers(cfg, fetcher=lambda _pc: st_a, force=True, path=reg_path)
    assert summary["total_models"] == 2
    assert is_capability_suppressed("p1", "gpt-4o", "thinking", base_url="https://relay-a.test/v1", path=reg_path) is False


def test_gateway_auto_models_400_strip_retry_anthropic_conflict_and_usage_ledger(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    seen_requests: list[tuple[str, dict]] = []

    class _MockUpstream(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen_requests.append((self.path, body))

            if self.path.endswith("/chat/completions"):
                # Reject reasoning_effort once to verify pre-header single strip-retry + negative cache
                if "reasoning_effort" in body:
                    err = json.dumps({"error": {"param": "reasoning_effort", "message": "Unsupported parameter reasoning_effort"}}).encode()
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                if body.get("stream"):
                    frames = (
                        b'data: {"choices":[{"delta":{"content":"auto-ok"}}]}\n\n'
                        b'data: {"choices":[],"usage":{"prompt_tokens":320,"completion_tokens":80,"total_tokens":400}}\n\n'
                        b"data: [DONE]\n\n"
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(frames)))
                    self.end_headers()
                    self.wfile.write(frames)
                    return
                resp = json.dumps({
                    "id": "cmpl-1",
                    "model": body["model"],
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 200, "completion_tokens": 50, "total_tokens": 250},
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

            if self.path.endswith("/messages"):
                resp = json.dumps({
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": body["model"],
                    "content": [{"type": "text", "text": "anthropic-ok"}],
                    "usage": {"input_tokens": 100, "cache_read_input_tokens": 50, "output_tokens": 30},
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

    up_srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockUpstream)
    up_port = up_srv.server_address[1]
    threading.Thread(target=up_srv.serve_forever, daemon=True).start()

    oai_prov = ProviderConfig(
        id="local-oai",
        kind="openai_compat",
        display_name="Local OAI",
        family="codex",
        auth_mode="local_gateway",
        base_url=f"http://127.0.0.1:{up_port}/v1",
        wire_api="chat_completions",
        default_model="gpt-6.3-astra",
        priority=10,
    )
    anth_prov = ProviderConfig(
        id="local-anth",
        kind="anthropic_compat",
        display_name="Local Anth",
        family="claude",
        auth_mode="local_gateway",
        base_url=f"http://127.0.0.1:{up_port}",
        wire_api="messages",
        default_model="claude-opus-5-5",
        priority=20,
    )
    bind_http_provider(oai_prov)
    bind_http_provider(anth_prov)
    save_config({"providers": [oai_prov, anth_prov], "hud": {"enabled": False}, "gateway": {"allow_cli_bridge": False}})

    # Seed persistent registry so /v1/models and auto-deep resolve latest flagship dynamically
    merge_provider_snapshot(
        ProviderStatus(
            provider_id="local-oai",
            kind="openai_compat",
            available=True,
            flagship="gpt-6.3-astra",
            fast="gpt-6.2-sol",
            models=[
                ModelCapabilities(slug="gpt-6.3-astra", provider_id="local-oai", family="codex", alias="local-oai", tier="flagship", supports_thinking=True),
                ModelCapabilities(slug="gpt-6.2-sol", provider_id="local-oai", family="codex", alias="local-oai", tier="fast", supports_thinking=True),
            ],
        )
    )

    gw = DualAIGatewayServer(port=0)
    gw.start(background=True)
    try:
        conn = http.client.HTTPConnection("127.0.0.1", gw.port, timeout=10)
        # 1. /v1/models exposes virtual auto* models + registry latest models
        conn.request("GET", "/v1/models", headers={"Host": f"127.0.0.1:{gw.port}"})
        r = conn.getresponse()
        assert r.status == 200
        ids = {m["id"] for m in json.loads(r.read())["data"]}
        assert {"auto", "auto-fast", "auto-deep", "auto-code", "auto-review", "gpt-6.3-astra", "gpt-6.2-sol"}.issubset(ids)

        # 2. Streaming model="auto-deep" resolves to gpt-6.3-astra, auto-injects reasoning_effort + stream_options,
        # gets 400 rejecting reasoning_effort, strips & retries ONCE, streams 200, and records 400 tokens!
        req_body = json.dumps({"model": "auto-deep", "stream": True, "messages": [{"role": "user", "content": "深度并发架构分析"}]})
        conn.request("POST", "/v1/chat/completions", body=req_body, headers={"Host": f"127.0.0.1:{gw.port}", "Content-Type": "application/json"})
        r2 = conn.getresponse()
        raw_sse = r2.read().decode("utf-8")
        assert r2.status == 200 and "auto-ok" in raw_sse
        assert len(seen_requests) == 2
        assert seen_requests[0][1]["model"] == "gpt-6.3-astra"
        assert "reasoning_effort" in seen_requests[0][1]
        assert seen_requests[0][1].get("stream_options", {}).get("include_usage") is True
        assert "reasoning_effort" not in seen_requests[1][1]

        # 3. Anthropic request with explicit temperature=0.2 MUST NOT be mutated or receive conflicting thinking block
        anth_req = json.dumps({
            "model": "claude-opus-5-5",
            "max_tokens": 1024,
            "temperature": 0.2,
            "messages": [{"role": "user", "content": "深度审查代码"}],
        })
        conn.request("POST", "/v1/messages", body=anth_req, headers={"Host": f"127.0.0.1:{gw.port}", "Content-Type": "application/json"})
        r3 = conn.getresponse()
        assert r3.status == 200
        r3.read()
        last_anth_body = seen_requests[-1][1]
        assert last_anth_body["temperature"] == 0.2
        assert last_anth_body["max_tokens"] == 1024
        assert "thinking" not in last_anth_body

        # 4. Usage ledger recorded both streaming OpenAI (400 tok) and Anthropic (150 in + 30 out = 180 tok)
        usage_now = get_usage_summary()
        assert usage_now["today"]["total_tokens"] == 580
        assert usage_now["today"]["cached_tokens"] == 50

        # 5. MCP tools dual_ai_app_save_runtime(routing=...), dual_ai_app_usage_stats, dual_ai_app_usage_reset
        rt_resp = handle_mcp_request({
            "jsonrpc": "2.0",
            "id": 91,
            "method": "tools/call",
            "params": {"name": "dual_ai_app_save_runtime", "arguments": {"routing": {"policy": "quality", "pool_mode": "unified"}}},
        })
        assert rt_resp["result"]["structuredContent"]["runtime"]["routing"]["policy"] == "quality"

        us_resp = handle_mcp_request({
            "jsonrpc": "2.0",
            "id": 92,
            "method": "tools/call",
            "params": {"name": "dual_ai_app_usage_stats", "arguments": {}},
        })
        assert us_resp["result"]["structuredContent"]["usage"]["today"]["total_tokens"] == 580

        clr_resp = handle_mcp_request({
            "jsonrpc": "2.0",
            "id": 93,
            "method": "tools/call",
            "params": {"name": "dual_ai_app_usage_reset", "arguments": {}},
        })
        assert clr_resp["result"]["structuredContent"]["usage"]["today"]["total_tokens"] == 0

        # 6. Fail-closed verification: subscription_only mode returns 503 with ZERO paid invocations when only paid relays exist
        calls_before = len(seen_requests)
        update_runtime_config(routing_patch={"pool_mode": "subscription_only"})
        paid_only_prov = ProviderConfig(
            id="paid-only-oai",
            kind="openai_compat",
            display_name="Paid Only",
            family="codex",
            auth_mode="api_key",
            api_key_env="OPENAI_API_KEY",
            base_url=f"http://127.0.0.1:{up_port}/v1",
            wire_api="chat_completions",
            default_model="gpt-6.3-astra",
            allow_paid_fallback=True,
            priority=10,
        )
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-dummy-1234567890")
        bind_http_provider(paid_only_prov)
        save_config({
            "providers": [paid_only_prov],
            "hud": {"enabled": False},
            "gateway": {"allow_cli_bridge": False},
            "routing": {"pool_mode": "subscription_only"},
        })
        req_sub = json.dumps({"model": "auto", "messages": [{"role": "user", "content": "hi"}]})
        conn.request("POST", "/v1/chat/completions", body=req_sub, headers={"Host": f"127.0.0.1:{gw.port}", "Content-Type": "application/json"})
        r_sub = conn.getresponse()
        r_sub.read()
        assert r_sub.status == 503
        assert len(seen_requests) == calls_before  # ZERO upstream paid requests!
    finally:
        gw.stop()
        up_srv.shutdown()
        up_srv.server_close()
