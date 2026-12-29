# Changelog

## v1.6.2 — Seamless Multi-Model Continuity, Zero-Touch Cross-Machine Bootstrap & Anti-Double-Billing Guards

### Highlights
- **Zero-Touch Cross-Machine Multi-Host Bootstrap (`src/dual_ai/installer.py`, `src/dual_ai/config.py`, `src/dual_ai/provider_store.py`, `desktop/src-tauri/src/lib.rs`)**:
  - Added `dual-ai bootstrap` and automatic background startup self-bootstrap in the Tauri Desktop App (`<5ms` fast-path once healthy, respecting user opt-out and `dual-ai uninstall`).
  - Idempotently links bidirectional `dual-ai` MCP servers into installed **Codex CLI** (`codex mcp add`) and **Claude Code CLI** (`claude mcp add --scope user`) with strict ownership markers (`dual_ai.mcp_server`) so user-customized MCP configs are never overwritten and `~/.codex/config.toml` is never directly hand-edited.
  - Generates stable cross-platform launchers (`~/.dual-ai/bin/dual-ai.cmd` and `~/.dual-ai/bin/dual-ai`), cross-platform Windows/POSIX `SKILL.md` templates, self-healing `consult.py`/`hook_runner.py` shims, and loopback discovery files (`~/.dual-ai/endpoint.{env,ps1,sh}`).
  - Expanded GUI `PATH` & native `.exe`-first binary discovery across Windows (`codex.exe` vendor binary, `agy.exe`, `claude.exe`, `Python3*`), macOS (`/opt/homebrew/bin`, `Antigravity.app`), and Linux (`~/.local/bin`, `~/.npm-global/bin`), while keeping silent env-discovered paid API keys disabled (`enabled=False, allow_paid_fallback=False`) until explicitly enabled.
- **Full Unredacted Inter-Model Collaboration & Lean Workspace Blackboard (`src/dual_ai/blackboard.py`, `src/dual_ai/orchestrator.py`, `src/dual_ai/mcp_server.py`, `src/dual_ai/security.py`)**:
  - Added `src/dual_ai/blackboard.py` (`dual-ai blackboard show|clear`), persisting a compact, workspace- & profile-isolated collaboration blackboard (2h active TTL, head+tail preservation with balanced Markdown code fences) plus a single-call `<30ms` `3s`-cached Git workspace snapshot (emitting `0` tokens on clean working trees and keeping `debate` 100% blind to prior model opinions).
  - Enabled full unredacted collaboration (`unredacted_collaboration=True`) across inter-model prompt materials, `WorkerResult` responses, and MCP `consult`/`debate`/`swarm` model payloads while retaining secret redaction on UI/WebView event streams.
- **Zero-Overhead Lazy Probing, Proportional Swarm Handoffs & Strict Anti-Double-Billing (`src/dual_ai/orchestrator.py`)**:
  - Added lazy on-demand backup provider status probing on targeted `consult` calls (`0ms` extra probe latency when the requested provider is healthy; seamless cross-family failover on pre-inference `429`/`401`/`404` admission rejections without polluting `record_habit_signal`).
  - Added strict anti-double-billing guards: isolated post-invoke SQLite/telemetry errors from model execution, prohibited retry/failover on metered API/relay `TimeoutExpired` or mid-stream `RuntimeError`, locked out timed-out families/providers from repeat calls, and replaced fixed 4,000-char Swarm stage truncation with proportional `16,000`-char stage budgeting that always preserves Stage 1 `PLAN`.
- **Accurate Star-Map Sub-Call Telemetry, Gateway Daemon Survival & Pre-Delivery Static Integrity Gate (`apps/mcp-app/src/ui_core.js`, `apps/mcp-app/src/state_helpers.js`, `src/dual_ai/mcp_server.py`, `src/dual_ai/gateway_translate.py`, `tests/test_static_integrity_gate.py`, `scripts/check.ps1`)**:
  - Fixed false `"改道 · 已改道" (Rerouted)` badges on active parent/subagent cards when an attached sub-call times out: attached `consult`/`debate`/`swarm` sub-call failures now emit `phase.changed(subcall_failed=True)` instead of terminating the parent run with `run.error`, and `classifyAccountErrorLabels()` distinguishes true reroutes (`已改道`) from timeouts (`已超时`) and errors (`未完成`).
  - Hardened gateway survival & 4-protocol translation: background `ensure_gateway_running()` during MCP `initialize` with Windows `CREATE_BREAKAWAY_FROM_JOB | DETACHED_PROCESS`, FIFO `tool_call_id` pairing for concurrent same-name Gemini `functionCall`/`functionResponse` blocks, OpenAI Responses non-delta tool arguments, and JSON-array fallback for `:streamGenerateContent` without `?alt=sse`.
  - Added automated pre-delivery static & contract verification (`scripts/check.ps1` + `tests/test_static_integrity_gate.py` with fault-injection self-tests) locking Python 3.10+ internal import resolution, closure outer-variable assignment order, 1:1 Python/Rust Admin RPC allowlist parity, and 6-manifest version sync.

## v1.6.1 — Fiber-Optic Energy Beams, Theme-Adaptive Dynamic Island Capsule & Deep Full-Stack Security Hardening

