"""SQLite WAL cross-process token usage ledger for Dual AI Swarm (zero external deps)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any

from dual_ai.config import cross_process_lock, get_usage_db_path
from dual_ai.types import TokenUsage


SCHEMA_VERSION = 3
RETENTION_DAYS = 375
HEATMAP_WEEKS = 53
_ARCHIVED_KEYS = (
    "archived_requests",
    "archived_input_tokens",
    "archived_output_tokens",
    "archived_reasoning_tokens",
    "archived_cached_tokens",
    "archived_estimated_requests",
)
_STRICT_EFFORT_SUFFIX_RE = re.compile(r"-(minimal|low|medium|high|xhigh|max)$", re.IGNORECASE)


def _today_str(now_ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(now_ts if now_ts is not None else time.time())
    return dt.strftime("%Y-%m-%d")


def _normalize_source_filter(source_filter: str | None) -> str:
    val = str(source_filter or "all").strip().lower()
    if val in ("dual", "codex", "antigravity", "all"):
        return val
    return "all"


def _source_where_clause(source_filter: str) -> tuple[str, tuple[Any, ...]]:
    sf = _normalize_source_filter(source_filter)
    if sf == "codex":
        return "source = ?", ("codex_session",)
    if sf == "antigravity":
        return "source = ?", ("antigravity_session",)
    if sf == "dual":
        return "source NOT IN (?, ?)", ("codex_session", "antigravity_session")
    return "1=1", ()


_SCHEMA_LOCK = threading.Lock()
_SCHEMA_INITIALIZED: set[str] = set()


def _connect(db_path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    key = str(db_path.resolve())
    file_exists = db_path.is_file()
    need_init = not file_exists
    if not need_init:
        with _SCHEMA_LOCK:
            need_init = key not in _SCHEMA_INITIALIZED

    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=5000;")
    if not need_init:
        if read_only:
            return conn
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    with _SCHEMA_LOCK:
        if not db_path.is_file() or key not in _SCHEMA_INITIALIZED:
            if not file_exists:
                conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_usage (
                    day TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    model TEXT NOT NULL,
                    source TEXT NOT NULL,
                    requests INTEGER NOT NULL DEFAULT 0,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    estimated_requests INTEGER NOT NULL DEFAULT 0,
                    updated_ts REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (day, provider_id, model, source)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_daily_usage_day ON daily_usage(day)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS effort_usage (
                    day TEXT NOT NULL,
                    effort TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    requests INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (day, effort, tier)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_effort_usage_day ON effort_usage(day)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS source_effort_usage (
                    day TEXT NOT NULL,
                    source TEXT NOT NULL,
                    effort TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    requests INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (day, source, effort, tier)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_source_effort_day ON source_effort_usage(day)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ingested_events (
                    source TEXT NOT NULL,
                    dedup_key TEXT NOT NULL,
                    day TEXT NOT NULL,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    ts REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (source, dedup_key)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ingested_events_day ON ingested_events(day)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS watcher_cursors (
                    file_key TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL DEFAULT '',
                    file_path TEXT NOT NULL DEFAULT '',
                    byte_offset INTEGER NOT NULL DEFAULT 0,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    mtime_ns INTEGER NOT NULL DEFAULT 0,
                    has_usage_records INTEGER NOT NULL DEFAULT 0,
                    last_in INTEGER NOT NULL DEFAULT 0,
                    last_out INTEGER NOT NULL DEFAULT 0,
                    last_reason INTEGER NOT NULL DEFAULT 0,
                    last_cached INTEGER NOT NULL DEFAULT 0,
                    reset_epoch_ts REAL NOT NULL DEFAULT 0,
                    updated_ts REAL NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            _SCHEMA_INITIALIZED.add(key)
    return conn


def _compact_sidecar_path(db_path: Path) -> Path:
    return db_path.parent / "usage_compact.json"


def _refresh_compact_sidecar(db_path: Path, now_ts: float) -> None:
    """Serialize usage_compact.json updates under a sentinel lock, always re-reading committed SQLite state."""
    sidecar = _compact_sidecar_path(db_path)
    lock_path = db_path.parent / "usage_compact.lock"
    tmp: Path | None = None
    try:
        with cross_process_lock(lock_path, timeout_sec=1.5):
            counters = get_compact_usage_counters(db_path=db_path, now_ts=now_ts)
            counters["day"] = _today_str(now_ts)
            tmp = sidecar.with_name(f".{sidecar.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(counters, ensure_ascii=False) + "\n", encoding="utf-8")
            replaced = False
            for attempt in range(8):
                try:
                    tmp.replace(sidecar)
                    replaced = True
                    break
                except PermissionError:
                    time.sleep(0.01 * (attempt + 1))
            if not replaced and tmp.exists():
                tmp.unlink(missing_ok=True)
    except Exception:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def refresh_compact_sidecar(*, db_path: Path | None = None, now_ts: float | None = None) -> None:
    path = db_path or get_usage_db_path()
    _refresh_compact_sidecar(path, now_ts if now_ts is not None else time.time())


def get_meta_value(key: str, *, db_path: Path | None = None, default: str = "") -> str:
    path = db_path or get_usage_db_path()
    if not path.is_file():
        return default
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path, read_only=True)
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (str(key),)).fetchone()
        return str(row[0]) if row else default
    except Exception:
        return default
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def set_meta_value(key: str, value: str, *, db_path: Path | None = None) -> None:
    path = db_path or get_usage_db_path()
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (str(key), str(value)))
        conn.execute("COMMIT")
    except Exception:
        if conn is not None:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def list_watcher_cursor_keys(prefix: str = "", *, db_path: Path | None = None) -> set[str]:
    path = db_path or get_usage_db_path()
    if not path.is_file():
        return set()
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path, read_only=True)
        if prefix:
            rows = conn.execute("SELECT file_key FROM watcher_cursors WHERE file_key LIKE ?", (f"{prefix}%",)).fetchall()
        else:
            rows = conn.execute("SELECT file_key FROM watcher_cursors").fetchall()
        return {str(r[0]) for r in rows if r and r[0]}
    except Exception:
        return set()
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _prune_old_rows_in_tx(conn: sqlite3.Connection, cutoff_day: str) -> None:
    row = conn.execute(
        """
        SELECT
            COALESCE(SUM(requests), 0),
            COALESCE(SUM(input_tokens), 0),
            COALESCE(SUM(output_tokens), 0),
            COALESCE(SUM(reasoning_tokens), 0),
            COALESCE(SUM(cached_tokens), 0),
            COALESCE(SUM(estimated_requests), 0)
        FROM daily_usage
        WHERE day < ?
        """,
        (cutoff_day,),
    ).fetchone()
    if row and int(row[0] or 0) > 0:
        for key, delta in zip(_ARCHIVED_KEYS, row):
            cur_row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            prev = int(cur_row[0]) if cur_row and str(cur_row[0]).isdigit() else 0
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                (key, str(prev + int(delta or 0))),
            )
    conn.execute("DELETE FROM daily_usage WHERE day < ?", (cutoff_day,))
    conn.execute("DELETE FROM effort_usage WHERE day < ?", (cutoff_day,))
    conn.execute("DELETE FROM source_effort_usage WHERE day < ?", (cutoff_day,))
    conn.execute("DELETE FROM ingested_events WHERE day < ?", (cutoff_day,))


def _insert_usage_row_in_tx(
    conn: sqlite3.Connection,
    *,
    day: str,
    provider_id: str,
    model: str,
    source: str,
    inp_val: int,
    out_val: int,
    reasoning_val: int,
    cached_val: int,
    est_inc: int,
    eff_clean: str,
    tier_clean: str,
    ts: float,
) -> None:
    row_total = inp_val + out_val
    conn.execute(
        """
        INSERT INTO daily_usage (
            day, provider_id, model, source,
            requests, input_tokens, output_tokens, reasoning_tokens, cached_tokens,
            estimated_requests, updated_ts
        ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(day, provider_id, model, source) DO UPDATE SET
            requests = requests + 1,
            input_tokens = input_tokens + excluded.input_tokens,
            output_tokens = output_tokens + excluded.output_tokens,
            reasoning_tokens = reasoning_tokens + excluded.reasoning_tokens,
            cached_tokens = cached_tokens + excluded.cached_tokens,
            estimated_requests = estimated_requests + excluded.estimated_requests,
            updated_ts = excluded.updated_ts
        """,
        (day, provider_id, model, source, inp_val, out_val, reasoning_val, cached_val, est_inc, ts),
    )
    if eff_clean or tier_clean:
        eff_final = eff_clean or "default"
        tier_final = tier_clean or "general"
        conn.execute(
            """
            INSERT INTO effort_usage (day, effort, tier, requests, total_tokens)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(day, effort, tier) DO UPDATE SET
                requests = requests + 1,
                total_tokens = total_tokens + excluded.total_tokens
            """,
            (day, eff_final, tier_final, row_total),
        )
        conn.execute(
            """
            INSERT INTO source_effort_usage (day, source, effort, tier, requests, total_tokens)
            VALUES (?, ?, ?, ?, 1, ?)
            ON CONFLICT(day, source, effort, tier) DO UPDATE SET
                requests = requests + 1,
                total_tokens = total_tokens + excluded.total_tokens
            """,
            (day, source, eff_final, tier_final, row_total),
        )


def record_usage(
    *,
    provider_id: str,
    model: str,
    usage: TokenUsage | dict[str, Any] | None,
    source: str = "gateway",
    effort: str = "",
    tier: str = "",
    db_path: Path | None = None,
    now_ts: float | None = None,
    event_ts: float | None = None,
) -> bool:
    """Best-effort atomic increment into ~/.dual-ai/usage_stats.sqlite3. Never raises into data plane."""
    u = usage if isinstance(usage, TokenUsage) else TokenUsage.from_dict(usage if isinstance(usage, dict) else None)
    if u is None or u.is_empty():
        return False
    ts = now_ts if now_ts is not None else time.time()
    day = _today_str(ts)
    pid = str(provider_id or "unknown").strip()[:80]
    mdl = str(model or "unknown").strip()[:160]
    src = str(source or "gateway").strip()[:40]
    eff_clean = str(effort or "").strip().lower()[:24]
    tier_clean = str(tier or "").strip().lower()[:24]
    inp_val = int(u.input_tokens)
    out_val = int(u.output_tokens)
    est_flag = bool(u.estimated)
    if inp_val == 0 and out_val == 0 and int(u.total_tokens) > 0:
        out_val = int(u.total_tokens)
        est_flag = True
    est_inc = 1 if est_flag else 0

    path = db_path or get_usage_db_path()
    deadline = time.monotonic() + 5.0
    attempt = 0
    while True:
        conn: sqlite3.Connection | None = None
        try:
            conn = _connect(path)
            conn.execute("BEGIN IMMEDIATE")
            if event_ts is not None:
                reset_row = conn.execute("SELECT value FROM meta WHERE key = 'reset_epoch_ts'").fetchone()
                if reset_row:
                    try:
                        if float(reset_row[0]) > float(event_ts):
                            conn.execute("ROLLBACK")
                            return False
                    except (TypeError, ValueError):
                        pass
            _insert_usage_row_in_tx(
                conn,
                day=day,
                provider_id=pid,
                model=mdl,
                source=src,
                inp_val=inp_val,
                out_val=out_val,
                reasoning_val=int(u.reasoning_tokens),
                cached_val=int(u.cached_tokens),
                est_inc=est_inc,
                eff_clean=eff_clean,
                tier_clean=tier_clean,
                ts=ts,
            )
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('updated_ts', ?)", (str(ts),))
            # Prune at most once per calendar day inside the write transaction
            pruned_row = conn.execute("SELECT value FROM meta WHERE key = 'last_pruned_day'").fetchone()
            if not pruned_row or str(pruned_row[0]) != day:
                cutoff = (datetime.fromtimestamp(ts) - timedelta(days=RETENTION_DAYS)).strftime("%Y-%m-%d")
                _prune_old_rows_in_tx(conn, cutoff)
                conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('last_pruned_day', ?)", (day,))
            conn.execute("COMMIT")
            conn.close()
            conn = None
            _refresh_compact_sidecar(path, ts)
            return True
        except sqlite3.OperationalError as exc:
            if conn is not None:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and time.monotonic() < deadline and attempt < 6:
                attempt += 1
                time.sleep(0.02 * (2 ** min(attempt, 4)))
                continue
            return False
        except Exception:
            if conn is not None:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def load_watcher_cursor(file_key: str, *, db_path: Path | None = None) -> dict[str, Any] | None:
    """Read a persisted watcher cursor + current reset_epoch_ts."""
    path = db_path or get_usage_db_path()
    if not path.is_file():
        return None
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        row = conn.execute(
            """
            SELECT file_key, session_id, file_path, byte_offset, file_size, mtime_ns,
                   has_usage_records, last_in, last_out, last_reason, last_cached,
                   reset_epoch_ts, updated_ts
            FROM watcher_cursors
            WHERE file_key = ?
            """,
            (str(file_key),),
        ).fetchone()
        if not row:
            return None
        return {
            "file_key": str(row[0]),
            "session_id": str(row[1]),
            "file_path": str(row[2]),
            "byte_offset": int(row[3] or 0),
            "file_size": int(row[4] or 0),
            "mtime_ns": int(row[5] or 0),
            "has_usage_records": bool(row[6]),
            "last_in": int(row[7] or 0),
            "last_out": int(row[8] or 0),
            "last_reason": int(row[9] or 0),
            "last_cached": int(row[10] or 0),
            "reset_epoch_ts": float(row[11] or 0.0),
            "updated_ts": float(row[12] or 0.0),
        }
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def get_reset_epoch_ts(*, db_path: Path | None = None) -> float:
    path = db_path or get_usage_db_path()
    if not path.is_file():
        return 0.0
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        row = conn.execute("SELECT value FROM meta WHERE key = 'reset_epoch_ts'").fetchone()
        return float(row[0]) if row else 0.0
    except Exception:
        return 0.0
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def commit_watcher_batch(
    *,
    events: list[dict[str, Any]],
    cursor: dict[str, Any] | None = None,
    db_path: Path | None = None,
    now_ts: float | None = None,
    refresh_sidecar: bool = True,
    expected_reset_epoch: float | None = None,
) -> dict[str, int]:
    """Atomically commit deduplicated watcher token events + byte-offset cursor in one SQLite transaction.

    Guarantees:
    - Idempotent deduplication via `ingested_events(source, dedup_key)` PRIMARY KEY.
    - Same-transaction `reset_epoch_ts` guard (rejects events without valid `event_ts` or older than reset).
    - Same-transaction cursor/baseline update so crash recovery never double-counts or loses offsets.
    """
    ts = now_ts if now_ts is not None else time.time()
    today_day = _today_str(ts)
    path = db_path or get_usage_db_path()

    deadline = time.monotonic() + 5.0
    attempt = 0
    while True:
        inserted = 0
        skipped_dup = 0
        skipped_reset = 0
        tokens_added = 0
        conn: sqlite3.Connection | None = None
        try:
            conn = _connect(path)
            conn.execute("BEGIN IMMEDIATE")
            reset_row = conn.execute("SELECT value FROM meta WHERE key = 'reset_epoch_ts'").fetchone()
            reset_epoch = 0.0
            if reset_row:
                try:
                    reset_epoch = float(reset_row[0])
                except (TypeError, ValueError):
                    reset_epoch = 0.0

            cutoff_day = (datetime.fromtimestamp(ts) - timedelta(days=RETENTION_DAYS)).strftime("%Y-%m-%d")

            if expected_reset_epoch is not None and reset_epoch > float(expected_reset_epoch) + 1e-6:
                # A concurrent reset_usage() occurred between watcher read and commit:
                # abort committing stale pre-reset deltas so the next poll recomputes cleanly.
                conn.rollback()
                return {
                    "inserted": 0,
                    "skipped_dup": 0,
                    "skipped_reset": len(events),
                    "tokens_added": 0,
                    "reset_race": 1,
                }

            for ev in events:
                ev_ts_raw = ev.get("event_ts")
                try:
                    ev_ts = float(ev_ts_raw)
                except (TypeError, ValueError):
                    skipped_reset += 1
                    continue
                if ev_ts <= 0.0:
                    skipped_reset += 1
                    continue
                if reset_epoch > 0.0 and reset_epoch > ev_ts:
                    skipped_reset += 1
                    continue

                day = str(ev.get("day") or "").strip()
                if len(day) != 10:
                    day = _today_str(ev_ts)
                if day < cutoff_day:
                    skipped_reset += 1
                    continue

                src = str(ev.get("source") or "codex_session").strip()[:40]
                dedup_key = str(ev.get("dedup_key") or "").strip()[:180]
                if not dedup_key:
                    skipped_dup += 1
                    continue

                u_raw = ev.get("usage")
                u = u_raw if isinstance(u_raw, TokenUsage) else TokenUsage.from_dict(u_raw if isinstance(u_raw, dict) else None)
                if u is None or u.is_empty():
                    continue
                inp_val = max(0, int(u.input_tokens))
                out_val = max(0, int(u.output_tokens))
                if inp_val == 0 and out_val == 0 and int(u.total_tokens) > 0:
                    out_val = int(u.total_tokens)
                row_total = inp_val + out_val
                if row_total <= 0:
                    continue

                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO ingested_events (source, dedup_key, day, total_tokens, ts)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (src, dedup_key, day, row_total, ev_ts),
                )
                if cur.rowcount == 0:
                    skipped_dup += 1
                    continue

                pid = str(ev.get("provider_id") or "codex-local").strip()[:80]
                mdl = str(ev.get("model") or "codex").strip()[:160]
                eff_clean = str(ev.get("effort") or "").strip().lower()[:24]
                tier_clean = str(ev.get("tier") or "").strip().lower()[:24]
                _insert_usage_row_in_tx(
                    conn,
                    day=day,
                    provider_id=pid,
                    model=mdl,
                    source=src,
                    inp_val=inp_val,
                    out_val=out_val,
                    reasoning_val=max(0, int(u.reasoning_tokens)),
                    cached_val=max(0, int(u.cached_tokens)),
                    est_inc=1 if bool(u.estimated) else 0,
                    eff_clean=eff_clean,
                    tier_clean=tier_clean,
                    ts=ts,
                )
                inserted += 1
                tokens_added += row_total

            if cursor is not None and cursor.get("file_key"):
                conn.execute(
                    """
                    INSERT INTO watcher_cursors (
                        file_key, session_id, file_path, byte_offset, file_size, mtime_ns,
                        has_usage_records, last_in, last_out, last_reason, last_cached,
                        reset_epoch_ts, updated_ts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(file_key) DO UPDATE SET
                        session_id = excluded.session_id,
                        file_path = excluded.file_path,
                        byte_offset = excluded.byte_offset,
                        file_size = excluded.file_size,
                        mtime_ns = excluded.mtime_ns,
                        has_usage_records = excluded.has_usage_records,
                        last_in = excluded.last_in,
                        last_out = excluded.last_out,
                        last_reason = excluded.last_reason,
                        last_cached = excluded.last_cached,
                        reset_epoch_ts = excluded.reset_epoch_ts,
                        updated_ts = excluded.updated_ts
                    """,
                    (
                        str(cursor["file_key"])[:160],
                        str(cursor.get("session_id") or "")[:120],
                        str(cursor.get("file_path") or "")[:260],
                        int(cursor.get("byte_offset") or 0),
                        int(cursor.get("file_size") or 0),
                        int(cursor.get("mtime_ns") or 0),
                        1 if cursor.get("has_usage_records") else 0,
                        max(0, int(cursor.get("last_in") or 0)),
                        max(0, int(cursor.get("last_out") or 0)),
                        max(0, int(cursor.get("last_reason") or 0)),
                        max(0, int(cursor.get("last_cached") or 0)),
                        max(reset_epoch, float(cursor.get("reset_epoch_ts") or 0.0)),
                        ts,
                    ),
                )

            if inserted > 0:
                conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('updated_ts', ?)", (str(ts),))
                pruned_row = conn.execute("SELECT value FROM meta WHERE key = 'last_pruned_day'").fetchone()
                if not pruned_row or str(pruned_row[0]) != today_day:
                    _prune_old_rows_in_tx(conn, cutoff_day)
                    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('last_pruned_day', ?)", (today_day,))
            conn.execute("COMMIT")
            conn.close()
            conn = None
            if inserted > 0 and refresh_sidecar:
                _refresh_compact_sidecar(path, ts)
            return {
                "inserted": inserted,
                "skipped_dup": skipped_dup,
                "skipped_reset": skipped_reset,
                "tokens_added": tokens_added,
            }
        except sqlite3.OperationalError as exc:
            if conn is not None:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and time.monotonic() < deadline and attempt < 6:
                attempt += 1
                time.sleep(0.02 * (2 ** min(attempt, 4)))
                continue
            return {"inserted": 0, "skipped_dup": skipped_dup, "skipped_reset": skipped_reset, "tokens_added": 0}
        except Exception:
            if conn is not None:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
            return {"inserted": 0, "skipped_dup": skipped_dup, "skipped_reset": skipped_reset, "tokens_added": 0}
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def _aggregate_bucket(rows: list[tuple[Any, ...]], *, archived: dict[str, int] | None = None) -> dict[str, Any]:
    req = int((archived or {}).get("archived_requests", 0))
    inp = int((archived or {}).get("archived_input_tokens", 0))
    out = int((archived or {}).get("archived_output_tokens", 0))
    rea = int((archived or {}).get("archived_reasoning_tokens", 0))
    cac = int((archived or {}).get("archived_cached_tokens", 0))
    est = int((archived or {}).get("archived_estimated_requests", 0))

    by_model_map: dict[tuple[str, str], dict[str, Any]] = {}
    by_provider_map: dict[str, dict[str, Any]] = {}

    for provider_id, model, r, i_tok, o_tok, re_tok, ca_tok, e_req in rows:
        r, i_tok, o_tok, re_tok, ca_tok, e_req = (
            int(r or 0),
            int(i_tok or 0),
            int(o_tok or 0),
            int(re_tok or 0),
            int(ca_tok or 0),
            int(e_req or 0),
        )
        req += r
        inp += i_tok
        out += o_tok
        rea += re_tok
        cac += ca_tok
        est += e_req

        mk = (str(provider_id), str(model))
        mentry = by_model_map.setdefault(
            mk,
            {
                "provider_id": str(provider_id),
                "model": str(model),
                "requests": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "reasoning_tokens": 0,
                "cached_tokens": 0,
                "total_tokens": 0,
                "estimated_requests": 0,
            },
        )
        mentry["requests"] += r
        mentry["input_tokens"] += i_tok
        mentry["output_tokens"] += o_tok
        mentry["reasoning_tokens"] += re_tok
        mentry["cached_tokens"] += ca_tok
        mentry["total_tokens"] += i_tok + o_tok
        mentry["estimated_requests"] += e_req

        pentry = by_provider_map.setdefault(
            str(provider_id),
            {
                "provider_id": str(provider_id),
                "requests": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "reasoning_tokens": 0,
                "cached_tokens": 0,
                "total_tokens": 0,
                "estimated_requests": 0,
            },
        )
        pentry["requests"] += r
        pentry["input_tokens"] += i_tok
        pentry["output_tokens"] += o_tok
        pentry["reasoning_tokens"] += re_tok
        pentry["cached_tokens"] += ca_tok
        pentry["total_tokens"] += i_tok + o_tok
        pentry["estimated_requests"] += e_req

    total = inp + out
    cache_hit_pct = round((cac / inp) * 100.0, 1) if inp > 0 else 0.0
    cache_hit_pct = max(0.0, min(100.0, cache_hit_pct))

    by_model = sorted(by_model_map.values(), key=lambda x: (-x["total_tokens"], -x["requests"], x["model"]))[:24]
    by_provider = sorted(by_provider_map.values(), key=lambda x: (-x["total_tokens"], -x["requests"], x["provider_id"]))[:16]

    return {
        "requests": req,
        "input_tokens": inp,
        "output_tokens": out,
        "reasoning_tokens": rea,
        "cached_tokens": cac,
        "total_tokens": total,
        "cache_hit_pct": cache_hit_pct,
        "estimated_requests": est,
        "by_model": by_model,
        "by_provider": by_provider,
    }


def _infer_effort_readonly(by_model: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Strictly read-only display fallback for legacy v1 rows lacking effort_usage telemetry.

    Only matches explicit terminal suffixes `-(minimal|low|medium|high|xhigh|max)$`.
    Never writes back to SQLite and never matches `-mini`, `-lite`, or mid-string words.
    """
    counts: dict[str, int] = {}
    for item in by_model:
        mdl = str(item.get("model") or "").strip()
        reqs = int(item.get("requests") or 0)
        if not mdl or reqs <= 0:
            continue
        m = _STRICT_EFFORT_SUFFIX_RE.search(mdl)
        if not m:
            continue
        eff = m.group(1).lower()
        counts[eff] = counts.get(eff, 0) + reqs
    if not counts:
        return None
    top_eff, top_cnt = max(counts.items(), key=lambda kv: kv[1])
    total = sum(counts.values())
    return {
        "effort": top_eff,
        "count": top_cnt,
        "pct": round((top_cnt / max(1, total)) * 100),
        "inferred": True,
    }


def _compute_heatmap_bounds(today_dt: date, year: int | None) -> tuple[date, date, int]:
    """Compute Monday..Sunday heatmap grid bounds for rolling 53 weeks or exact calendar year (52..54 weeks)."""
    if year is not None and 2000 <= int(year) <= 2100:
        y = int(year)
        jan1 = date(y, 1, 1)
        dec31 = date(y, 12, 31)
        start_monday = jan1 - timedelta(days=jan1.weekday())
        end_sunday = dec31 + timedelta(days=(6 - dec31.weekday()))
        weeks = ((end_sunday - start_monday).days + 1) // 7
        return start_monday, end_sunday, weeks
    end_sunday = today_dt + timedelta(days=(6 - today_dt.weekday()))
    start_monday = end_sunday - timedelta(days=HEATMAP_WEEKS * 7 - 1)
    return start_monday, end_sunday, HEATMAP_WEEKS


def _build_activity_insights(
    all_day_rows: list[tuple[Any, ...]],
    effort_rows: list[tuple[Any, ...]],
    all_bucket: dict[str, Any],
    *,
    ts: float,
    year: int | None = None,
    day_source_map: dict[str, dict[str, int]] | None = None,
) -> dict[str, Any]:
    """Compute Codex-Desktop-style full-year activity heatmap (rolling 53w or calendar year), streaks, and insights."""
    today_dt = datetime.fromtimestamp(ts).date()
    today_str = today_dt.strftime("%Y-%m-%d")

    day_map: dict[str, dict[str, Any]] = {}
    for d, r, i_t, o_t, re_t, ca_t in all_day_rows:
        ds = str(d)
        tot = int(i_t or 0) + int(o_t or 0)
        req = int(r or 0)
        day_map[ds] = {
            "day": ds,
            "requests": req,
            "input_tokens": int(i_t or 0),
            "output_tokens": int(o_t or 0),
            "reasoning_tokens": int(re_t or 0),
            "cached_tokens": int(ca_t or 0),
            "total_tokens": tot,
        }

    # Peak single-day tokens & streaks across all retained days (filtered by year if calendar year selected)
    year_prefix = f"{int(year)}-" if (year is not None and 2000 <= int(year) <= 2100) else ""
    peak_day = {"day": "", "tokens": 0, "requests": 0}
    active_dates: list[date] = []
    for ds, item in day_map.items():
        if year_prefix and not ds.startswith(year_prefix):
            continue
        if item["total_tokens"] > peak_day["tokens"]:
            peak_day = {"day": ds, "tokens": item["total_tokens"], "requests": item["requests"]}
        if item["requests"] > 0 or item["total_tokens"] > 0:
            try:
                active_dates.append(datetime.strptime(ds, "%Y-%m-%d").date())
            except ValueError:
                pass

    active_dates.sort()
    longest_streak = 0
    cur_run = 0
    prev_d = None
    for d in active_dates:
        if prev_d is not None and (d - prev_d).days == 1:
            cur_run += 1
        else:
            cur_run = 1
        if cur_run > longest_streak:
            longest_streak = cur_run
        prev_d = d

    active_set = set(active_dates)
    current_streak = 0
    probe_d = today_dt if (not year_prefix or today_str.startswith(year_prefix)) else date(int(year or today_dt.year), 12, 31)
    if probe_d not in active_set and (probe_d - timedelta(days=1)) in active_set:
        probe_d = probe_d - timedelta(days=1)
    while probe_d in active_set:
        current_streak += 1
        probe_d = probe_d - timedelta(days=1)

    start_monday, end_sunday, weeks_count = _compute_heatmap_bounds(today_dt, year)
    start_str = start_monday.strftime("%Y-%m-%d")
    end_str = end_sunday.strftime("%Y-%m-%d")

    positive_vals = sorted(
        item["total_tokens"]
        for ds, item in day_map.items()
        if item["total_tokens"] > 0
        and start_str <= ds <= end_str
        and (not year_prefix or ds.startswith(year_prefix))
    )
    if positive_vals:
        def _q(frac: float) -> int:
            idx = min(len(positive_vals) - 1, max(0, int(len(positive_vals) * frac)))
            return positive_vals[idx]
        t1, t2, t3 = _q(0.25), _q(0.55), _q(0.82)
    else:
        t1 = t2 = t3 = 0

    def _level(val: int) -> int:
        if val <= 0:
            return 0
        if len(positive_vals) <= 1 or val >= t3:
            return 4
        if val >= t2:
            return 3
        if val >= t1:
            return 2
        return 1

    src_by_day = day_source_map or {}
    heatmap_days: list[dict[str, Any]] = []
    cur_d = start_monday
    while cur_d <= end_sunday:
        ds = cur_d.strftime("%Y-%m-%d")
        out_of_year = bool(year_prefix and not ds.startswith(year_prefix))
        is_future = cur_d > today_dt
        rec = day_map.get(ds)
        tok = 0 if (is_future or out_of_year) else (rec["total_tokens"] if rec else 0)
        req = 0 if (is_future or out_of_year) else (rec["requests"] if rec else 0)
        inp_t = 0 if (is_future or out_of_year) else (rec["input_tokens"] if rec else 0)
        cac_t = 0 if (is_future or out_of_year) else (rec["cached_tokens"] if rec else 0)
        split = {} if (is_future or out_of_year) else (src_by_day.get(ds) or {})
        heatmap_days.append(
            {
                "day": ds,
                "total_tokens": tok,
                "requests": req,
                "input_tokens": inp_t,
                "cached_tokens": cac_t,
                "dual_tokens": int(split.get("dual", 0)),
                "agy_tokens": int(split.get("antigravity", 0)),
                "codex_tokens": int(split.get("codex", 0)),
                "level": 0 if (is_future or out_of_year) else _level(tok),
                "future": is_future,
                "out_of_year": out_of_year,
            }
        )
        cur_d = cur_d + timedelta(days=1)

    # 12-week weekly aggregation for the "Weekly" tab
    weekly_trend: list[dict[str, Any]] = []
    anchor_dt = today_dt if (not year_prefix or today_str.startswith(year_prefix)) else date(int(year or today_dt.year), 12, 31)
    cur_week_mon = anchor_dt - timedelta(days=anchor_dt.weekday())
    for w_off in range(11, -1, -1):
        w_start = cur_week_mon - timedelta(days=w_off * 7)
        w_end = min(anchor_dt, w_start + timedelta(days=6))
        w_tok = 0
        w_req = 0
        d_iter = w_start
        while d_iter <= w_end:
            ds_iter = d_iter.strftime("%Y-%m-%d")
            if not year_prefix or ds_iter.startswith(year_prefix):
                rec = day_map.get(ds_iter)
                if rec:
                    w_tok += rec["total_tokens"]
                    w_req += rec["requests"]
            d_iter = d_iter + timedelta(days=1)
        weekly_trend.append(
            {
                "week_start": w_start.strftime("%Y-%m-%d"),
                "label": w_start.strftime("%m/%d"),
                "total_tokens": w_tok,
                "requests": w_req,
            }
        )

    # Effort & Fast Mode insights from tracked effort rows, with strict read-only suffix fallback for legacy v1 rows
    effort_counts: dict[str, int] = {}
    fast_reqs = 0
    tracked_effort_reqs = 0
    for eff, tier, reqs in effort_rows:
        r_int = int(reqs or 0)
        if r_int <= 0:
            continue
        tracked_effort_reqs += r_int
        e_key = str(eff or "default").lower()
        t_key = str(tier or "general").lower()
        if e_key and e_key != "default":
            effort_counts[e_key] = effort_counts.get(e_key, 0) + r_int
        if t_key == "fast" or e_key == "low":
            fast_reqs += r_int

    most_used_effort = None
    effort_inferred = False
    if effort_counts:
        top_eff, top_cnt = max(effort_counts.items(), key=lambda kv: kv[1])
        eff_total = sum(effort_counts.values())
        most_used_effort = {
            "effort": top_eff,
            "count": top_cnt,
            "pct": round((top_cnt / max(1, eff_total)) * 100),
            "inferred": False,
        }
    else:
        inferred = _infer_effort_readonly(all_bucket.get("by_model") or [])
        if inferred:
            most_used_effort = inferred
            effort_inferred = True
    fast_mode_pct = round((fast_reqs / tracked_effort_reqs) * 100) if tracked_effort_reqs > 0 else None

    total_calls = int(all_bucket.get("requests") or 0)
    est_calls = int(all_bucket.get("estimated_requests") or 0)
    return {
        "day": today_str,
        "weeks": weeks_count,
        "year": int(year) if year is not None else None,
        "peak_day": peak_day,
        "current_streak_days": current_streak,
        "longest_streak_days": longest_streak,
        "active_days": len(active_set),
        "heatmap_days": heatmap_days,
        "weekly_trend": weekly_trend,
        "insights": {
            "fast_mode_pct": fast_mode_pct,
            "most_used_effort": most_used_effort,
            "effort_inferred": effort_inferred,
            "models_explored": len(all_bucket.get("by_model") or []),
            "providers_explored": len(all_bucket.get("by_provider") or []),
            "cache_hit_pct": float(all_bucket.get("cache_hit_pct") or 0.0),
            "total_calls": total_calls,
            "estimated_pct": round((est_calls / max(1, total_calls)) * 100) if total_calls > 0 else 0,
        },
    }


def get_usage_summary(
    *,
    db_path: Path | None = None,
    now_ts: float | None = None,
    source_filter: str = "all",
    year: int | None = None,
) -> dict[str, Any]:
    """Return Codex-Desktop-style token usage breakdown across today / 7d / all-time + full-year activity heatmap."""
    path = db_path or get_usage_db_path()
    ts = now_ts if now_ts is not None else time.time()
    today_dt = datetime.fromtimestamp(ts).date()
    today = today_dt.strftime("%Y-%m-%d")
    week_start = (datetime.fromtimestamp(ts) - timedelta(days=6)).strftime("%Y-%m-%d")
    sf = _normalize_source_filter(source_filter)
    sel_year: int | None = None
    if year is not None:
        try:
            y_int = int(year)
            if 2000 <= y_int <= 2100:
                sel_year = y_int
        except (TypeError, ValueError):
            sel_year = None

    empty_bucket = _aggregate_bucket([])
    empty_activity = _build_activity_insights([], [], empty_bucket, ts=ts, year=sel_year)
    default_years = [today_dt.year]
    if not path.is_file():
        return {
            "schema_version": SCHEMA_VERSION,
            "day": today,
            "source_filter": sf,
            "year": sel_year,
            "available_years": default_years,
            "source_totals": {"all": 0, "dual": 0, "antigravity": 0, "codex": 0},
            "today": dict(empty_bucket),
            "week": dict(empty_bucket),
            "all_time": dict(empty_bucket),
            "daily_trend": [],
            "activity": empty_activity,
            "reset_epoch_ts": 0.0,
            "updated_ts": 0.0,
        }

    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        meta_rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        archived = {k: int(meta_rows.get(k) or 0) for k in _ARCHIVED_KEYS} if sf == "all" else None
        reset_ts = float(meta_rows.get("reset_epoch_ts") or 0.0)
        updated_ts = float(meta_rows.get("updated_ts") or 0.0)

        src_sql, src_params = _source_where_clause(sf)
        year_sql = "day LIKE ?" if sel_year is not None else "1=1"
        year_params: tuple[Any, ...] = (f"{sel_year}-%",) if sel_year is not None else ()

        # Source totals across all retained rows (+ archived for "all")
        src_tot_rows = conn.execute(
            "SELECT source, COALESCE(SUM(input_tokens), 0), COALESCE(SUM(output_tokens), 0) FROM daily_usage GROUP BY source"
        ).fetchall()
        dual_tot = 0
        agy_tot = 0
        codex_tot = 0
        for s_name, s_in, s_out in src_tot_rows:
            val = int(s_in or 0) + int(s_out or 0)
            if str(s_name) == "codex_session":
                codex_tot += val
            elif str(s_name) == "antigravity_session":
                agy_tot += val
            else:
                dual_tot += val
        arch_all = int(meta_rows.get("archived_input_tokens") or 0) + int(meta_rows.get("archived_output_tokens") or 0)
        source_totals = {
            "all": dual_tot + agy_tot + codex_tot + arch_all,
            "dual": dual_tot,
            "antigravity": agy_tot,
            "codex": codex_tot,
        }

        # Available years from retained data + current year
        yr_rows = conn.execute("SELECT DISTINCT substr(day, 1, 4) FROM daily_usage").fetchall()
        years_set = {today_dt.year}
        for (yr_s,) in yr_rows:
            try:
                yi = int(str(yr_s))
                if 2000 <= yi <= 2100:
                    years_set.add(yi)
            except (TypeError, ValueError):
                pass
        available_years = sorted(years_set, reverse=True)

        today_rows = conn.execute(
            f"""
            SELECT provider_id, model, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                   SUM(reasoning_tokens), SUM(cached_tokens), SUM(estimated_requests)
            FROM daily_usage
            WHERE day = ? AND {src_sql}
            GROUP BY provider_id, model
            """,
            (today, *src_params),
        ).fetchall()

        week_rows = conn.execute(
            f"""
            SELECT provider_id, model, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                   SUM(reasoning_tokens), SUM(cached_tokens), SUM(estimated_requests)
            FROM daily_usage
            WHERE day >= ? AND {src_sql}
            GROUP BY provider_id, model
            """,
            (week_start, *src_params),
        ).fetchall()

        all_rows = conn.execute(
            f"""
            SELECT provider_id, model, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                   SUM(reasoning_tokens), SUM(cached_tokens), SUM(estimated_requests)
            FROM daily_usage
            WHERE {src_sql} AND {year_sql}
            GROUP BY provider_id, model
            """,
            (*src_params, *year_params),
        ).fetchall()

        trend_rows = conn.execute(
            f"""
            SELECT day, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                   SUM(reasoning_tokens), SUM(cached_tokens)
            FROM daily_usage
            WHERE day >= ? AND {src_sql}
            GROUP BY day
            ORDER BY day ASC
            """,
            (week_start, *src_params),
        ).fetchall()

        trend_map = {
            str(d): {
                "day": str(d),
                "requests": int(r or 0),
                "input_tokens": int(i or 0),
                "output_tokens": int(o or 0),
                "reasoning_tokens": int(re_t or 0),
                "cached_tokens": int(ca or 0),
                "total_tokens": int(i or 0) + int(o or 0),
            }
            for d, r, i, o, re_t, ca in trend_rows
        }
        daily_trend = []
        for offset in range(6, -1, -1):
            d_str = (datetime.fromtimestamp(ts) - timedelta(days=offset)).strftime("%Y-%m-%d")
            daily_trend.append(
                trend_map.get(
                    d_str,
                    {
                        "day": d_str,
                        "requests": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "reasoning_tokens": 0,
                        "cached_tokens": 0,
                        "total_tokens": 0,
                    },
                )
            )

        all_day_rows = conn.execute(
            f"""
            SELECT day, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                   SUM(reasoning_tokens), SUM(cached_tokens)
            FROM daily_usage
            WHERE {src_sql}
            GROUP BY day
            ORDER BY day ASC
            """,
            src_params,
        ).fetchall()

        # Per-day source split for tooltip transparency (Dual AI vs Codex)
        day_split_rows = conn.execute(
            """
            SELECT day, source, COALESCE(SUM(input_tokens), 0) + COALESCE(SUM(output_tokens), 0)
            FROM daily_usage
            GROUP BY day, source
            """
        ).fetchall()
        day_source_map: dict[str, dict[str, int]] = {}
        for d_s, s_n, s_tok in day_split_rows:
            bucket = day_source_map.setdefault(str(d_s), {"dual": 0, "antigravity": 0, "codex": 0})
            if str(s_n) == "codex_session":
                bucket["codex"] += int(s_tok or 0)
            elif str(s_n) == "antigravity_session":
                bucket["antigravity"] += int(s_tok or 0)
            else:
                bucket["dual"] += int(s_tok or 0)

        # Effort rows: prefer source_effort_usage; fall back to legacy effort_usage ONLY on pre-v3 DBs with zero source_effort_usage rows
        effort_rows = conn.execute(
            f"""
            SELECT effort, tier, SUM(requests)
            FROM source_effort_usage
            WHERE {src_sql} AND {year_sql}
            GROUP BY effort, tier
            """,
            (*src_params, *year_params),
        ).fetchall()
        if not effort_rows and sf not in ("codex", "antigravity"):
            has_any_v3 = conn.execute("SELECT 1 FROM source_effort_usage LIMIT 1").fetchone() is not None
            if not has_any_v3:
                effort_rows = conn.execute(
                    f"""
                    SELECT effort, tier, SUM(requests)
                    FROM effort_usage
                    WHERE {year_sql}
                    GROUP BY effort, tier
                    """,
                    year_params,
                ).fetchall()

        all_bucket = _aggregate_bucket(all_rows, archived=archived if sel_year is None else None)
        activity = _build_activity_insights(
            all_day_rows,
            effort_rows,
            all_bucket,
            ts=ts,
            year=sel_year,
            day_source_map=day_source_map,
        )

        return {
            "schema_version": SCHEMA_VERSION,
            "day": today,
            "source_filter": sf,
            "year": sel_year,
            "available_years": available_years,
            "source_totals": source_totals,
            "today": _aggregate_bucket(today_rows),
            "week": _aggregate_bucket(week_rows),
            "all_time": all_bucket,
            "daily_trend": daily_trend,
            "activity": activity,
            "reset_epoch_ts": reset_ts,
            "updated_ts": updated_ts,
        }
    except Exception:
        return {
            "schema_version": SCHEMA_VERSION,
            "day": today,
            "source_filter": sf,
            "year": sel_year,
            "available_years": default_years,
            "source_totals": {"all": 0, "dual": 0, "antigravity": 0, "codex": 0},
            "today": dict(empty_bucket),
            "week": dict(empty_bucket),
            "all_time": dict(empty_bucket),
            "daily_trend": [],
            "activity": empty_activity,
            "reset_epoch_ts": 0.0,
            "updated_ts": 0.0,
        }
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def get_compact_usage_counters(*, db_path: Path | None = None, now_ts: float | None = None) -> dict[str, Any]:
    """Sub-millisecond compact counters for route card footer and snapshots."""
    path = db_path or get_usage_db_path()
    ts = now_ts if now_ts is not None else time.time()
    today = _today_str(ts)
    empty = {
        "day": today,
        "today_tokens": 0,
        "today_input": 0,
        "today_output": 0,
        "today_reasoning": 0,
        "today_cached": 0,
        "today_requests": 0,
        "all_time_tokens": 0,
        "updated_ts": 0.0,
    }
    if not path.is_file():
        return empty

    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        t_row = conn.execute(
            """
            SELECT COALESCE(SUM(requests), 0), COALESCE(SUM(input_tokens), 0),
                   COALESCE(SUM(output_tokens), 0), COALESCE(SUM(reasoning_tokens), 0),
                   COALESCE(SUM(cached_tokens), 0)
            FROM daily_usage
            WHERE day = ?
            """,
            (today,),
        ).fetchone()
        a_row = conn.execute(
            "SELECT COALESCE(SUM(input_tokens), 0), COALESCE(SUM(output_tokens), 0) FROM daily_usage"
        ).fetchone()
        meta_rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        arch_in = int(meta_rows.get("archived_input_tokens") or 0)
        arch_out = int(meta_rows.get("archived_output_tokens") or 0)
        t_req, t_in, t_out, t_rea, t_cac = [int(x or 0) for x in (t_row or (0, 0, 0, 0, 0))]
        a_in, a_out = [int(x or 0) for x in (a_row or (0, 0))]
        return {
            "day": today,
            "today_tokens": t_in + t_out,
            "today_input": t_in,
            "today_output": t_out,
            "today_reasoning": t_rea,
            "today_cached": t_cac,
            "today_requests": t_req,
            "all_time_tokens": a_in + a_out + arch_in + arch_out,
            "updated_ts": float(meta_rows.get("updated_ts") or 0.0),
        }
    except Exception:
        return empty
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def reset_usage(*, db_path: Path | None = None) -> dict[str, Any]:
    """Atomically clear all usage history, dedup keys, watcher baselines, and advance reset_epoch_ts."""
    path = db_path or get_usage_db_path()
    now = time.time()
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM daily_usage")
        conn.execute("DELETE FROM effort_usage")
        conn.execute("DELETE FROM source_effort_usage")
        conn.execute("DELETE FROM ingested_events")
        # Preserve cumulative last_* baselines & byte offsets so post-reset deltas (cur - last) are exact
        # while preventing pre-reset lines from resurrecting!
        conn.execute(
            """
            UPDATE watcher_cursors
            SET reset_epoch_ts = ?, updated_ts = ?
            """,
            (now, now),
        )
        for key in _ARCHIVED_KEYS:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, '0')", (key,))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('antigravity_history_imported_ts', '0')")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('codex_history_imported_ts', '0')")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('reset_epoch_ts', ?)", (str(now),))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('updated_ts', ?)", (str(now),))
        conn.execute("COMMIT")
    except Exception:
        if conn is not None:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    _refresh_compact_sidecar(path, now)
    return get_usage_summary(db_path=path, now_ts=now)
