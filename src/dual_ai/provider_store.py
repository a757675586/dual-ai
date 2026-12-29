"""Transactional ProviderService: presets, OS-vault credentials, discovery, and live probe."""
from __future__ import annotations

import os
from typing import Any

from dual_ai.config import (
    auto_detect_providers,
    bind_http_provider,
    cross_process_lock,
    get_bindings_dir,
    get_config_path,
    get_dual_ai_home,
    load_config,
    save_config,
)
from dual_ai.providers import create_adapter
from dual_ai.providers.anthropic_compat import AnthropicCompatAdapter
from dual_ai.providers.base import safe_http_json
from dual_ai.providers.gemini_api import GeminiAPIAdapter
from dual_ai.providers.openai_compat import OpenAICompatAdapter
from dual_ai.security import (
    LOCAL_HOSTS,
    SecurityError,
    validate_endpoint,
    validate_env_var_name,
    validate_provider_id,
)
from dual_ai.types import ProviderConfig
from dual_ai.vault import delete_secret, get_secret_hint, save_secret, vault_backend_name, vault_supported


HTTP_KINDS = frozenset({"openai_compat", "anthropic_compat", "gemini_api"})
VALID_KINDS = frozenset({
    "codex_cli",
    "antigravity_cli",
    "claude_cli",
    "gemini_cli",
    "openai_compat",
    "anthropic_compat",
    "gemini_api",
})
VALID_WIRE_APIS = frozenset({"chat_completions", "responses", "messages", "generate_content"})
VALID_FAMILIES = frozenset({"codex", "openai", "claude", "gemini", "custom"})

