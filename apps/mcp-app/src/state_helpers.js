/**
 * Pure, DOM-free state & UX helpers for Dual AI Swarm (tested directly via Node `node:test`).
 * Bundled into MCP App, Tauri Desktop, and Web HUD by esbuild with zero runtime dependencies.
 */

export const SETTINGS_TABS = Object.freeze(["connect", "insights", "system"]);

/**
 * Resolve which Settings tab should be activated for a given deep-link intent.
 */
export function resolveSettingsTabForTarget(opts = {}) {
  const explicit = String(opts.tab || "").trim().toLowerCase();
  if (SETTINGS_TABS.includes(explicit)) return explicit;
  if (opts.scrollToIdentity || opts.scrollToUpdate) return "system";
  if (opts.scrollToUsage || opts.scrollToMemory) return "insights";
  if (opts.scrollToGateway || opts.scrollToProviders) return "connect";
  return "";
}

/**
 * Orca-inspired "most-constrained quota window" selector.
 * Scans `{ gemini: { weekly, 5h }, claude: { weekly, 5h }, codex: { ... } }`
 * and returns the single tightest remaining percentage window, or `null` when unavailable.
 */
export function deriveMostConstrainedQuota(remainingPercent) {
  if (!remainingPercent || typeof remainingPercent !== "object") return null;
  const familyLabels = {
    claude: "Claude",
    gemini: "Gemini",
    codex: "Codex",
  };
  const winLabels = {
    "5h": "5h",
    daily: "日",
    weekly: "周",
  };
  let tightest = null;
  for (const [family, windows] of Object.entries(remainingPercent)) {
    if (!windows || typeof windows !== "object") continue;
    for (const [winKey, rawVal] of Object.entries(windows)) {
      const pct = Number(rawVal);
      if (!Number.isFinite(pct) || pct < 0 || pct > 100) continue;
      if (tightest === null || pct < tightest.pct) {
        const level = pct <= 10 ? "critical" : pct <= 25 ? "warn" : "ok";
        tightest = {
          family,
          familyLabel: familyLabels[family] || family,
          window: winKey,
          windowLabel: winLabels[winKey] || winKey,
          pct: Math.round(pct),
          level,
        };
      }
    }
  }
  return tightest;
}

/**
 * Build a deterministic, priority-ordered list of items for the `Ctrl/Cmd+K` Jump & Command Palette.
 * Callers freeze this returned array on palette open so background events never shift items under the cursor.
 */
