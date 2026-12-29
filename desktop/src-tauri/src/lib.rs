mod autostart;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{
    AppHandle, Emitter, LogicalSize, Manager, PhysicalPosition, PhysicalSize, WebviewWindow,
    WindowEvent,
};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const FULL_W_LOGICAL: f64 = 780.0;
const FULL_H_LOGICAL: f64 = 540.0;
const PILL_W_LOGICAL: f64 = 326.0;
const PILL_H_LOGICAL: f64 = 72.0;
const MARGIN_LOGICAL: f64 = 18.0;

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
struct SavedExpandedRect {
    monitor: String,
    rel_x: i32,
    rel_y: i32,
    width: u32,
    height: u32,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
struct SavedCapsulePos {
    monitor: String,
    rel_x: i32,
    rel_y: i32,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
struct WindowPersistState {
    schema_version: u32,
    expanded: Option<SavedExpandedRect>,
    capsule: Option<SavedCapsulePos>,
}

#[derive(Clone)]
struct VerifiedInstaller {
    path: PathBuf,
    sha256: String,
    filename: String,
    version: String,
    flavor: String,
}

struct AppState {
    collapsed: AtomicBool,
    pinned: AtomicBool,
    autostart_enabled: AtomicBool,
    just_updated: AtomicBool,
    transitioning: AtomicBool,
    autostart_menu: Mutex<Option<CheckMenuItem<tauri::Wry>>>,
    verified_installer: Mutex<Option<VerifiedInstaller>>,
    installer_launching: AtomicBool,
    window_state: Mutex<WindowPersistState>,
}

#[cfg(target_os = "windows")]
#[repr(C)]
struct WinSystemTime {
    w_year: u16,
    w_month: u16,
    w_day_of_week: u16,
    w_day: u16,
    w_hour: u16,
    w_minute: u16,
    w_second: u16,
    w_milliseconds: u16,
}

#[cfg(target_os = "windows")]
#[repr(C)]
struct ShellExecuteInfoW {
    cb_size: u32,
    f_mask: u32,
    hwnd: isize,
    lp_verb: *const u16,
    lp_file: *const u16,
    lp_parameters: *const u16,
    lp_directory: *const u16,
    n_show: i32,
    h_inst_app: isize,
    lp_id_list: *mut std::ffi::c_void,
    lp_class: *const u16,
    hkey_class: isize,
    dw_hot_key: u32,
    h_icon_or_monitor: isize,
    h_process: isize,
}

#[cfg(target_os = "windows")]
#[link(name = "shell32")]
extern "system" {
    fn ShellExecuteExW(p_exec_info: *mut ShellExecuteInfoW) -> i32;
}

#[cfg(target_os = "windows")]
fn to_wide_null_os(s: &std::ffi::OsStr) -> Vec<u16> {
    use std::os::windows::ffi::OsStrExt;
    s.encode_wide().chain(std::iter::once(0)).collect()
}

#[cfg(target_os = "windows")]
fn to_wide_null(s: &str) -> Vec<u16> {
    to_wide_null_os(std::ffi::OsStr::new(s))
}

#[cfg(target_os = "windows")]
fn windows_shell_execute_wait(file: &Path, params: Option<&str>, wait_ms: u32) -> Result<u32, String> {
    const SEE_MASK_NOCLOSEPROCESS: u32 = 0x0000_0040;
    const SEE_MASK_FLAG_NO_UI: u32 = 0x0000_0400;
    let op_w = to_wide_null("open");
    let file_w = to_wide_null_os(file.as_os_str());
    let params_w = params.map(to_wide_null);
    let dir_w = file.parent().map(|p| to_wide_null_os(p.as_os_str()));
    let mut sei = ShellExecuteInfoW {
        cb_size: std::mem::size_of::<ShellExecuteInfoW>() as u32,
        f_mask: SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI,
        hwnd: 0,
        lp_verb: op_w.as_ptr(),
        lp_file: file_w.as_ptr(),
        lp_parameters: params_w.as_ref().map_or(std::ptr::null(), |v| v.as_ptr()),
        lp_directory: dir_w.as_ref().map_or(std::ptr::null(), |v| v.as_ptr()),
        n_show: 1, // SW_SHOWNORMAL
        h_inst_app: 0,
        lp_id_list: std::ptr::null_mut(),
        lp_class: std::ptr::null(),
        hkey_class: 0,
        dw_hot_key: 0,
        h_icon_or_monitor: 0,
        h_process: 0,
    };
    let ok = unsafe { ShellExecuteExW(&mut sei) };
    if ok == 0 {
        let err_code = unsafe { GetLastError() };
        if err_code == 1223 || err_code == 5 {
            return Err("安装程序启动已被取消或拒绝提权，当前应用保持运行。".into());
        }
        return Err(format!("通过系统 ShellExecuteExW 启动安装程序失败（Win32 错误码 {err_code}）。"));
    }
    if sei.h_process == 0 {
        return Err("安装程序未返回有效进程句柄（h_process == 0）。".into());
    }
    let mut exit_code: u32 = 0;
    let mut wait_res: u32 = 0;
    if wait_ms > 0 {
        unsafe {
            wait_res = WaitForSingleObject(sei.h_process, wait_ms);
            if wait_res == 0 {
                GetExitCodeProcess(sei.h_process, &mut exit_code);
            }
        }
    }
    unsafe {
        CloseHandle(sei.h_process);
    }
    if wait_ms > 0 && wait_res != 0 {
        // WAIT_TIMEOUT (258) or WAIT_FAILED: installer is STILL RUNNING — must NOT relaunch and lock .exe!
        return Err("INSTALL_STILL_RUNNING".into());
    }
    Ok(exit_code)
}

#[cfg(target_os = "windows")]
fn windows_shell_execute(file: &Path, params: Option<&str>) -> Result<(), String> {
    const SEE_MASK_FLAG_NO_UI: u32 = 0x0000_0400;
    let op_w = to_wide_null("open");
    let file_w = to_wide_null_os(file.as_os_str());
    let params_w = params.map(to_wide_null);
    let dir_w = file.parent().map(|p| to_wide_null_os(p.as_os_str()));
    let mut sei = ShellExecuteInfoW {
        cb_size: std::mem::size_of::<ShellExecuteInfoW>() as u32,
        f_mask: SEE_MASK_FLAG_NO_UI,
        hwnd: 0,
        lp_verb: op_w.as_ptr(),
        lp_file: file_w.as_ptr(),
        lp_parameters: params_w.as_ref().map_or(std::ptr::null(), |v| v.as_ptr()),
        lp_directory: dir_w.as_ref().map_or(std::ptr::null(), |v| v.as_ptr()),
        n_show: 1,
        h_inst_app: 0,
        lp_id_list: std::ptr::null_mut(),
        lp_class: std::ptr::null(),
        hkey_class: 0,
        dw_hot_key: 0,
        h_icon_or_monitor: 0,
        h_process: 0,
    };
    let ok = unsafe { ShellExecuteExW(&mut sei) };
    if ok == 0 {
        let err_code = unsafe { GetLastError() };
        return Err(format!("ShellExecuteExW 失败（Win32 错误码 {err_code}）。"));
    }
    Ok(())
}

#[cfg(target_os = "windows")]
fn wait_for_pid_exit(pid: u32, timeout_ms: u32) -> bool {
    const SYNCHRONIZE: u32 = 0x0010_0000;
    if pid == 0 {
        return true;
    }
    let h = unsafe { OpenProcess(SYNCHRONIZE, 0, pid) };
    if h != 0 {
        let rc = unsafe {
            let r = WaitForSingleObject(h, timeout_ms);
            CloseHandle(h);
            r
        };
        return rc == 0;
    }
    true
}

#[derive(Debug, PartialEq, Eq)]
struct HandoffArgs {
    parent_pid: u32,
    installer: PathBuf,
    sha256: String,
    flavor: String,
    relaunch: PathBuf,
    silent: bool,
}

fn parse_update_handoff_args(args: &[String]) -> Option<HandoffArgs> {
    if !args.iter().any(|a| a == "--update-handoff") {
        return None;
    }
    let mut parent_pid: u32 = 0;
    let mut installer = String::new();
    let mut sha256 = String::new();
    let mut flavor = String::new();
    let mut relaunch = String::new();
    let mut silent = false;
    let mut i = 1usize;
    while i < args.len() {
        match args[i].as_str() {
            "--parent-pid" if i + 1 < args.len() => {
                parent_pid = args[i + 1].parse::<u32>().unwrap_or(0);
                i += 2;
            }
            "--installer" if i + 1 < args.len() => {
                installer = args[i + 1].clone();
                i += 2;
            }
            "--sha256" if i + 1 < args.len() => {
                sha256 = args[i + 1].trim().to_ascii_lowercase();
                i += 2;
            }
            "--flavor" if i + 1 < args.len() => {
                flavor = args[i + 1].trim().to_ascii_lowercase();
                i += 2;
            }
            "--relaunch" if i + 1 < args.len() => {
                relaunch = args[i + 1].clone();
                i += 2;
            }
            "--silent" => {
                silent = true;
                i += 1;
            }
            _ => i += 1,
        }
    }
    if installer.is_empty() || sha256.len() != 64 || relaunch.is_empty() {
        return None;
    }
    Some(HandoffArgs {
        parent_pid,
        installer: PathBuf::from(installer),
        sha256,
        flavor,
        relaunch: PathBuf::from(relaunch),
        silent,
    })
}

#[derive(Debug, PartialEq, Eq)]
enum HandoffRelaunchAction {
    RelaunchUpgraded,
    RollbackPrevious,
    None,
}

fn decide_handoff_relaunch(
    install_result: Result<u32, String>,
    ext: &str,
    relaunch_exists: bool,
) -> HandoffRelaunchAction {
    if !relaunch_exists {
        return HandoffRelaunchAction::None;
    }
    match install_result {
        Ok(0) => HandoffRelaunchAction::RelaunchUpgraded,
        Ok(3010) if ext.eq_ignore_ascii_case("msi") => HandoffRelaunchAction::RelaunchUpgraded,
        Err(ref msg) if msg == "INSTALL_STILL_RUNNING" => HandoffRelaunchAction::None,
        _ => HandoffRelaunchAction::RollbackPrevious,
    }
}

fn verify_handoff_installer_file(
    installer: &Path,
    expected_sha: &str,
    flavor: &str,
) -> Result<(PathBuf, String), String> {
    let (_, canon_inst) = validate_private_update_file(&installer.to_string_lossy())?;
    let ext = canon_inst
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    if !platform_flavor_ext_allowed(flavor, &ext) {
        return Err(format!("不允许的安装包类型：flavor={flavor}, ext={ext}"));
    }
    let actual_sha = sha256_file_hex(&canon_inst)?;
    if actual_sha != expected_sha {
        return Err("升级接力前 SHA-256 复验失败，已中止安装并回退原程序".into());
    }
    Ok((canon_inst, ext))
}

/// Pure-Rust zero-script self-upgrade handoff mode invoked from `main.rs` BEFORE Tauri/WebView2 starts.
/// Waits for the old desktop PID to release all file locks, re-verifies SHA-256 inside `~/.dual-ai/updates`,
/// runs the verified NSIS/MSI installer, and automatically relaunches the upgraded desktop app.
pub fn try_run_update_handoff() -> bool {
    let args: Vec<String> = std::env::args().collect();
    let Some(h) = parse_update_handoff_args(&args) else {
        return false;
    };
    #[cfg(target_os = "windows")]
    {
        if !wait_for_pid_exit(h.parent_pid, 15_000) {
            return true;
        }
        // Brief settle so Windows releases any remaining WebView2/exe handles
        thread::sleep(Duration::from_millis(350));

        let wait_limit_ms: u32 = if h.silent { 240_000 } else { 0xFFFF_FFFF };
        let mut ext_used = String::new();
        let install_result: Result<u32, String> =
            match verify_handoff_installer_file(&h.installer, &h.sha256, &h.flavor) {
                Ok((canon_inst, ext)) => {
                    ext_used = ext.clone();
                    let launch_target = strip_windows_verbatim_prefix(&canon_inst);
                    if ext == "msi" {
                        let msiexec = windows_system32_dir().join("msiexec.exe");
                        let params = format!("/i \"{}\" /passive /norestart", launch_target.display());
                        windows_shell_execute_wait(&msiexec, Some(&params), wait_limit_ms)
                    } else {
                        let params = if h.silent { Some("/S") } else { None };
                        windows_shell_execute_wait(&launch_target, params, wait_limit_ms)
                    }
                }
                Err(err) => Err(err),
            };

        // Always relaunch desktop app cleanly according to state machine outcome.
        match decide_handoff_relaunch(install_result, &ext_used, h.relaunch.is_file()) {
            HandoffRelaunchAction::RelaunchUpgraded => {
                let _ = Command::new(&h.relaunch).arg("--just-updated").spawn();
            }
            HandoffRelaunchAction::RollbackPrevious => {
                let _ = Command::new(&h.relaunch).spawn();
            }
            HandoffRelaunchAction::None => {}
        }
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = h;
    }
    true
}

fn detect_desktop_flavor() -> &'static str {
    #[cfg(target_os = "windows")]
    {
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                if dir.join("uninstall.exe").is_file() {
                    return "nsis";
                }
                let low = dir.to_string_lossy().to_ascii_lowercase();
                if low.contains("\\program files\\") || low.contains("\\program files (x86)\\") {
                    return "msi";
                }
            }
        }
        return "portable";
    }
    #[cfg(target_os = "macos")]
    {
        return "dmg";
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        if std::env::var_os("APPIMAGE").is_some() {
            return "appimage";
        }
        return "deb";
    }
}

fn private_updates_dir() -> PathBuf {
    dual_ai_home().join("updates")
}

