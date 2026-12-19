mod autostart;

use serde::Deserialize;
use serde_json::{json, Value};
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{
    AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, WebviewWindow, WindowEvent,
};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const FULL_W_LOGICAL: f64 = 780.0;
const FULL_H_LOGICAL: f64 = 540.0;
const PILL_W_LOGICAL: f64 = 268.0;
const PILL_H_LOGICAL: f64 = 54.0;
const MARGIN_LOGICAL: f64 = 20.0;

struct AppState {
    collapsed: AtomicBool,
    pinned: AtomicBool,
}

fn dual_ai_home() -> PathBuf {
    if let Ok(custom) = std::env::var("DUAL_AI_HOME") {
        let trimmed = custom.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }
    dirs::home_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join(".dual-ai")
}

fn live_events_file() -> PathBuf {
    dual_ai_home().join("events").join("live.jsonl")
}

fn current_run_file() -> PathBuf {
    dual_ai_home().join("events").join("current_run.json")
}

fn history_dir() -> PathBuf {
    dual_ai_home().join("history")
}

fn safe_run_id(raw: &str) -> String {
    raw.chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
        .collect()
}

fn read_jsonl_file(path: &PathBuf, limit: Option<usize>) -> Vec<Value> {
    let Ok(file) = fs::File::open(path) else {
        return Vec::new();
    };
    let reader = BufReader::new(file);
    let mut out = Vec::new();
    for line in reader.lines().map_while(Result::ok) {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        if let Ok(v) = serde_json::from_str::<Value>(trimmed) {
            out.push(v);
        }
    }
    if let Some(lim) = limit {
        if lim > 0 && out.len() > lim {
            let head = if out[0].get("type").and_then(|v| v.as_str()) == Some("run.started") {
                Some(out[0].clone())
            } else {
                None
            };
            let start = out.len().saturating_sub(lim);
            let mut sliced = out[start..].to_vec();
            if let Some(h) = head {
                if sliced.first().and_then(|v| v.get("seq")) != h.get("seq") {
                    sliced[0] = h;
                }
            }
            return sliced;
        }
    }
    out
}

fn read_current_pointer() -> Option<(u64, String)> {
    let text = fs::read_to_string(current_run_file()).ok()?;
    let v = serde_json::from_str::<Value>(&text).ok()?;
    let run_id = v.get("run_id").and_then(|x| x.as_str())?.trim().to_string();
    if run_id.is_empty() {
        return None;
    }
    let gen = v.get("generation").and_then(|x| x.as_u64()).unwrap_or(0);
    Some((gen, run_id))
}

fn read_active_run_events() -> (u64, String, Vec<Value>) {
    if let Some((gen, run_id)) = read_current_pointer() {
        let safe_id = safe_run_id(&run_id);
        if !safe_id.is_empty() {
            let hist = history_dir().join(format!("{safe_id}.jsonl"));
            if hist.is_file() {
                let evs = read_jsonl_file(&hist, None);
                return (gen, run_id, evs);
            }
        }
    }
    let raw = read_jsonl_file(&live_events_file(), None);
    if raw.is_empty() {
        return (0, String::new(), Vec::new());
    }
    let latest_id = raw
        .iter()
        .rev()
        .find(|ev| ev.get("type").and_then(|v| v.as_str()) == Some("run.started"))
        .and_then(|ev| ev.get("run_id").and_then(|v| v.as_str()))
        .or_else(|| raw.last().and_then(|ev| ev.get("run_id").and_then(|v| v.as_str())))
        .unwrap_or("")
        .to_string();
    let filtered: Vec<Value> = raw
        .into_iter()
        .filter(|ev| latest_id.is_empty() || ev.get("run_id").and_then(|v| v.as_str()) == Some(latest_id.as_str()))
        .collect();
    (0, latest_id, filtered)
}

