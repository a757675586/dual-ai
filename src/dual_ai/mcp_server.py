"""Pure standard-library concurrent stdio MCP Server + SEP-1865 MCP App for Dual AI Swarm.

Compatible with Antigravity (inline conversation cards, side pane aux_pane, global sidebar),
Claude Desktop, Cursor, Windsurf, Cline, and Codex.
Invariant: stdout ONLY carries JSON-RPC 2.0 protocol frames under a single writer lock;
diagnostics go strictly to stderr.
"""
from __future__ import annotations

import base64
import concurrent.futures
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any
import uuid

from dual_ai import __version__
from dual_ai.antigravity_watcher import get_antigravity_usage_status, import_antigravity_history
from dual_ai.codex_watcher import get_codex_linkage_status, import_codex_history
from dual_ai.config import get_history_dir, load_config
from dual_ai.events import (
    compute_run_metrics,
    emit_session_event,
    list_run_history,
    load_run_events,
    read_active_runs_state,
    read_current_run,
    read_live_events,
    resolve_active_handoff_run_id,
)
from dual_ai.gateway import (
    apply_runtime_settings,
    ensure_gateway_running,
    get_gateway_runtime_status,
    run_gateway_action,
)
from dual_ai.orchestrator import DualAIOrchestrator
from dual_ai.provider_store import (
    delete_provider,
    discover_local_providers,
    list_presets,
    probe_provider,
    toggle_provider,
    upsert_provider,
)
from dual_ai.security import SecurityError, redact_obj, redact_secrets
from dual_ai.updater import check_for_updates, download_desktop_update, perform_engine_upgrade, perform_full_upgrade, sync_local_components
from dual_ai.usage_store import get_usage_summary, reset_usage

SUPPORTED_MCP_VERSIONS: tuple[str, ...] = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_MCP_VERSION = "2025-11-25"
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

_FALLBACK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128" fill="none">'
    '<rect x="14" y="14" width="100" height="100" rx="24" fill="#090D1A" stroke="#38BDF8" stroke-width="3.5"/>'
    '<circle cx="64" cy="64" r="30" stroke="#818CF8" stroke-opacity="0.45" stroke-width="2.2" stroke-dasharray="6 5"/>'
    '<circle cx="64" cy="34" r="6.5" fill="#2DD4BF"/><circle cx="90" cy="49" r="6.5" fill="#6366F1"/>'
    '<circle cx="90" cy="79" r="6.5" fill="#38BDF8"/><circle cx="64" cy="94" r="6.5" fill="#84CC16"/>'
    '<circle cx="38" cy="79" r="6.5" fill="#A78BFA"/><circle cx="38" cy="49" r="6.5" fill="#F59E0B"/>'
    '<circle cx="64" cy="64" r="14" fill="#0F172A" stroke="#2DD4BF" stroke-width="3.5"/>'
    '<circle cx="64" cy="64" r="5" fill="#E0F2FE"/>'
    "</svg>"
)

_CACHED_ICONS: list[dict[str, Any]] | None = None