PROVIDER_PRESETS: list[dict[str, Any]] = [
    {
        "preset_id": "openai",
        "label": "OpenAI",
        "category": "official",
        "kind": "openai_compat",
        "wire_api": "responses",
        "family": "codex",
        "auth_mode": "api_key",
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "OPENAI_API_KEY",
        "default_model": "gpt-5.4",
        "usage_path": "",
        "desc_zh": "OpenAI 官方 Responses / Chat 接口",
        "desc_en": "Official OpenAI API",
    },
    {
        "preset_id": "anthropic",
        "label": "Anthropic",
        "category": "official",
        "kind": "anthropic_compat",
        "wire_api": "messages",
        "family": "claude",
        "auth_mode": "api_key",
        "base_url": "https://api.anthropic.com",
        "api_key_env": "ANTHROPIC_API_KEY",
        "default_model": "claude-sonnet-4-5",
        "usage_path": "",
        "desc_zh": "Anthropic Claude 官方 Messages 接口",
        "desc_en": "Official Anthropic Messages API",
    },
    {
        "preset_id": "gemini",
        "label": "Google Gemini",
        "category": "official",
        "kind": "gemini_api",
        "wire_api": "generate_content",
        "family": "gemini",
        "auth_mode": "api_key",
        "base_url": "https://generativelanguage.googleapis.com",
        "api_key_env": "GEMINI_API_KEY",
        "default_model": "gemini-2.5-pro",
        "usage_path": "",
        "desc_zh": "Google Gemini 原生 REST 接口（Header 鉴权）",
        "desc_en": "Google Gemini native REST API",
    },
    {
        "preset_id": "openrouter",
        "label": "OpenRouter",
        "category": "relay",
        "kind": "openai_compat",
        "wire_api": "chat_completions",
        "family": "custom",
        "auth_mode": "api_key",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "OPENROUTER_API_KEY",
        "default_model": "",
        "usage_path": "",
        "desc_zh": "OpenRouter 多模型聚合网关",
        "desc_en": "OpenRouter multi-model gateway",
    },
    {
        "preset_id": "deepseek",
        "label": "DeepSeek",
        "category": "official",
        "kind": "openai_compat",
        "wire_api": "chat_completions",
        "family": "custom",
        "auth_mode": "api_key",
        "base_url": "https://api.deepseek.com/v1",
        "api_key_env": "DEEPSEEK_API_KEY",
        "default_model": "deepseek-chat",
        "usage_path": "",
        "desc_zh": "DeepSeek 官方 API",
        "desc_en": "Official DeepSeek API",
    },
    {
        "preset_id": "siliconflow",
        "label": "SiliconFlow",
        "category": "relay",
        "kind": "openai_compat",
        "wire_api": "chat_completions",
        "family": "custom",
        "auth_mode": "api_key",
        "base_url": "https://api.siliconflow.cn/v1",
        "api_key_env": "SILICONFLOW_API_KEY",
        "default_model": "",
        "usage_path": "",
        "desc_zh": "硅基流动聚合 API",
        "desc_en": "SiliconFlow OpenAI-compatible API",
    },
    {
        "preset_id": "moonshot",
        "label": "Kimi / Moonshot",
        "category": "official",
        "kind": "openai_compat",
        "wire_api": "chat_completions",
        "family": "custom",
        "auth_mode": "api_key",
        "base_url": "https://api.moonshot.cn/v1",
        "api_key_env": "MOONSHOT_API_KEY",
        "default_model": "",
        "usage_path": "",
        "desc_zh": "月之暗面 Kimi 开放平台",
        "desc_en": "Moonshot AI / Kimi API",
    },
    {
        "preset_id": "zhipu",
        "label": "智谱 GLM",
        "label_en": "Zhipu GLM",
        "category": "official",
        "kind": "openai_compat",
        "wire_api": "chat_completions",
        "family": "custom",
        "auth_mode": "api_key",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "api_key_env": "ZHIPU_API_KEY",
        "default_model": "",
        "usage_path": "",
        "desc_zh": "智谱 AI GLM 开放平台",
        "desc_en": "Zhipu GLM OpenAI-compatible API",
    },
    {
        "preset_id": "qwen",
        "label": "通义千问 Qwen",
        "label_en": "Qwen (DashScope)",
        "category": "official",
        "kind": "openai_compat",
        "wire_api": "chat_completions",
        "family": "custom",
        "auth_mode": "api_key",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "api_key_env": "DASHSCOPE_API_KEY",
        "default_model": "",
        "usage_path": "",
        "desc_zh": "阿里云百炼 DashScope 兼容接口",
        "desc_en": "Alibaba Qwen DashScope API",
    },
    {
        "preset_id": "ollama",
        "label": "Ollama 本地",
        "label_en": "Ollama Local",
        "category": "local",
        "kind": "openai_compat",
        "wire_api": "chat_completions",
        "family": "custom",
        "auth_mode": "local_gateway",
        "base_url": "http://127.0.0.1:11434/v1",
        "api_key_env": "",
        "default_model": "",
        "usage_path": "",
        "desc_zh": "本机 Ollama 离线模型服务（免 Key）",
        "desc_en": "Local Ollama server (no API key)",
    },
    {
        "preset_id": "lmstudio",
        "label": "LM Studio",
        "label_en": "LM Studio Local",
        "category": "local",
        "kind": "openai_compat",
        "wire_api": "chat_completions",
        "family": "custom",
        "auth_mode": "local_gateway",
        "base_url": "http://127.0.0.1:1234/v1",
        "api_key_env": "",
        "default_model": "",
        "usage_path": "",
        "desc_zh": "本机 LM Studio 服务（免 Key）",
        "desc_en": "Local LM Studio server",
    },
    {
        "preset_id": "custom-openai",
        "label": "自定义 OpenAI 中转",
        "label_en": "Custom OpenAI Relay",
        "category": "relay",
        "kind": "openai_compat",
        "wire_api": "chat_completions",
        "family": "custom",
        "auth_mode": "api_key",
        "base_url": "https://",
        "api_key_env": "",
        "default_model": "",
        "usage_path": "/v1/usage",
        "desc_zh": "Sub2API / NewAPI / OneAPI 等 OpenAI 格式中转站",
        "desc_en": "Custom OpenAI-compatible relay",
    },
    {
        "preset_id": "custom-anthropic",
        "label": "自定义 Anthropic 中转",
        "label_en": "Custom Anthropic Relay",
        "category": "relay",
        "kind": "anthropic_compat",
        "wire_api": "messages",
        "family": "claude",
        "auth_mode": "api_key",
        "base_url": "https://",
        "api_key_env": "",
        "default_model": "",
        "usage_path": "",
        "desc_zh": "Claude Messages 协议中转站",
        "desc_en": "Custom Anthropic Messages relay",
    },
    {
        "preset_id": "custom-gemini",
        "label": "自定义 Gemini 中转",
        "label_en": "Custom Gemini Relay",
        "category": "relay",
        "kind": "gemini_api",
        "wire_api": "generate_content",
        "family": "gemini",
        "auth_mode": "api_key",
        "base_url": "https://",
        "api_key_env": "",
        "default_model": "",
        "usage_path": "",
        "desc_zh": "Gemini generateContent 原生格式中转站",
        "desc_en": "Custom Gemini REST relay",
    },
]