fn list_history_summaries(limit: usize) -> Vec<Value> {
    let dir = history_dir();
    let Ok(entries) = fs::read_dir(&dir) else {
        return Vec::new();
    };
    let mut files: Vec<(std::time::SystemTime, PathBuf)> = entries
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().and_then(|s| s.to_str()) == Some("jsonl"))
        .map(|p| {
            let mtime = fs::metadata(&p)
                .and_then(|m| m.modified())
                .unwrap_or(std::time::UNIX_EPOCH);
            (mtime, p)
        })
        .collect();
    files.sort_by(|a, b| b.0.cmp(&a.0));
    files.truncate(limit);

    let mut out = Vec::new();
    for (_, path) in files {
        let Ok(file) = fs::File::open(&path) else {
            continue;
        };
        let reader = BufReader::new(file);
        let mut first_line = String::new();
        let mut last_line = String::new();
        let mut count: usize = 0;
        let mut reroutes: usize = 0;
        let mut saw_fail = false;
        let mut upgraded_dual = false;
        for ln in reader.lines().map_while(Result::ok) {
            let t = ln.trim();
            if t.is_empty() {
                continue;
            }
            if first_line.is_empty() {
                first_line = t.to_string();
            }
            if t.contains("\"worker.failed\"") {
                saw_fail = true;
            } else if saw_fail && t.contains("\"worker.started\"") {
                reroutes += 1;
                saw_fail = false;
            }
            if t.contains("\"upgrade_source\":\"dual\"") || t.contains("\"upgrade_source\": \"dual\"") {
                upgraded_dual = true;
            }
            last_line = t.to_string();
            count += 1;
        }
        if first_line.is_empty() {
            continue;
        }
        let Ok(first) = serde_json::from_str::<Value>(&first_line) else {
            continue;
        };
        let Ok(last) = serde_json::from_str::<Value>(&last_line) else {
            continue;
        };
        let payload = first.get("payload").and_then(|v| v.as_object());
        let run_id = first
            .get("run_id")
            .and_then(|v| v.as_str())
            .map(|s| s.to_string())
            .unwrap_or_else(|| {
                path.file_stem()
                    .and_then(|s| s.to_str())
                    .unwrap_or("")
                    .to_string()
            });
        let last_type = last.get("type").and_then(|v| v.as_str()).unwrap_or("");
        let active_run_id = read_current_pointer().map(|(_, id)| id).unwrap_or_default();
        let last_ts = last
            .get("ts")
            .and_then(|v| v.as_f64())
            .or_else(|| first.get("ts").and_then(|v| v.as_f64()))
            .unwrap_or(0.0);
        let now_sec = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0);
        let is_stale_orphan = last_type != "run.completed"
            && last_type != "run.error"
            && ((!active_run_id.is_empty() && run_id != active_run_id)
                || (last_ts > 0.0 && (now_sec - last_ts) > 300.0));
        let status = match last_type {
            "run.error" => "error",
            "run.completed" => "completed",
            _ if is_stale_orphan => "completed",
            _ => "running",
        };
        let mode_str = payload.and_then(|p| p.get("mode")).and_then(|v| v.as_str()).unwrap_or("consult");
        let raw_source = payload
            .and_then(|p| p.get("source"))
            .and_then(|v| v.as_str())
            .unwrap_or(match mode_str {
                "chat" => "chat",
                "gateway" => "gateway",
                _ => "dual",
            });
        let source_str = if upgraded_dual && raw_source == "chat" {
            "dual"
        } else {
            raw_source
        };
        let protocol_str = payload.and_then(|p| p.get("protocol")).and_then(|v| v.as_str()).unwrap_or("");
        let model_str = first
            .get("model")
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
            .or_else(|| payload.and_then(|p| p.get("requested_model")).and_then(|v| v.as_str()))
            .unwrap_or("");
        out.push(json!({
            "run_id": run_id,
            "ts": first.get("ts"),
            "elapsed_sec": last.get("elapsed_sec").and_then(|v| v.as_f64()).unwrap_or(0.0),
            "mode": mode_str,
            "source": source_str,
            "protocol": protocol_str,
            "model": model_str,
            "leader": payload.and_then(|p| p.get("leader")).and_then(|v| v.as_str()).unwrap_or("cli"),
            "brief": payload.and_then(|p| p.get("brief")).and_then(|v| v.as_str()).unwrap_or("").chars().take(120).collect::<String>(),
            "status": status,
            "event_count": count,
            "reroutes": reroutes,
        }));
    }
    out
}