#[cfg(target_os = "windows")]
#[link(name = "kernel32")]
extern "system" {
    fn GetLocalTime(lp_system_time: *mut WinSystemTime);
    fn GetSystemDirectoryW(lp_buffer: *mut u16, u_size: u32) -> u32;
    fn GetLastError() -> u32;
    fn CloseHandle(h_object: isize) -> i32;
    fn OpenProcess(dw_desired_access: u32, b_inherit_handle: i32, dw_process_id: u32) -> isize;
    fn WaitForSingleObject(h_handle: isize, dw_milliseconds: u32) -> u32;
    fn GetExitCodeProcess(h_process: isize, lp_exit_code: *mut u32) -> i32;
}

#[cfg(target_os = "windows")]
fn windows_system32_dir() -> PathBuf {
    use std::os::windows::ffi::OsStringExt;
    let mut buf = vec![0u16; 260];
    let len = unsafe { GetSystemDirectoryW(buf.as_mut_ptr(), buf.len() as u32) } as usize;
    if len > 0 && len < buf.len() {
        return PathBuf::from(std::ffi::OsString::from_wide(&buf[..len]));
    }
    PathBuf::from(r"C:\Windows\System32")
}

#[cfg(target_os = "windows")]
fn is_windows_reparse_point(meta: &fs::Metadata) -> bool {
    use std::os::windows::fs::MetadataExt;
    const FILE_ATTRIBUTE_REPARSE_POINT: u32 = 0x0400;
    (meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT) != 0
}

#[cfg(target_os = "windows")]
fn local_today_ymd() -> String {
    let mut st = WinSystemTime {
        w_year: 0,
        w_month: 0,
        w_day_of_week: 0,
        w_day: 0,
        w_hour: 0,
        w_minute: 0,
        w_second: 0,
        w_milliseconds: 0,
    };
    unsafe {
        GetLocalTime(&mut st);
    }
    format!("{:04}-{:02}-{:02}", st.w_year, st.w_month, st.w_day)
}

#[cfg(not(target_os = "windows"))]
fn local_today_ymd() -> String {
    use std::sync::OnceLock;
    static CACHE: OnceLock<Mutex<Option<(Instant, String)>>> = OnceLock::new();
    let lock = CACHE.get_or_init(|| Mutex::new(None));
    if let Ok(guard) = lock.lock() {
        if let Some((ts, ref cached)) = *guard {
            if ts.elapsed() < Duration::from_secs(30) && !cached.is_empty() {
                return cached.clone();
            }
        }
    }
    if let Ok(out) = Command::new("date").arg("+%Y-%m-%d").output() {
        if out.status.success() {
            let s = String::from_utf8_lossy(&out.stdout).trim().to_string();
            if s.len() == 10 {
                if let Ok(mut guard) = lock.lock() {
                    *guard = Some((Instant::now(), s.clone()));
                }
                return s;
            }
        }
    }
    String::new()
}

fn kill_child_tree(child: &mut std::process::Child) {
    #[cfg(target_os = "windows")]
    {
        let pid = child.id().to_string();
        let mut tk = Command::new("taskkill");
        tk.args(["/F", "/T", "/PID", &pid])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW);
        let _ = tk.status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

fn cli_timeout_for_args(args: &[&str]) -> Duration {
    let first = args.first().copied().unwrap_or("");
    let second = args.get(1).copied().unwrap_or("");
    if (first == "upgrade" || first == "update") && second == "--download-desktop" {
        Duration::from_secs(300)
    } else if matches!(
        first,
        "auto" | "consult" | "debate" | "swarm" | "goal" | "upgrade" | "build" | "debug" | "review" | "verify" | "research" | "architecture"
    ) || (first == "update" && second == "--apply")
        || matches!(second, "sync" | "discover" | "test" | "import-history")
    {
        Duration::from_secs(180)
    } else if first == "status" {
        Duration::from_secs(60)
    } else {
        Duration::from_secs(35)
    }
}

fn read_pipe_bounded<R: Read>(mut reader: R, cap: usize) -> Vec<u8> {
    let mut buf = Vec::new();
    let mut chunk = [0u8; 4096];
    loop {
        match reader.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => {
                if buf.len() < cap {
                    let take = n.min(cap - buf.len());
                    buf.extend_from_slice(&chunk[..take]);
                }
            }
            Err(_) => break,
        }
    }
    buf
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

fn active_runs_file() -> PathBuf {
    dual_ai_home().join("events").join("active_runs.json")
}

fn history_dir() -> PathBuf {
    dual_ai_home().join("history")
}

fn now_unix_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn read_json_with_retry(path: &Path) -> Option<Value> {
    if !path.is_file() {
        return None;
    }
    for attempt in 0..4 {
        if let Ok(text) = fs::read_to_string(path) {
            if let Ok(val) = serde_json::from_str::<Value>(&text) {
                return Some(val);
            }
        }
        if attempt < 3 {
            thread::sleep(Duration::from_millis(15 * (attempt as u64 + 1)));
        }
    }
    None
}

fn safe_run_id(raw: &str) -> String {
    raw.chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
        .take(80)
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
    let v = read_json_with_retry(&current_run_file())?;
    let run_id = v.get("run_id").and_then(|x| x.as_str())?.trim().to_string();
    if run_id.is_empty() {
        return None;
    }
    let gen = v.get("generation").and_then(|x| x.as_u64()).unwrap_or(0);
    Some((gen, run_id))
}

struct ActiveRunsState {
    revision: u64,
    focused_run_id: String,
    runs: Vec<Value>,
}

fn read_active_runs_state() -> Option<ActiveRunsState> {
    let path = active_runs_file();
    if !path.is_file() {
        return None;
    }
    let v = read_json_with_retry(&path)?;
    let rev = v.get("revision").and_then(|x| x.as_u64()).unwrap_or(0);
    let raw_focused = v
        .get("focused_run_id")
        .and_then(|x| x.as_str())
        .map(safe_run_id)
        .unwrap_or_default();
    let now = now_unix_secs();
    let mut runs: Vec<Value> = Vec::new();
    let mut running_ids: Vec<String> = Vec::new();

    if let Some(arr) = v.get("runs").and_then(|x| x.as_array()) {
        for item in arr {
            let Some(obj) = item.as_object() else {
                continue;
            };
            let rid = obj
                .get("run_id")
                .and_then(|x| x.as_str())
                .map(safe_run_id)
                .unwrap_or_default();
            if rid.is_empty() {
                continue;
            }
            let mut entry = obj.clone();
            entry.insert("run_id".into(), Value::String(rid.clone()));
            let mut status = entry
                .get("status")
                .and_then(|x| x.as_str())
                .unwrap_or("running")
                .to_string();
            let src = entry.get("source").and_then(|x| x.as_str()).unwrap_or("");
            let stale_sec = if src == "dual" || src == "chat" { 600.0 } else { 300.0 };
            let last_ev_ts = entry
                .get("last_event_at")
                .and_then(|x| x.as_f64())
                .or_else(|| entry.get("started_at").and_then(|x| x.as_f64()))
                .unwrap_or(0.0);
            let mut ended_ts = entry
                .get("ended_at")
                .and_then(|x| x.as_f64())
                .unwrap_or(last_ev_ts);
            let resume_deadline = entry
                .get("resume_deadline_ts")
                .and_then(|x| x.as_f64())
                .unwrap_or(0.0);
            if status == "running" && resume_deadline > 0.0 && now > resume_deadline {
                status = "completed".to_string();
                ended_ts = resume_deadline;
                entry.insert("status".into(), Value::String(status.clone()));
                entry.insert("ended_at".into(), json!(resume_deadline));
            } else if status == "running" && last_ev_ts > 0.0 && (now - last_ev_ts) > stale_sec {
                let stale_at = last_ev_ts + stale_sec;
                status = "completed".to_string();
                ended_ts = stale_at;
                entry.insert("status".into(), Value::String(status.clone()));
                entry.insert("stale_at".into(), json!(stale_at));
                entry.insert("ended_at".into(), json!(stale_at));
                entry.insert("stale_closed".into(), json!(true));
            }
            if status != "running" && ended_ts > 0.0 && (now - ended_ts) > 120.0 {
                continue;
            }
            if status == "running" {
                running_ids.push(rid);
            }
            runs.push(Value::Object(entry));
        }
    }

    let focused_run_id = if !running_ids.is_empty() && !running_ids.contains(&raw_focused) {
        running_ids[0].clone()
    } else if raw_focused.is_empty() {
        runs.first()
            .and_then(|r| r.get("run_id").and_then(|x| x.as_str()))
            .unwrap_or("")
            .to_string()
    } else {
        raw_focused
    };

    Some(ActiveRunsState {
        revision: rev,
        focused_run_id,
        runs,
    })
}

fn read_active_run_events() -> (u64, String, Vec<Value>) {
    if let Some(ar) = read_active_runs_state() {
        let safe_id = safe_run_id(&ar.focused_run_id);
        if !safe_id.is_empty() {
            let hist = history_dir().join(format!("{safe_id}.jsonl"));
            if hist.is_file() {
                let evs = read_jsonl_file(&hist, None);
                return (ar.revision, safe_id, evs);
            }
        }
    }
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
    let mut files: Vec<(SystemTime, PathBuf)> = entries
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().and_then(|s| s.to_str()) == Some("jsonl"))
        .map(|p| {
            let mtime = fs::metadata(&p)
                .and_then(|m| m.modified())
                .unwrap_or(UNIX_EPOCH);
            (mtime, p)
        })
        .collect();
    files.sort_by(|a, b| b.0.cmp(&a.0));
    files.truncate(limit);

    // Hoist current pointer & concurrent active runs ONCE outside loop
    let cur_ptr_id = read_current_pointer().map(|(_, id)| id).unwrap_or_default();
    let mut active_running_ids: HashSet<String> = HashSet::new();
    if let Some(ar) = read_active_runs_state() {
        for r in &ar.runs {
            if r.get("status").and_then(|v| v.as_str()) == Some("running") {
                if let Some(id) = r.get("run_id").and_then(|v| v.as_str()) {
                    active_running_ids.insert(id.to_string());
                }
            }
        }
    }
    let now_sec = now_unix_secs();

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
        let last_ts = last
            .get("ts")
            .and_then(|v| v.as_f64())
            .or_else(|| first.get("ts").and_then(|v| v.as_f64()))
            .unwrap_or(0.0);
        let is_known_running = active_running_ids.contains(&run_id);
        let is_stale_orphan = last_type != "run.completed"
            && last_type != "run.error"
            && ((!active_running_ids.is_empty() && !is_known_running)
                || (active_running_ids.is_empty() && !cur_ptr_id.is_empty() && run_id != cur_ptr_id)
                || (last_ts > 0.0 && (now_sec - last_ts) > 600.0));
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
        let workspace_str = payload.and_then(|p| p.get("workspace")).and_then(|v| v.as_str()).unwrap_or("");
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
            "workspace": workspace_str,
            "brief": payload.and_then(|p| p.get("brief")).and_then(|v| v.as_str()).unwrap_or("").chars().take(120).collect::<String>(),
            "status": status,
            "event_count": count,
            "reroutes": reroutes,
        }));
    }
    out
}

fn window_state_file() -> PathBuf {
    dual_ai_home().join("window_state.json")
}

fn load_window_persist_state() -> WindowPersistState {
    let p = window_state_file();
    if let Ok(txt) = fs::read_to_string(&p) {
        if let Ok(st) = serde_json::from_str::<WindowPersistState>(&txt) {
            return st;
        }
    }
    WindowPersistState {
        schema_version: 1,
        expanded: None,
        capsule: None,
    }
}

fn save_window_persist_state(st: &WindowPersistState) {
    let p = window_state_file();
    if let Some(parent) = p.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(txt) = serde_json::to_string_pretty(st) {
        let tmp = p.with_file_name(format!(".window_state.{}.tmp", std::process::id()));
        if fs::write(&tmp, txt).is_ok() {
            if fs::rename(&tmp, &p).is_err() {
                let _ = fs::write(&p, fs::read(&tmp).unwrap_or_default());
                let _ = fs::remove_file(&tmp);
            }
        }
    }
}

fn clamp_position_in_work_area(
    wa_x: i32,
    wa_y: i32,
    wa_w: i32,
    wa_h: i32,
    win_w: i32,
    win_h: i32,
    rel_x: i32,
    rel_y: i32,
) -> (i32, i32) {
    let max_rx = (wa_w - win_w).max(0);
    let max_ry = (wa_h - win_h).max(0);
    let clamped_rx = rel_x.clamp(0, max_rx);
    let clamped_ry = rel_y.clamp(0, max_ry);
    (wa_x + clamped_rx, wa_y + clamped_ry)
}

fn find_monitor_by_name_or_fallback(window: &WebviewWindow, name: &str) -> Option<tauri::Monitor> {
    if !name.is_empty() {
        if let Ok(list) = window.available_monitors() {
            if let Some(m) = list.into_iter().find(|m| m.name().map(|s| s.as_str()) == Some(name)) {
                return Some(m);
            }
        }
    }
    current_or_primary_monitor(window)
}

fn schedule_window_state_flush(snapshot: WindowPersistState) {
    use std::sync::OnceLock;
    static PENDING_STATE: OnceLock<Arc<Mutex<Option<(Instant, WindowPersistState)>>>> = OnceLock::new();
    let slot = PENDING_STATE
        .get_or_init(|| {
            let shared: Arc<Mutex<Option<(Instant, WindowPersistState)>>> = Arc::new(Mutex::new(None));
            let worker_ref = Arc::clone(&shared);
            thread::spawn(move || loop {
                thread::sleep(Duration::from_millis(200));
                let ready = {
                    let Ok(mut g) = worker_ref.lock() else {
                        continue;
                    };
                    if let Some((ts, _)) = g.as_ref() {
                        if ts.elapsed() >= Duration::from_millis(360) {
                            g.take().map(|(_, st)| st)
                        } else {
                            None
                        }
                    } else {
                        None
                    }
                };
                if let Some(st) = ready {
                    save_window_persist_state(&st);
                }
            });
            shared
        })
        .clone();
    if let Ok(mut g) = slot.lock() {
        *g = Some((Instant::now(), snapshot));
    };
}

