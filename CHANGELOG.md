# Changelog

## v1.1.0 — Everyday Gemini Sync, Tri-Protocol Local Proxy Gateway & Verified Online Upgrade

### Highlights
- **Zero-Token Everyday Antigravity & Gemini Chat Auto-Sync (`hooks.json`)**:
  - Ships official Antigravity lifecycle hooks (`PreInvocation`, `PreToolUse`, `Stop`) inside the `dual-ai-swarm` plugin (`hooks.json` + `scripts/hook_runner.py`), plus Gemini CLI hook translation (`dual-ai hook --host gemini-cli`).
  - Normal everyday Gemini 4 Neon / Carbon / Hydrogen and Claude conversations light up the Liquid Glass observatory automatically without typing `/dual-ai` and without spending any extra LLM tokens.
  - Seamlessly merges with explicit `/dual-ai` invocations inside the same turn (`chat` → `dual` upgrade on one unified timeline) and always redacts secrets from captured prompts.
- **Magpie-Style Tri-Protocol Local Proxy Gateway (`127.0.0.1:17420`)**:
  - Exposes loopback-only **OpenAI (`/v1/chat/completions`, `/v1/responses`, `/v1/models`)**, **Google Gemini native (`/v1beta/models`, `:generateContent`, `:streamGenerateContent`)**, and **Anthropic (`/v1/messages`)** endpoints.
  - Supports native HTTP/SSE streaming pass-through, bidirectional cross-protocol translation (`OpenAI ↔ Gemini ↔ Anthropic`), optional local CLI subscription bridge (`agy` / `codex` / `claude` / `gemini`), and automatic `429 / 5xx` failover ("改道") with real-time observability.
  - Auto-starts quietly with Tauri Desktop, Local Web HUD, and Antigravity MCP Server; displays live `127.0.0.1:17420` right on the center hub with one-click copyable protocol endpoints, custom port, and optional OS-vault-backed local access token in Settings.
- **Verified Online Check-for-Updates & One-Click Upgrade**:
  - Added `src/dual_ai/updater.py`, CLI commands `dual-ai update` / `dual-ai upgrade` (`--check`, `--apply`, `--download-desktop`), MCP/HUD/Tauri endpoints, and a Settings **Version & Online Upgrade** card.
  - Enforces HTTPS GitHub-only download host allowlisting, verifies `SHA256SUMS.txt` before installing wheels or saving desktop installers, protects dirty local git worktrees, and refreshes Antigravity plugin/`hooks.json` + local gateway automatically.
- **Liquid Glass UI Polish**:
  - Added color-coded `chat` / `gateway` / `dual` source badges on the main routing header and history timeline, plus an interactive source filter bar (`All / Chat / Gateway / Swarm`).
  - Desktop collapsed mini-capsule updates quietly on everyday chats without forcibly popping open the full window.

## v1.0.0 — Apple Liquid Glass Observatory & Magpie-Style Provider UX

### Highlights
- **Unified Apple Liquid Glass Routing Observatory**: Redesigned Antigravity MCP App, Tauri 2 Desktop (`780×540` compact card + `268×54` mini glass capsule), and Local Web HUD from a single shared zero-CDN source (`apps/mcp-app/src/`), with adaptive Light/Dark glass themes and responsive narrow side-pane support (`360px–1440px`).
- **4-Layer Live SVG Flow & Explainable Routing**: Added real-time `Agent → Dual AI Swarm → Target Model(s)` cubic Bezier wires, flowing light beams, luminous orbs, `#1` candidate ranking rationale, automatic failover/reroute indicators, 2-line brief folding with expandable full brief & reply accordions, and real `requests / reroutes / errors` counters.
- **Magpie-Style Provider & Auth Experience**: Added 14 mainstream presets, one-click local CLI/OAuth/Ollama/LM Studio auto-discovery, visual segmented protocol selector, OS-vault API key encryption (Windows DPAPI / macOS Keychain / Linux `secret-tool`, refusing plaintext fallback), single-host-guarded smart `curl`/URL paste, live connectivity probe & model chip picker, and Antigravity quota progress bars (`remaining_percent`).
- **Frame-1 `/dual-ai` Real-Time Linkage**: Added sub-5ms `dual_ai_emit_event` MCP tool and `dual-ai emit` CLI subcommand with monotonic `run_id` chaining into `consult` / `debate` / `swarm` and atomic `current_run.json` pointer sync across processes.
- **Reliability & Platform Fixes**:
  - Fixed Antigravity custom plugin & tab icons (`logo.png` + `logo.svg` + SEP-973 MCP `2025-11-25` icon negotiation).
  - Eliminated `_STATUS_CACHE_LOCK` self-deadlock on stale status cache and routed `dual_ai_open_swarm` / `dual_ai_emit_event` onto the fast MCP lane.
  - Enforced UTF-8 stdio across Python CLI & Tauri Rust bridge to eliminate Windows CP936/GBK mojibake.
  - Preserved channel flagship models (e.g., `GPT-6.3-Astra`) and custom providers beyond 6 slots in roster snapshots.
  - Added desktop missing-CLI onboarding card with one-click copyable install command and cross-platform CI + GitHub Release automation.
