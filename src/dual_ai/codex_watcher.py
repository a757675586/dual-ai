"""Zero-touch read-only Codex CLI / Desktop session watcher & idempotent history importer.

Strict invariants:
- NEVER writes to ~/.codex/ or modifies ~/.codex/config.toml.
- Single-writer advisory OS file lock (~/.dual-ai/codex_watcher.lock) held across each consume pass.
- Whitelist-only streaming parser: never extracts, stores, logs, or forwards user/assistant text or commands.
- Atomic SQLite transaction commits token usage, dedup keys, and binary byte offsets together.
- Automatically skips token ingestion (while keeping live Star-Map activity) when a Codex session
  routes through Dual AI's own local gateway to prevent double counting.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any
import uuid

from dual_ai.config import (
    DEFAULT_GATEWAY_PORT,
    cross_process_lock,
    detect_cli_binary,
    get_dual_ai_home,
    load_config,
    read_codex_toml_readonly,
)
from dual_ai.events import RunEventBus, post_hud_event, sanitize_run_id
from dual_ai.types import TokenUsage
from dual_ai.usage_store import (
    commit_watcher_batch,
    get_meta_value,
    get_reset_epoch_ts,
    get_usage_summary,
    list_watcher_cursor_keys,
    load_watcher_cursor,
    refresh_compact_sidecar,
    set_meta_value,
)


_MAX_LIVE_CHUNK_BYTES = 2 * 1024 * 1024  # 2 MiB cap per file per live tick
_MAX_IMPORT_CHUNK_BYTES = 4 * 1024 * 1024
_MAX_LINE_BYTES = 256 * 1024  # 256 KiB safety cap per JSONL line
_ACTIVE_FILE_WINDOW_SEC = 7200.0  # Tail files modified in the last 2 hours
_NEW_FILE_FROM_ZERO_SEC = 30.0  # Brand-new files discovered within 30s start at offset 0
_IDLE_GHOST_TIMEOUT_SEC = 90.0  # Auto-close silent live turns after 90s
_PHASE_THROTTLE_SEC = 2.0

_UUID_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
_WHITELIST_BYTES = (
    b'"session_meta"',
    b'"turn_context"',
    b'"token_usage_record"',
    b'"event_msg"',
)


def _get_codex_home(codex_home: Path | None = None) -> Path:
    if codex_home is not None:
        return codex_home
    env_home = os.environ.get("CODEX_HOME", "").strip()
    if env_home:
        return Path(env_home)
    return Path.home() / ".codex"


def _parse_iso_utc_ts(raw: Any) -> tuple[float | None, str]:
    """Parse an ISO8601 timestamp into (epoch_sec, local_YYYY-MM-DD). Returns (None, '') on failure."""
    s = str(raw or "").strip()
    if not s:
        return None, ""
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts = dt.timestamp()
        if ts <= 0.0:
            return None, ""
        local_day = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        return ts, local_day
    except Exception:
        return None, ""


def _extract_session_id_from_path(path: Path) -> str:
    m = _UUID_RE.search(path.name)
    if m:
        return m.group(1).lower()
    return sanitize_run_id(path.stem)[:48] or "codex_unknown"


def _format_originator(raw: str) -> str:
    low = str(raw or "").strip().lower()
    if "desktop" in low:
        return "Codex Desktop"
    if "vscode" in low:
        return "Codex VSCode"
    if "tui" in low or "cli" in low:
        return "Codex CLI"
    return "Codex"


def _classify_codex_tier(model: str, effort: str) -> str:
    low = str(model or "").lower()
    eff = str(effort or "").lower()
    if eff in ("low", "minimal") or any(k in low for k in ("mini", "spark", "sol", "nano", "fast", "flash", "lite")):
        return "fast"
    return "flagship"


def _is_gateway_provider_name(provider_name: str, codex_cfg: dict[str, Any], gateway_port: int) -> bool:
    """Return True if a Codex session's model_provider routes through Dual AI's own local gateway."""
    pname = str(provider_name or "").strip().lower()
    if not pname:
        return False
    if "dual-ai" in pname or "dual_ai" in pname:
        return True
    providers = codex_cfg.get("model_providers") if isinstance(codex_cfg.get("model_providers"), dict) else {}
    entry = providers.get(provider_name) or providers.get(pname)
    if isinstance(entry, dict):
        base_url = str(entry.get("base_url") or "").strip().lower()
        if f"127.0.0.1:{gateway_port}" in base_url or f"localhost:{gateway_port}" in base_url:
            return True
    return False


def _load_session_titles(codex_home: Path) -> dict[str, str]:
    """Read-only lookup of real thread names from ~/.codex/session_index.jsonl."""
    idx_path = codex_home / "session_index.jsonl"
    if not idx_path.is_file():
        return {}
    titles: dict[str, str] = {}
    try:
        with idx_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    sid = str(obj.get("id") or "").strip().lower()
                    name = " ".join(str(obj.get("thread_name") or "").split()).strip()[:48]
                    if sid and name:
                        titles[sid] = name
    except OSError:
        pass
    return titles


def _iter_session_jsonl_files(codex_home: Path) -> list[Path]:
    sessions_dir = codex_home / "sessions"
    if not sessions_dir.is_dir():
        return []
    found: list[Path] = []
    try:
        for root, _dirs, files in os.walk(sessions_dir):
            for fname in files:
                if fname.endswith(".jsonl"):
                    found.append(Path(root) / fname)
    except OSError:
        return []
    return found


def _scan_header_metadata(path: Path) -> dict[str, Any]:
    """Read only the first few lines of a rollout file to discover session_id / cwd / originator / provider."""
    meta: dict[str, Any] = {
        "session_id": _extract_session_id_from_path(path),
        "workspace": "",
        "originator": "Codex",
        "model_provider": "",
        "model": "",
        "effort": "",
    }
    try:
        with path.open("rb") as fh:
            for _ in range(40):
                raw_line = fh.readline(_MAX_LINE_BYTES)
                if not raw_line or not raw_line.endswith(b"\n"):
                    break
                if not any(tok in raw_line for tok in (b'"session_meta"', b'"turn_context"')):
                    continue
                try:
                    ev = json.loads(raw_line.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                etype = ev.get("type")
                payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
                if etype == "session_meta":
                    sid = str(payload.get("id") or payload.get("session_id") or "").strip().lower()
                    if sid:
                        meta["session_id"] = sid
                    cwd = str(payload.get("cwd") or "").strip()
                    if cwd:
                        meta["workspace"] = Path(cwd).name[:48]
                    if payload.get("originator"):
                        meta["originator"] = _format_originator(str(payload["originator"]))
                    if payload.get("model_provider"):
                        meta["model_provider"] = str(payload["model_provider"]).strip()
                elif etype == "turn_context":
                    if payload.get("cwd") and not meta["workspace"]:
                        meta["workspace"] = Path(str(payload["cwd"])).name[:48]
                    if payload.get("model"):
                        meta["model"] = str(payload["model"]).strip()[:120]
                    if payload.get("effort"):
                        meta["effort"] = str(payload["effort"]).strip().lower()[:24]
                    if meta["model"]:
                        break
    except OSError:
        pass
    return meta


def _parse_bounded_jsonl_chunk(
    path: Path,
    *,
    start_offset: int,
    max_bytes: int,
) -> tuple[list[dict[str, Any]], int, int, int]:
    """Read complete newline-terminated whitelisted JSONL records from binary offset.

    Returns (records, new_offset, file_size, mtime_ns). Never advances past a partial trailing line.
    """
    st = path.stat()
    file_size = int(st.st_size)
    mtime_ns = int(st.st_mtime_ns)
    offset = int(start_offset)
    if offset > file_size or offset < 0:
        offset = 0
    if offset >= file_size:
        return [], offset, file_size, mtime_ns

    records: list[dict[str, Any]] = []
    bytes_read = 0
    new_offset = offset
    try:
        with path.open("rb") as fh:
            fh.seek(offset)
            while bytes_read < max_bytes:
                raw_line = fh.readline(_MAX_LINE_BYTES + 1)
                if not raw_line:
                    break
                # Oversized line without newline: skip safely until next newline without buffering body
                if len(raw_line) > _MAX_LINE_BYTES and not raw_line.endswith(b"\n"):
                    rem_skipped = 0
                    found_nl = False
                    while rem_skipped < 16 * 1024 * 1024:
                        chunk = fh.readline(_MAX_LINE_BYTES)
                        if not chunk:
                            break
                        rem_skipped += len(chunk)
                        if chunk.endswith(b"\n"):
                            found_nl = True
                            break
                    if not found_nl:
                        break
                    new_offset = fh.tell()
                    bytes_read = new_offset - offset
                    continue
                if not raw_line.endswith(b"\n"):
                    # Incomplete trailing write by Codex: do not advance offset!
                    break
                new_offset = fh.tell()
                bytes_read = new_offset - offset
                if not any(tok in raw_line for tok in _WHITELIST_BYTES):
                    continue
                try:
                    ev = json.loads(raw_line.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("type") in (
                    "session_meta",
                    "turn_context",
                    "token_usage_record",
                    "event_msg",
                ):
                    records.append(ev)
    except OSError:
        return [], offset, file_size, mtime_ns
    return records, new_offset, file_size, mtime_ns


def _extract_usage_and_lifecycle(
    records: list[dict[str, Any]],
    *,
    session_state: dict[str, Any],
    cursor_state: dict[str, Any],
    skip_tokens: bool,
    establish_baseline_first: bool,
    reset_epoch: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Transform whitelisted Codex rollout records into (token_events, lifecycle_events).

    Strictly discards all message bodies, instructions, and command arguments.
    """
    token_events: list[dict[str, Any]] = []
    lifecycle_events: list[dict[str, Any]] = []

    sid = str(session_state.get("session_id") or "")
    # Pre-scan batch so an earlier token_count never double-counts when token_usage_record is present in same chunk
    has_usage_records = bool(cursor_state.get("has_usage_records", False)) or any(
        ev.get("type") == "token_usage_record" for ev in records
    )
    last_in = int(cursor_state.get("last_in") or 0)
    last_out = int(cursor_state.get("last_out") or 0)
    last_reason = int(cursor_state.get("last_reason") or 0)
    last_cached = int(cursor_state.get("last_cached") or 0)
    cursor_reset = max(float(cursor_state.get("reset_epoch_ts") or 0.0), float(reset_epoch or 0.0))
    need_baseline = bool(establish_baseline_first)

    for ev in records:
        etype = ev.get("type")
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        ev_ts, local_day = _parse_iso_utc_ts(ev.get("timestamp"))
        ordinal = ev.get("ordinal")

        if etype == "session_meta":
            new_sid = str(payload.get("id") or payload.get("session_id") or "").strip().lower()
            if new_sid:
                sid = new_sid
                session_state["session_id"] = new_sid
            if payload.get("cwd"):
                session_state["workspace"] = Path(str(payload["cwd"])).name[:48]
            if payload.get("originator"):
                session_state["originator"] = _format_originator(str(payload["originator"]))
            if payload.get("model_provider"):
                session_state["model_provider"] = str(payload["model_provider"]).strip()
            continue

        if etype == "turn_context":
            if payload.get("cwd"):
                session_state["workspace"] = Path(str(payload["cwd"])).name[:48]
            if payload.get("model"):
                session_state["model"] = str(payload["model"]).strip()[:120]
            if payload.get("effort"):
                session_state["effort"] = str(payload["effort"]).strip().lower()[:24]
            if payload.get("turn_id"):
                session_state["turn_id"] = str(payload["turn_id"]).strip()[:80]
            continue

        if etype == "token_usage_record":
            has_usage_records = True
            if skip_tokens or ev_ts is None or not local_day:
                continue
            usage_obj = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
            inp = max(0, int(usage_obj.get("input_tokens") or 0))
            out = max(0, int(usage_obj.get("output_tokens") or 0))
            rea = max(0, int(usage_obj.get("reasoning_output_tokens") or 0))
            cac = max(0, int(usage_obj.get("cached_input_tokens") or 0))
            if inp <= 0 and out <= 0:
                continue
            resp_id = str(payload.get("response_id") or "").strip()
            turn_id = str(payload.get("turn_id") or "").strip()
            if resp_id:
                dedup_key = f"{sid}:resp:{resp_id}"
            elif ordinal is not None:
                dedup_key = f"{sid}:ord:{ordinal}"
            else:
                dedup_key = f"{sid}:ts:{ev_ts:.3f}:{inp}:{out}"
            mdl = str(payload.get("model") or session_state.get("model") or "codex").strip()[:120]
            eff = str(session_state.get("effort") or "").strip().lower()[:24]
            token_events.append(
                {
                    "source": "codex_session",
                    "dedup_key": dedup_key,
                    "day": local_day,
                    "event_ts": ev_ts,
                    "provider_id": "codex-local",
                    "model": mdl,
                    "effort": eff,
                    "tier": _classify_codex_tier(mdl, eff),
                    "usage": TokenUsage(
                        input_tokens=inp,
                        output_tokens=out,
                        reasoning_tokens=rea,
                        cached_tokens=min(cac, inp),
                        total_tokens=inp + out,
                        estimated=False,
                        source="codex_session",
                    ),
                    "turn_id": turn_id,
                }
            )
            continue

        if etype == "event_msg":
            sub_type = str(payload.get("type") or "").strip()
            if sub_type == "thread_settings_applied":
                ts_cfg = payload.get("thread_settings") if isinstance(payload.get("thread_settings"), dict) else {}
                if ts_cfg.get("model"):
                    session_state["model"] = str(ts_cfg["model"]).strip()[:120]
                if ts_cfg.get("reasoning_effort"):
                    session_state["effort"] = str(ts_cfg["reasoning_effort"]).strip().lower()[:24]
                if ts_cfg.get("cwd"):
                    session_state["workspace"] = Path(str(ts_cfg["cwd"])).name[:48]
                if ts_cfg.get("model_provider_id"):
                    session_state["model_provider"] = str(ts_cfg["model_provider_id"]).strip()
                lifecycle_events.append({"kind": "settings", "ts": ev_ts or 0.0, "model": session_state.get("model", ""), "effort": session_state.get("effort", "")})
                continue

            if sub_type == "task_started":
                turn_id = str(payload.get("turn_id") or "").strip()[:80]
                attr = payload.get("turn_attribution") if isinstance(payload.get("turn_attribution"), dict) else {}
                is_sub = bool(attr.get("parent_turn_id"))
                lifecycle_events.append(
                    {
                        "kind": "task_started",
                        "ts": ev_ts or 0.0,
                        "turn_id": turn_id,
                        "is_subagent": is_sub,
                    }
                )
                continue

            if sub_type == "item_completed":
                item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
                itype = str(item.get("type") or "").strip()
                if itype in ("commandExecution", "fileChange", "mcpToolCall", "webSearch", "subAgentActivity", "plan", "collabAgentToolCall"):
                    lifecycle_events.append({"kind": "item", "ts": ev_ts or 0.0, "item_type": itype})
                continue

            if sub_type in ("task_complete", "turn_aborted"):
                lifecycle_events.append(
                    {
                        "kind": sub_type,
                        "ts": ev_ts or 0.0,
                        "turn_id": str(payload.get("turn_id") or "").strip()[:80],
                        "duration_ms": int(payload.get("duration_ms") or 0),
                        "has_error": bool(payload.get("error")) or sub_type == "turn_aborted",
                    }
                )
                continue

            if sub_type == "token_count" and not has_usage_records:
                if skip_tokens or ev_ts is None or not local_day:
                    continue
                info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
                tot_u = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), dict) else None
                if not tot_u:
                    continue
                cur_in = max(0, int(tot_u.get("input_tokens") or 0))
                cur_out = max(0, int(tot_u.get("output_tokens") or 0))
                cur_rea = max(0, int(tot_u.get("reasoning_output_tokens") or 0))
                cur_cac = max(0, int(tot_u.get("cached_input_tokens") or 0))
                if need_baseline:
                    last_in, last_out, last_reason, last_cached = cur_in, cur_out, cur_rea, cur_cac
                    need_baseline = False
                    continue
                if reset_epoch > 0.0 and ev_ts < reset_epoch:
                    # Pre-reset cumulative record: advance baseline accurately without emitting pre-reset tokens
                    if cur_in >= last_in and cur_out >= last_out:
                        last_in, last_out, last_reason, last_cached = cur_in, cur_out, cur_rea, cur_cac
                    continue
                if cur_in < last_in or cur_out < last_out:
                    # Counter reset or rollover: re-establish baseline cleanly
                    last_in, last_out, last_reason, last_cached = cur_in, cur_out, cur_rea, cur_cac
                    continue
                d_in = cur_in - last_in
                d_out = cur_out - last_out
                d_rea = max(0, cur_rea - last_reason)
                d_cac = max(0, cur_cac - last_cached)
                if d_in <= 0 and d_out <= 0:
                    # Identical duplicate total_token_usage event: ignore!
                    continue
                last_in, last_out, last_reason, last_cached = cur_in, cur_out, cur_rea, cur_cac
                dedup_key = f"{sid}:tc:{cur_in}:{cur_out}" if ordinal is None else f"{sid}:tc:{ordinal}:{cur_in}:{cur_out}"
                mdl = str(session_state.get("model") or "codex").strip()[:120]
                eff = str(session_state.get("effort") or "").strip().lower()[:24]
                token_events.append(
                    {
                        "source": "codex_session",
                        "dedup_key": dedup_key,
                        "day": local_day,
                        "event_ts": ev_ts,
                        "provider_id": "codex-local",
                        "model": mdl,
                        "effort": eff,
                        "tier": _classify_codex_tier(mdl, eff),
                        "usage": TokenUsage(
                            input_tokens=d_in,
                            output_tokens=d_out,
                            reasoning_tokens=min(d_rea, d_out),
                            cached_tokens=min(d_cac, d_in),
                            total_tokens=d_in + d_out,
                            estimated=False,
                            source="codex_session",
                        ),
                    }
                )

    cursor_state["has_usage_records"] = has_usage_records
    cursor_state["last_in"] = last_in
    cursor_state["last_out"] = last_out
    cursor_state["last_reason"] = last_reason
    cursor_state["last_cached"] = last_cached
    cursor_state["reset_epoch_ts"] = cursor_reset
    return token_events, lifecycle_events