def _config_lock_path() -> Any:
    return get_dual_ai_home() / "config.lock"


def _validate_usage_path(path: str) -> str:
    cleaned = str(path or "").strip()
    if not cleaned:
        return ""
    if "://" in cleaned or ".." in cleaned or any(ch.isspace() for ch in cleaned):
        raise SecurityError("余额查询路径 usage_path 仅支持站内相对路径（如 /v1/usage）。")
    return cleaned if cleaned.startswith("/") else f"/{cleaned}"


def list_presets() -> dict[str, Any]:
    return {
        "presets": list(PROVIDER_PRESETS),
        "vault_supported": vault_supported(),
        "vault_backend": vault_backend_name(),
    }


def describe_provider_credentials(provider: ProviderConfig) -> dict[str, Any]:
    """Return non-sensitive credential status for UI display (never echoes secrets)."""
    if provider.kind in ("codex_cli", "antigravity_cli", "claude_cli", "gemini_cli"):
        return {
            "has_key": True,
            "key_source": provider.auth_mode or "oauth",
            "key_hint": "本机 CLI / 订阅态",
        }
    if provider.secret_ref.startswith("vault:"):
        hint = get_secret_hint(provider.id)
        if hint.get("has_key"):
            return {
                "has_key": True,
                "key_source": "vault",
                "key_hint": f"密钥库 {hint.get('key_hint') or '••••'}",
            }
        return {
            "has_key": False,
            "key_source": "vault",
            "key_hint": "密钥库记录缺失",
        }
    if provider.api_key_env:
        present = bool(os.environ.get(provider.api_key_env, "").strip())
        return {
            "has_key": present,
            "key_source": "env",
            "key_hint": f"ENV:{provider.api_key_env} ({'已设置' if present else '未设置'})",
        }
    if provider.auth_mode == "local_gateway":
        return {"has_key": True, "key_source": "local_gateway", "key_hint": "本机免密"}
    return {"has_key": False, "key_source": "none", "key_hint": "未配置凭据"}


def _build_adapter_for_config(
    cfg: ProviderConfig,
    *,
    verify_binding: bool = True,
    transient_api_key: str = "",
):
    if cfg.kind == "openai_compat":
        return OpenAICompatAdapter(cfg, verify_binding=verify_binding, transient_api_key=transient_api_key)
    if cfg.kind == "anthropic_compat":
        return AnthropicCompatAdapter(cfg, verify_binding=verify_binding, transient_api_key=transient_api_key)
    if cfg.kind == "gemini_api":
        return GeminiAPIAdapter(cfg, verify_binding=verify_binding, transient_api_key=transient_api_key)
    return create_adapter(cfg)


def _probe_local_http_service(base_url: str, timeout_sec: float = 0.5) -> bool:
    try:
        status, body, _ = safe_http_json("GET", base_url, "/v1/models", timeout_sec=timeout_sec)
        return status == 200 and isinstance(body, dict)
    except Exception:
        return False


