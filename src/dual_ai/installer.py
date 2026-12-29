"""Safe multi-host installer, stable launcher generator, and zero-touch cross-machine bootstrap.

Supported targets: antigravity, antigravity-plugin, codex, claude, gemini, mcp.
Never directly edits ~/.codex/config.toml (uses official host `mcp add/remove` CLIs with ownership checks).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
import uuid

from dual_ai import __version__
from dual_ai.config import (
    DEFAULT_GATEWAY_PORT,
    cross_process_lock,
    detect_cli_binary,
    get_dual_ai_home,
    load_config,
    read_codex_toml_readonly,
)
from dual_ai.security import redact_secrets


ALL_TARGETS = ("antigravity", "antigravity-plugin", "codex", "claude", "gemini", "mcp")
_OWNERSHIP_MARKER = "dual_ai.mcp_server"
_INSTALL_LOCK_LOCAL = threading.local()


def _package_src_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def _effective_dual_ai_home(home: Path | None = None) -> Path:
    return (home / ".dual-ai") if home is not None else get_dual_ai_home()


def _manifest_path(home: Path | None = None) -> Path:
    return _effective_dual_ai_home(home) / "install_manifest.json"


def _bootstrap_state_path(home: Path | None = None) -> Path:
    return _effective_dual_ai_home(home) / "bootstrap_state.json"


def _install_lock_path(home: Path | None = None) -> Path:
    return _effective_dual_ai_home(home) / "install.lock"


from contextlib import contextmanager


@contextmanager
def _install_mutex(home: Path | None = None):
    depth = int(getattr(_INSTALL_LOCK_LOCAL, "depth", 0))
    if depth > 0:
        _INSTALL_LOCK_LOCAL.depth = depth + 1
        try:
            yield
        finally:
            _INSTALL_LOCK_LOCAL.depth = depth
        return
    with cross_process_lock(_install_lock_path(home), timeout_sec=15.0):
        _INSTALL_LOCK_LOCAL.depth = 1
        try:
            yield
        finally:
            _INSTALL_LOCK_LOCAL.depth = 0


def _render_stable_launcher_cmd(py_exe: str, src_dir: Path) -> str:
    """Stable Windows launcher (`~/.dual-ai/bin/dual-ai.cmd`) refreshed on every install/sync.

    Avoids `where dual-ai` self-recursion when `~/.dual-ai/bin` is on PATH and avoids
    reading `%ERRORLEVEL%` inside parenthesized `cmd.exe` blocks.
    """
    return (
        "@echo off\r\n"
        "setlocal\r\n"
        "set \"PYTHONUTF8=1\"\r\n"
        "set \"PYTHONIOENCODING=utf-8\"\r\n"
        f"if exist \"{src_dir}\\dual_ai\\__init__.py\" goto :with_src\r\n"
        "goto :find_py\r\n"
        ":with_src\r\n"
        f"if defined PYTHONPATH (set \"PYTHONPATH={src_dir};%PYTHONPATH%\") else (set \"PYTHONPATH={src_dir}\")\r\n"
        ":find_py\r\n"
        f"if exist \"{py_exe}\" goto :run_pinned\r\n"
        "where py >nul 2>nul\r\n"
        "if not errorlevel 1 goto :run_py_launcher\r\n"
        "python -B -X utf8 -m dual_ai %*\r\n"
        "exit /b %ERRORLEVEL%\r\n"
        ":run_pinned\r\n"
        f"\"{py_exe}\" -B -X utf8 -m dual_ai %*\r\n"
        "exit /b %ERRORLEVEL%\r\n"
        ":run_py_launcher\r\n"
        "py -3 -B -X utf8 -m dual_ai %*\r\n"
        "exit /b %ERRORLEVEL%\r\n"
    )


def _render_stable_launcher_sh(py_exe: str, src_dir: Path) -> bytes:
    """Stable POSIX launcher (`~/.dual-ai/bin/dual-ai`) encoded as pure LF UTF-8 bytes."""
    q_src = shlex.quote(str(src_dir))
    q_py = shlex.quote(py_exe)
    script = (
        "#!/usr/bin/env sh\n"
        "export PYTHONUTF8=1\n"
        "export PYTHONIOENCODING=utf-8\n"
        f"if [ -f {q_src}/dual_ai/__init__.py ]; then\n"
        f"  export PYTHONPATH={q_src}${{PYTHONPATH:+:$PYTHONPATH}}\n"
        "fi\n"
        f"if [ -x {q_py} ]; then\n"
        f"  exec {q_py} -B -X utf8 -m dual_ai \"$@\"\n"
        "fi\n"
        "for cand in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 python; do\n"
        "  if command -v \"$cand\" >/dev/null 2>&1; then\n"
        "    exec \"$cand\" -B -X utf8 -m dual_ai \"$@\"\n"
        "  fi\n"
        "done\n"
        "echo '{\"ok\":false,\"error\":\"dual-ai runtime python3 not found\"}' >&2\n"
        "exit 127\n"
    )
    return script.encode("utf-8")


def _render_consult_shim(leader: str, src_dir: Path) -> str:
    return (
        '"""Managed by dual-ai-swarm installer. Portable self-healing delegate to unified dual_ai engine."""\n'
        "from __future__ import annotations\n"
        "import os\n"
        "from pathlib import Path\n"
        "import sys\n\n"
        "sys.dont_write_bytecode = True\n"
        f"_SRC = Path({str(src_dir)!r})\n"
        "if (_SRC / 'dual_ai' / '__init__.py').is_file() and str(_SRC) not in sys.path:\n"
        "    sys.path.insert(0, str(_SRC))\n\n"
        "try:\n"
        "    from dual_ai.cli import main\n"
        "except ImportError:\n"
        "    _home = Path(os.environ.get('DUAL_AI_HOME') or (Path.home() / '.dual-ai'))\n"
        "    _bs = _home / 'bootstrap_state.json'\n"
        "    if _bs.is_file():\n"
        "        import json\n"
        "        _hint = Path(str((json.loads(_bs.read_text(encoding='utf-8')) or {}).get('src_dir') or ''))\n"
        "        if (_hint / 'dual_ai' / '__init__.py').is_file() and str(_hint) not in sys.path:\n"
        "            sys.path.insert(0, str(_hint))\n"
        "    from dual_ai.cli import main\n\n\n"
        'if __name__ == "__main__":\n'
        f"    main(default_leader={leader!r})\n"
    )


def _render_skill_md(host: str, router_rel_expr: str, posix_router_expr: str = "") -> str:
    titles = {
        "antigravity": ("Antigravity 负责的多模型协作（Dual AI Swarm）", "在 Antigravity 主持下协调 Codex、Claude、Gemini 及自定义中转站。"),
        "codex": ("Codex 负责的多模型协作（Dual AI Swarm）", "在 Codex 里协调 Gemini、Claude 及自定义中转站，支持盲评与 Swarm 流水线。"),
        "claude": ("Claude Code 负责的多模型协作（Dual AI Swarm）", "在 Claude Code 里协调 Codex、Gemini 及自定义中转站。"),
        "gemini": ("Gemini CLI 负责的多模型协作（Dual AI Swarm）", "在 Gemini CLI 里协调 Codex、Claude 及自定义中转站。"),
    }
    title, desc = titles.get(host, ("Dual AI Swarm", "多模型协作技能。"))
    current_hint = " `--current neon`" if host == "antigravity" else f" `--current {host} --leader {host}`"
    posix_current = " --current neon" if host == "antigravity" else f" --current {host} --leader {host}"
    posix_path = posix_router_expr or f"$HOME/.{host}/skills/dual-ai/scripts/consult.py"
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
            "\n### Codex 双向无缝联动（MCP 直调 Gemini/Claude + 跨轮黑板接力）\n"
            "- **优先直接调用 Dual AI MCP 工具**（安装器已自动注册 `dual-ai` MCP）：直接调用 `dual_ai_consult` / `dual_ai_debate` / `dual_ai_swarm` 召唤 Gemini / Claude 参与盲评或方案复核；服务端自动识别 Codex 宿主、排除 Codex 自调并共享当前工作区 Git 状态与同会话协作黑板。\n"
            "- **未启用 MCP 时的跨平台 CLI 回退**：直接使用下方脚本（`scripts/consult.py` 或 `~/.dual-ai/bin/dual-ai`），并传入 `--current codex --leader codex`。\n"
            "- **实时星图与热力图同步**：Dual AI 本地守护网关以只读方式观察 `~/.codex/sessions/**/*.jsonl`（不手写篡改 `~/.codex/config.toml`、不存对话正文），自动将 Codex 实时推理节点点亮到悬浮窗星图并汇总 Token 至热力图。\n"
        )
    elif host == "claude":
        extra_mcp_note = (
            "\n### Claude Code 双向无缝联动（MCP 直调 Codex/Gemini + 跨轮黑板接力）\n"
            "- **优先直接调用 Dual AI MCP 工具**（若已注册 `dual-ai` MCP）：直接调用 `dual_ai_consult` / `dual_ai_debate` / `dual_ai_swarm`（传入 `current=\"opus\"` 或 `\"sonnet\"`）召唤 Codex / Gemini 协同实现与交叉审查。\n"
            "- **CLI 回退与星图首帧联动**：发起 `/dual-ai` 任务时，可运行 `dual-ai emit start --leader claude --brief \"...\"` 点亮桌面星图，阶段推进运行 `dual-ai emit phase` / `complete`。\n"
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

## 调用方式（优先使用已注册的 `dual_ai_consult` / `dual_ai_debate` / `dual_ai_swarm` MCP 工具；CLI 跨平台回退如下）

### Windows (PowerShell)
```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$router = {router_rel_expr}
@'
请提供最小修复与边界验收用例。
'@ | python -B -X utf8 $router debug{current_hint} --file 'src/example.py'
```

### macOS / Linux (POSIX Shell)
```sh
if [ -x "$HOME/.dual-ai/bin/dual-ai" ]; then
  "$HOME/.dual-ai/bin/dual-ai" debug{posix_current} --file 'src/example.py' <<'EOF'
请提供最小修复与边界验收用例。
EOF
else
  python3 -B -X utf8 "{posix_path}" debug{posix_current} --file 'src/example.py' <<'EOF'
请提供最小修复与边界验收用例。
EOF
fi
```

### 支持模式
- 单次智能路由：`auto` / `ask` / `extract` / `research` / `architecture` / `build` / `debug` / `review` / `verify` / `write`
- 多模型协作：`debate`（多家族并行盲评）、`swarm`（`PLAN → ROUTE → REVIEW → VERIFY` 多节点接力流水线）
- **Goal 目标闭环（v1.3.0 通往自主智能 L1→L4）**：`dual-ai goal` / `dual_ai_goal`（冻结可证伪目标契约 → 2 轴歧义/风险门控 → 跨家族盲解与对抗审查 → 预算有界定向修正 → `action="verify"` 本机 `HOST_EXEC` 实测绑定 `tree_digest`；负责人转述时**必须原样保留** `must_disclose`，绝不将 `UNVERIFIED` 合议夸大为已通过测试！）
- 状态、记忆与可视化：`status`（查看所有发现模型与余量）、`memory`（只读查看结构化经验与实测路由样本，批准/停用仅限本地 CLI 或 UI）、`hud`（手动拉起/置顶悬浮星图）
{extra_mcp_note}
### 动态选型与安全约定
- 自动发现最新可用模型，按任务复杂度和附件体积动态调整思考强度（`low`/`medium`/`high`/`xhigh`），不直接编辑 `~/.codex/config.toml`。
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
        "import os\n"
        "from pathlib import Path\n"
        "import sys\n\n"
        "sys.dont_write_bytecode = True\n"
        f"_SRC = Path({str(src_dir)!r})\n"
        "if (_SRC / 'dual_ai' / '__init__.py').is_file() and str(_SRC) not in sys.path:\n"
        "    sys.path.insert(0, str(_SRC))\n\n"
        'if __name__ == "__main__":\n'
        "    try:\n"
        "        try:\n"
        "            from dual_ai.hooks import run_hook_cli\n"
        "        except ImportError:\n"
        "            _home = Path(os.environ.get('DUAL_AI_HOME') or (Path.home() / '.dual-ai'))\n"
        "            _bs = _home / 'bootstrap_state.json'\n"
        "            if _bs.is_file():\n"
        "                _hint = Path(str((json.loads(_bs.read_text(encoding='utf-8')) or {}).get('src_dir') or ''))\n"
        "                if (_hint / 'dual_ai' / '__init__.py').is_file() and str(_hint) not in sys.path:\n"
        "                    sys.path.insert(0, str(_hint))\n"
        "            from dual_ai.hooks import run_hook_cli\n"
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
        plan.append(
            (
                "antigravity",
                base / "SKILL.md",
                _render_skill_md(
                    "antigravity",
                    "Join-Path $env:USERPROFILE '.gemini\\config\\skills\\dual-ai\\scripts\\consult.py'",
                    "$HOME/.gemini/config/skills/dual-ai/scripts/consult.py",
                ),
            )
        )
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
        plan.append(
            (
                "codex",
                base / "SKILL.md",
                _render_skill_md(
                    "codex",
                    "Join-Path $env:USERPROFILE '.codex\\skills\\dual-ai\\scripts\\consult.py'",
                    "$HOME/.codex/skills/dual-ai/scripts/consult.py",
                ),
            )
        )
        plan.append(("codex", base / "scripts" / "consult.py", _render_consult_shim("codex", src_dir)))

    if "claude" in targets:
        base = user_home / ".claude" / "skills" / "dual-ai"
        plan.append(
            (
                "claude",
                base / "SKILL.md",
                _render_skill_md(
                    "claude",
                    "Join-Path $env:USERPROFILE '.claude\\skills\\dual-ai\\scripts\\consult.py'",
                    "$HOME/.claude/skills/dual-ai/scripts/consult.py",
                ),
            )
        )
        plan.append(("claude", base / "scripts" / "consult.py", _render_consult_shim("claude", src_dir)))

    if "gemini" in targets:
        base = user_home / ".gemini" / "skills" / "dual-ai"
        plan.append(
            (
                "gemini",
                base / "SKILL.md",
                _render_skill_md(
                    "gemini",
                    "Join-Path $env:USERPROFILE '.gemini\\skills\\dual-ai\\scripts\\consult.py'",
                    "$HOME/.gemini/skills/dual-ai/scripts/consult.py",
                ),
            )
        )
        plan.append(("gemini", base / "scripts" / "consult.py", _render_consult_shim("gemini", src_dir)))
        plan.append(("gemini", base / "scripts" / "hook_runner.py", _render_hook_runner_shim(src_dir, host="gemini-cli")))

    if "mcp" in targets:
        dai_home = _effective_dual_ai_home(home)
        plan.append(("mcp", dai_home / "mcp-snippet.json", _render_mcp_snippet(src_dir)))
        plan.append(("mcp", dai_home / "bin" / "dual-ai.cmd", _render_stable_launcher_cmd(sys.executable, src_dir)))
        plan.append(("mcp", dai_home / "bin" / "dual-ai", _render_stable_launcher_sh(sys.executable, src_dir)))

    return plan


def _run_host_cli_quiet(command: list[str], *, timeout_sec: float = 12.0, home: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run an official host CLI (`codex mcp ...` / `claude mcp ...`) non-interactively with tree cleanup."""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if home is not None:
        env["HOME"] = str(home)
        env["USERPROFILE"] = str(home)
        env["CODEX_HOME"] = str(home / ".codex")
    kwargs: dict[str, Any] = {
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(command, **kwargs)
    try:
        out, err = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=4,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                )
            else:
                proc.kill()
        except Exception:
            pass
        raise
    return subprocess.CompletedProcess(command, proc.returncode, out or "", err or "")


