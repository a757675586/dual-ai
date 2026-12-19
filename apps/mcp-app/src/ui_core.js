/**
 * Dual AI Swarm — Shared Apple Liquid Glass × Magpie Minimal Routing UI Core
 * Zero-framework pure-DOM engine shared across MCP App, Tauri Desktop, and Web HUD.
 * Security invariant: All dynamic/untrusted data is rendered strictly via textContent.
 */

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
  },
  "en-US": {
    route: "Routing",
    liveSub: "live · as the swarm router decides",
    liveRunningSub: "live · routing & collaborating",
    replaySub: "replay · click to return live",
    backToLive: "Back to Live",
    settings: "Settings",
    backToRoute: "Back to Routing",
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
    statRequests: "requests",
    statReroutes: "reroutes",
    statErrors: "errors your agent saw",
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

function svgEl(tag, attrs = {}) {
  const n = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) n.setAttribute(k, String(v));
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
  if (isDesktop) document.body.classList.add("is-desktop");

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
    running: false,
    phase: "plan",
    mode: "consult",
    source: "dual", // "chat" | "gateway" | "dual"
    protocol: "", // "" | "openai" | "gemini" | "anthropic"
    leader: "",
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
      sync: { antigravity_hooks: true, gemini_cli_hooks: true, track_tools: true },
      hooks_installed: false,
    },
    runtimeBanner: null,
    runtimePortDraft: "17420",
    copiedKey: "",
    updateInfo: null,
    updateBanner: null,
    history: [],
    metrics: { requests: 0, reroutes: 0, errors: 0, last_error_run_id: "" },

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
    }
    return localizeLegacyText(fallbackText, { stripModel });
  }

  // Theme resolution: auto follows host IDE (for MCP) or crisp Apple Light (for Desktop)
  function resolveTheme() {
    if (state.themePref === "light" || state.themePref === "dark") return state.themePref;
    if (state.hostTheme === "dark" || state.hostTheme === "light") return state.hostTheme;
    if (isDesktop) return "light";
    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) return "dark";
    return "light";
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
      localStorage.setItem("dual_ai_lang", lang);
    } catch {}
    renderAll();
  }

  // ---- Build Static Shell Once ----
  const root = document.getElementById("app");
  root.textContent = "";

  const refs = {};

  // Mini Glass Capsule (Tauri Collapsed Mode)
  const capsuleDot = el("span", { class: "rt-livedot" });
  const capsuleTitle = el("span", { class: "capsule-title", text: "Dual AI" });
  const capsuleMeta = el("span", { class: "capsule-meta tabular", text: "" });
  const capsuleBar = el(
    "div",
    {
      class: "capsule-bar",
      onClick: () => bridge.expandFull && bridge.expandFull(),
    },
    [el("div", { class: "capsule-left" }, [capsuleDot, capsuleTitle]), capsuleMeta]
  );
  refs.capsuleDot = capsuleDot;
  refs.capsuleTitle = capsuleTitle;
  refs.capsuleMeta = capsuleMeta;
  root.appendChild(capsuleBar);

  // Top Bar
  const topTitle = el("span", {
    class: "topbar-title",
    onClick: () => {
      if (state.view === "settings") toggleSettings(false);
    },
  });
  const liveDot = el("span", { class: "rt-livedot" });
  const topSub = el("span", { class: "topbar-sub", ...(isDesktop ? { "data-tauri-drag-region": "" } : {}) });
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
        state.pinned = !state.pinned;
        await bridge.setPinned(state.pinned);
        pinBtn.classList.toggle("active", state.pinned);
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

  const topbar = el("header", { class: "topbar" }, [
    el("div", { class: "topbar-left" }, [
      topTitle,
      liveDot,
      el("div", { class: "topbar-drag", ...(isDesktop ? { "data-tauri-drag-region": "" } : {}) }, [topSub]),
      returnLiveBtn,
    ]),
    el("div", { class: "topbar-right" }, [themeBtn, settingsBtn, winCtrls]),
  ]);
  refs.topTitle = topTitle;
  refs.liveDot = liveDot;
  refs.topSub = topSub;
  refs.returnLiveBtn = returnLiveBtn;
  refs.themeBtn = themeBtn;
  refs.settingsBtn = settingsBtn;
  refs.pinBtn = pinBtn;
  root.appendChild(topbar);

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
  const hubPillEl = el("span", { class: "rt-hub-pill" });
  const hubNode = el("div", { class: "rt-node rt-hub" }, [hubLogoWrap, hubNameEl, hubAddrEl, hubPillEl]);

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

  // Footer with Caption & 3 KPI Counters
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

  const footEl = el("div", { class: "rt-foot" }, [
    capEl,
    el("div", { class: "rt-stats" }, [
      el("div", { class: "rt-stat" }, [statReqVal, statReqLbl]),
      el("div", { class: "rt-stat" }, [statRerouteVal, statRerouteLbl]),
      statErrBtn,
    ]),
  ]);

  const rtCard = el("section", { class: "rt-card" }, [
    el("div", { class: "rt-head" }, [
      el("div", { class: "rt-head-left" }, [
        el("div", { class: "rt-title-row" }, [rtTitle, rtSourceBadge, rtPhaseBadge]),
        el("div", { class: "rt-sub-wrap" }, [rtSub, rtSubToggle]),
      ]),
      el("div", { class: "rt-head-right" }, [rtTimer, clearBtn, expandBtn]),
    ]),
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
  refs.settingsView = settingsView;
  root.appendChild(settingsView);

  // ---- Luminous Orb Flight Engine (4th SVG Layer) ----
  const activeOrbs = [];
  let orbRaf = null;
  let wireGeometry = { agentToHub: null, hubToAccts: new Map() };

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

  function redrawWires() {
    if (state.view !== "route" || state.collapsed) return;
    const sr = stageEl.getBoundingClientRect();
    if (!sr.width || !sr.height) return;
    svgWires.setAttribute("viewBox", `0 0 ${sr.width} ${sr.height}`);
    svgFlows.setAttribute("viewBox", `0 0 ${sr.width} ${sr.height}`);
    svgSky.setAttribute("viewBox", `0 0 ${sr.width} ${sr.height}`);
    svgWires.textContent = "";
    svgFlows.textContent = "";

    const ar = agentNode.getBoundingClientRect();
    const hr = hubNode.getBoundingClientRect();
    const ax = ar.right - sr.left;
    const ay = ar.top + ar.height / 2 - sr.top;
    const hxL = hr.left - sr.left;
    const hyC = hr.top + hr.height / 2 - sr.top;
    const hxR = hr.right - sr.left;
    const hxC = hr.left + hr.width / 2 - sr.left;
    const hyB = hr.bottom - sr.top;

    const a2hPts = makeCurvePoints(ax, ay, hxL, hyC, false);
    wireGeometry.agentToHub = a2hPts;
    const a2hD = curvePathD(a2hPts);
    const a2hClass = state.running ? "wire-base lit" : (!isIdleView() && state.events.length ? "wire-base done" : "wire-base");
    svgWires.appendChild(svgEl("path", { d: a2hD, class: a2hClass }));
    if (state.running) {
      svgFlows.appendChild(svgEl("path", { d: a2hD, class: "wire-flow" }));
    }

    wireGeometry.hubToAccts.clear();
    if (isIdleView()) return;

    const stacked = sr.width <= 580;
    const cards = acctsList.querySelectorAll(".rt-acct");
    if (stacked && cards.length) {
      // Clean left-gutter trunk line branching smoothly into each card's left edge (zero card overlap!)
      const busX = 10;
      const arB = ar.bottom - sr.top;
      const trunkStartY = Math.max(hyB, arB) + 8;
      const hubDropPts = [
        { x: hxC, y: hyB },
        { x: hxC, y: trunkStartY },
        { x: busX, y: trunkStartY },
        { x: busX, y: trunkStartY + 10 },
      ];
      const hubDropD = curvePathD(hubDropPts);
      const anyActive = state.accts.some((a) => a.state === "active");
      const anyDone = state.accts.some((a) => a.state === "done");
      svgWires.appendChild(svgEl("path", { d: hubDropD, class: anyActive ? "wire-base lit" : anyDone ? "wire-base done" : "wire-base" }));
      if (anyActive) svgFlows.appendChild(svgEl("path", { d: hubDropD, class: "wire-flow" }));

      cards.forEach((card) => {
        const key = card.dataset.key || "";
        const cr = card.getBoundingClientRect();
        const tx = cr.left - sr.left;
        const ty = cr.top + cr.height / 2 - sr.top;
        const pts = [
          { x: busX, y: trunkStartY + 8 },
          { x: busX, y: ty },
          { x: busX + 6, y: ty },
          { x: tx, y: ty },
        ];
        wireGeometry.hubToAccts.set(key, pts);
        const d = curvePathD(pts);
        const st = card.dataset.state || "standby";
        const cls = st === "active" ? "wire-base lit" : st === "done" ? "wire-base done" : st === "error" ? "wire-base err" : "wire-base rest";
        svgWires.appendChild(svgEl("path", { d, class: cls }));
        if (st === "active") svgFlows.appendChild(svgEl("path", { d, class: "wire-flow" }));
      });
      return;
    }

    cards.forEach((card) => {
      const key = card.dataset.key || "";
      const cr = card.getBoundingClientRect();
      const pts = makeCurvePoints(hxR, hyC, cr.left - sr.left, cr.top + cr.height / 2 - sr.top, false);
      wireGeometry.hubToAccts.set(key, pts);
      const d = curvePathD(pts);
      const st = card.dataset.state || "standby";
      const cls =
        st === "active"
          ? "wire-base lit"
          : st === "done"
            ? "wire-base done"
            : st === "error"
              ? "wire-base err"
              : "wire-base rest";
      svgWires.appendChild(svgEl("path", { d, class: cls }));
      if (st === "active") {
        svgFlows.appendChild(svgEl("path", { d, class: "wire-flow" }));
      }
    });
  }

  function spawnOrb(pts, { durationMs = 760, variant = "forward", reverse = false } = {}) {
    if (!pts || document.hidden) return;
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const g = svgEl("g");
    const halo = svgEl("circle", { r: "9", class: "pkt-halo" });
    const core = svgEl("circle", {
      r: variant === "forward" ? "4.4" : "4.8",
      class: variant === "error" ? "pkt-core err" : variant === "back" ? "pkt-core back" : "pkt-core",
    });
    g.appendChild(halo);
    g.appendChild(core);
    svgSky.appendChild(g);
    activeOrbs.push({
      g,
      pts: reverse ? [pts[3], pts[2], pts[1], pts[0]] : pts,
      start: performance.now(),
      durationMs,
    });
    if (!orbRaf) orbRaf = requestAnimationFrame(stepOrbs);
  }

  function stepOrbs(now) {
    if (document.hidden) {
      activeOrbs.splice(0).forEach((o) => o.g.remove());
      orbRaf = null;
      return;
    }
    for (let i = activeOrbs.length - 1; i >= 0; i--) {
      const o = activeOrbs[i];
      const rawT = Math.min(1, (now - o.start) / o.durationMs);
      const eased = 1 - Math.pow(1 - rawT, 3);
      const pos = evalCubic(o.pts[0], o.pts[1], o.pts[2], o.pts[3], eased);
      o.g.setAttribute("transform", `translate(${pos.x.toFixed(1)}, ${pos.y.toFixed(1)})`);
      if (rawT >= 1) {
        o.g.remove();
        activeOrbs.splice(i, 1);
      }
    }
    orbRaf = activeOrbs.length ? requestAnimationFrame(stepOrbs) : null;
  }

  function pulseNode(nodeEl) {
    if (!nodeEl) return;
    nodeEl.classList.remove("tick");
    requestAnimationFrame(() => nodeEl.classList.add("tick"));
    nodeEl.addEventListener("animationend", () => nodeEl.classList.remove("tick"), { once: true });
  }

  const stageRo = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => redrawWires()) : null;
  if (stageRo) {
    stageRo.observe(stageEl);
    stageRo.observe(acctsList);
  }

  // ---- Event Ingestion & State Derivation ----
  function isIdleView() {
    if (state.viewMode === "replay") return false;
    if (state.running) return false;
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
    Object.assign(item, patch);
    if (patch.model && !patch.displayName) {
      const info = lookupRosterDisplay(k, patch.model);
      item.displayName = info.displayName || patch.model;
    }
    return item;
  }

  function applyEvent(ev, { live = true } = {}) {
    if (!ev || !ev.type) return;
    if (live && state.viewMode !== "live") {
      if (ev.type === "run.started") {
        state.pendingLiveNotice = true;
        renderTopbar();
      }
      return;
    }
    const seq = Number(ev.seq || 0);
    const runId = String(ev.run_id || "");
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
      state.brief = String(p.brief || ev.summary || "");
      state.briefExpanded = false;
      state.elapsedSec = Number(ev.elapsed_sec || 0);
      state.startedLocalMs = Date.now() - state.elapsedSec * 1000;
      state.candidates = [];
      state.accts = [];
      state.steps = [];
      state.openSteps.clear();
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

    if (ev.type === "phase.route") {
      if (p.upgrade_source) state.source = String(p.upgrade_source);
      if (p.upgrade_mode) state.mode = String(p.upgrade_mode);
      const cands = Array.isArray(p.candidates) ? p.candidates : [];
      if (cands.length) {
        state.candidates = cands;
        cands.slice(0, 4).forEach((c, idx) => {
          upsertAcct(c.node || c.alias || c.provider_id || c.model, {
            alias: c.node || c.alias || c.provider_id,
            model: c.model || "",
            providerLabel: c.provider_label || c.provider_id || "",
            effort: c.effort || "",
            reason: c.reason || (idx === 0 ? "#1 首选" : `候补 #${idx + 1}`),
            reasonI18n: c.reason_i18n || null,
            state: "standby",
          });
        });
        const top = cands[0];
        state.steps.push({
          id: `s-${seq}`,
          kind: "route",
          whoKey: "rankReason",
          who: t("rankReason"),
          text: `${top.provider_label || top.alias || top.provider_id} (${top.model || ""}${top.effort ? ` · ${top.effort}` : ""}) — ${top.reason || ev.summary || ""}`,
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
      const acct = upsertAcct(ev.node, {
        alias: ev.node,
        model: modelVal,
        providerLabel: p.provider_label || "",
        effort: effVal,
        reason: p.reason || dec.reason || ev.summary || "",
        reasonI18n: p.reason_i18n || null,
        state: "active",
        summary: ev.summary || "",
        summaryI18n: p.i18n || null,
        errorTag: "",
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
        state: "done",
        durationMs: dur,
        summary: ev.summary || "",
        summaryI18n: p.i18n || null,
        response: resp,
        errorTag: "",
      });
      const whoLabel = acct ? acct.displayName : ev.node;
      const waitIdx = [...state.steps].reverse().findIndex((s) => s.kind === "wait" && s.acctKey === ev.node);
      const stepObj = {
        id: `s-${seq}`,
        kind: "ok",
        who: whoLabel,
        text: ev.summary || "",
        i18n: p.i18n || (!ev.summary ? { key: "chat.done" } : null),
        stripModel: whoLabel,
        meta: [fmtMs(dur), ev.effort || dec.effort].filter(Boolean).join(" · ") || fmtDuration(ev.elapsed_sec || 0),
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
      const acct = upsertAcct(ev.node, {
        alias: ev.node,
        model: ev.model || "",
        state: "error",
        summary: ev.summary || "",
        summaryI18n: p.i18n || null,
        errorTag: String(p.error_tag || ""),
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
      }
    } else if (ev.type === "run.error") {
      state.running = false;
      state.phase = "verify";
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
      if (live) {
        requestAnimationFrame(() => spawnOrb(wireGeometry.agentToHub, { durationMs: 760, variant: "error", reverse: true }));
      }
    }
  }

  // ---- Renderers ----
  function renderTopbar() {
    topTitle.textContent = t("route");
    topTitle.title = L("回到路由视图", "Back to Routing");
    themeBtn.title = L("切换液态玻璃主题", "Toggle Liquid Glass theme");
    pinBtn.title = L("置顶窗口", "Always on top");
    nextScreenBtn.title = L("切换显示器", "Move to next monitor");
    pillBtn.title = L("折叠为迷你玻璃胶囊", "Collapse to mini glass capsule");
    hideBtn.title = L("隐藏到托盘", "Hide to tray");
    cliGuideTitle.textContent = L("尚未检测到本机 dual-ai CLI 引擎", "Local dual-ai CLI engine not detected");
    cliGuideSub.textContent = L(
      "桌面端负责实时可视化；在终端运行下方命令安装零依赖 Python 引擎并挂载 IDE 插件，完成后点击「重新检测」即可开始使用：",
      "The desktop app visualizes live routing. Run the command below in a terminal to install the zero-dependency Python engine & IDE plugin, then click Re-check:"
    );
    if (!state.cliCopied) cliGuideCopyBtn.textContent = L("复制安装命令", "Copy Install Command");
    if (!cliGuideRetryBtn.disabled) cliGuideRetryBtn.textContent = L("重新检测", "Re-check");
    const isErr = !state.running && state.events.some((e) => e.type === "run.error");
    liveDot.className =
      "rt-livedot" +
      (state.viewMode === "replay"
        ? " replay"
        : state.running
          ? " pulsing"
          : isErr && !isIdleView()
            ? " error"
            : "");
    topSub.textContent =
      state.viewMode === "replay"
        ? t("replaySub")
        : state.running
          ? t("liveRunningSub")
          : t("liveSub");
    returnLiveBtn.textContent = state.pendingLiveNotice
      ? `● ${t("backToLive")} (${L("新请求", "New")})`
      : `‹ ${t("backToLive")}`;
    returnLiveBtn.classList.toggle("show", state.viewMode === "replay");
    settingsBtn.textContent = state.view === "settings" ? `‹ ${t("backToRoute")}` : `${t("settings")} ›`;
    applyTheme();
  }

  function renderCapsule() {
    capsuleDot.className = "rt-livedot" + (state.running ? " pulsing" : "");
    const activeAcct = state.accts.find((a) => a.state === "active") || state.accts[0];
    capsuleTitle.textContent = state.running
      ? `Dual AI · ${activeAcct ? activeAcct.displayName : t("hubWorking")}`
      : `Dual AI · ${t("waitingTitle")}`;
    capsuleMeta.textContent = state.running
      ? fmtDuration(state.elapsedSec)
      : `${state.metrics.requests || 0} ${t("statRequests")}`;
  }

  function renderRouteCard() {
    const idle = isIdleView();
    const isErr = !state.running && state.events.some((e) => e.type === "run.error");
    const isDone = !state.running && !idle && !isErr;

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
      rtTitle.textContent = state.running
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
      rtPhaseBadge.textContent = state.running
        ? String(state.phase || "live").toUpperCase()
        : isErr
          ? "ERROR"
          : "DONE";
      rtTimer.textContent = fmtDuration(state.elapsedSec);
      rtTimer.classList.add("show");
      clearBtn.textContent = t("clearToIdle");
      clearBtn.style.display = state.running ? "none" : "inline-flex";
    }

    expandBtn.textContent = state.expanded ? `⌃ ${t("collapse")}` : `↕ ${t("expand")}`;

    // Stage Topology
    stageEl.className = "rt-stage " + (idle ? "is-idle" : "is-active");
    agentNameEl.textContent = idle ? t("yourAgent") : state.leader || t("yourAgent");
    agentMetaEl.textContent = idle
      ? ""
      : state.source === "gateway" && state.protocol
        ? `/${state.protocol}`
        : state.mode
          ? `/${state.mode}`
          : "";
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
      hubAddrEl.textContent =
        pCnt > 0 || mCnt > 0
          ? L(`${pCnt} 渠道 · ${mCnt} 模型`, `${pCnt} providers · ${mCnt} models`)
          : bridge.hubSubtitle || L("MCP · 本机调度", "MCP · Local Router");
    }
    hubNode.classList.toggle("running", state.running);
    if (idle) {
      hubPillEl.className = "rt-hub-pill";
    } else {
      hubPillEl.className = "rt-hub-pill show";
      hubPillEl.textContent = state.running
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
    }

    // Right Column: Target Model Cards
    acctsList.textContent = "";
    if (!idle) {
      const list = state.accts.length
        ? state.accts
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
      list.forEach((a) => {
        const cls =
          "rt-acct " +
          (a.state === "active" ? "now" : a.state === "done" ? "done" : a.state === "error" ? "err" : "standby") +
          (a.hit ? " hit" : "");
        const statusText =
          a.state === "active"
            ? L("推理中…", "Thinking…")
            : a.state === "done"
              ? `✓ ${fmtMs(a.durationMs) || L("完成", "Done")}`
              : a.state === "error"
                ? L("已改道", "Rerouted")
                : L("候补", "Standby");
        const acctSubText =
          a.state === "done" || a.state === "error"
            ? localizeI18nObj(a.summaryI18n, a.summary || a.reason, { stripModel: a.displayName })
            : localizeI18nObj(a.reasonI18n, a.reason || a.summary, { stripModel: a.displayName });
        const errBadge = a.errorTag || (a.state === "error" ? L("改道", "Reroute") : "");
        const li = el(
          "li",
          {
            class: cls,
            dataset: { key: a.key, state: a.state },
            onClick: () => {
              const targetStep = [...state.steps].reverse().find((s) => s.acctKey === a.key && (s.response || (s.files && s.files.length)));
              if (targetStep) {
                if (state.openSteps.has(targetStep.id)) state.openSteps.delete(targetStep.id);
                else state.openSteps.add(targetStep.id);
                renderSteps();
              }
            },
          },
          [
            errBadge && a.state === "error" ? el("span", { class: "acct-tag", text: errBadge }) : null,
            el("div", { class: "rt-acct-top" }, [
              el("span", { class: "acct-dot" }),
              el("span", { class: "acct-name", text: a.displayName }),
              a.effort ? el("span", { class: "acct-mdl", text: String(a.effort).toUpperCase() }) : null,
              el("span", { class: "acct-status tabular", text: statusText }),
            ]),
            acctSubText || (a.model && a.model !== a.displayName)
              ? el("div", {
                  class: "acct-why",
                  text: [
                    a.model && a.model !== a.displayName ? a.model : "",
                    acctSubText,
                  ]
                    .filter(Boolean)
                    .join(" · "),
                })
              : null,
          ]
        );
        a.hit = false;
        acctsList.appendChild(li);
      });
    }

    // Idle Slot vs Decision Timeline
    emptySlot.textContent = t("noRequestsYet");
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
    statReqVal.textContent = String(reqCount);
    statReqLbl.textContent = t("statRequests");
    statRerouteVal.textContent = String(rerouteCount);
    statRerouteLbl.textContent = t("statReroutes");
    statErrVal.textContent = String(errCount);
    statErrLbl.textContent = t("statErrors");
    statErrBtn.classList.toggle("clickable", errCount > 0 && Boolean(state.metrics.last_error_run_id));
    statErrBtn.title = errCount > 0 ? L("点击查看最近一次异常记录", "Click to inspect the latest error run") : "";

    renderCapsule();
    requestAnimationFrame(() => redrawWires());
  }

  function renderSteps() {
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
            el("span", { class: `step-ico ${step.kind}`, text: icoChar }),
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
                ? el("div", { class: "step-resp", text: step.response || String(step.text || "") })
                : null,
            ])
          : null,
      ]);
      stepsList.appendChild(li);
    });
    if (!state.openSteps.size) {
      requestAnimationFrame(() => {
        stepsList.scrollTop = stepsList.scrollHeight;
      });
    }
  }

  function renderExpandPane() {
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
    }
  }

  // ---- Settings View (Magpie Provider & Auth UX + Apple Liquid Glass) ----
  async function toggleSettings(open, { scrollToGateway = false } = {}) {
    state.view = open ? "settings" : "route";
    state.confirmDeleteId = "";
    rtCard.classList.toggle("is-hidden", state.view === "settings");
    settingsView.classList.toggle("open", state.view === "settings");
    root.scrollTop = 0;
    renderTopbar();
    if (state.view === "settings") {
      state.providerForm = null;
      state.probeResult = null;
      renderSettings();
      if (scrollToGateway) {
        requestAnimationFrame(() => {
          const gwCard = settingsView.querySelector(".js-runtime-card");
          if (gwCard) gwCard.scrollIntoView({ behavior: "smooth", block: "start" });
        });
      }
      await ensureSettingsLoaded();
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
      if (forceRefresh) {
        state.providerBanner = { ok: true, text: L("已刷新所有渠道状态、余量与模型目录。", "Refreshed all provider statuses, quotas, and model catalogs.") };
      }
    } catch (err) {
      state.providerBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      if (state.busyAction === "refresh") state.busyAction = "";
    }
    if (state.view === "settings") renderSettings();
  }

  function startProviderForm(existing = null, preset = null) {
    state.confirmDeleteId = "";
    state.probeResult = null;
    state.providerBanner = null;
    if (existing) {
      const matchedProto =
        PROTO_OPTIONS.find((o) => o.kind === existing.kind && o.wire_api === existing.wire_api) ||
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
        auth_mode: existing.key_source === "env" ? "env" : "vault",
        api_key: "",
        api_key_env: existing.api_key_env || "",
        default_model: existing.default_model || "",
        usage_path: existing.usage_path || "",
        priority: Number(existing.priority || 50),
        has_key: Boolean(existing.has_key),
        key_hint: existing.key_hint || "",
        confirm_endpoint_change: false,
      };
    } else {
      const p = preset || state.presets[0] || {};
      const matchedProto =
        PROTO_OPTIONS.find((o) => o.kind === p.kind && o.wire_api === p.wire_api) || PROTO_OPTIONS[0];
      state.providerForm = {
        isEdit: false,
        enabled: true,
        id: p.preset_id || "",
        display_name: p.label || "",
        protoKey: p.preset_id === "ollama" ? "ollama" : matchedProto.key,
        kind: p.kind || "openai_compat",
        wire_api: p.wire_api || "chat_completions",
        family: p.family || "custom",
        base_url: p.base_url || "https://",
        orig_base_url: "",
        auth_mode: state.vaultSupported ? "vault" : "env",
        api_key: "",
        api_key_env: p.api_key_env || "",
        default_model: p.default_model || "",
        usage_path: p.usage_path || "",
        priority: 50,
        has_key: false,
        key_hint: "",
        confirm_endpoint_change: false,
      };
    }
    renderSettings();
  }

  function renderSettings() {
    settingsView.textContent = "";

    // Card 1: Magpie-Style Providers & Auth
    const provCard = el("div", { class: "settings-card" });
    if (state.providerForm) {
      renderProviderEditor(provCard);
    } else {
      renderProviderList(provCard);
    }
    settingsView.appendChild(provCard);

    // Card 2: Everyday Gemini Sync (Hooks) & Tri-Protocol Local Proxy Gateway
    if (!state.providerForm) {
      const rtSettingsCard = el("div", { class: "settings-card js-runtime-card" });
      renderRuntimeSettingsCard(rtSettingsCard);
      settingsView.appendChild(rtSettingsCard);
    }

    // Card 3: Appearance & Desktop Window Preferences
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
                    state.pinned = !state.pinned;
                    if (bridge.setPinned) await bridge.setPinned(state.pinned);
                    pinBtn.classList.toggle("active", state.pinned);
                    renderSettings();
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
                    const res = await bridge.setAutostart(!state.autostart);
                    if (res && typeof res.enabled === "boolean") state.autostart = res.enabled;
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

    // Card 4: Version & Online Upgrade (GitHub Releases + SHA-256 Verified)
    if (!state.providerForm) {
      const updCard = el("div", { class: "settings-card" });
      renderUpdateCard(updCard);
      settingsView.appendChild(updCard);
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
      const credDesc =
        p.key_hint ||
        (p.key_source === "vault"
          ? L("系统密钥库加密", "OS Vault Encrypted")
          : p.key_source === "env"
            ? `Env: ${p.api_key_env}`
            : L("本机 CLI / 订阅", "Local CLI / OAuth"));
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
            text: p.label,
            onClick: () => startProviderForm(null, p),
          })
        );
      });
      container.appendChild(pGrid);

      // Magpie Smart Paste Helper (with strict single-host/single-key anti-misrouting guard)
      const pasteInput = el("input", {
        class: "glass-input mono",
        type: "text",
        placeholder: t("smartPastePh"),
        autocomplete: "off",
        onInput: (e) => {
          const parsed = parseSmartPaste(e.target.value, state.lang);
          if (!parsed) return;
          e.target.value = "";
          if (parsed.error) {
            state.providerBanner = { ok: false, text: parsed.error };
            renderSettings();
            return;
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
              if (opt.isLocal && (!f.base_url || f.base_url === "https://")) {
                f.base_url = "http://127.0.0.1:11434/v1";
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
        el("div", { class: "seg-bar" }, [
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
        ])
      );

      if (f.auth_mode === "vault") {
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

    container.appendChild(
      el("details", { class: "adv-details" }, [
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
      ])
    );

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
                  base_url: f.base_url,
                  api_key: f.auth_mode === "vault" ? f.api_key : "",
                  api_key_env: f.auth_mode === "env" ? f.api_key_env : "",
                  default_model: f.default_model,
                  usage_path: f.usage_path,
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

  function copyTextFeedback(key, text) {
    if (!text) return;
    const finish = () => {
      state.copiedKey = key;
      if (state.view === "settings") renderSettings();
      setTimeout(() => {
        if (state.copiedKey === key) {
          state.copiedKey = "";
          if (state.view === "settings") renderSettings();
        }
      }, 1600);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(finish).catch(() => {
        try {
          const ta = document.createElement("textarea");
          ta.value = text;
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          document.body.removeChild(ta);
        } catch {}
        finish();
      });
    } else {
      finish();
    }
  }

  async function saveRuntimePatch(patch) {
    if (!bridge.saveRuntimeSettings) return;
    state.busyAction = "runtime";
    state.runtimeBanner = null;
    renderSettings();
    try {
      const res = await bridge.saveRuntimeSettings(patch);
      if (res && res.runtime) applyRuntime(res.runtime);
      state.runtimeBanner =
        res && res.ok === false
          ? { ok: false, text: res.error || L("保存失败", "Failed to save settings") }
          : { ok: true, text: L("已保存并实时应用设置。", "Settings saved and applied.") };
    } catch (err) {
      state.runtimeBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") renderSettings();
    }
  }

  async function triggerGatewayAction(action) {
    if (!bridge.gatewayAction) return;
    state.busyAction = `gw-${action}`;
    state.runtimeBanner = null;
    renderSettings();
    try {
      const res = await bridge.gatewayAction(action);
      if (res && res.runtime) applyRuntime(res.runtime);
      if ((action === "generate_token" || action === "get_token") && res && res.token) {
        copyTextFeedback("gw-token", res.token);
        state.runtimeBanner = {
          ok: true,
          text: L(`本地访问令牌已复制到剪贴板（${res.hint || ""}）。`, `Local gateway token copied to clipboard (${res.hint || ""}).`),
        };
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
      if (state.view === "settings") renderSettings();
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
          text: state.runtimeBanner.text,
        })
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

  async function handleCheckUpdate() {
    if (!bridge.checkUpdate) return;
    state.busyAction = "update-check";
    state.updateBanner = null;
    renderSettings();
    try {
      const res = await bridge.checkUpdate();
      state.updateInfo = res || null;
      if (res && res.ok === false) {
        state.updateBanner = { ok: false, text: res.error || L("检查更新失败，请检查网络连接。", "Update check failed. Please check your network.") };
      } else if (res && res.update_available) {
        state.updateBanner = {
          ok: true,
          text: L(`${t("updateAvailable")} v${res.latest_version}（当前 v${res.current_version}）。`, `${t("updateAvailable")} v${res.latest_version} (current v${res.current_version}).`),
        };
      } else if (res) {
        state.updateBanner = {
          ok: true,
          text: L(`${t("updateUpToDate")}（v${res.current_version || "1.1.0"}）。`, `${t("updateUpToDate")} (v${res.current_version || "1.1.0"}).`),
        };
      }
    } catch (err) {
      state.updateBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") renderSettings();
    }
  }

  async function handleRunUpgrade(target = "engine") {
    if (!bridge.runUpgrade) return;
    state.busyAction = `update-${target}`;
    state.updateBanner = null;
    renderSettings();
    try {
      const res = await bridge.runUpgrade(target);
      if (res && res.check) state.updateInfo = res.check;
      if (res && res.ok) {
        if (target === "desktop") {
          state.updateBanner = {
            ok: true,
            text: L(
              `已下载并${res.sha256_verified ? "通过 SHA-256 校验" : "保存"}桌面端安装包：${res.path || res.filename}`,
              `Downloaded${res.sha256_verified ? " & SHA-256 verified" : ""} desktop installer: ${res.path || res.filename}`
            ),
          };
        } else {
          const stepText = Array.isArray(res.steps) && res.steps.length ? ` (${res.steps.join("; ")})` : "";
          state.updateBanner = {
            ok: true,
            text: `${res.restart_hint || L("升级完成", "Upgrade complete")}${stepText}`,
          };
          if (bridge.getRuntimeStatus) {
            bridge.getRuntimeStatus().then((rt) => rt && applyRuntime(rt)).catch(() => {});
          }
        }
      } else {
        state.updateBanner = { ok: false, text: (res && res.error) || L("升级未完成，请稍后重试。", "Upgrade did not complete. Please retry.") };
      }
    } catch (err) {
      state.updateBanner = { ok: false, text: String(err && err.message ? err.message : err) };
    } finally {
      state.busyAction = "";
      if (state.view === "settings") renderSettings();
    }
  }

  function renderUpdateCard(container) {
    const info = state.updateInfo || {};
    const curVer = info.current_version || "1.1.0";
    const latestVer = info.latest_version || "";
    const hasUpdate = Boolean(info.update_available);
    const busy = Boolean(state.busyAction && state.busyAction.startsWith("update-"));
    const desktopAsset = info.assets && info.assets.desktop;

    container.appendChild(
      el("div", { class: "settings-head" }, [
        el("div", { class: "settings-head-left" }, [
          el("span", { class: "settings-title", text: t("updateTitle") }),
          el("span", { class: "src-badge " + (hasUpdate ? "gateway" : "chat"), text: `v${curVer}` }),
        ]),
        el("button", {
          class: "glass-btn",
          type: "button",
          disabled: busy,
          text: state.busyAction === "update-check" ? t("updateChecking") : t("updateCheckBtn"),
          onClick: handleCheckUpdate,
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

    container.appendChild(
      el("div", { class: "pref-grid" }, [
        el("div", { class: "pref-row" }, [
          el("div", { class: "pref-text" }, [
            el("div", {
              class: "pref-label",
              text: hasUpdate
                ? `${t("updateAvailable")}：v${latestVer}`
                : latestVer
                  ? `${t("updateUpToDate")}（v${curVer}）`
                  : `${t("updateCurrent")}：v${curVer}`,
            }),
            el("div", {
              class: "pref-sub",
              text: L(
                "来自 GitHub Releases (a757675586/dual-ai)，下载自动核验 SHA-256 并同步插件与 hooks.json。",
                "Powered by GitHub Releases (a757675586/dual-ai) with SHA-256 verification and plugin/hooks sync."
              ),
            }),
          ]),
          el("div", { class: "gw-token-row" }, [
            el("button", {
              class: "glass-btn" + (hasUpdate ? " primary" : ""),
              type: "button",
              disabled: busy,
              text: state.busyAction === "update-engine" ? L("升级中…", "Upgrading…") : t("updateApplyEngine"),
              onClick: () => handleRunUpgrade("engine"),
            }),
            desktopAsset || isDesktop
              ? el("button", {
                  class: "glass-btn",
                  type: "button",
                  disabled: busy,
                  text: state.busyAction === "update-desktop" ? L("下载中…", "Downloading…") : t("updateDownloadDesktop"),
                  onClick: () => handleRunUpgrade("desktop"),
                })
              : null,
          ]),
        ]),
      ])
    );

    if (info.release_notes) {
      container.appendChild(
        el("div", {
          class: "notice-banner",
          style: "margin-top:8px;white-space:pre-line;font-size:11.5px;line-height:1.5;",
          text: info.release_notes,
        })
      );
    }
  }

  function applyRuntime(rt) {
    if (!rt || typeof rt !== "object") return;
    if (rt.gateway && typeof rt.gateway === "object") {
      state.runtime.gateway = { ...state.runtime.gateway, ...rt.gateway };
      if (!state.busyAction && (rt.gateway.configured_port || rt.gateway.port)) {
        state.runtimePortDraft = String(rt.gateway.configured_port || rt.gateway.port);
      }
    }
    if (rt.sync && typeof rt.sync === "object") {
      state.runtime.sync = { ...state.runtime.sync, ...rt.sync };
    }
    if (typeof rt.hooks_installed === "boolean") {
      state.runtime.hooks_installed = rt.hooks_installed;
    }
    renderRouteCard();
    if (state.view === "settings" && !state.providerForm) renderSettings();
  }

  // ---- Data Application Helpers ----
  function applyStatusReport(st) {
    if (!st || typeof st !== "object") return;
    if (Array.isArray(st.providers)) state.status.providers = st.providers;
    if (Array.isArray(st.roster)) state.status.roster = st.roster;
    if (typeof st.provider_count === "number") state.status.provider_count = st.provider_count;
    if (typeof st.model_count === "number") state.status.model_count = st.model_count;
    if (Array.isArray(st.notices)) state.status.notices = st.notices;
    renderRouteCard();
    if (state.expanded) renderExpandPane();
    if (state.view === "settings" && !state.providerForm) renderSettings();
  }

  function applySnapshot(snap, { coldStart = false, metadataOnly = false } = {}) {
    if (!snap || typeof snap !== "object") return;
    if (Array.isArray(snap.history)) state.history = snap.history;
    if (snap.metrics && typeof snap.metrics === "object") state.metrics = snap.metrics;
    if (snap.status && typeof snap.status === "object") {
      if (Array.isArray(snap.status.providers) && snap.status.providers.length) state.status.providers = snap.status.providers;
      if (Array.isArray(snap.status.roster) && snap.status.roster.length) state.status.roster = snap.status.roster;
      if (typeof snap.status.provider_count === "number" && snap.status.provider_count > 0) state.status.provider_count = snap.status.provider_count;
      if (typeof snap.status.model_count === "number" && snap.status.model_count > 0) state.status.model_count = snap.status.model_count;
    }
    if (snap.runtime && typeof snap.runtime === "object") {
      applyRuntime(snap.runtime);
    }
    if (typeof snap.autostart === "boolean") state.autostart = snap.autostart;
    if (metadataOnly) {
      renderAll();
      return;
    }

    const evs = Array.isArray(snap.events) ? snap.events : [];
    const activeRun = snap.active_run || {};
    const incomingGen = Number(activeRun.generation || 0);
    const incomingRunId = String(activeRun.run_id || (evs[0] && evs[0].run_id) || "");

    // Reject stale out-of-order snapshots whose generation trails already-ingested live events
    if (incomingGen > 0 && state.runGeneration > 0 && incomingGen < state.runGeneration) {
      renderAll();
      return;
    }
    if (incomingGen > state.runGeneration) state.runGeneration = incomingGen;

    const firstInit = coldStart && !state.didInit && !state.running && !state.events.length && !state.runId;
    state.didInit = true;

    if (state.viewMode === "live") {
      if (firstInit && evs.length) {
        const lastEv = evs[evs.length - 1];
        const isStillRunning = lastEv.type !== "run.completed" && lastEv.type !== "run.error";
        const ageSec = lastEv.ts ? Date.now() / 1000 - Number(lastEv.ts) : 9999;
        // On cold start ONLY: if previous run already finished > 180s ago, open in calm Magpie idle state
        if (!isStillRunning && ageSec > 180) {
          state.runId = incomingRunId;
          state.lastSeq = Number(lastEv.seq || 0);
          state.idleForced = true;
          renderAll();
          return;
        }
      }
      if (incomingRunId && incomingRunId !== state.runId && evs.length) {
        state.runId = incomingRunId;
        state.lastSeq = 0;
        state.idleForced = false;
        evs.forEach((ev) => applyEvent(ev, { live: !firstInit }));
      } else if (evs.length) {
        evs.forEach((ev) => applyEvent(ev, { live: !firstInit }));
      }
    }
    renderAll();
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
      state.running = false;
      evs.forEach((ev) => applyEvent(ev, { live: false }));
      renderAll();
    } catch {}
  }

  async function returnToLive() {
    state.viewMode = "live";
    state.pendingLiveNotice = false;
    state.idleForced = false;
    state.runId = "";
    state.lastSeq = 0;
    if (bridge.getSnapshot) {
      const snap = await bridge.getSnapshot();
      if (snap) applySnapshot(snap, { coldStart: false });
    } else {
      renderAll();
    }
  }

  function renderAll() {
    renderTopbar();
    renderRouteCard();
    if (state.expanded) renderExpandPane();
    if (state.view === "settings") renderSettings();
  }

  // Live 1s elapsed ticker while running (paused when hidden)
  setInterval(() => {
    if (!state.running || document.hidden || state.viewMode !== "live") return;
    if (state.startedLocalMs > 0) {
      state.elapsedSec = Math.max(state.elapsedSec, (Date.now() - state.startedLocalMs) / 1000);
      rtTimer.textContent = fmtDuration(state.elapsedSec);
      capsuleMeta.textContent = fmtDuration(state.elapsedSec);
    }
  }, 500);

  if (window.matchMedia) {
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
      if (state.themePref === "auto") applyTheme();
    });
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) requestAnimationFrame(() => redrawWires());
  });

  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (state.view === "settings") {
      if (state.providerForm) {
        state.providerForm = null;
        state.probeResult = null;
        renderSettings();
      } else {
        toggleSettings(false);
      }
    } else if (state.expanded) {
      state.expanded = false;
      renderExpandPane();
    }
  });

  // Initial render
  applyTheme();
  renderAll();

  return {
    state,
    applySnapshot,
    applyStatusReport,
    applyRuntime,
    ingestLiveEvent(ev) {
      applyEvent(ev, { live: true });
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
      state.collapsed = Boolean(collapsed);
      document.body.classList.toggle("is-collapsed", state.collapsed);
      renderCapsule();
      if (!state.collapsed) requestAnimationFrame(() => redrawWires());
    },
    setCliMissing(missing) {
      state.cliMissing = Boolean(missing);
      cliGuideCard.classList.toggle("show", state.cliMissing);
    },
    getPollCursor() {
      return { target_run_id: state.runId || "", since_seq: state.lastSeq || 0 };
    },
  };
}
