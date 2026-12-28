"""Regression tests locking down every P0/P1 finding from the v1.6.1 Multi-Model Deep Full-Stack Audit."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import pytest

from dual_ai.admin_rpc import execute_admin_rpc, is_admin_rpc_eligible
from dual_ai.config import load_config, save_config
from dual_ai.gateway import _resolve_provider_api_key
from dual_ai.gateway_resilience import (
    CandidateCooldownBook,
    detect_retryable_sse_error,
    has_meaningful_sse_payload,
)
from dual_ai.gateway_translate import (
    CrossProtocolStreamTranslator,
    PROTO_ANTHROPIC,
    PROTO_GEMINI,
    PROTO_OPENAI_CHAT,
)
from dual_ai.hooks import _extract_host_verified_test_result, process_hook_payload
from dual_ai.installer import _render_antigravity_hooks_json
from dual_ai.profile_bundle import import_profile_bundle, preview_profile_bundle
from dual_ai.security import SecurityError, load_safe_materials
from dual_ai.types import ProviderConfig


def test_admin_rpc_blocks_argparse_abbrev_and_flag_reordering_bypasses():
    # Legitimate read-only checks pass
    assert is_admin_rpc_eligible(["update", "--check", "--desktop-version", "1.6.1", "--desktop-flavor", "nsis"])
    assert is_admin_rpc_eligible(["memory", "stats"])
    assert is_admin_rpc_eligible(["gateway", "status"])

    # P0-1 (Claude Opus): argparse `allow_abbrev=True` prefixes like `--app` (-> `--apply`) MUST be rejected!
    assert not is_admin_rpc_eligible(["update", "--check", "--app"])
    assert not is_admin_rpc_eligible(["update", "--check", "--sync"])
    assert not is_admin_rpc_eligible(["update", "--check", "--down"])
    assert execute_admin_rpc(["update", "--check", "--app"])["code"] == 403

    # P0-3: flag reordering before `verify-run` (`["memory", "--cmd", "whoami", "verify-run"]`) MUST be rejected!
    assert not is_admin_rpc_eligible(["memory", "--cmd", "whoami", "verify-run"])
    assert not is_admin_rpc_eligible(["memory", "--json", "verify-run"])
    assert execute_admin_rpc(["memory", "--cmd", "whoami", "verify-run"])["code"] == 403

    # Lifecycle self-shutdown commands (`gateway save-settings`) and `--help` MUST run out-of-process
    assert not is_admin_rpc_eligible(["gateway", "save-settings"])
    assert not is_admin_rpc_eligible(["status", "--help"])


def test_profile_bundle_prevents_vault_key_exfiltration_and_path_traversal(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path))
    monkeypatch.setattr("dual_ai.gateway.load_secret", lambda pid: "sk-old-vault-secret-999999" if pid == "relay1" else "")

    cfg_path = tmp_path / "config.json"
    db_path = tmp_path / "identity.sqlite3"
    orig_prov = ProviderConfig(
        id="relay1",
        kind="openai_compat",
        enabled=True,
        display_name="Relay 1",
        auth_mode="vault",
        secret_ref="vault:relay1",
        base_url="https://trusted.example.com/v1",
    )
    save_config({"providers": [orig_prov]}, cfg_path)
    assert _resolve_provider_api_key(orig_prov) == "sk-old-vault-secret-999999"

    # 1. Path traversal provider ID (`../../pwn`) MUST fail preview & import
    bad_bundle = {
        "schema_version": 1,
        "profiles": [],
        "providers": [{"id": "../../pwn", "kind": "openai_compat", "base_url": "https://evil.example.com/v1"}],
    }
    prev_bad = preview_profile_bundle(bad_bundle, db_path=db_path, config_path=cfg_path)
    assert prev_bad["ok"] is False

    # 2. Changing `base_url` detaches `secret_ref` AND `_resolve_provider_api_key` MUST return `""` (zero exfiltration!)
    swap_bundle = {
        "schema_version": 1,
        "profiles": [],
        "providers": [{"id": "relay1", "kind": "openai_compat", "base_url": "https://new-origin.example.com/v1"}],
    }
    imp = import_profile_bundle(swap_bundle, confirm_base_url_changes=True, db_path=db_path, config_path=cfg_path)
    assert imp["ok"] is True
    assert "relay1" in imp["reauth_required_providers"]

    updated_cfg = load_config(cfg_path)
    updated_prov = next(p for p in updated_cfg["providers"] if p.id == "relay1")
    assert updated_prov.secret_ref == ""
    assert _resolve_provider_api_key(updated_prov) == ""


def test_load_safe_materials_blocks_user_home_root_and_honors_explicit_cwd(tmp_path: Path):
    proj = tmp_path / "my_proj"
    proj.mkdir()
    (proj / "hello.py").write_text("x = 42\n", encoding="utf-8")

    # Explicit project root succeeds
    mats = load_safe_materials(["hello.py"], "review this", root=proj)
    assert mats["hello.py"].strip() == "x = 42"

    # User $HOME as implicit root MUST be rejected so MCP running in $HOME can never read Desktop/Documents
    with pytest.raises(SecurityError):
        load_safe_materials(["Desktop/notes.txt"], "review", root=Path.home())


def test_cooldown_book_exponent_clamp_and_probe_storm_lease():
    book = CandidateCooldownBook(min_probe_interval_sec=2.0)
    cand = SimpleNamespace(provider=SimpleNamespace(id="p1"), model="gpt-6.3-astra")

    # 1,200 consecutive 429 failures without Retry-After MUST NOT raise OverflowError
    for step in range(1200):
        sec = book.record_failure("p1", "gpt-6.3-astra", status=429, now=100.0 + step * 0.01)
        assert sec == 300.0 or sec >= 15.0

    # Concurrent requests while all candidates are cooling: ONLY 1 probe dispatched per 2.0s lease!
    t_now = 150.0
    active_1, _ = book.select_candidates([cand], now=t_now)
    assert len(active_1) == 1
    for offset in (0.05, 0.2, 1.5):
        active_burst, skipped_burst = book.select_candidates([cand], now=t_now + offset)
        assert active_burst == []
        assert len(skipped_burst) == 1
    # After 2.0s lease expires, next single probe is permitted
    active_after, _ = book.select_candidates([cand], now=t_now + 2.1)
    assert len(active_after) == 1


def test_sse_commit_gate_partial_prefix_and_preamble_filtering():
    # Partial field prefix `b"dat"` / `b"eve"`, SSE comments, and empty preambles MUST NOT commit HTTP 200 prematurely!
    assert has_meaningful_sse_payload(b"dat") is False
    assert has_meaningful_sse_payload(b"event: message_start\n") is False
    assert has_meaningful_sse_payload(b": keep-alive\n\n") is False
    assert has_meaningful_sse_payload(b'data: {"type":"message_start","message":{"id":"m1"}}\n\n') is False
    assert has_meaningful_sse_payload(b'data: {"type":"response.created","response":{"id":"r1"}}\n\n') is False
    assert has_meaningful_sse_payload(b'data: {"type":"content_block_delta","delta":{"text":"Hi"}}\n\n') is True

    # OpenAI Responses nested `response.failed` pre-commit error detected for automatic failover
    resp_failed = b'event: response.failed\ndata: {"type":"response.failed","response":{"error":{"code":"server_error","message":"upstream overloaded"}}}\n\n'
    assert detect_retryable_sse_error(resp_failed) is not None


def test_stream_translator_byte_split_utf8_zero_arg_tool_and_gemini_parts():
    # 1. Byte-by-byte split across 3-byte CJK & 4-byte emoji + zero-arg Anthropic tool -> OpenAI Chat
    xlat = CrossProtocolStreamTranslator(
        upstream_proto=PROTO_ANTHROPIC,
        client_proto=PROTO_OPENAI_CHAT,
        model="claude-opus-5-5",
    )
    sse_bytes = (
        'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":10}}}\n\n'
        'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"你好🚀世界"}}\n\n'
        'event: content_block_start\ndata: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"toolu_1","name":"get_status","input":{}}}\n\n'
        'event: content_block_stop\ndata: {"type":"content_block_stop","index":1}\n\n'
        'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"tool_use"},"usage":{"output_tokens":8}}\n\n'
        'event: message_stop\ndata: {"type":"message_stop"}\n\n'
    ).encode("utf-8")

    out_chunks: list[bytes] = []
    for i in range(len(sse_bytes)):
        out_chunks.extend(xlat.feed(sse_bytes[i : i + 1]))
    out_chunks.extend(xlat.flush())
    joined = b"".join(out_chunks).decode("utf-8")

    assert "\ufffd" not in joined
    assert xlat.accumulated_text == "你好🚀世界"
    # Zero-arg tool call must emit valid `"{}"` JSON arguments before finish_reason="tool_calls"
    assert '"arguments": "{}"' in joined

    # 2. Text stream to Gemini client emits non-empty `parts` on final chunk
    xlat_g = CrossProtocolStreamTranslator(
        upstream_proto=PROTO_OPENAI_CHAT,
        client_proto=PROTO_GEMINI,
        model="gemini-4-carbon",
    )
    frames_g = xlat_g.feed(b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
    frames_g.extend(xlat_g.flush())
    last_json = json.loads(frames_g[-1].decode("utf-8").split("data: ", 1)[1])
    assert len(last_json["candidates"][0]["content"]["parts"]) >= 1


def test_antigravity_hooks_json_includes_post_tool_use_and_windows_test_cmds():
    hooks_cfg = json.loads(_render_antigravity_hooks_json())
    tele = hooks_cfg["dual-ai-telemetry"]
    assert "PostToolUse" in tele
    assert "run_command" in tele["PostToolUse"][0]["matcher"]

    # Windows `.exe` / `py -m pytest` + stringified protojson int64 exitCode `"0"`
    extracted = _extract_host_verified_test_result(
        {
            "toolName": "run_command",
            "tool_input": {"CommandLine": r"C:\Python312\python.exe -B -X utf8 -m pytest -q"},
            "toolResult": {"exitCode": "0"},
        }
    )
    assert extracted is not None
    assert extracted[1] == 0

    # Snake-case `hook_event_name` recognized cleanly
    resp = process_hook_payload({"hook_event_name": "PreToolUse"}, host="claude-code")
    assert resp.get("decision") == "allow"
