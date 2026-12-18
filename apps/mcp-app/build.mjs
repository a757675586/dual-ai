import { build } from "esbuild";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const outHtmlPath = path.resolve(__dirname, "../../src/dual_ai/hud/static/mcp_app.html");
const assetsDir = path.resolve(__dirname, "../../src/dual_ai/assets");

const icon48Path = path.join(assetsDir, "icon_48.png");
const logoSvgPath = path.join(assetsDir, "logo.svg");
const pngB64 = fs.existsSync(icon48Path) ? fs.readFileSync(icon48Path).toString("base64") : "";
const svgB64 = fs.existsSync(logoSvgPath) ? fs.readFileSync(logoSvgPath).toString("base64") : "";

const result = await build({
  entryPoints: [path.join(__dirname, "src/main.js")],
  bundle: true,
  minify: true,
  format: "iife",
  write: false,
  target: ["es2020"],
  define: {
    __APP_ICON_PNG_URI__: JSON.stringify(pngB64 ? `data:image/png;base64,${pngB64}` : ""),
    __APP_ICON_SVG_URI__: JSON.stringify(svgB64 ? `data:image/svg+xml;base64,${svgB64}` : ""),
  },
});

const jsBundle = result.outputFiles[0].text.replace(/<\/script>/gi, "<\\/script>");
const faviconLinks = [
  pngB64 ? `<link rel="icon" type="image/png" sizes="48x48" href="data:image/png;base64,${pngB64}" />` : "",
  svgB64 ? `<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,${svgB64}" />` : "",
].filter(Boolean).join("\n");

