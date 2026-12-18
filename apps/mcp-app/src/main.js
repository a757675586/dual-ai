import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";

/* global __APP_ICON_PNG_URI__, __APP_ICON_SVG_URI__ */

const NODE_COLORS = {
  codex: "#2dd4bf",
  carbon: "#6366f1",
  neon: "#38bdf8",
  hydrogen: "#84cc16",
  sonnet: "#a78bfa",
  opus: "#f59e0b",
};

const ORBIT_POS = [
  { x: 50, y: 16 },
  { x: 80, y: 30 },
  { x: 80, y: 70 },
  { x: 50, y: 84 },
  { x: 20, y: 70 },
  { x: 20, y: 30 },
];

const FILE_POS = [
  { x: 32, y: 14 },
  { x: 68, y: 14 },
  { x: 91, y: 50 },
  { x: 68, y: 86 },
  { x: 32, y: 86 },
  { x: 9, y: 50 },
];

const PROTOCOL_SEGMENTS = [
  { id: "openai_chat", label: "OpenAI Chat", kind: "openai_compat", wire_api: "chat_completions", family: "custom", auth: "key", urlPh: "https://api.openai.com/v1" },
  { id: "openai_resp", label: "Responses", kind: "openai_compat", wire_api: "responses", family: "codex", auth: "key", urlPh: "https://api.openai.com/v1" },
  { id: "anthropic", label: "Anthropic", kind: "anthropic_compat", wire_api: "messages", family: "claude", auth: "key", urlPh: "https://api.anthropic.com" },
  { id: "gemini", label: "Gemini", kind: "gemini_api", wire_api: "generate_content", family: "gemini", auth: "key", urlPh: "https://generativelanguage.googleapis.com" },
  { id: "ollama", label: "Ollama 本地", kind: "openai_compat", wire_api: "chat_completions", family: "custom", auth: "local_gateway", urlPh: "http://127.0.0.1:11434/v1" },
];

const DEFAULT_ROSTER = [
  { id: "codex", display_name: "GPT-6.3-Astra", model: "gpt-6.3-astra", role_tag: "IMPLEMENT", role_zh: "工程实现", role_en: "Engineering", available: true },
  { id: "carbon", display_name: "Gemini 4 Carbon", model: "gemini-4-carbon-high", role_tag: "ARCHITECT", role_zh: "架构设计", role_en: "Architecture", available: true },
  { id: "neon", display_name: "Gemini 4 Neon", model: "gemini-4-neon-high", role_tag: "ANALYZE", role_zh: "推理核验", role_en: "Analysis", available: true },
  { id: "hydrogen", display_name: "Gemini 4 Hydrogen", model: "gemini-4-hydrogen-low", role_tag: "EXTRACT", role_zh: "高速整理", role_en: "Fast Extract", available: true },
  { id: "sonnet", display_name: "Claude 5.5 Sonnet", model: "claude-sonnet-5-5-high", role_tag: "WRITE", role_zh: "交互文案", role_en: "Writing & UX", available: true },
  { id: "opus", display_name: "Claude 5.5 Opus", model: "claude-opus-5-5-high", role_tag: "REVIEW", role_zh: "独立审查", role_en: "Critical Review", available: true },
];

const SIMULATION_STEPS = [
  { t: 0.37, phase: "plan", node: "codex", model: "gpt-6.3-astra", effort: "medium", file: "auth.py", ms: 0, pct: 15, zh: "读取登录接口，定位限流入口与并发边界。", en: "Inspecting login endpoint for rate-limit entrypoints." },
  { t: 2.15, phase: "route", node: "carbon", model: "gemini-4-carbon-high", effort: "high", file: "policy.md", ms: 1, pct: 34, zh: "设计滑动窗口数据结构与键隔离策略。", en: "Designing sliding-window key isolation policy." },
  { t: 4.10, phase: "route", node: "neon", model: "gemini-4-neon-xhigh", effort: "xhigh", file: "window.py", ms: 1, pct: 52, zh: "核验并发竞态：读写计数必须原子执行。", en: "Verifying race conditions: atomic increment required." },
  { t: 5.52, phase: "route", node: "hydrogen", model: "gemini-4-hydrogen-low", effort: "low", file: "cases.csv", ms: 1, pct: 65, zh: "整理第 5 次/第 6 次边界与窗口恢复用例。", en: "Extracting boundary cases for attempts #5, #6 and expiry." },
  { t: 7.20, phase: "review", node: "opus", model: "claude-opus-5-5-high", effort: "high", file: "review.diff", ms: 2, pct: 80, zh: "独立审查发现缺少时钟回拨与代理头伪造保护。", en: "Independent review caught clock-skew and XFF spoofing gaps." },
  { t: 8.60, phase: "review", node: "sonnet", model: "claude-sonnet-5-5-medium", effort: "medium", file: "errors.json", ms: 2, pct: 90, zh: "补充标准 429 响应文案与 Retry-After 提示。", en: "Refining HTTP 429 response body and Retry-After guidance." },
  { t: 10.80, phase: "verify", node: "hub", model: "gpt-6.3-astra", effort: "medium", file: "pytest", ms: 4, pct: 100, done: true, zh: "合并建议并通过边界单测，全部验证通过。", en: "Merged feedback and verified all rate-limit boundary tests." },
];

const state = {
  lang: "zh-CN",
  viewMode: "live",
  leader: "Antigravity",
  phase: "plan",
  running: false,
  allowPaid: false,
  roster: structuredClone(DEFAULT_ROSTER),
  nodeStates: {},
  activeFiles: [],
  litFile: "",
  events: [],
  lastRunId: "",
  lastGeneration: 0,
  lastSeq: 0,
  statusData: null,
  presetsData: null,
  historyRuns: [],
  simTimer: null,
  pollTimer: null,
  pollInFlight: false,
  pollGen: 0,
  drawerMode: null,
  providerForm: null,
  confirmDeleteId: "",
  pendingLiveNotice: false,
};

const $ = (id) => document.getElementById(id);

const appIcons = [];
if (typeof __APP_ICON_PNG_URI__ === "string" && __APP_ICON_PNG_URI__) {
  appIcons.push({ src: __APP_ICON_PNG_URI__, mimeType: "image/png", sizes: ["48x48"] });
}
if (typeof __APP_ICON_SVG_URI__ === "string" && __APP_ICON_SVG_URI__) {
  appIcons.push({ src: __APP_ICON_SVG_URI__, mimeType: "image/svg+xml", sizes: ["any"] });
}
const app = new App({ name: "Dual AI Swarm", version: "1.0.0", ...(appIcons.length ? { icons: appIcons } : {}) }, {});

function fmtSec(sec) {
  return `T+${Math.max(0, Number(sec) || 0).toFixed(2).padStart(5, "0")}`;
}

