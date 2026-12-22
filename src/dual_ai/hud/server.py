"""Secure localhost-only (127.0.0.1) HTTP + SSE server driving the Dual AI Swarm HUD.

Security invariants:
- Binds strictly to 127.0.0.1 (never 0.0.0.0).
- Validates Host and Origin headers on every request (prevents DNS rebinding & CSRF).
- Never emits wildcard CORS (`Access-Control-Allow-Origin: *`).
- Requires random per-session `X-DualAI-Token` on all mutating routes.
"""
from __future__ import annotations

import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import socket
import threading
import time
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit
import uuid

from dual_ai.antigravity_watcher import get_antigravity_usage_status, import_antigravity_history
from dual_ai.codex_watcher import get_codex_linkage_status, import_codex_history
from dual_ai.config import get_hud_state_path, load_config
from dual_ai.events import (
    _atomic_write_text,
    compute_run_metrics,
    list_run_history,
    load_run_events,
    read_active_runs_state,
    read_current_run,
    read_live_events,
)
from dual_ai.gateway import (
    apply_runtime_settings,
    ensure_gateway_running,
    get_gateway_runtime_status,
    run_gateway_action,
)
from dual_ai.provider_store import (
    delete_provider,
    discover_local_providers,
    list_presets,
    list_providers_public,
    probe_provider,
    toggle_provider,
    upsert_provider,
)
from dual_ai.security import (
    SecurityError,
    generate_session_token,
    is_safe_local_host,
    is_safe_local_origin,
    redact_obj,
    redact_secrets,
)
from dual_ai.updater import check_for_updates, download_desktop_update, perform_engine_upgrade, perform_full_upgrade, sync_local_components
from dual_ai.usage_store import get_usage_summary, reset_usage


STATIC_DIR = Path(__file__).resolve().parent / "static"


class _ExclusiveHudHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


