/**
 * Dual AI Swarm — Shared Apple Liquid Glass × Magpie Minimal Routing UI Core
 * Zero-framework pure-DOM engine shared across MCP App, Tauri Desktop, and Web HUD.
 * Security invariant: All dynamic/untrusted data is rendered strictly via textContent.
 */

import {
  buildCommandPaletteItems,
  classifyAccountErrorLabels,
  deriveMostConstrainedQuota,
  filterCommandPaletteItems,
  resolveSettingsTabForTarget,
} from "./state_helpers.js";

const SVG_NS = "http://www.w3.org/2000/svg";

const PROTO_OPTIONS = [
  { key: "openai_chat", label: "OpenAI Chat", kind: "openai_compat", wire_api: "chat_completions" },
  { key: "openai_resp", label: "Responses", kind: "openai_compat", wire_api: "responses" },
  { key: "anthropic", label: "Anthropic", kind: "anthropic_compat", wire_api: "messages" },
  { key: "gemini", label: "Gemini", kind: "gemini_api", wire_api: "generate_content" },
  { key: "ollama", labelZh: "Ollama 本地", labelEn: "Ollama Local", kind: "openai_compat", wire_api: "chat_completions", isLocal: true },
];

const I18N = {
  "zh-CN": {
    route: "路由",
    liveSub: "实时 · 调度中枢正在做的决定",
    liveRunningSub: "实时 · 正在路由与多模型协作",
    replaySub: "历史回放 · 点击右侧返回实时",
    backToLive: "返回实时",
    settings: "设置",
    backToRoute: "返回路由",
    expand: "展开",
    collapse: "收起",
    clearToIdle: "等待态",
    waitingTitle: "等待请求",
    waitingSub: "经 Dual AI 协作的 Agent 发出请求后，这里实时播放：路由把谁排第一及原因、每次尝试和各自的回应。",
    noRequestsYet: "还没有请求",
    yourAgent: "你的 Agent",
    hubName: "Dual AI Swarm",
    hubReady: "就绪",
    hubRouting: "正在排位",
    hubWorking: "模型协作中",
    hubDone: "已完成",
    hubError: "调度异常",
    titlePlan: "拆解与分析中",
    titleRoute: "正在路由排位",
    titleDebate: "并行盲评中",
    titleReview: "等待模型回应",
    titleVerify: "核验与收束中",
    titleDone: "已完成协作",
    titleChatRun: "日常对话进行中",
    titleChatDone: "已完成对话",
    titleGwRun: "本地网关转发中",
    titleGwDone: "网关转发完成",
    titleError: "调度遇到异常",
    srcChat: "日常对话",
    srcGateway: "本地网关",
    srcDual: "多模型协作",
    filterAll: "全部",
    filterChat: "日常",
    filterGateway: "网关",
    filterDual: "协作",
    runtimeTitle: "日常对话同步与本地代理网关",
    syncSection: "Antigravity 日常对话自动上屏（零 Token）",
    syncAntigravity: "同步日常 Gemini / Claude 对话",
    syncAntigravitySub: "不敲 /dual-ai 也实时在观测台展示当前模型与进度",
    syncTools: "记录简洁工具阶段",
    syncToolsSub: "在时间线聚合展示代码编辑、命令验证与联网检索",
    hooksReady: "hooks.json 已就绪",
    hooksMissing: "未检测到插件 Hook",
    installHooksBtn: "一键安装 Hook",
    gwSection: "三协议本地代理网关（Magpie 模式 · 127.0.0.1）",
    gwOnline: "运行中",
    gwOffline: "已停止",
    gwStart: "启动网关",
    gwStop: "停止",
    gwRestart: "重启",
    gwAutoStart: "启动时自动开启本地网关",
    gwAutoStartSub: "供 Cursor / Cherry Studio / Gemini SDK 等工具直连上屏",
    gwReroute: "429 / 5xx 自动改道重试",
    gwRerouteSub: "遇到限流或上游报错时自动切换下一匹配渠道",
    gwCliBridge: "允许桥接本机 CLI（agy / codex）",
    gwCliBridgeSub: "无 API Key 时也能直接代理本机已登录订阅模型",
    gwPort: "监听端口（仅回环 127.0.0.1）",
    gwApplyPort: "应用",
    gwAuth: "本地访问令牌鉴权",
    gwAuthSub: "默认关闭（开箱即用）；开启后需在客户端填入下方令牌",
    gwGenToken: "生成新令牌",
    gwCopyToken: "复制令牌",
    copyBtn: "复制",
    copiedBtn: "已复制 ✓",
    updateTitle: "版本与在线升级",
    updateCurrent: "当前版本",
    updateCheckBtn: "检查更新",
    updateChecking: "检查中…",
    updateUpToDate: "当前已是最新版本",
    updateAvailable: "发现新版本",
    updateApplyEngine: "一键升级引擎与插件",
    updateDownloadDesktop: "下载新版桌面端安装包",
    updateOpenRelease: "查看发布页",
    openInstallerBtn: "打开安装包",
    revealFolderBtn: "打开所在文件夹",
    multiLive: "并发运行",
    autoFollow: "自动跟随",
    parallelHub: "路并行调度",
    activeSessionsSuffix: "个并行对话",
    focusedTag: "当前视角",
    connReconnecting: "重连中…",
    statRequests: "请求",
    statReroutes: "改道",
    statErrors: "Agent 收到的错误",
    tabRoster: "可用渠道与额度",
    tabHistory: "历史记录",
    themeAuto: "自动",
    themeLight: "浅色",
    themeDark: "深色",
    viewReply: "查看回应",
    hideReply: "收起回应",
    expandBrief: "展开完整任务",
    collapseBrief: "收起任务摘要",
    rankReason: "#1 排位理由",
    settingsTitle: "设置与渠道授权",
    discoverBtn: "发现本机 CLI & 订阅",
    addBtn: "+ 添加中转站 / 预设",
    refreshBtn: "刷新",
    testBtn: "测试 & 拉取模型",
    enableBtn: "启用",
    disableBtn: "停用",
    editBtn: "编辑",
    deleteBtn: "删除",
    confirmDeleteBtn: "确认删除",
    backListBtn: "返回列表",
    saveBtn: "保存并绑定安全指纹",
    probeBtn: "测试连通 & 拉取模型",
    appearanceTitle: "外观与窗口偏好",
    prefTheme: "液态玻璃外观",
    prefThemeSub: "默认桌面浅色，侧栏跟随宿主深浅色",
    prefLang: "界面语言",
    prefLangSub: "切换中英文文案",
    prefPin: "窗口始终置顶",
    prefAutostart: "开机自动启动",
    prefScreen: "切换到下一显示器",
    prefCapsule: "折叠为迷你玻璃胶囊",
    emptyHistory: "暂无历史协作记录。",
    emptyProviders: "尚未配置可用渠道，点击「发现本机 CLI & 订阅」或「+ 添加中转站」。",
    smartPasteLabel: "智能识别粘贴（可选：粘贴 curl 命令或「Base URL + API Key」自动解析）",
    smartPastePh: "粘贴 https://api.example.com/v1 sk-... 或 curl 命令，自动填充下方字段",
    smartPasteOk: "已自动解析协议与地址，请核对后测试连通。",
    statTokens: "Token",
    usageTitle: "Token 用量统计",
    routingTitle: "智能路由与最新模型",
  },
  "en-US": {
    route: "Routing",
    liveSub: "live · as the swarm router decides",
    liveRunningSub: "live · routing & collaborating",
    replaySub: "replay · click to return live",
    backToLive: "Back to Live",
    settings: "Settings",
    backToRoute: "Back",
    expand: "Expand",
    collapse: "Collapse",
    clearToIdle: "Idle View",
    waitingTitle: "Waiting for requests",
    waitingSub: "Once your Agent dispatches via Dual AI, you will see live here: who ranked #1 and why, each attempt, and every reply.",
    noRequestsYet: "No requests yet",
    yourAgent: "Your Agent",
    hubName: "Dual AI Swarm",
    hubReady: "Ready",
    hubRouting: "Ranking",
    hubWorking: "Running",
    hubDone: "Complete",
    hubError: "Error",
    titlePlan: "Planning & analyzing",
    titleRoute: "Ranking candidates",
    titleDebate: "Blind debate running",
    titleReview: "Awaiting model reply",
    titleVerify: "Verifying & wrapping up",
    titleDone: "Collaboration complete",
    titleChatRun: "Chat in progress",
    titleChatDone: "Chat completed",
    titleGwRun: "Gateway proxying",
    titleGwDone: "Gateway response ready",
    titleError: "Routing error",
    srcChat: "Chat",
    srcGateway: "Gateway",
    srcDual: "Swarm",
    filterAll: "All",
    filterChat: "Chat",
    filterGateway: "Gateway",
    filterDual: "Swarm",
    runtimeTitle: "Everyday Sync & Local Proxy Gateway",
    syncSection: "Antigravity Everyday Chat Sync (Zero Token)",
    syncAntigravity: "Sync normal Gemini / Claude chats",
    syncAntigravitySub: "Display live models & progress without typing /dual-ai",
    syncTools: "Track concise tool stages",
    syncToolsSub: "Summarize edit, command, and search phases on timeline",
    hooksReady: "hooks.json ready",
    hooksMissing: "Plugin hooks missing",
    installHooksBtn: "Install Hooks",
    gwSection: "Tri-Protocol Local Gateway (127.0.0.1)",
    gwOnline: "Online",
    gwOffline: "Stopped",
    gwStart: "Start",
    gwStop: "Stop",
    gwRestart: "Restart",
    gwAutoStart: "Auto-start local gateway",
    gwAutoStartSub: "Point Cursor / Cherry Studio / Gemini SDK to 127.0.0.1",
    gwReroute: "Auto-reroute on 429 / 5xx",
    gwRerouteSub: "Fail over automatically to the next matching provider",
    gwCliBridge: "Bridge local CLIs (agy / codex)",
    gwCliBridgeSub: "Proxy locally signed-in CLI subscriptions without API keys",
    gwPort: "Loopback port (127.0.0.1)",
    gwApplyPort: "Apply",
    gwAuth: "Require local access token",
    gwAuthSub: "Off by default for zero-config local tools",
    gwGenToken: "Generate Token",
    gwCopyToken: "Copy Token",
    copyBtn: "Copy",
    copiedBtn: "Copied ✓",
    updateTitle: "Version & Online Upgrade",
    updateCurrent: "Current version",
    updateCheckBtn: "Check for Updates",
    updateChecking: "Checking…",
    updateUpToDate: "You are up to date",
    updateAvailable: "Update available",
    updateApplyEngine: "Upgrade Engine & Plugins",
    updateDownloadDesktop: "Download Desktop Installer",
    updateOpenRelease: "Release Notes",
    openInstallerBtn: "Open Installer",
    revealFolderBtn: "Show in Folder",
    multiLive: "Live",
    autoFollow: "Auto-Follow",
    parallelHub: "Parallel",
    activeSessionsSuffix: "active sessions",
    focusedTag: "Focused",
    connReconnecting: "Reconnecting…",
    statRequests: "requests",
    statReroutes: "reroutes",
    statErrors: "agent errors",
    tabRoster: "Providers & Quotas",
    tabHistory: "History",
    themeAuto: "Auto",
    themeLight: "Light",
    themeDark: "Dark",
    viewReply: "View reply",
    hideReply: "Hide",
    expandBrief: "Show full brief",
    collapseBrief: "Collapse brief",
    rankReason: "#1 Ranking reason",
    settingsTitle: "Settings & Providers",
    discoverBtn: "Discover Local CLI & OAuth",
    addBtn: "+ Add Relay / Preset",
    refreshBtn: "Refresh",
    testBtn: "Test & Models",
    enableBtn: "Enable",
    disableBtn: "Disable",
    editBtn: "Edit",
    deleteBtn: "Delete",
    confirmDeleteBtn: "Confirm Delete",
    backListBtn: "Back",
    saveBtn: "Save & Bind Fingerprint",
    probeBtn: "Test & Fetch Models",
    appearanceTitle: "Appearance & Window",
    prefTheme: "Liquid Glass Theme",
    prefThemeSub: "Auto matches host IDE or light desktop",
    prefLang: "Language",
    prefLangSub: "Switch UI language",
    prefPin: "Always on Top",
    prefAutostart: "Launch at Login",
    prefScreen: "Move to Next Monitor",
    prefCapsule: "Collapse to Glass Capsule",
    emptyHistory: "No recorded runs yet.",
    emptyProviders: "No providers configured yet.",
    smartPasteLabel: "Smart Paste (optional: paste curl snippet or Base URL + API Key)",
    smartPastePh: "Paste https://api.example.com/v1 sk-... or curl command",
    smartPasteOk: "Parsed endpoint & protocol automatically.",
    statTokens: "Tokens",
    usageTitle: "Token Usage",
    routingTitle: "Smart Routing & Latest Models",
  },
};

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = String(v);
    else if (k === "text") node.textContent = String(v);
    else if (k === "title") node.title = String(v);
    else if (k === "dataset" && typeof v === "object") {
      for (const [dk, dv] of Object.entries(v)) node.dataset[dk] = String(dv);
    } else if (k.startsWith("on") && typeof v === "function") {
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else if (k === "value") {
      node.value = String(v);
    } else if (k === "checked") {
      node.checked = Boolean(v);
    } else {
      node.setAttribute(k, String(v));
    }
  }
  for (const c of Array.isArray(children) ? children : [children]) {
    if (c === null || c === undefined || c === false) continue;
    node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
  }
  return node;
}

function svgEl(tag, attrs = {}, children = []) {
  const n = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) n.setAttribute(k, String(v));
  }
  for (const c of Array.isArray(children) ? children : [children]) {
    if (c === null || c === undefined || c === false) continue;
    n.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
  }
  return n;
}

function createIconSvg(kind) {
  const s = svgEl("svg", { width: "13", height: "13", viewBox: "0 0 16 16", fill: "none", "aria-hidden": "true" });
  const stroke = { stroke: "currentColor", "stroke-width": "1.55", "stroke-linecap": "round", "stroke-linejoin": "round" };
  if (kind === "pin") {
    s.appendChild(svgEl("path", { d: "M6 2.5h4l.8 4.2L12.5 8.5v1.2H8.8v3.8L8 14.5l-.8-1V9.7H3.5V8.5l1.7-1.8L6 2.5Z", ...stroke }));
  } else if (kind === "swap") {
    s.appendChild(svgEl("path", { d: "M3 5.5h10M10.5 3l2.5 2.5L10.5 8M13 10.5H3M5.5 8 3 10.5 5.5 13", ...stroke }));
  } else if (kind === "pill") {
    s.appendChild(svgEl("rect", { x: "2.5", y: "5.2", width: "11", height: "5.6", rx: "2.8", ...stroke }));
    s.appendChild(svgEl("circle", { cx: "5.5", cy: "8", r: "1.1", fill: "currentColor" }));
  } else if (kind === "close") {
    s.appendChild(svgEl("path", { d: "M4.5 4.5l7 7M11.5 4.5l-7 7", ...stroke }));
  } else if (kind === "radar") {
    s.appendChild(svgEl("circle", { cx: "7.2", cy: "7.2", r: "4.6", ...stroke }));
    s.appendChild(svgEl("path", { d: "M10.7 10.7 13.5 13.5", ...stroke }));
  } else if (kind === "bolt") {
    s.appendChild(svgEl("path", { d: "M9 2L4.2 8.6h3.4L7 14l4.8-6.6H8.4L9 2Z", ...stroke }));
  }
  return s;
}

function createCubeSvg() {
  const s = svgEl("svg", { class: "rt-agent-icon", viewBox: "0 0 28 28", fill: "none" });
  s.appendChild(
    svgEl("path", {
      d: "M14 3.5L23.2 8.7V19.3L14 24.5L4.8 19.3V8.7L14 3.5Z",
      stroke: "currentColor",
      "stroke-width": "1.75",
      "stroke-linejoin": "round",
    })
  );
  s.appendChild(
    svgEl("path", {
      d: "M14 14L23.2 8.7M14 14L4.8 8.7M14 14V24.5",
      stroke: "currentColor",
      "stroke-width": "1.6",
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
    })
  );
  return s;
}

function createSwarmSvg() {
  const s = svgEl("svg", { width: "26", height: "26", viewBox: "0 0 32 32", fill: "none" });
  s.appendChild(svgEl("circle", { cx: "16", cy: "16", r: "13", stroke: "currentColor", "stroke-width": "1.4", opacity: "0.22" }));
  s.appendChild(svgEl("path", { d: "M16 16L16 6M16 16L24.5 11.5M16 16L24.5 21M16 16L16 26M16 16L7.5 21M16 16L7.5 11.5", stroke: "currentColor", "stroke-width": "1.35", opacity: "0.52" }));
  s.appendChild(svgEl("circle", { cx: "16", cy: "16", r: "3.4", fill: "currentColor" }));
  for (const [cx, cy, r] of [
    [16, 6, 2.2],
    [24.5, 11.5, 1.9],
    [24.5, 21, 1.9],
    [16, 26, 2.0],
    [7.5, 21, 1.9],
    [7.5, 11.5, 1.9],
  ]) {
    s.appendChild(svgEl("circle", { cx, cy, r, fill: "currentColor", opacity: "0.88" }));
  }
  return s;
}

function fmtDuration(sec) {
  const s = Math.max(0, Number(sec) || 0);
  if (s < 10) return `${s.toFixed(1)}s`;
  const m = Math.floor(s / 60);
  const rem = Math.floor(s % 60);
  return m > 0 ? `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}` : `${Math.round(s)}s`;
}

function fmtMs(ms) {
  const n = Math.max(0, Number(ms) || 0);
  if (!n) return "";
  return n < 1000 ? `${Math.round(n)}ms` : `${(n / 1000).toFixed(1)}s`;
}

function fmtRelTime(ts) {
  if (!ts) return "";
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - Number(ts)));
  if (diff < 60) return `${diff}s`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h`;
  return `${Math.floor(diff / 86400)}d`;
}

function parseSmartPaste(raw, lang = "zh-CN") {
  const isEn = lang === "en-US";
  const text = String(raw || "").trim();
  if (!text) return null;
  // Reject multi-request curl pipelines to prevent credential/host mis-pairing
  if (/(?:^|\s)--next(?:\s|$)/i.test(text)) {
    return {
      error: isEn
        ? "Multi-request curl (--next) rejected to prevent credential mis-pairing. Please fill fields manually."
        : "检测到包含 --next 的多段 curl，为防凭据误配已拒绝自动解析，请手动填写。",
    };
  }
  const urlMatches = [...text.matchAll(/https?:\/\/[^\s"'\\`<>]+/gi)].map((m) => m[0]);
  const normalizedUrls = [];
  const hosts = new Set();
  for (const rawUrl of urlMatches) {
    try {
      const parsed = new URL(rawUrl);
      if (parsed.username || parsed.password) {
        return {
          error: isEn
            ? "Embedded credentials in URL rejected. Please use the secure API key input."
            : "检测到 URL 内嵌凭据，已拒绝解析，请改用安全密钥框填写。",
        };
      }
      const cleaned = rawUrl.replace(/\/+(chat\/completions|responses|messages|models).*$/i, "").replace(/\/+$/, "");
      if (!normalizedUrls.includes(cleaned)) normalizedUrls.push(cleaned);
      hosts.add(parsed.host.toLowerCase());
    } catch {
      // Ignore malformed URLs
    }
  }
  if (hosts.size > 1 || normalizedUrls.length > 1) {
    return {
      error: isEn
        ? "Multiple endpoint hosts detected; rejected to prevent sending keys to the wrong host."
        : "检测到多个服务地址，为防密钥误投至错误域名已拒绝解析，请逐项手动粘贴。",
    };
  }

  const keySet = new Set();
  const hdrMatches = [...text.matchAll(/(?:Bearer\s+|x-api-key:\s*|x-goog-api-key:\s*)([A-Za-z0-9._-]{16,})/gi)];
  for (const m of hdrMatches) {
    const tok = m[1].trim();
    if (!/^(?:your[_-]|example|test[_-]|dummy|placeholder|xxx)/i.test(tok)) keySet.add(tok);
  }
  if (!keySet.size) {
    const bareMatches = [...text.matchAll(/\b((?:sk|rk|ak|AIza)[A-Za-z0-9._-]{14,})\b/g)];
    for (const m of bareMatches) {
      const tok = m[1].trim();
      if (!/^(?:sk-your|sk-test|sk-example|sk-xxx)/i.test(tok)) keySet.add(tok);
    }
  }
  if (keySet.size > 1) {
    return {
      error: isEn
        ? "Multiple API keys detected; please paste only the target key manually."
        : "检测到多个 API Key，为防凭据错配已拒绝自动填充，请手动录入目标密钥。",
    };
  }

  const out = {};
  if (normalizedUrls.length === 1) {
    const rawFirst = urlMatches[0] || normalizedUrls[0];
    out.base_url = normalizedUrls[0];
    out.host = [...hosts][0] || "";
    if (/anthropic\.com/i.test(rawFirst) || /\/v1\/messages/i.test(rawFirst)) {
      out.kind = "anthropic_compat";
      out.wire_api = "messages";
    } else if (/generativelanguage\.googleapis\.com/i.test(rawFirst)) {
      out.kind = "gemini_api";
      out.wire_api = "generate_content";
    } else if (/\/responses/i.test(rawFirst)) {
      out.kind = "openai_compat";
      out.wire_api = "responses";
    } else {
      out.kind = "openai_compat";
      out.wire_api = "chat_completions";
    }
  }
  if (keySet.size === 1) {
    out.api_key = [...keySet][0];
  }
  return Object.keys(out).length ? out : null;
}

function extractQuotas(provider) {
  if (!provider || typeof provider !== "object") return [];
  const raw =
    provider.remaining_percent && typeof provider.remaining_percent === "object"
      ? { map: provider.remaining_percent, isPercent: true }
      : provider.quotas && typeof provider.quotas === "object"
        ? { map: provider.quotas, isPercent: false }
        : null;
  if (!raw) return [];
  return Object.entries(raw.map)
    .filter(([, v]) => typeof v === "number" && Number.isFinite(v))
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([k, v]) => {
      const pct = raw.isPercent ? v : v <= 1 ? v * 100 : v;
      return [k, Math.max(0, Math.min(100, pct))];
    });
}

function evalCubic(p0, p1, p2, p3, t) {
  const u = 1 - t;
  return {
    x: u * u * u * p0.x + 3 * u * u * t * p1.x + 3 * u * t * t * p2.x + t * t * t * p3.x,
    y: u * u * u * p0.y + 3 * u * u * t * p1.y + 3 * u * t * t * p2.y + t * t * t * p3.y,
  };
}

export function mountDualAIGlassUI(bridge) {
  const isDesktop = bridge.platform === "desktop";
  const APP_VERSION = typeof __APP_VERSION__ === "string" ? __APP_VERSION__ : "1.6.0";
  if (isDesktop) {
    document.documentElement.classList.add("is-desktop");
    document.body.classList.add("is-desktop");
  }

  const storedTheme = (() => {
    try {
      return localStorage.getItem("dual_ai_theme_pref") || "auto";
    } catch {
      return "auto";
    }
  })();
  const storedLang = (() => {
    try {
      return localStorage.getItem("dual_ai_lang") || "zh-CN";
    } catch {
      return "zh-CN";
    }
  })();

  const state = {
    lang: storedLang === "en-US" ? "en-US" : "zh-CN",
    themePref: ["auto", "light", "dark"].includes(storedTheme) ? storedTheme : "auto",
    hostTheme: bridge.defaultHostTheme || (isDesktop ? "light" : null),
    view: "route", // "route" | "settings"
    viewMode: "live", // "live" | "replay"
    expanded: false,
    briefExpanded: false,
    expandTab: "roster", // "roster" | "history"
    historyFilter: "all", // "all" | "chat" | "gateway" | "dual"
    idleForced: false,
    pendingLiveNotice: false,

    // Active / displayed run state
    runId: "",
    runGeneration: 0,
    didInit: false,
    lastSeq: 0,
    liveSeqByRun: new Map(),
    runEventsCache: new Map(),
    activeRuns: [],
    activeRunsRev: 0,
    focusedRunId: "",
    pinnedRunId: "",
    autoFollow: true,
    hoveringSessions: false,
    selectionEpoch: 0,
    lastFocusSwitchMs: 0,
    connectionOk: true,
    running: false,
    phase: "plan",
    mode: "consult",
    source: "dual", // "chat" | "gateway" | "dual"
    protocol: "", // "" | "openai" | "gemini" | "anthropic"
    leader: "",
    workspace: "",
    dialogTitle: "",
    brief: "",
    elapsedSec: 0,
    startedLocalMs: 0,
    events: [],
    candidates: [],
    accts: [], // [{ key, alias, model, displayName, effort, state, reason, durationMs, summary, response, errorTag, hit }]
    steps: [], // decision timeline entries
    openSteps: new Set(),

    // Global telemetry & provider inventory
    status: { provider_count: 0, model_count: 0, providers: [], roster: [], notices: [] },
    runtime: {
      gateway: {
        enabled: true,
        running: false,
        host: "127.0.0.1",
        port: 17420,
        configured_port: 17420,
        addr: "127.0.0.1:17420",
        require_auth: false,
        has_auth_token: false,
        auth_hint: "",
        allow_cli_bridge: true,
        auto_reroute: true,
        endpoints: {
          openai: "http://127.0.0.1:17420/v1",
          gemini: "http://127.0.0.1:17420/v1beta",
          anthropic: "http://127.0.0.1:17420",
        },
      },
      sync: {
        antigravity_hooks: true,
        antigravity_usage_sync: true,
        antigravity_history_dismissed: false,
        gemini_cli_hooks: true,
        track_tools: true,
        codex_session_watch: true,
        codex_usage_sync: true,
        codex_history_dismissed: false,
      },
      routing: {
        enabled: true,
        policy: "balanced",
        pool_mode: "unified",
        low_quota_threshold_pct: 15,
        auto_refresh_hours: 6,
        gateway_auto_effort: true,
        inject_stream_options: true,
      },
      registry: { updated_ts: 0, auto_refresh_hours: 6, total_models: 0, providers: [] },
      hooks_installed: false,
      codex_linkage: null,
      antigravity_linkage: null,
    },
    runtimeBanner: null,
    routingBanner: null,
    usageBanner: null,
    codexBanner: null,
    agyBanner: null,
    usageStats: null,
    usagePeriod: "daily", // "daily" | "weekly" | "cumulative"
    usageFetchEpoch: 0,
    gwTokenReveal: "",
    settingsTab: "connect", // "connect" | "insights" | "system"
    cmdkOpen: false,
    cmdkQuery: "",
    cmdkFrozenItems: [],
    cmdkSelectedIdx: 0,
    gwTokenRevealedPlain: false,
    lastScrolledSessionId: "",
    lastSessionsUserScrollMs: 0,
    goalState: null,
    goalDrawerOpen: false,
    routeWhy: "",
    routeDecisionTier: "",
    routePrefId: "",
    routeScopeKey: "",
    routeTaskClass: "",
    routeOverrideOpen: false,
    routeWhyToast: "",
    evolutionStats: null,
    memoryFetchEpoch: 0,
    memoryRefreshTimer: null,
    evoDetailsOpen: false,
    memoryBanner: null,
    confirmPurgeMemory: false,
    identitySummary: null,
    identityTab: "profiles", // "profiles" | "keys" | "audit"
    identityBanner: null,
    profileMenuOpen: false,
    profileFormOpen: false,
    profileDraftName: "",
    profileDraftRole: "work",
    profileDraftPolicy: "balanced",
    profileDraftBudgetUsd: "",
    keyFormOpen: false,
    keyDraftName: "",
    keyDraftMember: "",
    keyDraftModels: "",
    keyDraftRpm: "60",
    keyDraftQuotaTokens: "",
    keyDraftExpiresDays: "30",
    keyRevealPlaintext: "",
    confirmRevokeKeyId: "",
    importFormOpen: false,
    importBundleText: "",
    importPreview: null,
    confirmImportBaseUrl: false,
    usageGroup: "model", // "model" | "provider"
    usageSource: "all", // "all" | "antigravity" | "codex" | "dual"
    usageYear: null, // null (rolling 53w) | 2026 | ...
    codexLinkage: null,
    antigravityLinkage: null,
    confirmResetUsage: false,
    runtimePortDraft: "17420",
    runtimePortDirty: false,
    pendingSettingsRender: false,
    pendingScrollTarget: "",
    downloadedInstaller: null,
    copiedKey: "",
    updateInfo: null,
    updateBanner: null,
    history: [],
    metrics: {
      requests: 0,
      reroutes: 0,
      errors: 0,
      last_error_run_id: "",
      usage_day: "",
      today_tokens: 0,
      today_input: 0,
      today_output: 0,
      today_reasoning: 0,
      today_cached: 0,
      all_time_tokens: 0,
    },
    _sigHistory: "",
    _sigMetrics: "",
    _sigStatus: "",
    _sigRuntime: "",
    _sigActiveRuns: "",

    // Settings / Magpie Provider editor state
    presets: [],
    vaultBackend: "",
    vaultSupported: true,
    providerBanner: null,
    providerForm: null,
    confirmDeleteId: "",
    busyAction: "",
    probeBusy: false,
    probeResult: null,
    pinned: true,
    autostart: false,
    collapsed: false,
    cliMissing: false,
    cliCopied: false,
  };

  const t = (key) => (I18N[state.lang] || I18N["zh-CN"])[key] || key;
  const L = (zh, en) => (state.lang === "en-US" ? en : zh);

  function localTodayStr() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function safeNum(n) {
    const v = Number(n);
    return Number.isFinite(v) ? Math.max(0, v) : 0;
  }

  function fmtTokens(n) {
    const num = safeNum(n);
    if (num >= 999_950_000) return `${(num / 1_000_000_000).toFixed(num >= 10_000_000_000 ? 1 : 2)}B`;
    if (num >= 999_950) return `${(num / 1_000_000).toFixed(num >= 10_000_000 ? 1 : 2)}M`;
    if (num >= 10_000) return `${(num / 1_000).toFixed(1)}K`;
    if (num >= 1_000) return `${(num / 1_000).toFixed(2).replace(/\.00$/, "")}K`;
    return String(Math.round(num));
  }

  function fmtExactTokens(n) {
    return Math.round(safeNum(n)).toLocaleString("en-US");
  }

  function fmtTokensCodex(n) {
    const num = safeNum(n);
    if (state.lang !== "en-US") {
      if (num >= 100_000_000) {
        const v = num / 100_000_000;
        return `${v >= 10 ? v.toFixed(1) : v.toFixed(2).replace(/\.00$/, "")}亿`;
      }
      if (num >= 10_000) {
        const v = num / 10_000;
        return `${v >= 100 ? Math.round(v) : v.toFixed(1).replace(/\.0$/, "")}万`;
      }
      return fmtExactTokens(num);
    }
    return fmtTokens(num);
  }

  function formatEffortLabel(eff) {
    const k = String(eff || "").toLowerCase();
    const map = {
      low: ["低", "Low"],
      medium: ["中", "Medium"],
      high: ["高", "High"],
      xhigh: ["极高", "Extra High"],
      max: ["最高", "Max"],
      ultra: ["极致", "Ultra"],
    };
    const pair = map[k];
    return pair ? L(pair[0], pair[1]) : k ? k.toUpperCase() : "—";
  }

  function buildFallbackHeatmapDays(weeks = 53) {
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const dow = (today.getDay() + 6) % 7; // Mon=0 .. Sun=6
    const endSun = new Date(today);
    endSun.setDate(today.getDate() + (6 - dow));
    const startMon = new Date(endSun);
    startMon.setDate(endSun.getDate() - (weeks * 7 - 1));
    const out = [];
    for (let i = 0; i < weeks * 7; i++) {
      const cur = new Date(startMon);
      cur.setDate(startMon.getDate() + i);
      const ds = `${cur.getFullYear()}-${String(cur.getMonth() + 1).padStart(2, "0")}-${String(cur.getDate()).padStart(2, "0")}`;
      out.push({ day: ds, total_tokens: 0, requests: 0, level: 0, future: cur > today, out_of_year: false });
    }
    return out;
  }

  let hmTipEl = null;
  function ensureHmTip() {
    if (!hmTipEl) {
      hmTipEl = el("div", { class: "cdx-hm-tip" });
      document.body.appendChild(hmTipEl);
    }
    return hmTipEl;
  }
  function showHmTip(targetEl, text) {
    if (!text) return;
    const tip = ensureHmTip();
    tip.textContent = text;
    const r = targetEl.getBoundingClientRect();
    const cx = Math.max(90, Math.min(window.innerWidth - 90, r.left + r.width / 2));
    const cy = Math.max(46, r.top - 8);
    tip.style.left = `${cx}px`;
    tip.style.top = `${cy}px`;
    tip.classList.add("show");
  }
  function hideHmTip() {
    if (hmTipEl) hmTipEl.classList.remove("show");
  }

  function getEffectiveTodayMetrics() {
    const m = state.metrics || {};
    const today = localTodayStr();
    const staleDay = Boolean(m.usage_day && String(m.usage_day) !== today);
    return {
      todayTokens: staleDay ? 0 : safeNum(m.today_tokens),
      todayInput: staleDay ? 0 : safeNum(m.today_input),
      todayOutput: staleDay ? 0 : safeNum(m.today_output),
      todayReasoning: staleDay ? 0 : safeNum(m.today_reasoning),
      todayCached: staleDay ? 0 : safeNum(m.today_cached),
      allTimeTokens: safeNum(m.all_time_tokens),
    };
  }

  function fmtSyncAgo(tsSec) {
    const ts = Number(tsSec || 0);
    if (!ts) return L("尚未同步", "Not synced yet");
    const delta = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (delta < 60) return L("刚刚同步", "Synced just now");
    if (delta < 3600) return L(`${Math.floor(delta / 60)} 分钟前同步`, `Synced ${Math.floor(delta / 60)}m ago`);
    if (delta < 86400) return L(`${Math.floor(delta / 3600)} 小时前同步`, `Synced ${Math.floor(delta / 3600)}h ago`);
    return L(`${Math.floor(delta / 86400)} 天前同步`, `Synced ${Math.floor(delta / 86400)}d ago`);
  }

  const STAGE_LABELS = {
    edit: ["代码编辑", "Editing code"],
    write: ["写入文件", "Writing file"],
    command: ["命令执行", "Running command"],
    search: ["联网检索", "Web search"],
    web: ["网页调研", "Reading web page"],
    subagent: ["子代理协同", "Subagent task"],
    mcp: ["工具调用", "MCP tool call"],
    read: ["阅读代码", "Reading code"],
    grep: ["代码检索", "Searching codebase"],
    find: ["文件定位", "Finding files"],
    tool: ["工具执行", "Tool execution"],
  };

  function localizeLegacyText(raw, { stripModel = "" } = {}) {
    let s = String(raw || "").trim();
    if (!s) return "";
    const isEn = state.lang === "en-US";
    if (stripModel && s.startsWith(stripModel)) {
      const rest = s.slice(stripModel.length).replace(/^[\s·\-—:：]+/, "").trim();
      if (rest) s = rest;
    }
    if (!isEn) {
      if (s.includes("当前对话模型（零 Token 自动同步）")) return "Antigravity · 日常对话同步";
      return s;
    }
    if (s.includes("当前对话模型（零 Token 自动同步）") || s === "Antigravity · 日常对话同步") {
      return "Antigravity · Live chat sync";
    }
    if (s === "Antigravity 主控对话模型" || s === "Antigravity · 主控模型") return "Antigravity · Lead model";
    if (s === "Gemini CLI 对话模型" || s === "Gemini CLI · 日常对话同步") return "Gemini CLI · Live chat sync";
    if (s === "Antigravity 路由解析结果") return "Resolved by Antigravity router";
    if (s === "正在处理对话") return "Session started";
    const mStart = s.match(/^(.+?)\s*正在处理对话$/);
    if (mStart) return `Started live session · ${mStart[1]}`;
    const mStart2 = s.match(/^已接入日常对话\s*·\s*(.+)$/);
    if (mStart2) return `Live chat · ${mStart2[1]}`;
    const mDual = s.match(/^(?:已)?启动多模型协作[（(]?.*?[：:·]\s*(.+?)[）)]?$/);
    if (mDual) return `Multi-model session · ${mDual[1]}`;
    if (s.includes("正在思考并组织回复") || s.includes("正在思考与组织回复") || s === "正在推理回应…") {
      return "Thinking & drafting reply…";
    }
    const mTool = s.match(/(?:^|·\s*)(代码编辑|批量编辑|写入文件|命令验证|命令执行|联网检索|网页调研|子代理协同|MCP 工具调用|工具调用|阅读代码|代码检索|文件定位|工具执行)\s*[（(·]\s*第\s*(\d+)\s*步[）)]?/);
    if (mTool) {
      const mapEn = {
        代码编辑: "Editing code",
        批量编辑: "Batch editing",
        写入文件: "Writing file",
        命令验证: "Running command",
        命令执行: "Running command",
        联网检索: "Web search",
        网页调研: "Reading web page",
        子代理协同: "Subagent task",
        "MCP 工具调用": "MCP tool call",
        工具调用: "MCP tool call",
        阅读代码: "Reading code",
        代码检索: "Searching codebase",
        文件定位: "Finding files",
        工具执行: "Tool execution",
      };
      return `${mapEn[mTool[1]] || "Tool step"} · step ${mTool[2]}`;
    }
    const mDoneTools = s.match(/已完成回复[（(]含\s*(\d+)\s*次工具调用[）)]/);
    if (mDoneTools) return `Reply completed (${mDoneTools[1]} tool steps)`;
    if (s.includes("已完成回复") || s === "回合已结束" || s === "已返回回应") return "Reply completed";
    if (s.includes("对话已取消")) return "Session canceled";
    if (s.includes("执行中断") || s.includes("执行异常结束")) return "Execution interrupted";
    if (s === "调用失败，准备改道" || s === "节点失败，已改道下一候选") return "Attempt failed, rerouting…";
    if (s === "#1 首选") return "#1 Primary";
    const mAlt = s.match(/^候补\s*#(\d+)$/);
    if (mAlt) return `Fallback #${mAlt[1]}`;
    return s;
  }

  function localizeI18nObj(i18nObj, fallbackText, { stripModel = "" } = {}) {
    if (i18nObj && typeof i18nObj === "object" && i18nObj.key) {
      const k = String(i18nObj.key);
      const model = String(i18nObj.model || "");
      const host = String(i18nObj.host || "Antigravity");
      const cnt = Number(i18nObj.count || 0);
      if (k === "chat.started") return L(`已接入日常对话 · ${model}`, `Live session · ${model}`);
      if (k === "chat.started_dual") return L(`已启动多模型协作 · ${model}`, `Multi-model session · ${model}`);
      if (k === "chat.thinking") return L("正在思考与组织回复…", "Thinking & drafting reply…");
      if (k === "chat.resolved") return L(`模型已解析为 ${model}`, `Resolved model: ${model}`);
      if (k === "chat.reason_live") return L(`${host} · 日常对话同步`, `${host} · Live chat sync`);
      if (k === "chat.reason_dual") return L(`${host} · 主控模型`, `${host} · Lead model`);
      if (k === "chat.tool") {
        const pair = STAGE_LABELS[String(i18nObj.stage || "tool")] || STAGE_LABELS.tool;
        return L(`${pair[0]} · 第 ${cnt} 步`, `${pair[1]} · step ${cnt}`);
      }
      if (k === "chat.done_tools") return L(`已完成回复（${cnt} 次工具步骤）`, `Reply completed (${cnt} tool steps)`);
      if (k === "chat.done") return L("已完成回复", "Reply completed");
      if (k === "chat.canceled") return L("对话已取消", "Session canceled");
      if (k === "chat.error") {
        const detail = String(i18nObj.detail || "");
        return detail ? L(`执行中断：${detail}`, `Interrupted: ${detail}`) : L("执行异常结束", "Execution failed");
      }
      if (k === "gw.started") {
        const cli = String(i18nObj.client || "Client");
        const proto = String(i18nObj.protocol || "HTTP");
        return L(`${cli} 经本地网关请求 ${model || "auto"}（${proto}）`, `${cli} requested ${model || "auto"} via gateway (${proto})`);
      }
      if (k === "gw.route") {
        const prov = String(i18nObj.provider || "");
        const fb = Number(i18nObj.fallbacks || 0);
        return fb > 0
          ? L(`首位路由：${prov} · ${model}，备选 ${fb} 个渠道`, `Primary route: ${prov} · ${model} (+${fb} fallback)`)
          : L(`首位路由：${prov} · ${model}`, `Primary route: ${prov} · ${model}`);
      }
      if (k === "gw.forward") {
        return L(`正在转发：${i18nObj.provider || ""} · ${model}`, `Forwarding to ${i18nObj.provider || ""} · ${model}`);
      }
      if (k === "gw.reroute") {
        return L(`改道重试：${i18nObj.provider || ""} · ${model}`, `Rerouting (#${i18nObj.attempt || 2}): ${i18nObj.provider || ""} · ${model}`);
      }
      if (k === "gw.worker_done") {
        const ms = Number(i18nObj.ms || 0);
        return L(`${i18nObj.provider || ""} · ${model} 已响应（${ms}ms）`, `${i18nObj.provider || ""} · ${model} responded (${ms}ms)`);
      }
      if (k === "gw.stream_done") {
        const ms = Number(i18nObj.ms || 0);
        const bytes = Number(i18nObj.bytes || 0);
        return L(`${i18nObj.provider || ""} 流式透传完成（${ms}ms · ${bytes}B）`, `${i18nObj.provider || ""} stream complete (${ms}ms · ${bytes}B)`);
      }
      if (k === "gw.done") {
        return L(`网关转发完成：${i18nObj.provider || ""} · ${model}`, `Gateway complete: ${i18nObj.provider || ""} · ${model}`);
      }
      if (k === "gw.http_fail") {
        return L(`${i18nObj.provider || ""} 失败（HTTP ${i18nObj.status || ""}）`, `${i18nObj.provider || ""} failed (HTTP ${i18nObj.status || ""})`);
      }
      if (k === "gw.cli_fail") {
        return L(`${i18nObj.provider || ""} 桥接失败：${i18nObj.detail || ""}`, `${i18nObj.provider || ""} bridge failed: ${i18nObj.detail || ""}`);
      }
      if (k === "gw.net_err") {
        return L(`${i18nObj.provider || ""} 连接异常：${i18nObj.detail || ""}`, `${i18nObj.provider || ""} connection error: ${i18nObj.detail || ""}`);
      }
      if (k === "gw.no_cand") {
        return L(`未找到可承接 ${model} 的已启用渠道`, `No enabled provider available for ${model}`);
      }
      if (k === "gw.all_failed") {
        return L(`所有上游渠道均未能成功响应：${i18nObj.detail || ""}`, `All upstream providers failed: ${i18nObj.detail || ""}`);
      }
      if (k === "gw.client_closed") {
        return L("客户端已断开连接", "Client disconnected");
      }
      if (k === "gw.reason") {
        const codes = Array.isArray(i18nObj.codes) ? i18nObj.codes : [];
        const parts = codes.map((c) => {
          if (c === "explicit") return L(`显式指定 ${i18nObj.provider_id || ""}`, `Explicit ${i18nObj.provider_id || ""}`);
          if (c === "native") return L(`原生 ${i18nObj.protocol || ""} 协议直通`, `Native ${i18nObj.protocol || ""} passthrough`);
          if (c === "translate") return L(`HTTP 协议转换`, `HTTP protocol translation`);
          if (c === "cli_bridge") return L("本机 CLI 订阅桥接", "Local CLI bridge");
          if (c === "exact_model") return L("精确匹配默认模型", "Exact default model");
          if (c === "agy_exclusive") return L("Antigravity 专属模型", "Antigravity exclusive");
          if (c === "family_match") return L(`匹配 ${i18nObj.family || ""} 家族`, `Matches ${i18nObj.family || ""} family`);
          if (c === "relay_compat") return L("多模型中转/兼容渠道", "Multi-model relay");
          if (c === "auto_smart") return L("智能复杂度路由", "Smart complexity routing");
          return String(c);
        });
        return parts.join(" · ") || L("优先级排序", "Priority order");
      }
      if (k === "gw.reroute_reason") {
        const baseStr = i18nObj.base ? localizeI18nObj(i18nObj.base, "") : "";
        return L(
          `自动改道第 ${i18nObj.attempt || 2} 顺位${baseStr ? ` · ${baseStr}` : ""}`,
          `Auto-reroute #${i18nObj.attempt || 2}${baseStr ? ` · ${baseStr}` : ""}`
        );
      }
    }
    return localizeLegacyText(fallbackText, { stripModel });
  }

  function localizeCredDesc(p) {
    const src = String(p.key_source || "");
    const rawHint = String(p.key_hint || "");
    if (["codex_cli", "antigravity_cli", "claude_cli", "gemini_cli"].includes(p.kind)) {
      return L("本机 CLI / 订阅态", "Local CLI / OAuth");
    }
    if (src === "vault") {
      if (p.has_key) {
        const tail = rawHint.replace(/^密钥库\s*/, "").trim() || "••••";
        return L(`密钥库 ${tail}`, `OS Vault ${tail}`);
      }
      return L("密钥库记录缺失", "Vault secret missing");
    }
    if (src === "env" || p.api_key_env) {
      return p.has_key
        ? L(`ENV:${p.api_key_env} (已设置)`, `ENV:${p.api_key_env} (set)`)
        : L(`ENV:${p.api_key_env} (未设置)`, `ENV:${p.api_key_env} (unset)`);
    }
    if (src === "local_gateway" || p.auth_mode === "local_gateway") {
      return L("本机免密", "Local keyless");
    }
    return L("未配置凭据", "No credential");
  }

  // Theme resolution: auto follows host IDE (for MCP) or OS system appearance (Apple HIG dark-mode.md)
  function resolveTheme() {
    if (state.themePref === "light" || state.themePref === "dark") return state.themePref;
    if (state.hostTheme === "dark" || state.hostTheme === "light") return state.hostTheme;
    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) return "dark";
    return "light";
  }

  if (window.matchMedia) {
    try {
      const mqDark = window.matchMedia("(prefers-color-scheme: dark)");
      if (typeof mqDark.addEventListener === "function") {
        mqDark.addEventListener("change", () => {
          if (state.themePref === "auto") applyTheme();
        });
      }
    } catch {}
  }

  function applyTheme() {
    const resolved = resolveTheme();
    document.documentElement.setAttribute("data-theme", resolved);
    if (refs.themeBtn) {
      const icon = state.themePref === "auto" ? "◐" : state.themePref === "light" ? "☀" : "☾";
      const lbl = state.themePref === "auto" ? t("themeAuto") : state.themePref === "light" ? t("themeLight") : t("themeDark");
      refs.themeBtn.textContent = `${icon} ${lbl}`;
    }
  }

  function setThemePref(pref) {
    state.themePref = pref;
    try {
      localStorage.setItem("dual_ai_theme_pref", pref);
    } catch {}
    applyTheme();
    if (state.view === "settings") renderSettings();
  }

  function setLang(lang) {
    state.lang = lang;
    try {
      document.documentElement.lang = lang;
    } catch {}
    try {
      localStorage.setItem("dual_ai_lang", lang);
    } catch {}
    renderAll();
  }
  try {
    document.documentElement.lang = state.lang;
  } catch {}

  // ---- Build Static Shell Once ----
  const root = document.getElementById("app");
  root.textContent = "";

  const refs = {};

  // Dynamic Island Obsidian Liquid Glass Floating Capsule (Tauri Collapsed Mode — freely draggable with 4px click-vs-drag)
  function createCapsuleExpandSvg() {
    return svgEl("svg", { viewBox: "0 0 16 16", class: "capsule-ico", "aria-hidden": "true" }, [
      svgEl("path", {
        d: "M9.5 2.75h3.75V6.5M13 3L8.75 7.25M6.5 13.25H2.75V9.5M3 13l4.25-4.25",
        fill: "none",
        stroke: "currentColor",
        "stroke-width": "1.55",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      }),
    ]);
  }
  function createCapsuleGearSvg() {
    return svgEl("svg", { viewBox: "0 0 16 16", class: "capsule-ico", "aria-hidden": "true" }, [
      svgEl("circle", {
        cx: "8",
        cy: "8",
        r: "2.3",
        fill: "none",
        stroke: "currentColor",
        "stroke-width": "1.5",
      }),
      svgEl("path", {
        d: "M8 1.9v1.35M8 12.75v1.35M1.9 8h1.35M12.75 8h1.35M3.68 3.68l.96.96M11.36 11.36l.96.96M12.32 3.68l-.96.96M4.64 11.36l-.96.96",
        fill: "none",
        stroke: "currentColor",
        "stroke-width": "1.5",
        "stroke-linecap": "round",
      }),
    ]);
  }

  const capsulePrism = el("div", { class: "capsule-prism" }, [el("div", { class: "capsule-prism-spin" })]);
  const capsuleBrand = el("div", { class: "capsule-brand" });
  if (bridge.iconSvgUri) {
    capsuleBrand.appendChild(el("img", { src: bridge.iconSvgUri, alt: "" }));
  } else {
    capsuleBrand.appendChild(createSwarmSvg());
  }
  const capsuleBrandDot = el("span", { class: "capsule-brand-dot" });
  capsuleBrand.appendChild(capsuleBrandDot);

  const capsuleOrbSlots = [
    el("span", { class: "capsule-orb hidden" }),
    el("span", { class: "capsule-orb hidden" }),
    el("span", { class: "capsule-orb hidden" }),
  ];
  const capsuleOrbs = el("div", { class: "capsule-orbs hidden" }, capsuleOrbSlots);
  const capsuleOrbWrap = el("div", { class: "capsule-orb-wrap" }, [capsuleBrand, capsuleOrbs]);

  const capsuleTitle = el("span", { class: "capsule-title", text: "Dual AI Swarm" });
  const capsuleSub = el("span", { class: "capsule-sub", text: "" });
  const capsuleBody = el("div", { class: "capsule-body" }, [capsuleTitle, capsuleSub]);

  const capsuleEq = el("span", { class: "capsule-eq hidden", "aria-hidden": "true" }, [
    el("i", { class: "capsule-eq-bar" }),
    el("i", { class: "capsule-eq-bar" }),
    el("i", { class: "capsule-eq-bar" }),
    el("i", { class: "capsule-eq-bar" }),
  ]);
  const capsuleMeta = el("span", { class: "capsule-meta tabular", text: "" });
  function setCollapsedState(collapsed) {
    state.collapsed = Boolean(collapsed);
    if (state.collapsed) {
      closeCmdkPalette();
      hideHmTip();
      state.profileMenuOpen = false;
      profPopover.classList.add("hidden");
    }
    document.documentElement.classList.toggle("is-collapsed", state.collapsed);
    document.body.classList.toggle("is-collapsed", state.collapsed);
    renderCapsule();
    if (!state.collapsed) scheduleRedrawWires();
  }

  function expandFromCapsule() {
    if (bridge.expandFull) bridge.expandFull();
    else setCollapsedState(false);
  }

  const capsuleExpandBtn = el(
    "button",
    {
      class: "capsule-act-btn",
      type: "button",
      title: L("展开主面板", "Expand panel"),
      "aria-label": L("展开主面板", "Expand panel"),
      onPointerdown: (e) => e.stopPropagation(),
      onClick: (e) => {
        e.stopPropagation();
        expandFromCapsule();
      },
    },
    [createCapsuleExpandSvg()]
  );
  const capsuleSettingsBtn = el(
    "button",
    {
      class: "capsule-act-btn",
      type: "button",
      title: L("打开设置", "Open settings"),
      "aria-label": L("打开设置", "Open settings"),
      onPointerdown: (e) => e.stopPropagation(),
      onClick: (e) => {
        e.stopPropagation();
        expandFromCapsule();
        toggleSettings(true);
      },
    },
    [createCapsuleGearSvg()]
  );
  const capsuleActions = el("div", { class: "capsule-actions" }, [capsuleExpandBtn, capsuleSettingsBtn]);

  let capPtr = null;
  const capsuleBar = el(
    "div",
    {
      class: "capsule-bar",
      role: "button",
      tabindex: "0",
      "aria-label": L("拖动胶囊移动位置，点击展开 Dual AI Swarm 面板", "Drag capsule to move, click to expand Dual AI Swarm"),
      onPointerdown: (e) => {
        if (e.button !== 0 || !e.isPrimary) return;
        if (e.target && e.target.closest && e.target.closest(".capsule-act-btn")) return;
        capPtr = { id: e.pointerId, sx: e.screenX, sy: e.screenY, dragged: false };
        capsuleBar.classList.add("is-grabbing");
        try {
          capsuleBar.setPointerCapture(e.pointerId);
        } catch {}
      },
      onPointermove: (e) => {
        if (!capPtr || capPtr.id !== e.pointerId || capPtr.dragged) return;
        if (Math.hypot(e.screenX - capPtr.sx, e.screenY - capPtr.sy) >= 4) {
          capPtr.dragged = true;
          try {
            if (capsuleBar.hasPointerCapture(e.pointerId)) capsuleBar.releasePointerCapture(e.pointerId);
          } catch {}
          if (bridge.startDragging) {
            bridge.startDragging().catch(() => {});
          }
        }
      },
      onPointerup: (e) => {
        if (!capPtr || capPtr.id !== e.pointerId) return;
        const wasDragged = capPtr.dragged;
        capPtr = null;
        capsuleBar.classList.remove("is-grabbing");
        try {
          if (capsuleBar.hasPointerCapture(e.pointerId)) capsuleBar.releasePointerCapture(e.pointerId);
        } catch {}
        if (!wasDragged) {
          expandFromCapsule();
        }
      },
      onPointercancel: () => {
        capPtr = null;
        capsuleBar.classList.remove("is-grabbing");
      },
      onLostpointercapture: () => {
        if (capPtr && capPtr.dragged) {
          capPtr = null;
          capsuleBar.classList.remove("is-grabbing");
        }
      },
      onKeydown: (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          expandFromCapsule();
        }
      },
    },
    [
      capsulePrism,
      el("div", { class: "capsule-left" }, [capsuleOrbWrap, capsuleBody]),
      el("div", { class: "capsule-right" }, [capsuleEq, capsuleMeta, capsuleActions]),
    ]
  );
  refs.capsuleBar = capsuleBar;
  refs.capsuleTitle = capsuleTitle;
  refs.capsuleSub = capsuleSub;
  refs.capsuleMeta = capsuleMeta;
  root.appendChild(capsuleBar);

  // Calm Floating Toast (post-upgrade confirmation & subtle desktop hints)
  const appToast = el("div", { class: "app-toast", role: "status", "aria-live": "polite" });
  let appToastTimer = null;
  function showAppToast(text, durationMs = 3600) {
    if (!text) return;
    appToast.textContent = String(text);
    appToast.classList.add("show");
    if (appToastTimer) clearTimeout(appToastTimer);
    appToastTimer = setTimeout(() => {
      appToast.classList.remove("show");
      appToastTimer = null;
    }, durationMs);
  }
  root.appendChild(appToast);

  // Top Bar
  const topTitle = el("span", {
    class: "topbar-title",
    onClick: () => {
      if (state.view === "settings") toggleSettings(false);
    },
  });
  const liveDot = el("span", { class: "rt-livedot" });
  const topSub = el("span", { class: "topbar-sub", ...(isDesktop ? { "data-tauri-drag-region": "" } : {}) });
  const connPill = el("span", { class: "conn-pill" });
  const returnLiveBtn = el("button", {
    class: "live-return-pill",
    type: "button",
    onClick: () => returnToLive(),
  });
  const themeBtn = el("button", {
    class: "glass-btn",
    type: "button",
    onClick: () => {
      const order = ["auto", "light", "dark"];
      const next = order[(order.indexOf(state.themePref) + 1) % order.length];
      setThemePref(next);
    },
  });
  const topbarUpdBtn = el("button", {
    class: "topbar-upd-pill",
    type: "button",
    onClick: () => {
      toggleSettings(true, { scrollToUpdate: true });
    },
  });
  const settingsBtn = el("button", {
    class: "glass-btn ghost",
    type: "button",
    onClick: () => toggleSettings(state.view !== "settings"),
  });

  const pinBtn = el(
    "button",
    {
      class: "glass-btn icon-only",
      type: "button",
      onClick: async () => {
        if (!bridge.setPinned) return;
        const prev = state.pinned;
        state.pinned = !prev;
        pinBtn.classList.toggle("active", state.pinned);
        try {
          await bridge.setPinned(state.pinned);
        } catch {
          state.pinned = prev;
          pinBtn.classList.toggle("active", state.pinned);
        }
      },
    },
    [createIconSvg("pin")]
  );
  const nextScreenBtn = el(
    "button",
    {
      class: "glass-btn icon-only",
      type: "button",
      onClick: () => bridge.moveToNextMonitor && bridge.moveToNextMonitor(),
    },
    [createIconSvg("swap")]
  );
  const pillBtn = el(
    "button",
    {
      class: "glass-btn icon-only",
      type: "button",
      onClick: () => bridge.collapseToPill && bridge.collapseToPill(),
    },
    [createIconSvg("pill")]
  );
  const hideBtn = el(
    "button",
    {
      class: "glass-btn icon-only",
      type: "button",
      onClick: () => bridge.hideToTray && bridge.hideToTray(),
    },
    [createIconSvg("close")]
  );
  const winCtrls = el("div", { class: "win-ctrls" }, [pinBtn, nextScreenBtn, pillBtn, hideBtn]);
  pinBtn.classList.toggle("active", state.pinned);

  const profPillDot = el("span", { class: "prof-dot" });
  const profPillLabel = el("span", { text: L("个人", "Personal") });
  const profPillBtn = el(
    "button",
    {
      class: "prof-pill-btn",
      type: "button",
      "aria-haspopup": "menu",
      "aria-expanded": "false",
      onClick: (e) => {
        e.stopPropagation();
        state.profileMenuOpen = !state.profileMenuOpen;
        renderTopbar();
      },
    },
    [profPillDot, profPillLabel, el("span", { text: "▾", "aria-hidden": "true" })]
  );
  const profPopover = el("div", { class: "prof-popover hidden", role: "menu" });
  const profPillWrap = el("div", { class: "prof-pill-wrap" }, [profPillBtn, profPopover]);
  document.addEventListener("click", (e) => {
    if (state.profileMenuOpen && !profPillWrap.contains(e.target)) {
      state.profileMenuOpen = false;
      renderTopbar();
    }
  });
  const topbarQuotaBtn = el("button", {
    class: "topbar-quota-pill hidden",
    type: "button",
    onClick: () => toggleSettings(true, { scrollToUsage: true }),
  });
  const topbarCmdkBtn = el("button", {
    class: "topbar-cmdk-btn",
    type: "button",
    text: "⌘K",
    title: L("打开快捷指令与会话跳转面板 (Ctrl/Cmd+K)", "Open Command & Session Jump Palette (Ctrl/Cmd+K)"),
    onClick: () => openCmdkPalette(),
  });

  // ---- Orca-Inspired Ctrl/Cmd+K Frozen-Order Command & Jump Palette ----
  const cmdkInput = el("input", {
    class: "cmdk-input",
    type: "text",
    placeholder: L("搜索会话、设置页、切换档案或快捷动作…（空输入按 1–6 直达）", "Jump to session, settings tab, profile, or action… (1–6 quick pick)"),
  });
  const cmdkList = el("div", { class: "cmdk-list", role: "listbox" });
  const cmdkModal = el("div", { class: "cmdk-modal", role: "dialog", "aria-modal": "true" }, [
    el("div", { class: "cmdk-head" }, [
      cmdkInput,
      el("button", { class: "cmdk-kbd", type: "button", text: "ESC", title: L("关闭 (Esc)", "Close (Esc)"), onClick: () => closeCmdkPalette() }),
    ]),
    cmdkList,
  ]);
  const cmdkBackdrop = el(
    "div",
    {
      class: "cmdk-backdrop hidden",
      onClick: (e) => {
        if (e.target === cmdkBackdrop) closeCmdkPalette();
      },
    },
    [cmdkModal]
  );

  function executeCmdkAction(item) {
    if (!item || !item.action) return;
    closeCmdkPalette();
    const act = item.action;
    if (act.type === "select_session" && act.runId) {
      if (state.view === "settings") toggleSettings(false);
      selectSession(act.runId, { pin: true });
    } else if (act.type === "open_settings_tab" && act.tab) {
      toggleSettings(true, { tab: act.tab });
    } else if (act.type === "switch_profile" && act.profileId) {
      triggerIdentityAction({ action: "profile_use", profile_id: act.profileId });
    } else if (act.type === "sync_models") {
      if (bridge.syncModels) {
        showAppToast(L("正在同步最新模型注册表…", "Syncing latest model registry…"));
        bridge
          .syncModels(true)
          .then((res) => {
            if (res && res.registry) state.runtime.registry = res.registry;
            showAppToast(L("模型注册表已刷新", "Model registry synced"));
            if (state.view === "settings") renderSettings();
          })
          .catch(() => {});
      }
    } else if (act.type === "check_update") {
      toggleSettings(true, { scrollToUpdate: true });
      handleCheckUpdate(true);
    } else if (act.type === "toggle_capsule") {
      if (state.collapsed) expandFromCapsule();
      else if (bridge.collapseToPill) bridge.collapseToPill();
      else setCollapsedState(true);
    } else if (act.type === "reset_position") {
      if (bridge.resetWindowPosition) {
        bridge.resetWindowPosition().catch(() => {});
        showAppToast(L("已重置窗口与胶囊位置", "Window & capsule position reset"));
      }
    }
  }

  function renderCmdkList() {
    const filtered = filterCommandPaletteItems(state.cmdkFrozenItems, state.cmdkQuery);
    if (state.cmdkSelectedIdx >= filtered.length) state.cmdkSelectedIdx = Math.max(0, filtered.length - 1);
    cmdkList.textContent = "";
    if (!filtered.length) {
      cmdkList.appendChild(el("div", { class: "cmdk-empty", text: L("无匹配指令或会话", "No matching commands or sessions") }));
      return;
    }
    const showQuickNums = !String(state.cmdkQuery || "").trim();
    filtered.slice(0, 12).forEach((item, idx) => {
      const row = el(
        "button",
        {
          class: "cmdk-row" + (idx === state.cmdkSelectedIdx ? " active" : ""),
          type: "button",
          role: "option",
          "aria-selected": idx === state.cmdkSelectedIdx ? "true" : "false",
          onMouseenter: () => {
            state.cmdkSelectedIdx = idx;
            Array.from(cmdkList.children).forEach((c, ci) => c.classList.toggle("active", ci === idx));
          },
          onClick: () => executeCmdkAction(item),
        },
        [
          el("span", { class: "cmdk-badge", text: item.badge || "›" }),
          el("span", { class: "cmdk-main" }, [
            el("span", { class: "cmdk-title", text: item.title }),
            item.subtitle ? el("span", { class: "cmdk-sub", text: item.subtitle }) : null,
          ]),
          showQuickNums && idx < 6
            ? el("span", { class: "cmdk-kbd", text: String(idx + 1) })
            : el("span", { class: "cmdk-kbd", text: item.group || "" }),
        ]
      );
      cmdkList.appendChild(row);
    });
    requestAnimationFrame(() => {
      const activeRow = cmdkList.querySelector(".cmdk-row.active");
      if (activeRow && typeof activeRow.scrollIntoView === "function") {
        activeRow.scrollIntoView({ block: "nearest" });
      }
    });
  }

  function openCmdkPalette() {
    if (state.collapsed) return;
    const ident = state.identitySummary || {};
    state.cmdkFrozenItems = buildCommandPaletteItems(
      {
        activeRuns: state.activeRuns || [],
        profiles: Array.isArray(ident.profiles) ? ident.profiles : [],
        activeProfileId: ident.active_profile ? ident.active_profile.id : "",
      },
      { isZh: state.lang === "zh-CN", isDesktop }
    );
    state.cmdkQuery = "";
    state.cmdkSelectedIdx = 0;
    state.cmdkOpen = true;
    cmdkInput.value = "";
    cmdkBackdrop.classList.remove("hidden");
    renderCmdkList();
    requestAnimationFrame(() => cmdkInput.focus());
  }

  function closeCmdkPalette() {
    state.cmdkOpen = false;
    cmdkBackdrop.classList.add("hidden");
  }

  cmdkInput.addEventListener("input", () => {
    state.cmdkQuery = cmdkInput.value;
    state.cmdkSelectedIdx = 0;
    renderCmdkList();
  });
  cmdkInput.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    const filtered = filterCommandPaletteItems(state.cmdkFrozenItems, state.cmdkQuery);
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (filtered.length) {
        state.cmdkSelectedIdx = (state.cmdkSelectedIdx + 1) % Math.min(filtered.length, 12);
        renderCmdkList();
      }
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      if (filtered.length) {
        const cap = Math.min(filtered.length, 12);
        state.cmdkSelectedIdx = (state.cmdkSelectedIdx - 1 + cap) % cap;
        renderCmdkList();
      }
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      const target = filtered[state.cmdkSelectedIdx];
      if (target) executeCmdkAction(target);
      return;
    }
    if (!cmdkInput.value && e.key >= "1" && e.key <= "6" && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const idx = Number(e.key) - 1;
      if (filtered[idx]) {
        e.preventDefault();
        executeCmdkAction(filtered[idx]);
      }
    }
  });

  document.addEventListener("keydown", (e) => {
    const mod = e.metaKey || e.ctrlKey;
    if (mod && (e.key === "k" || e.key === "K")) {
      e.preventDefault();
      if (state.cmdkOpen) closeCmdkPalette();
      else openCmdkPalette();
      return;
    }
    if (mod && e.key === ",") {
      e.preventDefault();
      closeCmdkPalette();
      if (isDesktop && state.collapsed) {
        expandFromCapsule();
        toggleSettings(true);
      } else {
        toggleSettings(state.view !== "settings");
      }
      return;
    }
    if (isDesktop && mod && (e.key === "m" || e.key === "M")) {
      e.preventDefault();
      closeCmdkPalette();
      if (state.collapsed) expandFromCapsule();
      else if (bridge.collapseToPill) bridge.collapseToPill();
      return;
    }
    if (e.key !== "Escape") return;
    if (state.cmdkOpen) {
      e.stopPropagation();
      closeCmdkPalette();
      return;
    }
    if (state.profileMenuOpen) {
      state.profileMenuOpen = false;
      renderTopbar();
      profPillBtn.focus();
      return;
    }
    if (state.routeOverrideOpen) {
      state.routeOverrideOpen = false;
      renderRouteCard();
      return;
    }
    if (state.confirmResetUsage) {
      state.confirmResetUsage = false;
      renderSettings();
      return;
    }
    if (state.confirmDeleteId) {
      state.confirmDeleteId = "";
      renderSettings();
      return;
    }
    if (state.view === "settings") {
      if (state.providerForm) {
        state.providerForm = null;
        state.probeResult = null;
        renderSettings();
      } else if (isSettingsInputFocused()) {
        if (document.activeElement && typeof document.activeElement.blur === "function") {
          document.activeElement.blur();
        }
      } else {
        toggleSettings(false);
      }
      return;
    }
    if (state.expanded) {
      state.expanded = false;
      renderExpandPane();
      return;
    }
    if (state.briefExpanded) {
      state.briefExpanded = false;
      renderRouteCard();
    }
  });

  const topbarDragEl = el(
    "div",
    {
      class: "topbar-drag",
      ...(isDesktop
        ? {
            "data-tauri-drag-region": "",
            title: L("拖动移动窗口 · 双击折叠为悬浮胶囊", "Drag to move · Double-click to collapse to capsule"),
            onDblclick: () => bridge.collapseToPill && bridge.collapseToPill(),
          }
        : {}),
    },
    [topSub]
  );

  const topbar = el("header", { class: "topbar" }, [
    el("div", { class: "topbar-left" }, [
      topTitle,
      liveDot,
      topbarDragEl,
      connPill,
      returnLiveBtn,
    ]),
    el("div", { class: "topbar-right" }, [topbarQuotaBtn, topbarUpdBtn, topbarCmdkBtn, profPillWrap, themeBtn, settingsBtn, winCtrls]),
  ]);
  refs.topTitle = topTitle;
  refs.liveDot = liveDot;
  refs.topSub = topSub;
  refs.returnLiveBtn = returnLiveBtn;
  refs.themeBtn = themeBtn;
  refs.settingsBtn = settingsBtn;
  refs.pinBtn = pinBtn;
  root.appendChild(topbar);
  root.appendChild(cmdkBackdrop);

  // Desktop Missing-CLI Onboarding Banner (only shown if standalone .exe runs without dual-ai CLI)
  const CLI_INSTALL_CMD = "pip install git+https://github.com/a757675586/dual-ai.git && dual-ai install";
  const cliGuideTitle = el("span", { class: "cli-guide-title" });
  const cliGuideSub = el("div", { class: "cli-guide-sub" });
  const cliGuideCopyBtn = el("button", {
    class: "glass-btn primary",
    type: "button",
    onClick: async () => {
      let copied = false;
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(CLI_INSTALL_CMD);
          copied = true;
        }
      } catch {}
      if (!copied) {
        try {
          const ta = document.createElement("textarea");
          ta.value = CLI_INSTALL_CMD;
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          document.body.appendChild(ta);
          ta.select();
          copied = document.execCommand("copy");
          ta.remove();
        } catch {}
      }
      state.cliCopied = true;
      cliGuideCopyBtn.textContent = copied ? t("copiedBtn") : L("请手动复制下方命令", "Please copy the command below");
      setTimeout(() => {
        state.cliCopied = false;
        cliGuideCopyBtn.textContent = L("复制安装命令", "Copy Install Command");
      }, 2200);
    },
  });
  const cliGuideRetryBtn = el("button", {
    class: "glass-btn",
    type: "button",
    onClick: async () => {
      if (!bridge.checkCliReady) return;
      cliGuideRetryBtn.disabled = true;
      cliGuideRetryBtn.textContent = L("检测中…", "Checking…");
      try {
        const res = await bridge.checkCliReady();
        state.cliMissing = !(res && res.installed);
        cliGuideCard.classList.toggle("show", state.cliMissing);
        if (!state.cliMissing && bridge.refreshStatus) {
          const st = await bridge.refreshStatus();
          if (st) applyStatusReport(st);
        }
      } finally {
        cliGuideRetryBtn.disabled = false;
        cliGuideRetryBtn.textContent = L("重新检测", "Re-check");
      }
    },
  });
  const cliGuideCard = el("div", { class: "cli-guide-card" }, [
    el("div", { class: "cli-guide-head" }, [
      cliGuideTitle,
      el("div", { class: "action-row" }, [cliGuideCopyBtn, cliGuideRetryBtn]),
    ]),
    cliGuideSub,
    el("code", { class: "cli-guide-cmd", text: CLI_INSTALL_CMD }),
  ]);
  root.appendChild(cliGuideCard);

  // Main Routing Hero Glass Card
  const rtTitle = el("h1", { class: "rt-title" });
  const rtSourceBadge = el("span", { class: "src-badge rt-source-badge" });
  const rtPhaseBadge = el("span", { class: "rt-phase-badge" });
  const rtSub = el("p", { class: "rt-sub" });
  const rtSubToggle = el("button", {
    class: "rt-sub-toggle hidden",
    type: "button",
    onClick: () => {
      state.briefExpanded = !state.briefExpanded;
      renderRouteCard();
    },
  });
  const rtTimer = el("span", { class: "rt-timer tabular" });
  const clearBtn = el("button", {
    class: "glass-btn ghost",
    type: "button",
    style: "display:none",
    onClick: () => {
      state.idleForced = true;
      state.viewMode = "live";
      renderTopbar();
      renderRouteCard();
    },
  });
  const expandBtn = el("button", {
    class: "glass-btn ghost",
    type: "button",
    onClick: () => {
      state.expanded = !state.expanded;
      renderExpandPane();
      if (state.expanded) {
        requestAnimationFrame(() => expandPane.scrollIntoView({ behavior: "smooth", block: "nearest" }));
      }
    },
  });

  // 4-Layer Routing Topology Stage
  const svgWires = svgEl("svg", { class: "rt-svg-layer rt-wires" });
  const svgFlows = svgEl("svg", { class: "rt-svg-layer rt-flows" });
  const svgSky = svgEl("svg", { class: "rt-svg-layer rt-sky" });

  const agentDot = el("span", { class: "rt-agent-dot" });
  const agentNameEl = el("span");
  const agentMetaEl = el("div", { class: "rt-agent-meta" });
  const agentNode = el("div", { class: "rt-node rt-agent" }, [
    createCubeSvg(),
    el("div", { class: "rt-agent-label" }, [agentDot, agentNameEl]),
    agentMetaEl,
  ]);

  const hubPrismEl = el("div", { class: "rt-hub-prism" }, [el("div", { class: "rt-hub-prism-spin" })]);
  const hubLogoWrap = el("div", { class: "rt-hub-logo" });
  if (bridge.iconSvgUri) {
    hubLogoWrap.appendChild(el("img", { src: bridge.iconSvgUri, alt: "Dual AI" }));
  } else {
    hubLogoWrap.appendChild(createSwarmSvg());
  }
  const hubNameEl = el("div", { class: "rt-hub-name" });
  const hubAddrEl = el("div", {
    class: "rt-hub-addr tabular",
    onClick: () => {
      if (state.runtime && state.runtime.gateway && state.runtime.gateway.running) {
        toggleSettings(true, { scrollToGateway: true });
      }
    },
  });
  function createThinkWave(hidden = true) {
    return el("span", { class: hidden ? "think-wave hidden" : "think-wave" }, [
      el("i", { class: "think-wave-dot" }),
      el("i", { class: "think-wave-dot" }),
      el("i", { class: "think-wave-dot" }),
    ]);
  }
  const hubPillTxtEl = el("span", { class: "acct-status-txt" });
  const hubPillWaveEl = createThinkWave(true);
  const hubPillEl = el("span", { class: "rt-hub-pill" }, [hubPillTxtEl, hubPillWaveEl]);
  const hubNode = el("div", { class: "rt-node rt-hub" }, [hubPrismEl, hubLogoWrap, hubNameEl, hubAddrEl, hubPillEl]);

  const acctsList = el("ol", { class: "rt-accts" });
  const stageEl = el("div", { class: "rt-stage is-idle" }, [svgWires, svgFlows, agentNode, hubNode, acctsList, svgSky]);

  const emptySlot = el("div", { class: "rt-empty-slot" });
  const stepsList = el("ol", { class: "rt-steps" });
  const logWrap = el("div", { class: "rt-log hidden" }, [stepsList]);

  // Expandable section inside card (Roster & Quotas + History)
  const expandBody = el("div");
  const segRosterBtn = el("button", {
    class: "seg-btn active",
    type: "button",
    onClick: () => {
      state.expandTab = "roster";
      renderExpandPane();
    },
  });
  const segHistoryBtn = el("button", {
    class: "seg-btn",
    type: "button",
    onClick: () => {
      state.expandTab = "history";
      renderExpandPane();
    },
  });
  const expandPane = el("div", { class: "rt-expand" }, [
    el("div", { class: "seg-bar" }, [segRosterBtn, segHistoryBtn]),
    expandBody,
  ]);

  // Footer with Caption & 4 KPI Counters (Requests / Reroutes / Errors / Today Tokens)
  const capEl = el("div", { class: "rt-cap" });
  const statReqVal = el("span", { class: "rt-stat-val tabular", text: "0" });
  const statReqLbl = el("span", { class: "rt-stat-lbl" });
  const statRerouteVal = el("span", { class: "rt-stat-val tabular", text: "0" });
  const statRerouteLbl = el("span", { class: "rt-stat-lbl" });
  const statErrVal = el("span", { class: "rt-stat-val tabular", text: "0" });
  const statErrLbl = el("span", { class: "rt-stat-lbl" });
  const statErrBtn = el(
    "button",
    {
      class: "rt-stat",
      type: "button",
      onClick: () => {
        if (state.metrics.last_error_run_id) {
          replayRun(state.metrics.last_error_run_id);
        }
      },
    },
    [statErrVal, statErrLbl]
  );
  const statTokVal = el("span", { class: "rt-stat-val tabular", text: "0" });
  const statTokLbl = el("span", { class: "rt-stat-lbl" });
  const statTokBtn = el(
    "button",
    {
      class: "rt-stat tok-btn",
      type: "button",
      onClick: () => {
        toggleSettings(true, { scrollToUsage: true });
      },
    },
    [statTokVal, statTokLbl]
  );

  const footEl = el("div", { class: "rt-foot" }, [
    capEl,
    el("div", { class: "rt-stats" }, [
      el("div", { class: "rt-stat" }, [statReqVal, statReqLbl]),
      el("div", { class: "rt-stat" }, [statRerouteVal, statRerouteLbl]),
      statErrBtn,
      statTokBtn,
    ]),
  ]);

  const sessionsBadge = el("span", { class: "rt-sessions-badge tabular" });
  const sessionsList = el("div", { class: "rt-sessions-list" });
  const sessionsAutoBtn = el("button", {
    class: "session-auto-btn on",
    type: "button",
    onClick: () => {
      if (state.autoFollow && state.runId) {
        state.autoFollow = false;
        state.pinnedRunId = state.runId;
        renderRouteCard();
        return;
      }
      state.autoFollow = true;
      state.pinnedRunId = "";
      const running = getRunningSessions();
      const target =
        (state.focusedRunId && running.some((r) => r.run_id === state.focusedRunId) && state.focusedRunId) ||
        (running[0] && running[0].run_id) ||
        "";
      if (target && target !== state.runId) {
        selectSession(target, { pin: false });
      } else {
        renderRouteCard();
      }
    },
  });
  const sessionsBar = el("div", { class: "rt-sessions" }, [sessionsBadge, sessionsList, sessionsAutoBtn]);
  const goalStripWrap = el("div", { class: "goal-strip-wrap hidden" });
  const routeWhyWrap = el("div", { class: "route-why-bar hidden" });

  const rtCard = el("section", { class: "rt-card" }, [
    el("div", { class: "rt-head" }, [
      el("div", { class: "rt-head-left" }, [
        el("div", { class: "rt-title-row" }, [rtTitle, rtSourceBadge, rtPhaseBadge]),
        el("div", { class: "rt-sub-wrap" }, [rtSub, rtSubToggle]),
      ]),
      el("div", { class: "rt-head-right" }, [rtTimer, clearBtn, expandBtn]),
    ]),
    sessionsBar,
    goalStripWrap,
    routeWhyWrap,
    stageEl,
    emptySlot,
    logWrap,
    expandPane,
    footEl,
  ]);

  refs.rtCard = rtCard;
  refs.rtTitle = rtTitle;
  refs.rtPhaseBadge = rtPhaseBadge;
  refs.rtSub = rtSub;
  refs.rtTimer = rtTimer;
  refs.clearBtn = clearBtn;
  refs.expandBtn = expandBtn;
  refs.stageEl = stageEl;
  refs.svgWires = svgWires;
  refs.svgFlows = svgFlows;
  refs.svgSky = svgSky;
  refs.agentNode = agentNode;
  refs.agentNameEl = agentNameEl;
  refs.agentMetaEl = agentMetaEl;
  refs.hubNode = hubNode;
  refs.hubNameEl = hubNameEl;
  refs.hubAddrEl = hubAddrEl;
  refs.hubPillEl = hubPillEl;
  refs.acctsList = acctsList;
  refs.emptySlot = emptySlot;
  refs.logWrap = logWrap;
  refs.stepsList = stepsList;
  refs.expandPane = expandPane;
  refs.segRosterBtn = segRosterBtn;
  refs.segHistoryBtn = segHistoryBtn;
  refs.expandBody = expandBody;
  refs.capEl = capEl;
  refs.statReqVal = statReqVal;
  refs.statReqLbl = statReqLbl;
  refs.statRerouteVal = statRerouteVal;
  refs.statRerouteLbl = statRerouteLbl;
  refs.statErrVal = statErrVal;
  refs.statErrLbl = statErrLbl;
  refs.statErrBtn = statErrBtn;
  root.appendChild(rtCard);

  // Settings View (Full Apple Liquid Glass Panel)
  const settingsView = el("section", { class: "settings-view" });
  settingsView.addEventListener("focusout", () => {
    setTimeout(() => {
      if (state.pendingSettingsRender && !isSettingsInputFocused() && !state.providerForm && state.view === "settings") {
        state.pendingSettingsRender = false;
        renderSettings();
      }
    }, 180);
  });
  refs.settingsView = settingsView;
  root.appendChild(settingsView);

  function isSettingsInputFocused() {
    const ae = document.activeElement;
    if (!ae || !settingsView.contains(ae)) return false;
    return ae.tagName === "INPUT" || ae.tagName === "TEXTAREA" || ae.tagName === "SELECT";
  }

  function safeRenderSettings() {
    if (state.view !== "settings") return;
    if (state.providerForm || isSettingsInputFocused()) {
      state.pendingSettingsRender = true;
      return;
    }
    state.pendingSettingsRender = false;
    renderSettings();
  }

  // ---- Fiber-Optic Unified Routing Animation Engine (Zero-Reset, Zero-Idle-CPU) ----
  const activeOrbs = [];
  const activeShocks = [];
  const wireBaseMap = new Map();
  const beamMap = new Map();
  const acctNodeMap = new Map();
  const BEAM_LENGTHS = [28, 34, 23, 13, 6];
  const BRANCH_PERIODS = [1760, 2060, 2340, 1910];
  let animRaf = null;
  let lastHeartbeatMs = 0;
  let wireGeometry = { agentToHub: null, hubToAccts: new Map(), hubCenter: null, acctPorts: new Map() };

  function inferModelFamily(key, model, displayName) {
    const primary = `${key || ""} ${model || ""}`.toLowerCase();
    const full = `${primary} ${displayName || ""}`.toLowerCase();
    // Match unambiguous model slugs first, using strict word boundaries for short code-names (`sol` must NEVER match `console`!)
    for (const hay of [primary, full]) {
      if (!hay.trim()) continue;
      if (/\b(?:claude|anthropic|opus|sonnet|haiku)\b|claude-|opus-|sonnet-|haiku-/.test(hay)) return "claude";
      if (/\b(?:codex|openai|astra|sol|terra|luna|o[134])\b|gpt-|o[134]-/.test(hay)) return "codex";
      if (/\b(?:gemini|google|neon|carbon|hydrogen|helium|flash)\b|gemini-/.test(hay)) return "gemini";
    }
    return "default";
  }

  function familyClass(fam) {
    if (fam === "claude") return "fam-claude";
    if (fam === "codex") return "fam-codex";
    if (fam === "gemini") return "fam-gemini";
    return "fam-default";
  }

  function isReducedMotion() {
    return Boolean(state.reducedMotion || document.documentElement.dataset.motion === "reduced");
  }

  function isAnyRouteRunning() {
    return Boolean(state.running || (state.viewMode === "live" && getRunningSessions().length > 0));
  }

  function makeCurvePoints(x1, y1, x2, y2, vertical = false) {
    if (vertical) {
      const dy = Math.max(18, Math.abs(y2 - y1) * 0.55);
      return [
        { x: x1, y: y1 },
        { x: x1, y: y1 + dy },
        { x: x2, y: y2 - dy },
        { x: x2, y: y2 },
      ];
    }
    const dx = Math.max(22, Math.abs(x2 - x1) * 0.48);
    return [
      { x: x1, y: y1 },
      { x: x1 + dx, y: y1 },
      { x: x2 - dx, y: y2 },
      { x: x2, y: y2 },
    ];
  }

  function curvePathD(pts) {
    const [p0, p1, p2, p3] = pts;
    return `M ${p0.x.toFixed(1)} ${p0.y.toFixed(1)} C ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}, ${p3.x.toFixed(1)} ${p3.y.toFixed(1)}`;
  }

  function buildCometTailD(pts, tStart, tEnd) {
    const steps = 6;
    let d = "";
    for (let i = 0; i <= steps; i++) {
      const t = tStart + ((tEnd - tStart) * i) / steps;
      const p = evalCubic(pts[0], pts[1], pts[2], pts[3], t);
      d += (i === 0 ? "M " : " L ") + p.x.toFixed(1) + " " + p.y.toFixed(1);
    }
    return d;
  }

  function syncSvgPath(layer, map, seen, id, d, cls) {
    seen.add(id);
    const existing = map.get(id);
    if (existing) {
      if (existing.d !== d) {
        existing.el.setAttribute("d", d);
        existing.d = d;
      }
      if (existing.cls !== cls) {
        existing.el.setAttribute("class", cls);
        existing.cls = cls;
      }
      return;
    }
    const elPath = svgEl("path", { d, class: cls });
    layer.appendChild(elPath);
    map.set(id, { el: elPath, d, cls });
  }

  function pruneSvgMap(map, seen) {
    for (const [id, entry] of map.entries()) {
      if (!seen.has(id)) {
        entry.el.remove();
        map.delete(id);
      }
    }
  }

  function syncFiberBeam(seenBeams, id, d, famCls, { periodMs = 1760, phaseOffset = 0, withEcho = false } = {}) {
    seenBeams.add(id);
    const baseRec = wireBaseMap.get(id);
    let rec = beamMap.get(id);
    const gCls = `fiber-beam ${famCls}`;
    if (!rec) {
      const g = svgEl("g", { class: gCls });
      const segs = BEAM_LENGTHS.map((L, idx) => {
        const p = svgEl("path", {
          d,
          pathLength: "100",
          class: `beam-seg seg-${idx}`,
          "stroke-dasharray": `${L} 240`,
          "stroke-dashoffset": String(L),
        });
        g.appendChild(p);
        return p;
      });
      const echoEl = svgEl("circle", { r: "2.6", class: "beam-echo", opacity: "0" });
      g.appendChild(echoEl);
      const tipG = svgEl("g", { class: "beam-tip", opacity: "0" }, [
        svgEl("circle", { r: "7.6", class: "beam-tip-halo" }),
        svgEl("circle", { r: "2.8", class: "beam-tip-core" }),
      ]);
      g.appendChild(tipG);
      svgFlows.appendChild(g);
      let totalLen = 0;
      const geomEl = (baseRec && baseRec.el) || segs[0];
      try {
        totalLen = geomEl.getTotalLength();
      } catch (_) {}
      rec = { g, gCls, segs, echoEl, tipG, d, totalLen, geomEl, periodMs, phaseOffset, withEcho };
      beamMap.set(id, rec);
      return;
    }
    if (rec.gCls !== gCls) {
      rec.g.setAttribute("class", gCls);
      rec.gCls = gCls;
    }
    rec.periodMs = periodMs;
    rec.phaseOffset = phaseOffset;
    rec.withEcho = withEcho;
    if (!withEcho) {
      rec.echoEl.setAttribute("opacity", "0");
    }
    if (rec.d !== d) {
      rec.d = d;
      for (let i = 0; i < rec.segs.length; i++) {
        rec.segs[i].setAttribute("d", d);
      }
      rec.geomEl = (baseRec && baseRec.el) || rec.segs[0];
      try {
        rec.totalLen = rec.geomEl.getTotalLength();
      } catch (_) {
        rec.totalLen = 0;
      }
    } else if (!rec.totalLen && baseRec && baseRec.el) {
      rec.geomEl = baseRec.el;
      try {
        rec.totalLen = rec.geomEl.getTotalLength();
      } catch (_) {}
    }
  }

  function pruneBeamMap(seenBeams) {
    for (const [id, rec] of beamMap.entries()) {
      if (!seenBeams.has(id)) {
        rec.g.remove();
        beamMap.delete(id);
      }
    }
  }

  function redrawWires() {
    if (state.view !== "route" || state.collapsed) return;
    const sr = stageEl.getBoundingClientRect();
    if (!sr.width || !sr.height) return;
    const vb = `0 0 ${sr.width} ${sr.height}`;
    if (svgWires.getAttribute("viewBox") !== vb) {
      svgWires.setAttribute("viewBox", vb);
      svgFlows.setAttribute("viewBox", vb);
      svgSky.setAttribute("viewBox", vb);
    }

    const ar = agentNode.getBoundingClientRect();
    const hr = hubNode.getBoundingClientRect();
    const ax = ar.right - sr.left;
    const ay = ar.top + ar.height / 2 - sr.top;
    const hxL = hr.left - sr.left;
    const hyC = hr.top + hr.height / 2 - sr.top;
    const hxR = hr.right - sr.left;
    const hxC = hr.left + hr.width / 2 - sr.left;
    const hyB = hr.bottom - sr.top;
    wireGeometry.hubCenter = { x: hxC, y: hyC };

    const seenBase = new Set();
    const seenBeams = new Set();
    const activePorts = new Map();
    const reduced = isReducedMotion();

    const a2hPts = makeCurvePoints(ax, ay, hxL, hyC, false);
    wireGeometry.agentToHub = a2hPts;
    const a2hD = curvePathD(a2hPts);
    const anyRunningNow = isAnyRouteRunning();
    const curViewRunning = !isIdleView() && (state.runId ? Boolean(state.running) : anyRunningNow);
    const a2hClass = curViewRunning
      ? "wire-base lit fam-default"
      : !isIdleView() && state.events.length
        ? "wire-base done"
        : "wire-base";
    syncSvgPath(svgWires, wireBaseMap, seenBase, "a2h", a2hD, a2hClass);
    if (curViewRunning && !reduced) {
      syncFiberBeam(seenBeams, "a2h", a2hD, "fam-default", {
        periodMs: 1520,
        phaseOffset: 0,
        withEcho: true,
      });
    }

    wireGeometry.hubToAccts.clear();
    wireGeometry.acctPorts.clear();

    if (!isIdleView()) {
      const cards = acctsList.querySelectorAll(".rt-acct");
      const stacked = cards.length > 0 && cards[0].getBoundingClientRect().top >= hr.bottom - 6;
      if (stacked && cards.length) {
        const busX = 10;
        const arB = ar.bottom - sr.top;
        const trunkStartY = Math.max(hyB, arB) + 8;
        const rCorner = 8;
        const hubDropD = `M ${hxC.toFixed(1)} ${hyB.toFixed(1)} L ${hxC.toFixed(1)} ${(trunkStartY - rCorner).toFixed(1)} Q ${hxC.toFixed(1)} ${trunkStartY.toFixed(1)} ${(hxC - rCorner).toFixed(1)} ${trunkStartY.toFixed(1)} L ${(busX + rCorner).toFixed(1)} ${trunkStartY.toFixed(1)} Q ${busX.toFixed(1)} ${trunkStartY.toFixed(1)} ${busX.toFixed(1)} ${(trunkStartY + rCorner).toFixed(1)}`;
        const cardArr = Array.from(cards);
        const anyActive = curViewRunning && (cardArr.some((c) => c.dataset.state === "active") || state.accts.some((a) => a.state === "active"));
        const anyDone = cardArr.some((c) => c.dataset.state === "done") || state.accts.some((a) => a.state === "done");
        syncSvgPath(
          svgWires,
          wireBaseMap,
          seenBase,
          "hub-drop",
          hubDropD,
          anyActive ? "wire-base lit fam-default" : anyDone ? "wire-base done" : "wire-base"
        );
        if (anyActive && !reduced) {
          syncFiberBeam(seenBeams, "hub-drop", hubDropD, "fam-default", {
            periodMs: 1640,
            phaseOffset: 0.18,
            withEcho: false,
          });
        }

        cards.forEach((card, idx) => {
          const key = card.dataset.key || "";
          const famCls = familyClass(card.dataset.family || "default");
          const cr = card.getBoundingClientRect();
          const tx = cr.left - sr.left;
          const ty = cr.top + cr.height / 2 - sr.top;
          const branchStartY = trunkStartY + rCorner;
          const rc = Math.min(rCorner, Math.max(2, (ty - branchStartY) * 0.45), Math.max(2, (tx - busX) * 0.45));
          const d = `M ${busX.toFixed(1)} ${branchStartY.toFixed(1)} L ${busX.toFixed(1)} ${(ty - rc).toFixed(1)} Q ${busX.toFixed(1)} ${ty.toFixed(1)} ${(busX + rc).toFixed(1)} ${ty.toFixed(1)} L ${tx.toFixed(1)} ${ty.toFixed(1)}`;
          const pts = makeCurvePoints(hxC, hyB, tx, ty, true);
          wireGeometry.hubToAccts.set(key, pts);
          const st = card.dataset.state || "standby";
          const cls =
            st === "active" && curViewRunning
              ? `wire-base lit ${famCls}`
              : st === "done"
                ? "wire-base done"
                : st === "error"
                  ? "wire-base err"
                  : "wire-base rest";
          const id = `acct:${key}`;
          syncSvgPath(svgWires, wireBaseMap, seenBase, id, d, cls);
          if (st === "active" && curViewRunning) {
            activePorts.set(key, { x: tx + 1, y: ty });
            if (!reduced) {
              syncFiberBeam(seenBeams, id, d, famCls, {
                periodMs: BRANCH_PERIODS[idx % BRANCH_PERIODS.length],
                phaseOffset: (idx * 0.37) % 1,
                withEcho: true,
              });
            }
          }
        });
      } else {
        cards.forEach((card, idx) => {
          const key = card.dataset.key || "";
          const famCls = familyClass(card.dataset.family || "default");
          const cr = card.getBoundingClientRect();
          const tx = cr.left - sr.left;
          const ty = cr.top + cr.height / 2 - sr.top;
          const pts = makeCurvePoints(hxR, hyC, tx, ty, false);
          wireGeometry.hubToAccts.set(key, pts);
          const d = curvePathD(pts);
          const st = card.dataset.state || "standby";
          const cls =
            st === "active" && curViewRunning
              ? `wire-base lit ${famCls}`
              : st === "done"
                ? "wire-base done"
                : st === "error"
                  ? "wire-base err"
                  : "wire-base rest";
          const id = `acct:${key}`;
          syncSvgPath(svgWires, wireBaseMap, seenBase, id, d, cls);
          if (st === "active" && curViewRunning) {
            activePorts.set(key, { x: tx + 1, y: ty });
            if (!reduced) {
              syncFiberBeam(seenBeams, id, d, famCls, {
                periodMs: BRANCH_PERIODS[idx % BRANCH_PERIODS.length],
                phaseOffset: (idx * 0.37) % 1,
                withEcho: true,
              });
            }
          }
        });
      }
    }

    pruneSvgMap(wireBaseMap, seenBase);
    pruneBeamMap(seenBeams);
    wireGeometry.acctPorts = activePorts;
    if (curViewRunning) ensureAnimLoop();
  }

  function spawnHubShock(variant = "forward") {
    if (document.hidden || state.collapsed || state.view !== "route" || isReducedMotion()) return;
    if (!wireGeometry.hubCenter || activeShocks.length >= 6) return;
    const { x, y } = wireGeometry.hubCenter;
    const cls = variant === "error" ? "hub-shock err" : variant === "back" ? "hub-shock back" : "hub-shock";
    const ring = svgEl("circle", { cx: x.toFixed(1), cy: y.toFixed(1), r: "22", class: cls });
    svgSky.appendChild(ring);
    activeShocks.push({ el: ring, start: performance.now(), durationMs: 600 });
    pulseNode(hubNode);
    ensureAnimLoop();
  }

  function spawnOrb(pts, { durationMs = 650, variant = "forward", reverse = false, onArrive = null } = {}) {
    if (!pts || document.hidden || state.collapsed || state.view !== "route" || isReducedMotion()) return;
    if (activeOrbs.length >= 16) return;
    const g = svgEl("g");
    const tail = svgEl("path", {
      d: "",
      class: variant === "error" ? "pkt-tail err" : variant === "back" ? "pkt-tail back" : "pkt-tail",
    });
    const head = svgEl("g");
    const halo = svgEl("circle", {
      r: variant === "back" ? "7.5" : "9.0",
      class: variant === "error" ? "pkt-halo err" : variant === "back" ? "pkt-halo back" : "pkt-halo",
    });
    const core = svgEl("circle", {
      r: variant === "forward" ? "4.5" : "4.0",
      class: variant === "error" ? "pkt-core err" : variant === "back" ? "pkt-core back" : "pkt-core",
    });
    head.appendChild(halo);
    head.appendChild(core);
    g.appendChild(tail);
    g.appendChild(head);
    svgSky.appendChild(g);
    activeOrbs.push({
      g,
      tail,
      head,
      pts: reverse ? [pts[3], pts[2], pts[1], pts[0]] : pts,
      start: performance.now(),
      durationMs,
      onArrive,
    });
    ensureAnimLoop();
  }

  function ensureAnimLoop() {
    if (animRaf) return;
    if (document.hidden || state.collapsed || state.view !== "route") return;
    animRaf = requestAnimationFrame(animStep);
  }

  function animStep(now) {
    // Clear animRaf upfront so an unexpected SVG geometry exception can NEVER permanently deadlock ensureAnimLoop()!
    animRaf = null;
    if (document.hidden || state.collapsed || state.view !== "route") {
      activeOrbs.splice(0).forEach((o) => o.g.remove());
      activeShocks.splice(0).forEach((s) => s.el.remove());
      return;
    }

    const runningNow = !isIdleView() && (state.runId ? Boolean(state.running) : isAnyRouteRunning());
    const reduced = isReducedMotion();

    // 60fps silky tapered fiber-optic beams + leading specular sparks + return response echo
    if (runningNow && !reduced && beamMap.size > 0) {
      for (const rec of beamMap.values()) {
        const uRaw = ((now / rec.periodMs + rec.phaseOffset) % 1 + 1) % 1;
        const uQuad = uRaw < 0.5 ? 2 * uRaw * uRaw : 1 - Math.pow(-2 * uRaw + 2, 2) / 2;
        const u = 0.55 * uRaw + 0.45 * uQuad;
        const pos = u * 134;
        for (let i = 0; i < rec.segs.length; i++) {
          const offset = BEAM_LENGTHS[i] - pos;
          rec.segs[i].setAttribute("stroke-dashoffset", offset.toFixed(2));
        }
        try {
          if (!rec.totalLen && rec.geomEl && rec.geomEl.isConnected) {
            rec.totalLen = rec.geomEl.getTotalLength();
          }
          if (rec.totalLen > 0 && rec.geomEl && rec.geomEl.isConnected) {
            if (pos > 1.5 && pos < 99.2) {
              const frac = Math.max(0, Math.min(1, pos / 100));
              const pt = rec.geomEl.getPointAtLength(frac * rec.totalLen);
              const tipAlpha = Math.min(1, (pos - 1.5) / 8.5, (99.2 - pos) / 7.5);
              rec.tipG.setAttribute("transform", `translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)})`);
              rec.tipG.setAttribute("opacity", Math.max(0, tipAlpha).toFixed(2));
            } else {
              rec.tipG.setAttribute("opacity", "0");
            }
            if (rec.withEcho) {
              const eRaw = ((now / (rec.periodMs * 1.24) + rec.phaseOffset + 0.52) % 1 + 1) % 1;
              const eEased = (1 - Math.cos(Math.PI * eRaw)) / 2;
              const eFrac = 1 - eEased;
              const ePt = rec.geomEl.getPointAtLength(eFrac * rec.totalLen);
              const eAlpha = Math.sin(Math.PI * eRaw) * 0.72;
              rec.echoEl.setAttribute("cx", ePt.x.toFixed(1));
              rec.echoEl.setAttribute("cy", ePt.y.toFixed(1));
              rec.echoEl.setAttribute("opacity", Math.max(0, eAlpha).toFixed(2));
            }
          } else {
            rec.tipG.setAttribute("opacity", "0");
            rec.echoEl.setAttribute("opacity", "0");
          }
        } catch (_) {
          rec.totalLen = 0;
          rec.tipG.setAttribute("opacity", "0");
          rec.echoEl.setAttribute("opacity", "0");
        }
      }
    }

    // Gentle periodic Hub ripple every 3.4s while actively collaborating
    if (runningNow && !reduced && (lastHeartbeatMs === 0 || now - lastHeartbeatMs >= 3400)) {
      lastHeartbeatMs = now;
      spawnHubShock("forward");
    } else if (!runningNow) {
      lastHeartbeatMs = 0;
    }

    // 60fps event-driven discrete comet orbs (on worker start / finish / error)
    for (let i = activeOrbs.length - 1; i >= 0; i--) {
      const o = activeOrbs[i];
      const rawT = Math.min(1, (now - o.start) / o.durationMs);
      const eased = (1 - Math.cos(Math.PI * rawT)) / 2;
      const pos = evalCubic(o.pts[0], o.pts[1], o.pts[2], o.pts[3], eased);
      const tTail = Math.max(0, eased - 0.34);
      const edgeFade = Math.min(1, rawT / 0.08, (1 - rawT) / 0.08);
      o.head.setAttribute("transform", `translate(${pos.x.toFixed(1)}, ${pos.y.toFixed(1)})`);
      o.tail.setAttribute("d", buildCometTailD(o.pts, tTail, eased));
      o.g.setAttribute("opacity", Math.max(0, edgeFade).toFixed(2));
      if (rawT >= 1) {
        const cb = o.onArrive;
        o.g.remove();
        activeOrbs.splice(i, 1);
        if (cb) cb();
      }
    }

    // 60fps Hub shockwave rings
    for (let i = activeShocks.length - 1; i >= 0; i--) {
      const s = activeShocks[i];
      const rawT = Math.min(1, (now - s.start) / s.durationMs);
      const eased = 1 - Math.pow(1 - rawT, 3);
      const radius = 24 + 34 * eased;
      const alpha = (1 - rawT) * 0.42;
      const sw = 1.8 - 1.3 * rawT;
      s.el.setAttribute("r", radius.toFixed(1));
      s.el.setAttribute("opacity", Math.max(0, alpha).toFixed(2));
      s.el.setAttribute("stroke-width", Math.max(0.4, sw).toFixed(2));
      if (rawT >= 1) {
        s.el.remove();
        activeShocks.splice(i, 1);
      }
    }

    if ((runningNow && !reduced) || activeOrbs.length > 0 || activeShocks.length > 0) {
      animRaf = requestAnimationFrame(animStep);
    } else {
      animRaf = null;
    }
  }

  function canRunStageEffects(live = true) {
    return Boolean(live && !document.hidden && !state.collapsed && state.view === "route" && !isReducedMotion());
  }

  function pulseNode(nodeEl) {
    if (!nodeEl || !canRunStageEffects(true)) return;
    nodeEl.classList.remove("tick");
    requestAnimationFrame(() => nodeEl.classList.add("tick"));
    nodeEl.addEventListener("animationend", () => nodeEl.classList.remove("tick"), { once: true });
  }

  let wireRafPending = false;
  function scheduleRedrawWires() {
    if (wireRafPending || document.hidden || state.collapsed || state.view !== "route") return;
    wireRafPending = true;
    requestAnimationFrame(() => {
      wireRafPending = false;
      redrawWires();
    });
  }
  const stageRo = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => scheduleRedrawWires()) : null;
  if (stageRo) {
    stageRo.observe(stageEl);
    stageRo.observe(acctsList);
  }

  // Pause auto-follow while user hovers the concurrent session strip so tabs never jump under cursor
  sessionsBar.addEventListener("mouseenter", () => {
    state.hoveringSessions = true;
  });
  sessionsBar.addEventListener("mouseleave", () => {
    state.hoveringSessions = false;
  });

  // ---- Multi-Session Concurrent Helpers ----
  const _sessionOrdinalMap = new Map();
  let _nextOrdinalCounter = 1;

  function getStableSessionOrdinal(r) {
    const key = String(r.conversation_id || r.run_id || "");
    if (!key) return 1;
    if (!_sessionOrdinalMap.has(key)) {
      _sessionOrdinalMap.set(key, _nextOrdinalCounter++);
      if (_sessionOrdinalMap.size > 128) {
        const firstKey = _sessionOrdinalMap.keys().next().value;
        if (firstKey) _sessionOrdinalMap.delete(firstKey);
      }
    }
    return _sessionOrdinalMap.get(key);
  }

  function cleanBriefToTitle(rawBrief, ws) {
    let s = String(rawBrief || "").replace(/\s+/g, " ").trim();
    if (!s) return "";
    s = s.replace(/^(?:\s*\/[a-zA-Z0-9_-]+)+(?:\s+|$)/, "").trim();
    if (!s) return "";
    if (ws && (s === `Antigravity · ${ws}` || s === `Gemini CLI · ${ws}` || s.toLowerCase() === ws.toLowerCase())) {
      return "";
    }
    if (/^(?:Antigravity|Gemini CLI)\s*(?:日常对话|对话|Live chat)$/i.test(s)) return "";
    return s.length > 36 ? s.slice(0, 36) + "…" : s;
  }

  function recordLiveSeq(runId, seq) {
    const rid = String(runId || "");
    const num = Number(seq || 0);
    if (!rid || num <= 0) return;
    const prev = state.liveSeqByRun.get(rid) || 0;
    if (num > prev) {
      state.liveSeqByRun.delete(rid);
      state.liveSeqByRun.set(rid, num);
      while (state.liveSeqByRun.size > 200) {
        const oldest = state.liveSeqByRun.keys().next().value;
        if (!oldest) break;
        state.liveSeqByRun.delete(oldest);
      }
    }
  }

  function getRunningSessions() {
    const nowSec = Date.now() / 1000;
    const active = (state.activeRuns || [])
      .filter((r) => {
        if (!r || !r.run_id || r.status !== "running") return false;
        const rawT = String(r.dialog_title || r.brief || "").trim();
        if (rawT.startsWith("[DUAL_AI_WORKER]")) return false;
        const staleLimit = r.source === "dual" || r.source === "chat" ? 600 : 300;
        const lastTs = Number(r.last_event_at || r.started_at || 0);
        return !lastTs || nowSec - lastTs <= staleLimit;
      })
      .sort((a, b) => {
        const aSub = a.is_subagent ? 1 : 0;
        const bSub = b.is_subagent ? 1 : 0;
        if (aSub !== bSub) return aSub - bSub;
        const aStart = Number(a.started_at || 0) || Number.MAX_SAFE_INTEGER;
        const bStart = Number(b.started_at || 0) || Number.MAX_SAFE_INTEGER;
        if (aStart !== bStart) return aStart - bStart;
        return getStableSessionOrdinal(a) - getStableSessionOrdinal(b);
      });
    // Top bar keeps primary conversations clean when any main conversation is running,
    // while preserving a user-pinned subagent if explicitly focused.
    const primaries = active.filter((r) => !r.is_subagent || (state.pinnedRunId && r.run_id === state.pinnedRunId));
    return primaries.length > 0 ? primaries : active;
  }

  // Strictly builds a dialog label ("Workspace · Dialog Title") — NEVER falls back to model name!
  function sessionDisplayParts(r, allSessions = []) {
    if (!r) return { ws: "", title: L("对话", "Session"), isSub: false, full: L("对话", "Session") };
    const ws = String(r.workspace || "").trim();
    const isSub = Boolean(r.is_subagent);
    const subRole = String(r.subagent_role || "").trim();
    let title = String(r.dialog_title || "").trim();
    if (!title && subRole) title = L(`子代理 · ${subRole}`, `Sub · ${subRole}`);
    if (!title) title = cleanBriefToTitle(r.brief, ws);

    const sameWsCount = ws
      ? allSessions.filter((x) => String((x && x.workspace) || "").trim() === ws).length
      : 0;
    const sameLabelCount =
      ws && title
        ? allSessions.filter(
            (x) =>
              String((x && x.workspace) || "").trim() === ws &&
              (String((x && x.dialog_title) || "").trim() || cleanBriefToTitle(x && x.brief, ws)) === title
          ).length
        : 0;

    if (ws) {
      if (!title) {
        if (isSub) {
          title = L(`子代理 #${getStableSessionOrdinal(r)}`, `Sub #${getStableSessionOrdinal(r)}`);
        } else if (sameWsCount > 1) {
          title = L(`对话 #${getStableSessionOrdinal(r)}`, `Chat #${getStableSessionOrdinal(r)}`);
        }
      } else if (sameLabelCount > 1) {
        title = `${title} #${getStableSessionOrdinal(r)}`;
      }
      const full = title ? `${ws} · ${title}` : ws;
      return { ws, title, isSub, full };
    }

    // No workspace provided (e.g. local proxy gateway or standalone MCP collaboration)
    const fallbackWs =
      r.source === "gateway"
        ? L("本地网关", "Gateway")
        : r.source === "dual"
          ? L("多模型协作", "Swarm")
          : L("工作对话", "Session");
    if (!title) {
      title = r.protocol
        ? String(r.protocol).toUpperCase()
        : L(`对话 #${getStableSessionOrdinal(r)}`, `Chat #${getStableSessionOrdinal(r)}`);
    }
    return { ws: fallbackWs, title, isSub, full: `${fallbackWs} · ${title}` };
  }

  function sessionShortLabel(r) {
    return sessionDisplayParts(r, state.activeRuns || []).full;
  }

  function cacheRunEvent(ev) {
    if (!ev || !ev.run_id) return;
    const rid = String(ev.run_id);
    const seq = Number(ev.seq || 0);
    let arr = state.runEventsCache.get(rid);
    if (!arr) {
      arr = [];
      state.runEventsCache.set(rid, arr);
      if (state.runEventsCache.size > 16) {
        const oldest = state.runEventsCache.keys().next().value;
        if (oldest && oldest !== state.runId) state.runEventsCache.delete(oldest);
      }
    }
    if (seq > 0 && arr.some((x) => Number(x.seq || 0) === seq)) return;
    arr.push(ev);
    if (arr.length > 500) arr.splice(1, arr.length - 500);
  }

  function upsertLocalActiveRunFromEvent(ev) {
    if (!ev || !ev.run_id) return;
    const rid = String(ev.run_id);
    const p = ev.payload || {};
    const now = Number(ev.ts || Date.now() / 1000);
    const seq = Number(ev.seq || 0);
    let entry = state.activeRuns.find((r) => r.run_id === rid);
    if (!entry) {
      const modeVal = String(p.mode || p.workflow || "consult");
      const srcVal = String(p.source || (modeVal === "chat" ? "chat" : modeVal === "gateway" ? "gateway" : "dual"));
      entry = {
        run_id: rid,
        status: "running",
        mode: modeVal,
        source: srcVal,
        protocol: String(p.protocol || ""),
        leader: String(p.leader || "Agent"),
        workspace: String(p.workspace || ""),
        workspace_path: String(p.workspace_path || ""),
        dialog_title: String(p.dialog_title || ""),
        is_subagent: Boolean(p.is_subagent),
        subagent_role: String(p.subagent_role || ""),
        conversation_id: String(p.conversation_id || ""),
        node: String(ev.node || "hub"),
        model: String(ev.model || p.requested_model || ""),
        effort: String(ev.effort || ""),
        phase: String(ev.phase || "plan"),
        brief: String(p.brief || ev.summary || "").slice(0, 160),
        reason: String(p.reason || ""),
        reason_i18n: p.reason_i18n || null,
        last_summary: String(ev.summary || ""),
        last_i18n: p.i18n || null,
        started_at: now,
        last_event_at: now,
        last_seq: seq,
      };
      state.activeRuns = [entry, ...state.activeRuns].slice(0, 12);
    } else {
      entry.last_event_at = now;
      entry.last_seq = Math.max(Number(entry.last_seq || 0), seq);
      if (ev.phase) entry.phase = String(ev.phase);
      if (ev.summary) entry.last_summary = String(ev.summary);
      if (p.i18n) entry.last_i18n = p.i18n;
      if (ev.node && ev.node !== "hub") entry.node = String(ev.node);
      if (ev.model) entry.model = String(ev.model);
      if (ev.effort) entry.effort = String(ev.effort);
      if (p.reason) entry.reason = String(p.reason);
      if (p.reason_i18n) entry.reason_i18n = p.reason_i18n;
      if (p.workspace && !entry.workspace) entry.workspace = String(p.workspace);
      if (p.workspace_path && !entry.workspace_path) entry.workspace_path = String(p.workspace_path);
      if (p.dialog_title && !entry.dialog_title) entry.dialog_title = String(p.dialog_title);
      if (p.subagent_role && !entry.subagent_role) entry.subagent_role = String(p.subagent_role);
      if (p.is_subagent) entry.is_subagent = true;
      if (p.conversation_id && !entry.conversation_id) entry.conversation_id = String(p.conversation_id);
      if (p.brief && !entry.brief) entry.brief = String(p.brief).slice(0, 160);
      if (p.upgrade_source) entry.source = String(p.upgrade_source);
      if (p.upgrade_mode) entry.mode = String(p.upgrade_mode);
    }
    const alreadyDone = entry.status === "completed" || entry.status === "error";
    if (ev.type === "run.started" && !alreadyDone) {
      entry.status = "running";
      entry.started_at = now;
    } else if (ev.type === "run.completed" || ev.type === "run.error") {
      entry.status = ev.type === "run.error" ? "error" : "completed";
      entry.ended_at = now;
    }
  }

  function hydrateDisplayedRunFromEvents(runId, evs, { allowLiveEffects = false } = {}) {
    state.runId = runId;
    state.lastSeq = 0;
    state.events = [];
    state.accts = [];
    state.steps = [];
    state.candidates = [];
    state.openSteps.clear();
    state.running = false;
    state.idleForced = false;
    evs.forEach((ev) => applyEvent(ev, { live: allowLiveEffects, updateLiveCursor: false }));
    const maxSeq = evs.reduce((m, e) => Math.max(m, Number(e.seq || 0)), 0);
    state.lastSeq = maxSeq;
    const ar = state.activeRuns.find((r) => r.run_id === runId);
    if (ar && ar.status === "running") {
      state.running = true;
      if (ar.started_at) state.startedLocalMs = Number(ar.started_at) * 1000;
    }
  }

  async function selectSession(runId, { pin = true } = {}) {
    const rid = String(runId || "").trim();
    if (!rid) return;
    const epoch = ++state.selectionEpoch;
    state.viewMode = "live";
    state.idleForced = false;
    if (pin) {
      state.autoFollow = false;
      state.pinnedRunId = rid;
    }
    state.lastFocusSwitchMs = Date.now();
    const cached = state.runEventsCache.get(rid);
    if (cached && cached.length && cached[0].type === "run.started") {
      hydrateDisplayedRunFromEvents(rid, cached, { allowLiveEffects: false });
      renderTopbar();
      renderRouteCard();
    } else {
      // Show summary & active model immediately while fetching full history asynchronously
      const ar = state.activeRuns.find((r) => r.run_id === rid);
      if (ar) {
        state.runId = rid;
        state.running = ar.status === "running";
        state.source = ar.source || "chat";
        state.mode = ar.mode || "chat";
        state.protocol = ar.protocol || "";
        state.leader = ar.leader || "Antigravity";
        state.workspace = ar.workspace || "";
        state.dialogTitle = ar.dialog_title || "";
        state.brief = ar.brief || "";
        state.phase = ar.phase || "plan";
        state.startedLocalMs = ar.started_at ? Number(ar.started_at) * 1000 : Date.now();
        state.elapsedSec = Math.max(0, (Date.now() - state.startedLocalMs) / 1000);
        state.accts = [];
        state.steps = [];
        if (ar.model || (ar.node && ar.node !== "hub")) {
          upsertAcct(ar.node && ar.node !== "hub" ? ar.node : ar.model, {
            alias: ar.node || ar.model,
            model: ar.model || "",
            providerLabel: ar.provider_label || "",
            effort: ar.effort || "",
            state: ar.status === "running" ? "active" : ar.status === "error" ? "error" : "done",
            reason: ar.reason || ar.last_summary || "",
            reasonI18n: ar.reason_i18n || ar.last_i18n || null,
            summary: ar.last_summary || "",
            summaryI18n: ar.last_i18n || null,
          });
        }
        renderTopbar();
        renderRouteCard();
      }
    }
    if (bridge.loadRunHistory) {
      try {
        const res = await bridge.loadRunHistory(rid);
        const evs = (res && res.events) || [];
        if (evs.length) {
          state.runEventsCache.set(rid, evs.slice(-500));
          const maxSeq = evs.reduce((m, e) => Math.max(m, Number(e.seq || 0)), 0);
          recordLiveSeq(rid, maxSeq);
          if (state.selectionEpoch === epoch && state.viewMode === "live" && state.runId === rid) {
            hydrateDisplayedRunFromEvents(rid, evs, { allowLiveEffects: false });
            renderTopbar();
            renderRouteCard();
          }
        }
      } catch {}
    }
  }

  // ---- Event Ingestion & State Derivation ----
  function isIdleView() {
    if (state.viewMode === "replay") return false;
    if (state.running || getRunningSessions().length > 0) return false;
    if (state.idleForced) return true;
    return state.events.length === 0;
  }

  function lookupRosterDisplay(aliasOrId, fallbackModel = "") {
    const key = String(aliasOrId || "").toLowerCase();
    const roster = state.status.roster || [];
    const hit = roster.find(
      (r) =>
        String(r.id || "").toLowerCase() === key ||
        String(r.provider_id || "").toLowerCase() === key ||
        key.endsWith(`-${String(r.id || "").toLowerCase()}`)
    );
    if (hit) {
      return {
        displayName: hit.display_name || hit.model || aliasOrId,
        model: fallbackModel || hit.model || "",
        providerLabel: hit.provider_label || hit.provider_id || "",
      };
    }
    return { displayName: fallbackModel || aliasOrId || "Model", model: fallbackModel || "", providerLabel: "" };
  }

  function upsertAcct(key, patch) {
    const k = String(key || "").trim();
    if (!k || k === "hub") return null;
    let item = state.accts.find((a) => a.key === k);
    if (!item) {
      const info = lookupRosterDisplay(k, patch.model || "");
      item = {
        key: k,
        alias: patch.alias || k,
        displayName: patch.displayName || info.displayName,
        model: patch.model || info.model,
        providerLabel: patch.providerLabel || info.providerLabel,
        effort: patch.effort || "",
        state: patch.state || "standby",
        reason: patch.reason || "",
        durationMs: 0,
        summary: "",
        response: "",
        errorTag: "",
        hit: false,
      };
      state.accts.push(item);
    }
    const safePatch = { ...patch };
    for (const keepKey of ["model", "effort", "providerLabel", "displayName"]) {
      if (safePatch[keepKey] === "" && item[keepKey]) {
        delete safePatch[keepKey];
      }
    }
    Object.assign(item, safePatch);
    if (safePatch.model && !safePatch.displayName) {
      const info = lookupRosterDisplay(k, safePatch.model);
      item.displayName = info.displayName || safePatch.model;
    }
    return item;
  }

  function applyEvent(ev, { live = true, updateLiveCursor = true } = {}) {
    if (!ev || !ev.type) return;
    const seq = Number(ev.seq || 0);
    const runId = String(ev.run_id || "");
    if (live && updateLiveCursor && runId && seq > 0) {
      recordLiveSeq(runId, seq);
    }
    if (live && state.viewMode !== "live") {
      if (ev.type === "run.started") {
        state.pendingLiveNotice = true;
        renderTopbar();
      }
      return;
    }
    if (live && ev.type !== "run.started" && state.runId && runId === state.runId && seq > 0 && seq <= state.lastSeq) {
      return;
    }
    if (runId) state.runId = runId;
    if (seq > state.lastSeq) state.lastSeq = seq;

    const p = ev.payload || {};
    if (ev.type === "run.started") {
      state.idleForced = false;
      state.events = [ev];
      state.lastSeq = seq;
      state.running = true;
      state.phase = "plan";
      state.mode = String(p.mode || p.workflow || "consult");
      state.source = String(
        p.source || (state.mode === "chat" ? "chat" : state.mode === "gateway" ? "gateway" : "dual")
      );
      state.protocol = String(p.protocol || "");
      state.leader = String(p.leader || "Agent");
      state.workspace = String(p.workspace || "");
      state.dialogTitle = String(p.dialog_title || "");
      state.brief = String(p.brief || ev.summary || "");
      state.briefExpanded = false;
      state.elapsedSec = Number(ev.elapsed_sec || 0);
      state.startedLocalMs = Date.now() - state.elapsedSec * 1000;
      state.candidates = [];
      state.accts = [];
      state.steps = [];
      state.openSteps.clear();
      state.goalState = p.goal_state && typeof p.goal_state === "object" ? { ...p.goal_state } : null;
      state.goalDrawerOpen = false;
      state.routeWhy = "";
      state.routeDecisionTier = "";
      state.routePrefId = "";
      state.routeScopeKey = "";
      state.routeTaskClass = String(p.mode || "");
      state.routeOverrideOpen = false;
      state.routeWhyToast = "";
      if (Array.isArray(p.roster) && p.roster.length) state.status.roster = p.roster;
      if (typeof p.provider_count === "number") state.status.provider_count = p.provider_count;
      if (typeof p.model_count === "number") state.status.model_count = p.model_count;
      state.steps.push({
        id: `s-${seq}`,
        kind: "route",
        who: state.leader.toUpperCase(),
        text: ev.summary || state.brief,
        i18n: p.i18n || null,
        meta: fmtDuration(ev.elapsed_sec || 0),
        files: ev.files || [],
        response: "",
      });
      if (live) {
        pulseNode(agentNode);
        pulseNode(hubNode);
        requestAnimationFrame(() => spawnOrb(wireGeometry.agentToHub, { durationMs: 640, variant: "forward" }));
      }
      return;
    }

    state.events.push(ev);
    if (typeof ev.elapsed_sec === "number") state.elapsedSec = ev.elapsed_sec;
    if (ev.phase) state.phase = ev.phase;
    if (Array.isArray(p.roster) && p.roster.length) state.status.roster = p.roster;
    if (typeof p.provider_count === "number") state.status.provider_count = p.provider_count;
    if (typeof p.model_count === "number") state.status.model_count = p.model_count;

    if (p.goal_state && typeof p.goal_state === "object") {
      state.goalState = { ...(state.goalState || {}), ...p.goal_state };
      if (state.goalState.verify_state === "failed" || safeNum(state.goalState.dissent_count) > 0) {
        state.goalDrawerOpen = true;
      }
    }
    if (ev.type === "phase.route") {
      if (p.upgrade_source) state.source = String(p.upgrade_source);
      if (p.upgrade_mode) state.mode = String(p.upgrade_mode);
      if (p.workspace && !state.workspace) state.workspace = String(p.workspace);
      if (p.dialog_title && !state.dialogTitle) state.dialogTitle = String(p.dialog_title);
      if (p.route_why) state.routeWhy = String(p.route_why);
      if (p.decision_tier) state.routeDecisionTier = String(p.decision_tier);
      if (p.preference_id !== undefined) state.routePrefId = String(p.preference_id || "");
      if (p.scope_key) state.routeScopeKey = String(p.scope_key);
      if (p.task_class) state.routeTaskClass = String(p.task_class);
      const cands = Array.isArray(p.candidates) ? p.candidates : [];
      if (cands.length) {
        state.candidates = cands;
        cands.slice(0, 4).forEach((c, idx) => {
          upsertAcct(c.node || c.alias || c.provider_id || c.model, {
            alias: c.node || c.alias || c.provider_id,
            model: c.model || "",
            providerLabel: c.provider_label || c.provider_id || "",
            effort: c.effort || "",
            reason: c.reason || (idx === 0 ? L("#1 首选", "#1 Primary") : L(`候补 #${idx + 1}`, `Fallback #${idx + 1}`)),
            reasonI18n: c.reason_i18n || null,
            state: "standby",
          });
        });
        const top = cands[0];
        const topReason = localizeI18nObj(top.reason_i18n, top.reason || ev.summary || "");
        const topHead = `${top.provider_label || top.alias || top.provider_id}${top.model ? ` (${top.model}${top.effort ? ` · ${top.effort}` : ""})` : ""}`;
        state.steps.push({
          id: `s-${seq}`,
          kind: "route",
          whoKey: "rankReason",
          who: t("rankReason"),
          text: [topHead, topReason].filter(Boolean).join(" — "),
          i18n: p.i18n || null,
          meta: fmtDuration(ev.elapsed_sec || 0),
          files: ev.files || [],
          response: "",
        });
      } else if (ev.summary) {
        state.steps.push({
          id: `s-${seq}`,
          kind: "route",
          who: "ROUTER",
          text: ev.summary,
          i18n: p.i18n || null,
          meta: fmtDuration(ev.elapsed_sec || 0),
          files: ev.files || [],
          response: "",
        });
      }
      if (live) pulseNode(hubNode);
    } else if (ev.type === "phase.changed") {
      state.running = true;
      if (p.dialog_title && (p.title_is_official || !state.dialogTitle)) {
        state.dialogTitle = String(p.dialog_title);
        if (p.silent_title_sync || (p.title_is_official && ev.summary === "同步对话标题")) {
          return;
        }
      }
      if (p.silent_title_sync || p.heartbeat) return;
      if (ev.summary) {
        const isToolStep = Boolean(p.stage_key || (p.i18n && p.i18n.key === "chat.tool") || /第\s*\d+\s*步/.test(String(ev.summary)));
        state.steps.push({
          id: `s-${seq}`,
          kind: "route",
          who: isToolStep ? "TOOL" : String(ev.phase || "PHASE").toUpperCase(),
          text: ev.summary,
          i18n: p.i18n || null,
          stripModel: String(ev.model || ""),
          meta: fmtDuration(ev.elapsed_sec || 0),
          files: ev.files || [],
          response: "",
        });
      }
    } else if (ev.type === "worker.started") {
      state.running = true;
      const dec = p.decision || {};
      const modelVal = ev.model || dec.model || "";
      const effVal = ev.effort || dec.effort || "";
      const isSub = Boolean(p.is_subagent || String(ev.node || "").startsWith("subagent:"));
      const subRole = String(p.subagent_role || "").trim();
      if (!isSub) {
        // Mark any previously failed non-subagent worker in this run as genuinely rerouted now that a successor started!
        state.accts.forEach((prev) => {
          if (prev.key !== ev.node && prev.state === "error" && !prev.isSubagent) {
            prev.rerouted = true;
          }
        });
      }
      const acct = upsertAcct(ev.node, {
        alias: ev.node,
        model: modelVal,
        providerLabel: p.provider_label || "",
        effort: effVal,
        isSubagent: isSub,
        subagentRole: subRole,
        reason: p.reason || dec.reason || ev.summary || "",
        reasonI18n: p.reason_i18n || null,
        state: "active",
        summary: ev.summary || "",
        summaryI18n: p.i18n || null,
        errorTag: "",
        rerouted: false,
        hit: false,
      });
      const whoLabel = acct ? acct.displayName : ev.node;
      const metaParts = [modelVal && modelVal !== whoLabel ? modelVal : "", effVal].filter(Boolean);
      state.steps.push({
        id: `s-${seq}`,
        kind: "wait",
        who: whoLabel,
        text: ev.summary || dec.reason || "",
        i18n: p.i18n || (!ev.summary && !dec.reason ? { key: "chat.thinking" } : null),
        stripModel: whoLabel,
        meta: metaParts.join(" · "),
        files: ev.files || [],
        response: "",
        acctKey: ev.node,
      });
      if (live && acct) {
        requestAnimationFrame(() => {
          redrawWires();
          const pts = wireGeometry.hubToAccts.get(acct.key);
          if (pts) spawnOrb(pts, { durationMs: 880, variant: "forward" });
        });
      }
    } else if (ev.type === "worker.completed") {
      const dec = p.decision || {};
      const dur = Number(p.duration_ms || 0);
      const resp = String(p.response || "");
      const acct = upsertAcct(ev.node, {
        alias: ev.node,
        model: ev.model || dec.model || "",
        effort: ev.effort || dec.effort || "",
        ...(p.is_subagent ? { isSubagent: true } : {}),
        ...(p.subagent_role ? { subagentRole: String(p.subagent_role) } : {}),
        state: "done",
        durationMs: dur,
        summary: ev.summary || "",
        summaryI18n: p.i18n || null,
        response: resp,
        errorTag: "",
      });
      const whoLabel = acct ? acct.displayName : ev.node;
      const uObj = p.usage && typeof p.usage === "object" ? p.usage : null;
      const stepTokText =
        uObj && Number(uObj.total_tokens || 0) > 0
          ? `${uObj.estimated ? "~" : ""}${fmtTokens(uObj.total_tokens)} tok`
          : "";
      const waitIdx = [...state.steps].reverse().findIndex((s) => s.kind === "wait" && s.acctKey === ev.node);
      const stepObj = {
        id: `s-${seq}`,
        kind: "ok",
        who: whoLabel,
        text: ev.summary || "",
        i18n: p.i18n || (!ev.summary ? { key: "chat.done" } : null),
        stripModel: whoLabel,
        meta:
          [fmtMs(dur), ev.effort || dec.effort, stepTokText].filter(Boolean).join(" · ") ||
          fmtDuration(ev.elapsed_sec || 0),
        files: ev.files || [],
        response: resp === ev.summary ? "" : resp,
        acctKey: ev.node,
      };
      if (waitIdx !== -1) {
        state.steps[state.steps.length - 1 - waitIdx] = stepObj;
      } else {
        state.steps.push(stepObj);
      }
      if (live && acct) {
        requestAnimationFrame(() => {
          redrawWires();
          const pts = wireGeometry.hubToAccts.get(acct.key);
          if (pts) spawnOrb(pts, { durationMs: 820, variant: "back", reverse: true });
        });
      }
    } else if (ev.type === "worker.failed") {
      const isRerouteHint = Boolean(p.rerouted || /自动改道|已改道|准备改道|rerout/i.test(String(ev.summary || "")));
      const acct = upsertAcct(ev.node, {
        alias: ev.node,
        model: ev.model || "",
        state: "error",
        summary: ev.summary || "",
        summaryI18n: p.i18n || null,
        errorTag: String(p.error_tag || ""),
        rerouted: isRerouteHint,
        hit: live,
      });
      state.steps.push({
        id: `s-${seq}`,
        kind: "bad",
        who: acct ? acct.displayName : ev.node,
        text: ev.summary || "节点失败，已改道下一候选",
        i18n: p.i18n || null,
        meta: fmtDuration(ev.elapsed_sec || 0),
        files: ev.files || [],
        response: "",
        acctKey: ev.node,
      });
      if (live && acct) {
        requestAnimationFrame(() => {
          redrawWires();
          const pts = wireGeometry.hubToAccts.get(acct.key);
          if (pts) spawnOrb(pts, { durationMs: 680, variant: "error", reverse: true });
        });
      }
    } else if (ev.type === "run.completed") {
      state.running = false;
      state.phase = "verify";
      state.accts.forEach((a) => {
        if (a.state === "active") a.state = "done";
      });
      state.steps.push({
        id: `s-${seq}`,
        kind: "ok",
        who: "Dual AI",
        text: ev.summary || "",
        i18n: p.i18n || (!ev.summary ? { key: "chat.done" } : null),
        meta: fmtDuration(ev.elapsed_sec || 0),
        files: ev.files || [],
        response: "",
      });
      if (live) {
        requestAnimationFrame(() => spawnOrb(wireGeometry.agentToHub, { durationMs: 760, variant: "back", reverse: true }));
        if (state.view === "settings") scheduleMemoryStatsRefresh();
      }
    } else if (ev.type === "run.error") {
      state.running = false;
      state.phase = "verify";
      const hasExplicitErrorNode = state.accts.some((a) => a.state === "error");
      state.accts.forEach((a) => {
        if (a.state === "active") {
          // Never paint innocent subagents or already-handled sibling nodes as "Rerouted"!
          if (a.isSubagent || hasExplicitErrorNode) {
            a.state = "done";
          } else {
            a.state = "error";
            a.rerouted = false;
          }
        }
      });
      if (live && state.view === "settings") scheduleMemoryStatsRefresh();
      state.steps.push({
        id: `s-${seq}`,
        kind: "bad",
        who: "Dual AI",
        text: ev.summary || "",
        i18n: p.i18n || null,
        meta: fmtDuration(ev.elapsed_sec || 0),
        files: ev.files || [],
        response: "",
      });
      if (canRunStageEffects(live)) {
        requestAnimationFrame(() => spawnOrb(wireGeometry.agentToHub, { durationMs: 760, variant: "error", reverse: true }));
      }
    }
  }

  // ---- Renderers ----
  function renderTopbar() {
    topTitle.textContent = t("route");
    topTitle.title = L("回到路由视图", "Back to Routing");
    const tightQuota = deriveMostConstrainedQuota(state.status && state.status.remaining_percent);
    if (tightQuota && (tightQuota.level === "warn" || tightQuota.level === "critical")) {
      topbarQuotaBtn.textContent = `${tightQuota.familyLabel} ${tightQuota.windowLabel} ${tightQuota.pct}%`;
      topbarQuotaBtn.title = L(
        `当前最紧约束配额：${tightQuota.familyLabel} (${tightQuota.windowLabel}) 剩余 ${tightQuota.pct}% · 点击查看用量`,
        `Tightest quota window: ${tightQuota.familyLabel} (${tightQuota.windowLabel}) ${tightQuota.pct}% left · Click for usage`
      );
      topbarQuotaBtn.classList.remove("hidden");
      topbarQuotaBtn.classList.toggle("is-critical", tightQuota.level === "critical");
    } else {
      topbarQuotaBtn.classList.add("hidden");
      topbarQuotaBtn.classList.remove("is-critical");
    }
    const ident = state.identitySummary || {};
    const actProf = ident.active_profile || { id: "local-default", name: L("个人", "Personal"), color: "#0A84FF" };
    const allProfs = Array.isArray(ident.profiles) && ident.profiles.length ? ident.profiles : [actProf];
    const activeKeysN = safeNum(ident.active_key_count);
    profPillDot.style.background = actProf.color || "var(--accent)";
    profPillLabel.textContent = activeKeysN > 0 ? `${actProf.name} · ${activeKeysN}K` : String(actProf.name || L("个人", "Personal"));
    profPillBtn.title = L("切换当前工作档案（仅影响新任务）", "Switch active profile (applies to new runs)");
    profPillBtn.setAttribute("aria-expanded", state.profileMenuOpen ? "true" : "false");
    profPopover.classList.toggle("hidden", !state.profileMenuOpen);
    if (state.profileMenuOpen) {
      profPopover.textContent = "";
      allProfs.forEach((p) => {
        const isAct = p.id === actProf.id;
        profPopover.appendChild(
          el(
            "button",
            {
              class: "prof-pop-row" + (isAct ? " active" : ""),
              type: "button",
              role: "menuitem",
              onClick: async () => {
                state.profileMenuOpen = false;
                renderTopbar();
                if (!isAct) await triggerIdentityAction({ action: "profile_use", profile_id: p.id });
              },
            },
            [
              el("span", { text: `${isAct ? "✓ " : ""}${p.name}` }),
              el("span", { class: "evo-lesson-meta", text: p.routing_policy || "balanced" }),
            ]
          )
        );
      });
      profPopover.appendChild(el("div", { class: "prof-pop-div" }));
      profPopover.appendChild(
        el("button", {
          class: "prof-pop-row",
          type: "button",
          role: "menuitem",
          text: L("管理用户档案与密钥 ›", "Manage Profiles & Keys ›"),
          onClick: () => {
            state.profileMenuOpen = false;
            renderTopbar();
            toggleSettings(true, { scrollToIdentity: true });
          },
        })
      );
    }
    const themeLabel = L("切换外观主题", "Toggle appearance theme");
    const pinLabel = L("置顶窗口", "Always on top");
    const nextScreenLabel = L("切换显示器", "Move to next monitor");
    const pillLabel = L("折叠为迷你玻璃胶囊", "Collapse to mini glass capsule");
    const hideLabel = L("隐藏到托盘", "Hide to tray");
    themeBtn.title = themeLabel;
    themeBtn.setAttribute("aria-label", themeLabel);
    pinBtn.title = pinLabel;
    pinBtn.setAttribute("aria-label", pinLabel);
    pinBtn.setAttribute("aria-pressed", state.pinned ? "true" : "false");
    nextScreenBtn.title = nextScreenLabel;
    nextScreenBtn.setAttribute("aria-label", nextScreenLabel);
    pillBtn.title = pillLabel;
    pillBtn.setAttribute("aria-label", pillLabel);
    hideBtn.title = hideLabel;
    hideBtn.setAttribute("aria-label", hideLabel);
    cliGuideTitle.textContent = L("尚未检测到本机 dual-ai CLI 引擎", "Local dual-ai CLI engine not detected");
    cliGuideSub.textContent = L(
      "桌面端负责实时可视化；在终端运行下方命令安装零依赖 Python 引擎并挂载 IDE 插件，完成后点击「重新检测」即可开始使用：",
      "The desktop app visualizes live routing. Run the command below in a terminal to install the zero-dependency Python engine & IDE plugin, then click Re-check:"
    );
    if (!state.cliCopied) cliGuideCopyBtn.textContent = L("复制安装命令", "Copy Install Command");
    if (!cliGuideRetryBtn.disabled) cliGuideRetryBtn.textContent = L("重新检测", "Re-check");
    const runningSessions = getRunningSessions();
    const anyRunning = state.running || (state.viewMode === "live" && runningSessions.length > 0);
    const isErr = !anyRunning && state.events.some((e) => e.type === "run.error");
    liveDot.className =
      "rt-livedot" +
      (state.viewMode === "replay"
        ? " replay"
        : anyRunning
          ? " pulsing"
          : isErr && !isIdleView()
            ? " error"
            : "");
    topSub.textContent =
      state.viewMode === "replay"
        ? t("replaySub")
        : runningSessions.length >= 2 && state.viewMode === "live"
          ? L(`实时 · ${runningSessions.length} 个会话并发运行中`, `live · ${runningSessions.length} concurrent sessions active`)
          : anyRunning
            ? t("liveRunningSub")
            : t("liveSub");
    connPill.textContent = t("connReconnecting");
    connPill.classList.toggle("show", !state.connectionOk);
    returnLiveBtn.textContent = state.pendingLiveNotice
      ? `● ${t("backToLive")} (${L("新请求", "New")})`
      : `‹ ${t("backToLive")}`;
    returnLiveBtn.classList.toggle("show", state.viewMode === "replay");
    const updInfo = state.updateInfo || {};
    const updComp = updInfo.components || {};
    const showDeskUpdPill = Boolean(isDesktop && updComp.desktop_update_available && updInfo.latest_version);
    topbarUpdBtn.classList.toggle("show", showDeskUpdPill);
    if (showDeskUpdPill) {
      topbarUpdBtn.textContent = `↑ v${updInfo.latest_version}`;
      topbarUpdBtn.title = L(
        `发现新版桌面端 v${updInfo.latest_version}，点击一键自升级`,
        `Desktop v${updInfo.latest_version} available — click to self-upgrade`
      );
    }
    settingsBtn.textContent = state.view === "settings" ? `‹ ${t("backToRoute")}` : `${t("settings")} ›`;
    applyTheme();
  }

  function renderCapsule() {
    const runningSessions = getRunningSessions();
    const anyRunning = state.running || runningSessions.length > 0;
    const isErr = !anyRunning && state.events.some((e) => e.type === "run.error");
    capsuleBar.classList.toggle("is-running", anyRunning);
    capsuleBar.classList.toggle("is-err", isErr);

    const activeAccts = state.accts.filter((a) => a.state === "active");
    const displayAccts = activeAccts.length
      ? activeAccts
      : anyRunning && state.accts.length
        ? [state.accts[0]]
        : [];
    const famList = displayAccts.slice(0, 3).map((a) => inferModelFamily(a.key, a.model, a.displayName));
    if (anyRunning && famList.length === 0) {
      const arMeta = runningSessions[0];
      famList.push(arMeta ? inferModelFamily(arMeta.node, arMeta.model, arMeta.leader) : "default");
    }
    const leadFamCls = familyClass(famList[0] || "default");
    capsuleBar.classList.toggle("fam-gemini", leadFamCls === "fam-gemini");
    capsuleBar.classList.toggle("fam-claude", leadFamCls === "fam-claude");
    capsuleBar.classList.toggle("fam-codex", leadFamCls === "fam-codex");
    capsuleBar.classList.toggle("fam-default", leadFamCls === "fam-default");

    // Left: Brand mini-emblem when idle, Jewel Constellation Orbs when running (in-place update, zero animation reset!)
    capsuleBrand.classList.toggle("hidden", anyRunning);
    capsuleBrandDot.classList.toggle("is-err", isErr);
    capsuleOrbs.classList.toggle("hidden", !anyRunning);
    capsuleOrbs.classList.toggle("is-single", famList.length <= 1);
    for (let i = 0; i < capsuleOrbSlots.length; i++) {
      const slot = capsuleOrbSlots[i];
      if (anyRunning && i < famList.length) {
        const cls = `capsule-orb ${familyClass(famList[i])}`;
        if (slot.className !== cls) slot.className = cls;
      } else if (!slot.classList.contains("hidden")) {
        slot.className = "capsule-orb hidden";
      }
    }

    // Center: 2-line Dynamic Island Title + Phase/Context Subtitle
    let nextTitle = "Dual AI Swarm";
    let nextSub = "";
    if (runningSessions.length >= 2) {
      nextTitle = `${runningSessions.length} ${t("multiLive")}`;
      const curLead = displayAccts[0] ? displayAccts[0].displayName : state.leader || "Swarm";
      nextSub = `${curLead} · ${L("多路调度中", "Multi-routing")}`;
    } else if (anyRunning) {
      if (activeAccts.length >= 2) {
        nextTitle = L(`${activeAccts.length} 模型并行协作`, `${activeAccts.length} Models Active`);
        const famNames = Array.from(
          new Set(
            activeAccts.map((a) => {
              const f = inferModelFamily(a.key, a.model, a.displayName);
              return f === "gemini" ? "Gemini" : f === "claude" ? "Claude" : f === "codex" ? "Codex" : a.displayName;
            })
          )
        );
        const phaseWord =
          state.mode === "debate"
            ? L("盲评", "Debate")
            : state.phase === "verify"
              ? L("核验", "Verify")
              : L("协同", "Swarm");
        nextSub = [phaseWord, famNames.join(" · ")].filter(Boolean).join(" · ");
      } else {
        const primary = displayAccts[0];
        nextTitle = primary ? primary.displayName : t("hubWorking");
        nextSub =
          state.source === "chat"
            ? L("日常对话同步中", "Live chat sync")
            : state.source === "gateway"
              ? L("三协议网关代理中", "Gateway proxying")
              : state.phase === "route"
                ? L("智能选型路由中", "Smart routing")
                : state.phase === "review"
                  ? L("深度审查与复核中", "Deep reviewing")
                  : state.phase === "verify"
                    ? L("验证与收尾中", "Verifying")
                    : L("推理思考中", "Thinking");
      }
    } else if (isErr) {
      nextTitle = L("上次协作存在异常", "Last Run Had Error");
      nextSub = L("点击展开查看详情", "Click to inspect");
    } else {
      nextTitle = "Dual AI Swarm";
      const gwOk = Boolean(state.runtime && state.runtime.gateway && state.runtime.gateway.running);
      const reqs = state.metrics.requests || 0;
      nextSub = gwOk
        ? reqs > 0
          ? L(`网关在线 · ${reqs} 请求`, `Gateway Live · ${reqs} reqs`)
          : L("网关在线 · 随时待命", "Gateway Live · Standby")
        : reqs > 0
          ? L(`就绪 · 已处理 ${reqs} 请求`, `Ready · ${reqs} reqs`)
          : L("就绪待命 · 点击展开", "Standby · Click to expand");
    }
    if (capsuleTitle.textContent !== nextTitle) capsuleTitle.textContent = nextTitle;
    if (capsuleSub.textContent !== nextSub) capsuleSub.textContent = nextSub;

    // Right: Dynamic Island Equalizer Wave + Tabular Timer
    capsuleEq.classList.toggle("hidden", !anyRunning);
    const nextMeta = anyRunning ? fmtDuration(state.elapsedSec) : isErr ? "!" : L("待命", "Idle");
    if (capsuleMeta.textContent !== nextMeta) capsuleMeta.textContent = nextMeta;
  }

  function renderRouteCard() {
    const runningSessions = getRunningSessions();
    const multiLive = state.viewMode === "live" && runningSessions.length >= 2;
    const anyRunning = state.running || (state.viewMode === "live" && runningSessions.length > 0);
    const idle = isIdleView();
    const cardRunning = !idle && (state.runId ? Boolean(state.running) : anyRunning);
    const isErr = !cardRunning && state.events.some((e) => e.type === "run.error");
    const isDone = !cardRunning && !idle && !isErr;

    // Multi-Session Concurrent Dialog Strip (Workspace · Dialog Title pills — keyed DOM diff, NEVER jumps!)
    sessionsBar.classList.toggle("show", multiLive);
    rtCard.classList.toggle("has-multi", multiLive);
    acctsList.classList.remove("is-multi");
    if (multiLive) {
      sessionsBadge.textContent = `${runningSessions.length} ${t("multiLive")}`;
      const nowSec = Date.now() / 1000;
      const visibleSessions = runningSessions.slice(0, 8);
      const existingById = new Map();
      Array.from(sessionsList.children).forEach((node) => {
        if (node && node.dataset && node.dataset.runId) {
          existingById.set(node.dataset.runId, node);
        }
      });
      const keepIds = new Set();
      visibleSessions.forEach((r, idx) => {
        keepIds.add(r.run_id);
        const isCurrent = r.run_id === state.runId;
        const secElapsed = r.started_at ? Math.max(0, nowSec - Number(r.started_at)) : 0;
        const parts = sessionDisplayParts(r, visibleSessions);
        const tooltipLines = [
          parts.full,
          r.workspace_path ? r.workspace_path : "",
          r.model ? `${L("模型", "Model")}: ${r.model}${r.effort ? ` (${r.effort})` : ""}` : "",
          r.brief ? r.brief.slice(0, 120) : "",
          r.conversation_id ? `#${String(r.conversation_id).slice(0, 8)}` : r.run_id,
        ].filter(Boolean);
        const nextCls = "session-pill" + (isCurrent ? " active" : "") + (parts.isSub ? " is-sub" : "");
        const nextTip = tooltipLines.join("\n");
        const nextTime = fmtDuration(secElapsed);

        let pill = existingById.get(r.run_id);
        if (!pill) {
          const wsEl = el("span", { class: "session-pill-ws" });
          const sepEl = el("span", { class: "session-pill-sep", text: "·" });
          const lblEl = el("span", { class: "session-pill-label" });
          const timeEl = el("span", { class: "session-pill-time tabular" });
          pill = el(
            "button",
            {
              class: nextCls,
              type: "button",
              dataset: { runId: r.run_id },
              title: nextTip,
              onClick: () => selectSession(r.run_id, { pin: true }),
            },
            [el("span", { class: "session-pill-dot" }), wsEl, sepEl, lblEl, timeEl]
          );
          pill._wsEl = wsEl;
          pill._sepEl = sepEl;
          pill._lblEl = lblEl;
          pill._timeEl = timeEl;
        }
        if (pill.className !== nextCls) pill.className = nextCls;
        if (pill.title !== nextTip) pill.title = nextTip;
        if (pill._wsEl) {
          pill._wsEl.textContent = parts.ws || "";
          pill._wsEl.style.display = parts.ws ? "" : "none";
        }
        if (pill._sepEl) {
          pill._sepEl.style.display = parts.ws && parts.title ? "" : "none";
        }
        if (pill._lblEl) {
          pill._lblEl.textContent = parts.title || "";
          pill._lblEl.style.display = parts.title ? "" : "none";
        }
        if (pill._timeEl && pill._timeEl.textContent !== nextTime) {
          pill._timeEl.textContent = nextTime;
        }
        const curAtIdx = sessionsList.children[idx];
        if (curAtIdx !== pill) {
          sessionsList.insertBefore(pill, curAtIdx || null);
        }
      });
      Array.from(sessionsList.children).forEach((node) => {
        if (!node.dataset || !keepIds.has(node.dataset.runId)) {
          node.remove();
        }
      });
      if (
        state.runId &&
        state.runId !== state.lastScrolledSessionId &&
        Date.now() - state.lastSessionsUserScrollMs > 3000
      ) {
        state.lastScrolledSessionId = state.runId;
        requestAnimationFrame(() => {
          const activePill = sessionsList.querySelector(".session-pill.active");
          if (activePill && typeof activePill.scrollIntoView === "function") {
            activePill.scrollIntoView({ block: "nearest", inline: "nearest" });
          }
        });
      }
      sessionsAutoBtn.className = "session-auto-btn" + (state.autoFollow ? " on" : "");
      sessionsAutoBtn.textContent = state.autoFollow
        ? `⚡ ${t("autoFollow")}`
        : `📌 ${L("已锁定", "Locked")}`;
      sessionsAutoBtn.title = state.autoFollow
        ? L("实时自动切换最新活跃对话（悬停时暂停切换）", "Auto-following active dialogs (pauses on hover)")
        : L("当前已锁定该工程对话框，点击恢复自动跟随", "Dialog locked — click to resume auto-follow");
    } else {
      state.lastScrolledSessionId = "";
    }

    // Card Heading
    if (idle) {
      rtTitle.textContent = t("waitingTitle");
      rtSub.className = "rt-sub";
      rtSub.textContent = t("waitingSub");
      rtSubToggle.className = "rt-sub-toggle hidden";
      rtSourceBadge.className = "src-badge rt-source-badge";
      rtPhaseBadge.className = "rt-phase-badge";
      rtTimer.classList.remove("show");
      clearBtn.style.display = "none";
    } else {
      const isChat = state.source === "chat";
      const isGw = state.source === "gateway";
      rtTitle.textContent = cardRunning
        ? isChat
          ? t("titleChatRun")
          : isGw
            ? t("titleGwRun")
            : state.mode === "debate"
              ? t("titleDebate")
              : state.phase === "plan"
                ? t("titlePlan")
                : state.phase === "route"
                  ? t("titleRoute")
                  : state.phase === "verify"
                    ? t("titleVerify")
                    : t("titleReview")
        : isErr
          ? t("titleError")
          : isChat
            ? t("titleChatDone")
            : isGw
              ? t("titleGwDone")
              : t("titleDone");
      const srcCls = isChat ? "chat" : isGw ? "gateway" : "dual";
      const srcText = isChat
        ? t("srcChat")
        : isGw
          ? `${t("srcGateway")}${state.protocol ? ` · ${state.protocol.toUpperCase()}` : ""}`
          : t("srcDual");
      rtSourceBadge.className = `src-badge rt-source-badge show ${srcCls}`;
      rtSourceBadge.textContent = srcText;
      const rawBrief = String(state.brief || "").trim();
      const compactBrief = rawBrief.replace(/\s+/g, " ");
      const isLongBrief = rawBrief.length > 96 || rawBrief.includes("\n");
      rtSub.className = "rt-sub" + (state.briefExpanded && isLongBrief ? " expanded" : "");
      rtSub.textContent = state.briefExpanded && isLongBrief ? rawBrief : compactBrief || t("waitingSub");
      rtSubToggle.className = "rt-sub-toggle" + (isLongBrief ? "" : " hidden");
      rtSubToggle.textContent = state.briefExpanded ? `⌃ ${t("collapseBrief")}` : `${t("expandBrief")} ›`;
      rtPhaseBadge.className = "rt-phase-badge show" + (isDone ? " done" : isErr ? " error" : "");
      rtPhaseBadge.textContent = cardRunning
        ? String(state.phase || "live").toUpperCase()
        : isErr
          ? "ERROR"
          : "DONE";
      rtTimer.textContent = fmtDuration(state.elapsedSec);
      rtTimer.classList.add("show");
      clearBtn.textContent = t("clearToIdle");
      clearBtn.style.display = cardRunning ? "none" : "inline-flex";
    }

    expandBtn.textContent = state.expanded ? `⌃ ${t("collapse")}` : `↕ ${t("expand")}`;

    // Goal Convergence Strip (only visible when a Goal closed-loop run is active/replayed)
    const gs = !idle && state.goalState ? state.goalState : null;
    goalStripWrap.textContent = "";
    goalStripWrap.classList.toggle("hidden", !gs);
    if (gs) {
      const crits = Array.isArray(gs.criteria) ? gs.criteria : [];
      const verifiedCritCount = crits.filter((c) => String(c.state || "").toLowerCase() === "verified").length;
      const vState = String(gs.verify_state || "unverified").toLowerCase();
      const vLabels = {
        verified: crits.length > 0
          ? L(`✓ 已实测 ${verifiedCritCount}/${crits.length}`, `✓ VERIFIED ${verifiedCritCount}/${crits.length}`)
          : L("✓ 已实测", "✓ VERIFIED"),
        partial: crits.length > 0
          ? L(`◐ 部分实测 ${verifiedCritCount}/${crits.length}`, `◐ PARTIAL ${verifiedCritCount}/${crits.length}`)
          : L("◐ 部分实测", "◐ PARTIAL"),
        attested: L("◌ 外部声明", "◌ ATTESTED"),
        stale: L("↻ 证据过期", "↻ STALE"),
        failed: L("! 实测失败", "! FAILED"),
        unverified: L("◌ 仅合议·未实测", "◌ UNVERIFIED"),
      };
      const bObj = gs.budget || {};
      const remPct = typeof bObj.remaining_pct === "number" ? Math.round(bObj.remaining_pct) : null;
      const roundTxt = gs.round ? `R${gs.round}/${gs.max_rounds || 2}` : "";
      const dissentCnt = safeNum(gs.dissent_count);
      const headRow = el(
        "div",
        {
          class: "goal-strip-head",
          role: "button",
          tabindex: "0",
          onClick: () => {
            state.goalDrawerOpen = !state.goalDrawerOpen;
            renderRouteCard();
          },
          onKeydown: (e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              state.goalDrawerOpen = !state.goalDrawerOpen;
              renderRouteCard();
            }
          },
        },
        [
          el("div", { class: "goal-strip-left" }, [
            el("span", {
              class: "goal-lvl-chip",
              text: `${gs.capability_level || "L2"}${gs.capability_label ? ` · ${gs.capability_label}` : ""}`,
            }),
            el("span", {
              class: "verify-chip",
              dataset: { v: vState },
              text: vLabels[vState] || vLabels.unverified,
            }),
          ]),
          el("div", { class: "goal-strip-right tabular" }, [
            roundTxt ? el("span", { text: roundTxt }) : null,
            dissentCnt > 0 ? el("span", { text: L(`分歧 ${dissentCnt}`, `Dissent ${dissentCnt}`) }) : null,
            remPct !== null ? el("span", { text: L(`余 ${remPct}%`, `${remPct}% left`) }) : null,
            el("span", { text: state.goalDrawerOpen ? "⌃" : "⌄" }),
          ]),
        ]
      );
      goalStripWrap.appendChild(headRow);
      if (crits.length) {
        goalStripWrap.appendChild(
          el(
            "div",
            { class: "goal-seg-bar" },
            crits.map((c) => {
              const cs = String(c.state || "unverified").toLowerCase();
              return el("span", {
                class: "goal-seg",
                dataset: { s: cs },
                title: `${c.id} (${c.severity || "P0"}): ${c.desc || ""} [${cs.toUpperCase()}]`,
              });
            })
          )
        );
      }
      if (state.goalDrawerOpen) {
        const drawer = el("div", { class: "goal-drawer" });
        crits.forEach((c) => {
          const cs = String(c.state || "unverified").toLowerCase();
          const ico = cs === "verified" ? "✓" : cs === "failed" ? "!" : cs === "stale" ? "↻" : "◌";
          drawer.appendChild(
            el("div", { class: "goal-crit-row" }, [
              el("span", { class: "goal-crit-id tabular", text: `${ico} ${c.id}` }),
              el("span", { class: "goal-crit-desc", text: c.desc || "" }),
            ])
          );
        });
        if (vState !== "verified") {
          drawer.appendChild(
            el("div", { class: "goal-dissent-box" }, [
              el("strong", { text: L("透明披露：", "Disclosure:") }),
              el("span", {
                text: L(
                  "当前结论尚未通过本地终端 HOST_EXEC 实测验证；请在宿主终端执行 dual-ai goal verify 完成实测闭环。",
                  "Not yet verified by trusted local HOST_EXEC; run `dual-ai goal verify` locally to close the loop."
                ),
              }),
            ])
          );
        }
        if (Array.isArray(gs.dissents) && gs.dissents.length) {
          drawer.appendChild(
            el("div", { class: "goal-dissent-box" }, [
              el("strong", { text: L("保留分歧：", "Preserved Dissent:") }),
              el("span", { text: gs.dissents.join(" · ") }),
            ])
          );
        }
        goalStripWrap.appendChild(drawer);
      }
    }

    // Single-line Transparent Routing Rationale (`route_why`) + Quick Override / Ignore bar
    routeWhyWrap.textContent = "";
    const showWhy = !idle && Boolean(state.routeWhy || state.routeWhyToast);
    routeWhyWrap.classList.toggle("hidden", !showWhy);
    if (showWhy) {
      const mainText = state.routeWhyToast || state.routeWhy;
      const whyActions = [
        el("button", {
          class: "route-why-btn",
          type: "button",
          text: state.routeOverrideOpen ? L("收起", "Close") : L("改选", "Switch"),
          onClick: () => {
            state.routeOverrideOpen = !state.routeOverrideOpen;
            renderRouteCard();
          },
        }),
        el("button", {
          class: "route-why-btn",
          type: "button",
          text: L("本次忽略", "Ignore once"),
          onClick: async () => {
            const firstAlias = (state.candidates[0] && (state.candidates[0].alias || state.candidates[0].model)) || "";
            state.routeOverrideOpen = false;
            state.routeWhyToast = L("已记录本次忽略信号（不影响能力实测分）", "Recorded ignore signal (capability score untouched)");
            renderRouteCard();
            if (bridge.memoryAction && firstAlias) {
              try {
                await bridge.memoryAction({
                  action: "record_ignore",
                  model: firstAlias,
                  task_class: state.routeTaskClass || state.mode || "auto",
                  scope_key: state.routeScopeKey || "",
                });
              } catch (_) {}
            }
          },
        }),
      ];
      routeWhyWrap.appendChild(
        el("div", { class: "route-why-text" }, [
          el("span", { text: mainText }),
        ])
      );
      routeWhyWrap.appendChild(el("div", { class: "route-why-actions" }, whyActions));
      if (state.routeOverrideOpen) {
        const opts = (state.candidates.length ? state.candidates.slice(0, 4).map((c) => c.alias || c.model) : ["codex", "opus", "carbon", "neon"]).filter(Boolean);
        const uniqueOpts = Array.from(new Set(opts));
        routeWhyWrap.appendChild(
          el(
            "div",
            { class: "route-why-picker" },
            uniqueOpts.map((aliasKey) =>
              el("button", {
                class: "route-why-pill",
                type: "button",
                text: aliasKey,
                onClick: async () => {
                  state.routeOverrideOpen = false;
                  state.routeWhyToast = L(`已记录偏好改选：${aliasKey}（跨 3 天复现后进收件箱）`, `Logged override: ${aliasKey} (inbox after ≥3 days)`);
                  renderRouteCard();
                  if (bridge.memoryAction) {
                    try {
                      const r = await bridge.memoryAction({
                        action: "record_override",
                        model: aliasKey,
                        task_class: state.routeTaskClass || state.mode || "auto",
                        scope_key: state.routeScopeKey || "",
                      });
                      if (r && r.evolution) state.evolutionStats = r.evolution;
                    } catch (_) {}
                  }
                },
              })
            )
          )
        );
      }
    }

    // Stage Topology
    stageEl.className = "rt-stage " + (idle ? "is-idle" : "is-active");
    const activeRunMeta = state.activeRuns.find((r) => r.run_id === state.runId) || null;
    const curWs = state.workspace || (activeRunMeta && activeRunMeta.workspace) || "";
    const curDialogTitle =
      state.dialogTitle ||
      (activeRunMeta && activeRunMeta.dialog_title) ||
      cleanBriefToTitle(state.brief, curWs);
    agentNameEl.textContent = idle ? t("yourAgent") : state.leader || t("yourAgent");
    agentMetaEl.textContent = idle
      ? ""
      : curWs
        ? [curWs, curDialogTitle].filter(Boolean).join(" · ")
        : state.source === "gateway" && state.protocol
          ? `/${state.protocol}`
          : curDialogTitle || (state.mode ? `/${state.mode}` : "");
    hubNameEl.textContent = t("hubName");
    const pCnt = state.status.provider_count || (state.status.providers || []).filter((p) => p.available).length || 0;
    const mCnt = state.status.model_count || 0;
    const gwInfo = (state.runtime && state.runtime.gateway) || {};
    if (gwInfo.running && gwInfo.addr) {
      hubAddrEl.className = "rt-hub-addr tabular gw-live";
      hubAddrEl.textContent = gwInfo.addr;
      hubAddrEl.title = L(
        "本地三协议网关在线：OpenAI /v1 · Gemini /v1beta · Anthropic /v1/messages（点击配置）",
        "Local tri-protocol gateway online: OpenAI /v1 · Gemini /v1beta · Anthropic /v1/messages (click to configure)"
      );
    } else {
      hubAddrEl.className = "rt-hub-addr tabular";
      hubAddrEl.title = "";
      const fallbackSub = isDesktop
        ? L("桌面中枢 · 本机监听", "Desktop Hub · Local Watch")
        : bridge.platform === "mcp"
          ? L("MCP · 实时调度", "MCP · Live Router")
          : bridge.hubSubtitle || L("MCP · 本机调度", "MCP · Local Router");
      hubAddrEl.textContent =
        pCnt > 0 || mCnt > 0
          ? L(`${pCnt} 渠道 · ${mCnt} 模型`, `${pCnt} providers · ${mCnt} models`)
          : fallbackSub;
    }
    hubNode.classList.toggle("running", cardRunning);
    if (idle) {
      hubPillEl.className = "rt-hub-pill";
      hubPillWaveEl.classList.add("hidden");
    } else {
      hubPillEl.className = "rt-hub-pill show";
      const pillLabel = cardRunning
        ? state.source === "chat"
          ? L("对话同步中", "Syncing")
          : state.source === "gateway"
            ? L("网关代理中", "Proxying")
            : state.phase === "route"
              ? t("hubRouting")
              : t("hubWorking")
        : isErr
          ? t("hubError")
          : t("hubDone");
      if (hubPillTxtEl.textContent !== pillLabel) hubPillTxtEl.textContent = pillLabel;
      hubPillWaveEl.classList.toggle("hidden", !cardRunning);
    }

    // Right Column: Incremental DOM reuse by stable account key so active CSS animations NEVER reset!
    if (idle) {
      if (acctNodeMap.size > 0 || acctsList.childElementCount > 0) {
        acctNodeMap.clear();
        acctsList.textContent = "";
      }
    } else {
      const arFallback = activeRunMeta;
      const list = state.accts.length
        ? state.accts
        : arFallback && (arFallback.model || (arFallback.node && arFallback.node !== "hub"))
          ? [
              {
                key: arFallback.node && arFallback.node !== "hub" ? arFallback.node : arFallback.model,
                displayName:
                  arFallback.model ||
                  lookupRosterDisplay(arFallback.node || "", "").displayName ||
                  arFallback.leader ||
                  "Model",
                model: arFallback.model || "",
                effort: arFallback.effort || "",
                state: arFallback.status === "running" ? "active" : arFallback.status === "error" ? "error" : "done",
                reason: arFallback.reason || arFallback.last_summary || "",
                reasonI18n: arFallback.reason_i18n || arFallback.last_i18n || null,
                summary: arFallback.last_summary || "",
                summaryI18n: arFallback.last_i18n || null,
                durationMs: 0,
                errorTag: "",
                hit: false,
              },
            ]
          : [
              {
                key: "hub-plan",
                displayName: state.leader || "Antigravity",
                model: state.phase,
                effort: "",
                state: state.running ? "active" : isErr ? "error" : "done",
                reason: state.steps[state.steps.length - 1]?.text || "",
                durationMs: 0,
                errorTag: "",
                hit: false,
              },
            ];
      const stateOrder = { active: 0, error: 1, done: 2, standby: 3 };
      const sortedList = [...list].sort((a, b) => (stateOrder[a.state] ?? 9) - (stateOrder[b.state] ?? 9));
      const seenKeys = new Set();

      sortedList.forEach((a, idx) => {
        const key = String(a.key || `acct-${idx}`);
        seenKeys.add(key);
        const fam = inferModelFamily(a.key, a.model, a.displayName);
        const famCls = familyClass(fam);
        const expandableStep = [...state.steps]
          .reverse()
          .find((s) => s.acctKey === a.key && (s.response || (s.files && s.files.length)));
        const hasExpandable = Boolean(expandableStep);
        const errLabels = a.state === "error" ? classifyAccountErrorLabels(a, state.lang === "zh") : null;
        const statusText =
          a.state === "active"
            ? L("推理中", "Thinking")
            : a.state === "done"
              ? `✓ ${fmtMs(a.durationMs) || L("完成", "Done")}`
              : a.state === "error"
                ? errLabels.statusText
                : L("候补", "Standby");
        const acctSubText =
          a.state === "done" || a.state === "error"
            ? localizeI18nObj(a.summaryI18n, a.summary || a.reason, { stripModel: a.displayName })
            : localizeI18nObj(a.reasonI18n, a.reason || a.summary, { stripModel: a.displayName });
        const errBadge = a.state === "error" ? errLabels.errBadge : a.errorTag || "";
        const subLineText = [a.model && a.model !== a.displayName ? a.model : "", acctSubText].filter(Boolean).join(" · ");

        let rec = acctNodeMap.get(key);
        if (!rec) {
          const dotEl = el("span", { class: "acct-dot" });
          const nameEl = el("span", { class: "acct-name" });
          const subBadgeEl = el("span", { class: "acct-sub-badge hidden", text: L("子代理", "Sub") });
          const mdlEl = el("span", { class: "acct-mdl hidden" });
          const tagEl = el("span", { class: "acct-tag hidden" });
          const statusTxtEl = el("span", { class: "acct-status-txt" });
          const statusWaveEl = createThinkWave(true);
          const statusEl = el("span", { class: "acct-status tabular" }, [statusTxtEl, statusWaveEl]);
          const whyEl = el("div", { class: "acct-why hidden" });
          const topEl = el("div", { class: "rt-acct-top" }, [dotEl, nameEl, subBadgeEl, mdlEl, tagEl, statusEl]);
          const li = el("li", { class: "rt-acct", dataset: { key, state: a.state, family: fam } }, [topEl, whyEl]);
          li.addEventListener("click", () => {
            if (li._onExpand) li._onExpand();
          });
          li.addEventListener("keydown", (e) => {
            if ((e.key === "Enter" || e.key === " ") && li._onExpand) {
              e.preventDefault();
              li._onExpand();
            }
          });
          rec = { li, nameEl, subBadgeEl, mdlEl, tagEl, statusTxtEl, statusWaveEl, whyEl };
          acctNodeMap.set(key, rec);
        }

        const { li, nameEl, subBadgeEl, mdlEl, tagEl, statusTxtEl, statusWaveEl, whyEl } = rec;
        li._onExpand = hasExpandable
          ? () => {
              if (state.openSteps.has(expandableStep.id)) state.openSteps.delete(expandableStep.id);
              else state.openSteps.add(expandableStep.id);
              renderSteps();
            }
          : null;

        if (li.dataset.state !== a.state) li.dataset.state = a.state;
        if (li.dataset.family !== fam) li.dataset.family = fam;
        li.classList.toggle("fam-gemini", famCls === "fam-gemini");
        li.classList.toggle("fam-claude", famCls === "fam-claude");
        li.classList.toggle("fam-codex", famCls === "fam-codex");
        li.classList.toggle("fam-default", famCls === "fam-default");
        li.style.setProperty("--acct-delay", `${(idx * -0.73).toFixed(2)}s`);
        li.classList.toggle("now", a.state === "active");
        li.classList.toggle("done", a.state === "done");
        li.classList.toggle("err", a.state === "error");
        li.classList.toggle("standby", a.state !== "active" && a.state !== "done" && a.state !== "error");
        li.classList.toggle("clickable", hasExpandable);
        if (hasExpandable) {
          if (li.getAttribute("role") !== "button") li.setAttribute("role", "button");
          if (li.getAttribute("tabindex") !== "0") li.setAttribute("tabindex", "0");
        } else {
          li.removeAttribute("role");
          li.removeAttribute("tabindex");
        }
        if (a.hit) {
          li.classList.remove("hit");
          void li.offsetWidth;
          li.classList.add("hit");
          li.addEventListener("animationend", () => li.classList.remove("hit"), { once: true });
          a.hit = false;
        }

        if (nameEl.textContent !== a.displayName) {
          nameEl.textContent = a.displayName;
          nameEl.title = a.displayName;
        }
        subBadgeEl.classList.toggle("hidden", !a.isSubagent);
        if (a.isSubagent) {
          const subTitle = a.subagentRole
            ? L(`子代理 · ${a.subagentRole}`, `Subagent · ${a.subagentRole}`)
            : L("当前对话子代理", "Active subagent");
          if (subBadgeEl.title !== subTitle) subBadgeEl.title = subTitle;
        }
        const effortLbl = a.effort ? formatEffortLabel(a.effort) : "";
        mdlEl.classList.toggle("hidden", !effortLbl);
        if (effortLbl && mdlEl.textContent !== effortLbl) {
          mdlEl.textContent = effortLbl;
          mdlEl.title = String(a.effort).toUpperCase();
        }
        const showTag = Boolean(errBadge && a.state === "error");
        tagEl.classList.toggle("hidden", !showTag);
        if (showTag && tagEl.textContent !== errBadge) tagEl.textContent = errBadge;
        if (statusTxtEl.textContent !== statusText) statusTxtEl.textContent = statusText;
        statusWaveEl.classList.toggle("hidden", a.state !== "active");
        whyEl.classList.toggle("hidden", !subLineText);
        if (subLineText && whyEl.textContent !== subLineText) {
          whyEl.textContent = subLineText;
          whyEl.title = subLineText;
        }

        // Only mutate DOM order when actually needed so CSS animations stay 100% continuous
        if (acctsList.children[idx] !== li) {
          acctsList.insertBefore(li, acctsList.children[idx] || null);
        }
      });

      for (const [key, rec] of acctNodeMap.entries()) {
        if (!seenKeys.has(key)) {
          rec.li.remove();
          acctNodeMap.delete(key);
        }
      }
    }

    // Idle Slot vs Decision Timeline
    emptySlot.textContent = "";
    if (idle) {
      emptySlot.appendChild(el("span", { text: t("noRequestsYet") }));
      if (state.idleForced && state.events.length > 0) {
        emptySlot.appendChild(
          el("button", {
            class: "glass-btn ghost",
            type: "button",
            text: L("查看上次记录", "View Last Run"),
            onClick: () => {
              state.idleForced = false;
              renderTopbar();
              renderRouteCard();
            },
          })
        );
      }
    }
    emptySlot.classList.toggle("hidden", !idle);
    logWrap.classList.toggle("hidden", idle);
    if (!idle) renderSteps();

    // Footer Caption & 3 KPI Counters
    capEl.textContent = "";
    if (!idle) {
      const lastStep = state.steps[state.steps.length - 1];
      if (lastStep) {
        const capText = localizeI18nObj(lastStep.i18n, lastStep.text, { stripModel: lastStep.stripModel || "" }).replace(/\s+/g, " ");
        capEl.appendChild(el("span", { class: "rt-cap-text", text: capText }));
      }
      const doneAccts = state.accts.filter((a) => a.state === "done" && a.durationMs > 0);
      if (!state.running && doneAccts.length) {
        const lastDone = doneAccts[doneAccts.length - 1];
        capEl.appendChild(el("span", { class: "rt-cap-pill tabular", text: `${lastDone.model || lastDone.displayName} · ${fmtMs(lastDone.durationMs)}` }));
      }
    }

    const reqCount = Math.max(state.metrics.requests || 0, state.events.length ? 1 : 0);
    const rerouteCount = state.metrics.reroutes || 0;
    const errCount = state.metrics.errors || 0;
    const effTok = getEffectiveTodayMetrics();
    const todayTok = effTok.todayTokens;
    const allTok = effTok.allTimeTokens;
    const displayTok = todayTok > 0 ? todayTok : allTok;
    statReqVal.textContent = String(reqCount);
    statReqLbl.textContent = t("statRequests");
    statRerouteVal.textContent = String(rerouteCount);
    statRerouteLbl.textContent = t("statReroutes");
    statErrVal.textContent = String(errCount);
    statErrLbl.textContent = t("statErrors");
    statErrBtn.classList.toggle("clickable", errCount > 0 && Boolean(state.metrics.last_error_run_id));
    statErrBtn.title = errCount > 0 ? L("点击查看最近一次异常记录", "Click to inspect the latest error run") : "";
    statTokVal.textContent = fmtTokens(displayTok);
    statTokLbl.textContent = todayTok > 0 ? L("今日 Token", "Today Tok") : t("statTokens");
    statTokBtn.title = L(
      `今日 ${fmtExactTokens(todayTok)}（输入 ${fmtExactTokens(effTok.todayInput)} · 输出 ${fmtExactTokens(effTok.todayOutput)} · 思考 ${fmtExactTokens(effTok.todayReasoning)} · 缓存 ${fmtExactTokens(effTok.todayCached)}）\n累计 ${fmtExactTokens(allTok)} · 点击查看详细用量`,
      `Today ${fmtExactTokens(todayTok)} (In ${fmtExactTokens(effTok.todayInput)} · Out ${fmtExactTokens(effTok.todayOutput)} · Reason ${fmtExactTokens(effTok.todayReasoning)} · Cache ${fmtExactTokens(effTok.todayCached)})\nAll-time ${fmtExactTokens(allTok)} · Click for breakdown`
    );

    renderCapsule();
    scheduleRedrawWires();
  }

  function renderSteps() {
    const prevScroll = stepsList.scrollTop;
    const atBottom = stepsList.scrollHeight - stepsList.scrollTop - stepsList.clientHeight < 20;
    stepsList.textContent = "";
    // Show concise ordered decision log (limit last 8 steps to stay airy & crisp)
    const visible = state.steps.slice(-8);
    visible.forEach((step) => {
      const localized = localizeI18nObj(step.i18n, step.text, { stripModel: step.stripModel || "" });
      const cleanStepText = String(localized || "").replace(/\s+/g, " ").trim();
      const whoText = step.whoKey ? t(step.whoKey) : step.who;
      const longStepText = cleanStepText.length > 96;
      const hasBody = Boolean(step.response || (step.files && step.files.length) || longStepText);
      const isOpen = hasBody && state.openSteps.has(step.id);
      const icoChar = step.kind === "ok" ? "✓" : step.kind === "bad" ? "!" : step.kind === "wait" ? "●" : "→";
      const stepFamCls = familyClass(inferModelFamily(step.acctKey || "", step.meta || "", whoText || ""));
      const li = el("li", { class: "rt-step" + (hasBody ? " clickable" : "") + (isOpen ? " open" : "") }, [
        el(
          "div",
          {
            class: "rt-step-head",
            onClick: hasBody
              ? () => {
                  if (state.openSteps.has(step.id)) state.openSteps.delete(step.id);
                  else state.openSteps.add(step.id);
                  renderSteps();
                }
              : undefined,
          },
          [
            el("span", { class: `step-ico ${step.kind} ${stepFamCls}`, text: icoChar }),
            el("div", { class: "step-main" }, [
              el("span", { class: "step-who", text: whoText }),
              el("span", { class: "step-text", text: cleanStepText }),
            ]),
            el("div", { class: "step-meta tabular" }, [
              step.meta ? el("span", { text: step.meta }) : null,
              hasBody ? el("span", { class: "step-toggle", text: isOpen ? t("hideReply") : `${t("viewReply")} ›` }) : null,
            ]),
          ]
        ),
        hasBody
          ? el("div", { class: "rt-step-body" }, [
              step.files && step.files.length
                ? el(
                    "div",
                    { class: "step-files" },
                    step.files.map((f) => el("span", { class: "file-chip", text: f }))
                  )
                : null,
              step.response || longStepText
                ? el("div", { class: "step-resp", text: step.response || String(localized || step.text || "") })
                : null,
            ])
          : null,
      ]);
      stepsList.appendChild(li);
    });
    requestAnimationFrame(() => {
      if (!state.openSteps.size && atBottom) {
        stepsList.scrollTop = stepsList.scrollHeight;
      } else {
        stepsList.scrollTop = prevScroll;
      }
    });
  }

  function renderExpandPane() {
    const prevHistList = expandBody.querySelector(".history-list");
    const prevHistScroll = prevHistList ? prevHistList.scrollTop : 0;
    expandBtn.textContent = state.expanded ? `⌃ ${t("collapse")}` : `↕ ${t("expand")}`;
    rtCard.classList.toggle("is-expanded", state.expanded);
    expandPane.classList.toggle("open", state.expanded);
    if (!state.expanded) return;

    segRosterBtn.textContent = t("tabRoster");
    segHistoryBtn.textContent = `${t("tabHistory")} (${state.history.length})`;
    segRosterBtn.classList.toggle("active", state.expandTab === "roster");
    segHistoryBtn.classList.toggle("active", state.expandTab === "history");
    expandBody.textContent = "";

    if (state.expandTab === "roster") {
      const providers = state.status.providers || [];
      if (!providers.length) {
        expandBody.appendChild(el("div", { class: "notice-banner", text: t("emptyProviders") }));
        return;
      }
      const grid = el("div", { class: "roster-grid" });
      providers.forEach((p) => {
        const quotas = extractQuotas(p);
        const card = el("div", { class: "roster-card" }, [
          el("div", { class: "roster-card-top" }, [
            el("span", { class: "roster-name", text: p.display_name || p.provider_id }),
            el("div", { style: "display:flex;gap:4px;align-items:center;" }, [
              typeof p.balance_usd === "number"
                ? el("span", { class: "status-pill money", text: `$${p.balance_usd.toFixed(2)}` })
                : null,
              el("span", {
                class: "status-pill " + (p.available ? "ok" : "off"),
                text: p.available ? (state.lang === "en-US" ? "Online" : "在线") : p.enabled === false ? (state.lang === "en-US" ? "Disabled" : "已停用") : state.lang === "en-US" ? "Offline" : "离线",
              }),
            ]),
          ]),
          el("div", {
            class: "roster-meta",
            text: `Flagship: ${p.flagship || p.default_model || "-"} · ${Number(p.model_count || (p.models || []).length)} ${L("模型", "models")}`,
          }),
          quotas.length
            ? el(
                "div",
                { class: "quota-list" },
                quotas.slice(0, 4).map(([k, pct]) =>
                  el("div", { class: "quota-row tabular" }, [
                    el("span", { text: k }),
                    el("div", { class: "quota-track" }, [
                      el("div", { class: "quota-fill" + (pct < 20 ? " low" : ""), style: `width:${pct.toFixed(0)}%` }),
                    ]),
                    el("span", { style: "text-align:right;", text: `${pct.toFixed(0)}%` }),
                  ])
                )
              )
            : null,
        ]);
        grid.appendChild(card);
      });
      expandBody.appendChild(grid);
    } else {
      if (!state.history.length) {
        expandBody.appendChild(el("div", { class: "notice-banner", text: t("emptyHistory") }));
        return;
      }
      const normSrc = (h) => String(h.source || (h.mode === "chat" ? "chat" : h.mode === "gateway" ? "gateway" : "dual"));
      const filterBar = el(
        "div",
        { class: "history-filter-bar" },
        [
          ["all", t("filterAll")],
          ["chat", t("filterChat")],
          ["gateway", t("filterGateway")],
          ["dual", t("filterDual")],
        ].map(([k, lbl]) =>
          el("button", {
            class: "seg-btn" + (state.historyFilter === k ? " active" : ""),
            type: "button",
            text: lbl,
            onClick: () => {
              state.historyFilter = k;
              renderExpandPane();
            },
          })
        )
      );
      expandBody.appendChild(filterBar);
      const filtered =
        state.historyFilter === "all"
          ? state.history
          : state.history.filter((h) => normSrc(h) === state.historyFilter);
      if (!filtered.length) {
        expandBody.appendChild(el("div", { class: "notice-banner", text: t("emptyHistory") }));
        return;
      }
      const list = el("div", { class: "history-list" });
      filtered.forEach((h) => {
        const dotCls = h.status === "error" ? "err" : h.status === "running" ? "now" : "done";
        const src = normSrc(h);
        const badgeText =
          src === "chat"
            ? t("filterChat")
            : src === "gateway"
              ? `${t("filterGateway")}${h.protocol ? `·${String(h.protocol).toUpperCase()}` : ""}`
              : t("filterDual");
        const item = el(
          "div",
          {
            class: "history-item" + (state.runId === h.run_id && !isIdleView() ? " active" : ""),
            onClick: () => replayRun(h.run_id),
          },
          [
            el("span", {
              class: "acct-dot",
              style:
                dotCls === "err"
                  ? "background:var(--red)"
                  : dotCls === "now"
                    ? "background:var(--accent)"
                    : "background:var(--green)",
            }),
            el("span", { class: `src-badge ${src}`, text: badgeText }),
            el("span", { class: "history-brief", text: h.brief || h.run_id }),
            el("span", {
              class: "history-meta tabular",
              text: [
                h.model || h.mode,
                fmtDuration(h.elapsed_sec || 0),
                h.reroutes ? `${h.reroutes} ${L("改道", "reroutes")}` : "",
                fmtRelTime(h.ts),
              ]
                .filter(Boolean)
                .join(" · "),
            }),
          ]
        );
        list.appendChild(item);
      });
      expandBody.appendChild(list);
      if (prevHistScroll > 0) {
        requestAnimationFrame(() => {
          list.scrollTop = prevHistScroll;
        });
      }
    }
  }

  // ---- Settings View (Magpie Provider & Auth UX + Apple Liquid Glass) ----
  function scrollToSettingsTarget(selector) {
    if (!selector || state.view !== "settings" || state.providerForm) return;
    requestAnimationFrame(() => {
      const target = settingsView.querySelector(selector);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }

  async function toggleSettings(
    open,
    { scrollToGateway = false, scrollToUsage = false, scrollToUpdate = false, scrollToIdentity = false, scrollToMemory = false, tab = "" } = {}
  ) {
    state.view = open ? "settings" : "route";
    state.confirmDeleteId = "";
    state.confirmResetUsage = false;
    const resolvedTab = resolveSettingsTabForTarget({
      tab,
      scrollToGateway,
      scrollToUsage,
      scrollToUpdate,
      scrollToIdentity,
      scrollToMemory,
    });
    if (resolvedTab) state.settingsTab = resolvedTab;
    state.pendingScrollTarget = scrollToIdentity
      ? ".js-identity-card"
      : scrollToMemory
        ? ".js-memory-card"
        : scrollToUsage
          ? ".js-usage-card"
          : scrollToGateway
            ? ".js-runtime-card"
            : scrollToUpdate
              ? ".js-update-card"
              : "";
    rtCard.classList.toggle("is-hidden", state.view === "settings");
    settingsView.classList.toggle("open", state.view === "settings");
    root.scrollTop = 0;
    renderTopbar();
    if (state.view === "settings") {
      state.providerForm = null;
      state.probeResult = null;
      renderSettings();
      if (state.pendingScrollTarget) scrollToSettingsTarget(state.pendingScrollTarget);
      await ensureSettingsLoaded();
      if (state.pendingScrollTarget && !state.providerForm && !isSettingsInputFocused()) {
        const sel = state.pendingScrollTarget;
        state.pendingScrollTarget = "";
        scrollToSettingsTarget(sel);
      }
    } else {
      renderRouteCard();
      requestAnimationFrame(() => redrawWires());
    }
  }

  async function ensureSettingsLoaded(forceRefresh = false) {
    if (forceRefresh) {
      state.busyAction = "refresh";
      renderSettings();
    }
    try {
      if (!state.presets.length && bridge.getPresets) {
        const pr = await bridge.getPresets();
        if (pr && Array.isArray(pr.presets)) {
          state.presets = pr.presets;
          state.vaultBackend = pr.vault_backend || "";
          state.vaultSupported = pr.vault_supported !== false;
        }
      }
      if ((forceRefresh || !(state.status.providers || []).length) && bridge.refreshStatus) {
        const st = await bridge.refreshStatus();
        if (st) applyStatusReport(st);
      }
      if (bridge.getRuntimeStatus) {
        const rt = await bridge.getRuntimeStatus();
        if (rt) applyRuntime(rt);
      }
      if (bridge.getUsageStats) {
        const epoch = ++state.usageFetchEpoch;
        try {
          const us = await bridge.getUsageStats({ sourceFilter: state.usageSource, year: state.usageYear });
          if (epoch === state.usageFetchEpoch) {
            if (us && us.usage) {
              state.usageStats = us.usage;
              state.usageBanner = null;
            }
            if (us && us.codex_linkage) {
              state.codexLinkage = us.codex_linkage;
            }
            if (us && us.antigravity_linkage) {
              state.antigravityLinkage = us.antigravity_linkage;
            }
          }
        } catch (uErr) {
          if (epoch === state.usageFetchEpoch) {
            state.usageBanner = {
              ok: false,
              text: L(
                `读取 Token 统计失败：${String(uErr && uErr.message ? uErr.message : uErr)}`,
                `Failed to load token usage: ${String(uErr && uErr.message ? uErr.message : uErr)}`
              ),
            };
          }
        }
      }
      if (bridge.getMemoryStats) {
        await refreshMemoryStats({ render: false });
      }
      if (bridge.getIdentitySummary) {
        try {
          const idRes = await bridge.getIdentitySummary();
          if (idRes && idRes.ok !== false) {
            state.identitySummary = idRes;
            renderTopbar();
          }
        } catch {}
      }
      if (forceRefresh) {
        state.providerBanner = { ok: true, text: L("已刷新所有渠道状态、余量与模型目录。", "Refreshed all provider statuses, quotas, and model catalogs.") };
      }
    } catch (err) {
      state.providerBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      if (state.busyAction === "refresh") state.busyAction = "";
    }
    if (state.view === "settings") safeRenderSettings();
  }

  function startProviderForm(existing = null, preset = null) {
    state.confirmDeleteId = "";
    state.probeResult = null;
    state.providerBanner = null;
    if (existing) {
      const matchedProto =
        existing.auth_mode === "local_gateway"
          ? PROTO_OPTIONS.find((o) => o.key === "ollama") || PROTO_OPTIONS[0]
          : PROTO_OPTIONS.find((o) => o.kind === existing.kind && o.wire_api === existing.wire_api) ||
            PROTO_OPTIONS.find((o) => o.kind === existing.kind) ||
            PROTO_OPTIONS[0];
      state.providerForm = {
        isEdit: true,
        enabled: existing.enabled !== false,
        id: existing.provider_id || "",
        display_name: existing.display_name || existing.provider_id || "",
        protoKey: matchedProto.key,
        kind: existing.kind || matchedProto.kind,
        wire_api: existing.wire_api || matchedProto.wire_api,
        family: existing.family || "custom",
        base_url: existing.base_url || "",
        orig_base_url: existing.base_url || "",
        auth_mode:
          existing.auth_mode === "local_gateway" || existing.key_source === "local_gateway"
            ? "local_gateway"
            : existing.key_source === "env"
              ? "env"
              : "vault",
        api_key: "",
        api_key_env: existing.api_key_env || "",
        default_model: existing.default_model || "",
        usage_path: existing.usage_path || "",
        priority: Number(existing.priority || 50),
        has_key: Boolean(existing.has_key),
        key_hint: existing.key_hint || "",
        confirm_endpoint_change: false,
        advOpen: false,
      };
    } else {
      const p = preset || state.presets[0] || {};
      const isLocalPreset = p.auth_mode === "local_gateway" || p.preset_id === "ollama" || p.preset_id === "lmstudio";
      const matchedProto =
        PROTO_OPTIONS.find((o) => o.kind === p.kind && o.wire_api === p.wire_api) || PROTO_OPTIONS[0];
      state.providerForm = {
        isEdit: false,
        enabled: true,
        id: p.preset_id || "",
        display_name: (state.lang === "en-US" ? p.label_en || p.label : p.label) || "",
        protoKey: isLocalPreset ? "ollama" : matchedProto.key,
        kind: p.kind || "openai_compat",
        wire_api: p.wire_api || "chat_completions",
        family: p.family || "custom",
        base_url: p.base_url || "https://",
        orig_base_url: "",
        auth_mode: isLocalPreset ? "local_gateway" : state.vaultSupported ? "vault" : "env",
        api_key: "",
        api_key_env: p.api_key_env || "",
        default_model: p.default_model || "",
        usage_path: p.usage_path || "",
        priority: 50,
        has_key: false,
        key_hint: "",
        confirm_endpoint_change: false,
        advOpen: false,
      };
    }
    renderSettings();
  }

  function renderSettings() {
    settingsView.textContent = "";

    // 3-Tab Apple Liquid Glass Navigation (keeps Settings airy & focused while preserving 100% of features)
    if (!state.providerForm) {
      const tabDefs = [
        ["connect", L("连接与路由", "Connections")],
        ["insights", L("监控与进化", "Insights")],
        ["system", L("系统与安全", "System")],
      ];
      const tabsBar = el(
        "div",
        { class: "settings-tabs", role: "tablist" },
        tabDefs.map(([k, lbl]) =>
          el("button", {
            class: "settings-tab" + (state.settingsTab === k ? " active" : ""),
            type: "button",
            role: "tab",
            "aria-selected": state.settingsTab === k ? "true" : "false",
            text: lbl,
            onClick: () => {
              if (state.settingsTab === k) return;
              state.settingsTab = k;
              root.scrollTop = 0;
              renderSettings();
            },
          })
        )
      );
      settingsView.appendChild(tabsBar);
    }

    const activeTab = state.providerForm ? "connect" : state.settingsTab || "connect";

    // Tab 1: Connections & Routing (Providers, Adaptive Routing, Proxy Gateway & Sync, Codex Linkage)
    if (activeTab === "connect") {
      const provCard = el("div", { class: "settings-card" });
      if (state.providerForm) {
        renderProviderEditor(provCard);
      } else {
        renderProviderList(provCard);
      }
      settingsView.appendChild(provCard);

      if (!state.providerForm) {
        const routingCard = el("div", { class: "settings-card js-routing-card" });
        renderSmartRoutingCard(routingCard);
        settingsView.appendChild(routingCard);

        const rtSettingsCard = el("div", { class: "settings-card js-runtime-card" });
        renderRuntimeSettingsCard(rtSettingsCard);
        settingsView.appendChild(rtSettingsCard);

        const codexCard = el("div", { class: "settings-card js-codex-card" });
        renderCodexLinkageCard(codexCard);
        settingsView.appendChild(codexCard);
      }
    }

    // Tab 2: Insights & Evolution (Token Usage Heatmap + Evolution & Memory)
    if (activeTab === "insights") {
      const usageCard = el("div", { class: "settings-card js-usage-card" });
      renderUsageStatsCard(usageCard);
      settingsView.appendChild(usageCard);

      const memCard = el("div", { class: "settings-card js-memory-card" });
      renderEvolutionMemoryCard(memCard);
      settingsView.appendChild(memCard);
    }

    // Tab 3: System & Security (Profiles & Virtual Keys, Online Upgrade, Appearance & Desktop Prefs)
    if (activeTab === "system") {
      const idCard = el("div", { class: "settings-card js-identity-card" });
      renderIdentityUsersCard(idCard);
      settingsView.appendChild(idCard);

      const updCard = el("div", { class: "settings-card js-update-card" });
      renderUpdateCard(updCard);
      settingsView.appendChild(updCard);

      const prefCard = el("div", { class: "settings-card" }, [
        el("div", { class: "settings-head" }, [el("span", { class: "settings-title", text: t("appearanceTitle") })]),
        el("div", { class: "pref-grid" }, [
          el("div", { class: "pref-row" }, [
            el("div", { class: "pref-text" }, [
              el("div", { class: "pref-label", text: t("prefTheme") }),
              el("div", { class: "pref-sub", text: t("prefThemeSub") }),
            ]),
            el("div", { class: "seg-bar" }, [
              ...[
                ["auto", t("themeAuto")],
                ["light", t("themeLight")],
                ["dark", t("themeDark")],
              ].map(([k, lbl]) =>
                el("button", {
                  class: "seg-btn" + (state.themePref === k ? " active" : ""),
                  type: "button",
                  text: lbl,
                  onClick: () => setThemePref(k),
                })
              ),
            ]),
          ]),
          el("div", { class: "pref-row" }, [
            el("div", { class: "pref-text" }, [
              el("div", { class: "pref-label", text: t("prefLang") }),
              el("div", { class: "pref-sub", text: t("prefLangSub") }),
            ]),
            el("div", { class: "seg-bar" }, [
              el("button", {
                class: "seg-btn" + (state.lang === "zh-CN" ? " active" : ""),
                type: "button",
                text: "中文",
                onClick: () => setLang("zh-CN"),
              }),
              el("button", {
                class: "seg-btn" + (state.lang === "en-US" ? " active" : ""),
                type: "button",
                text: "EN",
                onClick: () => setLang("en-US"),
              }),
            ]),
          ]),
          ...(isDesktop
            ? [
                el("div", { class: "pref-row" }, [
                  el("div", { class: "pref-label", text: t("prefPin") }),
                  el("button", {
                    class: "glass-btn" + (state.pinned ? " active" : ""),
                    type: "button",
                    text: state.pinned ? L("已置顶", "Pinned") : L("未置顶", "Unpinned"),
                    onClick: async () => {
                      const prev = state.pinned;
                      state.pinned = !prev;
                      pinBtn.classList.toggle("active", state.pinned);
                      renderSettings();
                      try {
                        if (bridge.setPinned) await bridge.setPinned(state.pinned);
                      } catch {
                        state.pinned = prev;
                        pinBtn.classList.toggle("active", state.pinned);
                        renderSettings();
                      }
                    },
                  }),
                ]),
                el("div", { class: "pref-row" }, [
                  el("div", { class: "pref-label", text: t("prefAutostart") }),
                  el("button", {
                    class: "glass-btn" + (state.autostart ? " active" : ""),
                    type: "button",
                    text: state.autostart ? L("已开启", "On") : L("已关闭", "Off"),
                    onClick: async () => {
                      if (!bridge.setAutostart) return;
                      try {
                        const res = await bridge.setAutostart(!state.autostart);
                        if (res && typeof res.enabled === "boolean") state.autostart = res.enabled;
                      } catch (err) {
                        state.runtimeBanner = { ok: false, text: String(err && err.message ? err.message : err) };
                      }
                      renderSettings();
                    },
                  }),
                ]),
                el("div", { class: "pref-row" }, [
                  el("div", { class: "pref-label", text: t("prefScreen") }),
                  el("button", {
                    class: "glass-btn",
                    type: "button",
                    text: L("⇄ 切换", "⇄ Switch"),
                    onClick: () => bridge.moveToNextMonitor && bridge.moveToNextMonitor(),
                  }),
                ]),
                el("div", { class: "pref-row" }, [
                  el("div", { class: "pref-label", text: t("prefCapsule") }),
                  el("button", {
                    class: "glass-btn",
                    type: "button",
                    text: L("▾ 折叠", "▾ Collapse"),
                    onClick: () => bridge.collapseToPill && bridge.collapseToPill(),
                  }),
                ]),
              ]
            : []),
        ]),
      ]);
      settingsView.appendChild(prefCard);
    }
  }

  function renderProviderList(container) {
    container.appendChild(
      el("div", { class: "settings-head" }, [
        el("div", { class: "settings-head-left" }, [
          el("span", { class: "settings-title", text: t("settingsTitle") }),
          state.vaultBackend
            ? el("span", { class: "status-pill", text: `Vault: ${state.vaultBackend}` })
            : null,
        ]),
        el("div", { class: "action-row" }, [
          el(
            "button",
            {
              class: "glass-btn primary",
              type: "button",
              disabled: state.busyAction === "discover",
              onClick: async () => {
                if (!bridge.discoverProviders || state.busyAction) return;
                state.busyAction = "discover";
                state.providerBanner = { ok: true, text: L("正在扫描本机 CLI、OAuth 订阅与本地模型服务…", "Scanning local CLIs, OAuth subscriptions, and local model servers…") };
                renderSettings();
                try {
                  const res = await bridge.discoverProviders(true);
                  const found = (res && res.discovered) || [];
                  const added = (res && res.imported) || [];
                  state.providerBanner = {
                    ok: true,
                    text: L(
                      `发现 ${found.length} 个本机渠道${added.length ? `，已自动导入：${added.join(", ")}` : "（均已在列表中）"}。`,
                      `Discovered ${found.length} local provider(s)${added.length ? `; imported: ${added.join(", ")}` : " (already listed)"}.`
                    ),
                  };
                  if (bridge.refreshStatus) {
                    const st = await bridge.refreshStatus();
                    if (st) applyStatusReport(st);
                  }
                } catch (err) {
                  state.providerBanner = { ok: false, text: String(err && err.message ? err.message : err) };
                } finally {
                  state.busyAction = "";
                }
                renderSettings();
              },
            },
            [createIconSvg("radar"), el("span", { text: state.busyAction === "discover" ? L("扫描中…", "Scanning…") : t("discoverBtn") })]
          ),
          el("button", {
            class: "glass-btn",
            type: "button",
            text: t("addBtn"),
            onClick: () => startProviderForm(null, state.presets[0] || null),
          }),
          el("button", {
            class: "glass-btn",
            type: "button",
            disabled: state.busyAction === "refresh",
            text: state.busyAction === "refresh" ? L("刷新中…", "Refreshing…") : `↻ ${t("refreshBtn")}`,
            onClick: () => ensureSettingsLoaded(true),
          }),
        ]),
      ])
    );

    if (state.providerBanner) {
      container.appendChild(
        el("div", {
          class: "notice-banner " + (state.providerBanner.ok ? "ok" : "err"),
          text: state.providerBanner.text,
        })
      );
    }

    const providers = state.status.providers || [];
    if (!providers.length) {
      container.appendChild(el("div", { class: "notice-banner", text: t("emptyProviders") }));
      return;
    }

    const list = el("div", { class: "prov-list" });
    providers.forEach((p) => {
      const pid = p.provider_id;
      const isEnabled = p.enabled !== false;
      const quotas = extractQuotas(p);
      const credDesc = localizeCredDesc(p);
      const confirming = state.confirmDeleteId === pid;
      const testingThis = state.busyAction === `test:${pid}`;
      const card = el("div", { class: "prov-card" + (isEnabled ? "" : " disabled") }, [
        el("div", { class: "prov-top" }, [
          el("div", { class: "prov-name-wrap" }, [
            el("span", { class: "prov-dot" + (p.available ? " on" : "") }),
            el("span", { class: "prov-name", text: p.display_name || pid }),
          ]),
          el("div", { class: "prov-badges" }, [
            el("span", {
              class: "status-pill " + (p.available ? "ok" : "off"),
              text: p.available ? L("在线", "Online") : isEnabled ? L("离线", "Offline") : L("已停用", "Disabled"),
            }),
            el("span", { class: "status-pill", text: `${p.kind}${p.wire_api ? `/${p.wire_api}` : ""}` }),
            typeof p.balance_usd === "number"
              ? el("span", { class: "status-pill money", text: `$${p.balance_usd.toFixed(2)}` })
              : null,
          ]),
        ]),
        el("div", {
          class: "prov-meta",
          text: L(
            `凭据：${credDesc} · Flagship: ${p.flagship || p.default_model || "-"} · 共 ${Number(p.model_count || (p.models || []).length)} 个模型`,
            `Auth: ${credDesc} · Flagship: ${p.flagship || p.default_model || "-"} · ${Number(p.model_count || (p.models || []).length)} models`
          ),
        }),
        quotas.length
          ? el(
              "div",
              { class: "quota-list" },
              quotas.map(([k, pct]) =>
                el("div", { class: "quota-row tabular" }, [
                  el("span", { text: k }),
                  el("div", { class: "quota-track" }, [
                    el("div", { class: "quota-fill" + (pct < 20 ? " low" : ""), style: `width:${pct.toFixed(0)}%` }),
                  ]),
                  el("span", { style: "text-align:right;", text: `${pct.toFixed(0)}%` }),
                ])
              )
            )
          : null,
        el("div", { class: "prov-actions" }, [
          el(
            "button",
            {
              class: "glass-btn",
              type: "button",
              disabled: testingThis,
              onClick: async () => {
                if (!bridge.testProvider || state.busyAction) return;
                state.confirmDeleteId = "";
                state.busyAction = `test:${pid}`;
                state.providerBanner = {
                  ok: true,
                  text: L(`正在探测 ${p.display_name || pid} 连通性与可用模型…`, `Probing ${p.display_name || pid} connectivity & models…`),
                };
                renderSettings();
                try {
                  const res = await bridge.testProvider({ id: pid, kind: p.kind });
                  const lat = res && res.latency_ms ? `${res.latency_ms}ms` : "";
                  const mc = res && Array.isArray(res.models) ? res.models.length : 0;
                  state.providerBanner = res && res.ok
                    ? {
                        ok: true,
                        text: L(
                          `${p.display_name || pid} 连通正常（${lat}，发现 ${mc} 个模型，Flagship: ${res.flagship || "-"}）。`,
                          `${p.display_name || pid} healthy (${lat}, ${mc} models, Flagship: ${res.flagship || "-"}).`
                        ),
                      }
                    : {
                        ok: false,
                        text: L(
                          `${p.display_name || pid} 探测失败：${(res && res.error) || "未知错误"}`,
                          `${p.display_name || pid} probe failed: ${(res && res.error) || "Unknown error"}`
                        ),
                      };
                } catch (err) {
                  state.providerBanner = { ok: false, text: String(err && err.message ? err.message : err) };
                } finally {
                  state.busyAction = "";
                }
                renderSettings();
              },
            },
            [createIconSvg("bolt"), el("span", { text: testingThis ? L("探测中…", "Probing…") : t("testBtn") })]
          ),
          el("button", {
            class: "glass-btn",
            type: "button",
            text: isEnabled ? t("disableBtn") : t("enableBtn"),
            onClick: async () => {
              if (!bridge.toggleProvider) return;
              try {
                await bridge.toggleProvider(pid, !isEnabled);
                if (bridge.refreshStatus) {
                  const st = await bridge.refreshStatus();
                  if (st) applyStatusReport(st);
                }
              } catch (err) {
                state.providerBanner = { ok: false, text: String(err && err.message ? err.message : err) };
              }
              renderSettings();
            },
          }),
          el("button", {
            class: "glass-btn",
            type: "button",
            text: t("editBtn"),
            onClick: () => startProviderForm(p, null),
          }),
          el("button", {
            class: "glass-btn danger",
            type: "button",
            text: confirming ? t("confirmDeleteBtn") : t("deleteBtn"),
            onClick: async () => {
              if (!confirming) {
                state.confirmDeleteId = pid;
                renderSettings();
                return;
              }
              state.confirmDeleteId = "";
              if (!bridge.deleteProvider) return;
              try {
                await bridge.deleteProvider(pid);
                state.providerBanner = {
                  ok: true,
                  text: L(`已移除渠道 ${pid} 并清理绑定密钥。`, `Removed provider ${pid} and cleared stored credentials.`),
                };
                if (bridge.refreshStatus) {
                  const st = await bridge.refreshStatus();
                  if (st) applyStatusReport(st);
                }
              } catch (err) {
                state.providerBanner = { ok: false, text: String(err && err.message ? err.message : err) };
              }
              renderSettings();
            },
          }),
        ]),
      ]);
      list.appendChild(card);
    });
    container.appendChild(list);
  }

  function renderProviderEditor(container) {
    const f = state.providerForm;
    container.appendChild(
      el("div", { class: "settings-head" }, [
        el("span", {
          class: "settings-title",
          text: f.isEdit ? L(`编辑渠道 · ${f.id}`, `Edit Provider · ${f.id}`) : L("+ 添加渠道 / 中转站", "+ Add Provider / Relay"),
        }),
        el("button", {
          class: "glass-btn",
          type: "button",
          text: t("backListBtn"),
          onClick: () => {
            state.providerForm = null;
            state.probeResult = null;
            renderSettings();
          },
        }),
      ])
    );

    if (state.providerBanner) {
      container.appendChild(
        el("div", {
          class: "notice-banner " + (state.providerBanner.ok ? "ok" : "err"),
          text: state.providerBanner.text,
        })
      );
    }

    if (!f.isEdit && state.presets.length) {
      container.appendChild(el("div", { class: "form-section-title", text: L("1. 一键主流预设模板", "1. Quick Provider Presets") }));
      const pGrid = el("div", { class: "preset-grid" });
      state.presets.forEach((p) => {
        pGrid.appendChild(
          el("button", {
            class: "preset-tile" + (f.id === p.preset_id ? " active" : ""),
            type: "button",
            text: state.lang === "en-US" ? p.label_en || p.label : p.label,
            title: state.lang === "en-US" ? p.desc_en || "" : p.desc_zh || "",
            onClick: () => startProviderForm(null, p),
          })
        );
      });
      container.appendChild(pGrid);

      // Magpie Smart Paste Helper (triggered on paste or Enter — never interrupts typing!)
      const applySmartPasteText = (rawText, inputEl) => {
        const parsed = parseSmartPaste(rawText, state.lang);
        if (!parsed) return false;
        if (inputEl) inputEl.value = "";
        if (parsed.error) {
          state.providerBanner = { ok: false, text: parsed.error };
          renderSettings();
          return true;
        }
        if (parsed.base_url) f.base_url = parsed.base_url;
        if (parsed.kind) f.kind = parsed.kind;
        if (parsed.wire_api) f.wire_api = parsed.wire_api;
        if (parsed.api_key) {
          f.api_key = parsed.api_key;
          f.auth_mode = state.vaultSupported ? "vault" : "env";
        }
        const mp = PROTO_OPTIONS.find((o) => o.kind === f.kind && o.wire_api === f.wire_api);
        if (mp) f.protoKey = mp.key;
        const hostTip = parsed.host ? L(`（目标域名：${parsed.host}）`, ` (host: ${parsed.host})`) : "";
        state.providerBanner = { ok: true, text: `${t("smartPasteOk")}${hostTip}` };
        renderSettings();
        return true;
      };
      const pasteInput = el("input", {
        class: "glass-input mono",
        type: "text",
        placeholder: t("smartPastePh"),
        autocomplete: "off",
        onPaste: (e) => {
          const text = (e.clipboardData && e.clipboardData.getData("text")) || "";
          if (text) {
            e.preventDefault();
            applySmartPasteText(text, e.target);
          } else {
            setTimeout(() => applySmartPasteText(e.target.value, e.target), 0);
          }
        },
        onKeydown: (e) => {
          if (e.isComposing || e.keyCode === 229) return;
          if (e.key === "Enter" && e.target.value.trim()) {
            e.preventDefault();
            applySmartPasteText(e.target.value, e.target);
          }
        },
      });
      container.appendChild(el("div", { class: "field" }, [el("label", { text: t("smartPasteLabel") }), pasteInput]));
    }

    const isCliKind = ["codex_cli", "antigravity_cli", "claude_cli", "gemini_cli"].includes(f.kind);
    if (isCliKind) {
      container.appendChild(
        el("div", { class: "notice-banner" }, [
          el("span", {
            text: L(
              `本机 CLI / 订阅协议：${f.kind}（凭据由本机登录态托管，无需填写 API Key）`,
              `Local CLI / OAuth protocol: ${f.kind} (managed by local CLI login; no API key required)`
            ),
          }),
        ])
      );
    } else {
      container.appendChild(el("div", { class: "form-section-title", text: L("2. 协议类型（可视化选择）", "2. Protocol Type") }));
      const protoSeg = el("div", { class: "seg-bar", style: "flex-wrap:wrap;" });
      PROTO_OPTIONS.forEach((opt) => {
        protoSeg.appendChild(
          el("button", {
            class: "seg-btn" + (f.protoKey === opt.key ? " active" : ""),
            type: "button",
            text: opt.label || L(opt.labelZh, opt.labelEn),
            onClick: () => {
              f.protoKey = opt.key;
              f.kind = opt.kind;
              f.wire_api = opt.wire_api;
              if (opt.isLocal) {
                f.auth_mode = "local_gateway";
                if (!f.base_url || f.base_url === "https://") {
                  f.base_url = "http://127.0.0.1:11434/v1";
                }
              } else if (f.auth_mode === "local_gateway") {
                f.auth_mode = state.vaultSupported ? "vault" : "env";
              }
              renderSettings();
            },
          })
        );
      });
      container.appendChild(protoSeg);
    }

    container.appendChild(
      el("div", { class: "form-grid-2" }, [
        el("div", { class: "field" }, [
          el("label", { text: L("渠道 ID", "Provider ID") }),
          el("input", {
            class: "glass-input mono",
            value: f.id,
            disabled: f.isEdit,
            placeholder: "openrouter / my-relay",
            onInput: (e) => {
              f.id = e.target.value.trim();
            },
          }),
        ]),
        el("div", { class: "field" }, [
          el("label", { text: L("显示名称", "Display Name") }),
          el("input", {
            class: "glass-input",
            value: f.display_name,
            placeholder: L("渠道展示名", "Display name"),
            onInput: (e) => {
              f.display_name = e.target.value;
            },
          }),
        ]),
      ])
    );

    if (!isCliKind) {
      const endpointChanged = Boolean(f.isEdit && f.orig_base_url && f.base_url !== f.orig_base_url);
      const endpointWarnRow = el(
        "label",
        {
          style: `display:${endpointChanged ? "flex" : "none"};align-items:center;gap:7px;font-size:12px;color:var(--amber);cursor:pointer;`,
        },
        [
          el("input", {
            type: "checkbox",
            checked: f.confirm_endpoint_change,
            onChange: (e) => {
              f.confirm_endpoint_change = e.target.checked;
            },
          }),
          el("span", {
            text: L(
              "确认修改中转站地址并重新绑定安全指纹（防止凭据误发他处）",
              "Confirm endpoint URL change and re-bind security fingerprint"
            ),
          }),
        ]
      );
      container.appendChild(
        el("div", { class: "field" }, [
          el("label", { text: L("服务地址 (Base URL)", "Base URL") }),
          el("input", {
            class: "glass-input mono",
            value: f.base_url,
            placeholder: "https://api.example.com/v1",
            onInput: (e) => {
              f.base_url = e.target.value.trim();
              const changed = Boolean(f.isEdit && f.orig_base_url && f.base_url !== f.orig_base_url);
              endpointWarnRow.style.display = changed ? "flex" : "none";
              if (!changed) f.confirm_endpoint_change = false;
            },
          }),
        ])
      );
      container.appendChild(endpointWarnRow);

      container.appendChild(el("div", { class: "form-section-title", text: L("3. 凭据管理模式（屏蔽明文回显）", "3. Credential Storage (No Plaintext Echo)") }));
      container.appendChild(
        el("div", { class: "seg-bar", style: "flex-wrap:wrap;" }, [
          el("button", {
            class: "seg-btn" + (f.auth_mode === "vault" ? " active" : ""),
            type: "button",
            text: L("🔒 系统密钥库加密", "🔒 OS Keychain / DPAPI"),
            onClick: () => {
              f.auth_mode = "vault";
              renderSettings();
            },
          }),
          el("button", {
            class: "seg-btn" + (f.auth_mode === "env" ? " active" : ""),
            type: "button",
            text: L("🌿 环境变量 (Env)", "🌿 Environment Variable"),
            onClick: () => {
              f.auth_mode = "env";
              renderSettings();
            },
          }),
          el("button", {
            class: "seg-btn" + (f.auth_mode === "local_gateway" ? " active" : ""),
            type: "button",
            text: L("🏠 本机免密 (Local)", "🏠 Local Keyless"),
            onClick: () => {
              f.auth_mode = "local_gateway";
              renderSettings();
            },
          }),
        ])
      );

      if (f.auth_mode === "local_gateway") {
        container.appendChild(
          el("div", {
            class: "notice-banner",
            text: L(
              "本机免密模式仅允许连接 127.0.0.1 / localhost（如 Ollama / LM Studio），无需填写 API Key。",
              "Local keyless mode is restricted to loopback hosts (127.0.0.1 / localhost) such as Ollama or LM Studio; no API key required."
            ),
          })
        );
      } else if (f.auth_mode === "vault") {
        container.appendChild(
          el("div", { class: "field" }, [
            el("label", {
              text: f.has_key
                ? L(`API Key（已安全保存 ${f.key_hint || "****"}；留空则保持原密钥不变）`, `API Key (saved ${f.key_hint || "****"}; leave blank to keep current)`)
                : L("API Key（仅加密写入本机 DPAPI / Keychain，绝不明文落盘）", "API Key (encrypted via OS DPAPI / Keychain, never saved in plaintext)"),
            }),
            el("input", {
              class: "glass-input mono",
              type: "password",
              autocomplete: "off",
              value: f.api_key,
              placeholder: f.has_key ? L("输入新密钥以轮换，留空保持不变", "Enter new key to rotate, or leave blank") : "sk-...",
              onInput: (e) => {
                f.api_key = e.target.value;
              },
            }),
          ])
        );
      } else {
        container.appendChild(
          el("div", { class: "field" }, [
            el("label", { text: L("环境变量名 (API Key Env Var)", "API Key Environment Variable") }),
            el("input", {
              class: "glass-input mono",
              value: f.api_key_env,
              placeholder: "OPENAI_API_KEY",
              onInput: (e) => {
                f.api_key_env = e.target.value.trim();
              },
            }),
          ])
        );
      }
    }

    container.appendChild(
      el("div", { class: "field" }, [
        el("label", { text: L("4. 默认模型（支持下方一键拉取并点选）", "4. Default Model (click fetched chips below)") }),
        el("input", {
          class: "glass-input mono",
          value: f.default_model,
          placeholder: L("自动发现旗舰或点击下方拉取的模型", "Auto-detect flagship or pick below"),
          onInput: (e) => {
            f.default_model = e.target.value.trim();
          },
        }),
      ])
    );

    if (state.probeResult && Array.isArray(state.probeResult.models) && state.probeResult.models.length) {
      const chips = el("div", { class: "model-chips" });
      state.probeResult.models.slice(0, 24).forEach((m) => {
        const slug = typeof m === "string" ? m : m.slug || m.id || "";
        if (!slug) return;
        chips.appendChild(
          el("button", {
            class: "model-chip" + (f.default_model === slug ? " active" : ""),
            type: "button",
            text: slug,
            onClick: () => {
              f.default_model = slug;
              renderSettings();
            },
          })
        );
      });
      container.appendChild(chips);
    }

    const advDet = el("details", { class: "adv-details" }, [
      el("summary", { text: L("高级设置（余额查询路径 / 路由优先级）", "Advanced (Balance Path / Priority)") }),
      el("div", { class: "form-grid-2" }, [
        el("div", { class: "field" }, [
          el("label", { text: L("余额查询路径（可选）", "Balance Endpoint Path (optional)") }),
          el("input", {
            class: "glass-input mono",
            value: f.usage_path,
            placeholder: "/dashboard/billing/credit_grants",
            onInput: (e) => {
              f.usage_path = e.target.value.trim();
            },
          }),
        ]),
        el("div", { class: "field" }, [
          el("label", { text: L("路由优先级（越小越优先）", "Routing Priority (lower = higher)") }),
          el("input", {
            class: "glass-input mono",
            type: "number",
            min: "1",
            max: "999",
            value: String(f.priority || 50),
            onInput: (e) => {
              f.priority = Math.max(1, Math.min(999, Number(e.target.value) || 50));
            },
          }),
        ]),
      ]),
    ]);
    if (f.advOpen) advDet.open = true;
    advDet.addEventListener("toggle", () => {
      f.advOpen = Boolean(advDet.open);
    });
    container.appendChild(advDet);

    container.appendChild(
      el("div", { class: "action-row", style: "margin-top:4px;" }, [
        el(
          "button",
          {
            class: "glass-btn",
            type: "button",
            disabled: state.probeBusy || state.busyAction === "save",
            onClick: async () => {
              if (!bridge.testProvider) return;
              state.probeBusy = true;
              state.providerBanner = { ok: true, text: L("正在测试连通性并拉取可用模型列表…", "Testing connectivity & fetching models…") };
              renderSettings();
              try {
                const payload = {
                  id: f.id || "probe-temp",
                  kind: f.kind,
                  wire_api: f.wire_api,
                  auth_mode: isCliKind ? "auto" : f.auth_mode,
                  base_url: f.base_url,
                  api_key: f.auth_mode === "vault" ? f.api_key : "",
                  api_key_env: f.auth_mode === "env" ? f.api_key_env : "",
                  default_model: f.default_model,
                  usage_path: f.usage_path,
                  confirm_endpoint_change: Boolean(f.confirm_endpoint_change),
                };
                const res = await bridge.testProvider(payload);
                state.probeResult = res;
                if (res && res.ok) {
                  const cnt = Array.isArray(res.models) ? res.models.length : 0;
                  if (!f.default_model && res.flagship) f.default_model = res.flagship;
                  state.providerBanner = {
                    ok: true,
                    text: L(
                      `连通成功（${res.latency_ms || 0}ms，拉取 ${cnt} 个模型${typeof res.balance_usd === "number" ? `，余额 $${res.balance_usd.toFixed(2)}` : ""}）。`,
                      `Connected (${res.latency_ms || 0}ms, ${cnt} models${typeof res.balance_usd === "number" ? `, balance $${res.balance_usd.toFixed(2)}` : ""}).`
                    ),
                  };
                } else {
                  state.providerBanner = {
                    ok: false,
                    text: L(`探测失败：${(res && res.error) || "请检查地址与密钥"}`, `Probe failed: ${(res && res.error) || "Check URL & API key"}`),
                  };
                }
              } catch (err) {
                state.providerBanner = { ok: false, text: String(err && err.message ? err.message : err) };
              } finally {
                state.probeBusy = false;
                renderSettings();
              }
            },
          },
          [createIconSvg("bolt"), el("span", { text: state.probeBusy ? L("探测中…", "Probing…") : t("probeBtn") })]
        ),
        el("button", {
          class: "glass-btn primary",
          type: "button",
          disabled: state.busyAction === "save",
          text: state.busyAction === "save" ? L("保存中…", "Saving…") : t("saveBtn"),
          onClick: async () => {
            if (!bridge.saveProvider || state.busyAction) return;
            if (!f.id) {
              state.providerBanner = { ok: false, text: L("请先填写渠道 ID（如 openrouter 或 my-relay）。", "Please enter a Provider ID (e.g. openrouter).") };
              renderSettings();
              return;
            }
            state.busyAction = "save";
            renderSettings();
            try {
              const payload = {
                id: f.id,
                display_name: f.display_name || f.id,
                kind: f.kind,
                wire_api: f.wire_api,
                family: f.family,
                auth_mode: isCliKind ? "auto" : f.auth_mode,
                base_url: isCliKind ? "" : f.base_url,
                api_key_env: !isCliKind && f.auth_mode === "env" ? f.api_key_env : "",
                default_model: f.default_model,
                usage_path: f.usage_path,
                priority: f.priority,
                enabled: f.isEdit ? Boolean(f.enabled) : true,
                confirm_endpoint_change: Boolean(f.confirm_endpoint_change),
              };
              if (!isCliKind && f.auth_mode === "vault" && f.api_key) {
                payload.api_key = f.api_key;
              }
              await bridge.saveProvider(payload);
              f.api_key = "";
              state.providerForm = null;
              state.probeResult = null;
              state.providerBanner = {
                ok: true,
                text: L(`已保存渠道 ${payload.id} 并绑定安全指纹。`, `Saved provider ${payload.id} and bound security fingerprint.`),
              };
              if (bridge.refreshStatus) {
                const st = await bridge.refreshStatus();
                if (st) applyStatusReport(st);
              }
            } catch (err) {
              state.providerBanner = { ok: false, text: String(err && err.message ? err.message : err) };
            } finally {
              state.busyAction = "";
            }
            renderSettings();
          },
        }),
      ])
    );
  }

  function copyTextFeedback(key, text, { bannerKey = "runtimeBanner", okText = "" } = {}) {
    if (!text) return Promise.resolve(false);
    return new Promise((resolve) => {
      const finish = (ok) => {
        if (!ok) {
          state[bannerKey] = {
            ok: false,
            text: L("自动复制受限，请手动选中上方文本复制。", "Clipboard access blocked; please copy manually."),
          };
          if (state.view === "settings") safeRenderSettings();
          resolve(false);
          return;
        }
        state.copiedKey = key;
        if (okText) {
          state[bannerKey] = { ok: true, text: okText };
        }
        if (state.view === "settings") safeRenderSettings();
        setTimeout(() => {
          if (state.copiedKey === key) {
            state.copiedKey = "";
            if (state.view === "settings") safeRenderSettings();
          }
        }, 1600);
        resolve(true);
      };
      const fallbackCopy = () => {
        let ok = false;
        try {
          const ta = document.createElement("textarea");
          ta.value = text;
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          document.body.appendChild(ta);
          ta.select();
          ok = document.execCommand("copy");
          document.body.removeChild(ta);
        } catch {}
        finish(ok);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(() => finish(true)).catch(fallbackCopy);
      } else {
        fallbackCopy();
      }
    });
  }

  async function triggerSyncModels() {
    if (!bridge.syncModels) return;
    state.busyAction = "sync-models";
    state.routingBanner = null;
    renderSettings();
    try {
      const res = await bridge.syncModels(true);
      if (res && res.runtime) applyRuntime(res.runtime);
      else if (res && res.registry) state.runtime.registry = res.registry;
      if (bridge.refreshStatus) {
        bridge.refreshStatus().then((st) => st && applyStatusReport(st)).catch(() => {});
      }
      const uniqueCnt = (res && res.registry && res.registry.unique_models) || 0;
      const count = (res && res.registry && res.registry.total_models) || 0;
      state.routingBanner = {
        ok: true,
        text: uniqueCnt > 0 && uniqueCnt !== count
          ? L(
              `已同步所有渠道最新模型目录（共 ${uniqueCnt} 个唯一模型 · ${count} 渠道槽位）。`,
              `Synced latest model catalogs (${uniqueCnt} unique models · ${count} provider slots).`
            )
          : L(`已同步所有渠道最新模型目录（共 ${count} 个模型）。`, `Synced latest model catalogs (${count} models).`),
      };
    } catch (err) {
      state.routingBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") safeRenderSettings();
    }
  }

  async function triggerResetUsage() {
    if (!bridge.resetUsageStats) return;
    state.busyAction = "reset-usage";
    state.usageBanner = null;
    renderSettings();
    try {
      const res = await bridge.resetUsageStats();
      if (res && res.ok === false) {
        state.usageBanner = { ok: false, text: res.error || L("清空统计失败", "Failed to clear usage stats") };
      } else {
        const emptyBucket = {
          requests: 0,
          input_tokens: 0,
          output_tokens: 0,
          reasoning_tokens: 0,
          cached_tokens: 0,
          total_tokens: 0,
          cache_hit_pct: 0,
          estimated_requests: 0,
          by_model: [],
          by_provider: [],
        };
        state.usageStats = (res && res.usage) || {
          day: localTodayStr(),
          today: { ...emptyBucket },
          week: { ...emptyBucket },
          all_time: { ...emptyBucket },
          daily_trend: [],
        };
        state.metrics = {
          ...state.metrics,
          usage_day: localTodayStr(),
          today_tokens: 0,
          today_input: 0,
          today_output: 0,
          today_reasoning: 0,
          today_cached: 0,
          all_time_tokens: 0,
        };
        state._sigMetrics = `${state.metrics.requests}:${state.metrics.reroutes}:${state.metrics.errors}:${state.metrics.last_error_run_id || ""}:${state.metrics.usage_day}:0:0`;
        state.confirmResetUsage = false;
        state.agyBanner = null;
        state.codexBanner = null;
        state.usageYear = null;
        if (res && res.codex_linkage) state.codexLinkage = res.codex_linkage;
        if (res && res.antigravity_linkage) state.antigravityLinkage = res.antigravity_linkage;
        state.usageBanner = { ok: true, text: L("已清空全部 Token 用量记录。", "Cleared all token usage statistics.") };
        renderRouteCard();
      }
    } catch (err) {
      state.usageBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") safeRenderSettings();
    }
  }

  async function triggerIdentityAction(payload) {
    if (!bridge.identityAction) return null;
    const act = String((payload && payload.action) || "");
    state.busyAction = `id-${act}`;
    state.identityBanner = null;
    if (state.view === "settings") renderSettings();
    try {
      const res = await bridge.identityAction(payload || {});
      if (res && res.identity) {
        state.identitySummary = { ...res.identity, snapshots: res.snapshots || (state.identitySummary && state.identitySummary.snapshots) || [] };
        renderTopbar();
      }
      if (res && res.ok === false) {
        if (res.requires_base_url_confirm) {
          state.importPreview = res;
          state.identityBanner = { ok: false, text: res.error || L("请确认导入包中的渠道地址变更。", "Confirm base_url changes before importing.") };
        } else {
          state.identityBanner = { ok: false, text: res.error || L("用户/密钥操作失败", "Identity action failed") };
        }
        return res;
      }
      if (act === "profile_create") {
        state.profileFormOpen = false;
        state.profileDraftName = "";
        state.profileDraftBudgetUsd = "";
        state.identityBanner = { ok: true, text: L("已创建新工作档案。", "Created new workspace profile.") };
      } else if (act === "profile_use") {
        state.identityBanner = {
          ok: true,
          text: L(
            "已切换当前激活档案（路由策略与默认思考强度将应用于新任务；月预算仅作参考）。",
            "Switched active profile (policy & default effort apply to new runs; monthly budget is display-only)."
          ),
        };
      } else if (act === "profile_delete") {
        state.identityBanner = { ok: true, text: L("已删除工作档案。", "Deleted profile.") };
      } else if (act === "profile_export" && res && res.bundle) {
        const jsonText = JSON.stringify(res.bundle, null, 2);
        try {
          const blob = new Blob([jsonText], { type: "application/json;charset=utf-8" });
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = `dual-ai-profile-${new Date().toISOString().slice(0, 10)}.daiprofile.json`;
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch {}
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) await navigator.clipboard.writeText(jsonText);
        } catch {}
        state.identityBanner = {
          ok: true,
          text: L("已导出脱敏配置包（已触发下载并复制 JSON，不含任何明文密钥或聊天记忆）。", "Exported secret-free .daiprofile.json bundle (downloaded & copied)."),
        };
      } else if (act === "profile_preview_import") {
        state.importPreview = res;
        state.confirmImportBaseUrl = false;
        state.identityBanner = { ok: true, text: L("预检完成，请核对下方变更明细后确认导入。", "Preview ready; review changes below before importing.") };
      } else if (act === "profile_import") {
        state.importFormOpen = false;
        state.importBundleText = "";
        state.importPreview = null;
        state.confirmImportBaseUrl = false;
        state.identityBanner = {
          ok: true,
          text: L(`导入成功（已自动备份快照 ${res.snapshot_id || ""}，支持一键回滚）。`, `Imported safely (snapshot ${res.snapshot_id || ""} created for rollback).`),
        };
      } else if (act === "profile_rollback") {
        state.identityBanner = { ok: true, text: L(`已回滚至快照 ${res.snapshot_id || ""}。`, `Rolled back to snapshot ${res.snapshot_id || ""}.`) };
      } else if (act === "key_create") {
        state.keyFormOpen = false;
        state.keyDraftName = "";
        state.keyDraftMember = "";
        state.keyDraftModels = "";
        state.keyDraftQuotaTokens = "";
        state.keyRevealPlaintext = String((res && res.plaintext_key) || "");
        state.identityBanner = { ok: true, text: L("已创建虚拟 API 密钥，请立即复制下方一次性明文。", "Created virtual API key; copy one-time secret below.") };
      } else if (act === "key_revoke") {
        state.confirmRevokeKeyId = "";
        state.identityBanner = { ok: true, text: L("已吊销该虚拟密钥并写入防篡改审计链。", "Revoked virtual key and logged to audit chain.") };
      }
      return res;
    } catch (err) {
      state.identityBanner = { ok: false, text: String(err && err.message ? err.message : err) };
      return null;
    } finally {
      state.busyAction = "";
      if (state.view === "settings") safeRenderSettings();
    }
  }

  function renderIdentityUsersCard(container) {
    const ident = state.identitySummary || {
      active_profile: { id: "local-default", name: L("个人", "Personal"), role_preset: "personal", routing_policy: "balanced", is_active: true, is_default: true },
      profiles: [],
      virtual_keys: [],
      active_key_count: 0,
      audit_logs: [],
      audit_chain_valid: true,
      snapshots: [],
    };
    const busy = Boolean(state.busyAction && state.busyAction.startsWith("id-"));
    const profiles = Array.isArray(ident.profiles) && ident.profiles.length ? ident.profiles : [ident.active_profile];
    const vkeys = Array.isArray(ident.virtual_keys) ? ident.virtual_keys : [];
    const audits = Array.isArray(ident.audit_logs) ? ident.audit_logs : [];
    const snaps = Array.isArray(ident.snapshots) ? ident.snapshots : [];
    const tab = state.identityTab || "profiles";

    container.appendChild(
      el("div", { class: "settings-head" }, [
        el("div", { class: "settings-head-left" }, [
          el("span", { class: "settings-title", text: L("用户与密钥", "Users & Keys") }),
          el("span", { class: "habit-scope-badge", text: L("本机免登 · 零外库", "Local Owner · SQLite") }),
        ]),
        el("div", { class: "seg-bar" }, [
          ...[
            ["profiles", L(`档案 (${profiles.length})`, `Profiles (${profiles.length})`)],
            ["keys", L(`虚拟密钥 (${safeNum(ident.active_key_count)})`, `Keys (${safeNum(ident.active_key_count)})`)],
            ["audit", L("审计", "Audit")],
          ].map(([k, lbl]) =>
            el("button", {
              class: "seg-btn" + (tab === k ? " active" : ""),
              type: "button",
              text: lbl,
              onClick: () => {
                state.identityTab = k;
                renderSettings();
              },
            })
          ),
        ]),
      ])
    );

    container.appendChild(
      el("div", {
        class: "evo-sub",
        text: L(
          "单人默认零登录开箱即用；支持多工作档案、脱敏跨设备配置包迁移与带配额/RPM 限流的网关虚拟 API 密钥（HMAC-SHA256 存库，明文仅示一次）",
          "Zero-login single-user default; multi-profile switching, secret-free cross-device bundles, and HMAC-hashed gateway Virtual API Keys with quotas & audit chain"
        ),
      })
    );

    if (state.identityBanner) {
      container.appendChild(
        el("div", {
          class: `notice-banner ${state.identityBanner.ok ? "ok" : "err"}`,
          "aria-live": "polite",
          text: state.identityBanner.text,
        })
      );
    }

    if (tab === "profiles") {
      container.appendChild(
        el("div", { class: "action-row", style: "margin-top:6px;margin-bottom:8px;flex-wrap:wrap;" }, [
          el("button", {
            class: "glass-btn primary",
            type: "button",
            disabled: busy,
            text: state.profileFormOpen ? L("收起新建", "Cancel") : L("＋ 新建档案", "＋ New Profile"),
            onClick: () => {
              state.profileFormOpen = !state.profileFormOpen;
              renderSettings();
            },
          }),
          el("button", {
            class: "glass-btn",
            type: "button",
            disabled: busy,
            text: L("导出脱敏配置包", "Export Safe Bundle"),
            onClick: () => triggerIdentityAction({ action: "profile_export" }),
          }),
          el("button", {
            class: "glass-btn",
            type: "button",
            disabled: busy,
            text: state.importFormOpen ? L("收起导入", "Close Import") : L("导入配置包", "Import Bundle"),
            onClick: () => {
              state.importFormOpen = !state.importFormOpen;
              state.importPreview = null;
              renderSettings();
            },
          }),
        ])
      );

      if (state.profileFormOpen) {
        const nameInp = el("input", {
          class: "id-input",
          type: "text",
          placeholder: L("档案名称（如：工作 / 嵌入式）", "Profile name (e.g. Work / Embedded)"),
          value: state.profileDraftName,
          onInput: (e) => { state.profileDraftName = e.target.value; },
        });
        const roleSel = el(
          "select",
          {
            class: "id-input",
            onChange: (e) => { state.profileDraftRole = e.target.value; },
          },
          [
            ["personal", L("个人 (personal)", "Personal")],
            ["work", L("工作 (work)", "Work")],
            ["embedded", L("嵌入式 (embedded)", "Embedded")],
            ["research", L("研究 (research)", "Research")],
            ["custom", L("自定义 (custom)", "Custom")],
          ].map(([v, l]) => el("option", { value: v, text: l, ...(state.profileDraftRole === v ? { selected: "" } : {}) }))
        );
        const polSel = el(
          "select",
          {
            class: "id-input",
            onChange: (e) => { state.profileDraftPolicy = e.target.value; },
          },
          [
            ["balanced", L("智能均衡 (balanced)", "Balanced")],
            ["quality", L("最强深度 (quality)", "Quality")],
            ["eco", L("极速省额 (eco)", "Eco")],
          ].map(([v, l]) => el("option", { value: v, text: l, ...(state.profileDraftPolicy === v ? { selected: "" } : {}) }))
        );
        const budInp = el("input", {
          class: "id-input",
          type: "number",
          min: "0",
          step: "1",
          placeholder: L("参考月预算 USD（仅展示，不强制拦截）", "Reference monthly USD (display-only)"),
          value: state.profileDraftBudgetUsd,
          onInput: (e) => { state.profileDraftBudgetUsd = e.target.value; },
        });
        container.appendChild(
          el("div", { class: "id-form-grid" }, [
            nameInp,
            roleSel,
            polSel,
            budInp,
            el("div", { class: "id-form-full action-row" }, [
              el("button", {
                class: "glass-btn primary",
                type: "button",
                disabled: busy,
                text: L("保存档案", "Create Profile"),
                onClick: () =>
                  triggerIdentityAction({
                    action: "profile_create",
                    name: state.profileDraftName,
                    role_preset: state.profileDraftRole,
                    routing_policy: state.profileDraftPolicy,
                    monthly_budget_usd: state.profileDraftBudgetUsd !== "" ? Number(state.profileDraftBudgetUsd) : null,
                  }),
              }),
            ]),
          ])
        );
      }

      if (state.importFormOpen) {
        const ta = el("textarea", {
          class: "id-textarea",
          placeholder: L("粘贴 .daiprofile.json 内容进行安全预检（绝不导入明文密钥或可执行命令）", "Paste .daiprofile.json for security preview (blocks secrets & RCE commands)"),
          onInput: (e) => { state.importBundleText = e.target.value; },
        });
        ta.value = state.importBundleText;
        const previewNodes = [];
        if (state.importPreview) {
          const pv = state.importPreview;
          const urlChanges = Array.isArray(pv.base_url_changes) ? pv.base_url_changes : [];
          if (urlChanges.length) {
            const chk = el("input", {
              type: "checkbox",
              ...(state.confirmImportBaseUrl ? { checked: "" } : {}),
              onChange: (e) => {
                state.confirmImportBaseUrl = e.target.checked;
                renderSettings();
              },
            });
            previewNodes.push(
              el("div", { class: "bundle-warn-box" }, [
                el("div", {
                  text: L(
                    `⚠ 安全提醒：检测到 ${urlChanges.length} 项渠道 base_url 变更（${urlChanges.map((x) => `${x.provider_id}→${x.new_base_url}`).join("；")}），请确认地址可信以防凭据外泄：`,
                    `⚠ Security notice: ${urlChanges.length} provider base_url change(s) detected. Verify endpoints before importing:`
                  ),
                }),
                el("label", { style: "display:flex;align-items:center;gap:6px;margin-top:5px;cursor:pointer;" }, [
                  chk,
                  el("span", { text: L("我已核实上述中转/接口地址可信，允许导入", "I verified these endpoints and approve import") }),
                ]),
              ])
            );
          }
          previewNodes.push(
            el("div", { class: "action-row", style: "margin-top:6px;" }, [
              el("button", {
                class: "glass-btn primary",
                type: "button",
                disabled: busy || (urlChanges.length > 0 && !state.confirmImportBaseUrl),
                text: L("确认导入（自动快照备份）", "Confirm Import (Auto-Snapshot)"),
                onClick: () => {
                  try {
                    const parsed = JSON.parse(state.importBundleText);
                    triggerIdentityAction({
                      action: "profile_import",
                      bundle: parsed,
                      confirm_base_url_changes: Boolean(state.confirmImportBaseUrl),
                    });
                  } catch (e) {
                    state.identityBanner = { ok: false, text: L(`JSON 格式错误：${e.message}`, `Invalid JSON: ${e.message}`) };
                    renderSettings();
                  }
                },
              }),
            ])
          );
        }
        container.appendChild(
          el("div", { class: "id-form-grid" }, [
            el("div", { class: "id-form-full" }, [ta]),
            el("div", { class: "id-form-full action-row" }, [
              el("button", {
                class: "glass-btn",
                type: "button",
                disabled: busy,
                text: L("1. 安全预检", "1. Security Preview"),
                onClick: () => {
                  try {
                    const parsed = JSON.parse(state.importBundleText);
                    triggerIdentityAction({ action: "profile_preview_import", bundle: parsed });
                  } catch (e) {
                    state.identityBanner = { ok: false, text: L(`JSON 格式错误：${e.message}`, `Invalid JSON: ${e.message}`) };
                    renderSettings();
                  }
                },
              }),
            ]),
            ...(previewNodes.length ? [el("div", { class: "id-form-full" }, previewNodes)] : []),
          ])
        );
      }

      container.appendChild(
        el(
          "div",
          { class: "evo-lesson-list" },
          profiles.map((p) =>
            el("div", { class: "evo-lesson-row" }, [
              el("div", { class: "evo-lesson-body" }, [
                el("div", { class: "evo-lesson-text" }, [
                  el("span", { class: "prof-dot", style: `display:inline-block;margin-right:6px;background:${p.color || "var(--accent)"};` }),
                  el("span", { text: p.name }),
                  ...(p.is_active ? [el("span", { class: "habit-scope-badge", style: "margin-left:6px;", text: L("当前激活", "Active") })] : []),
                ]),
                el("div", {
                  class: "evo-lesson-meta tabular",
                  text: [
                    p.role_preset,
                    p.routing_policy || "balanced",
                    p.monthly_budget_usd != null ? `$${p.monthly_budget_usd}/月（参考）` : L("未设参考预算", "No reference budget"),
                  ].join(" · "),
                }),
              ]),
              el("div", { class: "evo-lesson-actions" }, [
                ...(!p.is_active
                  ? [
                      el("button", {
                        class: "glass-btn primary",
                        type: "button",
                        disabled: busy,
                        text: L("切换", "Use"),
                        onClick: () => triggerIdentityAction({ action: "profile_use", profile_id: p.id }),
                      }),
                    ]
                  : []),
                ...(!p.is_default
                  ? [
                      el("button", {
                        class: "glass-btn",
                        type: "button",
                        disabled: busy,
                        text: L("删除", "Delete"),
                        onClick: () => triggerIdentityAction({ action: "profile_delete", profile_id: p.id }),
                      }),
                    ]
                  : []),
              ]),
            ])
          )
        )
      );

      if (snaps.length) {
        container.appendChild(el("div", { class: "gw-sub-head", text: L(`导入前自动快照 (${snaps.length}/5)`, `Pre-Import Snapshots (${snaps.length}/5)`) }));
        container.appendChild(
          el(
            "div",
            { class: "evo-lesson-list" },
            snaps.slice(0, 3).map((s) =>
              el("div", { class: "evo-lesson-row" }, [
                el("div", { class: "evo-lesson-body" }, [
                  el("div", { class: "vkey-prefix", text: s.snapshot_id }),
                ]),
                el("div", { class: "evo-lesson-actions" }, [
                  el("button", {
                    class: "glass-btn",
                    type: "button",
                    disabled: busy,
                    text: L("回滚到此快照", "Rollback"),
                    onClick: () => triggerIdentityAction({ action: "profile_rollback", snapshot_id: s.snapshot_id }),
                  }),
                ]),
              ])
            )
          )
        );
      }
    } else if (tab === "keys") {
      container.appendChild(
        el("div", { class: "action-row", style: "margin-top:6px;margin-bottom:8px;" }, [
          el("button", {
            class: "glass-btn primary",
            type: "button",
            disabled: busy,
            text: state.keyFormOpen ? L("收起创建", "Cancel") : L("＋ 创建虚拟 API 密钥", "＋ Create Virtual Key"),
            onClick: () => {
              state.keyFormOpen = !state.keyFormOpen;
              renderSettings();
            },
          }),
        ])
      );

      if (state.keyRevealPlaintext) {
        container.appendChild(
          el("div", { class: "vkey-reveal-box" }, [
            el("div", {
              class: "evo-lesson-text",
              text: L("🔑 一次性明文密钥（关闭后永久不可再查，请立即保存）：", "🔑 One-Time Secret Key (shown ONCE — copy now):"),
            }),
            el("div", { class: "vkey-code", text: state.keyRevealPlaintext }),
            el("div", { class: "action-row" }, [
              el("button", {
                class: "glass-btn primary",
                type: "button",
                text: L("复制密钥", "Copy Key"),
                onClick: async () => {
                  try {
                    if (navigator.clipboard && navigator.clipboard.writeText) {
                      await navigator.clipboard.writeText(state.keyRevealPlaintext);
                      state.identityBanner = { ok: true, text: L("已复制虚拟密钥至剪贴板。", "Copied virtual key to clipboard.") };
                      renderSettings();
                    }
                  } catch {}
                },
              }),
              el("button", {
                class: "glass-btn",
                type: "button",
                text: L("我已保存，清除显示", "I Saved It — Hide"),
                onClick: () => {
                  state.keyRevealPlaintext = "";
                  renderSettings();
                },
              }),
            ]),
          ])
        );
      }

      if (state.keyFormOpen) {
        container.appendChild(
          el("div", { class: "id-form-grid" }, [
            el("input", {
              class: "id-input",
              type: "text",
              placeholder: L("密钥用途（如：Claude Code / 另一台电脑）", "Key name (e.g. Claude Code / Laptop)"),
              value: state.keyDraftName,
              onInput: (e) => { state.keyDraftName = e.target.value; },
            }),
            el("input", {
              class: "id-input",
              type: "text",
              placeholder: L("成员/设备标签（可选）", "Member / Device tag (optional)"),
              value: state.keyDraftMember,
              onInput: (e) => { state.keyDraftMember = e.target.value; },
            }),
            el("input", {
              class: "id-input",
              type: "text",
              placeholder: L("模型白名单逗号分隔（留空不限）", "Allowed models CSV (empty = all)"),
              value: state.keyDraftModels,
              onInput: (e) => { state.keyDraftModels = e.target.value; },
            }),
            el("input", {
              class: "id-input",
              type: "number",
              min: "1",
              placeholder: L("RPM 限流（默认 60）", "RPM limit (default 60)"),
              value: state.keyDraftRpm,
              onInput: (e) => { state.keyDraftRpm = e.target.value; },
            }),
            el("input", {
              class: "id-input",
              type: "number",
              min: "0",
              placeholder: L("月 Token 配额上限（留空不限）", "Monthly token cap (optional)"),
              value: state.keyDraftQuotaTokens,
              onInput: (e) => { state.keyDraftQuotaTokens = e.target.value; },
            }),
            el(
              "select",
              {
                class: "id-input",
                onChange: (e) => { state.keyDraftExpiresDays = e.target.value; },
              },
              [
                ["7", L("7 天有效", "7 days")],
                ["30", L("30 天有效（推荐）", "30 days (recommended)")],
                ["90", L("90 天有效", "90 days")],
                ["0", L("永不过期", "No expiry")],
              ].map(([v, l]) => el("option", { value: v, text: l, ...(state.keyDraftExpiresDays === v ? { selected: "" } : {}) }))
            ),
            el("div", { class: "id-form-full action-row" }, [
              el("button", {
                class: "glass-btn primary",
                type: "button",
                disabled: busy,
                text: L("签发虚拟密钥", "Mint Virtual Key"),
                onClick: () =>
                  triggerIdentityAction({
                    action: "key_create",
                    name: state.keyDraftName,
                    member_label: state.keyDraftMember,
                    allowed_models: state.keyDraftModels
                      .split(",")
                      .map((x) => x.trim())
                      .filter(Boolean),
                    rpm_limit: Number(state.keyDraftRpm || 60),
                    quota_limit_tokens: state.keyDraftQuotaTokens !== "" ? Number(state.keyDraftQuotaTokens) : -1,
                    expires_days: Number(state.keyDraftExpiresDays || 30),
                  }),
              }),
            ]),
          ])
        );
      }

      if (!vkeys.length) {
        container.appendChild(
          el("div", {
            class: "evo-sub",
            text: L(
              "单人本地免登模式 · 尚未签发虚拟密钥。如需将本机网关（127.0.0.1:17420）按模型白名单与配额分享给其他工具或队友，点击上方创建即可。",
              "Single-user zero-login mode · No virtual keys minted yet. Create one above to share gateway access with scoped models & quotas."
            ),
          })
        );
      } else {
        container.appendChild(
          el(
            "div",
            { class: "evo-lesson-list" },
            vkeys.map((k) => {
              const st = String(k.status || "active");
              const limT =
                k.quota_limit_tokens === null || k.quota_limit_tokens === undefined
                  ? -1
                  : Number(k.quota_limit_tokens);
              const qStr =
                Number.isFinite(limT) && limT >= 0
                  ? `${fmtTokens(k.used_tokens)} / ${fmtTokens(limT)}`
                  : `${fmtTokens(k.used_tokens)} / ∞`;
              const isConfirming = state.confirmRevokeKeyId === k.id;
              return el("div", { class: "evo-lesson-row" }, [
                el("div", { class: "evo-lesson-body" }, [
                  el("div", { class: "evo-lesson-text" }, [
                    el("span", { text: k.member_label ? `${k.member_label} · ${k.name}` : k.name }),
                    el("span", {
                      class: `vkey-status ${st}`,
                      style: "margin-left:6px;",
                      text: st === "active" ? L("有效", "Active") : st === "revoked" ? L("已吊销", "Revoked") : L("已过期", "Expired"),
                    }),
                  ]),
                  el("div", { class: "evo-lesson-meta tabular" }, [
                    el("span", { class: "vkey-prefix", text: `${k.prefix}…` }),
                    el("span", { text: ` · RPM ${k.rpm_limit} · Token ${qStr}` }),
                  ]),
                ]),
                el("div", { class: "evo-lesson-actions" }, [
                  ...(st === "active"
                    ? isConfirming
                      ? [
                          el("button", {
                            class: "glass-btn",
                            type: "button",
                            text: L("取消", "Cancel"),
                            onClick: () => {
                              state.confirmRevokeKeyId = "";
                              renderSettings();
                            },
                          }),
                          el("button", {
                            class: "glass-btn danger",
                            type: "button",
                            disabled: busy,
                            text: L("确认吊销", "Confirm"),
                            onClick: () => triggerIdentityAction({ action: "key_revoke", key_id: k.id }),
                          }),
                        ]
                      : [
                          el("button", {
                            class: "glass-btn",
                            type: "button",
                            disabled: busy,
                            text: L("吊销", "Revoke"),
                            onClick: () => {
                              state.confirmRevokeKeyId = k.id;
                              renderSettings();
                            },
                          }),
                        ]
                    : []),
                ]),
              ]);
            })
          )
        );
      }
    } else {
      const chainOk = ident.audit_chain_valid !== false;
      container.appendChild(
        el("div", { class: "action-row", style: "margin-top:6px;margin-bottom:8px;" }, [
          el("span", {
            class: `audit-chain-pill${chainOk ? "" : " broken"}`,
            text: chainOk
              ? L(`✓ HMAC-SHA256 防篡改审计链完整（共 ${audits.length} 条）`, `✓ HMAC-SHA256 Audit Chain Intact (${audits.length})`)
              : L("! 审计链校验异常", "! Audit Chain Integrity Error"),
          }),
        ])
      );
      if (!audits.length) {
        container.appendChild(el("div", { class: "evo-sub", text: L("暂无审计记录。", "No audit logs yet.") }));
      } else {
        container.appendChild(
          el(
            "div",
            { class: "evo-lesson-list" },
            audits.slice(0, 12).map((a) =>
              el("div", { class: "evo-lesson-row" }, [
                el("div", { class: "evo-lesson-body" }, [
                  el("div", { class: "evo-lesson-text", text: `${a.action} · ${a.target_type}:${a.target_id}` }),
                  el("div", {
                    class: "evo-lesson-meta tabular",
                    text: `${a.actor} · ${fmtRelTime(a.ts)} · #${a.entry_hash}`,
                  }),
                ]),
              ])
            )
          )
        );
      }
    }
  }

  async function refreshMemoryStats({ render = true } = {}) {
    if (!bridge.getMemoryStats) return;
    const epoch = ++state.memoryFetchEpoch;
    try {
      const ms = await bridge.getMemoryStats();
      if (epoch === state.memoryFetchEpoch && ms && ms.evolution) {
        state.evolutionStats = ms.evolution;
        if (render && state.view === "settings") safeRenderSettings();
      }
    } catch {}
  }

  function scheduleMemoryStatsRefresh() {
    if (!bridge.getMemoryStats) return;
    if (state.memoryRefreshTimer) clearTimeout(state.memoryRefreshTimer);
    state.memoryRefreshTimer = setTimeout(() => {
      state.memoryRefreshTimer = null;
      if (state.view === "settings") refreshMemoryStats({ render: true });
    }, 350);
  }

  async function triggerMemoryAction(action, lessonId = "", contradict = false, extra = null) {
    if (!bridge.memoryAction) return;
    state.busyAction = `mem-${action}`;
    state.memoryBanner = null;
    renderSettings();
    try {
      const payload = { action, lesson_id: lessonId, contradict, ...(extra || {}) };
      const res = await bridge.memoryAction(payload);
      if (res && res.evolution) {
        state.memoryFetchEpoch += 1;
        state.evolutionStats = res.evolution;
      }
      if (res && res.ok === false) {
        state.memoryBanner = { ok: false, text: res.error || L("记忆操作失败", "Memory action failed") };
      } else {
        state.confirmPurgeMemory = false;
        const msgMap = {
          promote: L("已批准该条结构化经验，后续同类 Goal 任务将作为围栏参考注入。", "Approved lesson for future bounded untrusted_hint retrieval."),
          retire: L("已停用/驳回该条经验。", "Retired lesson."),
          purge: L("已清空所有结构化目标、偏好与经验记录。", "Cleared all structured goal, preference & experience records."),
          apply_pref: L("已将该偏好应用到当前项目（不扩散至其他仓库）。", "Applied preference to current workspace only."),
          apply_pref_global: L("已显式提升为全局确认偏好。", "Explicitly promoted preference to Global."),
          pin_pref: L("已将该习惯信号固定为当前项目偏好（后续同类任务优先生效）。", "Pinned observed habit as current workspace preference."),
          pin_pref_global: L("已将该习惯信号固定为全局偏好。", "Pinned observed habit as Global preference."),
          mute_pref: L("已静默该习惯建议 30 天，不再重复打扰。", "Muted habit suggestion for 30 days."),
          forget_pref: L("已永久遗忘该条偏好规则。", "Permanently forgotten preference."),
        };
        state.memoryBanner = { ok: true, text: msgMap[action] || L("操作已完成。", "Done.") };
      }
    } catch (err) {
      state.memoryBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") safeRenderSettings();
    }
  }

  function renderEvolutionMemoryCard(container) {
    const ev = state.evolutionStats || {
      total_goals: 0,
      verified_goals: 0,
      unverified_goals: 0,
      verified_rate_pct: 0,
      avg_rounds: 0,
      highest_level: "L1",
      model_outcomes: { verified_samples: 0, observation_samples: 0, top: [] },
      lessons: { candidate: 0, active: 0, retired: 0 },
      metrics: {
        total_routed: 0,
        consult_routed_v2: 0,
        legacy_routed_v1: 0,
        effort_override_count: 0,
        override_rate_pct: 0,
        abort_rate_pct: 0,
        verified_pass1_pct: 0,
        verified_total: 0,
      },
      habit_thresholds: { min_days: 3, min_sessions: 2 },
      habit_signals_total: 0,
      eligible_signals_total: 0,
      legacy_signals_total: 0,
      habit_progress_total: 0,
      habit_progress: [],
      habit_inbox: [],
      active_preferences: [],
      recent_goals: [],
      candidate_lessons: [],
      active_lessons: [],
    };
    const rt = (state.runtime && state.runtime.routing) || {};
    const fbMode = String(rt.feedback_mode || "shadow").toLowerCase();
    const learningPaused = Boolean(rt.learning_paused);
    const busy = Boolean(state.busyAction && (state.busyAction.startsWith("mem-") || state.busyAction === "runtime"));
    const mo = ev.model_outcomes || {};
    const moTop = Array.isArray(mo.top) ? mo.top : [];
    const vSamples = safeNum(mo.verified_samples);
    const oSamples = safeNum(mo.observation_samples);
    const met = ev.metrics || {};
    const totalRouted = safeNum(met.total_routed);
    const consultV2 = safeNum(met.consult_routed_v2);
    const legacyRtV1 = safeNum(met.legacy_routed_v1);
    const thresholds = ev.habit_thresholds || {};
    const minDays = Math.max(1, safeNum(thresholds.min_days) || 3);
    const minSessions = Math.max(1, safeNum(thresholds.min_sessions) || 2);
    const habitProgress = Array.isArray(ev.habit_progress) ? ev.habit_progress : [];
    const progressTotal = safeNum(ev.habit_progress_total) || habitProgress.length;
    const legacySignals = safeNum(ev.legacy_signals_total);
    const totalSignals = safeNum(ev.habit_signals_total);
    const inbox = Array.isArray(ev.habit_inbox) ? ev.habit_inbox : [];
    const activePrefs = Array.isArray(ev.active_preferences) ? ev.active_preferences : [];
    const recentGoals = Array.isArray(ev.recent_goals) ? ev.recent_goals : [];
    const cands = Array.isArray(ev.candidate_lessons) ? ev.candidate_lessons : [];
    const actives = Array.isArray(ev.active_lessons) ? ev.active_lessons : [];
    const shadowPreviews = Array.isArray(ev.shadow_previews) ? ev.shadow_previews : [];
    const nextStepHints = Array.isArray(ev.next_step_hints) ? ev.next_step_hints : [];
    const formatScopeChip = (item) => {
      const isGlobal = item && (item.scope_kind === "global" || item.scope_key === "global");
      const labelZh = (item && item.scope_label) || (isGlobal ? "全局" : "当前项目");
      const labelEn = (item && item.scope_label_en) || (isGlobal ? "Global" : "Workspace");
      const isOther = !isGlobal && item && item.is_current_workspace === false;
      return el("span", {
        class: "habit-scope-badge" + (isOther ? " other" : ""),
        title: item && item.scope_key ? String(item.scope_key) : "",
        text: L(labelZh, labelEn),
      });
    };
    const hasData =
      safeNum(ev.total_goals) > 0 ||
      cands.length > 0 ||
      actives.length > 0 ||
      inbox.length > 0 ||
      activePrefs.length > 0 ||
      vSamples + oSamples > 0 ||
      totalRouted > 0 ||
      totalSignals > 0;

    const headBadgeText = inbox.length
      ? L(`收件箱 ${inbox.length}`, `Inbox ${inbox.length}`)
      : progressTotal > 0
        ? L(`观察中 ${progressTotal} 组`, `Observing ${progressTotal}`)
        : totalRouted > 0
          ? L(`已路由 ${totalRouted} 次`, `${totalRouted} routed`)
          : "";

    container.appendChild(
      el("div", { class: "settings-head" }, [
        el("div", { class: "settings-head-left" }, [
          el("span", { class: "settings-title", text: L("进化与记忆", "Evolution & Memory") }),
          el("span", { class: "goal-lvl-chip", text: String(ev.highest_level || "L1") }),
          ...(headBadgeText ? [el("span", { class: "habit-scope-badge", text: headBadgeText })] : []),
        ]),
        el("div", { class: "action-row" }, [
          el("button", {
            class: "glass-btn" + (learningPaused ? "" : " active"),
            type: "button",
            disabled: busy,
            text: learningPaused ? L("已暂停学习", "Learning Paused") : L("习惯学习中", "Learning On"),
            onClick: () => saveRuntimePatch({ routing: { learning_paused: !learningPaused } }, { bannerKey: "memoryBanner" }),
          }),
          ...(state.confirmPurgeMemory
            ? [
                el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy,
                  text: L("取消", "Cancel"),
                  onClick: () => {
                    state.confirmPurgeMemory = false;
                    renderSettings();
                  },
                }),
                el("button", {
                  class: "glass-btn danger",
                  type: "button",
                  disabled: busy,
                  text: L("确认清空记忆", "Confirm Purge"),
                  onClick: () => triggerMemoryAction("purge"),
                }),
              ]
            : [
                el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: !hasData || busy,
                  text: L("清空", "Purge"),
                  onClick: () => {
                    state.confirmPurgeMemory = true;
                    renderSettings();
                  },
                }),
              ]),
        ]),
      ])
    );

    container.appendChild(
      el("div", {
        class: "evo-sub",
        text: L(
          "双轨解耦（两层隔离：当前工作区 / 全局手动提升）· 三级字典序路由：硬约束 → 用户已确认偏好 → HOST_EXEC 实测能力分（观察样本权重为 0，零毒信号污染）",
          "Two-track decoupled (Workspace / explicit Global) · Lexicographic routing: Hard Guards → Confirmed Preference → HOST_EXEC Capability (observations weight=0)"
        ),
      })
    );

    if (state.memoryBanner) {
      container.appendChild(
        el("div", {
          class: `notice-banner ${state.memoryBanner.ok ? "ok" : "err"}`,
          "aria-live": "polite",
          text: state.memoryBanner.text,
        })
      );
    }

    const overrideVal = consultV2 > 0 ? `${safeNum(met.override_rate_pct)}%` : "—";
    const overrideTitle =
      consultV2 > 0
        ? L(
            `基于 ${consultV2} 次单路由（新口径，仅计显式指定模型）；全部入口共 ${totalRouted} 次`,
            `Based on ${consultV2} consult routes (model overrides only); ${totalRouted} total routed`
          )
        : legacyRtV1 > 0
          ? L(
              `新口径待采集（另有 ${legacyRtV1} 条旧口径历史路由已隔离）`,
              `Awaiting v2 consult samples (${legacyRtV1} legacy v1 records isolated)`
            )
          : L("暂无单路由模型覆写样本，越低表示默认推荐越贴合习惯", "No consult samples yet; lower means better alignment");

    const kpis = [
      {
        val: String(ev.highest_level || "L1"),
        lbl: L("闭环阶梯", "Ladder Tier"),
        title: L("L1合议 / L2契约 / L3实测 / L4经验复用", "L1 Consensus / L2 Contract / L3 Verified / L4 Reuse"),
      },
      {
        val: overrideVal,
        lbl: L("模型覆写率", "Model Override"),
        title: overrideTitle,
      },
      {
        val: safeNum(met.verified_total) > 0 ? `${safeNum(met.verified_pass1_pct)}%` : `${vSamples}/${oSamples}`,
        lbl: safeNum(met.verified_total) > 0 ? L("实测 Pass@1", "Verified Pass@1") : L("实测 / 观察", "Verified / Obs"),
        title: L(
          `HOST_EXEC 实测 ${vSamples} 条（计入能力分），仅观察 ${oSamples} 条（权重=0，不参与打分）；中止率 ${safeNum(met.abort_rate_pct)}%`,
          `Verified: ${vSamples} (scored); Obs: ${oSamples} (weight=0, unscored); Abort rate: ${safeNum(met.abort_rate_pct)}%`
        ),
      },
      {
        val: `${activePrefs.length} / ${inbox.length}`,
        lbl: L("偏好 / 收件箱", "Prefs / Inbox"),
        title: L(
          `收件箱最多 3 条（需跨 ≥${minDays} 自然日且 ≥${minSessions} 会话），7 天未处理自动过期；当前观察中 ${progressTotal} 组`,
          `Max 3 inbox items (≥${minDays}d & ≥${minSessions} sessions, 7d TTL); observing ${progressTotal} group(s)`
        ),
      },
    ];
    container.appendChild(
      el(
        "div",
        { class: "evo-kpi-strip" },
        kpis.map((k) =>
          el("div", { class: "cdx-kpi", title: k.title }, [
            el("div", { class: "cdx-kpi-val tabular", text: k.val }),
            el("div", { class: "cdx-kpi-lbl", text: k.lbl }),
          ])
        )
      )
    );

    // Verified-Only Router Feedback Mode selector (defaults to Shadow)
    container.appendChild(
      el("div", { class: "pref-grid", style: "margin-top:10px;" }, [
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: L("实测路由反馈模式", "Verified Routing Feedback") }),
            el("div", {
              class: "pref-sub",
              text: L(
                "仅当 HOST_EXEC 实测样本 ≥ 5 时生效，幅度钳制 ±20%，严格位于硬约束与用户确认偏好之后。",
                "Requires ≥5 HOST_EXEC verified samples; clamped to ±20% strictly after hard guards & user preferences."
              ),
            }),
          ]),
          el("div", { class: "seg-bar" }, [
            ...[
              ["shadow", L("影子观察", "Shadow")],
              ["active", L("实验启用", "Active")],
              ["off", L("关闭", "Off")],
            ].map(([k, lbl]) =>
              el("button", {
                class: "seg-btn" + (fbMode === k ? " active" : ""),
                type: "button",
                disabled: busy,
                text: lbl,
                onClick: () => saveRuntimePatch({ routing: { feedback_mode: k } }, { bannerKey: "memoryBanner" }),
              })
            ),
          ]),
        ]),
      ])
    );

    // Next-Step Evolution Guidance + Shadow Routing Preview (shows concrete delta before enabling active mode)
    const readyShadow = shadowPreviews.filter((sp) => sp && sp.ready);
    const verifyCmdSample = 'dual-ai memory verify-run --cmd "pytest -q"';
    const previewChildren = [];
    if (nextStepHints.length > 0) {
      previewChildren.push(
        el("div", {
          class: "evo-guide-line",
          text: String(nextStepHints[0]),
        })
      );
    }
    if (shadowPreviews.length > 0) {
      previewChildren.push(
        el(
          "div",
          { class: "evo-shadow-list" },
          shadowPreviews.slice(0, 3).map((sp) => {
            const sign = safeNum(sp.delta_pct) >= 0 ? "+" : "";
            const impactText = sp.ready
              ? L(
                  `${safeNum(sp.verified_samples)}次实测 · 胜率 ${sp.win_rate_pct}% → ${fbMode === "active" ? "已生效" : "若启用"} ${sign}${sp.delta_pct}%`,
                  `${safeNum(sp.verified_samples)} verified · ${sp.win_rate_pct}% → ${fbMode === "active" ? "active" : "if enabled"} ${sign}${sp.delta_pct}%`
                )
              : L(
                  `实测 ${safeNum(sp.verified_samples)}/${safeNum(sp.min_verified_samples) || 5} · 再完成 ${safeNum(sp.remaining_samples)} 次解锁 ±20% 路由预览`,
                  `Verified ${safeNum(sp.verified_samples)}/${safeNum(sp.min_verified_samples) || 5} · ${safeNum(sp.remaining_samples)} more to unlock ±20%`
                );
            return el("div", { class: "evo-shadow-item" }, [
              el("div", { class: "evo-shadow-left" }, [
                formatScopeChip(sp),
                el("span", { class: "evo-shadow-name", text: ` ${sp.task_class} · ${sp.model}` }),
              ]),
              el("span", { class: "evo-shadow-delta tabular" + (sp.ready ? " ready" : ""), text: impactText }),
            ]);
          })
        )
      );
      if (readyShadow.length > 0 && fbMode === "shadow") {
        previewChildren.push(
          el("div", { class: "evo-shadow-cta" }, [
            el("button", {
              class: "glass-btn primary",
              type: "button",
              disabled: busy,
              text: L("预览满意 · 切换为实验启用", "Looks good · Switch to Active"),
              onClick: () => saveRuntimePatch({ routing: { feedback_mode: "active" } }, { bannerKey: "memoryBanner" }),
            }),
          ])
        );
      }
    } else {
      previewChildren.push(
        el("div", { class: "evo-verify-tip" }, [
          el("span", {
            class: "evo-verify-tip-text",
            text: L(
              "实测样本 0/5 · 日常协作跑完本机测试后可执行下方命令沉淀真实实测分并推进 L3：",
              "Verified 0/5 · Run after everyday /dual-ai tasks to record real HOST_EXEC outcomes (L3):"
            ),
          }),
          el("button", {
            class: "glass-btn evo-copy-cmd",
            type: "button",
            text: L("复制验收命令", "Copy Verify Command"),
            title: verifyCmdSample,
            onClick: () =>
              copyTextFeedback("evo-verify-cmd", verifyCmdSample, {
                bannerKey: "memoryBanner",
                okText: L(`已复制日常实测命令：${verifyCmdSample}`, `Copied verify command: ${verifyCmdSample}`),
              }),
          }),
        ])
      );
    }
    if (previewChildren.length > 0) {
      container.appendChild(el("div", { class: "evo-shadow-box" }, previewChildren));
    }

    // Compact collapsible details for in-progress habits, model outcomes & recent goals (zero clutter by default)
    const hasDetailsContent = habitProgress.length > 0 || legacySignals > 0 || moTop.length > 0 || recentGoals.length > 0;
    if (hasDetailsContent) {
      const summaryParts = [];
      if (progressTotal > 0) summaryParts.push(L(`观察中习惯 ${progressTotal} 组`, `${progressTotal} observing`));
      if (vSamples + oSamples > 0) summaryParts.push(L(`模型记录 ${vSamples + oSamples}`, `${vSamples + oSamples} outcomes`));
      if (recentGoals.length > 0) summaryParts.push(L(`目标 ${recentGoals.length}`, `${recentGoals.length} goals`));
      if (!summaryParts.length && legacySignals > 0) summaryParts.push(L(`历史信号 ${legacySignals} 条`, `${legacySignals} legacy signals`));

      const detailsEl = el("details", { class: "evo-details" }, [
        el("summary", { class: "evo-details-summary" }, [
          el("span", { text: L("学习进度与实测记录", "Learning Progress & Records") }),
          el("span", { class: "evo-details-meta tabular", text: summaryParts.join(" · ") }),
        ]),
      ]);
      if (state.evoDetailsOpen) detailsEl.open = true;
      detailsEl.addEventListener("toggle", () => {
        state.evoDetailsOpen = detailsEl.open;
      });

      const detailsBody = el("div", { class: "evo-details-body" });

      if (habitProgress.length > 0) {
        detailsBody.appendChild(
          el("div", {
            class: "gw-sub-head",
            text: L(`正在观察的习惯信号 (${habitProgress.length}/${progressTotal})`, `Observing Habits (${habitProgress.length}/${progressTotal})`),
          })
        );
        detailsBody.appendChild(
          el(
            "div",
            { class: "evo-lesson-list" },
            habitProgress.slice(0, 3).map((item) => {
              const dCnt = safeNum(item.distinct_days);
              const sCnt = safeNum(item.distinct_sessions);
              const dMin = Math.max(1, safeNum(item.min_days) || minDays);
              const sMin = Math.max(1, safeNum(item.min_sessions) || minSessions);
              const remD = Math.max(0, dMin - dCnt);
              const remS = Math.max(0, sMin - sCnt);
              const remHint =
                remD === 0 && remS === 0
                  ? L("已达标，待晋升", "Ready for inbox")
                  : L(
                      `还差 ${[remD > 0 ? `${remD}天` : "", remS > 0 ? `${remS}会话` : ""].filter(Boolean).join("+")}进收件箱`,
                      `${[remD > 0 ? `${remD}d` : "", remS > 0 ? `${remS} sess` : ""].filter(Boolean).join("+")} left`
                    );
              const pct = Math.max(8, Math.min(100, Math.round(Math.min(dCnt / dMin, sCnt / sMin) * 100)));
              const effText = item.preferred_effort ? `/${item.preferred_effort}` : "";
              return el("div", { class: "evo-lesson-row" }, [
                el("div", { class: "evo-lesson-body" }, [
                  el("div", { class: "evo-lesson-text" }, [
                    formatScopeChip(item),
                    el("span", { text: ` ${item.task_class} · ${item.chosen_model}${effText}` }),
                  ]),
                  el("div", { class: "evo-prog-row" }, [
                    el("span", { class: "evo-prog-bar" }, [
                      el("span", { class: "evo-prog-fill", style: `width:${pct}%;` }),
                    ]),
                    el("span", {
                      class: "evo-lesson-meta tabular",
                      text: L(
                        `${dCnt}/${dMin}天 · ${sCnt}/${sMin}会话 · ${remHint}`,
                        `${dCnt}/${dMin}d · ${sCnt}/${sMin} sess · ${remHint}`
                      ),
                    }),
                  ]),
                ]),
                el("div", { class: "evo-lesson-actions" }, [
                  el("button", {
                    class: "glass-btn",
                    type: "button",
                    disabled: busy,
                    title: L("跳过 3 天等待，立即固定为该项目已确认偏好", "Pin now as confirmed preference for this workspace"),
                    text: item.is_current_workspace === false ? L("固定到该项目", "Pin Project") : L("固定到本项目", "Pin Workspace"),
                    onClick: () => triggerMemoryAction("pin_pref", item.id, false),
                  }),
                ]),
              ]);
            })
          )
        );
      }

      if (legacySignals > 0) {
        detailsBody.appendChild(
          el("div", {
            class: "evo-legacy-note",
            text: L(
              `另有 ${legacySignals} 条历史旧口径信号（已安全隔离，不会自动晋升进收件箱）。`,
              `${legacySignals} legacy v1 signal(s) isolated (never auto-promoted to inbox).`
            ),
          })
        );
      }

      if (moTop.length > 0) {
        detailsBody.appendChild(
          el("div", {
            class: "gw-sub-head",
            text: L("模型实测与观察记录（Top 3）", "Model Outcomes (Top 3)"),
          })
        );
        detailsBody.appendChild(
          el(
            "div",
            { class: "evo-lesson-list" },
            moTop.slice(0, 3).map((m) => {
              const mv = safeNum(m.verified_samples);
              const moN = safeNum(m.observation_samples);
              const scoreText =
                mv > 0
                  ? L(
                      `实测 ${mv}（胜率 ${m.win_rate_pct}%）${moN > 0 ? ` · 观察 ${moN}` : ""}`,
                      `Verified ${mv} (${m.win_rate_pct}%)${moN > 0 ? ` · Obs ${moN}` : ""}`
                    )
                  : L(`观察 ${moN}（不计分）`, `Obs ${moN} (unscored)`);
              return el("div", { class: "evo-lesson-row" }, [
                el("div", { class: "evo-lesson-body" }, [
                  el("div", { class: "evo-lesson-text" }, [
                    formatScopeChip(m),
                    el("span", { text: ` ${m.model} · ${m.task_class}` }),
                  ]),
                  el("div", {
                    class: `evo-lesson-meta tabular${mv === 0 ? " evo-obs-muted" : ""}`,
                    text: `${m.role} · ${scoreText}`,
                  }),
                ]),
              ]);
            })
          )
        );
      }

      if (recentGoals.length > 0) {
        detailsBody.appendChild(
          el("div", {
            class: "gw-sub-head",
            text: L(`近期 Goal 闭环 (${recentGoals.length})`, `Recent Goals (${recentGoals.length})`),
          })
        );
        detailsBody.appendChild(
          el(
            "div",
            { class: "evo-lesson-list" },
            recentGoals.slice(0, 2).map((g) =>
              el("div", { class: "evo-lesson-row" }, [
                el("div", { class: "evo-lesson-body" }, [
                  el("div", { class: "evo-lesson-text", text: `${g.task_class || "goal"} · ${g.goal_id}` }),
                  el("div", {
                    class: "evo-lesson-meta tabular",
                    text: `${g.capability_level || "L2"} · ${g.verify_state || "unverified"} · ${L(`${safeNum(g.rounds_used)} 轮`, `${safeNum(g.rounds_used)} rounds`)}`,
                  }),
                ]),
              ])
            )
          )
        );
      }

      detailsEl.appendChild(detailsBody);
      container.appendChild(detailsEl);
    }

    // v1.4.0 Low-Noise Habit Inbox (max 3 items, ≥3 days & ≥2 sessions, 7d TTL, 30d mute)
    if (inbox.length) {
      container.appendChild(
        el("div", {
          class: "gw-sub-head",
          text: L(`习惯收件箱 · 待确认 (${inbox.length}/3)`, `Habit Inbox · Pending (${inbox.length}/3)`),
        })
      );
      container.appendChild(
        el(
          "div",
          { class: "evo-lesson-list" },
          inbox.map((item) =>
            el("div", { class: "evo-lesson-row" }, [
              el("div", { class: "evo-lesson-body" }, [
                el("div", { class: "evo-lesson-text", text: item.title || `${item.task_class} → ${item.preferred_model}` }),
                el("div", {
                  class: "evo-lesson-meta tabular",
                  text: L(
                    `跨 ${safeNum(item.support_days)} 天 · ${safeNum(item.support_sessions)} 会话 · ${safeNum(item.expires_in_days)} 天后自动过期`,
                    `${safeNum(item.support_days)} days · ${safeNum(item.support_sessions)} sessions · expires in ${safeNum(item.expires_in_days)}d`
                  ),
                }),
              ]),
              el("div", { class: "evo-lesson-actions" }, [
                el("button", {
                  class: "glass-btn primary",
                  type: "button",
                  disabled: busy,
                  text: L("应用当前项目", "Workspace"),
                  onClick: () => triggerMemoryAction("apply_pref", item.id, false),
                }),
                el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy,
                  text: L("提升至全局", "Global"),
                  onClick: () => triggerMemoryAction("apply_pref_global", item.id, false),
                }),
                el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy,
                  text: L("不再建议", "Mute 30d"),
                  onClick: () => triggerMemoryAction("mute_pref", item.id, false),
                }),
              ]),
            ])
          )
        )
      );
    }

    // Confirmed Active Preferences (Workspace / Global isolated)
    if (activePrefs.length) {
      container.appendChild(
        el("div", {
          class: "gw-sub-head",
          text: L(`已确认路由偏好 (${activePrefs.length})`, `Confirmed Preferences (${activePrefs.length})`),
        })
      );
      container.appendChild(
        el(
          "div",
          { class: "evo-lesson-list" },
          activePrefs.slice(0, 8).map((item) =>
            el("div", { class: "evo-lesson-row" }, [
              el("div", { class: "evo-lesson-body" }, [
                el("div", { class: "evo-lesson-text" }, [
                  formatScopeChip(item),
                  el("span", { text: ` ${item.title || `${item.task_class} → ${item.preferred_model}`}` }),
                ]),
                el("div", {
                  class: "evo-lesson-meta tabular",
                  text: `${item.task_class} · ${item.preferred_model}${item.preferred_effort ? `/${item.preferred_effort}` : ""} · ${L(`命中 ${safeNum(item.uses)} 次`, `${safeNum(item.uses)} hits`)}`,
                }),
              ]),
              el("div", { class: "evo-lesson-actions" }, [
                el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy,
                  text: L("遗忘", "Forget"),
                  onClick: () => triggerMemoryAction("forget_pref", item.id, false),
                }),
              ]),
            ])
          )
        )
      );
    }

    // Pending Candidate Lessons (explicit user approval gate!)
    if (cands.length) {
      container.appendChild(el("div", { class: "gw-sub-head", text: L(`待审核候选经验 (${cands.length})`, `Pending Candidate Lessons (${cands.length})`) }));
      container.appendChild(
        el(
          "div",
          { class: "evo-lesson-list" },
          cands.slice(0, 8).map((item) =>
            el("div", { class: "evo-lesson-row" }, [
              el("div", { class: "evo-lesson-body" }, [
                el("div", { class: "evo-lesson-text", text: item.text }),
                el("div", {
                  class: "evo-lesson-meta tabular",
                  text: `${item.task_class} · ${item.kind} · ${L(`支持 ${item.support}`, `support ${item.support}`)}`,
                }),
              ]),
              el("div", { class: "evo-lesson-actions" }, [
                el("button", {
                  class: "glass-btn primary",
                  type: "button",
                  disabled: busy,
                  text: L("批准", "Approve"),
                  onClick: () => triggerMemoryAction("promote", item.id, false),
                }),
                el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy,
                  text: L("驳回", "Reject"),
                  onClick: () => triggerMemoryAction("retire", item.id, true),
                }),
              ]),
            ])
          )
        )
      );
    }

    // Active Approved Lessons
    if (actives.length) {
      container.appendChild(el("div", { class: "gw-sub-head", text: L(`已生效经验 (${actives.length})`, `Active Verified Lessons (${actives.length})`) }));
      container.appendChild(
        el(
          "div",
          { class: "evo-lesson-list" },
          actives.slice(0, 8).map((item) =>
            el("div", { class: "evo-lesson-row" }, [
              el("div", { class: "evo-lesson-body" }, [
                el("div", { class: "evo-lesson-text", text: item.text }),
                el("div", {
                  class: "evo-lesson-meta tabular",
                  text: `${item.task_class} · ${item.kind} · ${L(`支持 ${item.support}`, `support ${item.support}`)}`,
                }),
              ]),
              el("div", { class: "evo-lesson-actions" }, [
                el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy,
                  text: L("停用", "Retire"),
                  onClick: () => triggerMemoryAction("retire", item.id, false),
                }),
              ]),
            ])
          )
        )
      );
    }
  }

  function renderSmartRoutingCard(container) {
    const rt = (state.runtime && state.runtime.routing) || {};
    const reg = (state.runtime && state.runtime.registry) || {};
    const policy = rt.policy || "balanced";
    const poolMode = rt.pool_mode || "unified";
    const lowPct = Number(rt.low_quota_threshold_pct || 15);
    const refreshHrs = Number(rt.auto_refresh_hours ?? 6);
    const busy = state.busyAction === "sync-models" || state.busyAction === "runtime";

    container.appendChild(
      el("div", { class: "settings-head" }, [
        el("div", { class: "settings-head-left" }, [
          el("span", { class: "settings-title", text: t("routingTitle") }),
          el("span", { class: "usage-pill", text: fmtSyncAgo(reg.updated_ts) }),
        ]),
        el("div", { class: "action-row" }, [
          el("button", {
            class: "glass-btn primary",
            type: "button",
            disabled: busy,
            text: state.busyAction === "sync-models" ? L("同步中…", "Syncing…") : L("↻ 同步最新模型", "↻ Sync Latest Models"),
            onClick: triggerSyncModels,
          }),
        ]),
      ])
    );

    if (state.routingBanner) {
      container.appendChild(
        el("div", {
          class: `notice-banner ${state.routingBanner.ok ? "ok" : "err"}`,
          "aria-live": "polite",
          text: state.routingBanner.text,
        })
      );
    }

    container.appendChild(
      el("div", { class: "pref-grid" }, [
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: L("自适应推理与选型策略", "Adaptive Routing Policy") }),
            el("div", {
              class: "pref-sub",
              text: L("按任务复杂度自动匹配高速/旗舰模型与思考强度", "Auto-matches fast/flagship tier & reasoning effort by complexity"),
            }),
          ]),
          el("div", { class: "seg-bar" }, [
            ...[
              ["eco", L("极速省额", "Eco")],
              ["balanced", L("智能均衡", "Balanced")],
              ["quality", L("最强深度", "Quality")],
            ].map(([k, lbl]) =>
              el("button", {
                class: "seg-btn" + (policy === k ? " active" : ""),
                type: "button",
                disabled: busy,
                text: lbl,
                onClick: () => saveRuntimePatch({ routing: { policy: k } }, { bannerKey: "routingBanner" }),
              })
            ),
          ]),
        ]),
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: L("渠道池混排策略", "Provider Pool Mode") }),
            el("div", {
              class: "pref-sub",
              text: L("控制订阅渠道与付费中转站在自动选型时的调度规则", "Controls how OAuth subscriptions and paid relays are ranked"),
            }),
          ]),
          el("div", { class: "seg-bar" }, [
            ...[
              ["unified", L("统一混排", "Unified")],
              ["subscription_first", L("订阅优先", "Sub First")],
              ["subscription_only", L("仅订阅", "Sub Only")],
            ].map(([k, lbl]) =>
              el("button", {
                class: "seg-btn" + (poolMode === k ? " active" : ""),
                type: "button",
                disabled: busy,
                text: lbl,
                onClick: () => saveRuntimePatch({ routing: { pool_mode: k } }, { bannerKey: "routingBanner" }),
              })
            ),
          ]),
        ]),
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: L("网关全请求自动补全推理等级", "Auto-Inject Gateway Effort") }),
            el("div", {
              class: "pref-sub",
              text: L("客户端未显式传 thinking/reasoning 时自动按复杂度补全，不支持时自动剥离重试", "Injects native reasoning effort when omitted; auto-strips & retries if rejected"),
            }),
          ]),
          el("button", {
            class: "glass-btn" + (rt.gateway_auto_effort !== false ? " active" : ""),
            type: "button",
            disabled: busy,
            text: rt.gateway_auto_effort !== false ? L("已开启", "Enabled") : L("仅虚拟模型", "Auto Only"),
            onClick: () =>
              saveRuntimePatch(
                { routing: { gateway_auto_effort: rt.gateway_auto_effort === false } },
                { bannerKey: "routingBanner" }
              ),
          }),
        ]),
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: L("余量降档与目录刷新", "Quota Downgrade & Sync") }),
            el("div", {
              class: "pref-sub",
              text: L(`余量低于 ${lowPct}% 自动降档或切健康通道 · 定时拉取最新模型`, `Downgrades below ${lowPct}% remaining · Periodic live catalog sync`),
            }),
          ]),
          el("div", { class: "pref-stack" }, [
            el("div", { class: "pref-mini-group" }, [
              el("span", { class: "pref-mini-lbl", text: L("低余量降档阈值（剩余 %）", "Low-quota threshold (% left)") }),
              el("div", { class: "seg-bar" }, [
                ...[10, 15, 20, 30].map((pct) =>
                  el("button", {
                    class: "seg-btn" + (lowPct === pct ? " active" : ""),
                    type: "button",
                    disabled: busy,
                    text: `${pct}%`,
                    onClick: () =>
                      saveRuntimePatch({ routing: { low_quota_threshold_pct: pct } }, { bannerKey: "routingBanner" }),
                  })
                ),
              ]),
            ]),
            el("div", { class: "pref-mini-group" }, [
              el("span", { class: "pref-mini-lbl", text: L("后台自动刷新周期", "Background sync interval") }),
              el("div", { class: "seg-bar" }, [
                ...[
                  [0, L("手动", "Off")],
                  [1, "1h"],
                  [6, "6h"],
                  [24, "24h"],
                ].map(([hrs, lbl]) =>
                  el("button", {
                    class: "seg-btn" + (refreshHrs === hrs ? " active" : ""),
                    type: "button",
                    disabled: busy,
                    text: lbl,
                    onClick: () =>
                      saveRuntimePatch({ routing: { auto_refresh_hours: hrs } }, { bannerKey: "routingBanner" }),
                  })
                ),
              ]),
            ]),
          ]),
        ]),
      ])
    );

    // Discovered latest catalog preview + virtual auto models
    const regProvs = Array.isArray(reg.providers) ? reg.providers.filter((p) => p.enabled !== false) : [];
    container.appendChild(
      el("div", { class: "gw-sub-head", text: L("本地网关智能虚拟模型（Cursor / Cline / SDK 直接填入即可自动选型）", "Gateway Virtual Auto Models (point any IDE/SDK here)") })
    );
    container.appendChild(
      el("div", { class: "reg-tiers" }, [
        ...["auto", "auto-fast", "auto-balanced", "auto-deep", "auto-code", "auto-review"].map((vm) =>
          el("span", { class: "reg-chip flagship", text: vm })
        ),
      ])
    );

    if (regProvs.length) {
      const uniqModels = safeNum(reg.unique_models);
      const totalSlots = safeNum(reg.total_models);
      const catHead =
        uniqModels > 0 && uniqModels !== totalSlots
          ? L(
              `已发现最新模型目录（共 ${uniqModels} 个唯一模型 · ${totalSlots} 渠道槽位）`,
              `Discovered Latest Models (${uniqModels} unique · ${totalSlots} provider slots)`
            )
          : L(
              `已发现最新模型目录（共 ${totalSlots} 个模型）`,
              `Discovered Latest Models (${totalSlots} models)`
            );
      container.appendChild(el("div", { class: "gw-sub-head", text: catHead }));
      container.appendChild(
        el(
          "div",
          { class: "reg-list" },
          regProvs.map((rp) => {
            const isCliSub =
              rp.billing_type === "subscription" ||
              ["antigravity_cli", "codex_cli", "claude_cli", "gemini_cli"].includes(String(rp.kind || ""));
            const isLocal = rp.billing_type === "local" || String(rp.kind || "").includes("ollama");
            const kindBadge = isCliSub
              ? L("CLI · 订阅", "CLI · Sub")
              : isLocal
                ? L("本地", "Local")
                : L("API · 中转", "API · Relay");
            return el("div", { class: "reg-row" }, [
              el("div", { class: "reg-name-wrap" }, [
                el("span", {
                  class: "reg-name",
                  text: L(
                    `${rp.display_name || rp.provider_id} · ${rp.model_count || 0} 个模型`,
                    `${rp.display_name || rp.provider_id} · ${rp.model_count || 0} models`
                  ),
                }),
                el("span", {
                  class: "reg-kind-pill " + (isCliSub ? "sub" : isLocal ? "" : "api"),
                  text: kindBadge,
                  title: `provider_id: ${rp.provider_id || ""} · kind: ${rp.kind || ""}`,
                }),
              ]),
              el("div", { class: "reg-tiers" }, [
                rp.flagship ? el("span", { class: "reg-chip flagship", text: `★ ${rp.flagship}`, title: rp.flagship }) : null,
                rp.fast && rp.fast !== rp.flagship ? el("span", { class: "reg-chip fast", text: `⚡ ${rp.fast}`, title: rp.fast }) : null,
                !rp.flagship ? el("span", { class: "reg-chip", text: L("待同步", "Pending sync") }) : null,
              ]),
            ]);
          })
        )
      );
    }
  }

  async function fetchUsageFiltered(nextSource = state.usageSource, nextYear = state.usageYear) {
    state.usageSource = nextSource;
    state.usageYear = nextYear;
    state.confirmResetUsage = false;
    if (!bridge.getUsageStats) {
      renderSettings();
      return;
    }
    const epoch = ++state.usageFetchEpoch;
    state.busyAction = "usage-filter";
    renderSettings();
    try {
      const res = await bridge.getUsageStats({ sourceFilter: nextSource, year: nextYear });
      if (epoch !== state.usageFetchEpoch) return;
      if (res && res.usage) {
        state.usageStats = res.usage;
        state.usageBanner = null;
      }
      if (res && res.codex_linkage) {
        state.codexLinkage = res.codex_linkage;
      }
      if (res && res.antigravity_linkage) {
        state.antigravityLinkage = res.antigravity_linkage;
      }
    } catch (err) {
      if (epoch === state.usageFetchEpoch) {
        state.usageBanner = { ok: false, text: String(err && err.message ? err.message : err) };
      }
    } finally {
      if (epoch === state.usageFetchEpoch) {
        state.busyAction = "";
        if (state.view === "settings") safeRenderSettings();
      }
    }
  }

  async function triggerImportCodexHistory() {
    if (!bridge.importCodexHistory) return;
    state.busyAction = "import-codex";
    state.usageBanner = null;
    state.codexBanner = null;
    renderSettings();
    try {
      const res = await bridge.importCodexHistory();
      if (res && res.ok === false) {
        const msg = res.error || L("导入 Codex 历史日志失败", "Failed to import Codex history");
        state.usageBanner = { ok: false, text: msg };
        state.codexBanner = { ok: false, text: msg };
      } else {
        if (res && res.codex_linkage) state.codexLinkage = res.codex_linkage;
        if (res && res.antigravity_linkage) state.antigravityLinkage = res.antigravity_linkage;
        const imp = (res && res.import_result) || {};
        const added = safeNum(imp.events_inserted);
        const toks = safeNum(imp.tokens_added);
        const msg =
          added > 0
            ? L(
                `已安全导入 ${added} 条 Codex 会话记录（+${fmtTokensCodex(toks)} tokens，自动幂等去重）。`,
                `Imported ${added} Codex session records (+${fmtTokensCodex(toks)} tokens, idempotently deduplicated).`
              )
            : L("所有历史 Codex 日志均已同步，无需重复导入。", "All Codex session logs are already imported (0 duplicates).");
        state.usageBanner = { ok: true, text: msg };
        state.codexBanner = { ok: true, text: msg };
        if (bridge.getUsageStats) {
          const fresh = await bridge.getUsageStats({ sourceFilter: state.usageSource, year: state.usageYear });
          if (fresh && fresh.usage) state.usageStats = fresh.usage;
          if (fresh && fresh.codex_linkage) state.codexLinkage = fresh.codex_linkage;
          if (fresh && fresh.antigravity_linkage) state.antigravityLinkage = fresh.antigravity_linkage;
        } else if (res && res.usage) {
          state.usageStats = res.usage;
        }
      }
    } catch (err) {
      const msg = String(err && err.message ? err.message : err);
      state.usageBanner = { ok: false, text: msg };
      state.codexBanner = { ok: false, text: msg };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") safeRenderSettings();
    }
  }

  async function triggerImportAntigravityHistory() {
    if (!bridge.importAntigravityHistory) return;
    state.busyAction = "import-antigravity";
    state.usageBanner = null;
    state.agyBanner = null;
    renderSettings();
    try {
      const res = await bridge.importAntigravityHistory();
      if (res && res.ok === false) {
        const msg = res.error || L("导入 Antigravity 对话记录失败", "Failed to import Antigravity transcripts");
        state.usageBanner = { ok: false, text: msg };
        state.agyBanner = { ok: false, text: msg };
      } else {
        if (res && res.antigravity_linkage) state.antigravityLinkage = res.antigravity_linkage;
        if (res && res.codex_linkage) state.codexLinkage = res.codex_linkage;
        const imp = (res && res.import_result) || {};
        const added = safeNum(imp.events_inserted);
        const toks = safeNum(imp.tokens_added);
        const msg =
          added > 0
            ? L(
                `已安全导入 ${added} 条 Antigravity (Gemini/Claude) 真实记录（+${fmtTokensCodex(toks)} tokens，已自动去重并跳过内部协作重复计费）。`,
                `Imported ${added} Antigravity (Gemini/Claude) records (+${fmtTokensCodex(toks)} tokens, deduplicated).`
              )
            : L(
                "所有历史 Antigravity 对话记录均已同步，无需重复导入。",
                "All Antigravity transcripts are already imported (0 duplicates)."
              );
        state.usageBanner = { ok: true, text: msg };
        state.agyBanner = { ok: true, text: msg };
        if (bridge.getUsageStats) {
          const fresh = await bridge.getUsageStats({ sourceFilter: state.usageSource, year: state.usageYear });
          if (fresh && fresh.usage) state.usageStats = fresh.usage;
          if (fresh && fresh.antigravity_linkage) state.antigravityLinkage = fresh.antigravity_linkage;
          if (fresh && fresh.codex_linkage) state.codexLinkage = fresh.codex_linkage;
        } else if (res && res.usage) {
          state.usageStats = res.usage;
        }
      }
    } catch (err) {
      const msg = String(err && err.message ? err.message : err);
      state.usageBanner = { ok: false, text: msg };
      state.agyBanner = { ok: false, text: msg };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") safeRenderSettings();
    }
  }

  function renderUsageStatsCard(container) {
    hideHmTip();
    const emptyBucket = {
      requests: 0,
      input_tokens: 0,
      output_tokens: 0,
      reasoning_tokens: 0,
      cached_tokens: 0,
      total_tokens: 0,
      cache_hit_pct: 0,
      estimated_requests: 0,
      by_model: [],
      by_provider: [],
    };
    const us = state.usageStats || {
      day: localTodayStr(),
      source_filter: state.usageSource || "all",
      year: state.usageYear,
      available_years: [new Date().getFullYear()],
      source_totals: { all: 0, dual: 0, codex: 0 },
      today: { ...emptyBucket },
      week: { ...emptyBucket },
      all_time: { ...emptyBucket },
      daily_trend: [],
      activity: null,
    };
    const allBucket = us.all_time || emptyBucket;
    const act = us.activity || {};
    const ins = act.insights || {};
    const rawPeriod = state.usagePeriod || "daily";
    const viewTab =
      rawPeriod === "weekly" || rawPeriod === "week"
        ? "weekly"
        : rawPeriod === "cumulative" || rawPeriod === "all_time"
          ? "cumulative"
          : "daily";
    const activeSource = state.usageSource || us.source_filter || "all";
    const activeYear = state.usageYear;
    const availYears =
      Array.isArray(us.available_years) && us.available_years.length
        ? us.available_years
        : [new Date().getFullYear()];
    const clink = state.codexLinkage || (state.runtime && state.runtime.codex_linkage) || null;
    const alink = state.antigravityLinkage || (state.runtime && state.runtime.antigravity_linkage) || null;

    const allTotalTok = safeNum(allBucket.total_tokens);
    const allReqs = safeNum(allBucket.requests);
    const peakObj = act.peak_day || { day: "", tokens: 0, requests: 0 };
    const peakTok = safeNum(peakObj.tokens);
    const curStreak = safeNum(act.current_streak_days);
    const maxStreak = safeNum(act.longest_streak_days);
    const cachePct = safeNum(ins.cache_hit_pct ?? allBucket.cache_hit_pct);
    const hasAnyAllTime = allTotalTok > 0 || allReqs > 0 || safeNum((us.source_totals || {}).all) > 0;
    const gwAddr = (state.runtime && state.runtime.gateway && state.runtime.gateway.addr) || "127.0.0.1:17420";
    const isBusy =
      state.busyAction === "usage-filter" ||
      state.busyAction === "import-codex" ||
      state.busyAction === "import-antigravity" ||
      state.busyAction === "import-all" ||
      state.busyAction === "reset-usage";
    const unimportedAgy = safeNum(
      alink && (alink.unimported_files_count ?? (alink.unimported_history_available ? alink.transcript_files_count : 0))
    );
    const unimportedCodex = safeNum(
      clink && (clink.unimported_files_count ?? (clink.unimported_history_available ? clink.session_files_count : 0))
    );
    const hasAnyLocalHistoryFiles =
      safeNum(alink && alink.transcript_files_count) > 0 || safeNum(clink && clink.session_files_count) > 0;
    const totalUnimportedFiles = unimportedAgy + unimportedCodex;

    const triggerImportAvailableHistory = async () => {
      if (isBusy) return;
      const doAgy =
        Boolean(bridge.importAntigravityHistory) &&
        (unimportedAgy > 0 || (totalUnimportedFiles === 0 && safeNum(alink && alink.transcript_files_count) > 0));
      const doCodex =
        Boolean(bridge.importCodexHistory) &&
        (unimportedCodex > 0 || (totalUnimportedFiles === 0 && safeNum(clink && clink.session_files_count) > 0));
      if (doAgy && !doCodex) {
        await triggerImportAntigravityHistory();
        return;
      }
      if (doCodex && !doAgy) {
        await triggerImportCodexHistory();
        return;
      }
      if (!doAgy && !doCodex) return;
      state.busyAction = "import-all";
      state.usageBanner = null;
      renderSettings();
      let totalInserted = 0;
      let totalTokens = 0;
      const errs = [];
      try {
        try {
          const rA = await bridge.importAntigravityHistory();
          if (rA && rA.ok === false) errs.push(rA.error || "Antigravity");
          else if (rA && rA.import_result) {
            totalInserted += safeNum(rA.import_result.events_inserted);
            totalTokens += safeNum(rA.import_result.tokens_added);
          }
          if (rA && rA.antigravity_linkage) state.antigravityLinkage = rA.antigravity_linkage;
        } catch (e) {
          errs.push(String(e && e.message ? e.message : e));
        }
        try {
          const rC = await bridge.importCodexHistory();
          if (rC && rC.ok === false) errs.push(rC.error || "Codex");
          else if (rC && rC.import_result) {
            totalInserted += safeNum(rC.import_result.events_inserted);
            totalTokens += safeNum(rC.import_result.tokens_added);
          }
          if (rC && rC.codex_linkage) state.codexLinkage = rC.codex_linkage;
        } catch (e) {
          errs.push(String(e && e.message ? e.message : e));
        }
        if (bridge.getUsageStats) {
          const epoch = ++state.usageFetchEpoch;
          const fresh = await bridge.getUsageStats({ sourceFilter: state.usageSource, year: state.usageYear });
          if (epoch === state.usageFetchEpoch && fresh) {
            if (fresh.usage) state.usageStats = fresh.usage;
            if (fresh.codex_linkage) state.codexLinkage = fresh.codex_linkage;
            if (fresh.antigravity_linkage) state.antigravityLinkage = fresh.antigravity_linkage;
          }
        }
        if (errs.length) {
          state.usageBanner = { ok: false, text: errs.join(" · ") };
        } else if (totalInserted > 0) {
          state.usageBanner = {
            ok: true,
            text: L(
              `已安全导入 ${totalInserted} 条历史记录（+${fmtTokensCodex(totalTokens)} tokens，自动幂等去重）。`,
              `Imported ${totalInserted} historical records (+${fmtTokensCodex(totalTokens)} tokens, deduplicated).`
            ),
          };
        } else {
          state.usageBanner = {
            ok: true,
            text: L("本机所有历史日志均已同步，无需重复导入。", "All local historical logs are already imported."),
          };
        }
      } finally {
        state.busyAction = "";
        if (state.view === "settings") safeRenderSettings();
      }
    };

    // Card header + source filter tabs + permanent import entry + clear controls
    container.appendChild(
      el("div", { class: "settings-head" }, [
        el("div", { class: "settings-head-left" }, [
          el("span", { class: "settings-title", text: t("usageTitle") }),
          el("div", { class: "cdx-text-tabs", style: "margin-left:8px;" }, [
            ...[
              ["all", L("全部", "All")],
              ["antigravity", "Antigravity"],
              ["codex", "Codex"],
              ["dual", "Dual AI"],
            ].map(([k, lbl]) =>
              el("button", {
                class: "cdx-text-tab" + (activeSource === k ? " active" : ""),
                type: "button",
                disabled: isBusy,
                text: lbl,
                onClick: () => fetchUsageFiltered(k, activeYear),
              })
            ),
          ]),
        ]),
        el("div", { class: "action-row" }, [
          !state.confirmResetUsage && hasAnyLocalHistoryFiles && (bridge.importAntigravityHistory || bridge.importCodexHistory)
            ? el("button", {
                class: "glass-btn" + (totalUnimportedFiles > 0 ? " active" : ""),
                type: "button",
                disabled: isBusy,
                title: L("只读同步本机 Antigravity 与 Codex 历史日志（自动幂等去重）", "Read-only sync of local Antigravity & Codex logs (idempotent)"),
                text:
                  state.busyAction === "import-all" ||
                  state.busyAction === "import-antigravity" ||
                  state.busyAction === "import-codex"
                    ? L("导入中…", "Importing…")
                    : totalUnimportedFiles > 0
                      ? L(`导入历史 (${totalUnimportedFiles})`, `Import (${totalUnimportedFiles})`)
                      : L("同步历史", "Sync Logs"),
                onClick: triggerImportAvailableHistory,
              })
            : null,
          ...(state.confirmResetUsage
            ? [
                el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: state.busyAction === "reset-usage",
                  text: L("取消", "Cancel"),
                  onClick: () => {
                    state.confirmResetUsage = false;
                    renderSettings();
                  },
                }),
                el("button", {
                  class: "glass-btn danger",
                  type: "button",
                  disabled: state.busyAction === "reset-usage",
                  text: state.busyAction === "reset-usage" ? L("清空中…", "Clearing…") : L("确认清空全部", "Confirm Clear All"),
                  onClick: triggerResetUsage,
                }),
              ]
            : [
                el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: !hasAnyAllTime || isBusy,
                  text: L("清空", "Clear"),
                  onClick: () => {
                    state.confirmResetUsage = true;
                    renderSettings();
                  },
                }),
              ]),
        ]),
      ])
    );

    if (state.usageBanner) {
      container.appendChild(
        el("div", {
          class: `notice-banner ${state.usageBanner.ok ? "ok" : "err"}`,
          "aria-live": "polite",
          text: state.usageBanner.text,
        })
      );
    }

    // One-time non-blocking Antigravity (Gemini/Claude) historical transcript import banner
    if (alink && alink.unimported_history_available && !state.agyBanner) {
      const agyCount = unimportedAgy || safeNum(alink.transcript_files_count);
      container.appendChild(
        el("div", { class: "cdx-import-bar" }, [
          el("span", {
            class: "cdx-import-text",
            text: L(
              `检测到本机 ${agyCount} 份 Antigravity (Gemini / Claude) 官方对话日志，是否只读导入真实 Token 与缓存命中统计？（绝不存储对话内容，自动去重）`,
              `Detected ${agyCount} local Antigravity (Gemini / Claude) transcripts. Import real token & cache stats read-only?`
            ),
          }),
          el("div", { class: "action-row" }, [
            el("button", {
              class: "glass-btn primary",
              type: "button",
              disabled: isBusy,
              text: state.busyAction === "import-antigravity" ? L("导入中…", "Importing…") : L("导入 Antigravity 记录", "Import Antigravity"),
              onClick: triggerImportAntigravityHistory,
            }),
            el("button", {
              class: "glass-btn",
              type: "button",
              disabled: isBusy,
              text: L("忽略", "Dismiss"),
              onClick: () => {
                if (state.antigravityLinkage) state.antigravityLinkage.unimported_history_available = false;
                saveRuntimePatch({ sync: { antigravity_history_dismissed: true } }, { bannerKey: "usageBanner" });
              },
            }),
          ]),
        ])
      );
    }

    // One-time non-blocking Codex historical log import banner
    if (clink && clink.unimported_history_available && !state.codexBanner) {
      const dr = clink.date_range;
      const rangeZh = dr && dr.min_day && dr.max_day ? `（${dr.min_day.slice(5)} ~ ${dr.max_day.slice(5)}）` : "";
      const rangeEn = dr && dr.min_day && dr.max_day ? ` (${dr.min_day.slice(5)} – ${dr.max_day.slice(5)})` : "";
      const codexCount = unimportedCodex || safeNum(clink.session_files_count);
      container.appendChild(
        el("div", { class: "cdx-import-bar" }, [
          el("span", {
            class: "cdx-import-text",
            text: L(
              `检测到本机 ${codexCount} 个 Codex 会话日志${rangeZh}，是否只读导入到全年热力图？（只读解析，绝不修改 config.toml）`,
              `Detected ${codexCount} local Codex session logs${rangeEn}. Import read-only into the annual heatmap?`
            ),
          }),
          el("div", { class: "action-row" }, [
            el("button", {
              class: "glass-btn primary",
              type: "button",
              disabled: isBusy,
              text: state.busyAction === "import-codex" ? L("导入中…", "Importing…") : L("导入 Codex 日志", "Import Codex"),
              onClick: triggerImportCodexHistory,
            }),
            el("button", {
              class: "glass-btn",
              type: "button",
              disabled: isBusy,
              text: L("忽略", "Dismiss"),
              onClick: () => {
                if (state.codexLinkage) state.codexLinkage.unimported_history_available = false;
                saveRuntimePatch({ sync: { codex_history_dismissed: true } }, { bannerKey: "usageBanner" });
              },
            }),
          ]),
        ])
      );
    }

    // 1. Codex Desktop-style 5-Column Minimal KPI Summary Strip
    const estPct = safeNum(ins.estimated_pct);
    const kpiItems = [
      {
        val: allTotalTok > 0 ? fmtTokensCodex(allTotalTok) : "—",
        lbl: L("累计 Token", "Total tokens"),
        title:
          allTotalTok > 0
            ? L(
                `累计 ${fmtExactTokens(allTotalTok)} tokens（输入 ${fmtExactTokens(allBucket.input_tokens)} · 输出 ${fmtExactTokens(allBucket.output_tokens)}）`,
                `Total ${fmtExactTokens(allTotalTok)} tokens (In ${fmtExactTokens(allBucket.input_tokens)} · Out ${fmtExactTokens(allBucket.output_tokens)})`
              )
            : L("暂无记录", "No data yet"),
      },
      {
        val: peakTok > 0 ? fmtTokensCodex(peakTok) : "—",
        lbl: L("峰值 Token", "Peak day"),
        title: peakTok > 0 ? `${peakObj.day || ""}: ${fmtExactTokens(peakTok)} tokens` : L("暂无记录", "No data yet"),
      },
      {
        val: safeNum(allBucket.input_tokens) > 0 ? `${cachePct}%` : "—",
        lbl: L("缓存命中", "Cache hit"),
        title: L(`累计缓存命中 ${fmtExactTokens(allBucket.cached_tokens)} tokens`, `Cached ${fmtExactTokens(allBucket.cached_tokens)} tokens`),
      },
      {
        val: curStreak > 0 ? L(`${curStreak} 天`, `${curStreak}d`) : L("0 天", "0d"),
        lbl: L("当前连续", "Current streak"),
        title: L(`最近连续活跃 ${curStreak} 天`, `Active ${curStreak} consecutive days`),
      },
      {
        val: maxStreak > 0 ? L(`${maxStreak} 天`, `${maxStreak}d`) : L("0 天", "0d"),
        lbl: L("最长连续", "Longest streak"),
        title: L(`历史最长连续活跃 ${maxStreak} 天`, `Longest active streak: ${maxStreak} days`),
      },
    ];
    container.appendChild(
      el(
        "div",
        { class: "cdx-kpi-strip" },
        kpiItems.map((k) =>
          el("div", { class: "cdx-kpi", title: k.title }, [
            el("div", { class: "cdx-kpi-val tabular", text: k.val }),
            el("div", { class: "cdx-kpi-lbl", text: k.lbl }),
          ])
        )
      )
    );

    // 2. Codex Desktop-style "Token 活动" Header + Year Switcher (近一年 / 2026) + Text Tabs (每日 / 每周 / 累计)
    const yearBtns = [
      el("button", {
        class: "cdx-text-tab" + (activeYear === null ? " active" : ""),
        type: "button",
        disabled: isBusy,
        text: L("近一年", "1Y"),
        onClick: () => fetchUsageFiltered(activeSource, null),
      }),
      ...availYears.slice(0, 3).map((yr) =>
        el("button", {
          class: "cdx-text-tab tabular" + (activeYear === yr ? " active" : ""),
          type: "button",
          disabled: isBusy,
          text: String(yr),
          onClick: () => fetchUsageFiltered(activeSource, yr),
        })
      ),
    ];
    container.appendChild(
      el("div", { class: "cdx-act-head" }, [
        el("span", { class: "cdx-act-title", text: L("Token 活动", "Token activity") }),
        el("div", { class: "cdx-act-right" }, [
          el("div", { class: "cdx-text-tabs" }, yearBtns),
          el("span", { class: "cdx-tab-sep" }),
          el("div", { class: "cdx-text-tabs" }, [
            ...[
              ["daily", L("每日", "Daily")],
              ["weekly", L("每周", "Weekly")],
              ["cumulative", L("累计", "Total")],
            ].map(([k, lbl]) =>
              el("button", {
                class: "cdx-text-tab" + (viewTab === k ? " active" : ""),
                type: "button",
                text: lbl,
                onClick: () => {
                  state.usagePeriod = k;
                  state.confirmResetUsage = false;
                  renderSettings();
                },
              })
            ),
          ]),
        ]),
      ])
    );

    // 3. Activity Body: Full-Year 52/53/54-Week Dot Heatmap | Weekly 12-Week Bar Trend | Cumulative Breakdown
    if (viewTab === "daily") {
      const hmDays =
        Array.isArray(act.heatmap_days) && act.heatmap_days.length >= 28
          ? act.heatmap_days
          : buildFallbackHeatmapDays(53);
      const weeksCount = Math.max(1, Math.ceil(hmDays.length / 7));
      const monthNamesEn = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
      const monthCells = [];
      let prevMonth = -1;
      let lastLabeledCol = -10;
      const lastDayObj = hmDays[hmDays.length - 1];
      const lastMonNum = lastDayObj && lastDayObj.day ? Number(String(lastDayObj.day).split("-")[1]) : -1;

      for (let w = 0; w < weeksCount; w++) {
        // Inspect the 7 days of this column to catch exact month start (day === 1) or first in-year day
        let colMonth = -1;
        let isExactFirst = false;
        for (let r = 0; r < 7; r++) {
          const cell = hmDays[w * 7 + r];
          if (!cell || !cell.day || cell.out_of_year) continue;
          const parts = String(cell.day).split("-");
          const mNum = Number(parts[1] || 0);
          const dNum = Number(parts[2] || 0);
          if (dNum === 1) {
            colMonth = mNum;
            isExactFirst = true;
            break;
          }
          if (colMonth === -1 && mNum >= 1 && mNum <= 12) colMonth = mNum;
        }
        let lbl = "";
        const skipLeadingDup = activeYear === null && w <= 1 && colMonth === lastMonNum;
        if (colMonth >= 1 && colMonth <= 12 && (isExactFirst || colMonth !== prevMonth)) {
          if (!skipLeadingDup && w - lastLabeledCol >= 3) {
            lbl = state.lang === "en-US" ? monthNamesEn[colMonth - 1] : `${colMonth}月`;
            lastLabeledCol = w;
          }
          prevMonth = colMonth;
        }
        monthCells.push(el("span", { class: "cdx-hm-month", text: lbl }));
      }

      const buildDotTip = (d) => {
        if (d.out_of_year) return "";
        if (d.future) return String(d.day || "");
        const dTok = safeNum(d.total_tokens);
        const dReq = safeNum(d.requests);
        const lines = [
          L(`${d.day} · ${fmtExactTokens(dTok)} tokens（${dReq} 次）`, `${d.day} · ${fmtExactTokens(dTok)} tokens (${dReq} runs)`),
        ];
        const dualT = safeNum(d.dual_tokens);
        const codexT = safeNum(d.codex_tokens);
        const agyT = safeNum(d.agy_tokens);
        const dIn = safeNum(d.input_tokens);
        const dCac = safeNum(d.cached_tokens);
        const parts = [];
        if (activeSource === "all" && (dualT > 0 || codexT > 0 || agyT > 0)) {
          if (agyT > 0) parts.push(`Antigravity ${fmtTokensCodex(agyT)}`);
          if (codexT > 0) parts.push(`Codex ${fmtTokensCodex(codexT)}`);
          if (dualT > 0) parts.push(`Dual AI ${fmtTokensCodex(dualT)}`);
        }
        if (dIn > 0 && dCac > 0) {
          parts.push(L(`缓存 ${Math.round((dCac / dIn) * 100)}%`, `Cache ${Math.round((dCac / dIn) * 100)}%`));
        }
        if (parts.length) lines.push(parts.join(" · "));
        return lines.join("\n");
      };

      container.appendChild(
        el("div", { class: "cdx-hm-wrap", style: `--hm-weeks:${weeksCount}` }, [
          el("div", { class: "cdx-hm-scroll", onScroll: hideHmTip }, [
            el("div", { class: "cdx-hm-inner" }, [
              el(
                "div",
                { class: "cdx-hm-grid" },
                hmDays.map((d) => {
                  const lvl = Math.max(0, Math.min(4, Math.round(safeNum(d.level))));
                  const dotCls =
                    "cdx-hm-dot" +
                    (lvl > 0 ? ` l${lvl}` : "") +
                    (d.future ? " future" : "") +
                    (d.out_of_year ? " out" : "");
                  const tipTxt = buildDotTip(d);
                  return el("div", {
                    class: dotCls,
                    "aria-label": tipTxt || undefined,
                    onMouseenter: tipTxt ? (e) => showHmTip(e.currentTarget, tipTxt) : undefined,
                    onMouseleave: tipTxt ? hideHmTip : undefined,
                  });
                })
              ),
              el("div", { class: "cdx-hm-months" }, monthCells),
            ]),
          ]),
        ])
      );
    } else if (viewTab === "weekly") {
      const weeks = Array.isArray(act.weekly_trend) && act.weekly_trend.length ? act.weekly_trend.slice(-12) : [];
      const maxWk = Math.max(1, ...weeks.map((w) => safeNum(w.total_tokens)));
      container.appendChild(
        el(
          "div",
          { class: "cdx-week-spark" },
          (weeks.length ? weeks : Array.from({ length: 12 }, (_, i) => ({ week_start: "", label: `W${i + 1}`, total_tokens: 0, requests: 0 }))).map((w) => {
            const wTok = safeNum(w.total_tokens);
            const wReq = safeNum(w.requests);
            const hPct = wTok > 0 ? Math.min(100, Math.max(12, Math.round((wTok / maxWk) * 100))) : 6;
            return el(
              "div",
              {
                class: "usage-spark-col",
                title: L(
                  `${w.week_start || w.label} 周：${fmtExactTokens(wTok)} tokens（${wReq} 次调用）`,
                  `Week of ${w.week_start || w.label}: ${fmtExactTokens(wTok)} tokens (${wReq} calls)`
                ),
              },
              [
                el("div", { class: "usage-spark-track" }, [
                  el("div", { class: "cdx-week-bar" + (wTok <= 0 ? " zero" : ""), style: `height:${hPct}%` }),
                ]),
                el("span", { class: "usage-spark-day tabular", text: String(w.label || "") }),
              ]
            );
          })
        )
      );
    } else {
      // Cumulative view: 4-segment glass distribution bar + 4-cell breakdown
      const inTok = safeNum(allBucket.input_tokens);
      const outTok = safeNum(allBucket.output_tokens);
      const reaTok = safeNum(allBucket.reasoning_tokens);
      const cacTok = safeNum(allBucket.cached_tokens);
      const uncachedIn = Math.max(0, inTok - cacTok);
      const directOut = Math.max(0, outTok - reaTok);
      const barTotal = Math.max(1, uncachedIn + cacTok + reaTok + directOut);
      container.appendChild(
        el("div", { class: "usage-bar" }, [
          el("div", { class: "usage-seg in", style: `width:${allTotalTok ? (uncachedIn / barTotal) * 100 : 0}%`, title: L(`新增输入 ${fmtExactTokens(uncachedIn)}`, `Fresh Input ${fmtExactTokens(uncachedIn)}`) }),
          el("div", { class: "usage-seg cache", style: `width:${allTotalTok ? (cacTok / barTotal) * 100 : 0}%`, title: L(`缓存命中 ${fmtExactTokens(cacTok)}`, `Cached ${fmtExactTokens(cacTok)}`) }),
          el("div", { class: "usage-seg reason", style: `width:${allTotalTok ? (reaTok / barTotal) * 100 : 0}%`, title: L(`推理思考 ${fmtExactTokens(reaTok)}`, `Reasoning ${fmtExactTokens(reaTok)}`) }),
          el("div", { class: "usage-seg out", style: `width:${allTotalTok ? (directOut / barTotal) * 100 : 0}%`, title: L(`正文输出 ${fmtExactTokens(directOut)}`, `Output ${fmtExactTokens(directOut)}`) }),
        ])
      );
      container.appendChild(
        el("div", { class: "usage-grid" }, [
          el("div", { class: "usage-cell", title: `${fmtExactTokens(inTok)} tokens` }, [
            el("div", { class: "usage-cell-lbl" }, [el("span", { class: "usage-dot in" }), el("span", { text: L("输入", "Input") })]),
            el("div", { class: "usage-cell-val tabular", text: fmtTokensCodex(inTok) }),
          ]),
          el("div", { class: "usage-cell", title: `${fmtExactTokens(outTok)} tokens` }, [
            el("div", { class: "usage-cell-lbl" }, [el("span", { class: "usage-dot out" }), el("span", { text: L("输出", "Output") })]),
            el("div", { class: "usage-cell-val tabular", text: fmtTokensCodex(outTok) }),
          ]),
          el("div", { class: "usage-cell", title: `${fmtExactTokens(reaTok)} tokens` }, [
            el("div", { class: "usage-cell-lbl" }, [el("span", { class: "usage-dot reason" }), el("span", { text: L("思考", "Reasoning") })]),
            el("div", { class: "usage-cell-val tabular", text: fmtTokensCodex(reaTok) }),
          ]),
          el("div", { class: "usage-cell", title: `${fmtExactTokens(cacTok)} tokens` }, [
            el("div", { class: "usage-cell-lbl" }, [el("span", { class: "usage-dot cache" }), el("span", { text: L("缓存", "Cached") })]),
            el("div", { class: "usage-cell-val tabular", text: fmtTokensCodex(cacTok) }),
          ]),
        ])
      );
    }

    // 4. Codex Desktop-style Two-Column Bottom: Activity insights (Left) + Most used models/providers (Right)
    const topEffort = ins.most_used_effort;
    const isInferredEff = Boolean(topEffort && topEffort.inferred);
    const effortDisplay =
      topEffort && topEffort.effort
        ? `${formatEffortLabel(topEffort.effort)} · ${safeNum(topEffort.pct)}%${isInferredEff ? L(" (推断)", " (est)") : ""}`
        : "—";
    const fastDisplay =
      ins.fast_mode_pct !== null && ins.fast_mode_pct !== undefined
        ? `${safeNum(ins.fast_mode_pct)}%`
        : "—";
    const insightRows = [
      { key: L("高速模式占比", "Fast Mode"), val: fastDisplay, inferred: false, tip: "" },
      {
        key: L("最常用推理等级", "Most used reasoning"),
        val: effortDisplay,
        inferred: isInferredEff,
        tip: isInferredEff
          ? L("由模型名末尾后缀只读推断（旧版本调用未采集推理等级）", "Inferred read-only from model suffix (legacy calls omitted effort)")
          : "",
      },
      { key: L("已用模型数", "Models explored"), val: String(safeNum(ins.models_explored ?? (allBucket.by_model || []).length)), inferred: false, tip: "" },
      { key: L("已用渠道数", "Providers used"), val: String(safeNum(ins.providers_explored ?? (allBucket.by_provider || []).length)), inferred: false, tip: "" },
      {
        key: L("计费 / 协作调用", "Tracked calls"),
        val:
          estPct > 0
            ? L(`${fmtExactTokens(allReqs)}（含估算 ${estPct}%）`, `${fmtExactTokens(allReqs)} (${estPct}% est.)`)
            : fmtExactTokens(allReqs),
        inferred: false,
        tip: "",
      },
    ];

    const topItems = (state.usageGroup === "provider" ? allBucket.by_provider : allBucket.by_model) || [];
    const dotClasses = ["", " c1", " c2", " c3", " c4"];

    container.appendChild(
      el("div", { class: "cdx-bottom-grid" }, [
        el("div", { class: "cdx-panel" }, [
          el("div", { class: "cdx-panel-head" }, [
            el("span", { class: "cdx-panel-title", text: L("活动洞察", "Activity insights") }),
          ]),
          el(
            "div",
            { class: "cdx-kv-list" },
            insightRows.map((row) =>
              el("div", { class: "cdx-kv-row", title: row.tip || undefined }, [
                el("span", { class: "cdx-kv-key", text: row.key }),
                el("span", { class: "cdx-kv-val tabular" + (row.inferred ? " inferred" : ""), text: row.val }),
              ])
            )
          ),
        ]),
        el("div", { class: "cdx-panel" }, [
          el("div", { class: "cdx-panel-head" }, [
            el("span", {
              class: "cdx-panel-title",
              text:
                state.usageGroup === "provider"
                  ? L("最常用渠道", "Most used providers")
                  : L("最常用模型", "Most used models"),
            }),
            el("div", { class: "cdx-text-tabs" }, [
              el("button", {
                class: "cdx-text-tab" + (state.usageGroup === "model" ? " active" : ""),
                type: "button",
                text: L("模型", "Models"),
                onClick: () => {
                  state.usageGroup = "model";
                  renderSettings();
                },
              }),
              el("button", {
                class: "cdx-text-tab" + (state.usageGroup === "provider" ? " active" : ""),
                type: "button",
                text: L("渠道", "Providers"),
                onClick: () => {
                  state.usageGroup = "provider";
                  renderSettings();
                },
              }),
            ]),
          ]),
          topItems.length
            ? el(
                "div",
                { class: "cdx-kv-list" },
                topItems.slice(0, 5).map((r, idx) => {
                  const name = state.usageGroup === "provider" ? r.provider_id : r.model;
                  const rowTok = safeNum(r.total_tokens);
                  const rowReq = safeNum(r.requests);
                  return el(
                    "div",
                    {
                      class: "cdx-kv-row",
                      title: L(
                        `${r.model || r.provider_id} (${r.provider_id})：总 ${fmtExactTokens(rowTok)}（入 ${fmtExactTokens(r.input_tokens)} · 出 ${fmtExactTokens(r.output_tokens)}）`,
                        `${r.model || r.provider_id} (${r.provider_id}): ${fmtExactTokens(rowTok)} total (In ${fmtExactTokens(r.input_tokens)} · Out ${fmtExactTokens(r.output_tokens)})`
                      ),
                    },
                    [
                      el("span", { class: "cdx-kv-key" }, [
                        el("span", { class: "cdx-model-dot" + dotClasses[idx % dotClasses.length] }),
                        el("span", { class: "cdx-model-name", text: name }),
                      ]),
                      el("span", {
                        class: "cdx-model-meta tabular",
                        text: L(`${fmtTokensCodex(rowTok)} · ${rowReq} 次`, `${fmtTokensCodex(rowTok)} · ${rowReq} runs`),
                      }),
                    ]
                  );
                })
              )
            : el("div", {
                class: "usage-scope-note",
                text: L("发起 /dual-ai 协作、接入本地网关或同步 Codex 会话后将自动记录。", "Calls via /dual-ai, local gateway, or Codex sync appear here."),
              }),
        ]),
      ])
    );

    container.appendChild(
      el("div", {
        class: "usage-scope-note",
        text: L(
          `统计范围：Antigravity (Gemini / Claude) 官方 transcript、Codex 会话日志、/dual-ai 协作与本地网关（${gwAddr}），按本地时区自然日统计并自动幂等去重；订阅用量不折算美元费用。`,
          `Scope: Antigravity (Gemini / Claude) transcripts, Codex sessions, /dual-ai, and local gateway (${gwAddr}) in local timezone with automatic deduplication; subscriptions are not priced in USD.`
        ),
      })
    );
  }

  function renderCodexLinkageCard(container) {
    const rt = state.runtime || {};
    const sync = rt.sync || {};
    const cl = state.codexLinkage || rt.codex_linkage || {};
    const busy = state.busyAction === "runtime" || state.busyAction === "import-codex";
    const fileCnt = safeNum(cl.session_files_count);
    const dr = cl.date_range;
    const rangeTxt = dr && dr.min_day && dr.max_day ? `${dr.min_day} ~ ${dr.max_day}` : "";

    container.appendChild(
      el("div", { class: "settings-head" }, [
        el("div", { class: "settings-head-left" }, [
          el("span", { class: "settings-title", text: L("Codex 双向联动（零侵入）", "Codex Bidirectional Linkage") }),
          el("span", {
            class: "src-badge " + (cl.codex_home_exists ? "chat" : "dual"),
            text: cl.codex_home_exists
              ? L(`检测到 ${fileCnt} 份日志`, `${fileCnt} session logs`)
              : L("未检测到 ~/.codex", "~/.codex not found"),
          }),
        ]),
        fileCnt > 0
          ? el("button", {
              class: "glass-btn",
              type: "button",
              disabled: busy,
              text: state.busyAction === "import-codex" ? L("导入中…", "Importing…") : L("导入历史 Codex 日志", "Import Codex Logs"),
              onClick: triggerImportCodexHistory,
            })
          : null,
      ])
    );

    if (state.codexBanner) {
      container.appendChild(
        el("div", {
          class: `notice-banner ${state.codexBanner.ok ? "ok" : "err"}`,
          text: state.codexBanner.text,
        })
      );
    }

    // Layer 0 toggles
    container.appendChild(
      el("div", { class: "pref-grid" }, [
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: L("Layer 0 · Codex 实时活动上星图（只读）", "Layer 0 · Codex Live Star-Map (Read-Only)") }),
            el("div", {
              class: "pref-sub",
              text: L(
                "仅只读解析 ~/.codex/sessions/**/*.jsonl 元数据（绝不改写 config.toml、不存储对话正文），Codex Desktop / CLI 运行时自动点亮悬浮窗。",
                "Read-only metadata tailer on ~/.codex/sessions/**/*.jsonl (never edits config.toml or stores prompts)."
              ),
            }),
          ]),
          el("button", {
            class: "glass-btn" + (sync.codex_session_watch !== false ? " active" : ""),
            type: "button",
            disabled: busy,
            text: sync.codex_session_watch !== false ? L("已开启", "On") : L("已关闭", "Off"),
            onClick: () => saveRuntimePatch({ sync: { codex_session_watch: !(sync.codex_session_watch !== false) } }, { bannerKey: "codexBanner" }),
          }),
        ]),
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: L("Layer 0 · Codex 新增 Token 同步热力图", "Layer 0 · Sync New Codex Tokens to Heatmap") }),
            el("div", {
              class: "pref-sub",
              text: L(
                rangeTxt
                  ? `增量去重同步真实 Token 与缓存命中率（当前检测区间 ${rangeTxt}，自动跳过本地网关避免重复计费）。`
                  : "增量去重同步真实 Token 与缓存命中率（自动跳过本地网关避免重复计费）。",
                "Idempotently syncs incremental Codex tokens & cache hits (auto-skips local gateway sessions to avoid double counting)."
              ),
            }),
          ]),
          el("button", {
            class: "glass-btn" + (sync.codex_usage_sync !== false ? " active" : ""),
            type: "button",
            disabled: busy,
            text: sync.codex_usage_sync !== false ? L("已开启", "On") : L("已关闭", "Off"),
            onClick: () => saveRuntimePatch({ sync: { codex_usage_sync: !(sync.codex_usage_sync !== false) } }, { bannerKey: "codexBanner" }),
          }),
        ]),
      ])
    );

    // Layer 1: Reverse MCP call from Codex -> Gemini / Claude
    if (cl.mcp_add_command) {
      container.appendChild(
        el("div", { class: "cdx-link-block" }, [
          el("div", { class: "cdx-link-head" }, [
            el("span", { class: "cdx-link-title", text: L("Layer 1 · 在 Codex 中反向召唤 Gemini / Claude（MCP）", "Layer 1 · Summon Gemini / Claude from Codex (MCP)") }),
            el("span", {
              class: "status-pill " + (cl.mcp_registered ? "ok" : ""),
              text: cl.mcp_registered ? L("MCP 已注册", "MCP Registered") : L("可选启用", "Optional Opt-In"),
            }),
          ]),
          el("div", {
            class: "cdx-link-note",
            text: L(
              "按需由你在终端主动执行：该命令会由 Codex 写入 ~/.codex/config.toml 的 [mcp_servers.dual-ai]（本工具绝不自动修改），启用后自动识别 Codex 宿主并阻断自调/递归。",
              "Run manually if desired: Codex writes [mcp_servers.dual-ai] into ~/.codex/config.toml (Dual AI never edits it automatically). Auto-detects Codex host and prevents self-call/recursion."
            ),
          }),
          el("div", { class: "cdx-link-cmd" }, [
            el("span", { class: "cdx-link-cmd-code", text: cl.mcp_add_command, title: cl.mcp_add_command }),
            el("button", {
              class: "glass-btn",
              type: "button",
              text: state.copiedKey === "codex-mcp-add" ? L("已复制 ✓", "Copied ✓") : L("复制注册命令", "Copy Add"),
              onClick: () => copyTextFeedback("codex-mcp-add", cl.mcp_add_command, { bannerKey: "codexBanner" }),
            }),
            cl.mcp_remove_command
              ? el("button", {
                  class: "glass-btn",
                  type: "button",
                  text: state.copiedKey === "codex-mcp-rm" ? L("已复制 ✓", "Copied ✓") : L("卸载命令", "Copy Remove"),
                  onClick: () => copyTextFeedback("codex-mcp-rm", cl.mcp_remove_command, { bannerKey: "codexBanner" }),
                })
              : null,
          ]),
        ])
      );
    }

    // Layer 2: Zero-touch single-run gateway override via `codex -c`
    if (cl.gateway_ephemeral_command) {
      container.appendChild(
        el("div", { class: "cdx-link-block" }, [
          el("div", { class: "cdx-link-head" }, [
            el("span", { class: "cdx-link-title", text: L("Layer 2 · 零修改临时走本地代理网关（自动改道）", "Layer 2 · Zero-Touch Ephemeral Gateway Override") }),
          ]),
          el("div", {
            class: "cdx-link-note",
            text: L(
              "通过 Codex 原生 -c 参数单次路由至 Dual AI 本地网关（不写入 config.toml），自动跳过会话侧重复计费。",
              "Routes a single Codex session through Dual AI local gateway via native -c flags without editing config.toml."
            ),
          }),
          el("div", { class: "cdx-link-cmd" }, [
            el("span", { class: "cdx-link-cmd-code", text: cl.gateway_ephemeral_command, title: cl.gateway_ephemeral_command }),
            el("button", {
              class: "glass-btn",
              type: "button",
              text: state.copiedKey === "codex-gw-cmd" ? L("已复制 ✓", "Copied ✓") : L("复制启动命令", "Copy Cmd"),
              onClick: () => copyTextFeedback("codex-gw-cmd", cl.gateway_ephemeral_command, { bannerKey: "codexBanner" }),
            }),
          ]),
        ])
      );
    }
  }

  async function saveRuntimePatch(patch, { bannerKey = "runtimeBanner" } = {}) {
    if (!bridge.saveRuntimeSettings) return;
    state.busyAction = "runtime";
    state[bannerKey] = null;
    renderSettings();
    try {
      const res = await bridge.saveRuntimeSettings(patch);
      if (res && res.runtime) applyRuntime(res.runtime);
      state[bannerKey] =
        res && res.ok === false
          ? { ok: false, text: res.error || L("保存失败", "Failed to save settings") }
          : { ok: true, text: L("已保存并实时应用设置。", "Settings saved and applied.") };
    } catch (err) {
      state[bannerKey] = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") safeRenderSettings();
    }
  }

  let _gwTokenRevealTimer = null;
  async function triggerGatewayAction(action) {
    if (!bridge.gatewayAction) return;
    state.busyAction = `gw-${action}`;
    state.runtimeBanner = null;
    renderSettings();
    try {
      const res = await bridge.gatewayAction(action);
      const rtObj = res && (res.runtime || (res.gateway ? res : null));
      if (rtObj) applyRuntime(rtObj);
      if ((action === "generate_token" || action === "get_token") && res && res.token) {
        const copied = await copyTextFeedback("gw-token", res.token, { bannerKey: "runtimeBanner" });
        if (copied) {
          state.gwTokenReveal = "";
          state.gwTokenRevealedPlain = false;
          if (_gwTokenRevealTimer) {
            clearTimeout(_gwTokenRevealTimer);
            _gwTokenRevealTimer = null;
          }
          state.runtimeBanner = {
            ok: true,
            text: L(`本地访问令牌已复制到剪贴板（${res.hint || ""}）。`, `Local gateway token copied to clipboard (${res.hint || ""}).`),
          };
        } else {
          state.gwTokenReveal = String(res.token);
          state.gwTokenRevealedPlain = false;
          if (_gwTokenRevealTimer) clearTimeout(_gwTokenRevealTimer);
          _gwTokenRevealTimer = setTimeout(() => {
            state.gwTokenReveal = "";
            state.gwTokenRevealedPlain = false;
            _gwTokenRevealTimer = null;
            if (state.view === "settings") safeRenderSettings();
          }, 30000);
          state.runtimeBanner = {
            ok: false,
            text: L(
              "当前环境剪贴板受限，令牌已暂存在下方（默认打码，30 秒后自动清除），请点击「显示」后手动复制。",
              "Clipboard blocked in this sandbox. Token staged below (masked by default, auto-clears in 30s)."
            ),
          };
        }
      } else if (action === "install_hooks") {
        state.runtimeBanner = {
          ok: true,
          text: L("已安装 Antigravity hooks.json，重启或重载 Antigravity 后即自动同步日常对话。", "Installed Antigravity hooks.json. Reload Antigravity to enable everyday chat sync."),
        };
      } else if (res && res.ok === false) {
        state.runtimeBanner = { ok: false, text: res.error || L("操作失败", "Action failed") };
      } else {
        state.runtimeBanner = {
          ok: true,
          text: action === "stop" ? L("本地代理网关已停止。", "Local proxy gateway stopped.") : L("本地代理网关已就绪。", "Local proxy gateway is running."),
        };
      }
    } catch (err) {
      state.runtimeBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") safeRenderSettings();
    }
  }

  function renderRuntimeSettingsCard(container) {
    const rt = state.runtime || {};
    const gw = rt.gateway || {};
    const sync = rt.sync || {};
    const eps = gw.endpoints || {};
    const busy = Boolean(state.busyAction && (state.busyAction === "runtime" || state.busyAction.startsWith("gw-")));

    container.appendChild(
      el("div", { class: "settings-head" }, [
        el("div", { class: "settings-head-left" }, [
          el("span", { class: "settings-title", text: t("runtimeTitle") }),
          el("span", {
            class: "src-badge " + (rt.hooks_installed ? "chat" : "dual"),
            text: rt.hooks_installed ? t("hooksReady") : t("hooksMissing"),
          }),
        ]),
        !rt.hooks_installed
          ? el("button", {
              class: "glass-btn primary",
              type: "button",
              disabled: busy,
              text: t("installHooksBtn"),
              onClick: () => triggerGatewayAction("install_hooks"),
            })
          : null,
      ])
    );

    if (state.runtimeBanner) {
      container.appendChild(
        el("div", {
          class: "notice-banner " + (state.runtimeBanner.ok ? "ok" : "err"),
          "aria-live": "polite",
          text: state.runtimeBanner.text,
        })
      );
    }

    if (state.gwTokenReveal) {
      const tokenBox = el("input", {
        class: "glass-input mono",
        type: state.gwTokenRevealedPlain ? "text" : "password",
        readonly: "true",
        "aria-label": L("本地网关访问令牌", "Local gateway access token"),
        value: state.gwTokenReveal,
        onClick: (e) => {
          if (state.gwTokenRevealedPlain) {
            e.target.focus();
            e.target.select();
          }
        },
      });
      container.appendChild(
        el("div", { class: "gw-token-reveal" }, [
          tokenBox,
          el("button", {
            class: "glass-btn",
            type: "button",
            text: state.gwTokenRevealedPlain ? L("掩码", "Mask") : L("显示", "Show"),
            onClick: () => {
              state.gwTokenRevealedPlain = !state.gwTokenRevealedPlain;
              renderSettings();
            },
          }),
          el("button", {
            class: "glass-btn",
            type: "button",
            text: L("清除", "Clear"),
            onClick: () => {
              state.gwTokenReveal = "";
              state.gwTokenRevealedPlain = false;
              if (_gwTokenRevealTimer) {
                clearTimeout(_gwTokenRevealTimer);
                _gwTokenRevealTimer = null;
              }
              renderSettings();
            },
          }),
        ])
      );
    }

    // Section 1: Antigravity Everyday Chat Auto-Sync
    container.appendChild(el("div", { class: "gw-sub-head", text: t("syncSection") }));
    container.appendChild(
      el("div", { class: "pref-grid" }, [
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: t("syncAntigravity") }),
            el("div", { class: "pref-sub", text: t("syncAntigravitySub") }),
          ]),
          el("button", {
            class: "glass-btn" + (sync.antigravity_hooks !== false ? " active" : ""),
            type: "button",
            disabled: busy,
            text: sync.antigravity_hooks !== false ? L("已开启", "On") : L("已关闭", "Off"),
            onClick: () => saveRuntimePatch({ sync: { antigravity_hooks: !(sync.antigravity_hooks !== false) } }),
          }),
        ]),
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: t("syncTools") }),
            el("div", { class: "pref-sub", text: t("syncToolsSub") }),
          ]),
          el("button", {
            class: "glass-btn" + (sync.track_tools !== false ? " active" : ""),
            type: "button",
            disabled: busy,
            text: sync.track_tools !== false ? L("已开启", "On") : L("已关闭", "Off"),
            onClick: () => saveRuntimePatch({ sync: { track_tools: !(sync.track_tools !== false) } }),
          }),
        ]),
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: L("Antigravity Gemini / Claude 真实 Token 同步", "Antigravity Gemini / Claude Token Sync") }),
            el("div", {
              class: "pref-sub",
              text: L(
                (() => {
                  const al = state.antigravityLinkage || rt.antigravity_linkage || {};
                  const fc = safeNum(al.transcript_files_count);
                  return fc > 0
                    ? `零侵入只读解析官方 transcript.jsonl 真实 Token（检测到 ${fc} 份对话，自动跳过内部协作防重复）。`
                    : "零侵入只读解析官方 transcript.jsonl 真实 Token（绝不存储正文，自动跳过内部协作防重复）。";
                })(),
                "Read-only parser for official transcript.jsonl real tokens (never stores text, deduplicates worker runs)."
              ),
            }),
          ]),
          el("div", { class: "gw-token-row" }, [
            safeNum((state.antigravityLinkage || rt.antigravity_linkage || {}).transcript_files_count) > 0
              ? el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy || state.busyAction === "import-antigravity",
                  text:
                    state.busyAction === "import-antigravity"
                      ? L("导入中…", "Importing…")
                      : L("导入历史 Gemini 记录", "Import Gemini Logs"),
                  onClick: triggerImportAntigravityHistory,
                })
              : null,
            el("button", {
              class: "glass-btn" + (sync.antigravity_usage_sync !== false ? " active" : ""),
              type: "button",
              disabled: busy,
              text: sync.antigravity_usage_sync !== false ? L("已开启", "On") : L("已关闭", "Off"),
              onClick: () => saveRuntimePatch({ sync: { antigravity_usage_sync: !(sync.antigravity_usage_sync !== false) } }),
            }),
          ]),
        ]),
      ])
    );

    // Section 2: Tri-Protocol Local Proxy Gateway
    container.appendChild(el("div", { class: "gw-sub-head", text: t("gwSection") }));
    container.appendChild(
      el("div", { class: "gw-status-bar" }, [
        el("div", { class: "gw-status-left" }, [
          el("span", { class: "gw-status-dot" + (gw.running ? " on" : "") }),
          el("strong", {
            class: "tabular",
            text: gw.running ? `${t("gwOnline")} · ${gw.addr || "127.0.0.1:17420"}` : t("gwOffline"),
          }),
        ]),
        el("div", { class: "gw-token-row" }, [
          gw.running
            ? el("button", {
                class: "glass-btn",
                type: "button",
                disabled: busy,
                text: t("gwRestart"),
                onClick: () => triggerGatewayAction("restart"),
              })
            : null,
          el("button", {
            class: "glass-btn" + (gw.running ? "" : " primary"),
            type: "button",
            disabled: busy,
            text: gw.running ? t("gwStop") : t("gwStart"),
            onClick: () => triggerGatewayAction(gw.running ? "stop" : "start"),
          }),
        ]),
      ])
    );

    const epRows = [
      ["openai", "OpenAI", eps.openai || `http://127.0.0.1:${gw.port || 17420}/v1`],
      ["gemini", "Gemini", eps.gemini || `http://127.0.0.1:${gw.port || 17420}/v1beta`],
      ["anthropic", "Anthropic", eps.anthropic || `http://127.0.0.1:${gw.port || 17420}`],
    ];
    container.appendChild(
      el(
        "div",
        { class: "gw-endpoints" },
        epRows.map(([k, lbl, url]) =>
          el("div", { class: "gw-ep-row" }, [
            el("span", { class: "gw-ep-lbl", text: lbl }),
            el("code", { class: "gw-ep-url", text: url, title: url }),
            el("button", {
              class: "glass-btn",
              type: "button",
              text: state.copiedKey === `ep-${k}` ? t("copiedBtn") : t("copyBtn"),
              onClick: () => copyTextFeedback(`ep-${k}`, url),
            }),
          ])
        )
      )
    );

    const portInput = el("input", {
      class: "gw-port-input tabular",
      type: "number",
      min: "1024",
      max: "65535",
      value: state.runtimePortDraft || String(gw.configured_port || gw.port || 17420),
      onInput: (e) => {
        state.runtimePortDraft = e.target.value;
        state.runtimePortDirty = true;
      },
    });

    container.appendChild(
      el("div", { class: "pref-grid" }, [
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: t("gwPort") }),
          ]),
          el("div", { class: "gw-port-inline" }, [
            portInput,
            el("button", {
              class: "glass-btn",
              type: "button",
              disabled: busy,
              text: t("gwApplyPort"),
              onClick: () => {
                const p = parseInt(String(state.runtimePortDraft || ""), 10);
                if (!Number.isFinite(p) || p < 1024 || p > 65535) {
                  state.runtimeBanner = { ok: false, text: L("端口范围必须在 1024 – 65535 之间。", "Port must be between 1024 and 65535.") };
                  renderSettings();
                  return;
                }
                state.runtimePortDirty = false;
                saveRuntimePatch({ gateway: { port: p } });
              },
            }),
          ]),
        ]),
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: t("gwAutoStart") }),
            el("div", { class: "pref-sub", text: t("gwAutoStartSub") }),
          ]),
          el("button", {
            class: "glass-btn" + (gw.enabled !== false ? " active" : ""),
            type: "button",
            disabled: busy,
            text: gw.enabled !== false ? L("已开启", "On") : L("已关闭", "Off"),
            onClick: () => saveRuntimePatch({ gateway: { enabled: !(gw.enabled !== false) } }),
          }),
        ]),
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: t("gwReroute") }),
            el("div", { class: "pref-sub", text: t("gwRerouteSub") }),
          ]),
          el("button", {
            class: "glass-btn" + (gw.auto_reroute !== false ? " active" : ""),
            type: "button",
            disabled: busy,
            text: gw.auto_reroute !== false ? L("已开启", "On") : L("已关闭", "Off"),
            onClick: () => saveRuntimePatch({ gateway: { auto_reroute: !(gw.auto_reroute !== false) } }),
          }),
        ]),
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: t("gwCliBridge") }),
            el("div", { class: "pref-sub", text: t("gwCliBridgeSub") }),
          ]),
          el("button", {
            class: "glass-btn" + (gw.allow_cli_bridge !== false ? " active" : ""),
            type: "button",
            disabled: busy,
            text: gw.allow_cli_bridge !== false ? L("已开启", "On") : L("已关闭", "Off"),
            onClick: () => saveRuntimePatch({ gateway: { allow_cli_bridge: !(gw.allow_cli_bridge !== false) } }),
          }),
        ]),
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", { class: "pref-label", text: t("gwAuth") }),
            el("div", {
              class: "pref-sub",
              text: gw.require_auth && gw.auth_hint ? L(`当前令牌：${gw.auth_hint}`, `Active token: ${gw.auth_hint}`) : t("gwAuthSub"),
            }),
          ]),
          el("div", { class: "gw-token-row" }, [
            gw.require_auth
              ? el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy,
                  text: state.copiedKey === "gw-token" ? t("copiedBtn") : t("gwCopyToken"),
                  onClick: () => triggerGatewayAction("get_token"),
                })
              : null,
            gw.require_auth
              ? el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy,
                  text: t("gwGenToken"),
                  onClick: () => triggerGatewayAction("generate_token"),
                })
              : null,
            el("button", {
              class: "glass-btn" + (gw.require_auth ? " active" : ""),
              type: "button",
              disabled: busy,
              text: gw.require_auth ? L("已开启", "On") : L("已关闭", "Off"),
              onClick: () => saveRuntimePatch({ gateway: { require_auth: !gw.require_auth } }),
            }),
          ]),
        ]),
      ])
    );
  }

  async function handleCheckUpdate(force = true) {
    if (!bridge.checkUpdate) return;
    state.busyAction = "update-check";
    state.updateBanner = null;
    renderSettings();
    try {
      const res = await bridge.checkUpdate(Boolean(force));
      state.updateInfo = res || null;
      if (res && res.ok === false) {
        state.updateBanner = { ok: false, text: res.error || L("检查更新失败，请检查网络连接。", "Update check failed. Please check your network.") };
      } else if (res && res.update_available) {
        const comp = res.components || {};
        const deskOut = Boolean(comp.desktop_update_available);
        const engOut = Boolean(comp.engine_update_available);
        const detail = deskOut && !engOut
          ? L(`桌面端为 v${res.desktop_version || APP_VERSION}，远端已发布 v${res.latest_version}（引擎已是 v${res.current_version}）。`, `Desktop app is v${res.desktop_version || APP_VERSION}, latest is v${res.latest_version} (engine is v${res.current_version}).`)
          : L(`${t("updateAvailable")} v${res.latest_version}（当前引擎 v${res.current_version}${res.desktop_version ? ` · 桌面端 v${res.desktop_version}` : ""}）。`, `${t("updateAvailable")} v${res.latest_version} (engine v${res.current_version}${res.desktop_version ? ` · desktop v${res.desktop_version}` : ""}).`);
        state.updateBanner = { ok: true, text: detail };
      } else if (res && res.needs_local_sync) {
        state.updateBanner = {
          ok: false,
          text: L(
            `检测到本机组件版本漂移（引擎 v${res.current_version}，但已安装插件或运行中网关落后），请点击“同步插件与网关”。`,
            `Local component drift detected (engine v${res.current_version}, but installed plugin or running gateway is behind). Click "Sync Plugins & Gateway".`
          ),
        };
      } else if (res) {
        const staleNote = res.stale_cache
          ? L("（GitHub 限流，已展示本地缓存结果）", " (GitHub rate-limited; showing cached result)")
          : "";
        state.updateBanner = {
          ok: true,
          text: L(`${t("updateUpToDate")}（v${res.current_version || APP_VERSION}）${staleNote}。`, `${t("updateUpToDate")} (v${res.current_version || APP_VERSION})${staleNote}.`),
        };
      }
    } catch (err) {
      state.updateBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") safeRenderSettings();
    }
  }

  async function handleRunUpgrade(target = "engine") {
    if (!bridge.runUpgrade) return;
    state.busyAction = `update-${target}`;
    state.updateBanner = null;
    renderSettings();
    try {
      // True one-click full upgrade in Tauri Desktop: Engine/Plugins -> Download & Rust-verify Desktop -> Auto launch & exit!
      if (target === "all" && isDesktop) {
        const info = state.updateInfo || (bridge.checkUpdate ? await bridge.checkUpdate(true) : {}) || {};
        if (info && info.ok !== false) state.updateInfo = info;
        const comp = info.components || {};
        const stepMsgs = [];
        if (comp.engine_update_available) {
          const engRes = await bridge.runUpgrade("engine");
          if (!engRes || !engRes.ok) {
            state.updateBanner = { ok: false, text: (engRes && engRes.error) || L("引擎升级失败。", "Engine upgrade failed.") };
            return;
          }
          if (Array.isArray(engRes.steps)) stepMsgs.push(...engRes.steps);
        } else if (info.needs_local_sync || comp.needs_local_sync) {
          const syncRes = await bridge.runUpgrade("sync_local");
          if (!syncRes || !syncRes.ok) {
            state.updateBanner = { ok: false, text: (syncRes && syncRes.error) || L("插件与网关同步未完成。", "Local plugin/gateway sync failed.") };
            return;
          }
          if (Array.isArray(syncRes.steps)) stepMsgs.push(...syncRes.steps);
        }
        if (comp.desktop_update_available) {
          const deskRes = await bridge.runUpgrade("desktop");
          if (!deskRes || !deskRes.ok) {
            state.updateBanner = { ok: false, text: (deskRes && deskRes.error) || L("桌面端下载失败。", "Desktop download failed.") };
            return;
          }
          state.downloadedInstaller = deskRes.path
            ? {
                path: String(deskRes.path),
                filename: String(deskRes.filename || ""),
                sha256: String(deskRes.sha256 || ""),
                flavor: String(deskRes.flavor || ""),
                reused: Boolean(deskRes.reused),
              }
            : null;
          const isBusyNow = state.running || getRunningSessions().length > 0;
          if (bridge.openDownloadedInstaller && deskRes.path && deskRes.sha256) {
            if (isBusyNow) {
              state.updateBanner = {
                ok: true,
                text: L(
                  `新版桌面端安装包（${deskRes.filename || "setup"}）已通过 SHA-256 校验就绪。当前有协作任务运行中，未强制退出；任务结束后点击下方「▶ 静默升级并自动重启」即可完成自升级。`,
                  `Verified desktop installer (${deskRes.filename || "setup"}) is ready. A task is currently running; click "Silent Upgrade & Relaunch" below when ready.`
                ),
              };
              return;
            }
            const launchRes = await bridge.openDownloadedInstaller(deskRes.path, deskRes.sha256, { silent: true });
            state.updateBanner = {
              ok: true,
              text:
                (launchRes && launchRes.message) ||
                (launchRes && launchRes.portable
                  ? L("便携版已校验并打开所在文件夹，请先退出当前桌面端后手动替换。", "Portable build verified and revealed; exit and replace manually.")
                  : L("已校验并交接给独立升级助手：即将自动退出、覆盖安装并重新启动新版桌面端。", "Verified and handed off to updater: exiting, installing, and relaunching automatically.")),
            };
            return;
          }
        }
        state.updateBanner = {
          ok: true,
          text: stepMsgs.length ? stepMsgs.join("; ") : L("全部组件已是最新版本。", "All components are up to date."),
        };
        if (bridge.checkUpdate) {
          try {
            const refreshed = await bridge.checkUpdate(true);
            if (refreshed) state.updateInfo = refreshed;
          } catch {}
        }
        renderTopbar();
        return;
      }

      const res = await bridge.runUpgrade(target);
      if (res && res.check) state.updateInfo = res.check;
      if (res && res.ok) {
        if (target === "desktop") {
          state.downloadedInstaller = res.path
            ? {
                path: String(res.path),
                filename: String(res.filename || ""),
                sha256: String(res.sha256 || ""),
                flavor: String(res.flavor || ""),
                reused: Boolean(res.reused),
              }
            : null;
          const isBusyNow = state.running || getRunningSessions().length > 0;
          const shouldAutoLaunch = Boolean(isDesktop && bridge.openDownloadedInstaller && res.path && res.sha256 && !isBusyNow);
          if (shouldAutoLaunch) {
            const launchRes = await bridge.openDownloadedInstaller(res.path, res.sha256, { silent: true });
            state.updateBanner = {
              ok: true,
              text:
                (launchRes && launchRes.message) ||
                L("已校验并交接给独立升级助手：即将自动退出、覆盖安装并重新启动新版桌面端。", "Verified and handed off to updater: exiting, installing, and relaunching automatically."),
            };
          } else {
            state.updateBanner = {
              ok: true,
              text: isBusyNow && isDesktop
                ? L(
                    `桌面端安装包（${res.filename || res.path}）已通过 SHA-256 校验。因当前有任务运行中已暂缓自动退出，可点击下方按钮立即升级。`,
                    `Desktop installer (${res.filename || res.path}) SHA-256 verified. Auto-restart paused while a task is running; click below to upgrade now.`
                  )
                : L(
                    `${res.reused ? "已复用本地" : "已流式下载并"}${res.sha256_verified ? "通过 SHA-256 校验" : "保存"}桌面端安装包：${res.filename || res.path}`,
                    `${res.reused ? "Reused cached" : "Downloaded"}${res.sha256_verified ? " & SHA-256 verified" : ""} desktop installer: ${res.filename || res.path}`
                  ),
            };
          }
        } else {
          const stepText = Array.isArray(res.steps) && res.steps.length ? ` (${res.steps.join("; ")})` : "";
          state.updateBanner = {
            ok: true,
            text: `${res.restart_hint || L("同步完成", "Sync complete")}${stepText}`,
          };
          if (bridge.getRuntimeStatus) {
            bridge.getRuntimeStatus().then((rt) => rt && applyRuntime(rt)).catch(() => {});
          }
          if (bridge.checkUpdate) {
            try {
              const refreshed = await bridge.checkUpdate(true);
              if (refreshed) state.updateInfo = refreshed;
            } catch {}
          }
        }
      } else {
        state.updateBanner = { ok: false, text: (res && res.error) || L("升级未完成，请稍后重试。", "Upgrade did not complete. Please retry.") };
      }
    } catch (err) {
      state.updateBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") safeRenderSettings();
    }
  }

  function renderUpdateCard(container) {
    const info = state.updateInfo || {};
    const comp = info.components || null;
    const curVer = info.current_version || APP_VERSION;
    const latestVer = info.latest_version || "";
    const hasUpdate = Boolean(info.update_available);
    const hasDrift = Boolean(info.needs_local_sync || info.drift_detected);
    const busy = Boolean(state.busyAction && state.busyAction.startsWith("update-"));
    const desktopAsset = info.assets && info.assets.desktop;

    container.appendChild(
      el("div", { class: "settings-head" }, [
        el("div", { class: "settings-head-left" }, [
          el("span", { class: "settings-title", text: t("updateTitle") }),
          el("span", { class: "src-badge " + (hasUpdate || hasDrift ? "gateway" : "chat"), text: `v${isDesktop ? APP_VERSION : curVer}` }),
        ]),
        el("button", {
          class: "glass-btn",
          type: "button",
          disabled: busy,
          text: state.busyAction === "update-check" ? t("updateChecking") : t("updateCheckBtn"),
          onClick: () => handleCheckUpdate(true),
        }),
      ])
    );

    if (state.updateBanner) {
      container.appendChild(
        el("div", {
          class: "notice-banner " + (state.updateBanner.ok ? "ok" : "err"),
          text: state.updateBanner.text,
        })
      );
    }

    if (comp) {
      const statusPill = (st) => {
        const map = {
          ok: [L("最新", "OK"), "ok"],
          outdated: [L("可升级", "Outdated"), "warn"],
          sync_required: [L("需同步", "Needs Sync"), "warn"],
          restart_required: [L("需重启", "Restart"), "warn"],
          stopped: [L("未运行", "Stopped"), "muted"],
          not_installed: [L("未安装", "Not Installed"), "muted"],
          unknown: [L("未知", "Unknown"), "warn"],
        };
        const [label, tone] = map[st] || [String(st || "-"), "muted"];
        return el("span", { class: `upd-comp-pill ${tone}`, text: label });
      };
      const rows = [
        {
          name: L("Python 引擎", "Python Engine"),
          ver: comp.engine && comp.engine.installed_version ? `v${comp.engine.installed_version}` : `v${curVer}`,
          st: (comp.engine && comp.engine.status) || "ok",
        },
        {
          name: L("Antigravity 插件", "Antigravity Plugin"),
          ver: comp.plugin && comp.plugin.installed ? (comp.plugin.version ? `v${comp.plugin.version}` : "?") : "-",
          st: (comp.plugin && comp.plugin.status) || "not_installed",
        },
        {
          name: L("本地网关", "Local Gateway"),
          ver: comp.gateway && comp.gateway.running ? (comp.gateway.version ? `v${comp.gateway.version}` : "?") : "-",
          st: (comp.gateway && comp.gateway.status) || "stopped",
        },
      ];
      if (isDesktop || (comp.desktop && comp.desktop.version)) {
        rows.push({
          name: L("桌面客户端", "Desktop App"),
          ver: `v${(comp.desktop && comp.desktop.version) || APP_VERSION}`,
          st: (comp.desktop && comp.desktop.status) || "ok",
        });
      }
      container.appendChild(
        el(
          "div",
          { class: "upd-comp-grid" },
          rows.map((r) =>
            el("div", { class: "upd-comp-cell" }, [
              el("div", { class: "upd-comp-name", text: r.name }),
              el("div", { class: "upd-comp-meta" }, [
                el("span", { class: "upd-comp-ver", text: r.ver }),
                statusPill(r.st),
              ]),
            ])
          )
        )
      );
    }

    container.appendChild(
      el("div", { class: "pref-grid" }, [
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", {
              class: "pref-label",
              text: hasUpdate
                ? `${t("updateAvailable")}：v${latestVer}`
                : hasDrift
                  ? L("检测到本机组件版本漂移，建议一键同步", "Local component version drift detected")
                  : latestVer
                    ? `${t("updateUpToDate")}（v${curVer}）`
                    : `${t("updateCurrent")}：v${isDesktop ? APP_VERSION : curVer}`,
            }),
            el("div", {
              class: "pref-sub",
              text: L(
                "来自 GitHub Releases (a757675586/dual-ai)，支持系统代理与流式 SHA-256 校验，并按本机组件分别同步。",
                "Powered by GitHub Releases (a757675586/dual-ai) with proxy support, streaming SHA-256 verification, and per-component sync."
              ),
            }),
          ]),
          el("div", { class: "gw-token-row" }, [
            comp && comp.desktop_update_available
              ? el("button", {
                  class: "glass-btn primary",
                  type: "button",
                  disabled: busy,
                  text:
                    state.busyAction === "update-all"
                      ? L("正在升级并校验安装包…", "Upgrading all…")
                      : comp.engine_update_available
                        ? L("一键升级全部（引擎+插件+桌面端）", "Upgrade All (Engine + Desktop)")
                        : isDesktop
                          ? L("一键更新桌面端（下载并安装）", "Update Desktop App Now")
                          : L("一键升级全部（同步并下载桌面端）", "Upgrade All & Download Desktop"),
                  onClick: () => handleRunUpgrade("all"),
                })
              : null,
            el("button", {
              class: "glass-btn" + (hasUpdate && (!comp || (comp.engine_update_available && !comp.desktop_update_available)) ? " primary" : ""),
              type: "button",
              disabled: busy,
              text: state.busyAction === "update-engine" ? L("升级中…", "Upgrading…") : t("updateApplyEngine"),
              onClick: () => handleRunUpgrade("engine"),
            }),
            hasDrift || info.install_mode === "git_editable"
              ? el("button", {
                  class: "glass-btn" + (info.needs_local_sync && !hasUpdate ? " primary" : ""),
                  type: "button",
                  disabled: busy,
                  text: state.busyAction === "update-sync_local" ? L("同步中…", "Syncing…") : L("同步插件与网关", "Sync Plugins & Gateway"),
                  onClick: () => handleRunUpgrade("sync_local"),
                })
              : null,
            (desktopAsset || isDesktop) && !(comp && comp.desktop_update_available && isDesktop)
              ? el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy,
                  text:
                    state.busyAction === "update-desktop"
                      ? L("正在校验并准备自升级…", "Preparing self-upgrade…")
                      : isDesktop
                        ? L("重新覆盖安装本桌面端", "Reinstall / Self-Upgrade Desktop")
                        : t("updateDownloadDesktop"),
                  onClick: () => handleRunUpgrade("desktop"),
                })
              : null,
            el("button", {
              class: "glass-btn",
              type: "button",
              text: t("updateOpenRelease"),
              onClick: async () => {
                const url = info.release_url || "https://github.com/a757675586/dual-ai/releases/latest";
                if (bridge.openReleaseUrl) {
                  try {
                    await bridge.openReleaseUrl(url);
                  } catch (err) {
                    state.updateBanner = { ok: false, text: String(err && err.message ? err.message : err) };
                    renderSettings();
                  }
                } else if (bridge.platform === "hud") {
                  window.open(url, "_blank", "noopener,noreferrer");
                } else {
                  await copyTextFeedback("release-url", url, {
                    bannerKey: "updateBanner",
                    okText: L(`已复制发布页链接：${url}`, `Copied release URL: ${url}`),
                  });
                }
              },
            }),
          ]),
        ]),
      ])
    );

    if (state.downloadedInstaller && state.downloadedInstaller.path && isDesktop) {
      const dl = state.downloadedInstaller;
      const isPortable = dl.flavor === "portable" || String(dl.filename || "").toLowerCase().endsWith("-portable.exe");
      container.appendChild(
        el("div", { class: "update-actions-row" }, [
          bridge.openDownloadedInstaller && dl.sha256
            ? el("button", {
                class: "glass-btn primary",
                type: "button",
                text: isPortable
                  ? L("打开便携版目录（退出后手动替换）", "Reveal Portable Exe (Exit & Replace)")
                  : L("▶ 静默升级并自动重启", "▶ Silent Upgrade & Auto-Relaunch"),
                onClick: async () => {
                  try {
                    const out = await bridge.openDownloadedInstaller(dl.path, dl.sha256, { silent: true });
                    if (out && out.message) {
                      state.updateBanner = { ok: true, text: String(out.message) };
                      renderSettings();
                    }
                  } catch (err) {
                    state.updateBanner = { ok: false, text: String(err && err.message ? err.message : err) };
                    renderSettings();
                  }
                },
              })
            : null,
          bridge.openDownloadedInstaller && dl.sha256 && !isPortable
            ? el("button", {
                class: "glass-btn",
                type: "button",
                text: L("打开安装向导", "Run Installer Wizard"),
                onClick: async () => {
                  try {
                    const out = await bridge.openDownloadedInstaller(dl.path, dl.sha256, { silent: false });
                    if (out && out.message) {
                      state.updateBanner = { ok: true, text: String(out.message) };
                      renderSettings();
                    }
                  } catch (err) {
                    state.updateBanner = { ok: false, text: String(err && err.message ? err.message : err) };
                    renderSettings();
                  }
                },
              })
            : null,
          bridge.revealInFolder
            ? el("button", {
                class: "glass-btn",
                type: "button",
                text: t("revealFolderBtn"),
                onClick: async () => {
                  try {
                    await bridge.revealInFolder(dl.path);
                  } catch (err) {
                    state.updateBanner = { ok: false, text: String(err && err.message ? err.message : err) };
                    renderSettings();
                  }
                },
              })
            : null,
        ])
      );
    }

    if (info.release_notes) {
      container.appendChild(
        el("div", {
          class: "notice-banner release-notes-box",
          style: "margin-top:8px;font-size:11.5px;line-height:1.5;",
          text: info.release_notes,
        })
      );
    }
  }

  function applyRuntime(rt, { fromSnapshot = false } = {}) {
    if (!rt || typeof rt !== "object") return;
    const nextSig = JSON.stringify(rt);
    if (fromSnapshot && nextSig === state._sigRuntime) return;
    state._sigRuntime = nextSig;
    if (rt.gateway && typeof rt.gateway === "object") {
      state.runtime.gateway = { ...state.runtime.gateway, ...rt.gateway };
      if (!state.busyAction && !state.runtimePortDirty && (rt.gateway.configured_port || rt.gateway.port)) {
        state.runtimePortDraft = String(rt.gateway.configured_port || rt.gateway.port);
      }
    }
    if (rt.sync && typeof rt.sync === "object") {
      state.runtime.sync = { ...state.runtime.sync, ...rt.sync };
    }
    if (rt.routing && typeof rt.routing === "object") {
      state.runtime.routing = { ...state.runtime.routing, ...rt.routing };
    }
    if (rt.registry && typeof rt.registry === "object") {
      state.runtime.registry = { ...state.runtime.registry, ...rt.registry };
    }
    if (typeof rt.hooks_installed === "boolean") {
      state.runtime.hooks_installed = rt.hooks_installed;
    }
    if (rt.codex_linkage && typeof rt.codex_linkage === "object") {
      state.runtime.codex_linkage = rt.codex_linkage;
      state.codexLinkage = rt.codex_linkage;
    }
    if (rt.antigravity_linkage && typeof rt.antigravity_linkage === "object") {
      state.runtime.antigravity_linkage = rt.antigravity_linkage;
      state.antigravityLinkage = rt.antigravity_linkage;
    }
    renderRouteCard();
    safeRenderSettings();
  }

  function applyActiveRuns(payload) {
    if (!payload || typeof payload !== "object") return;
    const rev = Number(payload.revision || 0);
    if (rev > 0 && rev < state.activeRunsRev) return;
    if (rev > 0) state.activeRunsRev = rev;
    if (Array.isArray(payload.runs)) {
      state.activeRuns = payload.runs;
      syncDisplayedRunCompletionFromActiveRuns();
    }
    const nextFocused = String(payload.focused_run_id || "");
    if (nextFocused) state.focusedRunId = nextFocused;
    const running = getRunningSessions();
    if (state.pinnedRunId && !running.some((r) => r.run_id === state.pinnedRunId)) {
      state.pinnedRunId = "";
      state.autoFollow = true;
    }
    if (
      state.viewMode === "live" &&
      state.autoFollow &&
      !state.hoveringSessions &&
      !state.pinnedRunId &&
      nextFocused &&
      nextFocused !== state.runId &&
      running.some((r) => r.run_id === nextFocused)
    ) {
      const nowMs = Date.now();
      const currentStillRunning = running.some((r) => r.run_id === state.runId);
      if (!currentStillRunning || nowMs - state.lastFocusSwitchMs >= 2400) {
        selectSession(nextFocused, { pin: false });
        return;
      }
    }
    renderTopbar();
    renderRouteCard();
  }

  function syncDisplayedRunCompletionFromActiveRuns() {
    if (state.viewMode !== "live" || !state.running || !state.runId) return false;
    const match = (state.activeRuns || []).find((r) => r && r.run_id === state.runId);
    if (match && match.status && match.status !== "running") {
      state.running = false;
      const finalAcctState = match.status === "error" ? "error" : "done";
      state.accts.forEach((a) => {
        if (a.state === "active") a.state = finalAcctState;
      });
      return true;
    }
    return false;
  }

  // ---- Data Application Helpers ----
  function applyStatusReport(st) {
    if (!st || typeof st !== "object") return;
    if (Array.isArray(st.providers)) state.status.providers = st.providers;
    if (Array.isArray(st.roster)) state.status.roster = st.roster;
    if (typeof st.provider_count === "number") state.status.provider_count = st.provider_count;
    if (typeof st.model_count === "number") state.status.model_count = st.model_count;
    if (Array.isArray(st.notices)) state.status.notices = st.notices;
    if (st.remaining_percent && typeof st.remaining_percent === "object") state.status.remaining_percent = st.remaining_percent;
    state._sigStatus = JSON.stringify({
      pc: state.status.provider_count,
      mc: state.status.model_count,
      rp: state.status.remaining_percent || null,
      p: (state.status.providers || []).map((x) => `${x.provider_id}:${x.available}:${x.enabled}:${x.flagship}:${x.balance_usd}`),
    });
    renderTopbar();
    renderRouteCard();
    if (state.expanded) renderExpandPane();
    safeRenderSettings();
  }

  function applySnapshot(snap, { coldStart = false, metadataOnly = false } = {}) {
    if (!snap || typeof snap !== "object") return;
    let routeDirty = false;
    let expandDirty = false;
    let settingsDirty = false;

    if (Array.isArray(snap.history)) {
      const hSig = snap.history.map((h) => `${h.run_id}:${h.status}:${h.event_count}:${h.reroutes}`).join("|");
      if (hSig !== state._sigHistory) {
        state._sigHistory = hSig;
        state.history = snap.history;
        expandDirty = true;
      }
    }
    if (snap.metrics && typeof snap.metrics === "object") {
      const mSig = `${snap.metrics.requests}:${snap.metrics.reroutes}:${snap.metrics.errors}:${snap.metrics.last_error_run_id || ""}:${snap.metrics.usage_day || ""}:${snap.metrics.today_tokens || 0}:${snap.metrics.all_time_tokens || 0}`;
      if (mSig !== state._sigMetrics) {
        state._sigMetrics = mSig;
        state.metrics = snap.metrics;
        routeDirty = true;
        if (state.view === "settings" && bridge.getUsageStats && !state.providerForm) {
          const epoch = ++state.usageFetchEpoch;
          bridge
            .getUsageStats({ sourceFilter: state.usageSource, year: state.usageYear })
            .then((us) => {
              if (epoch !== state.usageFetchEpoch) return;
              if (us && us.usage) {
                state.usageStats = us.usage;
                if (us.codex_linkage) state.codexLinkage = us.codex_linkage;
                if (us.antigravity_linkage) state.antigravityLinkage = us.antigravity_linkage;
                safeRenderSettings();
              }
            })
            .catch(() => {});
        }
      }
    }
    if (Array.isArray(snap.active_runs)) {
      const arSig = `${snap.active_runs_revision || 0}|${snap.focused_run_id || ""}|${snap.active_runs
        .map((r) => `${r.run_id}:${r.status}:${r.last_seq}:${r.phase}:${r.model}:${r.workspace || ""}:${r.dialog_title || ""}`)
        .join(",")}`;
      if (arSig !== state._sigActiveRuns) {
        state._sigActiveRuns = arSig;
        state.activeRuns = snap.active_runs;
        if (typeof snap.active_runs_revision === "number") state.activeRunsRev = snap.active_runs_revision;
        if (snap.focused_run_id) state.focusedRunId = String(snap.focused_run_id);
        syncDisplayedRunCompletionFromActiveRuns();
        routeDirty = true;
      }
    }
    if (snap.status && typeof snap.status === "object") {
      const sSig = JSON.stringify({
        pc: snap.status.provider_count || 0,
        mc: snap.status.model_count || 0,
        rp: snap.status.remaining_percent || null,
        p: (snap.status.providers || []).map((x) => `${x.provider_id}:${x.available}:${x.enabled}:${x.flagship}:${x.balance_usd}`),
      });
      if (sSig !== state._sigStatus) {
        state._sigStatus = sSig;
        if (!snap.status.loading) {
          if (Array.isArray(snap.status.providers)) state.status.providers = snap.status.providers;
          if (Array.isArray(snap.status.roster)) state.status.roster = snap.status.roster;
          if (typeof snap.status.provider_count === "number") state.status.provider_count = snap.status.provider_count;
          if (typeof snap.status.model_count === "number") state.status.model_count = snap.status.model_count;
          if (snap.status.remaining_percent && typeof snap.status.remaining_percent === "object") {
            state.status.remaining_percent = snap.status.remaining_percent;
          }
        }
        routeDirty = true;
        expandDirty = true;
        settingsDirty = true;
      }
    }
    if (snap.runtime && typeof snap.runtime === "object") {
      applyRuntime(snap.runtime, { fromSnapshot: true });
    }
    if (typeof snap.pinned === "boolean" && snap.pinned !== state.pinned) {
      state.pinned = snap.pinned;
      pinBtn.classList.toggle("active", state.pinned);
      settingsDirty = true;
    }
    if (typeof snap.autostart === "boolean" && snap.autostart !== state.autostart) {
      state.autostart = snap.autostart;
      settingsDirty = true;
    }
    if (metadataOnly) {
      if (state.viewMode === "live" && state.autoFollow && !state.hoveringSessions && !state.pinnedRunId) {
        const runningNow = getRunningSessions();
        const curIsRunning = runningNow.some((r) => r.run_id === state.runId);
        if (
          !curIsRunning &&
          state.focusedRunId &&
          state.focusedRunId !== state.runId &&
          runningNow.some((r) => r.run_id === state.focusedRunId)
        ) {
          selectSession(state.focusedRunId, { pin: false });
          return;
        }
      }
      if (routeDirty) {
        renderTopbar();
        renderRouteCard();
      }
      if (expandDirty && state.expanded) renderExpandPane();
      if (settingsDirty) safeRenderSettings();
      return;
    }

    const evs = Array.isArray(snap.events) ? snap.events : [];
    const activeRun = snap.active_run || {};
    const incomingGen = Number(activeRun.generation || 0);
    const incomingRunId = String(snap.run_id || (evs[0] && evs[0].run_id) || activeRun.run_id || "");

    // Reject stale out-of-order snapshots whose generation trails already-ingested live events (single-run mode)
    if (incomingGen > 0 && state.runGeneration > 0 && incomingGen < state.runGeneration && getRunningSessions().length < 2) {
      if (routeDirty) {
        renderTopbar();
        renderRouteCard();
      }
      if (expandDirty && state.expanded) renderExpandPane();
      if (settingsDirty) safeRenderSettings();
      return;
    }
    if (incomingGen > state.runGeneration) state.runGeneration = incomingGen;

    const firstInit = coldStart && !state.didInit && !state.running && !state.events.length && !state.runId;
    state.didInit = true;

    if (state.viewMode === "live") {
      evs.forEach((ev) => cacheRunEvent(ev));
      if (firstInit && evs.length && getRunningSessions().length === 0) {
        const lastEv = evs[evs.length - 1];
        const isStillRunning = lastEv.type !== "run.completed" && lastEv.type !== "run.error";
        const ageSec = lastEv.ts ? Date.now() / 1000 - Number(lastEv.ts) : 9999;
        // On cold start ONLY: if previous run already finished > 180s ago, open in calm Magpie idle state
        if (!isStillRunning && ageSec > 180) {
          state.runId = incomingRunId;
          state.lastSeq = Number(lastEv.seq || 0);
          if (incomingRunId) recordLiveSeq(incomingRunId, state.lastSeq);
          state.idleForced = true;
          renderTopbar();
          renderRouteCard();
          if (state.expanded) renderExpandPane();
          return;
        }
      }
      const running = getRunningSessions();
      const shouldSwitchToFocused =
        state.autoFollow &&
        !state.hoveringSessions &&
        !state.pinnedRunId &&
        state.focusedRunId &&
        state.focusedRunId !== state.runId &&
        running.some((r) => r.run_id === state.focusedRunId) &&
        (!running.some((r) => r.run_id === state.runId) || Date.now() - state.lastFocusSwitchMs >= 2400);

      if (shouldSwitchToFocused) {
        selectSession(state.focusedRunId, { pin: false });
        return;
      }

      if (incomingRunId && incomingRunId !== state.runId && evs.length) {
        if (!state.pinnedRunId || incomingRunId === state.pinnedRunId) {
          state.runId = incomingRunId;
          state.lastSeq = 0;
          state.idleForced = false;
          state.lastFocusSwitchMs = Date.now();
          evs.forEach((ev) => applyEvent(ev, { live: !firstInit }));
          routeDirty = true;
        }
      } else if (evs.length) {
        const prevLen = state.events.length;
        const prevSeq = state.lastSeq;
        evs.forEach((ev) => applyEvent(ev, { live: !firstInit }));
        if (state.events.length !== prevLen || state.lastSeq !== prevSeq) routeDirty = true;
      }
    }

    if (routeDirty || firstInit) {
      renderTopbar();
      renderRouteCard();
    }
    if (expandDirty && state.expanded) renderExpandPane();
    if (settingsDirty) safeRenderSettings();
  }

  async function replayRun(runId) {
    if (!runId || !bridge.loadRunHistory) return;
    try {
      const res = await bridge.loadRunHistory(runId);
      const evs = (res && res.events) || [];
      if (!evs.length) return;
      state.viewMode = "replay";
      state.idleForced = false;
      state.pendingLiveNotice = false;
      state.events = [];
      state.accts = [];
      state.steps = [];
      state.openSteps.clear();
      const firstPayload = evs[0] && evs[0].payload && typeof evs[0].payload === "object" ? evs[0].payload : {};
      state.goalState = firstPayload.goal_state && typeof firstPayload.goal_state === "object" ? { ...firstPayload.goal_state } : null;
      state.goalDrawerOpen = false;
      state.routeWhy = "";
      state.routeDecisionTier = "";
      state.routePrefId = "";
      state.routeScopeKey = "";
      state.routeTaskClass = String(firstPayload.mode || "");
      state.routeOverrideOpen = false;
      state.routeWhyToast = "";
      state.running = false;
      evs.forEach((ev) => applyEvent(ev, { live: false, updateLiveCursor: false }));
      // Explicitly lock running=false AFTER applying replay events so unclosed history never spins forever
      state.running = false;
      state.accts.forEach((a) => {
        if (a.state === "active") a.state = "done";
      });
      renderAll();
    } catch (err) {
      console.error("[DualAI] replayRun failed:", err);
    }
  }

  let _returnToLiveInFlight = false;
  async function returnToLive() {
    if (_returnToLiveInFlight) return;
    _returnToLiveInFlight = true;
    const prevViewMode = state.viewMode;
    let snap = null;
    try {
      if (bridge.getSnapshot) {
        try {
          snap = await bridge.getSnapshot();
        } catch {
          // Keep current replay view intact if transient network/IPC call fails
          state.connectionOk = false;
          renderTopbar();
          return;
        }
      }
      state.viewMode = "live";
      state.pendingLiveNotice = false;
      state.idleForced = false;
      state.pinnedRunId = "";
      state.autoFollow = true;
      state.runId = "";
      state.lastSeq = 0;
      state.events = [];
      state.accts = [];
      state.steps = [];
      state.running = false;
      if (snap) {
        applySnapshot(snap, { coldStart: false });
        return;
      }
      if (prevViewMode === "replay") state.connectionOk = true;
      renderAll();
    } finally {
      _returnToLiveInFlight = false;
    }
  }

  function renderAll() {
    try {
      renderTopbar();
    } catch (err) {
      console.error("[DualAI] renderTopbar failed:", err);
    }
    try {
      renderRouteCard();
    } catch (err) {
      console.error("[DualAI] renderRouteCard failed:", err);
    }
    if (state.expanded) {
      try {
        renderExpandPane();
      } catch (err) {
        console.error("[DualAI] renderExpandPane failed:", err);
      }
    }
    try {
      safeRenderSettings();
    } catch (err) {
      console.error("[DualAI] safeRenderSettings failed:", err);
    }
  }

  // Cold-start identity hydration across all 3 hosts (MCP App / Tauri Desktop / Web HUD)
  if (bridge.getIdentitySummary) {
    Promise.resolve()
      .then(() => bridge.getIdentitySummary())
      .then((idRes) => {
        if (idRes && idRes.ok !== false) {
          state.identitySummary = idRes;
          renderTopbar();
          if (state.view === "settings") safeRenderSettings();
        }
      })
      .catch(() => {});
  }

  // Live 500ms elapsed ticker + midnight date rollover guard (paused when hidden)
  let _lastSeenDay = localTodayStr();
  setInterval(() => {
    if (document.hidden) return;
    const curDay = localTodayStr();
    if (curDay !== _lastSeenDay) {
      _lastSeenDay = curDay;
      renderRouteCard();
      if (state.view === "settings" && !state.providerForm) {
        if (bridge.getUsageStats) {
          const epoch = ++state.usageFetchEpoch;
          bridge
            .getUsageStats({ sourceFilter: state.usageSource, year: state.usageYear })
            .then((us) => {
              if (epoch !== state.usageFetchEpoch) return;
              if (us && us.usage) state.usageStats = us.usage;
              if (us && us.codex_linkage) state.codexLinkage = us.codex_linkage;
              if (us && us.antigravity_linkage) state.antigravityLinkage = us.antigravity_linkage;
              safeRenderSettings();
            })
            .catch(() => safeRenderSettings());
        } else {
          safeRenderSettings();
        }
      }
    }
    if (state.viewMode !== "live") return;
    const runningSessions = getRunningSessions();
    if (!state.running && runningSessions.length === 0) return;
    if (state.startedLocalMs > 0 && state.running) {
      state.elapsedSec = Math.max(state.elapsedSec, (Date.now() - state.startedLocalMs) / 1000);
      rtTimer.textContent = fmtDuration(state.elapsedSec);
      capsuleMeta.textContent = fmtDuration(state.elapsedSec);
    } else if (!state.running && runningSessions.length > 0 && runningSessions[0].started_at) {
      const liveSec = Math.max(0, Date.now() / 1000 - Number(runningSessions[0].started_at));
      capsuleMeta.textContent = fmtDuration(liveSec);
    }
    if (runningSessions.length >= 2) {
      const nowSec = Date.now() / 1000;
      const byRun = new Map(runningSessions.slice(0, 8).map((r) => [r.run_id, r]));
      Array.from(sessionsList.children).forEach((pill) => {
        const rid = pill && pill.dataset ? pill.dataset.runId : "";
        const r = rid ? byRun.get(rid) : null;
        const timeEl = pill._timeEl || (pill.querySelector && pill.querySelector(".session-pill-time"));
        if (r && r.started_at && timeEl) {
          const txt = fmtDuration(Math.max(0, nowSec - Number(r.started_at)));
          if (timeEl.textContent !== txt) timeEl.textContent = txt;
        }
      });
    }
  }, 500);

  root.addEventListener("scroll", hideHmTip, { passive: true });
  window.addEventListener("wheel", hideHmTip, { passive: true });
  sessionsList.addEventListener(
    "scroll",
    () => {
      state.lastSessionsUserScrollMs = Date.now();
    },
    { passive: true }
  );

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      scheduleRedrawWires();
      if (isAnyRouteRunning()) ensureAnimLoop();
    }
  });

  // Initial render
  applyTheme();
  renderAll();

  return {
    state,
    applySnapshot,
    applyActiveRuns,
    applyStatusReport,
    applyRuntime,
    ingestLiveEvent(ev) {
      if (!ev || !ev.type) return;
      cacheRunEvent(ev);
      upsertLocalActiveRunFromEvent(ev);
      const evRunId = String(ev.run_id || "");
      const seq = Number(ev.seq || 0);
      if (evRunId && seq > 0) {
        recordLiveSeq(evRunId, seq);
      }
      if (state.viewMode !== "live") {
        if (ev.type === "run.started") {
          state.pendingLiveNotice = true;
          renderTopbar();
        }
        return;
      }

      const running = getRunningSessions();
      const multiLive = running.length >= 2;
      const isFocusedRun = !state.runId || evRunId === state.runId;

      if (isFocusedRun) {
        applyEvent(ev, { live: true });
        if ((ev.type === "run.completed" || ev.type === "run.error") && state.autoFollow && !state.pinnedRunId) {
          const nextLive = running.find((r) => r.run_id !== evRunId);
          if (nextLive) {
            selectSession(nextLive.run_id, { pin: false });
            return;
          }
        }
      } else {
        // Another concurrent session emitted an event!
        const nowMs = Date.now();
        const evPayload = ev.payload || {};
        const shouldAutoSwitch =
          state.autoFollow &&
          !state.hoveringSessions &&
          !state.pinnedRunId &&
          !Boolean(evPayload.is_subagent) &&
          ((ev.type === "run.started" && nowMs - state.lastFocusSwitchMs >= 2000) ||
            !state.running);
        if (shouldAutoSwitch) {
          state.lastFocusSwitchMs = nowMs;
          const cached = state.runEventsCache.get(evRunId) || [ev];
          hydrateDisplayedRunFromEvents(evRunId, cached, { allowLiveEffects: false });
          if (cached[0] && cached[0].type !== "run.started" && bridge.loadRunHistory) {
            selectSession(evRunId, { pin: false });
          }
        }
      }

      renderTopbar();
      renderRouteCard();
      if (state.expanded) renderExpandPane();
    },
    setHostTheme(theme) {
      if (theme === "dark" || theme === "light") {
        state.hostTheme = theme;
        applyTheme();
      }
    },
    setCollapsed(collapsed) {
      setCollapsedState(collapsed);
    },
    applyBackgroundUpdateInfo(info) {
      if (!info || typeof info !== "object") return;
      state.updateInfo = info;
      renderTopbar();
      if (state.view === "settings") safeRenderSettings();
    },
    notifyJustUpdated(version) {
      const ver = version || APP_VERSION;
      showAppToast(L(`✓ 已自动升级至 Dual AI Swarm v${ver}`, `✓ Updated to Dual AI Swarm v${ver}`), 4200);
    },
    setPinnedState(pinned) {
      state.pinned = Boolean(pinned);
      pinBtn.classList.toggle("active", state.pinned);
      safeRenderSettings();
    },
    setAutostartState(enabled) {
      state.autostart = Boolean(enabled);
      safeRenderSettings();
    },
    setConnectionState(ok) {
      const next = Boolean(ok);
      if (state.connectionOk !== next) {
        state.connectionOk = next;
        renderTopbar();
      }
    },
    openSettingsView({ checkUpdate = false } = {}) {
      toggleSettings(true, { scrollToUpdate: checkUpdate });
      if (checkUpdate) handleCheckUpdate(true);
    },
    notifyRuntimeError(errText) {
      state.runtimeBanner = { ok: false, text: String(errText || "") };
      if (state.view === "settings") safeRenderSettings();
    },
    setCliMissing(missing) {
      state.cliMissing = Boolean(missing);
      cliGuideCard.classList.toggle("show", state.cliMissing);
    },
    getPollCursor() {
      const targetId = state.viewMode === "live" ? state.pinnedRunId || state.runId || state.focusedRunId || "" : state.focusedRunId || "";
      const seq = targetId ? state.liveSeqByRun.get(targetId) || 0 : 0;
      return { target_run_id: targetId, since_seq: seq };
    },
  };
}
