import { App } from "@modelcontextprotocol/ext-apps";
import { mountDualAIGlassUI } from "./ui_core.js";

const APP_VERSION = typeof __APP_VERSION__ === "string" ? __APP_VERSION__ : "1.5.4";
const APP_ICON_PNG = typeof __APP_ICON_PNG_URI__ === "string" ? __APP_ICON_PNG_URI__ : "";
const APP_ICON_SVG = typeof __APP_ICON_SVG_URI__ === "string" ? __APP_ICON_SVG_URI__ : "";

const mcpIcons = [];
if (APP_ICON_SVG) mcpIcons.push({ src: APP_ICON_SVG, mimeType: "image/svg+xml" });
if (APP_ICON_PNG) mcpIcons.push({ src: APP_ICON_PNG, mimeType: "image/png", sizes: ["48x48"] });

const app = new App({
  name: "Dual AI Swarm",
  version: APP_VERSION,
  ...(mcpIcons.length ? { icons: mcpIcons } : {}),
});

let connected = false;
let pollInFlight = false;
let pollTimer = null;
let didInitialSnap = false;
let consecutivePollErrors = 0;

async function callTool(name, args = {}) {
  if (!connected) {
    throw new Error("MCP host not connected");
  }
  const res = await app.callServerTool({ name, arguments: args });
  if (res && res.isError) {
    const errText =
      (res.structuredContent && res.structuredContent.error) ||
      (res.content && res.content[0] && res.content[0].text) ||
      "Tool call failed";
    throw new Error(String(errText));
  }
  if (res && res.structuredContent && typeof res.structuredContent === "object") {
    return res.structuredContent;
  }
  const txt = res && res.content && res.content[0] && res.content[0].text;
  if (typeof txt === "string" && txt.trim().startsWith("{")) {
    try {
      const parsed = JSON.parse(txt);
      if (parsed && typeof parsed === "object") return parsed;
    } catch {}
  }
  return {};
}

const ui = mountDualAIGlassUI({
  platform: "mcp",
  hubSubtitle: "MCP · 实时调度",
  iconSvgUri: APP_ICON_SVG,
  defaultHostTheme: null,

  async getSnapshot() {
    if (!connected) return null;
    return callTool("dual_ai_app_snapshot", { refresh_status: false, since_seq: 0 });
  },
  async refreshStatus() {
    if (!connected) return null;
    const snap = await callTool("dual_ai_app_snapshot", { refresh_status: true, since_seq: 0 });
    return snap && snap.status ? snap.status : null;
  },
  async loadRunHistory(runId) {
    if (!connected) return { events: [] };
    return callTool("dual_ai_app_history", { run_id: runId });
  },
  async getPresets() {
    if (!connected) return { presets: [] };
    return callTool("dual_ai_app_presets", {});
  },
  async discoverProviders(importMissing = true) {
    return callTool("dual_ai_app_discover_providers", { import_missing: Boolean(importMissing) });
  },
  async saveProvider(payload) {
    return callTool("dual_ai_app_save_provider", payload);
  },
  async toggleProvider(id, enabled) {
    return callTool("dual_ai_app_toggle_provider", { id, enabled: Boolean(enabled) });
  },
  async deleteProvider(id) {
    return callTool("dual_ai_app_delete_provider", { id });
  },
  async testProvider(payload) {
    return callTool("dual_ai_app_test_provider", payload);
  },
  async getRuntimeStatus() {
    if (!connected) return null;
    const res = await callTool("dual_ai_app_gateway_action", { action: "status" });
    return res && res.runtime ? res.runtime : res;
  },
  async saveRuntimeSettings(payload) {
    return callTool("dual_ai_app_save_runtime", payload);
  },
  async gatewayAction(action) {
    return callTool("dual_ai_app_gateway_action", { action });
  },
  async checkUpdate(force = false) {
    if (!connected) return null;
    return callTool("dual_ai_app_check_update", { force: Boolean(force) });
  },
  async runUpgrade(target = "engine") {
    return callTool("dual_ai_app_run_upgrade", { target });
  },
  async syncModels(force = true) {
    return callTool("dual_ai_app_sync_models", { force: Boolean(force) });
  },
  async getUsageStats(opts = {}) {
    if (!connected) return null;
    const args = {};
    if (opts && opts.sourceFilter) args.source_filter = String(opts.sourceFilter);
    if (opts && typeof opts.year === "number") args.year = opts.year;
    return callTool("dual_ai_app_usage_stats", args);
  },
  async resetUsageStats() {
    return callTool("dual_ai_app_usage_reset", {});
  },
  async getCodexStatus() {
    if (!connected) return null;
    return callTool("dual_ai_app_codex_status", {});
  },
  async importCodexHistory() {
    return callTool("dual_ai_app_import_codex_history", {});
  },
  async getAntigravityStatus() {
    if (!connected) return null;
    return callTool("dual_ai_app_antigravity_status", {});
  },
  async importAntigravityHistory() {
    return callTool("dual_ai_app_import_antigravity_history", {});
  },
  async getMemoryStats() {
    if (!connected) return null;
    return callTool("dual_ai_app_memory_stats", {});
  },
  async memoryAction(payload) {
    return callTool("dual_ai_app_memory_action", payload || {});
  },
  async getIdentitySummary() {
    if (!connected) return null;
    return callTool("dual_ai_app_identity_summary", {});
  },
  async identityAction(payload) {
    return callTool("dual_ai_app_identity_action", payload || {});
  },
});

