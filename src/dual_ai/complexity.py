"""Bounded, zero-I/O complexity scoring engine for adaptive model & reasoning selection."""
from __future__ import annotations

import re
from typing import Any

from dual_ai.types import ComplexityAssessment


_SAMPLE_HEAD_CHARS = 8192
_SAMPLE_TAIL_CHARS = 8192

_INTENT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "debate",
        (
            "debate",
            "三方",
            "辩论",
            "多模型对比",
            "不同意见",
            "交叉辩论",
            "对比方案",
            "tradeoff",
            "trade-off",
        ),
    ),
    (
        "review",
        (
            "review",
            "audit",
            "code review",
            "审查",
            "复核",
            "核查",
            "排查隐患",
            "security",
            "漏洞",
            "边界条件",
            "回归风险",
        ),
    ),
    (
        "debug",
        (
            "debug",
            "bug",
            "error",
            "traceback",
            "exception",
            "crash",
            "deadlock",
            "segfault",
            "报错",
            "崩溃",
            "死锁",
            "排查",
            "排障",
            "修复",
            "失败",
            "异常",
            "timeout",
            "超时",
            "乱码",
        ),
    ),
    (
        "architecture",
        (
            "architecture",
            "architect",
            "design",
            "roadmap",
            "rfc",
            "spec",
            "migration",
            "refactor",
            "架构",
            "方案设计",
            "技术方案",
            "重构",
            "系统设计",
            "协议设计",
            "规划",
        ),
    ),
    (
        "build",
        (
            "implement",
            "build",
            "coding",
            "script",
            "write code",
            "automation",
            "test",
            "pytest",
            "实现",
            "编写代码",
            "开发",
            "脚本",
            "单测",
            "自动化",
        ),
    ),
    (
        "verify",
        ("verify", "regression", "benchmark", "smoke test", "验证", "压测", "验收", "回归测试"),
    ),
    (
        "research",
        ("research", "analyze", "analysis", "compare", "survey", "调研", "研究", "综合分析", "对比"),
    ),
    (
        "write",
        ("readme", "doc", "docs", "copywriting", "polish", "translate", "文案", "润色", "文档", "翻译", "总结报告"),
    ),
    (
        "extract",
        ("extract", "parse", "json", "csv", "regex", "提取", "抽取", "格式化", "结构化"),
    ),
    (
        "ask",
        ("what is", "how to", "explain", "简介", "是什么", "怎么用", "快问", "解释一下"),
    ),
)

_DEEP_CUE_RE = re.compile(
    r"(?:concurrency|deadlock|race condition|distributed|consensus|cryptograph|security audit|"
    r"memory leak|zero[- ]downtime|formal|invariant|protocol|state machine|compiler|kernel|"
    r"sql injection|ssrf|privilege escalation|multi[- ]process|lock[- ]free|"
    r"并发竞态|死锁|分布式|安全审计|内存泄漏|状态机|多进程|协议兼容|深度审查|根因分析|全面重构|架构设计)",
    re.IGNORECASE,
)
_COMPLEX_CUE_RE = re.compile(
    r"(?:traceback|stack trace|exception|assertionerror|permissionerror|segmentation fault|"
    r"select\s+.+\s+from|create\s+table|alter\s+table|async\s+def|await\s+|mutex|rwlock|"
    r"diff\s+--git|@@\s+-\d+,\d+\s+\+\d+,\d+\s+@@|```)",
    re.IGNORECASE,
)
_SIMPLE_CUE_RE = re.compile(
    r"(?:^(?:hi|hello|hey|ping|test|你好|在吗|谢谢)[\s!！?？.]*$|"
    r"一句话|简短|翻译成|润色一下|tldr|tl;dr|quick question|just tell me|format this json)",
    re.IGNORECASE,
)

_MODE_BASE_SCORE: dict[str, int] = {
    "ask": 16,
    "extract": 20,
    "write": 30,
    "research": 46,
    "verify": 48,
    "build": 52,
    "debug": 58,
    "review": 62,
    "architecture": 68,
    "debate": 70,
}

VIRTUAL_MODEL_PROFILES: dict[str, dict[str, str]] = {
    "auto": {"policy_override": "", "mode_override": ""},
    "auto-fast": {"policy_override": "eco", "mode_override": "ask"},
    "auto-balanced": {"policy_override": "balanced", "mode_override": ""},
    "auto-deep": {"policy_override": "quality", "mode_override": "architecture"},
    "auto-code": {"policy_override": "", "mode_override": "build"},
    "auto-review": {"policy_override": "quality", "mode_override": "review"},
}


def is_virtual_auto_model(model: str | None) -> bool:
    return str(model or "").strip().lower() in VIRTUAL_MODEL_PROFILES


