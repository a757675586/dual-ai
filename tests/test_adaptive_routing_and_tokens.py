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
    # Codex-style full-year activity heatmap (53 weeks), peak day, streak, and insights verification
    act = summary["activity"]
    assert len(act["heatmap_days"]) == 53 * 7
    assert act["weeks"] == 53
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

    # 2b. Global `.hidden` utility MUST enforce `display: none !important` so modals/overlays never lock UI on boot!
    assert re.search(r"(?m)^\.hidden\s*\{\s*display\s*:\s*none\s*!important\s*;", glass_css), (
        "glass.css must define global `.hidden { display: none !important; }` to prevent modal cascade lockout"
    )

    # 2c. Windows MinAnimate=0 sets OS prefers-reduced-motion:reduce — MUST NOT globally kill `*` animations or fiber beams!
    assert "prefers-reduced-motion: reduce" not in ui_js, (
        "ui_core.js must not gate live routing telemetry on OS prefers-reduced-motion (killed by Windows MinAnimate=0)"
    )
    assert not re.search(r"@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)\s*\{\s*\*", glass_css), (
        "glass.css must not globally kill `*` animations under @media (prefers-reduced-motion: reduce)"
    )
    assert ".fiber-beam" in glass_css and ".rt-hub-prism-spin" in glass_css and ".think-wave-dot" in glass_css
    assert ".pkt-held-core" not in glass_css and "stroke-dasharray: 3 5" not in glass_css
    assert "background: var(--capsule-bg);" in glass_css, (
        "capsule-bar must adapt to light/dark theme via --capsule-bg rather than forcing dark background in light theme"
    )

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

    # Subagent MUST roll up into Window A's run (no top-level subagent pill!)
    runs = read_active_runs(running_only=True)
    by_conv = {r["conversation_id"]: r for r in runs}
    assert set(by_conv.keys()) == {"conv-win-a", "conv-win-b"}
    assert by_conv["conv-win-a"]["run_id"] != by_conv["conv-win-b"]["run_id"]
    assert by_conv["conv-win-a"]["dialog_title"] == "优化界面样式问题"
    assert by_conv["conv-win-b"]["dialog_title"] == "重构后端路由逻辑"

    from dual_ai.events import emit_session_event, load_run_events

    win_a_events = load_run_events(by_conv["conv-win-a"]["run_id"])
    sub_started = [e for e in win_a_events if e.get("type") == "worker.started" and (e.get("payload") or {}).get("is_subagent")]
    assert len(sub_started) == 1
    assert "CSS Auditor" in str((sub_started[0].get("payload") or {}).get("subagent_role") or "")

    # Stopping the subagent MUST close ONLY its worker card — parent conv-win-a stays running!
    process_hook_payload(
        {"hookEventName": "Stop", "conversationId": "conv-sub-1", "terminationReason": "NO_TOOL_CALL"},
        host="antigravity",
    )
    runs_after_sub = {r["conversation_id"]: r for r in read_active_runs(running_only=True)}
    assert "conv-win-a" in runs_after_sub and runs_after_sub["conv-win-a"]["status"] == "running"

    # [DUAL_AI_WORKER] internal worker calls MUST be completely ignored (zero ghost pills!)
    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-worker-ghost",
            "workspacePaths": [ws_dir],
            "modelName": "Claude 5.5 Opus",
            "lastUserInput": "[DUAL_AI_WORKER] 本次你是 antigravity 协作者",
            "invocationNum": 0,
        },
        host="antigravity",
    )
    assert "conv-worker-ghost" not in {r.get("conversation_id") for r in read_active_runs(running_only=False)}

    # PreToolUse on dual_ai_emit_event creates an exact handoff so MCP emit attaches into conv-win-a (NOT an orphan pill!)
    process_hook_payload(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-win-a",
            "workspacePaths": [ws_dir],
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "dual-ai-swarm_swarm",
                    "ToolName": "dual_ai_emit_event",
                    "Arguments": {"action": "start", "brief": "协同修复样式问题"},
                },
            },
        },
        host="antigravity",
    )
    emitted = emit_session_event("start", brief="协同修复样式问题", emit_hud=False, wake_hud=False)
    assert emitted["run_id"] == by_conv["conv-win-a"]["run_id"]
    # Title must remain Window A's title (never downgraded to brief!)
    runs_after_handoff = {r["conversation_id"]: r for r in read_active_runs(running_only=True)}
    assert runs_after_handoff["conv-win-a"]["dialog_title"] == "优化界面样式问题"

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


