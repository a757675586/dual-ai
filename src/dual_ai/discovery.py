"""Dynamic model capability discovery, universal version parsing, and tier ranking."""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from dual_ai.types import EFFORT_LEVELS, ModelCapabilities


ALIAS_FAMILY: dict[str, str] = {
    "carbon": "gemini",
    "neon": "gemini",
    "hydrogen": "gemini",
    "pro": "gemini",
    "flash": "gemini",
    "opus": "claude",
    "sonnet": "claude",
    "haiku": "claude",
}

EFFORT_FALLBACK: dict[str, tuple[str, ...]] = {
    "max": ("max", "xhigh", "high", "medium", "low", "default"),
    "xhigh": ("xhigh", "high", "medium", "low", "default"),
    "high": ("high", "xhigh", "medium", "low", "default"),
    "medium": ("medium", "high", "low", "xhigh", "default"),
    "low": ("low", "medium", "high", "xhigh", "default"),
}

AUTO_DISALLOWED_EFFORTS = frozenset({"ultra", "persistent", "none", "minimal"})

_GEMINI_MODEL_RE = re.compile(
    r"^gemini-(\d+(?:[.-]\d+)*)-(carbon|neon|hydrogen|pro|flash|ultra|lite)(?:-(?:preview|exp|latest|thinking))?(?:-(low|medium|high|xhigh|max))?$",
    re.IGNORECASE,
)
_CLAUDE_MODEL_RE = re.compile(
    r"^claude-(opus|sonnet|haiku)-(\d+(?:[.-]\d+)*)(?:-(low|medium|high|xhigh|max))?$",
    re.IGNORECASE,
)
_CLAUDE_ALT_RE = re.compile(
    r"^claude-(\d+(?:[.-]\d+)*)-(opus|sonnet|haiku)(?:-(low|medium|high|xhigh|max))?$",
    re.IGNORECASE,
)
_EXCLUDE_MODEL_RE = re.compile(
    r"(?:^gpt-image|^codex-auto-review|audio|realtime|reserve|embed|whisper|tts|"
    r"moderation|transcribe|chat-thinking|dall-e|imagen|veo|sora|orchestrator|"
    r"rerank|bge-|text-embedding|omni-moderation|computer-use)",
    re.IGNORECASE,
)
_DATED_RE = re.compile(r"^(.+?)(?:-20\d{2}[-]?\d{2}[-]?\d{2}|-\d{8})$")
_STRIP_DATE_RE = re.compile(r"(?:-20\d{2}[-]?\d{2}[-]?\d{2}|-\d{8})(?=$|[-:])")
_STRIP_PARAM_RE = re.compile(r"-(?:\d+(?:\.\d+)?[bBmM](?:-a\d+(?:\.\d+)?[bBmM])?|a\d+(?:\.\d+)?[bBmM])(?=$|[-:])")
_STRIP_CTX_RE = re.compile(r"-\d+[kKmM](?=$|[-:])")
_STRIP_QUANT_RE = re.compile(r"-(?:q\d(?:_[a-z0-9]+)*|fp8|fp16|bf16|int4|int8|awq|gptq|gguf)(?=$|[-:])", re.IGNORECASE)

_GPT_VER_RE = re.compile(r"^gpt-(\d+)(?:\.(\d+))?(?:-(.+))?$", re.IGNORECASE)
_O_VER_RE = re.compile(r"^o(\d+)(?:\.(\d+))?(?:-(.+))?$", re.IGNORECASE)
_DEEPSEEK_VER_RE = re.compile(r"^deepseek-(r\d+(?:\.\d+)?|v\d+(?:\.\d+)?|chat|reasoner)(?:-(.+))?$", re.IGNORECASE)
_QWEN_VER_RE = re.compile(r"^(?:qwen|qwq)-?(\d+(?:\.\d+)?)?(?:-(.+))?$", re.IGNORECASE)
_GLM_VER_RE = re.compile(r"^glm-?(\d+(?:\.\d+)?)(?:-(.+))?$", re.IGNORECASE)
_KIMI_VER_RE = re.compile(r"^(?:kimi-k|moonshot-v)(\d+(?:\.\d+)?)(?:-(.+))?$", re.IGNORECASE)
_GROK_VER_RE = re.compile(r"^grok-?(\d+(?:\.\d+)?)(?:-(.+))?$", re.IGNORECASE)
_LLAMA_VER_RE = re.compile(r"^llama-?(\d+(?:\.\d+)?)(?:-(.+))?$", re.IGNORECASE)
_MISTRAL_VER_RE = re.compile(r"^(?:mistral|codestral|mixtral|pixtral|ministral)(?:-?(\d+(?:\.\d+)?))?(?:-(.+))?$", re.IGNORECASE)
_GENERIC_VER_RE = re.compile(r"^([a-z][a-z0-9]*)[-_](\d+)(?:\.(\d+))?(?:-(.+))?$", re.IGNORECASE)