function computeOrbitPos(index, total) {
  if (total <= 6) return ORBIT_POS[index] || ORBIT_POS[0];
  const angle = -Math.PI / 2 + (index / total) * Math.PI * 2;
  const rx = total > 10 ? (index % 2 === 0 ? 39 : 29) : 37;
  const ry = total > 10 ? (index % 2 === 0 ? 37 : 27) : 35;
  return {
    x: 50 + rx * Math.cos(angle),
    y: 50 + ry * Math.sin(angle),
  };
}

function setPhase(phase) {
  state.phase = phase;
  const order = ["plan", "route", "review", "verify"];
  const idx = order.indexOf(phase);
  document.querySelectorAll(".phase-item").forEach((el) => {
    const pi = order.indexOf(el.getAttribute("data-phase"));
    el.classList.remove("active", "done");
    if (pi === idx) el.classList.add("active");
    else if (pi >= 0 && pi < idx) el.classList.add("done");
  });
}

function setMilestone(idx) {
  document.querySelectorAll(".ms-item").forEach((el) => {
    const mi = Number(el.getAttribute("data-ms"));
    el.classList.remove("active", "done");
    if (mi === idx) el.classList.add("active");
    else if (mi < idx) el.classList.add("done");
  });
}

function updateTicker(sec, badge, msg, file, pct) {
  $("ticker-time").textContent = fmtSec(sec);
  $("ticker-badge").textContent = String(badge || "HUB").toUpperCase();
  $("ticker-msg").textContent = msg || "";
  const fEl = $("ticker-file");
  if (file) {
    fEl.textContent = file;
    fEl.style.display = "inline-block";
  } else {
    fEl.style.display = "none";
  }
  if (typeof pct === "number") {
    $("progress-fill").style.width = `${Math.max(0, Math.min(100, pct))}%`;
  }
}

function renderOrbitAndRoster() {
  const svg = $("star-svg");
  const nodesLayer = $("nodes-layer");
  const filesLayer = $("files-layer");
  const rosterGrid = $("roster-grid");
  svg.textContent = "";
  nodesLayer.textContent = "";
  filesLayer.textContent = "";
  rosterGrid.textContent = "";

  const ns = "http://www.w3.org/2000/svg";
  const mkSvg = (tag, attrs) => {
    const el = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    return el;
  };

  svg.appendChild(mkSvg("ellipse", { cx: 500, cy: 200, rx: 320, ry: 148, class: "orbit-ring" }));
  svg.appendChild(mkSvg("circle", { cx: 500, cy: 200, r: 88, class: "orbit-ring inner" }));

  const slots = state.roster.slice(0, 20);
  const compact = slots.length > 6;
  slots.forEach((slot, i) => {
    const pos = computeOrbitPos(i, slots.length);
    const color = NODE_COLORS[slot.id] || "#38bdf8";
    const info = state.nodeStates[slot.id] || state.nodeStates[slot.provider_id] || { state: "idle" };
    const tx = pos.x * 10;
    const ty = pos.y * 4.0;

    svg.appendChild(mkSvg("line", { x1: 500, y1: 200, x2: tx, y2: ty, class: "beam-base" }));
    if (info.state === "active") {
      const line = mkSvg("line", { x1: 500, y1: 200, x2: tx, y2: ty, class: "beam-active", stroke: color });
      line.style.color = color;
      svg.appendChild(line);
      const dot = mkSvg("circle", { r: 4.5, fill: color });
      dot.appendChild(mkSvg("animateMotion", { dur: "1.1s", repeatCount: "indefinite", path: `M 500 200 L ${tx} ${ty}` }));
      svg.appendChild(dot);
    } else if (info.state === "done") {
      svg.appendChild(mkSvg("line", { x1: 500, y1: 200, x2: tx, y2: ty, class: "beam-done", stroke: color }));
    }

    const card = document.createElement("div");
    card.className = "orbit-node" + (compact ? " compact" : "");
    if (!slot.available && state.viewMode !== "sim") card.classList.add("unavailable");
    if (info.state === "active") card.classList.add("active");
    if (info.state === "done") card.classList.add("done");
    card.style.left = `${pos.x}%`;
    card.style.top = `${pos.y}%`;
    card.style.setProperty("--node-color", color);
    card.addEventListener("click", () => openDrawer("inspect", slot.id));

    const top = document.createElement("div");
    top.className = "node-top";
    const dotEl = document.createElement("span");
    dotEl.className = "node-dot";
    const nameEl = document.createElement("span");
    nameEl.className = "node-name";
    nameEl.textContent = info.model || slot.display_name || slot.model || slot.id;
    const effEl = document.createElement("span");
    effEl.className = "node-eff";
    effEl.textContent = (info.effort || slot.role_tag || "").toUpperCase();
    top.append(dotEl, nameEl, effEl);

    const sub = document.createElement("div");
    sub.className = "node-sub";
    const roleEl = document.createElement("span");
    roleEl.textContent = state.lang === "zh-CN" ? (slot.role_zh || slot.role_tag) : (slot.role_en || slot.role_tag);
    const stEl = document.createElement("span");
    stEl.className = "node-status";
    if (info.state === "active") stEl.textContent = state.lang === "zh-CN" ? "推理中…" : "RUNNING";
    else if (info.state === "done") stEl.textContent = info.durationMs ? `✓ ${(info.durationMs / 1000).toFixed(1)}s` : "✓ DONE";
    else if (info.state === "error") stEl.textContent = "✕ ERR";
    else stEl.textContent = slot.available || state.viewMode === "sim" ? "READY" : "OFF";
    sub.append(roleEl, stEl);
    card.append(top, sub);
    nodesLayer.appendChild(card);

    const rCard = document.createElement("div");
    rCard.className = "roster-card";
    if (!slot.available && state.viewMode !== "sim") rCard.classList.add("unavailable");
    if (info.state === "active") rCard.classList.add("active");
    if (info.state === "done") rCard.classList.add("done");
    rCard.style.setProperty("--node-color", color);
    rCard.addEventListener("click", () => openDrawer("inspect", slot.id));

    const rTop = document.createElement("div");
    rTop.className = "rc-top";
    const rNum = document.createElement("span");
    rNum.textContent = String(i + 1).padStart(2, "0");
    const rDot = document.createElement("span");
    rDot.className = "rc-dot";
    rTop.append(rNum, rDot);

    const rName = document.createElement("div");
    rName.className = "rc-name";
    rName.textContent = (info.state !== "idle" && info.model) ? info.model : (slot.display_name || slot.model || slot.id);
    const rRole = document.createElement("div");
    rRole.className = "rc-role";
    rRole.textContent = state.lang === "zh-CN" ? (slot.role_zh || slot.role_tag) : (slot.role_en || slot.role_tag);
    const rTag = document.createElement("span");
    rTag.className = "rc-tag";
    rTag.textContent = info.effort ? `${slot.role_tag} · ${info.effort.toUpperCase()}` : slot.role_tag;
    rCard.append(rTop, rName, rRole, rTag);
    rosterGrid.appendChild(rCard);
  });

  state.activeFiles.slice(0, 6).forEach((fname, idx) => {
    const fp = FILE_POS[idx];
    const fEl = document.createElement("div");
    fEl.className = "file-float" + (state.litFile === fname ? " lit" : "");
    fEl.style.left = `${fp.x}%`;
    fEl.style.top = `${fp.y}%`;
    fEl.textContent = fname;
    filesLayer.appendChild(fEl);
  });

  $("center-hub").classList.toggle("running", state.running);
  $("hub-leader").textContent = `${state.leader} · ${state.lang === "zh-CN" ? "负责人" : "Leader"}`;
  $("hub-state").textContent = state.running ? "ACTIVE" : (state.events.length ? "COMPLETE" : "STANDBY");
  $("live-notice-pill").classList.toggle("show", state.pendingLiveNotice && state.viewMode !== "live");
}