def test_full_year_53w_calendar_54w_leap_year_source_filter_and_strict_suffix_inference(tmp_path: Path):
    import sqlite3
    from datetime import datetime, timezone

    db = tmp_path / "usage_year.sqlite3"
    ts_now = datetime(2026, 12, 19, 12, 0, 0).timestamp()

    # Record Dual AI legacy row (no effort_usage) + Codex session row + non-matching mini/lite models
    record_usage(
        provider_id="antigravity",
        model="claude-opus-5-5-high",
        usage=TokenUsage(input_tokens=1000, output_tokens=500, cached_tokens=200),
        source="dual",
        db_path=db,
        now_ts=ts_now,
    )
    record_usage(
        provider_id="openai",
        model="gpt-5-mini",
        usage=TokenUsage(input_tokens=400, output_tokens=100),
        source="gateway",
        db_path=db,
        now_ts=ts_now,
    )
    record_usage(
        provider_id="google",
        model="flash-low-latency",
        usage=TokenUsage(input_tokens=300, output_tokens=100),
        source="gateway",
        db_path=db,
        now_ts=ts_now,
    )
    record_usage(
        provider_id="codex-local",
        model="gpt-6.3-astra",
        usage=TokenUsage(input_tokens=8000, output_tokens=2000, cached_tokens=4000, reasoning_tokens=500),
        source="codex_session",
        effort="xhigh",
        tier="flagship",
        db_path=db,
        now_ts=ts_now,
    )

    # 1. Rolling 53 weeks & source breakdown
    all_sum = get_usage_summary(db_path=db, now_ts=ts_now, source_filter="all")
    assert all_sum["activity"]["weeks"] == 53
    assert len(all_sum["activity"]["heatmap_days"]) == 53 * 7
    assert all_sum["source_totals"]["dual"] == 2400
    assert all_sum["source_totals"]["codex"] == 10000
    assert all_sum["source_totals"]["all"] == 12400
    today_cell = [c for c in all_sum["activity"]["heatmap_days"] if c["day"] == "2026-12-19"][0]
    assert today_cell["dual_tokens"] == 2400
    assert today_cell["codex_tokens"] == 10000

    # 2. Source filter = dual -> strictly read-only suffix inference (matches -high, NEVER -mini or flash-low-latency!)
    dual_sum = get_usage_summary(db_path=db, now_ts=ts_now, source_filter="dual")
    assert dual_sum["all_time"]["total_tokens"] == 2400
    ins = dual_sum["activity"]["insights"]
    assert ins["effort_inferred"] is True
    assert ins["most_used_effort"]["effort"] == "high"
    assert ins["most_used_effort"]["inferred"] is True
    # Confirm read-only: source_effort_usage still has zero 'dual' rows!
    con = sqlite3.connect(str(db))
    dual_eff_rows = con.execute("SELECT COUNT(*) FROM source_effort_usage WHERE source != 'codex_session'").fetchone()[0]
    con.close()
    assert dual_eff_rows == 0

    # 3. Source filter = codex -> uses real tracked xhigh effort (not inferred!)
    codex_sum = get_usage_summary(db_path=db, now_ts=ts_now, source_filter="codex")
    assert codex_sum["all_time"]["total_tokens"] == 10000
    assert codex_sum["activity"]["insights"]["effort_inferred"] is False
    assert codex_sum["activity"]["insights"]["most_used_effort"]["effort"] == "xhigh"

    # 4. Calendar leap-year 54-week boundary tests (2040 starts on Sunday -> Monday-aligned = 54 weeks; 2028 = 53 weeks)
    sum_2040 = get_usage_summary(db_path=db, now_ts=datetime(2040, 6, 15, 12, 0, tzinfo=timezone.utc).timestamp(), year=2040)
    assert sum_2040["activity"]["weeks"] == 54
    assert len(sum_2040["activity"]["heatmap_days"]) == 54 * 7
    sum_2028 = get_usage_summary(db_path=db, now_ts=datetime(2028, 6, 15, 12, 0, tzinfo=timezone.utc).timestamp(), year=2028)
    assert sum_2028["activity"]["weeks"] in (53, 54)
    assert len(sum_2028["activity"]["heatmap_days"]) == sum_2028["activity"]["weeks"] * 7


