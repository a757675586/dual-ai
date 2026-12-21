"""Falsifiable Goal Contract, 2-axis friction gate, fail-closed findings parser, and convergence rules."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from dual_ai.security import redact_secrets


class EvidenceSource(str, Enum):
    HOST_EXEC = "host_exec"  # Executed directly by dual-ai verify command (ONLY path to VERIFIED)
    USER_PASTED = "user_pasted"  # User-provided output
    AGENT_CLAIM = "agent_claim"  # Model/Leader claim (at best ATTESTED, never VERIFIED)


class VerifyState(str, Enum):
    VERIFIED = "verified"  # All core criteria backed by fresh HOST_EXEC exit 0 & matching digest
    PARTIAL = "partial"  # Subset of criteria verified via HOST_EXEC
    ATTESTED = "attested"  # Only USER_PASTED or AGENT_CLAIM evidence present
    STALE = "stale"  # HOST_EXEC evidence exists, but workspace/artifact digest changed
    UNVERIFIED = "unverified"  # Model consensus only, zero execution evidence
    FAILED = "failed"  # Any bound execution evidence returned exit != 0


class GoalStatus(str, Enum):
    DRAFT = "DRAFT"
    CONTRACTED = "CONTRACTED"
    NEEDS_INPUT = "NEEDS_INPUT"
    SOLVING = "SOLVING"
    REVIEWING = "REVIEWING"
    REVISING = "REVISING"
    ADJUDICATING = "ADJUDICATING"
    DONE = "DONE"  # Converged AND VERIFIED via HOST_EXEC
    UNVERIFIED = "UNVERIFIED"  # Converged by models, NOT yet verified by HOST_EXEC
    PARTIAL = "PARTIAL"  # Stopped due to stall, budget exhaustion, or incomplete criteria
    BLOCKED = "BLOCKED"  # Blocking P0/security/failed exec prevented completion
    CANCELLED = "CANCELLED"


class ReviewParseStatus(str, Enum):
    VALID = "VALID"
    VALID_EMPTY = "VALID_EMPTY"
    INVALID = "INVALID"
    MISSING = "MISSING"


TERMINAL_GOAL_STATUSES = frozenset(
    {
        GoalStatus.DONE.value,
        GoalStatus.UNVERIFIED.value,
        GoalStatus.PARTIAL.value,
        GoalStatus.BLOCKED.value,
        GoalStatus.CANCELLED.value,
    }
)

_MAX_REVIEW_PARSE_BYTES = 128 * 1024
_MAX_FINDINGS = 24
_MAX_NESTING_DEPTH = 10

_VAGUE_VERBS_RE = re.compile(
    r"(?:优化一下|改好|弄一下|提升一下|完善一下|重构一下|搞定|改进这个|optimize\s+this|improve\s+this|make\s+it\s+better|fix\s+everything)",
    re.IGNORECASE,
)
_CONCRETE_TARGET_RE = re.compile(
    r"(?:\b[a-zA-Z_][a-zA-Z0-9_]*\.(?:py|js|ts|tsx|rs|go|c|cpp|h|java|json|toml|yaml|yml|css|html|sql|md)\b"
    r"|pytest|cargo\s+test|npm\s+test|unittest|<=|>=|<|>|\d+\s*(?:ms|s|%|mb|kb|qps|rps)"
    r"|\b[a-zA-Z_][a-zA-Z0-9_]{2,}\(\))",
    re.IGNORECASE,
)
_HIGH_RISK_RE = re.compile(
    r"(?:\b(?:rm\s+-rf|delete|drop\s+table|truncate|migrate|migration|git\s+push|force\s+push|deploy|production|prod\b"
    r"|payment|billing|stripe|auth|oauth|credential|password|secret|\.env|config\.toml|registry|sudo|chmod)\b"
    r"|删掉|删除|清空|迁移|上线|推送|生产环境|支付|扣费|密钥|密码|凭据|权限|注册表)",
    re.IGNORECASE,
)
_CODE_TASK_RE = re.compile(
    r"(?:代码|实现|修复|bug|函数|接口|api|重构|测试|编译|脚本|算法|性能|并发|锁|数据库|sqlite|rust|python|js|ts|css|ui|网关|协议|mcp|cli)",
    re.IGNORECASE,
)
_ALLOWED_SEVERITIES = ("P0", "P1", "P2", "P3")
_ALLOWED_VERDICTS = ("PASS", "REVISE", "BLOCK", "NEEDS_EVIDENCE")


@dataclass(frozen=True)
class Criterion:
    id: str
    desc: str
    kind: str = "evidence"  # exec | evidence | rubric
    check: str = ""
    severity: str = "P0"  # P0 | P1 | P2

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "desc": self.desc,
            "kind": self.kind,
            "check": self.check,
            "severity": self.severity,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any], idx: int = 1) -> Criterion:
        cid = str(raw.get("id") or f"C{idx}").strip()[:24]
        desc = redact_secrets(str(raw.get("desc") or "").strip())[:240]
        kind = str(raw.get("kind") or "evidence").strip().lower()
        if kind not in ("exec", "evidence", "rubric"):
            kind = "evidence"
        check = redact_secrets(str(raw.get("check") or "").strip())[:240]
        sev = str(raw.get("severity") or "P0").strip().upper()
        if sev not in ("P0", "P1", "P2"):
            sev = "P1"
        return cls(id=cid, desc=desc or f"Criterion {cid}", kind=kind, check=check, severity=sev)


@dataclass(frozen=True)
class Assumption:
    id: str
    text: str
    verification_method: str = ""
    status: str = "untested"  # untested | verified | refuted

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "verification_method": self.verification_method,
            "status": self.status,
        }


@dataclass(frozen=True)
class ExecEvidence:
    criterion_id: str
    command: str
    exit_code: int
    stdout_tail: str
    started_at: float
    duration_ms: int
    tree_digest: str
    source: EvidenceSource = EvidenceSource.HOST_EXEC
    verification_id: str = ""
    contract_hash: str = ""

    @property
    def passed(self) -> bool:
        return int(self.exit_code) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "criterion_id": self.criterion_id,
            "command": redact_secrets(self.command)[:240],
            "exit_code": int(self.exit_code),
            "passed": self.passed,
            "stdout_tail": redact_secrets(self.stdout_tail)[-2048:],
            "started_at": float(self.started_at),
            "duration_ms": int(self.duration_ms),
            "tree_digest": str(self.tree_digest)[:64],
            "source": self.source.value,
            "verification_id": self.verification_id,
            "contract_hash": self.contract_hash,
        }


@dataclass(frozen=True)
class ReviewFinding:
    id: str
    criterion_id: str
    severity: str  # P0 | P1 | P2 | P3
    verdict: str  # PASS | REVISE | BLOCK | NEEDS_EVIDENCE
    claim: str
    evidence: str
    required_fix: str = ""
    category: str = "general"
    critic_family: str = ""
    critic_model: str = ""

    def fingerprint(self) -> str:
        norm_claim = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", self.claim.lower())[:48]
        raw = f"{self.criterion_id.upper()}|{self.category.lower()}|{self.severity.upper()}|{norm_claim}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "criterion_id": self.criterion_id,
            "severity": self.severity,
            "verdict": self.verdict,
            "claim": self.claim,
            "evidence": self.evidence,
            "required_fix": self.required_fix,
            "category": self.category,
            "critic_family": self.critic_family,
            "critic_model": self.critic_model,
            "fingerprint": self.fingerprint(),
        }


@dataclass
class GoalContract:
    goal: str
    task_class: str
    criteria: list[Criterion] = field(default_factory=list)
    non_goals: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    assumptions: list[Assumption] = field(default_factory=list)
    budget: dict[str, Any] = field(
        default_factory=lambda: {
            "max_rounds": 2,
            "max_calls": 12,
            "max_tokens": 48_000,
            "max_wall_sec": 360,
            "solvers": 2,
        }
    )
    risk: str = "low"  # low | med | high
    contract_hash: str = ""

    def __post_init__(self) -> None:
        self.goal = redact_secrets(str(self.goal or "").strip())[:400]
        if not self.contract_hash:
            self.contract_hash = self.compute_hash()

    def compute_hash(self) -> str:
        payload = {
            "goal": self.goal,
            "task_class": self.task_class,
            "criteria": [c.to_dict() for c in self.criteria],
            "non_goals": list(self.non_goals),
            "constraints": list(self.constraints),
            "risk": self.risk,
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    @property
    def exec_criteria_ratio(self) -> float:
        if not self.criteria:
            return 0.0
        n_exec = sum(1 for c in self.criteria if c.kind == "exec")
        return round(n_exec / len(self.criteria), 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "task_class": self.task_class,
            "criteria": [c.to_dict() for c in self.criteria],
            "non_goals": list(self.non_goals),
            "constraints": list(self.constraints),
            "assumptions": [a.to_dict() for a in self.assumptions],
            "budget": dict(self.budget),
            "risk": self.risk,
            "exec_criteria_ratio": self.exec_criteria_ratio,
            "contract_hash": self.contract_hash,
        }


@dataclass(frozen=True)
class GoalGateDecision:
    should_pause: bool
    ambiguity: str  # low | high
    risk: str  # low | high
    reason: str
    question: str = ""
    options: tuple[str, ...] = ()
    default_option: int = 0
    requires_high_risk_confirm: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "should_pause": self.should_pause,
            "ambiguity": self.ambiguity,
            "risk": self.risk,
            "reason": self.reason,
            "question": self.question,
            "options": list(self.options),
            "default_option": self.default_option,
            "requires_high_risk_confirm": self.requires_high_risk_confirm,
        }


def draft_goal_contract(
    brief: str,
    *,
    task_class: str = "architecture",
    files: list[str] | None = None,
    criteria: list[dict[str, Any]] | None = None,
    constraints: list[str] | None = None,
    non_goals: list[str] | None = None,
    max_rounds: int = 2,
    max_tokens: int = 48_000,
    max_wall_sec: int = 360,
    solvers: int = 2,
) -> GoalContract:
    """Compile a user goal into a frozen, falsifiable GoalContract with sensible defaults."""
    clean_brief = redact_secrets(str(brief or "").strip())
    file_list = [str(f) for f in (files or []) if str(f).strip()]
    is_high_risk = bool(_HIGH_RISK_RE.search(clean_brief)) or len(file_list) >= 8 or max_tokens > 100_000
    is_code = bool(_CODE_TASK_RE.search(clean_brief)) or bool(file_list) or task_class in ("build", "debug", "review", "verify")

    crit_list: list[Criterion] = []
    if criteria:
        for idx, raw in enumerate(criteria[:10], start=1):
            if isinstance(raw, dict):
                crit_list.append(Criterion.from_dict(raw, idx=idx))
            elif isinstance(raw, str) and raw.strip():
                crit_list.append(Criterion(id=f"C{idx}", desc=redact_secrets(raw.strip())[:240], kind="evidence", severity="P0"))
    else:
        if is_code:
            crit_list = [
                Criterion(
                    id="C1",
                    desc="核心功能或修复方案具备明确接口、边界处理与最小改动路径",
                    kind="evidence",
                    check="引用具体文件/符号与失败边界",
                    severity="P0",
                ),
                Criterion(
                    id="C2",
                    desc="自动化测试或验证命令实际运行通过（退出码 0）",
                    kind="exec",
                    check="pytest / 单元测试或最小复现验证命令",
                    severity="P0",
                ),
                Criterion(
                    id="C3",
                    desc="无安全红线、密钥泄露、破坏性回归或未说明的架构权衡",
                    kind="evidence",
                    check="跨家族对抗审查无未闭环 P0/P1",
                    severity="P0",
                ),
            ]
        else:
            crit_list = [
                Criterion(
                    id="C1",
                    desc="方案直接回应核心目标，给出可比较的权衡维度（成本/风险/可逆性）",
                    kind="evidence",
                    check="明确列出至少 2 个方案权衡与推荐依据",
                    severity="P0",
                ),
                Criterion(
                    id="C2",
                    desc="暴露关键隐含假设并给出可证伪的验证步骤",
                    kind="evidence",
                    check="每条假设绑定验证方法",
                    severity="P0",
                ),
                Criterion(
                    id="C3",
                    desc="跨家族盲审无未闭环 P0 逻辑漏洞或遗漏反例",
                    kind="rubric",
                    check="独立审查确认无致命反例",
                    severity="P1",
                ),
            ]

    assumptions = [
        Assumption(
            id="A1",
            text="Worker 模型严格保持只读建议权限，所有文件落盘与命令执行由负责人或受控 verify 动作完成",
            verification_method="代码路径与权限守卫单测",
            status="verified",
        ),
        Assumption(
            id="A2",
            text="当前目标的边界与验收标准在执行期间保持冻结，修改需显式确认",
            verification_method="contract_hash 校验",
            status="verified",
        ),
    ]
    if is_code and not any(c.kind == "exec" and c.check and " " in c.check for c in crit_list):
        assumptions.append(
            Assumption(
                id="A3",
                text="尚未指定精确可执行的验证命令，实测验证前结论最高标记为 UNVERIFIED",
                verification_method="通过 dual_ai_goal(action='verify') 执行命令并绑定 tree_digest",
                status="untested",
            )
        )

    base_constraints = [
        "保持只读 Worker 沙箱与密钥脱敏红线",
        "不改写 ~/.codex/config.toml 且不开启付费额外积分",
    ]
    for c in (constraints or []):
        cs = redact_secrets(str(c).strip())[:160]
        if cs and cs not in base_constraints:
            base_constraints.append(cs)

    return GoalContract(
        goal=clean_brief,
        task_class=task_class,
        criteria=crit_list,
        non_goals=[redact_secrets(str(x).strip())[:160] for x in (non_goals or []) if str(x).strip()][:6],
        constraints=base_constraints[:8],
        assumptions=assumptions,
        budget={
            "max_rounds": max(1, min(int(max_rounds), 4)),
            "max_calls": max(4, min(int(max_rounds) * 6, 20)),
            "max_tokens": max(4_000, min(int(max_tokens), 240_000)),
            "max_wall_sec": max(30, min(int(max_wall_sec), 1200)),
            "solvers": max(1, min(int(solvers), 3)),
        },
        risk="high" if is_high_risk else ("med" if len(file_list) >= 4 else "low"),
    )


def assess_goal_gate(
    brief: str,
    contract: GoalContract,
    *,
    files: list[str] | None = None,
    has_explicit_criteria: bool = False,
    yes: bool = False,
    confirm_high_risk: bool = False,
    force_ask: bool = False,
) -> GoalGateDecision:
    """2-axis deterministic friction gate (Ambiguity × Risk) to avoid both spam and garbage-in."""
    text = str(brief or "").strip()
    has_concrete = bool(_CONCRETE_TARGET_RE.search(text)) or bool(files) or has_explicit_criteria
    has_vague = bool(_VAGUE_VERBS_RE.search(text))
    is_very_short = len(text) < 12 and not has_concrete

    high_ambiguity = bool(force_ask or (not has_concrete and (has_vague or is_very_short)))
    high_risk = contract.risk == "high"

    if high_risk and not confirm_high_risk:
        if high_ambiguity:
            return GoalGateDecision(
                should_pause=True,
                ambiguity="high",
                risk="high",
                reason="检测到高风险操作且目标缺少具体对象/验收标准，需先确认范围与风险。",
                question="本次高风险目标的核心优先级与验证方式是什么？（请确认后以 confirm_high_risk=true 继续）",
                options=(
                    "最小可逆改动 + 必须通过本地自动化测试验证（推荐）",
                    "仅输出只读方案与风险清单，不做任何破坏性操作",
                    "按当前契约全量推进并接受高风险变更",
                ),
                default_option=0,
                requires_high_risk_confirm=True,
            )
        return GoalGateDecision(
            should_pause=True,
            ambiguity="low",
            risk="high",
            reason="检测到高风险边界（删除/迁移/推送/凭据/生产或大范围改动），硬性要求一次显式确认。",
            question="已锁定目标契约，是否确认在严格只读审查 + 显式验证护栏下继续执行？",
            options=(
                "确认继续（仅生成方案与验证计划，不自动破坏数据）（推荐）",
                "取消本次高风险目标",
            ),
            default_option=0,
            requires_high_risk_confirm=True,
        )

    if high_ambiguity and not yes:
        return GoalGateDecision(
            should_pause=True,
            ambiguity="high",
            risk="low",
            reason="目标偏宽泛且缺少明确验收指标，先用 1 个选择题收敛方向避免多模型发散浪费预算。",
            question="本次目标最优先衡量的成功标准是哪一项？",
            options=(
                "工程可靠性与边界缺陷清零（优先测试通过与零回归）（推荐）",
                "性能 / 吞吐 / 延迟提升（优先量化基准对比）",
                "交互体验与架构简化（优先可维护性与清晰度）",
            ),
            default_option=0,
            requires_high_risk_confirm=False,
        )

    return GoalGateDecision(
        should_pause=False,
        ambiguity="high" if high_ambiguity else "low",
        risk="high" if high_risk else "low",
        reason="低歧义/已确认，直接进入 Goal 闭环执行。",
    )


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"Duplicate JSON key: {k}")
        out[k] = v
    return out


def _check_depth_and_numbers(obj: Any, depth: int = 0) -> None:
    if depth > _MAX_NESTING_DEPTH:
        raise ValueError("JSON nesting depth exceeded")
    if isinstance(obj, float) and not math.isfinite(obj):
        raise ValueError("Non-finite JSON number rejected")
    if isinstance(obj, dict):
        for v in obj.values():
            _check_depth_and_numbers(v, depth + 1)
    elif isinstance(obj, list):
        if len(obj) > 128:
            raise ValueError("JSON array length exceeded")
        for item in obj:
            _check_depth_and_numbers(item, depth + 1)


def _strict_json_loads(raw: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(
            raw,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=lambda x: (_ for _ in ()).throw(ValueError(f"Invalid constant {x}")),
        )
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    try:
        _check_depth_and_numbers(parsed)
    except ValueError:
        return None
    return parsed


def _extract_unique_json_object(text: str) -> dict[str, Any] | None:
    """Tolerantly locate a unique valid JSON dict from full text, markdown fences, or raw_decode."""
    if not text or len(text.encode("utf-8", errors="ignore")) > _MAX_REVIEW_PARSE_BYTES:
        return None
    stripped = text.strip()
    direct = _strict_json_loads(stripped)
    if direct is not None and ("verdict" in direct or "findings" in direct):
        return direct

    candidates: list[dict[str, Any]] = []
    # 1. Markdown fenced code blocks (```json ... ``` or ``` ... ```)
    for m in re.finditer(r"```(?:json)?\s*\r?\n(.*?)```", stripped, re.DOTALL | re.IGNORECASE):
        obj = _strict_json_loads(m.group(1).strip())
        if obj is not None and ("verdict" in obj or "findings" in obj):
            candidates.append(obj)

    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        # Reject conflicting multi-JSON outputs
        verdicts = {str(c.get("verdict") or "").upper() for c in candidates}
        if len(verdicts) > 1:
            return None
        return candidates[0]

    # 2. Strict JSONDecoder.raw_decode scan across '{' offsets (never greedy regex!)
    decoder = json.JSONDecoder(object_pairs_hook=_reject_duplicate_keys)
    idx = 0
    while idx < len(stripped):
        brace = stripped.find("{", idx)
        if brace < 0:
            break
        try:
            obj, end = decoder.raw_decode(stripped, brace)
        except Exception:
            idx = brace + 1
            continue
        idx = max(end, brace + 1)
        if isinstance(obj, dict) and ("verdict" in obj or "findings" in obj):
            try:
                _check_depth_and_numbers(obj)
            except ValueError:
                continue
            candidates.append(obj)
            if len(candidates) > 2:
                break

    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        verdicts = {str(c.get("verdict") or "").upper() for c in candidates}
        if len(verdicts) > 1:
            return None
        return candidates[0]
    return None


def parse_review_findings(
    raw_text: str,
    *,
    valid_criteria_ids: set[str] | None = None,
    critic_family: str = "",
    critic_model: str = "",
) -> tuple[ReviewParseStatus, str, list[ReviewFinding], list[str], str]:
    """Fail-closed parser for cross-family adversarial review output.

    Returns:
      (parse_status, verdict, findings, dissents, summary)

    Hard safety guarantees:
    - Empty/missing text -> (MISSING, "INVALID", ...) — NEVER mistaken for PASS!
    - Truncated/unparseable/conflicting JSON -> (INVALID, "INVALID", ...) — NEVER mistaken for PASS!
    - P0/P1 finding missing concrete evidence pointer is NEVER silently downgraded to advisory;
      instead it is tagged verdict="NEEDS_EVIDENCE" so it remains visible and blocks false DONE!
    """
    if not raw_text or not raw_text.strip():
        return ReviewParseStatus.MISSING, "INVALID", [], [], "审查输出为空"

    obj = _extract_unique_json_object(raw_text)
    if obj is None:
        return ReviewParseStatus.INVALID, "INVALID", [], [], "审查输出未包含合法唯一结构化 JSON，按保守策略拒绝放行"

    verdict = str(obj.get("verdict") or "").strip().upper()
    if verdict not in _ALLOWED_VERDICTS:
        return ReviewParseStatus.INVALID, "INVALID", [], [], f"非法审查结论 verdict={verdict!r}"

    raw_findings = obj.get("findings")
    if raw_findings is None:
        raw_findings = []
    if not isinstance(raw_findings, list):
        return ReviewParseStatus.INVALID, "INVALID", [], [], "findings 字段必须为数组"

    findings: list[ReviewFinding] = []
    known_cids = {c.upper() for c in (valid_criteria_ids or set())}
    for i, item in enumerate(raw_findings[:_MAX_FINDINGS], start=1):
        if not isinstance(item, dict):
            return ReviewParseStatus.INVALID, "INVALID", [], [], f"findings[{i}] 必须为对象"
        fid = redact_secrets(str(item.get("id") or f"F{i:02d}").strip())[:24]
        cid = redact_secrets(str(item.get("criterion") or item.get("criterion_id") or "C1").strip().upper())[:24]
        if known_cids and cid not in known_cids:
            cid = next(iter(sorted(known_cids)))
        sev = str(item.get("severity") or "P2").strip().upper()
        if sev not in _ALLOWED_SEVERITIES:
            sev = "P2"
        claim = redact_secrets(str(item.get("claim") or "").strip())[:320]
        evidence = redact_secrets(str(item.get("evidence") or "").strip())[:320]
        req_fix = redact_secrets(str(item.get("required_fix") or "").strip())[:280]
        category = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(item.get("category") or "general").strip().lower())[:32] or "general"
        if not claim:
            continue
        f_verdict = str(item.get("verdict") or verdict).strip().upper()
        if f_verdict not in _ALLOWED_VERDICTS:
            f_verdict = verdict
        # P0/P1 without evidence MUST NOT be silently dismissed -> escalate to NEEDS_EVIDENCE
        if sev in ("P0", "P1") and not evidence:
            f_verdict = "NEEDS_EVIDENCE"
        findings.append(
            ReviewFinding(
                id=fid,
                criterion_id=cid,
                severity=sev,
                verdict=f_verdict,
                claim=claim,
                evidence=evidence,
                required_fix=req_fix,
                category=category,
                critic_family=critic_family,
                critic_model=critic_model,
            )
        )

    raw_dissents = obj.get("dissents") or []
    dissents: list[str] = []
    if isinstance(raw_dissents, list):
        for d in raw_dissents[:8]:
            s = redact_secrets(str(d).strip())[:240]
            if s:
                dissents.append(s)

    summary = redact_secrets(str(obj.get("summary") or "").strip())[:240]
    parse_status = ReviewParseStatus.VALID_EMPTY if not findings else ReviewParseStatus.VALID
    # Consistency guard: if verdict==PASS but P0/P1 findings exist, force REVISE!
    if verdict == "PASS" and any(f.severity in ("P0", "P1") for f in findings):
        verdict = "REVISE"
    return parse_status, verdict, findings, dissents, summary


def compute_verify_state(
    contract: GoalContract,
    evidences: list[ExecEvidence],
    *,
    current_tree_digest: str = "",
) -> tuple[VerifyState, dict[str, dict[str, Any]]]:
    """Deterministically compute VerifyState & per-criterion status from evidence provenance.

    Hard invariants:
    - Any bound failed execution (exit != 0) immediately forces VerifyState.FAILED!
    - ONLY HOST_EXEC with exit_code == 0 and matching contract_hash + tree_digest counts as verified!
    - AGENT_CLAIM / USER_PASTED can at best yield ATTESTED, NEVER VERIFIED!
    """
    by_cid: dict[str, list[ExecEvidence]] = {}
    for ev in evidences:
        if ev.contract_hash and contract.contract_hash and ev.contract_hash != contract.contract_hash:
            continue
        by_cid.setdefault(ev.criterion_id.upper(), []).append(ev)

    crit_states: dict[str, dict[str, Any]] = {}
    any_failed = False
    any_stale = False
    any_host_verified = False
    any_attested = False
    core_criteria = [c for c in contract.criteria if c.severity in ("P0", "P1")] or list(contract.criteria)
    verified_core = 0

    for c in contract.criteria:
        cid = c.id.upper()
        evs = sorted(by_cid.get(cid, []), key=lambda x: x.started_at)
        if not evs:
            crit_states[cid] = {"state": "unverified", "source": "", "command": c.check, "exit_code": None}
            continue
        latest = evs[-1]
        if not latest.passed:
            any_failed = True
            crit_states[cid] = {
                "state": "failed",
                "source": latest.source.value,
                "command": latest.command,
                "exit_code": latest.exit_code,
                "stdout_tail": latest.stdout_tail[-400:],
            }
            continue
        if latest.source == EvidenceSource.HOST_EXEC:
            if current_tree_digest and latest.tree_digest and latest.tree_digest != current_tree_digest:
                any_stale = True
                crit_states[cid] = {
                    "state": "stale",
                    "source": latest.source.value,
                    "command": latest.command,
                    "exit_code": latest.exit_code,
                }
            else:
                any_host_verified = True
                if c in core_criteria:
                    verified_core += 1
                crit_states[cid] = {
                    "state": "verified",
                    "source": latest.source.value,
                    "command": latest.command,
                    "exit_code": latest.exit_code,
                }
        else:
            any_attested = True
            crit_states[cid] = {
                "state": "attested",
                "source": latest.source.value,
                "command": latest.command,
                "exit_code": latest.exit_code,
            }

    if any_failed:
        return VerifyState.FAILED, crit_states
    if any_stale:
        return VerifyState.STALE, crit_states
    if core_criteria and verified_core == len(core_criteria) and any_host_verified:
        return VerifyState.VERIFIED, crit_states
    if any_host_verified:
        return VerifyState.PARTIAL, crit_states
    if any_attested:
        return VerifyState.ATTESTED, crit_states
    return VerifyState.UNVERIFIED, crit_states


def evaluate_convergence(
    *,
    review_parse_statuses: list[ReviewParseStatus],
    review_verdicts: list[str],
    open_findings: list[ReviewFinding],
    prev_open_severity_vector: tuple[int, int] | None,
    closed_fingerprints: set[str],
    verify_state: VerifyState,
    round_num: int,
    max_rounds: int,
) -> tuple[str, str]:
    """Deterministic Python convergence gate (NEVER delegated to LLM vote).

    Returns (decision, reason) where decision is one of:
      CONVERGED | REVISE | BLOCKED | STALLED | UNVERIFIED_REVIEW
    """
    # 1. Execution failure always overrides any model consensus!
    if verify_state == VerifyState.FAILED:
        return "BLOCKED", "存在未通过的实际执行验证（exit != 0），禁止模型投票覆盖实测失败。"

    # 2. Fail-closed on invalid/missing reviews (cannot treat parse failure as empty PASS!)
    if not review_parse_statuses or any(
        st in (ReviewParseStatus.INVALID, ReviewParseStatus.MISSING) for st in review_parse_statuses
    ):
        return "UNVERIFIED_REVIEW", "跨家族审查输出缺失或非合法结构化 JSON，保守拒绝宣称收敛。"

    if any(v == "BLOCK" for v in review_verdicts):
        return "BLOCKED", "独立跨家族审查触发 BLOCK 阻断结论。"

    p0_cnt = sum(1 for f in open_findings if f.severity == "P0")
    p1_cnt = sum(1 for f in open_findings if f.severity == "P1")
    needs_ev_cnt = sum(1 for f in open_findings if f.verdict == "NEEDS_EVIDENCE")

    if p0_cnt == 0 and p1_cnt == 0 and needs_ev_cnt == 0:
        return "CONVERGED", "跨家族盲审零未闭环 P0/P1，方案已达成模型侧收敛。"

    # Oscillation guard: previously closed finding fingerprint reappeared!
    cur_fps = {f.fingerprint() for f in open_findings if f.severity in ("P0", "P1")}
    reappeared = cur_fps & closed_fingerprints
    if reappeared:
        return "STALLED", f"检测到已修复缺陷复现（震荡指纹 {next(iter(reappeared))}），停止空转。"

    # Monotonic risk guard: closing P1s while introducing a new P0 is regression/stall!
    if prev_open_severity_vector is not None:
        prev_p0, prev_p1 = prev_open_severity_vector
        if p0_cnt > prev_p0 or (p0_cnt == prev_p0 and (p0_cnt + p1_cnt) >= (prev_p0 + prev_p1)):
            return "STALLED", f"缺陷风险未下降（P0: {prev_p0}->{p0_cnt}, P1: {prev_p1}->{p1_cnt}），终止循环防预算浪费。"

    if round_num >= max_rounds:
        return "STALLED", f"已达最大迭代轮数（{round_num}/{max_rounds}），仍有 {p0_cnt} P0 / {p1_cnt} P1 未闭环。"

    return "REVISE", f"存在 {p0_cnt} P0 / {p1_cnt} P1 / {needs_ev_cnt} 待补证缺陷，进入定向增量修正。"


def compute_capability_level(
    *,
    has_blind_review: bool,
    has_contract: bool,
    verify_state: VerifyState,
    reused_verified_lesson: bool = False,
) -> dict[str, Any]:
    """Honest, measurable capability ladder L1->L4 (zero fake IQ/gamification)."""
    if verify_state == VerifyState.VERIFIED and reused_verified_lesson:
        return {"level": "L4", "label_zh": "经验复用", "label_en": "Verified Reuse"}
    if verify_state == VerifyState.VERIFIED:
        return {"level": "L3", "label_zh": "实测闭环", "label_en": "Verified Loop"}
    if has_contract and has_blind_review:
        return {"level": "L2", "label_zh": "契约对抗", "label_en": "Contracted Debate"}
    return {"level": "L1", "label_zh": "多模型合议", "label_en": "Model Consensus"}


def build_disclosure_envelope(
    *,
    goal_status: GoalStatus,
    verify_state: VerifyState,
    contract: GoalContract,
    crit_states: dict[str, dict[str, Any]],
    blind: bool,
    families_participated: list[str],
) -> dict[str, Any]:
    """Mandatory anti-hallucination disclosure contract for leader & UI rendering."""
    total_c = len(contract.criteria)
    verified_c = sum(1 for st in crit_states.values() if st.get("state") == "verified")
    failed_c = sum(1 for st in crit_states.values() if st.get("state") == "failed")
    fam_txt = "/".join(families_participated) if families_participated else "single"
    blind_txt = "盲评" if blind else "锚定评审"

    if verify_state == VerifyState.VERIFIED and goal_status == GoalStatus.DONE:
        prefix = f"[VERIFIED] {verified_c}/{total_c} 验收项已通过 HOST_EXEC 实测"
        must_disclose = ""
        forbidden: list[str] = []
    elif verify_state == VerifyState.FAILED:
        prefix = f"[FAILED] {failed_c} 项实测验证失败（{verified_c}/{total_c} 通过）"
        must_disclose = "存在失败的实际执行验证，不得宣称任务已完成或测试已通过。"
        forbidden = ["已通过测试", "已跑通", "VERIFIED", "Done", "✅"]
    elif verify_state == VerifyState.STALE:
        prefix = f"[STALE] 代码已变动，原 {verified_c}/{total_c} 项实测证据已过期"
        must_disclose = "实测证据在文件变更后已过期，请重新执行 verify 后再宣称完成。"
        forbidden = ["已通过测试", "已跑通", "VERIFIED", "✅"]
    elif verify_state == VerifyState.ATTESTED:
        prefix = f"[ATTESTED] 0/{total_c} 项 HOST_EXEC 实测（仅有外部声明证据）"
        must_disclose = "当前仅有外部声明证据，未经本机 HOST_EXEC 独立验证。"
        forbidden = ["HOST_EXEC 已验证", "VERIFIED", "✅"]
    elif verify_state == VerifyState.PARTIAL:
        prefix = f"[PARTIAL] {verified_c}/{total_c} 验收项已通过 HOST_EXEC 实测"
        must_disclose = f"仅有 {verified_c}/{total_c} 项经过本机实测，其余验收项尚未执行验证。"
        forbidden = ["全部通过测试", "VERIFIED", "✅"]
    else:
        prefix = f"[UNVERIFIED] 0/{total_c} 验收项已实测（{fam_txt} · {blind_txt}）"
        must_disclose = "本结论仅为多模型合议方案，未经实际运行验证。"
        forbidden = ["已通过测试", "已跑通", "VERIFIED", "Done", "✅"]

    return {
        "verify_state": verify_state.value,
        "goal_status": goal_status.value,
        "consensus": {
            "blind": bool(blind),
            "families": list(families_participated),
            "family_count": len(families_participated),
        },
        "headline": prefix,
        "must_disclose": must_disclose,
        "forbidden_claims": forbidden,
        "verified_criteria": verified_c,
        "total_criteria": total_c,
    }