fn capture_current_window_geometry(window: &WebviewWindow, state: &Arc<AppState>) {
    if state.transitioning.load(Ordering::SeqCst) {
        return;
    }
    if window.is_minimized().unwrap_or(false) || !window.is_visible().unwrap_or(false) {
        return;
    }
    let Ok(pos) = window.outer_position() else {
        return;
    };
    // Win32 parks minimized/offscreen windows at (-32000, -32000) — never overwrite user's saved coordinates!
    if pos.x <= -25000 || pos.y <= -25000 {
        return;
    }
    let Ok(size) = window.outer_size() else {
        return;
    };
    let Some(mon) = current_or_primary_monitor(window) else {
        return;
    };
    let scale = mon.scale_factor();
    let min_exp_w = (400.0 * scale).round().max(360.0) as u32;
    let min_exp_h = (360.0 * scale).round().max(300.0) as u32;
    let wa = mon.work_area();
    let mon_name = mon.name().cloned().unwrap_or_default();
    let rel_x = pos.x - wa.position.x;
    let rel_y = pos.y - wa.position.y;
    let is_collapsed = state.collapsed.load(Ordering::SeqCst);

    let snapshot = {
        let Ok(mut guard) = state.window_state.lock() else {
            return;
        };
        guard.schema_version = 1;
        if is_collapsed {
            guard.capsule = Some(SavedCapsulePos {
                monitor: mon_name,
                rel_x,
                rel_y,
            });
        } else if size.width >= min_exp_w && size.height >= min_exp_h {
            guard.expanded = Some(SavedExpandedRect {
                monitor: mon_name,
                rel_x,
                rel_y,
                width: size.width,
                height: size.height,
            });
        } else {
            return;
        }
        guard.clone()
    };
    schedule_window_state_flush(snapshot);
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
        let min_pw = (220.0 * scale).round() as i32;
        let min_ph = (56.0 * scale).round() as i32;
        let pw = ((PILL_W_LOGICAL * scale).round() as i32).min((wa_w - margin * 2).max(min_pw)).max(1);
        let ph = ((PILL_H_LOGICAL * scale).round() as i32).min((wa_h - margin * 2).max(min_ph)).max(1);
        (pw, ph, wa_x + wa_w - pw - margin, wa_y + wa_h - ph - margin)
    } else {
        let min_fw = (420.0 * scale).round() as i32;
        let min_fh = (360.0 * scale).round() as i32;
        let fw = ((FULL_W_LOGICAL * scale).round() as i32).min((wa_w - margin * 2).max(min_fw)).max(1);
        let fh = ((FULL_H_LOGICAL * scale).round() as i32).min((wa_h - margin * 2).max(min_fh)).max(1);
        (fw, fh, wa_x + (wa_w - fw) / 2, wa_y + (wa_h - fh) / 2)
    };

    // Move to target monitor FIRST so Windows applies target DPI before resizing, then re-center cleanly.
    let _ = window.set_position(PhysicalPosition::new(x, y));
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

fn apply_expand(app: &AppHandle, focus: bool, force_reposition: bool) {
    if let Some(win) = app.get_webview_window("main") {
        let state = app.state::<Arc<AppState>>();
        let was_collapsed = state.collapsed.load(Ordering::SeqCst);
        let was_visible = win.is_visible().unwrap_or(false);
        let pinned = state.pinned.load(Ordering::SeqCst);
        if was_collapsed {
            capture_current_window_geometry(&win, &state);
        }
        state.transitioning.store(true, Ordering::SeqCst);
        let _ = win.set_min_size(Some(LogicalSize::new(420.0, 380.0)));
        let _ = win.set_resizable(true);
        let _ = win.set_shadow(true);
        if force_reposition {
            if let Some(mon) = current_or_primary_monitor(&win) {
                position_on_monitor(&win, &mon, false);
            }
        } else if was_collapsed || !was_visible {
            let saved = state.window_state.lock().ok().and_then(|g| g.expanded.clone());
            if let Some(rect) = saved {
                if let Some(mon) = find_monitor_by_name_or_fallback(&win, &rect.monitor) {
                    let scale = mon.scale_factor();
                    let wa = mon.work_area();
                    let min_fw = (420.0 * scale).round() as i32;
                    let min_fh = (360.0 * scale).round() as i32;
                    let w = (rect.width as i32).clamp(min_fw, wa.size.width as i32).max(1);
                    let h = (rect.height as i32).clamp(min_fh, wa.size.height as i32).max(1);
                    let (x, y) = clamp_position_in_work_area(
                        wa.position.x,
                        wa.position.y,
                        wa.size.width as i32,
                        wa.size.height as i32,
                        w,
                        h,
                        rect.rel_x,
                        rect.rel_y,
                    );
                    let _ = win.set_position(PhysicalPosition::new(x, y));
                    let _ = win.set_size(PhysicalSize::new(w as u32, h as u32));
                    let _ = win.set_position(PhysicalPosition::new(x, y));
                }
            } else if let Some(mon) = current_or_primary_monitor(&win) {
                position_on_monitor(&win, &mon, false);
            }
        }
        let _ = win.show();
        let _ = win.set_always_on_top(pinned);
        if focus {
            let _ = win.set_focus();
        }
        state.collapsed.store(false, Ordering::SeqCst);
        state.transitioning.store(false, Ordering::SeqCst);
        let _ = app.emit("dual-ai-ui-state", json!({ "collapsed": false, "pinned": pinned }));
    }
}

fn apply_collapse(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let state = app.state::<Arc<AppState>>();
        let was_collapsed = state.collapsed.load(Ordering::SeqCst);
        if !was_collapsed {
            capture_current_window_geometry(&win, &state);
        }
        state.transitioning.store(true, Ordering::SeqCst);
        let _ = win.set_shadow(false);
        let _ = win.set_min_size(Some(LogicalSize::new(220.0, 56.0)));
        let saved = state.window_state.lock().ok().and_then(|g| g.capsule.clone());
        if let Some(pos) = saved {
            if let Some(mon) = find_monitor_by_name_or_fallback(&win, &pos.monitor) {
                let scale = mon.scale_factor();
                let wa = mon.work_area();
                let pw = (PILL_W_LOGICAL * scale).round() as i32;
                let ph = (PILL_H_LOGICAL * scale).round() as i32;
                let (x, y) = clamp_position_in_work_area(
                    wa.position.x,
                    wa.position.y,
                    wa.size.width as i32,
                    wa.size.height as i32,
                    pw,
                    ph,
                    pos.rel_x,
                    pos.rel_y,
                );
                let _ = win.set_position(PhysicalPosition::new(x, y));
                let _ = win.set_size(PhysicalSize::new(pw.max(1) as u32, ph.max(1) as u32));
                let _ = win.set_position(PhysicalPosition::new(x, y));
            }
        } else if let Some(mon) = current_or_primary_monitor(&win) {
            position_on_monitor(&win, &mon, true);
        }
        let _ = win.set_resizable(false);
        let _ = win.show();
        let _ = win.set_always_on_top(true);
        state.collapsed.store(true, Ordering::SeqCst);
        state.transitioning.store(false, Ordering::SeqCst);
        let pinned = state.pinned.load(Ordering::SeqCst);
        let _ = app.emit("dual-ai-ui-state", json!({ "collapsed": true, "pinned": pinned }));
    }
}

struct CliOutput {
    code: i32,
    stdout: String,
    stderr: String,
}

fn collect_cli_launch_candidates(args: &[&str]) -> Vec<(String, Vec<String>)> {
    let mut out: Vec<(String, Vec<String>)> = Vec::new();
    let direct_args: Vec<String> = args.iter().map(|s| (*s).to_string()).collect();
    let py_mod_args = |prefix: &[&str]| -> Vec<String> {
        prefix
            .iter()
            .chain(["-B", "-X", "utf8", "-m", "dual_ai"].iter())
            .chain(args.iter())
            .map(|s| (*s).to_string())
            .collect()
    };

    let dai_bin = dual_ai_home().join("bin");
    #[cfg(target_os = "windows")]
    {
        let stable_cmd = dai_bin.join("dual-ai.cmd");
        if stable_cmd.is_file() {
            out.push((stable_cmd.to_string_lossy().to_string(), direct_args.clone()));
        }
    }
    #[cfg(not(target_os = "windows"))]
    {
        let stable_sh = dai_bin.join("dual-ai");
        if stable_sh.is_file() {
            out.push((stable_sh.to_string_lossy().to_string(), direct_args.clone()));
        }
    }

    out.push(("dual-ai".to_string(), direct_args.clone()));
    #[cfg(target_os = "windows")]
    {
        out.push(("py".to_string(), py_mod_args(&["-3"])));
        if let Ok(local_app) = std::env::var("LOCALAPPDATA") {
            let py_root = PathBuf::from(local_app).join("Programs").join("Python");
            if let Ok(entries) = fs::read_dir(&py_root) {
                let mut py_dirs: Vec<PathBuf> = entries
                    .flatten()
                    .map(|e| e.path())
                    .filter(|p| {
                        p.file_name()
                            .and_then(|n| n.to_str())
                            .map(|s| s.starts_with("Python3"))
                            .unwrap_or(false)
                    })
                    .collect();
                py_dirs.sort();
                py_dirs.reverse();
                for dir in py_dirs {
                    let script_exe = dir.join("Scripts").join("dual-ai.exe");
                    if script_exe.is_file() {
                        out.push((script_exe.to_string_lossy().to_string(), direct_args.clone()));
                    }
                    let py_exe = dir.join("python.exe");
                    if py_exe.is_file() {
                        out.push((py_exe.to_string_lossy().to_string(), py_mod_args(&[])));
                    }
                }
            }
        }
    }
    #[cfg(not(target_os = "windows"))]
    {
        let home = dirs::home_dir().unwrap_or_else(|| PathBuf::from("."));
        for cand_bin in [
            home.join(".local").join("bin").join("dual-ai"),
            PathBuf::from("/opt/homebrew/bin/dual-ai"),
            PathBuf::from("/usr/local/bin/dual-ai"),
        ] {
            if cand_bin.is_file() {
                out.push((cand_bin.to_string_lossy().to_string(), direct_args.clone()));
            }
        }
        for cand_py in [
            PathBuf::from("/opt/homebrew/bin/python3"),
            PathBuf::from("/usr/local/bin/python3"),
        ] {
            if cand_py.is_file() {
                out.push((cand_py.to_string_lossy().to_string(), py_mod_args(&[])));
            }
        }
    }
    out.push(("python".to_string(), py_mod_args(&[])));
    out.push(("python3".to_string(), py_mod_args(&[])));
    out
}

fn build_gui_augmented_path() -> Option<String> {
    let cur = std::env::var("PATH").unwrap_or_default();
    let sep = if cfg!(target_os = "windows") { ";" } else { ":" };
    let mut extras: Vec<PathBuf> = Vec::new();
    let home = dirs::home_dir().unwrap_or_else(|| PathBuf::from("."));
    extras.push(dual_ai_home().join("bin"));
    extras.push(home.join(".local").join("bin"));
    #[cfg(target_os = "windows")]
    {
        if let Ok(appdata) = std::env::var("APPDATA") {
            extras.push(PathBuf::from(appdata).join("npm"));
        }
        if let Ok(local_app) = std::env::var("LOCALAPPDATA") {
            let la = PathBuf::from(local_app);
            extras.push(la.join("agy").join("bin"));
            let py_root = la.join("Programs").join("Python");
            if let Ok(entries) = fs::read_dir(&py_root) {
                for e in entries.flatten() {
                    let p = e.path();
                    extras.push(p.join("Scripts"));
                    extras.push(p);
                }
            }
        }
    }
    #[cfg(not(target_os = "windows"))]
    {
        extras.push(home.join(".npm-global").join("bin"));
        extras.push(home.join(".cargo").join("bin"));
        extras.push(PathBuf::from("/opt/homebrew/bin"));
        extras.push(PathBuf::from("/usr/local/bin"));
        extras.push(PathBuf::from("/Applications/Antigravity.app/Contents/Resources/app/bin"));
    }
    let mut parts: Vec<String> = if cur.is_empty() {
        Vec::new()
    } else {
        cur.split(sep).map(|s| s.to_string()).collect()
    };
    for ex in extras {
        if ex.is_dir() {
            let s = ex.to_string_lossy().to_string();
            if !parts.iter().any(|p| p.eq_ignore_ascii_case(&s)) {
                parts.push(s);
            }
        }
    }
    if parts.is_empty() {
        None
    } else {
        Some(parts.join(sep))
    }
}