function applySingleEventToState(ev) {
  if (!ev || !ev.type) return;
  const p = ev.payload || {};
  const seq = Number(ev.seq || 0);
  if (seq > state.lastSeq) state.lastSeq = seq;

  if (ev.type === "run.started") {
    state.events = [ev];
    state.nodeStates = {};
    state.running = true;
    state.activeFiles = ev.files || [];
    state.litFile = state.activeFiles[0] || "";
    state.leader = (p.leader || "Antigravity").toUpperCase();
    if (p.brief) $("cmd-input").value = p.brief;
    setPhase("plan");
    setMilestone(0);
    updateTicker(ev.elapsed_sec || 0, state.leader, ev.summary, state.litFile, 12);
  } else {
    state.events.push(ev);
  }
  if (Array.isArray(p.roster) && p.roster.length) state.roster = p.roster;
  if (typeof p.provider_count === "number") $("cnt-providers").textContent = String(p.provider_count).padStart(2, "0");
  if (typeof p.model_count === "number") $("cnt-models").textContent = String(p.model_count).padStart(2, "0");
  if (ev.files && ev.files.length) {
    state.activeFiles = ev.files;
    state.litFile = ev.files[0];
  }
  if (ev.phase) setPhase(ev.phase);
  if (ev.type === "phase.route") {
    setMilestone(1);
    updateTicker(ev.elapsed_sec, "ROUTER", ev.summary, state.litFile, 32);
  } else if (ev.type === "phase.changed") {
    state.running = true;
    const ms = ev.phase === "verify" ? 3 : (ev.phase === "review" ? 2 : (ev.phase === "route" ? 1 : 0));
    const pct = ev.phase === "verify" ? 86 : (ev.phase === "review" ? 65 : (ev.phase === "route" ? 32 : 18));
    setMilestone(ms);
    updateTicker(ev.elapsed_sec, (ev.phase || "PLAN").toUpperCase(), ev.summary, state.litFile, pct);
  } else if (ev.type === "worker.started") {
    state.running = true;
    state.nodeStates[ev.node] = { state: "active", model: ev.model, effort: ev.effort };
    setMilestone(ev.phase === "verify" ? 3 : 2);
    updateTicker(ev.elapsed_sec, ev.node, ev.summary, state.litFile, 64);
  } else if (ev.type === "worker.completed") {
    state.nodeStates[ev.node] = {
      state: "done",
      model: ev.model,
      effort: ev.effort,
      durationMs: p.duration_ms || 0,
      response: p.response || "",
    };
    setMilestone(3);
    updateTicker(ev.elapsed_sec, ev.node, ev.summary, state.litFile, 88);
  } else if (ev.type === "worker.failed") {
    state.nodeStates[ev.node] = { state: "error", model: ev.model, effort: ev.effort, response: ev.summary || "" };
    updateTicker(ev.elapsed_sec, ev.node, ev.summary, state.litFile, 78);
  } else if (ev.type === "run.completed") {
    state.running = false;
    setPhase("verify");
    setMilestone(4);
    updateTicker(ev.elapsed_sec, "DONE", ev.summary, state.litFile, 100);
  } else if (ev.type === "run.error") {
    state.running = false;
    setPhase("verify");
    updateTicker(ev.elapsed_sec, "ERROR", ev.summary, state.litFile, 100);
  }
}

function ingestEventsBatch(evs) {
  if (!Array.isArray(evs) || !evs.length) return;
  evs.forEach((ev) => applySingleEventToState(ev));
  renderOrbitAndRoster();
  if (state.drawerMode === "inspect") renderInspectorBody();
}

function pickRepresentativeRosterFallback(status) {
  const ordered = [...(status.providers || [])].sort((a, b) => {
    const ar = a.enabled === false ? 2 : (a.available ? 0 : 1);
    const br = b.enabled === false ? 2 : (b.available ? 0 : 1);
    if (ar !== br) return ar - br;
    return (a.priority ?? 50) - (b.priority ?? 50);
  });
  const availMap = {};
  ordered.forEach((p) => {
    const seen = new Set();
    (p.models || []).forEach((m) => {
      if (seen.has(m.alias)) return;
      seen.add(m.alias);
      const flagshipMatch = p.flagship ? (p.models || []).find((x) => x.alias === m.alias && x.slug === p.flagship) : null;
      const rep = flagshipMatch || m;
      const existing = availMap[m.alias];
      if (existing && existing.available) return;
      if (existing && !p.available) return;
      availMap[m.alias] = {
        available: Boolean(p.available && p.enabled !== false),
        model: m.alias === "codex" && p.flagship ? p.flagship : rep.slug,
        display_name: rep.display_name || rep.slug,
        provider_id: p.provider_id,
      };
    });
  });
  return state.roster.map((slot) => {
    const live = availMap[slot.id];
    return live ? { ...slot, ...live } : { ...slot, available: false };
  });
}

function syncStatusHeader(status) {
  if (!status) return;
  state.statusData = status;
  $("cnt-providers").textContent = String(status.provider_count || 0).padStart(2, "0");
  $("cnt-models").textContent = String(status.model_count || 0).padStart(2, "0");
  if (!state.running) {
    if (Array.isArray(status.roster) && status.roster.length) {
      state.roster = status.roster;
    } else if (Array.isArray(status.providers) && status.providers.length) {
      state.roster = pickRepresentativeRosterFallback(status);
    }
    renderOrbitAndRoster();
  }
}