_VENDOR_FAMILY_MAP: dict[str, str] = {
    "openai": "codex",
    "anthropic": "claude",
    "google": "gemini",
    "deepseek": "deepseek",
    "qwen": "qwen",
    "alibaba": "qwen",
    "z-ai": "glm",
    "zhipu": "glm",
    "zhipuai": "glm",
    "moonshotai": "kimi",
    "moonshot": "kimi",
    "x-ai": "grok",
    "xai": "grok",
    "meta-llama": "llama",
    "mistralai": "mistral",
}

_VARIANT_FLAGSHIP_RANK: dict[str, int] = {
    "astra": 78,
    "opus": 75,
    "heavy": 74,
    "ultra": 72,
    "max": 70,
    "reasoner": 68,
    "thinking": 66,
    "carbon": 64,
    "neon": 62,
    "pro": 60,
    "large": 58,
    "codex": 56,
    "coder": 55,
    "sonnet": 54,
    "plus": 50,
    "sol": 45,
    "": 40,
    "instruct": 38,
    "terra": 35,
    "turbo": 30,
    "chat-latest": 26,
    "chat": 25,
    "flash": 24,
    "hydrogen": 24,
    "air": 23,
    "haiku": 22,
    "luna": 20,
    "lite": 18,
    "mini": 16,
    "nano": 14,
    "spark": 12,
}
_FAST_VARIANTS = frozenset({
    "sol",
    "mini",
    "nano",
    "luna",
    "spark",
    "terra",
    "flash",
    "hydrogen",
    "haiku",
    "lite",
    "air",
    "turbo",
    "fast",
    "codex-spark",
})

_NON_THINKING_PATTERNS = re.compile(
    r"(?:^gpt-3\.5|^gpt-4(?:$|-(?:turbo|0\d|1\d|32k))|^gpt-4o(?!-reasoning)|"
    r"^claude-3(?:[.-]0|[.-]5)?-(?:haiku|sonnet|opus)|"
    r"^gemini-1\.[05]-|^gemini-2\.0-flash(?!-thinking)|"
    r"^llama-3(?:\.[012])?-|^mistral-7b)",
    re.IGNORECASE,
)


def normalize_version_tuple(raw: str) -> tuple[int, ...]:
    parts = [int(seg) for seg in re.split(r"[.-]", str(raw)) if seg.isdigit()]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts) or (0,)


def version_str(ver_tuple: tuple[int, ...]) -> str:
    return ".".join(str(p) for p in ver_tuple)


def clamp_effort(
    desired: str | None,
    supported: tuple[str, ...] | list[str] | set[str],
    *,
    allow_extra: bool = False,
) -> tuple[str, bool]:
    """Clamp desired thinking effort against a model's declared capabilities."""
    if not supported:
        return (desired or "medium"), False
    available = set(supported)
    if desired in available:
        return desired, False
    if allow_extra and desired:
        return desired, False
    ladder = EFFORT_FALLBACK.get(desired or "medium", ("medium", "high", "low", "xhigh", "max", "default"))
    for candidate in ladder:
        if candidate in available:
            return candidate, candidate != desired
    chosen = sorted(available)[0]
    return chosen, chosen != desired


def _split_vendor_and_tags(slug: str) -> tuple[str, str, set[str]]:
    """Strip OpenRouter vendor prefixes (`vendor/model:tag`) and return (vendor, core_slug, tags)."""
    raw = str(slug or "").strip()
    tags: set[str] = set()
    if ":" in raw:
        base, _, tag_part = raw.partition(":")
        raw = base.strip()
        for t in tag_part.split(":"):
            tl = t.strip().lower()
            if tl:
                tags.add(tl)
    vendor = ""
    if "/" in raw:
        parts = raw.split("/")
        vendor = parts[0].strip().lower()
        raw = parts[-1].strip()
    return vendor, raw, tags


