# Dual AI · SWARM

> **Open-Source Multi-Model AI Orchestrator + Everyday Gemini Observatory + Tri-Protocol Local Proxy Gateway**  
> Unifies **Official CLIs / OAuth Subscriptions / HTTP API Relays / Local Ollama** with **zero-token everyday Antigravity Gemini sync (`hooks.json`)**, a **Magpie-style loopback Tri-Protocol Proxy Gateway (OpenAI `/v1`, Gemini `/v1beta`, Anthropic `/v1/messages` on `127.0.0.1:17420`)**, **Goal-Directed Closed-Loop Engine (L1–L4)**, **Two-Layer Scoped Learning & Habit Inbox (`dual-ai memory`)**, **Local-First Multi-Profiles + Secret-Free Bundles + Virtual API Keys + Keyed HMAC Audit Chain**, and a **cross-platform Apple Liquid Glass UI** (`v1.5.4`).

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
- **Option 3 (Local Web HUD)**: run `dual-ai hud` (default `127.0.0.1:4299`) in any terminal.

---

## Key Capabilities

1. **Zero-Token Everyday Gemini Sync (`hooks.json`)**
   - Uses official Antigravity plugin lifecycle hooks (`PreInvocation`, `PreToolUse`, `Stop`) so everyday Gemini 4 Neon / Carbon / Hydrogen and Claude conversations appear live on the Liquid Glass observatory without typing `/dual-ai` or spending extra tokens.
   - Merges seamlessly with explicit `/dual-ai` runs inside the same turn (`chat → dual`) and redacts secrets from captured prompts.
2. **Magpie-Style Tri-Protocol Local Proxy Gateway (`127.0.0.1:17420`)**
   - Exposes loopback-only **OpenAI (`/v1`)**, **Google Gemini native (`/v1beta`)**, and **Anthropic (`/v1/messages`)** endpoints with native SSE streaming pass-through, cross-protocol translation, automatic `429/5xx` failover ("reroute"), and optional local CLI subscription bridging.
   - Supports hashed-only **Virtual API Keys (`sk-dai-...`)**, model allowlists, RPM rate limits, two-phase atomic token quota reservation & settlement, and `GET /v1/dai/me` self-inspection.
3. **Unified Apple Liquid Glass UI, 53-Week Heatmap & Verified Upgrade**
   - Single-source zero-CDN build for Antigravity MCP App, Tauri 2 Desktop, and Local Web HUD with full EN/ZH parity, concurrent multi-session star-map animations, separated conversation title/model display, and `Chat / Gateway / Swarm` history filters.
   - SQLite token usage tracking (`usage_stats.sqlite3`) with a **53-week full-year Token Activity heatmap** plus read-only **Codex** and **Antigravity Gemini/Claude** history imports.
   - Built-in **Version & Online Upgrade** card and `dual-ai update` / `dual-ai upgrade` CLI verify GitHub Releases against `SHA256SUMS.txt` before upgrading and syncing plugins/`hooks.json`.
4. **Magpie-Style Provider Management & Persistent Model Registry**
   - Auto-discovers local **Codex CLI** (never mutates `~/.codex/config.toml`), **Antigravity CLI (`agy`)** (locks `useG1Credits=false`), **Claude Code**, **Gemini CLI**, **Ollama**, and **LM Studio**, alongside 14 built-in presets and single-host-guarded smart `curl`/URL paste.
   - Stores API keys strictly via **Windows DPAPI / macOS Keychain / Linux `secret-tool`** (refuses plaintext fallback).
   - Persistent latest-model registry (`models_registry.json`) preserves channel flagships and adapts reasoning effort (`low / medium / high / xhigh`).
5. **Multi-Model Orchestration & Goal-Directed Closed-Loop Engine (L1–L4)**
   - Smart single-route `consult` (`auto / ask / extract / research / architecture / build / debug / review / verify / write`), isolated multi-family `debate`, and 4-stage `swarm` (`PLAN → ROUTE → REVIEW → VERIFY`).
   - **Goal Mode (`dual-ai goal` / `dual_ai_goal`)**: multi-round `draft → run → verify` execution with token/round budgets; `HOST_EXEC` verification and high-risk confirmations are restricted strictly to the host CLI.
6. **Two-Layer Scoped Learning & Habit Inbox (`dual-ai memory`)**
   - Tracks project- and global-scoped preferences, lesson lifecycles (`candidate / active / retired`), Habit Inbox suggestions, and lexicographic routing adjustments (`experience_store.py`).
   - Strict privilege isolation: `dual_ai_memory` MCP tool is **read-only**; all mutations are restricted to user CLI/UI and blocked under `DUAL_AI_WORKER` / `DUAL_AI_HOST_EXEC`.