function applyStructuredPayload(sc) {
  if (!sc || typeof sc !== "object") return;
  if (sc.status && !sc.status.loading) syncStatusHeader(sc.status);
  else if (sc.status && typeof sc.status.provider_count === "number") {
    $("cnt-providers").textContent = String(sc.status.provider_count || 0).padStart(2, "0");
  }
  if (Array.isArray(sc.history)) state.historyRuns = sc.history;
  if (sc.initial_mode === "simulation") {
    startSimulation();
    return;
  }

  const activeRun = sc.active_run || null;
  const evs = Array.isArray(sc.events) ? sc.events : [];
  const incomingRunId = String((activeRun && activeRun.run_id) || (evs[0] && evs[0].run_id) || "");
  const incomingGen = Number((activeRun && activeRun.generation) || 0);

  if (state.viewMode !== "live") {
    if (incomingRunId && (incomingRunId !== state.lastRunId || incomingGen !== state.lastGeneration)) {
      if (activeRun && activeRun.status === "running") {
        state.pendingLiveNotice = true;
        renderOrbitAndRoster();
      }
    }
    return;
  }

  if (!evs.length) return;
  const isNewRun = incomingRunId !== state.lastRunId || (incomingGen > 0 && incomingGen !== state.lastGeneration);
  if (isNewRun) {
    state.lastRunId = incomingRunId;
    state.lastGeneration = incomingGen;
    state.lastSeq = 0;
    state.nodeStates = {};
    state.events = [];
    ingestEventsBatch(evs);
    return;
  }

  const unseen = evs.filter((e) => Number(e.seq || 0) > state.lastSeq);
  if (unseen.length) {
    ingestEventsBatch(unseen);
  }
}

function setViewMode(mode) {
  state.viewMode = mode;
  if (mode === "live") state.pendingLiveNotice = false;
  $("mode-live").classList.toggle("active", mode === "live");
  $("mode-sim").classList.toggle("active", mode === "sim");
  $("mode-replay").classList.toggle("active", mode === "replay");
  $("live-notice-pill").classList.toggle("show", state.pendingLiveNotice && mode !== "live");
}

function stopSimulation() {
  if (state.simTimer) {
    clearTimeout(state.simTimer);
    state.simTimer = null;
  }
}

function startSimulation() {
  stopSimulation();
  setViewMode("sim");
  state.roster = structuredClone(DEFAULT_ROSTER);
  state.nodeStates = {};
  state.events = [];
  state.running = true;
  state.leader = "Codex";
  state.activeFiles = ["auth.py", "policy.md", "window.py", "cases.csv", "review.diff", "pytest"];
  $("cnt-providers").textContent = "03";
  $("cnt-models").textContent = "06";
  $("cmd-input").value = state.lang === "zh-CN" ? "给登录接口加上限流，检查规则及边界。" : "Add login rate limiting and verify edge cases.";

  let i = 0;
  const step = () => {
    if (state.viewMode !== "sim") return;
    const s = SIMULATION_STEPS[i];
    if (!s) {
      state.running = false;
      renderOrbitAndRoster();
      state.simTimer = setTimeout(() => { if (state.viewMode === "sim") startSimulation(); }, 2500);
      return;
    }
    for (const k of Object.keys(state.nodeStates)) {
      if (state.nodeStates[k].state === "active" && k !== s.node) state.nodeStates[k].state = "done";
    }
    if (s.node !== "hub") {
      state.nodeStates[s.node] = {
        state: s.done ? "done" : "active",
        model: s.model,
        effort: s.effort,
        durationMs: 1100,
        response: state.lang === "zh-CN" ? s.zh : s.en,
      };
    }
    state.litFile = s.file;
    setPhase(s.phase);
    setMilestone(s.ms);
    updateTicker(s.t, s.node === "hub" ? "VERIFY" : s.node, state.lang === "zh-CN" ? s.zh : s.en, s.file, s.pct);
    if (s.done) state.running = false;
    renderOrbitAndRoster();
    i += 1;
    state.simTimer = setTimeout(step, 1200);
  };
  step();
}

async function callAppTool(name, args = {}) {
  const res = await app.callServerTool({ name, arguments: args });
  if (res && res.structuredContent) return res.structuredContent;
  const txt = res && res.content && res.content[0] && res.content[0].text;
  return { ok: !(res && res.isError), error: txt || "Tool call returned no structured payload" };
}

async function pollLiveSnapshot(refreshStatus = false) {
  if (state.pollInFlight && !refreshStatus) return;
  state.pollInFlight = true;
  const myGen = ++state.pollGen;
  try {
    const args = { refresh_status: Boolean(refreshStatus) };
    if (state.viewMode === "live" && state.lastRunId && state.lastSeq > 0) {
      args.target_run_id = state.lastRunId;
      args.since_seq = state.lastSeq;
    }
    const sc = await callAppTool("dual_ai_app_snapshot", args);
    if (myGen === state.pollGen && sc) {
      applyStructuredPayload(sc);
    }
  } catch (_) {
    // Host bridge transient error; keep polling cleanly
  } finally {
    state.pollInFlight = false;
  }
}

function scheduleNextPoll() {
  if (state.pollTimer) clearTimeout(state.pollTimer);
  const interval = state.running ? 380 : 1000;
  state.pollTimer = setTimeout(async () => {
    await pollLiveSnapshot(false);
    scheduleNextPoll();
  }, interval);
}

function openDrawer(mode, focusNode = null) {
  state.drawerMode = mode;
  $("drawer-backdrop").classList.add("open");
  $("drawer").classList.add("open");
  if (mode === "inspect") {
    $("drawer-title").textContent = state.lang === "zh-CN" ? "调用详情与模型回复" : "Run Outputs";
    renderInspectorBody(focusNode);
  } else if (mode === "providers") {
    $("drawer-title").textContent = state.lang === "zh-CN" ? "渠道与授权配置 (Magpie 风格)" : "Providers & Auth";
    renderProvidersDrawer(true);
  } else if (mode === "history") {
    $("drawer-title").textContent = state.lang === "zh-CN" ? "历史调用回放" : "History Replay";
    renderHistoryDrawer();
  }
}

function closeDrawer() {
  state.drawerMode = null;
  state.providerForm = null;
  state.confirmDeleteId = "";
  $("drawer-backdrop").classList.remove("open");
  $("drawer").classList.remove("open");
}

function renderInspectorBody(focusNode = null) {
  const body = $("drawer-body");
  body.textContent = "";
  const entries = Object.entries(state.nodeStates).filter(([, v]) => v.response || v.state !== "idle");
  if (focusNode) entries.sort((a, b) => (a[0] === focusNode ? -1 : b[0] === focusNode ? 1 : 0));
  if (!entries.length) {
    const d = document.createElement("div");
    d.className = "resp-block";
    d.textContent = state.lang === "zh-CN" ? "暂无输出，可在下方输入框发起调用或点击 SIMULATION 演示。" : "No outputs yet.";
    body.appendChild(d);
    return;
  }
  entries.forEach(([alias, info]) => {
    const box = document.createElement("div");
    box.className = "resp-block";
    const meta = document.createElement("div");
    meta.className = "resp-meta";
    meta.textContent = `${alias.toUpperCase()} · ${info.model || "-"} · effort=${info.effort || "-"}`;
    const pre = document.createElement("div");
    pre.className = "resp-pre";
    pre.textContent = info.response || "(running...)";
    box.append(meta, pre);
    body.appendChild(box);
  });
}