def discover_local_providers(*, import_missing: bool = False, safe_auto_bootstrap: bool = False) -> dict[str, Any]:
    """Read-only scan for local CLIs, subscriptions, Ollama/LM Studio, and env keys.

    When `safe_auto_bootstrap=True` (silent first-run bootstrap), paid API-key environment variables
    are imported as `enabled=False, allow_paid_fallback=False` so silent startup never spends paid API
    credits without explicit user opt-in.
    """
    detected: list[ProviderConfig] = []
    for base_cand in auto_detect_providers():
        if safe_auto_bootstrap and base_cand.auth_mode == "api_key":
            base_cand = ProviderConfig(
                **{
                    **base_cand.__dict__,
                    "enabled": False,
                    "allow_paid_fallback": False,
                }
            )
        detected.append(base_cand)
    if _probe_local_http_service("http://127.0.0.1:11434/v1", timeout_sec=0.5):
        detected.append(
            ProviderConfig(
                id="ollama-local",
                kind="openai_compat",
                display_name="Ollama Local",
                family="custom",
                auth_mode="local_gateway",
                base_url="http://127.0.0.1:11434/v1",
                wire_api="chat_completions",
                priority=15,
            )
        )
    if _probe_local_http_service("http://127.0.0.1:1234/v1", timeout_sec=0.4):
        detected.append(
            ProviderConfig(
                id="lmstudio-local",
                kind="openai_compat",
                display_name="LM Studio Local",
                family="custom",
                auth_mode="local_gateway",
                base_url="http://127.0.0.1:1234/v1",
                wire_api="chat_completions",
                priority=20,
            )
        )

    for env_name, pid, label, base_url in (
        ("OPENROUTER_API_KEY", "openrouter", "OpenRouter", "https://openrouter.ai/api/v1"),
        ("DEEPSEEK_API_KEY", "deepseek", "DeepSeek", "https://api.deepseek.com/v1"),
    ):
        if os.environ.get(env_name, "").strip():
            detected.append(
                ProviderConfig(
                    id=pid,
                    kind="openai_compat",
                    display_name=label,
                    family="custom",
                    auth_mode="api_key",
                    base_url=base_url,
                    api_key_env=env_name,
                    wire_api="chat_completions",
                    priority=35,
                    enabled=not safe_auto_bootstrap,
                    allow_paid_fallback=False,
                )
            )

    if not import_missing:
        cfg = load_config()
        existing_ids = {p.id for p in (cfg.get("providers") or [])}
        return {
            "ok": True,
            "discovered": [
                {
                    "id": p.id,
                    "kind": p.kind,
                    "display_name": p.display_name or p.id,
                    "auth_mode": p.auth_mode,
                    "base_url": p.base_url,
                    "already_configured": p.id in existing_ids,
                }
                for p in detected
            ],
            "imported": [],
        }

    with cross_process_lock(_config_lock_path()):
        cfg = load_config()
        if cfg.get("corrupted"):
            raise ValueError(str(cfg.get("config_error") or "配置文件损坏，已停止自动导入。"))
        provs: list[ProviderConfig] = list(cfg.get("providers") or [])
        existing_ids = {p.id for p in provs}
        dismissed = set(cfg.get("dismissed_providers") or [])
        imported: list[str] = []
        for cand in detected:
            if cand.id in existing_ids or cand.id in dismissed:
                continue
            provs.append(cand)
            existing_ids.add(cand.id)
            if cand.kind in HTTP_KINDS and cand.base_url:
                bind_http_provider(cand)
            imported.append(cand.id)
        cfg["providers"] = provs
        cfg["dismissed_providers"] = sorted(dismissed)
        save_config(cfg)
        return {
            "ok": True,
            "discovered": [
                {
                    "id": p.id,
                    "kind": p.kind,
                    "display_name": p.display_name or p.id,
                    "auth_mode": p.auth_mode,
                    "base_url": p.base_url,
                    "already_configured": True,
                }
                for p in detected
            ],
            "imported": imported,
            "revision": cfg.get("revision", 0),
        }