def _bound_text(text: str, *, max_head: int = _SAMPLE_HEAD_CHARS, max_tail: int = _SAMPLE_TAIL_CHARS) -> str:
    if len(text) <= max_head + max_tail:
        return text
    return text[:max_head] + "\n...\n" + text[-max_tail:]


def _extract_text_parts(content: Any) -> tuple[str, int]:
    """Extract only textual parts from OpenAI/Anthropic/Gemini multimodal content blocks."""
    if isinstance(content, str):
        # Guard against inline base64 data URIs masquerading as text
        if content.startswith("data:") and ";base64," in content[:80]:
            return "", 0
        return content, len(content)
    if isinstance(content, list):
        chunks: list[str] = []
        total_chars = 0
        for block in content:
            if isinstance(block, str):
                chunks.append(block)
                total_chars += len(block)
            elif isinstance(block, dict):
                btype = str(block.get("type") or "").lower()
                if btype in ("image_url", "image", "input_audio", "audio", "video", "document"):
                    continue
                if "inlineData" in block or "inline_data" in block:
                    continue
                txt = block.get("text") or block.get("input_text") or block.get("content")
                if isinstance(txt, str) and not (txt.startswith("data:") and ";base64," in txt[:80]):
                    chunks.append(txt)
                    total_chars += len(txt)
        return "\n".join(chunks), total_chars
    return "", 0