_ITEM_STAGE_MAP: dict[str, tuple[str, str, str]] = {
    "commandExecution": ("command", "命令执行", "verify"),
    "fileChange": ("edit", "代码编辑", "verify"),
    "mcpToolCall": ("mcp", "工具调用", "route"),
    "webSearch": ("search", "联网检索", "route"),
    "subAgentActivity": ("subagent", "子代理协同", "route"),
    "collabAgentToolCall": ("subagent", "多代理协同", "route"),
    "plan": ("plan", "规划拆解", "plan"),
}


class CodexSessionWatcher:
    """Single-writer background watcher bridging Codex sessions -> Star-Map + SQLite usage ledger."""

    def __init__(
        self,
        *,
        codex_home: Path | None = None,
        db_path: Path | None = None,
        gateway_port: int = DEFAULT_GATEWAY_PORT,
    ) -> None:
        self._codex_home = _get_codex_home(codex_home)
        self._db_path = db_path
        self._gateway_port = int(gateway_port)
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._session_meta_cache: dict[str, dict[str, Any]] = {}
        self._active_turns: dict[str, dict[str, Any]] = {}
        self._titles_cache: dict[str, str] = {}
        self._titles_mtime: float = 0.0
        self._codex_cfg_cache: dict[str, Any] = {}
        self._codex_cfg_mtime: float = 0.0

    def _refresh_auxiliary_caches(self) -> None:
        idx_path = self._codex_home / "session_index.jsonl"
        try:
            if idx_path.is_file():
                mt = idx_path.stat().st_mtime
                if mt != self._titles_mtime:
                    self._titles_cache = _load_session_titles(self._codex_home)
                    self._titles_mtime = mt
        except OSError:
            pass
        cfg_path = self._codex_home / "config.toml"
        try:
            if cfg_path.is_file():
                mt = cfg_path.stat().st_mtime
                if mt != self._codex_cfg_mtime:
                    self._codex_cfg_cache = read_codex_toml_readonly(cfg_path)
                    self._codex_cfg_mtime = mt
        except Exception:
            pass

    def _emit_lifecycle(self, session_state: dict[str, Any], lifecycle_events: list[dict[str, Any]], hud_cfg: dict[str, Any]) -> None:
        if not lifecycle_events:
            return
        sid = str(session_state.get("session_id") or "")
        if not sid:
            return
        ws_name = str(session_state.get("workspace") or "")
        originator = str(session_state.get("originator") or "Codex")
        model = str(session_state.get("model") or "codex")
        effort = str(session_state.get("effort") or "")
        title = self._titles_cache.get(sid.lower(), "") or (f"{originator} 会话" if not ws_name else f"{originator} · {ws_name}")
        hud_enabled = bool(hud_cfg.get("enabled", True))
        now = time.time()

        for lev in lifecycle_events:
            kind = lev.get("kind")
            active = self._active_turns.get(sid)
            if kind == "task_started":
                # Close prior unclosed turn cleanly
                if active and not active.get("closed"):
                    self._close_turn(sid, active, hud_cfg, reason="done", duration_ms=0)
                turn_id = str(lev.get("turn_id") or "").strip()
                turn_tag = hashlib.sha1(turn_id.encode("utf-8")).hexdigest()[:16] if turn_id else uuid.uuid4().hex[:12]
                run_id = sanitize_run_id(f"codex_{sid[:12]}_{turn_tag}")
                bus = RunEventBus(
                    run_id,
                    hud_config=hud_cfg,
                    persist_history=True,
                    emit_hud=False,
                    wake_hud=False,
                    attach_existing=False,
                )
                ev1 = bus.emit(
                    "run.started",
                    phase="plan",
                    node="hub",
                    model=model,
                    effort=effort,
                    summary=f"{originator} 已启动 · {model}",
                    payload={
                        "mode": "chat",
                        "source": "chat",
                        "leader": originator,
                        "brief": title,
                        "dialog_title": title,
                        "workspace": ws_name,
                        "conversation_id": f"codex:{sid[:36]}",
                        "is_subagent": bool(lev.get("is_subagent", False)),
                        "workflow": "codex_watcher",
                        "i18n": {"key": "chat.started", "model": model},
                    },
                )
                ev2 = bus.emit(
                    "worker.started",
                    phase="plan",
                    node="codex",
                    model=model,
                    effort=effort,
                    summary="正在思考与执行任务…",
                    payload={
                        "provider_id": "codex-local",
                        "provider_label": originator,
                        "reason": f"{originator} · 实时联动",
                        "i18n": {"key": "chat.thinking"},
                    },
                )
                if hud_enabled:
                    post_hud_event(ev1)
                    post_hud_event(ev2)
                self._active_turns[sid] = {
                    "run_id": run_id,
                    "turn_id": turn_id,
                    "started_ts": now,
                    "last_activity_ts": now,
                    "last_phase_ts": 0.0,
                    "step_count": 0,
                    "model": model,
                    "effort": effort,
                    "originator": originator,
                    "closed": False,
                }
            elif kind == "item" and active and not active.get("closed"):
                active["last_activity_ts"] = now
                active["step_count"] = int(active.get("step_count") or 0) + 1
                if (now - float(active.get("last_phase_ts") or 0.0)) >= _PHASE_THROTTLE_SEC:
                    active["last_phase_ts"] = now
                    s_key, s_label, s_phase = _ITEM_STAGE_MAP.get(str(lev.get("item_type") or ""), ("tool", "工具执行", "route"))
                    bus = RunEventBus(
                        str(active["run_id"]),
                        hud_config=hud_cfg,
                        persist_history=True,
                        emit_hud=False,
                        wake_hud=False,
                        attach_existing=True,
                    )
                    ev = bus.emit(
                        "phase.changed",
                        phase=s_phase,
                        node="codex",
                        model=model,
                        effort=effort,
                        summary=f"{s_label} · 第 {active['step_count']} 步",
                        payload={"stage_key": s_key, "step_num": active["step_count"]},
                    )
                    if hud_enabled:
                        post_hud_event(ev)
            elif kind in ("task_complete", "turn_aborted") and active and not active.get("closed"):
                self._close_turn(
                    sid,
                    active,
                    hud_cfg,
                    reason="error" if lev.get("has_error") else "done",
                    duration_ms=int(lev.get("duration_ms") or 0),
                )

    def _close_turn(self, sid: str, active: dict[str, Any], hud_cfg: dict[str, Any], *, reason: str, duration_ms: int) -> None:
        if active.get("closed"):
            return
        active["closed"] = True
        now = time.time()
        dur = duration_ms if duration_ms > 0 else max(1, int((now - float(active.get("started_ts") or now)) * 1000))
        model = str(active.get("model") or "codex")
        effort = str(active.get("effort") or "")
        hud_enabled = bool(hud_cfg.get("enabled", True))
        bus = RunEventBus(
            str(active["run_id"]),
            hud_config=hud_cfg,
            persist_history=True,
            emit_hud=False,
            wake_hud=False,
            attach_existing=True,
        )
        if reason == "error":
            ev1 = bus.emit("worker.failed", phase="verify", node="codex", model=model, effort=effort, summary="Codex 回合已中断", payload={"duration_ms": dur})
            ev2 = bus.emit("run.error", phase="verify", node="hub", model=model, effort=effort, summary="Codex 回合已中断")
        else:
            msg = "Codex 回合已完成" if reason == "done" else "Codex 回合已静默收束"
            ev1 = bus.emit("worker.completed", phase="verify", node="codex", model=model, effort=effort, summary=msg, payload={"duration_ms": dur})
            ev2 = bus.emit("run.completed", phase="verify", node="hub", model=model, effort=effort, summary=msg)
        if hud_enabled:
            post_hud_event(ev1)
            post_hud_event(ev2)
        self._active_turns.pop(sid, None)

    def _reap_idle_turns(self, hud_cfg: dict[str, Any]) -> None:
        now = time.time()
        stale = [
            (sid, dict(info))
            for sid, info in list(self._active_turns.items())
            if not info.get("closed") and (now - float(info.get("last_activity_ts") or 0.0)) > _IDLE_GHOST_TIMEOUT_SEC
        ]
        for sid, info in stale:
            self._close_turn(sid, info, hud_cfg, reason="idle", duration_ms=0)

    def poll_once(self) -> dict[str, int]:
        """Run one non-blocking locked consume cycle. Returns counters for observability and tests."""
        cfg = load_config()
        sync_cfg = cfg.get("sync") or {}
        watch_live = bool(sync_cfg.get("codex_session_watch", True))
        sync_tokens = bool(sync_cfg.get("codex_usage_sync", True))
        if not watch_live and not sync_tokens:
            return {"files": 0, "inserted": 0, "lifecycle": 0}

        lock_path = get_dual_ai_home() / "codex_watcher.lock"
        try:
            with cross_process_lock(lock_path, timeout_sec=0.05):
                return self._poll_unlocked(
                    watch_live=watch_live,
                    sync_tokens=sync_tokens,
                    hud_cfg=cfg.get("hud") or {},
                )
        except TimeoutError:
            # Another process holds the single-writer lock: skip cleanly
            return {"files": 0, "inserted": 0, "lifecycle": 0}
        except Exception:
            return {"files": 0, "inserted": 0, "lifecycle": 0}

    def _poll_unlocked(self, *, watch_live: bool, sync_tokens: bool, hud_cfg: dict[str, Any]) -> dict[str, int]:
        self._refresh_auxiliary_caches()
        now = time.time()
        all_files = _iter_session_jsonl_files(self._codex_home)
        recent: list[tuple[float, Path]] = []
        for f in all_files:
            try:
                st = f.stat()
                if (now - st.st_mtime) <= _ACTIVE_FILE_WINDOW_SEC:
                    recent.append((st.st_mtime, f))
            except OSError:
                continue
        recent.sort(key=lambda x: x[0], reverse=True)
        # Bound live scanning to top 12 most recent active rollout files
        targets = [p for _, p in recent[:12]]

        reset_epoch = get_reset_epoch_ts(db_path=self._db_path)
        total_inserted = 0
        total_lifecycle = 0

        for path in targets:
            try:
                st = path.stat()
            except OSError:
                continue
            sid_hint = _extract_session_id_from_path(path)
            file_key = f"codex:{sid_hint}"
            cursor = load_watcher_cursor(file_key, db_path=self._db_path)

            if cursor is None:
                # First encounter in live-watch mode: start at EOF for existing files (>30s old),
                # or offset 0 for brand-new files just created.
                meta = _scan_header_metadata(path)
                if len(self._session_meta_cache) > 512:
                    self._session_meta_cache.clear()
                self._session_meta_cache[file_key] = meta
                start_off = 0 if (now - st.st_mtime) <= _NEW_FILE_FROM_ZERO_SEC and st.st_size < 4 * 1024 * 1024 else int(st.st_size)
                init_cursor = {
                    "file_key": file_key,
                    "session_id": meta["session_id"],
                    "file_path": str(path),
                    "byte_offset": start_off,
                    "file_size": int(st.st_size),
                    "mtime_ns": int(st.st_mtime_ns),
                    "has_usage_records": False,
                    "last_in": 0,
                    "last_out": 0,
                    "last_reason": 0,
                    "last_cached": 0,
                    "reset_epoch_ts": reset_epoch,
                }
                if start_off >= int(st.st_size):
                    commit_watcher_batch(events=[], cursor=init_cursor, db_path=self._db_path, now_ts=now)
                    continue
                cursor = init_cursor

            if int(st.st_size) == int(cursor["byte_offset"]) and int(st.st_mtime_ns) == int(cursor["mtime_ns"]):
                continue

            # Detect truncation / file replacement
            offset = int(cursor["byte_offset"])
            establish_baseline = False
            if int(st.st_size) < offset:
                offset = 0
                cursor["last_in"] = cursor["last_out"] = cursor["last_reason"] = cursor["last_cached"] = 0
            elif offset > 0 and int(cursor["last_in"]) == 0 and int(cursor["last_out"]) == 0 and not cursor["has_usage_records"]:
                establish_baseline = True

            s_state = self._session_meta_cache.get(file_key)
            if s_state is None:
                s_state = _scan_header_metadata(path)
                self._session_meta_cache[file_key] = s_state

            records, new_offset, fsize, fmtime = _parse_bounded_jsonl_chunk(
                path,
                start_offset=offset,
                max_bytes=_MAX_LIVE_CHUNK_BYTES,
            )
            if new_offset == offset and not records:
                continue

            is_gw = _is_gateway_provider_name(str(s_state.get("model_provider") or ""), self._codex_cfg_cache, self._gateway_port)
            tok_events, life_events = _extract_usage_and_lifecycle(
                records,
                session_state=s_state,
                cursor_state=cursor,
                skip_tokens=(not sync_tokens) or is_gw,
                establish_baseline_first=establish_baseline,
                reset_epoch=reset_epoch,
            )
            updated_cursor = {
                **cursor,
                "file_key": file_key,
                "session_id": str(s_state.get("session_id") or cursor.get("session_id") or sid_hint),
                "file_path": str(path),
                "byte_offset": new_offset,
                "file_size": fsize,
                "mtime_ns": fmtime,
            }
            res = commit_watcher_batch(
                events=tok_events,
                cursor=updated_cursor,
                db_path=self._db_path,
                now_ts=now,
                expected_reset_epoch=reset_epoch,
            )
            total_inserted += int(res.get("inserted") or 0)
            if watch_live and life_events:
                self._emit_lifecycle(s_state, life_events, hud_cfg)
                total_lifecycle += len(life_events)

        if watch_live:
            self._reap_idle_turns(hud_cfg)
        return {"files": len(targets), "inserted": total_inserted, "lifecycle": total_lifecycle}

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._loop, name="dual-ai-codex-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop_ev.is_set():
            res = self.poll_once()
            # Poll faster (1.5s) while Codex turns are active, slower (4.0s) when idle
            interval = 1.5 if (self._active_turns or res.get("inserted", 0) > 0 or res.get("lifecycle", 0) > 0) else 4.0
            self._stop_ev.wait(interval)


