"""Unified CLI entrypoint for Dual AI Swarm (backwards-compatible with consult.py)."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sys
from typing import Any

from dual_ai import __version__
from dual_ai.antigravity_watcher import get_antigravity_usage_status, import_antigravity_history
from dual_ai.codex_watcher import get_codex_linkage_status, import_codex_history
from dual_ai.config import (
    bind_http_provider,
    build_config_from_preset,
    load_config,
    save_config,
)
from dual_ai.discovery import ALIAS_FAMILY
from dual_ai.events import emit_session_event
from dual_ai.installer import ALL_TARGETS, bootstrap_environment, install_hosts, uninstall_hosts
from dual_ai.orchestrator import DualAIOrchestrator
from dual_ai.provider_store import (
    delete_provider,
    discover_local_providers,
    list_presets,
    list_providers_public,
    probe_provider,
    toggle_provider,
    upsert_provider,
)
from dual_ai.router import ROUTES
from dual_ai.security import SecurityError, redact_obj, redact_secrets
from dual_ai.types import EFFORT_LEVELS
from dual_ai.usage_store import get_usage_summary, reset_usage


KNOWN_ALIASES = (*sorted(ALIAS_FAMILY.keys()), "codex")
WORKFLOW_MODES = ("auto", "status", "debate", "swarm", *ROUTES.keys())
MANAGEMENT_COMMANDS = ("init", "bind", "provider", "emit", "hud", "gateway", "hook", "update", "upgrade", "install", "uninstall", "bootstrap", "blackboard", "mcp", "models", "usage", "codex", "antigravity", "goal", "memory", "profile", "key")


def _ensure_utf8_stdio() -> None:
    """Force UTF-8 stdin/stdout/stderr so Windows CP936/GBK pipes never corrupt Chinese JSON."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _print_json(data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False)
    buf = getattr(sys.stdout, "buffer", None)
    enc = (getattr(sys.stdout, "encoding", "") or "").lower().replace("_", "-")
    if buf is not None and "utf-8" not in enc and enc != "utf8":
        buf.write((text + "\n").encode("utf-8"))
        buf.flush()
        return
    print(text)


def _handle_init(argv: list[str]) -> int:
    try:
        parser = argparse.ArgumentParser(prog="dual-ai init", description="初始化 Dual AI Swarm 配置文件。")
        parser.add_argument(
            "--preset",
            choices=("auto", "cli", "openai-relay", "anthropic-relay", "ollama"),
            default="auto",
            help="快速预设（auto 自动检测本机 CLI 与 API Key）",
        )
        parser.add_argument("--provider-id", default="", help="自定义渠道 ID")
        parser.add_argument("--base-url", default="", help="中转站 / 本地服务地址（HTTPS 或 127.0.0.1）")
        parser.add_argument("--api-key-env", default="", help="API Key 环境变量名（不存明文密钥）")
        parser.add_argument("--wire-api", choices=("chat_completions", "responses", "messages"), default="")
        parser.add_argument("--default-model", default="", help="兜底默认模型（可选，默认自动发现）")
        parser.add_argument("--overlay", choices=("auto", "pywebview", "app_window", "browser", "off"), default="auto")
        opts = parser.parse_args(argv)

        cfg = build_config_from_preset(
            opts.preset,
            base_url=opts.base_url,
            api_key_env=opts.api_key_env,
            default_model=opts.default_model,
            provider_id=opts.provider_id,
            wire_api=opts.wire_api,
        )
        cfg["hud"]["overlay_mode"] = opts.overlay
        bound: dict[str, str] = {}
        for prov in cfg["providers"]:
            if prov.base_url:
                bound[prov.id] = bind_http_provider(prov)[:12]
        saved_path = save_config(cfg)
        _print_json(
            {
                "ok": True,
                "config_path": str(saved_path),
                "preset": opts.preset,
                "providers": [p.id for p in cfg["providers"]],
                "bound_fingerprints": bound,
                "hud": cfg["hud"],
            }
        )
        return 0
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_bind(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="dual-ai bind", description="为配置中的 HTTP 中转站渠道写入安全指纹绑定。")
    parser.add_argument("provider_id", nargs="?", default="", help="渠道 ID（留空则绑定全部配置了 base_url 的 HTTP 渠道）")
    opts = parser.parse_args(argv)
    cfg = load_config()
    bound: dict[str, str] = {}
    for prov in cfg.get("providers") or []:
        if opts.provider_id and prov.id != opts.provider_id:
            continue
        if prov.base_url:
            bound[prov.id] = bind_http_provider(prov)[:12]
    if opts.provider_id and opts.provider_id not in bound:
        _print_json({"ok": False, "error": f"未找到可绑定的 HTTP 渠道：{opts.provider_id}"})
        return 1
    _print_json({"ok": True, "bound_fingerprints": bound})
    return 0


def _handle_provider(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="dual-ai provider", description="安全管理渠道配置、秘钥库与连通性探测。")
    parser.add_argument("action", choices=("presets", "list", "discover", "upsert", "toggle", "delete", "test"))
    parser.add_argument("provider_id", nargs="?", default="")
    parser.add_argument("--import-missing", action="store_true", help="自动导入新发现的本机 CLI/本地服务")
    parser.add_argument("--enabled", choices=("true", "false"), default="true")
    opts = parser.parse_args(argv)
    try:
        if opts.action == "presets":
            _print_json(redact_obj(list_presets()))
            return 0
        if opts.action == "list":
            _print_json(redact_obj(list_providers_public()))
            return 0
        if opts.action == "discover":
            res = discover_local_providers(import_missing=opts.import_missing)
            _print_json(redact_obj(res))
            return 0
        if opts.action == "toggle":
            res = toggle_provider(opts.provider_id, opts.enabled == "true")
            _print_json(redact_obj(res))
            return 0
        if opts.action == "delete":
            res = delete_provider(opts.provider_id)
            _print_json(redact_obj(res))
            return 0
        raw_stdin = sys.stdin.read().lstrip("\ufeff").strip()
        payload = json.loads(raw_stdin) if raw_stdin else {}
        if not isinstance(payload, dict):
            raise ValueError("stdin 需要 JSON 对象。")
        if opts.action == "upsert":
            res = upsert_provider(payload)
            _print_json(redact_obj(res))
            return 0
        if opts.action == "test":
            res = probe_provider(payload)
            _print_json(redact_obj(res))
            return 0 if res.get("ok") else 2
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1
    return 1


