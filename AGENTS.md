# AGENTS.md — Dual AI Swarm 隐性工程约束与红线

本文件仅记录代码中不易直接看出的架构红线、历史高频坑点与必跑验收门禁。

## 1. 安全与配置红线（零例外）
- **严禁启用付费额外积分**：Google / Antigravity 侧必须保持 `useG1Credits=false`、`allow_paid_fallback=False`（除非用户在单次配置中显式开启自有 API 渠道回退），绝不静默切换付费 API。
- **严禁手写篡改 `~/.codex/config.toml`**：读取 Codex 配置仅限只读解析（`read_codex_toml_readonly`）；如需为 Codex 注册 `dual-ai` MCP，必须调用官方 `codex mcp add` / `codex mcp remove` 命令并记录到 `install_manifest.json`，绝不用字符串拼接改写用户的 `config.toml` 或覆盖 `model_provider`。
- **全链路脱敏与路径沙箱**：任何跨模型共享文本、黑板缓存、HUD 事件、MCP 返回值必须经过 `redact_secrets` / `redact_obj`；`load_safe_materials` 必须拒绝 `$HOME` 根目录、系统目录、符号链接逃逸与 `.env`/私钥文件。
- **Admin RPC 白名单隔离**：`src/dual_ai/admin_rpc.py` 与 `desktop/src-tauri/src/lib.rs` (`is_admin_rpc_eligible`) 仅允许无副作用/纯状态查询走进程内回环 RPC；涉及重启网关、升级安装或任意子命令（如 `memory verify-run`）必须精确 token 匹配拦截，防止 `argparse` 前缀缩写绕过。

## 2. 技术栈与分层边界
- **Python 引擎零第三方强依赖**：`src/dual_ai/` 仅使用 Python 3.10+ 标准库；Windows 下执行 Python 命令统一带 `-B -X utf8`。
- **叶子模块禁止反向依赖**：`types.py`、`security.py`、`minisign.py`、`gateway_resilience.py`、`gateway_translate.py`、`sse_tap.py`（及新增纯原语模块）严禁反向 `import` `gateway`、`cli`、`mcp_server`、`hud`、`orchestrator`、`goal_engine`（由 `tests/test_arch_guardrails.py` 静态强校验）。
- **单源前端三端同步**：所有 UI 源码位于 `apps/mcp-app/src/`。任何前端改动后必须执行 `npm --prefix apps/mcp-app run build`，同步生成 Antigravity MCP App、Web HUD (`src/dual_ai/hud/static/`) 与 Tauri Desktop (`desktop/dist/`) 三端单文件产物，严禁直接手改构建产物。
- **动画可访问性防坑**：Windows 关闭系统窗口动画（`MinAnimate = 0`）会使 WebView2 触发 `prefers-reduced-motion: reduce`；核心路由光束、思考态波纹与胶囊边框流光须保留轻量呼吸反馈，不得被一刀切归零。

## 3. 构建与交付前必跑门禁（防回归硬锁）
每次改动代码后、向用户交付前，**必须**执行统一门禁脚本 `scripts/check.ps1`（涵盖前端测试与三端同步构建、全包 AST 导入与闭包变量静态校验、Python/Rust Admin RPC 白名单一致性校验、6 处版本号同步校验、全量 `pytest` 与 Rust 单测）：
```powershell
# 一键全量门禁（0=PASS / 1=FAIL，交付前必跑）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1 -Mode Full

# 若改动了 desktop/src-tauri/ 或发版，额外编译并热同步桌面端 Release 二进制
cargo build --manifest-path desktop/src-tauri/Cargo.toml --release
```