def _command_executable_valid(cmd_val: Any) -> bool:
    s = str(cmd_val or "").strip()
    if not s:
        return False
    p = Path(s)
    if p.is_file():
        return True
    return bool(shutil.which(s))


def _entry_has_ownership_and_fresh_src(entry: dict[str, Any]) -> tuple[bool, bool]:
    """Return `(is_ours, is_healthy)` verifying `_OWNERSHIP_MARKER` in `args` and fresh `PYTHONPATH`."""
    raw_args = entry.get("args")
    args_list = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
    is_ours = any(_OWNERSHIP_MARKER == a or a.endswith(f".{_OWNERSHIP_MARKER}") for a in args_list)
    if not is_ours:
        return False, False
    if not _command_executable_valid(entry.get("command")):
        return True, False
    env_map = entry.get("env")
    if isinstance(env_map, dict) and "PYTHONPATH" in env_map:
        raw_pp = str(env_map.get("PYTHONPATH") or "").strip()
        expected_src = _package_src_dir()
        if (expected_src / "dual_ai" / "__init__.py").is_file():
            try:
                if not raw_pp or Path(raw_pp).resolve() != expected_src.resolve():
                    return True, False
            except OSError:
                return True, False
    return True, True


def _inspect_codex_mcp_ownership(user_home: Path) -> tuple[str, dict[str, Any]]:
    """Return ('missing' | 'ours_healthy' | 'ours_stale' | 'conflict_user_owned', entry)."""
    cfg_path = user_home / ".codex" / "config.toml"
    if not cfg_path.is_file():
        return "missing", {}
    try:
        codex_cfg = read_codex_toml_readonly(cfg_path)
    except Exception:
        return "missing", {}
    mcps = codex_cfg.get("mcp_servers")
    if not isinstance(mcps, dict):
        return "missing", {}
    key_used = "dual-ai" if "dual-ai" in mcps else ("dual-ai-swarm" if "dual-ai-swarm" in mcps else "")
    if not key_used:
        return "missing", {}
    entry = mcps.get(key_used)
    if not isinstance(entry, dict):
        return ("conflict_user_owned", {}) if key_used == "dual-ai" else ("missing", {})
    with_key = dict(entry)
    with_key["_mcp_key"] = key_used
    is_ours, is_healthy = _entry_has_ownership_and_fresh_src(entry)
    if not is_ours:
        return ("conflict_user_owned", with_key) if key_used == "dual-ai" else ("missing", {})
    return ("ours_healthy" if is_healthy else "ours_stale"), with_key


