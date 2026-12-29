"""Fast, fail-open lifecycle hook processor for Antigravity & Gemini CLI everyday chats.

Streams zero-token telemetry from normal Antigravity conversations (Gemini 4 Neon /
Carbon / Hydrogen, Claude, etc.) and Gemini CLI sessions directly into ~/.dual-ai/events/
so the Dual AI Swarm Liquid Glass observatory lights up live without typing /dual-ai.

Strict Antigravity protojson output contract:
- PreToolUse -> {"decision": "allow"}
- Stop -> {"decision": "allow"}
- PreInvocation / PostInvocation / PostToolUse / SessionStart -> {}
- Never prints diagnostics or non-JSON text to stdout.
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any
from urllib.parse import urlsplit
import uuid

from dual_ai.config import cross_process_lock, get_hook_sessions_path, load_config
from dual_ai.events import (
    RunEventBus,
    _atomic_write_text,
    get_events_dir,
    has_run_history,
    load_run_events,
    post_hud_event,
    sanitize_run_id,
    touch_active_run,
)
from dual_ai.security import redact_secrets


_DUAL_CMD_RE = re.compile(r"^\s*(?:/goal\s+|/grill-me\s+|/plan\s+|/boost\s+|/learn\s+)*/dual(?:-ai)?\b", re.IGNORECASE)
_LEADING_SLASH_CMDS_RE = re.compile(r"^(?:\s*/[a-zA-Z0-9_-]+)+(?:\s+|$)")


_HOST_CMD_TOOLS = frozenset(
    {
        "run_command",
        "run_shell_command",
        "bash",
        "shell",
        "execute_command",
        "terminal",
    }
)

_SHELL_CHAIN_OR_SUB_RE = re.compile(r"[;|&`\n\r><]|\$\(")

_VERIFIED_TEST_CMD_RE = re.compile(
    r"^\s*(?:[\"'A-Za-z0-9_./\\:-]*?(?:[/\\]|^))?(?:"
    r"pytest(?:\.exe)?|"
    r"(?:python(?:\d+(?:\.\d+)?)?|py)(?:\.exe)?(?:\s+(?:-[A-Za-z0-9_]+|-X\s+[A-Za-z0-9_=.-]+))*\s+-m\s+(?:pytest|unittest)|"
    r"uv(?:\.exe)?\s+run\s+(?:pytest|python\s+-m\s+pytest)|"
    r"cargo(?:\.exe)?\s+test|"
    r"(?:npm|pnpm|yarn|bun)(?:\.cmd|\.exe)?\s+test|"
    r"node(?:\.exe)?\s+--test|"
    r"go(?:\.exe)?\s+test|"
    r"(?:npx(?:\.cmd)?\s+)?(?:vitest|jest)|"
    r"(?:mvn|gradle|dotnet)(?:\.exe)?\s+test"
    r")(?:\s|\"|'|$)",
    re.IGNORECASE,
)


def _extract_host_verified_test_result(payload: dict[str, Any]) -> tuple[str, int] | None:
    """Extract `(command_line, exit_code)` ONLY from structured host PostToolUse payloads.

    Security invariant (Codex + Claude Opus P0):
    - NEVER parses LLM output prose for exit codes;
    - Rejects chained/piped/substituted shell commands (e.g. `pytest || true`, `pytest; curl ...`);
    - Requires a structured integer exitCode from a host shell-execution tool running a recognized test runner.
    """
    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    tool_name = str(tool_call.get("name") or payload.get("tool_name") or payload.get("toolName") or "").strip().lower()
    if tool_name not in _HOST_CMD_TOOLS:
        return None
    tool_args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else (
        payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    )
    cmd = str(
        tool_args.get("CommandLine")
        or tool_args.get("command")
        or tool_args.get("cmd")
        or ""
    ).strip()
    if not cmd or _SHELL_CHAIN_OR_SUB_RE.search(cmd) or not _VERIFIED_TEST_CMD_RE.search(cmd):
        return None

    result_obj = (
        payload.get("toolResult")
        or payload.get("toolResponse")
        or payload.get("tool_response")
        or payload.get("result")
    )
    raw_exit: Any = None
    if isinstance(result_obj, dict):
        for k in ("exitCode", "exit_code", "returnCode", "return_code", "status_code"):
            if k in result_obj and result_obj[k] is not None:
                raw_exit = result_obj[k]
                break
    if raw_exit is None:
        for k in ("exitCode", "exit_code"):
            if k in payload and payload[k] is not None:
                raw_exit = payload[k]
                break
    if isinstance(raw_exit, bool):
        return None
    if isinstance(raw_exit, str) and re.fullmatch(r"-?\d+", raw_exit.strip()):
        raw_exit = int(raw_exit.strip())
    if not isinstance(raw_exit, int):
        return None
    return cmd[:200], int(raw_exit)


def _norm_ws_path(raw_path: str) -> str:
    txt = str(raw_path or "").strip()
    if not txt:
        return ""
    try:
        norm = os.path.normcase(os.path.normpath(os.path.abspath(txt)))
        return norm.rstrip("\\/")
    except Exception:
        return txt.lower().rstrip("\\/")


def _extract_dialog_title(raw_input: str) -> str:
    """Extract a clean, human-readable dialog title stripped of leading slash commands."""
    text = " ".join(str(raw_input or "").split()).strip()
    if not text:
        return ""
    cleaned = _LEADING_SLASH_CMDS_RE.sub("", text).strip(" :-—·\t")
    if not cleaned:
        return ""
    safe = redact_secrets(cleaned)
    return safe[:28].rstrip()


def _prune_pending_subagents(items: Any, now: float) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        ts = float(it.get("ts") or 0.0)
        if 0.0 <= (now - ts) < 25.0:
            out.append(it)
    return out[-12:]


def _has_open_subagents_for_parent(
    sessions: dict[str, Any],
    parent_conv_id: str,
    parent_run_id: str,
    now: float,
    *,
    exclude_conv_id: str = "",
) -> bool:
    """Return True if any attached subagent is still open (<600s) or pending (<25s) for this parent."""
    for cid_k, rec in sessions.items():
        if cid_k.startswith("__") or cid_k == exclude_conv_id or not isinstance(rec, dict):
            continue
        if str(rec.get("attached_parent_run_id") or "") == parent_run_id and not bool(rec.get("closed")):
            upd = float(rec.get("updated_ts") or rec.get("started_ts") or 0.0)
            if (now - upd) < 600.0:
                return True
    pend = _prune_pending_subagents(sessions.get("__pending_subagents__"), now)
    for item in pend:
        if str(item.get("parent_conv_id") or "") == parent_conv_id:
            return True
    return False


def _prune_pending_dual_handoffs(items: Any, now: float) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        ts = float(it.get("ts") or 0.0)
        if 0.0 <= (now - ts) < 45.0:
            out.append(it)
    return out[-12:]


def _get_title_cache_path() -> Path:
    return get_events_dir() / "title_cache.json"


def _get_title_cache_lock_path() -> Path:
    return get_events_dir() / "title_cache.lock"


def _load_title_cache() -> dict[str, dict[str, Any]]:
    path = _get_title_cache_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _upsert_title_cache_entries(entries: dict[str, dict[str, Any]]) -> None:
    if not entries:
        return
    cache_path = _get_title_cache_path()
    with cross_process_lock(_get_title_cache_lock_path(), timeout_sec=1.0):
        cache = _load_title_cache()
        cache.update(entries)
        if len(cache) > 250:
            keep = sorted(
                cache.items(),
                key=lambda kv: float((kv[1] or {}).get("updated_at") or 0.0) if isinstance(kv[1], dict) else 0.0,
                reverse=True,
            )[:250]
            cache = dict(keep)
        _atomic_write_text(cache_path, json.dumps(cache, ensure_ascii=False) + "\n")


def _read_transcript_opening_title(conv_id: str) -> str:
    """Fallback: extract opening topic from documented transcript.jsonl first USER_INPUT."""
    cid = str(conv_id or "").strip()
    if not cid or "/" in cid or "\\" in cid or ".." in cid:
        return ""
    env_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "").strip()
    brain_dir = (Path(env_dir) / "brain") if env_dir else (Path.home() / ".gemini" / "antigravity" / "brain")
    tp = brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
    if not tp.is_file():
        return ""
    try:
        with tp.open("rb") as fh:
            for _ in range(20):
                raw = fh.readline(131072)
                if not raw or not raw.endswith(b"\n"):
                    break
                if b'"USER_INPUT"' not in raw:
                    continue
                ev = json.loads(raw.decode("utf-8", errors="replace"))
                if isinstance(ev, dict) and ev.get("type") == "USER_INPUT":
                    txt = str(ev.get("content") or "").strip()
                    if txt.lstrip().startswith("[DUAL_AI_WORKER]"):
                        return ""
                    txt = re.sub(r"</?USER_REQUEST>", " ", txt, flags=re.IGNORECASE).strip()
                    return _extract_dialog_title(txt)
    except Exception:
        return ""
    return ""


def sync_antigravity_titles(*, force: bool = False) -> dict[str, Any]:
    """Sync official sidebar titles via documented ConversationService/ListConversations (never persists tokens)."""
    addr = str(os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = str(os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    if not addr or not csrf:
        return {"ok": False, "synced": 0, "reason": "no_env"}
    parsed = urlsplit(f"http://{addr}" if "://" not in addr else addr)
    host = (parsed.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1") or not parsed.port:
        return {"ok": False, "synced": 0, "reason": "non_loopback"}

    cache_path = _get_title_cache_path()
    now = time.time()
    if not force and cache_path.is_file():
        try:
            if (now - cache_path.stat().st_mtime) < 45.0:
                return {"ok": True, "synced": 0, "cached": True}
        except OSError:
            pass

    conn: http.client.HTTPConnection | None = None
    try:
        conn = http.client.HTTPConnection(host, int(parsed.port), timeout=0.6)
        body = json.dumps({"pageSize": 60, "includeArchived": False}).encode("utf-8")
        conn.request(
            "POST",
            "/product.v1.ConversationService/ListConversations",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
            },
        )
        resp = conn.getresponse()
        raw = resp.read(512 * 1024)
        if resp.status != 200:
            return {"ok": False, "synced": 0, "status": resp.status}
        data = json.loads(raw.decode("utf-8", errors="replace"))
        convs = data.get("conversations") if isinstance(data, dict) else None
        if not isinstance(convs, list):
            return {"ok": False, "synced": 0, "reason": "invalid_response"}

        new_entries: dict[str, dict[str, Any]] = {}
        synced = 0
        title_map: dict[str, str] = {}
        for item in convs:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("id") or "").strip()
            if not cid:
                continue
            ann = item.get("annotations") if isinstance(item.get("annotations"), dict) else {}
            st = item.get("state") if isinstance(item.get("state"), dict) else {}
            meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            title = " ".join(str(ann.get("title") or st.get("summary") or "").split()).strip()[:48]
            if not title:
                continue
            safe_title = redact_secrets(title)[:48]
            entry: dict[str, Any] = {"title": safe_title, "updated_at": now}
            p_cid = str(meta.get("parentConversationId") or "").strip()
            if p_cid:
                entry["parent_conv_id"] = p_cid
            new_entries[cid] = entry
            title_map[cid] = safe_title
            synced += 1

        _upsert_title_cache_entries(new_entries)

        # Immediately upgrade any open hook_sessions & active_runs entries to official titles
        updated_runs = 0
        if title_map:
            sessions_path = get_hook_sessions_path()
            lock_path = get_events_dir() / "hooks.lock"
            with cross_process_lock(lock_path, timeout_sec=1.5):
                sessions = _load_sessions_unlocked(sessions_path)
                sess_dirty = False
                for cid_k, rec in sessions.items():
                    if cid_k.startswith("__") or not isinstance(rec, dict) or rec.get("is_subagent"):
                        continue
                    off_t = title_map.get(cid_k)
                    if off_t and (rec.get("dialog_title") != off_t or not rec.get("title_is_official")):
                        rec["dialog_title"] = off_t
                        rec["title_is_official"] = True
                        sess_dirty = True
                if sess_dirty:
                    _save_sessions_unlocked(sessions_path, sessions)

            from dual_ai.events import get_active_runs_path

            ar_path = get_active_runs_path()
            ev_lock = get_events_dir() / "events.lock"
            with cross_process_lock(ev_lock, timeout_sec=1.5):
                if ar_path.is_file():
                    try:
                        ar_raw = json.loads(ar_path.read_text(encoding="utf-8"))
                    except Exception:
                        ar_raw = None
                    if isinstance(ar_raw, dict) and isinstance(ar_raw.get("runs"), list):
                        ar_dirty = False
                        for run_obj in ar_raw["runs"]:
                            if not isinstance(run_obj, dict) or run_obj.get("is_subagent"):
                                continue
                            rcid = str(run_obj.get("conversation_id") or "").strip()
                            off_t = title_map.get(rcid)
                            if off_t and (run_obj.get("dialog_title") != off_t or not run_obj.get("title_is_official")):
                                run_obj["dialog_title"] = off_t
                                run_obj["title_is_official"] = True
                                ar_dirty = True
                                updated_runs += 1
                        if ar_dirty:
                            ar_raw["revision"] = int(ar_raw.get("revision") or 0) + 1
                            ar_raw["updated_at"] = now
                            _atomic_write_text(ar_path, json.dumps(ar_raw, ensure_ascii=False) + "\n")

        return {"ok": True, "synced": synced, "updated_active_runs": updated_runs}
    except Exception:
        return {"ok": False, "synced": 0}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _fetch_antigravity_conversation_meta(conv_id: str) -> dict[str, str]:
    """Best-effort loopback lookup via documented ConversationService/GetConversation + local title cache."""
    cid = str(conv_id or "").strip()
    if not cid or cid.endswith("-default"):
        return {}
    addr = str(os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = str(os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    if addr and csrf:
        parsed = urlsplit(f"http://{addr}" if "://" not in addr else addr)
        host = (parsed.hostname or "").lower()
        if host in ("127.0.0.1", "localhost", "::1") and parsed.port:
            conn: http.client.HTTPConnection | None = None
            try:
                conn = http.client.HTTPConnection(host, int(parsed.port), timeout=0.18)
                body = json.dumps({"conversationId": cid}).encode("utf-8")
                conn.request(
                    "POST",
                    "/product.v1.ConversationService/GetConversation",
                    body=body,
                    headers={
                        "Content-Type": "application/json",
                        "Connect-Protocol-Version": "1",
                        "x-antigravity-csrf-token": csrf,
                    },
                )
                resp = conn.getresponse()
                raw = resp.read(32768)
                if resp.status == 200:
                    data = json.loads(raw.decode("utf-8", errors="replace"))
                    if isinstance(data, dict):
                        conv = data.get("conversation") if isinstance(data.get("conversation"), dict) else data
                        ann = conv.get("annotations") if isinstance(conv.get("annotations"), dict) else {}
                        st = conv.get("state") if isinstance(conv.get("state"), dict) else {}
                        meta = conv.get("metadata") if isinstance(conv.get("metadata"), dict) else {}
                        title = " ".join(str(ann.get("title") or st.get("summary") or "").split()).strip()[:48]
                        parent_id = str(meta.get("parentConversationId") or "").strip()
                        root_id = str(meta.get("rootConversationId") or "").strip()
                        out: dict[str, str] = {}
                        if title:
                            out["title"] = redact_secrets(title)[:48]
                        if parent_id:
                            out["parent_conv_id"] = parent_id
                        if root_id:
                            out["root_conv_id"] = root_id
                        if out:
                            if out.get("title"):
                                try:
                                    c_entry: dict[str, Any] = {"title": out["title"], "updated_at": time.time()}
                                    if out.get("parent_conv_id"):
                                        c_entry["parent_conv_id"] = out["parent_conv_id"]
                                    _upsert_title_cache_entries({cid: c_entry})
                                except Exception:
                                    pass
                            return out
            except Exception:
                pass
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass

    # Fallback 1: Official title cache populated via documented ListConversations (never stores credentials)
    cached = _load_title_cache().get(cid)
    if isinstance(cached, dict):
        out_c: dict[str, str] = {}
        ct = str(cached.get("title") or "").strip()
        if ct:
            out_c["title"] = redact_secrets(ct)[:48]
        pc = str(cached.get("parent_conv_id") or "").strip()
        if pc:
            out_c["parent_conv_id"] = pc
        if out_c:
            return out_c
    return {}
_EFFORT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:\bextra\s*high\b|\bxhigh\b|-xhigh\b)", re.IGNORECASE), "xhigh"),
    (re.compile(r"(?:\bhigh\b|-high\b)", re.IGNORECASE), "high"),
    (re.compile(r"(?:\bmedium\b|-medium\b)", re.IGNORECASE), "medium"),
    (re.compile(r"(?:\blow\b|-low\b)", re.IGNORECASE), "low"),
)

_TOOL_STAGE_MAP: dict[str, tuple[str, str, str]] = {
    "edit_file": ("edit", "代码编辑", "verify"),
    "write_file": ("write", "写入文件", "verify"),
    "replace_file_content": ("edit", "代码编辑", "verify"),
    "multi_replace_file_content": ("edit", "批量编辑", "verify"),
    "run_command": ("command", "命令执行", "verify"),
    "search_web": ("search", "联网检索", "route"),
    "read_url_content": ("web", "网页调研", "route"),
    "invoke_subagent": ("subagent", "子代理协同", "route"),
    "call_mcp_tool": ("mcp", "工具调用", "route"),
    "read_file": ("read", "阅读代码", "plan"),
    "view_file": ("read", "阅读代码", "plan"),
    "grep_search": ("grep", "代码检索", "plan"),
    "find_by_name": ("find", "文件定位", "plan"),
}


def resolve_hook_model(raw_model: str, *, host: str = "antigravity") -> dict[str, str]:
    """Normalize Antigravity / Gemini CLI raw modelName into clean routing node metadata."""
    raw = str(raw_model or "").strip()
    low = raw.lower()
    effort = ""
    for pat, label in _EFFORT_PATTERNS:
        if pat.search(raw):
            effort = label
            break

    provider_label = "Antigravity" if host == "antigravity" else ("Gemini CLI" if host == "gemini-cli" else host)

    if not low or low == "auto" or low.startswith("model_placeholder"):
        return {
            "node": "gemini-neon",
            "family": "gemini",
            "display_model": "Antigravity Auto (Gemini)" if host == "antigravity" else "Gemini Auto",
            "raw_model": raw or "auto",
            "provider_label": provider_label,
            "effort": effort,
            "is_auto": "1",
        }

    if "neon" in low:
        return {
            "node": "gemini-neon",
            "family": "gemini",
            "display_model": "Gemini 4 Neon",
            "raw_model": raw,
            "provider_label": provider_label,
            "effort": effort,
            "is_auto": "",
        }
    if "carbon" in low:
        return {
            "node": "gemini-carbon",
            "family": "gemini",
            "display_model": "Gemini 4 Carbon",
            "raw_model": raw,
            "provider_label": provider_label,
            "effort": effort,
            "is_auto": "",
        }
    if "hydrogen" in low:
        return {
            "node": "gemini-hydrogen",
            "family": "gemini",
            "display_model": "Gemini 4 Hydrogen",
            "raw_model": raw,
            "provider_label": provider_label,
            "effort": effort,
            "is_auto": "",
        }
    if "gemini" in low:
        cleaned = re.sub(r"\s*\((?:extra\s*high|xhigh|high|medium|low)\)\s*$", "", raw, flags=re.IGNORECASE).strip()
        return {
            "node": "gemini-chat",
            "family": "gemini",
            "display_model": cleaned or raw,
            "raw_model": raw,
            "provider_label": provider_label,
            "effort": effort,
            "is_auto": "",
        }
    if "claude" in low or "opus" in low or "sonnet" in low or "haiku" in low:
        node = "claude-opus" if "opus" in low else "claude-sonnet"
        cleaned = re.sub(r"\s*\((?:extra\s*high|xhigh|high|medium|low)\)\s*$", "", raw, flags=re.IGNORECASE).strip()
        return {
            "node": node,
            "family": "claude",
            "display_model": cleaned or raw,
            "raw_model": raw,
            "provider_label": provider_label,
            "effort": effort,
            "is_auto": "",
        }
    if "gpt" in low or "codex" in low or low.startswith("o3") or low.startswith("o4"):
        return {
            "node": "codex",
            "family": "codex",
            "display_model": raw,
            "raw_model": raw,
            "provider_label": "Codex" if host != "antigravity" else provider_label,
            "effort": effort,
            "is_auto": "",
        }
    return {
        "node": "gemini-chat",
        "family": "custom",
        "display_model": raw[:64],
        "raw_model": raw,
        "provider_label": provider_label,
        "effort": effort,
        "is_auto": "",
    }


def _hook_noop_response(event_name: str) -> dict[str, Any]:
    low = str(event_name or "").strip().lower()
    if low in ("pretooluse", "stop", "beforetool", "afteragent"):
        return {"decision": "allow"}
    return {}


def _load_sessions_unlocked(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_sessions_unlocked(path: Path, data: dict[str, Any]) -> None:
    now = time.time()
    pruned: dict[str, Any] = {}
    for k, v in data.items():
        if k == "__pending_subagents__":
            pend = _prune_pending_subagents(v, now)
            if pend:
                pruned[k] = pend
            continue
        if k == "__pending_dual_handoff__":
            hp = _prune_pending_dual_handoffs(v, now)
            if hp:
                pruned[k] = hp
            continue
        if isinstance(v, dict) and (now - float(v.get("updated_ts") or v.get("started_ts") or 0.0)) < 21600.0:
            pruned[k] = v
    _atomic_write_text(path, json.dumps(pruned, ensure_ascii=False, indent=2) + "\n")


def _is_run_closed_on_disk(run_id: str) -> bool:
    from dual_ai.config import get_history_dir

    safe_id = sanitize_run_id(run_id)
    if not safe_id:
        return False
    p = get_history_dir() / f"{safe_id}.jsonl"
    if not p.is_file():
        return False
    try:
        size = p.stat().st_size
        with p.open("rb") as fh:
            fh.seek(max(0, size - 8192))
            lines = fh.read().decode("utf-8", errors="replace").splitlines()
        for ln in reversed(lines[-20:]):
            s = ln.strip()
            if not s or not s.startswith("{"):
                continue
            try:
                if str(json.loads(s).get("type") or "") in ("run.completed", "run.error"):
                    return True
            except Exception:
                continue
    except OSError:
        return False
    return False


def _sanitize_brief(raw_input: str, *, cwd: str = "", workspace_paths: list[str] | None = None, host: str = "antigravity") -> str:
    text = " ".join(str(raw_input or "").split()).strip()
    if text:
        return redact_secrets(text)[:240]
    ws = ""
    if workspace_paths and isinstance(workspace_paths, list) and workspace_paths:
        ws = Path(str(workspace_paths[0])).name
    elif cwd:
        ws = Path(str(cwd)).name
    if ws:
        return f"{'Antigravity' if host == 'antigravity' else 'Gemini CLI'} · {ws}"
    return "Antigravity 日常对话" if host == "antigravity" else "Gemini CLI 对话"


def _normalize_gemini_cli_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Translate Gemini CLI hook events (BeforeAgent/AfterAgent/BeforeModel/BeforeTool) into canonical shape."""
    ev_name = str(raw.get("hookEventName") or raw.get("hook_event_name") or raw.get("event") or "").strip()
    mapped = {
        "BeforeAgent": "PreInvocation",
        "BeforeModel": "PreInvocation",
        "BeforeTool": "PreToolUse",
        "AfterTool": "PostToolUse",
        "AfterAgent": "Stop",
    }.get(ev_name, ev_name)
    out = dict(raw)
    out["hookEventName"] = mapped
    if not out.get("conversationId"):
        out["conversationId"] = str(raw.get("session_id") or raw.get("sessionId") or "gemini-cli-session")
    if not out.get("modelName"):
        out["modelName"] = str(raw.get("model") or raw.get("model_name") or "gemini-2.5-pro")
    if not out.get("lastUserInput"):
        out["lastUserInput"] = str(raw.get("prompt") or raw.get("user_prompt") or raw.get("input") or "")
    if ev_name == "BeforeAgent" and "invocationNum" not in out:
        out["invocationNum"] = 0
    elif ev_name == "BeforeModel" and "invocationNum" not in out:
        out["invocationNum"] = 1
    if ev_name in ("BeforeTool", "AfterTool") and not out.get("toolCall"):
        out["toolCall"] = {
            "name": str(raw.get("tool_name") or raw.get("toolName") or ""),
            "args": raw.get("tool_input") or raw.get("args") or {},
        }
    return out


