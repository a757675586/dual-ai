# Dual AI · SWARM

> **开源多模型智能协作编排器 + 日常 Gemini 实时观测台 + 三协议本地代理网关**  
> 统一调度 **官方 CLI / 订阅账号 OAuth / 各类中转站 API / 本地 Ollama**，集齐 **日常 Gemini 对话零 Token 自动上屏（`hooks.json`）**、**Magpie 风格三协议本地代理网关（OpenAI `/v1` + Gemini `/v1beta` + Anthropic `/v1/messages`，`127.0.0.1:17420`）**、**目标驱动闭环引擎（Goal Mode L1–L4）**、**双层学习演化与习惯收件箱（`dual-ai memory`）**、**本地免登多档案 + 脱敏配置包 + 虚拟 API 密钥 + HMAC 防篡改审计链** 与 **跨平台 Apple 液态玻璃观测台**（当前基线 `v1.5.2`）。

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
- **方式 3（免下载桌面端 · 本地 Web HUD）**：终端运行 `dual-ai hud`（默认监听 `127.0.0.1:4299`）即刻在浏览器/独立窗口打开同款液态玻璃界面。

---

## 核心特性

1. **Antigravity 日常 Gemini 对话自动上屏（零 Token）**
   - 通过 Antigravity 官方插件生命周期 `hooks.json`（`PreInvocation` / `PreToolUse` / `Stop`），平时不敲 `/dual-ai`、直接使用 **Gemini 4 Neon / Carbon / Hydrogen** 或 **Claude** 聊天，也会自动实时点亮右侧液态玻璃观测台与桌面悬浮窗。
   - 自动聚合代码编辑、命令验证、联网检索等简洁阶段，同一回合内若触发 `/dual-ai`，自动无缝合并到同一条时间线（`chat → dual`），并全程强制脱敏提示词中的敏感信息。
2. **Magpie 风格三协议本地代理网关（`127.0.0.1:17420`）**
   - 桌面端、Web HUD 与 Antigravity MCP 启动时自动在回环地址拉起本地网关，中枢节点直接展示实时 `127.0.0.1:17420` 在线状态，支持 **OpenAI (`/v1`)**、**Google Gemini 原生 (`/v1beta`)** 与 **Anthropic (`/v1/messages`)** 三协议直连与 SSE 流式透传。
   - 支持 **跨协议互转**、**429 / 5xx 自动改道重试**、**本机 CLI 订阅桥接**、**虚拟 API 密钥鉴权（`sk-dai-...`）**、**模型白名单 / RPM 限流 / 两阶段原子 Token 配额预扣与结算** 及 **`GET /v1/dai/me` 自查接口**。
3. **三端统一 Apple 液态玻璃观测台、53 周热力图与一键升级**
   - 单源零 CDN 构建驱动 Antigravity MCP 面板、Tauri 2 桌面端与本地 Web HUD，默认桌面浅色冰白玻璃、深色 IDE 侧栏自动匹配深色曜石玻璃，完整支持 **EN/ZH 双语**、**多并发星图动画**、「**对话名 / 模型**」分离展示以及 `Chat / Gateway / Swarm` 来源筛选。
   - 内置 SQLite Token 用量统计（`usage_stats.sqlite3`）与 **53 周全年 Token Activity 热力图**，支持只读导入 **Codex** 与 **Antigravity Gemini/Claude** 历史用量。
   - 设置页与 `dual-ai update` / `dual-ai upgrade` 支持检测 GitHub Releases 新版本、核验 `SHA256SUMS.txt` 后一键升级并同步插件/`hooks.json`。
4. **Magpie 风格渠道管理与持久化模型目录**
   - 一键发现并复用本机 **Codex CLI**（绝不改动 `~/.codex/config.toml`）、**Antigravity CLI (`agy`)**（强制 `useG1Credits=false`）、**Claude Code**、**Gemini CLI**、**Ollama** 与 **LM Studio**。
   - 内置 14 套主流预设、智能单域名 `curl`/URL 粘贴解析、系统密钥库加密（**Windows DPAPI / macOS Keychain / Linux `secret-tool`**，无明文回退）。
   - 持久化最新模型注册表（`models_registry.json`），实时探测并保留渠道真实旗舰型号，按任务复杂度自适应路由推理等级（`low / medium / high / xhigh`）。