function detectHostTheme(ctx) {
  if (!ctx || typeof ctx !== "object") return;
  const raw = String(ctx.theme || ctx.colorScheme || "").toLowerCase();
  if (raw.includes("light")) ui.setHostTheme("light");
  else if (raw.includes("dark")) ui.setHostTheme("dark");
}

app.onhostcontextchanged = (ctx) => {
  detectHostTheme(ctx);
};

app.ontoolresult = (result) => {
  const sc = result && result.structuredContent;
  if (!sc || typeof sc !== "object") return;
  if (sc.kind === "snapshot") {
    ui.applySnapshot(sc, { coldStart: !didInitialSnap });
    didInitialSnap = true;
  } else if (sc.kind === "run_result") {
    ui.applySnapshot(
      {
        active_run: sc.active_run,
        active_runs: sc.active_runs,
        focused_run_id: sc.focused_run_id,
        active_runs_revision: sc.active_runs_revision,
        events: sc.events || [],
        history: sc.history || [],
        metrics: sc.metrics,
      },
      { coldStart: false }
    );
    didInitialSnap = true;
  }
};

function scheduleNextPoll() {
  if (pollTimer) clearTimeout(pollTimer);
  const delay = document.hidden ? 3000 : ui.state.running ? 380 : 1100;
  pollTimer = setTimeout(runPollTick, delay);
}

async function runPollTick() {
  if (!connected || document.hidden || pollInFlight) {
    scheduleNextPoll();
    return;
  }
  pollInFlight = true;
  try {
    const cursor = ui.getPollCursor();
    const snap = await callTool("dual_ai_app_snapshot", {
      refresh_status: false,
      target_run_id: cursor.target_run_id,
      since_seq: cursor.since_seq,
    });
    if (!snap || snap.kind !== "snapshot") {
      throw new Error("Invalid MCP snapshot payload");
    }
    consecutivePollErrors = 0;
    if (typeof ui.setConnectionState === "function") ui.setConnectionState(true);
    ui.applySnapshot(snap, { coldStart: !didInitialSnap });
    didInitialSnap = true;
  } catch {
    consecutivePollErrors += 1;
    if (consecutivePollErrors >= 3 && typeof ui.setConnectionState === "function") {
      ui.setConnectionState(false);
    }
  } finally {
    pollInFlight = false;
    scheduleNextPoll();
  }
}

async function boot() {
  try {
    await app.connect();
    connected = true;
    if (typeof app.getHostContext === "function") {
      detectHostTheme(app.getHostContext());
    }
    await runPollTick();
  } catch {
    // Allow standalone preview even if opened outside MCP host
    ui.applySnapshot({ events: [], history: [], metrics: { requests: 0, reroutes: 0, errors: 0 } }, { coldStart: true });
  }
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && connected && !pollInFlight) {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    runPollTick();
  }
});

boot();
