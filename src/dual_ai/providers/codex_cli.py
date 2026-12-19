"""Official Codex CLI adapter supporting Custom API Relay, Local Gateway, and ChatGPT OAuth."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
from typing import Any

from dual_ai.config import detect_cli_binary, read_codex_toml_readonly
from dual_ai.discovery import build_ranked_catalog, load_codex_models_cache
from dual_ai.providers.base import (
    ProviderAdapter,
    ProviderUnavailable,
    classify_error,
    effort_timeout,
    kill_process_tree,
    run_isolated_cli,
    safe_http_json,
    temporary_workspace,
)
from dual_ai.security import LOCAL_HOSTS, SecurityError, build_safe_env, validate_endpoint, verify_provider_binding
from dual_ai.sse_tap import extract_usage_from_json
from dual_ai.types import InvokeResult, ModelCapabilities, ProviderConfig, ProviderStatus, TokenUsage


OPENAI_CHATGPT_FLAGS = ["-c", 'model_provider="openai"', "-c", 'forced_login_method="chatgpt"']
CODEX_DISABLE_FEATURES = (
    "shell_tool",
    "unified_exec",
    "multi_agent",
    "multi_agent_v2",
    "browser_use",
    "apps",
    "plugins",
    "hooks",
    "view_image",
)


def _codex_binding_path() -> Path:
    return Path.home() / ".codex" / "dual-ai" / "sub2api.sha256"


def _chatgpt_isolated_home() -> Path:
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        return Path(local_app) / "Dual-AI" / "codex-home"
    return Path.home() / ".dual-ai" / "codex-chatgpt-home"


class CodexCLIAdapter(ProviderAdapter):
    """Drives official Codex CLI read-only without ever modifying ~/.codex/config.toml."""

    def __init__(self, config: ProviderConfig) -> None:
        super().__init__(config)
        self._cached_gateway: dict[str, Any] | None = None

    def _binary(self) -> str:
        explicit = self.config.cli_path.strip()
        if explicit and Path(explicit).is_file():
            return explicit
        found = detect_cli_binary("codex")
        if not found:
            raise ProviderUnavailable("未找到官方 Codex CLI（codex）。")
        return found

    def _inspect_gateway(self) -> dict[str, Any] | None:
        cfg_path = Path.home() / ".codex" / "config.toml"
        binding_file = _codex_binding_path()
        if not cfg_path.is_file():
            if binding_file.is_file():
                raise ProviderUnavailable("已授权的 Codex API 配置文件 ~/.codex/config.toml 缺失。")
            return None

        cfg = read_codex_toml_readonly(cfg_path)
        provider = str(cfg.get("model_provider") or "").strip()
        providers_map = cfg.get("model_providers") if isinstance(cfg.get("model_providers"), dict) else {}
        settings = providers_map.get(provider) if isinstance(providers_map.get(provider), dict) else {}
        use_api = binding_file.is_file()

        if use_api:
            if provider != "custom":
                raise ProviderUnavailable("Codex API 服务商已变更，已暂停调用，请先核对配置。")
            try:
                verify_provider_binding(
                    binding_file,
                    provider,
                    settings,
                    legacy_model=str(cfg.get("model") or ""),
                )
            except SecurityError as exc:
                raise ProviderUnavailable(str(exc)) from None
        elif provider != "magpie":
            return None

        base_url = str(settings.get("base_url") or "").strip()
        if settings.get("requires_openai_auth"):
            raise ProviderUnavailable("请检查 Codex 网关的认证要求。")

        try:
            parsed = validate_endpoint(base_url, allow_path=not use_api)
        except SecurityError as exc:
            raise ProviderUnavailable(str(exc)) from None

        if not use_api:
            host = (parsed.hostname or "").lower()
            if host not in LOCAL_HOSTS:
                raise ProviderUnavailable("本机 Codex 网关地址仅允许回环地址（127.0.0.1/localhost），已阻断。")
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            try:
                with socket.create_connection((host, port), timeout=3):
                    pass
            except OSError:
                raise ProviderUnavailable("本机 Codex 回环网关未连接。") from None

        mcp_disable_flags: list[str] = []
        mcp_map = cfg.get("mcp_servers") if isinstance(cfg.get("mcp_servers"), dict) else {}
        for name in mcp_map:
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", str(name)):
                raise ProviderUnavailable("无法为本次只读调用关闭某个 MCP 服务。")
            mcp_disable_flags.extend(["-c", f"mcp_servers.{name}.enabled=false"])

        return {
            "mode": "custom_gateway" if use_api else "local_gateway",
            "provider": provider,
            "base_url": base_url.rstrip("/"),
            "config_model": str(cfg.get("model") or "").strip() or None,
            "mcp_disable_flags": mcp_disable_flags,
        }

    def _api_key(self) -> str:
        env_name = self.config.api_key_env or "SUB2API_API_KEY"
        return os.environ.get(env_name, "").strip()

    def _fetch_live_models(self, base_url: str) -> set[str] | None:
        key = self._api_key()
        if not key:
            return None
        try:
            status, body, _ = safe_http_json(
                "GET",
                base_url,
                "/v1/models",
                headers={"Authorization": f"Bearer {key}"},
                timeout_sec=8,
            )
            if status in (401, 403):
                raise ProviderUnavailable("Codex API 授权被拒绝，请检查密钥。")
            if status != 200 or not isinstance(body, dict):
                return None
            items = body.get("data") or body.get("models") or []
            ids = {
                str(item.get("id") or item.get("slug") or "").strip()
                for item in items
                if isinstance(item, dict)
            }
            ids.discard("")
            return ids or None
        except SecurityError as exc:
            raise ProviderUnavailable(str(exc)) from None
        except ProviderUnavailable:
            raise
        except Exception:
            return None

    def _fetch_balance(self, base_url: str) -> float | None:
        key = self._api_key()
        if not key:
            raise ProviderUnavailable("当前进程未读取到 SUB2API_API_KEY，请检查环境变量。")
        try:
            status, body, _ = safe_http_json(
                "GET",
                base_url,
                "/v1/usage",
                headers={"Authorization": f"Bearer {key}"},
                timeout_sec=10,
            )
            if status in (401, 403):
                raise ProviderUnavailable("Codex API 授权被拒绝，请检查密钥。")
            if status != 200 or not isinstance(body, dict):
                return None
            if body.get("isValid") is False:
                raise ProviderUnavailable("Codex API 密钥当前不可用。")
            amt = body.get("balance")
            if body.get("unit") == "USD" and isinstance(amt, (int, float)) and math.isfinite(amt):
                return float(amt)
            return None
        except SecurityError as exc:
            raise ProviderUnavailable(str(exc)) from None
        except ProviderUnavailable:
            raise
        except Exception:
            return None

    def _rpc(self, proc: subprocess.Popen[str], method: str, req_id: int | None, params: dict[str, Any]) -> Any:
        msg: dict[str, Any] = {"method": method, "params": params}
        if req_id is not None:
            msg["id"] = req_id
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        if req_id is None:
            return None
        for line in proc.stdout:
            s = line.strip()
            if not s or not s.startswith("{"):
                continue
            try:
                event = json.loads(s)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("id") == req_id:
                if "error" in event:
                    raise ProviderUnavailable("Codex 会员状态查询失败。")
                return event.get("result")
        raise ProviderUnavailable("Codex 会员状态查询超时或连接中断。")

    def _query_chatgpt_quota(self, binary: str) -> dict[str, float]:
        chatgpt_home = _chatgpt_isolated_home()
        extra_env = {"CODEX_HOME": str(chatgpt_home)} if chatgpt_home.is_dir() else None
        cmd = [binary, "app-server", "--listen", "stdio://", *OPENAI_CHATGPT_FLAGS]
        with temporary_workspace() as workspace:
            popen_kwargs: dict[str, Any] = {}
            if os.name == "nt":
                popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            else:
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(
                cmd,
                cwd=workspace,
                env=build_safe_env(extra=extra_env),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                encoding="utf-8",
                errors="replace",
                **popen_kwargs,
            )
            timer = threading.Timer(22.0, kill_process_tree, args=(proc,))
            timer.start()
            try:
                self._rpc(proc, "initialize", 1, {"clientInfo": {"name": "dual_ai", "version": "1.0.0"}})
                self._rpc(proc, "initialized", None, {})
                info = self._rpc(proc, "account/read", 2, {"refreshToken": False})
                if (info.get("account") or {}).get("type") != "chatgpt":
                    raise ProviderUnavailable("Codex CLI 未使用 ChatGPT 账号登录，可运行 `codex login`。")
                limits = self._rpc(proc, "account/rateLimits/read", 3, {})
                quota = (limits.get("rateLimitsByLimitId") or {}).get("codex") or limits.get("rateLimits") or {}
                remaining: dict[str, float] = {}
                for slot in ("primary", "secondary"):
                    win = quota.get(slot)
                    if isinstance(win, dict) and win.get("usedPercent") is not None:
                        label = {300: "5h", 10080: "weekly"}.get(win.get("windowDurationMins"), slot)
                        remaining[label] = max(0.0, 100.0 - float(win["usedPercent"]))
                if quota.get("rateLimitReachedType"):
                    remaining["limit"] = 0.0
                if not remaining:
                    raise ProviderUnavailable("未获取到 Codex ChatGPT 会员余量。")
                return remaining
            finally:
                try:
                    if proc.stdin:
                        proc.stdin.close()
                    proc.wait(timeout=2)
                except Exception:
                    kill_process_tree(proc)
                timer.cancel()

    def check_status(self) -> ProviderStatus:
        try:
            binary = self._binary()
            gateway = self._inspect_gateway()
            self._cached_gateway = gateway
            if gateway:
                cache_map = load_codex_models_cache()
                live_ids = self._fetch_live_models(gateway["base_url"]) if gateway["mode"] in ("custom_gateway", "local_gateway") else None
                balance = self._fetch_balance(gateway["base_url"]) if gateway["mode"] == "custom_gateway" else None
                caps, flagship, fast, large_ctx, source = build_ranked_catalog(
                    live_ids,
                    provider_id=self.provider_id,
                    default_family="codex",
                    alias_override="codex",
                    cache_map=cache_map,
                    fallback_model=gateway.get("config_model"),
                    allowlist=self.config.model_allowlist or None,
                    supports_responses_api=True,
                    pin_flagship=self.config.pin_flagship or None,
                    pin_fast=self.config.pin_fast or None,
                )
                notices: list[str] = []
                available = True
                if gateway["mode"] == "custom_gateway":
                    if balance is None:
                        notices.append("Codex API 余额未知，按原服务商规则计费。")
                    elif balance <= 0:
                        notices.append("Codex API 余额不足，已暂停调用。")
                        available = False
                else:
                    notices.append("Codex 复用本机回环网关，余量和计费方式未知。")
                return ProviderStatus(
                    provider_id=self.provider_id,
                    kind=self.config.kind,
                    display_name=self.config.display_name or "Codex CLI",
                    available=available and bool(caps),
                    auth_mode=gateway["mode"],
                    balance_usd=balance,
                    discovery_source=source,
                    models=caps,
                    flagship=flagship,
                    fast=fast,
                    large_context=large_ctx,
                    notices=notices,
                    metadata={"config_default": gateway.get("config_model"), "gateway": gateway},
                )

            remaining = self._query_chatgpt_quota(binary)
            default_cap = ModelCapabilities(
                slug="codex-default",
                provider_id=self.provider_id,
                family="codex",
                alias="codex",
                display_name="Codex (ChatGPT OAuth)",
                tier="flagship",
                priority=10,
                default_effort="medium",
                supported_efforts=("low", "medium", "high", "xhigh"),
                auto_efforts=("low", "medium", "high", "xhigh"),
                verified=True,
            )
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Codex CLI (ChatGPT)",
                available=min(remaining.values(), default=0.0) > 0,
                auth_mode="oauth",
                remaining_percent=remaining,
                discovery_source="chatgpt_oauth",
                models=[default_cap],
                flagship="codex-default",
                fast="codex-default",
                large_context="codex-default",
            )
        except ProviderUnavailable as exc:
            return ProviderStatus(
                provider_id=self.provider_id,
                kind=self.config.kind,
                display_name=self.config.display_name or "Codex CLI",
                available=False,
                error=str(exc),
                notices=[str(exc)],
            )

    def invoke_with_usage(
        self,
        prompt: str,
        *,
        model: str,
        effort: str | None = None,
        timeout_sec: int | None = None,
        capability_hints: dict[str, Any] | None = None,
    ) -> InvokeResult:
        binary = self._binary()
        gateway = self._inspect_gateway()  # Re-verify security binding before EVERY invocation!
        flags: list[str] = []
        extra_env: dict[str, str] | None = None
        if gateway:
            flags.extend(["-c", f'model_provider="{gateway["provider"]}"', "-c", "notify=[]", *gateway["mcp_disable_flags"]])
            if model and model != "codex-default":
                flags.extend(["-m", model])
        else:
            flags.extend(["--ignore-user-config", *OPENAI_CHATGPT_FLAGS])
            chatgpt_home = _chatgpt_isolated_home()
            if chatgpt_home.is_dir():
                extra_env = {"CODEX_HOME": str(chatgpt_home)}
            if model and model != "codex-default":
                flags.extend(["-m", model])
        extra_env = {**(extra_env or {}), "DUAL_AI_CALL_DEPTH": "1"}

        if effort and effort != "default":
            eff_mapped = "xhigh" if str(effort).strip().lower() == "max" else str(effort).strip().lower()
            if eff_mapped in ("low", "medium", "high", "xhigh"):
                flags.extend(["-c", f'model_reasoning_effort="{eff_mapped}"'])

        cmd = [
            binary,
            "exec",
            "--ephemeral",
            *flags,
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--json",
            "-c",
            'web_search="disabled"',
            "-c",
            "project_doc_max_bytes=0",
        ]
        for feat in CODEX_DISABLE_FEATURES:
            cmd.extend(["--disable", feat])
        cmd.append("-")

        effective_timeout = timeout_sec or effort_timeout(effort, self.config.timeout_sec)
        pass_keys: tuple[str, ...] = ()
        if gateway and gateway.get("mode") == "custom_gateway":
            pass_keys = (self.config.api_key_env or "SUB2API_API_KEY",)
        try:
            outcome = run_isolated_cli(
                cmd,
                prompt,
                timeout_sec=effective_timeout,
                extra_env=extra_env,
                pass_env_keys=pass_keys,
            )
        except subprocess.TimeoutExpired as exc:
            raise ProviderUnavailable(f"Codex CLI 执行超时（>{effective_timeout}s）。") from exc
        errors = [outcome.stderr]
        answer = ""
        complete = False
        reported_model: str | None = None
        usage = None
        for line in outcome.stdout.splitlines():
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            kind = ev.get("type")
            if kind in ("session.configured", "thread.started") and isinstance(ev.get("model"), str):
                reported_model = ev["model"]
            elif kind == "item.completed" and (ev.get("item") or {}).get("type") == "agent_message":
                txt = str(ev["item"].get("text") or "").strip()
                if txt:
                    answer = txt
            elif kind == "turn.completed":
                complete = True
                parsed_u = extract_usage_from_json(ev, "codex_cli")
                if parsed_u is not None:
                    if usage is None:
                        usage = parsed_u
                    else:
                        usage = TokenUsage(
                            input_tokens=usage.input_tokens + parsed_u.input_tokens,
                            output_tokens=usage.output_tokens + parsed_u.output_tokens,
                            reasoning_tokens=usage.reasoning_tokens + parsed_u.reasoning_tokens,
                            cached_tokens=usage.cached_tokens + parsed_u.cached_tokens,
                            total_tokens=(usage.input_tokens + parsed_u.input_tokens)
                            + (usage.output_tokens + parsed_u.output_tokens),
                            estimated=usage.estimated or parsed_u.estimated,
                            source="codex_cli",
                        )
            elif kind in ("error", "turn.failed"):
                errors.append(str(ev))
        if outcome.returncode != 0 or not complete or not answer:
            classify_error(" ".join(errors), "Codex")
        return InvokeResult(model=reported_model or model or "codex", text=answer, usage=usage)

    def invoke(
        self,
        prompt: str,
        *,
        model: str,
        effort: str | None = None,
        timeout_sec: int | None = None,
    ) -> tuple[str, str]:
        res = self.invoke_with_usage(prompt, model=model, effort=effort, timeout_sec=timeout_sec)
        return res.model, res.text