5. **多种协作编排与目标驱动闭环引擎（Goal Mode L1–L4）**
   - **单次智能路由**：`auto` / `ask` / `extract` / `research` / `architecture` / `build` / `debug` / `review` / `verify` / `write`。
   - **盲评并行讨论（`debate`）**：同一问题并行发往 2–3 个独立模型家族，彼此隔离互不透露答案。
   - **四阶段 Swarm 流水线（`swarm`）**：`PLAN → ROUTE → REVIEW → VERIFY` 多模型接力交叉校验。
   - **目标驱动闭环（`dual-ai goal` / `dual_ai_goal`）**：支持 `draft → run → verify` 多轮迭代与预算控制；`HOST_EXEC` 宿主机验证与高风险确认严格限制在用户 CLI 执行，MCP 端禁用。
6. **双层作用域学习演化与习惯收件箱（`dual-ai memory`）**
   - 基于 `experience_store.py` 维护项目级与全局级偏好、经验生命周期（`candidate / active / retired`）、Habit Inbox 建议与词典序路由微调。
   - 严格权限隔离：`dual_ai_memory` MCP 工具为**只读**，所有写入/晋升/遗忘/暂停操作仅限用户 CLI 或观测台 UI，且在 `DUAL_AI_WORKER` / `DUAL_AI_HOST_EXEC` 下被拦截。
7. **本地免登多档案、无密钥配置包与防篡改审计链（`v1.5.0`）**
   - 独立 `identity.sqlite3`（`users` / `profiles` / `virtual_api_keys` / `quota_reservations` / `audit_logs`），默认零登录本地主账号（`local_owner` / `local-default`），顶栏一键切换工作档案，不影响历史已运行记录。
   - 支持导出/导入脱敏 `.daiprofile.json` 跨机配置包（严禁携带密钥或可执行命令，阻断带凭据 URL，修改 `base_url` 需显式安全预检勾选），导入前自动生成快照（滚动保留 5 份），回滚仅事务还原 `profiles` 表并追加审计记录，防止借回滚重置配额或审计链。
   - 所有关键操作写入由 `.identity_pepper` 派生的 **HMAC-SHA256 防篡改审计链**，可通过设置页「用户与密钥 → 审计」或 `dual-ai key audit` 随时校验完整性。
8. **安全第一的工程底线**
   - **只读沙箱**：受邀协作者默认无写权限、禁止递归调度（`DUAL_AI_WORKER=1`）。
   - **网关与 HUD 防护**：仅监听 `127.0.0.1`（Windows 启用 `SO_EXCLUSIVEADDRUSE`），强制 `Host`/`Origin` 白名单校验、防简单请求 CSRF、代理头撤销零密钥豁免、请求体上限 `16 MiB`；HUD 除 `/api/health` 外强制随进程随机 `X-DualAI-Token`。
   - **全链路防泄密**：附件强制项目内相对路径，拦截 `.env`/私钥/二进制，所有 MCP/HUD/CLI 输出统一脱敏（覆盖完整 `sk-dai-<hex>.<secret>` 格式，同时保留数字配额字段）。

---

## 常用命令参考

