"""Abstract ProviderAdapter interface, safe stdlib HTTP client, and process-tree cleanup."""
from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
from typing import Any

from dual_ai.security import SecurityError, build_safe_env, redact_secrets, validate_endpoint
from dual_ai.types import InvokeResult, ProviderConfig, ProviderStatus
from dual_ai.vault import load_secret


class ProviderUnavailable(RuntimeError):
    """Raised when a provider or model is unavailable (auth, missing binary, unsupported model)."""


class ProviderLimitReached(ProviderUnavailable):
    """Raised on 429 / quota exhaustion so the router can skip the exhausted pool."""


def effort_timeout(effort: str | None, base_timeout: int = 200) -> int:
    if effort in ("xhigh", "max"):
        return max(base_timeout, 260)
    if effort == "high":
        return max(base_timeout, 220)
    return max(base_timeout, 180)


def classify_error(details: str, provider_label: str, *, http_status: int | None = None) -> None:
    safe_details = redact_secrets(details or "")
    low = safe_details.lower()
    if http_status == 429:
        raise ProviderLimitReached(f"{provider_label} 额度或速率受限 (HTTP 429)。")
    if http_status in (401, 403):
        raise ProviderUnavailable(f"{provider_label} 鉴权或登录不可用 (HTTP {http_status})。")
    if http_status == 404:
        raise ProviderUnavailable(f"{provider_label} 当前不提供所选型号或接口 (HTTP 404)。")
    if http_status is None:
        if any(w in low for w in ("quota", "rate limit", "resource_exhausted", "usage limit", "too many requests")):
            raise ProviderLimitReached(f"{provider_label} 额度或速率受限。")
        if any(w in low for w in ("sign in", "login", "authentication", "unauthenticated", "unauthorized")):
            raise ProviderUnavailable(f"{provider_label} 鉴权或登录不可用。")
        if any(w in low for w in ("invalid model", "unknown model", "model unavailable", "model_not_found")):
            raise ProviderUnavailable(f"{provider_label} 当前不提供所选型号。")
    snippet = safe_details.strip().splitlines()[-1][:160] if safe_details.strip() else ""
    msg = f"{provider_label} 未成功返回结果，未自动重试。"
    if snippet:
        msg += f" ({snippet})"
    raise RuntimeError(msg)


@contextmanager
def temporary_workspace():
    directory = tempfile.TemporaryDirectory(prefix="dual-ai-")
    try:
        yield directory.name
    finally:
        for delay in (0.0, 0.1, 0.3, 0.6):
            if delay:
                time.sleep(delay)
            try:
                directory.cleanup()
                break
            except PermissionError as err:
                if getattr(err, "winerror", None) != 32 or any(Path(directory.name).iterdir()):
                    break


def kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    """Terminate a child process and its own session/process-group cleanly without ever touching host group."""
    try:
        if proc.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
        else:
            try:
                pgid = os.getpgid(proc.pid)
                # Only kill process group if the child is its own session/group leader!
                if pgid == proc.pid and pgid != os.getpgrp():
                    os.killpg(pgid, signal.SIGKILL)
                else:
                    proc.kill()
            except Exception:
                proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_isolated_cli(
    command: list[str],
    stdin_text: str = "",
    *,
    timeout_sec: int = 25,
    extra_env: dict[str, str] | None = None,
    pass_env_keys: tuple[str, ...] = (),
    allow_proxy: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Execute a CLI command in an empty temp dir with an allowlisted env and tree cleanup."""
    env = build_safe_env(extra=extra_env, pass_env_keys=pass_env_keys, allow_proxy=allow_proxy)
    popen_kwargs: dict[str, Any] = {}
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        popen_kwargs["start_new_session"] = True

    with temporary_workspace() as workspace:
        proc = subprocess.Popen(
            command,
            cwd=workspace,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            **popen_kwargs,
        )
        try:
            stdout, stderr = proc.communicate(input=stdin_text, timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            kill_process_tree(proc)
            try:
                proc.communicate(timeout=2)
            except Exception:
                pass
            raise
        return subprocess.CompletedProcess(command, proc.returncode, stdout or "", stderr or "")


def safe_http_json(
    method: str,
    base_url: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    timeout_sec: int = 30,
    max_response_bytes: int = 4 * 1024 * 1024,
) -> tuple[int, Any, str]:
    """Send a strict, non-redirecting JSON HTTP request over stdlib http.client."""
    parsed = validate_endpoint(base_url, allow_path=True)
    host = parsed.hostname or ""
    port = parsed.port
    base_path = parsed.path.rstrip("/")
    rel_path = path if path.startswith("/") else f"/{path}"
    # Avoid duplicating version prefix (e.g. /v1, /v4, /api/v3) when rel_path starts with /v1/
    if re.search(r"/v\d+$", base_path) and (rel_path == "/v1" or rel_path.startswith("/v1/")):
        full_path = base_path + rel_path[3:]
    elif base_path.endswith("/v1beta") and rel_path.startswith("/v1beta/"):
        full_path = base_path + rel_path[7:]
    else:
        full_path = base_path + rel_path

    req_headers = {"Accept": "application/json", "User-Agent": "dual-ai-swarm/1.0"}
    if headers:
        req_headers.update(headers)
    payload_bytes = None
    if body is not None:
        payload_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    conn: http.client.HTTPConnection
    if parsed.scheme == "https":
        conn = http.client.HTTPSConnection(host, port, timeout=timeout_sec)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout_sec)

    try:
        conn.request(method.upper(), full_path, body=payload_bytes, headers=req_headers)
        resp = conn.getresponse()
        # NEVER follow 3xx redirects to prevent SSRF / channel escape!
        if 300 <= resp.status < 400:
            raise SecurityError(f"渠道返回了未经授权的重定向 ({resp.status})，已阻断。")
        raw = resp.read(max_response_bytes).decode("utf-8", errors="replace")
        try:
            parsed_body = json.loads(raw) if raw.strip() else None
        except ValueError:
            parsed_body = None
        return resp.status, parsed_body, raw
    finally:
        conn.close()


def resolve_provider_api_key(
    config: ProviderConfig,
    *,
    default_env: str = "",
    transient_key: str = "",
    required: bool = True,
) -> str:
    """Resolve an API key from transient probe input, OS Vault, or environment variable."""
    if transient_key.strip():
        return transient_key.strip()
    if config.secret_ref.startswith("vault:"):
        stored = load_secret(config.id)
        if stored:
            return stored.strip()
        if not config.api_key_env:
            if required:
                raise ProviderUnavailable(f"渠道 {config.id} 的安全密钥库凭据缺失，请重新录入 API Key。")
            return ""
    env_name = config.api_key_env or default_env
    if env_name:
        key = os.environ.get(env_name, "").strip()
        if key:
            return key
        if required:
            raise ProviderUnavailable(f"缺少环境变量 {env_name}。")
        return ""
    if required and config.auth_mode not in ("local_gateway", "oauth", "auto"):
        raise ProviderUnavailable(f"渠道 {config.id} 未配置 API Key 或环境变量。")
    return ""


class ProviderAdapter(ABC):
    """Unified read-only adapter contract for CLI, OAuth subscription, and HTTP API relays."""

    def __init__(
        self,
        config: ProviderConfig,
        *,
        verify_binding: bool = True,
        transient_api_key: str = "",
    ) -> None:
        self.config = config
        self._verify_binding = verify_binding
        self._transient_api_key = str(transient_api_key or "").strip()

    @property
    def provider_id(self) -> str:
        return self.config.id

    @abstractmethod
    def check_status(self) -> ProviderStatus:
        """Discover models, check quota/balance, and verify channel security."""

    @abstractmethod
    def invoke(
        self,
        prompt: str,
        *,
        model: str,
        effort: str | None = None,
        timeout_sec: int | None = None,
    ) -> tuple[str, str]:
        """Execute a single read-only turn and return (actual_model, reply_text)."""

    def invoke_with_usage(
        self,
        prompt: str,
        *,
        model: str,
        effort: str | None = None,
        timeout_sec: int | None = None,
        capability_hints: dict[str, Any] | None = None,
    ) -> InvokeResult:
        """Execute a single turn returning structured InvokeResult(model, text, usage, downgraded_capability)."""
        actual_model, reply = self.invoke(prompt, model=model, effort=effort, timeout_sec=timeout_sec)
        return InvokeResult(model=actual_model, text=reply, usage=None, downgraded_capability=None)
