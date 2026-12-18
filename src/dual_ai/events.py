"""Thread-safe RunEventBus, JSONL run history persistence, and fail-silent HUD SSE emitter."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import threading
import time
from typing import Any

from dual_ai.config import get_dual_ai_home, get_history_dir, get_hud_state_path
from dual_ai.security import redact_obj, redact_secrets
from dual_ai.types import RunEvent


def get_live_events_path() -> Path:
    """Shared cross-sandbox live event stream file tailed by Tauri desktop companion & MCP App."""
    ev_dir = get_dual_ai_home() / "events"
    ev_dir.mkdir(parents=True, exist_ok=True)
    return ev_dir / "live.jsonl"


def read_live_events(limit: int = 200) -> list[dict[str, Any]]:
    path = get_dual_ai_home() / "events" / "live.jsonl"
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        for ln in path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]:
            if ln.strip():
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    continue
    except OSError:
        return []
    return out


def read_hud_state() -> dict[str, Any] | None:
    path = get_hud_state_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def post_hud_event(event_dict: dict[str, Any], *, timeout_sec: float = 0.25) -> bool:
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
    # Fast ping check first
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

    # Spawn detached HUD overlay process lazily (never fail caller on GUI error)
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
    """Thread-safe event emitter for a single orchestration run (history + live HUD)."""

    def __init__(
        self,
        run_id: str,
        *,
        hud_config: dict[str, Any] | None = None,
        persist_history: bool = True,
        emit_hud: bool = True,
    ) -> None:
        self.run_id = run_id
        self.start_mono = time.monotonic()
        self._lock = threading.Lock()
        self._seq = 0
        self._events: list[dict[str, Any]] = []
        self._persist = persist_history
        self._emit_hud = emit_hud and bool((hud_config or {}).get("enabled", True))
        self._history_path: Path | None = None
        if persist_history:
            hist_dir = get_history_dir()
            hist_dir.mkdir(parents=True, exist_ok=True)
            self._history_path = hist_dir / f"{run_id}.jsonl"
        if self._emit_hud and hud_config:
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
                    with self._history_path.open("a", encoding="utf-8") as fh:
                        fh.write(serialized)
                except OSError:
                    pass
            # Always mirror live events to ~/.dual-ai/events/live.jsonl so Tauri tray app & MCP App
            # receive real-time updates across any sandbox or terminal boundary with zero port dependency!
            if self._persist:
                try:
                    live_path = get_live_events_path()
                    mode = "w" if event_type == "run.started" else "a"
                    with live_path.open(mode, encoding="utf-8") as lfh:
                        lfh.write(serialized)
                except OSError:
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
            lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if not lines:
                continue
            first = json.loads(lines[0])
            last = json.loads(lines[-1])
            summaries.append(
                {
                    "run_id": first.get("run_id") or path.stem,
                    "ts": first.get("ts"),
                    "elapsed_sec": last.get("elapsed_sec", 0.0),
                    "mode": (first.get("payload") or {}).get("mode", "consult"),
                    "leader": (first.get("payload") or {}).get("leader", "cli"),
                    "brief": (first.get("payload") or {}).get("brief", "")[:120],
                    "status": "error" if last.get("type") == "run.error" else "completed",
                    "event_count": len(lines),
                }
            )
        except Exception:
            continue
    return summaries


def load_run_events(run_id: str) -> list[dict[str, Any]]:
    safe_id = "".join(ch for ch in str(run_id) if ch.isalnum() or ch in ("-", "_"))
    if not safe_id:
        return []
    path = get_history_dir() / f"{safe_id}.jsonl"
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.strip():
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    return out
