# Dual AI · SWARM

> **拿来即用的开源多模型协作编排器 + 实时置顶星图悬浮窗 HUD**  
> 统一调度 **官方 CLI / 订阅账号 OAuth / 各类中转站 & API / 本地 Ollama**，支持**动态发现最新模型**、**任务复杂度自适应思考强度**、**盲评并行 Debate**、**四阶段 Swarm 流水线**与**标准 MCP Server**。

[English Documentation → README_EN.md](./README_EN.md)

---

## 核心亮点

1. **三类渠道全打通（谁都能直接用）**
   - **官方 CLI & 订阅账号授权（OAuth）**：直接复用本机已登录的 **Codex CLI**（ChatGPT 订阅 / 自定义网关）、**Antigravity CLI (`agy`)**（Google / Claude 订阅，严格锁定 `useG1Credits=false`）、**Claude Code CLI (`claude`)**、**Gemini CLI (`gemini`)**。
   - **通用中转站 & HTTP API**：原生支持 **OpenAI 兼容**（Sub2API / OneAPI / NewAPI / OpenRouter / DeepSeek / Groq / 本地 Ollama & vLLM，同时支持 `responses` 与 `chat/completions`）、**Anthropic 兼容**（`/v1/messages` + Extended Thinking）、**Gemini REST API**（`/v1beta/models` 请求头鉴权，密钥绝不进 URL）。
   - **本机回环网关**：支持 `127.0.0.1` 本地代理（如 `magpie` / Ollama）。
2. **动态模型发现 + 任务自适应思考强度（免手改配置）**
   - 每次调用实时从 `/v1/models`、`models_cache.json` 与 `agy models` 发现最新可用版本，不再写死模型版本号，也不修改 `~/.codex/config.toml`。
   - 按任务模式、附件数与上下文长度自动决定 **旗舰 / 高速大窗** 与思考强度（`low` / `medium` / `high` / `xhigh`），超大附件自动切 500K 窗口主力防截断。
3. **零命令行双形态实时可视化（IDE 原生插件 + 跨平台跨屏桌面托盘应用）**
   - **形态 1 — Antigravity 原生 MCP App 插件（SEP-1865）**：`dual-ai install` 自动安装到 `~/.gemini/config/plugins/dual-ai-swarm/`，支持**对话内卡片**、**右侧边栏 `+` 菜单**与**左侧全局导航入口**，彻底免命令行、免弹窗直接查看星图！
   - **形态 2 — Tauri 2 + Rust 独立跨平台跨屏桌面托盘客户端 (`desktop/`)**：支持 **Windows / macOS / Linux**，双击启动零黑框、原生系统托盘常驻、支持三端开机自启、**多显示器跨屏感知**（副屏拖放后就地居中展开/右下角胶囊折叠、支持一键 `⇄ 切屏`、自动适配混合 DPI 与任务栏 `work_area`）。通过 `~/.dual-ai/events/live.jsonl` 跨沙箱实时监听，无论在 Antigravity、Codex、Claude Code 还是 Cursor 发起 `/dual-ai`，桌面浮窗自动弹出动画，结束后若未悬停/固定则 15 秒自动折叠为当前屏幕右下角迷你胶囊；内置 **`SIMULATION` 零配置演示模式**与历史回放。
4. **三种编排模式**
   - **单次智能路由**：`auto` / `ask` / `extract` / `research` / `architecture` / `build` / `debug` / `review` / `verify` / `write`
   - **盲评并行讨论 (`debate`)**：同一问题并行发往 2–3 个不同模型家族，彼此隔离、互不透露答案。
   - **四阶段流水线 (`swarm`)**：`PLAN → ROUTE → REVIEW → VERIFY` 跨模型接力交叉校验。
5. **安全第一的工程底线**
   - **只读沙箱**：所有受邀协作者仅提供建议，不修改原项目、不递归调用（`DUAL_AI_WORKER=1`）。
   - **渠道指纹锁**：SHA-256 绑定已授权的服务商与端点配置（不锁死单一型号），拒绝未授权重定向与静默切付费服务商。
   - **全链路防泄密**：附件强制项目内相对路径、拒绝 `.env`/私钥/二进制、内容扫描拦截密钥，异常/HUD/MCP 返回统一脱敏。
   - **本机 HUD 防护**：仅监听 `127.0.0.1`，严格校验 `Host` 与 `Origin`，随机随进程会话令牌 `X-DualAI-Token`，禁用通配符 CORS。

---

## 系统架构

```mermaid
flowchart TD
    Hosts["CLI / Antigravity / Codex / Claude Code / Gemini CLI / MCP Clients"] --> Core["Dual AI Orchestrator (consult · debate · swarm)"]
    Core --> Sec["Security Policy (Channel Fingerprint · Secret Redactor · Sandbox)"]
    Core --> Router["Dynamic Discovery & Adaptive Effort Router"]
    Core --> Bus["RunEventBus (JSONL History + Fail-Silent Local IPC)"]
    Router --> CLI["CLI / OAuth Adapters (Codex · Antigravity · Claude · Gemini)"]
    Router --> HTTP["HTTP Relay Adapters (OpenAI · Anthropic · Gemini REST · Ollama)"]
    Bus --> HUD["Localhost SSE Daemon (127.0.0.1:4299, Session Token)"]
    HUD --> Overlay["Always-On-Top Floating Overlay (PyWebView / App Window / Browser)"]
```

