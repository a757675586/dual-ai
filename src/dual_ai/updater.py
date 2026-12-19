"""Secure GitHub Releases update checker & self-upgrader for Dual AI Swarm (zero external deps).

Security invariants:
- Strictly HTTPS on allowlisted GitHub release hosts only (api.github.com, github.com,
  objects.githubusercontent.com, release-assets.githubusercontent.com).
- Verifies SHA-256 digests against the release's SHA256SUMS.txt before installing wheels
  or keeping downloaded desktop installers.
- Never overwrites uncommitted changes in a local git checkout.
- Automatically refreshes installed host plugins/skills/hooks after engine upgrade.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
from typing import Any
from urllib.parse import urlsplit

from dual_ai import __version__
from dual_ai.installer import ALL_TARGETS, install_hosts
from dual_ai.security import SecurityError, redact_secrets


GITHUB_REPO = "a757675586/dual-ai"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"
_ALLOWED_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "codeload.github.com",
    }
)
_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
_MAX_DOWNLOAD_BYTES = 160 * 1024 * 1024  # 160 MiB safety cap


def parse_semver(raw: str) -> tuple[int, int, int]:
    m = _SEMVER_RE.match(str(raw or "").strip())
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest: str, current: str = __version__) -> bool:
    return parse_semver(latest) > parse_semver(current)


def _validate_github_url(url: str) -> tuple[str, int, str]:
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme != "https":
        raise SecurityError(f"更新下载仅允许 HTTPS：{url}")
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise SecurityError(f"拒绝访问非 GitHub 官方发布域名：{host}")
    port = parsed.port or 443
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return host, port, path


def _https_get_bytes(url: str, *, timeout_sec: int = 12, max_bytes: int = 2 * 1024 * 1024, max_redirects: int = 4) -> bytes:
    cur_url = url
    ctx = ssl.create_default_context()
    for _ in range(max_redirects + 1):
        host, port, path = _validate_github_url(cur_url)
        conn = http.client.HTTPSConnection(host, port, timeout=timeout_sec, context=ctx)
        try:
            conn.request(
                "GET",
                path,
                headers={
                    "Host": host,
                    "User-Agent": f"dual-ai-swarm/{__version__}",
                    "Accept": "application/vnd.github+json, application/octet-stream, */*",
                    "Accept-Encoding": "identity",
                },
            )
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location") or ""
                resp.read(1024)
                if not loc:
                    raise RuntimeError(f"GitHub 重定向缺少 Location (HTTP {resp.status})。")
                cur_url = loc
                continue
            if resp.status != 200:
                snippet = resp.read(512).decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"GitHub 请求失败 (HTTP {resp.status})：{snippet[:140]}")
            buf = bytearray()
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise SecurityError("下载文件超出安全体积上限。")
            return bytes(buf)
        finally:
            conn.close()
    raise RuntimeError("GitHub 重定向次数过多。")


def _detect_platform_key() -> str:
    sys_name = sys.platform.lower()
    mach = platform.machine().lower()
    is_arm = "arm" in mach or "aarch64" in mach
    if sys_name.startswith("win"):
        return "windows-arm64" if is_arm else "windows-x64"
    if sys_name == "darwin":
        return "macos-arm64" if is_arm else "macos-x64"
    return "linux-arm64" if is_arm else "linux-x64"


def select_platform_assets(assets: list[dict[str, Any]], *, platform_key: str | None = None) -> dict[str, dict[str, Any] | None]:
    """Pick the best matching desktop installer, Python wheel, and SHA256SUMS asset."""
    pkey = platform_key or _detect_platform_key()
    wheel: dict[str, Any] | None = None
    checksums: dict[str, Any] | None = None
    desktop: dict[str, Any] | None = None
    desktop_score = -1

    for raw in assets or ():
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "")
        low = name.lower()
        url = str(raw.get("browser_download_url") or "")
        if not name or not url:
            continue
        item = {
            "name": name,
            "url": url,
            "size": int(raw.get("size") or 0),
        }
        if low == "sha256sums.txt":
            checksums = item
            continue
        if low.endswith(".whl") and "dual_ai_swarm" in low:
            wheel = item
            continue

        score = -1
        if pkey in ("windows-x64", "windows-arm64"):
            is_arm_asset = "arm64" in low or "aarch64" in low
            if pkey == "windows-arm64" and is_arm_asset and low.endswith((".exe", ".msi")):
                score = 110 if low.endswith("-setup.exe") else (90 if low.endswith(".msi") else 70)
            elif low.endswith("-setup.exe") and not is_arm_asset:
                score = 100
            elif low.endswith(".msi") and not is_arm_asset:
                score = 80
            elif (low.endswith("-portable.exe") or low.endswith(".exe")) and not is_arm_asset:
                score = 60
        elif pkey == "macos-arm64":
            if low.endswith(".dmg") and ("aarch64" in low or "arm64" in low):
                score = 100
            elif low.endswith(".dmg") and "universal" in low:
                score = 80
        elif pkey == "macos-x64":
            if low.endswith(".dmg") and ("x64" in low or "x86_64" in low):
                score = 100
            elif low.endswith(".dmg") and "universal" in low:
                score = 80
        else:
            if low.endswith(".appimage"):
                score = 100
            elif low.endswith(".deb"):
                score = 80
        if score > desktop_score:
            desktop_score = score
            desktop = item

    return {
        "wheel": wheel,
        "desktop": desktop,
        "checksums": checksums,
    }


def parse_sha256sums(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in str(text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", s)
        if not m:
            continue
        digest = m.group(1).lower()
        raw_name = m.group(2).strip().replace("\\", "/")
        fname = raw_name.rsplit("/", 1)[-1]
        out[fname] = digest
        # GitHub Releases normalizes spaces in uploaded asset filenames to dots
        dot_variant = fname.replace(" ", ".")
        if dot_variant != fname:
            out[dot_variant] = digest
    return out


def _detect_git_repo_root() -> Path | None:
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / ".git").exists() and (candidate / "pyproject.toml").is_file():
        return candidate
    return None


def check_for_updates(*, timeout_sec: int = 10, release_data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Check GitHub Releases for a newer version of Dual AI Swarm."""
    repo_root = _detect_git_repo_root()
    install_mode = "git_editable" if repo_root is not None else "pip_package"
    pkey = _detect_platform_key()
    try:
        if release_data is None:
            raw = _https_get_bytes(RELEASES_API_URL, timeout_sec=timeout_sec)
            data = json.loads(raw.decode("utf-8", errors="replace"))
        else:
            data = release_data
        if not isinstance(data, dict):
            raise RuntimeError("GitHub Release 返回格式异常。")
        tag = str(data.get("tag_name") or "").strip()
        latest_ver = tag.lstrip("vV") or __version__
        assets = select_platform_assets(data.get("assets") or [], platform_key=pkey)
        body = str(data.get("body") or "").strip()
        notes_lines = [ln.strip() for ln in body.splitlines() if ln.strip()][:8]
        return {
            "ok": True,
            "current_version": __version__,
            "latest_version": latest_ver,
            "tag": tag or f"v{latest_ver}",
            "update_available": is_newer_version(latest_ver, __version__),
            "published_at": str(data.get("published_at") or ""),
            "release_url": str(data.get("html_url") or RELEASES_PAGE_URL),
            "release_notes": "\n".join(notes_lines)[:600],
            "platform": pkey,
            "install_mode": install_mode,
            "assets": assets,
        }
    except Exception as exc:
        return {
            "ok": False,
            "current_version": __version__,
            "latest_version": __version__,
            "update_available": False,
            "release_url": RELEASES_PAGE_URL,
            "platform": pkey,
            "install_mode": install_mode,
            "error": redact_secrets(str(exc)),
        }


