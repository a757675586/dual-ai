"""Thread-safe RunEventBus, atomic current-run pointer, JSONL history, and fail-silent HUD SSE emitter."""
from __future__ import annotations

from collections import deque
import http.client
import json
import os
from pathlib import Path
import threading
import time
from typing import Any

from dual_ai.config import cross_process_lock, get_dual_ai_home, get_history_dir, get_hud_state_path
from dual_ai.security import redact_obj, redact_secrets
from dual_ai.types import RunEvent


def get_events_dir() -> Path:
    ev_dir = get_dual_ai_home() / "events"
    ev_dir.mkdir(parents=True, exist_ok=True)
    return ev_dir


def get_live_events_path() -> Path:
    """Compatibility live event mirror file."""
    return get_events_dir() / "live.jsonl"


def get_current_run_path() -> Path:
    """Atomic cross-process pointer to the latest active/completed run."""
    return get_events_dir() / "current_run.json"


def get_active_runs_path() -> Path:
    """Atomic cross-process registry of all concurrently active (and recently completed) runs."""
    return get_events_dir() / "active_runs.json"


def _events_lock_path() -> Path:
    return get_events_dir() / "events.lock"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        # Windows readers/antivirus can briefly hold a handle during os.replace; retry with backoff (~605ms total).
        delays = (0.015, 0.03, 0.06, 0.12, 0.18, 0.20)
        for idx in range(len(delays) + 1):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if idx >= len(delays):
                    raise
                time.sleep(delays[idx])
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_json_with_retry(path: Path, attempts: int = 4) -> Any:
    if not path.is_file():
        return None
    for idx in range(attempts):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (PermissionError, OSError, ValueError):
            if idx + 1 >= attempts:
                return None
            time.sleep(0.015 * (idx + 1))
    return None


def read_current_run() -> dict[str, Any] | None:
    path = get_dual_ai_home() / "events" / "current_run.json"
    data = _read_json_with_retry(path)
    return data if isinstance(data, dict) and data.get("run_id") else None


def _run_stale_timeout_sec(entry: dict[str, Any]) -> float:
    src = str(entry.get("source") or "").lower()
    return 600.0 if src in ("dual", "chat") else 300.0


def _normalize_active_runs_list(raw_runs: Any, *, now: float | None = None, prune_stale: bool = True) -> list[dict[str, Any]]:
    if not isinstance(raw_runs, list):
        return []
    ts_now = now if now is not None else time.time()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_runs:
        if not isinstance(item, dict):
            continue
        rid = sanitize_run_id(str(item.get("run_id") or ""))
        if not rid or rid in seen:
            continue
        seen.add(rid)
        entry = dict(item)
        entry["run_id"] = rid
        status = str(entry.get("status") or "running")
        last_ev_ts = float(entry.get("last_event_at") or entry.get("started_at") or 0.0)
        ended_ts = float(entry.get("ended_at") or last_ev_ts)
        resume_deadline = float(entry.get("resume_deadline_ts") or 0.0)
        if status == "running" and prune_stale and resume_deadline > 0 and ts_now > resume_deadline:
            entry["status"] = "completed"
            entry["ended_at"] = resume_deadline
            entry["stale_closed"] = False
            entry.pop("resume_deadline_ts", None)
            status = "completed"
            ended_ts = resume_deadline
        elif status == "running" and prune_stale and last_ev_ts > 0:
            stale_sec = _run_stale_timeout_sec(entry)
            if (ts_now - last_ev_ts) > stale_sec:
                # Anchor stale_at deterministically to last_ev_ts + stale_sec (120s bounded revival window, no infinite revival)
                stale_at = last_ev_ts + stale_sec
                entry["status"] = "completed"
                entry["stale_at"] = stale_at
                entry["ended_at"] = stale_at
                entry["stale_closed"] = True
                status = "completed"
                ended_ts = stale_at
        if status != "running" and prune_stale and ended_ts > 0 and (ts_now - ended_ts) > 120.0:
            continue
        out.append(entry)
    out.sort(
        key=lambda r: (
            0 if str(r.get("status") or "") == "running" else 1,
            0 if str(r.get("source") or "") in ("dual", "gateway") else 1,
            -float(r.get("last_event_at") or r.get("started_at") or 0.0),
        )
    )
    # Keep all running entries + up to 4 recently completed entries (max 12 total)
    running = [r for r in out if str(r.get("status") or "") == "running"][:10]
    recent_done = [r for r in out if str(r.get("status") or "") != "running"][:max(0, 6 - len(running))]
    return [*running, *recent_done]


def read_active_runs_state(*, prune_stale: bool = True) -> dict[str, Any]:
    path = get_dual_ai_home() / "events" / "active_runs.json"
    data = _read_json_with_retry(path)
    now = time.time()
    if isinstance(data, dict):
        runs = _normalize_active_runs_list(data.get("runs"), now=now, prune_stale=prune_stale)
        focused = sanitize_run_id(str(data.get("focused_run_id") or ""))
        running_ids = [r["run_id"] for r in runs if str(r.get("status") or "") == "running"]
        if running_ids and focused not in running_ids:
            focused = running_ids[0]
        elif not focused and runs:
            focused = runs[0]["run_id"]
        return {
            "revision": int(data.get("revision") or 0),
            "updated_at": float(data.get("updated_at") or 0.0),
            "focused_run_id": focused,
            "runs": runs,
            "running_count": len(running_ids),
        }
    # Graceful fallback to legacy current_run.json
    cur = read_current_run()
    if cur and cur.get("run_id"):
        rid = sanitize_run_id(str(cur["run_id"]))
        entry = {
            "run_id": rid,
            "status": str(cur.get("status") or "completed"),
            "mode": str(cur.get("mode") or ""),
            "source": str(cur.get("source") or "dual"),
            "protocol": str(cur.get("protocol") or ""),
            "leader": str(cur.get("leader") or ""),
            "started_at": float(cur.get("started_at") or 0.0),
            "last_event_at": float(cur.get("ended_at") or cur.get("started_at") or 0.0),
            "last_seq": 0,
        }
        runs = _normalize_active_runs_list([entry], now=now, prune_stale=prune_stale)
        running_count = sum(1 for r in runs if str(r.get("status") or "") == "running")
        return {
            "revision": int(cur.get("generation") or 0),
            "updated_at": float(cur.get("ended_at") or cur.get("started_at") or 0.0),
            "focused_run_id": rid if runs else "",
            "runs": runs,
            "running_count": running_count,
        }
    return {"revision": 0, "updated_at": 0.0, "focused_run_id": "", "runs": [], "running_count": 0}


