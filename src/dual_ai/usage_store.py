"""SQLite WAL cross-process token usage ledger for Dual AI Swarm (zero external deps)."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

from dual_ai.config import cross_process_lock, get_usage_db_path
from dual_ai.types import TokenUsage


SCHEMA_VERSION = 1
RETENTION_DAYS = 90
_ARCHIVED_KEYS = (
    "archived_requests",
    "archived_input_tokens",
    "archived_output_tokens",
    "archived_reasoning_tokens",
    "archived_cached_tokens",
    "archived_estimated_requests",
)


def _today_str(now_ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(now_ts if now_ts is not None else time.time())
    return dt.strftime("%Y-%m-%d")


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not db_path.is_file()
    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=5000;")
    if is_new:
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
        "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    return conn


def _compact_sidecar_path(db_path: Path) -> Path:
    return db_path.parent / "usage_compact.json"


def _refresh_compact_sidecar(db_path: Path, now_ts: float) -> None:
    """Serialize usage_compact.json updates under a sentinel lock, always re-reading committed SQLite state."""
    sidecar = _compact_sidecar_path(db_path)
    lock_path = db_path.parent / "usage_compact.lock"
    try:
        with cross_process_lock(lock_path, timeout_sec=1.5):
            counters = get_compact_usage_counters(db_path=db_path, now_ts=now_ts)
            counters["day"] = _today_str(now_ts)
            tmp = sidecar.with_name(f".{sidecar.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(counters, ensure_ascii=False) + "\n", encoding="utf-8")
            for attempt in range(4):
                try:
                    tmp.replace(sidecar)
                    break
                except PermissionError:
                    time.sleep(0.01 * (attempt + 1))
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
    if not row or int(row[0] or 0) <= 0:
        return
    for key, delta in zip(_ARCHIVED_KEYS, row):
        cur_row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        prev = int(cur_row[0]) if cur_row and str(cur_row[0]).isdigit() else 0
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            (key, str(prev + int(delta or 0))),
        )
    conn.execute("DELETE FROM daily_usage WHERE day < ?", (cutoff_day,))


def record_usage(
    *,
    provider_id: str,
    model: str,
    usage: TokenUsage | dict[str, Any] | None,
    source: str = "gateway",
    db_path: Path | None = None,
    now_ts: float | None = None,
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
    est_inc = 1 if u.estimated else 0

    path = db_path or get_usage_db_path()
    deadline = time.monotonic() + 5.0
    attempt = 0
    while True:
        conn: sqlite3.Connection | None = None
        try:
            conn = _connect(path)
            conn.execute("BEGIN IMMEDIATE")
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
                (day, pid, mdl, src, u.input_tokens, u.output_tokens, u.reasoning_tokens, u.cached_tokens, est_inc, ts),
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


def get_usage_summary(*, db_path: Path | None = None, now_ts: float | None = None) -> dict[str, Any]:
    """Return Codex-Desktop-style token usage breakdown across today / 7d / all-time."""
    path = db_path or get_usage_db_path()
    ts = now_ts if now_ts is not None else time.time()
    today = _today_str(ts)
    week_start = (datetime.fromtimestamp(ts) - timedelta(days=6)).strftime("%Y-%m-%d")

    empty_bucket = _aggregate_bucket([])
    if not path.is_file():
        return {
            "schema_version": SCHEMA_VERSION,
            "today": dict(empty_bucket),
            "week": dict(empty_bucket),
            "all_time": dict(empty_bucket),
            "daily_trend": [],
            "reset_epoch_ts": 0.0,
            "updated_ts": 0.0,
        }

    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        meta_rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        archived = {k: int(meta_rows.get(k) or 0) for k in _ARCHIVED_KEYS}
        reset_ts = float(meta_rows.get("reset_epoch_ts") or 0.0)
        updated_ts = float(meta_rows.get("updated_ts") or 0.0)

        today_rows = conn.execute(
            """
            SELECT provider_id, model, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                   SUM(reasoning_tokens), SUM(cached_tokens), SUM(estimated_requests)
            FROM daily_usage
            WHERE day = ?
            GROUP BY provider_id, model
            """,
            (today,),
        ).fetchall()

        week_rows = conn.execute(
            """
            SELECT provider_id, model, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                   SUM(reasoning_tokens), SUM(cached_tokens), SUM(estimated_requests)
            FROM daily_usage
            WHERE day >= ?
            GROUP BY provider_id, model
            """,
            (week_start,),
        ).fetchall()

        all_rows = conn.execute(
            """
            SELECT provider_id, model, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                   SUM(reasoning_tokens), SUM(cached_tokens), SUM(estimated_requests)
            FROM daily_usage
            GROUP BY provider_id, model
            """
        ).fetchall()

        trend_rows = conn.execute(
            """
            SELECT day, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                   SUM(reasoning_tokens), SUM(cached_tokens)
            FROM daily_usage
            WHERE day >= ?
            GROUP BY day
            ORDER BY day ASC
            """,
            (week_start,),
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

        return {
            "schema_version": SCHEMA_VERSION,
            "today": _aggregate_bucket(today_rows),
            "week": _aggregate_bucket(week_rows),
            "all_time": _aggregate_bucket(all_rows, archived=archived),
            "daily_trend": daily_trend,
            "reset_epoch_ts": reset_ts,
            "updated_ts": updated_ts,
        }
    except Exception:
        return {
            "schema_version": SCHEMA_VERSION,
            "today": dict(empty_bucket),
            "week": dict(empty_bucket),
            "all_time": dict(empty_bucket),
            "daily_trend": [],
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
    """Atomically clear all usage history and advance reset_epoch_ts (zero resurrection race)."""
    path = db_path or get_usage_db_path()
    now = time.time()
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM daily_usage")
        for key in _ARCHIVED_KEYS:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, '0')", (key,))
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
