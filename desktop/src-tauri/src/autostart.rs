//! Cross-platform Launch-at-Login helper (Windows HKCU Run, macOS LaunchAgents, Linux XDG autostart).

use std::path::PathBuf;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn current_exe_path() -> Result<PathBuf, String> {
    std::env::current_exe().map_err(|e| format!("failed to locate executable: {e}"))
}

#[cfg(target_os = "windows")]
pub fn is_enabled() -> bool {
    let out = std::process::Command::new("reg")
        .args([
            "query",
            r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run",
            "/v",
            "DualAISwarm",
        ])
        .creation_flags(CREATE_NO_WINDOW)
        .output();
    matches!(out, Ok(o) if o.status.success())
}

#[cfg(target_os = "windows")]
pub fn set_enabled(enable: bool) -> Result<bool, String> {
    if enable {
        let exe = current_exe_path()?;
        let quoted = format!("\"{}\"", exe.display());
        let out = std::process::Command::new("reg")
            .args([
                "add",
                r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run",
                "/v",
                "DualAISwarm",
                "/t",
                "REG_SZ",
                "/d",
                &quoted,
                "/f",
            ])
            .creation_flags(CREATE_NO_WINDOW)
            .output()
            .map_err(|e| format!("reg add failed: {e}"))?;
        if !out.status.success() {
            return Err("无法写入 Windows 开机自启注册表项".into());
        }
        Ok(true)
    } else {
        let _ = std::process::Command::new("reg")
            .args([
                "delete",
                r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run",
                "/v",
                "DualAISwarm",
                "/f",
            ])
            .creation_flags(CREATE_NO_WINDOW)
            .output();
        Ok(false)
    }
}

#[cfg(target_os = "macos")]
fn plist_path() -> Option<PathBuf> {
    dirs::home_dir().map(|h| h.join("Library/LaunchAgents/com.dualai.swarm.plist"))
}

#[cfg(target_os = "macos")]
pub fn is_enabled() -> bool {
    plist_path().map(|p| p.is_file()).unwrap_or(false)
}

#[cfg(target_os = "macos")]
pub fn set_enabled(enable: bool) -> Result<bool, String> {
    let path = plist_path().ok_or("home dir unavailable")?;
    if enable {
        let exe = current_exe_path()?;
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        let plist = format!(
            r#"<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.dualai.swarm</string>
  <key>ProgramArguments</key><array><string>{}</string></array>
  <key>RunAtLoad</key><true/>
</dict></plist>
"#,
            exe.display()
        );
        std::fs::write(&path, plist).map_err(|e| e.to_string())?;
        Ok(true)
    } else {
        let _ = std::fs::remove_file(&path);
        Ok(false)
    }
}

#[cfg(target_os = "linux")]
fn desktop_entry_path() -> Option<PathBuf> {
    dirs::config_dir().map(|c| c.join("autostart/dual-ai-swarm.desktop"))
}

#[cfg(target_os = "linux")]
pub fn is_enabled() -> bool {
    desktop_entry_path().map(|p| p.is_file()).unwrap_or(false)
}

#[cfg(target_os = "linux")]
pub fn set_enabled(enable: bool) -> Result<bool, String> {
    let path = desktop_entry_path().ok_or("config dir unavailable")?;
    if enable {
        let exe = current_exe_path()?;
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        let content = format!(
            "[Desktop Entry]\nType=Application\nName=Dual AI Swarm\nExec=\"{}\"\nX-GNOME-Autostart-enabled=true\n",
            exe.display()
        );
        std::fs::write(&path, content).map_err(|e| e.to_string())?;
        Ok(true)
    } else {
        let _ = std::fs::remove_file(&path);
        Ok(false)
    }
}