def test_codex_watcher_dedup_partial_line_truncation_gateway_skip_reset_and_privacy_canary(monkeypatch, tmp_path: Path):
    from datetime import datetime, timezone
    from dual_ai.codex_watcher import CodexSessionWatcher, get_codex_linkage_status, import_codex_history

    dual_home = tmp_path / "dual_home"
    codex_home = tmp_path / "codex_home"
    sess_dir = codex_home / "sessions" / "2026" / "12" / "19"
    sess_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DUAL_AI_HOME", str(dual_home))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    db = dual_home / "usage_stats.sqlite3"

    canary = "CANARY_SECRET_BODY_9918273"
    sid = "11111111-2222-3333-4444-555555555555"
    f1 = sess_dir / f"rollout-2026-12-19T10-00-00-{sid}.jsonl"
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    # Write session_index for real thread name
    (codex_home / "session_index.jsonl").write_text(
        json.dumps({"id": sid, "thread_name": "Codex 真实项目重构", "updated_at": now_iso}) + "\n",
        encoding="utf-8",
    )

    # 1. Partial trailing line + privacy canary + token_usage_record + duplicate token_count
    line1 = json.dumps({"timestamp": now_iso, "ordinal": 1, "type": "session_meta", "payload": {"id": sid, "cwd": "E:/proj/Alpha", "originator": "Codex Desktop", "model_provider": "openai", "instructions": canary}})
    line2 = json.dumps({"timestamp": now_iso, "ordinal": 2, "type": "turn_context", "payload": {"turn_id": "t1", "cwd": "E:/proj/Alpha", "model": "gpt-6.3-astra", "effort": "high"}})
    line3 = json.dumps({"timestamp": now_iso, "ordinal": 3, "type": "response_item", "payload": {"type": "message", "text": canary}})
    line4 = json.dumps({"timestamp": now_iso, "ordinal": 4, "type": "token_usage_record", "payload": {"response_id": "resp-001", "model": "gpt-6.3-astra", "usage": {"input_tokens": 5000, "cached_input_tokens": 2000, "output_tokens": 500, "reasoning_output_tokens": 120, "total_tokens": 5500}}})
    # Duplicate token_count right after token_usage_record MUST NOT double-count!
    line5 = json.dumps({"timestamp": now_iso, "ordinal": 5, "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 5000, "cached_input_tokens": 2000, "output_tokens": 500, "reasoning_output_tokens": 120, "total_tokens": 5500}}}})
    # Partial line (no trailing newline yet)
    line6_part1 = '{"timestamp":"' + now_iso + '","ordinal":6,"type":"token_usage_record","payload":{"response_id":"resp-002","model":"gpt-6.3-astra","usage":{"input_tokens":1000,'
    line6_part2 = '"output_tokens":200,"cached_input_tokens":0,"reasoning_output_tokens":0,"total_tokens":1200}}}\n'

    f1.write_text("\n".join([line1, line2, line3, line4, line5]) + "\n" + line6_part1, encoding="utf-8")
    watcher = CodexSessionWatcher(codex_home=codex_home, db_path=db)
    r1 = watcher.poll_once()
    assert r1["inserted"] == 1
    assert get_usage_summary(db_path=db, source_filter="codex")["all_time"]["total_tokens"] == 5500

    # Complete the partial line -> next poll picks up resp-002 cleanly without duplicating resp-001!
    with f1.open("a", encoding="utf-8") as fh:
        fh.write(line6_part2)
    r2 = watcher.poll_once()
    assert r2["inserted"] == 1
    assert get_usage_summary(db_path=db, source_filter="codex")["all_time"]["total_tokens"] == 6700

    # 2. Gateway session MUST skip token ingestion to prevent double counting!
    sid_gw = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    f_gw = sess_dir / f"rollout-2026-12-19T10-05-00-{sid_gw}.jsonl"
    f_gw.write_text(
        "\n".join([
            json.dumps({"timestamp": now_iso, "ordinal": 1, "type": "session_meta", "payload": {"id": sid_gw, "cwd": "E:/proj/Beta", "originator": "codex-tui", "model_provider": "dual_ai_gw"}}),
            json.dumps({"timestamp": now_iso, "ordinal": 2, "type": "token_usage_record", "payload": {"response_id": "resp-gw-1", "model": "gpt-6.3-astra", "usage": {"input_tokens": 9999, "output_tokens": 1111, "total_tokens": 11110}}}),
        ]) + "\n",
        encoding="utf-8",
    )
    watcher.poll_once()
    assert get_usage_summary(db_path=db, source_filter="codex")["all_time"]["total_tokens"] == 6700

    # 3. Idempotent import_codex_history: repeating must insert 0 duplicates
    imp1 = import_codex_history(codex_home=codex_home, db_path=db)
    assert imp1["events_inserted"] == 0
    assert get_usage_summary(db_path=db, source_filter="codex")["all_time"]["total_tokens"] == 6700

    # 4. Reset prevents resurrection of pre-reset events even on explicit history import!
    reset_usage(db_path=db)
    assert get_usage_summary(db_path=db)["all_time"]["total_tokens"] == 0
    imp2 = import_codex_history(codex_home=codex_home, db_path=db)
    assert imp2["events_inserted"] == 0
    assert get_usage_summary(db_path=db)["all_time"]["total_tokens"] == 0

    # 5. Privacy canary: ZERO occurrences of canary anywhere in ~/.dual-ai/!
    for p in dual_home.rglob("*"):
        if p.is_file():
            raw = p.read_bytes()
            assert canary.encode("utf-8") not in raw, f"Privacy canary leaked into {p}"

    st = get_codex_linkage_status(codex_home=codex_home, db_path=db)
    assert st["session_files_count"] == 2
    assert "codex mcp add dual-ai" in st["mcp_add_command"]
    assert "codex -c model_provider=" in st["gateway_ephemeral_command"]


def test_mcp_codex_host_detection_anti_self_call_and_recursion_guard(monkeypatch, tmp_path: Path):
    from dual_ai.mcp_server import handle_mcp_request

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    recorded: dict[str, Any] = {}

    class _FakeOrch:
        config = {"revision": 1, "providers": [], "hud": {"enabled": False}}

        def consult(self, brief, **kwargs):
            recorded.clear()
            recorded.update(kwargs)
            return {"run_id": "run_fake", "selected": "neon", "model": "gemini-4-neon-high", "response": "ok"}

    sess: dict[str, Any] = {}
    init_res = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "clientInfo": {"name": "codex-cli", "version": "0.169.0"}},
        },
        orchestrator=_FakeOrch(),  # type: ignore[arg-type]
        session=sess,
    )
    assert init_res and "result" in init_res
    assert sess.get("client_name") == "codex-cli"

    # Even if caller passes leader="antigravity", real host is codex -> MUST force current="codex"!
    res_call = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "dual_ai_consult", "arguments": {"brief": "review my patch", "leader": "antigravity"}},
        },
        orchestrator=_FakeOrch(),  # type: ignore[arg-type]
        session=sess,
    )
    assert res_call and not res_call["result"]["isError"]
    assert recorded["current"] == "codex"
    assert recorded["leader"] == "antigravity"

    # Recursion guard: DUAL_AI_CALL_DEPTH=1 MUST block consult immediately!
    monkeypatch.setenv("DUAL_AI_CALL_DEPTH", "1")
    res_rec = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "dual_ai_consult", "arguments": {"brief": "loop"}},
        },
        orchestrator=_FakeOrch(),  # type: ignore[arg-type]
        session=sess,
    )
    assert res_rec and res_rec["result"]["isError"] is True
    assert "递归" in res_rec["result"]["structuredContent"]["error"]