/// Multi-monitor-aware positioning on whichever monitor currently holds `window`.
/// Respects OS taskbar/dock via `work_area()`, DPI `scale_factor()`, and negative left-monitor coordinates.
fn position_on_monitor(window: &WebviewWindow, monitor: &tauri::Monitor, collapsed: bool) {
    let scale = monitor.scale_factor();
    let wa = monitor.work_area();
    let wa_x = wa.position.x;
    let wa_y = wa.position.y;
    let wa_w = wa.size.width as i32;
    let wa_h = wa.size.height as i32;
    let margin = (MARGIN_LOGICAL * scale).round() as i32;

    let (target_w, target_h, x, y) = if collapsed {
        let pw = ((PILL_W_LOGICAL * scale).round() as i32).min((wa_w - margin * 2).max(200));
        let ph = ((PILL_H_LOGICAL * scale).round() as i32).min((wa_h - margin * 2).max(48));
        (pw, ph, wa_x + wa_w - pw - margin, wa_y + wa_h - ph - margin)
    } else {
        let fw = ((FULL_W_LOGICAL * scale).round() as i32).min((wa_w - margin * 2).max(640));
        let fh = ((FULL_H_LOGICAL * scale).round() as i32).min((wa_h - margin * 2).max(480));
        (fw, fh, wa_x + (wa_w - fw) / 2, wa_y + (wa_h - fh) / 2)
    };

    let _ = window.set_size(PhysicalSize::new(target_w as u32, target_h as u32));
    let _ = window.set_position(PhysicalPosition::new(x, y));
}

fn current_or_primary_monitor(window: &WebviewWindow) -> Option<tauri::Monitor> {
    window
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| window.primary_monitor().ok().flatten())
}

fn apply_expand(app: &AppHandle, focus: bool) {
    if let Some(win) = app.get_webview_window("main") {
        let state = app.state::<Arc<AppState>>();
        if let Some(mon) = current_or_primary_monitor(&win) {
            position_on_monitor(&win, &mon, false);
        }
        let _ = win.show();
        let _ = win.set_always_on_top(true);
        if focus {
            let _ = win.set_focus();
        }
        state.collapsed.store(false, Ordering::SeqCst);
        let _ = app.emit("dual-ai-ui-state", json!({ "collapsed": false }));
    }
}

fn apply_collapse(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let state = app.state::<Arc<AppState>>();
        if let Some(mon) = current_or_primary_monitor(&win) {
            position_on_monitor(&win, &mon, true);
        }
        let _ = win.show();
        let _ = win.set_always_on_top(true);
        state.collapsed.store(true, Ordering::SeqCst);
        let _ = app.emit("dual-ai-ui-state", json!({ "collapsed": true }));
    }
}

struct CliOutput {
    code: i32,
    stdout: String,
    stderr: String,
}

fn run_dual_ai_cli_raw(args: &[&str], stdin_payload: Option<&str>) -> Result<CliOutput, String> {
    let candidates: Vec<(&str, Vec<&str>)> = vec![
        ("dual-ai", args.to_vec()),
        ("python", [vec!["-B", "-X", "utf8", "-m", "dual_ai"], args.to_vec()].concat()),
        ("python3", [vec!["-B", "-X", "utf8", "-m", "dual_ai"], args.to_vec()].concat()),
    ];

    let mut last_err = String::from("DUAL_AI_CLI_NOT_FOUND: 未找到 dual-ai 或 python 可执行程序");
    for (bin, full_args) in candidates {
        let mut cmd = Command::new(bin);
        cmd.args(&full_args)
            .env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if stdin_payload.is_some() {
            cmd.stdin(Stdio::piped());
        } else {
            cmd.stdin(Stdio::null());
        }
        #[cfg(target_os = "windows")]
        cmd.creation_flags(CREATE_NO_WINDOW);

        match cmd.spawn() {
            Ok(mut child) => {
                if let Some(body) = stdin_payload {
                    if let Some(mut sin) = child.stdin.take() {
                        let _ = sin.write_all(body.as_bytes());
                    }
                }
                let output = child.wait_with_output().map_err(|e| e.to_string())?;
                let code = output.status.code().unwrap_or(-1);
                let stdout = String::from_utf8_lossy(&output.stdout)
                    .trim_start_matches('\u{feff}')
                    .trim()
                    .to_string();
                let stderr = String::from_utf8_lossy(&output.stderr)
                    .trim_start_matches('\u{feff}')
                    .trim()
                    .to_string();
                if code != 0 && (stderr.contains("No module named dual_ai") || stderr.contains("No module named 'dual_ai'")) {
                    last_err = String::from("DUAL_AI_CLI_NOT_FOUND: Python 环境中尚未安装 dual-ai-swarm");
                    continue;
                }
                return Ok(CliOutput { code, stdout, stderr });
            }
            Err(e) => {
                last_err = format!("DUAL_AI_CLI_NOT_FOUND: {e}");
            }
        }
    }
    Err(last_err)
}