### Highlights
- **5-Layer Tapered Fiber-Optic Routing Animations & 3-Family Jewel Palettes (`apps/mcp-app/src/ui_core.js`, `apps/mcp-app/src/glass.css`)**:
  - Replaced dashed marching-ant wires and redundant left-border dots with silky 60fps `<path pathLength="100">` 5-layer tapered fiber-optic energy beams, incandescent white-hot leading sparks (`.beam-tip-core`), reverse response echo rings, and non-uniform staggered branch rhythms.
  - Added distinct Light/Dark jewel palettes across model families (**Gemini Sapphire-Indigo `#3D5AFE` / `#8AB4FF`**, **Claude Terracotta-Coral `#D9693E` / `#F0A07A`**, **Codex Jade-Teal `#0E9F8A` / `#4FD6BE`**), an Apple Intelligence rotating prism border on `.rt-hub.running`, and 3-dot staggered thinking waves.
  - Resolved a critical Windows root cause where `MinAnimate = 0` triggered global `prefers-reduced-motion: reduce` and silently disabled all JS/CSS routing telemetry animations, and fixed `.cmdk-backdrop` startup `.hidden` cascade specificity.
- **Theme-Adaptive Liquid Glass Dynamic Island Capsule (`apps/mcp-app/src/ui_core.js`, `apps/mcp-app/src/glass.css`, `desktop/src-tauri/src/lib.rs`)**:
  - Redesigned the collapsed `326×72` floating capsule to strictly follow the active theme (**Pearl Frosted Liquid Glass** in Light Mode, **Obsidian Liquid Glass** in Dark Mode) with zero double concentric borders, `1.5px` rotating prism rim when active, multi-family jewel constellation orbs, 2-line phase context, 4-bar live equalizer wave, and hover-revealed vector SVG Expand/Settings controls.
  - Added debounced background `window_state.json` persistence, Win32 minimized-coordinate (`-32000`) & DPI-scaled geometry guards, and `WaitForSingleObject` `STILL_ACTIVE` safety in `--update-handoff`.
- **Full-Stack Security & Gateway Hardening (`admin_rpc.py`, `profile_bundle.py`, `gateway.py`, `gateway_resilience.py`, `gateway_translate.py`, `hooks.py`, `installer.py`, `mcp_server.py`, `security.py`, `updater.py`)**:
  - Tightened Admin RPC to strict exact-token allowlists (blocking `argparse` `allow_abbrev` prefix bypasses, `memory --cmd ... verify-run` flag reordering, and in-process `gateway save-settings` self-shutdown races) and UTF-8 byte `hmac.compare_digest`.
  - Enforced `provider.secret_ref` validation in `_resolve_provider_api_key` (preventing Vault key exfiltration after `base_url` import changes), strict `validate_provider_id` / `validate_env_var_name` in `profile_bundle.py`, and project `cwd` resolution + `$HOME` root blocking in `load_safe_materials` / MCP tools.
  - Added incremental UTF-8 streaming decode, zero-arg `"{}"` tool-call fallback, Gemini final `parts` fallback, pre-commit SSE wall-clock TTFB deadline + partial-prefix (`b"dat"`) & preamble filtering, `CandidateCooldownBook` probe lease & exponent clamping, and registered `PostToolUse` in Antigravity `hooks.json`.

## v1.6.0 — Lossless 4-Protocol Streaming Translation, Zero-Subprocess Desktop Admin RPC, Minisign Supply-Chain Security & Elevated UX

### Highlights
- **Lossless 4-Protocol Canonical IR & Frame-by-Frame Streaming Translator (`src/dual_ai/gateway_translate.py`, `src/dual_ai/gateway.py`)**:
  - Replaced text-flattening cross-protocol fallback with a pure-stdlib hub-and-spoke Canonical IR (`dataclass`) with native extension passthrough across **OpenAI Chat (`/v1/chat/completions`)**, **OpenAI Responses (`/v1/responses`)**, **Anthropic Messages (`/v1/messages`)**, and **Google Gemini (`/v1beta/models/*`)**.
  - Preserves `tools`, `tool_calls` / `tool_use` / `functionCall`, `tool_result` / `functionResponse`, base64/URL images, and `thinking` / `reasoning` blocks across all 6 directions, with collision-safe `normalize_tool_call_id()`, recursive `sanitize_gemini_schema()`, explicit capability-matrix rejection (`CapabilityRejectionError` — zero silent semantic downgrade), thread-safe `ThoughtSignatureCache` (LRU 1000), and `ResponseStateStore` (LRU 500 for `previous_response_id` multi-turn chains).
  - Added true frame-by-frame `CrossProtocolStreamTranslator` emitting live text, thinking, and incremental tool-argument deltas before upstream EOF, strictly honoring OpenAI Responses event lifecycles and Anthropic `tool_result` ordering.
- **Zero-Subprocess Desktop Admin RPC & Privilege Separation (`src/dual_ai/admin_rpc.py`, `src/dual_ai/gateway.py`, `desktop/src-tauri/src/lib.rs`)**:
  - Added privileged loopback endpoint `POST /__dual_ai__/admin/rpc` guarded by an ephemeral per-process `admin_token` written to owner-ACL-restricted `gateway.state.json` (Windows `icacls` / POSIX `0600`), strictly rejecting browser `Origin`, forwarding headers, proxy Bearer tokens, Virtual Keys, and lifecycle/shell commands.
  - Added a direct raw-`TcpStream` loopback client in Tauri Rust that bypasses system proxies (`HTTP_PROXY`/VPN) and executes Settings/status/usage/memory/profile reads in-process in milliseconds (0 Python subprocesses spawned; seamless CLI fallback when offline).
  - Persists self-healing `~/.dual-ai/endpoint.env` and `endpoint.cmd` on every gateway start so long-lived terminals & hooks survive restarts.