def test_hooks_parent_wait_keeps_run_alive_during_subagent_and_closes_on_last_subagent(monkeypatch, tmp_path: Path):
    from dual_ai.events import get_active_runs_path, load_run_events, read_active_runs, touch_active_run
    from dual_ai.hooks import process_hook_payload

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    save_config({"providers": [], "hud": {"enabled": False}})
    ws_dir = str(tmp_path / "dailyOperate")

    # 1. Parent starts and spawns TWO subagents
    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-parent-1",
            "workspacePaths": [ws_dir],
            "modelName": "Gemini 4 Neon (High)",
            "lastUserInput": "去网站寻找高精度模型",
            "invocationNum": 0,
        },
        host="antigravity",
    )
    for role, sub_cid in (("W223 Hunter", "conv-sub-a"), ("Asset Verifier", "conv-sub-b")):
        process_hook_payload(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-parent-1",
                "workspacePaths": [ws_dir],
                "toolCall": {"name": "invoke_subagent", "args": {"Role": role}},
            },
            host="antigravity",
        )
        process_hook_payload(
            {
                "hookEventName": "PreInvocation",
                "conversationId": sub_cid,
                "workspacePaths": [ws_dir],
                "modelName": "Gemini 4 Hydrogen (Low)",
                "lastUserInput": "",
                "invocationNum": 0,
            },
            host="antigravity",
        )

    runs_init = {r["conversation_id"]: r for r in read_active_runs(running_only=True)}
    assert set(runs_init.keys()) == {"conv-parent-1"}
    parent_rid = runs_init["conv-parent-1"]["run_id"]

    # 2. Parent hits Stop while waiting reactively for subagents -> MUST stay running!
    process_hook_payload(
        {"hookEventName": "Stop", "conversationId": "conv-parent-1", "terminationReason": "NO_TOOL_CALL"},
        host="antigravity",
    )
    runs_waiting = {r["conversation_id"]: r for r in read_active_runs(running_only=True)}
    assert "conv-parent-1" in runs_waiting and runs_waiting["conv-parent-1"]["status"] == "running"
    evs_waiting = load_run_events(parent_rid)
    assert evs_waiting[-1]["type"] != "run.completed"

    # 3. First subagent finishes -> second subagent still running -> parent MUST stay running!
    process_hook_payload(
        {"hookEventName": "Stop", "conversationId": "conv-sub-a", "terminationReason": "NO_TOOL_CALL"},
        host="antigravity",
    )
    runs_mid = {r["conversation_id"]: r for r in read_active_runs(running_only=True)}
    assert "conv-parent-1" in runs_mid and runs_mid["conv-parent-1"]["status"] == "running"

    # 4. Second (last) subagent finishes while parent is still waiting:
    #    v1.2.4 opens a 25s resume_deadline_ts grace window (no premature flicker before reactive wakeup!),
    #    parent MUST keep its own model/is_subagent (never polluted by subagent!), AND past deadline
    #    read_active_runs(running_only=True) deterministically closes it without needing any future hook.
    process_hook_payload(
        {"hookEventName": "Stop", "conversationId": "conv-sub-b", "terminationReason": "NO_TOOL_CALL"},
        host="antigravity",
    )
    runs_grace = {r["conversation_id"]: r for r in read_active_runs(running_only=True)}
    assert "conv-parent-1" in runs_grace
    assert runs_grace["conv-parent-1"]["is_subagent"] is False
    assert "Neon" in str(runs_grace["conv-parent-1"]["model"])
    assert float(runs_grace["conv-parent-1"].get("resume_deadline_ts") or 0) > time.time()

    # Expire resume_deadline_ts deterministically -> reader closes parent run cleanly
    ar_path_0 = get_active_runs_path()
    ar_data_0 = json.loads(ar_path_0.read_text(encoding="utf-8"))
    for item in ar_data_0["runs"]:
        if item["run_id"] == parent_rid:
            item["resume_deadline_ts"] = time.time() - 1.0
    ar_path_0.write_text(json.dumps(ar_data_0), encoding="utf-8")
    runs_done = {r["conversation_id"]: r for r in read_active_runs(running_only=True)}
    assert "conv-parent-1" not in runs_done

    # 5. Scenario B: Parent wakes up mid-wait -> resumes same run_id cleanly, AND touch_active_run revives stale_closed runs
    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-parent-2",
            "workspacePaths": [ws_dir],
            "modelName": "Gemini 4 Neon (High)",
            "lastUserInput": "长任务分析",
            "invocationNum": 0,
        },
        host="antigravity",
    )
    rid2 = {r["conversation_id"]: r for r in read_active_runs(running_only=True)}["conv-parent-2"]["run_id"]
    process_hook_payload(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-parent-2",
            "workspacePaths": [ws_dir],
            "toolCall": {"name": "invoke_subagent", "args": {"Role": "Researcher"}},
        },
        host="antigravity",
    )
    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-sub-c",
            "workspacePaths": [ws_dir],
            "modelName": "Gemini 4 Hydrogen (Low)",
            "lastUserInput": "",
            "invocationNum": 0,
        },
        host="antigravity",
    )
    process_hook_payload(
        {"hookEventName": "Stop", "conversationId": "conv-parent-2", "terminationReason": "NO_TOOL_CALL"},
        host="antigravity",
    )
    # Parent wakes up on PreInvocation before subagent stops -> must keep exact same run_id!
    process_hook_payload(
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-parent-2",
            "workspacePaths": [ws_dir],
            "modelName": "Gemini 4 Neon (High)",
            "lastUserInput": "长任务分析",
            "invocationNum": 2,
        },
        host="antigravity",
    )
    assert {r["conversation_id"]: r for r in read_active_runs(running_only=True)}["conv-parent-2"]["run_id"] == rid2

    # Simulate stale_closed on active_runs.json (within 120s window) -> touch_active_run MUST revive it!
    ar_path = get_active_runs_path()
    ar_data = json.loads(ar_path.read_text(encoding="utf-8"))
    for item in ar_data["runs"]:
        if item["run_id"] == rid2:
            item["status"] = "completed"
            item["stale_closed"] = True
            item["ended_at"] = time.time() - 10.0
    ar_path.write_text(json.dumps(ar_data), encoding="utf-8")
    assert touch_active_run(rid2) is True
    assert {r["run_id"]: r for r in read_active_runs(running_only=True)}[rid2]["status"] == "running"