function makeEl(tag, cls, text) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text !== undefined) el.textContent = text;
  return el;
}

function detectSegmentForProvider(p) {
  if (p.kind === "anthropic_compat") return "anthropic";
  if (p.kind === "gemini_api") return "gemini";
  if (p.auth_mode === "local_gateway" || (p.base_url || "").includes("11434") || (p.base_url || "").includes("1234")) return "ollama";
  if (p.wire_api === "responses") return "openai_resp";
  return "openai_chat";
}

function openProviderForm(existing = null) {
  if (existing) {
    state.providerForm = {
      editing: true,
      id: existing.provider_id,
      display_name: existing.display_name || existing.provider_id,
      segId: detectSegmentForProvider(existing),
      base_url: existing.base_url || "",
      orig_base_url: existing.base_url || "",
      orig_kind: existing.kind,
      authChoice: existing.key_source === "env" ? "env" : (existing.key_source === "local_gateway" ? "local_gateway" : "vault"),
      api_key_env: existing.api_key_env || "",
      api_key: "",
      default_model: existing.default_model || "",
      usage_path: existing.usage_path || "",
      priority: existing.priority ?? 30,
      allow_paid_fallback: Boolean(existing.allow_paid_fallback),
      has_existing_cred: Boolean(existing.has_key),
      confirm_endpoint_change: false,
      preset_id: "",
      fetchedModels: (existing.models || []).map((m) => m.slug),
      probeMsg: null,
      saveMsg: null,
    };
  } else {
    state.providerForm = {
      editing: false,
      id: "",
      display_name: "",
      segId: "openai_chat",
      base_url: "https://",
      orig_base_url: "",
      orig_kind: "",
      authChoice: state.presetsData && !state.presetsData.vault_supported ? "env" : "vault",
      api_key_env: "",
      api_key: "",
      default_model: "",
      usage_path: "",
      priority: 30,
      allow_paid_fallback: false,
      has_existing_cred: false,
      confirm_endpoint_change: false,
      preset_id: "",
      fetchedModels: [],
      probeMsg: null,
      saveMsg: null,
    };
  }
  renderProvidersDrawer(false);
}