```bash
# 查看所有渠道状态、动态发现模型、余额与配额
dual-ai status

# 单次智能路由复核 / 盲评并行讨论 / 四阶段 Swarm 流水线
echo "请审查鉴权模块的并发边界与单测覆盖" | dual-ai review --file src/auth.py
echo "比较 SQLite WAL 与 PostgreSQL 在本场景下的权衡" | dual-ai debate
echo "设计并评审登录接口滑动窗口限流方案" | dual-ai swarm

# 渠道与密钥库管理（JSON 经 stdin 传入，密钥不进命令行历史）
dual-ai provider presets
dual-ai provider discover --import-missing
dual-ai provider list

# 持久化模型目录、Token 统计与只读历史联动
dual-ai models
dual-ai models sync
dual-ai usage stats
dual-ai codex status
dual-ai antigravity status

# 目标驱动闭环引擎（Goal Mode L1–L4）
dual-ai goal draft "重构解析器并补充边界测试"
dual-ai goal list
dual-ai goal status <goal_id>

# 双层经验记忆与习惯收件箱（写操作仅限用户 CLI/UI）
dual-ai memory stats
dual-ai memory inbox
dual-ai memory prefs

# 本地多工作档案、脱敏配置包导出导入与快照回滚（v1.5.0）
dual-ai profile summary
dual-ai profile list
dual-ai profile create --name "工作" --role work --policy balanced
dual-ai profile export backup.daiprofile.json
dual-ai profile preview-import backup.daiprofile.json
dual-ai profile snapshots

# 虚拟 API 密钥与 HMAC-SHA256 审计链（v1.5.0）
dual-ai key list
dual-ai key create --name "laptop" --rpm 60 --quota-tokens 500000 --expires-days 30
dual-ai key audit

# 三协议本地代理网关管理
dual-ai gateway status
dual-ai gateway start
dual-ai gateway stop

# 在线检查更新与一键安全升级（自动核验 SHA-256 并同步插件/hooks.json）
dual-ai update --check
dual-ai upgrade
dual-ai upgrade --download-desktop

# 启动本地 Web HUD 观测台（默认 127.0.0.1:4299） / 卸载并无损回滚宿主配置
dual-ai hud
dual-ai uninstall
```

### 公开 MCP 工具速查（共 9 个；另 24 个 App-Only 工具对模型隐藏）

| MCP 工具名 | 用途 | 权限边界 |
|---|---|---|
| `dual_ai_open_swarm` | 打开交互式星图面板（`live` / `simulation`） | 仅 UI 打开 |
| `dual_ai_status` | 查询渠道状态、模型目录、余额与配额 | 只读 |
| `dual_ai_consult` | 单次智能路由邀请只读专家模型 | 受邀只读 |
| `dual_ai_debate` | 2–3 个独立家族盲评并行讨论 | 受邀只读 |
| `dual_ai_swarm` | 四阶段协作流水线（`PLAN → ROUTE → REVIEW → VERIFY`） | 受邀只读 |
| `dual_ai_emit_event` | `<5ms` 实时遥测事件推送，点亮星图 | 遥测写入 |
| `dual_ai_goal` | Goal 闭环引擎（`draft / run / status / list / cancel`） | 禁用 `HOST_EXEC` 与高风险确认 |
| `dual_ai_memory` | 查询演化指标、习惯收件箱、偏好与经验（`stats / list / inbox / prefs`） | 严格只读 |
| `dual_ai_whoami` | 查询当前激活本地档案名称、角色、路由策略与预算状态 | 严格只读（永不暴露密钥/审计） |

---

## 本地开发与自行构建

```bash
git clone https://github.com/a757675586/dual-ai.git
cd dual-ai

# 1. 安装开发模式 Python 包并运行全量单测（Windows 建议带 -B -X utf8）
pip install -e ".[dev]"
python -B -X utf8 -m pytest -q -p no:cacheprovider

# 2. 修改前端 UI（单源三端共享）后一次重建 MCP App / Tauri Desktop / Web HUD
cd apps/mcp-app && npm ci && npm run build

# 3. 运行桌面端 Rust 单测并构建 Tauri 2 安装包（需 Rust + Cargo + tauri-cli v2）
cd ../../desktop/src-tauri && cargo test --lib
cd .. && cargo tauri build
```

---

## 开源协议

本项目基于 [MIT License](./LICENSE) 开源。欢迎 Issue、PR 与 Star！