fn run_dual_ai_cli_json(args: &[&str], stdin_payload: Option<&str>, allow_code_2: bool) -> Result<Value, String> {
    let res = run_dual_ai_cli_raw(args, stdin_payload)?;
    if res.code == 0 || (allow_code_2 && res.code == 2 && !res.stdout.is_empty()) {
        return serde_json::from_str::<Value>(&res.stdout)
            .map_err(|e| format!("JSON 解析失败: {e}"));
    }
    if let Ok(v) = serde_json::from_str::<Value>(&res.stdout) {
        if let Some(err_msg) = v.get("error").and_then(|x| x.as_str()) {
            return Err(err_msg.to_string());
        }
    }
    if !res.stderr.is_empty() {
        return Err(res.stderr);
    }
    if !res.stdout.is_empty() {
        return Err(res.stdout);
    }
    Err(format!("dual-ai 执行失败 (exit code {})", res.code))
}

fn spawn_live_event_watcher(app: AppHandle) {
    thread::spawn(move || {
        let (mut last_gen, mut last_run_id, init_evs) = read_active_run_events();
        let mut last_seq: u64 = init_evs
            .iter()
            .filter_map(|e| e.get("seq").and_then(|v| v.as_u64()))
            .max()
            .unwrap_or(0);

        loop {
            thread::sleep(Duration::from_millis(120));
            let (cur_gen, cur_run_id, evs) = read_active_run_events();
            if evs.is_empty() {
                continue;
            }
            let new_run = cur_gen != last_gen || cur_run_id != last_run_id;
            if new_run {
                last_gen = cur_gen;
                last_run_id = cur_run_id;
                last_seq = 0;
            }

            let mut max_seen = last_seq;
            for ev in &evs {
                let seq = ev.get("seq").and_then(|v| v.as_u64()).unwrap_or(0);
                if !new_run && seq <= last_seq {
                    continue;
                }
                if ev.get("type").and_then(|v| v.as_str()) == Some("run.started") {
                    let ev_source = ev
                        .get("payload")
                        .and_then(|p| p.get("source"))
                        .and_then(|v| v.as_str())
                        .unwrap_or("dual");
                    // Everyday Antigravity chats silently update a collapsed pill instead of forcibly popping the window open
                    if ev_source != "chat" {
                        apply_expand(&app, false);
                    }
                }
                let _ = app.emit("dual-ai-event", ev);
                if seq > max_seen {
                    max_seen = seq;
                }
            }
            if max_seen > last_seq {
                last_seq = max_seen;
            }
        }
    });
}

#[tauri::command]
fn get_snapshot() -> Value {
    let (gen, run_id, events) = read_active_run_events();
    let history_all = list_history_summaries(80);
    let requests = history_all.len();
    let reroutes: u64 = history_all
        .iter()
        .filter_map(|h| h.get("reroutes").and_then(|v| v.as_u64()))
        .sum();
    let mut errors: usize = 0;
    let mut last_error_run_id = String::new();
    for h in &history_all {
        if h.get("status").and_then(|v| v.as_str()) == Some("error") {
            errors += 1;
            if last_error_run_id.is_empty() {
                if let Some(id) = h.get("run_id").and_then(|v| v.as_str()) {
                    last_error_run_id = id.to_string();
                }
            }
        }
    }
    let history: Vec<Value> = history_all.into_iter().take(30).collect();
    json!({
        "active_run": { "generation": gen, "run_id": run_id },
        "events": events,
        "history": history,
        "metrics": {
            "requests": requests,
            "reroutes": reroutes,
            "errors": errors,
            "last_error_run_id": last_error_run_id,
        },
        "autostart": autostart::is_enabled(),
    })
}

#[tauri::command]
fn load_run_history(run_id: String) -> Value {
    let safe_id = safe_run_id(&run_id);
    if safe_id.is_empty() {
        return json!({ "run_id": "", "events": [] });
    }
    let path = history_dir().join(format!("{safe_id}.jsonl"));
    json!({
        "run_id": safe_id,
        "events": read_jsonl_file(&path, None),
    })
}