---

## 30 秒快速上手

### 1. 安装（Python 3.10+，核心零第三方依赖）

```bash
git clone https://github.com/a757675586/dual-ai.git
cd dual-ai

# 核心模式（零重依赖）
pip install -e .

# 推荐：附带原生无边框置顶悬浮窗（PyWebView）
pip install -e ".[overlay]"
```

也可以免安装直接运行：

```bash
# PowerShell
$env:PYTHONPATH = "$PWD\src"
python -m dual_ai status
```

### 2. 立即体验置顶星图悬浮窗（零配置可先看 SIMULATION）

```bash
dual-ai hud
```

打开后点击右上 **`▶ SIMULATION`** 即可零配置观看完整多模型协作动画；点击 **`⚙ 渠道`** 可在界面内直接查看已检测的 CLI / 账号 / 额度或添加中转站。

---

## 三种接入方式配置指南

### 方式 A：官方 CLI & 订阅账号授权（免 API 费）

只要你本机已安装并登录以下任意 CLI，`dual-ai` **零配置自动识别**：

| 工具 | 登录授权方式 | 安装/登录命令 | 说明 |
|---|---|---|---|
| **Codex CLI** | ChatGPT 订阅 OAuth / 自定义网关 | `codex login` | 复用本机账号或已授权网关，自动按次覆盖 `-m` 与 `model_reasoning_effort`，绝不改动 `~/.codex/config.toml` |
| **Antigravity CLI** | Google / Claude 订阅账号 | `agy login` | 实时解析 `agy models` 最新版本与全档思考强度，强制 `useG1Credits=false` |
| **Claude Code CLI** | Claude Pro / Max OAuth | `claude` | 强制 `--tools ""` 单轮只读 JSON 模式 |
| **Gemini CLI** | Google OAuth | `gemini` | 无头只读 JSON 模式 |

生成纯 CLI 订阅配置：

```bash
dual-ai init --preset cli
dual-ai status
```

### 方式 B：通用中转站 & HTTP API（Sub2API / OneAPI / NewAPI / OpenRouter / DeepSeek / Ollama）

**OpenAI 兼容中转站**（支持自动拉取 `/v1/models` 动态选模型，支持 `chat_completions` 和 `responses` 协议）：

```bash
# 仅在环境变量设置密钥，配置文件只保存环境变量名，绝不存明文 Key！
# PowerShell:
$env:OPENAI_API_KEY = "sk-your-key"

dual-ai init --preset openai-relay \
  --provider-id my-relay \
  --base-url https://your-relay.example.com/v1 \
  --api-key-env OPENAI_API_KEY \
  --wire-api chat_completions
```

**Anthropic 兼容中转站**：

```bash
$env:ANTHROPIC_API_KEY = "sk-ant-your-key"
dual-ai init --preset anthropic-relay \
  --base-url https://api.anthropic.com \
  --api-key-env ANTHROPIC_API_KEY
```

**本地免费 Ollama / vLLM**：

```bash
dual-ai init --preset ollama --base-url http://127.0.0.1:11434/v1
```

更多样例见 [`examples/`](./examples/) 目录（可直接复制修改到 `~/.dual-ai/config.json`）。

### 方式 C：一键安装到各 AI IDE / CLI 与 MCP Server

```bash
# 1. 先预览将要写入或备份的文件（不改动磁盘）
dual-ai install --dry-run

# 2. 安全安装到 Antigravity / Codex / Claude Code / Gemini CLI 并生成 MCP 配置片段
#    会自动备份原文件并记录安装清单，绝不触碰 ~/.codex/config.toml
dual-ai install

# 3. 随时一键无损回滚到安装前状态
dual-ai uninstall
```

**Cursor / Windsurf / Cline / Claude Desktop 接入 MCP**：

将 [`examples/mcp-clients.json`](./examples/mcp-clients.json)（或安装后生成的 `~/.dual-ai/mcp-snippet.json`）复制到对应客户端的 MCP 配置文件即可获得 5 个原生工具：
- `dual_ai_status` / `dual_ai_consult` / `dual_ai_debate` / `dual_ai_swarm` / `dual_ai_hud`

---

## 常用命令示例

```bash
# 查看所有已发现渠道、动态模型池与额度
dual-ai status

# 单次智能路由（自动识别意图 + 最新旗舰/主力 + 动态思考强度，同时弹出实时星图浮窗）
echo "排查这个异步队列在高并发下的竞态条件" | dual-ai debug --file src/queue.py

# 手动覆盖模型与思考强度
echo "深度审计资金风控状态机" | dual-ai review --model codex --effort xhigh --file src/risk.py

# 多家族并行盲评（互不透露答案）
echo "该用 PostgreSQL 还是 SQLite 作为边缘节点账本？" | dual-ai debate

# 四阶段 Swarm 接力流水线（PLAN -> ROUTE -> REVIEW -> VERIFY）
echo "给登录接口增加滑动窗口限流并验证时钟回拨边界" | dual-ai swarm --file src/auth.py

# 仅预览路由决策、型号与思考强度（不消耗额度）
echo "实现一个幂等重试装饰器" | dual-ai build --dry-run

# 无头/禁用悬浮窗调用
echo "总结以下日志异常" | dual-ai extract --no-hud --file app.log
```

---

## 许可证

[MIT License](./LICENSE)