def extract_bounded_text_from_payload(
    payload_or_text: Any,
    *,
    protocol: str = "text",
) -> tuple[str, int, int]:
    """Return (sampled_text <= 16KB, estimated_input_tokens, turn_count) without touching media blobs."""
    if isinstance(payload_or_text, str):
        total_chars = len(payload_or_text)
        return _bound_text(payload_or_text), max(1, total_chars // 4) if total_chars else 0, 1

    if not isinstance(payload_or_text, dict):
        return "", 0, 1

    total_text_chars = 0
    user_texts: list[str] = []
    sys_head = ""
    turn_count = 0

    if protocol == "gemini":
        sys_inst = payload_or_text.get("systemInstruction") or payload_or_text.get("system_instruction")
        if isinstance(sys_inst, dict):
            t, c = _extract_text_parts(sys_inst.get("parts") or [])
            total_text_chars += c
            sys_head = t[:1024]
        contents = payload_or_text.get("contents")
        if isinstance(contents, list):
            for item in contents:
                if not isinstance(item, dict):
                    continue
                turn_count += 1
                t, c = _extract_text_parts(item.get("parts") or [])
                total_text_chars += c
                if str(item.get("role") or "user").lower() == "user" and t:
                    user_texts.append(t)
    else:
        # OpenAI Chat, OpenAI Responses, Anthropic Messages
        sys_val = payload_or_text.get("system") or payload_or_text.get("instructions")
        if sys_val:
            t, c = _extract_text_parts(sys_val)
            total_text_chars += c
            sys_head = t[:1024]

        msgs = payload_or_text.get("messages")
        if isinstance(msgs, list):
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                turn_count += 1
                role = str(m.get("role") or "").lower()
                t, c = _extract_text_parts(m.get("content"))
                total_text_chars += c
                if role == "system" and not sys_head and t:
                    sys_head = t[:1024]
                elif role == "user" and t:
                    user_texts.append(t)

        inp = payload_or_text.get("input")
        if isinstance(inp, str):
            turn_count += 1
            total_text_chars += len(inp)
            user_texts.append(inp)
        elif isinstance(inp, list):
            for item in inp:
                if isinstance(item, str):
                    turn_count += 1
                    total_text_chars += len(item)
                    user_texts.append(item)
                elif isinstance(item, dict):
                    turn_count += 1
                    t, c = _extract_text_parts(item.get("content") or item.get("text"))
                    total_text_chars += c
                    if str(item.get("role") or "user").lower() == "user" and t:
                        user_texts.append(t)

    # Also account for tool schema size lightly (tools increase reasoning complexity)
    tools = payload_or_text.get("tools")
    if isinstance(tools, list) and tools:
        total_text_chars += min(32000, len(tools) * 320)

    recent_user = "\n\n".join(user_texts[-2:]) if user_texts else ""
    combined = f"{sys_head}\n{recent_user}".strip() if sys_head and len(recent_user) < 200 else recent_user or sys_head
    sampled = _bound_text(combined)
    est_tokens = max(1, total_text_chars // 4) if total_text_chars else 0
    return sampled, est_tokens, max(1, turn_count)


def classify_intent_bounded(sampled_text: str, file_count: int = 0) -> str:
    """Classify task mode from bounded text sample (<=16KB) in O(1) time."""
    head = (sampled_text or "")[:1200].lower()
    if not head.strip():
        return "review" if file_count >= 2 else "ask"
    for mode, keywords in _INTENT_KEYWORDS:
        if any(kw in head for kw in keywords):
            return mode
    if file_count >= 2:
        return "review"
    if "```" in sampled_text or "def " in head or "function " in head or "class " in head:
        return "build"
    return "ask"


def assess_complexity(
    brief: str = "",
    *,
    mode: str = "auto",
    files: list[str] | tuple[str, ...] = (),
    policy: str = "balanced",
    protocol: str = "text",
    raw_payload: dict[str, Any] | None = None,
    explicit_effort: str | None = None,
    virtual_model: str | None = None,
) -> ComplexityAssessment:
    """Compute bounded complexity score (0..100), target tier, and recommended effort."""
    vkey = str(virtual_model or "").strip().lower()
    vprof = VIRTUAL_MODEL_PROFILES.get(vkey, {})

    effective_policy = vprof.get("policy_override") or str(policy or "balanced").strip().lower()
    if effective_policy not in ("eco", "balanced", "quality"):
        effective_policy = "balanced"

    if raw_payload is not None:
        sampled, est_tokens, turn_count = extract_bounded_text_from_payload(raw_payload, protocol=protocol)
        if brief and not sampled:
            sampled = _bound_text(brief)
            est_tokens = max(est_tokens, len(brief) // 4)
    else:
        sampled, est_tokens, turn_count = extract_bounded_text_from_payload(brief or "", protocol="text")

    file_count = len([f for f in (files or ()) if str(f).strip()])
    resolved_mode = str(mode or "auto").strip().lower()
    if vprof.get("mode_override") and resolved_mode in ("", "auto"):
        resolved_mode = vprof["mode_override"]
    if resolved_mode in ("", "auto") or resolved_mode not in _MODE_BASE_SCORE:
        resolved_mode = classify_intent_bounded(sampled, file_count=file_count)

    score = _MODE_BASE_SCORE.get(resolved_mode, 40)
    factors: list[str] = [f"mode:{resolved_mode}"]

    if _DEEP_CUE_RE.search(sampled):
        score += 22
        factors.append("deep_cue")
    elif _COMPLEX_CUE_RE.search(sampled):
        score += 13
        factors.append("code_or_trace")

    if file_count >= 5:
        score += 18
        factors.append(f"{file_count}files")
    elif file_count >= 2:
        score += 10
        factors.append(f"{file_count}files")

    if est_tokens >= 32_000:
        score += 22
        factors.append(f"ctx:{est_tokens // 1000}k")
    elif est_tokens >= 8_000:
        score += 14
        factors.append(f"ctx:{est_tokens // 1000}k")
    elif est_tokens >= 2_000:
        score += 7
        factors.append(f"ctx:{est_tokens // 1000}k")

    if turn_count >= 12:
        score += 10
        factors.append(f"{turn_count}turns")
    elif turn_count >= 6:
        score += 5
        factors.append(f"{turn_count}turns")

    if raw_payload and isinstance(raw_payload.get("tools"), list) and len(raw_payload["tools"]) >= 4:
        score += 8
        factors.append("tools")

    if _SIMPLE_CUE_RE.search(sampled.strip()) and file_count == 0 and est_tokens < 400:
        score -= 22
        factors.append("simple")

    score = max(0, min(100, score))

    # Map (score, policy, est_tokens) -> (tier, effort)
    if effective_policy == "eco":
        if score >= 74:
            tier, effort = "flagship", "high"
        elif score >= 48:
            tier, effort = "fast", "medium"
        else:
            tier, effort = "fast", "low"
    elif effective_policy == "quality":
        if score >= 68:
            tier, effort = "flagship", "xhigh"
        elif score >= 40:
            tier, effort = "flagship", "high"
        elif score >= 20:
            tier, effort = "flagship", "medium"
        else:
            tier, effort = "fast", "medium"
    else:  # balanced
        if score >= 80:
            tier, effort = "flagship", "xhigh"
        elif score >= 56:
            tier, effort = "flagship", "high"
        elif score >= 32:
            tier = "flagship" if resolved_mode in ("architecture", "review", "debate", "debug") else "fast"
            effort = "medium"
        else:
            tier, effort = "fast", "low"

    if est_tokens >= 32_000:
        tier = "large_context"
        if effort == "low":
            effort = "medium"

    if vkey == "auto-fast":
        tier = "fast"
        if effort in ("high", "xhigh", "max"):
            effort = "medium"
    elif vkey == "auto-deep":
        if tier == "fast":
            tier = "flagship"
        if effort in ("low", "medium"):
            effort = "high"

    if explicit_effort and explicit_effort in ("low", "medium", "high", "xhigh", "max"):
        effort = explicit_effort
        factors.append(f"manual:{explicit_effort}")

    reason = f"{effective_policy}(s={score}: {'+'.join(factors[:4])} -> {tier}/{effort})"
    return ComplexityAssessment(
        mode=resolved_mode,
        score=score,
        tier=tier,
        effort=effort,
        factors=tuple(factors),
        estimated_input_tokens=est_tokens,
        reason=reason,
    )