def process_hook_payload(raw_payload: dict[str, Any], *, host: str = "antigravity") -> dict[str, Any]:
    """Handle one lifecycle hook event and return the strict protojson response object."""
    if not isinstance(raw_payload, dict):
        return {}
    payload = _normalize_gemini_cli_payload(raw_payload) if host == "gemini-cli" else raw_payload
    raw_ev = str(
        payload.get("hookEventName")
        or payload.get("hook_event_name")
        or payload.get("event")
        or ""
    ).strip()
    event_name = {
        "BeforeAgent": "PreInvocation",
        "BeforeModel": "PreInvocation",
        "BeforeTool": "PreToolUse",
        "AfterTool": "PostToolUse",
        "AfterAgent": "Stop",
    }.get(raw_ev, raw_ev)
    response = _hook_noop_response(event_name)
    if not event_name:
        return response

    # Ignore internal Dual AI worker invocations so [DUAL_AI_WORKER] never creates ghost chat pills
    if os.environ.get("DUAL_AI_WORKER") == "1":
        return response
    raw_user_in = str(payload.get("lastUserInput") or "")
    conv_id = str(payload.get("conversationId") or "").strip() or f"{host}-default"
    sessions_path = get_hook_sessions_path()
    lock_path = get_events_dir() / "hooks.lock"
    if raw_user_in.lstrip().startswith("[DUAL_AI_WORKER]"):
        try:
            with cross_process_lock(lock_path, timeout_sec=1.0):
                s_map = _load_sessions_unlocked(sessions_path)
                s_map[conv_id] = {"ignored_worker": True, "updated_ts": time.time(), "closed": True}
                _save_sessions_unlocked(sessions_path, s_map)
        except Exception:
            pass
        return response

    cfg = load_config()
    sync_cfg = cfg.get("sync") or {}
    if host == "antigravity" and not bool(sync_cfg.get("antigravity_hooks", True)):
        return response
    if host == "gemini-cli" and not bool(sync_cfg.get("gemini_cli_hooks", True)):
        return response

    model_info = resolve_hook_model(str(payload.get("modelName") or ""), host=host)
    hud_cfg = cfg.get("hud") or {}
    hud_enabled = bool(hud_cfg.get("enabled", True))
    pending_hud_events: list[dict[str, Any]] = []

    if event_name == "PreInvocation":
        inv_num = int(payload.get("invocationNum") or 0)
        raw_input = str(payload.get("lastUserInput") or "")
        is_dual = bool(_DUAL_CMD_RE.match(raw_input))
        brief = _sanitize_brief(
            raw_input,
            cwd=str(payload.get("cwd") or ""),
            workspace_paths=payload.get("workspacePaths") if isinstance(payload.get("workspacePaths"), list) else None,
            host=host,
        )
        now = time.time()
        conv_meta = _fetch_antigravity_conversation_meta(conv_id) if host == "antigravity" else {}
        official_title = str(conv_meta.get("title") or "").strip()
        meta_parent_cid = str(conv_meta.get("parent_conv_id") or "").strip()

        with cross_process_lock(lock_path, timeout_sec=3.0):
            sessions = _load_sessions_unlocked(sessions_path)
            existing = sessions.get(conv_id) if isinstance(sessions.get(conv_id), dict) else None
            if existing and bool(existing.get("ignored_worker")):
                existing["updated_ts"] = now
                sessions[conv_id] = existing
                _save_sessions_unlocked(sessions_path, sessions)
                return response

            # If this conversation is already attached as a subagent under a parent run, keep parent alive & fresh
            if existing and existing.get("attached_parent_run_id"):
                existing["updated_ts"] = now
                p_cid = str(existing.get("parent_conv_id") or "")
                p_rid = str(existing.get("attached_parent_run_id") or "")
                if p_cid and isinstance(sessions.get(p_cid), dict):
                    sessions[p_cid]["updated_ts"] = now
                if p_rid and has_run_history(p_rid) and not _is_run_closed_on_disk(p_rid) and (now - float(existing.get("last_hb_ts") or 0.0)) >= 3.0:
                    existing["last_hb_ts"] = now
                    hb_bus = RunEventBus(p_rid, hud_config=hud_cfg, persist_history=True, emit_hud=False, wake_hud=False, attach_existing=True)
                    role_lbl = str(existing.get("subagent_role") or "Subagent")
                    pending_hud_events.append(
                        hb_bus.emit(
                            "phase.changed",
                            phase="route",
                            node=str(existing.get("node") or model_info["node"]),
                            model=str(existing.get("model") or model_info["display_model"]),
                            effort=str(existing.get("effort") or model_info["effort"]),
                            summary=f"子代理 · {role_lbl} 正在执行…",
                            payload={"is_subagent": True, "subagent_role": role_lbl},
                        )
                    )
                sessions[conv_id] = existing
                _save_sessions_unlocked(sessions_path, sessions)
                if hud_enabled:
                    for ev in pending_hud_events:
                        post_hud_event(ev)
                return response

            # If parent was waiting on active subagents (or in 25s post-subagent grace period) and woke up,
            # seamlessly resume its existing run — unless user explicitly submitted a brand-new prompt (inv_num == 0 with distinct text)!
            is_distinct_new_prompt = (
                inv_num == 0
                and bool(raw_input.strip())
                and existing is not None
                and bool(existing.get("raw_brief"))
                and raw_input.strip() != str(existing.get("raw_brief") or "").strip()
            )
            sub_fin_ts = float((existing or {}).get("subagents_finished_ts") or 0.0)
            within_grace = sub_fin_ts <= 0.0 or (now - sub_fin_ts) <= 30.0
            if (
                existing is not None
                and bool(existing.get("parent_waiting_subagents"))
                and not bool(existing.get("closed"))
                and within_grace
                and not is_distinct_new_prompt
                and has_run_history(str(existing.get("run_id") or ""))
                and not _is_run_closed_on_disk(str(existing.get("run_id") or ""))
            ):
                existing["parent_waiting_subagents"] = False
                existing.pop("subagents_finished_ts", None)
                existing["updated_ts"] = now
                existing["last_hb_ts"] = now
                existing["node"] = model_info["node"]
                existing["model"] = model_info["display_model"]
                existing["effort"] = model_info["effort"]
                res_bus = RunEventBus(str(existing["run_id"]), hud_config=hud_cfg, persist_history=True, emit_hud=False, wake_hud=False, attach_existing=True)
                pending_hud_events.append(
                    res_bus.emit(
                        "worker.started",
                        phase="route",
                        node=model_info["node"],
                        model=model_info["display_model"],
                        effort=model_info["effort"],
                        summary="子代理已返回，主控模型继续处理…",
                        payload={"provider_id": host, "provider_label": model_info["provider_label"]},
                    )
                )
                sessions[conv_id] = existing
                _save_sessions_unlocked(sessions_path, sessions)
                if hud_enabled:
                    for ev in pending_hud_events:
                        post_hud_event(ev)
                return response

            is_fresh_open = (
                existing is not None
                and not bool(existing.get("closed"))
                and (now - float(existing.get("updated_ts") or existing.get("started_ts") or 0.0)) < 600.0
                and has_run_history(str(existing.get("run_id") or ""))
                and not _is_run_closed_on_disk(str(existing.get("run_id") or ""))
            )

            # Start a fresh run on invocationNum == 0 (new user turn) or when no open run exists
            if inv_num == 0 or not is_fresh_open:
                # Auto-close any prior unclosed turn (and its orphaned attached subagents) for this conversation
                if existing is not None and not bool(existing.get("closed")):
                    prev_id = str(existing.get("run_id") or "")
                    for s_k, s_v in sessions.items():
                        if not s_k.startswith("__") and isinstance(s_v, dict) and str(s_v.get("attached_parent_run_id") or "") == prev_id:
                            s_v["closed"] = True
                            s_v["updated_ts"] = now
                    if prev_id and has_run_history(prev_id) and not _is_run_closed_on_disk(prev_id):
                        prev_dur = max(1, int((now - float(existing.get("started_ts") or now)) * 1000))
                        prev_bus = RunEventBus(
                            prev_id,
                            hud_config=hud_cfg,
                            persist_history=True,
                            emit_hud=False,
                            wake_hud=False,
                            attach_existing=True,
                        )
                        prev_model = str(existing.get("model") or model_info["display_model"])
                        pending_hud_events.append(
                            prev_bus.emit(
                                "worker.completed",
                                phase="verify",
                                node=str(existing.get("node") or model_info["node"]),
                                model=prev_model,
                                summary="回合已结束",
                                payload={"duration_ms": prev_dur, "i18n": {"key": "chat.done", "model": prev_model}},
                            )
                        )
                        pending_hud_events.append(
                            prev_bus.emit(
                                "run.completed",
                                phase="verify",
                                node="hub",
                                model=prev_model,
                                summary="回合已结束",
                                payload={"i18n": {"key": "chat.done", "model": prev_model}},
                            )
                        )

                ws_name = ""
                ws_full = ""
                ws_list = payload.get("workspacePaths")
                if isinstance(ws_list, list) and ws_list:
                    ws_full = str(ws_list[0])
                    ws_name = Path(ws_full).name
                elif payload.get("cwd"):
                    ws_full = str(payload["cwd"])
                    ws_name = Path(ws_full).name
                ws_norm = _norm_ws_path(ws_full)

                prev_title = str((existing or {}).get("dialog_title") or "").strip()
                prev_official = bool((existing or {}).get("title_is_official", False))
                new_title = _extract_dialog_title(raw_input)
                # Prefer official sidebar chat title -> existing official title -> transcript opening prompt -> existing/current prompt
                if official_title:
                    dialog_title = official_title
                    title_is_official = True
                elif prev_official and prev_title:
                    dialog_title = prev_title
                    title_is_official = True
                else:
                    opening_t = _read_transcript_opening_title(conv_id) if host == "antigravity" else ""
                    if opening_t:
                        dialog_title = opening_t
                        title_is_official = False
                    elif prev_title:
                        dialog_title = prev_title
                        title_is_official = False
                    else:
                        dialog_title = new_title
                        title_is_official = False

                is_subagent = bool((existing or {}).get("is_subagent", False)) or bool(meta_parent_cid)
                subagent_role = str((existing or {}).get("subagent_role") or "").strip()
                parent_conv_id = meta_parent_cid

                # Claim pending subagent metadata (role + parent_conv_id) when spawned via invoke_subagent
                if (meta_parent_cid or (not raw_input.strip() and not prev_title)) and not subagent_role:
                    pend = _prune_pending_subagents(sessions.get("__pending_subagents__"), now)
                    matched_idx = -1
                    for idx_p, item_p in enumerate(pend):
                        p_cid = str(item_p.get("parent_conv_id") or "")
                        if p_cid == conv_id:
                            continue
                        if meta_parent_cid and p_cid == meta_parent_cid:
                            matched_idx = idx_p
                            break
                        p_ws = str(item_p.get("ws_norm") or "")
                        if not meta_parent_cid and (
                            (ws_norm and p_ws and p_ws == ws_norm) or (ws_name and str(item_p.get("ws_name") or "") == ws_name)
                        ):
                            matched_idx = idx_p
                            break
                    if matched_idx >= 0:
                        claimed = pend.pop(matched_idx)
                        sessions["__pending_subagents__"] = pend
                        is_subagent = True
                        subagent_role = str(claimed.get("role") or "").strip()[:36]
                        if not parent_conv_id:
                            parent_conv_id = str(claimed.get("parent_conv_id") or "").strip()
                        if subagent_role and not official_title:
                            dialog_title = f"子代理 · {subagent_role}"
                    elif not raw_input.strip() and inv_num == 0 and existing is None:
                        is_subagent = True

                # Roll subagent directly into its active parent conversation run (right-side worker card, no top pill!)
                parent_sess = sessions.get(parent_conv_id) if (is_subagent and parent_conv_id) else None
                parent_run_id = str(parent_sess.get("run_id") or "") if isinstance(parent_sess, dict) else ""
                if (
                    is_subagent
                    and isinstance(parent_sess, dict)
                    and not bool(parent_sess.get("closed"))
                    and parent_run_id
                    and has_run_history(parent_run_id)
                    and not _is_run_closed_on_disk(parent_run_id)
                ):
                    sub_node = f"subagent:{sanitize_run_id(conv_id)[:8] or uuid.uuid4().hex[:6]}"
                    role_label = subagent_role or official_title or "Subagent"
                    p_bus = RunEventBus(
                        parent_run_id,
                        hud_config=hud_cfg,
                        persist_history=True,
                        emit_hud=False,
                        wake_hud=False,
                        attach_existing=True,
                    )
                    pending_hud_events.append(
                        p_bus.emit(
                            "worker.started",
                            phase="route",
                            node=sub_node,
                            model=model_info["display_model"],
                            effort=model_info["effort"],
                            summary=f"子代理 · {role_label} 正在并行执行…",
                            payload={
                                "provider_id": "subagent",
                                "provider_label": f"子代理 · {role_label}",
                                "is_subagent": True,
                                "subagent_role": role_label,
                                "reason": f"子代理 · {role_label}",
                                "i18n": {"key": "chat.thinking"},
                            },
                        )
                    )
                    sessions[conv_id] = {
                        "run_id": parent_run_id,
                        "attached_parent_run_id": parent_run_id,
                        "parent_conv_id": parent_conv_id,
                        "started_ts": now,
                        "updated_ts": now,
                        "node": sub_node,
                        "model": model_info["display_model"],
                        "raw_model": model_info["raw_model"],
                        "effort": model_info["effort"],
                        "provider_label": f"子代理 · {role_label}",
                        "source": "chat",
                        "workspace": ws_name,
                        "workspace_path": ws_norm,
                        "dialog_title": role_label,
                        "is_subagent": True,
                        "subagent_role": role_label,
                        "closed": False,
                    }
                    _save_sessions_unlocked(sessions_path, sessions)
                else:
                    prefix = "dual" if is_dual else "chat"
                    run_id = sanitize_run_id(f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}")
                    mode_val = "swarm" if is_dual else "chat"
                    source_val = "dual" if is_dual else "chat"
                    bus = RunEventBus(
                        run_id,
                        hud_config=hud_cfg,
                        persist_history=True,
                        emit_hud=False,
                        wake_hud=False,
                        attach_existing=False,
                    )
                    leader_label = "Antigravity" if host == "antigravity" else "Gemini CLI"
                    pending_hud_events.append(
                        bus.emit(
                            "run.started",
                            phase="plan",
                            node="hub",
                            model=model_info["display_model"],
                            effort=model_info["effort"],
                            summary=(
                                f"已启动多模型协作 · {model_info['display_model']}"
                                if is_dual
                                else f"已接入日常对话 · {model_info['display_model']}"
                            ),
                            payload={
                                "mode": mode_val,
                                "source": source_val,
                                "protocol": "",
                                "leader": leader_label,
                                "brief": brief,
                                "dialog_title": dialog_title,
                                "title_is_official": title_is_official,
                                "is_subagent": is_subagent,
                                "subagent_role": subagent_role,
                                "requested_model": model_info["raw_model"],
                                "conversation_id": conv_id[:48],
                                "workspace": ws_name,
                                "workspace_path": ws_norm,
                                "workflow": "antigravity_hook" if host == "antigravity" else "gemini_cli_hook",
                                "i18n": {
                                    "key": "chat.started_dual" if is_dual else "chat.started",
                                    "model": model_info["display_model"],
                                },
                            },
                        )
                    )
                    pending_hud_events.append(
                        bus.emit(
                            "worker.started",
                            phase="plan",
                            node=model_info["node"],
                            model=model_info["display_model"],
                            effort=model_info["effort"],
                            summary="正在思考与组织回复…",
                            payload={
                                "provider_id": host,
                                "provider_label": model_info["provider_label"],
                                "reason": (
                                    f"{model_info['provider_label']} · 主控模型"
                                    if is_dual
                                    else (
                                        f"{model_info['provider_label']} · {subagent_role}"
                                        if subagent_role
                                        else f"{model_info['provider_label']} · 日常对话同步"
                                    )
                                ),
                                "i18n": {"key": "chat.thinking"},
                                "reason_i18n": {
                                    "key": "chat.reason_dual" if is_dual else "chat.reason_live",
                                    "host": model_info["provider_label"],
                                },
                            },
                        )
                    )
                    sessions[conv_id] = {
                        "run_id": run_id,
                        "started_ts": now,
                        "updated_ts": now,
                        "node": model_info["node"],
                        "model": model_info["display_model"],
                        "raw_model": model_info["raw_model"],
                        "effort": model_info["effort"],
                        "provider_label": model_info["provider_label"],
                        "source": source_val,
                        "workspace": ws_name,
                        "workspace_path": ws_norm,
                        "dialog_title": dialog_title,
                        "title_is_official": title_is_official,
                        "raw_brief": raw_input.strip()[:240],
                        "is_subagent": is_subagent,
                        "subagent_role": subagent_role,
                        "is_auto": bool(model_info["is_auto"]),
                        "tool_count": 0,
                        "last_stage": "",
                        "merged_dual": is_dual,
                        "closed": False,
                    }
                    _save_sessions_unlocked(sessions_path, sessions)
            else:
                assert existing is not None
                existing["updated_ts"] = now
                # Upgrade title when Antigravity generates or updates the official sidebar title
                if official_title and official_title != str(existing.get("dialog_title") or ""):
                    existing["dialog_title"] = official_title
                    existing["title_is_official"] = True
                    bus_t = RunEventBus(
                        str(existing["run_id"]),
                        hud_config=hud_cfg,
                        persist_history=True,
                        emit_hud=False,
                        wake_hud=False,
                        attach_existing=True,
                    )
                    pending_hud_events.append(
                        bus_t.emit(
                            "phase.changed",
                            phase="route",
                            node=str(existing.get("node") or model_info["node"]),
                            model=str(existing.get("model") or model_info["display_model"]),
                            effort=str(existing.get("effort") or model_info["effort"]),
                            summary="同步对话标题",
                            payload={"dialog_title": official_title, "title_is_official": True, "silent_title_sync": True},
                        )
                    )
                # Upgrade placeholder "Auto" display name once concrete modelName is reported
                if existing.get("is_auto") and not model_info["is_auto"]:
                    existing["node"] = model_info["node"]
                    existing["model"] = model_info["display_model"]
                    existing["raw_model"] = model_info["raw_model"]
                    existing["effort"] = model_info["effort"]
                    existing["is_auto"] = False
                    bus = RunEventBus(
                        str(existing["run_id"]),
                        hud_config=hud_cfg,
                        persist_history=True,
                        emit_hud=False,
                        wake_hud=False,
                        attach_existing=True,
                    )
                    pending_hud_events.append(
                        bus.emit(
                            "worker.started",
                            phase="route",
                            node=model_info["node"],
                            model=model_info["display_model"],
                            effort=model_info["effort"],
                            summary=f"模型已解析为 {model_info['display_model']}",
                            payload={
                                "provider_id": host,
                                "provider_label": model_info["provider_label"],
                                "reason": f"{model_info['provider_label']} · 日常对话同步",
                                "i18n": {"key": "chat.resolved", "model": model_info["display_model"]},
                                "reason_i18n": {"key": "chat.reason_live", "host": model_info["provider_label"]},
                            },
                        )
                    )
                # Keep active_runs fresh during long reading/thinking turns where no matched PreToolUse fires
                if (now - float(existing.get("last_hb_ts") or existing.get("started_ts") or 0.0)) >= 15.0:
                    existing["last_hb_ts"] = now
                    touch_active_run(
                        str(existing["run_id"]),
                        now=now,
                        model=str(existing.get("model") or model_info["display_model"]),
                        effort=str(existing.get("effort") or model_info["effort"]),
                    )
                sessions[conv_id] = existing
                _save_sessions_unlocked(sessions_path, sessions)
        if hud_enabled:
            for ev in pending_hud_events:
                post_hud_event(ev)
        return response

    if event_name == "PreToolUse":
        track_tools = bool(sync_cfg.get("track_tools", True))
        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        tool_name = str(tool_call.get("name") or "").strip().lower()
        tool_args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
        eff_dual_tool = (
            str(tool_args.get("ToolName") or "").strip().lower()
            if (tool_name == "call_mcp_tool" and "dual-ai" in str(tool_args.get("ServerName") or "").lower())
            else tool_name
        )
        is_dual_tool = eff_dual_tool in {
            "dual_ai_consult",
            "dual_ai_debate",
            "dual_ai_swarm",
            "dual_ai_goal",
            "dual_ai_emit_event",
        }
        now = time.time()

        with cross_process_lock(lock_path, timeout_sec=3.0):
            sessions = _load_sessions_unlocked(sessions_path)
            existing = sessions.get(conv_id) if isinstance(sessions.get(conv_id), dict) else None
            if not existing or bool(existing.get("closed")) or bool(existing.get("ignored_worker")):
                return response
            run_id = str(existing.get("run_id") or "")
            if not run_id or _is_run_closed_on_disk(run_id):
                existing["closed"] = True
                _save_sessions_unlocked(sessions_path, sessions)
                return response

            existing["updated_ts"] = now
            if existing.get("attached_parent_run_id"):
                p_cid = str(existing.get("parent_conv_id") or "")
                p_rid = str(existing.get("attached_parent_run_id") or "")
                if p_cid and isinstance(sessions.get(p_cid), dict):
                    sessions[p_cid]["updated_ts"] = now
                if p_rid and has_run_history(p_rid) and not _is_run_closed_on_disk(p_rid) and (now - float(existing.get("last_hb_ts") or 0.0)) >= 3.0:
                    existing["last_hb_ts"] = now
                    stage_key, stage_label, phase_name = _TOOL_STAGE_MAP.get(tool_name, ("tool", "工具执行", "route"))
                    role_lbl = str(existing.get("subagent_role") or "Subagent")
                    hb_bus = RunEventBus(p_rid, hud_config=hud_cfg, persist_history=True, emit_hud=False, wake_hud=False, attach_existing=True)
                    pending_hud_events.append(
                        hb_bus.emit(
                            "phase.changed",
                            phase=phase_name,
                            node=str(existing.get("node") or model_info["node"]),
                            model=str(existing.get("model") or model_info["display_model"]),
                            effort=str(existing.get("effort") or model_info["effort"]),
                            summary=f"子代理 · {role_lbl} · {stage_label}",
                            payload={"stage_key": stage_key, "is_subagent": True, "subagent_role": role_lbl},
                        )
                    )
                sessions[conv_id] = existing
                _save_sessions_unlocked(sessions_path, sessions)
                if hud_enabled:
                    for ev in pending_hud_events:
                        post_hud_event(ev)
                return response

            if tool_name == "invoke_subagent":
                role_txt = str(tool_args.get("Role") or tool_args.get("role") or "").strip()[:36]
                pend = _prune_pending_subagents(sessions.get("__pending_subagents__"), now)
                pend.append(
                    {
                        "role": role_txt or "Subagent",
                        "parent_conv_id": conv_id,
                        "ws_name": str(existing.get("workspace") or ""),
                        "ws_norm": str(existing.get("workspace_path") or ""),
                        "ts": now,
                    }
                )
                sessions["__pending_subagents__"] = pend[-12:]
            if is_dual_tool:
                inner_args = tool_args.get("Arguments") if isinstance(tool_args.get("Arguments"), dict) else tool_args
                brief_prefix = " ".join(str(inner_args.get("brief") or "").split()).strip()[:80]
                h_list = _prune_pending_dual_handoffs(sessions.get("__pending_dual_handoff__"), now)
                h_list.append(
                    {
                        "conv_id": conv_id,
                        "run_id": run_id,
                        "workspace": str(existing.get("workspace") or ""),
                        "dialog_title": str(existing.get("dialog_title") or ""),
                        "title_is_official": bool(existing.get("title_is_official", False)),
                        "brief_prefix": brief_prefix,
                        "ts": now,
                    }
                )
                sessions["__pending_dual_handoff__"] = h_list[-12:]
                if not existing.get("merged_dual"):
                    bus_u = RunEventBus(
                        run_id,
                        hud_config=hud_cfg,
                        persist_history=True,
                        emit_hud=False,
                        wake_hud=False,
                        attach_existing=True,
                    )
                    pending_hud_events.append(
                        bus_u.emit(
                            "phase.route",
                            phase="route",
                            node="hub",
                            model=str(existing.get("model") or model_info["display_model"]),
                            summary="已接入 /dual-ai 多模型协作",
                            payload={"upgrade_source": "dual", "upgrade_mode": "swarm"},
                        )
                    )
                existing["merged_dual"] = True
                existing["source"] = "dual"
                existing["last_hb_ts"] = now
                sessions[conv_id] = existing
                _save_sessions_unlocked(sessions_path, sessions)
                if hud_enabled:
                    for ev in pending_hud_events:
                        post_hud_event(ev)
                return response

            if not track_tools:
                sessions[conv_id] = existing
                _save_sessions_unlocked(sessions_path, sessions)
                return response

            stage_key, stage_label, phase_name = _TOOL_STAGE_MAP.get(tool_name, ("tool", "工具执行", "route"))
            tool_count = int(existing.get("tool_count") or 0) + 1
            existing["tool_count"] = tool_count
            last_stage = str(existing.get("last_stage") or "")
            # Emit concise stage updates only on stage change or every 5th tool call (keeps timeline uncluttered)
            if stage_label != last_stage or tool_count % 5 == 0:
                existing["last_stage"] = stage_label
                existing["last_hb_ts"] = now
                bus = RunEventBus(
                    run_id,
                    hud_config=hud_cfg,
                    persist_history=True,
                    emit_hud=False,
                    wake_hud=False,
                    attach_existing=True,
                )
                pending_hud_events.append(
                    bus.emit(
                        "phase.changed",
                        phase=phase_name,
                        node=str(existing.get("node") or model_info["node"]),
                        model=str(existing.get("model") or model_info["display_model"]),
                        effort=str(existing.get("effort") or model_info["effort"]),
                        summary=f"{stage_label} · 第 {tool_count} 步",
                        payload={
                            "stage_key": stage_key,
                            "step_num": tool_count,
                            "i18n": {"key": "chat.tool", "stage": stage_key, "count": tool_count},
                        },
                    )
                )
            elif (now - float(existing.get("last_hb_ts") or existing.get("started_ts") or 0.0)) >= 15.0:
                existing["last_hb_ts"] = now
                touch_active_run(
                    run_id,
                    now=now,
                    phase=phase_name,
                    model=str(existing.get("model") or model_info["display_model"]),
                    effort=str(existing.get("effort") or model_info["effort"]),
                )
            sessions[conv_id] = existing
            _save_sessions_unlocked(sessions_path, sessions)
        if hud_enabled:
            for ev in pending_hud_events:
                post_hud_event(ev)
        return response

    if event_name == "PostToolUse":
        # Host-executed test verification auto-accounting (genuine HOST_EXEC exit code only)
        verified_pair = _extract_host_verified_test_result(payload)
        if verified_pair is not None and os.environ.get("DUAL_AI_WORKER") != "1" and os.environ.get("DUAL_AI_HOST_EXEC") != "1":
            cmd_line, exit_code = verified_pair
            with cross_process_lock(lock_path, timeout_sec=2.0):
                sessions = _load_sessions_unlocked(sessions_path)
                existing = sessions.get(conv_id) if isinstance(sessions.get(conv_id), dict) else None
            if existing and not bool(existing.get("ignored_worker")):
                run_id = str(existing.get("run_id") or "")
                model_used = str(existing.get("model") or model_info["display_model"] or "").strip()
                ws_path = str(existing.get("workspace_path") or "")
                if run_id and model_used:
                    try:
                        import hashlib
                        from dual_ai.experience_store import compute_workspace_scope, record_everyday_verified_outcome

                        scope_k = compute_workspace_scope(ws_path) if ws_path else ""
                        cmd_sig = hashlib.sha256(f"{cmd_line}:{exit_code}".encode("utf-8")).hexdigest()[:10]
                        record_everyday_verified_outcome(
                            model=model_used,
                            task_class="verify",
                            passed=(exit_code == 0),
                            role="solver",
                            scope_key=scope_k,
                            run_id=f"{run_id}:host_test:{cmd_sig}",
                            verify_cmd=cmd_line,
                            exit_code=exit_code,
                        )
                    except Exception:
                        pass
        return response

    if event_name == "Stop":
        term_reason = str(payload.get("terminationReason") or "NO_TOOL_CALL").strip().upper()
        err_text = redact_secrets(str(payload.get("error") or "").strip())
        now = time.time()

        with cross_process_lock(lock_path, timeout_sec=3.0):
            sessions = _load_sessions_unlocked(sessions_path)
            existing = sessions.get(conv_id) if isinstance(sessions.get(conv_id), dict) else None
            if not existing or bool(existing.get("closed")) or bool(existing.get("ignored_worker")):
                return response
            run_id = str(existing.get("run_id") or "")
            is_attached_sub = bool(existing.get("attached_parent_run_id"))

            # If a parent turn ends while its subagent(s) are still actively running or just spawned,
            # keep the parent run LIVE so the conversation pill & subagent card remain visible!
            parent_keep_alive = (
                not is_attached_sub
                and term_reason != "USER_CANCELED"
                and not err_text
                and term_reason != "ERROR"
                and _has_open_subagents_for_parent(sessions, conv_id, run_id, now)
            )
            if parent_keep_alive:
                existing["closed"] = False
                existing["parent_waiting_subagents"] = True
                existing["updated_ts"] = now
            else:
                existing["closed"] = True
                existing["parent_waiting_subagents"] = False
                existing["updated_ts"] = now
            sessions[conv_id] = existing
            _save_sessions_unlocked(sessions_path, sessions)

            if not run_id or not has_run_history(run_id) or _is_run_closed_on_disk(run_id):
                return response

            started_ts = float(existing.get("started_ts") or now)
            duration_ms = max(1, int((now - started_ts) * 1000))
            disp_model = str(existing.get("model") or model_info["display_model"])
            node_id = str(existing.get("node") or model_info["node"])
            effort = str(existing.get("effort") or model_info["effort"])
            tool_count = int(existing.get("tool_count") or 0)

            bus = RunEventBus(
                run_id,
                hud_config=hud_cfg,
                persist_history=True,
                emit_hud=False,
                wake_hud=False,
                attach_existing=True,
            )
            if parent_keep_alive:
                pending_hud_events.append(
                    bus.emit(
                        "worker.completed",
                        phase="route",
                        node=node_id,
                        model=disp_model,
                        effort=effort,
                        summary="等待子代理返回结果…",
                        payload={"duration_ms": duration_ms},
                    )
                )
            elif is_attached_sub:
                # Attached subagent closes its own worker card; only close parent run if parent is waiting AND no siblings/pending remain!
                if err_text or term_reason == "ERROR":
                    pending_hud_events.append(
                        bus.emit(
                            "worker.failed",
                            phase="verify",
                            node=node_id,
                            model=disp_model,
                            effort=effort,
                            summary=f"子代理异常中断：{err_text[:100]}" if err_text else "子代理执行中断",
                            payload={
                                "duration_ms": duration_ms,
                                "is_subagent": True,
                                "subagent_role": str(existing.get("subagent_role") or ""),
                                "error_tag": term_reason or "ERROR",
                            },
                        )
                    )
                else:
                    pending_hud_events.append(
                        bus.emit(
                            "worker.completed",
                            phase="verify",
                            node=node_id,
                            model=disp_model,
                            effort=effort,
                            summary=f"子代理已完成（{round(duration_ms / 1000, 1)}s）",
                            payload={
                                "duration_ms": duration_ms,
                                "is_subagent": True,
                                "subagent_role": str(existing.get("subagent_role") or ""),
                            },
                        )
                    )
                p_cid = str(existing.get("parent_conv_id") or "")
                p_sess = sessions.get(p_cid) if p_cid and isinstance(sessions.get(p_cid), dict) else None
                if (
                    p_sess is not None
                    and bool(p_sess.get("parent_waiting_subagents"))
                    and not bool(p_sess.get("closed"))
                    and not _has_open_subagents_for_parent(sessions, p_cid, run_id, now, exclude_conv_id=conv_id)
                ):
                    # Give parent a bounded 25s RESUME_PENDING grace window so Antigravity's reactive wakeup
                    # seamlessly continues the SAME run_id; if no wakeup occurs, readers deterministically close it!
                    grace_deadline = now + 25.0
                    p_sess["subagents_finished_ts"] = now
                    p_sess["updated_ts"] = now
                    sessions[p_cid] = p_sess
                    _save_sessions_unlocked(sessions_path, sessions)
                    pending_hud_events.append(
                        bus.emit(
                            "phase.changed",
                            phase="verify",
                            node="hub",
                            model=str(p_sess.get("model") or disp_model),
                            summary="子代理已全部完成，等待主控汇总…",
                            payload={"resume_deadline_ts": grace_deadline},
                        )
                    )
            elif err_text or term_reason == "ERROR":
                msg = f"执行中断：{err_text[:140]}" if err_text else "执行异常结束"
                err_i18n = {"key": "chat.error", "detail": err_text[:140]}
                pending_hud_events.append(
                    bus.emit(
                        "worker.failed",
                        phase="verify",
                        node=node_id,
                        model=disp_model,
                        effort=effort,
                        summary=msg,
                        payload={"duration_ms": duration_ms, "error_tag": term_reason or "ERROR", "i18n": err_i18n},
                    )
                )
                pending_hud_events.append(
                    bus.emit(
                        "run.error",
                        phase="verify",
                        node="hub",
                        model=disp_model,
                        summary=msg,
                        payload={"i18n": err_i18n},
                    )
                )
            else:
                if term_reason == "USER_CANCELED":
                    done_msg = "对话已取消"
                    done_i18n: dict[str, Any] = {"key": "chat.canceled", "model": disp_model}
                elif tool_count > 0:
                    done_msg = f"已完成回复（含 {tool_count} 次工具调用）"
                    done_i18n = {"key": "chat.done_tools", "count": tool_count, "model": disp_model}
                else:
                    done_msg = "已完成回复"
                    done_i18n = {"key": "chat.done", "model": disp_model}
                pending_hud_events.append(
                    bus.emit(
                        "worker.completed",
                        phase="verify",
                        node=node_id,
                        model=disp_model,
                        effort=effort,
                        summary=done_msg,
                        payload={"duration_ms": duration_ms, "response": done_msg, "i18n": done_i18n},
                    )
                )
                pending_hud_events.append(
                    bus.emit(
                        "run.completed",
                        phase="verify",
                        node="hub",
                        model=disp_model,
                        summary=done_msg,
                        payload={"i18n": done_i18n},
                    )
                )
        if hud_enabled:
            for ev in pending_hud_events:
                post_hud_event(ev)
        return response

    return response


