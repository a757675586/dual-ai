import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";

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

const DEFAULT_ROSTER = [
  { id: "codex", display_name: "Codex · GPT-6.3 Astra", model: "gpt-6.3-astra", role_tag: "IMPLEMENT", role_zh: "工程实现", role_en: "Engineering", available: true },
  { id: "carbon", display_name: "Gemini 4 Carbon", model: "gemini-4-carbon-high", role_tag: "ARCHITECT", role_zh: "架构设计", role_en: "Architecture", available: true },
  { id: "neon", display_name: "Gemini 4 Neon", model: "gemini-4-neon-high", role_tag: "ANALYZE", role_zh: "推理核验", role_en: "Analysis", available: true },
  { id: "hydrogen", display_name: "Gemini 4 Hydrogen", model: "gemini-4-hydrogen-low", role_tag: "EXTRACT", role_zh: "高速整理", role_en: "Fast Extract", available: true },
  { id: "sonnet", display_name: "Claude Sonnet 5.5", model: "claude-sonnet-5-5-medium", role_tag: "WRITE", role_zh: "交互文案", role_en: "Writing & UX", available: true },
  { id: "opus", display_name: "Claude Opus 5.5", model: "claude-opus-5-5-high", role_tag: "REVIEW", role_zh: "独立审查", role_en: "Critical Review", available: true },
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
  roster: structuredClone(DEFAULT_ROSTER),
  nodeStates: {},
  activeFiles: [],
  litFile: "",
  events: [],
  lastEventCount: 0,
  lastRunId: "",
  statusData: null,
  historyRuns: [],
  simTimer: null,
  pollTimer: null,
  drawerMode: null,
};

const $ = (id) => document.getElementById(id);

const app = new App({ name: "Dual AI Swarm", version: "1.0.0" }, {});

