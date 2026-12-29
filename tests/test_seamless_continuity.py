"""End-to-end tests for v1.6.2 seamless multi-model continuity, zero-touch cross-machine bootstrap,
full unredacted collaboration blackboard, lazy status probing, and strict zero-duplicate-quota guards.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from dual_ai.blackboard import (
    clear_workspace_blackboard,
    collect_git_workspace_snapshot,
    format_proportional_stage_context,
    inspect_workspace_blackboard,
    invalidate_git_snapshot_cache,
    smart_preserve_context,
)
from dual_ai.installer import (
    bootstrap_environment,
    install_hosts,
    register_host_mcps,
    uninstall_hosts,
)
from dual_ai.mcp_server import handle_mcp_request
from dual_ai.orchestrator import DualAIOrchestrator
from dual_ai.providers.base import ProviderAdapter, ProviderLimitReached, ProviderUnavailable
from dual_ai.types import ModelCapabilities, ProviderConfig, ProviderStatus


class _RecordingAdapter(ProviderAdapter):
    def __init__(
        self,
        pid: str,
        alias: str,
        family: str,
        slug: str,
        *,
        auth_mode: str = "oauth",
        reply_fn=None,
    ) -> None:
        super().__init__(ProviderConfig(id=pid, kind="openai_compat", family=family, auth_mode=auth_mode))
        self._alias = alias
        self._family = family
        self._slug = slug
        self._auth_mode = auth_mode
        self._reply_fn = reply_fn
        self.status_calls = 0
        self.prompts: list[str] = []

    def check_status(self) -> ProviderStatus:
        self.status_calls += 1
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
            auth_mode=self._auth_mode,
            models=[cap],
            flagship=self._slug,
            fast=self._slug,
        )

    def invoke(self, prompt: str, *, model: str, effort: str | None = None, timeout_sec: int | None = None) -> tuple[str, str]:
        self.prompts.append(prompt)
        if self._reply_fn is not None:
            return model, self._reply_fn(prompt, model, effort)
        return model, f"[{self._alias}] done"


def test_unredacted_blackboard_handoff_git_snapshot_and_workspace_isolation(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    invalidate_git_snapshot_cache()

    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    repo_a.mkdir()
    repo_b.mkdir()

    # Initialize real Git repo in repo_a to test single-call status + untracked files + clean-tree 0-token skip
    subprocess.run(["git", "init"], cwd=str(repo_a), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(repo_a), check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(repo_a), check=True)
    auth_py = repo_a / "auth.py"
    raw_secret_token = "sk-1234567890abcdefghijklmnop"
    raw_bearer = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload"
    auth_py.write_text(f'TEST_KEY = "{raw_secret_token}"\n', encoding="utf-8")
    subprocess.run(["git", "add", "auth.py"], cwd=str(repo_a), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo_a), check=True, stdout=subprocess.DEVNULL)

    # Clean tree -> empty string (0 wasted tokens!)
    invalidate_git_snapshot_cache()
    assert collect_git_workspace_snapshot(repo_a, use_cache=False) == ""

    # Create untracked file + modify tracked file -> snapshot shows BOTH without redacting
    (repo_a / "new_handler.py").write_text("def handle(): pass\n", encoding="utf-8")
    auth_py.write_text(f'TEST_KEY = "{raw_secret_token}"\nHEADER = "{raw_bearer}"\n', encoding="utf-8")
    invalidate_git_snapshot_cache()
    snap = collect_git_workspace_snapshot(repo_a, use_cache=False)
    assert "auth.py" in snap
    assert "new_handler.py" in snap

    codex = _RecordingAdapter(
        "codex",
        "codex",
        "codex",
        "gpt-6.3-astra",
        reply_fn=lambda p, m, e: f"Implemented auth patch with {raw_secret_token} and {raw_bearer}",
    )
    opus = _RecordingAdapter("opus", "opus", "claude", "claude-opus-5-5-high")
    neon = _RecordingAdapter("neon", "neon", "gemini", "gemini-4-neon-high")
    orch = DualAIOrchestrator(
        {"hud": {"enabled": False}, "providers": []},
        adapters={"codex": codex, "opus": opus, "neon": neon},
    )

    # Turn 1: MCP consult to Codex with auth.py attached -> full unredacted file & response preserved!
    mcp_r1 = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "dual_ai_consult",
                "arguments": {
                    "brief": "检查 auth.py 鉴权头实现",
                    "mode": "build",
                    "model": "codex",
                    "current": "neon",
                    "files": ["auth.py"],
                    "cwd": str(repo_a),
                    "conversation_id": "conv_1",
                },
            },
        },
        orchestrator=orch,
    )
    out1 = json.loads(mcp_r1["result"]["content"][0]["text"])
    assert raw_secret_token in out1["response"]
    assert raw_bearer in out1["response"]
    assert "[REDACTED]" not in out1["response"]
    # Structured UI events remain redacted for browser/webview safety
    ev_str = json.dumps(mcp_r1["result"]["structuredContent"]["events"], ensure_ascii=False)
    assert raw_secret_token not in ev_str

    # Turn 2: Consult Claude Opus in same repo_a -> Opus sees full unredacted Turn 1 Codex output + Git changes!
    r2 = orch.consult(
        "接力审查刚才 Codex 的鉴权改动",
        mode="review",
        leader="antigravity",
        current="neon",
        target="opus",
        cwd=repo_a,
        conversation_id="conv_1",
        emit_hud=False,
    )
    assert r2["selected"] == "opus"
    opus_prompt = opus.prompts[-1]
    assert raw_secret_token in opus_prompt
    assert raw_bearer in opus_prompt
    assert "new_handler.py" in opus_prompt

    # Debate in repo_a: sees Git workspace changes, but stays 100% blind to prior model conclusions!
    opus.prompts.clear()
    orch.debate("独立评估鉴权架构", leader="antigravity", current="neon", cwd=repo_a, emit_hud=False)
    assert "new_handler.py" in opus.prompts[-1]
    assert "Implemented auth patch" not in opus.prompts[-1]

    # Different workspace repo_b -> 100% isolated (0 leak from repo_a!)
    opus.prompts.clear()
    orch.consult("另一个项目的问题", mode="review", leader="antigravity", current="neon", target="opus", cwd=repo_b, emit_hud=False)
    assert raw_secret_token not in opus.prompts[-1]
    assert "new_handler.py" not in opus.prompts[-1]

    # Inspect & clear workspace blackboard
    insp = inspect_workspace_blackboard(cwd=repo_a)
    assert insp["entry_count"] >= 2
    cleared = clear_workspace_blackboard(cwd=repo_a)
    assert cleared["cleared"] is True
    assert inspect_workspace_blackboard(cwd=repo_a)["entry_count"] == 0


def test_lazy_status_probe_and_zero_duplicate_quota_guards(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))

    # 1. Happy path `consult(target="codex")`: ONLY codex is probed (0ms wasted probing opus/neon!)
    codex_ok = _RecordingAdapter("codex", "codex", "codex", "gpt-6.3-astra")
    opus_ok = _RecordingAdapter("opus", "opus", "claude", "claude-opus-5-5-high")
    neon_ok = _RecordingAdapter("neon", "neon", "gemini", "gemini-4-neon-high")
    orch_fast = DualAIOrchestrator(
        {"hud": {"enabled": False}, "providers": []},
        adapters={"codex": codex_ok, "opus": opus_ok, "neon": neon_ok},
    )
    res_fast = orch_fast.consult("写一个解析器", mode="build", leader="antigravity", current="neon", target="codex", emit_hud=False)
    assert res_fast["selected"] == "codex"
    assert codex_ok.status_calls == 1
    assert opus_ok.status_calls == 0
    assert neon_ok.status_calls == 0

    # 2. Pre-inference 429 quota limit (`ProviderLimitReached` -> 0 tokens spent):
    # Lazily probes backups, NEVER routes back to `current="neon"` or unauthorized paid API, hands off to `opus`!
    def _raise_429(p, m, e):
        raise ProviderLimitReached("Codex 5h quota exhausted (HTTP 429)")

    codex_429 = _RecordingAdapter("codex", "codex", "codex", "gpt-6.3-astra", reply_fn=_raise_429)
    opus_backup = _RecordingAdapter("opus", "opus", "claude", "claude-opus-5-5-high")
    neon_self = _RecordingAdapter("neon", "neon", "gemini", "gemini-4-neon-high")
    paid_relay = _RecordingAdapter("paid-api", "sonnet", "claude", "claude-sonnet-paid", auth_mode="api_key")
    orch_failover = DualAIOrchestrator(
        {
            "hud": {"enabled": False},
            "allow_paid_fallback": False,
            "routing": {"pool_mode": "subscription_first", "allow_target_reroute": True},
            "providers": [],
        },
        adapters={"codex": codex_429, "opus": opus_backup, "neon": neon_self, "paid-api": paid_relay},
    )
    res_fo = orch_failover.consult("审查并发锁", mode="review", leader="antigravity", current="neon", target="codex", emit_hud=False)
    assert res_fo["selected"] == "opus"
    assert res_fo["rerouted_from"] == "codex"
    assert res_fo["degraded"] is True
    assert neon_self.prompts == []  # Strictly respected `current="neon"` block!
    assert paid_relay.prompts == []  # Strictly respected `subscription_first` billing guard!

    # 3. ANTI-DOUBLE-BILLING GUARD A:
    # Metered relay (`auth_mode="custom_gateway"` / `"api_key"`) TimeoutExpired MUST NEVER auto-dispatch a second model!
    def _raise_timeout(p, m, e):
        raise subprocess.TimeoutExpired(cmd="codex", timeout=140)

    codex_metered_to = _RecordingAdapter("codex", "codex", "codex", "gpt-6.3-astra", auth_mode="custom_gateway", reply_fn=_raise_timeout)
    opus_untouched = _RecordingAdapter("opus", "opus", "claude", "claude-opus-5-5-high", auth_mode="oauth")
    orch_to = DualAIOrchestrator(
        {"hud": {"enabled": False}, "providers": []},
        adapters={"codex": codex_metered_to, "opus": opus_untouched},
    )
    res_to = orch_to.consult("重型推理任务", mode="build", leader="antigravity", current="neon", emit_hud=False)
    assert res_to["selected"] is None
    assert "防重复扣费" in " ".join(res_to["notices"])
    assert len(codex_metered_to.prompts) == 1
    assert opus_untouched.prompts == []  # ZERO second-model duplicate billing on metered relay timeout!

    # And even on OAuth CLI hang, it NEVER retries the same family/provider or escalates to a metered API!
    codex_oauth_to = _RecordingAdapter("codex", "codex", "codex", "gpt-6.3-astra", auth_mode="oauth", reply_fn=_raise_timeout)
    paid_backup = _RecordingAdapter("paid-relay", "opus", "claude", "claude-opus-paid", auth_mode="api_key")
    orch_oauth_no_paid = DualAIOrchestrator(
        {"hud": {"enabled": False}, "allow_paid_fallback": True, "providers": []},
        adapters={"codex": codex_oauth_to, "paid-relay": paid_backup},
    )
    res_no_paid = orch_oauth_no_paid.consult("OAuth 超时不升付费测试", mode="build", leader="antigravity", current="neon", emit_hud=False)
    assert res_no_paid["selected"] is None
    assert paid_backup.prompts == []

    sw_to = orch_to.swarm("四阶段流水线超时防重扣测试", leader="antigravity", current="neon", emit_hud=False)
    assert sw_to.get("error")
    # Stage 1 (`plan` -> opus) ran once; Stage 2 (`route` -> codex) timed out and did NOT re-invoke opus!
    assert len(opus_untouched.prompts) == 1

    # 4. ANTI-DOUBLE-BILLING GUARD B: Post-invoke telemetry disk error MUST NOT lose response or re-invoke model!
    codex_once = _RecordingAdapter("codex", "codex", "codex", "gpt-6.3-astra")
    opus_once = _RecordingAdapter("opus", "opus", "claude", "claude-opus-5-5-high")
    orch_disk = DualAIOrchestrator(
        {"hud": {"enabled": False}, "providers": []},
        adapters={"codex": codex_once, "opus": opus_once},
        persist_telemetry=True,
    )
    monkeypatch.setattr("dual_ai.orchestrator.record_usage", lambda **kw: (_ for _ in ()).throw(OSError("sqlite disk full")))
    res_disk = orch_disk.consult("写函数", mode="build", leader="antigravity", current="neon", emit_hud=False)
    assert res_disk["selected"] == "codex"
    assert len(codex_once.prompts) == 1
    assert opus_once.prompts == []


def test_proportional_swarm_context_and_balanced_code_fences():
    long_code = "### Plan Header\n" + ("step line\n" * 400) + "```python\ndef final_solution():\n" + ("    x = 1\n" * 400) + "    return 42\n```"
    preserved = smart_preserve_context(long_code, max_chars=1800)
    assert "### Plan Header" in preserved
    assert "return 42" in preserved
    # Code fences must remain balanced (even count of ``` lines)
    fence_lines = [ln for ln in preserved.splitlines() if ln.strip().startswith("```")]
    assert len(fence_lines) % 2 == 0

    stages = [
        {"stage": "plan", "alias": "carbon", "model": "gemini-4-carbon", "response": "PLAN_ANCHOR_START\n" + ("p\n" * 6000) + "PLAN_ANCHOR_END"},
        {"stage": "route", "alias": "codex", "model": "gpt-6.3-astra", "response": "ROUTE_START\n" + ("r\n" * 6000) + "ROUTE_END"},
        {"stage": "review", "alias": "opus", "model": "claude-opus-5-5", "response": "REVIEW_START\n" + ("v\n" * 6000) + "REVIEW_END"},
    ]
    ctx = format_proportional_stage_context(stages, total_budget=9000)
    # Stage 1 PLAN must NEVER be chopped off by Stages 2 & 3!
    assert "PLAN_ANCHOR_START" in ctx
    assert "PLAN_ANCHOR_END" in ctx
    assert "ROUTE_END" in ctx
    assert "REVIEW_END" in ctx


def test_cross_machine_bootstrap_ownership_and_paid_env_safety(monkeypatch, tmp_path: Path):
    fake_home = tmp_path / "new_pc_home"
    dai_home = fake_home / ".dual-ai"
    monkeypatch.setenv("DUAL_AI_HOME", str(dai_home))
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-should-not-auto-enable-1234567890")

    # Pre-seed a user-owned custom `dual-ai` MCP server in ~/.codex/config.toml — installer MUST NOT overwrite it!
    codex_cfg = fake_home / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True, exist_ok=True)
    codex_cfg.write_text(
        '[mcp_servers.dual-ai]\ncommand = "node"\nargs = ["my-custom-server.js"]\n',
        encoding="utf-8",
    )

    mcp_res = register_host_mcps(["codex"], home=fake_home)
    assert mcp_res["results"]["codex"]["status"] == "skipped_user_owned"
    assert mcp_res["owned_hosts"] == []
    assert "my-custom-server.js" in codex_cfg.read_text(encoding="utf-8")

    # Run zero-touch bootstrap on simulated new PC (without starting live daemon in test)
    bs = bootstrap_environment(force=True, start_gateway=False, link_mcp=False, home=fake_home)
    assert bs["ok"] is True
    assert (dai_home / "bin" / "dual-ai.cmd").is_file()
    assert (dai_home / "bin" / "dual-ai").is_file()
    assert (dai_home / "endpoint.env").is_file()
    # Cross-platform SKILL.md includes both PowerShell and POSIX instructions
    codex_skill = (fake_home / ".codex" / "skills" / "dual-ai" / "SKILL.md").read_text(encoding="utf-8")
    assert "macOS / Linux (POSIX Shell)" in codex_skill
    assert "Windows (PowerShell)" in codex_skill

    # Paid env API key discovered during silent bootstrap MUST be disabled & allow_paid_fallback=False!
    cfg_data = json.loads((dai_home / "config.json").read_text(encoding="utf-8"))
    or_prov = next((p for p in cfg_data["providers"] if p["id"] == "openrouter"), None)
    if or_prov is not None:
        assert or_prov["enabled"] is False
        assert or_prov["allow_paid_fallback"] is False

    # Uninstall sets uninstalled_by_user=True so silent background bootstrap respects user uninstall!
    un_res = uninstall_hosts(rollback=True, home=fake_home)
    assert un_res["ok"] is True
    assert "my-custom-server.js" in codex_cfg.read_text(encoding="utf-8")  # User-owned config untouched!
    bs_after_un = bootstrap_environment(force=False, start_gateway=False, link_mcp=False, home=fake_home)
    assert bs_after_un.get("skipped") == "uninstalled_by_user"
