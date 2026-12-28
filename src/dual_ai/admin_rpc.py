"""Privileged in-process Admin RPC dispatcher for Dual AI Local Proxy Gateway.

Allows the Tauri desktop app (via loopback-only direct TcpStream bypassing system proxies)
to execute Settings/status/usage/memory/profile operations in-process in milliseconds
with ZERO Python subprocess spawns, while strictly separating Admin privileges from
proxy forwarding tokens and Virtual API Keys.
"""
from __future__ import annotations

import contextlib
import io
import json
import threading
from typing import Any


_CLI_CAPTURE_LOCK = threading.Lock()

# Strict command allowlist for in-process Admin RPC.
# Lifecycle commands that stop/restart the gateway or replace the running package
# (`gateway start/stop/restart`, `upgrade --apply/--all/--sync-local/--download-desktop`)
# are intentionally excluded and continue running out-of-process via CLI.
_ALLOWED_COMMANDS = frozenset(
    {
        "status",
        "provider",
        "gateway",
        "update",
        "models",
        "usage",
        "codex",
        "antigravity",
        "memory",
        "profile",
        "key",
    }
)

_ALLOWED_GATEWAY_SUBCMDS = frozenset(
    {
        "status",
        "save-settings",
        "generate-token",
        "get-token",
        "install-hooks",
    }
)


def is_admin_rpc_eligible(args: list[str]) -> bool:
    """Return True only when `args` matches the safe in-process Admin RPC allowlist."""
    if not isinstance(args, list) or not args:
        return False
    cleaned = [str(a) for a in args]
    cmd = cleaned[0].strip().lower()
    if cmd not in _ALLOWED_COMMANDS:
        return False
    if cmd == "gateway":
        sub = cleaned[1].strip().lower() if len(cleaned) > 1 else ""
        return sub in _ALLOWED_GATEWAY_SUBCMDS
    if cmd == "update":
        # Only allow non-mutating update checks in-process
        return "--check" in cleaned and not any(
            f in cleaned for f in ("--apply", "--all", "--sync-local", "--download-desktop")
        )
    if cmd == "memory":
        sub = cleaned[1].strip().lower() if len(cleaned) > 1 else ""
        # Never run arbitrary user shell commands inside the gateway server process
        return sub != "verify-run"
    return True


def _try_lockfree_fast_path(args: list[str], *, live_health: dict[str, Any] | None = None) -> tuple[bool, Any]:
    """Handle the hottest read-only Settings/telemetry RPCs lock-free and concurrently."""
    cmd = args[0].strip().lower()
    sub = args[1].strip().lower() if len(args) > 1 else ""

    if cmd == "gateway" and sub == "status" and len(args) == 2:
        from dual_ai.gateway import get_gateway_runtime_status

        return True, get_gateway_runtime_status(health=live_health)

    if cmd == "provider" and sub == "presets" and len(args) == 2:
        from dual_ai.provider_store import list_presets
        from dual_ai.security import redact_obj

        return True, redact_obj(list_presets())

    if cmd == "usage" and sub == "stats":
        from dual_ai.antigravity_watcher import get_antigravity_usage_status
        from dual_ai.codex_watcher import get_codex_linkage_status
        from dual_ai.usage_store import get_usage_summary

        source_filter = "all"
        year: int | None = None
        i = 2
        while i < len(args):
            if args[i] == "--source" and i + 1 < len(args):
                source_filter = str(args[i + 1]).strip().lower() or "all"
                i += 2
            elif args[i] == "--year" and i + 1 < len(args):
                try:
                    year = int(args[i + 1])
                except ValueError:
                    year = None
                i += 2
            else:
                i += 1
        return True, {
            "ok": True,
            "usage": get_usage_summary(source_filter=source_filter, year=year),
            "codex_linkage": get_codex_linkage_status(),
            "antigravity_linkage": get_antigravity_usage_status(),
        }

    if cmd == "codex" and sub == "status" and len(args) == 2:
        from dual_ai.codex_watcher import get_codex_linkage_status

        return True, {"ok": True, "codex_linkage": get_codex_linkage_status()}

    if cmd == "antigravity" and sub == "status" and len(args) == 2:
        from dual_ai.antigravity_watcher import get_antigravity_usage_status

        return True, {"ok": True, "antigravity_linkage": get_antigravity_usage_status()}

    if cmd == "profile" and sub == "summary" and len(args) == 2:
        from dual_ai.identity_store import get_identity_summary
        from dual_ai.profile_bundle import list_profile_snapshots
        from dual_ai.security import redact_obj

        return True, redact_obj({**get_identity_summary(), "snapshots": list_profile_snapshots()})

    return False, None


def execute_admin_rpc(
    args: list[str],
    *,
    stdin_payload: str | None = None,
    allow_code_2: bool = False,
    live_health: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute an allowlisted Admin RPC command in-process and return structured envelope."""
    cleaned = [str(a) for a in (args or [])]
    if not is_admin_rpc_eligible(cleaned):
        return {"ok_rpc": False, "code": 403, "error": f"Admin RPC 不允许执行命令：{' '.join(cleaned[:2])}"}

    # 1. Zero-lock concurrent fast path for hot Settings/status reads (~1-5ms)
    try:
        handled, fast_data = _try_lockfree_fast_path(cleaned, live_health=live_health)
        if handled:
            return {"ok_rpc": True, "exit_code": 0, "data": fast_data}
    except Exception as exc:
        return {"ok_rpc": False, "code": 500, "error": str(exc)}

    # 2. In-process CLI handler dispatch (zero subprocess spawn, 100% parity with CLI)
    from dual_ai import cli as cli_mod

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    in_buf = io.StringIO(stdin_payload if stdin_payload is not None else "")
    exit_code = 0
    with _CLI_CAPTURE_LOCK:
        old_stdin = cli_mod.sys.stdin
        try:
            cli_mod.sys.stdin = in_buf
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                try:
                    cli_mod.main(cleaned)
                except SystemExit as sysex:
                    raw_c = sysex.code
                    exit_code = int(raw_c) if isinstance(raw_c, int) else (0 if raw_c is None else 1)
        except Exception as exc:
            return {"ok_rpc": False, "code": 500, "error": str(exc)}
        finally:
            cli_mod.sys.stdin = old_stdin

    stdout_txt = out_buf.getvalue().strip()
    stderr_txt = err_buf.getvalue().strip()
    if exit_code != 0 and not (allow_code_2 and exit_code == 2):
        msg = stderr_txt or stdout_txt or f"Admin RPC exited with code {exit_code}"
        return {"ok_rpc": False, "code": 500, "exit_code": exit_code, "error": msg}

    if not stdout_txt:
        return {"ok_rpc": True, "exit_code": exit_code, "data": {"ok": True}}
    try:
        parsed = json.loads(stdout_txt)
    except ValueError:
        return {"ok_rpc": False, "code": 500, "exit_code": exit_code, "error": f"非 JSON 输出：{stdout_txt[:240]}"}
    return {"ok_rpc": True, "exit_code": exit_code, "data": parsed}
