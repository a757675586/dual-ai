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
    old_ts = now - 400 * 86400  # >365 days ago -> must archive cleanly into meta!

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
    # Codex-style activity heatmap, peak day, streak, and insights verification
    act = summary["activity"]
    assert len(act["heatmap_days"]) == 26 * 7
    assert len(act["weekly_trend"]) == 12
    assert act["peak_day"]["tokens"] == 30_000
    assert act["current_streak_days"] >= 1
    assert act["longest_streak_days"] >= 1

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


def test_frontend_css_contract_var_parity_and_manifest_version_sync():
    """Guardrail: every static CSS class in ui_core.js MUST exist in glass.css, every CSS var(--*) MUST be defined, and all 6 version manifests MUST match."""
    import re
    from dual_ai import __version__

    repo_root = Path(__file__).resolve().parents[1]
    ui_js = (repo_root / "apps/mcp-app/src/ui_core.js").read_text(encoding="utf-8")
    glass_css = (repo_root / "apps/mcp-app/src/glass.css").read_text(encoding="utf-8")

    # 1. All CSS classes referenced via `class: "..."` in ui_core.js must be defined in glass.css (except js-* DOM hooks)
    defined_classes = set(re.findall(r"\.([a-zA-Z_-][a-zA-Z0-9_-]*)", glass_css))
    missing_classes: set[str] = set()
    for match in re.finditer(r'class:\s*"([^"]+)"', ui_js):
        for tok in match.group(1).split():
            if not tok or tok.startswith("js-"):
                continue
            if tok not in defined_classes:
                missing_classes.add(tok)
    assert not missing_classes, f"Undefined CSS classes referenced in ui_core.js: {sorted(missing_classes)}"

    # 2. Every var(--name) used in glass.css must be declared as --name: in glass.css
    declared_vars = set(re.findall(r"(--[a-zA-Z0-9_-]+)\s*:", glass_css))
    used_vars = set(re.findall(r"var\(\s*(--[a-zA-Z0-9_-]+)", glass_css))
    undefined_vars = sorted(used_vars - declared_vars)
    assert not undefined_vars, f"Undefined CSS custom properties in glass.css: {undefined_vars}"

    # 3. All 6 manifests + built HTML bundles must agree on __version__ with zero unreplaced __APP_VERSION__
    pyproject_txt = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
    cargo_txt = (repo_root / "desktop/src-tauri/Cargo.toml").read_text(encoding="utf-8")
    tauri_ver = json.loads((repo_root / "desktop/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["version"]
    pkg_ver = json.loads((repo_root / "apps/mcp-app/package.json").read_text(encoding="utf-8"))["version"]
    plugin_ver = json.loads((repo_root / "plugins/antigravity/plugin.json").read_text(encoding="utf-8"))["version"]

    assert f'version = "{__version__}"' in pyproject_txt
    assert f'version = "{__version__}"' in cargo_txt
    assert tauri_ver == __version__
    assert pkg_ver == __version__
    assert plugin_ver == __version__

    for built_rel in (
        "desktop/dist/index.html",
        "src/dual_ai/hud/static/mcp_app.html",
        "src/dual_ai/hud/static/index.html",
    ):
        html_txt = (repo_root / built_rel).read_text(encoding="utf-8")
        assert "__APP_VERSION__" not in html_txt, f"Unreplaced __APP_VERSION__ in {built_rel}"
        assert __version__ in html_txt, f"Version {__version__} missing in built {built_rel}"


def test_codex_reasoning_output_tokens_null_guard_and_reset_resurrection_guard(tmp_path: Path):
    from dual_ai.sse_tap import normalize_openai_usage

    # Codex CLI turn.completed reports reasoning_output_tokens + cached_input_tokens
    u = normalize_openai_usage(
        {
            "prompt_tokens": None,
            "input_tokens": 1200,
            "cached_input_tokens": 400,
            "completion_tokens": None,
            "output_tokens": 350,
            "reasoning_output_tokens": 210,
        },
        source="codex_cli",
    )
    assert u is not None
    assert u.input_tokens == 1200
    assert u.output_tokens == 350
    assert u.cached_tokens == 400
    assert u.reasoning_tokens == 210

    # Total-only usage must not vanish to 0 on disk, effort insights must be tracked, and stale writes before reset_epoch_ts must be ignored
    db = tmp_path / "usage.sqlite3"
    t0 = time.time()
    assert record_usage(
        provider_id="relay",
        model="m-total",
        usage=TokenUsage(input_tokens=0, output_tokens=0, total_tokens=512),
        effort="high",
        tier="flagship",
        db_path=db,
        now_ts=t0,
    ) is True
    assert record_usage(
        provider_id="relay",
        model="m-fast",
        usage=TokenUsage(input_tokens=100, output_tokens=50),
        effort="low",
        tier="fast",
        db_path=db,
        now_ts=t0 - 86400,
    ) is True
    snap = get_usage_summary(db_path=db, now_ts=t0)
    assert snap["today"]["total_tokens"] == 512
    assert snap["day"]  # local YYYY-MM-DD present
    assert snap["activity"]["current_streak_days"] == 2
    assert snap["activity"]["longest_streak_days"] == 2
    assert snap["activity"]["insights"]["fast_mode_pct"] == 50
    assert snap["activity"]["insights"]["models_explored"] == 2

    reset_usage(db_path=db)
    # Late write whose event started before reset_epoch_ts must NOT resurrect data
    assert record_usage(
        provider_id="relay",
        model="m-total",
        usage=TokenUsage(input_tokens=100, output_tokens=50),
        db_path=db,
        event_ts=t0 - 5.0,
    ) is False
    snap_after = get_usage_summary(db_path=db, now_ts=time.time())
    assert snap_after["all_time"]["total_tokens"] == 0


def test_hooks_same_workspace_isolation_dialog_title_and_terminal_guard(monkeypatch, tmp_path: Path):
    from dual_ai.events import RunEventBus, compute_run_metrics, read_active_runs
    from dual_ai.hooks import process_hook_payload

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    ws_dir = str(tmp_path / "Sub2api")

    # Window A starts in Sub2api
    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-win-a",
            "workspacePaths": [ws_dir],
            "modelName": "Gemini 4 Neon (Extra High)",
            "lastUserInput": "/dual-ai /goal 优化界面样式问题",
            "invocationNum": 0,
        },
        host="antigravity",
    )
    # Window B starts concurrently in the SAME workspace Sub2api
    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-win-b",
            "workspacePaths": [ws_dir],
            "modelName": "Gemini 4 Carbon (High)",
            "lastUserInput": "重构后端路由逻辑",
            "invocationNum": 0,
        },
        host="antigravity",
    )
    # Window A invokes a subagent, then subagent starts with empty lastUserInput
    process_hook_payload(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-win-a",
            "workspacePaths": [ws_dir],
            "toolCall": {"name": "invoke_subagent", "args": {"Role": "CSS Auditor"}},
        },
        host="antigravity",
    )
    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-sub-1",
            "workspacePaths": [ws_dir],
            "modelName": "Gemini 4 Neon (High)",
            "lastUserInput": "",
            "invocationNum": 0,
        },
        host="antigravity",
    )

    runs = read_active_runs(running_only=True)
    by_conv = {r["conversation_id"]: r for r in runs}
    assert set(by_conv.keys()) == {"conv-win-a", "conv-win-b", "conv-sub-1"}
    assert by_conv["conv-win-a"]["run_id"] != by_conv["conv-win-b"]["run_id"]
    assert by_conv["conv-win-a"]["dialog_title"] == "优化界面样式问题"
    assert by_conv["conv-win-b"]["dialog_title"] == "重构后端路由逻辑"
    assert by_conv["conv-sub-1"]["is_subagent"] is True
    assert "CSS Auditor" in by_conv["conv-sub-1"]["dialog_title"]

    # Terminal state immutability: once completed, late worker.started MUST NOT resurrect status="running"
    bus = RunEventBus("run_term_check", emit_hud=False, wake_hud=False)
    bus.emit("run.started", phase="plan", node="hub", summary="start", payload={"source": "dual"})
    bus.emit("run.completed", phase="verify", node="hub", summary="done")
    bus.emit("worker.started", phase="route", node="codex", model="gpt-6.3-astra", summary="late event")
    all_runs = {r["run_id"]: r for r in read_active_runs(running_only=False)}
    assert all_runs["run_term_check"]["status"] == "completed"

    metrics = compute_run_metrics()
    assert "usage_day" in metrics