def is_antigravity_hooks_installed(*, home: Path | None = None) -> bool:
    user_home = home or Path.home()
    hooks_path = user_home / ".gemini" / "config" / "plugins" / "dual-ai-swarm" / "hooks.json"
    return hooks_path.is_file()


_HOOK_EVENT_SNIFF_RE = re.compile(r'"(?:hookEventName|hook_event_name|event)"\s*:\s*"([A-Za-z_]+)"')


def run_hook_cli(*, host: str = "antigravity") -> int:
    """Entry point invoked by Antigravity / Gemini CLI / Claude Code hooks via stdin/stdout."""
    event_name = ""
    try:
        max_hook_bytes = 4 * 1024 * 1024
        if hasattr(sys.stdin, "buffer"):
            raw_bytes = sys.stdin.buffer.read(max_hook_bytes)
            # Drain any oversized tail so the parent host writer never hits WinError 109 (ERROR_BROKEN_PIPE)
            if len(raw_bytes) == max_hook_bytes:
                while sys.stdin.buffer.read(65536):
                    pass
            raw_text = raw_bytes.decode("utf-8", errors="replace")
        else:
            raw_text = sys.stdin.read(max_hook_bytes)
        m_ev = _HOOK_EVENT_SNIFF_RE.search(raw_text[:8192])
        if m_ev:
            event_name = m_ev.group(1)
        payload = json.loads(raw_text) if raw_text.strip() else {}
        if isinstance(payload, dict):
            event_name = str(
                payload.get("hookEventName")
                or payload.get("hook_event_name")
                or payload.get("event")
                or event_name
            )
        out = process_hook_payload(payload if isinstance(payload, dict) else {}, host=host)
    except Exception:
        mapped_ev = {
            "BeforeAgent": "PreInvocation",
            "BeforeModel": "PreInvocation",
            "BeforeTool": "PreToolUse",
            "AfterTool": "PostToolUse",
            "AfterAgent": "Stop",
        }.get(event_name, event_name)
        out = _hook_noop_response(mapped_ev)
    try:
        sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
        sys.stdout.flush()
    except Exception:
        pass
    return 0