def import_codex_history(
    *,
    codex_home: Path | None = None,
    db_path: Path | None = None,
    gateway_port: int = DEFAULT_GATEWAY_PORT,
) -> dict[str, Any]:
    """Explicit one-click idempotent import of existing ~/.codex/sessions/**/*.jsonl (never reads state_5.sqlite)."""
    chome = _get_codex_home(codex_home)
    files = sorted(_iter_session_jsonl_files(chome), key=lambda p: p.name)
    codex_cfg: dict[str, Any] = {}
    cfg_path = chome / "config.toml"
    if cfg_path.is_file():
        try:
            codex_cfg = read_codex_toml_readonly(cfg_path)
        except Exception:
            codex_cfg = {}

    lock_path = get_dual_ai_home() / "codex_watcher.lock"
    files_scanned = 0
    events_inserted = 0
    skipped_dup = 0
    skipped_reset = 0
    tokens_added = 0
    now = time.time()

    with cross_process_lock(lock_path, timeout_sec=5.0):
        reset_epoch = get_reset_epoch_ts(db_path=db_path)
        for path in files:
            try:
                st = path.stat()
            except OSError:
                continue
            files_scanned += 1
            s_state = _scan_header_metadata(path)
            is_gw = _is_gateway_provider_name(str(s_state.get("model_provider") or ""), codex_cfg, gateway_port)
            if is_gw:
                continue
            sid = str(s_state.get("session_id") or _extract_session_id_from_path(path))
            file_key = f"codex:{_extract_session_id_from_path(path)}"
            existing_cursor = load_watcher_cursor(file_key, db_path=db_path)

            temp_cursor: dict[str, Any] = {
                "has_usage_records": False,
                "last_in": 0,
                "last_out": 0,
                "last_reason": 0,
                "last_cached": 0,
                "reset_epoch_ts": 0.0,
            }
            offset = 0
            file_size = int(st.st_size)
            last_fsize = file_size
            last_fmtime = int(st.st_mtime_ns)
            while offset < file_size:
                records, new_offset, fsize, fmtime = _parse_bounded_jsonl_chunk(
                    path,
                    start_offset=offset,
                    max_bytes=_MAX_IMPORT_CHUNK_BYTES,
                )
                last_fsize = fsize
                last_fmtime = fmtime
                if new_offset <= offset:
                    break
                offset = new_offset
                tok_events, _ = _extract_usage_and_lifecycle(
                    records,
                    session_state=s_state,
                    cursor_state=temp_cursor,
                    skip_tokens=False,
                    establish_baseline_first=False,
                    reset_epoch=reset_epoch,
                )
                if tok_events:
                    res = commit_watcher_batch(
                        events=tok_events,
                        cursor=None,
                        db_path=db_path,
                        now_ts=now,
                        refresh_sidecar=False,
                    )
                    events_inserted += int(res.get("inserted") or 0)
                    skipped_dup += int(res.get("skipped_dup") or 0)
                    skipped_reset += int(res.get("skipped_reset") or 0)
                    tokens_added += int(res.get("tokens_added") or 0)
            prev_off = int(existing_cursor["byte_offset"]) if existing_cursor else 0
            final_cursor = {
                "file_key": file_key,
                "session_id": sid,
                "file_path": str(path),
                "byte_offset": max(prev_off, offset),
                "file_size": last_fsize,
                "mtime_ns": last_fmtime,
                "has_usage_records": bool(temp_cursor["has_usage_records"]),
                "last_in": int(temp_cursor["last_in"]),
                "last_out": int(temp_cursor["last_out"]),
                "last_reason": int(temp_cursor["last_reason"]),
                "last_cached": int(temp_cursor["last_cached"]),
                "reset_epoch_ts": max(reset_epoch, float(temp_cursor["reset_epoch_ts"] or 0.0)),
            }
            commit_watcher_batch(
                events=[],
                cursor=final_cursor,
                db_path=db_path,
                now_ts=now,
                refresh_sidecar=False,
            )
        set_meta_value("codex_history_imported_ts", str(now), db_path=db_path)
    if events_inserted > 0:
        refresh_compact_sidecar(db_path=db_path, now_ts=now)

    return {
        "ok": True,
        "files_scanned": files_scanned,
        "events_inserted": events_inserted,
        "skipped_dup": skipped_dup,
        "skipped_reset": skipped_reset,
        "tokens_added": tokens_added,
    }


