mod autostart;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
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

const FULL_W_LOGICAL: f64 = 1080.0;
const FULL_H_LOGICAL: f64 = 760.0;
const PILL_W_LOGICAL: f64 = 276.0;
const PILL_H_LOGICAL: f64 = 56.0;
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

fn history_dir() -> PathBuf {
    dual_ai_home().join("history")
}

fn read_jsonl_file(path: &PathBuf, limit: usize) -> Vec<Value> {
    let Ok(text) = fs::read_to_string(path) else {
        return Vec::new();
    };
    let lines: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
    let start = lines.len().saturating_sub(limit);
    lines[start..]
        .iter()
        .filter_map(|l| serde_json::from_str::<Value>(l).ok())
        .collect()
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
        let evs = read_jsonl_file(&path, 500);
        if evs.is_empty() {
            continue;
        }
        let first = &evs[0];
        let last = &evs[evs.len() - 1];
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
        out.push(json!({
            "run_id": run_id,
            "ts": first.get("ts"),
            "elapsed_sec": last.get("elapsed_sec").and_then(|v| v.as_f64()).unwrap_or(0.0),
            "mode": payload.and_then(|p| p.get("mode")).and_then(|v| v.as_str()).unwrap_or("consult"),
            "leader": payload.and_then(|p| p.get("leader")).and_then(|v| v.as_str()).unwrap_or("cli"),
            "brief": payload.and_then(|p| p.get("brief")).and_then(|v| v.as_str()).unwrap_or("").chars().take(120).collect::<String>(),
            "status": if last.get("type").and_then(|v| v.as_str()) == Some("run.error") { "error" } else { "completed" },
            "event_count": evs.len(),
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

fn run_dual_ai_cli(args: &[&str], stdin_payload: Option<&str>) -> Result<String, String> {
    // Try `dual-ai` console script first, then `python -m dual_ai` / `python3 -m dual_ai`
    let candidates: Vec<(&str, Vec<&str>)> = vec![
        ("dual-ai", args.to_vec()),
        ("python", [vec!["-B", "-X", "utf8", "-m", "dual_ai"], args.to_vec()].concat()),
        ("python3", [vec!["-B", "-X", "utf8", "-m", "dual_ai"], args.to_vec()].concat()),
    ];

    let mut last_err = String::from("未找到 dual-ai 或 python 可执行程序");
    for (bin, full_args) in candidates {
        let mut cmd = Command::new(bin);
        cmd.args(&full_args)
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
                let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
                if output.status.success() || !stdout.is_empty() {
                    return Ok(stdout);
                }
                last_err = String::from_utf8_lossy(&output.stderr).trim().to_string();
                return Err(if last_err.is_empty() { "dual-ai 执行失败".into() } else { last_err });
            }
            Err(e) => {
                last_err = e.to_string();
            }
        }
    }
    Err(last_err)
}

fn spawn_live_event_watcher(app: AppHandle) {
    thread::spawn(move || {
        let path = live_events_file();
        let mut last_line_count: usize = read_jsonl_file(&path, 500).len();
        let mut last_run_id: String = read_jsonl_file(&path, 500)
            .first()
            .and_then(|v| v.get("run_id"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();

        loop {
            thread::sleep(Duration::from_millis(120));
            let evs = read_jsonl_file(&path, 500);
            if evs.is_empty() {
                last_line_count = 0;
                continue;
            }
            let cur_run_id = evs
                .first()
                .and_then(|v| v.get("run_id"))
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string();

            let start_idx = if cur_run_id != last_run_id || evs.len() < last_line_count {
                last_run_id = cur_run_id;
                0
            } else if evs.len() > last_line_count {
                last_line_count
            } else {
                continue;
            };

            for ev in &evs[start_idx..] {
                if ev.get("type").and_then(|v| v.as_str()) == Some("run.started") {
                    // Auto-wake & expand on the current monitor WITHOUT stealing typing focus!
                    apply_expand(&app, false);
                }
                let _ = app.emit("dual-ai-event", ev);
            }
            last_line_count = evs.len();
        }
    });
}

#[tauri::command]
fn get_snapshot() -> Value {
    json!({
        "events": read_jsonl_file(&live_events_file(), 200),
        "history": list_history_summaries(30),
        "autostart": autostart::is_enabled(),
    })
}

#[tauri::command]
fn load_run_history(run_id: String) -> Value {
    let safe_id: String = run_id
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
        .collect();
    if safe_id.is_empty() {
        return json!({ "run_id": "", "events": [] });
    }
    let path = history_dir().join(format!("{safe_id}.jsonl"));
    json!({
        "run_id": safe_id,
        "events": read_jsonl_file(&path, 500),
    })
}

#[tauri::command]
async fn get_status() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(|| {
        let out = run_dual_ai_cli(&["status"], None)?;
        serde_json::from_str::<Value>(&out).map_err(|e| format!("status JSON 解析失败: {e}"))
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
    let allow_paid = args.allow_paid.unwrap_or(true);

    thread::spawn(move || {
        let mut cli_args: Vec<&str> = match workflow.as_str() {
            "debate" => vec!["debate", "--leader", "hud", "--no-hud"],
            "swarm" => vec!["swarm", "--leader", "hud", "--no-hud"],
            _ => vec!["auto", "--leader", "hud", "--no-hud"],
        };
        if allow_paid {
            cli_args.push("--allow-paid");
        }
        let _ = run_dual_ai_cli(&cli_args, Some(&brief));
    });

    Ok(json!({ "ok": true, "dispatched": true }))
}

#[derive(Deserialize, Serialize)]
struct SaveProviderArgs {
    id: String,
    kind: String,
    base_url: String,
    api_key_env: String,
    default_model: Option<String>,
}

#[tauri::command]
async fn save_provider(args: SaveProviderArgs) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let preset = match args.kind.as_str() {
            "anthropic_compat" => "anthropic-relay",
            "openai_compat" if args.base_url.contains("11434") => "ollama",
            _ => "openai-relay",
        };
        let mut cli_args = vec![
            "init",
            "--preset",
            preset,
            "--provider-id",
            &args.id,
            "--base-url",
            &args.base_url,
            "--api-key-env",
            &args.api_key_env,
        ];
        let dm = args.default_model.unwrap_or_default();
        if !dm.is_empty() {
            cli_args.push("--default-model");
            cli_args.push(&dm);
        }
        let out = run_dual_ai_cli(&cli_args, None)?;
        Ok::<Value, String>(serde_json::from_str::<Value>(&out).unwrap_or_else(|_| json!({ "ok": true, "raw": out })))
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

            // Build native cross-platform OS system tray menu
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

            // Hide to system tray instead of exiting when clicking window close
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

            spawn_live_event_watcher(handle);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_snapshot,
            load_run_history,
            get_status,
            dispatch_run,
            save_provider,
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