function renderProviderFormCard(body) {
  const f = state.providerForm;
  if (!f) return;
  const presets = (state.presetsData && state.presetsData.presets) || [];
  const vaultSupported = Boolean(state.presetsData && state.presetsData.vault_supported);
  const seg = PROTOCOL_SEGMENTS.find((s) => s.id === f.segId) || PROTOCOL_SEGMENTS[0];

  const card = makeEl("div", "prov-card");
  const head = makeEl("div", "prov-top");
  head.appendChild(makeEl("div", "prov-title", f.editing ? `✎ 编辑渠道：${f.id}` : "+ 添加渠道 / 中转站"));
  const cancelBtn = makeEl("button", "icon-btn", "返回列表");
  cancelBtn.addEventListener("click", () => { state.providerForm = null; renderProvidersDrawer(false); });
  head.appendChild(cancelBtn);
  card.appendChild(head);

  if (!f.editing && presets.length) {
    card.appendChild(makeEl("div", "resp-meta", "1. 一键主流预设模板"));
    const grid = makeEl("div", "preset-grid");
    presets.forEach((pr) => {
      const btn = makeEl("button", "preset-btn" + (f.preset_id === pr.preset_id ? " active" : ""), pr.label);
      btn.title = pr.desc_zh || pr.label;
      btn.addEventListener("click", () => {
        f.preset_id = pr.preset_id;
        f.id = pr.preset_id;
        f.display_name = pr.label;
        f.base_url = pr.base_url;
        f.api_key_env = pr.api_key_env || "";
        f.default_model = pr.default_model || "";
        f.usage_path = pr.usage_path || "";
        if (pr.kind === "anthropic_compat") f.segId = "anthropic";
        else if (pr.kind === "gemini_api") f.segId = "gemini";
        else if (pr.auth_mode === "local_gateway") f.segId = "ollama";
        else if (pr.wire_api === "responses") f.segId = "openai_resp";
        else f.segId = "openai_chat";
        f.authChoice = pr.auth_mode === "local_gateway" ? "local_gateway" : (vaultSupported ? "vault" : "env");
        f.probeMsg = null;
        f.saveMsg = null;
        renderProvidersDrawer(false);
      });
      grid.appendChild(btn);
    });
    card.appendChild(grid);
  }

  // Segmented protocol selector (zero raw kind string typing!)
  const segLabel = makeEl("div", "form-group");
  segLabel.appendChild(makeEl("label", "", "2. 协议类型（可视化选择）"));
  const segBox = makeEl("div", "seg-group");
  PROTOCOL_SEGMENTS.forEach((s) => {
    const sb = makeEl("button", "seg-btn" + (f.segId === s.id ? " active" : ""), s.label);
    sb.type = "button";
    sb.addEventListener("click", () => {
      f.segId = s.id;
      if (s.auth === "local_gateway") {
        f.authChoice = "local_gateway";
        if (!f.base_url || f.base_url === "https://") f.base_url = s.urlPh;
      } else if (f.authChoice === "local_gateway") {
        f.authChoice = vaultSupported ? "vault" : "env";
      }
      renderProvidersDrawer(false);
    });
    segBox.appendChild(sb);
  });
  segLabel.appendChild(segBox);
  card.appendChild(segLabel);

  // Identity + Base URL
  const row1 = makeEl("div", "form-row");
  const gId = makeEl("div", "form-group");
  gId.appendChild(makeEl("label", "", "渠道 ID (小写字母/数字/-)"));
  const inpId = makeEl("input", "form-input");
  inpId.value = f.id;
  inpId.placeholder = "openrouter / my-relay";
  if (f.editing) inpId.readOnly = true;
  inpId.addEventListener("input", () => { f.id = inpId.value.trim(); });
  gId.appendChild(inpId);

  const gName = makeEl("div", "form-group");
  gName.appendChild(makeEl("label", "", "显示名称"));
  const inpName = makeEl("input", "form-input");
  inpName.value = f.display_name;
  inpName.placeholder = "例如 OpenRouter 中转";
  inpName.addEventListener("input", () => { f.display_name = inpName.value; });
  gName.appendChild(inpName);
  row1.append(gId, gName);
  card.appendChild(row1);

  const gUrl = makeEl("div", "form-group");
  gUrl.appendChild(makeEl("label", "", "服务地址 (Base URL · 远程须 HTTPS / 本机回环支持 HTTP)"));
  const inpUrl = makeEl("input", "form-input");
  inpUrl.value = f.base_url;
  inpUrl.placeholder = seg.urlPh;
  inpUrl.addEventListener("input", () => { f.base_url = inpUrl.value.trim(); });
  gUrl.appendChild(inpUrl);
  card.appendChild(gUrl);

  // Auth mode segmented control
  if (seg.auth !== "local_gateway") {
    const gAuth = makeEl("div", "form-group");
    gAuth.appendChild(makeEl("label", "", "3. 凭据管理模式（屏蔽明文回显）"));
    const authSeg = makeEl("div", "seg-group");
    const modes = [
      { id: "vault", label: vaultSupported ? "🔒 系统密钥库加密" : "🔒 系统密钥库 (不可用)" },
      { id: "env", label: "🌿 环境变量名 (Env)" },
    ];
    modes.forEach((m) => {
      const mb = makeEl("button", "seg-btn" + (f.authChoice === m.id ? " active" : ""), m.label);
      mb.type = "button";
      if (m.id === "vault" && !vaultSupported) mb.disabled = true;
      mb.addEventListener("click", () => { f.authChoice = m.id; renderProvidersDrawer(false); });
      authSeg.appendChild(mb);
    });
    gAuth.appendChild(authSeg);
    card.appendChild(gAuth);

    if (f.authChoice === "vault") {
      const gKey = makeEl("div", "form-group");
      gKey.appendChild(makeEl("label", "", f.editing && f.has_existing_cred ? "更新 API Key（留空保持原加密凭据不变）" : "API Key（加密写入本机系统钥匙串/DPAPI，绝不明文落盘或回显）"));
      const inpKey = makeEl("input", "form-input");
      inpKey.type = "password";
      inpKey.autocomplete = "new-password";
      inpKey.value = f.api_key;
      inpKey.placeholder = f.editing && f.has_existing_cred ? "已安全存储（留空保持不变，输入新 Key 覆盖）" : "sk-...";
      inpKey.addEventListener("input", () => { f.api_key = inpKey.value; });
      gKey.appendChild(inpKey);
      card.appendChild(gKey);
    } else {
      const gEnv = makeEl("div", "form-group");
      gEnv.appendChild(makeEl("label", "", "环境变量名 (API Key Env Var)"));
      const inpEnv = makeEl("input", "form-input");
      inpEnv.value = f.api_key_env;
      inpEnv.placeholder = "OPENAI_API_KEY";
      inpEnv.addEventListener("input", () => { f.api_key_env = inpEnv.value.trim(); });
      gEnv.appendChild(inpEnv);
      card.appendChild(gEnv);
    }
  }

  // Endpoint-change confirmation guard when editing
  const endpointEdited = f.editing && (f.base_url.replace(/\/+$/, "") !== (f.orig_base_url || "").replace(/\/+$/, "") || seg.kind !== f.orig_kind);
  if (endpointEdited && f.has_existing_cred && !f.api_key) {
    const confirmWrap = makeEl("label", "form-group");
    confirmWrap.style.flexDirection = "row";
    confirmWrap.style.alignItems = "center";
    confirmWrap.style.gap = "6px";
    confirmWrap.style.color = "#fbbf24";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = f.confirm_endpoint_change;
    cb.addEventListener("change", () => { f.confirm_endpoint_change = cb.checked; });
    confirmWrap.append(cb, document.createTextNode("确认将已有凭据绑定到新修改的服务地址"));
    card.appendChild(confirmWrap);
  }

  // Default model + One-click test & fetch models
  const gMod = makeEl("div", "form-group");
  gMod.appendChild(makeEl("label", "", "4. 默认模型（可先点击下方按钮一键测试并自动拉取模型列表）"));
  const inpMod = makeEl("input", "form-input");
  inpMod.value = f.default_model;
  inpMod.placeholder = "自动发现旗舰模型或手选";
  inpMod.addEventListener("input", () => { f.default_model = inpMod.value.trim(); });
  gMod.appendChild(inpMod);

  if (f.fetchedModels.length) {
    const chips = makeEl("div", "model-chips");
    f.fetchedModels.slice(0, 24).forEach((slug) => {
      const ch = makeEl("button", "model-chip" + (f.default_model === slug ? " picked" : ""), slug);
      ch.type = "button";
      ch.addEventListener("click", () => { f.default_model = slug; inpMod.value = slug; renderProvidersDrawer(false); });
      chips.appendChild(ch);
    });
    gMod.appendChild(chips);
  }
  card.appendChild(gMod);

  // Advanced collapsible settings
  const adv = document.createElement("details");
  adv.style.marginTop = "6px";
  const sum = makeEl("summary", "", "高级设置（余额接口路径 / 优先级 / 付费策略）");
  sum.style.fontSize = "10.5px";
  sum.style.color = "var(--text-dim)";
  sum.style.cursor = "pointer";
  adv.appendChild(sum);

  const advRow = makeEl("div", "form-row");
  const gUsage = makeEl("div", "form-group");
  gUsage.appendChild(makeEl("label", "", "余额接口路径 (可选)"));
  const inpUsage = makeEl("input", "form-input");
  inpUsage.value = f.usage_path;
  inpUsage.placeholder = "/v1/usage";
  inpUsage.addEventListener("input", () => { f.usage_path = inpUsage.value.trim(); });
  gUsage.appendChild(inpUsage);

  const gPri = makeEl("div", "form-group");
  gPri.appendChild(makeEl("label", "", "路由优先级 (1-999)"));
  const inpPri = makeEl("input", "form-input");
  inpPri.type = "number";
  inpPri.value = String(f.priority ?? 30);
  inpPri.addEventListener("input", () => { f.priority = Number(inpPri.value) || 30; });
  gPri.appendChild(inpPri);
  advRow.append(gUsage, gPri);
  adv.appendChild(advRow);
  card.appendChild(adv);

  // Action buttons
  const actRow = makeEl("div", "prov-actions");
  actRow.style.marginTop = "8px";

  const testBtn = makeEl("button", "icon-btn", "⚡ 测试连通 & 拉取模型");
  testBtn.addEventListener("click", async () => {
    testBtn.disabled = true;
    testBtn.textContent = "测试中…";
    const res = await callAppTool("dual_ai_app_test_provider", {
      id: f.id || "draft-probe",
      kind: seg.kind,
      display_name: f.display_name || f.id,
      family: seg.family,
      auth_mode: f.authChoice,
      base_url: f.base_url,
      api_key_env: f.authChoice === "env" ? f.api_key_env : "",
      api_key: f.authChoice === "vault" ? f.api_key : "",
      default_model: f.default_model,
      wire_api: seg.wire_api,
      usage_path: f.usage_path,
      confirm_endpoint_change: f.confirm_endpoint_change,
    });
    if (res && res.ok) {
      f.fetchedModels = (res.models || []).map((m) => m.slug);
      if (!f.default_model && res.flagship) f.default_model = res.flagship;
      const balStr = typeof res.balance_usd === "number" ? ` · 余额 $${res.balance_usd.toFixed(2)}` : "";
      f.probeMsg = { ok: true, text: `✓ 连通成功 (${res.latency_ms ?? "-"}ms) · 发现 ${res.model_count || 0} 个模型${balStr}` };
    } else {
      f.probeMsg = { ok: false, text: `✕ ${(res && (res.error || (res.notices && res.notices[0]))) || "连通测试失败"}` };
    }
    renderProvidersDrawer(false);
  });

  const saveBtn = makeEl("button", "run-btn", "保存并绑定安全指纹");
  saveBtn.addEventListener("click", async () => {
    saveBtn.disabled = true;
    saveBtn.textContent = "保存中…";
    const res = await callAppTool("dual_ai_app_save_provider", {
      id: f.id,
      kind: seg.kind,
      display_name: f.display_name || f.id,
      family: seg.family,
      auth_mode: f.authChoice,
      base_url: f.base_url,
      api_key_env: f.authChoice === "env" ? f.api_key_env : "",
      api_key: f.authChoice === "vault" ? f.api_key : "",
      default_model: f.default_model,
      wire_api: seg.wire_api,
      usage_path: f.usage_path,
      priority: f.priority,
      allow_paid_fallback: f.allow_paid_fallback,
      confirm_endpoint_change: f.confirm_endpoint_change,
      expected_revision: state.statusData && typeof state.statusData.revision === "number" ? state.statusData.revision : undefined,
    });
    f.api_key = "";
    if (res && res.ok) {
      state.providerForm = null;
      await pollLiveSnapshot(true);
      renderProvidersDrawer(false);
    } else {
      f.saveMsg = { ok: false, text: `保存失败：${(res && res.error) || "参数校验未通过"}` };
      renderProvidersDrawer(false);
    }
  });

  actRow.append(testBtn, saveBtn);
  card.appendChild(actRow);

  if (f.probeMsg) card.appendChild(makeEl("div", "status-msg " + (f.probeMsg.ok ? "ok" : "err"), f.probeMsg.text));
  if (f.saveMsg) card.appendChild(makeEl("div", "status-msg " + (f.saveMsg.ok ? "ok" : "err"), f.saveMsg.text));
  body.appendChild(card);
}