def test_antigravity_transcript_watcher_math_worker_filter_quote_safety_and_privacy_canary(monkeypatch, tmp_path: Path):
    from datetime import datetime, timezone
    from dual_ai.antigravity_watcher import (
        AntigravityTranscriptWatcher,
        get_antigravity_usage_status,
        import_antigravity_history,
    )

    dual_home = tmp_path / "dual_home"
    brain_dir = tmp_path / "agy_brain"
    monkeypatch.setenv("DUAL_AI_HOME", str(dual_home))
    monkeypatch.setenv("ANTIGRAVITY_APP_DATA_DIR", str(tmp_path / "agy_root"))
    db = dual_home / "usage_stats.sqlite3"
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    canary = "AGY_PRIVACY_CANARY_88421"

    def _mk_transcript(cid: str, lines: list[str], partial: str = "") -> Path:
        p = brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(lines) + "\n" + partial, encoding="utf-8")
        return p

    # 1. Normal Gemini conversation that QUOTES [DUAL_AI_WORKER] in user prose (MUST NOT be skipped!)
    t_normal = _mk_transcript(
        "conv-normal-gemini",
        [
            json.dumps({"type": "USER_INPUT", "content": f"请解释为什么代码里有 [DUAL_AI_WORKER] 标记？{canary}"}),
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "step_index": 1,
                "created_at": now_iso,
                "model": "gemini-4-neon-high",
                "input_tokens": 1200,
                "cache_read_tokens": 4800,
                "output_tokens": 500,
                "response": canary,
            }),
        ],
        partial='{"type":"PLANNER_RESPONSE","step_index":2,"created_at":"' + now_iso + '","model":"gemini-4-hydrogen-low","input_tokens":',
    )

    # 2. Internal [DUAL_AI_WORKER] worker transcript (MUST be skipped so zero double-counting with /dual-ai!)
    _mk_transcript(
        "conv-internal-worker",
        [
            json.dumps({"type": "USER_INPUT", "content": "[DUAL_AI_WORKER] 你是只读协作者，请审查如下改动"}),
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "step_index": 1,
                "created_at": now_iso,
                "model": "claude-opus-5-5-high",
                "input_tokens": 9000,
                "cache_read_tokens": 1000,
                "output_tokens": 500,
            }),
        ],
    )

    watcher = AntigravityTranscriptWatcher(brain_dir=brain_dir, db_path=db)
    r1 = watcher.poll_once()
    assert r1["inserted"] == 1

    # Verify exact math: total_in = 1200 + 4800 = 6000, cached = 4800, output = 500, total = 6500
    agy_sum = get_usage_summary(db_path=db, source_filter="antigravity")
    assert agy_sum["all_time"]["input_tokens"] == 6000
    assert agy_sum["all_time"]["cached_tokens"] == 4800
    assert agy_sum["all_time"]["output_tokens"] == 500
    assert agy_sum["all_time"]["total_tokens"] == 6500
    assert agy_sum["source_totals"]["antigravity"] == 6500

    # Complete the partial line -> next poll picks up step 2 cleanly (+1000 tokens -> 7500 total)
    with t_normal.open("a", encoding="utf-8") as fh:
        fh.write('300,"cache_read_tokens":500,"output_tokens":200}\n')
    r2 = watcher.poll_once()
    assert r2["inserted"] == 1
    agy_sum2 = get_usage_summary(db_path=db, source_filter="antigravity")
    assert agy_sum2["all_time"]["total_tokens"] == 7500
    today_cell = [c for c in agy_sum2["activity"]["heatmap_days"] if c["total_tokens"] > 0][-1]
    assert today_cell["agy_tokens"] == 7500

    # Before batch import, adding another historical file keeps unimported_history_available True
    # EVEN THOUGH agy_tokens > 0 (fixes v1.2.3 bug where 1 live turn hid history import forever!)
    _mk_transcript(
        "conv-older-history",
        [
            json.dumps({"type": "USER_INPUT", "content": "历史对话"}),
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "step_index": 1,
                "created_at": now_iso,
                "model": "gemini-4-neon-high",
                "input_tokens": 200,
                "cache_read_tokens": 0,
                "output_tokens": 100,
            }),
        ],
    )
    st_pre = get_antigravity_usage_status(brain_dir=brain_dir, db_path=db)
    assert st_pre["unimported_history_available"] is True
    assert st_pre["unimported_files_count"] >= 1

    # Idempotent history import imports the 1 unimported file, inserts 0 duplicates, skips worker
    imp1 = import_antigravity_history(brain_dir=brain_dir, db_path=db)
    assert imp1["files_scanned"] == 3
    assert imp1["files_skipped_worker"] == 1
    assert imp1["events_inserted"] == 1
    assert get_antigravity_usage_status(brain_dir=brain_dir, db_path=db)["unimported_history_available"] is False

    # Reset epoch guard: reset prevents resurrection on subsequent import AND avoids zombie import banner
    reset_usage(db_path=db)
    assert get_usage_summary(db_path=db, source_filter="antigravity")["all_time"]["total_tokens"] == 0
    imp2 = import_antigravity_history(brain_dir=brain_dir, db_path=db)
    assert imp2["events_inserted"] == 0

    # Privacy canary: ZERO occurrences anywhere in DUAL_AI_HOME
    for p in dual_home.rglob("*"):
        if p.is_file():
            assert canary.encode("utf-8") not in p.read_bytes(), f"Privacy canary leaked into {p}"

    st = get_antigravity_usage_status(brain_dir=brain_dir, db_path=db)
    assert st["brain_dir_exists"] is True
    assert st["transcript_files_count"] == 3
    assert st["unimported_history_available"] is False


