import { mountDualAIGlassUI } from "./ui_core.js";

const APP_ICON_SVG = typeof __APP_ICON_SVG_URI__ === "string" ? __APP_ICON_SVG_URI__ : "";

function getTauriCore() {
  return window.__TAURI__ && window.__TAURI__.core ? window.__TAURI__.core : null;
}

function getTauriEvent() {
  return window.__TAURI__ && window.__TAURI__.event ? window.__TAURI__.event : null;
}

async function invoke(cmd, args = {}) {
  const core = getTauriCore();
  if (!core || typeof core.invoke !== "function") {
    throw new Error("Tauri runtime unavailable");
  }
  return core.invoke(cmd, args);
}

const ui = mountDualAIGlassUI({
  platform: "desktop",
  hubSubtitle: "桌面中枢 · 本机监听",
  iconSvgUri: APP_ICON_SVG,
  defaultHostTheme: "light",

  async getSnapshot() {
    return invoke("get_snapshot");
  },
  async checkCliReady() {
    return invoke("check_cli_ready");
  },
  async refreshStatus() {
    return invoke("get_status");
  },
  async loadRunHistory(runId) {
    return invoke("load_run_history", { runId });
  },
  async getPresets() {
    return invoke("get_presets");
  },
  async discoverProviders(importMissing = true) {
    return invoke("discover_providers", { importMissing: Boolean(importMissing) });
  },
  async saveProvider(payload) {
    return invoke("save_provider", { args: payload });
  },
  async toggleProvider(id, enabled) {
    return invoke("toggle_provider", { id, enabled: Boolean(enabled) });
  },
  async deleteProvider(id) {
    return invoke("delete_provider", { id });
  },
  async testProvider(payload) {
    return invoke("test_provider", { args: payload });
  },
  async getRuntimeStatus() {
    const res = await invoke("get_runtime_status");
    return res && res.runtime ? res.runtime : res;
  },
  async saveRuntimeSettings(payload) {
    return invoke("save_runtime_settings", { args: payload });
  },
  async gatewayAction(action) {
    return invoke("gateway_action", { action });
  },
  async checkUpdate(force = false) {
    return invoke("check_for_update", { force: Boolean(force) });
  },
  async runUpgrade(target = "engine") {
    return invoke("run_upgrade", { target });
  },
  async syncModels(force = true) {
    return invoke("sync_models", { force: Boolean(force) });
  },
  async getUsageStats(opts = {}) {
    return invoke("get_usage_stats", {
      sourceFilter: opts && opts.sourceFilter ? String(opts.sourceFilter) : null,
      year: opts && typeof opts.year === "number" ? opts.year : null,
    });
  },
  async resetUsageStats() {
    return invoke("reset_usage_stats");
  },
  async getCodexStatus() {
    return invoke("get_codex_status");
  },
  async importCodexHistory() {
    return invoke("import_codex_history");
  },
  async getAntigravityStatus() {
    return invoke("get_antigravity_status");
  },
  async importAntigravityHistory() {
    return invoke("import_antigravity_history");
  },
  async getMemoryStats() {
    return invoke("get_memory_stats");
  },
  async getIdentitySummary() {
    return invoke("get_identity_summary");
  },
  async identityAction(payload) {
    return invoke("identity_action", { payload: payload || {} });
  },
  async memoryAction(payload) {
    return invoke("memory_action", {
      action: String((payload && payload.action) || ""),
      lessonId: payload && payload.lesson_id ? String(payload.lesson_id) : null,
      contradict: Boolean(payload && payload.contradict),
      taskClass: payload && payload.task_class ? String(payload.task_class) : null,
      model: payload && payload.model ? String(payload.model) : null,
      effort: payload && payload.effort ? String(payload.effort) : null,
      scopeKey: payload && payload.scope_key ? String(payload.scope_key) : null,
    });
  },
  async openDownloadedInstaller(path, expectedSha256) {
    return invoke("open_downloaded_installer", {
      path: path ? String(path) : null,
      expectedSha256: expectedSha256 ? String(expectedSha256) : null,
    });
  },
  async revealInFolder(path) {
    return invoke("reveal_in_folder", { path });
  },
  async openReleaseUrl(url) {
    return invoke("open_release_url", { url });
  },
  async setPinned(pinned) {
    return invoke("set_pinned", { pinned: Boolean(pinned) });
  },
  async setAutostart(enabled) {
    return invoke("set_autostart", { enabled: Boolean(enabled) });
  },
  async moveToNextMonitor() {
    return invoke("move_to_next_monitor");
  },
  async collapseToPill() {
    return invoke("collapse_to_pill");
  },
  async expandFull() {
    return invoke("expand_full");
  },
  async hideToTray() {
    return invoke("hide_to_tray");
  },
});

