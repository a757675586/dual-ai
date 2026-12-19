"""Zero-touch read-only Antigravity transcript watcher & idempotent history importer.

Reads documented Antigravity conversation transcripts at:
  ~/.gemini/antigravity/brain/<conversation-id>/.system_generated/logs/transcript.jsonl

Strict invariants:
- NEVER writes to ~/.gemini/antigravity/ or probes undocumented host services.
- Single-writer advisory OS lock (~/.dual-ai/antigravity_watcher.lock).
- Whitelist-only streaming parser: extracts ONLY numeric token counts, model slug,
  step_index, and created_at from `PLANNER_RESPONSE` entries; never stores prompts or replies.
- Antigravity logs `input_tokens` (uncached fresh input) separately from `cache_read_tokens`,
  so total prompt tokens = input_tokens + cache_read_tokens and cached = cache_read_tokens.
- Automatically skips internal `[DUAL_AI_WORKER]` transcripts by checking ONLY the first
  `USER_INPUT` entry's leading prefix (immune to user prompts merely quoting that string).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any

from dual_ai.config import cross_process_lock, get_dual_ai_home, load_config
from dual_ai.types import TokenUsage
from dual_ai.usage_store import (
    commit_watcher_batch,
    get_meta_value,
    get_reset_epoch_ts,
    get_usage_summary,
    list_watcher_cursor_keys,
    load_watcher_cursor,
    refresh_compact_sidecar,
    set_meta_value,
)


_MAX_LIVE_CHUNK_BYTES = 2 * 1024 * 1024
_MAX_IMPORT_CHUNK_BYTES = 4 * 1024 * 1024
_MAX_LINE_BYTES = 512 * 1024
_ACTIVE_FILE_WINDOW_SEC = 7200.0
_NEW_FILE_FROM_ZERO_SEC = 30.0

_EFFORT_SUFFIX_RE = re.compile(r"-(minimal|low|medium|high|xhigh|max|ultra)$", re.IGNORECASE)


def _get_antigravity_brain_dir(brain_dir: Path | None = None) -> Path:
    if brain_dir is not None:
        return brain_dir
    env_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir) / "brain"
    return Path.home() / ".gemini" / "antigravity" / "brain"


def _parse_iso_utc_ts(raw: Any) -> tuple[float | None, str]:
    s = str(raw or "").strip()
    if not s:
        return None, ""
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts = dt.timestamp()
        if ts <= 0.0:
            return None, ""
        return ts, datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    except Exception:
        return None, ""


def _classify_model_effort_tier(model: str) -> tuple[str, str]:
    mdl = str(model or "").strip()
    low = mdl.lower()
    effort = ""
    m = _EFFORT_SUFFIX_RE.search(mdl)
    if m:
        effort = m.group(1).lower()
    if effort in ("low", "minimal") or any(k in low for k in ("hydrogen", "flash", "mini", "haiku", "sonnet", "lite", "nano")):
        tier = "fast"
    else:
        tier = "flagship"
    return effort, tier


def _iter_transcript_files(brain_dir: Path) -> list[tuple[str, Path]]:
    """Return list of (conversation_id, transcript_path) under brain/*/logs/transcript.jsonl."""
    if not brain_dir.is_dir():
        return []
    out: list[tuple[str, Path]] = []
    try:
        for entry in brain_dir.iterdir():
            if not entry.is_dir():
                continue
            tp = entry / ".system_generated" / "logs" / "transcript.jsonl"
            if tp.is_file():
                out.append((entry.name, tp))
    except OSError:
        return []
    return out


def _is_dual_ai_worker_transcript(path: Path) -> bool | None:
    """Tri-state check: True if first USER_INPUT starts with [DUAL_AI_WORKER], False if not, None if not written yet.

    Returning None when no USER_INPUT exists yet prevents caching a premature False on brand-new worker files!
    """
    try:
        with path.open("rb") as fh:
            for _ in range(30):
                raw_line = fh.readline(_MAX_LINE_BYTES)
                if not raw_line or not raw_line.endswith(b"\n"):
                    break
                if b'"USER_INPUT"' not in raw_line:
                    continue
                try:
                    ev = json.loads(raw_line.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("type") == "USER_INPUT":
                    content = str(ev.get("content") or "").lstrip()
                    return content.startswith("[DUAL_AI_WORKER]")
    except OSError:
        return None
    return None


_OVERSIZED_INT_RE = {
    "step_index": re.compile(r'"step_index"\s*:\s*(\d+)'),
    "input_tokens": re.compile(r'"input_tokens"\s*:\s*(\d+)'),
    "cache_read_tokens": re.compile(r'"cache_read_tokens"\s*:\s*(\d+)'),
    "output_tokens": re.compile(r'"output_tokens"\s*:\s*(\d+)'),
    "thinking_tokens": re.compile(r'"(?:thinking_tokens|thought_tokens|reasoning_tokens)"\s*:\s*(\d+)'),
}
_OVERSIZED_STR_RE = {
    "created_at": re.compile(r'"created_at"\s*:\s*"([^"]{10,40})"'),
    "model": re.compile(r'"model"\s*:\s*"([^"]{2,120})"'),
}


def _extract_oversized_planner_fields(
    head_bytes: bytes,
    tail_bytes: bytes,
    mid_bytes: bytes = b"",
) -> dict[str, Any] | None:
    """Extract strictly whitelisted numeric/metadata fields from >512KiB PLANNER_RESPONSE lines."""
    sample = (head_bytes[:4096] + b"\n" + mid_bytes[:8192] + b"\n" + tail_bytes[-4096:]).decode(
        "utf-8", errors="replace"
    )
    if '"PLANNER_RESPONSE"' not in sample:
        return None
    out: dict[str, Any] = {"type": "PLANNER_RESPONSE"}
    for k, pat in _OVERSIZED_STR_RE.items():
        m = pat.search(sample)
        if m:
            out[k] = m.group(1)
    for k, pat in _OVERSIZED_INT_RE.items():
        m = pat.search(sample)
        if m:
            out[k] = int(m.group(1))
    if not out.get("created_at"):
        return None
    if not (out.get("input_tokens") or out.get("cache_read_tokens") or out.get("output_tokens")):
        return None
    return out


def _parse_bounded_transcript_chunk(
    path: Path,
    *,
    start_offset: int,
    max_bytes: int,
) -> tuple[list[dict[str, Any]], int, int, int]:
    """Read complete newline-terminated PLANNER_RESPONSE records with token telemetry."""
    st = path.stat()
    file_size = int(st.st_size)
    mtime_ns = int(st.st_mtime_ns)
    offset = int(start_offset)
    if offset > file_size or offset < 0:
        offset = 0
    if offset >= file_size:
        return [], offset, file_size, mtime_ns

    records: list[dict[str, Any]] = []
    bytes_read = 0
    new_offset = offset
    try:
        with path.open("rb") as fh:
            fh.seek(offset)
            while bytes_read < max_bytes:
                raw_line = fh.readline(_MAX_LINE_BYTES + 1)
                if not raw_line:
                    break
                if len(raw_line) > _MAX_LINE_BYTES and not raw_line.endswith(b"\n"):
                    head_slice = raw_line[:4096]
                    tail_slice = raw_line[-4096:]
                    mid_parts: list[bytes] = []
                    mid_len = 0
                    prev_overlap = raw_line[-512:]
                    if any(tok in raw_line for tok in (b'"input_tokens"', b'"output_tokens"', b'"cache_read_tokens"')):
                        for tok in (b'"input_tokens"', b'"output_tokens"', b'"cache_read_tokens"'):
                            idx = raw_line.find(tok)
                            if idx >= 0 and mid_len < 8192:
                                frag = raw_line[max(0, idx - 256) : idx + 512]
                                mid_parts.append(frag)
                                mid_len += len(frag)
                    rem = 0
                    found_nl = False
                    while rem < 16 * 1024 * 1024:
                        ch = fh.readline(_MAX_LINE_BYTES)
                        if not ch:
                            break
                        rem += len(ch)
                        scan_buf = prev_overlap + ch
                        if mid_len < 8192 and any(
                            tok in scan_buf for tok in (b'"input_tokens"', b'"output_tokens"', b'"cache_read_tokens"', b'"created_at"')
                        ):
                            for tok in (b'"input_tokens"', b'"output_tokens"', b'"cache_read_tokens"', b'"created_at"'):
                                idx = scan_buf.find(tok)
                                if idx >= 0 and mid_len < 8192:
                                    frag = scan_buf[max(0, idx - 256) : idx + 512]
                                    mid_parts.append(frag)
                                    mid_len += len(frag)
                        prev_overlap = scan_buf[-512:]
                        tail_slice = (tail_slice + ch)[-4096:]
                        if ch.endswith(b"\n"):
                            found_nl = True
                            break
                    if not found_nl:
                        break
                    new_offset = fh.tell()
                    bytes_read = new_offset - offset
                    mid_slice = b"\n".join(mid_parts)
                    if b'"PLANNER_RESPONSE"' in head_slice or b'"PLANNER_RESPONSE"' in tail_slice or b'"PLANNER_RESPONSE"' in mid_slice:
                        extracted = _extract_oversized_planner_fields(head_slice, tail_slice, mid_slice)
                        if extracted is not None:
                            records.append(extracted)
                    continue
                if not raw_line.endswith(b"\n"):
                    break
                new_offset = fh.tell()
                bytes_read = new_offset - offset
                if b'"PLANNER_RESPONSE"' not in raw_line:
                    continue
                if b'"input_tokens"' not in raw_line and b'"output_tokens"' not in raw_line and b'"cache_read_tokens"' not in raw_line:
                    continue
                try:
                    ev = json.loads(raw_line.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("type") == "PLANNER_RESPONSE":
                    records.append(ev)
    except OSError:
        return [], offset, file_size, mtime_ns
    return records, new_offset, file_size, mtime_ns


def _records_to_usage_events(conv_id: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract strictly whitelisted token usage events (zero text/prompt fields retained)."""
    out: list[dict[str, Any]] = []
    safe_cid = str(conv_id or "").strip()[:64]
    if not safe_cid:
        return out
    for ev in records:
        ts_raw = ev.get("created_at")
        ev_ts, local_day = _parse_iso_utc_ts(ts_raw)
        if ev_ts is None or not local_day:
            continue
        fresh_in = max(0, int(ev.get("input_tokens") or 0))
        cache_read = max(0, int(ev.get("cache_read_tokens") or 0))
        out_tok = max(0, int(ev.get("output_tokens") or 0))
        rea_tok = max(0, int(ev.get("thinking_tokens") or ev.get("thought_tokens") or ev.get("reasoning_tokens") or 0))
        total_in = fresh_in + cache_read
        if total_in <= 0 and out_tok <= 0:
            continue
        mdl = str(ev.get("model") or "antigravity-gemini").strip()[:120]
        eff, tier = _classify_model_effort_tier(mdl)
        step_idx = ev.get("step_index")
        ts_key = str(ts_raw or "").strip()[:32]
        dedup_key = f"{safe_cid}:step:{step_idx}:{ts_key}" if step_idx is not None else f"{safe_cid}:ts:{ts_key}:{total_in}:{out_tok}"
        out.append(
            {
                "source": "antigravity_session",
                "dedup_key": dedup_key,
                "day": local_day,
                "event_ts": ev_ts,
                "provider_id": "antigravity-local",
                "model": mdl,
                "effort": eff,
                "tier": tier,
                "usage": TokenUsage(
                    input_tokens=total_in,
                    output_tokens=out_tok,
                    reasoning_tokens=min(rea_tok, out_tok) if out_tok > 0 else rea_tok,
                    cached_tokens=cache_read,
                    total_tokens=total_in + out_tok,
                    estimated=False,
                    source="antigravity_session",
                ),
            }
        )
    return out


class AntigravityTranscriptWatcher:
    """Single-writer background watcher syncing real Antigravity Gemini/Claude tokens to usage_store."""

    def __init__(
        self,
        *,
        brain_dir: Path | None = None,
        db_path: Path | None = None,
    ) -> None:
        self._brain_dir = _get_antigravity_brain_dir(brain_dir)
        self._db_path = db_path
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker_skip_cache: dict[str, bool] = {}

    def poll_once(self) -> dict[str, int]:
        cfg = load_config()
        sync_cfg = cfg.get("sync") or {}
        if not bool(sync_cfg.get("antigravity_usage_sync", True)):
            return {"files": 0, "inserted": 0}
        lock_path = get_dual_ai_home() / "antigravity_watcher.lock"
        try:
            with cross_process_lock(lock_path, timeout_sec=0.05):
                return self._poll_unlocked()
        except TimeoutError:
            return {"files": 0, "inserted": 0}
        except Exception:
            return {"files": 0, "inserted": 0}

    def _poll_unlocked(self) -> dict[str, int]:
        now = time.time()
        all_files = _iter_transcript_files(self._brain_dir)
        recent: list[tuple[float, str, Path]] = []
        for cid, tp in all_files:
            try:
                st = tp.stat()
                if (now - st.st_mtime) <= _ACTIVE_FILE_WINDOW_SEC:
                    recent.append((st.st_mtime, cid, tp))
            except OSError:
                continue
        recent.sort(key=lambda x: x[0], reverse=True)
        targets = recent[:24]

        reset_epoch = get_reset_epoch_ts(db_path=self._db_path)
        total_inserted = 0

        for _mtime, cid, path in targets:
            try:
                st = path.stat()
            except OSError:
                continue
            if cid not in self._worker_skip_cache:
                verdict = _is_dual_ai_worker_transcript(path)
                if verdict is None:
                    # USER_INPUT not flushed yet; defer without caching premature False
                    continue
                if len(self._worker_skip_cache) > 512:
                    self._worker_skip_cache.clear()
                self._worker_skip_cache[cid] = verdict
            if self._worker_skip_cache[cid]:
                continue

            file_key = f"agy:{cid}"
            cursor = load_watcher_cursor(file_key, db_path=self._db_path)
            if cursor is None:
                start_off = 0 if (now - st.st_mtime) <= _NEW_FILE_FROM_ZERO_SEC and st.st_size < 4 * 1024 * 1024 else int(st.st_size)
                init_cursor = {
                    "file_key": file_key,
                    "session_id": cid,
                    "file_path": str(path),
                    "byte_offset": start_off,
                    "file_size": int(st.st_size),
                    "mtime_ns": int(st.st_mtime_ns),
                    "has_usage_records": True,
                    "last_in": 0,
                    "last_out": 0,
                    "last_reason": 0,
                    "last_cached": 0,
                    "reset_epoch_ts": reset_epoch,
                }
                if start_off >= int(st.st_size):
                    commit_watcher_batch(events=[], cursor=init_cursor, db_path=self._db_path, now_ts=now)
                    continue
                cursor = init_cursor

            if int(st.st_size) == int(cursor["byte_offset"]) and int(st.st_mtime_ns) == int(cursor["mtime_ns"]):
                continue

            offset = int(cursor["byte_offset"])
            if int(st.st_size) < offset:
                offset = 0

            records, new_offset, fsize, fmtime = _parse_bounded_transcript_chunk(
                path,
                start_offset=offset,
                max_bytes=_MAX_LIVE_CHUNK_BYTES,
            )
            if new_offset == offset and not records:
                continue

            tok_events = _records_to_usage_events(cid, records)
            updated_cursor = {
                **cursor,
                "file_key": file_key,
                "session_id": cid,
                "file_path": str(path),
                "byte_offset": new_offset,
                "file_size": fsize,
                "mtime_ns": fmtime,
                "has_usage_records": True,
                "reset_epoch_ts": max(reset_epoch, float(cursor.get("reset_epoch_ts") or 0.0)),
            }
            res = commit_watcher_batch(events=tok_events, cursor=updated_cursor, db_path=self._db_path, now_ts=now)
            total_inserted += int(res.get("inserted") or 0)

        return {"files": len(targets), "inserted": total_inserted}

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._loop, name="dual-ai-agy-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop_ev.is_set():
            res = self.poll_once()
            interval = 2.0 if res.get("inserted", 0) > 0 else 4.5
            self._stop_ev.wait(interval)


def import_antigravity_history(
    *,
    brain_dir: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Explicit one-click idempotent import of Antigravity transcript.jsonl real Gemini/Claude tokens."""
    bdir = _get_antigravity_brain_dir(brain_dir)
    files = sorted(_iter_transcript_files(bdir), key=lambda x: x[0])
    lock_path = get_dual_ai_home() / "antigravity_watcher.lock"

    files_scanned = 0
    files_skipped_worker = 0
    events_inserted = 0
    skipped_dup = 0
    skipped_reset = 0
    tokens_added = 0
    now = time.time()

    with cross_process_lock(lock_path, timeout_sec=5.0):
        reset_epoch = get_reset_epoch_ts(db_path=db_path)
        for cid, path in files:
            try:
                st = path.stat()
            except OSError:
                continue
            files_scanned += 1
            if _is_dual_ai_worker_transcript(path) is True:
                files_skipped_worker += 1
                continue
            file_key = f"agy:{cid}"
            existing_cursor = load_watcher_cursor(file_key, db_path=db_path)
            offset = 0
            file_size = int(st.st_size)
            last_fsize = file_size
            last_fmtime = int(st.st_mtime_ns)
            while offset < file_size:
                records, new_offset, fsize, fmtime = _parse_bounded_transcript_chunk(
                    path,
                    start_offset=offset,
                    max_bytes=_MAX_IMPORT_CHUNK_BYTES,
                )
                last_fsize = fsize
                last_fmtime = fmtime
                if new_offset <= offset:
                    break
                offset = new_offset
                tok_events = _records_to_usage_events(cid, records)
                if tok_events:
                    res = commit_watcher_batch(
                        events=tok_events,
                        cursor=None,
                        db_path=db_path,
                        now_ts=now,
                        refresh_sidecar=False,
                    )
                    events_inserted += int(res.get("inserted") or 0)
                    skipped_dup += int(res.get("skipped_dup") or 0)
                    skipped_reset += int(res.get("skipped_reset") or 0)
                    tokens_added += int(res.get("tokens_added") or 0)
            prev_off = int(existing_cursor["byte_offset"]) if existing_cursor else 0
            final_cursor = {
                "file_key": file_key,
                "session_id": cid,
                "file_path": str(path),
                "byte_offset": max(prev_off, offset),
                "file_size": last_fsize,
                "mtime_ns": last_fmtime,
                "has_usage_records": True,
                "last_in": 0,
                "last_out": 0,
                "last_reason": 0,
                "last_cached": 0,
                "reset_epoch_ts": reset_epoch,
            }
            commit_watcher_batch(
                events=[],
                cursor=final_cursor,
                db_path=db_path,
                now_ts=now,
                refresh_sidecar=False,
            )
        set_meta_value("antigravity_history_imported_ts", str(now), db_path=db_path)
    if events_inserted > 0:
        refresh_compact_sidecar(db_path=db_path, now_ts=now)

    return {
        "ok": True,
        "files_scanned": files_scanned,
        "files_skipped_worker": files_skipped_worker,
        "events_inserted": events_inserted,
        "skipped_dup": skipped_dup,
        "skipped_reset": skipped_reset,
        "tokens_added": tokens_added,
    }


def get_antigravity_usage_status(
    *,
    brain_dir: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    bdir = _get_antigravity_brain_dir(brain_dir)
    cfg = load_config()
    sync_cfg = cfg.get("sync") or {}
    files = _iter_transcript_files(bdir)
    usage = get_usage_summary(db_path=db_path, source_filter="antigravity")
    agy_tokens = int((usage.get("source_totals") or {}).get("antigravity") or 0)
    reset_epoch = get_reset_epoch_ts(db_path=db_path)
    try:
        imported_ts = float(get_meta_value("antigravity_history_imported_ts", db_path=db_path, default="0") or 0.0)
    except ValueError:
        imported_ts = 0.0
    known_keys = list_watcher_cursor_keys("agy:", db_path=db_path)
    unimported_count = 0
    for cid, tp in files:
        if f"agy:{cid}" in known_keys:
            continue
        if reset_epoch > 0.0:
            try:
                if tp.stat().st_mtime <= reset_epoch:
                    continue
            except OSError:
                continue
        unimported_count += 1
    history_dismissed = bool(sync_cfg.get("antigravity_history_dismissed", False))
    # Available whenever unindexed historical files exist (independent of whether live watcher already recorded 1 today turn!)
    unimported_avail = (
        unimported_count > 0
        and imported_ts <= 0.0
        and not history_dismissed
    )
    return {
        "brain_dir_exists": bdir.is_dir(),
        "transcript_files_count": len(files),
        "unimported_files_count": unimported_count,
        "antigravity_tokens_recorded": agy_tokens,
        "usage_sync_enabled": bool(sync_cfg.get("antigravity_usage_sync", True)),
        "history_dismissed": history_dismissed,
        "unimported_history_available": unimported_avail,
    }