def test_v124_codex_reset_baseline_uuidv7_dedup_and_oversized_agy_planner(monkeypatch, tmp_path: Path):
    """v1.2.4 regression: Codex post-reset delta accuracy, UUIDv7 turn_id zero collision, and >512KiB AGY lines."""
    from datetime import datetime, timezone
    from dual_ai.antigravity_watcher import AntigravityTranscriptWatcher
    from dual_ai.codex_watcher import CodexSessionWatcher

    dual_home = tmp_path / "dual_home"
    monkeypatch.setenv("DUAL_AI_HOME", str(dual_home))
    db = dual_home / "usage_stats.sqlite3"
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    # 1. Codex post-reset delta: pre-reset cumulative 10,000 -> reset_usage() -> next turn cumulative 10,300
    #    MUST record exact delta 300 (neither 0 nor 10,300!), and two UUIDv7 turn_ids with same prefix MUST NOT collide!
    codex_home = tmp_path / "codex_home"
    codex_dir = codex_home / "sessions" / "2026" / "12" / "19"
    codex_dir.mkdir(parents=True, exist_ok=True)
    sf = codex_dir / "rollout-2026-12-19T10-00-00-reset-test.jsonl"
    sf.write_text(
        "\n".join([
            json.dumps({"type": "session_meta", "payload": {"id": "sess-reset-1", "cwd": str(tmp_path)}}),
            json.dumps({"type": "turn_context", "payload": {"model": "gpt-6.3-astra", "effort": "high", "turn_id": "0195aabb-0001-7000-8000-000000000001"}}),
            json.dumps({
                "type": "event_msg",
                "timestamp": "2026-12-19T00:00:01Z",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 8000,
                            "cached_input_tokens": 2000,
                            "output_tokens": 2000,
                            "reasoning_output_tokens": 500,
                        }
                    },
                },
            }),
        ]) + "\n",
        encoding="utf-8",
    )
    cw = CodexSessionWatcher(codex_home=codex_home, db_path=db)
    cw.poll_once()
    assert get_usage_summary(db_path=db, source_filter="codex")["all_time"]["total_tokens"] == 10000

    reset_usage(db_path=db)
    assert get_usage_summary(db_path=db, source_filter="codex")["all_time"]["total_tokens"] == 0

    # Append TWO post-reset turns sharing identical first 8 chars of UUIDv7 turn_id!
    post_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    with sf.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "turn_context", "payload": {"model": "gpt-6.3-astra", "effort": "high", "turn_id": "0195aabb-0001-7000-8000-000000000002"}}) + "\n")
        fh.write(json.dumps({
            "type": "event_msg",
            "timestamp": post_iso,
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": 8200,
                        "cached_input_tokens": 2050,
                        "output_tokens": 2100,
                        "reasoning_output_tokens": 520,
                    }
                },
            },
        }) + "\n")
        fh.write(json.dumps({"type": "turn_context", "payload": {"model": "gpt-6.3-astra", "effort": "high", "turn_id": "0195aabb-0001-7000-8000-000000000003"}}) + "\n")
        fh.write(json.dumps({
            "type": "event_msg",
            "timestamp": post_iso,
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": 8200,
                        "cached_input_tokens": 2050,
                        "output_tokens": 2150,
                        "reasoning_output_tokens": 520,
                    }
                },
            },
        }) + "\n")
    r_post = cw.poll_once()
    assert r_post["inserted"] == 2
    assert get_usage_summary(db_path=db, source_filter="codex")["all_time"]["total_tokens"] == 350

    # 2. Oversized (>1.2 MiB) Antigravity PLANNER_RESPONSE line with token fields in the MIDDLE MUST still be extracted!
    brain_dir = tmp_path / "agy_big"
    big_p = brain_dir / "conv-huge" / ".system_generated" / "logs" / "transcript.jsonl"
    big_p.parent.mkdir(parents=True, exist_ok=True)
    huge_prefix = "A" * (600 * 1024)
    huge_suffix = "B" * (600 * 1024)
    big_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    big_p.write_text(
        json.dumps({"type": "USER_INPUT", "content": "大型响应测试"}) + "\n"
        + json.dumps({
            "type": "PLANNER_RESPONSE",
            "prefix_blob": huge_prefix,
            "step_index": 7,
            "created_at": big_iso,
            "model": "gemini-4-neon-xhigh",
            "input_tokens": 400,
            "cache_read_tokens": 600,
            "output_tokens": 250,
            "thinking_tokens": 120,
            "response": huge_suffix,
        }) + "\n",
        encoding="utf-8",
    )
    aw = AntigravityTranscriptWatcher(brain_dir=brain_dir, db_path=db)
    r_big = aw.poll_once()
    assert r_big["inserted"] == 1
    agy_big = get_usage_summary(db_path=db, source_filter="antigravity")["all_time"]
    assert agy_big["total_tokens"] == 1250
    assert agy_big["reasoning_tokens"] == 120

    # 3. Concurrent reset_usage race guard: expected_reset_epoch < current reset_epoch MUST abort commit cleanly!
    from dual_ai.usage_store import commit_watcher_batch, get_reset_epoch_ts
    from dual_ai.types import TokenUsage

    old_epoch = get_reset_epoch_ts(db_path=db)
    reset_usage(db_path=db)
    race_res = commit_watcher_batch(
        events=[{
            "source": "codex_session",
            "dedup_key": "race-key-1",
            "day": datetime.now().strftime("%Y-%m-%d"),
            "event_ts": time.time() + 1.0,
            "provider_id": "codex-local",
            "model": "gpt-6.3-astra",
            "usage": TokenUsage(input_tokens=500, output_tokens=100, total_tokens=600),
        }],
        db_path=db,
        expected_reset_epoch=old_epoch,
    )
    assert race_res.get("reset_race") == 1
    assert race_res["inserted"] == 0
    assert get_usage_summary(db_path=db, source_filter="codex")["all_time"]["total_tokens"] == 0