async function renderProvidersDrawer(refreshFromServer = true) {
  const body = $("drawer-body");
  if (refreshFromServer || !state.presetsData) {
    body.textContent = "加载渠道与预设模板中…";
    const [presets] = await Promise.all([
      state.presetsData ? Promise.resolve(state.presetsData) : callAppTool("dual_ai_app_presets", {}),
      refreshFromServer ? pollLiveSnapshot(true) : Promise.resolve(),
    ]);
    if (presets && presets.presets) state.presetsData = presets;
  }
  body.textContent = "";

  if (state.providerForm) {
    renderProviderFormCard(body);
    return;
  }

  // Top Magpie-style Toolbar
  const toolbar = makeEl("div", "prov-toolbar");
  const btnDiscover = makeEl("button", "icon-btn primary", "🔍 一键发现本机 CLI & 订阅");
  btnDiscover.addEventListener("click", async () => {
    btnDiscover.disabled = true;
    btnDiscover.textContent = "扫描导入中…";
    await callAppTool("dual_ai_app_discover_providers", { import_missing: true });
    await renderProvidersDrawer(true);
  });
  const btnAdd = makeEl("button", "icon-btn", "+ 添加中转站 / 预设");
  btnAdd.addEventListener("click", () => openProviderForm(null));
  const btnRefresh = makeEl("button", "icon-btn", "↻ 刷新");
  btnRefresh.addEventListener("click", () => renderProvidersDrawer(true));
  toolbar.append(btnDiscover, btnAdd, btnRefresh);
  body.appendChild(toolbar);

  const list = (state.statusData && state.statusData.providers) || [];
  if (!list.length) {
    body.appendChild(makeEl("div", "resp-block", "尚未配置任何渠道。点击上方「一键发现」导入本机 CLI，或点击「+ 添加中转站 / 预设」。"));
    return;
  }

  list.forEach((p) => {
    const enabled = p.enabled !== false;
    const card = makeEl("div", "prov-card" + (enabled ? "" : " disabled"));

    const top = makeEl("div", "prov-top");
    const statusDot = !enabled ? "○" : (p.available ? "●" : "✕");
    const title = makeEl("div", "prov-title", `${statusDot} ${p.display_name || p.provider_id}`);
    const badges = makeEl("div", "prov-badges");
    badges.appendChild(makeEl("span", "pill " + (!enabled ? "" : (p.available ? "ok" : "err")), !enabled ? "已停用" : (p.available ? "在线" : "不可用")));
    badges.appendChild(makeEl("span", "pill", `${p.kind}${p.wire_api ? "/" + p.wire_api : ""}`));
    if (typeof p.latency_ms === "number") badges.appendChild(makeEl("span", "pill lat", `${p.latency_ms}ms`));
    if (typeof p.balance_usd === "number") badges.appendChild(makeEl("span", "pill ok", `$${p.balance_usd.toFixed(2)}`));
    else if (p.kind.endsWith("_compat") || p.kind === "gemini_api") badges.appendChild(makeEl("span", "pill warn", "余额未知"));
    top.append(title, badges);
    card.appendChild(top);

    const credInfo = makeEl("div", "resp-pre", `凭据：${p.key_hint || p.auth_mode || "-"} · Flagship：${p.flagship || "-"} · 共 ${p.model_count || 0} 个模型`);
    card.appendChild(credInfo);

    // Quota progress bars if available (Antigravity / Codex OAuth)
    const remEntries = Object.entries(p.remaining_percent || {});
    if (remEntries.length) {
      const qBox = makeEl("div", "quota-bars");
      remEntries.forEach(([k, pct]) => {
        const val = Math.max(0, Math.min(100, Number(pct) || 0));
        const row = makeEl("div", "q-row");
        const lbl = makeEl("span", "", k);
        lbl.style.minWidth = "96px";
        const track = makeEl("div", "q-track");
        const fill = makeEl("div", "q-fill");
        fill.style.width = `${val}%`;
        track.appendChild(fill);
        const valEl = makeEl("span", "", `${val.toFixed(1)}%`);
        row.append(lbl, track, valEl);
        qBox.appendChild(row);
      });
      card.appendChild(qBox);
    }

    if (p.error) card.appendChild(makeEl("div", "status-msg err", p.error));

    const testNote = makeEl("div", "status-msg");
    testNote.style.display = "none";
    card.appendChild(testNote);

    const actions = makeEl("div", "prov-actions");
    const btnTest = makeEl("button", "icon-btn", "⚡ 测试 & 拉取模型");
    btnTest.addEventListener("click", async () => {
      btnTest.disabled = true;
      btnTest.textContent = "测试中…";
      const res = await callAppTool("dual_ai_app_test_provider", { id: p.provider_id, kind: p.kind });
      testNote.style.display = "block";
      if (res && res.ok) {
        testNote.className = "status-msg ok";
        testNote.textContent = `✓ ${res.latency_ms ?? "-"}ms · Flagship: ${res.flagship || "-"} · ${res.model_count || 0} 个模型`;
        await pollLiveSnapshot(true);
      } else {
        testNote.className = "status-msg err";
        testNote.textContent = `✕ ${(res && (res.error || (res.notices && res.notices[0]))) || "连接失败"}`;
      }
      btnTest.disabled = false;
      btnTest.textContent = "⚡ 测试 & 拉取模型";
    });

    const btnToggle = makeEl("button", "icon-btn", enabled ? "停用" : "启用");
    btnToggle.addEventListener("click", async () => {
      await callAppTool("dual_ai_app_toggle_provider", { id: p.provider_id, enabled: !enabled });
      await renderProvidersDrawer(true);
    });

    const btnEdit = makeEl("button", "icon-btn", "编辑");
    btnEdit.addEventListener("click", () => openProviderForm(p));

    const isConfirming = state.confirmDeleteId === p.provider_id;
    const btnDel = makeEl("button", "icon-btn danger", isConfirming ? "确认删除?" : "删除");
    btnDel.addEventListener("click", async () => {
      if (!isConfirming) {
        state.confirmDeleteId = p.provider_id;
        renderProvidersDrawer(false);
        return;
      }
      state.confirmDeleteId = "";
      await callAppTool("dual_ai_app_delete_provider", { id: p.provider_id });
      await renderProvidersDrawer(true);
    });

    actions.append(btnTest, btnToggle, btnEdit, btnDel);
    card.appendChild(actions);
    body.appendChild(card);
  });
}