function fmtSec(sec) {
  return `T+${Math.max(0, Number(sec) || 0).toFixed(2).padStart(5, "0")}`;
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

  const slots = state.roster.slice(0, 6);
  slots.forEach((slot, i) => {
    const pos = ORBIT_POS[i];
    const color = NODE_COLORS[slot.id] || "#38bdf8";
    const info = state.nodeStates[slot.id] || { state: "idle" };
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
    card.className = "orbit-node";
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
    nameEl.textContent = info.model || slot.display_name || slot.model;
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
    rName.textContent = slot.display_name || slot.id;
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
}

function ingestEvent(ev) {
  if (!ev || !ev.type) return;
  const p = ev.payload || {};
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
  renderOrbitAndRoster();
  if (state.drawerMode === "inspect") renderInspectorBody();
}

function syncStatusHeader(status) {
  if (!status) return;
  state.statusData = status;
  $("cnt-providers").textContent = String(status.provider_count || 0).padStart(2, "0");
  $("cnt-models").textContent = String(status.model_count || 0).padStart(2, "0");
  const availMap = {};
  (status.providers || []).forEach((p) => {
    (p.models || []).forEach((m) => {
      if (!availMap[m.alias] || p.available) {
        availMap[m.alias] = {
          available: p.available,
          model: m.alias === "codex" && p.flagship ? p.flagship : m.slug,
          display_name: m.display_name || m.slug,
        };
      }
    });
  });
  state.roster = state.roster.map((slot) => {
    const live = availMap[slot.id];
    return live ? { ...slot, available: live.available, model: live.model, display_name: live.display_name } : { ...slot, available: false };
  });
  renderOrbitAndRoster();
}

function applyStructuredPayload(sc) {
  if (!sc || typeof sc !== "object") return;
  if (sc.status) syncStatusHeader(sc.status);
  if (Array.isArray(sc.history)) state.historyRuns = sc.history;
  if (sc.initial_mode === "simulation") {
    startSimulation();
    return;
  }
  if (Array.isArray(sc.events) && sc.events.length) {
    const runId = String(sc.events[0].run_id || "");
    if (runId !== state.lastRunId || sc.events.length !== state.lastEventCount) {
      stopSimulation();
      setViewMode("live");
      state.lastRunId = runId;
      state.lastEventCount = sc.events.length;
      state.nodeStates = {};
      state.events = [];
      sc.events.forEach((ev) => ingestEvent(ev));
    }
  }
}

function setViewMode(mode) {
  state.viewMode = mode;
  $("mode-live").classList.toggle("active", mode === "live");
  $("mode-sim").classList.toggle("active", mode === "sim");
  $("mode-replay").classList.toggle("active", mode === "replay");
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
  return res && res.structuredContent ? res.structuredContent : null;
}

async function pollLiveSnapshot(refreshStatus = false) {
  if (state.viewMode === "sim") return;
  try {
    const sc = await callAppTool("dual_ai_app_snapshot", { refresh_status: refreshStatus });
    if (sc) applyStructuredPayload(sc);
  } catch (_) {}
}

function openDrawer(mode, focusNode = null) {
  state.drawerMode = mode;
  $("drawer-backdrop").classList.add("open");
  $("drawer").classList.add("open");
  if (mode === "inspect") {
    $("drawer-title").textContent = state.lang === "zh-CN" ? "调用详情与模型回复" : "Run Outputs";
    renderInspectorBody(focusNode);
  } else if (mode === "providers") {
    $("drawer-title").textContent = state.lang === "zh-CN" ? "渠道与授权配置 (CLI / 中转站 / OAuth)" : "Providers & Auth";
    renderProvidersDrawer();
  } else if (mode === "history") {
    $("drawer-title").textContent = state.lang === "zh-CN" ? "历史调用回放" : "History Replay";
    renderHistoryDrawer();
  }
}

function closeDrawer() {
  state.drawerMode = null;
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

async function renderProvidersDrawer() {
  const body = $("drawer-body");
  body.textContent = "Loading...";
  await pollLiveSnapshot(true);
  body.textContent = "";
  const list = (state.statusData && state.statusData.providers) || [];
  list.forEach((p) => {
    const box = document.createElement("div");
    box.className = "resp-block";
    const meta = document.createElement("div");
    meta.className = "resp-meta";
    const bal = typeof p.balance_usd === "number" ? ` · $${p.balance_usd.toFixed(2)}` : "";
    meta.textContent = `${p.available ? "●" : "○"} ${p.display_name} (${p.kind}/${p.auth_mode})${bal}`;
    const pre = document.createElement("div");
    pre.className = "resp-pre";
    pre.textContent = p.available
      ? `Flagship: ${p.flagship || "-"} | Fast: ${p.fast || "-"} (${p.model_count} models)`
      : `Unavailable: ${p.error || "-"}`;
    box.append(meta, pre);
    body.appendChild(box);
  });

  const form = document.createElement("div");
  form.className = "resp-block";
  const title = document.createElement("div");
  title.className = "resp-meta";
  title.textContent = state.lang === "zh-CN" ? "+ 添加中转站 / Ollama / 自定义渠道" : "+ Add Relay / Ollama Provider";
  form.appendChild(title);
  const mkInput = (id, label, ph) => {
    const g = document.createElement("div");
    g.className = "form-group";
    const l = document.createElement("label");
    l.textContent = label;
    const inp = document.createElement("input");
    inp.className = "form-input";
    inp.id = id;
    inp.placeholder = ph;
    g.append(l, inp);
    form.appendChild(g);
  };
  mkInput("m-id", "Provider ID", "e.g. openrouter / ollama");
  mkInput("m-kind", "Kind (openai_compat | anthropic_compat | gemini_api)", "openai_compat");
  mkInput("m-url", "Base URL", "https://api.openai.com/v1");
  mkInput("m-env", "API Key Env Var Name", "OPENAI_API_KEY");
  const btn = document.createElement("button");
  btn.className = "run-btn";
  btn.style.marginTop = "8px";
  btn.textContent = state.lang === "zh-CN" ? "保存并绑定安全指纹" : "Save & Bind";
  const msg = document.createElement("div");
  msg.style.fontSize = "11px";
  msg.style.marginTop = "6px";
  btn.addEventListener("click", async () => {
    const res = await callAppTool("dual_ai_app_save_provider", {
      id: $("m-id").value.trim(),
      kind: $("m-kind").value.trim() || "openai_compat",
      base_url: $("m-url").value.trim(),
      api_key_env: $("m-env").value.trim(),
    });
    msg.textContent = res && res.ok ? `Saved ${res.provider_id} (${res.fingerprint})` : "Save failed";
    if (res && res.ok) renderProvidersDrawer();
  });
  form.append(btn, msg);
  body.appendChild(form);
}

async function renderHistoryDrawer() {
  const body = $("drawer-body");
  body.textContent = "";
  if (!state.historyRuns.length) {
    const d = document.createElement("div");
    d.className = "resp-block";
    d.textContent = state.lang === "zh-CN" ? "暂无历史调用记录。" : "No history yet.";
    body.appendChild(d);
    return;
  }
  state.historyRuns.forEach((r) => {
    const item = document.createElement("div");
    item.className = "hist-item";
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
        ingestEvent(evs[idx++]);
        if (idx < evs.length) state.simTimer = setTimeout(tick, 750);
      };
      tick();
    });
    const meta = document.createElement("div");
    meta.className = "resp-meta";
    meta.textContent = `${(r.mode || "consult").toUpperCase()} · ${r.elapsed_sec}s · ${r.event_count} events`;
    const b = document.createElement("div");
    b.style.fontSize = "12px";
    b.textContent = r.brief || r.run_id;
    item.append(meta, b);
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
  setPhase("plan");
  updateTicker(0, "DISPATCH", brief, "", 10);
  renderOrbitAndRoster();
  await callAppTool("dual_ai_app_dispatch", { brief, workflow, mode: "auto", allow_paid: true });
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
$("mode-live").addEventListener("click", () => { stopSimulation(); setViewMode("live"); pollLiveSnapshot(false); });
$("mode-replay").addEventListener("click", () => openDrawer("history"));
$("cmd-run").addEventListener("click", dispatchFromBar);
$("cmd-input").addEventListener("keydown", (e) => { if (e.key === "Enter") dispatchFromBar(); });

// Register MCP App handlers BEFORE connect() so no notification is missed!
app.ontoolinput = ({ arguments: args }) => {
  if (args && args.brief) {
    stopSimulation();
    setViewMode("live");
    state.running = true;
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
  // Keep side-pane / global view live-synced with any CLI / Codex / Antigravity /dual-ai run!
  state.pollTimer = setInterval(() => pollLiveSnapshot(false), 1200);
}

boot().catch(() => {
  // Fallback if previewed outside an MCP Apps host
  renderOrbitAndRoster();
});