def _verify_file_sha256(data: bytes, expected_hex: str, filename: str) -> None:
    actual = hashlib.sha256(data).hexdigest().lower()
    if actual != expected_hex.lower():
        raise SecurityError(f"文件 {filename} SHA-256 校验失败，已中止安装以保障安全。")


def _fetch_checksums_map(checksums_asset: dict[str, Any] | None) -> dict[str, str]:
    if not checksums_asset or not checksums_asset.get("url"):
        return {}
    raw = _https_get_bytes(str(checksums_asset["url"]), timeout_sec=15, max_bytes=512 * 1024)
    return parse_sha256sums(raw.decode("utf-8", errors="replace"))


def _run_cmd(cmd: list[str], *, cwd: Path | None = None, timeout_sec: int = 120) -> subprocess.CompletedProcess[str]:
    kwargs: dict[str, Any] = {
        "cwd": str(cwd) if cwd else None,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout_sec,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(cmd, **kwargs)


def perform_engine_upgrade(*, check_result: dict[str, Any] | None = None) -> dict[str, Any]:
    """Upgrade the local Dual AI Swarm Python engine and refresh all installed host plugins & hooks."""
    info = check_result if isinstance(check_result, dict) else check_for_updates()
    if not info.get("ok"):
        return {"ok": False, "error": info.get("error") or "无法连接 GitHub Releases 检查更新。", "check": info}

    steps: list[str] = []
    repo_root = _detect_git_repo_root()
    if repo_root is not None and shutil.which("git"):
        branch_res = _run_cmd(["git", "symbolic-ref", "--short", "HEAD"], cwd=repo_root, timeout_sec=10)
        cur_branch = (branch_res.stdout or "").strip() if branch_res.returncode == 0 else ""
        if cur_branch != "main":
            return {
                "ok": False,
                "error": f"当前 Git 仓库位于分支 '{cur_branch or 'detached HEAD'}'（非 main），已安全中止自动 pull。",
                "check": info,
            }
        st = _run_cmd(["git", "status", "--porcelain"], cwd=repo_root, timeout_sec=15)
        if st.returncode != 0:
            return {
                "ok": False,
                "error": redact_secrets(f"无法检查 Git 工作区状态：{(st.stderr or st.stdout).strip()[:160]}"),
                "check": info,
            }
        if st.stdout.strip():
            return {
                "ok": False,
                "error": "检测到本地源码仓库存在未提交改动，已安全中止 git pull 升级（请先提交或暂存本地改动，或使用独立 pip 安装包）。",
                "check": info,
            }
        pull = _run_cmd(["git", "pull", "--ff-only", "origin", "main"], cwd=repo_root, timeout_sec=60)
        if pull.returncode != 0:
            return {
                "ok": False,
                "error": redact_secrets(f"git pull 失败：{(pull.stderr or pull.stdout).strip()[:200]}"),
                "check": info,
            }
        steps.append("已通过 git pull --ff-only 同步最新源码")
        pip_res = _run_cmd([sys.executable, "-m", "pip", "install", "--no-deps", "-e", str(repo_root)], timeout_sec=90)
        if pip_res.returncode == 0:
            steps.append("已刷新可编辑 Python 包安装")
        else:
            steps.append("源码已更新（pip 可编辑刷新跳过）")
    else:
        assets = info.get("assets") or {}
        wheel = assets.get("wheel")
        checksums_asset = assets.get("checksums")
        if wheel and wheel.get("url"):
            sums = _fetch_checksums_map(checksums_asset)
            whl_name = str(wheel["name"])
            if not sums or whl_name not in sums:
                raise SecurityError(f"发布页缺少有效的 SHA256SUMS.txt 校验记录（{whl_name}），已拒绝安装。")
            whl_bytes = _https_get_bytes(str(wheel["url"]), timeout_sec=45, max_bytes=32 * 1024 * 1024)
            _verify_file_sha256(whl_bytes, sums[whl_name], whl_name)
            steps.append(f"已通过 SHA-256 校验 {whl_name}")
            with tempfile.TemporaryDirectory(prefix="dual-ai-upgrade-") as td:
                whl_path = Path(td) / whl_name
                whl_path.write_bytes(whl_bytes)
                pip_res = _run_cmd(
                    [sys.executable, "-m", "pip", "install", "--upgrade", "--no-deps", str(whl_path)],
                    timeout_sec=120,
                )
                if pip_res.returncode != 0:
                    return {
                        "ok": False,
                        "error": redact_secrets(f"pip 升级失败：{(pip_res.stderr or pip_res.stdout).strip()[:220]}"),
                        "check": info,
                    }
            steps.append(f"已升级 Python 引擎至 {info.get('latest_version')}")
        else:
            tag = str(info.get("tag") or "main")
            if not re.fullmatch(r"[A-Za-z0-9._/-]{1,64}", tag):
                raise SecurityError(f"非法发布标签：{tag}")
            pip_res = _run_cmd(
                [sys.executable, "-m", "pip", "install", "--upgrade", f"git+https://github.com/{GITHUB_REPO}.git@{tag}"],
                timeout_sec=150,
            )
            if pip_res.returncode != 0:
                return {
                    "ok": False,
                    "error": redact_secrets(f"pip Git 升级失败：{(pip_res.stderr or pip_res.stdout).strip()[:220]}"),
                    "check": info,
                }
            steps.append(f"已从 GitHub 标签 {tag} 升级 Python 引擎")

    # Refresh previously installed host targets using a FRESH subprocess so upgraded templates take effect!
    refresh_targets = list(ALL_TARGETS)
    try:
        from dual_ai.config import get_dual_ai_home

        mpath = get_dual_ai_home() / "install_manifest.json"
        if mpath.is_file():
            mdata = json.loads(mpath.read_text(encoding="utf-8"))
            saved_t = [str(t) for t in (mdata.get("targets") or []) if str(t) in ALL_TARGETS]
            if saved_t:
                refresh_targets = saved_t
    except Exception:
        pass
    inst_res = _run_cmd(
        [sys.executable, "-B", "-X", "utf8", "-m", "dual_ai", "install", "--targets", ",".join(refresh_targets)],
        timeout_sec=45,
    )
    if inst_res.returncode != 0:
        install_hosts(refresh_targets)
    steps.append("已同步更新已安装的插件、hooks.json 与宿主技能")

    # Restart local gateway cleanly if currently running so it picks up the upgraded code
    try:
        from dual_ai.gateway import get_gateway_runtime_status, run_gateway_action

        rt = get_gateway_runtime_status()
        if (rt.get("gateway") or {}).get("running"):
            run_gateway_action("restart")
            steps.append("已热重启本地代理网关")
    except Exception:
        pass

    return {
        "ok": True,
        "upgraded_to": info.get("latest_version"),
        "steps": steps,
        "restart_hint": "引擎与插件已升级完成；在 Antigravity 面板重载或重连 MCP 即可生效。",
        "check": info,
    }


def download_desktop_update(*, check_result: dict[str, Any] | None = None, dest_dir: Path | None = None) -> dict[str, Any]:
    """Download and SHA-256 verify the matching platform desktop installer into ~/Downloads."""
    info = check_result if isinstance(check_result, dict) else check_for_updates()
    if not info.get("ok"):
        return {"ok": False, "error": info.get("error") or "无法连接 GitHub Releases。"}
    assets = info.get("assets") or {}
    desktop = assets.get("desktop")
    if not desktop or not desktop.get("url"):
        return {
            "ok": False,
            "error": "当前发布页未找到匹配本机系统的桌面端安装包，请前往 GitHub Releases 页面手动下载。",
            "release_url": info.get("release_url") or RELEASES_PAGE_URL,
        }
    fname = Path(str(desktop["name"])).name
    sums = _fetch_checksums_map(assets.get("checksums"))
    if not sums or fname not in sums:
        raise SecurityError(f"发布页缺少有效的 SHA256SUMS.txt 校验记录（{fname}），已拒绝保存安装包。")
    raw = _https_get_bytes(str(desktop["url"]), timeout_sec=120, max_bytes=_MAX_DOWNLOAD_BYTES)
    _verify_file_sha256(raw, sums[fname], fname)
    verified = True

    out_dir = dest_dir or (Path.home() / "Downloads")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / fname
    tmp = out_path.with_name(f".{out_path.name}.{os.getpid()}.{hashlib.sha256(raw[:64]).hexdigest()[:6]}.part")
    try:
        tmp.write_bytes(raw)
        tmp.replace(out_path)
        if os.name != "nt" and fname.lower().endswith(".appimage"):
            os.chmod(out_path, 0o755)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return {
        "ok": True,
        "path": str(out_path),
        "filename": fname,
        "bytes": len(raw),
        "sha256": sums[fname],
        "sha256_verified": verified,
        "version": info.get("latest_version"),
        "release_url": info.get("release_url") or RELEASES_PAGE_URL,
    }