def _handle_emit(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="dual-ai emit", description="即时向星图发送负责人阶段/节点实时遥测事件（<5ms）。")
    parser.add_argument("action", choices=("start", "phase", "worker_start", "worker_done", "worker_fail", "complete", "error"))
    parser.add_argument("--run-id", default="", help="沿用 action=start 返回的 run_id")
    parser.add_argument("--brief", default="", help="任务标题/摘要")
    parser.add_argument("--phase", default="", help="阶段（plan|route|review|verify）")
    parser.add_argument("--node", default="", help="节点别名（hub|codex|gemini-neon|gemini-carbon|gemini-hydrogen|claude-opus|claude-sonnet）")
    parser.add_argument("--model", default="", help="模型名称")
    parser.add_argument("--effort", default="", help="思考强度")
    parser.add_argument("--summary", default="", help="实时状态播报")
    parser.add_argument("--file", action="append", default=[], help="关联文件路径（可重复）")
    parser.add_argument("--response", default="", help="节点产出摘要")
    parser.add_argument("--duration-ms", type=int, default=0)
    parser.add_argument("--leader", default="cli")
    parser.add_argument("--mode", default="swarm")
    opts = parser.parse_args(argv)
    try:
        res = emit_session_event(
            opts.action,
            run_id=opts.run_id or None,
            brief=opts.brief,
            phase=opts.phase,
            node=opts.node,
            model=opts.model,
            effort=opts.effort,
            summary=opts.summary,
            files=opts.file,
            response=opts.response,
            duration_ms=opts.duration_ms,
            leader=opts.leader,
            mode=opts.mode,
            hud_config=load_config().get("hud"),
            emit_hud=True,
            wake_hud=False,
        )
        _print_json(redact_obj(res))
        return 0
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_hud(argv: list[str]) -> int:
    from dual_ai.hud.overlay import main as hud_main

    hud_main(argv)
    return 0


def _handle_hook(argv: list[str]) -> int:
    from dual_ai.hooks import run_hook_cli

    parser = argparse.ArgumentParser(prog="dual-ai hook", description="Antigravity / Gemini CLI 零 Token 生命周期 Hook 处理器。")
    parser.add_argument("--host", default="antigravity", choices=("antigravity", "gemini-cli"))
    opts = parser.parse_args(argv)
    return run_hook_cli(host=opts.host)


def _handle_gateway(argv: list[str]) -> int:
    from dual_ai.config import DEFAULT_GATEWAY_PORT
    from dual_ai.gateway import (
        DualAIGatewayServer,
        apply_runtime_settings,
        run_gateway_action,
    )

    parser = argparse.ArgumentParser(prog="dual-ai gateway", description="三协议本地代理网关管理 (OpenAI / Gemini / Anthropic)。")
    parser.add_argument(
        "action",
        nargs="?",
        default="serve",
        choices=("serve", "status", "start", "ensure", "stop", "restart", "save-settings", "generate-token", "get-token", "install-hooks"),
    )
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--quiet", action="store_true")
    opts = parser.parse_args(argv)

    try:
        if opts.action == "serve":
            cfg = load_config()
            gw_cfg = cfg.get("gateway") or {}
            port = opts.port if opts.port > 0 else int(gw_cfg.get("port") or DEFAULT_GATEWAY_PORT)
            host = (opts.host or "").strip() or str(gw_cfg.get("host") or "127.0.0.1")
            srv = DualAIGatewayServer(host=host, port=port)
            if not opts.quiet:
                print(
                    f"Dual AI Swarm 本地代理网关已启动：http://{srv.host}:{srv.port}\n"
                    f"  OpenAI   : http://{srv.host}:{srv.port}/v1\n"
                    f"  Gemini   : http://{srv.host}:{srv.port}/v1beta\n"
                    f"  Anthropic: http://{srv.host}:{srv.port}",
                    file=sys.stderr,
                    flush=True,
                )
            srv.start(background=False)
            return 0
        if opts.action == "save-settings":
            raw = sys.stdin.read().lstrip("\ufeff")
            payload = json.loads(raw) if raw.strip() else {}
            if not isinstance(payload, dict):
                _print_json({"ok": False, "error": "save-settings 需要 JSON 对象作为输入。"})
                return 2
            res = apply_runtime_settings(payload)
            _print_json(res)
            return 0 if res.get("ok") else 1
        action_map = {
            "generate-token": "generate_token",
            "get-token": "get_token",
            "install-hooks": "install_hooks",
        }
        res = run_gateway_action(action_map.get(opts.action, opts.action))
        _print_json(res)
        return 0 if res.get("ok") else 1
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_upgrade(argv: list[str], *, default_apply: bool = False) -> int:
    from dual_ai.updater import (
        check_for_updates,
        download_desktop_update,
        perform_engine_upgrade,
        perform_full_upgrade,
        sync_local_components,
    )

    prog_name = "dual-ai upgrade" if default_apply else "dual-ai update"
    parser = argparse.ArgumentParser(prog=prog_name, description="检查 GitHub Releases 新版本并安全升级（SHA-256 校验）。")
    action_grp = parser.add_mutually_exclusive_group()
    action_grp.add_argument("--check", action="store_true", help="仅检查最新版本号、组件漂移与更新日志，不执行升级")
    action_grp.add_argument("--apply", action="store_true", help="执行引擎与插件一键升级")
    action_grp.add_argument("--all", action="store_true", help="一站式升级全部过旧组件（引擎 + 插件 + 网关，并自动下载校验桌面端安装包）")
    action_grp.add_argument("--sync-local", action="store_true", help="独立同步已安装的宿主插件并核验热重启本地网关（不执行 git pull）")
    action_grp.add_argument("--download-desktop", action="store_true", help="流式下载并 SHA-256 校验匹配的桌面端安装包到私有更新目录")
    parser.add_argument("--force", action="store_true", help="跳过本地 ETag/TTL 缓存强制向 GitHub 检查最新 Release")
    parser.add_argument("--desktop-version", default="", help="由桌面端传入的当前运行版本号，用于精确组件漂移检测")
    parser.add_argument("--desktop-flavor", default="", help="由桌面端传入的当前安装形态（nsis/msi/portable/dmg/appimage/deb）")
    parser.add_argument("--download-dir", default="", help="可选覆盖桌面端安装包下载目录（默认 ~/.dual-ai/updates）")
    parser.add_argument("--json", action="store_true", help="输出 JSON（默认已为 JSON）")
    opts = parser.parse_args(argv)
    try:
        if opts.all:
            dest = Path(opts.download_dir).expanduser() if str(opts.download_dir or "").strip() else None
            res = perform_full_upgrade(
                desktop_version=str(opts.desktop_version or ""),
                desktop_flavor=str(opts.desktop_flavor or ""),
                dest_dir=dest,
            )
            _print_json(redact_obj(res))
            return 0 if res.get("ok") else 1
        if opts.sync_local:
            res = sync_local_components()
            _print_json(redact_obj(res))
            return 0 if res.get("ok") else 1
        if opts.download_desktop:
            dest = Path(opts.download_dir).expanduser() if str(opts.download_dir or "").strip() else None
            res = download_desktop_update(
                dest_dir=dest,
                desktop_flavor=str(opts.desktop_flavor or ""),
                desktop_version=str(opts.desktop_version or ""),
            )
            _print_json(redact_obj(res))
            return 0 if res.get("ok") else 1
        do_apply = opts.apply or (default_apply and not opts.check)
        if not do_apply:
            res = check_for_updates(
                desktop_version=str(opts.desktop_version or ""),
                desktop_flavor=str(opts.desktop_flavor or ""),
                force=bool(opts.force),
            )
            _print_json(redact_obj(res))
            return 0 if res.get("ok") else 1
        res = perform_engine_upgrade()
        _print_json(redact_obj(res))
        return 0 if res.get("ok") else 1
    except SecurityError as exc:
        _print_json({"ok": False, "code": "INTEGRITY_ERROR", "error": redact_secrets(str(exc))})
        return 1
    except Exception as exc:
        _print_json({"ok": False, "code": "UPGRADE_ERROR", "error": redact_secrets(str(exc))})
        return 1