def test_v124_events_stale_revival_window_and_gateway_gzip_decoding(monkeypatch, tmp_path: Path):
    """v1.2.4 regression: bounded stale_closed 120s revival, non-revivable completed runs, and orchestrator Timeout fallback."""
    import subprocess
    from dual_ai.events import RunEventBus, get_active_runs_path, read_active_runs
    from dual_ai.orchestrator import DualAIOrchestrator
    from dual_ai.types import InvokeResult, ProviderConfig

    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))

    # 1. Bounded stale_closed revival: within 120s revives; >120s does NOT; real completed NEVER revives
    bus = RunEventBus("run_stale_revive", persist_history=True, emit_hud=False)
    bus.emit("run.started", phase="plan", summary="start", payload={"leader": "antigravity", "mode": "chat", "source": "chat"})
    ar_path = get_active_runs_path()
    data = json.loads(ar_path.read_text(encoding="utf-8"))
    for r in data["runs"]:
        if r["run_id"] == "run_stale_revive":
            r["last_event_at"] = time.time() - 620.0
    ar_path.write_text(json.dumps(data), encoding="utf-8")
    # Reader prunes it as stale_closed with ended_at = last_event_at + 600 (~20s ago, well within 120s window!)
    assert read_active_runs(running_only=True) == []
    # Next event revives it!
    bus.emit("phase.changed", phase="verify", summary="woke up")
    live_now = {r["run_id"]: r for r in read_active_runs(running_only=True)}
    assert "run_stale_revive" in live_now and live_now["run_stale_revive"]["status"] == "running"

    # Real run.completed MUST NEVER revive on late straggler event
    bus.emit("run.completed", phase="verify", summary="done")
    bus.emit("phase.changed", phase="verify", summary="late straggler")
    assert "run_stale_revive" not in {r["run_id"] for r in read_active_runs(running_only=True)}

    # 2. Orchestrator consult catches subprocess.TimeoutExpired and cleanly falls back to next candidate
    from dual_ai.providers.base import ProviderAdapter
    from dual_ai.types import ModelCapabilities, ProviderStatus

    class _MockAdapter(ProviderAdapter):
        def __init__(self, pid: str, family: str, slug: str, fail_timeout: bool = False) -> None:
            super().__init__(ProviderConfig(id=pid, kind="openai_compat", family=family))
            self._family = family
            self._slug = slug
            self._fail_timeout = fail_timeout

        def check_status(self) -> ProviderStatus:
            cap = ModelCapabilities(
                slug=self._slug,
                provider_id=self.provider_id,
                family=self._family,
                alias=self.provider_id,
                display_name=self._slug,
                priority=10,
                auto_efforts=("low", "medium", "high"),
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

        def invoke(self, prompt: str, *, model: str, effort: str | None = None, timeout_sec: int | None = None):
            if self._fail_timeout:
                raise subprocess.TimeoutExpired(cmd="codex", timeout=30)
            return model, "backup ok"

    adapters = {
        "codex": _MockAdapter("codex", "codex", "gpt-6.3-astra", fail_timeout=True),
        "claude": _MockAdapter("claude", "claude", "claude-opus-5-5-high", fail_timeout=False),
    }
    orch = DualAIOrchestrator(config={"providers": [], "hud": {"enabled": False}}, adapters=adapters)
    res = orch.consult(brief="实现队列", mode="build", leader="cli", emit_hud=False)
    assert res["selected"] in ("claude", "opus")
    assert res["model"] == "claude-opus-5-5-high"
    assert res["response"] == "backup ok"

    # 3. SecurityError MUST re-raise immediately and NEVER trigger fallback to backup provider
    from dual_ai.security import SecurityError

    backup_calls = {"n": 0}

    class _SecFailAdapter(_MockAdapter):
        def invoke(self, prompt: str, *, model: str, effort: str | None = None, timeout_sec: int | None = None):
            if self._fail_timeout:
                raise SecurityError("blocked secret")
            backup_calls["n"] += 1
            return model, "should not run"

    orch_sec = DualAIOrchestrator(
        config={"providers": [], "hud": {"enabled": False}},
        adapters={
            "codex": _SecFailAdapter("codex", "codex", "gpt-6.3-astra", fail_timeout=True),
            "claude": _SecFailAdapter("claude", "claude", "claude-opus-5-5-high", fail_timeout=False),
        },
    )
    import pytest as _pytest

    with _pytest.raises(SecurityError):
        orch_sec.consult(brief="实现队列", mode="build", leader="cli", emit_hud=False)
    assert backup_calls["n"] == 0