def read_active_runs(*, running_only: bool = False, prune_stale: bool = True) -> list[dict[str, Any]]:
    st = read_active_runs_state(prune_stale=prune_stale)
    runs = st["runs"]
    if running_only:
        return [r for r in runs if str(r.get("status") or "") == "running"]
    return runs


def touch_active_run(
    run_id: str,
    *,
    now: float | None = None,
    phase: str | None = None,
    model: str | None = None,
    effort: str | None = None,
) -> bool:
    """Refresh last_event_at (and revive stale-timed-out entries) without adding timeline noise."""
    safe_id = sanitize_run_id(run_id)
    if not safe_id:
        return False
    ts_now = float(now if now is not None else time.time())
    lock_path = get_events_dir() / "events.lock"
    path = get_active_runs_path()
    with cross_process_lock(lock_path, timeout_sec=1.5):
        raw = _read_json_with_retry(path, attempts=2)
        if not isinstance(raw, dict):
            return False
        runs_list = _normalize_active_runs_list(raw.get("runs"), now=ts_now, prune_stale=False)
        entry = next((r for r in runs_list if r["run_id"] == safe_id), None)
        if entry is None:
            return False
        if str(entry.get("status") or "") in ("completed", "error") and not bool(entry.get("stale_closed")):
            return False
        if bool(entry.get("stale_closed")):
            stale_at = float(entry.get("stale_at") or entry.get("ended_at") or 0.0)
            if stale_at > 0 and (ts_now - stale_at) > 120.0:
                return False
        entry["status"] = "running"
        entry.pop("ended_at", None)
        entry.pop("stale_closed", None)
        entry.pop("stale_at", None)
        entry.pop("resume_deadline_ts", None)
        entry["last_event_at"] = ts_now
        if phase:
            entry["phase"] = str(phase)
        if model:
            entry["model"] = str(model)
        if effort:
            entry["effort"] = str(effort)
        normalized = _normalize_active_runs_list(runs_list, now=ts_now, prune_stale=True)
        running = [r for r in normalized if str(r.get("status") or "") == "running"]
        running_ids = {r["run_id"] for r in running}
        prev_focused = sanitize_run_id(str(raw.get("focused_run_id") or ""))
        focused = prev_focused if prev_focused in running_ids else safe_id
        payload = {
            "revision": int(raw.get("revision") or 0) + 1,
            "updated_at": ts_now,
            "focused_run_id": focused,
            "runs": normalized,
        }
        _atomic_write_text(path, json.dumps(payload, ensure_ascii=False) + "\n")
        return True


_ACTIVE_RUNS_LAST_FLUSH: dict[str, tuple[float, str, str, str, str]] = {}