fn run_dual_ai_cli_raw(args: &[&str], stdin_payload: Option<&str>) -> Result<CliOutput, String> {
    let candidates = collect_cli_launch_candidates(args);
    let aug_path = build_gui_augmented_path();
    let timeout = cli_timeout_for_args(args);
    let cap_bytes: usize = 4 * 1024 * 1024;

    let mut last_err = String::from("DUAL_AI_CLI_NOT_FOUND: 未找到 dual-ai 或 python 可执行程序");
    for (bin, full_args) in candidates {
        let mut cmd = Command::new(&bin);
        cmd.args(&full_args)
            .env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if let Some(ref p) = aug_path {
            cmd.env("PATH", p);
        }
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
                let out_handle = child
                    .stdout
                    .take()
                    .map(|s| thread::spawn(move || read_pipe_bounded(s, cap_bytes)));
                let err_handle = child
                    .stderr
                    .take()
                    .map(|s| thread::spawn(move || read_pipe_bounded(s, cap_bytes)));

                let deadline = Instant::now() + timeout;
                let mut exit_status = None;
                let mut timed_out = false;
                loop {
                    match child.try_wait() {
                        Ok(Some(st)) => {
                            exit_status = Some(st);
                            break;
                        }
                        Ok(None) => {
                            if Instant::now() >= deadline {
                                timed_out = true;
                                kill_child_tree(&mut child);
                                break;
                            }
                            thread::sleep(Duration::from_millis(25));
                        }
                        Err(e) => {
                            kill_child_tree(&mut child);
                            let _ = out_handle.map(|h| h.join());
                            let _ = err_handle.map(|h| h.join());
                            return Err(e.to_string());
                        }
                    }
                }
                let raw_stdout = out_handle
                    .and_then(|h| h.join().ok())
                    .unwrap_or_default();
                let raw_stderr = err_handle
                    .and_then(|h| h.join().ok())
                    .unwrap_or_default();
                if timed_out {
                    return Err(format!(
                        "dual-ai CLI 执行超时（>{}s），已安全中止进程树。",
                        timeout.as_secs()
                    ));
                }
                let code = exit_status.and_then(|s| s.code()).unwrap_or(-1);
                let stdout = String::from_utf8_lossy(&raw_stdout)
                    .trim_start_matches('\u{feff}')
                    .trim()
                    .to_string();
                let stderr = String::from_utf8_lossy(&raw_stderr)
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

fn gateway_state_file() -> PathBuf {
    dual_ai_home().join("gateway.state.json")
}

fn is_help_flag_or_abbrev(tok: &str) -> bool {
    let low = tok.to_ascii_lowercase();
    low == "-h" || (low.starts_with("--h") && "--help".starts_with(&low))
}

fn is_admin_rpc_eligible(args: &[&str]) -> bool {
    if args.is_empty()
        || args
            .iter()
            .any(|a| a.trim().is_empty() || is_help_flag_or_abbrev(a.trim()))
    {
        return false;
    }
    let first = args[0].trim().to_ascii_lowercase();
    match first.as_str() {
        "status" | "provider" | "models" | "usage" | "codex" | "antigravity" | "profile" | "key" => true,
        "gateway" => {
            matches!(
                args.get(1).map(|s| s.trim().to_ascii_lowercase()).as_deref(),
                Some("status" | "generate-token" | "get-token" | "install-hooks")
            ) && !args.iter().skip(2).any(|a| a.trim().starts_with("--port"))
        }
        "update" => {
            let mut has_check = false;
            let mut idx = 1usize;
            while idx < args.len() {
                let tok = args[idx].trim().to_ascii_lowercase();
                match tok.as_str() {
                    "--check" => {
                        has_check = true;
                        idx += 1;
                    }
                    "--force" | "--json" => {
                        idx += 1;
                    }
                    "--desktop-version" | "--desktop-flavor" => {
                        if idx + 1 >= args.len() || args[idx + 1].trim().starts_with('-') {
                            return false;
                        }
                        idx += 2;
                    }
                    _ => return false,
                }
            }
            has_check
        }
        "memory" => {
            if args.len() < 2 {
                return false;
            }
            let sub = args[1].trim().to_ascii_lowercase();
            let allowed_sub = matches!(
                sub.as_str(),
                "stats"
                    | "list"
                    | "inbox"
                    | "prefs"
                    | "promote"
                    | "retire"
                    | "purge"
                    | "apply_pref"
                    | "apply_pref_global"
                    | "pin_pref"
                    | "pin_pref_global"
                    | "mute_pref"
                    | "forget_pref"
                    | "record_override"
                    | "record_ignore"
            );
            if !allowed_sub {
                return false;
            }
            let mut idx = 2usize;
            let mut has_target = false;
            while idx < args.len() {
                let raw_tok = args[idx].trim();
                let low = raw_tok.to_ascii_lowercase();
                match low.as_str() {
                    "--contradict" | "--global" | "--json" => {
                        idx += 1;
                    }
                    "--status" | "--task-class" | "--model" | "--effort" | "--scope" => {
                        if idx + 1 >= args.len() || args[idx + 1].trim().starts_with('-') {
                            return false;
                        }
                        idx += 2;
                    }
                    _ if !raw_tok.starts_with('-') && !has_target => {
                        if matches!(low.as_str(), "verify-run" | "pause" | "resume") {
                            return false;
                        }
                        has_target = true;
                        idx += 1;
                    }
                    _ => return false,
                }
            }
            true
        }
        _ => false,
    }
}

fn parse_raw_http_response(raw: &[u8]) -> Option<(u16, Vec<u8>)> {
    let sep_pos = raw.windows(4).position(|w| w == b"\r\n\r\n")?;
    let head = std::str::from_utf8(&raw[..sep_pos]).ok()?;
    let mut lines = head.lines();
    let status_line = lines.next()?;
    let code = status_line.split_whitespace().nth(1)?.parse::<u16>().ok()?;
    let mut is_chunked = false;
    for ln in lines {
        if let Some((k, v)) = ln.split_once(':') {
            if k.trim().eq_ignore_ascii_case("transfer-encoding")
                && v.to_ascii_lowercase().contains("chunked")
            {
                is_chunked = true;
            }
        }
    }
    let body = &raw[sep_pos + 4..];
    if !is_chunked {
        return Some((code, body.to_vec()));
    }
    // Minimal RFC 7230 chunked decoder (requires terminating 0-size chunk)
    let mut decoded = Vec::new();
    let mut pos = 0usize;
    let mut saw_zero = false;
    while pos < body.len() {
        let rem = &body[pos..];
        let crlf = rem.windows(2).position(|w| w == b"\r\n")?;
        let size_hex = std::str::from_utf8(&rem[..crlf]).ok()?.split(';').next()?.trim();
        let sz = usize::from_str_radix(size_hex, 16).ok()?;
        pos += crlf + 2;
        if sz == 0 {
            saw_zero = true;
            break;
        }
        let end = pos.checked_add(sz)?;
        let next = end.checked_add(2)?;
        if next > body.len() || &body[end..next] != b"\r\n" {
            return None;
        }
        decoded.extend_from_slice(&body[pos..end]);
        pos = next;
    }
    if !saw_zero {
        return None;
    }
    Some((code, decoded))
}

/// Direct loopback-only Admin RPC client over raw TcpStream (100% bypasses HTTP_PROXY / Clash / VPN proxies).
/// Returns `None` when the gateway is not running or unreachable so callers seamlessly fall back to CLI.
fn try_gateway_admin_rpc(
    args: &[&str],
    stdin_payload: Option<&str>,
    allow_code_2: bool,
) -> Option<Result<Value, String>> {
    if !is_admin_rpc_eligible(args) {
        return None;
    }
    let st = read_json_with_retry(&gateway_state_file())?;
    let host = st.get("host").and_then(|v| v.as_str()).unwrap_or("127.0.0.1");
    if host != "127.0.0.1" && host != "localhost" {
        return None;
    }
    let port = st.get("port").and_then(|v| v.as_u64()).filter(|&p| p > 0 && p <= 65535)? as u16;
    let admin_token = st.get("admin_token").and_then(|v| v.as_str()).unwrap_or("").trim();
    if admin_token.is_empty() {
        return None;
    }

    let addr = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), port);
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(600)).ok()?;
    let timeout = cli_timeout_for_args(args);
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(5)));

    let req_json = json!({
        "args": args,
        "stdin": stdin_payload,
        "allow_code_2": allow_code_2,
    });
    let body_bytes = serde_json::to_vec(&req_json).ok()?;
    let req_head = format!(
        "POST /__dual_ai__/admin/rpc HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nX-DualAI-Admin-Token: {admin_token}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        body_bytes.len()
    );
    if stream.write_all(req_head.as_bytes()).is_err() || stream.write_all(&body_bytes).is_err() {
        return None;
    }
    let _ = stream.flush();

    let mut raw_resp = Vec::with_capacity(4096);
    if let Err(err) = stream.take(8 * 1024 * 1024).read_to_end(&mut raw_resp) {
        if err.kind() == std::io::ErrorKind::TimedOut || err.kind() == std::io::ErrorKind::WouldBlock {
            return Some(Err(format!(
                "Admin RPC 执行超时（>{}s），已中止等待以免重复执行。",
                timeout.as_secs()
            )));
        }
        return None;
    }
    if raw_resp.is_empty() {
        return None;
    }
    let (status_code, resp_body) = parse_raw_http_response(&raw_resp)?;
    // Stale gateway state file (403/404) -> transparently fall back to CLI
    if status_code == 403 || status_code == 404 {
        return None;
    }
    let env_val: Value = match serde_json::from_slice(&resp_body) {
        Ok(v) => v,
        Err(_) => return None,
    };
    if status_code == 200 && env_val.get("ok_rpc").and_then(|v| v.as_bool()).unwrap_or(false) {
        if let Some(data) = env_val.get("data") {
            return Some(Ok(data.clone()));
        }
    }
    if let Some(err_msg) = env_val.get("error").and_then(|v| v.as_str()) {
        if let Ok(inner) = serde_json::from_str::<Value>(err_msg) {
            if allow_code_2 && inner.get("requires_base_url_confirm").and_then(|b| b.as_bool()).unwrap_or(false) {
                return Some(Ok(inner));
            }
            if let Some(clean_e) = inner.get("error").and_then(|x| x.as_str()) {
                return Some(Err(clean_e.to_string()));
            }
        }
        return Some(Err(err_msg.to_string()));
    }
    None
}

fn run_dual_ai_cli_json(args: &[&str], stdin_payload: Option<&str>, allow_code_2: bool) -> Result<Value, String> {
    // Fast path: execute allowlisted commands in-process via privileged loopback Admin RPC (0 subprocesses!)
    if let Some(rpc_res) = try_gateway_admin_rpc(args, stdin_payload, allow_code_2) {
        return rpc_res;
    }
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
        let mut last_seq_by_run: HashMap<String, u64> = HashMap::new();
        let mut last_file_sig: HashMap<String, (u64, u128)> = HashMap::new();
        let mut last_ar_sig: (u64, String, Vec<(String, String, String)>) = (0, String::new(), Vec::new());
        let mut last_usage_sig: (u64, u128, String) = (0, 0, String::new());

        let build_ar_sig = |ar: &ActiveRunsState| -> (u64, String, Vec<(String, String, String)>) {
            let items = ar
                .runs
                .iter()
                .map(|r| {
                    (
                        r.get("run_id").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                        r.get("status").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                        r.get("dialog_title").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                    )
                })
                .collect();
            (ar.revision, ar.focused_run_id.clone(), items)
        };

        // Seed initial state so opening desktop doesn't re-emit historical events as live alerts
        if let Some(ar) = read_active_runs_state() {
            last_ar_sig = build_ar_sig(&ar);
            for r in &ar.runs {
                if let Some(rid) = r.get("run_id").and_then(|v| v.as_str()) {
                    let safe_id = safe_run_id(rid);
                    if !safe_id.is_empty() {
                        let evs = read_jsonl_file(&history_dir().join(format!("{safe_id}.jsonl")), None);
                        let max_seq = evs.iter().filter_map(|e| e.get("seq").and_then(|v| v.as_u64())).max().unwrap_or(0);
                        last_seq_by_run.insert(safe_id, max_seq);
                    }
                }
            }
        } else {
            let (_, init_id, init_evs) = read_active_run_events();
            if !init_id.is_empty() {
                let max_seq = init_evs.iter().filter_map(|e| e.get("seq").and_then(|v| v.as_u64())).max().unwrap_or(0);
                last_seq_by_run.insert(safe_run_id(&init_id), max_seq);
            }
        }
        let usage_compact_path = dual_ai_home().join("usage_compact.json");
        if let Ok(um) = fs::metadata(&usage_compact_path) {
            let um_ns = um.modified().ok().and_then(|m| m.duration_since(UNIX_EPOCH).ok()).map(|d| d.as_nanos()).unwrap_or(0);
            last_usage_sig = (um.len(), um_ns, local_today_ymd());
        }

        loop {
            thread::sleep(Duration::from_millis(120));

            // Watch usage_compact.json for instant bottom-bar Today Token updates from Antigravity/Codex watchers
            if let Ok(um) = fs::metadata(&usage_compact_path) {
                let um_ns = um.modified().ok().and_then(|m| m.duration_since(UNIX_EPOCH).ok()).map(|d| d.as_nanos()).unwrap_or(0);
                let u_sig = (um.len(), um_ns, local_today_ymd());
                if u_sig != last_usage_sig {
                    last_usage_sig = u_sig;
                    let _ = app.emit("dual-ai-usage", json!({ "updated": true }));
                }
            }

            let mut watch_ids: Vec<String> = Vec::new();
            if let Some(ar) = read_active_runs_state() {
                let cur_sig = build_ar_sig(&ar);
                if cur_sig != last_ar_sig {
                    last_ar_sig = cur_sig;
                    let _ = app.emit(
                        "dual-ai-active-runs",
                        json!({
                            "revision": ar.revision,
                            "focused_run_id": ar.focused_run_id,
                            "runs": ar.runs,
                        }),
                    );
                }
                for r in ar.runs.iter().take(10) {
                    if let Some(rid) = r.get("run_id").and_then(|v| v.as_str()) {
                        let sid = safe_run_id(rid);
                        if !sid.is_empty() && !watch_ids.contains(&sid) {
                            watch_ids.push(sid);
                        }
                    }
                }
            } else if let Some((_, ptr_id)) = read_current_pointer() {
                let sid = safe_run_id(&ptr_id);
                if !sid.is_empty() {
                    watch_ids.push(sid);
                }
            } else {
                // Transient lock or no runs yet; preserve previous cursors (never reset to gen=0!)
                continue;
            }

            // Prune stale run cursors to avoid unbounded HashMap growth
            let watch_set: HashSet<&String> = watch_ids.iter().collect();
            last_seq_by_run.retain(|k, _| watch_set.contains(k));
            last_file_sig.retain(|k, _| watch_set.contains(k));

            for rid in &watch_ids {
                let hist = history_dir().join(format!("{rid}.jsonl"));
                let Ok(meta) = fs::metadata(&hist) else {
                    continue;
                };
                if !meta.is_file() {
                    continue;
                }
                let mtime_ns = meta
                    .modified()
                    .ok()
                    .and_then(|m| m.duration_since(UNIX_EPOCH).ok())
                    .map(|d| d.as_nanos())
                    .unwrap_or(0);
                let sig = (meta.len(), mtime_ns);
                if last_file_sig.get(rid) == Some(&sig) {
                    continue;
                }
                last_file_sig.insert(rid.clone(), sig);
                let evs = read_jsonl_file(&hist, None);
                if evs.is_empty() {
                    continue;
                }
                let prev_seq = *last_seq_by_run.get(rid).unwrap_or(&0);
                let mut max_seen = prev_seq;
                for ev in &evs {
                    let seq = ev.get("seq").and_then(|v| v.as_u64()).unwrap_or(0);
                    if seq <= prev_seq {
                        continue;
                    }
                    // Keep user in flow: when collapsed in Dynamic Island capsule, update live status
                    // smoothly inside the capsule without forcibly yanking the full window open!
                    let _ = app.emit("dual-ai-event", ev);
                    if seq > max_seen {
                        max_seen = seq;
                    }
                }
                if max_seen > prev_seq || !last_seq_by_run.contains_key(rid) {
                    last_seq_by_run.insert(rid.clone(), max_seen);
                }
            }
        }
    });
}