def get_codex_linkage_status(
    *,
    codex_home: Path | None = None,
    db_path: Path | None = None,
    gateway_port: int = DEFAULT_GATEWAY_PORT,
) -> dict[str, Any]:
    """Return secret-free Codex linkage status & exact opt-in CLI commands for Settings UI."""
    chome = _get_codex_home(codex_home)
    cfg = load_config()
    sync_cfg = cfg.get("sync") or {}
    gw_cfg = cfg.get("gateway") or {}
    port = int(gw_cfg.get("port") or gateway_port)

    files = _iter_session_jsonl_files(chome)
    days: list[str] = []
    for f in files:
        parts = f.parts
        # Expect .../sessions/YYYY/MM/DD/rollout-*.jsonl
        for i in range(len(parts) - 3):
            y, m, d = parts[i], parts[i + 1], parts[i + 2]
            if len(y) == 4 and y.isdigit() and len(m) == 2 and m.isdigit() and len(d) == 2 and d.isdigit():
                days.append(f"{y}-{m}-{d}")
                break
    days.sort()

    mcp_registered = False
    cfg_path = chome / "config.toml"
    if cfg_path.is_file():
        try:
            codex_cfg = read_codex_toml_readonly(cfg_path)
            mcps = codex_cfg.get("mcp_servers") if isinstance(codex_cfg.get("mcp_servers"), dict) else {}
            mcp_registered = "dual-ai" in mcps or "dual-ai-swarm" in mcps
        except Exception:
            mcp_registered = False

    usage = get_usage_summary(db_path=db_path, source_filter="codex")
    codex_tokens = int((usage.get("source_totals") or {}).get("codex") or 0)
    reset_epoch = get_reset_epoch_ts(db_path=db_path)
    try:
        imported_ts = float(get_meta_value("codex_history_imported_ts", db_path=db_path, default="0") or 0.0)
    except ValueError:
        imported_ts = 0.0
    known_keys = list_watcher_cursor_keys("codex:", db_path=db_path)
    unimported_count = 0
    for f in files:
        fk = f"codex:{_extract_session_id_from_path(f)}"
        if fk in known_keys:
            continue
        if reset_epoch > 0.0:
            try:
                if f.stat().st_mtime <= reset_epoch:
                    continue
            except OSError:
                continue
        unimported_count += 1
    history_dismissed = bool(sync_cfg.get("codex_history_dismissed", False))
    unimported_avail = unimported_count > 0 and imported_ts <= 0.0 and not history_dismissed

    py_exe = sys.executable or "python"
    src_dir = str(Path(__file__).resolve().parent.parent)
    mcp_add_cmd = (
        f'codex mcp add dual-ai --env DUAL_AI_LEADER=codex --env PYTHONPATH="{src_dir}" '
        f'-- "{py_exe}" -B -X utf8 -m dual_ai.mcp_server'
    )
    mcp_remove_cmd = "codex mcp remove dual-ai"
    gateway_ephemeral_cmd = (
        f'codex -c model_provider="dual_ai_gw" '
        f'-c model_providers.dual_ai_gw.name="Dual AI Gateway" '
        f'-c model_providers.dual_ai_gw.base_url="http://127.0.0.1:{port}/v1" '
        f'-c model_providers.dual_ai_gw.wire_api="responses"'
    )

    return {
        "codex_installed": bool(detect_cli_binary("codex")),
        "codex_home_exists": chome.is_dir(),
        "session_files_count": len(files),
        "unimported_files_count": unimported_count,
        "date_range": {"min_day": days[0], "max_day": days[-1]} if days else None,
        "mcp_registered": mcp_registered,
        "codex_tokens_recorded": codex_tokens,
        "unimported_history_available": unimported_avail,
        "session_watch_enabled": bool(sync_cfg.get("codex_session_watch", True)),
        "usage_sync_enabled": bool(sync_cfg.get("codex_usage_sync", True)),
        "history_dismissed": history_dismissed,
        "mcp_add_command": mcp_add_cmd,
        "mcp_remove_command": mcp_remove_cmd,
        "gateway_ephemeral_command": gateway_ephemeral_cmd,
    }