def _update_active_runs_unlocked(ev_dict: dict[str, Any]) -> None:
    """Update ~/.dual-ai/events/active_runs.json atomically (caller holds events.lock)."""
    run_id = sanitize_run_id(str(ev_dict.get("run_id") or ""))
    if not run_id:
        return
    ev_type = str(ev_dict.get("type") or "")
    payload = ev_dict.get("payload") if isinstance(ev_dict.get("payload"), dict) else {}
    now_mono = time.monotonic()
    # Throttle rapid identical intermediate events (NEVER throttle title sync, source upgrade, or resume deadline)
    sig = (ev_type, str(ev_dict.get("node") or ""), str(ev_dict.get("model") or ""), str(ev_dict.get("phase") or ""))
    exempt_throttle = (
        ev_type in ("run.started", "run.completed", "run.error", "phase.route", "worker.failed")
        or bool(payload.get("dialog_title"))
        or bool(payload.get("upgrade_source"))
        or bool(payload.get("resume_deadline_ts"))
    )
    if not exempt_throttle:
        prev = _ACTIVE_RUNS_LAST_FLUSH.get(run_id)
        if prev is not None and (now_mono - prev[0]) < 0.15 and prev[1:] == sig:
            return
    _ACTIVE_RUNS_LAST_FLUSH[run_id] = (now_mono, *sig)
    if len(_ACTIVE_RUNS_LAST_FLUSH) > 64:
        _ACTIVE_RUNS_LAST_FLUSH.clear()

    path = get_active_runs_path()
    raw = _read_json_with_retry(path, attempts=2)
    now = float(ev_dict.get("ts") or time.time())
    prev_rev = int(raw.get("revision") or 0) if isinstance(raw, dict) else 0
    prev_focused = sanitize_run_id(str(raw.get("focused_run_id") or "")) if isinstance(raw, dict) else ""
    # Load WITHOUT pruning first so stale_closed entries within the 120s revival window can be cleanly revived!
    runs_list = _normalize_active_runs_list(raw.get("runs") if isinstance(raw, dict) else [], now=now, prune_stale=False)

    seq = int(ev_dict.get("seq") or 0)
    is_sub_ev = bool(payload.get("is_subagent"))

    by_id = {r["run_id"]: r for r in runs_list}
    entry = by_id.get(run_id)
    if entry is None:
        mode_str = str(payload.get("mode") or "")
        src_str = str(payload.get("source") or (
            "chat" if mode_str == "chat" else ("gateway" if mode_str == "gateway" else "dual")
        ))
        entry = {
            "run_id": run_id,
            "status": "running",
            "mode": mode_str,
            "source": src_str,
            "protocol": str(payload.get("protocol") or ""),
            "leader": str(payload.get("leader") or ""),
            "workspace": str(payload.get("workspace") or ""),
            "workspace_path": str(payload.get("workspace_path") or ""),
            "dialog_title": str(payload.get("dialog_title") or "")[:64],
            "title_is_official": bool(payload.get("title_is_official", False)),
            "is_subagent": bool(is_sub_ev and ev_type == "run.started"),
            "subagent_role": str(payload.get("subagent_role") or "")[:40] if (is_sub_ev and ev_type == "run.started") else "",
            "workflow": str(payload.get("workflow") or ""),
            "conversation_id": str(payload.get("conversation_id") or ""),
            "node": str(ev_dict.get("node") or "hub"),
            "model": str(ev_dict.get("model") or payload.get("requested_model") or ""),
            "effort": str(ev_dict.get("effort") or ""),
            "phase": str(ev_dict.get("phase") or "plan"),
            "brief": str(payload.get("brief") or "")[:160],
            "provider_label": str(payload.get("provider_label") or ""),
            "reason": str(payload.get("reason") or ""),
            "reason_i18n": payload.get("reason_i18n") if isinstance(payload.get("reason_i18n"), dict) else None,
            "last_summary": str(ev_dict.get("summary") or "")[:180],
            "last_i18n": payload.get("i18n") if isinstance(payload.get("i18n"), dict) else None,
            "started_at": now,
            "last_event_at": now,
            "last_seq": seq,
        }
        runs_list.insert(0, entry)
    else:
        entry["last_event_at"] = now
        entry["last_seq"] = max(int(entry.get("last_seq") or 0), seq)
        if ev_dict.get("phase"):
            entry["phase"] = str(ev_dict["phase"])
        if ev_dict.get("summary") and not bool(payload.get("silent_title_sync")):
            entry["last_summary"] = str(ev_dict["summary"])[:180]
        if isinstance(payload.get("i18n"), dict):
            entry["last_i18n"] = payload["i18n"]
        # Attached subagent events rolled into a parent conversation MUST NOT overwrite parent identity/model/node!
        sub_into_parent = is_sub_ev and not bool(entry.get("is_subagent", False))
        if not sub_into_parent:
            if ev_dict.get("node") and str(ev_dict.get("node")) != "hub":
                entry["node"] = str(ev_dict["node"])
            if ev_dict.get("model"):
                entry["model"] = str(ev_dict["model"])
            if ev_dict.get("effort"):
                entry["effort"] = str(ev_dict["effort"])
            if payload.get("provider_label"):
                entry["provider_label"] = str(payload["provider_label"])
            if payload.get("reason"):
                entry["reason"] = str(payload["reason"])
            if isinstance(payload.get("reason_i18n"), dict):
                entry["reason_i18n"] = payload["reason_i18n"]
        if payload.get("brief") and not entry.get("brief"):
            entry["brief"] = str(payload["brief"])[:160]
        if payload.get("workspace") and not entry.get("workspace"):
            entry["workspace"] = str(payload["workspace"])
        if payload.get("workspace_path") and not entry.get("workspace_path"):
            entry["workspace_path"] = str(payload["workspace_path"])
        if payload.get("dialog_title") and not sub_into_parent:
            incoming_t = str(payload["dialog_title"])[:64]
            if payload.get("title_is_official") or not entry.get("dialog_title"):
                entry["dialog_title"] = incoming_t
                if payload.get("title_is_official"):
                    entry["title_is_official"] = True
        if ev_type == "run.started":
            if payload.get("subagent_role") and not entry.get("subagent_role"):
                entry["subagent_role"] = str(payload["subagent_role"])[:40]
            if is_sub_ev:
                entry["is_subagent"] = True
        if payload.get("workflow") and not entry.get("workflow"):
            entry["workflow"] = str(payload["workflow"])
        if payload.get("conversation_id") and not entry.get("conversation_id"):
            entry["conversation_id"] = str(payload["conversation_id"])
        if payload.get("upgrade_source"):
            entry["source"] = str(payload["upgrade_source"])
        if payload.get("upgrade_mode"):
            entry["mode"] = str(payload["upgrade_mode"])

    stale_closed = bool(entry.get("stale_closed"))
    stale_at = float(entry.get("stale_at") or entry.get("ended_at") or 0.0)
    revivable = stale_closed and (stale_at <= 0.0 or (now - stale_at) <= 120.0)
    already_terminal = str(entry.get("status") or "") in ("completed", "error") and not revivable
    if ev_type == "run.started" and not already_terminal:
        entry["status"] = "running"
        entry["started_at"] = now
        entry.pop("ended_at", None)
        entry.pop("stale_closed", None)
        entry.pop("stale_at", None)
        entry.pop("resume_deadline_ts", None)
    elif ev_type in ("worker.started", "phase.changed", "phase.route") and not already_terminal:
        if revivable or str(entry.get("source") or "") in ("dual", "gateway", "chat"):
            entry["status"] = "running"
            entry.pop("ended_at", None)
            entry.pop("stale_closed", None)
            entry.pop("stale_at", None)
        if payload.get("resume_deadline_ts"):
            entry["resume_deadline_ts"] = float(payload["resume_deadline_ts"])
        elif ev_type == "worker.started" and not is_sub_ev:
            entry.pop("resume_deadline_ts", None)
    elif ev_type in ("run.completed", "run.error"):
        entry["status"] = "error" if ev_type == "run.error" else "completed"
        entry["ended_at"] = now
        entry.pop("stale_closed", None)
        entry.pop("stale_at", None)
        entry.pop("resume_deadline_ts", None)

    normalized = _normalize_active_runs_list(runs_list, now=now, prune_stale=True)
    running = [r for r in normalized if str(r.get("status") or "") == "running"]
    running_ids = {r["run_id"] for r in running}

    # Anti-flicker focus rule: switch focus on non-subagent run.started, external dual/gateway worker.started,
    # or when focused run ends (hand off to another still-running run).
    focused = prev_focused
    if (ev_type == "run.started" and not bool(entry.get("is_subagent", False))) or (
        ev_type == "worker.started"
        and str(entry.get("source") or "") in ("dual", "gateway")
        and str(ev_dict.get("node") or "") not in ("", "hub")
    ):
        focused = run_id
    elif ev_type in ("run.completed", "run.error"):
        if focused == run_id and running:
            focused = running[0]["run_id"]
        elif not focused:
            focused = run_id
    elif not focused or (running_ids and focused not in running_ids):
        focused = running[0]["run_id"] if running else run_id

    state_obj = {
        "revision": prev_rev + 1,
        "updated_at": now,
        "focused_run_id": focused,
        "runs": normalized,
    }
    _atomic_write_text(path, json.dumps(state_obj, ensure_ascii=False) + "\n")