def _inspect_claude_mcp_ownership(user_home: Path) -> tuple[str, dict[str, Any]]:
    """Return ('missing' | 'ours_healthy' | 'ours_stale' | 'conflict_user_owned', entry)."""
    cfg_path = user_home / ".claude.json"
    if not cfg_path.is_file():
        return "missing", {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return "missing", {}
    if not isinstance(data, dict):
        return "missing", {}
    mcps = data.get("mcpServers")
    if not isinstance(mcps, dict) or "dual-ai" not in mcps:
        return "missing", {}
    entry = mcps.get("dual-ai")
    if not isinstance(entry, dict):
        return "conflict_user_owned", {}
    is_ours, is_healthy = _entry_has_ownership_and_fresh_src(entry)
    if not is_ours:
        return "conflict_user_owned", entry
    return ("ours_healthy" if is_healthy else "ours_stale"), entry


def register_host_mcps(
    targets: list[str] | tuple[str, ...] = ALL_TARGETS,
    *,
    home: Path | None = None,
) -> dict[str, Any]:
    """Idempotently register bidirectional `dual-ai` MCP server into installed host CLIs with ownership guards."""
    user_home = home or Path.home()
    src_dir = _package_src_dir()
    py_exe = sys.executable
    results: dict[str, dict[str, Any]] = {}
    owned_hosts: list[str] = []

    if "codex" in targets:
        codex_bin = detect_cli_binary("codex")
        state, old_entry = _inspect_codex_mcp_ownership(user_home)
        if state == "conflict_user_owned":
            results["codex"] = {"ok": True, "status": "skipped_user_owned"}
        elif state == "ours_healthy":
            results["codex"] = {"ok": True, "status": "already_registered"}
            owned_hosts.append("codex")
        elif not codex_bin:
            results["codex"] = {"ok": True, "status": "cli_not_installed"}
        else:
            try:
                if state == "ours_stale":
                    stale_key = str(old_entry.get("_mcp_key") or "dual-ai")
                    _run_host_cli_quiet([codex_bin, "mcp", "remove", stale_key], timeout_sec=8.0, home=home)
                add_cmd = [
                    codex_bin,
                    "mcp",
                    "add",
                    "dual-ai",
                    "--env",
                    "DUAL_AI_LEADER=codex",
                    "--env",
                    f"PYTHONPATH={src_dir}",
                    "--",
                    py_exe,
                    "-B",
                    "-X",
                    "utf8",
                    "-m",
                    "dual_ai.mcp_server",
                ]
                res = _run_host_cli_quiet(add_cmd, timeout_sec=12.0, home=home)
                after_state, _ = _inspect_codex_mcp_ownership(user_home)
                if res.returncode == 0 or after_state == "ours_healthy":
                    results["codex"] = {"ok": True, "status": "registered"}
                    owned_hosts.append("codex")
                else:
                    err = redact_secrets((res.stderr or res.stdout or "").strip())[:180]
                    results["codex"] = {"ok": False, "status": "failed", "error": err or f"exit {res.returncode}"}
            except Exception as exc:
                results["codex"] = {"ok": False, "status": "failed", "error": redact_secrets(str(exc))[:180]}

    if "claude" in targets:
        claude_bin = detect_cli_binary("claude")
        state, _ = _inspect_claude_mcp_ownership(user_home)
        if state == "conflict_user_owned":
            results["claude"] = {"ok": True, "status": "skipped_user_owned"}
        elif state == "ours_healthy":
            results["claude"] = {"ok": True, "status": "already_registered"}
            owned_hosts.append("claude")
        elif not claude_bin:
            results["claude"] = {"ok": True, "status": "cli_not_installed"}
        else:
            try:
                if state == "ours_stale":
                    _run_host_cli_quiet([claude_bin, "mcp", "remove", "--scope", "user", "dual-ai"], timeout_sec=8.0, home=home)
                add_cmd = [
                    claude_bin,
                    "mcp",
                    "add",
                    "--scope",
                    "user",
                    "-e",
                    "DUAL_AI_LEADER=claude",
                    "-e",
                    f"PYTHONPATH={src_dir}",
                    "dual-ai",
                    "--",
                    py_exe,
                    "-B",
                    "-X",
                    "utf8",
                    "-m",
                    "dual_ai.mcp_server",
                ]
                res = _run_host_cli_quiet(add_cmd, timeout_sec=12.0, home=home)
                after_state, _ = _inspect_claude_mcp_ownership(user_home)
                if res.returncode == 0 or after_state == "ours_healthy":
                    results["claude"] = {"ok": True, "status": "registered"}
                    owned_hosts.append("claude")
                else:
                    err = redact_secrets((res.stderr or res.stdout or "").strip())[:180]
                    results["claude"] = {"ok": False, "status": "failed", "error": err or f"exit {res.returncode}"}
            except Exception as exc:
                results["claude"] = {"ok": False, "status": "failed", "error": redact_secrets(str(exc))[:180]}

    return {"results": results, "owned_hosts": owned_hosts}


def _unregister_owned_host_mcps(owned_hosts: list[str], *, home: Path | None = None) -> dict[str, str]:
    """Remove only host MCP entries that were created by Dual AI and still carry our ownership marker."""
    user_home = home or Path.home()
    removed: dict[str, str] = {}
    if "codex" in owned_hosts:
        state, entry = _inspect_codex_mcp_ownership(user_home)
        if state in ("ours_healthy", "ours_stale"):
            codex_bin = detect_cli_binary("codex")
            if codex_bin:
                try:
                    rm_key = str(entry.get("_mcp_key") or "dual-ai")
                    res = _run_host_cli_quiet([codex_bin, "mcp", "remove", rm_key], timeout_sec=10.0, home=home)
                    removed["codex"] = "removed" if res.returncode == 0 else f"exit_{res.returncode}"
                except Exception as exc:
                    removed["codex"] = f"error:{redact_secrets(str(exc))[:80]}"
        elif state == "conflict_user_owned":
            removed["codex"] = "skipped_modified_by_user"

    if "claude" in owned_hosts:
        state, _ = _inspect_claude_mcp_ownership(user_home)
        if state in ("ours_healthy", "ours_stale"):
            claude_bin = detect_cli_binary("claude")
            if claude_bin:
                try:
                    res = _run_host_cli_quiet(
                        [claude_bin, "mcp", "remove", "--scope", "user", "dual-ai"],
                        timeout_sec=10.0,
                        home=home,
                    )
                    removed["claude"] = "removed" if res.returncode == 0 else f"exit_{res.returncode}"
                except Exception as exc:
                    removed["claude"] = f"error:{redact_secrets(str(exc))[:80]}"
        elif state == "conflict_user_owned":
            removed["claude"] = "skipped_modified_by_user"
    return removed


def write_gateway_endpoint_files(
    *,
    host: str = "127.0.0.1",
    port: int = DEFAULT_GATEWAY_PORT,
    home_dir: Path | None = None,
) -> dict[str, str]:
    """Write secret-free loopback discovery files (`endpoint.env`, `endpoint.ps1`, `endpoint.sh`)."""
    dai_home = home_dir or get_dual_ai_home()
    dai_home.mkdir(parents=True, exist_ok=True)
    safe_host = "127.0.0.1" if host not in ("127.0.0.1", "localhost") else host
    safe_port = int(port or DEFAULT_GATEWAY_PORT)
    base = f"http://{safe_host}:{safe_port}"

    files: dict[str, tuple[Path, str]] = {
        "env": (
            dai_home / "endpoint.env",
            (
                f"DUAL_AI_GATEWAY_URL={base}\n"
                f"DUAL_AI_OPENAI_BASE_URL={base}/v1\n"
                f"DUAL_AI_ANTHROPIC_BASE_URL={base}\n"
                f"DUAL_AI_GEMINI_BASE_URL={base}/v1beta\n"
            ),
        ),
        "ps1": (
            dai_home / "endpoint.ps1",
            (
                f"$env:DUAL_AI_GATEWAY_URL = '{base}'\n"
                f"$env:DUAL_AI_OPENAI_BASE_URL = '{base}/v1'\n"
                f"$env:DUAL_AI_ANTHROPIC_BASE_URL = '{base}'\n"
                f"$env:DUAL_AI_GEMINI_BASE_URL = '{base}/v1beta'\n"
            ),
        ),
        "sh": (
            dai_home / "endpoint.sh",
            (
                f"export DUAL_AI_GATEWAY_URL='{base}'\n"
                f"export DUAL_AI_OPENAI_BASE_URL='{base}/v1'\n"
                f"export DUAL_AI_ANTHROPIC_BASE_URL='{base}'\n"
                f"export DUAL_AI_GEMINI_BASE_URL='{base}/v1beta'\n"
            ),
        ),
    }
    written: dict[str, str] = {}
    for key, (fpath, content) in files.items():
        tmp = fpath.with_name(f".{fpath.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(content, encoding="utf-8")
            if os.name != "nt":
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
            tmp.replace(fpath)
            written[key] = str(fpath)
        except Exception:
            tmp.unlink(missing_ok=True)
    return written


def install_hosts(
    targets: list[str] | tuple[str, ...] = ALL_TARGETS,
    *,
    dry_run: bool = False,
    home: Path | None = None,
    link_mcp: bool | None = None,
) -> dict[str, Any]:
    """Install Dual AI skills/shims safely with full transaction lock, backup, manifest, and optional MCP linkage."""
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

    do_link_mcp = (home is None) if link_mcp is None else bool(link_mcp)
    dai_home = _effective_dual_ai_home(home)

    with _install_mutex(home):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        backup_root = dai_home / "backups" / f"{stamp}_{uuid.uuid4().hex[:8]}"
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

        mpath = _manifest_path(home)
        mpath.parent.mkdir(parents=True, exist_ok=True)
        # Preserve original pre-Dual-AI baseline (existed + original backup) across repeat installs / upgrades
        # so `dual-ai uninstall` always cleanly removes files originally created by Dual AI.
        prev_manifest_raw: str | None = None
        prev_by_path: dict[str, dict[str, Any]] = {}
        prev_targets: list[str] = []
        prev_mcp_owned: list[str] = []
        if mpath.is_file():
            try:
                prev_manifest_raw = mpath.read_text(encoding="utf-8")
                prev = json.loads(prev_manifest_raw)
                if isinstance(prev.get("targets"), list):
                    prev_targets = [str(t) for t in prev["targets"] if str(t) in ALL_TARGETS]
                if isinstance(prev.get("mcp_registrations"), list):
                    prev_mcp_owned = [str(h) for h in prev["mcp_registrations"] if str(h) in ("codex", "claude")]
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
        manifest: dict[str, Any] = {
            "installed_at": stamp,
            "status": "in_progress",
            "targets": all_installed_targets,
            "mcp_registrations": prev_mcp_owned,
            "records": merged_records,
        }

        def _write_manifest_unlocked(obj: dict[str, Any]) -> None:
            tmp_m = mpath.with_name(f".{mpath.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                tmp_m.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                tmp_m.replace(mpath)
            except Exception:
                tmp_m.unlink(missing_ok=True)
                raise

        _write_manifest_unlocked(manifest)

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
                    if os.name != "nt" and path.name == "dual-ai" and path.parent.name == "bin":
                        try:
                            os.chmod(tmp_path, 0o755)
                        except OSError:
                            pass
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
            if prev_manifest_raw is not None:
                try:
                    tmp_restore = mpath.with_name(f".{mpath.name}.{os.getpid()}.restore.tmp")
                    tmp_restore.write_text(prev_manifest_raw, encoding="utf-8")
                    tmp_restore.replace(mpath)
                except Exception:
                    pass
            else:
                mpath.unlink(missing_ok=True)
            raise

        mcp_linkage: dict[str, Any] = {}
        if do_link_mcp:
            mcp_res = register_host_mcps(valid, home=home)
            mcp_linkage = mcp_res.get("results") or {}
            owned_now = list(dict.fromkeys([*prev_mcp_owned, *(mcp_res.get("owned_hosts") or ())]))
            manifest["mcp_registrations"] = owned_now

        manifest["status"] = "completed"
        _write_manifest_unlocked(manifest)

        # Clear any prior user-uninstall suppression marker since install was explicitly executed
        bs_path = _bootstrap_state_path(home)
        if bs_path.is_file():
            try:
                bs_data = json.loads(bs_path.read_text(encoding="utf-8"))
                if isinstance(bs_data, dict) and bs_data.get("uninstalled_by_user"):
                    bs_data["uninstalled_by_user"] = False
                    bs_data["src_dir"] = str(_package_src_dir())
                    bs_path.write_text(json.dumps(bs_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            except Exception:
                pass

    if do_link_mcp and home is None:
        try:
            from dual_ai.gateway import invalidate_linkage_cache

            invalidate_linkage_cache()
        except Exception:
            pass

    out: dict[str, Any] = {
        "ok": True,
        "installed_at": stamp,
        "manifest": str(mpath),
        "backup_dir": str(backup_root),
        "records": records,
    }
    if mcp_linkage:
        out["mcp_linkage"] = mcp_linkage
    return out


def uninstall_hosts(*, rollback: bool = True, home: Path | None = None) -> dict[str, Any]:
    """Undo installed host shims and Dual-AI-owned MCP registrations with strict allowlist verification."""
    dai_home = _effective_dual_ai_home(home)
    with _install_mutex(home):
        mpath = _manifest_path(home)
        if not mpath.is_file():
            return {"ok": False, "error": "未找到安装清单 install_manifest.json，无需回滚。"}
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        records = manifest.get("records") or ()
        owned_mcps = [
            str(h) for h in (manifest.get("mcp_registrations") or ()) if str(h) in ("codex", "claude")
        ]

        # Recompute legal install scope dynamically (never blindly trust arbitrary paths from manifest!)
        allowed_paths = {p.resolve() for _, p, _ in _plan_host_files(list(ALL_TARGETS), home=home)}
        backups_root = (dai_home / "backups").resolve()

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

        mcp_unlinked: dict[str, str] = {}
        if owned_mcps:
            mcp_unlinked = _unregister_owned_host_mcps(owned_mcps, home=home)

        mpath.unlink(missing_ok=True)

        # Record explicit uninstall flag so silent background Desktop bootstrap respects user intent!
        bs_path = _bootstrap_state_path(home)
        try:
            bs_path.parent.mkdir(parents=True, exist_ok=True)
            bs_path.write_text(
                json.dumps({"uninstalled_by_user": True, "uninstalled_at": time.time()}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except Exception:
            pass

    if owned_mcps and home is None:
        try:
            from dual_ai.gateway import invalidate_linkage_cache

            invalidate_linkage_cache()
        except Exception:
            pass

    out: dict[str, Any] = {"ok": True, "restored": restored, "removed": removed}
    if mcp_unlinked:
        out["mcp_unlinked"] = mcp_unlinked
    return out


def bootstrap_environment(
    *,
    force: bool = False,
    start_gateway: bool = True,
    link_mcp: bool = True,
    home: Path | None = None,
) -> dict[str, Any]:
    """Zero-touch cross-machine self-bootstrap (idempotent, <5ms fast-path when already healthy).

    Automatically:
    1. Respects user opt-out (`sync.auto_bootstrap_hosts=False`) and `dual-ai uninstall` unless `force=True`.
    2. Installs/refreshes all host skills, Antigravity plugin/hooks, stable launchers, and bidirectional MCPs.
    3. Discovers & imports local subscription CLIs / local gateways safely (without enabling paid env API keys).
    4. Starts the local tri-protocol gateway (`127.0.0.1:17420`) and writes `endpoint.{env,ps1,sh}`.
    """
    user_home = home or Path.home()
    dai_home = _effective_dual_ai_home(home)
    bs_path = _bootstrap_state_path(home)

    with _install_mutex(home):
        cfg = load_config()
        sync_cfg = cfg.get("sync") or {}
        gw_cfg = cfg.get("gateway") or {}
        gw_host = str(gw_cfg.get("host") or "127.0.0.1")
        gw_port = int(gw_cfg.get("port") or DEFAULT_GATEWAY_PORT)

        now = time.time()
        prev_bs: dict[str, Any] = {}
        if bs_path.is_file():
            try:
                loaded = json.loads(bs_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    prev_bs = loaded
            except Exception:
                prev_bs = {}

        if not force:
            if not bool(sync_cfg.get("auto_bootstrap_hosts", True)):
                return {"ok": True, "skipped": "disabled_in_settings"}
            if bool(prev_bs.get("uninstalled_by_user", False)):
                return {"ok": True, "skipped": "uninstalled_by_user"}
            backoff_until = float(prev_bs.get("backoff_until") or 0.0)
            if backoff_until > now:
                return {"ok": True, "skipped": "backoff_active", "retry_after_sec": int(backoff_until - now)}

        codex_bin = detect_cli_binary("codex") or ""
        claude_bin = detect_cli_binary("claude") or ""
        agy_bin = detect_cli_binary("agy") or ""
        gemini_bin = detect_cli_binary("gemini") or ""
        src_dir = _package_src_dir()
        fingerprint = {
            "version": __version__,
            "python_exe": sys.executable,
            "src_dir": str(src_dir),
            "codex_bin": codex_bin,
            "claude_bin": claude_bin,
            "agy_bin": agy_bin,
            "gemini_bin": gemini_bin,
        }

        plugin_manifest = user_home / ".gemini" / "config" / "plugins" / "dual-ai-swarm" / "plugin.json"
        codex_state, _ = _inspect_codex_mcp_ownership(user_home) if codex_bin else ("not_installed", {})
        claude_state, _ = _inspect_claude_mcp_ownership(user_home) if claude_bin else ("not_installed", {})
        mcps_healthy = (not link_mcp) or (
            codex_state in ("ours_healthy", "conflict_user_owned", "not_installed")
            and claude_state in ("ours_healthy", "conflict_user_owned", "not_installed")
        )
        shims_healthy = (
            plugin_manifest.is_file()
            and (user_home / ".codex" / "skills" / "dual-ai" / "SKILL.md").is_file()
            and (dai_home / "bin" / ("dual-ai.cmd" if os.name == "nt" else "dual-ai")).is_file()
            and bool(cfg.get("providers"))
        )

        need_host_sync = force or (prev_bs.get("fingerprint") != fingerprint) or (not mcps_healthy) or (not shims_healthy)
        install_res: dict[str, Any] = {}
        discover_res: dict[str, Any] = {}
        had_failure = False

        if need_host_sync:
            try:
                install_res = install_hosts(list(ALL_TARGETS), home=home, link_mcp=link_mcp)
                for h_res in (install_res.get("mcp_linkage") or {}).values():
                    if isinstance(h_res, dict) and not h_res.get("ok", True):
                        had_failure = True
            except Exception as exc:
                had_failure = True
                install_res = {"ok": False, "error": redact_secrets(str(exc))[:180]}

            if home is None or get_dual_ai_home().resolve() == dai_home.resolve():
                try:
                    from dual_ai.provider_store import discover_local_providers

                    discover_res = discover_local_providers(import_missing=True, safe_auto_bootstrap=True)
                except Exception as exc:
                    discover_res = {"ok": False, "error": redact_secrets(str(exc))[:180]}

        endpoint_files = write_gateway_endpoint_files(host=gw_host, port=gw_port, home_dir=dai_home)

        runtime_info: dict[str, Any] = {}
        if start_gateway and home is None:
            try:
                from dual_ai.gateway import ensure_gateway_running

                runtime_info = ensure_gateway_running()
                live_gw = runtime_info.get("gateway") if isinstance(runtime_info, dict) else None
                if isinstance(live_gw, dict) and live_gw.get("running"):
                    endpoint_files = write_gateway_endpoint_files(
                        host=str(live_gw.get("host") or gw_host),
                        port=int(live_gw.get("port") or gw_port),
                        home_dir=dai_home,
                    )
            except Exception as exc:
                runtime_info = {"error": redact_secrets(str(exc))[:180]}

        fail_count = int(prev_bs.get("fail_count") or 0) + 1 if had_failure else 0
        backoff_sec = min(1800, 30 * (2 ** max(0, fail_count - 1))) if had_failure else 0
        new_bs = {
            "bootstrapped_at": now,
            "uninstalled_by_user": False,
            "src_dir": str(src_dir),
            "fingerprint": fingerprint,
            "fail_count": fail_count,
            "backoff_until": (now + backoff_sec) if backoff_sec else 0.0,
            "endpoint_files": endpoint_files,
        }
        try:
            bs_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_bs = bs_path.with_name(f".{bs_path.name}.{os.getpid()}.tmp")
            tmp_bs.write_text(json.dumps(new_bs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp_bs.replace(bs_path)
        except Exception:
            pass

    return {
        "ok": not had_failure,
        "synced_hosts": need_host_sync,
        "install": install_res,
        "discovered": discover_res,
        "endpoint_files": endpoint_files,
        "runtime": runtime_info,
    }
