"""Secure GitHub Releases update checker, component inventory & self-upgrader for Dual AI Swarm (pure stdlib).

Security invariants:
- Strictly HTTPS on allowlisted GitHub release hosts only (api.github.com, github.com,
  objects.githubusercontent.com, release-assets.githubusercontent.com, codeload.github.com).
- Respects HTTPS_PROXY / HTTP_PROXY / NO_PROXY / OS system proxies via stdlib urllib.request
  without ever disabling TLS certificate verification.
- Optional GH_TOKEN / GITHUB_TOKEN is sent ONLY to api.github.com via unredirected headers and
  stripped on every redirect hop.
- Streams downloads directly to temporary `.part` files with incremental SHA-256 hashing and
  strict byte caps, verifying against SHA256SUMS.txt before atomic replacement.
- Never falls back to unverified `git+https://` installs when a release lacks a signed/hashed wheel.
- Refuses downgrades by default and uses a cross-process lock to prevent concurrent upgrades.
- Never overwrites uncommitted changes in a local git checkout, while still allowing independent
  sync/repair of installed host plugins and local gateway restarts.
"""
from __future__ import annotations

from contextlib import contextmanager
import email.parser
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
import urllib.request
import uuid
import zipfile

from dual_ai import __version__
from dual_ai.config import cross_process_lock, get_dual_ai_home, load_config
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
_SEMVER_RE = re.compile(r"^v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
_MAX_METADATA_BYTES = 2 * 1024 * 1024  # 2 MiB
_MAX_CHECKSUMS_BYTES = 512 * 1024      # 512 KiB
_MAX_WHEEL_BYTES = 32 * 1024 * 1024    # 32 MiB
_MAX_DOWNLOAD_BYTES = 160 * 1024 * 1024  # 160 MiB safety cap
_RELEASE_CACHE_TTL_SEC = 300.0
_STREAM_CHUNK_BYTES = 256 * 1024
_UPGRADE_LOCK_LOCAL = threading.local()


class _RateLimitError(RuntimeError):
    def __init__(self, message: str, *, reset_ts: int | None = None, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.reset_ts = reset_ts
        self.retry_after = retry_after


def _parse_semver_strict(raw: str) -> tuple[int, int, int, int, tuple[tuple[int, int | str], ...]] | None:
    """Parse strict SemVer (with optional prerelease ordering). Returns None for invalid strings."""
    m = _SEMVER_RE.match(str(raw or "").strip())
    if not m:
        return None
    maj, mn, pat = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre_raw = m.group(4)
    if not pre_raw:
        return (maj, mn, pat, 1, ())
    pre_parts: list[tuple[int, int | str]] = []
    for tok in pre_raw.split("."):
        if tok.isdigit() and len(tok) <= 9:
            pre_parts.append((0, int(tok)))
        else:
            pre_parts.append((1, tok.lower()))
    return (maj, mn, pat, 0, tuple(pre_parts))


def parse_semver(raw: str) -> tuple[int, int, int]:
    strict = _parse_semver_strict(raw)
    if strict is None:
        return (0, 0, 0)
    return (strict[0], strict[1], strict[2])


def is_newer_version(latest: str, current: str = __version__) -> bool:
    lat_s = _parse_semver_strict(latest)
    cur_s = _parse_semver_strict(current)
    if lat_s is None or cur_s is None:
        return False
    return lat_s > cur_s


def is_older_version(candidate: str, current: str = __version__) -> bool:
    cand_s = _parse_semver_strict(candidate)
    cur_s = _parse_semver_strict(current)
    if cand_s is None or cur_s is None:
        return False
    return cand_s < cur_s


def get_private_updates_dir() -> Path:
    """App-private update staging directory shared by Python updater and Tauri desktop."""
    d = get_dual_ai_home() / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _release_cache_path(*, create: bool = True) -> Path:
    d = get_dual_ai_home() / "cache"
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d / "release_check.json"


def _validate_github_url(url: str) -> tuple[str, int, str]:
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme != "https":
        raise SecurityError(f"更新下载仅允许 HTTPS：{url}")
    if parsed.username or parsed.password:
        raise SecurityError("更新 URL 不允许包含内嵌凭据。")
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise SecurityError(f"拒绝访问非 GitHub 官方发布域名：{host}")
    port = parsed.port or 443
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return host, port, path


def _optional_github_token() -> str:
    for env_key in ("GH_TOKEN", "GITHUB_TOKEN"):
        val = str(os.environ.get(env_key) or "").strip()
        if val:
            return val
    return ""


class _SafeGitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler that enforces HTTPS + GitHub host allowlist and strips auth headers on every hop."""

    max_redirections = 5

    def __init__(self, *, max_redirects: int = 5) -> None:
        super().__init__()
        self.max_redirections = max(0, int(max_redirects))

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self.max_redirections <= 0:
            raise SecurityError("当前请求已禁止 HTTP 重定向。")
        resolved = urljoin(req.full_url, str(newurl or "").strip())
        _validate_github_url(resolved)
        same_origin = (urlsplit(resolved).netloc or "").lower() == (urlsplit(req.full_url).netloc or "").lower()
        new_headers: dict[str, str] = {}
        for k, v in req.header_items():
            kl = k.lower()
            if kl in ("authorization", "cookie", "proxy-authorization", "host", "content-length", "content-type"):
                continue
            if not same_origin and kl in ("if-none-match", "if-modified-since"):
                continue
            new_headers[k] = v
        new_req = urllib.request.Request(resolved, headers=new_headers, method="GET")
        return new_req


def _build_safe_opener(*, max_redirects: int = 5) -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context()
    return urllib.request.build_opener(
        urllib.request.ProxyHandler(),
        urllib.request.HTTPSHandler(context=ctx),
        _SafeGitHubRedirectHandler(max_redirects=max_redirects),
    )


def _make_github_request(url: str, *, etag: str | None = None, allow_token: bool = False) -> urllib.request.Request:
    host, _, _ = _validate_github_url(url)
    headers = {
        "User-Agent": f"dual-ai-swarm/{__version__}",
        "Accept": "application/vnd.github+json, application/octet-stream, */*",
        "Accept-Encoding": "identity",
    }
    if etag:
        headers["If-None-Match"] = etag
    req = urllib.request.Request(url, headers=headers, method="GET")
    if allow_token and host == "api.github.com":
        tok = _optional_github_token()
        if tok:
            req.add_unredirected_header("Authorization", f"Bearer {tok}")
    return req


def _parse_rate_limit_headers(headers: Any) -> tuple[int | None, int | None]:
    reset_ts: int | None = None
    retry_after: int | None = None
    try:
        raw_reset = headers.get("X-RateLimit-Reset") if headers else None
        if raw_reset is not None and str(raw_reset).strip().isdigit():
            reset_ts = int(str(raw_reset).strip())
    except Exception:
        pass
    try:
        raw_retry = headers.get("Retry-After") if headers else None
        if raw_retry is not None and str(raw_retry).strip().isdigit():
            retry_after = int(str(raw_retry).strip())
    except Exception:
        pass
    return reset_ts, retry_after


def _https_get_with_meta(
    url: str,
    *,
    timeout_sec: int = 12,
    max_bytes: int = _MAX_METADATA_BYTES,
    etag: str | None = None,
    allow_token: bool = False,
    max_redirects: int = 5,
) -> dict[str, Any]:
    _validate_github_url(url)
    opener = _build_safe_opener() if max_redirects == 5 else _build_safe_opener(max_redirects=max_redirects)
    req = _make_github_request(url, etag=etag, allow_token=allow_token)
    try:
        with opener.open(req, timeout=timeout_sec) as resp:
            final_url = resp.geturl()
            _validate_github_url(final_url)
            status = int(getattr(resp, "status", 200) or 200)
            if status != 200:
                raise RuntimeError(f"GitHub 返回非预期状态码 (HTTP {status})。")
            cl_raw = resp.headers.get("Content-Length") if resp.headers else None
            declared_len: int | None = None
            if cl_raw and str(cl_raw).strip().isdigit():
                declared_len = int(str(cl_raw).strip())
                if declared_len > max_bytes:
                    raise SecurityError("下载文件声明体积超出安全上限。")
            buf = bytearray()
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise SecurityError("下载文件超出安全体积上限。")
            if declared_len is not None and len(buf) != declared_len:
                raise RuntimeError(f"下载响应被截断（实收 {len(buf)} / 声明 {declared_len} 字节）。")
            return {
                "status": status,
                "not_modified": False,
                "etag": str(resp.headers.get("ETag") or "").strip() if resp.headers else "",
                "data": bytes(buf),
                "final_url": final_url,
            }
    except HTTPError as exc:
        if exc.code == 304:
            if not etag:
                raise RuntimeError("未发送条件请求头却收到 HTTP 304 响应。") from exc
            resp_etag = str(exc.headers.get("ETag") or "").strip() if exc.headers else ""
            return {"status": 304, "not_modified": True, "etag": resp_etag or etag, "data": b"", "final_url": url}
        snippet = ""
        try:
            snippet = exc.read(512).decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        reset_ts, retry_after = _parse_rate_limit_headers(exc.headers)
        remaining = str(exc.headers.get("X-RateLimit-Remaining") or "").strip() if exc.headers else ""
        if exc.code == 429 or (exc.code == 403 and (remaining == "0" or "rate limit" in snippet.lower())):
            wait_hint = ""
            if retry_after is not None:
                wait_hint = f"请在约 {retry_after} 秒后重试"
            elif reset_ts is not None:
                delta = max(1, int(reset_ts - time.time()))
                wait_hint = f"请在约 {delta} 秒后重试"
            msg = f"GitHub API 触发请求限流（HTTP {exc.code}）{('，' + wait_hint) if wait_hint else ''}，可配置 GH_TOKEN 提升额度。"
            raise _RateLimitError(msg, reset_ts=reset_ts, retry_after=retry_after) from exc
        raise RuntimeError(f"GitHub 请求失败 (HTTP {exc.code})：{snippet[:140]}") from exc
    except URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, SecurityError):
            raise reason
        raise RuntimeError(f"无法连接 GitHub（请检查网络或代理设置）：{redact_secrets(str(reason))[:180]}") from exc


def _https_get_bytes(url: str, *, timeout_sec: int = 12, max_bytes: int = _MAX_METADATA_BYTES, max_redirects: int = 4) -> bytes:
    """Backward-compatible bounded HTTPS GET helper."""
    res = _https_get_with_meta(
        url,
        timeout_sec=timeout_sec,
        max_bytes=max_bytes,
        allow_token=("api.github.com" in url),
        max_redirects=max_redirects,
    )
    return bytes(res.get("data") or b"")


def _https_download_to_part(
    url: str,
    part_path: Path,
    *,
    timeout_sec: int = 120,
    max_bytes: int = _MAX_DOWNLOAD_BYTES,
) -> tuple[str, int]:
    """Stream a GitHub release asset to `part_path` with incremental SHA-256 and strict byte cap."""
    _validate_github_url(url)
    opener = _build_safe_opener()
    req = _make_github_request(url, allow_token=False)
    hasher = hashlib.sha256()
    total = 0
    try:
        with opener.open(req, timeout=timeout_sec) as resp:
            final_url = resp.geturl()
            _validate_github_url(final_url)
            status = int(getattr(resp, "status", 200) or 200)
            if status != 200:
                raise RuntimeError(f"下载资产返回非完整状态码 (HTTP {status})。")
            cl_raw = resp.headers.get("Content-Length") if resp.headers else None
            declared: int | None = None
            if cl_raw and str(cl_raw).strip().isdigit():
                declared = int(str(cl_raw).strip())
                if declared > max_bytes:
                    raise SecurityError("下载文件声明体积超出安全上限。")
                try:
                    free_bytes = shutil.disk_usage(part_path.parent).free
                    if declared + 16 * 1024 * 1024 > free_bytes:
                        raise RuntimeError("磁盘可用空间不足，无法下载更新安装包。")
                except OSError:
                    pass
            with part_path.open("wb") as fh:
                while True:
                    chunk = resp.read(_STREAM_CHUNK_BYTES)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise SecurityError("下载文件超出安全体积上限。")
                    hasher.update(chunk)
                    fh.write(chunk)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            if declared is not None and total != declared:
                raise RuntimeError(f"安装包下载不完整（实收 {total} / 声明 {declared} 字节）。")
        return hasher.hexdigest().lower(), total
    except HTTPError as exc:
        part_path.unlink(missing_ok=True)
        snippet = ""
        try:
            snippet = exc.read(512).decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        raise RuntimeError(f"下载资产失败 (HTTP {exc.code})：{snippet[:140]}") from exc
    except URLError as exc:
        part_path.unlink(missing_ok=True)
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, SecurityError):
            raise reason
        raise RuntimeError(f"下载连接中断（请检查网络或代理设置）：{redact_secrets(str(reason))[:180]}") from exc
    except Exception:
        part_path.unlink(missing_ok=True)
        raise


def _detect_platform_key() -> str:
    sys_name = sys.platform.lower()
    mach = platform.machine().lower()
    is_arm = "arm" in mach or "aarch64" in mach
    if sys_name.startswith("win"):
        return "windows-arm64" if is_arm else "windows-x64"
    if sys_name == "darwin":
        return "macos-arm64" if is_arm else "macos-x64"
    return "linux-arm64" if is_arm else "linux-x64"


def select_platform_assets(
    assets: list[dict[str, Any]],
    *,
    platform_key: str | None = None,
    desktop_flavor: str = "",
) -> dict[str, dict[str, Any] | None]:
    """Pick the best matching desktop installer (flavor-aware), Python wheel, and SHA256SUMS asset."""
    pkey = platform_key or _detect_platform_key()
    flavor = str(desktop_flavor or "").strip().lower()
    wheel: dict[str, Any] | None = None
    checksums: dict[str, Any] | None = None
    checksums_sig: dict[str, Any] | None = None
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
        if low == "sha256sums.txt.minisig":
            checksums_sig = item
            continue
        if low.endswith(".whl") and low.startswith("dual_ai_swarm-") and wheel is None:
            wheel = item
            continue

        score = -1
        if pkey in ("windows-x64", "windows-arm64"):
            is_arm_asset = "arm64" in low or "aarch64" in low
            if pkey == "windows-x64" and is_arm_asset:
                continue
            if pkey == "windows-arm64" and not is_arm_asset and ("x64" in low or "x86_64" in low or "amd64" in low):
                continue
            arch_bonus = 20 if (pkey == "windows-arm64" and is_arm_asset) else 0
            if low.endswith("-setup.exe"):
                score = (130 if flavor == "nsis" else 100) + arch_bonus
            elif low.endswith(".msi"):
                score = (130 if flavor == "msi" else 80) + arch_bonus
            elif low.endswith("-portable.exe") or low.endswith(".exe"):
                score = (130 if flavor == "portable" else 60) + arch_bonus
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
            is_arm_asset = "arm64" in low or "aarch64" in low
            is_x64_asset = "amd64" in low or "x86_64" in low or "x64" in low
            if pkey == "linux-x64" and is_arm_asset:
                continue
            if pkey == "linux-arm64" and is_x64_asset and not is_arm_asset:
                continue
            if low.endswith(".appimage"):
                score = 130 if flavor == "appimage" else 100
            elif low.endswith(".deb"):
                score = 130 if flavor == "deb" else 80
        if score > desktop_score:
            desktop_score = score
            desktop = item

    return {
        "wheel": wheel,
        "desktop": desktop,
        "checksums": checksums,
        "checksums_sig": checksums_sig,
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
        if fname in out and out[fname] != digest:
            raise SecurityError(f"SHA256SUMS.txt 存在冲突摘要记录（{fname}），已中止校验。")
        out[fname] = digest
        dot_variant = fname.replace(" ", ".")
        if dot_variant != fname:
            if dot_variant in out and out[dot_variant] != digest:
                raise SecurityError(f"SHA256SUMS.txt 存在冲突别名摘要记录（{dot_variant}），已中止校验。")
            out[dot_variant] = digest
    return out


def _detect_git_repo_root() -> Path | None:
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / ".git").exists() and (candidate / "pyproject.toml").is_file():
        return candidate
    return None


def _read_disk_engine_version() -> tuple[str, str]:
    """Read the actual on-disk dual_ai version so long-lived MCP/HUD processes detect post-upgrade drift."""
    init_file = Path(__file__).resolve().parent / "__init__.py"
    if init_file.is_file():
        try:
            txt = init_file.read_text(encoding="utf-8", errors="replace")
            m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', txt, re.M)
            if m:
                return m.group(1).strip(), ("git_editable" if _detect_git_repo_root() else "disk_module")
        except OSError:
            pass
    try:
        return importlib.metadata.version("dual-ai-swarm"), "metadata"
    except Exception:
        return __version__, "loaded"


def _detect_installed_host_targets(*, home: Path | None = None) -> dict[str, Any]:
    """Detect installed host targets by combining disk presence with install_manifest.json."""
    h = home or Path.home()
    probes: dict[str, Path] = {
        "antigravity": h / ".gemini" / "config" / "skills" / "dual-ai" / "SKILL.md",
        "antigravity-plugin": h / ".gemini" / "config" / "plugins" / "dual-ai-swarm" / "plugin.json",
        "codex": h / ".codex" / "skills" / "dual-ai" / "SKILL.md",
        "claude": h / ".claude" / "skills" / "dual-ai" / "SKILL.md",
        "gemini": h / ".gemini" / "skills" / "dual-ai" / "SKILL.md",
        "mcp": get_dual_ai_home() / "mcp-snippet.json",
    }
    present_targets: list[str] = []
    plugin_version = ""
    plugin_path = probes["antigravity-plugin"]
    for tgt, p in probes.items():
        if p.is_file():
            present_targets.append(tgt)
            if tgt == "antigravity-plugin":
                try:
                    pdata = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(pdata, dict):
                        plugin_version = str(pdata.get("version") or "").strip()
                except Exception:
                    plugin_version = ""

    manifest_targets: list[str] = []
    try:
        mpath = get_dual_ai_home() / "install_manifest.json"
        if mpath.is_file():
            mdata = json.loads(mpath.read_text(encoding="utf-8", errors="replace"))
            for t in (mdata.get("targets") or ()):
                ts = str(t)
                if ts in ALL_TARGETS and ts not in manifest_targets:
                    manifest_targets.append(ts)
    except Exception:
        pass

    # Refresh only targets that are actually present on disk (do not reinstall targets the user manually removed!)
    active_targets = [t for t in ALL_TARGETS if t in present_targets]
    return {
        "present_targets": active_targets,
        "manifest_targets": manifest_targets,
        "plugin_installed": "antigravity-plugin" in present_targets,
        "plugin_version": plugin_version,
        "plugin_path": str(plugin_path) if plugin_path.is_file() else "",
    }


def _read_windows_pe_version(exe_path: Path) -> str:
    """Read compiled FileVersion (major.minor.patch) from a Windows PE executable using pure stdlib ctypes."""
    if os.name != "nt" or not exe_path.is_file():
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        ver = ctypes.windll.version
        p_str = str(exe_path)
        size = ver.GetFileVersionInfoSizeW(p_str, None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(p_str, 0, size, buf):
            return ""
        lp = ctypes.c_void_p()
        u_len = wintypes.UINT()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(lp), ctypes.byref(u_len)):
            return ""

        class _VSFixedFileInfo(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD),
                ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD),
                ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD),
                ("dwProductVersionLS", wintypes.DWORD),
            ]

        ffi = ctypes.cast(lp, ctypes.POINTER(_VSFixedFileInfo)).contents
        if ffi.dwSignature != 0xFEEF04BD:
            return ""
        major = (ffi.dwFileVersionMS >> 16) & 0xFFFF
        minor = ffi.dwFileVersionMS & 0xFFFF
        patch = (ffi.dwFileVersionLS >> 16) & 0xFFFF
        if (major, minor, patch) == (0, 0, 0):
            return ""
        return f"{major}.{minor}.{patch}"
    except Exception:
        return ""


def _detect_installed_desktop_component() -> dict[str, Any]:
    """Auto-detect installed Dual AI Swarm desktop app version & flavor even when called from CLI/MCP/HUD."""
    if sys.platform.startswith("win"):
        candidates: list[tuple[Path, str, str]] = []  # (exe_path, reg_version, flavor_hint)
        try:
            import winreg

            for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for sub in (
                    r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Dual AI Swarm",
                    r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Dual AI Swarm",
                ):
                    try:
                        with winreg.OpenKey(root, sub) as sk:
                            reg_ver = ""
                            inst_loc = ""
                            try:
                                reg_ver = str(winreg.QueryValueEx(sk, "DisplayVersion")[0] or "").strip()
                            except OSError:
                                pass
                            try:
                                inst_loc = str(winreg.QueryValueEx(sk, "InstallLocation")[0] or "").strip().strip('"')
                            except OSError:
                                pass
                            if inst_loc:
                                exe_p = Path(inst_loc) / "dual-ai-swarm.exe"
                                flv = "nsis" if (Path(inst_loc) / "uninstall.exe").is_file() else (
                                    "msi" if "program files" in inst_loc.lower() else "portable"
                                )
                                candidates.append((exe_p, reg_ver, flv))
                    except OSError:
                        continue
        except Exception:
            pass

        local_app = os.environ.get("LOCALAPPDATA") or ""
        if local_app:
            d = Path(local_app) / "Dual AI Swarm"
            candidates.append((d / "dual-ai-swarm.exe", "", "nsis" if (d / "uninstall.exe").is_file() else "portable"))
        prog_files = os.environ.get("ProgramFiles") or ""
        if prog_files:
            d = Path(prog_files) / "Dual AI Swarm"
            candidates.append((d / "dual-ai-swarm.exe", "", "msi"))

        for exe_p, reg_ver, flv in candidates:
            if exe_p.is_file():
                pe_ver = _read_windows_pe_version(exe_p)
                ver_str = pe_ver or reg_ver
                if ver_str:
                    return {"installed": True, "version": ver_str, "flavor": flv, "path": str(exe_p)}
        return {"installed": False, "version": "", "flavor": "", "path": ""}

    if sys.platform == "darwin":
        import plistlib

        for app_dir in (Path("/Applications/Dual AI Swarm.app"), Path.home() / "Applications" / "Dual AI Swarm.app"):
            plist_p = app_dir / "Contents" / "Info.plist"
            if plist_p.is_file():
                try:
                    info = plistlib.loads(plist_p.read_bytes())
                    ver_str = str(info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or "").strip()
                    if ver_str:
                        return {"installed": True, "version": ver_str, "flavor": "dmg", "path": str(app_dir)}
                except Exception:
                    pass
        return {"installed": False, "version": "", "flavor": "", "path": ""}

    return {"installed": False, "version": "", "flavor": "", "path": ""}


def _probe_local_gateway_component() -> dict[str, Any]:
    """Query the configured loopback gateway /health endpoint with a short timeout."""
    try:
        from dual_ai.gateway import DEFAULT_GATEWAY_PORT, probe_gateway_health

        cfg = load_config()
        gw_cfg = cfg.get("gateway") or {}
        host = str(gw_cfg.get("host") or "127.0.0.1")
        port = int(gw_cfg.get("port") or DEFAULT_GATEWAY_PORT)
        health = probe_gateway_health(host, port, timeout_sec=0.8)
        if isinstance(health, dict) and health.get("ok"):
            return {
                "running": True,
                "version": str(health.get("version") or "").strip(),
                "pid": int(health.get("pid") or 0),
                "port": port,
            }
        return {"running": False, "version": "", "pid": 0, "port": port}
    except Exception:
        return {"running": False, "version": "", "pid": 0, "port": 17420}


def collect_component_inventory(
    *,
    latest_version: str = "",
    desktop_version: str = "",
    desktop_flavor: str = "",
    home: Path | None = None,
    gateway_probe: dict[str, Any] | None = None,
    desktop_probe: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect real versions of Engine, Antigravity Plugin, Local Gateway, and Desktop App."""
    disk_ver, ver_source = _read_disk_engine_version()
    loaded_ver = __version__
    ref_latest = str(latest_version or "").strip() or disk_ver
    repo_root = _detect_git_repo_root()
    install_mode = "git_editable" if repo_root is not None else "pip_package"

    engine_restart_needed = _parse_semver_strict(disk_ver) != _parse_semver_strict(loaded_ver)
    if is_newer_version(ref_latest, disk_ver):
        engine_status = "outdated"
    elif engine_restart_needed:
        engine_status = "restart_required"
    else:
        engine_status = "ok"

    hosts_info = _detect_installed_host_targets(home=home)
    p_installed = bool(hosts_info["plugin_installed"])
    p_ver = str(hosts_info["plugin_version"] or "")
    if not p_installed:
        plugin_status = "not_installed"
    elif not p_ver or parse_semver(p_ver) == (0, 0, 0):
        plugin_status = "unknown"
    elif _parse_semver_strict(disk_ver) != _parse_semver_strict(p_ver):
        plugin_status = "sync_required"
    elif is_newer_version(ref_latest, p_ver):
        plugin_status = "outdated"
    else:
        plugin_status = "ok"

    gw_info = gateway_probe if isinstance(gateway_probe, dict) else _probe_local_gateway_component()
    gw_running = bool(gw_info.get("running"))
    gw_ver = str(gw_info.get("version") or "")
    if not gw_running:
        gw_status = "stopped"
    elif not gw_ver or parse_semver(gw_ver) == (0, 0, 0):
        gw_status = "unknown"
    elif _parse_semver_strict(disk_ver) != _parse_semver_strict(gw_ver):
        gw_status = "restart_required"
    elif is_newer_version(ref_latest, gw_ver):
        gw_status = "outdated"
    else:
        gw_status = "ok"

    desk_ver = str(desktop_version or "").strip()
    desk_flv = str(desktop_flavor or "").strip().lower()
    desk_path = ""
    if not desk_ver:
        detected_desk = desktop_probe if isinstance(desktop_probe, dict) else _detect_installed_desktop_component()
        if detected_desk.get("installed") and detected_desk.get("version"):
            desk_ver = str(detected_desk.get("version") or "").strip()
            desk_flv = desk_flv or str(detected_desk.get("flavor") or "").strip().lower()
            desk_path = str(detected_desk.get("path") or "")

    if not desk_ver:
        desktop_status = "not_applicable"
    elif is_newer_version(ref_latest, desk_ver):
        desktop_status = "outdated"
    else:
        desktop_status = "ok"

    engine_outdated = engine_status == "outdated"
    desktop_outdated = desktop_status == "outdated"
    needs_local_sync = plugin_status in ("sync_required", "unknown") or gw_status == "restart_required"
    drift_detected = needs_local_sync or desktop_outdated or engine_restart_needed

    restart_hosts: list[str] = []
    if engine_restart_needed:
        restart_hosts.append("mcp_or_hud")
    if gw_status == "restart_required":
        restart_hosts.append("gateway")
    if plugin_status == "sync_required":
        restart_hosts.append("antigravity")

    if engine_outdated and desktop_outdated:
        rec_action = "upgrade_all"
    elif engine_outdated:
        rec_action = "upgrade_engine"
    elif desktop_outdated:
        rec_action = "upgrade_desktop"
    elif needs_local_sync:
        rec_action = "sync_local"
    else:
        rec_action = "none"

    return {
        "engine": {
            "loaded_version": loaded_ver,
            "installed_version": disk_ver,
            "source": ver_source,
            "install_mode": install_mode,
            "status": engine_status,
        },
        "plugin": {
            "installed": p_installed,
            "version": p_ver,
            "path": hosts_info["plugin_path"],
            "installed_targets": hosts_info["present_targets"],
            "status": plugin_status,
        },
        "gateway": {
            "running": gw_running,
            "version": gw_ver,
            "pid": int(gw_info.get("pid") or 0),
            "port": int(gw_info.get("port") or 17420),
            "status": gw_status,
        },
        "desktop": {
            "installed": bool(desk_ver),
            "version": desk_ver,
            "flavor": desk_flv,
            "path": desk_path,
            "status": desktop_status,
        },
        "engine_update_available": engine_outdated,
        "desktop_update_available": desktop_outdated,
        "needs_local_sync": needs_local_sync,
        "drift_detected": drift_detected,
        "any_update_available": engine_outdated or desktop_outdated or needs_local_sync,
        "restart_required_hosts": restart_hosts,
        "recommended_action": rec_action,
    }


def _read_release_cache() -> dict[str, Any] | None:
    try:
        p = _release_cache_path(create=False)
        if not p.is_file():
            return None
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("data"), dict):
            return raw
    except Exception:
        pass
    return None


def _write_release_cache(data: dict[str, Any], etag: str) -> None:
    tmp: Path | None = None
    try:
        p = _release_cache_path(create=True)
        payload = {
            "fetched_at": time.time(),
            "etag": str(etag or ""),
            "data": data,
        }
        tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _is_cache_fresh(cached: dict[str, Any] | None, *, now: float | None = None) -> bool:
    if not isinstance(cached, dict):
        return False
    try:
        fetched = float(cached.get("fetched_at") or 0.0)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(fetched) or fetched <= 0.0:
        return False
    cur = time.time() if now is None else now
    # Reject forged/clock-skewed future timestamps
    if fetched > cur + 60.0:
        return False
    return (cur - fetched) < _RELEASE_CACHE_TTL_SEC


def check_for_updates(
    *,
    timeout_sec: int = 10,
    release_data: dict[str, Any] | None = None,
    desktop_version: str = "",
    desktop_flavor: str = "",
    force: bool = False,
) -> dict[str, Any]:
    """Check GitHub Releases for newer versions and compute full multi-component drift inventory."""
    repo_root = _detect_git_repo_root()
    install_mode = "git_editable" if repo_root is not None else "pip_package"
    pkey = _detect_platform_key()
    disk_ver, _ = _read_disk_engine_version()

    cached = _read_release_cache() if release_data is None else None
    stale_cache = False
    rate_limited = False
    rate_limit_hint = ""

    try:
        if release_data is not None:
            data = release_data
        elif not force and _is_cache_fresh(cached):
            data = cached["data"]
        else:
            etag = str(cached.get("etag") or "").strip() if (cached and not force) else None
            if not etag:
                etag = None
            try:
                res = _https_get_with_meta(
                    RELEASES_API_URL,
                    timeout_sec=timeout_sec,
                    max_bytes=_MAX_METADATA_BYTES,
                    etag=etag,
                    allow_token=True,
                )
                if res.get("not_modified"):
                    if cached is not None and etag:
                        data = cached["data"]
                        _write_release_cache(data, str(res.get("etag") or etag))
                    else:
                        res2 = _https_get_with_meta(
                            RELEASES_API_URL,
                            timeout_sec=timeout_sec,
                            max_bytes=_MAX_METADATA_BYTES,
                            etag=None,
                            allow_token=True,
                        )
                        data = json.loads(bytes(res2.get("data") or b"").decode("utf-8", errors="replace"))
                        if isinstance(data, dict):
                            _write_release_cache(data, str(res2.get("etag") or ""))
                else:
                    data = json.loads(bytes(res.get("data") or b"").decode("utf-8", errors="replace"))
                    if isinstance(data, dict):
                        _write_release_cache(data, str(res.get("etag") or ""))
            except _RateLimitError as rl_exc:
                rate_limited = True
                rate_limit_hint = str(rl_exc)
                if cached is not None:
                    data = cached["data"]
                    stale_cache = True
                else:
                    inv = collect_component_inventory(
                        latest_version=disk_ver,
                        desktop_version=desktop_version,
                        desktop_flavor=desktop_flavor,
                    )
                    return {
                        "ok": False,
                        "code": "RATE_LIMITED",
                        "rate_limited": True,
                        "current_version": disk_ver,
                        "latest_version": disk_ver,
                        "update_available": False,
                        "drift_detected": inv["drift_detected"],
                        "components": inv,
                        "release_url": RELEASES_PAGE_URL,
                        "platform": pkey,
                        "install_mode": install_mode,
                        "error": redact_secrets(rate_limit_hint),
                    }

        if not isinstance(data, dict):
            raise RuntimeError("GitHub Release 返回格式异常。")
        tag = str(data.get("tag_name") or "").strip()
        if not tag or _parse_semver_strict(tag) is None:
            raise RuntimeError(f"GitHub Release 缺少合法的语义化版本标签（tag_name={tag!r}）。")
        latest_ver = tag.lstrip("vV")
        inv = collect_component_inventory(
            latest_version=latest_ver,
            desktop_version=desktop_version,
            desktop_flavor=desktop_flavor,
        )
        eff_desk_ver = str((inv.get("desktop") or {}).get("version") or desktop_version or "").strip()
        eff_desk_flv = str((inv.get("desktop") or {}).get("flavor") or desktop_flavor or "").strip().lower()
        assets = select_platform_assets(data.get("assets") or [], platform_key=pkey, desktop_flavor=eff_desk_flv)
        body = str(data.get("body") or "").strip()
        notes_lines = [ln.strip() for ln in body.splitlines() if ln.strip()][:8]
        # Never claim "up to date" when Desktop or Engine is behind latest!
        update_available = bool(inv["engine_update_available"] or inv["desktop_update_available"])
        return {
            "ok": True,
            "current_version": disk_ver,
            "loaded_version": __version__,
            "desktop_version": eff_desk_ver,
            "desktop_flavor": eff_desk_flv,
            "latest_version": latest_ver,
            "tag": tag or f"v{latest_ver}",
            "update_available": update_available,
            "drift_detected": bool(inv["drift_detected"]),
            "needs_local_sync": bool(inv["needs_local_sync"]),
            "recommended_action": inv["recommended_action"],
            "components": inv,
            "stale_cache": stale_cache,
            "rate_limited": rate_limited,
            "rate_limit_hint": rate_limit_hint,
            "published_at": str(data.get("published_at") or ""),
            "release_url": str(data.get("html_url") or RELEASES_PAGE_URL),
            "release_notes": "\n".join(notes_lines)[:600],
            "platform": pkey,
            "install_mode": install_mode,
            "assets": assets,
        }
    except Exception as exc:
        inv = collect_component_inventory(
            latest_version=disk_ver,
            desktop_version=desktop_version,
            desktop_flavor=desktop_flavor,
        )
        return {
            "ok": False,
            "code": "NETWORK_ERROR" if not isinstance(exc, SecurityError) else "INTEGRITY_ERROR",
            "current_version": disk_ver,
            "loaded_version": __version__,
            "latest_version": disk_ver,
            "update_available": False,
            "drift_detected": bool(inv["drift_detected"]),
            "needs_local_sync": bool(inv["needs_local_sync"]),
            "components": inv,
            "release_url": RELEASES_PAGE_URL,
            "platform": pkey,
            "install_mode": install_mode,
            "error": redact_secrets(str(exc)),
        }


def _verify_file_sha256(data: bytes, expected_hex: str, filename: str) -> None:
    actual = hashlib.sha256(data).hexdigest().lower()
    if actual != expected_hex.lower():
        raise SecurityError(f"文件 {filename} SHA-256 校验失败，已中止安装以保障安全。")


def _fetch_checksums_map(
    checksums_asset: dict[str, Any] | None,
    checksums_sig_asset: dict[str, Any] | None = None,
) -> dict[str, str]:
    if not checksums_asset or not checksums_asset.get("url"):
        return {}
    raw = _https_get_bytes(str(checksums_asset["url"]), timeout_sec=20, max_bytes=_MAX_CHECKSUMS_BYTES)
    from dual_ai.minisign import MinisignError, get_pinned_minisign_pubkey, verify_minisign_bytes

    pubkey = get_pinned_minisign_pubkey()
    require_sig = os.environ.get("DUAL_AI_REQUIRE_MINISIGN", "").strip() == "1"
    allow_unsigned = os.environ.get("DUAL_AI_ALLOW_UNSIGNED_RELEASE", "").strip() == "1"
    if require_sig and not pubkey:
        raise SecurityError("已启用 DUAL_AI_REQUIRE_MINISIGN=1 强制验签，但尚未配置 Minisign 公钥。")
    if pubkey:
        if checksums_sig_asset and checksums_sig_asset.get("url"):
            sig_raw = _https_get_bytes(str(checksums_sig_asset["url"]), timeout_sec=20, max_bytes=16 * 1024)
            try:
                verify_minisign_bytes(raw, sig_raw.decode("utf-8", errors="replace"), pubkey)
            except MinisignError as exc:
                raise SecurityError(f"SHA256SUMS.txt Minisign 签名校验失败：{exc}") from exc
        elif require_sig or not allow_unsigned:
            raise SecurityError("已配置 Minisign 公钥，但发布页缺少 SHA256SUMS.txt.minisig 签名文件，已拒绝降级为无签名安装。")
    return parse_sha256sums(raw.decode("utf-8", errors="replace"))


def _replace_with_windows_retry(src: Path, dst: Path) -> None:
    """Atomically replace `dst` with `src`, retrying transient Windows Defender file-scan locks."""
    for attempt in range(8):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 7:
                raise
            time.sleep(0.08 * (attempt + 1))


def _run_cmd(cmd: list[str], *, cwd: Path | None = None, timeout_sec: int = 120) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    raw_pp = env.get("PYTHONPATH")
    if raw_pp:
        kept_pp = [p for p in raw_pp.split(os.pathsep) if p and Path(p).is_dir()]
        if kept_pp:
            env["PYTHONPATH"] = os.pathsep.join(kept_pp)
        else:
            env.pop("PYTHONPATH", None)
    kwargs: dict[str, Any] = {
        "cwd": str(cwd) if cwd else None,
        "env": env,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout_sec,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(cmd, **kwargs)


@contextmanager
def _upgrade_mutex():
    depth = int(getattr(_UPGRADE_LOCK_LOCAL, "depth", 0))
    if depth > 0:
        _UPGRADE_LOCK_LOCAL.depth = depth + 1
        try:
            yield
        finally:
            _UPGRADE_LOCK_LOCAL.depth = depth
        return
    lock_path = get_dual_ai_home() / "upgrade.lock"
    with cross_process_lock(lock_path):
        _UPGRADE_LOCK_LOCAL.depth = 1
        try:
            yield
        finally:
            _UPGRADE_LOCK_LOCAL.depth = 0


def _inspect_wheel_metadata(whl_path: Path) -> tuple[str, str]:
    """Read package Name and Version from a wheel's *.dist-info/METADATA without executing any code."""
    try:
        with zipfile.ZipFile(whl_path, "r") as zf:
            meta_names = [n for n in zf.namelist() if n.endswith(".dist-info/METADATA") and n.count("/") == 1]
            if not meta_names:
                raise SecurityError(f"Wheel 文件 {whl_path.name} 缺少 dist-info/METADATA，已拒绝安装。")
            raw = zf.read(meta_names[0]).decode("utf-8", errors="replace")
    except SecurityError:
        raise
    except Exception as exc:
        raise SecurityError(f"无法解析 Wheel 文件 {whl_path.name} 元数据：{exc}") from exc
    msg = email.parser.Parser().parsestr(raw)
    name = str(msg.get("Name") or "").strip()
    version = str(msg.get("Version") or "").strip()
    norm_name = re.sub(r"[-_.]+", "-", name).lower()
    if norm_name != "dual-ai-swarm":
        raise SecurityError(f"Wheel 包名不匹配（{name!r}），已拒绝安装。")
    if _parse_semver_strict(version) is None:
        raise SecurityError(f"Wheel 内部版本号非法（{version!r}），已拒绝安装。")
    return name, version


def _infer_desktop_flavor(fname: str, explicit_flavor: str = "") -> str:
    low_f = str(fname or "").strip().lower()
    if low_f.endswith("-portable.exe"):
        return "portable"
    if low_f.endswith(".msi"):
        return "msi"
    if low_f.endswith("-setup.exe"):
        return "nsis"
    if low_f.endswith(".dmg"):
        return "dmg"
    if low_f.endswith(".appimage"):
        return "appimage"
    if low_f.endswith(".deb"):
        return "deb"
    return str(explicit_flavor or "").strip().lower()


def _sync_local_components_unlocked(
    *,
    expected_version: str = "",
    home: Path | None = None,
    gw_verify_timeout_sec: float = 5.0,
) -> dict[str, Any]:
    """Internal implementation of local plugin & gateway sync (caller holds `_upgrade_mutex`)."""
    steps: list[str] = []
    warnings: list[str] = []
    disk_ver, _ = _read_disk_engine_version()
    target_ver = str(expected_version or "").strip() or disk_ver

    hosts_info = _detect_installed_host_targets(home=home)
    # Only refresh targets actually present on disk (never resurrect uninstalled plugins from stale manifests!)
    refresh_targets = list(hosts_info["present_targets"])

    plugins_ok = True
    if refresh_targets:
        if home is None:
            try:
                inst_res = _run_cmd(
                    [sys.executable, "-B", "-X", "utf8", "-m", "dual_ai", "install", "--targets", ",".join(refresh_targets)],
                    timeout_sec=45,
                )
                run_failed = inst_res.returncode != 0
            except (subprocess.TimeoutExpired, OSError):
                run_failed = True
            if run_failed:
                try:
                    install_hosts(refresh_targets)
                except Exception as exc:
                    plugins_ok = False
                    warnings.append(f"插件同步失败：{redact_secrets(str(exc))[:160]}")
        else:
            try:
                install_hosts(refresh_targets, home=home)
            except Exception as exc:
                plugins_ok = False
                warnings.append(f"插件同步失败：{redact_secrets(str(exc))[:160]}")

        if plugins_ok:
            after_hosts = _detect_installed_host_targets(home=home)
            p_after = str(after_hosts.get("plugin_version") or "").strip()
            if "antigravity-plugin" in refresh_targets:
                if not after_hosts.get("plugin_installed") or not p_after or _parse_semver_strict(p_after) != _parse_semver_strict(target_ver):
                    warnings.append(f"Antigravity 插件核验未通过（当前 v{p_after or 'missing'}，预期 v{target_ver}）。")
                    plugins_ok = False
                else:
                    steps.append(f"已同步更新宿主目标（{', '.join(refresh_targets)}）")
            else:
                steps.append(f"已同步更新宿主目标（{', '.join(refresh_targets)}）")
    else:
        steps.append("未检测到已安装的宿主插件或技能，跳过插件刷新")

    gw_ok = True
    gw_before = _probe_local_gateway_component()
    if gw_before.get("running"):
        old_pid = int(gw_before.get("pid") or 0)
        try:
            from dual_ai.gateway import run_gateway_action

            gw_res = run_gateway_action("restart")
            if not isinstance(gw_res, dict) or not gw_res.get("ok"):
                gw_ok = False
                warnings.append(f"本地网关重启返回失败：{redact_secrets(str((gw_res or {}).get('error') or 'unknown'))[:140]}")
            else:
                verified_gw = False
                gw_after: dict[str, Any] = {}
                deadline = time.monotonic() + max(0.05, float(gw_verify_timeout_sec))
                while time.monotonic() < deadline:
                    gw_after = _probe_local_gateway_component()
                    if gw_after.get("running"):
                        new_pid = int(gw_after.get("pid") or 0)
                        new_ver = str(gw_after.get("version") or "").strip()
                        pid_ok = (old_pid == 0) or (new_pid > 0 and new_pid != old_pid)
                        ver_ok = bool(new_ver) and _parse_semver_strict(new_ver) is not None and not is_older_version(new_ver, target_ver)
                        if pid_ok and ver_ok:
                            verified_gw = True
                            break
                    time.sleep(0.25)
                if verified_gw:
                    steps.append(f"已热重启本地代理网关并核验至 v{gw_after.get('version') or target_ver}")
                else:
                    gw_ok = False
                    warnings.append(
                        f"本地网关重启后核验未通过（当前版本 v{gw_after.get('version') or 'unknown'}，PID {gw_after.get('pid') or 0}）。"
                    )
        except Exception as exc:
            gw_ok = False
            warnings.append(f"本地网关重启异常：{redact_secrets(str(exc))[:140]}")

    inv_after = collect_component_inventory(latest_version=target_ver, home=home)
    overall_ok = plugins_ok and gw_ok
    return {
        "ok": overall_ok,
        "stage": "sync_local",
        "code": "OK" if overall_ok else "PARTIAL_SYNC_FAILED",
        "synced_version": target_ver,
        "refreshed_targets": refresh_targets,
        "steps": steps,
        "warnings": warnings,
        "error": "; ".join(warnings) if warnings and not overall_ok else "",
        "components": inv_after,
        "restart_hint": (
            "本机插件与网关已同步完成；若 Antigravity 侧栏仍显示旧版，重新打开面板或重载窗口即可。"
            if overall_ok
            else "部分组件同步未完成，请查看提示信息。"
        ),
    }


def sync_local_components(
    *,
    expected_version: str = "",
    home: Path | None = None,
    gw_verify_timeout_sec: float = 5.0,
) -> dict[str, Any]:
    """Independently refresh installed host plugins/skills and verify local gateway restart under upgrade lock.

    Safe to run even when a local git_editable repository has uncommitted edits.
    """
    with _upgrade_mutex():
        return _sync_local_components_unlocked(
            expected_version=expected_version,
            home=home,
            gw_verify_timeout_sec=gw_verify_timeout_sec,
        )


def perform_engine_upgrade(*, check_result: dict[str, Any] | None = None, allow_downgrade: bool = False) -> dict[str, Any]:
    """Upgrade the local Dual AI Swarm Python engine and refresh all installed host plugins & gateway."""
    with _upgrade_mutex():
        info = check_result if isinstance(check_result, dict) else check_for_updates(force=True)
        if not info.get("ok"):
            return {
                "ok": False,
                "stage": "check",
                "code": str(info.get("code") or "CHECK_FAILED"),
                "error": info.get("error") or "无法连接 GitHub Releases 检查更新。",
                "check": info,
            }

        disk_ver_before, _ = _read_disk_engine_version()
        latest_ver = str(info.get("latest_version") or "").strip()
        if not latest_ver or _parse_semver_strict(latest_ver) is None:
            return {
                "ok": False,
                "stage": "plan",
                "code": "INVALID_VERSION",
                "error": f"远端版本号非法（{latest_ver!r}），已拒绝执行升级。",
                "check": info,
            }
        if not allow_downgrade and is_older_version(latest_ver, disk_ver_before):
            return {
                "ok": False,
                "stage": "plan",
                "code": "DOWNGRADE_BLOCKED",
                "error": f"检测到远端版本 v{latest_ver} 低于本机版本 v{disk_ver_before}，已默认拒绝降级。",
                "check": info,
            }

        steps: list[str] = []
        repo_root = _detect_git_repo_root()
        if repo_root is not None:
            if not shutil.which("git"):
                return {
                    "ok": False,
                    "stage": "engine",
                    "code": "GIT_UNAVAILABLE",
                    "error": "检测到当前为 Git 源码仓库模式，但系统未找到 git 命令，已中止升级（请安装 git 或改用 pip 安装包模式）。",
                    "check": info,
                }
            try:
                branch_res = _run_cmd(["git", "symbolic-ref", "--short", "HEAD"], cwd=repo_root, timeout_sec=10)
            except (subprocess.TimeoutExpired, OSError) as exc:
                return {
                    "ok": False,
                    "stage": "engine",
                    "code": "GIT_ERROR",
                    "error": redact_secrets(f"检查 Git 分支失败：{exc}"),
                    "check": info,
                }
            cur_branch = (branch_res.stdout or "").strip() if branch_res.returncode == 0 else ""
            if cur_branch != "main":
                return {
                    "ok": False,
                    "stage": "engine",
                    "code": "GIT_NON_MAIN_BRANCH",
                    "error": f"当前 Git 仓库位于分支 '{cur_branch or 'detached HEAD'}'（非 main），已安全中止自动 pull（如需仅同步插件/网关，请使用“同步插件与网关”）。",
                    "check": info,
                }
            try:
                st = _run_cmd(["git", "status", "--porcelain"], cwd=repo_root, timeout_sec=15)
            except (subprocess.TimeoutExpired, OSError) as exc:
                return {
                    "ok": False,
                    "stage": "engine",
                    "code": "GIT_STATUS_FAILED",
                    "error": redact_secrets(f"无法检查 Git 工作区状态：{exc}"),
                    "check": info,
                }
            if st.returncode != 0:
                return {
                    "ok": False,
                    "stage": "engine",
                    "code": "GIT_STATUS_FAILED",
                    "error": redact_secrets(f"无法检查 Git 工作区状态：{(st.stderr or st.stdout).strip()[:160]}"),
                    "check": info,
                }
            if st.stdout.strip():
                return {
                    "ok": False,
                    "stage": "engine",
                    "code": "GIT_DIRTY_WORKTREE",
                    "error": "检测到本地源码仓库存在未提交改动，已安全中止 git pull 升级（如需仅同步本机插件与网关，请点击“同步插件与网关”）。",
                    "check": info,
                }
            try:
                pull = _run_cmd(["git", "pull", "--ff-only", "origin", "main"], cwd=repo_root, timeout_sec=60)
            except (subprocess.TimeoutExpired, OSError) as exc:
                return {
                    "ok": False,
                    "stage": "engine",
                    "code": "GIT_PULL_FAILED",
                    "error": redact_secrets(f"git pull 超时或执行异常：{exc}"),
                    "check": info,
                }
            if pull.returncode != 0:
                return {
                    "ok": False,
                    "stage": "engine",
                    "code": "GIT_PULL_FAILED",
                    "error": redact_secrets(f"git pull 失败：{(pull.stderr or pull.stdout).strip()[:200]}"),
                    "check": info,
                }
            steps.append("已通过 git pull --ff-only 同步最新源码")
            try:
                pip_res = _run_cmd(
                    [sys.executable, "-m", "pip", "install", "--no-deps", "--no-build-isolation", "-e", str(repo_root)],
                    timeout_sec=90,
                )
                if pip_res.returncode == 0:
                    steps.append("已刷新可编辑 Python 包元数据")
                else:
                    err_s = redact_secrets((pip_res.stderr or pip_res.stdout or "").strip())[:140]
                    steps.append(f"源码已同步（可编辑包元数据刷新未执行：{err_s or 'pip 非零退出'}）")
            except (subprocess.TimeoutExpired, OSError) as exc:
                steps.append(f"源码已同步（可编辑包元数据刷新超时/异常：{redact_secrets(str(exc))[:120]}）")
        else:
            assets = info.get("assets") or {}
            wheel = assets.get("wheel")
            checksums_asset = assets.get("checksums")
            if not wheel or not wheel.get("url"):
                return {
                    "ok": False,
                    "stage": "plan",
                    "code": "WHEEL_ASSET_MISSING",
                    "error": "当前 GitHub Release 缺少带 SHA-256 校验的 Python Wheel 资产，已安全拒绝回退到无校验的源码安装。",
                    "check": info,
                }
            try:
                sig_asset = assets.get("checksums_sig")
                sums = _fetch_checksums_map(checksums_asset, sig_asset) if sig_asset else _fetch_checksums_map(checksums_asset)
                whl_name = Path(str(wheel["name"])).name
                if not sums or whl_name not in sums:
                    raise SecurityError(f"发布页缺少有效的 SHA256SUMS.txt 校验记录（{whl_name}），已拒绝安装。")
                with tempfile.TemporaryDirectory(prefix="dual-ai-upgrade-") as td:
                    part_path = Path(td) / f".{whl_name}.part"
                    whl_path = Path(td) / whl_name
                    actual_sha, _ = _https_download_to_part(
                        str(wheel["url"]),
                        part_path,
                        timeout_sec=60,
                        max_bytes=_MAX_WHEEL_BYTES,
                    )
                    if actual_sha != sums[whl_name].lower():
                        part_path.unlink(missing_ok=True)
                        raise SecurityError(f"文件 {whl_name} SHA-256 校验失败，已中止安装以保障安全。")
                    _replace_with_windows_retry(part_path, whl_path)
                    _, whl_ver = _inspect_wheel_metadata(whl_path)
                    if not allow_downgrade and is_older_version(whl_ver, disk_ver_before):
                        raise SecurityError(
                            f"Wheel 内部版本 v{whl_ver} 低于本机版本 v{disk_ver_before}，已安全拒绝降级安装。"
                        )
                    if _parse_semver_strict(whl_ver) != _parse_semver_strict(latest_ver):
                        raise SecurityError(
                            f"Wheel 内部版本 v{whl_ver} 与发布标签 v{latest_ver} 不一致，已安全中止安装。"
                        )
                    steps.append(f"已流式下载并通过 SHA-256 与元数据校验 {whl_name}")
                    try:
                        pip_res = _run_cmd(
                            [sys.executable, "-m", "pip", "install", "--upgrade", "--no-deps", str(whl_path)],
                            timeout_sec=120,
                        )
                    except subprocess.TimeoutExpired as exc:
                        return {
                            "ok": False,
                            "stage": "install",
                            "code": "INSTALL_TIMEOUT",
                            "error": f"pip 安装超时（>{exc.timeout}s）。",
                            "steps": steps,
                            "check": info,
                        }
                    except OSError as exc:
                        return {
                            "ok": False,
                            "stage": "install",
                            "code": "PIP_INSTALL_FAILED",
                            "error": redact_secrets(f"无法启动 pip 进程：{exc}"),
                            "steps": steps,
                            "check": info,
                        }
                    if pip_res.returncode != 0:
                        err_txt = (pip_res.stderr or pip_res.stdout or "").strip()
                        code = "PEP668_EXTERNALLY_MANAGED" if "externally-managed-environment" in err_txt.lower() else "PIP_INSTALL_FAILED"
                        hint = (
                            "（检测到受管系统 Python 环境 PEP 668，建议在虚拟环境或 pipx 中升级，勿强制覆盖系统包）"
                            if code == "PEP668_EXTERNALLY_MANAGED"
                            else ""
                        )
                        return {
                            "ok": False,
                            "stage": "install",
                            "code": code,
                            "error": redact_secrets(f"pip 升级失败：{err_txt[:220]}{hint}"),
                            "steps": steps,
                            "check": info,
                        }
            except SecurityError as exc:
                return {
                    "ok": False,
                    "stage": "verify",
                    "code": "INTEGRITY_ERROR",
                    "error": redact_secrets(str(exc)),
                    "steps": steps,
                    "check": info,
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "stage": "download",
                    "code": "DOWNLOAD_FAILED",
                    "error": redact_secrets(str(exc)),
                    "steps": steps,
                    "check": info,
                }
            steps.append(f"已升级 Python 引擎至 v{latest_ver}")

        disk_ver_after, _ = _read_disk_engine_version()
        sync_res = _sync_local_components_unlocked(expected_version=disk_ver_after)
        steps.extend(sync_res.get("steps") or [])

        fresh_check = check_for_updates(release_data=None, force=False) if check_result is None else None
        ok_all = bool(sync_res.get("ok", True))
        return {
            "ok": ok_all,
            "stage": "complete" if ok_all else "sync_local",
            "code": "OK" if ok_all else str(sync_res.get("code") or "PARTIAL_SYNC_FAILED"),
            "upgraded_to": disk_ver_after,
            "steps": steps,
            "warnings": sync_res.get("warnings") or [],
            "error": sync_res.get("error") or "",
            "components": sync_res.get("components"),
            "restart_hint": (
                "引擎与插件已升级完成；在 Antigravity 面板重载或重连 MCP 即可生效。"
                if ok_all
                else f"引擎已更新至 v{disk_ver_after}，但后续组件同步有警告：{sync_res.get('error')}"
            ),
            "check": fresh_check if isinstance(fresh_check, dict) and fresh_check.get("ok") else info,
        }


def download_desktop_update(
    *,
    check_result: dict[str, Any] | None = None,
    dest_dir: Path | None = None,
    desktop_flavor: str = "",
    desktop_version: str = "",
    allow_downgrade: bool = False,
) -> dict[str, Any]:
    """Stream-download and SHA-256 verify the matching desktop installer into the private updates directory."""
    with _upgrade_mutex():
        info = (
            check_result
            if isinstance(check_result, dict)
            else check_for_updates(desktop_version=desktop_version, desktop_flavor=desktop_flavor, force=True)
        )
        if not info.get("ok"):
            return {
                "ok": False,
                "stage": "check",
                "code": str(info.get("code") or "CHECK_FAILED"),
                "error": info.get("error") or "无法连接 GitHub Releases。",
            }

        latest_ver = str(info.get("latest_version") or "").strip()
        if not latest_ver or _parse_semver_strict(latest_ver) is None:
            return {
                "ok": False,
                "stage": "plan",
                "code": "INVALID_VERSION",
                "error": f"远端桌面端版本号非法（{latest_ver!r}），已拒绝下载。",
            }
        eff_desk_ver = str(desktop_version or "").strip()
        if not eff_desk_ver:
            eff_desk_ver = str(
                info.get("desktop_version")
                or ((info.get("components") or {}).get("desktop") or {}).get("version")
                or ""
            ).strip()
        if not eff_desk_ver:
            auto_desk = _detect_installed_desktop_component()
            if auto_desk.get("installed") and auto_desk.get("version"):
                eff_desk_ver = str(auto_desk.get("version") or "").strip()
        if eff_desk_ver and not allow_downgrade and is_older_version(latest_ver, eff_desk_ver):
            return {
                "ok": False,
                "stage": "plan",
                "code": "DOWNGRADE_BLOCKED",
                "error": f"远端桌面端版本 v{latest_ver} 低于当前桌面端 v{eff_desk_ver}，已默认拒绝降级。",
            }

        assets = info.get("assets") or {}
        desktop = assets.get("desktop")
        if not desktop or not desktop.get("url"):
            return {
                "ok": False,
                "stage": "plan",
                "code": "DESKTOP_ASSET_MISSING",
                "error": "当前发布页未找到匹配本机系统与安装形态的桌面端安装包，请前往 GitHub Releases 页面手动下载。",
                "release_url": info.get("release_url") or RELEASES_PAGE_URL,
            }

        fname = Path(str(desktop["name"])).name
        if not fname or fname in (".", "..") or "/" in fname or "\\" in fname:
            raise SecurityError("非法的桌面端资产文件名。")
        sig_asset = assets.get("checksums_sig")
        sums = _fetch_checksums_map(assets.get("checksums"), sig_asset) if sig_asset else _fetch_checksums_map(assets.get("checksums"))
        if not sums or fname not in sums:
            raise SecurityError(f"发布页缺少有效的 SHA256SUMS.txt 校验记录（{fname}），已拒绝保存安装包。")
        expected_sha = sums[fname].lower()

        out_dir = Path(dest_dir) if dest_dir is not None else get_private_updates_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / fname

        # If an already-downloaded file at out_path passes exact SHA-256 verification, reuse it!
        if out_path.is_file() and not out_path.is_symlink():
            try:
                h_exist = hashlib.sha256()
                with out_path.open("rb") as ef:
                    while True:
                        blk = ef.read(_STREAM_CHUNK_BYTES)
                        if not blk:
                            break
                        h_exist.update(blk)
                if h_exist.hexdigest().lower() == expected_sha:
                    size_existing = out_path.stat().st_size
                    return {
                        "ok": True,
                        "reused": True,
                        "path": str(out_path),
                        "filename": fname,
                        "bytes": size_existing,
                        "sha256": expected_sha,
                        "sha256_verified": True,
                        "version": latest_ver,
                        "flavor": _infer_desktop_flavor(fname, desktop_flavor),
                        "release_url": info.get("release_url") or RELEASES_PAGE_URL,
                    }
            except OSError:
                pass

        part_path = out_dir / f".{fname}.{os.getpid()}.{int(time.time())}.part"
        try:
            actual_sha, total_bytes = _https_download_to_part(
                str(desktop["url"]),
                part_path,
                timeout_sec=180,
                max_bytes=_MAX_DOWNLOAD_BYTES,
            )
            if actual_sha != expected_sha:
                part_path.unlink(missing_ok=True)
                raise SecurityError(f"文件 {fname} SHA-256 校验失败，已中止保存以保障安全。")
            _replace_with_windows_retry(part_path, out_path)
            if os.name != "nt" and fname.lower().endswith(".appimage"):
                os.chmod(out_path, 0o755)
        except Exception:
            part_path.unlink(missing_ok=True)
            raise

        inferred_flavor = _infer_desktop_flavor(fname, desktop_flavor)

        return {
            "ok": True,
            "reused": False,
            "path": str(out_path),
            "filename": fname,
            "bytes": total_bytes,
            "sha256": expected_sha,
            "sha256_verified": True,
            "version": latest_ver,
            "flavor": inferred_flavor,
            "release_url": info.get("release_url") or RELEASES_PAGE_URL,
        }


def perform_full_upgrade(
    *,
    check_result: dict[str, Any] | None = None,
    desktop_version: str = "",
    desktop_flavor: str = "",
    dest_dir: Path | None = None,
) -> dict[str, Any]:
    """One-click orchestrator: upgrade outdated engine/plugins/gateway AND download verified desktop installer under one lock."""
    with _upgrade_mutex():
        info = (
            check_result
            if isinstance(check_result, dict)
            else check_for_updates(desktop_version=desktop_version, desktop_flavor=desktop_flavor, force=True)
        )
        if not info.get("ok"):
            return {
                "ok": False,
                "stage": "check",
                "code": str(info.get("code") or "CHECK_FAILED"),
                "error": info.get("error") or "无法连接 GitHub Releases 检查更新。",
                "check": info,
            }

        comp = info.get("components") or {}
        steps: list[str] = []
        warnings: list[str] = []
        engine_res: dict[str, Any] | None = None
        desktop_res: dict[str, Any] | None = None

        if comp.get("engine_update_available"):
            engine_res = perform_engine_upgrade(check_result=info)
            steps.extend(engine_res.get("steps") or [])
            if not engine_res.get("ok"):
                warnings.append(str(engine_res.get("error") or "引擎升级未完成"))
        elif comp.get("needs_local_sync"):
            engine_res = sync_local_components()
            steps.extend(engine_res.get("steps") or [])
            if not engine_res.get("ok"):
                warnings.append(str(engine_res.get("error") or "插件与网关同步未完成"))
        else:
            steps.append(f"Python 引擎与插件已是最新（v{info.get('current_version')}）")

        eff_desk_ver = str(desktop_version or (comp.get("desktop") or {}).get("version") or "").strip()
        eff_desk_flv = str(desktop_flavor or (comp.get("desktop") or {}).get("flavor") or "").strip().lower()
        if comp.get("desktop_update_available"):
            try:
                desktop_res = download_desktop_update(
                    check_result=info,
                    dest_dir=dest_dir,
                    desktop_flavor=eff_desk_flv,
                    desktop_version=eff_desk_ver,
                )
                if desktop_res.get("ok"):
                    steps.append(f"已校验新版桌面端安装包：{desktop_res.get('filename')}")
                else:
                    warnings.append(str(desktop_res.get("error") or "桌面端安装包下载未完成"))
            except SecurityError as exc:
                desktop_res = {"ok": False, "code": "INTEGRITY_ERROR", "error": redact_secrets(str(exc))}
                warnings.append(str(desktop_res["error"]))
            except Exception as exc:
                desktop_res = {"ok": False, "code": "DOWNLOAD_FAILED", "error": redact_secrets(str(exc))}
                warnings.append(str(desktop_res["error"]))

        engine_ok = engine_res is None or bool(engine_res.get("ok"))
        desktop_ok = desktop_res is None or bool(desktop_res.get("ok"))
        ok_all = engine_ok and desktop_ok
        disk_ver_now, _ = _read_disk_engine_version()

        if ok_all:
            if desktop_res and desktop_res.get("ok"):
                restart_hint = f"引擎/插件已就绪，新版桌面端安装包已下载并校验至：{desktop_res.get('path')}（在桌面端内点击“退出并启动安装程序”或双击该安装包即可覆盖旧版 .exe）。"
            else:
                restart_hint = "全部组件已更新完成。"
        elif desktop_res and desktop_res.get("ok") and not engine_ok:
            restart_hint = f"桌面端安装包已校验至 {desktop_res.get('path')}，但引擎/插件步骤失败：{'; '.join(warnings)}"
        else:
            restart_hint = "; ".join(warnings) if warnings else "部分组件升级未完成。"

        return {
            "ok": ok_all,
            "stage": "complete" if ok_all else "partial",
            "code": "OK" if ok_all else "PARTIAL_UPGRADE_FAILED",
            "upgraded_to": disk_ver_now if engine_ok else info.get("current_version"),
            "desktop_target_version": desktop_res.get("version") if (desktop_res and desktop_res.get("ok")) else "",
            "steps": steps,
            "warnings": warnings,
            "error": "; ".join(warnings) if (warnings and not ok_all) else "",
            "desktop_installer": desktop_res,
            "restart_hint": restart_hint,
            "check": info,
        }