def upsert_provider(payload: dict[str, Any]) -> dict[str, Any]:
    """Transactionally add or update one provider without clobbering sibling providers."""
    if not isinstance(payload, dict):
        raise ValueError("无效的渠道参数对象。")

    pid = validate_provider_id(str(payload.get("id") or ""))
    kind = str(payload.get("kind") or "").strip()
    if kind not in VALID_KINDS:
        raise ValueError(f"不支持的渠道协议类型：{kind}")

    wire_api = str(payload.get("wire_api") or "").strip()
    if not wire_api:
        wire_api = (
            "messages"
            if kind == "anthropic_compat"
            else ("generate_content" if kind == "gemini_api" else "chat_completions")
        )
    if wire_api not in VALID_WIRE_APIS:
        raise ValueError(f"不支持的 wire_api：{wire_api}")

    family = str(payload.get("family") or "").strip().lower()
    if not family:
        family = (
            "claude"
            if kind == "anthropic_compat"
            else ("gemini" if kind == "gemini_api" else ("codex" if kind == "codex_cli" else "custom"))
        )
    if family not in VALID_FAMILIES:
        family = "custom"

    base_url = str(payload.get("base_url") or "").strip().rstrip("/")
    parsed_ep = None
    if kind in HTTP_KINDS:
        parsed_ep = validate_endpoint(base_url, allow_path=True)

    api_key_env = validate_env_var_name(str(payload.get("api_key_env") or ""))
    usage_path = _validate_usage_path(str(payload.get("usage_path") or ""))
    display_name = str(payload.get("display_name") or pid).strip()[:64] or pid
    default_model = str(payload.get("default_model") or "").strip()[:120]
    enabled = bool(payload.get("enabled", True))
    allow_paid_fallback = bool(payload.get("allow_paid_fallback", False))
    try:
        priority = max(1, min(999, int(payload.get("priority") or 30)))
    except (TypeError, ValueError):
        priority = 30

    raw_api_key = str(payload.get("api_key") or "").strip()
    payload["api_key"] = ""  # Scrub mutable caller reference immediately
    clear_secret = bool(payload.get("clear_secret", False))
    confirm_endpoint_change = bool(payload.get("confirm_endpoint_change", False))
    expected_revision = payload.get("expected_revision")

    with cross_process_lock(_config_lock_path()):
        cfg = load_config()
        if cfg.get("corrupted"):
            raise ValueError(str(cfg.get("config_error") or "配置文件损坏，已停止写入。"))
        if expected_revision is not None and int(expected_revision) != int(cfg.get("revision") or 0):
            raise ValueError("配置已被其他进程修改，请刷新后重试。")

        provs: list[ProviderConfig] = list(cfg.get("providers") or [])
        existing = next((p for p in provs if p.id == pid), None)

        if existing and kind in HTTP_KINDS:
            endpoint_changed = (
                existing.base_url.rstrip("/") != base_url
                or existing.kind != kind
            )
            has_existing_cred = bool(existing.secret_ref or existing.api_key_env)
            if endpoint_changed and has_existing_cred and not raw_api_key and not clear_secret and not confirm_endpoint_change:
                raise SecurityError(
                    "检测到服务地址或协议类型发生变化，为防止凭据被静默发往新端点，请确认端点变更或重新录入凭据。"
                )

        secret_ref = existing.secret_ref if existing else ""
        auth_mode_req = str(payload.get("auth_mode") or "").strip().lower()
        if kind in HTTP_KINDS and auth_mode_req in ("local_gateway", "none"):
            host_low = ((parsed_ep.hostname if parsed_ep else "") or "").lower()
            if host_low not in LOCAL_HOSTS:
                raise SecurityError("免密本机模式（local_gateway）仅允许绑定回环地址（127.0.0.1 / localhost / ::1）。")

        binding_file = get_bindings_dir() / f"{pid}.sha256"
        prev_binding_bytes = binding_file.read_bytes() if binding_file.is_file() else None
        saved_new_secret = False

        try:
            if raw_api_key:
                meta = save_secret(pid, raw_api_key)
                secret_ref = meta["secret_ref"]
                saved_new_secret = True
            elif clear_secret or auth_mode_req == "local_gateway":
                delete_secret(pid)
                secret_ref = ""
            elif auth_mode_req == "env" and api_key_env:
                # Switched explicitly to env mode
                delete_secret(pid)
                secret_ref = ""

            if kind not in HTTP_KINDS:
                auth_mode = existing.auth_mode if existing else "auto"
            elif auth_mode_req in ("local_gateway", "none"):
                auth_mode = "local_gateway"
            elif secret_ref:
                auth_mode = "vault"
            elif api_key_env:
                auth_mode = "api_key"
            else:
                host_low = ((parsed_ep.hostname if parsed_ep else "") or "").lower()
                auth_mode = "local_gateway" if host_low in LOCAL_HOSTS else "api_key"

            prov = ProviderConfig(
                id=pid,
                kind=kind,
                enabled=enabled,
                display_name=display_name,
                family=family,
                auth_mode=auth_mode,
                base_url=base_url,
                api_key_env=api_key_env,
                wire_api=wire_api,
                default_model=default_model,
                model_allowlist=list(existing.model_allowlist) if existing else [],
                extra_headers=dict(existing.extra_headers) if existing else {},
                cli_path=existing.cli_path if existing else "",
                usage_path=usage_path,
                secret_ref=secret_ref,
                allow_paid_fallback=allow_paid_fallback,
                timeout_sec=existing.timeout_sec if existing else 200,
                priority=priority,
                pin_flagship=(
                    str(payload.get("pin_flagship") or "").strip()[:120]
                    if "pin_flagship" in payload
                    else (existing.pin_flagship if existing else "")
                ),
                pin_fast=(
                    str(payload.get("pin_fast") or "").strip()[:120]
                    if "pin_fast" in payload
                    else (existing.pin_fast if existing else "")
                ),
                extra=dict(existing.extra) if existing else {},
            )

            fp = ""
            if kind in HTTP_KINDS:
                fp = bind_http_provider(prov)

            updated = [p for p in provs if p.id != pid]
            updated.append(prov)
            cfg["providers"] = updated
            cfg["dismissed_providers"] = [d for d in (cfg.get("dismissed_providers") or []) if d != pid]
            save_config(cfg)
        except Exception:
            if saved_new_secret:
                try:
                    delete_secret(pid)
                except Exception:
                    pass
            if prev_binding_bytes is not None:
                try:
                    binding_file.write_bytes(prev_binding_bytes)
                except OSError:
                    pass
            raise
        finally:
            raw_api_key = ""

        cred = describe_provider_credentials(prov)
        return {
            "ok": True,
            "provider_id": pid,
            "revision": cfg.get("revision", 0),
            "fingerprint": fp[:12] if fp else "",
            **cred,
        }


