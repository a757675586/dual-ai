"""Native always-on-top floating desktop overlay launcher for Dual AI Swarm HUD.

Fallback hierarchy (zero mandatory GUI deps):
1. `pywebview` (optional): True frameless always-on-top WebView2/WebKit/GTK floating window
   with seamless expand <-> 15s auto-collapse corner capsule transitions and live auto-wake.
2. Chromium/Edge `--app=` frameless desktop window + Win32 `HWND_TOPMOST` pin (zero pip deps!).
3. Standard browser / headless SSE server (`http://127.0.0.1:4299`).
"""
from __future__ import annotations

import argparse
import ctypes
import http.client
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any
import webbrowser

from dual_ai.config import DEFAULT_HUD_PORT, load_config
from dual_ai.events import read_hud_state
from dual_ai.hud.server import HudServer


FULL_W, FULL_H = 1080, 760
PILL_W, PILL_H = 276, 56
MARGIN = 22


def _get_screen_size() -> tuple[int, int]:
    if os.name == "nt":
        try:
            user32 = ctypes.windll.user32
            return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
        except Exception:
            pass
    return 1920, 1080


def _find_chromium_app_browser() -> str | None:
    if os.name == "nt":
        candidates = [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ]
        for p in candidates:
            if Path(p).is_file():
                return p
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _win32_pin_topmost_by_title(title_substr: str, *, wake: bool = True) -> bool:
    """Best-effort Win32 HWND_TOPMOST pin for Edge/Chrome --app overlay without stealing typing focus."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        matched: list[int] = []

        def _enum(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if title_substr.lower() in buf.value.lower():
                    matched.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(_enum), 0)
        if not matched:
            return False
        hwnd = matched[0]
        HWND_TOPMOST = -1
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOACTIVATE = 0x0010
        SWP_SHOWWINDOW = 0x0040
        if wake:
            user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
        return True
    except Exception:
        return False


def _win32_resize_overlay(title_substr: str, width: int, height: int, *, corner: bool = False) -> bool:
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        matched: list[int] = []

        def _enum(hwnd: int, _lparam: int) -> bool:
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if title_substr.lower() in buf.value.lower():
                    matched.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(_enum), 0)
        if not matched:
            return False
        hwnd = matched[0]
        sw, sh = _get_screen_size()
        x = max(MARGIN, sw - width - MARGIN) if corner else max(MARGIN, (sw - width) // 2)
        y = max(MARGIN, sh - height - MARGIN - 48) if corner else max(MARGIN, (sh - height) // 2)
        HWND_TOPMOST = -1
        SWP_NOACTIVATE = 0x0010
        SWP_SHOWWINDOW = 0x0040
        user32.ShowWindow(hwnd, 4)
        user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, width, height, SWP_NOACTIVATE | SWP_SHOWWINDOW)
        return True
    except Exception:
        return False


def _is_hud_alive(host: str, port: int, timeout: float = 0.25) -> bool:
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", "/api/health", headers={"Host": f"{host}:{port}"})
        resp = conn.getresponse()
        resp.read(128)
        return resp.status == 200
    except Exception:
        return False
    finally:
        conn.close()


def spawn_detached_overlay(*, port: int = DEFAULT_HUD_PORT, mode: str = "auto", wait_ready_sec: float = 2.5) -> bool:
    """Spawn `dual_ai.hud.overlay` as a detached GUI background process and wait briefly for readiness."""
    if _is_hud_alive("127.0.0.1", port):
        return True
    executable = sys.executable
    if os.name == "nt":
        # Prefer pythonw.exe on Windows so native WinForms/WebView2 launches cleanly without a console flash
        cand = Path(sys.executable).with_name("pythonw.exe")
        if cand.is_file():
            executable = str(cand)
    cmd = [executable, "-m", "dual_ai.hud.overlay", "--port", str(port), "--mode", mode]
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        CREATE_NO_WINDOW = 0x08000000
        # Never combine DETACHED_PROCESS with CREATE_NO_WINDOW (mutually exclusive on Win32).
        # Explicitly force SW_SHOWNORMAL so hidden parent terminals/IDEs never hide the GUI window!
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 1  # SW_SHOWNORMAL
        kwargs["startupinfo"] = si
        kwargs["creationflags"] = CREATE_NEW_PROCESS_GROUP | (0 if executable.lower().endswith("pythonw.exe") else CREATE_NO_WINDOW)
    else:
        kwargs["start_new_session"] = True

    try:
        subprocess.Popen(cmd, **kwargs)
    except Exception:
        return False

    deadline = time.monotonic() + wait_ready_sec
    while time.monotonic() < deadline:
        if _is_hud_alive("127.0.0.1", port):
            return True
        time.sleep(0.1)
    return False


def _run_pywebview_overlay(port: int, start_collapsed: bool = False) -> None:
    import webview  # type: ignore[import-not-found]

    sw, sh = _get_screen_size()
    init_w, init_h = (PILL_W, PILL_H) if start_collapsed else (FULL_W, FULL_H)
    init_x = max(MARGIN, sw - init_w - MARGIN) if start_collapsed else max(MARGIN, (sw - init_w) // 2)
    init_y = max(MARGIN, sh - init_h - MARGIN - 48) if start_collapsed else max(MARGIN, (sh - init_h) // 2)

    state = {"window": None, "collapsed": start_collapsed, "pinned": False}

    def _force_win32_show(win: Any, *, width: int, height: int, x: int, y: int) -> None:
        """Override any inherited SW_HIDE from hidden IDE/PowerShell parent processes."""
        if os.name != "nt":
            return
        try:
            native = getattr(win, "native", None)
            hwnd = int(native.Handle.ToInt64()) if native is not None and getattr(native, "Handle", None) is not None else 0
            if not hwnd:
                hwnd = int(ctypes.windll.user32.FindWindowW(None, "Dual AI · SWARM") or 0)
            if hwnd:
                user32 = ctypes.windll.user32
                HWND_TOPMOST = -1
                SWP_SHOWWINDOW = 0x0040
                SWP_NOACTIVATE = 0x0010
                user32.ShowWindow(hwnd, 5)  # SW_SHOW
                user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, width, height, SWP_SHOWWINDOW | SWP_NOACTIVATE)
        except Exception:
            pass

    class OverlayBridge:
        def collapse_to_pill(self) -> dict[str, Any]:
            win = state["window"]
            if win is not None:
                cur_sw, cur_sh = _get_screen_size()
                px = max(MARGIN, cur_sw - PILL_W - MARGIN)
                py = max(MARGIN, cur_sh - PILL_H - MARGIN - 48)
                win.resize(PILL_W, PILL_H)
                win.move(px, py)
                _force_win32_show(win, width=PILL_W, height=PILL_H, x=px, y=py)
                state["collapsed"] = True
            return {"collapsed": True}

        def expand_full(self) -> dict[str, Any]:
            win = state["window"]
            if win is not None:
                cur_sw, cur_sh = _get_screen_size()
                ex = max(MARGIN, (cur_sw - FULL_W) // 2)
                ey = max(MARGIN, (cur_sh - FULL_H) // 2)
                win.show()
                win.resize(FULL_W, FULL_H)
                win.move(ex, ey)
                _force_win32_show(win, width=FULL_W, height=FULL_H, x=ex, y=ey)
                state["collapsed"] = False
            return {"collapsed": False}

        def set_pinned(self, pinned: bool) -> dict[str, Any]:
            state["pinned"] = bool(pinned)
            win = state["window"]
            if win is not None:
                try:
                    win.on_top = True
                except Exception:
                    pass
            return {"pinned": state["pinned"]}

        def close_app(self) -> None:
            win = state["window"]
            if win is not None:
                win.destroy()

    bridge = OverlayBridge()

    def _on_event(ev: dict[str, Any]) -> None:
        if ev.get("type") == "run.started" and state["collapsed"]:
            try:
                bridge.expand_full()
            except Exception:
                pass

    def _on_window_cmd(action: str, body: dict[str, Any]) -> dict[str, Any]:
        if action == "collapse":
            return bridge.collapse_to_pill()
        if action == "expand":
            return bridge.expand_full()
        if action == "pin":
            return bridge.set_pinned(bool(body.get("pinned", True)))
        if action == "close":
            threading.Timer(0.1, bridge.close_app).start()
            return {"closing": True}
        return {}

    server = HudServer(port=port, on_event=_on_event, on_window_cmd=_on_window_cmd).start()
    try:
        win = webview.create_window(
            "Dual AI · SWARM",
            url=f"{server.tokenized_url}&overlay=1&native=pywebview",
            js_api=bridge,
            width=init_w,
            height=init_h,
            x=init_x,
            y=init_y,
            frameless=True,
            easy_drag=False,
            on_top=True,
            resizable=True,
            background_color="#080a10",
        )
        state["window"] = win

        def _on_started(w: Any) -> None:
            for delay in (0.15, 0.5, 1.2):
                time.sleep(delay)
                try:
                    w.show()
                    _force_win32_show(w, width=init_w, height=init_h, x=init_x, y=init_y)
                except Exception:
                    pass

        webview.start(_on_started, win, debug=False)
    finally:
        server.stop()


def _run_app_window_overlay(port: int, open_browser: bool = True) -> None:
    app_proc: dict[str, subprocess.Popen[Any] | None] = {"proc": None}

    def _launch_app_window(url: str) -> None:
        browser = _find_chromium_app_browser()
        if browser:
            sw, sh = _get_screen_size()
            x = max(MARGIN, (sw - FULL_W) // 2)
            y = max(MARGIN, (sh - FULL_H) // 2)
            profile_dir = Path.home() / ".dual-ai" / "hud-app-profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                browser,
                f"--app={url}&overlay=1",
                f"--user-data-dir={profile_dir}",
                f"--window-size={FULL_W},{FULL_H}",
                f"--window-position={x},{y}",
                "--no-first-run",
                "--no-default-browser-check",
            ]
            app_proc["proc"] = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(25):
                time.sleep(0.2)
                if _win32_pin_topmost_by_title("Dual AI", wake=True):
                    break
        elif open_browser:
            webbrowser.open(f"{url}&overlay=1")

    def _on_event(ev: dict[str, Any]) -> None:
        if ev.get("type") == "run.started":
            if not _win32_pin_topmost_by_title("Dual AI", wake=True):
                if app_proc["proc"] is None or app_proc["proc"].poll() is not None:
                    threading.Thread(target=_launch_app_window, args=(server.tokenized_url,), daemon=True).start()

    def _on_window_cmd(action: str, _body: dict[str, Any]) -> dict[str, Any]:
        if action == "collapse":
            ok = _win32_resize_overlay("Dual AI", PILL_W + 24, PILL_H + 38, corner=True)
            return {"collapsed": ok}
        if action == "expand":
            ok = _win32_resize_overlay("Dual AI", FULL_W, FULL_H, corner=False)
            return {"collapsed": not ok}
        if action == "pin":
            _win32_pin_topmost_by_title("Dual AI", wake=False)
            return {"pinned": True}
        return {}

    server = HudServer(port=port, on_event=_on_event, on_window_cmd=_on_window_cmd).start()
    try:
        if open_browser:
            threading.Thread(target=_launch_app_window, args=(server.tokenized_url,), daemon=True).start()
        print(f"[dual-ai-hud] Running on {server.tokenized_url} (Ctrl+C to stop)", flush=True)
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()


def launch_hud(*, port: int | None = None, mode: str = "auto", start_collapsed: bool = False) -> None:
    cfg = load_config()
    hud_cfg = cfg.get("hud") or {}
    target_port = int(port or hud_cfg.get("port") or DEFAULT_HUD_PORT)
    chosen_mode = (mode or hud_cfg.get("overlay_mode") or "auto").lower()

    if _is_hud_alive("127.0.0.1", target_port):
        if chosen_mode != "headless":
            if not _win32_pin_topmost_by_title("Dual AI", wake=True):
                st = read_hud_state() or {}
                tok = st.get("token", "")
                webbrowser.open(f"http://127.0.0.1:{target_port}/?token={tok}&overlay=1")
        return

    has_pywebview = importlib.util.find_spec("webview") is not None
    if chosen_mode == "pywebview" or (chosen_mode == "auto" and has_pywebview):
        _run_pywebview_overlay(target_port, start_collapsed=start_collapsed)
        return
    if chosen_mode in ("auto", "app_window"):
        _run_app_window_overlay(target_port, open_browser=True)
        return
    if chosen_mode == "browser":
        server = HudServer(port=target_port).start()
        try:
            webbrowser.open(server.tokenized_url)
            print(f"[dual-ai-hud] Browser HUD running on {server.tokenized_url} (Ctrl+C to stop)", flush=True)
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            pass
        finally:
            server.stop()
        return

    # headless SSE daemon only
    server = HudServer(port=target_port).start()
    try:
        print(f"[dual-ai-hud] Headless SSE HUD running on {server.tokenized_url}", flush=True)
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Launch the Dual AI Swarm floating desktop HUD.")
    parser.add_argument("--port", type=int, default=None, help="Localhost port (default: 4299)")
    parser.add_argument(
        "--mode",
        choices=("auto", "pywebview", "app_window", "browser", "headless"),
        default="auto",
        help="Window presentation mode",
    )
    parser.add_argument("--collapsed", action="store_true", help="Start docked as a corner mini-capsule")
    args = parser.parse_args(argv)
    launch_hud(port=args.port, mode=args.mode, start_collapsed=args.collapsed)


if __name__ == "__main__":
    main()
