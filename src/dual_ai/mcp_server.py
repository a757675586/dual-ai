"""Pure standard-library stdio MCP Server + SEP-1865 MCP App for Dual AI Swarm.

Compatible with Antigravity (inline conversation cards, side pane aux_pane, global sidebar),
Claude Desktop, Cursor, Windsurf, Cline, and Codex.
Invariant: stdout ONLY carries JSON-RPC 2.0 protocol frames; diagnostics go strictly to stderr.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any

from dual_ai import __version__
from dual_ai.config import bind_http_provider, load_config, save_config
from dual_ai.events import list_run_history, load_run_events, read_live_events
from dual_ai.orchestrator import DualAIOrchestrator
from dual_ai.security import SecurityError, redact_obj, validate_endpoint
from dual_ai.types import ProviderConfig


MCP_PROTOCOL_VERSION = "2024-11-05"
MAX_MCP_MESSAGE_BYTES = 4 * 1024 * 1024
APP_RESOURCE_URI = "ui://dual-ai/swarm.html"
APP_MIME_TYPE = "text/html;profile=mcp-app"

INLINE_META: dict[str, Any] = {
    "ui": {"resourceUri": APP_RESOURCE_URI},
    "ui/resourceUri": APP_RESOURCE_URI,
}

PANE_META: dict[str, Any] = {
    "ui": {"resourceUri": APP_RESOURCE_URI},
    "ui/resourceUri": APP_RESOURCE_URI,
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Dual AI Swarm"},
            {"type": "global", "title": "Dual AI Swarm"},
        ]
    },
}

APP_ONLY_META: dict[str, Any] = {
    "ui": {"visibility": ["app"]},
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "dual_ai_open_swarm",
        "title": "Dual AI Swarm",
        "description": "Open the interactive Dual AI Swarm Star-Map visualizer (shows live runs, providers, history replay, and zero-config simulation).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["live", "simulation"], "default": "live"},
            },
            "additionalProperties": False,
        },
        "_meta": PANE_META,
    },
    {
        "name": "dual_ai_status",
        "title": "Dual AI Status",
        "description": "Inspect available AI providers (CLI, OAuth subscriptions, relays), live discovered models, quotas, and API balances.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "dual_ai_consult",
        "title": "Dual AI Consult",
        "description": "Invite one read-only specialist AI model (auto-routed by task & complexity) and render the live Star-Map result.",
        "inputSchema": {
            "type": "object",
            "required": ["brief"],
            "properties": {
                "brief": {"type": "string", "description": "Task description or question for the collaborator."},
                "mode": {
                    "type": "string",
                    "enum": ["auto", "ask", "extract", "research", "architecture", "build", "debug", "review", "verify", "write"],
                    "default": "auto",
                },
                "model": {"type": "string", "description": "Optional alias/family/provider override (e.g. codex, neon, carbon, opus, sonnet)."},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "exact_model": {"type": "string", "description": "Optional exact discovered model ID."},
                "current": {"type": "string", "description": "Current caller alias to exclude self-review."},
                "files": {"type": "array", "items": {"type": "string"}, "description": "Project-relative UTF-8 file paths (max 512 KiB total)."},
                "dry_run": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": INLINE_META,
    },
    {
        "name": "dual_ai_debate",
        "title": "Dual AI Blind Debate",
        "description": "Run blind parallel independent reviews across 2-3 distinct model families simultaneously and visualize on the Star-Map.",
        "inputSchema": {
            "type": "object",
            "required": ["brief"],
            "properties": {
                "brief": {"type": "string"},
                "current": {"type": "string"},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "files": {"type": "array", "items": {"type": "string"}},
                "max_members": {"type": "integer", "minimum": 1, "maximum": 3, "default": 3},
                "allow_paid": {"type": "boolean", "default": False},
                "dry_run": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": INLINE_META,
    },
    {
        "name": "dual_ai_swarm",
        "title": "Dual AI Swarm Pipeline",
        "description": "Run a 4-stage multi-model Swarm pipeline (PLAN -> ROUTE -> REVIEW -> VERIFY) and visualize the full handoff on the Star-Map.",
        "inputSchema": {
            "type": "object",
            "required": ["brief"],
            "properties": {
                "brief": {"type": "string"},
                "current": {"type": "string"},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "files": {"type": "array", "items": {"type": "string"}},
                "allow_paid": {"type": "boolean", "default": False},
                "dry_run": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": INLINE_META,
    },
    # App-only tools (callable only by the bundled MCP App UI, hidden from the model)
    {
        "name": "dual_ai_app_snapshot",
        "description": "App-only: fetch live events, cached provider status, and run history.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "refresh_status": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_history",
        "description": "App-only: load full event timeline for a historical run_id.",
        "inputSchema": {
            "type": "object",
            "required": ["run_id"],
            "properties": {
                "run_id": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_dispatch",
        "description": "App-only: launch a consult, debate, or swarm run asynchronously from inside the MCP App.",
        "inputSchema": {
            "type": "object",
            "required": ["brief"],
            "properties": {
                "brief": {"type": "string"},
                "workflow": {"type": "string", "enum": ["consult", "debate", "swarm"], "default": "consult"},
                "mode": {"type": "string", "default": "auto"},
                "effort": {"type": "string"},
                "allow_paid": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_save_provider",
        "description": "App-only: save and fingerprint-bind a custom OpenAI/Anthropic/Gemini relay or local Ollama provider.",
        "inputSchema": {
            "type": "object",
            "required": ["id", "kind"],
            "properties": {
                "id": {"type": "string"},
                "kind": {"type": "string", "enum": ["openai_compat", "anthropic_compat", "gemini_api"]},
                "base_url": {"type": "string"},
                "api_key_env": {"type": "string"},
                "default_model": {"type": "string"},
                "wire_api": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
]

_STATUS_CACHE_LOCK = threading.Lock()
_STATUS_CACHE: dict[str, Any] = {"data": None, "ts": 0.0}


def _load_mcp_app_html() -> str:
    env_override = os.environ.get("DUAL_AI_MCP_APP_HTML", "").strip()
    if env_override and Path(env_override).is_file():
        return Path(env_override).read_text(encoding="utf-8")
    static_dir = Path(__file__).resolve().parent / "hud" / "static"
    bundled = static_dir / "mcp_app.html"
    if bundled.is_file():
        return bundled.read_text(encoding="utf-8")
    fallback = static_dir / "index.html"
    return fallback.read_text(encoding="utf-8")


def _get_cached_status(orch: DualAIOrchestrator, *, refresh: bool = False) -> dict[str, Any]:
    now = time.monotonic()
    with _STATUS_CACHE_LOCK:
        if not refresh and _STATUS_CACHE["data"] is not None and (now - _STATUS_CACHE["ts"]) < 30.0:
            return _STATUS_CACHE["data"]
    data = orch.build_status_report(leader="mcp")
    with _STATUS_CACHE_LOCK:
        _STATUS_CACHE["data"] = data
        _STATUS_CACHE["ts"] = time.monotonic()
    return data


def _build_snapshot_payload(orch: DualAIOrchestrator, *, refresh_status: bool = False, initial_mode: str = "live") -> dict[str, Any]:
    live_events = read_live_events(limit=200)
    history = list_run_history(limit=25)
    try:
        status = _get_cached_status(orch, refresh=refresh_status)
    except Exception:
        status = {"provider_count": 0, "model_count": 0, "providers": [], "notices": []}
    return {
        "kind": "snapshot",
        "initial_mode": initial_mode,
        "events": live_events,
        "history": history,
        "status": status,
    }


def _attach_run_events(result: dict[str, Any]) -> dict[str, Any]:
    run_id = str(result.get("run_id") or "")
    events = load_run_events(run_id) if run_id else read_live_events(limit=100)
    return {
        "kind": "run_result",
        "result": result,
        "events": events,
        "history": list_run_history(limit=15),
    }


def handle_mcp_request(msg: Any, *, orchestrator: DualAIOrchestrator | None = None) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message (including SEP-1865 UI resources)."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: JSON object expected"}}
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params"}}

    if method == "notifications/initialized" or req_id is None:
        return None

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": redact_obj(result)}

    def err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        return ok(
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "dual-ai-swarm", "version": __version__},
            }
        )

    if method == "ping":
        return ok({})

    if method == "resources/list":
        return ok(
            {
                "resources": [
                    {
                        "uri": APP_RESOURCE_URI,
                        "name": "Dual AI Swarm UI",
                        "description": "Interactive radial Swarm Star-Map visualizer for Dual AI.",
                        "mimeType": APP_MIME_TYPE,
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            }
        )

    if method == "resources/read":
        uri = str(params.get("uri") or "")
        if uri != APP_RESOURCE_URI:
            return err(-32602, f"Unknown resource URI: {uri}")
        html = _load_mcp_app_html()
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "contents": [
                    {
                        "uri": APP_RESOURCE_URI,
                        "mimeType": APP_MIME_TYPE,
                        "text": html,
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            },
        }

    if method == "tools/list":
        return ok({"tools": TOOLS})

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        cfg = load_config()
        if args.get("allow_paid"):
            cfg["allow_paid_fallback"] = True
        orch = orchestrator or DualAIOrchestrator(cfg)
        try:
            if name in ("dual_ai_open_swarm", "dual_ai_hud"):
                mode = str(args.get("mode") or "live")
                snap = redact_obj(_build_snapshot_payload(orch, refresh_status=False, initial_mode=mode))
                return ok(
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": f"Dual AI Swarm panel opened ({snap['status'].get('provider_count', 0)} providers, {snap['status'].get('model_count', 0)} models).",
                            }
                        ],
                        "structuredContent": snap,
                        "isError": False,
                    }
                )

            if name == "dual_ai_status":
                out = redact_obj(orch.build_status_report(leader="mcp"))
                return ok(
                    {
                        "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                        "structuredContent": out,
                        "isError": False,
                    }
                )

            if name == "dual_ai_consult":
                out = redact_obj(
                    orch.consult(
                        str(args.get("brief") or ""),
                        mode=str(args.get("mode") or "auto"),
                        leader="antigravity",
                        current=args.get("current"),
                        target=args.get("model"),
                        file_names=args.get("files") or (),
                        requested_effort=args.get("effort"),
                        exact_model=args.get("exact_model"),
                        dry_run=bool(args.get("dry_run", False)),
                        emit_hud=False,
                    )
                )
                return ok(
                    {
                        "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                        "structuredContent": redact_obj(_attach_run_events(out)),
                        "isError": bool(out.get("error")),
                    }
                )

            if name == "dual_ai_debate":
                out = redact_obj(
                    orch.debate(
                        str(args.get("brief") or ""),
                        leader="antigravity",
                        current=args.get("current"),
                        file_names=args.get("files") or (),
                        requested_effort=args.get("effort"),
                        max_members=int(args.get("max_members") or 3),
                        dry_run=bool(args.get("dry_run", False)),
                        emit_hud=False,
                    )
                )
                return ok(
                    {
                        "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                        "structuredContent": redact_obj(_attach_run_events(out)),
                        "isError": bool(out.get("error")),
                    }
                )

            if name == "dual_ai_swarm":
                out = redact_obj(
                    orch.swarm(
                        str(args.get("brief") or ""),
                        leader="antigravity",
                        current=args.get("current"),
                        file_names=args.get("files") or (),
                        requested_effort=args.get("effort"),
                        dry_run=bool(args.get("dry_run", False)),
                        emit_hud=False,
                    )
                )
                return ok(
                    {
                        "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                        "structuredContent": redact_obj(_attach_run_events(out)),
                        "isError": bool(out.get("error")),
                    }
                )

            if name == "dual_ai_app_snapshot":
                snap = redact_obj(_build_snapshot_payload(orch, refresh_status=bool(args.get("refresh_status", False))))
                return ok(
                    {
                        "content": [{"type": "text", "text": "ok"}],
                        "structuredContent": snap,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_history":
                run_id = str(args.get("run_id") or "")
                evs = redact_obj(load_run_events(run_id))
                return ok(
                    {
                        "content": [{"type": "text", "text": f"loaded {len(evs)} events"}],
                        "structuredContent": {"kind": "history_events", "run_id": run_id, "events": evs},
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_dispatch":
                brief = str(args.get("brief") or "").strip()
                if not brief:
                    return ok({"content": [{"type": "text", "text": "brief required"}], "isError": True})
                workflow = str(args.get("workflow") or "consult").lower()
                mode = str(args.get("mode") or "auto").lower()
                effort = str(args.get("effort") or "").strip() or None
                allow_paid = bool(args.get("allow_paid", False))

                def _bg() -> None:
                    c = load_config()
                    if allow_paid:
                        c["allow_paid_fallback"] = True
                    o = DualAIOrchestrator(c)
                    try:
                        if workflow == "debate":
                            o.debate(brief, leader="antigravity", requested_effort=effort, emit_hud=True)
                        elif workflow == "swarm":
                            o.swarm(brief, leader="antigravity", requested_effort=effort, emit_hud=True)
                        else:
                            o.consult(brief, mode=mode, leader="antigravity", requested_effort=effort, emit_hud=True)
                    except Exception as exc:
                        sys.stderr.write(f"[dual-ai-mcp] dispatch error: {exc}\n")
                        sys.stderr.flush()

                threading.Thread(target=_bg, name="McpAppDispatch", daemon=True).start()
                return ok(
                    {
                        "content": [{"type": "text", "text": "dispatched"}],
                        "structuredContent": {"ok": True, "dispatched": True},
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_save_provider":
                pid = str(args.get("id") or "").strip()
                kind = str(args.get("kind") or "").strip()
                base_url = str(args.get("base_url") or "").strip()
                validate_endpoint(base_url, allow_path=True)
                prov = ProviderConfig(
                    id=pid,
                    kind=kind,
                    display_name=pid,
                    family="custom",
                    auth_mode="api_key" if args.get("api_key_env") else "local_gateway",
                    base_url=base_url,
                    api_key_env=str(args.get("api_key_env") or "").strip(),
                    wire_api=str(args.get("wire_api") or "chat_completions").strip(),
                    default_model=str(args.get("default_model") or "").strip(),
                    enabled=True,
                )
                c = load_config()
                provs = [p for p in (c.get("providers") or []) if p.id != pid]
                provs.append(prov)
                c["providers"] = provs
                save_config(c)
                fp = bind_http_provider(prov)
                with _STATUS_CACHE_LOCK:
                    _STATUS_CACHE["data"] = None
                return ok(
                    {
                        "content": [{"type": "text", "text": f"Saved {pid}"}],
                        "structuredContent": {"ok": True, "provider_id": pid, "fingerprint": fp[:12]},
                        "isError": False,
                    }
                )

            return err(-32601, f"Unknown tool: {name}")
        except (ValueError, SecurityError) as exc:
            return ok({"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True})
        except Exception as exc:
            return ok({"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True})

    return err(-32601, f"Method not found: {method}")


def _read_message(stream) -> tuple[Any | None, bool]:
    """Read either newline-delimited JSON or Content-Length framed JSON-RPC with strict size & EOF checks."""
    first = stream.readline(MAX_MCP_MESSAGE_BYTES + 1)
    if not first:
        return None, False
    if len(first) > MAX_MCP_MESSAGE_BYTES:
        raise ValueError("MCP message line exceeds maximum allowed size")
    text = first.decode("utf-8-sig", errors="replace").strip()
    if not text:
        return {}, False
    if text.lower().startswith("content-length:"):
        raw_len = text.split(":", 1)[1].strip()
        if not raw_len.isdigit():
            raise ValueError("Invalid Content-Length header")
        length = int(raw_len)
        if length <= 0 or length > MAX_MCP_MESSAGE_BYTES:
            raise ValueError("Content-Length out of allowed bounds")
        while True:
            hdr = stream.readline(8192)
            if not hdr or hdr in (b"\r\n", b"\n"):
                break
        body = stream.read(length)
        if len(body) != length:
            raise ValueError("Incomplete MCP framed body")
        return json.loads(body.decode("utf-8")), True
    return json.loads(text), False


def _write_message(stream, payload: dict[str, Any], *, framed: bool) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if framed:
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        stream.write(header + raw)
    else:
        stream.write(raw + b"\n")
    stream.flush()


def serve_mcp_stdio() -> None:
    """Run blocking stdio MCP event loop with per-request exception isolation."""
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        framed = False
        try:
            msg, framed = _read_message(stdin)
        except Exception as exc:
            sys.stderr.write(f"[dual-ai-mcp] framing error: {exc}\n")
            sys.stderr.flush()
            _write_message(
                stdout,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                framed=framed,
            )
            continue
        if msg is None:
            break
        if msg == {}:
            continue
        try:
            resp = handle_mcp_request(msg)
        except Exception as exc:
            sys.stderr.write(f"[dual-ai-mcp] handler error: {exc}\n")
            sys.stderr.flush()
            req_id = msg.get("id") if isinstance(msg, dict) else None
            resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": "Internal error"}}
        if resp is not None:
            _write_message(stdout, resp, framed=framed)


if __name__ == "__main__":
    serve_mcp_stdio()