class HudBroker:
    """In-memory multi-session event store and SSE fan-out broker for the local HUD daemon."""

    def __init__(
        self,
        *,
        token: str,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_window_cmd: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.token = token
        self.on_event = on_event
        self.on_window_cmd = on_window_cmd
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._subscribers: set[queue.Queue[dict[str, Any]]] = set()
        self._active_run_id: str | None = None
        self._runs_events: dict[str, list[dict[str, Any]]] = {}
        self._seen_keys: set[tuple[str, int]] = set()
        self._status_cache: dict[str, Any] | None = None
        self._status_ts: float = 0.0
        self._runtime_cache: dict[str, Any] | None = None
        self._runtime_ts: float = 0.0

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def close_all_streams(self) -> None:
        self._stop_event.set()
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait({"_close": True})
            except Exception:
                pass

    def publish(self, raw_event: dict[str, Any]) -> dict[str, Any]:
        event = redact_obj(raw_event)
        with self._lock:
            run_id = str(event.get("run_id") or "")
            seq = int(event.get("seq") or 0)
            key = (run_id, seq)
            if seq > 0 and key in self._seen_keys:
                return event
            if seq > 0:
                self._seen_keys.add(key)
            if run_id:
                slot = self._runs_events.setdefault(run_id, [])
                if event.get("type") == "run.started":
                    self._active_run_id = run_id
                    if not slot:
                        slot.append(event)
                    else:
                        slot.append(event)
                else:
                    if not self._active_run_id:
                        self._active_run_id = run_id
                    slot.append(event)
                if len(slot) > 2000:
                    self._runs_events[run_id] = [slot[0], *slot[-1999:]]
                # Bound total retained runs to 16 to avoid unbounded memory growth
                while len(self._runs_events) > 16:
                    oldest_key = next(iter(self._runs_events))
                    if oldest_key == self._active_run_id and len(self._runs_events) > 1:
                        oldest_key = next(k for k in self._runs_events if k != self._active_run_id)
                    self._runs_events.pop(oldest_key, None)
                    self._seen_keys = {k for k in self._seen_keys if k[0] != oldest_key}
            subs = list(self._subscribers)

        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except Exception:
                    pass

        if self.on_event is not None:
            try:
                self.on_event(event)
            except Exception:
                pass
        return event

    def sync_from_disk(self) -> None:
        """Ingest unseen events from all active runs (and current_run fallback) so concurrent runs stream live."""
        ar_state = read_active_runs_state(prune_stale=True)
        run_ids: list[str] = [str(r["run_id"]) for r in ar_state["runs"] if r.get("run_id")]
        cur = read_current_run()
        if cur and cur.get("run_id"):
            cid = str(cur["run_id"])
            if cid not in run_ids:
                run_ids.insert(0, cid)

        if not run_ids and not self._active_run_id:
            for ev in read_live_events(limit=None):
                self.publish(ev)
            return

        for rid in run_ids[:10]:
            with self._lock:
                existing = self._runs_events.get(rid) or []
                max_seq = max((int(e.get("seq") or 0) for e in existing), default=0)
            for ev in read_live_events(limit=None, run_id=rid, since_seq=max_seq):
                self.publish(ev)

        focused = str(ar_state.get("focused_run_id") or "")
        if focused:
            with self._lock:
                self._active_run_id = focused

    def get_runtime(self, *, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if not force and self._runtime_cache is not None and (now - self._runtime_ts) < 4.0:
                return self._runtime_cache
        rt = get_gateway_runtime_status()
        with self._lock:
            self._runtime_cache = rt
            self._runtime_ts = time.monotonic()
        return rt

    def invalidate_runtime(self) -> None:
        with self._lock:
            self._runtime_cache = None
            self._runtime_ts = 0.0

    def snapshot(self) -> dict[str, Any]:
        self.sync_from_disk()
        history = list_run_history(limit=50)
        runtime = self.get_runtime()
        ar_state = read_active_runs_state(prune_stale=True)
        with self._lock:
            focused = str(ar_state.get("focused_run_id") or self._active_run_id or "")
            active_evs = list(self._runs_events.get(focused) or [])
            return {
                "active_run": read_current_run(),
                "active_run_id": focused or self._active_run_id,
                "active_runs": ar_state["runs"],
                "focused_run_id": focused,
                "active_runs_revision": int(ar_state.get("revision") or 0),
                "events": active_evs,
                "history": history[:30],
                "metrics": compute_run_metrics(history),
                "runtime": runtime,
            }

    def get_status(self, *, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if not force and self._status_cache is not None and (now - self._status_ts) < 25.0:
                return self._status_cache
        from dual_ai.orchestrator import DualAIOrchestrator

        cfg = load_config()
        report = DualAIOrchestrator(cfg).build_status_report(leader=str(cfg.get("default_leader") or "cli"))
        with self._lock:
            self._status_cache = report
            self._status_ts = time.monotonic()
        return report

    def invalidate_status(self) -> None:
        with self._lock:
            self._status_cache = None
            self._status_ts = 0.0


def _make_handler(broker: HudBroker, html_template: str):
    class HudRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Silence default stderr spam (critical when embedded or alongside MCP)
            return

        def _extract_token(self, query_str: str = "") -> str:
            hdr_tok = self.headers.get("X-DualAI-Token", "").strip()
            if hdr_tok:
                return hdr_tok
            if query_str:
                qs = parse_qs(query_str, keep_blank_values=False)
                vals = qs.get("token")
                if vals:
                    return str(vals[0]).strip()
            return ""

        def _check_local_security(self, *, require_token: bool = False, query_str: str = "") -> bool:
            if not is_safe_local_host(self.headers.get("Host", "")):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden_host"}, close=True)
                return False
            if not is_safe_local_origin(self.headers.get("Origin", "")):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden_origin"}, close=True)
                return False
            if require_token:
                tok = self._extract_token(query_str)
                if not tok or not hmac.compare_digest(tok, broker.token):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "invalid_session_token"}, close=True)
                    return False
            return True

        def _send_json(self, status: int, payload: Any, *, close: bool = False) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if close:
                self.send_header("Connection", "close")
                self.close_connection = True
            try:
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass

        def _read_json_body(self, max_bytes: int = 1024 * 1024) -> dict[str, Any]:
            if self.headers.get("Transfer-Encoding"):
                raise ValueError("transfer_encoding_not_supported")
            cl_headers = self.headers.get_all("Content-Length") or []
            if len(cl_headers) != 1 or not str(cl_headers[0]).strip().isdigit():
                raise ValueError("invalid_content_length")
            length = int(str(cl_headers[0]).strip())
            if length <= 0 or length > max_bytes:
                raise ValueError("content_length_out_of_bounds")
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("incomplete_request_body")
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("json_object_required")
            return data

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            path = parsed.path

            if path == "/api/health":
                if not self._check_local_security(require_token=False):
                    return
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            # All HUD pages, SSE streams, history, status & config require the session token!
            if not self._check_local_security(require_token=True, query_str=parsed.query):
                return

            if path in ("/", "/index.html"):
                body = html_template.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
                return

            if path == "/api/snapshot":
                self._send_json(HTTPStatus.OK, broker.snapshot())
                return

            if path == "/api/status":
                force = "refresh=1" in (parsed.query or "")
                try:
                    self._send_json(HTTPStatus.OK, broker.get_status(force=force))
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return

            if path == "/api/history":
                self._send_json(HTTPStatus.OK, {"runs": list_run_history(limit=30)})
                return

            if path.startswith("/api/history/"):
                run_id = path.split("/api/history/", 1)[1].strip("/")
                self._send_json(HTTPStatus.OK, {"run_id": run_id, "events": load_run_events(run_id)})
                return

            if path == "/api/config":
                cfg = load_config()
                pub = list_providers_public()
                safe = {
                    "default_leader": cfg.get("default_leader"),
                    "allow_paid_fallback": cfg.get("allow_paid_fallback"),
                    "hud": cfg.get("hud"),
                    "revision": pub.get("revision", 0),
                    "corrupted": pub.get("corrupted", False),
                    "config_error": pub.get("config_error"),
                    "providers": pub.get("providers", []),
                    "source": cfg.get("source"),
                }
                self._send_json(HTTPStatus.OK, redact_obj(safe))
                return

            if path == "/api/presets":
                self._send_json(HTTPStatus.OK, redact_obj(list_presets()))
                return

            if path == "/api/runtime":
                self._send_json(HTTPStatus.OK, redact_obj(broker.get_runtime(force=True)))
                return

            if path == "/api/update/check":
                qs = parse_qs(parsed.query or "")
                force_chk = str((qs.get("force") or ["0"])[0] or "0").strip().lower() in ("1", "true", "yes")
                self._send_json(HTTPStatus.OK, redact_obj(check_for_updates(force=force_chk)))
                return

            if path == "/api/usage/stats":
                qs = parse_qs(parsed.query or "")
                sf = str((qs.get("source") or ["all"])[0] or "all").strip().lower()
                yr_raw = (qs.get("year") or [None])[0]
                yr_val = int(yr_raw) if yr_raw and str(yr_raw).isdigit() else None
                self._send_json(
                    HTTPStatus.OK,
                    redact_obj(
                        {
                            "ok": True,
                            "usage": get_usage_summary(source_filter=sf, year=yr_val),
                            "codex_linkage": get_codex_linkage_status(),
                            "antigravity_linkage": get_antigravity_usage_status(),
                        }
                    ),
                )
                return

            if path == "/api/codex/status":
                self._send_json(HTTPStatus.OK, redact_obj({"ok": True, "codex_linkage": get_codex_linkage_status()}))
                return

            if path == "/api/antigravity/status":
                self._send_json(HTTPStatus.OK, redact_obj({"ok": True, "antigravity_linkage": get_antigravity_usage_status()}))
                return

            if path == "/api/memory/stats":
                from dual_ai.experience_store import get_evolution_stats

                self._send_json(HTTPStatus.OK, redact_obj({"ok": True, "evolution": get_evolution_stats()}))
                return

            if path == "/api/identity/summary":
                from dual_ai.identity_store import get_identity_summary
                from dual_ai.profile_bundle import list_profile_snapshots

                self._send_json(HTTPStatus.OK, redact_obj({**get_identity_summary(), "snapshots": list_profile_snapshots()}))
                return

            if path == "/events":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                q = broker.subscribe()
                try:
                    init_frame = f"event: snapshot\ndata: {json.dumps(broker.snapshot(), ensure_ascii=False)}\n\n"
                    self.wfile.write(init_frame.encode("utf-8"))
                    self.wfile.flush()
                    while not broker._stop_event.is_set():
                        try:
                            ev = q.get(timeout=1.5)
                            if ev.get("_close"):
                                break
                            frame = f"event: run_event\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                            self.wfile.write(frame.encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    broker.unsubscribe(q)
                    self.close_connection = True
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        def do_POST(self) -> None:
            if not self._check_local_security(require_token=True):
                return
            path = urlsplit(self.path).path
            try:
                body = self._read_json_body()
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, close=True)
                return

            if path == "/api/event":
                ev = broker.publish(body)
                self._send_json(HTTPStatus.OK, {"ok": True, "seq": ev.get("seq")})
                return

            if path == "/api/window/command":
                action = str(body.get("action") or "").strip()
                if broker.on_window_cmd is not None:
                    res = broker.on_window_cmd(action, body)
                    self._send_json(HTTPStatus.OK, {"ok": True, **(res or {})})
                else:
                    self._send_json(HTTPStatus.OK, {"ok": True, "noop": True})
                return

            if path == "/api/providers":
                try:
                    res = upsert_provider(body)
                    broker.invalidate_status()
                    self._send_json(HTTPStatus.OK, redact_obj(res))
                except (ValueError, SecurityError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": redact_secrets(str(exc))})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/providers/toggle":
                try:
                    res = toggle_provider(str(body.get("id") or ""), bool(body.get("enabled", True)))
                    broker.invalidate_status()
                    self._send_json(HTTPStatus.OK, redact_obj(res))
                except (ValueError, SecurityError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": redact_secrets(str(exc))})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/providers/delete":
                try:
                    res = delete_provider(str(body.get("id") or ""))
                    broker.invalidate_status()
                    self._send_json(HTTPStatus.OK, redact_obj(res))
                except (ValueError, SecurityError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": redact_secrets(str(exc))})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/providers/test":
                try:
                    res = probe_provider(body)
                    self._send_json(HTTPStatus.OK, redact_obj(res))
                except (ValueError, SecurityError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": redact_secrets(str(exc))})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/providers/discover":
                try:
                    res = discover_local_providers(import_missing=bool(body.get("import_missing", True)))
                    broker.invalidate_status()
                    self._send_json(HTTPStatus.OK, redact_obj(res))
                except (ValueError, SecurityError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": redact_secrets(str(exc))})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/runtime/settings":
                try:
                    res = apply_runtime_settings(body)
                    broker.invalidate_runtime()
                    broker.invalidate_status()
                    self._send_json(HTTPStatus.OK, redact_obj(res))
                except (ValueError, SecurityError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": redact_secrets(str(exc))})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/gateway/action":
                try:
                    act = str(body.get("action") or "status")
                    res = run_gateway_action(act)
                    broker.invalidate_runtime()
                    payload = res if act in ("generate_token", "get_token") else redact_obj(res)
                    self._send_json(HTTPStatus.OK, payload)
                except (ValueError, SecurityError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": redact_secrets(str(exc))})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/update/apply":
                try:
                    tgt = str(body.get("target") or "engine").strip().lower()
                    if tgt == "all":
                        res = perform_full_upgrade()
                    elif tgt == "desktop":
                        res = download_desktop_update()
                    elif tgt == "sync_local":
                        res = sync_local_components()
                    else:
                        res = perform_engine_upgrade()
                    broker.invalidate_status()
                    broker.invalidate_runtime()
                    self._send_json(HTTPStatus.OK, redact_obj(res))
                except SecurityError as exc:
                    self._send_json(HTTPStatus.OK, {"ok": False, "code": "INTEGRITY_ERROR", "error": redact_secrets(str(exc))})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "code": "BAD_REQUEST", "error": redact_secrets(str(exc))})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "code": "UPGRADE_ERROR", "error": redact_secrets(str(exc))})
                return

            if path == "/api/models/sync":
                try:
                    from dual_ai.orchestrator import DualAIOrchestrator

                    force_sync = bool(body.get("force", True))
                    orch = DualAIOrchestrator(load_config())
                    reg = orch.sync_models(force=force_sync)
                    broker.invalidate_status()
                    broker.invalidate_runtime()
                    self._send_json(HTTPStatus.OK, redact_obj({"ok": True, "registry": reg, "runtime": get_gateway_runtime_status()}))
                except (ValueError, SecurityError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": redact_secrets(str(exc))})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/usage/reset":
                try:
                    stats = reset_usage()
                    self._send_json(
                        HTTPStatus.OK,
                        redact_obj(
                            {
                                "ok": True,
                                "usage": stats,
                                "codex_linkage": get_codex_linkage_status(),
                                "antigravity_linkage": get_antigravity_usage_status(),
                            }
                        ),
                    )
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/codex/import-history":
                try:
                    imp = import_codex_history()
                    stats = get_usage_summary()
                    clink = get_codex_linkage_status()
                    alink = get_antigravity_usage_status()
                    broker.invalidate_runtime()
                    self._send_json(
                        HTTPStatus.OK,
                        redact_obj(
                            {
                                "ok": True,
                                "import_result": imp,
                                "usage": stats,
                                "codex_linkage": clink,
                                "antigravity_linkage": alink,
                            }
                        ),
                    )
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/antigravity/import-history":
                try:
                    imp = import_antigravity_history()
                    stats = get_usage_summary()
                    alink = get_antigravity_usage_status()
                    clink = get_codex_linkage_status()
                    broker.invalidate_runtime()
                    self._send_json(
                        HTTPStatus.OK,
                        redact_obj(
                            {
                                "ok": True,
                                "import_result": imp,
                                "usage": stats,
                                "antigravity_linkage": alink,
                                "codex_linkage": clink,
                            }
                        ),
                    )
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/memory/action":
                try:
                    from dual_ai.experience_store import (
                        apply_habit_candidate,
                        compute_workspace_scope,
                        forget_user_method,
                        get_evolution_stats,
                        mute_habit_candidate,
                        pin_habit_progress,
                        promote_lesson,
                        purge_experience_store,
                        record_habit_signal,
                        retire_lesson,
                    )

                    act = str(body.get("action") or "").strip().lower()
                    lid = str(body.get("lesson_id") or "").strip()
                    if act == "promote":
                        res = promote_lesson(lid)
                    elif act == "retire":
                        res = retire_lesson(lid, contradict=bool(body.get("contradict", False)))
                    elif act == "purge":
                        res = purge_experience_store()
                    elif act in ("apply_pref", "apply_pref_global"):
                        res = apply_habit_candidate(lid, target_scope="global" if act == "apply_pref_global" else "workspace")
                    elif act in ("pin_pref", "pin_pref_global"):
                        res = pin_habit_progress(lid, target_scope="global" if act == "pin_pref_global" else "workspace")
                    elif act == "mute_pref":
                        res = mute_habit_candidate(lid, mute_days=30)
                    elif act == "forget_pref":
                        res = forget_user_method(lid)
                    elif act in ("record_override", "record_ignore"):
                        c = load_config()
                        paused = bool((c.get("routing") or {}).get("learning_paused", False))
                        sk = str(body.get("scope_key") or "").strip() or compute_workspace_scope(os.getcwd())
                        res = record_habit_signal(
                            scope_key=sk,
                            task_class=str(body.get("task_class") or "auto"),
                            signal_type="manual_override" if act == "record_override" else "explicit_reject",
                            chosen_model=str(body.get("model") or lid or "").strip(),
                            chosen_effort=str(body.get("effort") or "").strip(),
                            paused=paused,
                        )
                    else:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Unknown memory action: {act}"})
                        return
                    self._send_json(HTTPStatus.OK, redact_obj({**res, "evolution": get_evolution_stats()}))
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/identity/action":
                try:
                    from dual_ai.identity_store import (
                        create_profile,
                        create_virtual_key,
                        delete_profile,
                        get_identity_summary,
                        revoke_virtual_key,
                        set_active_profile,
                    )
                    from dual_ai.profile_bundle import (
                        export_profile_bundle,
                        import_profile_bundle,
                        list_profile_snapshots,
                        preview_profile_bundle,
                        rollback_profile_snapshot,
                    )

                    act = str(body.get("action") or "").strip().lower()
                    plaintext_key: str | None = None
                    if act == "profile_create":
                        res = create_profile(
                            name=str(body.get("name") or ""),
                            role_preset=str(body.get("role_preset") or "personal"),
                            color=str(body.get("color") or "#0A84FF"),
                            routing_policy=str(body.get("routing_policy") or "balanced"),
                            default_effort=str(body.get("default_effort") or ""),
                            persona_hint=str(body.get("persona_hint") or ""),
                            monthly_budget_usd=body.get("monthly_budget_usd"),
                            monthly_token_limit=int(body.get("monthly_token_limit") or -1),
                        )
                    elif act == "profile_use":
                        res = set_active_profile(str(body.get("profile_id") or ""))
                    elif act == "profile_delete":
                        res = delete_profile(str(body.get("profile_id") or ""))
                    elif act == "profile_export":
                        res = export_profile_bundle()
                    elif act == "profile_preview_import":
                        res = preview_profile_bundle(body.get("bundle") or {})
                    elif act == "profile_import":
                        res = import_profile_bundle(
                            body.get("bundle") or {},
                            confirm_base_url_changes=bool(body.get("confirm_base_url_changes", False)),
                        )
                    elif act == "profile_rollback":
                        res = rollback_profile_snapshot(str(body.get("snapshot_id") or ""))
                    elif act == "key_create":
                        res = create_virtual_key(
                            name=str(body.get("name") or ""),
                            member_label=str(body.get("member_label") or ""),
                            profile_id=str(body.get("profile_id") or "") or None,
                            allowed_models=body.get("allowed_models") or [],
                            rpm_limit=int(body.get("rpm_limit") or 60),
                            quota_limit_tokens=int(body.get("quota_limit_tokens") if body.get("quota_limit_tokens") is not None else -1),
                            quota_limit_usd=body.get("quota_limit_usd"),
                            expires_days=int(body.get("expires_days") if body.get("expires_days") is not None else 30),
                        )
                        plaintext_key = res.pop("plaintext_key", None)
                    elif act == "key_revoke":
                        res = revoke_virtual_key(str(body.get("key_id") or ""))
                    else:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Unknown identity action: {act}"})
                        return
                    out = redact_obj({**res, "identity": get_identity_summary(), "snapshots": list_profile_snapshots()})
                    if plaintext_key:
                        out["plaintext_key"] = plaintext_key
                    self._send_json(HTTPStatus.OK, out)
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": redact_secrets(str(exc))})
                return

            if path == "/api/dispatch":
                brief = str(body.get("brief") or "").strip()
                workflow = str(body.get("workflow") or "consult").strip().lower()
                mode = str(body.get("mode") or "auto").strip().lower()
                target = str(body.get("target") or "").strip() or None
                effort = str(body.get("effort") or "").strip() or None
                allow_paid = bool(body.get("allow_paid", False))
                if not brief:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "请输入任务描述。"})
                    return
                prefix = "debate" if workflow == "debate" else ("swarm" if workflow == "swarm" else "run")
                run_id = f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

                def _run_bg() -> None:
                    from dual_ai.orchestrator import DualAIOrchestrator

                    c = load_config()
                    if allow_paid:
                        c["allow_paid_fallback"] = True
                    orch = DualAIOrchestrator(c)
                    try:
                        if workflow == "debate":
                            orch.debate(brief, leader="hud", requested_effort=effort, emit_hud=True, run_id=run_id)
                        elif workflow == "swarm":
                            orch.swarm(brief, leader="hud", requested_effort=effort, emit_hud=True, run_id=run_id)
                        else:
                            orch.consult(brief, mode=mode, leader="hud", target=target, requested_effort=effort, emit_hud=True, run_id=run_id)
                    except Exception as exc:
                        from dual_ai.events import emit_session_event

                        emit_session_event(
                            "error",
                            run_id=run_id,
                            summary=redact_secrets(str(exc)),
                            emit_hud=True,
                            wake_hud=False,
                        )

                threading.Thread(target=_run_bg, name="HudDispatchWorker", daemon=True).start()
                self._send_json(HTTPStatus.ACCEPTED, {"ok": True, "dispatched": True, "run_id": run_id})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    return HudRequestHandler


class HudServer:
    """Manages the localhost HTTP/SSE daemon lifecycle and ~/.dual-ai/hud.state.json."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 4299,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_window_cmd: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        if host not in ("127.0.0.1", "localhost"):
            raise SecurityError("HUD 服务仅允许绑定本机回环地址 127.0.0.1。")
        self.host = host
        self.port = int(port)
        self.token = generate_session_token()
        self.broker = HudBroker(token=self.token, on_event=on_event, on_window_cmd=on_window_cmd)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._watcher_thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def tokenized_url(self) -> str:
        return f"{self.url}/?token={self.token}"

    def _load_html(self) -> str:
        html_path = STATIC_DIR / "index.html"
        return html_path.read_text(encoding="utf-8")

    def _write_state(self) -> None:
        state_path = get_hud_state_path()
        payload = {
            "host": self.host,
            "port": self.port,
            "pid": os.getpid(),
            "token": self.token,
            "started_at": time.time(),
        }
        _atomic_write_text(state_path, json.dumps(payload, ensure_ascii=True, indent=2) + "\n")
        try:
            if os.name != "nt":
                os.chmod(state_path, 0o600)
        except OSError:
            pass

    def _clear_state(self) -> None:
        state_path = get_hud_state_path()
        try:
            if state_path.is_file():
                data = json.loads(state_path.read_text(encoding="utf-8"))
                if data.get("pid") == os.getpid():
                    state_path.unlink(missing_ok=True)
        except Exception:
            pass

    def _disk_watch_loop(self) -> None:
        while not self.broker._stop_event.wait(0.2):
            try:
                self.broker.sync_from_disk()
            except Exception:
                pass

    def start(self) -> HudServer:
        handler_cls = _make_handler(self.broker, self._load_html())
        self._httpd = _ExclusiveHudHTTPServer((self.host, self.port), handler_cls)
        self._httpd.daemon_threads = True
        self.port = int(self._httpd.server_address[1])
        self._write_state()
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="DualAIHudHTTP", daemon=True)
        self._thread.start()
        self._watcher_thread = threading.Thread(target=self._disk_watch_loop, name="DualAIHudDiskWatch", daemon=True)
        self._watcher_thread.start()
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            threading.Thread(
                target=lambda: ensure_gateway_running(force=False),
                name="DualAIHudGatewayBootstrap",
                daemon=True,
            ).start()
        return self

    def stop(self) -> None:
        self.broker.close_all_streams()
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
        self._clear_state()


def start_hud_server(
    *,
    host: str = "127.0.0.1",
    port: int = 4299,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    on_window_cmd: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> HudServer:
    return HudServer(host=host, port=port, on_event=on_event, on_window_cmd=on_window_cmd).start()
