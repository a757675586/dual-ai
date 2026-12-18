"""Pure standard-library stdio MCP Server (JSON-RPC 2.0) for Dual AI Swarm.

Compatible with Cursor, Windsurf, Cline, Claude Desktop, Antigravity, and Codex.
Invariant: stdout ONLY carries JSON-RPC 2.0 protocol frames; diagnostics go strictly to stderr.
"""
from __future__ import annotations

import json
import sys
from typing import Any

from dual_ai import __version__
from dual_ai.config import load_config
from dual_ai.events import ensure_hud_awake
from dual_ai.orchestrator import DualAIOrchestrator
from dual_ai.security import redact_obj


MCP_PROTOCOL_VERSION = "2024-11-05"
MAX_MCP_MESSAGE_BYTES = 4 * 1024 * 1024

TOOLS: list[dict[str, Any]] = [
    {
        "name": "dual_ai_status",
        "description": "Inspect available AI providers (CLI, OAuth subscriptions, relays), live discovered models, quotas, and API balances.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "dual_ai_consult",
        "description": "Invite one read-only specialist AI model (auto-routed by task & complexity with live Swarm HUD visualization).",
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
    },
    {
        "name": "dual_ai_debate",
        "description": "Run blind parallel independent reviews across 2-3 distinct model families simultaneously.",
        "inputSchema": {
            "type": "object",
            "required": ["brief"],
            "properties": {
                "brief": {"type": "string"},
                "current": {"type": "string"},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "files": {"type": "array", "items": {"type": "string"}},
                "max_members": {"type": "integer", "minimum": 1, "maximum": 3, "default": 3},
                "dry_run": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "dual_ai_swarm",
        "description": "Run a 4-stage multi-model Swarm pipeline (PLAN -> ROUTE -> REVIEW -> VERIFY) with live floating star-map HUD.",
        "inputSchema": {
            "type": "object",
            "required": ["brief"],
            "properties": {
                "brief": {"type": "string"},
                "current": {"type": "string"},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "files": {"type": "array", "items": {"type": "string"}},
                "dry_run": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "dual_ai_hud",
        "description": "Launch or wake the floating Dual AI Swarm HUD window.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]


def handle_mcp_request(msg: Any, *, orchestrator: DualAIOrchestrator | None = None) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return a response dict (or None for notifications)."""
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
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "dual-ai-swarm", "version": __version__},
            }
        )

    if method == "ping":
        return ok({})

    if method == "tools/list":
        return ok({"tools": TOOLS})

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        orch = orchestrator or DualAIOrchestrator(load_config())
        try:
            if name == "dual_ai_status":
                out = orch.build_status_report(leader="mcp")
            elif name == "dual_ai_consult":
                out = orch.consult(
                    str(args.get("brief") or ""),
                    mode=str(args.get("mode") or "auto"),
                    leader="mcp",
                    current=args.get("current"),
                    target=args.get("model"),
                    file_names=args.get("files") or (),
                    requested_effort=args.get("effort"),
                    exact_model=args.get("exact_model"),
                    dry_run=bool(args.get("dry_run", False)),
                )
            elif name == "dual_ai_debate":
                out = orch.debate(
                    str(args.get("brief") or ""),
                    leader="mcp",
                    current=args.get("current"),
                    file_names=args.get("files") or (),
                    requested_effort=args.get("effort"),
                    max_members=int(args.get("max_members") or 3),
                    dry_run=bool(args.get("dry_run", False)),
                )
            elif name == "dual_ai_swarm":
                out = orch.swarm(
                    str(args.get("brief") or ""),
                    leader="mcp",
                    current=args.get("current"),
                    file_names=args.get("files") or (),
                    requested_effort=args.get("effort"),
                    dry_run=bool(args.get("dry_run", False)),
                )
            elif name == "dual_ai_hud":
                cfg = load_config()
                hud_cfg = dict(cfg.get("hud") or {})
                hud_cfg["enabled"] = True
                hud_cfg["auto_launch"] = True
                awake = ensure_hud_awake(hud_cfg)
                out = {"ok": awake, "url": f"http://127.0.0.1:{hud_cfg.get('port', 4299)}"}
            else:
                return err(-32601, f"Unknown tool: {name}")
            safe_out = redact_obj(out)
            return ok(
                {
                    "content": [{"type": "text", "text": json.dumps(safe_out, ensure_ascii=False, indent=2)}],
                    "isError": bool(isinstance(safe_out, dict) and safe_out.get("error")),
                }
            )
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