def _get_mcp_icons(*, include_svg: bool = True) -> list[dict[str, Any]]:
    """Build SEP-973 compliant base64 data URI icons (PNG MUST-support + optional SVG)."""
    global _CACHED_ICONS
    if _CACHED_ICONS is None:
        assets_dir = Path(__file__).resolve().parent / "assets"
        icons: list[dict[str, Any]] = []
        png_path = assets_dir / "icon_48.png"
        if not png_path.is_file():
            png_path = assets_dir / "logo.png"
        if png_path.is_file():
            png_b64 = base64.b64encode(png_path.read_bytes()).decode("ascii")
            icons.append(
                {
                    "src": f"data:image/png;base64,{png_b64}",
                    "mimeType": "image/png",
                    "sizes": ["48x48"],
                }
            )
        svg_path = assets_dir / "logo.svg"
        svg_raw = svg_path.read_bytes() if svg_path.is_file() else _FALLBACK_SVG.encode("utf-8")
        svg_b64 = base64.b64encode(svg_raw).decode("ascii")
        icons.append(
            {
                "src": f"data:image/svg+xml;base64,{svg_b64}",
                "mimeType": "image/svg+xml",
                "sizes": ["any"],
            }
        )
        _CACHED_ICONS = icons
    if include_svg:
        return [dict(item) for item in _CACHED_ICONS]
    return [dict(_CACHED_ICONS[0])] if _CACHED_ICONS else []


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
                "leader": {"type": "string", "description": "Optional caller host label (auto-detected from DUAL_AI_LEADER / clientInfo)."},
                "conversation_id": {"type": "string", "description": "Optional calling conversation ID for exact Star-Map binding."},
                "cwd": {"type": "string", "description": "Optional project workspace directory for resolving relative `files` paths."},
                "files": {"type": "array", "items": {"type": "string"}, "description": "Project-relative UTF-8 file paths (max 512 KiB total)."},
                "run_id": {"type": "string", "description": "Optional existing run_id started via dual_ai_emit_event to chain into the same Star-Map timeline."},
                "allow_paid": {"type": "boolean", "default": False},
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
                "leader": {"type": "string"},
                "conversation_id": {"type": "string"},
                "cwd": {"type": "string", "description": "Optional project workspace directory for resolving relative `files` paths."},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "files": {"type": "array", "items": {"type": "string"}},
                "max_members": {"type": "integer", "minimum": 1, "maximum": 3, "default": 3},
                "run_id": {"type": "string", "description": "Optional existing run_id started via dual_ai_emit_event."},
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
                "leader": {"type": "string"},
                "conversation_id": {"type": "string"},
                "cwd": {"type": "string", "description": "Optional project workspace directory for resolving relative `files` paths."},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "files": {"type": "array", "items": {"type": "string"}},
                "run_id": {"type": "string", "description": "Optional existing run_id started via dual_ai_emit_event."},
                "allow_paid": {"type": "boolean", "default": False},
                "dry_run": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": INLINE_META,
    },
    {
        "name": "dual_ai_emit_event",
        "title": "Dual AI Live Star-Map Event",
        "description": (
            "Emit an instant (<5ms) live telemetry event to light up the Dual AI Swarm Star-Map "
            "(right panel & desktop HUD) immediately when a /dual-ai task starts, transitions phases "
            "(plan/route/review/verify), updates an active node, or completes."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["start", "phase", "worker_start", "worker_done", "worker_fail", "complete", "error"],
                },
                "run_id": {"type": "string", "description": "Optional run_id returned by action='start'."},
                "brief": {"type": "string", "description": "Task brief shown on the Star-Map command bar."},
                "phase": {"type": "string", "enum": ["plan", "route", "review", "verify"]},
                "node": {"type": "string", "description": "Node alias (hub, codex, gemini-neon, gemini-carbon, gemini-hydrogen, claude-opus, claude-sonnet)."},
                "model": {"type": "string"},
                "effort": {"type": "string"},
                "summary": {"type": "string", "description": "Concise live status ticker message."},
                "files": {"type": "array", "items": {"type": "string"}},
                "response": {"type": "string", "description": "Optional summary shown in Inspector drawer on worker_done."},
                "duration_ms": {"type": "integer", "minimum": 0},
                "leader": {"type": "string", "default": "antigravity"},
                "mode": {"type": "string", "default": "swarm"},
                "workspace": {"type": "string"},
                "conversation_id": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    # App-only tools (callable only by the bundled MCP App UI, hidden from the model)
    {
        "name": "dual_ai_app_snapshot",
        "description": "App-only: fetch live events (non-blocking), cached provider status, and run history.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "refresh_status": {"type": "boolean", "default": False},
                "target_run_id": {"type": "string"},
                "since_seq": {"type": "integer", "minimum": 0, "default": 0},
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
        "name": "dual_ai_app_presets",
        "description": "App-only: return built-in provider/relay presets and OS vault availability.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_discover_providers",
        "description": "App-only: scan local CLIs, subscriptions, Ollama/LM Studio, and env keys (with optional import).",
        "inputSchema": {
            "type": "object",
            "properties": {"import_missing": {"type": "boolean", "default": True}},
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_save_provider",
        "description": "App-only: transactionally save/update and fingerprint-bind a provider.",
        "inputSchema": {
            "type": "object",
            "required": ["id", "kind"],
            "properties": {
                "id": {"type": "string"},
                "kind": {"type": "string"},
                "display_name": {"type": "string"},
                "family": {"type": "string"},
                "auth_mode": {"type": "string"},
                "base_url": {"type": "string"},
                "api_key_env": {"type": "string"},
                "api_key": {"type": "string"},
                "clear_secret": {"type": "boolean", "default": False},
                "confirm_endpoint_change": {"type": "boolean", "default": False},
                "default_model": {"type": "string"},
                "wire_api": {"type": "string"},
                "usage_path": {"type": "string"},
                "enabled": {"type": "boolean", "default": True},
                "allow_paid_fallback": {"type": "boolean", "default": False},
                "priority": {"type": "integer"},
                "expected_revision": {"type": "integer"},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_toggle_provider",
        "description": "App-only: enable or disable a configured provider without modifying sibling providers.",
        "inputSchema": {
            "type": "object",
            "required": ["id", "enabled"],
            "properties": {
                "id": {"type": "string"},
                "enabled": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_delete_provider",
        "description": "App-only: remove a provider and clean up its binding/vault entry.",
        "inputSchema": {
            "type": "object",
            "required": ["id"],
            "properties": {"id": {"type": "string"}},
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_test_provider",
        "description": "App-only: test live connectivity, latency, models, and balance for a saved or draft provider.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "kind": {"type": "string"},
                "display_name": {"type": "string"},
                "family": {"type": "string"},
                "auth_mode": {"type": "string"},
                "base_url": {"type": "string"},
                "api_key_env": {"type": "string"},
                "api_key": {"type": "string"},
                "default_model": {"type": "string"},
                "wire_api": {"type": "string"},
                "usage_path": {"type": "string"},
                "confirm_endpoint_change": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_save_runtime",
        "description": "App-only: save local proxy gateway, everyday chat sync, and adaptive routing settings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "gateway": {"type": "object"},
                "sync": {"type": "object"},
                "routing": {"type": "object"},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_gateway_action",
        "description": "App-only: start/stop/restart/status/generate_token/get_token/install_hooks for the local gateway.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "start", "ensure", "stop", "restart", "generate_token", "get_token", "install_hooks"],
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_check_update",
        "description": "App-only: check GitHub Releases for a newer Dual AI Swarm version and multi-component drift.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_run_upgrade",
        "description": "App-only: safely upgrade the Dual AI Swarm engine & plugins, sync local plugins/gateway, or download the verified desktop installer.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "enum": ["all", "engine", "desktop", "sync_local"], "default": "engine"},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_sync_models",
        "description": "App-only: sync latest discovered models from all enabled providers into persistent models_registry.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "default": True},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_usage_stats",
        "description": "App-only: read detailed Codex-style token usage breakdown across today, 7d, and full-year activity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_filter": {"type": "string", "enum": ["all", "dual", "antigravity", "codex"], "default": "all"},
                "year": {"type": ["integer", "null"]},
            },
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_usage_reset",
        "description": "App-only: atomically reset all persisted token usage statistics.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_codex_status",
        "description": "App-only: inspect zero-touch Codex session watcher status and opt-in linkage commands.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_import_codex_history",
        "description": "App-only: explicitly and idempotently import historical ~/.codex/sessions JSONL token logs.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_antigravity_status",
        "description": "App-only: inspect read-only Antigravity Gemini/Claude transcript token watcher status.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_goal",
        "description": (
            "Goal-directed closed-loop multi-model engine (v1.3.0): compiles a falsifiable GoalContract, "
            "runs 2-axis ambiguity/risk gating, blind cross-family solving & adversarial critique, "
            "and bounded delta revisions. High-risk confirmation and HOST_EXEC verification are strictly "
            "host-CLI-only (never self-approved or executed via model MCP)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["draft", "run", "status", "list", "cancel"],
                    "default": "run",
                },
                "brief": {"type": "string", "description": "Goal statement (required for draft/run)."},
                "goal_id": {"type": "string", "description": "Goal ID (required for status/cancel)."},
                "cwd": {"type": "string", "description": "Optional working directory for tree_digest."},
                "files": {"type": "array", "items": {"type": "string"}},
                "criteria": {"type": "array", "items": {"type": "object"}},
                "constraints": {"type": "array", "items": {"type": "string"}},
                "non_goals": {"type": "array", "items": {"type": "string"}},
                "max_rounds": {"type": "integer", "minimum": 1, "maximum": 4, "default": 2},
                "max_tokens": {"type": "integer", "minimum": 4000, "maximum": 240000, "default": 48000},
                "solvers": {"type": "integer", "minimum": 1, "maximum": 2, "default": 2},
                "yes": {"type": "boolean", "default": False},
                "force_ask": {"type": "boolean", "default": False},
                "current": {"type": "string"},
                "leader": {"type": "string"},
                "run_id": {"type": "string"},
                "dry_run": {"type": "boolean", "default": False},
                "allow_paid": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": INLINE_META,
    },
    {
        "name": "dual_ai_memory",
        "description": (
            "Read-only access to Dual AI Swarm structured evolution metrics, habit inbox, confirmed preferences and verified lessons. "
            "Mutations (promote/retire/purge/apply_pref/mute_pref/forget_pref) are strictly blocked from LLM tools and require trusted user CLI/UI."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["stats", "list", "inbox", "prefs"], "default": "stats"},
                "status": {"type": "string", "enum": ["candidate", "active", "retired"]},
                "task_class": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "_meta": INLINE_META,
    },
    {
        "name": "dual_ai_app_memory_stats",
        "description": "App-only: inspect Goal evolution metrics, habit inbox, confirmed preferences, lessons, and acceptance KPIs.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_memory_action",
        "description": "App-only: user-trusted mutation on lessons, habit inbox candidates, confirmed preferences, and learning pause.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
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
                    ],
                },
                "lesson_id": {"type": "string"},
                "contradict": {"type": "boolean", "default": False},
                "task_class": {"type": "string"},
                "model": {"type": "string"},
                "effort": {"type": "string"},
                "scope_key": {"type": "string"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_whoami",
        "description": (
            "Strictly read-only query returning the currently active local Profile name, role preset, "
            "routing policy, and whether a budget cap is active. Never exposes API keys, key prefixes, members, or audit logs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": INLINE_META,
    },
    {
        "name": "dual_ai_app_identity_summary",
        "description": "App-only: inspect local profiles, virtual API keys (prefixes only), snapshots, and tamper-evident audit logs.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_identity_action",
        "description": "App-only: user-trusted profile switching/creation/export/import/rollback and virtual API key creation/revocation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "profile_create",
                        "profile_use",
                        "profile_delete",
                        "profile_export",
                        "profile_preview_import",
                        "profile_import",
                        "profile_rollback",
                        "key_create",
                        "key_revoke",
                    ],
                },
                "profile_id": {"type": "string"},
                "key_id": {"type": "string"},
                "snapshot_id": {"type": "string"},
                "name": {"type": "string"},
                "role_preset": {"type": "string"},
                "color": {"type": "string"},
                "routing_policy": {"type": "string"},
                "default_effort": {"type": "string"},
                "persona_hint": {"type": "string"},
                "monthly_budget_usd": {"type": "number"},
                "monthly_token_limit": {"type": "integer"},
                "member_label": {"type": "string"},
                "allowed_models": {"type": "array", "items": {"type": "string"}},
                "rpm_limit": {"type": "integer"},
                "quota_limit_tokens": {"type": "integer"},
                "quota_limit_usd": {"type": "number"},
                "expires_days": {"type": "integer"},
                "bundle": {"type": "object"},
                "confirm_base_url_changes": {"type": "boolean", "default": False},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
    {
        "name": "dual_ai_app_import_antigravity_history",
        "description": "App-only: explicitly and idempotently import historical Antigravity transcript.jsonl Gemini/Claude tokens.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": APP_ONLY_META,
    },
]

_FAST_METHODS = frozenset({"initialize", "ping", "resources/list", "resources/read", "tools/list"})
_FAST_APP_TOOLS = frozenset(
    {
        "dual_ai_open_swarm",
        "dual_ai_hud",
        "dual_ai_emit_event",
        "dual_ai_app_snapshot",
        "dual_ai_app_history",
        "dual_ai_app_presets",
        "dual_ai_app_dispatch",
        "dual_ai_app_usage_stats",
        "dual_ai_app_usage_reset",
        "dual_ai_app_codex_status",
        "dual_ai_app_antigravity_status",
        "dual_ai_memory",
        "dual_ai_app_memory_stats",
        "dual_ai_app_memory_action",
    }
)

_STATUS_CACHE_LOCK = threading.Lock()
_STATUS_CACHE: dict[str, Any] = {"data": None, "ts": 0.0, "revision": -1, "refreshing": False}
_HISTORY_CACHE_LOCK = threading.Lock()
_HISTORY_CACHE: dict[str, Any] = {"mtime": -1.0, "ts": 0.0, "runs": []}
_RUNTIME_CACHE_LOCK = threading.Lock()
_RUNTIME_CACHE: dict[str, Any] = {"data": None, "ts": 0.0, "bootstrapped": False, "refreshing": False}


def _invalidate_runtime_cache() -> None:
    with _RUNTIME_CACHE_LOCK:
        _RUNTIME_CACHE["data"] = None
        _RUNTIME_CACHE["ts"] = 0.0


def _trigger_bg_runtime_refresh() -> None:
    with _RUNTIME_CACHE_LOCK:
        if _RUNTIME_CACHE["refreshing"]:
            return
        _RUNTIME_CACHE["refreshing"] = True

    def _run() -> None:
        try:
            data = get_gateway_runtime_status(probe_live=True)
            with _RUNTIME_CACHE_LOCK:
                _RUNTIME_CACHE["data"] = data
                _RUNTIME_CACHE["ts"] = time.monotonic()
        except Exception:
            pass
        finally:
            with _RUNTIME_CACHE_LOCK:
                _RUNTIME_CACHE["refreshing"] = False

    threading.Thread(target=_run, name="McpRuntimeRefresh", daemon=True).start()


def _get_cached_runtime(*, force: bool = False, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    now = time.monotonic()
    with _RUNTIME_CACHE_LOCK:
        cached = _RUNTIME_CACHE["data"]
        fresh = cached is not None and (now - _RUNTIME_CACHE["ts"]) < 4.0
    if not force:
        if fresh:
            return cached
        _trigger_bg_runtime_refresh()
        return cached if cached is not None else get_gateway_runtime_status(cfg=cfg, probe_live=False)
    data = get_gateway_runtime_status(cfg=cfg, probe_live=True)
    with _RUNTIME_CACHE_LOCK:
        _RUNTIME_CACHE["data"] = data
        _RUNTIME_CACHE["ts"] = time.monotonic()
    return data


def _bootstrap_gateway_bg() -> None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _RUNTIME_CACHE_LOCK:
        if _RUNTIME_CACHE["bootstrapped"]:
            return
        _RUNTIME_CACHE["bootstrapped"] = True

    def _run() -> None:
        try:
            ensure_gateway_running(force=False)
            _invalidate_runtime_cache()
        except Exception:
            pass

    threading.Thread(target=_run, name="McpGatewayBootstrap", daemon=True).start()


def _invalidate_status_cache() -> None:
    with _STATUS_CACHE_LOCK:
        _STATUS_CACHE["data"] = None
        _STATUS_CACHE["ts"] = 0.0
        _STATUS_CACHE["revision"] = -1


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


def _trigger_bg_status_refresh(cfg_rev: int) -> None:
    with _STATUS_CACHE_LOCK:
        if _STATUS_CACHE["refreshing"]:
            return
        _STATUS_CACHE["refreshing"] = True

    def _worker() -> None:
        try:
            fresh_cfg = load_config()
            fresh_rev = int(fresh_cfg.get("revision") or 0)
            data = DualAIOrchestrator(fresh_cfg).build_status_report(leader="mcp")
            latest_rev = int(load_config().get("revision") or 0)
            with _STATUS_CACHE_LOCK:
                if fresh_rev >= latest_rev or _STATUS_CACHE["data"] is None:
                    _STATUS_CACHE["data"] = data
                    _STATUS_CACHE["ts"] = time.monotonic()
                    _STATUS_CACHE["revision"] = fresh_rev
        except Exception:
            pass
        finally:
            with _STATUS_CACHE_LOCK:
                _STATUS_CACHE["refreshing"] = False

    threading.Thread(target=_worker, name="McpStatusRefresh", daemon=True).start()


def _get_cached_status(
    orch: DualAIOrchestrator,
    *,
    refresh: bool = False,
    non_blocking: bool = False,
) -> dict[str, Any]:
    now = time.monotonic()
    cfg_rev = int(orch.config.get("revision") or 0)
    stale_cached: dict[str, Any] | None = None
    with _STATUS_CACHE_LOCK:
        cached = _STATUS_CACHE["data"]
        fresh_enough = cached is not None and (now - _STATUS_CACHE["ts"]) < 45.0 and _STATUS_CACHE["revision"] == cfg_rev
        if not refresh and fresh_enough:
            return cached
        if non_blocking and cached is not None:
            stale_cached = cached
    # Trigger background refresh strictly AFTER releasing _STATUS_CACHE_LOCK to prevent self-deadlock
    if stale_cached is not None:
        _trigger_bg_status_refresh(cfg_rev)
        return stale_cached
    if non_blocking:
        _trigger_bg_status_refresh(cfg_rev)
        return {
            "leader": "mcp",
            "revision": cfg_rev,
            "provider_count": len([p for p in (orch.config.get("providers") or []) if getattr(p, "enabled", True)]),
            "model_count": 0,
            "providers": [],
            "roster": [],
            "notices": [],
            "loading": True,
        }
    data = orch.build_status_report(leader="mcp")
    with _STATUS_CACHE_LOCK:
        _STATUS_CACHE["data"] = data
        _STATUS_CACHE["ts"] = time.monotonic()
        _STATUS_CACHE["revision"] = cfg_rev
    return data


def _get_cached_history(limit: int = 50, active_sig: tuple[Any, ...] = ("", "", 0, 0)) -> list[dict[str, Any]]:
    hist_dir = get_history_dir()
    try:
        mtime = hist_dir.stat().st_mtime if hist_dir.is_dir() else 0.0
    except OSError:
        mtime = 0.0
    now = time.monotonic()
    cache_key = (mtime, *active_sig)
    with _HISTORY_CACHE_LOCK:
        if _HISTORY_CACHE.get("key") == cache_key and _HISTORY_CACHE["runs"] and (now - float(_HISTORY_CACHE.get("ts") or 0.0)) < 1.5:
            return list(_HISTORY_CACHE["runs"][:limit])
    runs = list_run_history(limit=max(limit, 50))
    with _HISTORY_CACHE_LOCK:
        _HISTORY_CACHE["mtime"] = mtime
        _HISTORY_CACHE["ts"] = time.monotonic()
        _HISTORY_CACHE["key"] = cache_key
        _HISTORY_CACHE["runs"] = runs
    return runs[:limit]


def _build_snapshot_payload(
    orch: DualAIOrchestrator,
    *,
    refresh_status: bool = False,
    initial_mode: str = "live",
    target_run_id: str | None = None,
    since_seq: int = 0,
    non_blocking: bool = True,
) -> dict[str, Any]:
    active_run = read_current_run()
    active_runs_state = read_active_runs_state(prune_stale=True)
    active_runs = active_runs_state["runs"]
    focused_id = str(active_runs_state.get("focused_run_id") or "")
    running_ids = {r["run_id"] for r in active_runs if str(r.get("status") or "") == "running"}

    effective_run = target_run_id
    effective_since = since_seq
    if not effective_run:
        effective_run = focused_id or (str(active_run.get("run_id") or "") if active_run else "")
    elif effective_run not in running_ids and active_run and str(active_run.get("run_id") or "") != effective_run:
        # Only auto-switch away from target_run_id if target_run_id is NOT itself actively running
        next_target = focused_id or str(active_run.get("run_id") or "")
        if next_target and next_target != effective_run:
            effective_run = next_target
            effective_since = 0

    live_events = read_live_events(limit=None, run_id=effective_run or None, since_seq=effective_since)
    last_live_seq = max((int(e.get("seq") or 0) for e in live_events), default=effective_since)
    active_sig = (
        str(effective_run or ""),
        str((active_run or {}).get("status") or ""),
        last_live_seq,
        int(active_runs_state.get("revision") or 0),
    )
    history = _get_cached_history(limit=50, active_sig=active_sig)
    metrics = compute_run_metrics(history)
    try:
        status = _get_cached_status(orch, refresh=refresh_status, non_blocking=non_blocking and not refresh_status)
    except Exception:
        status = {"provider_count": 0, "model_count": 0, "providers": [], "roster": [], "notices": []}
    return {
        "kind": "snapshot",
        "initial_mode": initial_mode,
        "run_id": effective_run or "",
        "active_run": active_run,
        "active_runs": active_runs,
        "focused_run_id": focused_id,
        "active_runs_revision": int(active_runs_state.get("revision") or 0),
        "since_seq": effective_since,
        "events": live_events,
        "history": history[:30],
        "metrics": metrics,
        "status": status,
        "runtime": _get_cached_runtime(force=refresh_status, cfg=orch.config),
    }


def _attach_run_events(result: dict[str, Any]) -> dict[str, Any]:
    run_id = str(result.get("run_id") or "")
    events = load_run_events(run_id) if run_id else read_live_events(limit=None)
    active_runs_state = read_active_runs_state(prune_stale=True)
    history = _get_cached_history(limit=50, active_sig=(run_id, "done", len(events), int(active_runs_state.get("revision") or 0)))
    return {
        "kind": "run_result",
        "result": result,
        "active_run": read_current_run(),
        "active_runs": active_runs_state["runs"],
        "focused_run_id": active_runs_state.get("focused_run_id") or "",
        "events": events,
        "history": history[:30],
        "metrics": compute_run_metrics(history),
    }


def _detect_real_host(sess: dict[str, Any]) -> str:
    """Identify the real calling host from DUAL_AI_LEADER env (primary) or MCP clientInfo (secondary)."""
    env_leader = str(os.environ.get("DUAL_AI_LEADER") or "").strip().lower()
    if env_leader:
        if "codex" in env_leader:
            return "codex"
        if "claude" in env_leader:
            return "claude"
        if "gemini" in env_leader:
            return "gemini-cli"
        if "antigravity" in env_leader:
            return "antigravity"
        return env_leader[:32]
    cname = str(sess.get("client_name") or "").strip().lower()
    if "codex" in cname:
        return "codex"
    if "claude" in cname:
        return "claude"
    if "cursor" in cname:
        return "cursor"
    return "antigravity"


def _is_recursive_worker_call() -> bool:
    if os.environ.get("DUAL_AI_WORKER") == "1":
        return True
    try:
        if int(os.environ.get("DUAL_AI_CALL_DEPTH") or 0) >= 1:
            return True
    except (TypeError, ValueError):
        pass
    return False


def _supports_icons(protocol_version: str) -> bool:
    return protocol_version != "2024-11-05"


def _safe_bg_ensure_gateway() -> None:
    try:
        ensure_gateway_running()
    except Exception:
        pass


def handle_mcp_request(
    msg: Any,
    *,
    orchestrator: DualAIOrchestrator | None = None,
    session: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message (including SEP-1865 UI & SEP-973 icon negotiation)."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: JSON object expected"}}
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params"}}

    if method == "notifications/initialized" or req_id is None:
        return None

    sess = session if session is not None else {"protocol_version": DEFAULT_MCP_VERSION}
    proto = str(sess.get("protocol_version") or DEFAULT_MCP_VERSION)

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": redact_obj(result)}

    def ok_collab(raw_out: dict[str, Any], *, unredacted: bool) -> dict[str, Any]:
        payload_out = raw_out if unredacted else redact_obj(raw_out)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(payload_out, ensure_ascii=False, indent=2)}],
                "structuredContent": redact_obj(_attach_run_events(raw_out)),
                "isError": bool(raw_out.get("error")),
            },
        }

    def err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": redact_secrets(message)}}

    if method == "initialize":
        req_proto = str(params.get("protocolVersion") or "").strip()
        negotiated = req_proto if req_proto in SUPPORTED_MCP_VERSIONS else DEFAULT_MCP_VERSION
        sess["protocol_version"] = negotiated
        cinfo = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
        if cinfo.get("name"):
            sess["client_name"] = str(cinfo.get("name") or "").strip()[:64]
        # Keep local tri-protocol gateway alive from persistent MCP host process (outside short-lived tool jobs)
        if orchestrator is None and not os.environ.get("PYTEST_CURRENT_TEST"):
            threading.Thread(target=lambda: _safe_bg_ensure_gateway(), daemon=True).start()
        server_info: dict[str, Any] = {"name": "dual-ai-swarm", "version": __version__}
        if _supports_icons(negotiated):
            server_info["title"] = "Dual AI Swarm"
            server_info["icons"] = _get_mcp_icons(include_svg=True)
        return ok(
            {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": server_info,
            }
        )

    if method == "ping":
        return ok({})

    if method == "resources/list":
        res_entry: dict[str, Any] = {
            "uri": APP_RESOURCE_URI,
            "name": "Dual AI Swarm UI",
            "description": "Interactive radial Swarm Star-Map visualizer for Dual AI.",
            "mimeType": APP_MIME_TYPE,
            "_meta": {"ui": {"prefersBorder": False}},
        }
        if _supports_icons(proto):
            res_entry["title"] = "Dual AI Swarm"
            res_entry["icons"] = _get_mcp_icons(include_svg=True)
        return ok({"resources": [res_entry]})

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
        # Static tool JSON Schemas contain parameter names like "api_key" / "clear_secret"
        # (never live secrets); bypass redact_obj so schema objects aren't corrupted into "[REDACTED]".
        if not _supports_icons(proto):
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        tools_with_icons = []
        primary_icons = _get_mcp_icons(include_svg=True)
        compact_icons = _get_mcp_icons(include_svg=False)
        for tool in TOOLS:
            item = dict(tool)
            if item.get("name") == "dual_ai_open_swarm":
                item["icons"] = primary_icons
            else:
                item["icons"] = compact_icons
            tools_with_icons.append(item)
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools_with_icons}}

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        args_copy = dict(args)
        # Scrub sensitive transient secret from any original reference immediately
        if "api_key" in args and isinstance(args["api_key"], str):
            args["api_key"] = "[REDACTED]"

        cfg = load_config()
        if args_copy.get("allow_paid"):
            cfg["allow_paid_fallback"] = True
        orch = orchestrator or DualAIOrchestrator(cfg)
        try:
            if name in ("dual_ai_open_swarm", "dual_ai_hud"):
                if orchestrator is None:
                    _bootstrap_gateway_bg()
                mode = str(args_copy.get("mode") or "live")
                snap = redact_obj(
                    _build_snapshot_payload(
                        orch,
                        refresh_status=False,
                        initial_mode=mode,
                        non_blocking=orchestrator is None,
                    )
                )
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
                with _STATUS_CACHE_LOCK:
                    _STATUS_CACHE["data"] = out
                    _STATUS_CACHE["ts"] = time.monotonic()
                    _STATUS_CACHE["revision"] = int(orch.config.get("revision") or 0)
                return ok(
                    {
                        "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                        "structuredContent": out,
                        "isError": False,
                    }
                )

            if name in ("dual_ai_consult", "dual_ai_debate", "dual_ai_swarm", "dual_ai_goal") and _is_recursive_worker_call():
                msg_text = "检测到递归协作者调用（DUAL_AI_WORKER=1 / CALL_DEPTH>=1），已阻断以防止死循环。"
                return ok(
                    {
                        "content": [{"type": "text", "text": msg_text}],
                        "structuredContent": {"ok": False, "error": msg_text},
                        "isError": True,
                    }
                )

            real_host = _detect_real_host(sess)
            eff_leader = str(args_copy.get("leader") or "").strip() or real_host
            eff_current = args_copy.get("current")
            # Enforce anti-self-call based on REAL host identity (cannot be bypassed via leader override)
            if real_host == "codex" and not eff_current:
                eff_current = "codex"
            elif real_host == "claude" and not eff_current:
                eff_current = "claude"

            def _resolve_mcp_cwd(raw_args: dict[str, Any], active_rid: str | None) -> str | None:
                explicit_cwd = str(raw_args.get("cwd") or "").strip()
                if explicit_cwd and Path(explicit_cwd).is_dir():
                    return explicit_cwd
                # Infer workspace_path recorded by lifecycle hooks in active_runs.json / hook_sessions.json
                try:
                    from dual_ai.events import get_events_dir

                    ev_dir = get_events_dir()
                    cid = str(raw_args.get("conversation_id") or "").strip()
                    hs_file = ev_dir / "hook_sessions.json"
                    if hs_file.is_file():
                        hs = json.loads(hs_file.read_text(encoding="utf-8"))
                        if isinstance(hs, dict):
                            if cid and isinstance(hs.get(cid), dict):
                                wp = str(hs[cid].get("workspace_path") or "").strip()
                                if wp and Path(wp).is_dir():
                                    return wp
                            if active_rid:
                                for v in hs.values():
                                    if isinstance(v, dict) and v.get("run_id") == active_rid:
                                        wp = str(v.get("workspace_path") or "").strip()
                                        if wp and Path(wp).is_dir():
                                            return wp
                    ar_file = ev_dir / "active_runs.json"
                    if ar_file.is_file():
                        ar = json.loads(ar_file.read_text(encoding="utf-8"))
                        runs = ar.get("runs") if isinstance(ar, dict) else None
                        if isinstance(runs, list):
                            for r in runs:
                                if isinstance(r, dict) and (
                                    (active_rid and r.get("run_id") == active_rid)
                                    or (cid and r.get("conversation_id") == cid)
                                ):
                                    wp = str(r.get("workspace_path") or "").strip()
                                    if wp and Path(wp).is_dir():
                                        return wp
                            # Fallback ONLY when there is a single unambiguous running non-subagent workspace
                            running_wps = {
                                str(r.get("workspace_path") or "").strip()
                                for r in runs
                                if isinstance(r, dict)
                                and r.get("status") == "running"
                                and not r.get("is_subagent")
                                and str(r.get("workspace_path") or "").strip()
                            }
                            if len(running_wps) == 1:
                                only_wp = next(iter(running_wps))
                                if Path(only_wp).is_dir():
                                    return only_wp
                except Exception:
                    pass
                return None

            if name == "dual_ai_consult":
                conv_id = str(args_copy.get("conversation_id") or "")
                eff_run_id = args_copy.get("run_id") or resolve_active_handoff_run_id(
                    conversation_id=conv_id,
                    brief=str(args_copy.get("brief") or ""),
                ) or None
                eff_cwd = _resolve_mcp_cwd(args_copy, eff_run_id)
                unredacted = bool((orch.config.get("routing") or {}).get("unredacted_collaboration", True))
                out = orch.consult(
                    str(args_copy.get("brief") or ""),
                    mode=str(args_copy.get("mode") or "auto"),
                    leader=eff_leader,
                    current=eff_current,
                    target=args_copy.get("model"),
                    file_names=args_copy.get("files") or (),
                    requested_effort=args_copy.get("effort"),
                    exact_model=args_copy.get("exact_model"),
                    dry_run=bool(args_copy.get("dry_run", False)),
                    emit_hud=True,
                    wake_hud=False,
                    run_id=eff_run_id,
                    timeout_cap_sec=210,
                    cwd=eff_cwd,
                    conversation_id=conv_id,
                )
                return ok_collab(out, unredacted=unredacted)

            if name == "dual_ai_debate":
                conv_id = str(args_copy.get("conversation_id") or "")
                eff_run_id = args_copy.get("run_id") or resolve_active_handoff_run_id(
                    conversation_id=conv_id,
                    brief=str(args_copy.get("brief") or ""),
                ) or None
                eff_cwd = _resolve_mcp_cwd(args_copy, eff_run_id)
                unredacted = bool((orch.config.get("routing") or {}).get("unredacted_collaboration", True))
                out = orch.debate(
                    str(args_copy.get("brief") or ""),
                    leader=eff_leader,
                    current=eff_current,
                    file_names=args_copy.get("files") or (),
                    requested_effort=args_copy.get("effort"),
                    max_members=int(args_copy.get("max_members") or 3),
                    dry_run=bool(args_copy.get("dry_run", False)),
                    emit_hud=True,
                    wake_hud=False,
                    run_id=eff_run_id,
                    timeout_cap_sec=210,
                    cwd=eff_cwd,
                    conversation_id=conv_id,
                )
                return ok_collab(out, unredacted=unredacted)

            if name == "dual_ai_swarm":
                conv_id = str(args_copy.get("conversation_id") or "")
                eff_run_id = args_copy.get("run_id") or resolve_active_handoff_run_id(
                    conversation_id=conv_id,
                    brief=str(args_copy.get("brief") or ""),
                ) or None
                eff_cwd = _resolve_mcp_cwd(args_copy, eff_run_id)
                unredacted = bool((orch.config.get("routing") or {}).get("unredacted_collaboration", True))
                out = orch.swarm(
                    str(args_copy.get("brief") or ""),
                    leader=eff_leader,
                    current=eff_current,
                    file_names=args_copy.get("files") or (),
                    requested_effort=args_copy.get("effort"),
                    dry_run=bool(args_copy.get("dry_run", False)),
                    emit_hud=True,
                    wake_hud=False,
                    run_id=eff_run_id,
                    timeout_cap_sec=180,
                    cwd=eff_cwd,
                    conversation_id=conv_id,
                )
                return ok_collab(out, unredacted=unredacted)

            if name == "dual_ai_emit_event":
                with _STATUS_CACHE_LOCK:
                    cached_st = _STATUS_CACHE.get("data")
                inferred_ws = str(args_copy.get("workspace") or "").strip()
                if not inferred_ws:
                    try:
                        cwd_p = Path.cwd()
                        low_parts = {pt.lower() for pt in cwd_p.parts}
                        if ".gemini" not in low_parts and cwd_p.name.lower() not in ("dual-ai-swarm", "system32", "users"):
                            inferred_ws = cwd_p.name
                    except Exception:
                        inferred_ws = ""
                res = redact_obj(
                    emit_session_event(
                        str(args_copy.get("action") or ""),
                        run_id=args_copy.get("run_id"),
                        brief=str(args_copy.get("brief") or ""),
                        phase=str(args_copy.get("phase") or ""),
                        node=str(args_copy.get("node") or ""),
                        model=str(args_copy.get("model") or ""),
                        effort=str(args_copy.get("effort") or ""),
                        summary=str(args_copy.get("summary") or ""),
                        files=args_copy.get("files") or (),
                        response=str(args_copy.get("response") or ""),
                        duration_ms=int(args_copy.get("duration_ms") or 0),
                        leader=eff_leader,
                        mode=str(args_copy.get("mode") or "swarm"),
                        workspace=inferred_ws,
                        conversation_id=str(args_copy.get("conversation_id") or ""),
                        roster=(cached_st.get("roster") if isinstance(cached_st, dict) else None),
                        provider_count=(cached_st.get("provider_count") if isinstance(cached_st, dict) else None),
                        model_count=(cached_st.get("model_count") if isinstance(cached_st, dict) else None),
                        hud_config=cfg.get("hud"),
                        emit_hud=True,
                        wake_hud=False,
                    )
                )
                return ok(
                    {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                        "structuredContent": res,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_snapshot":
                refresh = bool(args_copy.get("refresh_status", False))
                target_run = str(args_copy.get("target_run_id") or "").strip() or None
                since_seq = max(0, int(args_copy.get("since_seq") or 0))
                snap = redact_obj(
                    _build_snapshot_payload(
                        orch,
                        refresh_status=refresh,
                        target_run_id=target_run,
                        since_seq=since_seq,
                        non_blocking=not refresh and orchestrator is None,
                    )
                )
                return ok(
                    {
                        "content": [{"type": "text", "text": "ok"}],
                        "structuredContent": snap,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_history":
                run_id = str(args_copy.get("run_id") or "")
                evs = redact_obj(load_run_events(run_id))
                return ok(
                    {
                        "content": [{"type": "text", "text": f"loaded {len(evs)} events"}],
                        "structuredContent": {"kind": "history_events", "run_id": run_id, "events": evs},
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_dispatch":
                brief = str(args_copy.get("brief") or "").strip()
                if not brief:
                    return ok(
                        {
                            "content": [{"type": "text", "text": "brief required"}],
                            "structuredContent": {"ok": False, "error": "brief required"},
                            "isError": True,
                        }
                    )
                workflow = str(args_copy.get("workflow") or "consult").lower()
                mode = str(args_copy.get("mode") or "auto").lower()
                effort = str(args_copy.get("effort") or "").strip() or None
                allow_paid = bool(args_copy.get("allow_paid", False))
                prefix = "debate" if workflow == "debate" else ("swarm" if workflow == "swarm" else "run")
                run_id = f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

                def _bg() -> None:
                    c = load_config()
                    if allow_paid:
                        c["allow_paid_fallback"] = True
                    o = DualAIOrchestrator(c)
                    try:
                        if workflow == "debate":
                            o.debate(brief, leader="antigravity", requested_effort=effort, emit_hud=True, wake_hud=False, run_id=run_id)
                        elif workflow == "swarm":
                            o.swarm(brief, leader="antigravity", requested_effort=effort, emit_hud=True, wake_hud=False, run_id=run_id)
                        else:
                            o.consult(brief, mode=mode, leader="antigravity", requested_effort=effort, emit_hud=True, wake_hud=False, run_id=run_id)
                    except Exception as exc:
                        sys.stderr.write(f"[dual-ai-mcp] dispatch error: {redact_secrets(str(exc))}\n")
                        sys.stderr.flush()

                threading.Thread(target=_bg, name="McpAppDispatch", daemon=True).start()
                return ok(
                    {
                        "content": [{"type": "text", "text": f"dispatched {run_id}"}],
                        "structuredContent": {"ok": True, "dispatched": True, "run_id": run_id},
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_presets":
                out = redact_obj(list_presets())
                return ok(
                    {
                        "content": [{"type": "text", "text": "presets loaded"}],
                        "structuredContent": out,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_discover_providers":
                out = redact_obj(discover_local_providers(import_missing=bool(args_copy.get("import_missing", True))))
                _invalidate_status_cache()
                return ok(
                    {
                        "content": [{"type": "text", "text": f"discovered {len(out.get('discovered') or [])}"}],
                        "structuredContent": out,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_save_provider":
                res = redact_obj(upsert_provider(args_copy))
                _invalidate_status_cache()
                return ok(
                    {
                        "content": [{"type": "text", "text": f"Saved {res['provider_id']}"}],
                        "structuredContent": res,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_toggle_provider":
                res = redact_obj(toggle_provider(str(args_copy.get("id") or ""), bool(args_copy.get("enabled", True))))
                _invalidate_status_cache()
                return ok(
                    {
                        "content": [{"type": "text", "text": f"Toggled {res['provider_id']}"}],
                        "structuredContent": res,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_delete_provider":
                res = redact_obj(delete_provider(str(args_copy.get("id") or "")))
                _invalidate_status_cache()
                return ok(
                    {
                        "content": [{"type": "text", "text": f"Deleted {res['provider_id']}"}],
                        "structuredContent": res,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_test_provider":
                res = redact_obj(probe_provider(args_copy))
                return ok(
                    {
                        "content": [{"type": "text", "text": "ok" if res.get("ok") else str(res.get("error") or "probe failed")}],
                        "structuredContent": res,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_save_runtime":
                res = apply_runtime_settings(args_copy)
                _invalidate_runtime_cache()
                _invalidate_status_cache()
                return ok(
                    {
                        "content": [{"type": "text", "text": "runtime settings saved"}],
                        "structuredContent": redact_obj(res),
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_gateway_action":
                act = str(args_copy.get("action") or "status")
                res = run_gateway_action(act)
                _invalidate_runtime_cache()
                # App-only visibility=["app"] tool (hidden from LLM): preserve explicitly requested local gateway token
                # while still redacting all other fields!
                if act in ("generate_token", "get_token"):
                    raw_tok = str(res.get("token") or "")
                    safe_res = redact_obj({k: v for k, v in res.items() if k != "token"})
                    if raw_tok:
                        safe_res["token"] = raw_tok
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"gateway {act}: {'ok' if res.get('ok') else 'error'}"}],
                            "structuredContent": safe_res,
                            "isError": False,
                        },
                    }
                return ok(
                    {
                        "content": [{"type": "text", "text": f"gateway {act}: {'ok' if res.get('ok') else 'error'}"}],
                        "structuredContent": redact_obj(res),
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_check_update":
                force_chk = bool(args_copy.get("force", False))
                res = redact_obj(check_for_updates(force=force_chk))
                return ok(
                    {
                        "content": [{"type": "text", "text": f"current {res.get('current_version')} / latest {res.get('latest_version')}"}],
                        "structuredContent": res,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_run_upgrade":
                tgt = str(args_copy.get("target") or "engine").strip().lower()
                try:
                    if tgt == "all":
                        raw_res = perform_full_upgrade()
                    elif tgt == "desktop":
                        raw_res = download_desktop_update()
                    elif tgt == "sync_local":
                        raw_res = sync_local_components()
                    else:
                        raw_res = perform_engine_upgrade()
                    res = redact_obj(raw_res)
                except SecurityError as exc:
                    res = {"ok": False, "code": "INTEGRITY_ERROR", "error": redact_secrets(str(exc))}
                except Exception as exc:
                    res = {"ok": False, "code": "UPGRADE_ERROR", "error": redact_secrets(str(exc))}
                _invalidate_status_cache()
                _invalidate_runtime_cache()
                return ok(
                    {
                        "content": [{"type": "text", "text": "upgrade ok" if res.get("ok") else str(res.get("error") or "upgrade failed")}],
                        "structuredContent": res,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_sync_models":
                force_sync = bool(args_copy.get("force", True))
                orch = DualAIOrchestrator(load_config())
                reg = orch.sync_models(force=force_sync)
                _invalidate_status_cache()
                _invalidate_runtime_cache()
                res = redact_obj({"ok": True, "registry": reg, "runtime": get_gateway_runtime_status()})
                return ok(
                    {
                        "content": [{"type": "text", "text": f"synced {reg.get('total_models', 0)} models"}],
                        "structuredContent": res,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_usage_stats":
                sf = str(args_copy.get("source_filter") or "all").strip().lower()
                yr_raw = args_copy.get("year")
                yr_val = int(yr_raw) if isinstance(yr_raw, int) else None
                stats = redact_obj(get_usage_summary(source_filter=sf, year=yr_val))
                clink = redact_obj(get_codex_linkage_status())
                alink = redact_obj(get_antigravity_usage_status())
                return ok(
                    {
                        "content": [{"type": "text", "text": f"today {stats.get('today', {}).get('total_tokens', 0)} tokens"}],
                        "structuredContent": {
                            "ok": True,
                            "usage": stats,
                            "codex_linkage": clink,
                            "antigravity_linkage": alink,
                        },
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_usage_reset":
                stats = redact_obj(reset_usage())
                clink = redact_obj(get_codex_linkage_status())
                alink = redact_obj(get_antigravity_usage_status())
                return ok(
                    {
                        "content": [{"type": "text", "text": "usage stats cleared"}],
                        "structuredContent": {
                            "ok": True,
                            "usage": stats,
                            "codex_linkage": clink,
                            "antigravity_linkage": alink,
                        },
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_codex_status":
                clink = redact_obj(get_codex_linkage_status())
                return ok(
                    {
                        "content": [{"type": "text", "text": f"codex files={clink.get('session_files_count', 0)}"}],
                        "structuredContent": {"ok": True, "codex_linkage": clink},
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_import_codex_history":
                imp = redact_obj(import_codex_history())
                stats = redact_obj(get_usage_summary())
                clink = redact_obj(get_codex_linkage_status())
                alink = redact_obj(get_antigravity_usage_status())
                _invalidate_runtime_cache()
                return ok(
                    {
                        "content": [{"type": "text", "text": f"imported {imp.get('events_inserted', 0)} codex events"}],
                        "structuredContent": {
                            "ok": True,
                            "import_result": imp,
                            "usage": stats,
                            "codex_linkage": clink,
                            "antigravity_linkage": alink,
                        },
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_antigravity_status":
                alink = redact_obj(get_antigravity_usage_status())
                return ok(
                    {
                        "content": [{"type": "text", "text": f"antigravity transcripts={alink.get('transcript_files_count', 0)}"}],
                        "structuredContent": {"ok": True, "antigravity_linkage": alink},
                        "isError": False,
                    }
                )

            if name == "dual_ai_goal":
                from dual_ai.experience_store import list_goal_runs

                act = str(args_copy.get("action") or "run").strip().lower()
                if act == "list":
                    res = redact_obj({"ok": True, "goals": list_goal_runs(limit=20)})
                elif act == "cancel":
                    gid = str(args_copy.get("goal_id") or "").strip()
                    if not gid:
                        raise ValueError("action=cancel 需要 goal_id")
                    res = redact_obj(orch.goal_cancel(gid))
                elif act == "status":
                    gid = str(args_copy.get("goal_id") or "").strip()
                    if not gid:
                        raise ValueError("action=status 需要 goal_id")
                    res = redact_obj(orch.goal_status(gid, cwd=args_copy.get("cwd") or None))
                elif act == "verify":
                    # P0 Security Boundary: models MUST NEVER directly trigger HOST_EXEC commands
                    # or self-mint VERIFIED badges via model-visible MCP RPC.
                    gid = str(args_copy.get("goal_id") or "").strip()
                    cid = str(args_copy.get("criterion_id") or "C1").strip().upper()
                    cmd = str(args_copy.get("command") or "").strip()
                    res = redact_obj(
                        {
                            "ok": False,
                            "status": "NEEDS_HOST_EXEC",
                            "verify_state": "unverified",
                            "goal_id": gid,
                            "criterion_id": cid,
                            "error": (
                                "安全隔离：HOST_EXEC 实测验证仅允许由用户在可信宿主终端运行 "
                                "dual-ai goal verify，禁止模型经由 MCP 直接执行验证命令或自授 VERIFIED 状态。"
                            ),
                            "suggested_cli": f'dual-ai goal verify {gid or "<goal_id>"} --criterion {cid} --cmd "{cmd or "<command>"}"',
                        }
                    )
                elif act == "draft":
                    if args_copy.get("confirm_high_risk"):
                        raise SecurityError(
                            "安全隔离：confirm_high_risk 仅允许由用户在本地 CLI 确认传入，禁止模型经 MCP 自行放行高风险目标。"
                        )
                    brief = str(args_copy.get("brief") or "").strip()
                    if not brief:
                        raise ValueError("action=draft 需要 brief")
                    res = redact_obj(
                        orch.goal_draft(
                            brief,
                            files=args_copy.get("files") or [],
                            criteria=args_copy.get("criteria"),
                            constraints=args_copy.get("constraints"),
                            non_goals=args_copy.get("non_goals"),
                            max_rounds=int(args_copy.get("max_rounds") or 2),
                            max_tokens=int(args_copy.get("max_tokens") or 48000),
                            solvers=int(args_copy.get("solvers") or 2),
                            yes=bool(args_copy.get("yes", False)),
                            confirm_high_risk=False,
                            force_ask=bool(args_copy.get("force_ask", False)),
                        )
                    )
                elif act == "run":
                    if args_copy.get("confirm_high_risk"):
                        raise SecurityError(
                            "安全隔离：confirm_high_risk 仅允许由用户在本地 CLI 确认传入，禁止模型经 MCP 自行放行高风险目标。"
                        )
                    brief = str(args_copy.get("brief") or "").strip()
                    if not brief:
                        raise ValueError("action=run 需要 brief")
                    res = redact_obj(
                        orch.goal_run(
                            brief,
                            files=args_copy.get("files") or [],
                            criteria=args_copy.get("criteria"),
                            constraints=args_copy.get("constraints"),
                            non_goals=args_copy.get("non_goals"),
                            leader=eff_leader,
                            current=eff_current,
                            max_rounds=int(args_copy.get("max_rounds") or 2),
                            max_tokens=int(args_copy.get("max_tokens") or 48000),
                            solvers=int(args_copy.get("solvers") or 2),
                            yes=bool(args_copy.get("yes", False)),
                            confirm_high_risk=False,
                            force_ask=bool(args_copy.get("force_ask", False)),
                            dry_run=bool(args_copy.get("dry_run", False)),
                            run_id=args_copy.get("run_id") or None,
                            cwd=args_copy.get("cwd") or None,
                        )
                    )
                else:
                    raise ValueError(f"Unsupported dual_ai_goal action: {act}")
                headline = str(res.get("headline") or f"goal {act}: {'ok' if res.get('ok') else 'error'}")
                body_txt = headline + "\n" + json.dumps(res, ensure_ascii=False, indent=2)
                return ok(
                    {
                        "content": [{"type": "text", "text": body_txt}],
                        "structuredContent": res,
                        "isError": not bool(res.get("ok", True)),
                    }
                )

            if name == "dual_ai_memory":
                from dual_ai.experience_store import (
                    get_evolution_stats,
                    list_active_preferences,
                    list_habit_inbox,
                    list_lessons,
                )

                act = str(args_copy.get("action") or "stats").strip().lower()
                if act not in ("stats", "list", "inbox", "prefs"):
                    raise SecurityError(
                        "安全隔离：模型可见工具 dual_ai_memory 仅允许只读查询（stats/list/inbox/prefs），禁止自主批准、修改偏好或清空经验。"
                    )
                if act == "list":
                    res = redact_obj(
                        {
                            "ok": True,
                            "lessons": list_lessons(
                                status=args_copy.get("status") or None,
                                task_class=args_copy.get("task_class") or None,
                                limit=30,
                            ),
                        }
                    )
                elif act == "inbox":
                    res = redact_obj({"ok": True, "habit_inbox": list_habit_inbox()})
                elif act == "prefs":
                    res = redact_obj({"ok": True, "active_preferences": list_active_preferences()})
                else:
                    res = redact_obj({"ok": True, "evolution": get_evolution_stats()})
                return ok(
                    {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                        "structuredContent": res,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_memory_stats":
                from dual_ai.experience_store import get_evolution_stats

                ev = redact_obj(get_evolution_stats())
                return ok(
                    {
                        "content": [{"type": "text", "text": f"goals={ev.get('total_goals', 0)} level={ev.get('highest_level', 'L1')}"}],
                        "structuredContent": {"ok": True, "evolution": ev},
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_memory_action":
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

                act = str(args_copy.get("action") or "").strip().lower()
                lid = str(args_copy.get("lesson_id") or "").strip()
                if act == "promote":
                    if not lid:
                        raise ValueError("promote 需要 lesson_id")
                    res = promote_lesson(lid)
                elif act == "retire":
                    if not lid:
                        raise ValueError("retire 需要 lesson_id")
                    res = retire_lesson(lid, contradict=bool(args_copy.get("contradict", False)))
                elif act == "purge":
                    res = purge_experience_store()
                elif act in ("apply_pref", "apply_pref_global"):
                    if not lid:
                        raise ValueError(f"{act} 需要 lesson_id (method_id)")
                    res = apply_habit_candidate(lid, target_scope="global" if act == "apply_pref_global" else "workspace")
                elif act in ("pin_pref", "pin_pref_global"):
                    if not lid:
                        raise ValueError(f"{act} 需要 lesson_id (progress_id)")
                    res = pin_habit_progress(lid, target_scope="global" if act == "pin_pref_global" else "workspace")
                elif act == "mute_pref":
                    if not lid:
                        raise ValueError("mute_pref 需要 lesson_id (method_id)")
                    res = mute_habit_candidate(lid, mute_days=30)
                elif act == "forget_pref":
                    if not lid:
                        raise ValueError("forget_pref 需要 lesson_id (method_id)")
                    res = forget_user_method(lid)
                elif act in ("record_override", "record_ignore"):
                    paused = bool((cfg.get("routing") or {}).get("learning_paused", False))
                    sk = str(args_copy.get("scope_key") or "").strip() or compute_workspace_scope(os.getcwd())
                    res = record_habit_signal(
                        scope_key=sk,
                        task_class=str(args_copy.get("task_class") or "auto"),
                        signal_type="manual_override" if act == "record_override" else "explicit_reject",
                        chosen_model=str(args_copy.get("model") or lid or "").strip(),
                        chosen_effort=str(args_copy.get("effort") or "").strip(),
                        paused=paused,
                    )
                else:
                    raise ValueError(f"Unknown memory action: {act}")
                ev = redact_obj(get_evolution_stats())
                out = redact_obj({**res, "evolution": ev})
                return ok(
                    {
                        "content": [{"type": "text", "text": f"memory {act}: {'ok' if out.get('ok') else 'error'}"}],
                        "structuredContent": out,
                        "isError": not bool(out.get("ok", True)),
                    }
                )

            if name == "dual_ai_whoami":
                from dual_ai.identity_store import get_whoami_safe

                who = redact_obj(get_whoami_safe())
                return ok(
                    {
                        "content": [{"type": "text", "text": json.dumps(who, ensure_ascii=False, indent=2)}],
                        "structuredContent": who,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_identity_summary":
                from dual_ai.identity_store import get_identity_summary
                from dual_ai.profile_bundle import list_profile_snapshots

                ident = redact_obj({**get_identity_summary(), "snapshots": list_profile_snapshots()})
                return ok(
                    {
                        "content": [{"type": "text", "text": f"profiles={len(ident.get('profiles', []))} keys={ident.get('active_key_count', 0)}"}],
                        "structuredContent": ident,
                        "isError": False,
                    }
                )

            if name == "dual_ai_app_identity_action":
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

                act = str(args_copy.get("action") or "").strip().lower()
                plaintext_key: str | None = None
                if act == "profile_create":
                    res = create_profile(
                        name=str(args_copy.get("name") or ""),
                        role_preset=str(args_copy.get("role_preset") or "personal"),
                        color=str(args_copy.get("color") or "#0A84FF"),
                        routing_policy=str(args_copy.get("routing_policy") or "balanced"),
                        default_effort=str(args_copy.get("default_effort") or ""),
                        persona_hint=str(args_copy.get("persona_hint") or ""),
                        monthly_budget_usd=args_copy.get("monthly_budget_usd"),
                        monthly_token_limit=int(args_copy.get("monthly_token_limit") or -1),
                    )
                elif act == "profile_use":
                    res = set_active_profile(str(args_copy.get("profile_id") or ""))
                elif act == "profile_delete":
                    res = delete_profile(str(args_copy.get("profile_id") or ""))
                elif act == "profile_export":
                    res = export_profile_bundle()
                elif act == "profile_preview_import":
                    res = preview_profile_bundle(args_copy.get("bundle") or {})
                elif act == "profile_import":
                    res = import_profile_bundle(
                        args_copy.get("bundle") or {},
                        confirm_base_url_changes=bool(args_copy.get("confirm_base_url_changes", False)),
                    )
                elif act == "profile_rollback":
                    res = rollback_profile_snapshot(str(args_copy.get("snapshot_id") or ""))
                elif act == "key_create":
                    res = create_virtual_key(
                        name=str(args_copy.get("name") or ""),
                        member_label=str(args_copy.get("member_label") or ""),
                        profile_id=str(args_copy.get("profile_id") or "") or None,
                        allowed_models=args_copy.get("allowed_models") or [],
                        rpm_limit=int(args_copy.get("rpm_limit") or 60),
                        quota_limit_tokens=int(args_copy.get("quota_limit_tokens") if args_copy.get("quota_limit_tokens") is not None else -1),
                        quota_limit_usd=args_copy.get("quota_limit_usd"),
                        expires_days=int(args_copy.get("expires_days") if args_copy.get("expires_days") is not None else 30),
                    )
                    plaintext_key = res.pop("plaintext_key", None)
                elif act == "key_revoke":
                    res = revoke_virtual_key(str(args_copy.get("key_id") or ""))
                else:
                    raise ValueError(f"Unknown identity action: {act}")
                out = redact_obj({**res, "identity": get_identity_summary(), "snapshots": list_profile_snapshots()})
                if plaintext_key:
                    out["plaintext_key"] = plaintext_key
                # Bypass outer ok() redaction ONLY for the one-time plaintext_key reveal on key_create
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"identity {act}: {'ok' if out.get('ok') else 'error'}"}],
                        "structuredContent": out,
                        "isError": not bool(out.get("ok", True)),
                    },
                }

            if name == "dual_ai_app_import_antigravity_history":
                imp = redact_obj(import_antigravity_history())
                stats = redact_obj(get_usage_summary())
                alink = redact_obj(get_antigravity_usage_status())
                clink = redact_obj(get_codex_linkage_status())
                _invalidate_runtime_cache()
                return ok(
                    {
                        "content": [{"type": "text", "text": f"imported {imp.get('events_inserted', 0)} antigravity events"}],
                        "structuredContent": {
                            "ok": True,
                            "import_result": imp,
                            "usage": stats,
                            "antigravity_linkage": alink,
                            "codex_linkage": clink,
                        },
                        "isError": False,
                    }
                )

            return err(-32601, f"Unknown tool: {name}")
        except (ValueError, SecurityError) as exc:
            msg_text = redact_secrets(str(exc))
            return ok(
                {
                    "content": [{"type": "text", "text": f"Error: {msg_text}"}],
                    "structuredContent": {"ok": False, "error": msg_text},
                    "isError": True,
                }
            )
        except Exception as exc:
            msg_text = redact_secrets(str(exc))
            return ok(
                {
                    "content": [{"type": "text", "text": f"Error: {msg_text}"}],
                    "structuredContent": {"ok": False, "error": msg_text},
                    "isError": True,
                }
            )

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


def _write_message(stream, payload: dict[str, Any], *, framed: bool, lock: threading.Lock | None = None) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    frame = (f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw) if framed else (raw + b"\n")
    if lock is not None:
        with lock:
            stream.write(frame)
            stream.flush()
    else:
        stream.write(frame)
        stream.flush()


def _is_fast_lane(msg: Any) -> bool:
    if not isinstance(msg, dict):
        return True
    method = str(msg.get("method") or "")
    if method in _FAST_METHODS:
        return True
    if method == "tools/call":
        params = msg.get("params") or {}
        if isinstance(params, dict):
            tname = str(params.get("name") or "")
            if tname == "dual_ai_app_snapshot":
                targs = params.get("arguments") or {}
                if isinstance(targs, dict) and bool(targs.get("refresh_status")):
                    return False
                return True
            if tname in _FAST_APP_TOOLS:
                return True
    return False


def serve_mcp_stdio() -> bool:
    """Run concurrent multi-lane stdio MCP loop so slow model runs never block live snapshot polling.

    Returns True if wedged background threads remained after the bounded shutdown grace window.
    """
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    write_lock = threading.Lock()
    session_state: dict[str, Any] = {"protocol_version": DEFAULT_MCP_VERSION}
    fast_pool = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="McpFast")
    slow_pool = concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="McpSlow")
    pending_lock = threading.Lock()
    pending_futures: set[concurrent.futures.Future] = set()
    stdout_broken = False

    def _dispatch_one(msg: Any, framed: bool) -> None:
        nonlocal stdout_broken
        try:
            resp = handle_mcp_request(msg, session=session_state)
        except Exception as exc:
            sys.stderr.write(f"[dual-ai-mcp] handler error: {redact_secrets(str(exc))}\n")
            sys.stderr.flush()
            req_id = msg.get("id") if isinstance(msg, dict) else None
            resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": "Internal error"}}
        if resp is not None:
            try:
                _write_message(stdout, resp, framed=framed, lock=write_lock)
            except (BrokenPipeError, ValueError, OSError):
                stdout_broken = True

    had_stuck_workers = False
    try:
        while True:
            framed = False
            try:
                msg, framed = _read_message(stdin)
            except Exception as exc:
                sys.stderr.write(f"[dual-ai-mcp] framing error: {redact_secrets(str(exc))}\n")
                sys.stderr.flush()
                try:
                    _write_message(
                        stdout,
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                        framed=framed,
                        lock=write_lock,
                    )
                except (BrokenPipeError, ValueError, OSError):
                    stdout_broken = True
                    break
                continue
            if msg is None:
                break
            if msg == {}:
                continue
            # Handle initialize synchronously so protocol_version is negotiated before any queued calls
            if isinstance(msg, dict) and msg.get("method") in ("initialize", "notifications/initialized"):
                _dispatch_one(msg, framed)
                if (
                    msg.get("method") == "initialize"
                    and os.environ.get("ANTIGRAVITY_LS_ADDRESS")
                    and os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
                    and not os.environ.get("PYTEST_CURRENT_TEST")
                ):
                    def _sync_titles_bg() -> None:
                        try:
                            from dual_ai.hooks import sync_antigravity_titles

                            sync_antigravity_titles(force=False)
                        except Exception:
                            pass

                    threading.Thread(target=_sync_titles_bg, name="McpTitleSync", daemon=True).start()
                continue
            pool = fast_pool if _is_fast_lane(msg) else slow_pool
            fut = pool.submit(_dispatch_one, msg, framed)
            with pending_lock:
                pending_futures.add(fut)
            fut.add_done_callback(lambda f: pending_futures.discard(f))
    finally:
        # Bounded drain on clean stdin EOF so piped requests complete without leaking threads
        # or hanging indefinitely if an upstream subprocess is wedged after client disconnect.
        if not stdout_broken:
            with pending_lock:
                inflight = list(pending_futures)
            if inflight:
                _, still_running = concurrent.futures.wait(inflight, timeout=5.0)
                if still_running:
                    had_stuck_workers = True
        else:
            with pending_lock:
                if pending_futures:
                    had_stuck_workers = True
        fast_pool.shutdown(wait=False, cancel_futures=True)
        slow_pool.shutdown(wait=False, cancel_futures=True)
    return had_stuck_workers


if __name__ == "__main__":
    stuck = serve_mcp_stdio()
    if stuck:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(0)
