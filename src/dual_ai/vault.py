"""OS-backed encrypted local secret vault for Dual AI Swarm (zero external dependencies).

Backends:
- Windows: DPAPI (CryptProtectData / CryptUnprotectData) bound to the current OS user.
- macOS: Keychain (`security` CLI under service `dual-ai-swarm`).
- Linux: libsecret (`secret-tool`) when available.

Never stores plaintext secrets in config.json or fakes encryption with plain file permissions.
If no real OS secret backend is available, `vault_supported()` returns False and callers must use
environment variable (`api_key_env`) mode.
"""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from dual_ai.config import get_dual_ai_home
from dual_ai.security import SecurityError, mask_secret_hint, validate_provider_id


KEYCHAIN_SERVICE = "dual-ai-swarm"


def _vault_dir() -> Path:
    return get_dual_ai_home() / "vault"


def _vault_meta_path(provider_id: str) -> Path:
    pid = validate_provider_id(provider_id)
    return _vault_dir() / f"{pid}.dpapi.json"


if sys.platform == "win32":

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    _kernel32.LocalFree.restype = wintypes.HLOCAL

    def _dpapi_protect(plaintext: bytes, entropy: bytes) -> bytes:
        in_buf = ctypes.create_string_buffer(plaintext)
        ent_buf = ctypes.create_string_buffer(entropy)
        in_blob = _DATA_BLOB(len(plaintext), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_ubyte)))
        ent_blob = _DATA_BLOB(len(entropy), ctypes.cast(ent_buf, ctypes.POINTER(ctypes.c_ubyte)))
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "Dual AI Swarm Provider Key",
            ctypes.byref(ent_blob),
            None,
            None,
            0x01,  # CRYPTPROTECT_UI_FORBIDDEN
            ctypes.byref(out_blob),
        )
        if not ok:
            raise SecurityError("Windows DPAPI 加密失败。")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            if out_blob.pbData:
                _kernel32.LocalFree(out_blob.pbData)

    def _dpapi_unprotect(ciphertext: bytes, entropy: bytes) -> bytes:
        in_buf = ctypes.create_string_buffer(ciphertext)
        ent_buf = ctypes.create_string_buffer(entropy)
        in_blob = _DATA_BLOB(len(ciphertext), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_ubyte)))
        ent_blob = _DATA_BLOB(len(entropy), ctypes.cast(ent_buf, ctypes.POINTER(ctypes.c_ubyte)))
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            ctypes.byref(ent_blob),
            None,
            None,
            0x01,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise SecurityError("Windows DPAPI 解密失败或凭据不匹配当前系统用户。")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            if out_blob.pbData:
                _kernel32.LocalFree(out_blob.pbData)


def vault_backend_name() -> str:
    if sys.platform == "win32":
        return "windows_dpapi"
    if sys.platform == "darwin" and shutil.which("security"):
        return "macos_keychain"
    if shutil.which("secret-tool"):
        return "linux_libsecret"
    return "unavailable"


def vault_supported() -> bool:
    return vault_backend_name() != "unavailable"