def toggle_provider(provider_id: str, enabled: bool) -> dict[str, Any]:
    pid = validate_provider_id(provider_id)
    with cross_process_lock(_config_lock_path()):
        cfg = load_config()
        if cfg.get("corrupted"):
            raise ValueError(str(cfg.get("config_error") or "配置文件损坏，已停止修改。"))
        provs: list[ProviderConfig] = list(cfg.get("providers") or [])
        target = next((p for p in provs if p.id == pid), None)
        if target is None:
            raise ValueError(f"找不到渠道：{pid}")
        target.enabled = bool(enabled)
        cfg["providers"] = provs
        save_config(cfg)
        return {"ok": True, "provider_id": pid, "enabled": target.enabled, "revision": cfg.get("revision", 0)}


def delete_provider(provider_id: str) -> dict[str, Any]:
    pid = validate_provider_id(provider_id)
    with cross_process_lock(_config_lock_path()):
        cfg = load_config()
        if cfg.get("corrupted"):
            raise ValueError(str(cfg.get("config_error") or "配置文件损坏，已停止删除。"))
        provs: list[ProviderConfig] = list(cfg.get("providers") or [])
        remaining = [p for p in provs if p.id != pid]
        if len(remaining) == len(provs):
            raise ValueError(f"找不到渠道：{pid}")
        cfg["providers"] = remaining
        dismissed = list(cfg.get("dismissed_providers") or [])
        if pid not in dismissed:
            dismissed.append(pid)
        cfg["dismissed_providers"] = dismissed
        save_config(cfg)

        binding_file = get_bindings_dir() / f"{pid}.sha256"
        if binding_file.is_file():
            try:
                binding_file.unlink()
            except OSError:
                pass
        try:
            delete_secret(pid)
        except Exception:
            pass
        return {
            "ok": True,
            "provider_id": pid,
            "remaining_count": len(remaining),
            "revision": cfg.get("revision", 0),
        }