const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Dual AI · SWARM</title>
${faviconLinks}
<style>
  :root {
    --bg: #07090f;
    --bg-card: rgba(14, 19, 30, 0.9);
    --bg-card-hi: rgba(20, 27, 42, 0.98);
    --border: rgba(148, 163, 184, 0.16);
    --border-hi: rgba(148, 163, 184, 0.36);
    --text: #e6edf7;
    --text-dim: #94a3b8;
    --text-muted: #64748b;
    --teal: #2dd4bf;
    --indigo: #6366f1;
    --sky: #38bdf8;
    --amber: #f59e0b;
    --rose: #fb7185;
    --emerald: #34d399;
    --font-sans: var(--font-sans, "Inter", "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif);
    --font-mono: "JetBrains Mono", "Cascadia Code", Consolas, monospace;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body { width: 100%; height: 100%; min-height: 540px; background: var(--bg); color: var(--text); font-family: var(--font-sans); overflow: hidden; }
  body::before {
    content: ""; position: fixed; inset: 0; pointer-events: none; z-index: 0;
    background:
      radial-gradient(circle at 50% 42%, rgba(99, 102, 241, 0.16), transparent 52%),
      radial-gradient(circle at 80% 72%, rgba(45, 212, 191, 0.08), transparent 42%),
      linear-gradient(rgba(148, 163, 184, 0.035) 1px, transparent 1px) 0 0 / 26px 26px,
      linear-gradient(90deg, rgba(148, 163, 184, 0.035) 1px, transparent 1px) 0 0 / 26px 26px;
  }
  #app { position: relative; z-index: 1; display: flex; flex-direction: column; width: 100%; height: 100%; padding: 10px 12px 8px; gap: 7px; }
  .header { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  .brand-group { display: flex; align-items: center; gap: 7px; }
  .logo-badge { width: 24px; height: 24px; border-radius: 7px; background: linear-gradient(135deg, rgba(99,102,241,0.28), rgba(45,212,191,0.22)); border: 1px solid rgba(129,140,248,0.55); display: grid; place-items: center; overflow: hidden; }
  .brand-title { font-size: 14px; font-weight: 700; }
  .swarm-pill { font-family: var(--font-mono); font-size: 9px; font-weight: 700; letter-spacing: 1px; padding: 2px 7px; border-radius: 999px; color: #c4b5fd; background: rgba(139,92,246,0.18); border: 1px solid rgba(139,92,246,0.4); }
  .live-notice-pill { display: none; font-size: 10px; font-weight: 700; padding: 2px 8px; border-radius: 999px; color: #0b1020; background: var(--teal); cursor: pointer; border: none; }
  .live-notice-pill.show { display: inline-flex; align-items: center; gap: 4px; }
  .header-right { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
  .counters { display: flex; align-items: center; gap: 8px; font-family: var(--font-mono); font-size: 10px; color: var(--text-dim); padding: 3px 8px; border-radius: 7px; background: rgba(15,23,42,0.7); border: 1px solid var(--border); }
  .counters strong { color: var(--text); margin-right: 3px; }
  .icon-btn { background: rgba(15,23,42,0.78); border: 1px solid var(--border); color: var(--text-dim); border-radius: 6px; padding: 4px 7px; font-size: 10.5px; font-weight: 600; cursor: pointer; transition: border-color 0.15s, color 0.15s; }
  .icon-btn:hover { color: var(--text); border-color: var(--border-hi); }
  .icon-btn.primary { background: linear-gradient(135deg, rgba(99,102,241,0.3), rgba(45,212,191,0.22)); border-color: rgba(129,140,248,0.55); color: #f8fafc; }
  .icon-btn.danger { border-color: rgba(251,113,133,0.45); color: #fda4af; }
  .phase-bar { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 5px 8px; background: rgba(11,15,25,0.85); border: 1px solid var(--border); border-radius: 9px; flex-wrap: wrap; }
  .phases { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
  .phase-item { display: inline-flex; align-items: center; gap: 4px; padding: 3px 8px; border-radius: 6px; font-size: 11px; font-weight: 600; color: var(--text-muted); border: 1px solid transparent; }
  .phase-item.done { color: var(--text-dim); background: rgba(45,212,191,0.08); border-color: rgba(45,212,191,0.22); }
  .phase-item.active { color: #fff; background: linear-gradient(135deg, rgba(99,102,241,0.3), rgba(56,189,248,0.18)); border-color: rgba(99,102,241,0.65); }
  .mode-switch { display: flex; gap: 5px; }
  .mode-btn { font-family: var(--font-mono); font-size: 9.5px; font-weight: 700; padding: 3px 8px; border-radius: 999px; cursor: pointer; border: 1px solid var(--border); background: rgba(15,23,42,0.7); color: var(--text-dim); }
  .mode-btn.live.active { color: var(--teal); border-color: rgba(45,212,191,0.55); background: rgba(45,212,191,0.14); }
  .mode-btn.sim.active { color: #c4b5fd; border-color: rgba(167,139,250,0.6); background: rgba(139,92,246,0.18); }
  .mode-btn.replay.active { color: var(--amber); border-color: rgba(245,158,11,0.55); background: rgba(245,158,11,0.14); }
  .stage-wrap { position: relative; flex: 1; min-height: 240px; background: radial-gradient(ellipse at 50% 50%, rgba(17,24,42,0.75), rgba(7,9,15,0.94)); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }
  #star-svg { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  .orbit-ring { fill: none; stroke: rgba(148,163,184,0.1); stroke-dasharray: 4 6; }
  .orbit-ring.inner { stroke: rgba(99,102,241,0.25); stroke-dasharray: 3 4; animation: spinSlow 46s linear infinite; transform-origin: 50% 50%; }
  .beam-base { fill: none; stroke: rgba(148,163,184,0.12); stroke-width: 1.2; }
  .beam-active { fill: none; stroke-width: 2.5; stroke-linecap: round; stroke-dasharray: 8 10; animation: beamFlow 0.9s linear infinite; }
  .beam-done { fill: none; stroke-width: 1.5; opacity: 0.55; }
  .center-hub { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); width: 102px; height: 102px; border-radius: 50%; background: radial-gradient(circle at 35% 30%, rgba(30,41,59,0.96), rgba(10,14,24,0.98)); border: 1.5px solid rgba(129,140,248,0.55); box-shadow: 0 0 32px rgba(99,102,241,0.28); display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; z-index: 4; }
  .center-hub.running { border-color: var(--teal); box-shadow: 0 0 40px rgba(45,212,191,0.38); }
  .hub-cmd { font-family: var(--font-mono); font-size: 16px; font-weight: 800; color: #fff; }
  .hub-leader { font-size: 9.5px; color: var(--text-dim); margin-top: 2px; max-width: 88px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .hub-state { font-family: var(--font-mono); font-size: 8.5px; color: var(--teal); margin-top: 3px; letter-spacing: 0.8px; }
  .orbit-node { position: absolute; transform: translate(-50%, -50%); width: min(172px, 29%); padding: 6px 8px; border-radius: 9px; background: var(--bg-card); border: 1px solid var(--border); z-index: 5; cursor: pointer; transition: transform 0.2s, border-color 0.2s, box-shadow 0.2s; }
  .orbit-node.compact { width: min(132px, 24%); padding: 4px 6px; }
  .orbit-node:hover { border-color: var(--border-hi); transform: translate(-50%, -50%) scale(1.03); }
  .orbit-node.unavailable { opacity: 0.42; }
  .orbit-node.active { border-color: var(--node-color); box-shadow: 0 0 20px color-mix(in srgb, var(--node-color) 36%, transparent); transform: translate(-50%, -50%) scale(1.05); }
  .orbit-node.done { border-color: color-mix(in srgb, var(--node-color) 55%, transparent); }
  .node-top { display: flex; align-items: center; gap: 5px; }
  .node-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--node-color); flex-shrink: 0; }
  .node-name { font-size: 11px; font-weight: 700; color: #f8fafc; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; flex: 1; }
  .node-eff { font-family: var(--font-mono); font-size: 8.5px; font-weight: 700; padding: 1px 4px; border-radius: 4px; background: rgba(148,163,184,0.14); color: var(--text-dim); }
  .node-sub { display: flex; justify-content: space-between; margin-top: 3px; font-size: 9.5px; color: var(--text-dim); }
  .node-status { font-family: var(--font-mono); font-size: 9px; color: var(--text-muted); }
  .orbit-node.active .node-status { color: var(--node-color); }
  .orbit-node.done .node-status { color: var(--teal); }
  .file-float { position: absolute; transform: translate(-50%, -50%); padding: 3px 6px; border-radius: 5px; font-family: var(--font-mono); font-size: 9px; color: var(--text-muted); background: rgba(13,18,30,0.75); border: 1px dashed rgba(148,163,184,0.22); z-index: 3; pointer-events: none; }
  .file-float.lit { color: #e2e8f0; border-style: solid; border-color: rgba(56,189,248,0.55); }
  .ticker { display: flex; flex-direction: column; gap: 5px; padding: 6px 10px; border-radius: 9px; background: rgba(11,15,25,0.88); border: 1px solid var(--border); }
  .ticker-row { display: flex; align-items: center; gap: 8px; }
  .ticker-time { font-family: var(--font-mono); font-size: 10px; color: var(--text-muted); }
  .ticker-badge { font-family: var(--font-mono); font-size: 9.5px; font-weight: 700; padding: 2px 7px; border-radius: 4px; background: rgba(45,212,191,0.16); color: var(--teal); }
  .ticker-msg { font-size: 11.5px; color: var(--text); flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .ticker-file { font-family: var(--font-mono); font-size: 9.5px; color: var(--sky); padding: 2px 6px; border-radius: 4px; background: rgba(56,189,248,0.12); }
  .progress-track { width: 100%; height: 3px; border-radius: 999px; background: rgba(148,163,184,0.14); overflow: hidden; }
  .progress-fill { height: 100%; width: 0%; background: linear-gradient(90deg, var(--indigo), var(--teal)); transition: width 0.3s; }
  .roster-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(112px, 1fr)); gap: 6px; max-height: 118px; overflow-y: auto; }
  .roster-card { padding: 6px 7px; border-radius: 8px; background: rgba(12,16,26,0.88); border: 1px solid var(--border); cursor: pointer; display: flex; flex-direction: column; gap: 2px; }
  .roster-card.active { border-color: var(--node-color); background: color-mix(in srgb, var(--node-color) 12%, #0c101a); }
  .roster-card.unavailable { opacity: 0.42; }
  .rc-top { display: flex; justify-content: space-between; font-family: var(--font-mono); font-size: 9px; color: var(--text-muted); }
  .rc-dot { width: 5px; height: 5px; border-radius: 50%; background: var(--node-color); }
  .rc-name { font-size: 10.5px; font-weight: 700; color: #f1f5f9; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .rc-role { font-size: 9.5px; color: var(--text-dim); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .rc-tag { align-self: flex-start; font-family: var(--font-mono); font-size: 8.5px; font-weight: 700; padding: 1px 4px; border-radius: 3px; color: var(--node-color); background: color-mix(in srgb, var(--node-color) 14%, transparent); }
  .footer-cmd { display: flex; align-items: center; gap: 6px; padding: 5px 8px; border-radius: 9px; background: rgba(10,14,24,0.92); border: 1px solid var(--border); }
  .cmd-prefix { font-family: var(--font-mono); font-size: 11px; font-weight: 700; color: var(--teal); }
  .cmd-select { background: rgba(15,23,42,0.9); color: var(--text); border: 1px solid var(--border); border-radius: 5px; padding: 3px 5px; font-size: 10.5px; font-family: var(--font-mono); }
  .cmd-input { flex: 1; min-width: 60px; background: transparent; border: none; outline: none; color: var(--text); font-size: 12px; }
  .paid-toggle { font-family: var(--font-mono); font-size: 9.5px; font-weight: 700; padding: 3px 7px; border-radius: 6px; border: 1px solid var(--border); background: rgba(15,23,42,0.75); color: var(--text-muted); cursor: pointer; white-space: nowrap; }
  .paid-toggle.on { color: var(--amber); border-color: rgba(245,158,11,0.55); background: rgba(245,158,11,0.14); }
  .run-btn { background: linear-gradient(135deg, var(--indigo), #0ea5e9); color: #fff; border: none; border-radius: 6px; padding: 4px 10px; font-size: 11px; font-weight: 700; cursor: pointer; white-space: nowrap; }
  .milestones { display: flex; gap: 10px; font-size: 10px; color: var(--text-muted); padding: 0 2px; flex-wrap: wrap; }
  .ms-item.active { color: var(--text); font-weight: 600; }
  .ms-item.done { color: var(--teal); }
  .drawer-backdrop { display: none; position: fixed; inset: 0; z-index: 30; background: rgba(4,6,12,0.62); }
  .drawer-backdrop.open { display: block; }
  .drawer { position: fixed; top: 8px; right: 8px; bottom: 8px; width: min(500px, 95vw); z-index: 35; display: none; flex-direction: column; background: #0b101d; border: 1px solid var(--border-hi); border-radius: 12px; overflow: hidden; box-shadow: 0 18px 48px rgba(0,0,0,0.65); }
  .drawer.open { display: flex; }
  .drawer-head { display: flex; justify-content: space-between; align-items: center; padding: 10px 12px; border-bottom: 1px solid var(--border); background: rgba(15,23,42,0.65); }
  .drawer-title { font-size: 12.5px; font-weight: 700; }
  .drawer-body { flex: 1; overflow-y: auto; padding: 10px 12px; display: flex; flex-direction: column; gap: 8px; }
  .resp-block, .hist-item { padding: 9px 10px; border-radius: 9px; background: rgba(15,23,42,0.78); border: 1px solid var(--border); }
  .hist-item { cursor: pointer; }
  .hist-item:hover { border-color: var(--indigo); }
  .resp-meta { font-family: var(--font-mono); font-size: 10px; color: var(--teal); margin-bottom: 4px; }
  .resp-pre { white-space: pre-wrap; word-break: break-word; font-size: 11.5px; line-height: 1.5; color: var(--text-dim); }
  /* Magpie-style Providers Drawer */
  .prov-toolbar { display: flex; gap: 6px; flex-wrap: wrap; }
  .prov-card { padding: 9px 10px; border-radius: 10px; background: rgba(15,23,42,0.82); border: 1px solid var(--border); display: flex; flex-direction: column; gap: 6px; }
  .prov-card.disabled { opacity: 0.56; }
  .prov-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }
  .prov-title { display: flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 700; color: #f8fafc; }
  .prov-badges { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
  .pill { font-family: var(--font-mono); font-size: 9px; font-weight: 700; padding: 1.5px 6px; border-radius: 999px; border: 1px solid var(--border); color: var(--text-dim); background: rgba(30,41,59,0.7); }
  .pill.ok { color: var(--emerald); border-color: rgba(52,211,153,0.4); background: rgba(16,185,129,0.12); }
  .pill.warn { color: var(--amber); border-color: rgba(245,158,11,0.4); background: rgba(245,158,11,0.12); }
  .pill.err { color: var(--rose); border-color: rgba(251,113,133,0.45); background: rgba(244,63,94,0.12); }
  .pill.lat { color: var(--sky); border-color: rgba(56,189,248,0.35); background: rgba(56,189,248,0.1); }
  .quota-bars { display: flex; flex-direction: column; gap: 3px; margin-top: 2px; }
  .q-row { display: flex; align-items: center; gap: 6px; font-family: var(--font-mono); font-size: 9.5px; color: var(--text-dim); }
  .q-track { flex: 1; height: 5px; border-radius: 999px; background: rgba(148,163,184,0.16); overflow: hidden; }
  .q-fill { height: 100%; border-radius: 999px; background: linear-gradient(90deg, var(--indigo), var(--teal)); }
  .prov-actions { display: flex; gap: 5px; flex-wrap: wrap; margin-top: 2px; }
  .preset-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(102px, 1fr)); gap: 5px; margin: 6px 0; }
  .preset-btn { padding: 5px 6px; border-radius: 7px; border: 1px solid var(--border); background: rgba(15,23,42,0.86); color: var(--text-dim); font-size: 10.5px; font-weight: 600; cursor: pointer; text-align: left; }
  .preset-btn:hover { border-color: var(--border-hi); color: var(--text); }
  .preset-btn.active { border-color: var(--teal); background: rgba(45,212,191,0.14); color: #fff; }
  .seg-group { display: flex; flex-wrap: wrap; gap: 4px; background: rgba(9,13,24,0.9); border: 1px solid var(--border); border-radius: 8px; padding: 3px; margin-top: 3px; }
  .seg-btn { flex: 1 1 auto; padding: 4px 7px; border-radius: 6px; border: none; background: transparent; color: var(--text-dim); font-size: 10.5px; font-weight: 600; cursor: pointer; text-align: center; }
  .seg-btn.active { background: linear-gradient(135deg, rgba(99,102,241,0.38), rgba(45,212,191,0.22)); color: #fff; }
  .form-group { display: flex; flex-direction: column; gap: 3px; margin-top: 6px; }
  .form-group label { font-size: 10.5px; color: var(--text-dim); }
  .form-input { background: rgba(9,13,24,0.94); border: 1px solid var(--border); border-radius: 6px; padding: 5px 8px; color: var(--text); font-size: 11.5px; font-family: var(--font-mono); width: 100%; }
  .form-input:focus { outline: none; border-color: var(--indigo); }
  .form-row { display: grid; grid-template-columns: 1fr 1fr; gap: 7px; }
  .model-chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 5px; max-height: 86px; overflow-y: auto; }
  .model-chip { font-family: var(--font-mono); font-size: 9.5px; padding: 2px 6px; border-radius: 5px; border: 1px solid var(--border); background: rgba(15,23,42,0.9); color: var(--text-dim); cursor: pointer; }
  .model-chip:hover, .model-chip.picked { border-color: var(--teal); color: var(--teal); }
  .status-msg { font-size: 11px; margin-top: 6px; line-height: 1.45; }
  .status-msg.ok { color: var(--emerald); }
  .status-msg.err { color: var(--rose); }
  @keyframes spinSlow { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
  @keyframes beamFlow { from { stroke-dashoffset: 36; } to { stroke-dashoffset: 0; } }
</style>
</head>
<body>
  <div id="app">
    <header class="header">
      <div class="brand-group">
        <div class="logo-badge"><svg width="16" height="16" viewBox="0 0 128 128" fill="none"><rect x="14" y="14" width="100" height="100" rx="24" fill="#090D1A" stroke="#38BDF8" stroke-width="6"/><circle cx="64" cy="34" r="9" fill="#2DD4BF"/><circle cx="90" cy="49" r="9" fill="#6366F1"/><circle cx="90" cy="79" r="9" fill="#38BDF8"/><circle cx="64" cy="94" r="9" fill="#84CC16"/><circle cx="38" cy="79" r="9" fill="#A78BFA"/><circle cx="38" cy="49" r="9" fill="#F59E0B"/><circle cx="64" cy="64" r="16" fill="#0F172A" stroke="#2DD4BF" stroke-width="6"/></svg></div>
        <span class="brand-title">Dual AI</span>
        <span class="swarm-pill">SWARM · MCP APP</span>
        <button id="live-notice-pill" class="live-notice-pill">● 新任务运行中</button>
      </div>
      <div class="header-right">
        <div class="counters"><span><strong id="cnt-providers">00</strong>PROVIDERS</span><span><strong id="cnt-models">00</strong>MODELS</span></div>
        <button id="btn-lang" class="icon-btn">中/EN</button>
        <button id="btn-providers" class="icon-btn">⚙ 渠道</button>
        <button id="btn-history" class="icon-btn">◷ 历史</button>
        <button id="btn-inspect" class="icon-btn">☰ 详情</button>
      </div>
    </header>
    <div class="phase-bar">
      <div class="phases">
        <div class="phase-item" data-phase="plan">01 拆解 PLAN</div>
        <div class="phase-item" data-phase="route">02 分流 ROUTE</div>
        <div class="phase-item" data-phase="review">03 复核 REVIEW</div>
        <div class="phase-item" data-phase="verify">04 验证 VERIFY</div>
      </div>
      <div class="mode-switch">
        <button id="mode-live" class="mode-btn live active">● LIVE</button>
        <button id="mode-sim" class="mode-btn sim">▶ SIMULATION</button>
        <button id="mode-replay" class="mode-btn replay">↺ REPLAY</button>
      </div>
    </div>
    <main class="stage-wrap">
      <svg id="star-svg" viewBox="0 0 1000 400" preserveAspectRatio="none"></svg>
      <div id="center-hub" class="center-hub">
        <div class="hub-cmd">/dual</div>
        <div id="hub-leader" class="hub-leader">Antigravity · 负责人</div>
        <div id="hub-state" class="hub-state">STANDBY</div>
      </div>
      <div id="nodes-layer"></div>
      <div id="files-layer"></div>
    </main>
    <section class="ticker">
      <div class="ticker-row">
        <span id="ticker-time" class="ticker-time">T+00.00</span>
        <span id="ticker-badge" class="ticker-badge">READY</span>
        <span id="ticker-msg" class="ticker-msg">就绪：等待 /dual-ai 调用，或点击 SIMULATION 演示。</span>
        <span id="ticker-file" class="ticker-file" style="display:none;"></span>
      </div>
      <div class="progress-track"><div id="progress-fill" class="progress-fill"></div></div>
    </section>
    <section id="roster-grid" class="roster-grid"></section>
    <section class="footer-cmd">
      <span class="cmd-prefix">/dual</span>
      <select id="cmd-workflow" class="cmd-select"><option value="consult">auto</option><option value="debate">debate</option><option value="swarm">swarm</option></select>
      <input id="cmd-input" class="cmd-input" type="text" placeholder="直接输入任务发起多模型实时协作…" />
      <button id="btn-paid-toggle" class="paid-toggle" title="默认仅使用免费/订阅额度，点击开启允许付费 API 回退">付费:关</button>
      <button id="cmd-run" class="run-btn">运行</button>
    </section>
    <div class="milestones">
      <span class="ms-item" data-ms="0">● 拆解需求</span>
      <span class="ms-item" data-ms="1">● 分派任务</span>
      <span class="ms-item" data-ms="2">● 独立复核</span>
      <span class="ms-item" data-ms="3">● 局部验证</span>
      <span class="ms-item" data-ms="4">● 最终交付</span>
    </div>
  </div>
  <div id="drawer-backdrop" class="drawer-backdrop"></div>
  <aside id="drawer" class="drawer">
    <div class="drawer-head"><span id="drawer-title" class="drawer-title">Details</span><button id="drawer-close" class="icon-btn">×</button></div>
    <div id="drawer-body" class="drawer-body"></div>
  </aside>
<script>${jsBundle}</script>
</body>
</html>
`;

fs.mkdirSync(path.dirname(outHtmlPath), { recursive: true });
fs.writeFileSync(outHtmlPath, html, "utf-8");
console.log(`Built MCP App bundle -> ${outHtmlPath} (${(Buffer.byteLength(html) / 1024).toFixed(1)} KiB)`);
