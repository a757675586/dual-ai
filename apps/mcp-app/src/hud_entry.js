import { mountDualAIGlassUI } from "./ui_core.js";

const APP_ICON_SVG = typeof __APP_ICON_SVG_URI__ === "string" ? __APP_ICON_SVG_URI__ : "";
const TOKEN = new URLSearchParams(window.location.search).get("token") || "";

function authHeaders(extra = {}) {
  const h = { ...extra };
  if (TOKEN) h["X-DualAI-Token"] = TOKEN;
  return h;
}

function withToken(path) {
  if (!TOKEN) return path;
  return path + (path.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(TOKEN);
}

async function parseJsonResponse(resp) {
  if (resp.status === 204) return {};
  const text = await resp.text();
  let data = null;
  if (text && text.trim()) {
    try {
      data = JSON.parse(text);
    } catch {
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      throw new Error(`Invalid JSON response from HUD server (HTTP ${resp.status})`);
    }
  } else {
    data = {};
  }
  if (!resp.ok) {
    throw new Error((data && data.error) || `HTTP ${resp.status}`);
  }
  if (data === null || typeof data !== "object") {
    throw new Error(`Unexpected response payload (HTTP ${resp.status})`);
  }
  return data;
}

async function fetchWithTimeout(path, init, timeoutMs) {
  const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
  const timer = ctrl && timeoutMs > 0 ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
  try {
    return await fetch(withToken(path), ctrl ? { ...init, signal: ctrl.signal } : init);
  } catch (err) {
    if (err && err.name === "AbortError") {
      throw new Error(`Request timed out (${Math.round(timeoutMs / 1000)}s): ${path}`);
    }
    throw err;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

async function apiGet(path, { timeoutMs = 35000 } = {}) {
  const resp = await fetchWithTimeout(path, { headers: authHeaders() }, timeoutMs);
  return parseJsonResponse(resp);
}

async function apiPost(path, body = {}, { timeoutMs = 45000 } = {}) {
  const resp = await fetchWithTimeout(
    path,
    {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(body),
    },
    timeoutMs
  );
  return parseJsonResponse(resp);
}

const _bootQs = new URLSearchParams(window.location.search);
const _bootTheme = _bootQs.get("theme");
let ui = null;

ui = mountDualAIGlassUI({
  platform: "hud",
  hubSubtitle: `${window.location.host || "127.0.0.1:4299"}`,
  iconSvgUri: APP_ICON_SVG,
  defaultHostTheme: _bootTheme === "light" || _bootTheme === "dark" ? _bootTheme : null,
  expandFull() {
    if (ui) ui.setCollapsed(false);
  },
  collapseToPill() {
    if (ui) ui.setCollapsed(true);
  },

  async getSnapshot() {
    return apiGet("/api/snapshot");
  },
  async refreshStatus() {
    return apiGet("/api/status?refresh=1");
  },
  async loadRunHistory(runId) {
    return apiGet(`/api/history/${encodeURIComponent(runId)}`);
  },
  async getPresets() {
    return apiGet("/api/presets");
  },
  async discoverProviders(importMissing = true) {
    return apiPost("/api/providers/discover", { import_missing: Boolean(importMissing) });
  },
  async saveProvider(payload) {
    return apiPost("/api/providers", payload);
  },
  async toggleProvider(id, enabled) {
    return apiPost("/api/providers/toggle", { id, enabled: Boolean(enabled) });
  },
  async deleteProvider(id) {
    return apiPost("/api/providers/delete", { id });
  },
  async testProvider(payload) {
    return apiPost("/api/providers/test", payload);
  },
  async getRuntimeStatus() {
    return apiGet("/api/runtime");
  },
  async saveRuntimeSettings(payload) {
    return apiPost("/api/runtime/settings", payload);
  },
  async gatewayAction(action) {
    return apiPost("/api/gateway/action", { action });
  },
  async checkUpdate(force = false) {
    return apiGet(force ? "/api/update/check?force=1" : "/api/update/check");
  },
  async runUpgrade(target = "engine") {
    return apiPost("/api/update/apply", { target }, { timeoutMs: 310000 });
  },
  async syncModels(force = true) {
    return apiPost("/api/models/sync", { force: Boolean(force) });
  },
  async getUsageStats(opts = {}) {
    const qs = new URLSearchParams();
    if (opts && opts.sourceFilter) qs.set("source", String(opts.sourceFilter));
    if (opts && typeof opts.year === "number") qs.set("year", String(opts.year));
    const q = qs.toString();
    return apiGet(`/api/usage/stats${q ? `?${q}` : ""}`);
  },
  async resetUsageStats() {
    return apiPost("/api/usage/reset", {});
  },
  async getCodexStatus() {
    return apiGet("/api/codex/status");
  },
  async importCodexHistory() {
    return apiPost("/api/codex/import-history", {});
  },
  async getAntigravityStatus() {
    return apiGet("/api/antigravity/status");
  },
  async importAntigravityHistory() {
    return apiPost("/api/antigravity/import-history", {});
  },
  async getMemoryStats() {
    return apiGet("/api/memory/stats");
  },
  async getIdentitySummary() {
    return apiGet("/api/identity/summary");
  },
  async identityAction(payload) {
    return apiPost("/api/identity/action", payload || {});
  },
  async memoryAction(payload) {
    return apiPost("/api/memory/action", payload || {});
  },
});

window.__DUAL_AI_UI__ = ui;
if (_bootTheme === "light" || _bootTheme === "dark") {
  ui.state.themePref = "auto";
  ui.setHostTheme(_bootTheme);
}
if (_bootQs.get("collapsed") === "1") {
  ui.setCollapsed(true);
}

async function bootHud() {
  try {
    const snap = await apiGet("/api/snapshot");
    if (snap) ui.applySnapshot(snap, { coldStart: true });
  } catch {}

  apiGet("/api/status")
    .then((st) => {
      if (st) ui.applyStatusReport(st);
    })
    .catch(() => {});

  apiGet("/api/runtime")
    .then((rt) => {
      if (rt && typeof ui.applyRuntime === "function") ui.applyRuntime(rt);
    })
    .catch(() => {});

  let lightRefreshInFlight = false;
  let lightRefreshPending = false;
  let lightRefreshTimer = null;

  const runLightRefresh = () => {
    if (lightRefreshInFlight) {
      lightRefreshPending = true;
      return;
    }
    lightRefreshInFlight = true;
    apiGet("/api/snapshot")
      .then((snap) => {
        if (snap) {
          ui.applySnapshot(
            {
              history: snap.history,
              metrics: snap.metrics,
              active_runs: snap.active_runs,
              focused_run_id: snap.focused_run_id,
              active_runs_revision: snap.active_runs_revision,
            },
            { metadataOnly: true }
          );
        }
      })
      .catch(() => {})
      .finally(() => {
        lightRefreshInFlight = false;
        if (lightRefreshPending) {
          lightRefreshPending = false;
          scheduleLightRefresh(150);
        }
      });
  };

  const scheduleLightRefresh = (delayMs = 250) => {
    if (lightRefreshTimer) clearTimeout(lightRefreshTimer);
    lightRefreshTimer = setTimeout(() => {
      lightRefreshTimer = null;
      runLightRefresh();
    }, delayMs);
  };

  if (typeof EventSource !== "undefined" && window.location.protocol !== "file:") {
    let es = null;
    let reconnectTimer = null;
    let reconnectDelay = 1200;

    const connectSse = () => {
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (es) {
        try { es.close(); } catch {}
        es = null;
      }
      try {
        es = new EventSource(withToken("/events"));
        es.onopen = () => {
          reconnectDelay = 1200;
          if (typeof ui.setConnectionState === "function") ui.setConnectionState(true);
        };
        es.onerror = () => {
          if (typeof ui.setConnectionState === "function") ui.setConnectionState(false);
          if (es && es.readyState === EventSource.CLOSED) {
            const wait = reconnectDelay;
            reconnectDelay = Math.min(reconnectDelay * 2, 10000);
            reconnectTimer = setTimeout(connectSse, wait);
          }
        };
        es.addEventListener("snapshot", (msg) => {
          try {
            const snap = JSON.parse(msg.data);
            if (typeof ui.setConnectionState === "function") ui.setConnectionState(true);
            ui.applySnapshot(snap, { coldStart: false });
          } catch {}
        });
        es.addEventListener("run_event", (msg) => {
          try {
            const ev = JSON.parse(msg.data);
            ui.ingestLiveEvent(ev);
            if (ev.type === "run.completed" || ev.type === "run.error" || ev.type === "run.started" || ev.type === "worker.completed") {
              scheduleLightRefresh(240);
            }
          } catch {}
        });
      } catch {}
    };
    connectSse();
  }

  setInterval(() => {
    if (!document.hidden) runLightRefresh();
  }, 30000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) runLightRefresh();
  });
}

bootHud();
