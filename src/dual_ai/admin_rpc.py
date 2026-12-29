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
        "generate-token",
        "get-token",
        "install-hooks",
    }
)

_ALLOWED_UPDATE_FLAGS = frozenset({"--check", "--force", "--json"})
_ALLOWED_UPDATE_VALUE_FLAGS = frozenset({"--desktop-version", "--desktop-flavor"})

_ALLOWED_MEMORY_SUBCMDS = frozenset(
    {
        "stats",
        "list",
        "inbox",
        "prefs",
        "promote",
        "retire",
        "purge",
        "apply_pref",
        "apply_pref_global",
        "pin_pref",
        "pin_pref_global",
        "mute_pref",
        "forget_pref",
        "record_override",
        "record_ignore",
    }
)
_ALLOWED_MEMORY_BOOL_FLAGS = frozenset({"--contradict", "--global", "--json"})
_ALLOWED_MEMORY_VALUE_FLAGS = frozenset({"--status", "--task-class", "--model", "--effort", "--scope"})


def _is_help_flag_or_abbrev(tok: str) -> bool:
    low = tok.lower()
    return low == "-h" or (low.startswith("--h") and "--help".startswith(low))


def is_admin_rpc_eligible(args: list[str]) -> bool:
    """Return True only when `args` matches the strict in-process Admin RPC allowlist."""
    if not isinstance(args, list) or not args:
        return False
    cleaned = [str(a).strip() for a in args]
    if any(not tok or _is_help_flag_or_abbrev(tok) for tok in cleaned):
        return False
    cmd = cleaned[0].lower()
    if cmd not in _ALLOWED_COMMANDS:
        return False
    if cmd == "gateway":
        # Exclude lifecycle/port mutations (`start`, `stop`, `restart`, `save-settings`) so they run out-of-process
        sub = cleaned[1].lower() if len(cleaned) > 1 else ""
        return sub in _ALLOWED_GATEWAY_SUBCMDS and not any(tok.startswith("--port") for tok in cleaned[2:])
    if cmd == "update":
        # Strict exact-token allowlist prevents argparse `allow_abbrev=True` bypasses (e.g. `--app` -> `--apply`)
        has_check = False
        idx = 1
        while idx < len(cleaned):
            tok = cleaned[idx].lower()
            if tok in _ALLOWED_UPDATE_FLAGS:
                if tok == "--check":
                    has_check = True
                idx += 1
            elif tok in _ALLOWED_UPDATE_VALUE_FLAGS:
                if idx + 1 >= len(cleaned) or cleaned[idx + 1].startswith("-"):
                    return False
                idx += 2
            else:
                return False
        return has_check
    if cmd == "memory":
        # Strict positional + exact-flag allowlist: blocks `verify-run`, `pause`, `resume`, `--cmd` (and `--cm` abbrevs),
        # and prevents flag-value spoofing such as `memory --scope stats pause`.
        if len(cleaned) < 2:
            return False
        sub = cleaned[1].lower()
        if sub not in _ALLOWED_MEMORY_SUBCMDS:
            return False
        idx = 2
        has_target = False
        while idx < len(cleaned):
            tok = cleaned[idx]
            low = tok.lower()
            if low in _ALLOWED_MEMORY_BOOL_FLAGS:
                idx += 1
            elif low in _ALLOWED_MEMORY_VALUE_FLAGS:
                if idx + 1 >= len(cleaned) or cleaned[idx + 1].startswith("-"):
                    return False
                idx += 2
            elif not tok.startswith("-") and not has_target:
                if low in ("verify-run", "pause", "resume"):
                    return False
                has_target = True
                idx += 1
            else:
                return False
        return True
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
    from dual_ai.security import redact_secrets

    cleaned = [str(a) for a in (args or [])]
    if not is_admin_rpc_eligible(cleaned):
        return {"ok_rpc": False, "code": 403, "error": f"Admin RPC 不允许执行命令：{' '.join(cleaned[:2])}"}

    # 1. Zero-lock concurrent fast path for hot Settings/status reads (~1-5ms)
    try:
        handled, fast_data = _try_lockfree_fast_path(cleaned, live_health=live_health)
        if handled:
            return {"ok_rpc": True, "exit_code": 0, "data": fast_data}
    except Exception as exc:
        return {"ok_rpc": False, "code": 500, "error": redact_secrets(str(exc))}

    # 2. In-process CLI handler dispatch (zero subprocess spawn, 100% parity with CLI)
    from dual_ai import cli as cli_mod

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    in_buf = io.StringIO(stdin_payload if stdin_payload is not None else "")
    exit_code = 0
    sysex_msg = ""
    with _CLI_CAPTURE_LOCK:
        old_stdin = cli_mod.sys.stdin
        try:
            cli_mod.sys.stdin = in_buf
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                try:
                    cli_mod.main(cleaned)
                except SystemExit as sysex:
                    raw_c = sysex.code
                    if isinstance(raw_c, int):
                        exit_code = int(raw_c)
                    elif raw_c is None:
                        exit_code = 0
                    else:
                        exit_code = 1
                        sysex_msg = str(raw_c)
        except Exception as exc:
            return {"ok_rpc": False, "code": 500, "error": redact_secrets(str(exc))}
        finally:
            cli_mod.sys.stdin = old_stdin

    stdout_txt = out_buf.getvalue().strip()
    stderr_txt = err_buf.getvalue().strip()
    parsed_json: Any = None
    if stdout_txt:
        try:
            parsed_json = json.loads(stdout_txt)
        except ValueError:
            parsed_json = None

    if exit_code != 0 and not (allow_code_2 and exit_code == 2):
        if isinstance(parsed_json, dict):
            if parsed_json.get("requires_base_url_confirm"):
                return {"ok_rpc": True, "exit_code": exit_code, "data": parsed_json}
            if parsed_json.get("error"):
                return {
                    "ok_rpc": False,
                    "code": 500,
                    "exit_code": exit_code,
                    "error": redact_secrets(str(parsed_json["error"])),
                }
        msg = sysex_msg or stderr_txt or stdout_txt or f"Admin RPC exited with code {exit_code}"
        return {"ok_rpc": False, "code": 500, "exit_code": exit_code, "error": redact_secrets(msg[:600])}

    if not stdout_txt:
        return {"ok_rpc": True, "exit_code": exit_code, "data": {"ok": True}}
    if parsed_json is None:
        return {
            "ok_rpc": False,
            "code": 500,
            "exit_code": exit_code,
            "error": redact_secrets(f"非 JSON 输出：{stdout_txt[:240]}"),
        }
    return {"ok_rpc": True, "exit_code": exit_code, "data": parsed_json}