- **Minisign Manifest Verification & Rust Update Handoff State Machine (`src/dual_ai/minisign.py`, `src/dual_ai/updater.py`, `.github/workflows/release-desktop.yml`, `desktop/src-tauri/src/lib.rs`)**:
  - Added pure-Python RFC 8032 Ed25519 & Minisign (`Ed` / BLAKE2b-512 `ED`) signature verifier for `SHA256SUMS.txt.minisig` plus optional CI signing hooks (`MINISIGN_SECRET_KEY`).
  - Refactored Rust update handoff into an explicit testable state machine (`decide_handoff_relaunch`, `verify_handoff_installer_file`) with fault-injection tests covering UAC cancellation rollback, MSI 3010 success, tampered SHA-256 rejection, and outside-directory blocking (Rust unit tests expanded to **8/8**).
- **Elevated Apple Liquid Glass UX, Modular Frontend & `node:test` (`apps/mcp-app/src/state_helpers.js`, `apps/mcp-app/src/ui_core.js`, `apps/mcp-app/src/glass.css`, `apps/mcp-app/tests/ui_logic.test.mjs`)**:
  - Reorganized Settings into 3 calm Liquid Glass segmented tabs (**Connections & Routing / Insights & Evolution / System & Security**) preserving 100% of features and deep-link auto-switching.
  - Added Orca-inspired **`Ctrl/Cmd+K` Frozen-Order Command & Session Jump Palette** (with `1–6` quick-pick keys and fuzzy filtering) and a restrained topbar **Most-Constrained Quota Pill** (only appears when any model family drops ≤ 25% remaining).
  - Extracted pure helpers into `state_helpers.js` and added zero-dependency Node built-in `node:test` behavioral unit tests (`npm test`).
- **Automatic Host-Executed Test Verification & Architecture Guardrails (`src/dual_ai/hooks.py`, `tests/test_arch_guardrails.py`)**:
  - Wired Antigravity `PostToolUse` & Gemini CLI `AfterTool` hooks to automatically record genuine `HOST_EXEC` verified samples when the host runs recognized test suites (`pytest`, `cargo test`, `npm test`, `node --test`, `go test`, etc.) with a structured integer `exitCode` (never trusting LLM prose).
  - Added AST-based layered import-direction guardrails preventing leaf modules from importing back into monolithic servers/CLI.
- **Tests**:
  - Added `test_gateway_translate.py`, `test_admin_rpc.py`, `test_minisign_and_updater.py`, `test_arch_guardrails.py`, `apps/mcp-app/tests/ui_logic.test.mjs`, and 3 new Rust test suites (**120+ pytest**, **8/8 Rust**, **4/4 `node:test`**).

## v1.5.6 — P0 Gateway Resilience Hardening & Magpie-Inspired Zero-Reset Live Routing Animations

### Highlights
- **P0 Local Proxy Gateway Resilience (`src/dual_ai/gateway_resilience.py`, `src/dual_ai/gateway.py`, `src/dual_ai/config.py`)**:
  - **First-Byte Commit Gate & Independent TTFB Timeout (`ttfb_timeout_sec`, default 25s)**: Separates connect/header/first-byte timeout from full stream transfer timeout (`180s`). Buffers pre-commit SSE bytes before sending HTTP 200 to the client so fake-200 empty streams (`0` bytes) and immediate pre-commit SSE error frames (`overloaded_error`, `rate_limit_error`, etc.) transparently fail over to the next candidate; once committed, expands socket timeout and never replays mid-stream.
  - **Per-Candidate Tiered Cooldown Book (`CandidateCooldownBook`)**: Cools down failed relays in memory (401/403 provider-wide `180s`, 429 honoring `Retry-After` seconds/HTTP-date or `15s` exponential backoff up to `300s`, quota 400/402 `60s` backoff, transient 5xx/network `10s` backoff), clears instantly on recovery, and includes an anti-deadlock probe picking the least-recently-failed candidate if all candidates are cooling.
  - **Semantic HTTP 400 Failover & `max_completion_tokens` Downgrade**: Decodes both raw UTF-8 and JSON-escaped `\uXXXX` relay error bodies to fail over on quota/balance/concurrency/model-unavailable 400s while blocking retries on client faults (`context_length_exceeded`, JSON schema, safety, `previous_response_not_found`); automatically downgrades `max_completion_tokens` → `max_tokens` on 400 incompatibility for a single pre-commit retry.
  - **Cross-Chunk Sliding-Window Stream Secret Redactor (`StreamSecretRedactor`)**: Uses suffix-prefix overlap buffering on native SSE and JSON responses so active upstream API keys split across arbitrary TCP chunk boundaries are redacted to `[REDACTED]` with zero false positives.
  - **Anthropic `POST /v1/messages/count_tokens` & Channel-Isolated Prompt Cache Affinity**: Added `/v1/messages/count_tokens` (native Anthropic upstream passthrough with automatic ASCII/CJK + tools/media local heuristic fallback) and deterministic per-provider `SHA-256` Prompt Cache key isolation (`dai_pc_<hash>`).
