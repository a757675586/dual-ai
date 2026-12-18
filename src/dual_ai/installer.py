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
import time
from typing import Any
import uuid

from dual_ai.config import get_dual_ai_home


ALL_TARGETS = ("antigravity", "codex", "claude", "gemini", "mcp")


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
- 状态与可视化：`status`（查看所有 CLI/中转站/OAuth 发现模型与余量）、`hud`（手动拉起/置顶悬浮星图）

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


def _plan_host_files(targets: list[str], *, home: Path | None = None) -> list[tuple[str, Path, str]]:
    user_home = home or Path.home()
    src_dir = _package_src_dir()
    plan: list[tuple[str, Path, str]] = []

    if "antigravity" in targets:
        base = user_home / ".gemini" / "config" / "skills" / "dual-ai"
        plan.append(("antigravity", base / "SKILL.md", _render_skill_md("antigravity", "Join-Path $env:USERPROFILE '.gemini\\config\\skills\\dual-ai\\scripts\\consult.py'")))
        plan.append(("antigravity", base / "scripts" / "consult.py", _render_consult_shim("antigravity", src_dir)))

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
                    "bytes": len(content.encode("utf-8")),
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
    manifest = {
        "installed_at": stamp,
        "status": "in_progress",
        "targets": valid,
        "records": records,
    }
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Phase 2: Atomic writes with automatic reverse-order rollback on ANY partial failure.
    applied: list[dict[str, Any]] = []
    try:
        for rec, (_tgt, path, content) in zip(records, planned):
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".dualai_", suffix=".tmp", dir=str(path.parent))
            tmp_path = Path(tmp_name)
            try:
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
        mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        raise

    manifest["status"] = "completed"
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