def _parse_jsonl_events(path: Path, *, limit: int | None = None, since_seq: int = 0) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    first_started: dict[str, Any] | None = None
    tail: deque[dict[str, Any]] | None = deque(maxlen=limit) if limit and limit > 0 else None
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                s = ln.strip()
                if not s:
                    continue
                try:
                    ev = json.loads(s)
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                seq = int(ev.get("seq") or 0)
                if since_seq > 0 and seq <= since_seq:
                    continue
                if first_started is None and ev.get("type") == "run.started":
                    first_started = ev
                if tail is not None:
                    tail.append(ev)
                else:
                    out.append(ev)
    except OSError:
        return []

    if tail is not None:
        items = list(tail)
        # Always preserve run.started metadata at head if tail truncated past index 0 (when since_seq == 0)
        if since_seq <= 0 and first_started is not None and items and items[0].get("seq") != first_started.get("seq"):
            items = [first_started, *items[1:]]
        return items
    return out


def read_live_events(
    limit: int | None = 500,
    *,
    run_id: str | None = None,
    since_seq: int = 0,
) -> list[dict[str, Any]]:
    """Read un-interleaved events for the target or latest run (authoritative history first, live.jsonl fallback)."""
    target_id = str(run_id or "").strip()
    if not target_id:
        cur = read_current_run()
        if cur and cur.get("run_id"):
            target_id = str(cur["run_id"])
    if target_id:
        safe_id = sanitize_run_id(target_id)
        if safe_id:
            hist_path = get_history_dir() / f"{safe_id}.jsonl"
            if hist_path.is_file():
                return _parse_jsonl_events(hist_path, limit=limit, since_seq=since_seq)

    # Compatibility fallback: read live.jsonl and isolate only the latest run_id
    live_path = get_dual_ai_home() / "events" / "live.jsonl"
    raw = _parse_jsonl_events(live_path, limit=None, since_seq=0)
    if not raw:
        return []
    latest_run_id = ""
    for ev in reversed(raw):
        if ev.get("type") == "run.started" and ev.get("run_id"):
            latest_run_id = str(ev["run_id"])
            break
    if not latest_run_id:
        latest_run_id = str(raw[-1].get("run_id") or "")
    filtered = [ev for ev in raw if (not latest_run_id or str(ev.get("run_id") or "") == latest_run_id)]
    if since_seq > 0:
        filtered = [ev for ev in filtered if int(ev.get("seq") or 0) > since_seq]
    if limit and limit > 0 and len(filtered) > limit:
        head = filtered[0] if since_seq <= 0 and filtered[0].get("type") == "run.started" else None
        sliced = filtered[-limit:]
        if head is not None and sliced and sliced[0].get("seq") != head.get("seq"):
            sliced = [head, *sliced[1:]]
        return sliced
    return filtered


def read_hud_state() -> dict[str, Any] | None:
    path = get_hud_state_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def post_hud_event(event_dict: dict[str, Any], *, timeout_sec: float = 0.2) -> bool:
    """Fail-silent local IPC push to the HUD daemon; never throws or blocks core execution."""
    state = read_hud_state()
    if not state:
        return False
    host = str(state.get("host") or "127.0.0.1")
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False
    port = int(state.get("port") or 4299)
    token = str(state.get("token") or "")
    if not token:
        return False
    body = json.dumps(event_dict, ensure_ascii=False).encode("utf-8")
    conn = http.client.HTTPConnection(host, port, timeout=timeout_sec)
    try:
        conn.request(
            "POST",
            "/api/event",
            body=body,
            headers={
                "Content-Type": "application/json",
                "X-DualAI-Token": token,
                "Host": f"{host}:{port}",
            },
        )
        resp = conn.getresponse()
        resp.read(256)
        return 200 <= resp.status < 300
    except Exception:
        return False
    finally:
        conn.close()


def ensure_hud_awake(hud_config: dict[str, Any]) -> bool:
    """Ensure the floating HUD overlay daemon is running if enabled & auto_launch is true."""
    if not hud_config or not hud_config.get("enabled") or not hud_config.get("auto_launch"):
        return False
    if str(hud_config.get("overlay_mode") or "auto").lower() == "off":
        return False
    state = read_hud_state()
    if state:
        host = str(state.get("host") or "127.0.0.1")
        port = int(state.get("port") or hud_config.get("port") or 4299)
        conn = http.client.HTTPConnection(host, port, timeout=0.2)
        try:
            conn.request("GET", "/api/health", headers={"Host": f"{host}:{port}"})
            resp = conn.getresponse()
            resp.read(256)
            if resp.status == 200:
                return True
        except Exception:
            pass
        finally:
            conn.close()

    try:
        from dual_ai.hud.overlay import spawn_detached_overlay

        return spawn_detached_overlay(
            port=int(hud_config.get("port") or 4299),
            mode=str(hud_config.get("overlay_mode") or "auto"),
            wait_ready_sec=1.5,
        )
    except Exception:
        return False