#[tauri::command]
fn get_snapshot(app: AppHandle) -> Value {
    let (gen, run_id, events) = read_active_run_events();
    let ar = read_active_runs_state();
    let active_runs = ar.as_ref().map(|x| x.runs.clone()).unwrap_or_default();
    let focused_run_id = ar
        .as_ref()
        .map(|x| x.focused_run_id.clone())
        .unwrap_or_else(|| run_id.clone());
    let active_runs_revision = ar.as_ref().map(|x| x.revision).unwrap_or(gen);
    let history_all = list_history_summaries(50);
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
    let compact_path = dual_ai_home().join("usage_compact.json");
    let usage_compact = read_json_with_retry(&compact_path);
    let local_today = local_today_ymd();
    let compact_day = usage_compact
        .as_ref()
        .and_then(|v| v.get("day"))
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let is_today = !compact_day.is_empty() && !local_today.is_empty() && compact_day == local_today;
    let today_tokens = if is_today {
        usage_compact
            .as_ref()
            .and_then(|v| v.get("today_tokens"))
            .and_then(|v| v.as_u64())
            .unwrap_or(0)
    } else {
        0
    };
    let today_input = if is_today {
        usage_compact
            .as_ref()
            .and_then(|v| v.get("today_input"))
            .and_then(|v| v.as_u64())
            .unwrap_or(0)
    } else {
        0
    };
    let today_output = if is_today {
        usage_compact
            .as_ref()
            .and_then(|v| v.get("today_output"))
            .and_then(|v| v.as_u64())
            .unwrap_or(0)
    } else {
        0
    };
    let today_reasoning = if is_today {
        usage_compact
            .as_ref()
            .and_then(|v| v.get("today_reasoning"))
            .and_then(|v| v.as_u64())
            .unwrap_or(0)
    } else {
        0
    };
    let today_cached = if is_today {
        usage_compact
            .as_ref()
            .and_then(|v| v.get("today_cached"))
            .and_then(|v| v.as_u64())
            .unwrap_or(0)
    } else {
        0
    };
    let all_time_tokens = usage_compact
        .as_ref()
        .and_then(|v| v.get("all_time_tokens"))
        .and_then(|v| v.as_u64())
        .unwrap_or(0);
    let usage_day = if !local_today.is_empty() {
        local_today
    } else {
        compact_day
    };
    let state = app.state::<Arc<AppState>>();
    json!({
        "active_run": { "generation": gen, "run_id": run_id },
        "active_runs": active_runs,
        "focused_run_id": focused_run_id,
        "active_runs_revision": active_runs_revision,
        "events": events,
        "history": history,
        "metrics": {
            "requests": requests,
            "reroutes": reroutes,
            "errors": errors,
            "last_error_run_id": last_error_run_id,
            "usage_day": usage_day,
            "today_tokens": today_tokens,
            "today_input": today_input,
            "today_output": today_output,
            "today_reasoning": today_reasoning,
            "today_cached": today_cached,
            "all_time_tokens": all_time_tokens,
        },
        "pinned": state.pinned.load(Ordering::SeqCst),
        "autostart": state.autostart_enabled.load(Ordering::SeqCst),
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
fn dispatch_run(app: AppHandle, args: DispatchArgs) -> Result<Value, String> {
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
        match run_dual_ai_cli_raw(&cli_args, Some(&brief)) {
            Ok(out) if out.code != 0 => {
                let msg = if !out.stderr.is_empty() {
                    out.stderr
                } else if !out.stdout.is_empty() {
                    out.stdout
                } else {
                    format!("协作任务失败 (exit code {})", out.code)
                };
                let _ = app.emit("dual-ai-runtime-error", json!({ "error": msg }));
            }
            Err(err) => {
                let _ = app.emit("dual-ai-runtime-error", json!({ "error": err }));
            }
            _ => {}
        }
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
    let cli_act = match action.trim() {
        "status" => "status",
        "start" => "start",
        "ensure" => "ensure",
        "stop" => "stop",
        "restart" => "restart",
        "generate_token" | "generate-token" => "generate-token",
        "get_token" | "get-token" => "get-token",
        "install_hooks" | "install-hooks" => "install-hooks",
        other => return Err(format!("不支持的网关操作：{other}")),
    }
    .to_string();
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["gateway", &cli_act], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn check_for_update(force: Option<bool>) -> Result<Value, String> {
    let force_chk = force.unwrap_or(false);
    let desk_ver = env!("CARGO_PKG_VERSION").to_string();
    let flavor = detect_desktop_flavor().to_string();
    tauri::async_runtime::spawn_blocking(move || {
        let mut args: Vec<String> = vec![
            "update".into(),
            "--check".into(),
            "--desktop-version".into(),
            desk_ver,
            "--desktop-flavor".into(),
            flavor,
        ];
        if force_chk {
            args.push("--force".into());
        }
        let refs: Vec<&str> = args.iter().map(|s| s.as_str()).collect();
        run_dual_ai_cli_json(&refs, None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn run_upgrade(app: AppHandle, target: String) -> Result<Value, String> {
    let tgt = target.trim().to_ascii_lowercase();
    if !matches!(tgt.as_str(), "engine" | "apply" | "desktop" | "sync_local" | "all") {
        return Err(format!("不支持的升级目标：{target}"));
    }
    let desk_ver = env!("CARGO_PKG_VERSION").to_string();
    let flavor = detect_desktop_flavor().to_string();
    let updates_dir = private_updates_dir();

    // Immediately invalidate any stale VerifiedInstaller BEFORE starting a new desktop download
    // so an error/abort can NEVER leave an older installer armed for launch!
    if tgt == "desktop" {
        let state = app.state::<Arc<AppState>>();
        if let Ok(mut guard) = state.verified_installer.lock() {
            *guard = None;
        };
    }

    let tgt_for_cli = tgt.clone();
    let res = tauri::async_runtime::spawn_blocking(move || {
        let mut args: Vec<String> = vec!["upgrade".into()];
        match tgt_for_cli.as_str() {
            "desktop" => {
                fs::create_dir_all(&updates_dir)
                    .map_err(|e| format!("无法创建私有更新目录：{}", e))?;
                args.push("--download-desktop".into());
                args.push("--desktop-version".into());
                args.push(desk_ver);
                args.push("--desktop-flavor".into());
                args.push(flavor);
                args.push("--download-dir".into());
                args.push(updates_dir.to_string_lossy().to_string());
            }
            "sync_local" => {
                args.push("--sync-local".into());
            }
            "all" => {
                fs::create_dir_all(&updates_dir)
                    .map_err(|e| format!("无法创建私有更新目录：{}", e))?;
                args.push("--all".into());
                args.push("--desktop-version".into());
                args.push(desk_ver);
                args.push("--desktop-flavor".into());
                args.push(flavor);
                args.push("--download-dir".into());
                args.push(updates_dir.to_string_lossy().to_string());
            }
            "engine" | "apply" => {
                args.push("--apply".into());
            }
            _ => return Err("不支持的升级目标".into()),
        }
        let refs: Vec<&str> = args.iter().map(|s| s.as_str()).collect();
        run_dual_ai_cli_json(&refs, None, false)
    })
    .await
    .map_err(|e| e.to_string())??;

    // Trust-boundary invariant (Codex + Opus P0): Rust independently verifies and records the downloaded
    // installer inside private_updates_dir(); frontend JS can NEVER choose an arbitrary path or SHA-256!
    if tgt == "desktop" {
        let state = app.state::<Arc<AppState>>();
        if res.get("ok").and_then(|v| v.as_bool()).unwrap_or(false) {
            let raw_path = res.get("path").and_then(|v| v.as_str()).unwrap_or("");
            let expected_sha = res
                .get("sha256")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim()
                .to_ascii_lowercase();
            let (_, canon_target) = validate_private_update_file(raw_path)?;
            if expected_sha.len() != 64 || !expected_sha.chars().all(|c| c.is_ascii_hexdigit()) {
                return Err("下载结果缺少有效的 64 位 SHA-256 校验值".into());
            }
            let canon_for_hash = canon_target.clone();
            let actual_sha = tauri::async_runtime::spawn_blocking(move || sha256_file_hex(&canon_for_hash))
                .await
                .map_err(|e| e.to_string())??;
            if actual_sha != expected_sha {
                return Err("Rust 侧独立 SHA-256 复验失败，已拒绝登记安装包".into());
            }
            let actual_fname = canon_target
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .to_string();
            let reported_fname = res.get("filename").and_then(|v| v.as_str()).unwrap_or("").trim();
            if actual_fname.is_empty() || (!reported_fname.is_empty() && reported_fname != actual_fname) {
                return Err("安全拦截：下载报告文件名与实际校验文件不一致。".into());
            }
            let rec_flavor = res
                .get("flavor")
                .and_then(|v| v.as_str())
                .map(|s| s.trim().to_ascii_lowercase())
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| detect_desktop_flavor().to_string());
            let rec = VerifiedInstaller {
                path: canon_target,
                sha256: actual_sha,
                filename: actual_fname,
                version: res.get("version").and_then(|v| v.as_str()).unwrap_or("").trim().to_string(),
                flavor: rec_flavor,
            };
            // Pre-validate OS/flavor/ext contract before arming VerifiedInstaller
            let _ = validate_trusted_installer_for_launch(Some(&rec), None, None)?;
            let mut guard = state
                .verified_installer
                .lock()
                .map_err(|_| "无法写入安装包校验状态锁".to_string())?;
            *guard = Some(rec);
        }
    }
    Ok(res)
}

#[tauri::command]
async fn sync_models(force: Option<bool>) -> Result<Value, String> {
    let force_sync = force.unwrap_or(true);
    tauri::async_runtime::spawn_blocking(move || {
        if force_sync {
            run_dual_ai_cli_json(&["models", "sync"], None, false)
        } else {
            run_dual_ai_cli_json(&["models", "sync", "--no-force"], None, false)
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn get_usage_stats(source_filter: Option<String>, year: Option<i32>) -> Result<Value, String> {
    let sf = source_filter
        .as_deref()
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| matches!(s.as_str(), "all" | "dual" | "antigravity" | "codex"))
        .unwrap_or_else(|| "all".to_string());
    let yr_str = year.filter(|y| (2000..=2100).contains(y)).map(|y| y.to_string());
    tauri::async_runtime::spawn_blocking(move || {
        let mut owned: Vec<String> = vec!["usage".into(), "stats".into(), "--source".into(), sf];
        if let Some(ys) = yr_str {
            owned.push("--year".into());
            owned.push(ys);
        }
        let refs: Vec<&str> = owned.iter().map(|s| s.as_str()).collect();
        run_dual_ai_cli_json(&refs, None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn reset_usage_stats() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["usage", "reset"], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn get_codex_status() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["codex", "status"], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn import_codex_history() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["codex", "import-history"], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn get_memory_stats() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["memory", "stats"], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn memory_action(
    action: String,
    lesson_id: Option<String>,
    contradict: Option<bool>,
    task_class: Option<String>,
    model: Option<String>,
    effort: Option<String>,
    scope_key: Option<String>,
) -> Result<Value, String> {
    let act = action.trim().to_ascii_lowercase();
    if !matches!(
        act.as_str(),
        "promote"
            | "retire"
            | "purge"
            | "apply_pref"
            | "apply_pref_global"
            | "pin_pref"
            | "pin_pref_global"
            | "mute_pref"
            | "forget_pref"
            | "record_override"
            | "record_ignore"
    ) {
        return Err(format!("Unsupported memory action: {act}"));
    }
    let lid = lesson_id.unwrap_or_default().trim().to_string();
    let is_contra = contradict.unwrap_or(false);
    let tc = task_class.unwrap_or_default().trim().to_string();
    let mdl = model.unwrap_or_default().trim().to_string();
    let eff = effort.unwrap_or_default().trim().to_string();
    let sk = scope_key.unwrap_or_default().trim().to_string();
    tauri::async_runtime::spawn_blocking(move || {
        let mut owned: Vec<String> = vec!["memory".into(), act.clone()];
        if matches!(
            act.as_str(),
            "promote" | "retire" | "apply_pref" | "apply_pref_global" | "pin_pref" | "pin_pref_global" | "mute_pref" | "forget_pref"
        ) {
            owned.push(lid);
            if act == "retire" && is_contra {
                owned.push("--contradict".into());
            }
        } else if matches!(act.as_str(), "record_override" | "record_ignore") {
            if !tc.is_empty() {
                owned.push("--task-class".into());
                owned.push(tc);
            }
            if !mdl.is_empty() {
                owned.push("--model".into());
                owned.push(mdl);
            }
            if !eff.is_empty() {
                owned.push("--effort".into());
                owned.push(eff);
            }
            if !sk.is_empty() {
                owned.push("--scope".into());
                owned.push(sk);
            }
        }
        let refs: Vec<&str> = owned.iter().map(|s| s.as_str()).collect();
        run_dual_ai_cli_json(&refs, None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn get_identity_summary() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["profile", "summary"], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn identity_action(payload: Value) -> Result<Value, String> {
    let act = payload
        .get("action")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    tauri::async_runtime::spawn_blocking(move || {
        let mut owned: Vec<String> = Vec::new();
        let mut stdin_str: Option<String> = None;
        match act.as_str() {
            "profile_create" => {
                owned.extend(["profile".into(), "create".into()]);
                if let Some(n) = payload.get("name").and_then(|v| v.as_str()) {
                    owned.extend(["--name".into(), n.to_string()]);
                }
                if let Some(r) = payload.get("role_preset").and_then(|v| v.as_str()) {
                    owned.extend(["--role".into(), r.to_string()]);
                }
                if let Some(c) = payload.get("color").and_then(|v| v.as_str()) {
                    owned.extend(["--color".into(), c.to_string()]);
                }
                if let Some(p) = payload.get("routing_policy").and_then(|v| v.as_str()) {
                    owned.extend(["--policy".into(), p.to_string()]);
                }
                if let Some(e) = payload.get("default_effort").and_then(|v| v.as_str()) {
                    if !e.is_empty() {
                        owned.extend(["--effort".into(), e.to_string()]);
                    }
                }
                if let Some(h) = payload.get("persona_hint").and_then(|v| v.as_str()) {
                    if !h.is_empty() {
                        owned.extend(["--hint".into(), h.to_string()]);
                    }
                }
                if let Some(b) = payload.get("monthly_budget_usd").and_then(|v| v.as_f64()) {
                    owned.extend(["--budget-usd".into(), b.to_string()]);
                }
                if let Some(t) = payload.get("monthly_token_limit").and_then(|v| v.as_i64()) {
                    if t >= 0 {
                        owned.extend(["--token-limit".into(), t.to_string()]);
                    }
                }
            }
            "profile_use" => {
                let pid = payload.get("profile_id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                owned.extend(["profile".into(), "use".into(), pid]);
            }
            "profile_delete" => {
                let pid = payload.get("profile_id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                owned.extend(["profile".into(), "delete".into(), pid]);
            }
            "profile_export" => {
                owned.extend(["profile".into(), "export".into()]);
            }
            "profile_preview_import" | "profile_import" => {
                let sub = if act == "profile_preview_import" { "preview-import" } else { "import" };
                owned.extend(["profile".into(), sub.into()]);
                if act == "profile_import"
                    && payload
                        .get("confirm_base_url_changes")
                        .and_then(|v| v.as_bool())
                        .unwrap_or(false)
                {
                    owned.push("--confirm-base-url".into());
                }
                if let Some(b) = payload.get("bundle") {
                    stdin_str = Some(b.to_string());
                }
            }
            "profile_rollback" => {
                let sid = payload.get("snapshot_id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                owned.extend(["profile".into(), "rollback".into(), sid]);
            }
            "key_create" => {
                owned.extend(["key".into(), "create".into()]);
                if let Some(n) = payload.get("name").and_then(|v| v.as_str()) {
                    owned.extend(["--name".into(), n.to_string()]);
                }
                if let Some(m) = payload.get("member_label").and_then(|v| v.as_str()) {
                    if !m.is_empty() {
                        owned.extend(["--member".into(), m.to_string()]);
                    }
                }
                if let Some(pid) = payload.get("profile_id").and_then(|v| v.as_str()) {
                    if !pid.is_empty() {
                        owned.extend(["--profile".into(), pid.to_string()]);
                    }
                }
                if let Some(arr) = payload.get("allowed_models").and_then(|v| v.as_array()) {
                    let joined: Vec<String> = arr.iter().filter_map(|x| x.as_str().map(|s| s.to_string())).collect();
                    if !joined.is_empty() {
                        owned.extend(["--models".into(), joined.join(",")]);
                    }
                }
                if let Some(rpm) = payload.get("rpm_limit").and_then(|v| v.as_i64()) {
                    owned.extend(["--rpm".into(), rpm.to_string()]);
                }
                if let Some(qt) = payload.get("quota_limit_tokens").and_then(|v| v.as_i64()) {
                    owned.extend(["--quota-tokens".into(), qt.to_string()]);
                }
                if let Some(qu) = payload.get("quota_limit_usd").and_then(|v| v.as_f64()) {
                    owned.extend(["--quota-usd".into(), qu.to_string()]);
                }
                if let Some(ed) = payload.get("expires_days").and_then(|v| v.as_i64()) {
                    owned.extend(["--expires-days".into(), ed.to_string()]);
                }
            }
            "key_revoke" => {
                let kid = payload.get("key_id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                owned.extend(["key".into(), "revoke".into(), kid]);
            }
            _ => return Err(format!("Unsupported identity action: {act}")),
        }
        let refs: Vec<&str> = owned.iter().map(|s| s.as_str()).collect();
        run_dual_ai_cli_json(&refs, stdin_str.as_deref(), act == "profile_import")
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn get_antigravity_status() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["antigravity", "status"], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn import_antigravity_history() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_dual_ai_cli_json(&["antigravity", "import-history"], None, false)
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Minimal zero-dependency FIPS 180-4 SHA-256 implementation for pre-launch installer verification.
fn sha256_file_hex(path: &Path) -> Result<String, String> {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ];
    let compress = |state: &mut [u32; 8], block: &[u8; 64]| {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes([block[i * 4], block[i * 4 + 1], block[i * 4 + 2], block[i * 4 + 3]]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16].wrapping_add(s0).wrapping_add(w[i - 7]).wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = *state;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let t1 = hh.wrapping_add(s1).wrapping_add(ch).wrapping_add(K[i]).wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        for (slot, delta) in state.iter_mut().zip([a, b, c, d, e, f, g, hh]) {
            *slot = slot.wrapping_add(delta);
        }
    };

    let mut file = fs::File::open(path).map_err(|e| format!("无法读取安装包进行校验：{e}"))?;
    let mut buf = [0u8; 65536];
    let mut tail = [0u8; 64];
    let mut tail_len: usize = 0;
    let mut total_len: u64 = 0;
    loop {
        let n = file.read(&mut buf).map_err(|e| format!("读取安装包失败：{e}"))?;
        if n == 0 {
            break;
        }
        total_len = total_len.wrapping_add(n as u64);
        let mut off = 0usize;
        if tail_len > 0 {
            let need = (64 - tail_len).min(n);
            tail[tail_len..tail_len + need].copy_from_slice(&buf[..need]);
            tail_len += need;
            off += need;
            if tail_len == 64 {
                compress(&mut h, &tail);
                tail_len = 0;
            }
        }
        while off + 64 <= n {
            let mut blk = [0u8; 64];
            blk.copy_from_slice(&buf[off..off + 64]);
            compress(&mut h, &blk);
            off += 64;
        }
        if off < n {
            let rem = n - off;
            tail[..rem].copy_from_slice(&buf[off..n]);
            tail_len = rem;
        }
    }
    let mut pad = [0u8; 128];
    pad[..tail_len].copy_from_slice(&tail[..tail_len]);
    pad[tail_len] = 0x80;
    let pad_blocks = if tail_len < 56 { 1 } else { 2 };
    let bit_len = total_len.wrapping_mul(8);
    let end = pad_blocks * 64;
    pad[end - 8..end].copy_from_slice(&bit_len.to_be_bytes());
    for blk_idx in 0..pad_blocks {
        let mut blk = [0u8; 64];
        blk.copy_from_slice(&pad[blk_idx * 64..(blk_idx + 1) * 64]);
        compress(&mut h, &blk);
    }
    Ok(h.iter().map(|w| format!("{w:08x}")).collect::<String>())
}

fn validate_file_in_dir(raw_path: &str, allowed_dir: &Path, err_outside: &str) -> Result<(PathBuf, PathBuf), String> {
    let trimmed = raw_path.trim();
    if trimmed.is_empty() {
        return Err("缺少安装包文件路径".into());
    }
    let dir_meta = fs::symlink_metadata(allowed_dir).map_err(|_| "更新目录不存在或不可访问".to_string())?;
    if dir_meta.file_type().is_symlink() || !dir_meta.file_type().is_dir() {
        return Err("安全策略已拒绝符号链接更新目录".into());
    }
    #[cfg(target_os = "windows")]
    if is_windows_reparse_point(&dir_meta) {
        return Err("安全策略已拒绝目录联接/重解析点更新目录".into());
    }
    let canon_dir = fs::canonicalize(allowed_dir).map_err(|_| "更新目录不存在或不可访问".to_string())?;
    let candidate = PathBuf::from(trimmed);
    let meta = fs::symlink_metadata(&candidate).map_err(|_| "安装包文件不存在".to_string())?;
    if meta.file_type().is_symlink() || !meta.file_type().is_file() {
        return Err("安全策略已拒绝非普通文件或符号链接".into());
    }
    #[cfg(target_os = "windows")]
    if is_windows_reparse_point(&meta) {
        return Err("安全策略已拒绝重解析点安装包文件".into());
    }
    let canon_target = fs::canonicalize(&candidate).map_err(|_| "无法解析安装包规范路径".to_string())?;
    if !canon_target.starts_with(&canon_dir) {
        return Err(err_outside.into());
    }
    Ok((canon_dir, canon_target))
}

fn validate_private_update_file(raw_path: &str) -> Result<(PathBuf, PathBuf), String> {
    let upd_dir = private_updates_dir();
    validate_file_in_dir(
        raw_path,
        &upd_dir,
        "安全策略仅允许启动私有更新目录 (~/.dual-ai/updates) 内已校验的安装包",
    )
}

fn validate_downloads_file(raw_path: &str) -> Result<(PathBuf, PathBuf), String> {
    if let Ok(ok_priv) = validate_private_update_file(raw_path) {
        return Ok(ok_priv);
    }
    let dl_dir = dirs::download_dir()
        .or_else(|| dirs::home_dir().map(|h| h.join("Downloads")))
        .ok_or_else(|| "无法定位系统 Downloads 目录".to_string())?;
    validate_file_in_dir(
        raw_path,
        &dl_dir,
        "安全策略仅允许打开更新缓存目录或 Downloads 目录内的安装包",
    )
}

#[cfg(target_os = "windows")]
fn strip_windows_verbatim_prefix(path: &Path) -> PathBuf {
    let s = path.to_string_lossy();
    if let Some(unc_rest) = s.strip_prefix(r"\\?\UNC\") {
        let candidate = format!(r"\\{unc_rest}");
        if candidate.encode_utf16().count() < 255 {
            return PathBuf::from(candidate);
        }
        return path.to_path_buf();
    }
    if let Some(rest) = s.strip_prefix(r"\\?\") {
        // Keep verbatim prefix only if path exceeds legacy MAX_PATH (260 UTF-16 code units)
        if rest.encode_utf16().count() < 255 {
            return PathBuf::from(rest);
        }
    }
    path.to_path_buf()
}

fn platform_flavor_ext_allowed(flavor: &str, ext: &str) -> bool {
    #[cfg(target_os = "windows")]
    {
        match flavor {
            "nsis" | "portable" => ext == "exe",
            "msi" => ext == "msi",
            _ => false,
        }
    }
    #[cfg(target_os = "macos")]
    {
        matches!((flavor, ext), ("dmg", "dmg") | ("dmg", "pkg"))
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        matches!((flavor, ext), ("appimage", "appimage") | ("deb", "deb"))
    }
}

fn validate_trusted_installer_for_launch(
    trusted: Option<&VerifiedInstaller>,
    js_path: Option<&str>,
    js_expected_sha: Option<&str>,
) -> Result<(VerifiedInstaller, String), String> {
    let rec = trusted.ok_or_else(|| {
        "未找到本会话通过 Rust 校验的安装包记录，请先点击“下载桌面端更新”（安全策略拒绝前端直接传入任意路径与哈希）。".to_string()
    })?;
    if let Some(jp) = js_path.map(str::trim).filter(|s| !s.is_empty()) {
        if let Ok(canon_js) = fs::canonicalize(Path::new(jp)) {
            if canon_js != rec.path {
                return Err("安全拦截：请求路径与本会话已校验安装包不一致。".into());
            }
        } else {
            return Err("安全拦截：请求路径无效或不存在。".into());
        }
    }
    if let Some(jsha) = js_expected_sha.map(|s| s.trim().to_ascii_lowercase()).filter(|s| !s.is_empty()) {
        if jsha != rec.sha256 {
            return Err("安全拦截：请求哈希与 Rust 信任记录不一致。".into());
        }
    }
    let (_, canon_target) = validate_private_update_file(&rec.path.to_string_lossy())?;
    let actual_fname = canon_target
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("");
    if actual_fname.is_empty() || (!rec.filename.is_empty() && rec.filename != actual_fname) {
        return Err("安全拦截：安装包实际文件名与校验记录不一致。".into());
    }
    let ext = canon_target
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    let flavor = rec.flavor.trim().to_ascii_lowercase();
    if flavor.is_empty() || !platform_flavor_ext_allowed(&flavor, &ext) || rec.version.trim().is_empty() {
        return Err(format!("安全拦截：安装包形态（{}）与本机平台/扩展名（.{}）或版本信息不匹配。", rec.flavor, ext));
    }
    let actual = sha256_file_hex(&canon_target)?;
    if actual != rec.sha256 {
        return Err("启动前 SHA-256 复验失败（文件可能已被篡改），已安全拦截启动。".into());
    }
    let mut verified = rec.clone();
    verified.filename = actual_fname.to_string();
    verified.path = canon_target;
    Ok((verified, ext))
}

#[tauri::command]
async fn open_downloaded_installer(
    app: AppHandle,
    path: Option<String>,
    expected_sha256: Option<String>,
    silent: Option<bool>,
) -> Result<Value, String> {
    let silent_mode = silent.unwrap_or(true);
    let state = app.state::<Arc<AppState>>();
    if state
        .installer_launching
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return Err("正在校验并启动安装程序，请勿重复点击。".into());
    }
    let trusted_snapshot = match state.verified_installer.lock() {
        Ok(g) => g.clone(),
        Err(_) => {
            state.installer_launching.store(false, Ordering::SeqCst);
            return Err("无法获取安装包校验状态锁".to_string());
        }
    };
    let verify_res = tauri::async_runtime::spawn_blocking(move || {
        validate_trusted_installer_for_launch(
            trusted_snapshot.as_ref(),
            path.as_deref(),
            expected_sha256.as_deref(),
        )
    })
    .await
    .map_err(|e| e.to_string());

    let (verified, ext) = match verify_res {
        Ok(Ok(pair)) => pair,
        Ok(Err(e)) => {
            state.installer_launching.store(false, Ordering::SeqCst);
            return Err(e);
        }
        Err(e) => {
            state.installer_launching.store(false, Ordering::SeqCst);
            return Err(e);
        }
    };

    #[cfg(target_os = "windows")]
    {
        let launch_target = strip_windows_verbatim_prefix(&verified.path);
        let low_name = verified.filename.to_ascii_lowercase();
        let is_portable = verified.flavor == "portable" || low_name.ends_with("-portable.exe");
        if is_portable {
            state.installer_launching.store(false, Ordering::SeqCst);
            Command::new("explorer.exe")
                .arg(format!("/select,{}", launch_target.display()))
                .spawn()
                .map_err(|e| format!("打开文件管理器失败：{e}"))?;
            return Ok(json!({
                "ok": true,
                "launched": false,
                "revealed": true,
                "portable": true,
                "message": "便携版已通过 SHA-256 复验并定位到文件夹，请先退出当前桌面端后再手动替换原程序。"
            }));
        }

        // Pure-Rust self-upgrade handoff: copy current exe outside install dir to `~/.dual-ai/updates/.handoff-updater.exe`,
        // wait for current PID to exit cleanly (releasing .exe locks), run verified NSIS/MSI installer, and auto-relaunch!
        let handoff_result: Result<bool, String> = (|| {
            let cur_exe = std::env::current_exe().map_err(|e| format!("无法获取当前程序路径：{e}"))?;
            let handoff_exe = private_updates_dir().join(".handoff-updater.exe");
            let _ = fs::remove_file(&handoff_exe);
            fs::copy(&cur_exe, &handoff_exe).map_err(|e| format!("无法准备独立升级助手：{e}"))?;
            let mut cmd = Command::new(&handoff_exe);
            cmd.args([
                "--update-handoff",
                "--parent-pid",
                &std::process::id().to_string(),
                "--installer",
                &verified.path.to_string_lossy(),
                "--sha256",
                &verified.sha256,
                "--flavor",
                &verified.flavor,
                "--relaunch",
                &cur_exe.to_string_lossy(),
            ]);
            if silent_mode {
                cmd.arg("--silent");
            }
            cmd.creation_flags(CREATE_NO_WINDOW);
            let mut child = cmd.spawn().map_err(|e| format!("启动独立升级助手失败：{e}"))?;
            thread::sleep(Duration::from_millis(120));
            if let Ok(Some(st)) = child.try_wait() {
                return Err(format!("升级助手提前退出（状态 {:?}）", st.code()));
            }
            Ok(true)
        })();

        if handoff_result.is_ok() {
            let app_exit = app.clone();
            thread::spawn(move || {
                thread::sleep(Duration::from_millis(260));
                app_exit.exit(0);
            });
            return Ok(json!({
                "ok": true,
                "launched": true,
                "exiting": true,
                "auto_relaunch": true,
                "message": if silent_mode {
                    "已交接给独立升级助手：即将自动退出、静默覆盖安装并重新启动新版桌面端。"
                } else {
                    "已交接给独立升级助手：即将自动退出并打开安装向导，完成后自动重启新版。"
                }
            }));
        }

        // Graceful fallback to direct ShellExecuteExW if handoff copy could not be spawned
        let launch_res = if ext == "msi" {
            let msiexec = windows_system32_dir().join("msiexec.exe");
            let params = format!("/i \"{}\" /passive", launch_target.display());
            windows_shell_execute(&msiexec, Some(&params))
        } else {
            windows_shell_execute(&launch_target, None)
        };
        if let Err(err) = launch_res {
            state.installer_launching.store(false, Ordering::SeqCst);
            return Err(err);
        }
        let app_exit = app.clone();
        thread::spawn(move || {
            thread::sleep(Duration::from_millis(450));
            app_exit.exit(0);
        });
        return Ok(json!({
            "ok": true,
            "launched": true,
            "exiting": true,
            "auto_relaunch": false,
            "message": "已启动安装程序，桌面端正在自动退出以释放程序文件锁。"
        }));
    }
    #[cfg(target_os = "macos")]
    {
        state.installer_launching.store(false, Ordering::SeqCst);
        Command::new("open")
            .arg(&verified.path)
            .spawn()
            .map_err(|e| format!("打开安装包失败：{e}"))?;
        return Ok(json!({
            "ok": true,
            "launched": true,
            "exiting": false,
            "message": "已打开 DMG 镜像，请将应用拖入 Applications 覆盖更新后重新启动。"
        }));
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        state.installer_launching.store(false, Ordering::SeqCst);
        Command::new("xdg-open")
            .arg(&verified.path)
            .spawn()
            .map_err(|e| format!("打开安装包失败：{e}"))?;
        return Ok(json!({
            "ok": true,
            "launched": true,
            "exiting": false
        }));
    }
}

#[tauri::command]
fn reveal_in_folder(path: String) -> Result<Value, String> {
    let (_canon_dl, canon_target) = validate_downloads_file(&path)?;
    #[cfg(target_os = "windows")]
    {
        let launch_target = strip_windows_verbatim_prefix(&canon_target);
        Command::new("explorer.exe")
            .arg(format!("/select,{}", launch_target.display()))
            .spawn()
            .map_err(|e| format!("打开文件管理器失败：{e}"))?;
    }
    #[cfg(target_os = "macos")]
    {
        Command::new("open")
            .arg("-R")
            .arg(&canon_target)
            .spawn()
            .map_err(|e| format!("打开 Finder 失败：{e}"))?;
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        let parent = canon_target.parent().unwrap_or(&_canon_dl);
        Command::new("xdg-open")
            .arg(parent)
            .spawn()
            .map_err(|e| format!("打开文件夹失败：{e}"))?;
    }
    Ok(json!({ "ok": true }))
}

#[tauri::command]
fn open_release_url(url: String) -> Result<Value, String> {
    let trimmed = url.trim();
    if trimmed.is_empty()
        || trimmed.chars().any(|c| c.is_whitespace() || c.is_control() || matches!(c, '@' | '\\' | '"' | '\''))
        || trimmed.contains("..")
    {
        return Err("非法的发布页链接".into());
    }
    let Some(rest) = trimmed.strip_prefix("https://") else {
        return Err("仅允许打开 HTTPS GitHub 发布页".into());
    };
    let (authority, path) = rest.split_once('/').unwrap_or((rest, ""));
    if authority != "github.com"
        || !(path == "a757675586/dual-ai" || path.starts_with("a757675586/dual-ai/"))
    {
        return Err("安全策略仅允许打开 Dual AI Swarm 官方 GitHub 仓库页面".into());
    }
    #[cfg(target_os = "windows")]
    {
        Command::new("rundll32.exe")
            .args(["url.dll,FileProtocolHandler", trimmed])
            .creation_flags(CREATE_NO_WINDOW)
            .spawn()
            .map_err(|e| format!("打开浏览器失败：{e}"))?;
    }
    #[cfg(target_os = "macos")]
    {
        Command::new("open")
            .arg(trimmed)
            .spawn()
            .map_err(|e| format!("打开浏览器失败：{e}"))?;
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        Command::new("xdg-open")
            .arg(trimmed)
            .spawn()
            .map_err(|e| format!("打开浏览器失败：{e}"))?;
    }
    Ok(json!({ "ok": true }))
}

#[tauri::command]
fn start_window_drag(window: WebviewWindow) -> Result<Value, String> {
    window.start_dragging().map_err(|e| e.to_string())?;
    Ok(json!({ "ok": true }))
}

#[tauri::command]
fn reset_window_position(app: AppHandle) -> Value {
    let state = app.state::<Arc<AppState>>();
    if let Ok(mut guard) = state.window_state.lock() {
        guard.expanded = None;
        guard.capsule = None;
        save_window_persist_state(&guard);
    }
    if state.collapsed.load(Ordering::SeqCst) {
        apply_collapse(&app);
    } else {
        apply_expand(&app, true, true);
    }
    json!({ "ok": true })
}

#[tauri::command]
fn get_app_launch_meta(app: AppHandle) -> Value {
    let state = app.state::<Arc<AppState>>();
    let just_upd = state.just_updated.swap(false, Ordering::SeqCst);
    json!({
        "version": env!("CARGO_PKG_VERSION"),
        "flavor": detect_desktop_flavor(),
        "just_updated": just_upd,
    })
}

#[tauri::command]
fn collapse_to_pill(app: AppHandle) -> Value {
    apply_collapse(&app);
    json!({ "collapsed": true })
}

#[tauri::command]
fn expand_full(app: AppHandle) -> Value {
    apply_expand(&app, true, false);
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
            state.transitioning.store(true, Ordering::SeqCst);
            position_on_monitor(&win, next_mon, collapsed);
            state.transitioning.store(false, Ordering::SeqCst);
            capture_current_window_geometry(&win, &state);
            return json!({ "moved": true, "monitor_count": monitors.len(), "index": (cur_idx + 1) % monitors.len() });
        }
        return json!({ "moved": false, "monitor_count": monitors.len() });
    }
    json!({ "moved": false })
}

#[tauri::command]
fn get_autostart(app: AppHandle) -> Value {
    let actual = autostart::is_enabled();
    let state = app.state::<Arc<AppState>>();
    state.autostart_enabled.store(actual, Ordering::SeqCst);
    json!({ "enabled": actual })
}

#[tauri::command]
fn set_autostart(app: AppHandle, enabled: bool) -> Result<Value, String> {
    let actual = autostart::set_enabled(enabled)?;
    let state = app.state::<Arc<AppState>>();
    state.autostart_enabled.store(actual, Ordering::SeqCst);
    if let Ok(guard) = state.autostart_menu.lock() {
        if let Some(ref item) = *guard {
            let _ = item.set_checked(actual);
        }
    }
    let _ = app.emit("dual-ai-autostart", json!({ "enabled": actual }));
    Ok(json!({ "enabled": actual }))
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Clean up any previous self-upgrade handoff helper copy outside install dir
    let _ = fs::remove_file(private_updates_dir().join(".handoff-updater.exe"));

    let initial_autostart = autostart::is_enabled();
    let launched_just_updated = std::env::args().any(|a| a == "--just-updated");
    let loaded_win_state = load_window_persist_state();
    let shared_state = Arc::new(AppState {
        collapsed: AtomicBool::new(false),
        pinned: AtomicBool::new(true),
        autostart_enabled: AtomicBool::new(initial_autostart),
        just_updated: AtomicBool::new(launched_just_updated),
        transitioning: AtomicBool::new(false),
        autostart_menu: Mutex::new(None),
        verified_installer: Mutex::new(None),
        installer_launching: AtomicBool::new(false),
        window_state: Mutex::new(loaded_win_state),
    });

    tauri::Builder::default()
        .manage(shared_state)
        .setup(|app| {
            let handle = app.handle().clone();

            let show_i = MenuItem::with_id(app, "show", "打开路由面板 (Show Routing)", true, None::<&str>)?;
            let pill_i = MenuItem::with_id(app, "pill", "折叠为悬浮胶囊 (Floating Capsule)", true, None::<&str>)?;
            let settings_i = MenuItem::with_id(app, "settings", "打开设置与渠道 (Settings)", true, None::<&str>)?;
            let update_i = MenuItem::with_id(app, "check_update", "检查软件更新 (Check Updates)", true, None::<&str>)?;
            let next_screen_i = MenuItem::with_id(app, "next_screen", "切换到下一显示器 (Next Screen)", true, None::<&str>)?;
            let reset_pos_i = MenuItem::with_id(app, "reset_pos", "重置窗口与胶囊位置 (Reset Position)", true, None::<&str>)?;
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

            let menu = Menu::with_items(
                app,
                &[&show_i, &pill_i, &settings_i, &update_i, &next_screen_i, &reset_pos_i, &autostart_i, &sep, &quit_i],
            )?;
            let autostart_menu_handle = autostart_i.clone();
            {
                let st = app.state::<Arc<AppState>>();
                if let Ok(mut guard) = st.autostart_menu.lock() {
                    *guard = Some(autostart_i.clone());
                };
            }

            let mut tray_builder = TrayIconBuilder::with_id("dual-ai-tray")
                .menu(&menu)
                .tooltip("Dual AI · SWARM — Click to open")
                .show_menu_on_left_click(false)
                .on_menu_event(move |app, event| match event.id.as_ref() {
                    "show" => apply_expand(app, true, false),
                    "pill" => apply_collapse(app),
                    "settings" => {
                        apply_expand(app, true, false);
                        let _ = app.emit("dual-ai-open-view", json!({ "view": "settings" }));
                    }
                    "check_update" => {
                        apply_expand(app, true, false);
                        let _ = app.emit("dual-ai-open-view", json!({ "view": "settings", "action": "check_update" }));
                    }
                    "next_screen" => {
                        let _ = move_to_next_monitor(app.clone());
                    }
                    "reset_pos" => {
                        let _ = reset_window_position(app.clone());
                    }
                    "autostart" => {
                        let st = app.state::<Arc<AppState>>();
                        let target = !st.autostart_enabled.load(Ordering::SeqCst);
                        if let Ok(actual) = autostart::set_enabled(target) {
                            st.autostart_enabled.store(actual, Ordering::SeqCst);
                            let _ = autostart_menu_handle.set_checked(actual);
                            let _ = app.emit("dual-ai-autostart", json!({ "enabled": actual }));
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
                        apply_expand(tray.app_handle(), true, false);
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }
            let _tray = tray_builder.build(app)?;

            if let Some(win) = app.get_webview_window("main") {
                apply_expand(&handle, false, false);
                let win_clone = win.clone();
                let handle_ev = handle.clone();
                win.on_window_event(move |event| match event {
                    WindowEvent::CloseRequested { api, .. } => {
                        api.prevent_close();
                        let _ = win_clone.hide();
                    }
                    WindowEvent::Moved(_) | WindowEvent::Resized(_) => {
                        let st = handle_ev.state::<Arc<AppState>>();
                        capture_current_window_geometry(&win_clone, &st);
                    }
                    _ => {}
                });
            }

            spawn_live_event_watcher(handle.clone());
            // Zero-touch cross-machine auto-bootstrap: links installed AI hosts (Antigravity/Codex/Claude/Gemini),
            // imports local subscription CLIs safely, and starts the local tri-protocol gateway (<5ms fast-path once healthy).
            thread::spawn(move || {
                match run_dual_ai_cli_json(&["bootstrap"], None, false) {
                    Ok(val) => {
                        if let Some(rt) = val.get("runtime") {
                            let _ = handle.emit("dual-ai-runtime", rt);
                        }
                    }
                    Err(_) => {
                        match run_dual_ai_cli_json(&["gateway", "ensure"], None, false) {
                            Ok(val) => {
                                if let Some(rt) = val.get("runtime") {
                                    let _ = handle.emit("dual-ai-runtime", rt);
                                }
                            }
                            Err(err) => {
                                let _ = handle.emit("dual-ai-runtime-error", json!({ "error": err }));
                            }
                        }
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
            sync_models,
            get_usage_stats,
            reset_usage_stats,
            get_codex_status,
            import_codex_history,
            get_antigravity_status,
            import_antigravity_history,
            get_memory_stats,
            memory_action,
            get_identity_summary,
            identity_action,
            open_downloaded_installer,
            reveal_in_folder,
            open_release_url,
            start_window_drag,
            reset_window_position,
            get_app_launch_meta,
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_sha256_file_hex_nist_vectors_and_boundaries() {
        let dir = std::env::temp_dir().join(format!("dual_ai_sha256_test_{}", std::process::id()));
        let _ = fs::create_dir_all(&dir);

        // 1. Empty file
        let p_empty = dir.join("empty.bin");
        fs::write(&p_empty, b"").unwrap();
        assert_eq!(
            sha256_file_hex(&p_empty).unwrap(),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );

        // 2. Standard NIST vector "abc"
        let p_abc = dir.join("abc.bin");
        fs::write(&p_abc, b"abc").unwrap();
        assert_eq!(
            sha256_file_hex(&p_abc).unwrap(),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );

        // 3. Exact 56-byte boundary (forces 2-block SHA-256 padding)
        let p_56 = dir.join("b56.bin");
        fs::write(&p_56, b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq").unwrap();
        assert_eq!(
            sha256_file_hex(&p_56).unwrap(),
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
        );

        // 4. Multi-chunk (> 64 KiB read buffer): 131,075 'a' bytes
        let p_big = dir.join("big.bin");
        fs::write(&p_big, vec![b'a'; 131_075]).unwrap();
        // Matches Python hashlib.sha256(b"a" * 131075).hexdigest()
        let big_hex = sha256_file_hex(&p_big).unwrap();
        assert_eq!(big_hex.len(), 64);
        assert_eq!(
            big_hex,
            "ebd89615d7dd639f1f3770972ad171d88182c2860e67cafece1c3a0da3be7dba"
        );

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_open_release_url_and_installer_guards() {
        assert!(open_release_url("https://github.com.evil.com/a757675586/dual-ai/releases".into()).is_err());
        assert!(open_release_url("http://github.com/a757675586/dual-ai/releases".into()).is_err());
        assert!(open_release_url("https://github.com/other/repo".into()).is_err());
        assert!(open_release_url("https://github.com/a757675586/dual-ai/releases/..".into()).is_err());
        // Untrusted JS launch without Rust-side VerifiedInstaller MUST fail
        assert!(validate_trusted_installer_for_launch(None, Some("C:\\Windows\\System32\\calc.exe"), Some(&"0".repeat(64))).is_err());
        // Mismatched hash against Rust-side VerifiedInstaller MUST fail
        let fake_rec = VerifiedInstaller {
            path: PathBuf::from("C:\\Windows\\System32\\calc.exe"),
            sha256: "a".repeat(64),
            filename: "setup.exe".into(),
            version: "1.5.2".into(),
            flavor: "nsis".into(),
        };
        assert!(validate_trusted_installer_for_launch(Some(&fake_rec), None, Some(&"b".repeat(64))).is_err());
        assert!(validate_trusted_installer_for_launch(Some(&fake_rec), None, None).is_err());
    }

    #[test]
    fn test_cli_timeout_and_platform_flavor_guards() {
        assert_eq!(cli_timeout_for_args(&["auto", "--brief", "hi"]), Duration::from_secs(180));
        assert_eq!(cli_timeout_for_args(&["update", "--apply"]), Duration::from_secs(180));
        assert_eq!(cli_timeout_for_args(&["update", "--download-desktop"]), Duration::from_secs(300));
        assert_eq!(cli_timeout_for_args(&["upgrade", "--download-desktop"]), Duration::from_secs(300));
        assert_eq!(cli_timeout_for_args(&["status"]), Duration::from_secs(60));
        assert_eq!(cli_timeout_for_args(&["usage", "stats"]), Duration::from_secs(35));
        // Empty flavor must NEVER be accepted on any platform
        assert!(!platform_flavor_ext_allowed("", "exe"));
        assert!(!platform_flavor_ext_allowed("unknown", "exe"));
        #[cfg(target_os = "windows")]
        {
            assert!(platform_flavor_ext_allowed("nsis", "exe"));
            assert!(platform_flavor_ext_allowed("msi", "msi"));
            assert!(!platform_flavor_ext_allowed("dmg", "dmg"));
            assert!(!platform_flavor_ext_allowed("nsis", "msi"));
        }
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn test_windows_verbatim_prefix_stripping() {
        assert_eq!(strip_windows_verbatim_prefix(Path::new(r"\\?\C:\Users\H\app.msi")), Path::new(r"C:\Users\H\app.msi"));
        assert_eq!(strip_windows_verbatim_prefix(Path::new(r"\\?\UNC\srv\share\a.msi")), Path::new(r"\\srv\share\a.msi"));
    }

    #[test]
    fn test_window_clamping_and_handoff_arg_parser() {
        // Negative left-monitor work area preserved, offscreen coordinates clamped safely inside monitor
        assert_eq!(clamp_position_in_work_area(-1920, 0, 1920, 1040, 296, 64, 5000, -50), (-296, 0));
        assert_eq!(clamp_position_in_work_area(-1920, 0, 1920, 1040, 296, 64, 100, 200), (-1820, 200));

        // Handoff argument parser
        assert!(parse_update_handoff_args(&["app.exe".into()]).is_none());
        let sha = "a".repeat(64);
        let parsed = parse_update_handoff_args(&[
            "helper.exe".into(),
            "--update-handoff".into(),
            "--parent-pid".into(),
            "4321".into(),
            "--installer".into(),
            "C:\\upd\\setup.exe".into(),
            "--sha256".into(),
            sha.clone(),
            "--flavor".into(),
            "nsis".into(),
            "--relaunch".into(),
            "C:\\app\\dual-ai-swarm.exe".into(),
            "--silent".into(),
        ])
        .unwrap();
        assert_eq!(parsed.parent_pid, 4321);
        assert_eq!(parsed.sha256, sha);
        assert_eq!(parsed.flavor, "nsis");
        assert!(parsed.silent);
    }

    #[test]
    fn test_admin_rpc_allowlist_and_raw_http_parser() {
        assert!(is_admin_rpc_eligible(&["gateway", "status"]));
        assert!(is_admin_rpc_eligible(&["provider", "presets"]));
        assert!(is_admin_rpc_eligible(&["usage", "stats", "--source", "all"]));
        assert!(is_admin_rpc_eligible(&["memory", "stats"]));
        assert!(is_admin_rpc_eligible(&["profile", "summary"]));
        assert!(is_admin_rpc_eligible(&["update", "--check", "--desktop-version", "1.6.1"]));

        // Dangerous or gateway-killing commands MUST stay out of in-process Admin RPC (including argparse prefix & flag-order tricks!)
        assert!(!is_admin_rpc_eligible(&["gateway", "stop"]));
        assert!(!is_admin_rpc_eligible(&["gateway", "restart"]));
        assert!(!is_admin_rpc_eligible(&["gateway", "save-settings"]));
        assert!(!is_admin_rpc_eligible(&["upgrade", "--apply"]));
        assert!(!is_admin_rpc_eligible(&["update", "--apply"]));
        assert!(!is_admin_rpc_eligible(&["update", "--check", "--app"]));
        assert!(!is_admin_rpc_eligible(&["update", "--check", "--sync"]));
        assert!(!is_admin_rpc_eligible(&["memory", "verify-run", "--cmd", "echo 1"]));
        assert!(!is_admin_rpc_eligible(&["memory", "--cmd", "echo 1", "verify-run"]));
        assert!(!is_admin_rpc_eligible(&["status", "--help"]));
        assert!(!is_admin_rpc_eligible(&[]));

        // Raw HTTP/1.1 plain body parser
        let plain = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 11\r\n\r\n{\"ok\":true}";
        let (st, body) = parse_raw_http_response(plain).unwrap();
        assert_eq!(st, 200);
        assert_eq!(body, b"{\"ok\":true}");

        // Raw HTTP/1.1 chunked body parser (must reject truncated stream missing 0-chunk!)
        let chunked = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n";
        let (st2, body2) = parse_raw_http_response(chunked).unwrap();
        assert_eq!(st2, 200);
        assert_eq!(body2, b"hello world");
        let truncated_chunked = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n";
        assert!(parse_raw_http_response(truncated_chunked).is_none());
    }

    #[test]
    fn test_handoff_state_machine_fault_injection_and_rollback() {
        // 1. Clean NSIS exit 0 -> relaunch upgraded with --just-updated
        assert_eq!(
            decide_handoff_relaunch(Ok(0), "exe", true),
            HandoffRelaunchAction::RelaunchUpgraded
        );
        // 2. MSI 3010 (reboot required) counts as install success
        assert_eq!(
            decide_handoff_relaunch(Ok(3010), "msi", true),
            HandoffRelaunchAction::RelaunchUpgraded
        );
        // 2b. Installer still running after wait timeout -> NEVER relaunch and lock .exe!
        assert_eq!(
            decide_handoff_relaunch(Err("INSTALL_STILL_RUNNING".into()), "exe", true),
            HandoffRelaunchAction::None
        );
        // 3. NSIS non-zero / UAC cancel (1223) / verification error -> rollback to previous binary
        assert_eq!(
            decide_handoff_relaunch(Ok(1), "exe", true),
            HandoffRelaunchAction::RollbackPrevious
        );
        assert_eq!(
            decide_handoff_relaunch(Ok(3010), "exe", true),
            HandoffRelaunchAction::RollbackPrevious
        );
        assert_eq!(
            decide_handoff_relaunch(Err("USER_CANCELLED".into()), "exe", true),
            HandoffRelaunchAction::RollbackPrevious
        );
        // 4. Missing relaunch binary -> no-op (never panic)
        assert_eq!(
            decide_handoff_relaunch(Ok(0), "exe", false),
            HandoffRelaunchAction::None
        );
    }

    #[test]
    fn test_handoff_verifier_rejects_outside_dir_and_tampered_sha() {
        // File outside ~/.dual-ai/updates must be hard-rejected
        let outside = std::env::temp_dir().join(format!("dual_ai_outside_{}.exe", std::process::id()));
        let _ = fs::write(&outside, b"fake-installer");
        let sha = sha256_file_hex(&outside).unwrap();
        assert!(verify_handoff_installer_file(&outside, &sha, "nsis").is_err());
        let _ = fs::remove_file(&outside);

        // File inside ~/.dual-ai/updates with tampered SHA-256 must fail closed
        let upd_dir = private_updates_dir();
        if fs::create_dir_all(&upd_dir).is_ok() {
            let inside = upd_dir.join(format!("test_handoff_{}.exe", std::process::id()));
            if fs::write(&inside, b"legit-installer-bytes").is_ok() {
                let good_sha = sha256_file_hex(&inside).unwrap();
                let bad_sha = "0".repeat(64);
                assert!(verify_handoff_installer_file(&inside, &bad_sha, "nsis").is_err());
                #[cfg(target_os = "windows")]
                {
                    assert!(verify_handoff_installer_file(&inside, &good_sha, "nsis").is_ok());
                    assert!(verify_handoff_installer_file(&inside, &good_sha, "msi").is_err());
                }
                let _ = fs::remove_file(&inside);
            }
        }
    }
}
