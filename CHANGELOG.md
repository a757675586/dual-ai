# Changelog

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
