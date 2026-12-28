"""Safe multi-host installer with dry-run preview, timestamped backups, manifest, and rollback.

Supported targets: antigravity, codex, claude, gemini, mcp.
Never modifies ~/.codex/config.toml or unrelated user configurations.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from typing import Any
import uuid

from dual_ai import __version__
from dual_ai.config import cross_process_lock, get_dual_ai_home


ALL_TARGETS = ("antigravity", "antigravity-plugin", "codex", "claude", "gemini", "mcp")


def _package_src_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def _manifest_path() -> Path:
    return get_dual_ai_home() / "install_manifest.json"


def _render_consult_shim(leader: str, src_dir: Path) -> str:
    return (
        '"""Managed by dual-ai-swarm installer. Delegates to the unified dual_ai engine."""\n'
        "from __future__ import annotations\n"
        "from pathlib import Path\n"
        "import sys\n\n"
        "sys.dont_write_bytecode = True\n"
        f"_SRC = Path({str(src_dir)!r})\n"
        "if _SRC.is_dir() and str(_SRC) not in sys.path:\n"
        "    sys.path.insert(0, str(_SRC))\n\n"
        "from dual_ai.cli import main\n\n\n"
        'if __name__ == "__main__":\n'
        f"    main(default_leader={leader!r})\n"
    )


def _render_skill_md(host: str, router_rel_expr: str) -> str:
    titles = {
        "antigravity": ("Antigravity 负责的多模型协作（Dual AI Swarm）", "在 Antigravity 主持下协调 Codex、Claude、Gemini 及自定义中转站。"),
        "codex": ("Codex 负责的多模型协作（Dual AI Swarm）", "在 Codex 里协调 Gemini、Claude 及自定义中转站，支持盲评与 Swarm 流水线。"),
        "claude": ("Claude Code 负责的多模型协作（Dual AI Swarm）", "在 Claude Code 里协调 Codex、Gemini 及自定义中转站。"),
        "gemini": ("Gemini CLI 负责的多模型协作（Dual AI Swarm）", "在 Gemini CLI 里协调 Codex、Claude 及自定义中转站。"),
    }
    title, desc = titles.get(host, ("Dual AI Swarm", "多模型协作技能。"))
    current_hint = " `--current neon`" if host == "antigravity" else ""
    extra_mcp_note = ""
    if host == "antigravity":
        extra_mcp_note = (
            "\n### MCP 实时星图联动（Dual AI Swarm 面板 · 强制首帧点亮）\n"
            "- **首帧立即点亮**：只要用户通过 `/dual-ai` 发起任何任务，必须在第一轮工具调用中并行执行 `dual_ai_emit_event(action=\"start\", brief=..., leader=\"antigravity\", node=\"gemini-neon\", summary=...)`（耗时 <5ms），让右侧星图与桌面悬浮窗立即脱离旧的 DONE 记录并进入 `01 拆解 PLAN`。\n"
            "- **强制异构跨家族协作（严禁仅发星图事件或同家族闭环）**：只要用户显式触发 `/dual-ai` 或 `/dual` 且不是纯状态查询，负责人必须真正调用外部异构模型（`dual_ai_consult` / `dual_ai_debate` / `dual_ai_swarm`，务必传入 `--current` 与同一 `run_id`）参与方案评审、实现核查或安全终审——例如 Antigravity (Gemini) 主持时，优先联动 **Codex**（工程实现/协议调试）与 **Claude Opus/Sonnet**（深度审查/文案体验），交付时如实列出每位外部协作者的真实贡献或不可用原因。\n"
            "- **阶段实时推进**：进入路由/复核/验证阶段时调用 `dual_ai_emit_event(action=\"phase\"|\"worker_start\"|\"worker_done\", run_id=..., phase=..., summary=...)`；调用外部模型时传入同一 `run_id` 串联到同一条星图时间线。\n"
            "- **收尾交付**：所有实现与验证完成后，调用 `dual_ai_emit_event(action=\"complete\", run_id=..., summary=...)` 使星图收束为 `DONE`。\n"
            "- 如需打开或聚焦面板，可调用 `dual_ai_open_swarm`。\n"
        )
    elif host == "codex":
        extra_mcp_note = (
            "\n### Codex 双向联动（MCP 反向召唤 Gemini/Claude + 零侵入星图观察）\n"
            "- **优先使用 Dual AI MCP 工具**（若已通过 `codex mcp add dual-ai` 主动注册）：直接调用 `dual_ai_consult` / `dual_ai_debate` / `dual_ai_swarm` 召唤 Gemini / Claude 参与盲评或方案复核；服务端会自动识别 Codex 宿主并排除 Codex 自调、阻断递归调用。\n"
            "- **未注册 MCP 时的零配置回退**：直接使用上方 PowerShell 脚本（`scripts/consult.py`），并务必传入 `--current codex --leader codex`。\n"
            "- **实时星图与热力图同步**：Dual AI 本地守护网关会以只读方式观察 `~/.codex/sessions/**/*.jsonl`（绝不修改 `~/.codex/config.toml`、不存对话正文），自动将 Codex Desktop/CLI 的实时推理节点点亮到悬浮窗星图，并汇总真实 Token 消耗至全年热力图。\n"
        )
    else:
        extra_mcp_note = (
            "\n### 实时星图首帧联动\n"
            "- 发起 `/dual-ai` 任务时，可先运行 `dual-ai emit start --leader " + host + " --brief \"...\"` 即时点亮桌面/HUD 星图，阶段推进运行 `dual-ai emit phase` / `complete`。\n"
        )
    return f"""---
