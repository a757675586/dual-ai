"""Shared Workspace & Session Blackboard + Live Git Snapshot + Proportional Context Preservation.

Pure standard-library leaf module (`test_arch_guardrails.py` compliant).
Gives every collaborating model (Codex, Claude, Gemini) full, unredacted visibility into:
1. Prior model turns, decisions, and code outputs in the same project workspace;
2. Current Git branch and modified/staged/untracked files;
3. Proportionally budgeted head+tail stage handoffs with balanced Markdown code fences.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from typing import Any

from dual_ai.config import cross_process_lock, get_dual_ai_home


BLACKBOARD_TTL_SEC = 2 * 3600.0
BLACKBOARD_MAX_ENTRIES = 4
DEFAULT_ENTRY_MAX_CHARS = 2400
DEFAULT_BLACKBOARD_BUDGET_CHARS = 4800
DEFAULT_SWARM_STAGE_BUDGET_CHARS = 16000

_SAFE_SCOPE_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_GIT_SNAP_CACHE_LOCK = threading.Lock()
_GIT_SNAP_CACHE: dict[str, tuple[float, str, list[str], bool]] = {}
_GIT_SNAP_CACHE_TTL_SEC = 3.0


def _is_forbidden_root(resolved: Path) -> bool:
    """Reject filesystem root, $HOME root, or system/internal directories so workspaces never cross-pollute."""
    try:
        home_dir = Path.home().resolve()
    except OSError:
        home_dir = None
    low_parts = {pt.lower() for pt in resolved.parts}
    return bool(
        resolved.parent == resolved
        or (home_dir is not None and resolved == home_dir)
        or ".gemini" in low_parts
        or ".dual-ai" in low_parts
        or ".codex" in low_parts
        or resolved.name.lower() in ("system32", "syswow64", "windows")
    )


def compute_canonical_workspace_key(cwd: str | Path | None) -> tuple[str, Path | None]:
    """Compute a deterministic workspace key from canonical resolved path (never crossing repos or $HOME)."""
    explicit = cwd is not None and str(cwd).strip() != ""
    raw = str(cwd).strip() if explicit else os.getcwd()
    try:
        cand = Path(raw).expanduser()
        if explicit and not cand.is_dir():
            return "", None
        resolved = cand.resolve()
    except OSError:
        return "", None
    if not resolved.is_dir() or _is_forbidden_root(resolved):
        return "", None

    norm = str(resolved)
    if os.name == "nt":
        norm = norm.replace("\\", "/").rstrip("/").lower()
    else:
        norm = norm.rstrip("/") or "/"
    digest = hashlib.sha256(os.fsencode(norm)).hexdigest()[:16]
    return f"ws_{digest}", resolved


def _blackboard_dir() -> Path:
    return get_dual_ai_home() / "events" / "blackboard"


def _blackboard_paths(scope_key: str, profile_id: str = "local-default") -> tuple[Path, Path]:
    raw_prof = str(profile_id or "local-default").strip() or "local-default"
    safe_prof = _SAFE_SCOPE_RE.sub("_", raw_prof).strip("_")[:24] or "prof"
    prof_hash = hashlib.sha256(raw_prof.encode("utf-8", errors="surrogatepass")).hexdigest()[:8]
    safe_scope = _SAFE_SCOPE_RE.sub("_", str(scope_key or "global").strip())[:40] or "global"
    bdir = _blackboard_dir()
    stem = f"{safe_prof}_{prof_hash}__{safe_scope}"
    return bdir / f"{stem}.json", bdir / f"{stem}.lock"


def _parse_valid_ts(val: Any) -> float | None:
    try:
        ts = float(val)
        return ts if math.isfinite(ts) and ts > 0 else None
    except (TypeError, ValueError):
        return None


def _close_unbalanced_code_fence(snippet: str) -> str:
    """Ensure truncated Markdown never leaves an unclosed triple-backtick fence."""
    fence_count = len(re.findall(r"(?m)^```", snippet))
    if fence_count % 2 == 1:
        return snippet.rstrip() + "\n```"
    return snippet


def smart_preserve_context(text: str, max_chars: int = DEFAULT_ENTRY_MAX_CHARS) -> str:
    """Preserve full text when within budget; otherwise keep ~45% head + ~55% tail on line boundaries."""
    if max_chars <= 0:
        return ""
    body = str(text or "").strip()
    if not body or len(body) <= max_chars:
        return body
    if max_chars < 240:
        return _close_unbalanced_code_fence(body[: max(1, max_chars - 4)])[:max_chars]

    seam_budget = 96
    usable = max(120, max_chars - seam_budget)
    head_budget = int(usable * 0.45)
    tail_budget = usable - head_budget

    head = body[:head_budget]
    nl_head = head.rfind("\n")
    if nl_head > int(head_budget * 0.65):
        head = head[:nl_head]

    tail = body[-tail_budget:]
    nl_tail = tail.find("\n")
    if 0 <= nl_tail < int(tail_budget * 0.35):
        tail = tail[nl_tail + 1 :]

    head = _close_unbalanced_code_fence(head.rstrip())
    if len(re.findall(r"(?m)^```", tail)) % 2 == 1:
        tail = "```\n" + tail.lstrip()

    omitted = max(1, len(body) - len(head) - len(tail))
    return f"{head}\n\n... [中间省略 {omitted} 字符，完整保留首尾核心方案与代码结论] ...\n\n{tail}"


def format_proportional_stage_context(
    completed_stages: list[dict[str, Any]],
    *,
    total_budget: int = DEFAULT_SWARM_STAGE_BUDGET_CHARS,
) -> str:
    """Allocate total Swarm stage-context budget proportionally so Stage 1 PLAN is never chopped off."""
    if not completed_stages or total_budget <= 0:
        return ""
    n = len(completed_stages)
    headers: list[str] = []
    raw_texts: list[str] = []
    for idx, st in enumerate(completed_stages):
        phase = str(st.get("stage") or st.get("phase") or f"stage_{idx + 1}").upper()
        alias = str(st.get("alias") or "")
        model = str(st.get("model") or "")
        headers.append(f"### Stage {phase} ({alias} / {model}):\n")
        raw_texts.append(str(st.get("response") or "").strip())

    sep_overhead = max(0, (n - 1) * 2) + sum(len(h) for h in headers)
    usable_total = total_budget - sep_overhead
    if usable_total <= 0:
        joined_min = "\n\n".join(f"{h}{t}" for h, t in zip(headers, raw_texts))
        return joined_min[:total_budget]

    base_slice = max(1, usable_total // n)
    remaining_budget = usable_total
    remaining_long: list[int] = []
    allocations = [0] * n

    for idx, txt in enumerate(raw_texts):
        if len(txt) <= base_slice:
            allocations[idx] = len(txt)
            remaining_budget = max(0, remaining_budget - len(txt))
        else:
            remaining_long.append(idx)

    if remaining_long:
        per_long = max(1, remaining_budget // len(remaining_long))
        for idx in remaining_long:
            allocations[idx] = per_long

    blocks: list[str] = []
    for idx in range(n):
        preserved = smart_preserve_context(raw_texts[idx], max_chars=allocations[idx])
        blocks.append(f"{headers[idx]}{preserved}")
    return "\n\n".join(blocks)


def _run_safe_git(cwd: Path, git_args: list[str], *, timeout_sec: float = 2.5, max_bytes: int = 32768) -> tuple[bytes, bool] | None:
    """Execute read-only Git with hooks/fsmonitor/ext-diff disabled and optional index locks off."""
    git_bin = shutil.which("git")
    if not git_bin or not cwd.is_dir():
        return None
    cmd = [
        git_bin,
        "-c",
        "core.fsmonitor=",
        "-c",
        "core.untrackedCache=false",
        "-c",
        "diff.external=",
        "--no-optional-locks",
        *git_args,
    ]
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C.UTF-8"
    kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    else:
        kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **kwargs)
    try:
        out, _ = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except Exception:
            pass
        return None
    if proc.returncode != 0:
        return None
    raw = out or b""
    truncated = len(raw) > max_bytes
    if truncated:
        # Drop incomplete trailing NUL-delimited record so UTF-8 or rename pairs are never split mid-record
        clipped = raw[:max_bytes]
        last_nul = clipped.rfind(b"\x00")
        raw = clipped[: last_nul + 1] if last_nul >= 0 else b""
    return raw, truncated


def invalidate_git_snapshot_cache() -> None:
    with _GIT_SNAP_CACHE_LOCK:
        _GIT_SNAP_CACHE.clear()


def collect_git_workspace_snapshot(cwd: str | Path | None, *, max_files: int = 20, use_cache: bool = True) -> str:
    """Collect read-only, unredacted Git branch + changed/untracked files in a single <30ms git call."""
    if max_files <= 0:
        return ""
    ws_key, ws_path = compute_canonical_workspace_key(cwd)
    if not ws_key or ws_path is None:
        return ""

    now_mono = time.monotonic()
    parsed_tuple: tuple[str, list[str], bool] | None = None
    if use_cache:
        with _GIT_SNAP_CACHE_LOCK:
            cached = _GIT_SNAP_CACHE.get(ws_key)
            if cached is not None and (now_mono - cached[0]) < _GIT_SNAP_CACHE_TTL_SEC:
                parsed_tuple = (cached[1], cached[2], cached[3])

    if parsed_tuple is None:
        git_res = _run_safe_git(ws_path, ["status", "--porcelain=v1", "-z", "-b"])
        if git_res is None:
            return ""
        raw_status, truncated = git_res
        tokens = raw_status.split(b"\x00")
        branch_line = ""
        file_entries: list[str] = []
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx]
            idx += 1
            if not tok:
                continue
            line = tok.decode("utf-8", errors="replace")
            if line.startswith("## "):
                branch_line = line[3:].strip()
                continue
            if len(line) < 4:
                continue
            xy = line[:2]
            path_a = line[3:]
            if ("R" in xy or "C" in xy):
                if idx >= len(tokens) or not tokens[idx]:
                    # Truncated mid-rename pair: drop incomplete pair cleanly
                    break
                path_orig = tokens[idx].decode("utf-8", errors="replace")
                idx += 1
                file_entries.append(f"{xy} {path_orig} -> {path_a}")
            else:
                file_entries.append(f"{xy} {path_a}")
        parsed_tuple = (branch_line, file_entries, truncated)
        with _GIT_SNAP_CACHE_LOCK:
            _GIT_SNAP_CACHE[ws_key] = (now_mono, branch_line, file_entries, truncated)

    branch_line, file_entries, truncated = parsed_tuple
    if not file_entries:
        return ""
    shown = file_entries[:max_files]
    more_cnt = len(file_entries) - len(shown)
    extra_parts: list[str] = []
    if more_cnt > 0:
        extra_parts.append(f"+{more_cnt} more")
    if truncated:
        extra_parts.append("output truncated")
    extra = f" ({', '.join(extra_parts)})" if extra_parts else ""
    branch_tag = f" ({branch_line})" if branch_line else ""
    count_lbl = f"{len(file_entries)}+" if truncated else str(len(file_entries))
    return f"Git 变更{branch_tag} [{count_lbl} 项]{extra}:\n" + "\n".join(f"  {item}" for item in shown)


def _load_valid_entries(bb_file: Path, *, expected_profile: str, now: float) -> list[dict[str, Any]]:
    if not bb_file.is_file():
        return []
    try:
        loaded = json.loads(bb_file.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(loaded, dict):
        return []
    saved_prof = str(loaded.get("profile_id") or "")
    if saved_prof and saved_prof != expected_profile:
        return []
    raw_list = loaded.get("entries")
    if not isinstance(raw_list, list):
        return []
    valid: list[dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        ts = _parse_valid_ts(item.get("ts"))
        if ts is None or (now - ts) > BLACKBOARD_TTL_SEC:
            continue
        norm_item = dict(item)
        norm_item["ts"] = ts
        valid.append(norm_item)
    return valid


def record_blackboard_turn(
    *,
    cwd: str | Path | None,
    profile_id: str = "local-default",
    session_id: str = "",
    run_id: str = "",
    leader: str = "",
    mode: str = "",
    brief: str = "",
    collaborators: list[dict[str, Any]],
    files: list[str] | tuple[str, ...] = (),
    dry_run: bool = False,
) -> bool:
    """Append one completed collaboration turn (full, unredacted content) to the workspace blackboard."""
    if dry_run or os.environ.get("DUAL_AI_WORKER") == "1":
        return False
    valid_collabs = [
        c
        for c in (collaborators or ())
        if isinstance(c, dict) and str(c.get("response") or "").strip()
    ]
    if not valid_collabs:
        return False

    ws_key, ws_path = compute_canonical_workspace_key(cwd)
    if not ws_key or ws_path is None:
        return False
    eff_prof = str(profile_id or "local-default").strip() or "local-default"
    bb_file, lock_file = _blackboard_paths(ws_key, profile_id=eff_prof)
    now = time.time()

    per_collab_cap = max(1200, DEFAULT_ENTRY_MAX_CHARS // max(1, len(valid_collabs)))
    collab_records = [
        {
            "alias": str(c.get("alias") or ""),
            "model": str(c.get("model") or ""),
            "stage": str(c.get("stage") or mode or ""),
            "rerouted_from": str(c.get("rerouted_from") or ""),
            "response": smart_preserve_context(str(c.get("response") or ""), max_chars=per_collab_cap),
        }
        for c in valid_collabs
    ]

    entry = {
        "ts": now,
        "run_id": str(run_id or ""),
        "session_id": str(session_id or ""),
        "leader": str(leader or ""),
        "mode": str(mode or ""),
        "brief": str(brief or "").strip()[:1000],
        "files": [str(f) for f in (files or ())][:25],
        "collaborators": collab_records,
    }

    try:
        with cross_process_lock(lock_file, timeout_sec=3.0):
            entries = _load_valid_entries(bb_file, expected_profile=eff_prof, now=now)
            if entry["run_id"]:
                entries = [
                    e
                    for e in entries
                    if not (
                        str(e.get("run_id") or "") == entry["run_id"]
                        and str(e.get("mode") or "") == entry["mode"]
                        and str(e.get("brief") or "") == entry["brief"]
                    )
                ]
            entries.append(entry)
            entries.sort(key=lambda e: float(e.get("ts") or 0.0))
            entries = entries[-BLACKBOARD_MAX_ENTRIES:]

            payload = {
                "schema_version": 1,
                "workspace": os.fsdecode(os.fsencode(str(ws_path))),
                "workspace_key": ws_key,
                "profile_id": eff_prof,
                "updated_at": now,
                "entries": entries,
            }
            bb_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = bb_file.with_name(f".{bb_file.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                tmp.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
                if os.name != "nt":
                    try:
                        os.chmod(tmp, 0o600)
                    except OSError:
                        pass
                tmp.replace(bb_file)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise
        return True
    except Exception:
        return False


def build_seamless_context_block(
    *,
    cwd: str | Path | None,
    profile_id: str = "local-default",
    session_id: str = "",
    include_prior_turns: bool = True,
    include_git_snapshot: bool = True,
    budget_chars: int = DEFAULT_BLACKBOARD_BUDGET_CHARS,
) -> str:
    """Build the unredacted `[SHARED SESSION BLACKBOARD & WORKSPACE STATE]` block for collaborating models."""
    if budget_chars <= 0:
        return ""
    ws_key, ws_path = compute_canonical_workspace_key(cwd)
    if not ws_key or ws_path is None:
        return ""

    eff_prof = str(profile_id or "local-default").strip() or "local-default"
    sections: list[str] = []
    used_chars = 0
    now = time.time()

    if include_git_snapshot:
        git_snap = collect_git_workspace_snapshot(ws_path)
        if git_snap:
            git_sec = f"【当前仓库实时状态】\n{git_snap}"
            if len(git_sec) <= budget_chars:
                sections.append(git_sec)
                used_chars += len(git_sec)
            elif budget_chars >= 200:
                clipped_git = smart_preserve_context(git_sec, max_chars=budget_chars)
                sections.append(clipped_git)
                used_chars += len(clipped_git)

    if include_prior_turns and (budget_chars - used_chars) >= 400:
        bb_file, _ = _blackboard_paths(ws_key, profile_id=eff_prof)
        fresh = _load_valid_entries(bb_file, expected_profile=eff_prof, now=now)
        if fresh:
            if session_id:
                same_sess = [e for e in fresh if str(e.get("session_id") or "") == session_id]
                other_sess = [e for e in fresh if str(e.get("session_id") or "") != session_id]
                ordered_newest_first = list(reversed(same_sess)) + list(reversed(other_sess))
            else:
                ordered_newest_first = list(reversed(fresh))

            header_lbl = "【同工作区前序模型协作黑板（按时间顺序，完整未脱敏，可直接在此基础上接力推进）】\n"
            rem_for_turns = budget_chars - used_chars - len(header_lbl) - 4
            selected_blocks: list[tuple[float, str]] = []
            for e in ordered_newest_first:
                if rem_for_turns <= 240:
                    break
                ts = float(e["ts"])
                age_min = max(0, int((now - ts) // 60))
                age_label = "刚刚" if age_min == 0 else f"{age_min}m 前"
                e_leader = str(e.get("leader") or "cli")
                e_mode = str(e.get("mode") or "consult")
                e_brief = str(e.get("brief") or "").strip()
                e_files = e.get("files") if isinstance(e.get("files"), list) else []
                file_tag = f" | 关联文件: {', '.join(str(x) for x in e_files)}" if e_files else ""

                c_lines: list[str] = []
                for c in e.get("collaborators") or ():
                    if not isinstance(c, dict):
                        continue
                    c_alias = str(c.get("alias") or "")
                    c_model = str(c.get("model") or "")
                    c_stage = str(c.get("stage") or "")
                    c_resp = str(c.get("response") or "").strip()
                    if not c_resp:
                        continue
                    reroute_note = f" [接力自 {c['rerouted_from']}]" if c.get("rerouted_from") else ""
                    c_lines.append(f"  ▶ {c_alias} ({c_model} · {c_stage}){reroute_note}:\n{c_resp}")
                if not c_lines:
                    continue

                turn_block = (
                    f"- [{age_label} · 入口:{e_leader} · 模式:{e_mode}{file_tag}]\n"
                    f"  任务: {e_brief}\n" + "\n".join(c_lines)
                )
                if len(turn_block) > rem_for_turns:
                    if rem_for_turns >= 600:
                        selected_blocks.append((ts, smart_preserve_context(turn_block, max_chars=rem_for_turns)))
                    break
                selected_blocks.append((ts, turn_block))
                rem_for_turns -= len(turn_block) + 2

            if selected_blocks:
                selected_blocks.sort(key=lambda pair: pair[0])
                sections.append(header_lbl + "\n\n".join(blk for _, blk in selected_blocks))

    return "\n\n".join(sections)


def inspect_workspace_blackboard(*, cwd: str | Path | None = None, profile_id: str = "local-default") -> dict[str, Any]:
    """Return current workspace blackboard entries and Git snapshot for CLI / diagnostic inspection."""
    eff_prof = str(profile_id or "local-default").strip() or "local-default"
    ws_key, ws_path = compute_canonical_workspace_key(cwd)
    if not ws_key or ws_path is None:
        return {
            "ok": True,
            "workspace": "",
            "workspace_key": "",
            "profile_id": eff_prof,
            "entry_count": 0,
            "entries": [],
            "git_snapshot": "",
        }
    bb_file, _ = _blackboard_paths(ws_key, profile_id=eff_prof)
    entries = _load_valid_entries(bb_file, expected_profile=eff_prof, now=time.time())
    return {
        "ok": True,
        "workspace": str(ws_path),
        "workspace_key": ws_key,
        "profile_id": eff_prof,
        "entry_count": len(entries),
        "entries": entries,
        "git_snapshot": collect_git_workspace_snapshot(ws_path),
    }


def clear_workspace_blackboard(*, cwd: str | Path | None = None, profile_id: str = "local-default") -> dict[str, Any]:
    """Clear the shared collaboration blackboard for the given workspace and profile."""
    eff_prof = str(profile_id or "local-default").strip() or "local-default"
    ws_key, ws_path = compute_canonical_workspace_key(cwd)
    if not ws_key or ws_path is None:
        return {
            "ok": False,
            "cleared": False,
            "workspace": "",
            "workspace_key": "",
            "profile_id": eff_prof,
            "error": "无效或受保护的工作区路径，已拒绝清理。",
        }
    bb_file, lock_file = _blackboard_paths(ws_key, profile_id=eff_prof)
    existed = False
    with cross_process_lock(lock_file, timeout_sec=3.0):
        if bb_file.is_file():
            existed = True
            bb_file.unlink(missing_ok=True)
    return {
        "ok": True,
        "cleared": existed,
        "workspace": str(ws_path),
        "workspace_key": ws_key,
        "profile_id": eff_prof,
    }