def save_secret(provider_id: str, secret: str) -> dict[str, str]:
    """Encrypt and store a provider API key using the OS keyring/DPAPI. Returns safe metadata only."""
    pid = validate_provider_id(provider_id)
    cleaned = str(secret or "").strip()
    if not cleaned:
        raise SecurityError("API Key 不能为空。")
    hint = mask_secret_hint(cleaned)
    backend = vault_backend_name()
    if backend == "unavailable":
        raise SecurityError("当前系统无可用硬件/系统钥匙串加密后端，请改用环境变量模式 (api_key_env)。")

    if backend == "windows_dpapi":
        entropy = f"dual-ai-swarm::{pid}".encode("utf-8")
        ct = _dpapi_protect(cleaned.encode("utf-8"), entropy)
        vdir = _vault_dir()
        vdir.mkdir(parents=True, exist_ok=True)
        path = _vault_meta_path(pid)
        tmp = path.with_suffix(".tmp")
        payload = {
            "version": 1,
            "backend": "windows_dpapi",
            "provider_id": pid,
            "hint": hint,
            "ciphertext": base64.b64encode(ct).decode("ascii"),
        }
        tmp.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    elif backend == "macos_keychain":
        proc = subprocess.run(
            ["security", "add-generic-password", "-U", "-a", pid, "-s", KEYCHAIN_SERVICE, "-w", cleaned],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            raise SecurityError("macOS Keychain 写入失败。")
        _write_hint_file(pid, backend, hint)
    elif backend == "linux_libsecret":
        proc = subprocess.run(
            ["secret-tool", "store", "--label", f"Dual AI Swarm ({pid})", "service", KEYCHAIN_SERVICE, "account", pid],
            input=cleaned,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            raise SecurityError("Linux Secret Service 写入失败。")
        _write_hint_file(pid, backend, hint)

    return {"secret_ref": f"vault:{pid}", "key_hint": hint, "backend": backend}


def _write_hint_file(pid: str, backend: str, hint: str) -> None:
    vdir = _vault_dir()
    vdir.mkdir(parents=True, exist_ok=True)
    path = _vault_meta_path(pid)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"version": 1, "backend": backend, "provider_id": pid, "hint": hint}, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def load_secret(provider_id: str) -> str | None:
    """Decrypt and return the stored secret in memory only; returns None if not stored."""
    pid = validate_provider_id(provider_id)
    path = _vault_meta_path(pid)
    backend = vault_backend_name()
    if backend == "windows_dpapi":
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            ct = base64.b64decode(str(data.get("ciphertext") or ""))
        except Exception:
            raise SecurityError(f"渠道 {pid} 本地密钥库记录损坏。") from None
        entropy = f"dual-ai-swarm::{pid}".encode("utf-8")
        return _dpapi_unprotect(ct, entropy).decode("utf-8")
    if backend == "macos_keychain":
        proc = subprocess.run(
            ["security", "find-generic-password", "-a", pid, "-s", KEYCHAIN_SERVICE, "-w"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None
    if backend == "linux_libsecret":
        proc = subprocess.run(
            ["secret-tool", "lookup", "service", KEYCHAIN_SERVICE, "account", pid],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None
    return None


def delete_secret(provider_id: str) -> bool:
    """Delete any encrypted vault secret and hint file for `provider_id`."""
    pid = validate_provider_id(provider_id)
    removed = False
    path = _vault_meta_path(pid)
    if path.is_file():
        path.unlink()
        removed = True
    backend = vault_backend_name()
    if backend == "macos_keychain":
        subprocess.run(
            ["security", "delete-generic-password", "-a", pid, "-s", KEYCHAIN_SERVICE],
            capture_output=True,
            timeout=10,
        )
    elif backend == "linux_libsecret":
        subprocess.run(
            ["secret-tool", "clear", "service", KEYCHAIN_SERVICE, "account", pid],
            capture_output=True,
            timeout=10,
        )
    return removed


def get_secret_hint(provider_id: str) -> dict[str, Any]:
    """Return non-sensitive metadata (has_key + masked hint) without ever reading/decrypting plaintext."""
    try:
        pid = validate_provider_id(provider_id)
    except SecurityError:
        return {"has_key": False, "key_hint": "", "backend": vault_backend_name()}
    path = _vault_meta_path(pid)
    if not path.is_file():
        return {"has_key": False, "key_hint": "", "backend": vault_backend_name()}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {
            "has_key": bool(data.get("ciphertext") or data.get("backend") != "windows_dpapi"),
            "key_hint": str(data.get("hint") or "••••"),
            "backend": str(data.get("backend") or vault_backend_name()),
        }
    except Exception:
        return {"has_key": False, "key_hint": "", "backend": vault_backend_name()}