- **Magpie-Inspired Zero-Reset Live Routing Animations (`apps/mcp-app/src/ui_core.js`, `apps/mcp-app/src/glass.css`)**:
  - Replaced destructive `textContent = ""` refreshes with stable-key incremental DOM reuse (`acctNodeMap`, `wireBaseMap`, `wireFlowMap`) so active animations never reset on high-frequency tool/snapshot updates.
  - Widened active routing links to `48px` and unified all motion into a single on-demand `requestAnimationFrame` engine (zero idle CPU): 15fps `--rt-dash` (`3 5`, `24px/s`), solid blue comet orbs with live Bézier tails + hollow emerald streaming return rings, `1200ms` cosine breathing docked port orbs, expanding Hub shockwave rings + logo micro-spring, and crisp visible liquid card sweep (`1.85s`).
- **Tests**:
  - Added `tests/test_gateway_resilience.py` (5 unit + real loopback E2E tests covering empty-200 failover, SSE error failover, escaped Chinese 400 quota failover, non-retryable 400 guard, `max_completion_tokens` downgrade, cross-chunk key redaction, cache key isolation, and `/v1/messages/count_tokens`); full suite **110/110 pytest**, **5/5 Rust**.

## v1.5.5 — Seamless Desktop Self-Upgrade, Transparent Dynamic Island Capsule & Live Call Animations

### Highlights
- **Seamless One-Click Desktop Self-Upgrade (`desktop/src-tauri/src/main.rs`, `desktop/src-tauri/src/lib.rs`, `apps/mcp-app/src/desktop_entry.js`, `apps/mcp-app/src/ui_core.js`)**:
  - Added a pure-Rust, zero-script self-upgrade handoff (`--update-handoff` via `~/.dual-ai/updates/.handoff-updater.exe`): waits for the old process PID via Win32 `OpenProcess` + `WaitForSingleObject`, re-verifies installer SHA-256 within `~/.dual-ai/updates`, executes NSIS `/S` (or interactive / MSI `/passive /norestart`) via `ShellExecuteExW`, and automatically relaunches `dual-ai-swarm.exe --just-updated` with a calm post-upgrade toast (or restores the previous binary on cancel/failure).
  - Added a quiet topbar update badge (`↑ vX.Y.Z`) fed by a non-intrusive background update check 4 seconds after startup, a running-task safety guard when upgrading mid-run (explicit silent-upgrade & wizard buttons), and an explicit reinstall option when already up-to-date.
- **True Transparent Dynamic Island Liquid Glass Capsule & Free Dragging (`desktop/src-tauri/tauri.conf.json`, `desktop/src-tauri/Cargo.toml`, `desktop/src-tauri/src/lib.rs`, `apps/mcp-app/src/glass.css`, `apps/mcp-app/src/ui_core.js`)**:
  - Enabled native window transparency (`transparent: true`, `macOSPrivateApi: true`) and dynamic `set_shadow(false)` in capsule mode (`296×64` logical window with shadow padding around the `44px` Liquid Glass pill), eliminating the opaque rectangular border around collapsed capsules while preserving the full luminous Liquid Glass aesthetic when expanded.
  - Added a 4px screen-coordinate drag-vs-click threshold invoking native `start_window_drag`, hover-revealed expand (`⤢`) and settings (`⚙`) micro-actions, drag grip (`⋮⋮`), multi-monitor `work_area`-clamped position/size persistence (`~/.dual-ai/window_state.json`), and a tray **"重置窗口与胶囊位置 (Reset Position)"** recovery item.
- **Everyday Ergonomics & Restrained UX (`apps/mcp-app/src/ui_core.js`, `apps/mcp-app/src/glass.css`, `desktop/src-tauri/src/lib.rs`)**:
  - Added double-click on the titlebar drag strip to collapse into the capsule, global shortcuts `Ctrl/Cmd+M` (toggle capsule) and `Ctrl/Cmd+,` (toggle Settings), `Escape` to dismiss popovers/Settings, and restrained background behavior (background runs update the capsule indicator without yanking the window open).
  - Preserved the full luminous `v1.5.4` Apple Liquid Glass look while retaining accessible semantic text contrast tokens, `prefers-reduced-transparency`, `prefers-contrast: more`, and `prefers-reduced-motion` support.
- **Live Active-Call Routing Animations (`apps/mcp-app/src/ui_core.js`, `apps/mcp-app/src/glass.css`)**:
  - Added a continuous bidirectional luminous orb heartbeat (`1250ms` cycle) flowing across both active wires (`Antigravity ↔ Dual AI Swarm ↔ Active Model`) while a call is running and visible, paired with glowing faster wire flow (`0.62s`), central Hub breathing halo (`hubBreathe`), and a subtle diagonal liquid light sweep (`cardSweep`) across the active model card.
- **Tests**:
  - Added `test_window_clamping_and_handoff_arg_parser`; full suite **105/105 pytest**, **5/5 Rust** (0 warnings).

## v1.5.4 — Codex-Led Full-Stack Hardening (Auto-Upgrade, CLI Isolation, Tauri Trust Chain, Bridges & Two-Stage CI)

