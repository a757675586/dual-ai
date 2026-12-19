import { build } from "esbuild";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "../..");
const pkgJson = JSON.parse(fs.readFileSync(path.join(__dirname, "package.json"), "utf-8"));
const appVersion = String(pkgJson.version || "1.2.1");
const assetsDir = path.join(repoRoot, "src/dual_ai/assets");
const cssSource = fs.readFileSync(path.join(__dirname, "src/glass.css"), "utf-8");

const icon48Path = path.join(assetsDir, "icon_48.png");
const logoSvgPath = path.join(assetsDir, "logo.svg");
const pngB64 = fs.existsSync(icon48Path) ? fs.readFileSync(icon48Path).toString("base64") : "";
const svgB64 = fs.existsSync(logoSvgPath) ? fs.readFileSync(logoSvgPath).toString("base64") : "";

const faviconLinks = [
  pngB64 ? `<link rel="icon" type="image/png" sizes="48x48" href="data:image/png;base64,${pngB64}" />` : "",
  svgB64 ? `<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,${svgB64}" />` : "",
]
  .filter(Boolean)
  .join("\n");

const targets = [
  {
    name: "MCP App",
    entry: path.join(__dirname, "src/main.js"),
    outFile: path.join(repoRoot, "src/dual_ai/hud/static/mcp_app.html"),
    title: "Dual AI · SWARM",
  },
  {
    name: "Tauri Desktop",
    entry: path.join(__dirname, "src/desktop_entry.js"),
    outFile: path.join(repoRoot, "desktop/dist/index.html"),
    title: "Dual AI · SWARM",
  },
  {
    name: "Local Web HUD",
    entry: path.join(__dirname, "src/hud_entry.js"),
    outFile: path.join(repoRoot, "src/dual_ai/hud/static/index.html"),
    title: "Dual AI · SWARM",
  },
];

for (const target of targets) {
  const result = await build({
    entryPoints: [target.entry],
    bundle: true,
    minify: true,
    format: "iife",
    charset: "utf8",
    write: false,
    target: ["es2020"],
    define: {
      __APP_VERSION__: JSON.stringify(appVersion),
      __APP_ICON_PNG_URI__: JSON.stringify(pngB64 ? `data:image/png;base64,${pngB64}` : ""),
      __APP_ICON_SVG_URI__: JSON.stringify(svgB64 ? `data:image/svg+xml;base64,${svgB64}` : ""),
    },
  });

  const jsBundle = result.outputFiles[0].text.replace(/<\/script>/gi, "<\\/script>");
  const defaultAutoTheme = target.name === "Tauri Desktop" ? "light" : "auto";
  const antiFlashScript = `<script>(function(){try{var p=localStorage.getItem("dual_ai_theme_pref")||"auto";var t=p==="light"||p==="dark"?p:("${defaultAutoTheme}"==="light"?"light":(window.matchMedia&&window.matchMedia("(prefers-color-scheme:dark)").matches?"dark":"light"));document.documentElement.setAttribute("data-theme",t);}catch(e){}})();</script>`;
  const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>${target.title}</title>
${faviconLinks}
${antiFlashScript}
<style>
${cssSource}
</style>
</head>
<body>
<div id="app"></div>
<script>
${jsBundle}
</script>
</body>
</html>
`;
  fs.mkdirSync(path.dirname(target.outFile), { recursive: true });
  fs.writeFileSync(target.outFile, html, "utf-8");
  const sizeKb = (Buffer.byteLength(html, "utf-8") / 1024).toFixed(1);
  console.log(`Built ${target.name} -> ${target.outFile} (${sizeKb} KiB)`);
}