name: dual-ai
description: "{desc} 支持 CLI、中转站、订阅账号授权、自动动态选型与实时置顶星图悬浮窗。"
---

# {title}

当前会话作为负责人负责拆解、分工、实施、验证与交付。若收到 `[DUAL_AI_WORKER]` 或环境变量 `DUAL_AI_WORKER=1`，只回答受邀问题，严禁递归调度或修改文件。

## 调用方式

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$router = {router_rel_expr}
@'
请提供最小修复与边界验收用例。
'@ | python -B -X utf8 $router debug{current_hint} --file 'src/example.py'
```

### 支持模式
- 单次智能路由：`auto` / `ask` / `extract` / `research` / `architecture` / `build` / `debug` / `review` / `verify` / `write`
- 多模型协作：`debate`（多家族并行盲评）、`swarm`（`PLAN → ROUTE → REVIEW → VERIFY` 多节点接力流水线）
- **Goal 目标闭环（v1.3.0 通往自主智能 L1→L4）**：`dual-ai goal` / `dual_ai_goal`（冻结可证伪目标契约 → 2 轴歧义/风险门控 → 跨家族盲解与对抗审查 → 预算有界定向修正 → `action="verify"` 本机 `HOST_EXEC` 实测绑定 `tree_digest`；负责人转述时**必须原样保留** `must_disclose`，绝不将 `UNVERIFIED` 合议夸大为已通过测试！）
- 状态、记忆与可视化：`status`（查看所有发现模型与余量）、`memory`（只读查看结构化经验与实测路由样本，批准/停用仅限本地 CLI 或 UI）、`hud`（手动拉起/置顶悬浮星图）
{extra_mcp_note}
### 动态选型与安全约定
- 自动发现最新可用模型，按任务复杂度和附件体积动态调整思考强度（`low`/`medium`/`high`/`xhigh`），不改写 `~/.codex/config.toml`。
- 可选覆盖参数：`--model <alias|family|provider>`、`--effort low|medium|high|xhigh|max`、`--exact-model <model-id>`、`--dry-run`、`--no-hud`。
- 严格只读沙箱、自动拦截密钥/私密文件、渠道指纹锁防静默切服务商、Google 侧强制 `useG1Credits=false`。
"""


def _render_mcp_snippet(src_dir: Path) -> str:
    cfg = {
        "mcpServers": {
            "dual-ai": {
                "command": sys.executable,
                "args": ["-m", "dual_ai.mcp_server"],
                "env": {
                    "PYTHONPATH": str(src_dir),
                },
            }
        }
    }
    return json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"


def _render_antigravity_plugin_json() -> str:
    return json.dumps(
        {
            "name": "dual-ai-swarm",
            "displayName": "Dual AI Swarm",
            "description": "多模型智能协作编排器、Antigravity 日常对话实时上屏与三协议本地代理网关插件（支持 Codex / Claude / Gemini / 中转站 / Ollama 动态选型与液态玻璃观测台）。",
            "version": __version__,
            "homepage": "https://github.com/a757675586/dual-ai",
            "repository": "https://github.com/a757675586/dual-ai",
            "logo": "assets/logo.png",
            "suggestedPrompts": [
                "打开 Dual AI Swarm 观测台查看当前可用模型、额度与本地代理网关",
                "用 Dual AI 对当前架构方案发起跨模型并行盲评 (debate)",
                "用 Dual AI Swarm 流水线对当前代码做拆解、实现、审查与验证",
            ],
        },
        ensure_ascii=False,
        indent=2,
    ) + "\n"


def _safe_hook_python_cmd() -> str:
    py = sys.executable
    if os.name == "nt":
        if " " in py:
            try:
                import ctypes

                buf = ctypes.create_unicode_buffer(512)
                n = ctypes.windll.kernel32.GetShortPathNameW(py, buf, len(buf))
                if n and " " not in buf.value:
                    py = buf.value
            except Exception:
                pass
        if " " not in py:
            return f"{py} -B -X utf8 scripts/hook_runner.py"
        return "python -B -X utf8 scripts/hook_runner.py"
    import shlex

    return f"{shlex.quote(py)} -B -X utf8 scripts/hook_runner.py"


def _render_antigravity_hooks_json() -> str:
    cmd = _safe_hook_python_cmd()
    return json.dumps(
        {
            "dual-ai-telemetry": {
                "PreInvocation": [
                    {
                        "type": "command",
                        "command": cmd,
                        "timeout": 5,
                    }
                ],
                "PreToolUse": [
                    {
                        "matcher": "run_command|edit_file|write_file|replace_file_content|multi_replace_file_content|invoke_subagent|search_web|call_mcp_tool",
                        "hooks": [
                            {
                                "type": "command",
                                "command": cmd,
                                "timeout": 5,
                            }
                        ],
                    }
                ],
                "PostToolUse": [
                    {
                        "matcher": "run_command|Bash|bash|shell|execute_command|terminal",
                        "hooks": [
                            {
                                "type": "command",
                                "command": cmd,
                                "timeout": 5,
                            }
                        ],
                    }
                ],
                "Stop": [
                    {
                        "type": "command",
                        "command": cmd,
                        "timeout": 5,
                    }
                ],
            }
        },
        ensure_ascii=False,
        indent=2,
    ) + "\n"


def _render_hook_runner_shim(src_dir: Path, *, host: str = "antigravity") -> str:
    return (
        '"""Managed by dual-ai-swarm installer. Zero-token lifecycle telemetry hook runner."""\n'
        "from __future__ import annotations\n"
        "import json\n"
        "from pathlib import Path\n"
        "import sys\n\n"
        "sys.dont_write_bytecode = True\n"
        f"_SRC = Path({str(src_dir)!r})\n"
        "if _SRC.is_dir() and str(_SRC) not in sys.path:\n"
        "    sys.path.insert(0, str(_SRC))\n\n"
        'if __name__ == "__main__":\n'
        "    try:\n"
        "        from dual_ai.hooks import run_hook_cli\n"
        f"        raise SystemExit(run_hook_cli(host={host!r}))\n"
        "    except SystemExit:\n"
        "        raise\n"
        "    except Exception:\n"
        '        sys.stdout.write(json.dumps({}) + "\\n")\n'
        "        sys.stdout.flush()\n"
        "        raise SystemExit(0)\n"
    )


def _render_antigravity_mcp_config(src_dir: Path) -> str:
    return json.dumps(
        {
            "mcpServers": {
                "swarm": {
                    "command": sys.executable,
                    "args": ["-B", "-X", "utf8", "-m", "dual_ai.mcp_server"],
                    "env": {
                        "PYTHONPATH": str(src_dir),
                    },
                }
            }
        },
        ensure_ascii=False,
        indent=2,
    ) + "\n"


def _load_asset_bytes(filename: str) -> bytes | None:
    for candidate in (
        _package_src_dir() / "dual_ai" / "assets" / filename,
        _package_src_dir().parent / "plugins" / "antigravity" / "assets" / filename,
    ):
        if candidate.is_file():
            return candidate.read_bytes()
    return None


def _render_logo_svg() -> str:
    svg_bytes = _load_asset_bytes("logo.svg")
    if svg_bytes:
        return svg_bytes.decode("utf-8")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128" fill="none">'
        '<rect x="14" y="14" width="100" height="100" rx="24" fill="#090D1A" stroke="#38BDF8" stroke-width="3.5"/>'
        '<circle cx="64" cy="64" r="30" stroke="#818CF8" stroke-opacity="0.45" stroke-width="2.2" stroke-dasharray="6 5"/>'
        '<circle cx="64" cy="34" r="6.5" fill="#2DD4BF"/><circle cx="90" cy="49" r="6.5" fill="#6366F1"/>'
        '<circle cx="90" cy="79" r="6.5" fill="#38BDF8"/><circle cx="64" cy="94" r="6.5" fill="#84CC16"/>'
        '<circle cx="38" cy="79" r="6.5" fill="#A78BFA"/><circle cx="38" cy="49" r="6.5" fill="#F59E0B"/>'
        '<circle cx="64" cy="64" r="14" fill="#0F172A" stroke="#2DD4BF" stroke-width="3.5"/>'
        '<circle cx="64" cy="64" r="5" fill="#E0F2FE"/>'
        "</svg>\n"
    )


def _plan_host_files(targets: list[str], *, home: Path | None = None) -> list[tuple[str, Path, str | bytes]]:
    user_home = home or Path.home()
    src_dir = _package_src_dir()
    plan: list[tuple[str, Path, str | bytes]] = []

    if "antigravity" in targets:
        base = user_home / ".gemini" / "config" / "skills" / "dual-ai"
        plan.append(("antigravity", base / "SKILL.md", _render_skill_md("antigravity", "Join-Path $env:USERPROFILE '.gemini\\config\\skills\\dual-ai\\scripts\\consult.py'")))
        plan.append(("antigravity", base / "scripts" / "consult.py", _render_consult_shim("antigravity", src_dir)))

    if "antigravity-plugin" in targets:
        pbase = user_home / ".gemini" / "config" / "plugins" / "dual-ai-swarm"
        plan.append(("antigravity-plugin", pbase / "plugin.json", _render_antigravity_plugin_json()))
        plan.append(("antigravity-plugin", pbase / "mcp_config.json", _render_antigravity_mcp_config(src_dir)))
        plan.append(("antigravity-plugin", pbase / "hooks.json", _render_antigravity_hooks_json()))
        plan.append(("antigravity-plugin", pbase / "scripts" / "hook_runner.py", _render_hook_runner_shim(src_dir, host="antigravity")))
        plan.append(("antigravity-plugin", pbase / "assets" / "logo.svg", _render_logo_svg()))
        logo_png = _load_asset_bytes("logo.png")
        if logo_png is not None:
            plan.append(("antigravity-plugin", pbase / "assets" / "logo.png", logo_png))

    if "codex" in targets:
        base = user_home / ".codex" / "skills" / "dual-ai"
        plan.append(("codex", base / "SKILL.md", _render_skill_md("codex", "Join-Path $env:USERPROFILE '.codex\\skills\\dual-ai\\scripts\\consult.py'")))
        plan.append(("codex", base / "scripts" / "consult.py", _render_consult_shim("codex", src_dir)))

    if "claude" in targets:
        base = user_home / ".claude" / "skills" / "dual-ai"
        plan.append(("claude", base / "SKILL.md", _render_skill_md("claude", "Join-Path $env:USERPROFILE '.claude\\skills\\dual-ai\\scripts\\consult.py'")))
        plan.append(("claude", base / "scripts" / "consult.py", _render_consult_shim("claude", src_dir)))

    if "gemini" in targets:
        base = user_home / ".gemini" / "skills" / "dual-ai"
        plan.append(("gemini", base / "SKILL.md", _render_skill_md("gemini", "Join-Path $env:USERPROFILE '.gemini\\skills\\dual-ai\\scripts\\consult.py'")))
        plan.append(("gemini", base / "scripts" / "consult.py", _render_consult_shim("gemini", src_dir)))
        plan.append(("gemini", base / "scripts" / "hook_runner.py", _render_hook_runner_shim(src_dir, host="gemini-cli")))

    if "mcp" in targets:
        snippet_path = get_dual_ai_home() / "mcp-snippet.json"
        plan.append(("mcp", snippet_path, _render_mcp_snippet(src_dir)))

    return plan


def install_hosts(
    targets: list[str] | tuple[str, ...] = ALL_TARGETS,
    *,
    dry_run: bool = False,
    home: Path | None = None,
) -> dict[str, Any]:
    """Install Dual AI skills/shims safely with backup & manifest recording."""
    valid = [t for t in targets if t in ALL_TARGETS]
    if not valid:
        raise ValueError(f"无效的安装目标，可选：{', '.join(ALL_TARGETS)}")

    planned = _plan_host_files(valid, home=home)
    if dry_run:
        return {
            "dry_run": True,
            "targets": valid,
            "actions": [
                {
                    "target": tgt,
                    "path": str(path),
                    "action": "overwrite_with_backup" if path.is_file() else "create",
                    "bytes": len(content) if isinstance(content, bytes) else len(content.encode("utf-8")),
                }
                for tgt, path, content in planned
            ],
        }

    stamp = time.strftime("%Y%m%d_%H%M%S")
    backup_root = get_dual_ai_home() / "backups" / f"{stamp}_{uuid.uuid4().hex[:8]}"
    records: list[dict[str, Any]] = []

    # Phase 1: Backup ALL existing targets BEFORE mutating any destination file.
    for idx, (tgt, path, _content) in enumerate(planned):
        if path.is_symlink():
            raise ValueError(f"目标路径为符号链接，已拒绝覆盖：{path}")
        existed = path.is_file()
        backup_file: str | None = None
        if existed:
            backup_dest = backup_root / f"{idx:02d}_{tgt}_{path.name}"
            backup_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup_dest)
            backup_file = str(backup_dest)
        records.append(
            {
                "target": tgt,
                "path": str(path),
                "existed": existed,
                "backup": backup_file,
            }
        )

    mpath = _manifest_path()
    mpath.parent.mkdir(parents=True, exist_ok=True)
    # Preserve original pre-Dual-AI baseline (existed + original backup) across repeat installs / upgrades
    # so `dual-ai uninstall` always cleanly removes files originally created by Dual AI.
    prev_by_path: dict[str, dict[str, Any]] = {}
    prev_targets: list[str] = []
    if mpath.is_file():
        try:
            prev = json.loads(mpath.read_text(encoding="utf-8"))
            if isinstance(prev.get("targets"), list):
                prev_targets = [str(t) for t in prev["targets"] if str(t) in ALL_TARGETS]
            for prev_rec in prev.get("records") or ():
                if isinstance(prev_rec, dict) and prev_rec.get("path"):
                    prev_by_path[str(prev_rec["path"])] = prev_rec
        except Exception:
            pass

    merged_records: list[dict[str, Any]] = []
    new_paths = {rec["path"] for rec in records}
    for pkey, prev_rec in prev_by_path.items():
        if pkey not in new_paths:
            merged_records.append(prev_rec)
    for rec in records:
        orig = prev_by_path.get(rec["path"])
        if orig is not None:
            merged_records.append(
                {
                    "target": rec["target"],
                    "path": rec["path"],
                    "existed": bool(orig.get("existed", False)),
                    "backup": orig.get("backup"),
                }
            )
        else:
            merged_records.append(rec)

    all_installed_targets = list(dict.fromkeys([*prev_targets, *valid]))
    manifest = {
        "installed_at": stamp,
        "status": "in_progress",
        "targets": all_installed_targets,
        "records": merged_records,
    }
    def _write_manifest_atomic(obj: dict[str, Any]) -> None:
        with cross_process_lock(mpath.parent / "install.lock"):
            tmp_m = mpath.with_name(f".{mpath.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                tmp_m.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                tmp_m.replace(mpath)
            except Exception:
                tmp_m.unlink(missing_ok=True)
                raise

    _write_manifest_atomic(manifest)

    # Phase 2: Atomic writes with automatic reverse-order rollback on ANY partial failure.
    applied: list[dict[str, Any]] = []
    try:
        for rec, (_tgt, path, content) in zip(records, planned):
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".dualai_", suffix=".tmp", dir=str(path.parent))
            tmp_path = Path(tmp_name)
            try:
                if isinstance(content, bytes):
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(content)
                else:
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(content)
                tmp_path.replace(path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
            applied.append(rec)
    except Exception:
        for rec in reversed(applied):
            tpath = Path(rec["path"])
            bpath = rec.get("backup")
            try:
                if rec.get("existed") and bpath and Path(bpath).is_file():
                    shutil.copy2(bpath, tpath)
                elif not rec.get("existed"):
                    tpath.unlink(missing_ok=True)
            except Exception:
                pass
        manifest["status"] = "rolled_back"
        _write_manifest_atomic(manifest)
        raise

    manifest["status"] = "completed"
    _write_manifest_atomic(manifest)
    return {
        "ok": True,
        "installed_at": stamp,
        "manifest": str(mpath),
        "backup_dir": str(backup_root),
        "records": records,
    }


def uninstall_hosts(*, rollback: bool = True, home: Path | None = None) -> dict[str, Any]:
    """Undo installed host shims with strict allowlist scope verification & safe rollback."""
    mpath = _manifest_path()
    if not mpath.is_file():
        return {"ok": False, "error": "未找到安装清单 install_manifest.json，无需回滚。"}
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    records = manifest.get("records") or ()

    # Recompute legal install scope dynamically (never blindly trust arbitrary paths from manifest!)
    allowed_paths = {p.resolve() for _, p, _ in _plan_host_files(list(ALL_TARGETS), home=home)}
    backups_root = (get_dual_ai_home() / "backups").resolve()

    # Pre-validate ALL records before touching a single file on disk!
    validated: list[tuple[Path, bool, Path | None]] = []
    for rec in records:
        if not isinstance(rec, dict) or not rec.get("path"):
            return {"ok": False, "error": "安装清单格式损坏，已中止卸载。"}
        target_path = Path(rec["path"])
        if target_path.is_symlink():
            return {"ok": False, "error": f"目标路径为符号链接，已拒绝操作：{target_path}"}
        if target_path.resolve() not in allowed_paths:
            return {"ok": False, "error": f"清单包含越界路径，已拒绝操作：{target_path}"}
        existed = bool(rec.get("existed"))
        backup_path: Path | None = None
        if rollback and existed:
            raw_bk = rec.get("backup")
            if not raw_bk:
                return {"ok": False, "error": f"原文件备份记录缺失，已中止回滚以保护现有文件：{target_path}"}
            backup_path = Path(raw_bk)
            if backup_path.is_symlink() or not backup_path.is_file():
                return {"ok": False, "error": f"原文件备份缺失或非法，已中止回滚以保护现有文件：{target_path}"}
            if not backup_path.resolve().is_relative_to(backups_root):
                return {"ok": False, "error": f"备份路径超出安全目录范围，已中止回滚：{backup_path}"}
        validated.append((target_path, existed, backup_path))

    restored: list[str] = []
    removed: list[str] = []
    for target_path, existed, backup_path in validated:
        if rollback and existed and backup_path is not None:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup_path, target_path)
            restored.append(str(target_path))
        elif not existed and target_path.is_file():
            target_path.unlink(missing_ok=True)
            removed.append(str(target_path))
        elif not rollback and target_path.is_file():
            target_path.unlink(missing_ok=True)
            removed.append(str(target_path))

    mpath.unlink(missing_ok=True)
    return {"ok": True, "restored": restored, "removed": removed}
