# Dual AI · SWARM

> **Plug-and-play open-source multi-model AI orchestrator with a live always-on-top floating Swarm HUD.**  
> Orchestrate **official CLIs, OAuth subscription accounts, OpenAI/Anthropic/Gemini API relays, and local Ollama** with **automatic latest-model discovery**, **task-adaptive thinking effort**, **blind parallel debates**, **4-stage Swarm pipelines**, and a **zero-dependency MCP Server**.

[简体中文文档 → README.md](./README.md)

---

## Highlights

1. **Three Provider Categories Out of the Box**
   - **Official CLIs & Subscription OAuth**: Reuse your existing **Codex CLI** (ChatGPT OAuth / custom relay / local gateway), **Antigravity CLI (`agy`)** (Google & Claude subscriptions with `useG1Credits=false` enforced), **Claude Code CLI (`claude`)**, and **Gemini CLI (`gemini`)**.
   - **Universal API Relays & Direct HTTP APIs**: **OpenAI-compatible** (Sub2API, OneAPI, NewAPI, OpenRouter, DeepSeek, Groq, local Ollama & vLLM — supporting both `responses` and `chat/completions`), **Anthropic-compatible** (`/v1/messages` + extended thinking budgets), and **Gemini REST API** (`/v1beta/models` via header auth — keys never enter URLs).
   - **Local Loopback Gateways**: Supports `127.0.0.1` proxies (e.g., `magpie`, Ollama).
2. **Dynamic Model Discovery & Task-Adaptive Thinking Effort**
   - Automatically discovers the latest available models from `/v1/models`, `models_cache.json`, and `agy models` — zero hardcoded versions and never mutates `~/.codex/config.toml`.
   - Automatically routes between **flagship**, **fast**, and **large-context (500K)** models and scales thinking effort (`low` / `medium` / `high` / `xhigh`) based on task mode, attachment count, and payload size.
3. **Zero-CLI Dual Visual Surfaces (Native MCP App + Cross-Platform Multi-Monitor Tauri Desktop App)**
   - **Surface 1 — Native Antigravity MCP App Plugin (SEP-1865)**: Installed automatically via `dual-ai install` into `~/.gemini/config/plugins/dual-ai-swarm/`. Renders the interactive radial Star-Map **inline in chat**, in the **right side pane (`+` menu)**, and from the **left global sidebar** — zero terminal, zero external windows.
   - **Surface 2 — Native Cross-Platform & Multi-Monitor Tauri 2 + Rust Desktop Companion (`desktop/`)**: Native binaries for **Windows, macOS, and Linux** (with GitHub Actions CI/CD). Features a native OS system tray icon, zero console window, cross-OS Launch-at-Login toggle, and **multi-monitor awareness** (respects each monitor's `work_area` & DPI scaling, docks/expands on whichever screen it lives on, plus 1-click `⇄ Next Screen`). Tails `~/.dual-ai/events/live.jsonl` across sandboxes to auto-wake on any Antigravity/Codex/Claude/Cursor invocation and auto-folds into a corner mini-capsule 15 seconds after completion; includes built-in **`SIMULATION`** demo and **History Replay**.
4. **Three Orchestration Workflows**
   - **Smart Single-Hop Consultation**: `auto`, `ask`, `extract`, `research`, `architecture`, `build`, `debug`, `review`, `verify`, `write`.
   - **Blind Parallel Debate (`debate`)**: Dispatches the exact same prompt in parallel to 2–3 distinct model families with strict isolation.
   - **4-Stage Swarm Pipeline (`swarm`)**: `PLAN → ROUTE → REVIEW → VERIFY` multi-specialist handoff.
5. **Security by Design**
   - **Read-Only Sandboxes & Recursion Guard** (`DUAL_AI_WORKER=1`).
   - **Model-Agnostic Provider Channel Fingerprint Lock** (SHA-256 on provider + normalized endpoint, no 3xx redirects, HTTPS required for remote relays).
   - **End-to-End Secret Redaction**: Rejects `.env`, private keys, binaries, and detected credentials before leaving disk; redacts errors, HUD events, and MCP outputs.
   - **Hardened Localhost HUD**: `127.0.0.1` bind only, strict `Host`/`Origin` checks, random per-session `X-DualAI-Token`, no wildcard CORS.

---

## Quick Start (30 Seconds)

```bash
git clone https://github.com/a757675586/dual-ai.git
cd dual-ai

# Core (zero external dependencies, Python 3.10+)
pip install -e .

# Recommended: includes native frameless always-on-top overlay (PyWebView)
pip install -e ".[overlay]"
```

Launch the floating Swarm HUD immediately (click **`▶ SIMULATION`** for a zero-config live demo):

```bash
dual-ai hud
```

---

## Provider Setup

### 1. Official CLIs & OAuth Subscriptions
Any installed & authenticated `codex`, `agy`, `claude`, or `gemini` CLI is auto-detected out of the box:

```bash
dual-ai init --preset cli
dual-ai status
```

### 2. OpenAI / Anthropic / Gemini Relays & Local Ollama
Keys are referenced **only by environment variable name** — never stored in plaintext config:

```bash
# OpenAI-compatible relay (Sub2API / OneAPI / NewAPI / OpenRouter / DeepSeek)
export OPENAI_API_KEY="sk-..."
dual-ai init --preset openai-relay \
  --provider-id my-relay \
  --base-url https://your-relay.example.com/v1 \
  --api-key-env OPENAI_API_KEY

# Local Ollama (free & offline)
dual-ai init --preset ollama --base-url http://127.0.0.1:11434/v1
```

See [`examples/`](./examples/) for complete templates.

### 3. Multi-Host Skill Installer & MCP Server

```bash
# Preview changes safely
dual-ai install --dry-run

# Install skills for Antigravity, Codex, Claude Code, Gemini CLI & generate MCP snippet
# Creates timestamped backups and an uninstall manifest
dual-ai install

# Roll back cleanly anytime
dual-ai uninstall
```

Add [`examples/mcp-clients.json`](./examples/mcp-clients.json) to Cursor, Windsurf, Cline, or Claude Desktop to expose `dual_ai_status`, `dual_ai_consult`, `dual_ai_debate`, `dual_ai_swarm`, and `dual_ai_hud`.

---

## Usage Examples

```bash
dual-ai status
echo "Find concurrency bugs in this queue" | dual-ai debug --file src/queue.py
echo "Audit auth rate limiting thoroughly" | dual-ai review --model codex --effort xhigh --file src/auth.py
echo "PostgreSQL vs SQLite for an embedded ledger?" | dual-ai debate
echo "Design, implement, review and verify login rate limiting" | dual-ai swarm --file src/auth.py
echo "Preview routing without calling any API" | dual-ai build --dry-run
```

---

## License

[MIT License](./LICENSE)