### Highlights
- **CLI Crash Fixes, Write Isolation & Contract Hardening (`src/dual_ai/cli.py`)**:
  - Fixed P0 `NameError` on missing top-level `Path` and `SecurityError` imports in `_handle_upgrade` (`--download-dir` / `--all`) and `_handle_profile export`, and added a permanent compiler-exact `symtable` guardrail test (`test_src_zero_undefined_globals_via_symtable`) across `src/dual_ai/`.
  - Enforced `DUAL_AI_HOST_EXEC` / `DUAL_AI_WORKER` write isolation and atomic replacement on `profile export <path>`, added `utf-8-sig` BOM handling on import, placed `_handle_upgrade` action flags in a mutually exclusive group, fixed `dual-ai mcp --help` stdin hang and `dual-ai models sync --help`, fixed `memory verify-run` exit codes (`1` on failed check, `124` on timeout) and explicit `--run-id` attribution, checked `memory pause/resume` persistence errors, and made `goal verify --dry-run` truly side-effect-free.
- **Auto-Upgrade Engine Hardening (`src/dual_ai/updater.py`)**:
  - Fixed false `desktop_update_available` when local editable engine is ahead of remote while installed desktop already matches remote.
  - Added strict SemVer & prerelease ordering (blocking `0.0.0` / invalid tags), wheel `.dist-info/METADATA` package name & version anti-downgrade check before `pip install`, auto-detected desktop version downgrade protection, single re-entrant `_upgrade_mutex()` across `perform_full_upgrade()`, conflicting `SHA256SUMS.txt` rejection, `max_redirects` + cross-origin `If-None-Match` stripping, HTTP 200 / `Content-Length` truncation checks, strict Linux/Windows arch filtering, accurate flavor inference on cache reuse, and strict `sync_local_components()` verification (no resurrecting deleted plugins from stale manifests; requires non-empty gateway version and changed positive PID).
- **Tauri Desktop Rust Trust Chain & Cross-Platform Fixes (`desktop/src-tauri/src/lib.rs`)**:
  - Upgraded Windows launcher to `ShellExecuteExW` + `GetLastError()` + native `OsStrExt::encode_wide()` (properly catching `ERROR_CANCELLED = 1223` when UAC is declined) and UTF-16 length checks in `strip_windows_verbatim_prefix`.
  - Strict `cfg!(target_os)` + non-empty flavor + filename binding in `validate_trusted_installer_for_launch`, immediate invalidation of stale `VerifiedInstaller` before starting a new download, explicit allowlists for `run_upgrade` / `gateway_action`, `async` + `spawn_blocking` SHA-256 verification with `installer_launching` double-click guard, 30s cache for non-Windows `local_today_ymd()`, and split Windows-only unit test so macOS/Linux `cargo test` compiles cleanly.
- **Unified Frontend & Three-Host Bridges (`apps/mcp-app/src/`)**:
  - Fixed desktop one-click `handleRunUpgrade("all")` `needs_local_sync` check, `syncRes.ok` validation, and desktop-only download guard (`comp.desktop_update_available`) in `ui_core.js`.
  - Added strict JSON parsing + `AbortController` timeouts in `hud_entry.js`, independent `Promise.allSettled` listener setup + startup event buffering + runtime epoch guard in `desktop_entry.js`, and invalid-snapshot disconnect counting + `active_runs_revision` forwarding in `main.js`.
- **Two-Stage Release CI Hardening (`.github/workflows/release-desktop.yml`)**:
  - Added `resolve-ref` job pinning canonical tag + commit SHA across all jobs with version parity verification, tag & `release-publish-latest` concurrency locks, explicit core artifact downloads preserving existing remote DMG checksums, and SemVer-guarded `Latest` promotion so old tags and prereleases can never hijack `Latest`.
- **Tests**:
  - Added `test_src_zero_undefined_globals_via_symtable`, `test_cli_handle_upgrade_e2e_and_no_false_desktop_outdated`, `test_codex_audit_updater_hardening_regressions`, and `test_codex_audit_cli_hardening_regressions`; full suite **105/105 pytest**, **4/4 Rust** (0 warnings), Python 3.10 AST clean.

## v1.5.3 — Evolution UX Upgrade (Everyday Verify-Run, Workspace Labels, Shadow Previews) & Resilient Two-Stage Releases

### Highlights
- **Everyday `HOST_EXEC` Verification Entry (`src/dual_ai/experience_store.py`, `src/dual_ai/cli.py`)**:
  - Added `dual-ai memory verify-run --cmd "pytest -q"` and `record_everyday_verified_outcome()` so everyday `/dual-ai` tasks can record genuine `HOST_EXEC` verified samples (idempotent on `run_id`, blocked inside `DUAL_AI_WORKER` / `DUAL_AI_HOST_EXEC`, auto-filling latest `/dual-ai` run context) and advance the ladder to `L3`/`L4`.
- **Distinct Workspace Labels & Shadow Routing Previews (`src/dual_ai/experience_store.py`, `apps/mcp-app/src/ui_core.js`, `apps/mcp-app/src/glass.css`)**:
  - Persisted privacy-safe folder basenames in `~/.dual-ai/scope_labels.json` (`当前 · <name>` vs `其他项目 #<hash>`) to eliminate duplicate identical `"当前项目"` badges across separate workspaces.
  - Added `list_shadow_routing_previews()` and `next_step_hints` in Settings **Evolution & Memory**: shows exact days/sessions countdown to Habit Inbox, `0/5` verified progress with a copyable verify command, and concrete `±20%` routing weight delta previews with one-click switch to Active mode once `verified_samples >= 5`.