async function bootDesktop() {
  if (!getTauriCore()) {
    // Allow browser visual inspection outside Tauri
    window.__DUAL_AI_UI__ = ui;
    return;
  }
  try {
    const snap = await invoke("get_snapshot");
    if (snap) ui.applySnapshot(snap, { coldStart: true });
  } catch {}

  // Verify CLI availability on launch so standalone desktop users get instant onboarding if CLI is missing
  invoke("check_cli_ready")
    .then((chk) => {
      const ok = Boolean(chk && chk.installed);
      ui.setCliMissing(!ok);
      if (ok) {
        invoke("get_status")
          .then((st) => {
            if (st) ui.applyStatusReport(st);
          })
          .catch(() => {});
        invoke("get_runtime_status")
          .then((res) => {
            const rt = res && res.runtime ? res.runtime : res;
            if (rt && typeof ui.applyRuntime === "function") ui.applyRuntime(rt);
          })
          .catch(() => {});
      }
    })
    .catch(() => {});

  // Throttled / coalesced metadata sync (prevents bursts of worker.completed or usage ticks from flooding invoke)
  let lightRefreshInFlight = false;
  let lightRefreshPending = false;
  let lightRefreshTimer = null;

  const runLightRefresh = () => {
    if (lightRefreshInFlight) {
      lightRefreshPending = true;
      return;
    }
    lightRefreshInFlight = true;
    invoke("get_snapshot")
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
          scheduleLightRefresh(120);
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

  const evApi = getTauriEvent();
  if (evApi && typeof evApi.listen === "function") {
    await evApi.listen("dual-ai-active-runs", (event) => {
      const payload = event && event.payload;
      if (payload && typeof ui.applyActiveRuns === "function") {
        ui.applyActiveRuns(payload);
      }
    });

    await evApi.listen("dual-ai-usage", () => {
      scheduleLightRefresh(150);
    });

    await evApi.listen("dual-ai-event", (event) => {
      const ev = event && event.payload;
      if (!ev) return;
      ui.ingestLiveEvent(ev);
      if (ev.type === "run.completed" || ev.type === "run.error" || ev.type === "run.started" || ev.type === "worker.completed") {
        scheduleLightRefresh(220);
      }
    });

    await evApi.listen("dual-ai-ui-state", (event) => {
      const p = event && event.payload;
      if (p && typeof p.collapsed === "boolean") {
        ui.setCollapsed(p.collapsed);
      }
      if (p && typeof p.pinned === "boolean" && typeof ui.setPinnedState === "function") {
        ui.setPinnedState(p.pinned);
      }
    });

    await evApi.listen("dual-ai-autostart", (event) => {
      const p = event && event.payload;
      if (p && typeof p.enabled === "boolean" && typeof ui.setAutostartState === "function") {
        ui.setAutostartState(p.enabled);
      }
    });

    await evApi.listen("dual-ai-open-view", (event) => {
      const p = event && event.payload;
      if (p && p.view === "settings" && typeof ui.openSettingsView === "function") {
        ui.openSettingsView({ checkUpdate: p.action === "check_update" });
      }
    });

    await evApi.listen("dual-ai-runtime", (event) => {
      const rt = event && event.payload;
      if (rt && typeof ui.applyRuntime === "function") {
        ui.applyRuntime(rt);
      }
    });

    await evApi.listen("dual-ai-runtime-error", (event) => {
      const p = event && event.payload;
      if (p && p.error && typeof ui.notifyRuntimeError === "function") {
        ui.notifyRuntimeError(String(p.error));
      }
    });
  }

  // Low-frequency metadata sync (30s) & tab-wakeup sync so midnight rollover / external CLI updates stay fresh
  setInterval(() => {
    if (!document.hidden) runLightRefresh();
  }, 30000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) runLightRefresh();
  });
}

bootDesktop();
