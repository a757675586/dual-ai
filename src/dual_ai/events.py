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


def _events_lock_path() -> Path:
    return get_events_dir() / "events.lock"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def read_current_run() -> dict[str, Any] | None:
    path = get_dual_ai_home() / "events" / "current_run.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("run_id") else None
    except Exception:
        return None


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
        safe_id = "".join(ch for ch in target_id if ch.isalnum() or ch in ("-", "_"))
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
    ) -> None:
        self.run_id = run_id
        self.start_mono = time.monotonic()
        self._lock = threading.Lock()
        self._seq = 0
        self._events: list[dict[str, Any]] = []
        self._persist = persist_history
        hud_enabled = bool((hud_config or {}).get("enabled", True))
        self._emit_hud = emit_hud and hud_enabled
        self._wake_hud = (emit_hud if wake_hud is None else wake_hud) and hud_enabled
        self._history_path: Path | None = None
        if persist_history:
            hist_dir = get_history_dir()
            hist_dir.mkdir(parents=True, exist_ok=True)
            self._history_path = hist_dir / f"{run_id}.jsonl"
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
                    with self._history_path.open("a", encoding="utf-8") as fh:
                        fh.write(serialized)

                    cur_path = get_current_run_path()
                    cur = read_current_run()
                    live_path = get_live_events_path()

                    if event_type == "run.started":
                        gen = int((cur or {}).get("generation") or 0) + 1
                        pointer = {
                            "generation": gen,
                            "run_id": self.run_id,
                            "started_at": ev.ts,
                            "status": "running",
                            "mode": str(safe_payload.get("mode") or ""),
                            "leader": str(safe_payload.get("leader") or ""),
                        }
                        _atomic_write_text(cur_path, json.dumps(pointer, ensure_ascii=False) + "\n")
                        _atomic_write_text(live_path, serialized)
                    elif cur is None or str(cur.get("run_id") or "") == self.run_id:
                        with live_path.open("a", encoding="utf-8") as lfh:
                            lfh.write(serialized)
                        if event_type in ("run.completed", "run.error") and cur is not None:
                            cur["status"] = "error" if event_type == "run.error" else "completed"
                            cur["ended_at"] = ev.ts
                            _atomic_write_text(cur_path, json.dumps(cur, ensure_ascii=False) + "\n")
            except Exception:
                pass

        if self._emit_hud:
            post_hud_event(ev_dict)
        return ev_dict


def list_run_history(limit: int = 30) -> list[dict[str, Any]]:
    """Return recent saved runs (newest first) for HUD replay selector."""
    hist_dir = get_history_dir()
    if not hist_dir.is_dir():
        return []
    files = sorted(hist_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    summaries: list[dict[str, Any]] = []
    for path in files:
        try:
            first_line = ""
            last_line = ""
            count = 0
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    s = raw.strip()
                    if not s:
                        continue
                    if not first_line:
                        first_line = s
                    last_line = s
                    count += 1
            if not first_line:
                continue
            first = json.loads(first_line)
            last = json.loads(last_line)
            last_type = last.get("type")
            status = (
                "error"
                if last_type == "run.error"
                else ("completed" if last_type == "run.completed" else "running")
            )
            summaries.append(
                {
                    "run_id": first.get("run_id") or path.stem,
                    "ts": first.get("ts"),
                    "elapsed_sec": last.get("elapsed_sec", 0.0),
                    "mode": (first.get("payload") or {}).get("mode", "consult"),
                    "leader": (first.get("payload") or {}).get("leader", "cli"),
                    "brief": (first.get("payload") or {}).get("brief", "")[:120],
                    "status": status,
                    "event_count": count,
                }
            )
        except Exception:
            continue
    return summaries


def load_run_events(run_id: str, *, limit: int | None = None, since_seq: int = 0) -> list[dict[str, Any]]:
    safe_id = "".join(ch for ch in str(run_id) if ch.isalnum() or ch in ("-", "_"))
    if not safe_id:
        return []
    return _parse_jsonl_events(get_history_dir() / f"{safe_id}.jsonl", limit=limit, since_seq=since_seq)
