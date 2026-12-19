# Dual AI · SWARM

> **开源多模型智能协作编排器 + 日常 Gemini 实时观测台 + 三协议本地代理网关**  
> 统一调度 **官方 CLI / 订阅账号 OAuth / 各类中转站 API / 本地 Ollama**，支持 **Antigravity 日常 Gemini 对话零 Token 自动上屏（`hooks.json`）**、**Magpie 风格三协议本地代理网关（OpenAI `/v1` + Gemini `/v1beta` + Anthropic `/v1/messages`，`127.0.0.1:17420`）**、**盲评并行 Debate**、**四阶段 Swarm 流水线**、**SHA-256 校验一键在线升级** 与 **跨平台 Apple 液态玻璃观测台**。

[English Documentation → README_EN.md](./README_EN.md) · [更新日志 CHANGELOG.md](./CHANGELOG.md) · [下载跨平台客户端 Releases](https://github.com/a757675586/dual-ai/releases)

---

## 界面预览（Apple Liquid Glass × Magpie 极简路由流）

<table>
  <tr>
    <td width="63%" align="center">
      <img src="./docs/assets/preview-light-routing.png" alt="Apple 液态玻璃浅色路由观测台" />
      <sub><b>浅色液态玻璃桌面端（780×540）</b> — 实时 3 列拓扑流、#1 排位理由、自动改道与逐条回执</sub>
    </td>
    <td width="37%" align="center">
      <img src="./docs/assets/preview-dark-sidepane.png" alt="Antigravity 深色液态玻璃侧边栏" />
      <sub><b>Antigravity 深色液态玻璃侧栏</b> — 自动适配宿主深浅色，并行盲评左总线分流</sub>
    </td>
  </tr>
</table>

<p align="center">
  <img src="./docs/assets/preview-settings-glass.png" alt="Magpie 风格渠道与授权设置页" width="84%" />
  <br />
  <sub><b>设置 ›（Magpie 风格）</b> — 一键发现本机 CLI/订阅、14 套主流预设、系统密钥库加密（DPAPI/Keychain）、智能 curl 粘贴解析与实时额度进度条</sub>
</p>

---

## 30 秒极速安装与上手

### 第 1 步：安装零依赖 Python 引擎（Python 3.10+）

```bash
pip install git+https://github.com/a757675586/dual-ai.git
```

### 第 2 步：一键安装技能与原生面板插件

```bash
dual-ai install
```

这条命令会安全备份原配置并自动安装到你本机已存在的 AI 工具（支持 `dual-ai uninstall` 无损回滚）：
- **Antigravity**：安装 `/dual-ai` 技能与原生侧边栏 MCP App 插件（`~/.gemini/config/plugins/dual-ai-swarm/`，含自定义图标、实时面板与 `hooks.json` 日常对话自动同步）
- **Codex CLI / Claude Code / Gemini CLI**：自动部署 `/dual-ai` 技能脚本
- **Cursor / Windsurf / Cline / Claude Desktop**：在 `~/.dual-ai/mcp-snippet.json` 生成标准 MCP 配置片段

### 第 3 步：打开液态玻璃实时观测台

- **方式 1（推荐 · Antigravity 右侧边栏）**：刷新或重启 Antigravity 后，在左侧插件栏或右侧面板 `+` 直接打开 **Dual AI Swarm**。
- **方式 2（独立跨平台桌面客户端）**：前往 [GitHub Releases](https://github.com/a757675586/dual-ai/releases) 下载对应系统的预编译安装包（Windows `.msi` / `.exe`、macOS `.dmg`、Linux `.AppImage` / `.deb`），双击启动即可常驻托盘、支持置顶、跨屏切换与迷你玻璃胶囊折叠。
- **方式 3（免下载桌面端 · 本地 Web HUD）**：终端运行 `dual-ai hud` 即刻在浏览器/独立窗口打开同款液态玻璃界面。

---

## 核心特性

1. **Antigravity 日常 Gemini 对话自动上屏（零 Token）**
   - 通过 Antigravity 官方插件生命周期 `hooks.json`（`PreInvocation` / `PreToolUse` / `Stop`），平时不敲 `/dual-ai`、直接使用 **Gemini 4 Neon / Carbon / Hydrogen** 或 **Claude** 聊天，也会自动实时点亮右侧液态玻璃观测台与桌面悬浮窗。
   - 自动聚合代码编辑、命令验证、联网检索等简洁阶段，不刷屏；同一回合内若触发 `/dual-ai`，自动无缝合并到同一条时间线（`chat → dual`），并全程强制脱敏提示词中的敏感信息。
2. **Magpie 风格三协议本地代理网关（`127.0.0.1:17420`）**
   - 桌面端、Web HUD 与 Antigravity MCP 启动时自动在回环地址拉起本地网关，中枢节点直接展示实时 `127.0.0.1:17420` 在线状态，支持 **OpenAI (`/v1`)**、**Google Gemini 原生 (`/v1beta`)** 与 **Anthropic (`/v1/messages`)** 三协议直连与 SSE 流式透传。
   - 支持 **跨协议互转**（如 OpenAI 客户端直连 Gemini 上游）、**429 / 5xx 自动改道重试**（实时点亮底部 `改道` 统计）、**本机 `agy`/`codex` CLI 订阅桥接**，以及设置页一键复制三协议地址、自定义端口与可选本地访问令牌鉴权。
3. **三端统一 Apple 液态玻璃观测台与一键在线升级**
   - **单源统一渲染**：Antigravity MCP 面板、Tauri 2 桌面端与本地 Web HUD 共享同一套 Apple Liquid Glass 视觉与交互（零外部 CDN 依赖），默认桌面浅色冰白玻璃、深色 IDE 侧栏自动匹配深色曜石玻璃，顶栏一键切换 `自动 / 浅色 / 深色`，历史列表支持 `日常 / 网关 / 协作` 徽标与分组筛选。
   - **内置版本检查与一键升级**：设置页与 `dual-ai update` / `dual-ai upgrade` 支持自动检测 GitHub Releases 新版本、严格核验 `SHA256SUMS.txt` 后一键升级 Python 引擎并同步刷新插件与 `hooks.json`，并支持一键下载当前系统的新版桌面端安装包。
4. **Magpie 风格零痛感渠道与授权管理**
   - **一键发现本机 CLI & 订阅**：自动识别并复用本机已登录的 **Codex CLI**（ChatGPT 订阅或已授权网关，绝不改动 `~/.codex/config.toml`）、**Antigravity CLI (`agy`)**（强制 `useG1Credits=false`）、**Claude Code (`claude`)**、**Gemini CLI (`gemini`)**、**Ollama** 与 **LM Studio**。
   - **14 套主流中转站/厂商预设**：OpenAI、Anthropic、Google Gemini、OpenRouter、DeepSeek、SiliconFlow、Kimi / Moonshot、智谱 GLM、通义千问 Qwen、Ollama 本地、LM Studio 以及自定义 OpenAI / Anthropic / Gemini 中转站。
   - **智能粘贴解析 + 系统密钥库加密**：支持粘贴单条 `curl` 命令或 `Base URL + Key` 自动解析协议（多域名/多密钥自动拒绝防凭据误投）；API Key 通过 **Windows DPAPI / macOS Keychain / Linux Secret Service** 加密保存，绝不明文落盘、绝不回显明文，同时兼容传统环境变量（Env）模式。
   - **可视化协议选择 + 一键测活拉模型**：点选 `OpenAI Chat` / `Responses` / `Anthropic` / `Gemini` / `Ollama 本地`，一键探测延迟、余额与可用模型列表并点选默认旗舰模型。
3. **动态模型发现与三种协作编排**
   - 实时解析 `/v1/models`、`models_cache.json` 与 `agy models`，始终优先保留渠道真实旗舰型号（如 `GPT-6.3-Astra` / `Gemini 4 Neon` / `Claude 5.5 Opus`），按任务复杂度和附件体积动态决策思考强度（`low / medium / high / xhigh`）。
   - **单次智能路由**：`auto` / `ask` / `extract` / `research` / `architecture` / `build` / `debug` / `review` / `verify` / `write`
   - **盲评并行讨论（`debate`）**：同一问题并行发往 2–3 个独立模型家族，彼此隔离互不透露答案。
   - **四阶段 Swarm 流水线（`swarm`）**：`PLAN → ROUTE → REVIEW → VERIFY` 多模型接力交叉校验。
4. **安全第一的工程底线**
   - **只读沙箱**：受邀协作者默认无写权限、禁止递归调度（`DUAL_AI_WORKER=1`）。
   - **渠道 SHA-256 指纹锁**：绑定已授权端点，修改中转站 `Base URL` 需显式二次确认防密钥误投。
   - **无明文回退**：若操作系统密钥库不可用，严格拒绝保存明文密钥（零伪加密文件）。
   - **全链路防泄密**：附件强制项目内相对路径，拦截 `.env`/私钥/二进制与疑似密钥，所有 MCP/HUD/CLI 输出统一脱敏；本地 HUD 仅监听 `127.0.0.1` 并强制 `Host` / `Origin` + 随机随进程会话令牌校验。

---

## 常用命令参考

```bash
# 查看所有渠道状态、动态发现模型、余额与配额
dual-ai status

# 单次智能路由复核（通过 stdin 传入任务说明）
echo "请审查鉴权模块的并发边界与单测覆盖" | dual-ai review --file src/auth.py

# 多家族并行盲评
echo "比较 SQLite WAL 与 PostgreSQL 在本场景下的权衡" | dual-ai debate

# 四阶段 Swarm 多模型接力流水线
echo "设计并评审登录接口滑动窗口限流方案" | dual-ai swarm

# 管理渠道与密钥库（JSON 经 stdin 传入，密钥不进命令行历史）
dual-ai provider presets
dual-ai provider discover --import-missing

# 三协议本地代理网关管理（OpenAI /v1 · Gemini /v1beta · Anthropic /v1/messages）
dual-ai gateway status
dual-ai gateway start
dual-ai gateway stop

# 在线检查更新与一键安全升级（自动核验 SHA-256 并同步插件/hooks.json）
dual-ai update --check
dual-ai upgrade
dual-ai upgrade --download-desktop
dual-ai provider list

# 启动本地 Web HUD 观测台 / 卸载并无损回滚宿主配置
dual-ai hud
dual-ai uninstall
```

---

## 本地开发与自行构建

```bash
git clone https://github.com/a757675586/dual-ai.git
cd dual-ai

# 1. 安装开发模式 Python 包并运行全量单测
pip install -e ".[dev]"
python -B -X utf8 -m pytest -v -p no:cacheprovider

# 2. 修改前端 UI（单源三端共享）后一次重建 MCP App / Tauri Desktop / Web HUD
cd apps/mcp-app && npm ci && npm run build

# 3. 本地构建 Tauri 2 桌面端安装包（需 Rust + Cargo + tauri-cli）
cd ../../desktop && cargo tauri build
```

---

## 开源协议

本项目基于 [MIT License](./LICENSE) 开源。欢迎 Issue、PR 与 Star！