- **Resilient Two-Stage Release Pipeline (`.github/workflows/release-desktop.yml`)**:
  - Split desktop releases into core (`windows-x64` + `linux-x64`) and macOS (`macos-arm64` + `macos-x64`): Python + Windows + Linux publish immediately upon completion (~5 min), and macOS `.dmg` assets append cleanly with merged `SHA256SUMS.txt` without ever blocking core releases when free macOS runners queue out.
- **Tests**:
  - Added `test_evolution_ux_workspace_labels_everyday_verify_run_and_shadow_previews`; full suite **101/101 pytest**, **3/3 Rust**, **55/55 Python 3.10 AST clean**.

## v1.5.2 — Hardened Auto-Upgrade, Multi-Component Drift Detection & One-Click Desktop Handoff

### Highlights
- **Multi-Component Version Inventory & Auto-Detection (`src/dual_ai/updater.py`)**:
  - Added `collect_component_inventory()` covering Python engine (on-disk vs loaded), installed host plugins (`plugin.json`), local loopback gateway (`/health` version & PID), and Desktop app.
  - Added pure-stdlib installed Desktop auto-detection on Windows (PE `VS_FIXEDFILEINFO` via `ctypes` + Uninstall Registry) and macOS (`Info.plist`), so CLI, MCP App, and Web HUD accurately flag outdated desktop executables (e.g. `v1.2.4` vs `v1.5.2`) instead of falsely reporting "Up to date".
- **Proxy-Aware Streaming Downloader, ETag Cache & Supply-Chain Hardening (`src/dual_ai/updater.py`)**:
  - Replaced raw `http.client` with stdlib `urllib.request` (`ProxyHandler` + strict TLS + `_SafeGitHubRedirectHandler`), supporting system/env proxies, relative `Location` redirects, per-hop HTTPS/GitHub allowlist checks, and stripping `Authorization`/`Cookie` headers on every redirect (`GH_TOKEN`/`GITHUB_TOKEN` sent only to `api.github.com` via `add_unredirected_header`).
  - Streamed downloads to `.part` temporary files with incremental SHA-256 hashing, disk-space and byte-cap checks, `fsync` + atomic `replace()`, automatic `.part` cleanup on mismatch, and cached verified reuse inside `~/.dual-ai/updates`.
  - Added 5-minute ETag/304 release cache with `403`/`429` rate-limit fallback, removed unverified `git+https://` wheel fallback (`WHEEL_ASSET_MISSING`), blocked downgrades by default (`DOWNGRADE_BLOCKED`), added OS-level cross-process `upgrade.lock` (non-reentrant-safe `_sync_local_components_unlocked`), and added independent `sync_local_components()` with verified gateway PID/version restart checks.
- **Trusted Rust Installer State & One-Click Windows Handoff (`desktop/src-tauri/src/lib.rs`, `apps/mcp-app/src/ui_core.js`)**:
  - Fixed trust-boundary inversion: `AppState.verified_installer` is populated exclusively by Rust after independent canonical-path & SHA-256 verification inside `~/.dual-ai/updates` (blocking arbitrary JS path/hash injection and Windows Junction/reparse points via `FILE_ATTRIBUTE_REPARSE_POINT`).
  - Added `detect_desktop_flavor()` (`nsis` / `msi` / `portable` / `dmg` / `appimage` / `deb`) with strict flavor-to-extension launch allowlists, `GetSystemDirectoryW`-resolved `msiexec.exe`, and `ShellExecuteW` UAC-safe launch + graceful `app.exit(0)` file-lock release.
  - Added true one-click **"Upgrade All (Engine + Plugins + Desktop)"** (`dual-ai upgrade --all`, `target="all"`) and a 4-component version matrix in Settings across MCP App, Tauri Desktop, and Web HUD.
- **Faster Release CI (`desktop/src-tauri/Cargo.toml`, `.github/workflows/release-desktop.yml`)**:
  - Switched Rust release profile to `lto = "thin"` + `codegen-units = 16` (`e7aed4f`) and parallelized `build-desktop` with Python tests.
- **Tests**:
  - Added `tests/test_updater_hardening.py` (6 tests); full suite now **100/100 pytest**, **3/3 Rust** (0 warnings), **55/55 Python 3.10 AST clean**.

## v1.5.1 — Evolution Hardening, Full-Repo Audit & Multi-Model Security Fixes

### Highlights
- **UI Crash Fixes, Cold-Start Hydration & Honest Copy (`apps/mcp-app/src/ui_core.js`, `apps/mcp-app/src/glass.css`, `desktop/src-tauri/src/lib.rs`)**:
  - Fixed silent `ReferenceError` crashes in token formatting (`fmtCompactTokens` → `fmtTokens`), `renderExpandPane()` (undefined `idle`), and `replayRun()` (undefined `p` swallowed by empty `catch {}`), and added per-panel `try/catch` isolation in `renderAll()`.
  - Hydrated active Profile on cold start via `bridge.getIdentitySummary()` across MCP App, Desktop, and Web HUD instead of hardcoding `"个人"`.
  - Fixed misleading/inverted copy: audit badge now reads `HMAC-SHA256 防篡改审计链完整`, auto-effort subtitle reads `不支持时自动剥离重试`, and Profile budget/switch hints clearly state monthly USD budget is display-only; desktop `profile_create` now forwards `--token-limit`.