async function renderHistoryDrawer() {
  const body = $("drawer-body");
  body.textContent = "";
  if (!state.historyRuns.length) {
    body.appendChild(makeEl("div", "resp-block", state.lang === "zh-CN" ? "暂无历史调用记录。" : "No history yet."));
    return;
  }
  state.historyRuns.forEach((r) => {
    const item = makeEl("div", "hist-item");
    item.addEventListener("click", async () => {
      closeDrawer();
      stopSimulation();
      setViewMode("replay");
      const data = await callAppTool("dual_ai_app_history", { run_id: r.run_id });
      const evs = (data && data.events) || [];
      state.nodeStates = {};
      state.events = [];
      let idx = 0;
      const tick = () => {
        if (state.viewMode !== "replay" || idx >= evs.length) return;
        applySingleEventToState(evs[idx++]);
        renderOrbitAndRoster();
        if (idx < evs.length) state.simTimer = setTimeout(tick, 650);
      };
      tick();
    });
    item.appendChild(makeEl("div", "resp-meta", `${(r.mode || "consult").toUpperCase()} · ${r.elapsed_sec}s · ${r.event_count} events · ${r.status || "done"}`));
    const b = makeEl("div", "", r.brief || r.run_id);
    b.style.fontSize = "12px";
    item.appendChild(b);
    body.appendChild(item);
  });
}

async function dispatchFromBar() {
  const brief = $("cmd-input").value.trim();
  if (!brief) return;
  stopSimulation();
  setViewMode("live");
  const workflow = $("cmd-workflow").value;
  state.running = true;
  state.lastSeq = 0;
  setPhase("plan");
  updateTicker(0, "DISPATCH", brief, "", 10);
  renderOrbitAndRoster();
  const res = await callAppTool("dual_ai_app_dispatch", { brief, workflow, mode: "auto", allow_paid: state.allowPaid });
  if (res && res.run_id) {
    state.lastRunId = res.run_id;
  }
  await pollLiveSnapshot(false);
}

// Wire UI buttons
$("btn-lang").addEventListener("click", () => {
  state.lang = state.lang === "zh-CN" ? "en-US" : "zh-CN";
  renderOrbitAndRoster();
});
$("btn-providers").addEventListener("click", () => openDrawer("providers"));
$("btn-history").addEventListener("click", () => openDrawer("history"));
$("btn-inspect").addEventListener("click", () => openDrawer("inspect"));
$("drawer-close").addEventListener("click", closeDrawer);
$("drawer-backdrop").addEventListener("click", closeDrawer);
$("mode-sim").addEventListener("click", startSimulation);
$("mode-live").addEventListener("click", () => {
  stopSimulation();
  setViewMode("live");
  pollLiveSnapshot(false);
});
$("live-notice-pill").addEventListener("click", () => {
  stopSimulation();
  setViewMode("live");
  state.lastRunId = "";
  state.lastSeq = 0;
  pollLiveSnapshot(false);
});
$("mode-replay").addEventListener("click", () => openDrawer("history"));
$("btn-paid-toggle").addEventListener("click", () => {
  state.allowPaid = !state.allowPaid;
  const el = $("btn-paid-toggle");
  el.classList.toggle("on", state.allowPaid);
  el.textContent = state.allowPaid ? "付费:开" : "付费:关";
});
$("cmd-run").addEventListener("click", dispatchFromBar);
$("cmd-input").addEventListener("keydown", (e) => { if (e.key === "Enter") dispatchFromBar(); });

// Register MCP App handlers BEFORE connect() so no notification is missed!
app.ontoolinput = ({ arguments: args }) => {
  if (args && args.brief) {
    stopSimulation();
    setViewMode("live");
    state.running = true;
    state.lastSeq = 0;
    $("cmd-input").value = args.brief;
    setPhase("plan");
    updateTicker(0, "DUAL-AI", args.brief, (args.files && args.files[0]) || "", 15);
    renderOrbitAndRoster();
  }
};

app.ontoolresult = (result) => {
  if (result && result.structuredContent) {
    applyStructuredPayload(result.structuredContent);
  }
};

app.onhostcontextchanged = (ctx) => {
  if (ctx && ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx && ctx.styles && ctx.styles.variables) applyHostStyleVariables(ctx.styles.variables);
};

async function boot() {
  setPhase("plan");
  renderOrbitAndRoster();
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx && ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx && ctx.styles && ctx.styles.variables) applyHostStyleVariables(ctx.styles.variables);
  await pollLiveSnapshot(false);
  scheduleNextPoll();
}

boot().catch(() => {
  renderOrbitAndRoster();
});
