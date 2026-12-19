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


SCHEMA_VERSION = 2
RETENTION_DAYS = 365
HEATMAP_WEEKS = 26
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
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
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
            for attempt in range(4):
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
    conn.execute("DELETE FROM effort_usage WHERE day < ?", (cutoff_day,))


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
    row_total = inp_val + out_val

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
                (day, pid, mdl, src, inp_val, out_val, u.reasoning_tokens, u.cached_tokens, est_inc, ts),
            )
            if eff_clean or tier_clean:
                conn.execute(
                    """
                    INSERT INTO effort_usage (day, effort, tier, requests, total_tokens)
                    VALUES (?, ?, ?, 1, ?)
                    ON CONFLICT(day, effort, tier) DO UPDATE SET
                        requests = requests + 1,
                        total_tokens = total_tokens + excluded.total_tokens
                    """,
                    (day, eff_clean or "default", tier_clean or "general", row_total),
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


def _build_activity_insights(
    all_day_rows: list[tuple[Any, ...]],
    effort_rows: list[tuple[Any, ...]],
    all_bucket: dict[str, Any],
    *,
    ts: float,
) -> dict[str, Any]:
    """Compute Codex-Desktop-style activity heatmap (26 weeks), streaks, peaks, and insights."""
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

    # Peak single-day tokens & streaks across all retained days
    peak_day = {"day": "", "tokens": 0, "requests": 0}
    active_dates: list[datetime.date] = []
    for ds, item in day_map.items():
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
    probe_d = today_dt
    if probe_d not in active_set and (probe_d - timedelta(days=1)) in active_set:
        probe_d = probe_d - timedelta(days=1)
    while probe_d in active_set:
        current_streak += 1
        probe_d = probe_d - timedelta(days=1)

    # 26-week dot heatmap aligned to Monday..Sunday columns ending on the week containing today
    # Weekday: Monday=0 .. Sunday=6
    days_since_monday = today_dt.weekday()
    end_sunday = today_dt + timedelta(days=(6 - days_since_monday))
    start_monday = end_sunday - timedelta(days=HEATMAP_WEEKS * 7 - 1)

    positive_vals = sorted(
        item["total_tokens"]
        for ds, item in day_map.items()
        if item["total_tokens"] > 0 and ds >= start_monday.strftime("%Y-%m-%d")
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

    heatmap_days: list[dict[str, Any]] = []
    cur_d = start_monday
    while cur_d <= end_sunday:
        ds = cur_d.strftime("%Y-%m-%d")
        is_future = cur_d > today_dt
        rec = day_map.get(ds)
        tok = 0 if is_future else (rec["total_tokens"] if rec else 0)
        req = 0 if is_future else (rec["requests"] if rec else 0)
        heatmap_days.append(
            {
                "day": ds,
                "total_tokens": tok,
                "requests": req,
                "level": 0 if is_future else _level(tok),
                "future": is_future,
            }
        )
        cur_d = cur_d + timedelta(days=1)

    # 12-week weekly aggregation for the "Weekly" tab
    weekly_trend: list[dict[str, Any]] = []
    cur_week_mon = today_dt - timedelta(days=today_dt.weekday())
    for w_off in range(11, -1, -1):
        w_start = cur_week_mon - timedelta(days=w_off * 7)
        w_end = min(today_dt, w_start + timedelta(days=6))
        w_tok = 0
        w_req = 0
        d_iter = w_start
        while d_iter <= w_end:
            rec = day_map.get(d_iter.strftime("%Y-%m-%d"))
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

    # Effort & Fast Mode insights from effort_usage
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
    if effort_counts:
        top_eff, top_cnt = max(effort_counts.items(), key=lambda kv: kv[1])
        eff_total = sum(effort_counts.values())
        most_used_effort = {
            "effort": top_eff,
            "count": top_cnt,
            "pct": round((top_cnt / max(1, eff_total)) * 100),
        }
    fast_mode_pct = round((fast_reqs / tracked_effort_reqs) * 100) if tracked_effort_reqs > 0 else None

    total_calls = int(all_bucket.get("requests") or 0)
    est_calls = int(all_bucket.get("estimated_requests") or 0)
    return {
        "day": today_str,
        "weeks": HEATMAP_WEEKS,
        "peak_day": peak_day,
        "current_streak_days": current_streak,
        "longest_streak_days": longest_streak,
        "active_days": len(active_set),
        "heatmap_days": heatmap_days,
        "weekly_trend": weekly_trend,
        "insights": {
            "fast_mode_pct": fast_mode_pct,
            "most_used_effort": most_used_effort,
            "models_explored": len(all_bucket.get("by_model") or []),
            "providers_explored": len(all_bucket.get("by_provider") or []),
            "cache_hit_pct": float(all_bucket.get("cache_hit_pct") or 0.0),
            "total_calls": total_calls,
            "estimated_pct": round((est_calls / max(1, total_calls)) * 100) if total_calls > 0 else 0,
        },
    }


def get_usage_summary(*, db_path: Path | None = None, now_ts: float | None = None) -> dict[str, Any]:
    """Return Codex-Desktop-style token usage breakdown across today / 7d / all-time + activity heatmap."""
    path = db_path or get_usage_db_path()
    ts = now_ts if now_ts is not None else time.time()
    today = _today_str(ts)
    week_start = (datetime.fromtimestamp(ts) - timedelta(days=6)).strftime("%Y-%m-%d")

    empty_bucket = _aggregate_bucket([])
    empty_activity = _build_activity_insights([], [], empty_bucket, ts=ts)
    if not path.is_file():
        return {
            "schema_version": SCHEMA_VERSION,
            "day": today,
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

        all_day_rows = conn.execute(
            """
            SELECT day, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                   SUM(reasoning_tokens), SUM(cached_tokens)
            FROM daily_usage
            GROUP BY day
            ORDER BY day ASC
            """
        ).fetchall()

        effort_rows = conn.execute(
            """
            SELECT effort, tier, SUM(requests)
            FROM effort_usage
            GROUP BY effort, tier
            """
        ).fetchall()

        all_bucket = _aggregate_bucket(all_rows, archived=archived)
        activity = _build_activity_insights(all_day_rows, effort_rows, all_bucket, ts=ts)

        return {
            "schema_version": SCHEMA_VERSION,
            "day": today,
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
    """Atomically clear all usage history and advance reset_epoch_ts (zero resurrection race)."""
    path = db_path or get_usage_db_path()
    now = time.time()
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM daily_usage")
        conn.execute("DELETE FROM effort_usage")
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