def _handle_install(argv: list[str]) -> int:
    try:
        parser = argparse.ArgumentParser(prog="dual-ai install", description="将 Dual AI 技能与双向 MCP 配置安全安装到各宿主工具。")
        parser.add_argument(
            "--targets",
            default=",".join(ALL_TARGETS),
            help=f"逗号分隔的安装目标（默认全部：{','.join(ALL_TARGETS)}）",
        )
        parser.add_argument("--dry-run", action="store_true", help="仅预览变更清单，不写入文件")
        parser.add_argument("--no-link-mcp", action="store_true", help="仅写入技能与插件文件，不向 Codex/Claude 注册 MCP")
        opts = parser.parse_args(argv)
        targets = [t.strip().lower() for t in opts.targets.split(",") if t.strip()]
        res = install_hosts(targets, dry_run=opts.dry_run, link_mcp=(False if opts.no_link_mcp else None))
        _print_json(res)
        return 0
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_bootstrap(argv: list[str]) -> int:
    try:
        parser = argparse.ArgumentParser(
            prog="dual-ai bootstrap",
            description="跨电脑免配置自举：自动发现本机可用渠道、安装全宿主技能与双向 MCP 并拉起本地代理网关。",
        )
        parser.add_argument("--force", action="store_true", help="忽略缓存指纹与退避窗口，强制重新自举全宿主")
        parser.add_argument("--no-gateway", action="store_true", help="不自动拉起本地代理网关")
        parser.add_argument("--no-link-mcp", action="store_true", help="不自动向 Codex/Claude 注册双向 MCP")
        opts = parser.parse_args(argv)
        res = bootstrap_environment(
            force=bool(opts.force),
            start_gateway=not bool(opts.no_gateway),
            link_mcp=not bool(opts.no_link_mcp),
        )
        _print_json(res)
        return 0 if res.get("ok") else 1
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_blackboard(argv: list[str]) -> int:
    try:
        from dual_ai.blackboard import clear_workspace_blackboard, inspect_workspace_blackboard
        from dual_ai.identity_store import get_active_profile

        parser = argparse.ArgumentParser(
            prog="dual-ai blackboard",
            description="查看或清空当前项目工作区的跨模型共享协作黑板。",
        )
        parser.add_argument("action", nargs="?", default="show", choices=("show", "clear"))
        parser.add_argument("--cwd", default="", help="目标工作区路径（默认当前目录）")
        parser.add_argument("--profile", default="", help="目标档案 ID（默认当前激活档案）")
        opts = parser.parse_args(argv)
        target_cwd = opts.cwd.strip() if opts.cwd.strip() else os.getcwd()
        eff_prof = opts.profile.strip()
        if not eff_prof:
            try:
                eff_prof = str((get_active_profile() or {}).get("id") or "local-default")
            except Exception:
                eff_prof = "local-default"
        if opts.action == "clear":
            res = clear_workspace_blackboard(cwd=target_cwd, profile_id=eff_prof)
            _print_json(res)
            return 0 if res.get("ok") else 1
        _print_json(inspect_workspace_blackboard(cwd=target_cwd, profile_id=eff_prof))
        return 0
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_uninstall(argv: list[str]) -> int:
    try:
        parser = argparse.ArgumentParser(prog="dual-ai uninstall", description="卸载或回滚 Dual AI 安装的宿主配置。")
        parser.add_argument("--no-rollback", action="store_true", help="仅删除安装文件，不恢复备份")
        opts = parser.parse_args(argv)
        res = uninstall_hosts(rollback=not opts.no_rollback)
        _print_json(res)
        return 0 if res.get("ok") else 1
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_models(argv: list[str]) -> int:
    try:
        parser = argparse.ArgumentParser(prog="dual-ai models", description="查看或同步多渠道模型注册表。")
        parser.add_argument("action", nargs="?", default="list", choices=("list", "sync"))
        parser.add_argument("--refresh", action="store_true", help="实时探测各渠道并刷新模型列表")
        parser.add_argument("--no-force", action="store_true", help="同步时允许复用近期缓存")
        parser.add_argument("--json", action="store_true", help="输出 JSON（默认已为 JSON）")
        opts = parser.parse_args(argv)
        if opts.action == "sync":
            from dual_ai.gateway import get_gateway_runtime_status

            force = not opts.no_force
            orch = DualAIOrchestrator(load_config())
            reg = orch.sync_models(force=force)
            _print_json({"ok": True, "registry": reg, "runtime": get_gateway_runtime_status()})
            return 0
        do_refresh = bool(opts.refresh)
        cfg = load_config()
        if do_refresh:
            orch = DualAIOrchestrator(cfg)
            report = orch.build_status_report(leader="cli")
            _print_json(
                {
                    "ok": True,
                    "provider_count": report["provider_count"],
                    "model_count": report["model_count"],
                    "providers": report["providers"],
                    "registry": report.get("registry"),
                    "notices": report["notices"],
                }
            )
            return 0
        from dual_ai.model_registry import build_registry_summary, load_registry

        reg_summary = build_registry_summary(cfg, registry=load_registry())
        provs = reg_summary.get("providers") or []
        enabled_provs = [p for p in provs if p.get("enabled", True)]
        _print_json(
            {
                "ok": True,
                "cached": True,
                "provider_count": len(enabled_provs),
                "model_count": int(reg_summary.get("total_models") or 0),
                "unique_model_count": int(reg_summary.get("unique_models") or 0),
                "providers": provs,
                "registry": reg_summary,
                "notices": [],
            }
        )
        return 0
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_usage(argv: list[str]) -> int:
    try:
        parser = argparse.ArgumentParser(prog="dual-ai usage", description="查看或重置 Token 用量统计。")
        parser.add_argument("action", nargs="?", default="stats", choices=("stats", "reset"))
        parser.add_argument("--source", default="all", choices=("all", "dual", "antigravity", "codex"))
        parser.add_argument("--year", type=int, default=None)
        parser.add_argument("--json", action="store_true", help="输出 JSON（默认已为 JSON）")
        opts = parser.parse_args(argv)
        if opts.action == "reset":
            stats = reset_usage()
            _print_json(
                {
                    "ok": True,
                    "usage": stats,
                    "codex_linkage": get_codex_linkage_status(),
                    "antigravity_linkage": get_antigravity_usage_status(),
                }
            )
            return 0
        stats = get_usage_summary(source_filter=opts.source, year=opts.year)
        _print_json(
            {
                "ok": True,
                "usage": stats,
                "codex_linkage": get_codex_linkage_status(),
                "antigravity_linkage": get_antigravity_usage_status(),
            }
        )
        return 0
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_codex(argv: list[str]) -> int:
    try:
        parser = argparse.ArgumentParser(prog="dual-ai codex", description="Codex CLI / Desktop 零侵入联动状态与历史日志导入。")
        parser.add_argument("action", nargs="?", default="status", choices=("status", "import-history"))
        parser.add_argument("--json", action="store_true", help="输出 JSON（默认已为 JSON）")
        opts = parser.parse_args(argv)
        if opts.action == "import-history":
            imp = import_codex_history()
            stats = get_usage_summary()
            _print_json(
                {
                    "ok": True,
                    "import_result": imp,
                    "usage": stats,
                    "codex_linkage": get_codex_linkage_status(),
                    "antigravity_linkage": get_antigravity_usage_status(),
                }
            )
            return 0
        _print_json({"ok": True, "codex_linkage": get_codex_linkage_status()})
        return 0
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_antigravity(argv: list[str]) -> int:
    try:
        parser = argparse.ArgumentParser(
            prog="dual-ai antigravity",
            description="Antigravity Gemini/Claude 对话 transcript 零侵入只读统计、历史导入与官方标题同步。",
        )
        parser.add_argument("action", nargs="?", default="status", choices=("status", "import-history", "sync-titles"))
        parser.add_argument("--json", action="store_true", help="输出 JSON（默认已为 JSON）")
        opts = parser.parse_args(argv)
        if opts.action == "sync-titles":
            from dual_ai.hooks import sync_antigravity_titles

            res = sync_antigravity_titles(force=True)
            _print_json(res)
            return 0 if res.get("ok") else 1
        if opts.action == "import-history":
            imp = import_antigravity_history()
            stats = get_usage_summary()
            _print_json(
                {
                    "ok": True,
                    "import_result": imp,
                    "usage": stats,
                    "antigravity_linkage": get_antigravity_usage_status(),
                    "codex_linkage": get_codex_linkage_status(),
                }
            )
            return 0
        _print_json({"ok": True, "antigravity_linkage": get_antigravity_usage_status()})
        return 0
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_goal(argv: list[str], *, default_leader: str = "cli") -> int:
    try:
        from dual_ai.experience_store import list_goal_runs
        from dual_ai.goal_engine import signal_goal_cancel

        parser = argparse.ArgumentParser(
            prog="dual-ai goal",
            description="Goal 目标驱动多模型闭环引擎（契约 -> 异构盲解 -> 跨家族对抗审查 -> 有界修正 -> HOST_EXEC 实测验证）。",
        )
        parser.add_argument("action", nargs="?", default="run", choices=("run", "draft", "verify", "status", "list", "cancel"))
        parser.add_argument("target_arg", nargs="?", default="", help="目标描述（run/draft）或 goal_id（verify/status/cancel）")
        parser.add_argument("--brief", default="", help="目标描述（等价于位置参数或 stdin）")
        parser.add_argument("--file", action="append", default=[], help="项目内只读参考文件")
        parser.add_argument("--criterion", default="", help="verify 绑定的验收项 ID（如 C2）")
        parser.add_argument("--command", default="", help="verify 执行的本机验证命令（HOST_EXEC）")
        parser.add_argument("--rounds", type=int, default=2, help="最大迭代轮数（1-4，默认 2）")
        parser.add_argument("--max-tokens", type=int, default=48000, help="硬 Token 预算上限")
        parser.add_argument("--solvers", type=int, default=2, help="首轮异构求解家族数（1-2，默认 2）")
        parser.add_argument("--current", default="", help="当前负责人别名（排除自审）")
        parser.add_argument("--leader", default=default_leader, help="调用入口标识")
        parser.add_argument("--yes", action="store_true", help="跳过低风险歧义确认（高风险仍强制确认）")
        parser.add_argument("--confirm-high-risk", action="store_true", help="显式确认高风险目标")
        parser.add_argument("--ask", action="store_true", help="强制先返回澄清契约")
        parser.add_argument("--dry-run", action="store_true", help="仅预演契约与路由，不发起外部调用")
        parser.add_argument("--no-hud", action="store_true", help="禁用星图实时推送")
        parser.add_argument("--run-id", default="", help="复用既有星图 run_id")
        opts = parser.parse_args(argv)

        if opts.action == "list":
            _print_json({"ok": True, "goals": list_goal_runs(limit=20)})
            return 0
        if opts.action == "cancel":
            gid = opts.target_arg.strip()
            if not gid:
                _print_json({"ok": False, "error": "请提供要取消的 goal_id"})
                return 2
            res = signal_goal_cancel(gid)
            _print_json(redact_obj(res))
            return 0 if res.get("ok") else 1

        cfg = load_config()
        orch = DualAIOrchestrator(cfg)
        if opts.action == "status":
            gid = opts.target_arg.strip()
            if not gid:
                _print_json({"ok": False, "error": "请提供要查询的 goal_id"})
                return 2
            res = orch.goal_status(gid, cwd=os.getcwd())
            _print_json(redact_obj(res))
            return 0 if res.get("ok") else 1
        if opts.action == "verify":
            if os.environ.get("DUAL_AI_HOST_EXEC") or os.environ.get("DUAL_AI_WORKER"):
                _print_json({"ok": False, "error": "安全隔离：禁止在协作者或 HOST_EXEC 子进程内嵌套执行 goal verify。"})
                return 1
            gid = opts.target_arg.strip()
            if not gid or not opts.criterion or not opts.command:
                _print_json({"ok": False, "error": "verify 需要提供 <goal_id> --criterion <C_ID> --command <CMD>"})
                return 2
            if opts.dry_run:
                _print_json(
                    redact_obj(
                        {
                            "ok": True,
                            "dry_run": True,
                            "goal_id": gid,
                            "criterion_id": opts.criterion,
                            "command": opts.command,
                            "cwd": os.getcwd(),
                            "message": "预演模式：未执行本机验证命令。",
                        }
                    )
                )
                return 0
            res = orch.goal_verify(gid, criterion_id=opts.criterion, command=opts.command, cwd=os.getcwd())
            _print_json(redact_obj(res))
            return 0 if res.get("ok") else 1

        brief = (opts.brief or opts.target_arg or "").strip()
        if not brief and not sys.stdin.isatty():
            brief = sys.stdin.read().strip()
        if not brief:
            _print_json({"ok": False, "error": "请提供目标描述（--brief、位置参数或 stdin）"})
            return 2

        if opts.action == "draft":
            res = orch.goal_draft(
                brief,
                files=opts.file,
                max_rounds=opts.rounds,
                max_tokens=opts.max_tokens,
                solvers=opts.solvers,
                yes=opts.yes,
                confirm_high_risk=opts.confirm_high_risk,
                force_ask=opts.ask,
            )
            _print_json(redact_obj(res))
            return 0

        res = orch.goal_run(
            brief,
            files=opts.file,
            leader=opts.leader,
            current=opts.current or None,
            max_rounds=opts.rounds,
            max_tokens=opts.max_tokens,
            solvers=opts.solvers,
            yes=opts.yes,
            confirm_high_risk=opts.confirm_high_risk,
            force_ask=opts.ask,
            dry_run=opts.dry_run,
            emit_hud=not opts.no_hud,
            run_id=opts.run_id or None,
            cwd=os.getcwd(),
        )
        _print_json(redact_obj(res))
        return 0 if res.get("ok") else 1
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_memory(argv: list[str]) -> int:
    try:
        from dual_ai.config import load_config
        from dual_ai.gateway import apply_runtime_settings
        from dual_ai.experience_store import (
            apply_habit_candidate,
            compute_workspace_scope,
            forget_user_method,
            get_evolution_stats,
            list_active_preferences,
            list_habit_inbox,
            list_lessons,
            mute_habit_candidate,
            pin_habit_progress,
            promote_lesson,
            purge_experience_store,
            record_everyday_verified_outcome,
            record_habit_signal,
            retire_lesson,
        )

        parser = argparse.ArgumentParser(
            prog="dual-ai memory",
            description="管理结构化经验记忆、习惯收件箱与两层作用域偏好（仅用户可信本地入口可修改）。",
        )
        parser.add_argument(
            "action",
            nargs="?",
            default="stats",
            choices=(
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
                "verify-run",
                "pause",
                "resume",
            ),
        )
        parser.add_argument("target_id", nargs="?", default="", help="条目 ID（lesson_id / method_id）")
        parser.add_argument("--status", default="", choices=("", "candidate", "active", "retired"))
        parser.add_argument("--contradict", action="store_true", help="停用时同时记录反证计数")
        parser.add_argument("--global", dest="to_global", action="store_true", help="显式提升至全局偏好")
        parser.add_argument("--task-class", default="auto", help="任务类型（record_override/record_ignore/verify-run）")
        parser.add_argument("--model", default="", help="目标模型/别名（record_override/record_ignore/verify-run）")
        parser.add_argument("--effort", default="", help="思考强度（record_override）")
        parser.add_argument("--scope", default="", help="作用域键（ws:... 或 global）")
        parser.add_argument("--cmd", default="", help="本机实测验收命令（verify-run，如 pytest -q）")
        parser.add_argument("--run-id", default="", help="关联的日常运行 ID（verify-run，留空自动匹配最近协作）")
        parser.add_argument("--role", default="solver", choices=("solver", "reviewer"), help="归因角色（verify-run）")
        parser.add_argument("--timeout", type=int, default=120, help="本机验收命令超时时间（秒）")
        opts = parser.parse_args(argv)

        if opts.action == "stats":
            _print_json({"ok": True, "evolution": redact_obj(get_evolution_stats())})
            return 0
        if opts.action == "list":
            _print_json({"ok": True, "lessons": redact_obj(list_lessons(status=opts.status or None, limit=50))})
            return 0
        if opts.action == "inbox":
            _print_json({"ok": True, "habit_inbox": redact_obj(list_habit_inbox())})
            return 0
        if opts.action == "prefs":
            _print_json({"ok": True, "active_preferences": redact_obj(list_active_preferences())})
            return 0

        # Privilege separation: ALL mutating memory/habit actions blocked inside worker or HOST_EXEC context
        if os.environ.get("DUAL_AI_WORKER") or os.environ.get("DUAL_AI_HOST_EXEC"):
            _print_json(
                {
                    "ok": False,
                    "error": "安全隔离：禁止在协作者（DUAL_AI_WORKER）或 HOST_EXEC 验证子进程中修改经验库或习惯偏好。",
                }
            )
            return 1

        if opts.action == "promote":
            if not opts.target_id:
                _print_json({"ok": False, "error": "请提供 lesson_id"})
                return 2
            res = promote_lesson(opts.target_id)
            _print_json(redact_obj({**res, "evolution": get_evolution_stats()}))
            return 0 if res.get("ok") else 1
        if opts.action == "retire":
            if not opts.target_id:
                _print_json({"ok": False, "error": "请提供 lesson_id"})
                return 2
            res = retire_lesson(opts.target_id, contradict=opts.contradict)
            _print_json(redact_obj({**res, "evolution": get_evolution_stats()}))
            return 0 if res.get("ok") else 1
        if opts.action == "purge":
            res = purge_experience_store()
            _print_json(redact_obj({**res, "evolution": get_evolution_stats()}))
            return 0 if res.get("ok") else 1
        if opts.action in ("apply_pref", "apply_pref_global"):
            if not opts.target_id:
                _print_json({"ok": False, "error": "请提供 method_id"})
                return 2
            t_scope = "global" if (opts.action == "apply_pref_global" or opts.to_global) else "workspace"
            res = apply_habit_candidate(opts.target_id, target_scope=t_scope)
            _print_json(redact_obj({**res, "evolution": get_evolution_stats()}))
            return 0 if res.get("ok") else 1
        if opts.action in ("pin_pref", "pin_pref_global"):
            if not opts.target_id:
                _print_json({"ok": False, "error": "请提供 progress_id"})
                return 2
            t_scope = "global" if (opts.action == "pin_pref_global" or opts.to_global) else "workspace"
            res = pin_habit_progress(opts.target_id, target_scope=t_scope)
            _print_json(redact_obj({**res, "evolution": get_evolution_stats()}))
            return 0 if res.get("ok") else 1
        if opts.action == "mute_pref":
            if not opts.target_id:
                _print_json({"ok": False, "error": "请提供 method_id"})
                return 2
            res = mute_habit_candidate(opts.target_id, mute_days=30)
            _print_json(redact_obj({**res, "evolution": get_evolution_stats()}))
            return 0 if res.get("ok") else 1
        if opts.action == "forget_pref":
            if not opts.target_id:
                _print_json({"ok": False, "error": "请提供 method_id"})
                return 2
            res = forget_user_method(opts.target_id)
            _print_json(redact_obj({**res, "evolution": get_evolution_stats()}))
            return 0 if res.get("ok") else 1
        if opts.action in ("record_override", "record_ignore"):
            cfg = load_config()
            paused = bool((cfg.get("routing") or {}).get("learning_paused", False))
            sk = opts.scope.strip() or compute_workspace_scope(os.getcwd())
            sig_type = "manual_override" if opts.action == "record_override" else "explicit_reject"
            mdl = opts.model.strip() or opts.target_id.strip()
            res = record_habit_signal(
                scope_key=sk,
                task_class=opts.task_class,
                signal_type=sig_type,
                chosen_model=mdl,
                chosen_effort=opts.effort.strip(),
                paused=paused,
            )
            _print_json(redact_obj({**res, "evolution": get_evolution_stats()}))
            return 0 if res.get("ok") else 1
        if opts.action == "verify-run":
            cmd_str = str(opts.cmd or "").strip()
            if not cmd_str:
                _print_json({"ok": False, "error": "请通过 --cmd 提供本机验收命令（例如 --cmd \"pytest -q\"）。"})
                return 2
            mdl = str(opts.model or "").strip()
            tc = str(opts.task_class or "auto").strip()
            rid = str(opts.run_id or "").strip()
            # Auto-fill from matching / latest completed /dual-ai run without cross-run model contamination
            if not mdl or not rid:
                try:
                    from dual_ai.events import list_run_history, load_run_events

                    if rid:
                        for ev in reversed(load_run_events(rid)):
                            m_ev = str(ev.get("model") or "").strip()
                            if m_ev:
                                mdl = m_ev
                                break
                        if tc == "auto":
                            for h in list_run_history(limit=20):
                                if str(h.get("run_id") or "") == rid and h.get("mode"):
                                    tc = str(h.get("mode") or "auto")
                                    break
                    else:
                        for h in list_run_history(limit=12):
                            if str(h.get("source") or "") != "dual":
                                continue
                            if str(h.get("status") or "") not in ("completed", "done", "error", ""):
                                continue
                            cand_rid = str(h.get("run_id") or "")
                            if not cand_rid:
                                continue
                            cand_mdl = ""
                            for ev in reversed(load_run_events(cand_rid)):
                                m_ev = str(ev.get("model") or "").strip()
                                if m_ev:
                                    cand_mdl = m_ev
                                    break
                            if not mdl and not cand_mdl:
                                continue
                            rid = cand_rid
                            if not mdl:
                                mdl = cand_mdl
                            if tc == "auto" and h.get("mode"):
                                tc = str(h.get("mode") or "auto")
                            break
                except Exception:
                    pass
            if not mdl:
                _print_json({"ok": False, "error": "未能自动识别最近协作模型，请通过 --model 显式指定模型名。"})
                return 2
            import subprocess as _sp

            host_env = dict(os.environ)
            host_env["DUAL_AI_HOST_EXEC"] = "1"
            try:
                proc = _sp.run(
                    cmd_str,
                    shell=True,
                    cwd=os.getcwd(),
                    env=host_env,
                    stdin=_sp.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=max(5, int(opts.timeout or 120)),
                )
                rc = int(proc.returncode)
                passed = rc == 0
                tail_out = redact_secrets(((proc.stdout or "") + "\n" + (proc.stderr or "")).strip())[-300:]
            except _sp.TimeoutExpired:
                rc = 124
                passed = False
                tail_out = "验收命令执行超时。"
            sk = opts.scope.strip() or compute_workspace_scope(os.getcwd())
            res = record_everyday_verified_outcome(
                model=mdl,
                task_class=tc,
                passed=passed,
                role=opts.role,
                scope_key=sk,
                run_id=rid,
                verify_cmd=cmd_str,
                exit_code=rc,
            )
            recorded_ok = bool(res.get("ok"))
            out_payload = {
                **res,
                "ok": bool(passed and recorded_ok),
                "passed": passed,
                "recorded": recorded_ok,
                "exit_code": rc,
                "output_tail": tail_out,
                "evolution": get_evolution_stats(),
            }
            _print_json(redact_obj(out_payload))
            if rc == 124:
                return 124
            return 0 if (passed and recorded_ok) else 1
        if opts.action in ("pause", "resume"):
            new_paused = opts.action == "pause"
            save_res = apply_runtime_settings({"routing": {"learning_paused": new_paused}})
            if isinstance(save_res, dict) and not save_res.get("ok", True):
                _print_json(
                    {
                        "ok": False,
                        "error": redact_secrets(str(save_res.get("error") or "保存习惯学习开关失败")),
                        "evolution": redact_obj(get_evolution_stats()),
                    }
                )
                return 1
            _print_json({"ok": True, "learning_paused": new_paused, "evolution": redact_obj(get_evolution_stats())})
            return 0
        return 1
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_profile(argv: list[str]) -> int:
    try:
        from dual_ai.identity_store import (
            create_profile,
            delete_profile,
            get_active_profile,
            get_identity_summary,
            list_profiles,
            set_active_profile,
        )
        from dual_ai.profile_bundle import (
            export_profile_bundle,
            import_profile_bundle,
            list_profile_snapshots,
            preview_profile_bundle,
            rollback_profile_snapshot,
        )

        parser = argparse.ArgumentParser(
            prog="dual-ai profile",
            description="管理本地用户档案与安全脱敏跨设备配置包（零第三方加密，绝不导出明文密钥）。",
        )
        parser.add_argument(
            "action",
            nargs="?",
            default="summary",
            choices=("summary", "list", "active", "create", "use", "delete", "export", "preview-import", "import", "snapshots", "rollback"),
        )
        parser.add_argument("target", nargs="?", default="", help="profile_id / 文件路径 / snapshot_id")
        parser.add_argument("--name", default="")
        parser.add_argument("--role", default="personal", choices=("personal", "work", "embedded", "research", "custom"))
        parser.add_argument("--color", default="#0A84FF")
        parser.add_argument("--policy", default="balanced", choices=("eco", "balanced", "quality"))
        parser.add_argument("--effort", default="")
        parser.add_argument("--hint", default="")
        parser.add_argument("--budget-usd", type=float, default=None)
        parser.add_argument("--token-limit", type=int, default=-1)
        parser.add_argument("--confirm-base-url", action="store_true", help="显式确认导入包中的渠道 base_url 变更")
        parser.add_argument("--bundle-json", default="", help="内联 JSON 字符串（供桌面端调用）")
        opts = parser.parse_args(argv)

        if opts.action == "summary":
            _print_json(redact_obj({**get_identity_summary(), "snapshots": list_profile_snapshots()}))
            return 0
        if opts.action == "list":
            _print_json(redact_obj({"ok": True, "profiles": list_profiles()}))
            return 0
        if opts.action == "active":
            _print_json(redact_obj({"ok": True, "profile": get_active_profile()}))
            return 0
        if opts.action == "snapshots":
            _print_json(redact_obj({"ok": True, "snapshots": list_profile_snapshots()}))
            return 0
        if opts.action == "export":
            if opts.target and (os.environ.get("DUAL_AI_WORKER") or os.environ.get("DUAL_AI_HOST_EXEC")):
                _print_json({"ok": False, "error": "安全隔离：禁止在协作者或 HOST_EXEC 子进程中将配置包写入磁盘文件。"})
                return 1
            res = export_profile_bundle()
            if opts.target:
                out_p = Path(opts.target).expanduser().resolve()
                out_p.parent.mkdir(parents=True, exist_ok=True)
                tmp_p = out_p.with_name(f".{out_p.name}.{os.getpid()}.tmp")
                try:
                    tmp_p.write_text(json.dumps(res["bundle"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    tmp_p.replace(out_p)
                except Exception:
                    tmp_p.unlink(missing_ok=True)
                    raise
                _print_json(redact_obj({"ok": True, "written_path": str(out_p), "bundle": res["bundle"]}))
            else:
                _print_json(redact_obj(res))
            return 0

        if os.environ.get("DUAL_AI_WORKER") or os.environ.get("DUAL_AI_HOST_EXEC"):
            _print_json({"ok": False, "error": "安全隔离：禁止在协作者或 HOST_EXEC 子进程中修改用户档案或导入配置包。"})
            return 1

        if opts.action == "create":
            if opts.budget_usd is not None and (not math.isfinite(opts.budget_usd) or opts.budget_usd < 0):
                _print_json({"ok": False, "error": "monthly_budget_usd 必须为非负有限数值。"})
                return 2
            res = create_profile(
                name=opts.name or opts.target,
                role_preset=opts.role,
                color=opts.color,
                routing_policy=opts.policy,
                default_effort=opts.effort,
                persona_hint=opts.hint,
                monthly_budget_usd=opts.budget_usd,
                monthly_token_limit=opts.token_limit,
            )
            _print_json(redact_obj({**res, "identity": get_identity_summary(), "snapshots": list_profile_snapshots()}))
            return 0 if res.get("ok") else 1
        if opts.action == "use":
            res = set_active_profile(opts.target)
            _print_json(redact_obj({**res, "identity": get_identity_summary()}))
            return 0 if res.get("ok") else 1
        if opts.action == "delete":
            res = delete_profile(opts.target)
            _print_json(redact_obj({**res, "identity": get_identity_summary()}))
            return 0 if res.get("ok") else 1
        if opts.action in ("preview-import", "import"):
            raw_json = opts.bundle_json.lstrip("\ufeff").strip()
            if not raw_json and opts.target:
                raw_json = Path(opts.target).expanduser().read_text(encoding="utf-8-sig").strip()
            elif not raw_json and not sys.stdin.isatty():
                raw_json = sys.stdin.read().lstrip("\ufeff").strip()
            if not raw_json:
                _print_json({"ok": False, "error": "请提供配置包 JSON 文件路径或 --bundle-json。"})
                return 2
            parsed = json.loads(raw_json)
            if opts.action == "preview-import":
                _print_json(redact_obj(preview_profile_bundle(parsed)))
                return 0
            res = import_profile_bundle(parsed, confirm_base_url_changes=bool(opts.confirm_base_url))
            _print_json(redact_obj({**res, "identity": get_identity_summary(), "snapshots": list_profile_snapshots()}))
            return 2 if res.get("requires_base_url_confirm") else (0 if res.get("ok") else 1)
        if opts.action == "rollback":
            res = rollback_profile_snapshot(opts.target)
            _print_json(redact_obj({**res, "identity": get_identity_summary(), "snapshots": list_profile_snapshots()}))
            return 0 if res.get("ok") else 1
        return 1
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def _handle_key(argv: list[str]) -> int:
    try:
        from dual_ai.identity_store import (
            create_virtual_key,
            get_identity_summary,
            list_audit_logs,
            list_virtual_keys,
            revoke_virtual_key,
            verify_audit_chain,
        )

        parser = argparse.ArgumentParser(
            prog="dual-ai key",
            description="管理本地三协议网关虚拟 API 密钥（HMAC-SHA256 哈希存储、配额与 RPM 限流、审计链）。",
        )
        parser.add_argument("action", nargs="?", default="list", choices=("list", "create", "revoke", "audit"))
        parser.add_argument("target", nargs="?", default="", help="密钥名称或 key_id/prefix")
        parser.add_argument("--name", default="")
        parser.add_argument("--member", default="", help="成员/设备标签（如 Alice / MacBook）")
        parser.add_argument("--profile", default="", help="绑定的 profile_id")
        parser.add_argument("--models", default="", help="允许的模型白名单（逗号分隔，空表示不限）")
        parser.add_argument("--rpm", type=int, default=60)
        parser.add_argument("--quota-tokens", type=int, default=-1)
        parser.add_argument("--quota-usd", type=float, default=None)
        parser.add_argument("--expires-days", type=int, default=30)
        opts = parser.parse_args(argv)

        if opts.action == "list":
            _print_json(redact_obj({"ok": True, "virtual_keys": list_virtual_keys()}))
            return 0
        if opts.action == "audit":
            _print_json(redact_obj({"ok": True, "audit_logs": list_audit_logs(limit=50), "chain": verify_audit_chain()}))
            return 0

        if os.environ.get("DUAL_AI_WORKER") or os.environ.get("DUAL_AI_HOST_EXEC"):
            _print_json({"ok": False, "error": "安全隔离：禁止在协作者或 HOST_EXEC 子进程中创建或吊销虚拟密钥。"})
            return 1

        if opts.action == "create":
            if opts.quota_usd is not None and (not math.isfinite(opts.quota_usd) or opts.quota_usd < 0):
                _print_json({"ok": False, "error": "quota_usd 必须为非负有限数值。"})
                return 2
            allow_list = [m.strip() for m in (opts.models or "").split(",") if m.strip()]
            res = create_virtual_key(
                name=opts.name or opts.target,
                member_label=opts.member,
                profile_id=opts.profile or None,
                allowed_models=allow_list,
                rpm_limit=opts.rpm,
                quota_limit_tokens=opts.quota_tokens,
                quota_limit_usd=opts.quota_usd,
                expires_days=opts.expires_days,
            )
            # Note: plaintext_key MUST be returned once on creation (never redacted away here!)
            plaintext = res.pop("plaintext_key", None)
            out = redact_obj({**res, "identity": get_identity_summary()})
            if plaintext:
                out["plaintext_key"] = plaintext
            _print_json(out)
            return 0 if res.get("ok") else 1
        if opts.action == "revoke":
            res = revoke_virtual_key(opts.target)
            _print_json(redact_obj({**res, "identity": get_identity_summary()}))
            return 0 if res.get("ok") else 1
        return 1
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        return 1


def main(argv: list[str] | None = None, *, default_leader: str = "cli") -> None:
    _ensure_utf8_stdio()
    if os.environ.get("DUAL_AI_WORKER"):
        sys.exit("协作者不能递归分配任务。")

    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-V", "--version"):
        print(f"dual-ai-swarm {__version__}")
        return

    # Sync official Antigravity sidebar titles ONLY for non-latency-sensitive invocations (never block --version/--help/mcp/hook/emit!)
    if (
        (not args or (args[0] not in ("mcp", "hook", "emit") and "-h" not in args and "--help" not in args))
        and os.environ.get("ANTIGRAVITY_LS_ADDRESS")
        and os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
        and not os.environ.get("PYTEST_CURRENT_TEST")
    ):
        try:
            from dual_ai.hooks import sync_antigravity_titles

            sync_antigravity_titles(force=False)
        except Exception:
            pass

    if args and args[0] in MANAGEMENT_COMMANDS:
        sub = args[0]
        rest = args[1:]
        if sub == "init":
            sys.exit(_handle_init(rest))
        if sub == "bind":
            sys.exit(_handle_bind(rest))
        if sub == "provider":
            sys.exit(_handle_provider(rest))
        if sub == "emit":
            sys.exit(_handle_emit(rest))
        if sub == "hud":
            sys.exit(_handle_hud(rest))
        if sub == "gateway":
            sys.exit(_handle_gateway(rest))
        if sub == "hook":
            sys.exit(_handle_hook(rest))
        if sub == "update":
            sys.exit(_handle_upgrade(rest, default_apply=False))
        if sub == "upgrade":
            sys.exit(_handle_upgrade(rest, default_apply=True))
        if sub == "install":
            sys.exit(_handle_install(rest))
        if sub == "uninstall":
            sys.exit(_handle_uninstall(rest))
        if sub == "bootstrap":
            sys.exit(_handle_bootstrap(rest))
        if sub == "blackboard":
            sys.exit(_handle_blackboard(rest))
        if sub == "models":
            sys.exit(_handle_models(rest))
        if sub == "usage":
            sys.exit(_handle_usage(rest))
        if sub == "codex":
            sys.exit(_handle_codex(rest))
        if sub == "antigravity":
            sys.exit(_handle_antigravity(rest))
        if sub == "goal":
            sys.exit(_handle_goal(rest, default_leader=default_leader))
        if sub == "memory":
            sys.exit(_handle_memory(rest))
        if sub == "profile":
            sys.exit(_handle_profile(rest))
        if sub == "key":
            sys.exit(_handle_key(rest))
        if sub == "mcp":
            mcp_parser = argparse.ArgumentParser(
                prog="dual-ai mcp",
                description="启动 Dual AI Swarm 标准输入输出 (stdio) MCP 服务器。",
            )
            mcp_parser.parse_args(rest)
            from dual_ai.mcp_server import serve_mcp_stdio

            stuck = serve_mcp_stdio()
            if stuck and not os.environ.get("PYTEST_CURRENT_TEST"):
                try:
                    sys.stdout.flush()
                    sys.stderr.flush()
                except Exception:
                    pass
                os._exit(0)
            return

    parser = argparse.ArgumentParser(
        prog="dual-ai",
        description="Dual AI Swarm — 开源多模型智能协作与实时置顶星图 HUD（支持 CLI / 中转站 / 账号授权 / MCP）。",
    )
    parser.add_argument(
        "mode",
        nargs="?",
        default="auto",
        help="任务模式 (status|auto|ask|extract|research|architecture|build|debug|review|verify|write|debate|swarm) 或协作者别名，亦支持子命令 init|hud|gateway|hook|install|uninstall|mcp|models",
    )
    parser.add_argument("--model", help="指定协作者别名、家族或自定义渠道 ID（如 codex|gemini|claude|neon|carbon|opus|ollama）")
    parser.add_argument("--exact-model", help="显式指定已发现的具体模型 ID（如 gpt-6.3-astra / gemini-4-neon-xhigh）")
    parser.add_argument("--effort", choices=EFFORT_LEVELS, help="显式覆盖自动思考强度")
    parser.add_argument("--current", help="当前负责人别名（用于排除自审）")
    parser.add_argument("--leader", default=default_leader, help="当前调用入口名称（antigravity|codex|claude|gemini|cli）")
    parser.add_argument("--exclude", action="append", default=[], help="排除指定协作者（可重复）")
    parser.add_argument("--file", action="append", default=[], help="附加项目内相对路径 UTF-8 文件（可重复，总计 ≤512 KiB）")
    parser.add_argument("--max-members", type=int, default=3, help="debate 模式最多并行家族数")
    parser.add_argument("--dry-run", action="store_true", help="仅预览路由、型号与思考强度，不发送正文")
    parser.add_argument("--allow-paid", action="store_true", help="本次允许自动回退到已授权的付费 API 渠道")
    parser.add_argument("--brief", default="", help="直接传入任务描述（未传时从标准输入读取）")
    parser.add_argument("--no-hud", action="store_true", help="本次调用不推送/拉起悬浮窗 HUD")
    opts = parser.parse_args(args)

    cfg = load_config()
    if opts.allow_paid:
        cfg["allow_paid_fallback"] = True
    orch = DualAIOrchestrator(cfg)

    try:
        mode = opts.mode
        target = opts.model
        if mode == "status":
            _print_json(orch.build_status_report(leader=opts.leader))
            return

        if opts.brief:
            brief = str(opts.brief).lstrip("\ufeff").strip()
        elif sys.stdin is not None and sys.stdin.isatty():
            _print_json({"ok": False, "error": "请通过 --brief 或管道输入任务描述（例如：echo '审查补丁' | dual-ai review）。"})
            sys.exit(1)
        else:
            brief = sys.stdin.read().lstrip("\ufeff").strip()
        if mode == "debate":
            report = orch.debate(
                brief,
                leader=opts.leader,
                current=opts.current,
                excluded=opts.exclude,
                file_names=opts.file,
                requested_effort=opts.effort,
                max_members=opts.max_members,
                dry_run=opts.dry_run,
                emit_hud=not opts.no_hud,
            )
        elif mode == "swarm":
            report = orch.swarm(
                brief,
                leader=opts.leader,
                current=opts.current,
                excluded=opts.exclude,
                file_names=opts.file,
                requested_effort=opts.effort,
                dry_run=opts.dry_run,
                emit_hud=not opts.no_hud,
            )
        else:
            if mode not in ROUTES and mode != "auto":
                # Treat positional token as collaborator alias / provider id (backwards-compatible!)
                if target and target != mode:
                    raise ValueError("请只指定一个协作者。")
                target, mode = mode, "auto"
            report = orch.consult(
                brief,
                mode=mode,
                leader=opts.leader,
                current=opts.current,
                target=target,
                excluded=opts.exclude,
                file_names=opts.file,
                requested_effort=opts.effort,
                exact_model=opts.exact_model,
                dry_run=opts.dry_run,
                emit_hud=not opts.no_hud,
            )
    except Exception as exc:
        _print_json({"ok": False, "error": redact_secrets(str(exc))})
        sys.exit(1)

    _print_json(report)
    if report.get("error"):
        sys.exit(2)


if __name__ == "__main__":
    main()