- **Evolution & Memory v3 Hardening (`src/dual_ai/experience_store.py`, `src/dual_ai/orchestrator.py`, `src/dual_ai/router.py`, `src/dual_ai/goal_engine.py`)**:
  - Added v2 → v3 schema migration with strict bitwise anti-echo-chamber isolation of `observation_samples`, `_writes_allowed()` guards on retries/finalization, 3-key habit aggregation (`list_habit_progress` / `pin_habit_progress`), and `claim_goal_outcome_feedback`.
  - Wired `pin_pref` / `pin_pref_global` across CLI, HUD server, MCP App-only endpoints, Tauri Rust bridge, and a collapsible progress panel in Settings.
  - Wired active Profile `routing_policy` and `default_effort` into `consult` / `debate` / `swarm` / `goal` (strictly subordinate to explicit arguments and workspace preferences), fixed `auto_refresh_hours` `0 or 6` bug, persisted Goal `active_lessons_used`, and refreshed `lessons.last_used_ts` so L4 is reachable.
  - Fixed Goal `verify_criterion` timed-out solver attribution, cross-workspace isolation, and `_ZERO_TEST_RE` false positives (e.g. `"10 passed in"`).
- **Gateway Virtual-Key Security, Billing & Lease Idempotency (`src/dual_ai/gateway.py`, `src/dual_ai/identity_store.py`)**:
  - Added provider-scoped ACL normalization (`_split_acl_model_ref` / `_is_model_allowed_by_acl`): blocks empty `model` bypasses, prevents `openai/gpt-4o` from widening to `openrouter/gpt-4o`, and re-checks ACL post-ranking for every candidate including failover hops.
  - Enforced `allow_cli_bridge=False` against explicit `codex/...` prefixes and applied bound virtual-key `profile_id` routing policies.
  - Closed SSE disconnect/missing-usage free-riding by tracking `usage_tracker["started"]` and forwarded `out_bytes` across all 3 streaming paths, settling conservatively against `est_req_tok + out_bytes // 4`, and emitting `worker.failed` + `run.error` on mid-stream exceptions.
  - Added expired-lease reclamation on gateway startup and `list_virtual_keys()` using zero-reserved tombstones (`tokens=0, expires_ts=-1`, 24h retention) so late `settle_key_quota()` commits `used_tokens` without double-releasing `reserved_tokens`.
  - Made `create_virtual_key()` fail-closed on non-negative `quota_limit_usd` (directing users to `quota_limit_tokens`).
- **Honest Provider Probing, Safe Bundle Origin Checks & Watchers (`src/dual_ai/providers/`, `src/dual_ai/profile_bundle.py`, `src/dual_ai/hooks.py`, `src/dual_ai/provider_store.py`, `src/dual_ai/model_registry.py`)**:
  - `_fetch_models` now raises redacted `ProviderUnavailable` on connection failures, timeouts, `429`, `5xx`, or non-JSON HTML responses; only HTTP `404`/`405` degrades to fallback models.
  - `profile_bundle.py` preserves all allowed provider fields on update, refuses import when `config.json` is corrupted, detaches local Vault `secret_ref` (`reauth_required_providers`) on normalized origin `(scheme, idna_host, port)` changes (including port swaps and `https → http` downgrades), and immediately refreshes `bind_http_provider()`.
  - Narrowed `sync.track_tools=False` so subagent linking and `/dual-ai` handoff merge still work; `discover_local_providers` respects `dismissed_providers`; `upsert_provider` preserves `pin_flagship`/`pin_fast`; `is_registry_stale` honors `refresh_hours <= 0`.
- **Tests & Documentation**:
  - Added `tests/test_evolution_pipeline_hardening.py` (7 tests) and `tests/test_fake_feature_audit_fixes.py` (8 tests); full suite now **94/94 pytest**, **3/3 Rust**, **54/54 Python 3.10 AST clean**.
  - Updated `CHANGELOG.md`, `README.md`, and `README_EN.md` to cover `v1.3.0`–`v1.5.1`.

## v1.5.0 — Local-First User Profiles, Safe Bundles, Virtual API Keys & Keyed HMAC Audit Chain

### Highlights
- **Local-First Multi-Profile Identity (`src/dual_ai/identity_store.py`)**:
  - Added an isolated `identity.sqlite3` store (`users`, `profiles`, `virtual_api_keys`, `quota_reservations`, `audit_logs`) with zero-login local owner default (`local_owner` / `local-default`).
  - Added top-bar quick profile switcher, Settings **Users & Keys** card (`Profiles / Keys / Audit` tabs), `dual-ai profile` CLI (`summary|list|active|create|use|delete|export|preview-import|import|snapshots|rollback`), and read-only `dual_ai_whoami` MCP tool.
- **Secret-Free Cross-Machine Profile Bundles (`src/dual_ai/profile_bundle.py`)**:
  - Supports exporting and importing `.daiprofile.json` bundles with strict secret/command exclusion, URL credential blocking (`user:pass@`, `?key=`), two-step safety preview (`base_url_changes` require explicit confirmation), and automatic pre-import snapshots (5-slot rolling history).
  - Snapshot rollback restores only the `profiles` table transactionally (`restore_profiles_table_only()`) and appends a `profile.rollback` audit event so quotas and audit history cannot be reset by rollback.
