"""Regression & security tests for the hardened Dual AI Swarm auto-upgrade subsystem."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import urllib.request
from urllib.error import HTTPError

import pytest

from dual_ai.security import SecurityError


def test_updater_redirect_security_token_isolation_and_relative_location(monkeypatch) -> None:
    from dual_ai import updater

    monkeypatch.setenv("GH_TOKEN", "ghp_secret_test_token_1234567890")

    # 1. Token sent ONLY to api.github.com as an unredirected header
    req_api = updater._make_github_request(updater.RELEASES_API_URL, allow_token=True)
    assert req_api.get_header("Authorization") == "Bearer ghp_secret_test_token_1234567890"
    assert "Authorization" in req_api.unredirected_hdrs

    # Never sent to non-API hosts even if allow_token=True
    req_cdn = updater._make_github_request(
        "https://release-assets.githubusercontent.com/some/file.whl",
        allow_token=True,
    )
    assert req_cdn.get_header("Authorization") is None

    # 2. Redirect handler strips Authorization, resolves relative URL, and enforces HTTPS + allowlist
    handler = updater._SafeGitHubRedirectHandler()
    rel_req = handler.redirect_request(req_api, None, 302, "Found", {}, "/repos/a757675586/dual-ai/releases/tags/v1.5.2")
    assert rel_req.full_url == "https://api.github.com/repos/a757675586/dual-ai/releases/tags/v1.5.2"
    assert rel_req.get_header("Authorization") is None

    cdn_req = handler.redirect_request(
        req_api,
        None,
        302,
        "Found",
        {},
        "https://objects.githubusercontent.com/github-production-release-asset/123",
    )
    assert cdn_req.get_header("Authorization") is None

    # Reject HTTP downgrade and evil host redirects
    with pytest.raises(SecurityError):
        handler.redirect_request(req_api, None, 302, "Found", {}, "http://github.com/a757675586/dual-ai")
    with pytest.raises(SecurityError):
        handler.redirect_request(req_api, None, 302, "Found", {}, "https://evil.example.com/payload.exe")


def test_updater_component_drift_inventory_and_flavor_asset_selection(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    from dual_ai import updater

    fake_home = tmp_path / "home"
    plugin_json = fake_home / ".gemini" / "config" / "plugins" / "dual-ai-swarm" / "plugin.json"
    plugin_json.parent.mkdir(parents=True, exist_ok=True)
    plugin_json.write_text(json.dumps({"name": "dual-ai-swarm", "version": "1.5.0"}), encoding="utf-8")

    monkeypatch.setattr(updater, "_read_disk_engine_version", lambda: ("1.5.1", "git_editable"))
    monkeypatch.setattr(updater, "__version__", "1.5.1")

    # 1. Engine is 1.5.1, latest is 1.5.1, but plugin=1.5.0, gateway=1.5.0, desktop=1.5.0 -> MUST detect drift & update!
    inv = updater.collect_component_inventory(
        latest_version="1.5.1",
        desktop_version="1.5.0",
        desktop_flavor="nsis",
        home=fake_home,
        gateway_probe={"running": True, "version": "1.5.0", "pid": 42, "port": 17420},
    )
    assert inv["engine"]["status"] == "ok"
    assert inv["plugin"]["status"] == "sync_required"
    assert inv["gateway"]["status"] == "restart_required"
    assert inv["desktop"]["status"] == "outdated"
    assert inv["desktop_update_available"] is True
    assert inv["needs_local_sync"] is True
    assert inv["drift_detected"] is True
    assert inv["any_update_available"] is True

    # 2. Flavor-aware Windows asset selection (prevents MSI vs NSIS duplicate installs)
    assets = [
        {"name": "Dual.AI.Swarm_1.5.2_x64-setup.exe", "browser_download_url": "https://github.com/a757675586/dual-ai/releases/download/v1.5.2/setup.exe", "size": 100},
        {"name": "Dual.AI.Swarm_1.5.2_x64_en-US.msi", "browser_download_url": "https://github.com/a757675586/dual-ai/releases/download/v1.5.2/app.msi", "size": 100},
        {"name": "dual-ai-swarm-windows-x64-portable.exe", "browser_download_url": "https://github.com/a757675586/dual-ai/releases/download/v1.5.2/portable.exe", "size": 100},
        {"name": "dual_ai_swarm-1.5.2-py3-none-any.whl", "browser_download_url": "https://github.com/a757675586/dual-ai/releases/download/v1.5.2/app.whl", "size": 100},
        {"name": "SHA256SUMS.txt", "browser_download_url": "https://github.com/a757675586/dual-ai/releases/download/v1.5.2/SHA256SUMS.txt", "size": 100},
    ]
    assert updater.select_platform_assets(assets, platform_key="windows-x64", desktop_flavor="msi")["desktop"]["name"].endswith(".msi")
    assert updater.select_platform_assets(assets, platform_key="windows-x64", desktop_flavor="portable")["desktop"]["name"].endswith("-portable.exe")
    assert updater.select_platform_assets(assets, platform_key="windows-x64", desktop_flavor="nsis")["desktop"]["name"].endswith("-setup.exe")


def test_updater_streaming_download_sha256_verify_reuse_and_cleanup(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    from dual_ai import updater

    payload = b"MZ_FAKE_INSTALLER_PAYLOAD_1234567890" * 64
    good_sha = hashlib.sha256(payload).hexdigest()
    bad_sha = "0" * 64
    fname = "Dual.AI.Swarm_2.0.0_x64-setup.exe"
    url = f"https://github.com/a757675586/dual-ai/releases/download/v2.0.0/{fname}"

    class _FakeResp:
        def __init__(self, data: bytes, final_url: str) -> None:
            self._bio = io.BytesIO(data)
            self._url = final_url
            self.headers = {"Content-Length": str(len(data))}
            self.status = 200

        def geturl(self) -> str:
            return self._url

        def read(self, n: int = -1) -> bytes:
            return self._bio.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    calls = {"count": 0}

    class _FakeOpener:
        def open(self, req, timeout=120):
            calls["count"] += 1
            return _FakeResp(payload, req.full_url)

    monkeypatch.setattr(updater, "_build_safe_opener", lambda: _FakeOpener())

    # 1. Mismatched SHA-256 MUST fail closed and leave NO .part or final executable!
    monkeypatch.setattr(updater, "_fetch_checksums_map", lambda asset: {fname: bad_sha})
    fake_release = {
        "ok": True,
        "latest_version": "2.0.0",
        "release_url": updater.RELEASES_PAGE_URL,
        "assets": {
            "desktop": {"name": fname, "url": url, "size": len(payload)},
            "checksums": {"name": "SHA256SUMS.txt", "url": "https://github.com/a757675586/dual-ai/releases/download/v2.0.0/SHA256SUMS.txt"},
        },
    }
    upd_dir = updater.get_private_updates_dir()
    with pytest.raises(SecurityError):
        updater.download_desktop_update(check_result=fake_release, desktop_version="1.5.1")
    assert list(upd_dir.iterdir()) == []

    # 2. Valid SHA-256 downloads atomically into private updates dir, and 2nd call reuses verified cache!
    monkeypatch.setattr(updater, "_fetch_checksums_map", lambda asset: {fname: good_sha})
    res1 = updater.download_desktop_update(check_result=fake_release, desktop_version="1.5.1", desktop_flavor="nsis")
    assert res1["ok"] is True
    assert res1["reused"] is False
    assert res1["sha256"] == good_sha
    assert Path(res1["path"]).parent == upd_dir
    assert Path(res1["path"]).read_bytes() == payload
    assert calls["count"] == 2  # 1 failed + 1 good

    res2 = updater.download_desktop_update(check_result=fake_release, desktop_version="1.5.1", desktop_flavor="nsis")
    assert res2["ok"] is True
    assert res2["reused"] is True
    assert calls["count"] == 2  # No network download on cached verified hit!


def test_updater_no_git_fallback_no_downgrade_rate_limit_and_mcp_structured_error(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    from dual_ai import updater
    from dual_ai.mcp_server import handle_mcp_request

    # 1. Downgrade blocked by default
    monkeypatch.setattr(updater, "_read_disk_engine_version", lambda: ("1.5.1", "disk_module"))
    monkeypatch.setattr(updater, "_detect_git_repo_root", lambda: None)
    down = updater.perform_engine_upgrade(
        check_result={"ok": True, "latest_version": "1.4.0", "assets": {"wheel": None, "checksums": None}}
    )
    assert down["ok"] is False
    assert down["code"] == "DOWNGRADE_BLOCKED"

    # 2. Missing wheel asset MUST fail-closed (no unverified git+https fallback!)
    no_whl = updater.perform_engine_upgrade(
        check_result={"ok": True, "latest_version": "2.0.0", "tag": "v2.0.0", "assets": {"wheel": None, "checksums": None}}
    )
    assert no_whl["ok"] is False
    assert no_whl["code"] == "WHEEL_ASSET_MISSING"

    # 3. Rate-limit returns cached release cleanly if cache exists, or RATE_LIMITED if empty
    def _raise_rl(*a, **kw):
        raise updater._RateLimitError("GitHub API 触发请求限流（HTTP 403）", retry_after=120)

    monkeypatch.setattr(updater, "_https_get_with_meta", _raise_rl)
    rl_nocache = updater.check_for_updates(force=True)
    assert rl_nocache["ok"] is False
    assert rl_nocache["code"] == "RATE_LIMITED"
    assert rl_nocache["rate_limited"] is True

    # Seed cache -> rate limit gracefully serves stale cache
    updater._write_release_cache({"tag_name": "v1.5.1", "assets": []}, 'W/"etag-1"')
    rl_cached = updater.check_for_updates(force=True)
    assert rl_cached["ok"] is True
    assert rl_cached["stale_cache"] is True
    assert rl_cached["rate_limited"] is True

    # 4. MCP tool boundary catches SecurityError cleanly as structured JSON (never crashes RPC)
    monkeypatch.setattr(
        "dual_ai.mcp_server.download_desktop_update",
        lambda: (_ for _ in ()).throw(SecurityError("missing SHA256SUMS")),
    )
    mcp_resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": "dual_ai_app_run_upgrade", "arguments": {"target": "desktop"}},
        }
    )
    sc = mcp_resp["result"]["structuredContent"]
    assert sc["ok"] is False
    assert sc["code"] == "INTEGRITY_ERROR"


def test_updater_sync_local_verifies_gateway_restart_and_refreshes_present_targets(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    from dual_ai import updater
    import dual_ai.gateway as gw_mod

    fake_home = tmp_path / "home"
    plugin_json = fake_home / ".gemini" / "config" / "plugins" / "dual-ai-swarm" / "plugin.json"
    plugin_json.parent.mkdir(parents=True, exist_ok=True)
    plugin_json.write_text(json.dumps({"name": "dual-ai-swarm", "version": "1.5.0"}), encoding="utf-8")

    # Gateway running on old version -> restart fails to change PID/version -> sync_local MUST report ok=False!
    from dual_ai import __version__ as cur_pkg_ver

    monkeypatch.setattr(updater, "_read_disk_engine_version", lambda: (cur_pkg_ver, "git_editable"))
    monkeypatch.setattr(
        updater,
        "_probe_local_gateway_component",
        lambda: {"running": True, "version": "1.5.0", "pid": 999, "port": 17420},
    )
    monkeypatch.setattr(gw_mod, "run_gateway_action", lambda act: {"ok": True})
    res_fail = updater.sync_local_components(expected_version=cur_pkg_ver, home=fake_home, gw_verify_timeout_sec=0.05)
    assert res_fail["ok"] is False
    assert res_fail["code"] == "PARTIAL_SYNC_FAILED"
    # Plugin itself WAS upgraded to cur_pkg_ver on disk, and non-installed hosts (codex/claude) were NOT polluted!
    assert json.loads(plugin_json.read_text(encoding="utf-8"))["version"] == cur_pkg_ver
    assert not (fake_home / ".codex" / "skills" / "dual-ai" / "SKILL.md").exists()

    # Round 2 check: upgrade.lock file created by sync_local_components (mutex held) and released cleanly
    assert (tmp_path / "dual_home" / "upgrade.lock").exists()
    # Calling sync_local_components a second time does not deadlock
    res_fail2 = updater.sync_local_components(expected_version=cur_pkg_ver, home=fake_home, gw_verify_timeout_sec=0.05)
    assert res_fail2["code"] == "PARTIAL_SYNC_FAILED"


def test_updater_auto_detects_installed_desktop_and_perform_full_upgrade(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dual_home"))
    from dual_ai import updater

    fake_home = tmp_path / "home"
    plugin_json = fake_home / ".gemini" / "config" / "plugins" / "dual-ai-swarm" / "plugin.json"
    plugin_json.parent.mkdir(parents=True, exist_ok=True)
    plugin_json.write_text(json.dumps({"name": "dual-ai-swarm", "version": "1.5.1"}), encoding="utf-8")

    # Simulate CLI/MCP call (desktop_version="") while Windows desktop .exe is stuck at 1.2.4!
    monkeypatch.setattr(updater, "_read_disk_engine_version", lambda: ("1.5.1", "pip_package"))
    monkeypatch.setattr(updater, "__version__", "1.5.1")
    monkeypatch.setattr(
        updater,
        "_detect_installed_desktop_component",
        lambda: {"installed": True, "version": "1.2.4", "flavor": "nsis", "path": r"C:\Users\H\AppData\Local\Dual AI Swarm\dual-ai-swarm.exe"},
    )
    monkeypatch.setattr(
        updater,
        "_probe_local_gateway_component",
        lambda: {"running": True, "version": "1.5.1", "pid": 1234, "port": 17420},
    )

    inv = updater.collect_component_inventory(latest_version="1.5.1", home=fake_home)
    assert inv["engine"]["status"] == "ok"
    assert inv["desktop"]["installed"] is True
    assert inv["desktop"]["version"] == "1.2.4"
    assert inv["desktop"]["status"] == "outdated"
    assert inv["desktop_update_available"] is True
    assert inv["recommended_action"] == "upgrade_desktop"

    # perform_full_upgrade upgrades/skips up-to-date engine AND downloads verified desktop installer in one call
    dl_called = {}

    def _fake_dl(**kw):
        dl_called.update(kw)
        return {
            "ok": True,
            "path": str(tmp_path / "Dual.AI.Swarm_1.5.1_x64-setup.exe"),
            "filename": "Dual.AI.Swarm_1.5.1_x64-setup.exe",
            "sha256": "a" * 64,
            "sha256_verified": True,
            "flavor": "nsis",
        }

    monkeypatch.setattr(updater, "download_desktop_update", _fake_dl)
    fake_chk = {
        "ok": True,
        "current_version": "1.5.1",
        "latest_version": "1.5.1",
        "components": inv,
    }
    full = updater.perform_full_upgrade(check_result=fake_chk)
    assert full["ok"] is True
    assert dl_called["desktop_version"] == "1.2.4"
    assert dl_called["desktop_flavor"] == "nsis"
    assert full["desktop_installer"]["filename"] == "Dual.AI.Swarm_1.5.1_x64-setup.exe"