def _strip_noise_tokens(core: str) -> str:
    """Remove dates, parameter sizes (72b), context sizes (128k), and quant suffixes before version parsing."""
    cleaned = _STRIP_DATE_RE.sub("", core)
    cleaned = _STRIP_PARAM_RE.sub("", cleaned)
    cleaned = _STRIP_CTX_RE.sub("", cleaned)
    cleaned = _STRIP_QUANT_RE.sub("", cleaned)
    return cleaned.strip("-_ ")


def infer_model_thinking_support(slug: str, description: str = "") -> bool:
    """Heuristically determine whether a model supports native reasoning/thinking parameters."""
    _, core, tags = _split_vendor_and_tags(slug)
    low = core.lower()
    if "thinking" in tags or "thinking" in low or "reasoner" in low:
        return True
    if _NON_THINKING_PATTERNS.search(low):
        return False
    if re.match(r"^o\d", low):
        return True
    m_gpt = _GPT_VER_RE.match(low)
    if m_gpt and int(m_gpt.group(1)) >= 5:
        return True
    if low.startswith("claude-"):
        ver_key, _, _ = parse_model_slug(slug)
        return (ver_key[1], ver_key[2]) >= (3, 7)
    if low.startswith("gemini-"):
        ver_key, _, _ = parse_model_slug(slug)
        return (ver_key[1], ver_key[2]) >= (2, 5)
    if low.startswith("deepseek-r") or low.startswith("qwq"):
        return True
    if low.startswith("grok-"):
        ver_key, _, _ = parse_model_slug(slug)
        return ver_key[1] >= 3
    if low.startswith("glm-"):
        ver_key, _, _ = parse_model_slug(slug)
        return (ver_key[1], ver_key[2]) >= (4, 5)
    if "reason" in description.lower() or "thinking" in description.lower():
        return True
    return False


def parse_antigravity_models(
    model_ids: set[str] | list[str],
    *,
    provider_id: str = "antigravity",
) -> list[ModelCapabilities]:
    """Parse `agy models` output into latest-version ModelCapabilities per alias."""
    grouped: dict[str, dict[tuple[int, ...], dict[str, str]]] = {}
    for raw_id in sorted(model_ids or ()):
        model_id = str(raw_id).strip()
        if not model_id or "orchestrator" in model_id.lower():
            continue
        alias: str | None = None
        ver: tuple[int, ...] | None = None
        effort = "default"
        m = _GEMINI_MODEL_RE.match(model_id)
        if m:
            ver = normalize_version_tuple(m.group(1))
            alias = m.group(2).lower()
            effort = (m.group(3) or "default").lower()
        else:
            m = _CLAUDE_MODEL_RE.match(model_id)
            if m:
                alias = m.group(1).lower()
                ver = normalize_version_tuple(m.group(2))
                effort = (m.group(3) or "default").lower()
            else:
                m = _CLAUDE_ALT_RE.match(model_id)
                if m:
                    ver = normalize_version_tuple(m.group(1))
                    alias = m.group(2).lower()
                    effort = (m.group(3) or "default").lower()
        if alias not in ALIAS_FAMILY or ver is None:
            continue
        grouped.setdefault(alias, {}).setdefault(ver, {})[effort] = model_id

    result: list[ModelCapabilities] = []
    for alias, by_ver in sorted(grouped.items()):
        latest_ver = max(by_ver.keys())
        effort_map = by_ver[latest_ver]
        efforts = tuple(e for e in (*EFFORT_LEVELS, "default") if e in effort_map)
        default_eff = (
            "high"
            if "high" in effort_map
            else ("medium" if "medium" in effort_map else efforts[0])
        )
        default_slug = effort_map[default_eff]
        tier = "flagship" if alias in ("carbon", "neon", "opus", "pro") else "fast"
        result.append(
            ModelCapabilities(
                slug=default_slug,
                provider_id=provider_id,
                family=ALIAS_FAMILY[alias],
                alias=alias,
                display_name=f"{ALIAS_FAMILY[alias].title()} {version_str(latest_ver)} {alias.title()}",
                version_key=latest_ver,
                version_str=version_str(latest_ver),
                tier=tier,
                priority=10 if tier == "flagship" else 20,
                default_effort=default_eff,
                supported_efforts=efforts,
                auto_efforts=efforts,
                effort_model_map=effort_map,
                supports_thinking=True,
                verified=True,
            )
        )
    return result


