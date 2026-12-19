# Dual AI · SWARM

> **Open-Source Multi-Model AI Orchestrator + Everyday Gemini Observatory + Tri-Protocol Local Proxy Gateway**  
> Unifies **Official CLIs / OAuth Subscriptions / HTTP API Relays / Local Ollama** with **zero-token everyday Antigravity Gemini sync (`hooks.json`)**, a **Magpie-style loopback Tri-Protocol Proxy Gateway (OpenAI `/v1`, Gemini `/v1beta`, Anthropic `/v1/messages` on `127.0.0.1:17420`)**, **blind multi-family debates**, **4-stage Swarm pipelines**, **SHA-256 verified one-click upgrades**, and a **cross-platform Apple Liquid Glass UI**.

[简体中文文档 → README.md](./README.md) · [Changelog](./CHANGELOG.md) · [Download Desktop Releases](https://github.com/a757675586/dual-ai/releases)

---

## Visual Preview (Apple Liquid Glass × Magpie-Inspired Routing Flow)

<table>
  <tr>
    <td width="63%" align="center">
      <img src="./docs/assets/preview-light-routing.png" alt="Apple Liquid Glass Light Routing Observatory" />
      <sub><b>Light Liquid Glass Desktop (780×540)</b> — 3-column live flow, #1 ranking reason, automatic failover &amp; reply accordions</sub>
    </td>
    <td width="37%" align="center">
      <img src="./docs/assets/preview-dark-sidepane.png" alt="Dark Liquid Glass IDE Side Pane" />
      <sub><b>Dark Liquid Glass IDE Side Pane</b> — auto-matches host theme with zero-overlap vertical flow bus</sub>
    </td>
  </tr>
</table>

<p align="center">
  <img src="./docs/assets/preview-settings-glass.png" alt="Magpie-Style Settings and Providers" width="84%" />
  <br />
  <sub><b>Settings › (Magpie-Inspired)</b> — One-click local CLI/OAuth discovery, 14 presets, OS keychain encryption (DPAPI/Keychain), smart curl paste &amp; live quota bars</sub>
</p>

---

## 30-Second Quick Start

### 1. Install the Zero-Dependency Python Engine (Python 3.10+)

```bash
pip install git+https://github.com/a757675586/dual-ai.git
```

### 2. Install Skills & Native IDE Plugin in One Command

```bash
dual-ai install
```

Safely backs up existing files (full rollback via `dual-ai uninstall`) and wires up:
- **Antigravity**: installs `/dual-ai` skill + native MCP App side-pane plugin (`~/.gemini/config/plugins/dual-ai-swarm/`) with custom icon and `hooks.json` for zero-token everyday chat sync.
- **Codex CLI / Claude Code / Gemini CLI**: deploys `/dual-ai` skill shims.
- **Cursor / Windsurf / Cline / Claude Desktop**: writes a ready-to-use MCP snippet to `~/.dual-ai/mcp-snippet.json`.

### 3. Open the Live Liquid Glass Observatory

- **Option 1 (Antigravity Side Pane)**: reload Antigravity and open **Dual AI Swarm** from the Plugins sidebar or `+` pane menu.
- **Option 2 (Native Desktop App)**: download prebuilt installers for Windows (`.msi` / `.exe`), macOS (`.dmg`), or Linux (`.AppImage` / `.deb`) from [GitHub Releases](https://github.com/a757675586/dual-ai/releases).
- **Option 3 (Local Web HUD)**: run `dual-ai hud` in any terminal.

---

## Key Capabilities

1. **Zero-Token Everyday Gemini Sync (`hooks.json`)**
   - Uses official Antigravity plugin lifecycle hooks (`PreInvocation`, `PreToolUse`, `Stop`) so everyday Gemini 4 Neon / Carbon / Hydrogen and Claude conversations appear live on the Liquid Glass observatory without typing `/dual-ai` or spending extra tokens.
   - Merges seamlessly with explicit `/dual-ai` runs inside the same turn (`chat → dual`) and redacts secrets from captured prompts.
2. **Magpie-Style Tri-Protocol Local Proxy Gateway (`127.0.0.1:17420`)**
   - Exposes loopback-only **OpenAI (`/v1`)**, **Google Gemini native (`/v1beta`)**, and **Anthropic (`/v1/messages`)** endpoints with native SSE streaming pass-through, cross-protocol translation, automatic `429/5xx` failover ("reroute"), optional local CLI subscription bridging (`agy` / `codex`), one-click copyable URLs, and optional OS-vault local access token auth.
3. **Unified Apple Liquid Glass UI & SHA-256 Verified Online Upgrade**
   - Single-source zero-CDN build for Antigravity MCP App, Tauri 2 Desktop, and Local Web HUD with `Chat / Gateway / Swarm` source badges & history filters.
   - Built-in **Version & Online Upgrade** card and `dual-ai update` / `dual-ai upgrade` CLI verify GitHub Releases against `SHA256SUMS.txt` before upgrading the engine, syncing plugins/`hooks.json`, or saving desktop installers.
4. **Magpie-Style Provider & Auth Management**
   - **Auto-Discovery**: detects local **Codex CLI**, **Antigravity CLI (`agy`)**, **Claude Code**, **Gemini CLI**, **Ollama**, and **LM Studio** without ever mutating `~/.codex/config.toml` and locking Google `useG1Credits=false`.
   - **14 Built-in Presets**: OpenAI, Anthropic, Google Gemini, OpenRouter, DeepSeek, SiliconFlow, Kimi/Moonshot, Zhipu GLM, Qwen DashScope, Ollama, LM Studio, and custom OpenAI/Anthropic/Gemini relays.
   - **OS Vault Secret Storage**: stores API keys strictly via **Windows DPAPI / macOS Keychain / Linux `secret-tool`** (refuses plaintext fallback if OS vault is unavailable, never echoes keys back), alongside optional `Env` var mode and single-host-guarded smart `curl`/URL paste.
3. **Dynamic Discovery & Multi-Model Orchestration**
   - Live discovery of flagship models (preserving channel flagships without list-tail overwrite) and adaptive reasoning effort (`low / medium / high / xhigh`).
   - Supports smart single-route `consult`, isolated multi-family `debate`, and 4-stage `swarm` (`PLAN → ROUTE → REVIEW → VERIFY`).
4. **Security-First Engineering**
   - Read-only worker sandbox + recursion guard (`DUAL_AI_WORKER=1`).
   - SHA-256 endpoint fingerprint binding requiring explicit confirmation when changing relay `base_url`.
   - Strict relative-path file sanitizer blocking `.env`, private keys, binaries, and secret leaks across CLI/MCP/HUD outputs.
   - Loopback-only (`127.0.0.1`) HUD with `Host`/`Origin` validation and per-process random `X-DualAI-Token`.

---

## CLI Cheat Sheet

```bash
dual-ai status                                      # Live providers, models, balances & quotas
echo "Review concurrency edge cases" | dual-ai review --file src/auth.py
echo "Compare SQLite WAL vs Postgres" | dual-ai debate
echo "Design & review rate limiting" | dual-ai swarm
dual-ai provider discover --import-missing          # Scan & import local CLI/Ollama
dual-ai hud                                         # Launch local Liquid Glass HUD
dual-ai gateway status                              # Inspect 127.0.0.1:17420 tri-protocol gateway
dual-ai update --check                              # Check GitHub Releases for new version
dual-ai upgrade                                     # SHA-256 verified upgrade + plugin sync
dual-ai uninstall                                   # Clean lossless rollback
```

---

## Development & Building From Source

```bash
git clone https://github.com/a757675586/dual-ai.git
cd dual-ai
pip install -e ".[dev]"
python -B -X utf8 -m pytest -v -p no:cacheprovider

# Rebuild all 3 unified Apple Liquid Glass HTML bundles
cd apps/mcp-app && npm ci && npm run build

# Build native Tauri 2 desktop installers (requires Rust + tauri-cli v2)
cd ../../desktop && cargo tauri build
```

---

## License

Released under the [MIT License](./LICENSE).