def probe_provider(payload: dict[str, Any]) -> dict[str, Any]:
    """Test live connectivity, measure latency, fetch models, and check balance/quota without mutating config."""
    if not isinstance(payload, dict):
        raise ValueError("无效的测试参数。")
    raw_id = str(payload.get("id") or "").strip()
    pid = validate_provider_id(raw_id) if raw_id else "draft-probe"
    transient_key = str(payload.get("api_key") or "").strip()
    payload["api_key"] = ""

    cfg = load_config()
    existing = next((p for p in (cfg.get("providers") or []) if p.id == pid), None)

    kind = str(payload.get("kind") or (existing.kind if existing else "openai_compat")).strip()
    if kind not in VALID_KINDS:
        raise ValueError(f"不支持的渠道类型：{kind}")

    if kind not in HTTP_KINDS:
        if existing is None:
            existing = next((p for p in auto_detect_providers() if p.id == pid or p.kind == kind), None)
        if existing is None:
            raise ValueError(f"未在本机发现 CLI 渠道：{pid}")
        adapter = _build_adapter_for_config(existing)
        st = adapter.check_status()
        cred = describe_provider_credentials(existing)
        return {
            "ok": st.available,
            "provider_id": existing.id,
            "available": st.available,
            "latency_ms": st.latency_ms,
            "flagship": st.flagship,
            "fast": st.fast,
            "large_context": st.large_context,
            "balance_usd": st.balance_usd,
            "remaining_percent": st.remaining_percent,
            "model_count": len(st.models),
            "models": [m.to_public_dict() for m in st.models[:32]],
            "discovery_source": st.discovery_source,
            "error": st.error,
            "notices": list(st.notices),
            **cred,
        }

    base_url = str(payload.get("base_url") or (existing.base_url if existing else "")).strip().rstrip("/")
    parsed_ep = validate_endpoint(base_url, allow_path=True)
    wire_api = str(payload.get("wire_api") or (existing.wire_api if existing else "chat_completions")).strip()
    api_key_env = validate_env_var_name(str(payload.get("api_key_env") or (existing.api_key_env if existing else "")))
    usage_path = _validate_usage_path(str(payload.get("usage_path") or (existing.usage_path if existing else "")))
    default_model = str(payload.get("default_model") or (existing.default_model if existing else "")).strip()
    family = str(payload.get("family") or (existing.family if existing else "custom")).strip() or "custom"
    display_name = str(payload.get("display_name") or (existing.display_name if existing else pid)).strip() or pid
    auth_mode_req = str(payload.get("auth_mode") or "").strip().lower()
    if auth_mode_req in ("local_gateway", "none") and (parsed_ep.hostname or "").lower() not in LOCAL_HOSTS:
        raise SecurityError("免密本机模式（local_gateway）仅允许测试回环地址（127.0.0.1 / localhost / ::1）。")

    # Check whether this is an unmodified saved provider probe (strict disk binding) or a transient draft probe
    draft_differs = (
        existing is None
        or existing.base_url.rstrip("/") != base_url
        or existing.kind != kind
        or existing.wire_api != wire_api
        or existing.api_key_env != api_key_env
        or existing.usage_path != usage_path
        or bool(transient_key)
    )
    if existing and (existing.base_url.rstrip("/") != base_url or existing.kind != kind):
        if (existing.secret_ref or existing.api_key_env) and not transient_key and not bool(payload.get("confirm_endpoint_change")):
            raise SecurityError("修改了渠道地址时，测试连接请重新输入临时 API Key 或先确认端点变更。")

    secret_ref = "" if auth_mode_req in ("env", "local_gateway") else (existing.secret_ref if existing else "")
    probe_cfg = ProviderConfig(
        id=pid,
        kind=kind,
        display_name=display_name,
        family=family,
        auth_mode=auth_mode_req or (existing.auth_mode if existing else ("api_key" if (api_key_env or transient_key) else "local_gateway")),
        base_url=base_url,
        api_key_env=api_key_env,
        wire_api=wire_api,
        default_model=default_model,
        usage_path=usage_path,
        secret_ref=secret_ref,
        extra_headers=dict(existing.extra_headers) if existing else {},
    )
    adapter = _build_adapter_for_config(
        probe_cfg,
        verify_binding=not draft_differs,
        transient_api_key=transient_key,
    )
    transient_key = ""
    st = adapter.check_status()
    return {
        "ok": st.available,
        "provider_id": pid,
        "available": st.available,
        "latency_ms": st.latency_ms,
        "flagship": st.flagship,
        "fast": st.fast,
        "large_context": st.large_context,
        "balance_usd": st.balance_usd,
        "remaining_percent": st.remaining_percent,
        "model_count": len(st.models),
        "models": [m.to_public_dict() for m in st.models[:32]],
        "discovery_source": st.discovery_source,
        "error": st.error,
        "notices": list(st.notices),
    }


def list_providers_public() -> dict[str, Any]:
    """Return sanitized provider configs + revision without making outbound network probes."""
    cfg = load_config()
    items = []
    for p in cfg.get("providers") or []:
        cred = describe_provider_credentials(p)
        items.append(
            {
                "id": p.id,
                "kind": p.kind,
                "enabled": p.enabled,
                "display_name": p.display_name or p.id,
                "family": p.family,
                "auth_mode": p.auth_mode,
                "base_url": p.base_url,
                "api_key_env": p.api_key_env,
                "wire_api": p.wire_api,
                "default_model": p.default_model,
                "usage_path": p.usage_path,
                "allow_paid_fallback": p.allow_paid_fallback,
                "priority": p.priority,
                **cred,
            }
        )
    return {
        "revision": cfg.get("revision", 0),
        "corrupted": bool(cfg.get("corrupted")),
        "config_error": cfg.get("config_error"),
        "providers": items,
    }