#[tauri::command]
async fn check_cli_ready() -> Value {
    let res = tauri::async_runtime::spawn_blocking(|| run_dual_ai_cli_raw(&["--version"], None)).await;
    match res {
        Ok(Ok(out)) if out.code == 0 && out.stdout.contains("dual-ai") => {
            json!({ "installed": true, "version": out.stdout })
        }
        Ok(Ok(out)) => json!({ "installed": false, "reason": if !out.stderr.is_empty() { out.stderr } else { out.stdout } }),
        Ok(Err(err)) => json!({ "installed": false, "reason": err }),
        Err(e) => json!({ "installed": false, "reason": e.to_string() }),
    }
}

#[tauri::command]
async fn get_status() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(|| run_dual_ai_cli_json(&["status"], None, false))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn get_presets() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(|| run_dual_ai_cli_json(&["provider", "presets"], None, false))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn discover_providers(import_missing: Option<bool>) -> Result<Value, String> {
    let do_import = import_missing.unwrap_or(true);
    tauri::async_runtime::spawn_blocking(move || {
        let mut args = vec!["provider", "discover"];
        if do_import {
            args.push("--import-missing");
        }
        run_dual_ai_cli_json(&args, None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[derive(Deserialize)]
struct DispatchArgs {
    brief: String,
    workflow: Option<String>,
    allow_paid: Option<bool>,
}

#[tauri::command]
fn dispatch_run(args: DispatchArgs) -> Result<Value, String> {
    let brief = args.brief.trim().to_string();
    if brief.is_empty() {
        return Err("请输入任务说明".into());
    }
    let workflow = args.workflow.unwrap_or_else(|| "consult".into()).to_lowercase();
    let allow_paid = args.allow_paid.unwrap_or(false);

    thread::spawn(move || {
        let mut cli_args: Vec<&str> = match workflow.as_str() {
            "debate" => vec!["debate", "--leader", "hud", "--no-hud"],
            "swarm" => vec!["swarm", "--leader", "hud", "--no-hud"],
            _ => vec!["auto", "--leader", "hud", "--no-hud"],
        };
        if allow_paid {
            cli_args.push("--allow-paid");
        }
        let _ = run_dual_ai_cli_raw(&cli_args, Some(&brief));
    });

    Ok(json!({ "ok": true, "dispatched": true }))
}

#[tauri::command]
async fn save_provider(args: Value) -> Result<Value, String> {
    let body = serde_json::to_string(&args).map_err(|e| e.to_string())?;
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["provider", "upsert"], Some(&body), false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn toggle_provider(id: String, enabled: bool) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let en = if enabled { "true" } else { "false" };
        run_dual_ai_cli_json(&["provider", "toggle", &id, "--enabled", en], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn delete_provider(id: String) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["provider", "delete", &id], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn test_provider(args: Value) -> Result<Value, String> {
    let body = serde_json::to_string(&args).map_err(|e| e.to_string())?;
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["provider", "test"], Some(&body), true)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn get_runtime_status() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["gateway", "status"], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn save_runtime_settings(args: Value) -> Result<Value, String> {
    let body = serde_json::to_string(&args).map_err(|e| e.to_string())?;
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["gateway", "save-settings"], Some(&body), false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn gateway_action(action: String) -> Result<Value, String> {
    let cli_act = match action.as_str() {
        "generate_token" => "generate-token",
        "get_token" => "get-token",
        "install_hooks" => "install-hooks",
        other => other,
    }
    .to_string();
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["gateway", &cli_act], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn check_for_update() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["update", "--check"], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn run_upgrade(target: String) -> Result<Value, String> {
    let flag = if target == "desktop" {
        "--download-desktop"
    } else {
        "--apply"
    };
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["upgrade", flag], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn collapse_to_pill(app: AppHandle) -> Value {
    apply_collapse(&app);
    json!({ "collapsed": true })
}

#[tauri::command]
fn expand_full(app: AppHandle) -> Value {
    apply_expand(&app, true);
    json!({ "collapsed": false })
}

#[tauri::command]
fn hide_to_tray(app: AppHandle) -> Value {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.hide();
    }
    json!({ "hidden": true })
}

#[tauri::command]
fn set_pinned(app: AppHandle, pinned: bool) -> Value {
    let state = app.state::<Arc<AppState>>();
    state.pinned.store(pinned, Ordering::SeqCst);
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.set_always_on_top(pinned || state.collapsed.load(Ordering::SeqCst));
    }
    json!({ "pinned": pinned })
}

#[tauri::command]
fn move_to_next_monitor(app: AppHandle) -> Value {
    if let Some(win) = app.get_webview_window("main") {
        let state = app.state::<Arc<AppState>>();
        let collapsed = state.collapsed.load(Ordering::SeqCst);
        let monitors = win.available_monitors().unwrap_or_default();
        if monitors.len() >= 2 {
            let cur_pos = current_or_primary_monitor(&win).map(|m| *m.position());
            let cur_idx = cur_pos
                .and_then(|cp| monitors.iter().position(|m| *m.position() == cp))
                .unwrap_or(0);
            let next_mon = &monitors[(cur_idx + 1) % monitors.len()];
            position_on_monitor(&win, next_mon, collapsed);
            return json!({ "moved": true, "monitor_count": monitors.len(), "index": (cur_idx + 1) % monitors.len() });
        }
        return json!({ "moved": false, "monitor_count": monitors.len() });
    }
    json!({ "moved": false })
}

#[tauri::command]
fn get_autostart() -> Value {
    json!({ "enabled": autostart::is_enabled() })
}

#[tauri::command]
fn set_autostart(enabled: bool) -> Result<Value, String> {
    let actual = autostart::set_enabled(enabled)?;
    Ok(json!({ "enabled": actual }))
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let shared_state = Arc::new(AppState {
        collapsed: AtomicBool::new(false),
        pinned: AtomicBool::new(true),
    });

    tauri::Builder::default()
        .manage(shared_state)
        .setup(|app| {
            let handle = app.handle().clone();

            let show_i = MenuItem::with_id(app, "show", "打开星图悬浮窗 (Show Swarm)", true, None::<&str>)?;
            let pill_i = MenuItem::with_id(app, "pill", "折叠为角落胶囊 (Mini Capsule)", true, None::<&str>)?;
            let next_screen_i = MenuItem::with_id(app, "next_screen", "切换到下一显示器 (Next Screen)", true, None::<&str>)?;
            let autostart_i = CheckMenuItem::with_id(
                app,
                "autostart",
                "开机自动启动 (Launch at Login)",
                true,
                autostart::is_enabled(),
                None::<&str>,
            )?;
            let sep = PredefinedMenuItem::separator(app)?;
            let quit_i = MenuItem::with_id(app, "quit", "退出 Dual AI Swarm (Quit)", true, None::<&str>)?;

            let menu = Menu::with_items(app, &[&show_i, &pill_i, &next_screen_i, &autostart_i, &sep, &quit_i])?;
            let autostart_menu_handle = autostart_i.clone();

            let mut tray_builder = TrayIconBuilder::with_id("dual-ai-tray")
                .menu(&menu)
                .tooltip("Dual AI · SWARM — Click to open")
                .show_menu_on_left_click(false)
                .on_menu_event(move |app, event| match event.id.as_ref() {
                    "show" => apply_expand(app, true),
                    "pill" => apply_collapse(app),
                    "next_screen" => {
                        let _ = move_to_next_monitor(app.clone());
                    }
                    "autostart" => {
                        let target = !autostart::is_enabled();
                        if let Ok(actual) = autostart::set_enabled(target) {
                            let _ = autostart_menu_handle.set_checked(actual);
                        }
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        apply_expand(tray.app_handle(), true);
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }
            let _tray = tray_builder.build(app)?;

            if let Some(win) = app.get_webview_window("main") {
                if let Some(mon) = current_or_primary_monitor(&win) {
                    position_on_monitor(&win, &mon, false);
                }
                let win_clone = win.clone();
                win.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        api.prevent_close();
                        let _ = win_clone.hide();
                    }
                });
            }

            spawn_live_event_watcher(handle.clone());
            // Auto-bootstrap local tri-protocol proxy gateway in background if enabled in config
            thread::spawn(move || {
                if let Ok(val) = run_dual_ai_cli_json(&["gateway", "ensure"], None, false) {
                    if let Some(rt) = val.get("runtime") {
                        let _ = handle.emit("dual-ai-runtime", rt);
                    }
                }
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_snapshot,
            load_run_history,
            check_cli_ready,
            get_status,
            get_presets,
            discover_providers,
            dispatch_run,
            save_provider,
            toggle_provider,
            delete_provider,
            test_provider,
            get_runtime_status,
            save_runtime_settings,
            gateway_action,
            check_for_update,
            run_upgrade,
            collapse_to_pill,
            expand_full,
            hide_to_tray,
            set_pinned,
            move_to_next_monitor,
            get_autostart,
            set_autostart,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Dual AI Swarm desktop app");
}