class RunEventBus:
    """Thread-safe event emitter for a single orchestration run (history + atomic live pointer + HUD)."""

    def __init__(
        self,
        run_id: str,
        *,
        hud_config: dict[str, Any] | None = None,
        persist_history: bool = True,
        emit_hud: bool = True,
        wake_hud: bool | None = None,
        attach_existing: bool = False,
    ) -> None:
        self.run_id = sanitize_run_id(run_id) or f"run_{int(time.time())}"
        self.start_mono = time.monotonic()
        self._lock = threading.Lock()
        self._seq = 0
        self._events: list[dict[str, Any]] = []
        self._persist = persist_history
        self._attach_existing = attach_existing
        hud_enabled = bool((hud_config or {}).get("enabled", True))
        self._emit_hud = emit_hud and hud_enabled
        self._wake_hud = (emit_hud if wake_hud is None else wake_hud) and hud_enabled
        self._history_path: Path | None = None
        if persist_history:
            hist_dir = get_history_dir()
            hist_dir.mkdir(parents=True, exist_ok=True)
            self._history_path = hist_dir / f"{self.run_id}.jsonl"
            if attach_existing and self._history_path.is_file():
                try:
                    fsize = self._history_path.stat().st_size
                    with self._history_path.open("rb") as rbf:
                        first_raw = rbf.readline(65536)
                        if first_raw:
                            try:
                                first_ts = float(json.loads(first_raw.decode("utf-8", errors="replace")).get("ts") or 0.0)
                                if first_ts > 0:
                                    self.start_mono = time.monotonic() - max(0.0, time.time() - first_ts)
                            except Exception:
                                pass
                        rbf.seek(max(0, fsize - 8192))
                        tail_chunk = rbf.read().decode("utf-8", errors="replace")
                        for ln in tail_chunk.splitlines():
                            s = ln.strip()
                            if not s or not s.startswith("{"):
                                continue
                            try:
                                self._seq = max(self._seq, int(json.loads(s).get("seq") or 0))
                            except Exception:
                                pass
                except OSError:
                    pass
        if self._wake_hud and hud_config:
            ensure_hud_awake(hud_config)

    @property
    def events(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)

    def emit(
        self,
        event_type: str,
        *,
        phase: str,
        node: str = "hub",
        model: str = "",
        effort: str = "",
        summary: str = "",
        files: list[str] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        safe_summary = redact_secrets(summary)
        safe_payload = redact_obj(payload or {})
        with self._lock:
            self._seq += 1
            ev = RunEvent(
                run_id=self.run_id,
                seq=self._seq,
                ts=time.time(),
                elapsed_sec=round(time.monotonic() - self.start_mono, 2),
                type=event_type,
                phase=phase,
                node=node,
                model=model,
                effort=effort,
                summary=safe_summary,
                files=list(files or ()),
                payload=safe_payload,
            )
            ev_dict = ev.to_dict()
            self._events.append(ev_dict)
            serialized = json.dumps(ev_dict, ensure_ascii=False) + "\n"

        if self._persist and self._history_path is not None:
            try:
                with cross_process_lock(_events_lock_path()):
                    if self._attach_existing and self._history_path.is_file():
                        # O(1) tail read to keep seq strictly monotonic across cross-process appends
                        last_file_seq = 0
                        try:
                            fsize = self._history_path.stat().st_size
                            with self._history_path.open("rb") as rfh:
                                rfh.seek(max(0, fsize - 8192))
                                for raw_ln in rfh.read().decode("utf-8", errors="replace").splitlines():
                                    s = raw_ln.strip()
                                    if not s or not s.startswith("{"):
                                        continue
                                    try:
                                        last_file_seq = max(last_file_seq, int(json.loads(s).get("seq") or 0))
                                    except Exception:
                                        pass
                        except OSError:
                            pass
                        if last_file_seq >= ev_dict["seq"]:
                            with self._lock:
                                self._seq = last_file_seq + 1
                                ev_dict["seq"] = self._seq
                            serialized = json.dumps(ev_dict, ensure_ascii=False) + "\n"
                    with self._history_path.open("a", encoding="utf-8") as fh:
                        fh.write(serialized)

                    try:
                        cur_path = get_current_run_path()
                        cur = read_current_run()
                        live_path = get_live_events_path()

                        if event_type == "run.started":
                            gen = int((cur or {}).get("generation") or 0) + 1
                            mode_str = str(safe_payload.get("mode") or "")
                            src_str = str(safe_payload.get("source") or (
                                "chat" if mode_str == "chat" else ("gateway" if mode_str == "gateway" else "dual")
                            ))
                            pointer = {
                                "generation": gen,
                                "run_id": self.run_id,
                                "started_at": ev.ts,
                                "status": "running",
                                "mode": mode_str,
                                "source": src_str,
                                "protocol": str(safe_payload.get("protocol") or ""),
                                "leader": str(safe_payload.get("leader") or ""),
                            }
                            _atomic_write_text(cur_path, json.dumps(pointer, ensure_ascii=False) + "\n")
                            _atomic_write_text(live_path, serialized)
                        elif cur is None or str(cur.get("run_id") or "") == self.run_id:
                            with live_path.open("a", encoding="utf-8") as lfh:
                                lfh.write(serialized)
                            if cur is not None and safe_payload.get("upgrade_source"):
                                cur["source"] = str(safe_payload["upgrade_source"])
                                if safe_payload.get("upgrade_mode"):
                                    cur["mode"] = str(safe_payload["upgrade_mode"])
                                _atomic_write_text(cur_path, json.dumps(cur, ensure_ascii=False) + "\n")
                            if event_type in ("run.completed", "run.error") and cur is not None:
                                cur["status"] = "error" if event_type == "run.error" else "completed"
                                cur["ended_at"] = ev.ts
                                _atomic_write_text(cur_path, json.dumps(cur, ensure_ascii=False) + "\n")
                    except Exception:
                        pass

                    try:
                        _update_active_runs_unlocked(ev_dict)
                    except Exception:
                        pass
            except Exception:
                pass

        if self._emit_hud:
            post_hud_event(ev_dict)
        return ev_dict


def list_run_history(limit: int = 50) -> list[dict[str, Any]]:
    """Return recent saved runs (newest first) in a single pass for HUD replay & KPIs."""
    hist_dir = get_history_dir()
    if not hist_dir.is_dir():
        return []
    dated_files: list[tuple[float, Path]] = []
    for p in hist_dir.glob("*.jsonl"):
        try:
            dated_files.append((p.stat().st_mtime, p))
        except OSError:
            continue
    dated_files.sort(key=lambda x: x[0], reverse=True)
    files = [p for _, p in dated_files[:limit]]
    cur_ptr = read_current_run() or {}
    cur_run_id = str(cur_ptr.get("run_id") or "")
    active_running_ids = {r["run_id"] for r in read_active_runs(running_only=True)}
    if cur_run_id and str(cur_ptr.get("status") or "") == "running":
        active_running_ids.add(cur_run_id)
    now_ts = time.time()

    summaries: list[dict[str, Any]] = []
    for path in files:
        try:
            first_line = ""
            last_line = ""
            count = 0
            reroutes = 0
            saw_fail = False
            upgraded_dual = False
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    s = raw.strip()
                    if not s:
                        continue
                    if not first_line:
                        first_line = s
                    if '"worker.failed"' in s:
                        saw_fail = True
                    elif saw_fail and '"worker.started"' in s:
                        reroutes += 1
                        saw_fail = False
                    if not upgraded_dual and ('"upgrade_source": "dual"' in s or '"upgrade_source":"dual"' in s):
                        upgraded_dual = True
                    last_line = s
                    count += 1
            if not first_line:
                continue
            first = json.loads(first_line)
            last = json.loads(last_line)
            last_type = last.get("type")
            item_run_id = str(first.get("run_id") or path.stem)
            last_ts = float(last.get("ts") or first.get("ts") or 0.0)
            is_known_running = item_run_id in active_running_ids
            is_stale_orphan = last_type not in ("run.completed", "run.error") and (
                (bool(active_running_ids) and not is_known_running)
                or (not active_running_ids and bool(cur_run_id) and item_run_id != cur_run_id)
                or (last_ts > 0 and (now_ts - last_ts) > 600.0)
            )
            status = (
                "error"
                if last_type == "run.error"
                else ("completed" if (last_type == "run.completed" or is_stale_orphan) else "running")
            )
            first_payload = first.get("payload") or {}
            mode_val = str(first_payload.get("mode") or "consult")
            source_val = str(first_payload.get("source") or (
                "chat" if mode_val == "chat" else ("gateway" if mode_val == "gateway" else "dual")
            ))
            if source_val == "chat" and upgraded_dual:
                source_val = "dual"
            summaries.append(
                {
                    "run_id": item_run_id,
                    "ts": first.get("ts"),
                    "elapsed_sec": last.get("elapsed_sec", 0.0),
                    "mode": mode_val,
                    "source": source_val,
                    "protocol": str(first_payload.get("protocol") or ""),
                    "model": str(first.get("model") or first_payload.get("requested_model") or ""),
                    "leader": first_payload.get("leader", "cli"),
                    "workspace": str(first_payload.get("workspace") or ""),
                    "brief": str(first_payload.get("brief") or "")[:120],
                    "status": status,
                    "event_count": count,
                    "reroutes": reroutes,
                }
            )
        except Exception:
            continue
    return summaries


def compute_run_metrics(history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Compute aggregate routing KPIs including compact token usage counters."""
    runs = history if history is not None else list_run_history(limit=50)
    requests = len(runs)
    reroutes = sum(int(r.get("reroutes") or 0) for r in runs)
    errors = 0
    last_error_run_id = ""
    for r in runs:
        if str(r.get("status") or "") == "error":
            errors += 1
            if not last_error_run_id:
                last_error_run_id = str(r.get("run_id") or "")
    usage_compact = {
        "usage_day": "",
        "today_tokens": 0,
        "today_input": 0,
        "today_output": 0,
        "today_reasoning": 0,
        "today_cached": 0,
        "all_time_tokens": 0,
    }
    try:
        from dual_ai.usage_store import get_compact_usage_counters

        u = get_compact_usage_counters()
        usage_compact = {
            "usage_day": str(u.get("day") or ""),
            "today_tokens": int(u.get("today_tokens") or 0),
            "today_input": int(u.get("today_input") or 0),
            "today_output": int(u.get("today_output") or 0),
            "today_reasoning": int(u.get("today_reasoning") or 0),
            "today_cached": int(u.get("today_cached") or 0),
            "all_time_tokens": int(u.get("all_time_tokens") or 0),
        }
    except Exception:
        pass
    return {
        "requests": requests,
        "reroutes": reroutes,
        "errors": errors,
        "last_error_run_id": last_error_run_id,
        **usage_compact,
    }


_SAFE_RUN_ID_RE = __import__("re").compile(r"[^A-Za-z0-9_-]+")
_VALID_PHASES = frozenset({"plan", "route", "review", "verify"})


def sanitize_run_id(raw: str | None) -> str:
    return _SAFE_RUN_ID_RE.sub("", str(raw or "").strip())[:80]


def has_run_history(run_id: str | None) -> bool:
    safe_id = sanitize_run_id(run_id)
    if not safe_id:
        return False
    return (get_history_dir() / f"{safe_id}.jsonl").is_file()


def resolve_active_handoff_run_id(
    *,
    conversation_id: str = "",
    brief: str = "",
    workspace: str = "",
) -> str:
    """Resolve the exact calling Antigravity/hook run_id via conversation_id or PreToolUse handoff."""
    from dual_ai.config import get_hook_sessions_path

    cid = str(conversation_id or "").strip()
    now_ts = time.time()
    running_runs = read_active_runs(running_only=True)
    running_by_id = {str(r.get("run_id") or ""): r for r in running_runs if r.get("run_id")}

    # 1. Exact conversation_id match
    if cid:
        for r in running_runs:
            if str(r.get("conversation_id") or "").strip() == cid and not bool(r.get("is_subagent", False)):
                rid = sanitize_run_id(str(r.get("run_id") or ""))
                if rid and has_run_history(rid):
                    return rid

    # 2. Exact PreToolUse __pending_dual_handoff__ written <45s ago right before MCP call
    sessions_path = get_hook_sessions_path()
    if sessions_path.is_file():
        sess = _read_json_with_retry(sessions_path, attempts=3)
        if not isinstance(sess, dict):
            sess = {}
        if isinstance(sess, dict):
            if cid and isinstance(sess.get(cid), dict):
                s_rec = sess[cid]
                if not bool(s_rec.get("closed")) and not s_rec.get("attached_parent_run_id"):
                    rid = sanitize_run_id(str(s_rec.get("run_id") or ""))
                    if rid and rid in running_by_id and has_run_history(rid):
                        return rid
            handoffs = sess.get("__pending_dual_handoff__")
            if isinstance(handoffs, list) and handoffs:
                brief_norm = " ".join(str(brief or "").split()).strip()[:80]
                valid_h: list[dict[str, Any]] = []
                for h in handoffs:
                    if not isinstance(h, dict):
                        continue
                    h_ts = float(h.get("ts") or 0.0)
                    h_rid = sanitize_run_id(str(h.get("run_id") or ""))
                    if 0.0 <= (now_ts - h_ts) < 45.0 and h_rid and h_rid in running_by_id and has_run_history(h_rid):
                        valid_h.append(h)
                if valid_h:
                    if brief_norm:
                        for h in reversed(valid_h):
                            hp = str(h.get("brief_prefix") or "").strip()
                            if hp and (hp in brief_norm or brief_norm in hp):
                                return sanitize_run_id(str(h["run_id"]))
                    return sanitize_run_id(str(valid_h[-1]["run_id"]))

    # 3. Unambiguous workspace or unique active hook candidate fallback
    hook_candidates = [
        r
        for r in running_runs
        if not bool(r.get("is_subagent", False))
        and (
            str(r.get("source") or "") == "chat"
            or (str(r.get("source") or "") == "dual" and str(r.get("run_id") or "").startswith("dual_"))
        )
        and (now_ts - float(r.get("started_at") or 0.0)) < 180.0
        and has_run_history(str(r.get("run_id") or ""))
    ]
    clean_ws = str(workspace or "").strip()
    if clean_ws:
        ws_matches = [r for r in hook_candidates if str(r.get("workspace") or "").lower() == clean_ws.lower()]
        if len(ws_matches) == 1:
            return sanitize_run_id(str(ws_matches[0]["run_id"]))
    if len(hook_candidates) == 1:
        return sanitize_run_id(str(hook_candidates[0]["run_id"]))
    return ""


def emit_session_event(
    action: str,
    *,
    run_id: str | None = None,
    brief: str = "",
    phase: str = "",
    node: str = "",
    model: str = "",
    effort: str = "",
    summary: str = "",
    files: list[str] | tuple[str, ...] = (),
    response: str = "",
    duration_ms: int = 0,
    leader: str = "antigravity",
    mode: str = "swarm",
    workspace: str = "",
    dialog_title: str = "",
    conversation_id: str = "",
    roster: list[dict[str, Any]] | None = None,
    provider_count: int | None = None,
    model_count: int | None = None,
    hud_config: dict[str, Any] | None = None,
    emit_hud: bool = True,
    wake_hud: bool = False,
) -> dict[str, Any]:
    """Emit instant leader-session Star-Map telemetry so /dual-ai lights up on frame 1."""
    import uuid as _uuid

    act = str(action or "").strip().lower()
    if act not in ("start", "phase", "worker_start", "worker_done", "worker_fail", "complete", "error"):
        raise ValueError(f"不支持的事件动作：{action}")

    safe_files = [str(f) for f in (files or ()) if str(f).strip()][:12]
    safe_node = str(node or "").strip() or "hub"
    safe_phase = str(phase or "").strip().lower()
    clean_ws = str(workspace or "").strip()[:64]
    clean_title = str(dialog_title or "").strip()[:48] or (" ".join(str(brief or "").split()).strip()[:28])

    if act == "start":
        resolved_run_id = sanitize_run_id(run_id)
        attach_chat = False
        if not resolved_run_id:
            handoff_id = resolve_active_handoff_run_id(
                conversation_id=conversation_id,
                brief=brief,
                workspace=clean_ws,
            )
            if handoff_id:
                resolved_run_id = handoff_id
                attach_chat = True
            elif len(read_active_runs(running_only=True)) <= 1:
                now_ts = time.time()
                cur = read_current_run()
                if (
                    cur
                    and str(cur.get("status") or "") == "running"
                    and str(cur.get("source") or "") == "chat"
                    and cur.get("run_id")
                    and (now_ts - float(cur.get("started_at") or 0.0)) < 180.0
                    and has_run_history(str(cur.get("run_id")))
                ):
                    resolved_run_id = sanitize_run_id(str(cur.get("run_id")))
                    attach_chat = True
        if not resolved_run_id:
            resolved_run_id = f"session_{time.strftime('%Y%m%d_%H%M%S')}_{_uuid.uuid4().hex[:6]}"
        bus = RunEventBus(
            resolved_run_id,
            hud_config=hud_config,
            persist_history=True,
            emit_hud=emit_hud,
            wake_hud=wake_hud,
            attach_existing=attach_chat,
        )
        emitted: list[dict[str, Any]] = []
        if attach_chat:
            # Never overwrite an existing hook conversation's real sidebar title when attaching!
            ev = bus.emit(
                "phase.route",
                phase="route",
                node="hub",
                summary=summary or f"已接入 /dual-ai 多模型协作：{str(brief or '')[:80]}",
                files=safe_files,
                payload={
                    "upgrade_source": "dual",
                    "upgrade_mode": str(mode or "swarm"),
                    "brief": str(brief or summary or ""),
                    "workspace": clean_ws,
                },
            )
            emitted.append(ev)
        else:
            start_payload: dict[str, Any] = {
                "mode": str(mode or "swarm"),
                "source": "dual",
                "leader": str(leader or "antigravity"),
                "brief": str(brief or summary or "Dual AI 协作任务"),
                "workspace": clean_ws,
                "dialog_title": clean_title,
                "workflow": "leader_session",
            }
            if roster:
                start_payload["roster"] = roster
            if isinstance(provider_count, int):
                start_payload["provider_count"] = provider_count
            if isinstance(model_count, int):
                start_payload["model_count"] = model_count
            ev = bus.emit(
                "run.started",
                phase="plan",
                node="hub",
                summary=summary or f"拆解任务：{str(brief or '')[:90]}",
                files=safe_files,
                payload=start_payload,
            )
            emitted.append(ev)
        if safe_node != "hub":
            ev2 = bus.emit(
                "worker.started",
                phase="plan" if not attach_chat else "route",
                node=safe_node,
                model=str(model or ""),
                effort=str(effort or ""),
                summary=summary or f"{safe_node} 正在拆解与分析任务...",
                files=safe_files,
            )
            emitted.append(ev2)
        return {"ok": True, "run_id": resolved_run_id, "seq": emitted[-1]["seq"], "events": emitted}

    resolved_run_id = sanitize_run_id(run_id)
    if not resolved_run_id:
        cur = read_current_run()
        if cur and str(cur.get("status") or "") == "running" and cur.get("run_id"):
            resolved_run_id = sanitize_run_id(str(cur.get("run_id")))
    if not resolved_run_id:
        resolved_run_id = f"session_{time.strftime('%Y%m%d_%H%M%S')}_{_uuid.uuid4().hex[:6]}"

    existing = has_run_history(resolved_run_id)
    bus = RunEventBus(
        resolved_run_id,
        hud_config=hud_config,
        persist_history=True,
        emit_hud=emit_hud,
        wake_hud=False,
        attach_existing=existing,
    )
    emitted: list[dict[str, Any]] = []
    if not existing:
        emitted.append(
            bus.emit(
                "run.started",
                phase="plan",
                node="hub",
                summary=summary or f"启动任务：{str(brief or '')[:90]}",
                files=safe_files,
                payload={
                    "mode": str(mode or "swarm"),
                    "leader": str(leader or "antigravity"),
                    "brief": str(brief or summary or "Dual AI 协作任务"),
                    "workflow": "leader_session",
                },
            )
        )

    if act == "phase":
        resolved_phase = safe_phase if safe_phase in _VALID_PHASES else "route"
        ev_type = "phase.route" if resolved_phase == "route" else "phase.changed"
        emitted.append(
            bus.emit(
                ev_type,
                phase=resolved_phase,
                node=safe_node,
                model=str(model or ""),
                effort=str(effort or ""),
                summary=summary or f"进入阶段：{resolved_phase.upper()}",
                files=safe_files,
            )
        )
        if safe_node != "hub":
            emitted.append(
                bus.emit(
                    "worker.started",
                    phase=resolved_phase,
                    node=safe_node,
                    model=str(model or ""),
                    effort=str(effort or ""),
                    summary=summary or f"{safe_node} 正在执行 {resolved_phase.upper()}...",
                    files=safe_files,
                )
            )
    elif act == "worker_start":
        resolved_phase = safe_phase if safe_phase in _VALID_PHASES else "review"
        emitted.append(
            bus.emit(
                "worker.started",
                phase=resolved_phase,
                node=safe_node,
                model=str(model or ""),
                effort=str(effort or ""),
                summary=summary or f"{safe_node} 正在处理中...",
                files=safe_files,
            )
        )
    elif act == "worker_done":
        resolved_phase = safe_phase if safe_phase in _VALID_PHASES else "verify"
        emitted.append(
            bus.emit(
                "worker.completed",
                phase=resolved_phase,
                node=safe_node,
                model=str(model or ""),
                effort=str(effort or ""),
                summary=summary or f"{safe_node} 已完成。",
                files=safe_files,
                payload={"duration_ms": int(duration_ms or 0), "response": str(response or summary or "")},
            )
        )
    elif act == "worker_fail":
        resolved_phase = safe_phase if safe_phase in _VALID_PHASES else "review"
        emitted.append(
            bus.emit(
                "worker.failed",
                phase=resolved_phase,
                node=safe_node,
                model=str(model or ""),
                effort=str(effort or ""),
                summary=summary or f"{safe_node} 执行失败。",
                files=safe_files,
            )
        )
    elif act == "complete":
        emitted.append(
            bus.emit(
                "run.completed",
                phase="verify",
                node="hub",
                model=str(model or ""),
                effort=str(effort or ""),
                summary=summary or "协作验证与交付已完成。",
                files=safe_files,
            )
        )
    elif act == "error":
        emitted.append(
            bus.emit(
                "run.error",
                phase="verify",
                node="hub",
                model=str(model or ""),
                effort=str(effort or ""),
                summary=summary or "任务执行失败。",
                files=safe_files,
            )
        )

    return {"ok": True, "run_id": resolved_run_id, "seq": emitted[-1]["seq"], "events": emitted}


def load_run_events(run_id: str, *, limit: int | None = None, since_seq: int = 0) -> list[dict[str, Any]]:
    safe_id = sanitize_run_id(run_id)
    if not safe_id:
        return []
    return _parse_jsonl_events(get_history_dir() / f"{safe_id}.jsonl", limit=limit, since_seq=since_seq)
