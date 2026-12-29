"""Centralized security policy for Dual AI Swarm.

Every outbound request, attachment, exception, HUD event, and MCP response
passes through this module so no adapter can bypass channel locks or leak secrets.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
from typing import Any
from urllib.parse import SplitResult, urlsplit


MAX_MATERIAL_BYTES = 512 * 1024
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
PROVIDER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")
RESERVED_PROVIDER_NAMES = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})
ENV_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
FORBIDDEN_ENV_VARS = frozenset({
    "PATH", "PATHEXT", "HOME", "USERPROFILE", "USERNAME", "APPDATA", "LOCALAPPDATA",
    "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PYTHONPATH", "PYTHONHOME",
    "LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "DUAL_AI_HOME",
    "DUAL_AI_WORKER", "DUAL_AI_MCP_APP_HTML",
})

SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [\w ]*PRIVATE KEY-----[\s\S]*?-----END [\w ]*PRIVATE KEY-----"),
    re.compile(r"-----BEGIN [\w ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:sk-dai-[0-9a-fA-F]{6,16}\.[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{32,}|gh[pousr]_[A-Za-z0-9]{24,}|github_pat_[A-Za-z0-9_]{30,})"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE),
    re.compile(r"(?<=[?&]key=)[^&\s\"']{8,}", re.IGNORECASE),
    re.compile(
        r"\b(?:api[_-]?key|password|passwd|access_token|refresh_token|cookie|client_secret|authorization)"
        r"[\"']?\s*[:=]\s*[\"']?[^\s\"',;]{8,}",
        re.IGNORECASE,
    ),
)

PRIVATE_PATH_RE = re.compile(
    r"^(?:\.env(?:\..*)?|\.git|\.ssh|\.aws|\.gnupg|\.npmrc|\.pypirc|\.netrc|\.codex|\.gemini|\.dual-ai|"
    r"id_(?:ed25519|rsa|ecdsa).*|credentials.*|auth\.json|hud\.state\.json|secrets?\..*|"
    r".*\.(?:pem|p12|pfx|key|kdbx|sha256))$",
    re.IGNORECASE,
)

SAFE_CHILD_ENV_KEYS = frozenset({
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "PATH",
    "PATHEXT",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "USERPROFILE",
    "USERNAME",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "LANG",
    "LC_ALL",
    "TERM",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
    "XDG_DATA_HOME",
    "NO_PROXY",
})


class SecurityError(ValueError):
    """Raised when a security policy blocks an unsafe path, secret, or endpoint."""


def contains_secret(text: str) -> bool:
    if not text:
        return False
    return any(pattern.search(text) for pattern in SECRET_PATTERNS)


def redact_secrets(text: str) -> str:
    """Redact potential credentials before emitting text to logs, HUD events, or errors."""
    if not text:
        return text
    cleaned = str(text)
    for pattern in SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


_SAFE_META_KEYS = frozenset({
    "api_key_env",
    "secret_ref",
    "key_hint",
    "key_source",
    "has_key",
    "has_auth_token",
    "has_monthly_token_limit",
})

_NUMERIC_USAGE_TOKEN_KEYS = frozenset({
    "token_count",
    "input_tokens",
    "output_tokens",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "max_tokens",
    "reasoning_tokens",
    "cached_tokens",
    "cached_input_tokens",
    "cache_read_tokens",
    "cache_read_input_tokens",
    "cache_write_tokens",
    "cache_creation_input_tokens",
    "thoughts_token_count",
    "tokens_per_sec",
    "today_tokens",
    "week_tokens",
    "all_time_tokens",
    "today_input",
    "today_output",
    "today_reasoning",
    "today_cached",
    "estimated_input_tokens",
    "used_tokens",
    "reserved_tokens",
    "tokens_used",
    "est_tokens",
    "actual_tokens",
})

_NUMERIC_QUOTA_LIMIT_TOKEN_KEYS = frozenset({
    "monthly_token_limit",
    "quota_limit_tokens",
})


def redact_obj(obj: Any, *, _depth: int = 0) -> Any:
    """Recursively redact secrets inside JSON-serializable payloads with strict numeric whitelist."""
    if _depth > 24:
        return "[REDACTED:MAX_DEPTH]"
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return "[REDACTED:BYTES]"
    if isinstance(obj, list):
        return [redact_obj(item, _depth=_depth + 1) for item in obj]
    if isinstance(obj, (tuple, set, frozenset)):
        return [redact_obj(item, _depth=_depth + 1) for item in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            raw_k = str(k)
            safe_k = redact_secrets(raw_k) if contains_secret(raw_k) else raw_k
            key_low = raw_k.lower().replace("-", "_")
            is_sensitive_key = any(
                tok in key_low for tok in ("api_key", "secret", "password", "token", "authorization")
            )
            if is_sensitive_key:
                if key_low in _SAFE_META_KEYS:
                    out[safe_k] = redact_obj(v, _depth=_depth + 1)
                elif (
                    key_low in _NUMERIC_USAGE_TOKEN_KEYS
                    and isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and (isinstance(v, int) or math.isfinite(v))
                    and 0 <= v <= 1_000_000_000_000
                ):
                    out[safe_k] = v
                elif (
                    key_low in _NUMERIC_QUOTA_LIMIT_TOKEN_KEYS
                    and isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and (isinstance(v, int) or math.isfinite(v))
                    and (v == -1 or 0 <= v <= 1_000_000_000_000)
                ):
                    out[safe_k] = v
                else:
                    out[safe_k] = "[REDACTED]"
            else:
                out[safe_k] = redact_obj(v, _depth=_depth + 1)
        return out
    return obj


def load_safe_materials(
    file_names: list[str] | tuple[str, ...],
    brief: str,
    *,
    root: Path | None = None,
    max_bytes: int = MAX_MATERIAL_BYTES,
    check_secrets: bool = True,
) -> dict[str, str]:
    """Read explicitly authorized project-relative UTF-8 files with strict containment."""
    workspace_root = (root or Path.cwd()).resolve()
    has_files = any(str(fn or "").strip() for fn in (file_names or ()))
    if has_files:
        home_dir = Path.home().resolve()
        low_parts = {pt.lower() for pt in workspace_root.parts}
        if (
            workspace_root.parent == workspace_root
            or workspace_root == home_dir
            or ".gemini" in low_parts
            or workspace_root.name.lower() in ("system32", "syswow64", "windows")
        ):
            raise SecurityError("缺少明确的项目工作目录 cwd，已安全拒绝以用户主目录或系统目录作为附件根目录。")
    content: dict[str, str] = {}
    size = len((brief or "").encode("utf-8"))
    if size > max_bytes:
        raise SecurityError(f"材料超过单次 {max_bytes // 1024} KiB 上限，请分批提交。")

    for raw_name in file_names or ():
        name = str(raw_name).strip()
        if not name:
            continue
        relative = Path(name)
        if relative.is_absolute() or relative.anchor or ".." in relative.parts or ":" in name:
            raise SecurityError("仅允许当前项目内的相对文件路径。")
        try:
            resolved = (workspace_root / relative).resolve(strict=True)
        except OSError:
            raise SecurityError(f"找不到文件或无读取权限：{name}") from None
        if not resolved.is_relative_to(workspace_root) or not resolved.is_file():
            raise SecurityError("文件不属于当前项目目录或并非普通文件。")
        rel_parts = (*relative.parts, *resolved.relative_to(workspace_root).parts)
        if any(PRIVATE_PATH_RE.match(part) for part in rel_parts):
            raise SecurityError(f"拒绝共享凭据文件或私有配置：{name}")
        with resolved.open("rb") as stream:
            payload = stream.read(max_bytes - size + 1)
        size += len(payload)
        if size > max_bytes:
            raise SecurityError(f"材料超过单次 {max_bytes // 1024} KiB 上限，请分批提交。")
        if b"\x00" in payload:
            raise SecurityError(f"文件 {name} 疑似二进制文件，请先提取纯文本。")
        try:
            content[relative.as_posix()] = payload.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise SecurityError(f"文件 {name} 非有效 UTF-8 文本，请先转换编码。") from None

    if check_secrets and any(contains_secret(text) for text in (brief, *content.keys(), *content.values())):
        raise SecurityError("检测到疑似密钥或凭据，已在本地拦截。请先脱敏后再发送。")
    return content


def validate_provider_id(provider_id: str) -> str:
    """Enforce strict safe characters & length for provider IDs used in config/bindings/vault paths."""
    pid = str(provider_id or "").strip().lower()
    if not pid or not PROVIDER_ID_RE.fullmatch(pid):
        raise SecurityError("Provider ID 仅支持 1-48 位小写字母、数字、点、下划线或短横线，且须以字母或数字开头。")
    if pid in RESERVED_PROVIDER_NAMES or ".." in pid:
        raise SecurityError(f"Provider ID 不能使用保留名称或连续点号：{pid}")
    return pid


def validate_env_var_name(env_name: str) -> str:
    """Validate optional environment variable reference name and block dangerous system env names."""
    cleaned = str(env_name or "").strip()
    if not cleaned:
        return ""
    if not ENV_VAR_RE.fullmatch(cleaned) or cleaned in FORBIDDEN_ENV_VARS:
        raise SecurityError(f"非法的环境变量名称：{cleaned}")
    return cleaned


def mask_secret_hint(secret: str) -> str:
    """Return a non-reversible masked hint for display without ever exposing plaintext."""
    raw = str(secret or "").strip()
    if not raw:
        return ""
    if len(raw) <= 8:
        return "••••"
    prefix = raw[:3] if raw[:3].isalpha() or raw.startswith("sk-") else ""
    return f"{prefix}••••{raw[-4:]}"


def validate_endpoint(base_url: str, *, allow_path: bool = True) -> SplitResult:
    """Validate and normalize a provider endpoint URL (HTTPS remote, HTTP loopback-only)."""
    raw = str(base_url or "").strip().rstrip("/")
    if not raw:
        raise SecurityError("缺少有效的服务地址 base_url。")
    parsed = urlsplit(raw)
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise SecurityError("服务地址不允许包含鉴权信息、查询串或片段。")
    host = (parsed.hostname or "").lower()
    if not host:
        raise SecurityError("服务地址缺少主机名。")
    try:
        ip_obj = ipaddress.ip_address(host.strip("[]"))
        if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
            raise SecurityError("不允许访问链路本地、多播或未指定 IP 地址。")
    except ValueError:
        pass
    if parsed.scheme == "http":
        if host not in LOCAL_HOSTS:
            raise SecurityError("非本机回环地址必须使用 HTTPS 协议。")
    elif parsed.scheme != "https":
        raise SecurityError(f"不支持的协议：{parsed.scheme}")
    if not allow_path and parsed.path not in ("", "/"):
        raise SecurityError("当前渠道地址不允许包含附加路径。")
    return parsed


def normalize_endpoint_key(base_url: str) -> str:
    parsed = validate_endpoint(base_url, allow_path=True)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{parsed.hostname.lower()}:{port}{path}"


def compute_provider_fingerprint(provider_id: str, settings: dict[str, Any]) -> str:
    """Compute a model-agnostic SHA-256 fingerprint locking provider + normalized endpoint + auth settings."""
    payload = json.dumps([provider_id, settings], sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def verify_provider_binding(
    binding_file: Path,
    provider_id: str,
    settings: dict[str, Any],
    *,
    legacy_model: str | None = None,
    require_binding: bool = False,
) -> None:
    """Verify an authorized provider binding file; raises SecurityError on missing/corrupt/mismatched binding."""
    if not binding_file.is_file():
        if require_binding:
            raise SecurityError(
                f"渠道 {provider_id} 尚未完成安全绑定，已拒绝发送请求；请先运行 `dual-ai bind {provider_id}` 或通过 `dual-ai init` 初始化。"
            )
        return
    try:
        saved = binding_file.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        raise SecurityError(f"渠道 {provider_id} 的安全绑定指纹已损坏，已暂停调用。") from None
    if not re.fullmatch(r"[0-9a-f]{64}", saved):
        raise SecurityError(f"渠道 {provider_id} 的安全绑定指纹格式非法，已暂停调用。")
    expected = compute_provider_fingerprint(provider_id, settings)
    if saved == expected:
        return
    if legacy_model is not None:
        legacy_payload = json.dumps([provider_id, legacy_model, settings], sort_keys=True, ensure_ascii=True)
        legacy_fp = hashlib.sha256(legacy_payload.encode("utf-8")).hexdigest()
        if saved == legacy_fp:
            return
    raise SecurityError("已授权的渠道服务商或端点配置已变更，已暂停调用，请先核对配置。")


def write_provider_binding(binding_file: Path, provider_id: str, settings: dict[str, Any]) -> str:
    fp = compute_provider_fingerprint(provider_id, settings)
    binding_file.parent.mkdir(parents=True, exist_ok=True)
    binding_file.write_text(fp + "\n", encoding="ascii")
    return fp


def _strip_proxy_credentials(val: str) -> str:
    raw = str(val or "").strip()
    if not raw:
        return raw
    has_scheme = "://" in raw
    probe = raw if has_scheme else f"http://{raw}"
    parsed = urlsplit(probe)
    if parsed.username is None and parsed.password is None:
        return raw
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{parsed.port}" if parsed.port else host
    if not has_scheme:
        return f"{netloc}{parsed.path}"
    return f"{parsed.scheme}://{netloc}{parsed.path}"


def build_safe_env(
    *,
    extra: dict[str, str] | None = None,
    pass_env_keys: tuple[str, ...] = (),
    allow_proxy: bool = False,
) -> dict[str, str]:
    """Construct an isolated allowlisted environment for child worker processes."""
    allowed = {k.upper() for k in SAFE_CHILD_ENV_KEYS} | {k.upper() for k in pass_env_keys if k}
    if allow_proxy:
        allowed |= {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}
    clean: dict[str, str] = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if ku not in allowed:
            continue
        if ku in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            clean[k] = _strip_proxy_credentials(v)
        else:
            clean[k] = v
    clean["DUAL_AI_WORKER"] = "1"
    if extra:
        for k, v in extra.items():
            if v is not None:
                clean[k] = str(v)
    return clean


def generate_session_token() -> str:
    return secrets.token_urlsafe(24)


def is_safe_local_host(host_header: str, *, expected_port: int | None = None) -> bool:
    raw = str(host_header or "").strip().lower()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    port_str = ""
    if raw.startswith("["):
        if "]" not in raw:
            return False
        head, _, tail = raw.partition("]")
        host = head.lstrip("[")
        if tail:
            if not tail.startswith(":"):
                return False
            port_str = tail[1:]
    else:
        if ":" in raw:
            host, _, port_str = raw.partition(":")
        else:
            host = raw
    if host not in LOCAL_HOSTS:
        return False
    if port_str:
        if not port_str.isdigit():
            return False
        if expected_port is not None and int(port_str) != int(expected_port):
            return False
    elif expected_port is not None and int(expected_port) not in (80, 443):
        return False
    return True


def is_safe_local_origin(origin_header: str, *, allow_tauri: bool = False) -> bool:
    raw = str(origin_header or "").strip()
    if not raw:
        return True  # Non-browser native clients (Python/CLI) do not send Origin
    if raw.lower() == "null":
        return False
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower()
    if allow_tauri and (
        (parsed.scheme == "tauri" and host == "localhost")
        or (parsed.scheme in ("http", "https") and host == "tauri.localhost")
    ):
        return True
    if parsed.scheme not in ("http", "https"):
        return False
    return host in LOCAL_HOSTS