- **Tri-Protocol Virtual API Keys & Two-Phase Atomic Quotas (`src/dual_ai/gateway.py`)**:
  - Issues hashed-only `sk-dai-...` virtual API keys (plaintext shown strictly once at creation) with model allowlists, RPM rate limits, monthly token quotas, expiration, revocation, and `GET /v1/dai/me` self-inspection across OpenAI, Gemini, and Anthropic gateway endpoints.
  - Enforces two-phase token quota reservation & settlement (`reserve_key_quota` / `settle_key_quota`) on the loopback gateway, plus `Host` allowlisting, `Origin` + `application/json` CSRF guards, and proxy-header revocation of zero-key loopback exemption.
- **Keyed HMAC-SHA256 Tamper-Evident Audit Chain & Redaction Fixes**:
  - Chains audit entries with `.identity_pepper`-derived `HMAC-SHA256` and deterministic integer millisecond timestamps, verifiable via `dual-ai key audit` and the Settings **Audit** tab.
  - Fixed `redact_obj()` in `src/dual_ai/security.py` so numeric quota fields (e.g., `monthly_token_limit`, `used_tokens`) are preserved instead of masked as `[REDACTED]`, and extended redaction regex to cover full dotted `sk-dai-<hex>.<secret>` keys (`727db54`).

## v1.4.0 — Two-Layer Scoped Learning, Lexicographic Routing & Habit Inbox

### Highlights
- **Structured Experience Memory & Habit Inbox (`src/dual_ai/experience_store.py`)**:
  - Introduced two-layer scoped preference learning (project vs. global), lesson lifecycle (`candidate` / `active` / `retired`), Habit Inbox suggestions, and lexicographic routing adjustments.
  - Added `dual-ai memory` CLI (`stats|list|inbox|prefs|promote|retire|purge|apply_pref|apply_pref_global|mute_pref|forget_pref|record_override|record_ignore|pause|resume`) with privilege isolation blocking all mutations inside `DUAL_AI_WORKER` / `DUAL_AI_HOST_EXEC`.
  - Added strictly read-only `dual_ai_memory` MCP tool (`stats|list|inbox|prefs`) plus App-only management endpoints (`dual_ai_app_memory_stats` / `dual_ai_app_memory_action`) and Settings UI integration (`b720f6e` fixed `apply_runtime_settings` call in CLI).

## v1.3.0 — Goal-Directed Closed-Loop Multi-Model Engine (L1–L4)

### Highlights
- **Goal Mode Closed-Loop Engine (`src/dual_ai/goal_contract.py`, `src/dual_ai/goal_engine.py`)**:
  - Added multi-round `draft → solve → verify` goal orchestration (L1–L4) with configurable rounds, token budget, solver count, and host-side verification boundaries (`HOST_EXEC`).
  - Added `dual-ai goal` CLI (`run|draft|verify|status|list|cancel`) and `dual_ai_goal` MCP tool (high-risk confirmation and `verify` host execution remain CLI-only).
  - Removed backslash inside f-string in goal engine for Python 3.10 compatibility (`040d16f`).

## v1.2.5 — MCP Tool Schema Redaction Fix & Faster Release CI

### Highlights
- Bypassed secret redaction on static MCP `tools/list` JSON schemas (`c49ef35`) so schema fields containing key-like property names remain intact.
- Switched CI/Release desktop build to prebuilt `tauri-cli v2` via `taiki-e/install-action` (`ddf7c03`).

## v1.2.4 — Full-Stack UX Polish, Concurrency Lifecycle & Token Reliability

### Highlights
- Refined multi-session concurrency lifecycle handling, token accounting reliability, and shared UI responsiveness across MCP App, Tauri Desktop, and Web HUD (`2b386e3`).

## v1.2.3 — Subagent Keepalive, Live Heartbeat & Read-Only Antigravity Usage Sync

### Highlights
- Added subagent keepalive, live heartbeat updates, and official sidebar title syncing (`666fe38`).
- Added read-only Antigravity Gemini/Claude token usage import and `dual-ai antigravity` CLI (`status|import-history|sync-titles`).

## v1.2.2 — 53-Week Full-Year Heatmap & Zero-Touch Codex Linkage

### Highlights
- Upgraded Token Activity to a full 53-week annual heatmap with real chat title and model rollups (`d161073`).
- Added zero-touch read-only Codex linkage and `dual-ai codex` CLI (`status|import-history`).

## v1.2.1 — Codex-Style Token Activity Heatmap, Dialog/Model Split & CSS Guardrails

### Highlights
- Added Codex-style Token Activity heatmap, separated conversation title from model display, tightened narrow-pane CSS overflow guardrails, and hardened full-stack UI interactions (`572807b`).

## v1.2.0 — Persistent Model Registry, Adaptive Reasoning Router & SQLite Token Usage

### Highlights
- Added persistent latest-model registry (`models_registry.json`, `dual-ai models` / `models sync`), adaptive reasoning effort routing, and SQLite token usage tracking (`usage_stats.sqlite3`, `dual-ai usage`) (`627b1ab`).
- Added concurrent parallel star-map animations for multi-session runs (`2d3ebb1`), full EN/ZH i18n parity with concise timeline & macOS-style scrollbars (`9cd2191`), SHA-256 updater filename space-normalization fix (`682b0fd`), and desktop FIPS 180-4 SHA-256 & safe-open unit tests (`21eaedd`).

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