7. **Local-First Profiles, Secret-Free Bundles & Tamper-Evident Audit Chain (`v1.5.0`)**
   - Dedicated `identity.sqlite3` (`users`, `profiles`, `virtual_api_keys`, `quota_reservations`, `audit_logs`) with zero-login default `local_owner` / `local-default` profile and a top-bar quick profile switcher.
   - Export/import secret-free `.daiprofile.json` bundles (no keys or executable commands, URL credential blocking, explicit confirmation for `base_url_changes`), backed by 5 rolling pre-import snapshots; rollback restores only the `profiles` table transactionally and appends a `profile.rollback` audit entry.
   - Verifies critical operations through a `.identity_pepper`-derived **HMAC-SHA256 audit chain** (`dual-ai key audit` & Settings **Audit** tab).
8. **Security-First Engineering**
   - Read-only worker sandbox + recursion guard (`DUAL_AI_WORKER=1`).
   - Loopback-only (`127.0.0.1`) gateway & HUD with `SO_EXCLUSIVEADDRUSE` on Windows, `Host`/`Origin` allowlists, `Origin` + `application/json` CSRF checks, proxy-header revocation of zero-key loopback exemption, `16 MiB` request cap, and per-process random HUD `X-DualAI-Token`.
   - Relative-path file sanitizer blocking `.env`, private keys, and binaries; output redaction masks full dotted `sk-dai-<hex>.<secret>` keys while preserving numeric quota fields.

---

## CLI Cheat Sheet

```bash
dual-ai status                                      # Live providers, models, balances & quotas
echo "Review concurrency edge cases" | dual-ai review --file src/auth.py
echo "Compare SQLite WAL vs Postgres" | dual-ai debate
echo "Design & review rate limiting" | dual-ai swarm
dual-ai provider discover --import-missing          # Scan & import local CLI/Ollama

# Model registry, token usage & read-only host linkage
dual-ai models                                      # Cached model registry summary
dual-ai models sync                                 # Sync latest model catalog
dual-ai usage stats                                 # SQLite token usage & 53-week summary
dual-ai codex status                                # Read-only Codex linkage status
dual-ai antigravity status                          # Read-only Antigravity usage status

# Goal-directed closed-loop engine (L1–L4) & experience memory
dual-ai goal draft "Refactor parser with edge tests"
dual-ai goal list
dual-ai memory stats
dual-ai memory inbox
dual-ai memory prefs

# Local profiles, secret-free bundles, virtual API keys & audit chain (v1.5.0)
dual-ai profile summary
dual-ai profile create --name "Work" --role work --policy balanced
dual-ai profile export backup.daiprofile.json
dual-ai profile preview-import backup.daiprofile.json
dual-ai profile snapshots
dual-ai key list
dual-ai key create --name "laptop" --rpm 60 --quota-tokens 500000 --expires-days 30
dual-ai key audit

# Gateway, HUD, verified upgrade & uninstall
dual-ai gateway status                              # Inspect 127.0.0.1:17420 tri-protocol gateway
dual-ai hud                                         # Launch local Liquid Glass HUD (default :4299)
dual-ai update --check                              # Check GitHub Releases for new version
dual-ai upgrade                                     # SHA-256 verified upgrade + plugin sync
dual-ai uninstall                                   # Clean lossless rollback
```

### Public MCP Tools (9 exposed; 24 additional App-only tools hidden from models)

| MCP Tool | Purpose | Access Boundary |
|---|---|---|
| `dual_ai_open_swarm` | Open interactive star-map panel (`live` / `simulation`) | UI open only |
| `dual_ai_status` | Query providers, model catalog, balances & quotas | Read-only |
| `dual_ai_consult` | Smart single-route read-only expert consultation | Read-only worker |
| `dual_ai_debate` | Blind parallel debate across 2–3 model families | Read-only worker |
| `dual_ai_swarm` | 4-stage pipeline (`PLAN → ROUTE → REVIEW → VERIFY`) | Read-only worker |
| `dual_ai_emit_event` | `<5ms` real-time telemetry event push to star map | Telemetry only |
| `dual_ai_goal` | Goal engine (`draft / run / status / list / cancel`) | No `HOST_EXEC` or high-risk confirm |
| `dual_ai_memory` | Query evolution stats, Habit Inbox, prefs & lessons (`stats / list / inbox / prefs`) | Strictly read-only |
| `dual_ai_whoami` | Query active local profile name, role, policy & budget state | Strictly read-only (no secrets/audit) |

---

## Development & Building From Source

```bash
git clone https://github.com/a757675586/dual-ai.git
cd dual-ai
pip install -e ".[dev]"
python -B -X utf8 -m pytest -q -p no:cacheprovider

# Rebuild all 3 unified Apple Liquid Glass HTML bundles
cd apps/mcp-app && npm ci && npm run build

# Run Tauri Rust unit tests & build native desktop installers (requires Rust + tauri-cli v2)
cd ../../desktop/src-tauri && cargo test --lib
cd .. && cargo tauri build
```

---

## License

Released under the [MIT License](./LICENSE).