def load_codex_models_cache(cache_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Read ~/.codex/models_cache.json if present for priority, context window & effort metadata."""
    path = cache_path or (Path.home() / ".codex" / "models_cache.json")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    entries = raw.get("models") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return {}
    by_slug: dict[str, dict[str, Any]] = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        slug = str(item.get("slug") or item.get("id") or "").strip()
        if not slug:
            continue
        levels: list[str] = []
        for lvl in item.get("supported_reasoning_levels") or ():
            effort = str(lvl.get("effort") if isinstance(lvl, dict) else lvl).strip().lower()
            if effort and effort not in levels:
                levels.append(effort)
        by_slug[slug] = {
            "slug": slug,
            "display_name": item.get("display_name") or slug,
            "priority": int(item["priority"]) if isinstance(item.get("priority"), (int, float)) else 500,
            "visibility": str(item.get("visibility") or "list").lower(),
            "context_window": item.get("context_window") if isinstance(item.get("context_window"), int) else None,
            "default_effort": str(item.get("default_reasoning_level") or "medium").lower(),
            "supported_efforts": tuple(levels) if levels else ("low", "medium", "high", "xhigh"),
            "description": str(item.get("description") or ""),
        }
    return by_slug


def parse_model_slug(slug: str) -> tuple[tuple[int, int, int], str, str]:
    """Return (version_key, variant, inferred_family) across OpenAI/Claude/Gemini/DeepSeek/Qwen/GLM/Kimi/Grok & OpenRouter."""
    vendor, core_raw, tags = _split_vendor_and_tags(slug)
    core = _strip_noise_tokens(core_raw)
    vendor_family = _VENDOR_FAMILY_MAP.get(vendor, "")

    m = _GPT_VER_RE.match(core)
    if m:
        major = int(m.group(1))
        minor = int(m.group(2)) if m.group(2) is not None else 0
        variant = (m.group(3) or "").lower()
        return (3, major, minor), variant, "codex"

    m = _O_VER_RE.match(core)
    if m:
        major = int(m.group(1))
        minor = int(m.group(2)) if m.group(2) is not None else 0
        variant = (m.group(3) or "").lower()
        return (2, major, minor), variant, "codex"

    m = _CLAUDE_MODEL_RE.match(core)
    if m:
        vt = normalize_version_tuple(m.group(2))
        return (3, vt[0], vt[1] if len(vt) > 1 else 0), m.group(1).lower(), "claude"

    m = _CLAUDE_ALT_RE.match(core)
    if m:
        vt = normalize_version_tuple(m.group(1))
        return (3, vt[0], vt[1] if len(vt) > 1 else 0), m.group(2).lower(), "claude"

    m = _GEMINI_MODEL_RE.match(core)
    if m:
        vt = normalize_version_tuple(m.group(1))
        return (3, vt[0], vt[1] if len(vt) > 1 else 0), m.group(2).lower(), "gemini"

    m = _DEEPSEEK_VER_RE.match(core)
    if m:
        tok = m.group(1).lower()
        extra_var = (m.group(2) or "").lower()
        if tok == "reasoner":
            return (3, 3, 2), "reasoner", "deepseek"
        if tok == "chat":
            return (3, 3, 1), "chat", "deepseek"
        vt = normalize_version_tuple(re.sub(r"^[rv]", "", tok))
        maj = vt[0]
        mn = vt[1] if len(vt) > 1 else 0
        if tok.startswith("r"):
            # DeepSeek R1/R2 reasoning series competes at top flagship tier alongside V3+
            return (3, max(3, maj + 2), mn), f"reasoner-{extra_var}".strip("-"), "deepseek"
        return (3, maj, mn), extra_var or "chat", "deepseek"

    m = _QWEN_VER_RE.match(core)
    if m:
        vt = normalize_version_tuple(m.group(1) or "2")
        variant = (m.group(2) or ("thinking" if core.lower().startswith("qwq") else "")).lower()
        return (2, vt[0], vt[1] if len(vt) > 1 else 0), variant, "qwen"

    m = _GLM_VER_RE.match(core)
    if m:
        vt = normalize_version_tuple(m.group(1))
        variant = (m.group(2) or "").lower()
        return (2, vt[0], vt[1] if len(vt) > 1 else 0), variant, "glm"

    m = _KIMI_VER_RE.match(core)
    if m:
        vt = normalize_version_tuple(m.group(1))
        variant = (m.group(2) or "").lower()
        return (2, vt[0], vt[1] if len(vt) > 1 else 0), variant, "kimi"

    m = _GROK_VER_RE.match(core)
    if m:
        vt = normalize_version_tuple(m.group(1))
        variant = (m.group(2) or "").lower()
        return (3, vt[0], vt[1] if len(vt) > 1 else 0), variant, "grok"

    m = _LLAMA_VER_RE.match(core)
    if m:
        vt = normalize_version_tuple(m.group(1))
        variant = (m.group(2) or "").lower()
        return (2, vt[0], vt[1] if len(vt) > 1 else 0), variant, "llama"

    m = _MISTRAL_VER_RE.match(core)
    if m:
        vt = normalize_version_tuple(m.group(1) or "1")
        variant = (m.group(2) or "").lower()
        return (2, vt[0], vt[1] if len(vt) > 1 else 0), variant, "mistral"

    m = _GENERIC_VER_RE.match(core)
    if m:
        major = int(m.group(2))
        minor = int(m.group(3)) if m.group(3) is not None else 0
        variant = (m.group(4) or "").lower()
        fam = vendor_family or "custom"
        return (2, major, minor), variant, fam

    variant = core.lower()
    if "thinking" in tags and "thinking" not in variant:
        variant = f"{variant}-thinking"
    return (1, 0, 0), variant, (vendor_family or "custom")


def _variant_rank(variant: str) -> int:
    if variant in _VARIANT_FLAGSHIP_RANK:
        return _VARIANT_FLAGSHIP_RANK[variant]
    best = 25
    for key, score in _VARIANT_FLAGSHIP_RANK.items():
        if key and key in variant:
            best = max(best, score)
    return best


def _is_fast_model(variant: str, description: str) -> bool:
    if variant in _FAST_VARIANTS or any(
        k in variant for k in ("sol", "mini", "nano", "luna", "spark", "flash", "haiku", "lite", "air", "turbo", "fast")
    ):
        return True
    low = description.lower()
    return "fast" in low or "affordable" in low or "efficient" in low


def build_ranked_catalog(
    live_ids: set[str] | list[str] | None,
    *,
    provider_id: str,
    default_family: str = "codex",
    alias_override: str | None = None,
    cache_map: dict[str, dict[str, Any]] | None = None,
    fallback_model: str | None = None,
    allowlist: list[str] | None = None,
    supports_responses_api: bool = False,
    pin_flagship: str | None = None,
    pin_fast: str | None = None,
) -> tuple[list[ModelCapabilities], str | None, str | None, str | None, str]:
    """Merge live IDs & metadata cache, filter non-chat models, and identify flagship/fast/large_context."""
    if live_ids:
        pool_ids = set(live_ids)
        source = "live_api+cache" if cache_map else "live_api"
    elif cache_map:
        pool_ids = {s for s, meta in cache_map.items() if meta.get("visibility") == "list"}
        source = "cache"
    elif fallback_model:
        pool_ids = {fallback_model}
        source = "config_fallback"
    else:
        return [], None, None, None, "none"

    if allowlist:
        allowed = set(allowlist)
        pool_ids = {s for s in pool_ids if s in allowed}

    filtered: set[str] = set()
    for slug in pool_ids:
        if not slug or _EXCLUDE_MODEL_RE.search(slug):
            continue
        dated = _DATED_RE.match(slug)
        if dated and dated.group(1) in pool_ids:
            continue
        filtered.add(slug)

    if not filtered and fallback_model:
        filtered.add(fallback_model)
    if not filtered:
        return [], None, None, None, source

    entries: dict[str, dict[str, Any]] = {}
    for slug in sorted(filtered):
        meta = (cache_map or {}).get(slug)
        _, _, tags = _split_vendor_and_tags(slug)
        ver_key, variant, inferred_family = parse_model_slug(slug)
        if default_family in ("codex", "claude", "gemini") and inferred_family == "custom":
            family = default_family
        elif inferred_family != "custom":
            family = inferred_family
        else:
            family = default_family or "custom"

        desc = meta["description"] if meta else ""
        supports_thinking = True if meta else infer_model_thinking_support(slug, desc)
        if meta:
            supported = tuple(meta["supported_efforts"])
        elif supports_thinking:
            supported = ("low", "medium", "high", "xhigh")
        else:
            supported = ("default",)
        auto_efforts = tuple(e for e in supported if e not in AUTO_DISALLOWED_EFFORTS) or (
            ("low", "medium", "high") if supports_thinking else ("default",)
        )
        entries[slug] = {
            "slug": slug,
            "display_name": meta["display_name"] if meta else slug,
            "ver_key": ver_key,
            "variant": variant,
            "family": family,
            "priority": meta["priority"] if meta else 500,
            "context_window": meta["context_window"] if meta else None,
            "default_effort": meta["default_effort"] if meta else ("medium" if supports_thinking else "default"),
            "supported_efforts": supported,
            "auto_efforts": auto_efforts,
            "supports_thinking": supports_thinking,
            "is_free_tag": "free" in tags,
            "description": desc,
        }

    def flagship_sort(slug: str) -> tuple[Any, ...]:
        e = entries[slug]
        non_free = 0 if e["is_free_tag"] else 1
        return (non_free, e["ver_key"], _variant_rank(e["variant"]), -e["priority"], slug)

    ranked = sorted(entries.keys(), key=flagship_sort, reverse=True)
    flagship = pin_flagship if (pin_flagship and pin_flagship in entries) else ranked[0]
    flag_ver = entries[flagship]["ver_key"]

    recent_pool = [
        s
        for s in ranked
        if (
            (
                entries[s]["ver_key"][0] == flag_ver[0]
                and entries[s]["ver_key"][1] == flag_ver[1]
                and entries[s]["ver_key"][2] >= max(0, flag_ver[2] - 1)
            )
            or entries[s]["priority"] <= 4
        )
    ] or ranked[:4]

    def fast_sort(slug: str) -> tuple[Any, ...]:
        e = entries[slug]
        fast_flag = 1 if _is_fast_model(e["variant"], e["description"]) else 0
        big_ctx = 1 if (e["context_window"] or 0) >= 400_000 else 0
        return (fast_flag, e["ver_key"], big_ctx, -e["priority"], slug)

    fast = pin_fast if (pin_fast and pin_fast in entries) else sorted(recent_pool, key=fast_sort, reverse=True)[0]

    def large_sort(slug: str) -> tuple[Any, ...]:
        e = entries[slug]
        return (e["context_window"] or 0, flagship_sort(slug))

    large_context = sorted(recent_pool, key=large_sort, reverse=True)[0]

    capabilities: list[ModelCapabilities] = []
    for slug in ranked:
        e = entries[slug]
        tier = (
            "flagship"
            if slug == flagship
            else ("fast" if slug == fast else ("large_context" if slug == large_context else "general"))
        )
        ver_str = (
            f"{e['ver_key'][1]}.{e['ver_key'][2]}"
            if e["ver_key"][2]
            else (str(e["ver_key"][1]) if e["ver_key"][1] else "")
        )
        capabilities.append(
            ModelCapabilities(
                slug=slug,
                provider_id=provider_id,
                family=e["family"],
                alias=alias_override or provider_id,
                display_name=e["display_name"],
                version_key=e["ver_key"],
                version_str=ver_str,
                tier=tier,
                priority=e["priority"],
                context_window=e["context_window"],
                default_effort=e["default_effort"],
                supported_efforts=e["supported_efforts"],
                auto_efforts=e["auto_efforts"],
                supports_responses_api=supports_responses_api,
                supports_thinking=e["supports_thinking"],
                verified=bool(live_ids),
                description=e["description"],
            )
        )
    return capabilities, flagship, fast, large_context, source