export function buildCommandPaletteItems(ctx = {}, { isZh = true, isDesktop = false } = {}) {
  const L = (zh, en) => (isZh ? zh : en);
  const items = [];

  // 1. Active / running sessions first (Attention Triage: Running > Recent)
  const sessions = Array.isArray(ctx.activeRuns) ? ctx.activeRuns : [];
  const sortedSessions = [...sessions].sort((a, b) => {
    const aRun = a && a.status === "running" ? 0 : 1;
    const bRun = b && b.status === "running" ? 0 : 1;
    if (aRun !== bRun) return aRun - bRun;
    return Number((b && (b.updated_at ?? b.last_event_at ?? b.started_at)) || 0) - Number((a && (a.updated_at ?? a.last_event_at ?? a.started_at)) || 0);
  });
  sortedSessions.slice(0, 4).forEach((s) => {
    if (!s || !s.run_id) return;
    const running = s.status === "running";
    const title = String(s.dialog_title || s.brief || s.model || s.run_id).trim();
    const sub = [running ? L("运行中", "Running") : L("最近会话", "Recent"), s.model || "", s.workspace || ""]
      .filter(Boolean)
      .join(" · ");
    items.push({
      id: `session:${s.run_id}`,
      group: L("活跃会话", "Sessions"),
      badge: running ? "●" : "↺",
      title,
      subtitle: sub,
      keywords: `${title} ${s.model || ""} ${s.workspace || ""} session run`,
      action: { type: "select_session", runId: s.run_id },
    });
  });

  // 2. Quick Settings Tabs
  items.push(
    {
      id: "tab:connect",
      group: L("设置导航", "Settings"),
      badge: "⇄",
      title: L("设置 · 连接与路由", "Settings · Connections & Routing"),
      subtitle: L("模型渠道、智能路由、三协议网关与日常同步", "Providers, adaptive routing, proxy gateway & sync"),
      keywords: "settings providers gateway routing sync hooks 渠道 网关 路由 同步",
      action: { type: "open_settings_tab", tab: "connect" },
    },
    {
      id: "tab:insights",
      group: L("设置导航", "Settings"),
      badge: "◔",
      title: L("设置 · 监控与进化", "Settings · Insights & Evolution"),
      subtitle: L("Token 用量热力图、习惯收件箱与实测路由", "Usage heatmap, habit inbox & verified routing"),
      keywords: "usage token heatmap memory evolution 用量 热力图 进化 记忆",
      action: { type: "open_settings_tab", tab: "insights" },
    },
    {
      id: "tab:system",
      group: L("设置导航", "Settings"),
      badge: "⚙",
      title: L("设置 · 系统与安全", "Settings · System & Security"),
      subtitle: L("多工作档案、虚拟密钥、在线升级与外观偏好", "Profiles, virtual keys, online upgrade & appearance"),
      keywords: "profile key security upgrade update theme 档案 密钥 升级 外观 安全",
      action: { type: "open_settings_tab", tab: "system" },
    }
  );

  // 3. Profiles quick switch
  const profiles = Array.isArray(ctx.profiles) ? ctx.profiles : [];
  const activeProfileId = String(ctx.activeProfileId || "");
  profiles.forEach((p) => {
    if (!p || !p.id || p.id === activeProfileId) return;
    items.push({
      id: `profile:${p.id}`,
      group: L("切换档案", "Switch Profile"),
      badge: "◉",
      title: L(`切换到档案：${p.name || p.id}`, `Switch Profile: ${p.name || p.id}`),
      subtitle: String(p.description || L("隔离配置与虚拟密钥空间", "Isolated profile & key space")),
      keywords: `profile switch ${p.name || ""} ${p.id} 档案 切换`,
      action: { type: "switch_profile", profileId: p.id },
    });
  });

  // 4. High-frequency quick actions
  items.push(
    {
      id: "act:sync_models",
      group: L("快捷操作", "Quick Actions"),
      badge: "↻",
      title: L("刷新并同步最新模型注册表", "Sync Latest Model Registry"),
      subtitle: L("探测本机 CLI 与上游渠道最新可用模型", "Probe local CLIs and upstream model lists"),
      keywords: "sync models refresh 同步 模型 刷新",
      action: { type: "sync_models" },
    },
    {
      id: "act:check_update",
      group: L("快捷操作", "Quick Actions"),
      badge: "↑",
      title: L("检查新版本更新", "Check for Updates"),
      subtitle: L("核对 GitHub Releases 与四端组件版本", "Check GitHub Releases and 4-component drift"),
      keywords: "update upgrade release version 检查 更新 升级",
      action: { type: "check_update" },
    }
  );

  if (isDesktop) {
    items.push(
      {
        id: "act:toggle_capsule",
        group: L("快捷操作", "Quick Actions"),
        badge: "◡",
        title: L("折叠为灵动岛胶囊 (Ctrl+M)", "Collapse to Capsule (Ctrl+M)"),
        subtitle: L("收起为可自由拖拽的透明液态玻璃胶囊", "Fold into draggable transparent glass pill"),
        keywords: "capsule pill collapse minimize 胶囊 折叠",
        action: { type: "toggle_capsule" },
      },
      {
        id: "act:reset_pos",
        group: L("快捷操作", "Quick Actions"),
        badge: "⌖",
        title: L("重置窗口与胶囊位置", "Reset Window & Capsule Position"),
        subtitle: L("恢复到当前主屏默认安全坐标", "Restore default safe monitor coordinates"),
        keywords: "reset position monitor window 重置 位置 窗口",
        action: { type: "reset_position" },
      }
    );
  }

  return items;
}

/**
 * Filter a frozen command palette list without reordering surviving items.
 */
export function filterCommandPaletteItems(frozenItems, query) {
  const list = Array.isArray(frozenItems) ? frozenItems : [];
  const q = String(query || "").trim().toLowerCase();
  if (!q) return list;
  const tokens = q.split(/\s+/).filter(Boolean);
  return list.filter((item) => {
    const hay = `${item.title || ""} ${item.subtitle || ""} ${item.group || ""} ${item.keywords || ""}`.toLowerCase();
    return tokens.every((tok) => hay.includes(tok));
  });
}

/**
 * Decide whether a desktop self-upgrade should launch immediately or pause behind a running-task guard.
 */
export function classifyDesktopUpgradeGuard(isRunning, downloadOk) {
  if (!downloadOk) return "failed";
  return isRunning ? "confirm_running" : "auto_silent";
}

/**
 * Compute accurate badge & status labels for a Star-Map route card without falsely labeling
 * non-rerouted timeouts or sub-call failures as "已改道 / Rerouted".
 */
export function classifyAccountErrorLabels(acct = {}, isZh = true) {
  const L = (zh, en) => (isZh ? zh : en);
  if (!acct || acct.state !== "error") {
    return { statusText: "", errBadge: "" };
  }
  const isRerouted = Boolean(acct.rerouted);
  const isTimeoutErr = /超时|timeout|timed?\s*out/i.test(String(acct.summary || ""));
  const statusText = isRerouted
    ? L("已改道", "Rerouted")
    : isTimeoutErr
      ? L("已超时", "Timed out")
      : L("未完成", "Failed");
  const errBadge =
    String(acct.errorTag || "") ||
    (isRerouted ? L("改道", "Reroute") : isTimeoutErr ? L("超时", "Timeout") : L("失败", "Error"));
  return { statusText, errBadge };
}