def test_gateway_preserves_non_param_400_body_and_rejects_chunked(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))

    class _Err400Upstream(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            _ = self.rfile.read(length)
            body = json.dumps({"error": {"type": "invalid_request_error", "code": "context_length_exceeded", "message": "Prompt exceeds 128k context limit"}}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    up_srv = ThreadingHTTPServer(("127.0.0.1", 0), _Err400Upstream)
    up_port = up_srv.server_address[1]
    threading.Thread(target=up_srv.serve_forever, daemon=True).start()

    prov = ProviderConfig(
        id="err-oai",
        kind="openai_compat",
        display_name="Err OAI",
        family="codex",
        auth_mode="local_gateway",
        base_url=f"http://127.0.0.1:{up_port}/v1",
        wire_api="chat_completions",
        default_model="gpt-6.3-astra",
        priority=10,
    )
    bind_http_provider(prov)
    save_config({"providers": [prov], "hud": {"enabled": False}, "gateway": {"allow_cli_bridge": False}})
    gw = DualAIGatewayServer(port=0)
    gw.start(background=True)
    try:
        conn = http.client.HTTPConnection("127.0.0.1", gw.port, timeout=10)
        # Non-param 400 body must be preserved (never eaten by double up_resp.read!)
        req = json.dumps({"model": "gpt-6.3-astra", "stream": True, "messages": [{"role": "user", "content": "深度架构剖析"}]})
        conn.request("POST", "/v1/chat/completions", body=req, headers={"Host": f"127.0.0.1:{gw.port}", "Content-Type": "application/json"})
        r1 = conn.getresponse()
        body1 = r1.read().decode("utf-8")
        assert r1.status == 400
        assert "context_length_exceeded" in body1 or "128k context limit" in body1

        # Transfer-Encoding: chunked must be rejected cleanly with 400 (never silently parsed as {})
        conn2 = http.client.HTTPConnection("127.0.0.1", gw.port, timeout=10)
        conn2.request(
            "POST",
            "/v1/chat/completions",
            body=b"2\r\n{}\r\n0\r\n\r\n",
            headers={"Host": f"127.0.0.1:{gw.port}", "Transfer-Encoding": "chunked", "Content-Type": "application/json"},
        )
        r2 = conn2.getresponse()
        r2.read()
        assert r2.status == 400
    finally:
        gw.stop()
        up_srv.shutdown()
        up_srv.server_close()


def test_model_registry_excludes_disabled_and_counts_unique_models(tmp_path: Path):
    from dual_ai.model_registry import build_registry_summary

    reg_path = tmp_path / "reg.json"
    st_codex = ProviderStatus(
        provider_id="codex",
        kind="codex_cli",
        available=True,
        flagship="gpt-6.3-astra",
        models=[
            ModelCapabilities(slug="gpt-6.3-astra", provider_id="codex", family="codex", alias="codex", tier="flagship"),
            ModelCapabilities(slug="gpt-6.2-sol", provider_id="codex", family="codex", alias="codex", tier="fast"),
        ],
    )
    st_oai = ProviderStatus(
        provider_id="openai",
        kind="openai_compat",
        available=True,
        flagship="gpt-6.3-astra",
        models=[
            ModelCapabilities(slug="gpt-6.3-astra", provider_id="openai", family="codex", alias="openai", tier="flagship"),
            ModelCapabilities(slug="o4-mini", provider_id="openai", family="codex", alias="openai", tier="fast"),
        ],
    )
    st_off = ProviderStatus(
        provider_id="disabled_p",
        kind="openai_compat",
        available=False,
        models=[ModelCapabilities(slug="secret-disabled-model", provider_id="disabled_p", family="custom", alias="disabled_p")],
    )
    merge_provider_snapshot(st_codex, path=reg_path)
    merge_provider_snapshot(st_oai, path=reg_path)
    merge_provider_snapshot(st_off, path=reg_path)

    cfg = {
        "providers": [
            ProviderConfig(id="codex", kind="codex_cli", display_name="Codex CLI", enabled=True),
            ProviderConfig(id="openai", kind="openai_compat", display_name="OpenAI", enabled=True),
            ProviderConfig(id="disabled_p", kind="openai_compat", display_name="Disabled", enabled=False),
        ],
        "routing": {"auto_refresh_hours": 6},
    }
    summary = build_registry_summary(cfg, path=reg_path)
    assert summary["total_models"] == 4  # excludes disabled_p
    assert summary["unique_models"] == 3  # gpt-6.3-astra deduplicated across codex & openai
    by_id = {p["provider_id"]: p for p in summary["providers"]}
    assert by_id["codex"]["billing_type"] == "subscription"
    assert by_id["openai"]["billing_type"] == "api"
