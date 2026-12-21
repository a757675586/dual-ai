"""Local-first User Profiles, Virtual API Keys, Atomic Quota Reservations & Tamper-Evident Audit Store (v1.5.0).

Security & Zero-Dependency Invariants:
- Independent `~/.dual-ai/identity.sqlite3` (WAL, foreign_keys=ON, 0600 on POSIX); NEVER exported in profile bundles.
- Machine-local `.identity_pepper` created via atomic `O_CREAT|O_EXCL` (0600); NEVER stored inside SQLite.
- Virtual API Keys (`sk-dai-<8hex>.<32B>`) shown plaintext EXACTLY ONCE at creation; DB stores ONLY
  `prefix` + `HMAC-SHA256(pepper, full_key)` verified with `hmac.compare_digest`.
- All currency values use integer micro-USD (`microusd`, 1 USD = 1_000_000) — NEVER floats.
- Two-step atomic quota reservation (`BEGIN IMMEDIATE`) -> settle/reclaim so concurrent streams cannot overspend.
- Tamper-evident SHA-256 hash chain on `audit_logs` (never logs raw keys/tokens/secrets).
"""
from __future__ import annotations

import collections
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from dual_ai.config import get_dual_ai_home
from dual_ai.security import redact_secrets

IDENTITY_DB_FILENAME = "identity.sqlite3"
IDENTITY_SCHEMA_VERSION = 1
DEFAULT_PROFILE_ID = "local-default"
DEFAULT_OWNER_ID = "usr_local_owner"
VIRTUAL_KEY_PREFIX = "sk-dai-"

_INIT_LOCK = threading.Lock()
_INITIALIZED_PATHS: set[str] = set()
_PEPPER_LOCK = threading.Lock()
_RPM_LOCK = threading.Lock()
_RPM_WINDOWS: dict[str, collections.deque[float]] = {}

VALID_ROLE_PRESETS = ("personal", "work", "embedded", "research", "custom")
VALID_ROUTING_POLICIES = ("eco", "balanced", "quality")
VALID_EFFORTS = ("", "low", "medium", "high", "xhigh")

_SAFE_ID_RE = re.compile(r"[^a-z0-9_-]+")


def get_identity_db_path() -> Path:
    return get_dual_ai_home() / IDENTITY_DB_FILENAME


def _current_ym(ts: float | None = None) -> str:
    return time.strftime("%Y-%m", time.gmtime(ts if ts is not None else time.time()))


def _get_or_create_pepper(home_dir: Path | None = None) -> bytes:
    """Return stable machine-local 32-byte HMAC pepper via atomic O_EXCL creation."""
    base = home_dir or get_dual_ai_home()
    pepper_path = base / ".identity_pepper"
    with _PEPPER_LOCK:
        try:
            if pepper_path.is_file():
                raw = pepper_path.read_text(encoding="utf-8").strip()
                if len(raw) >= 32:
                    return raw.encode("utf-8")
        except OSError:
            pass
        val = secrets.token_hex(32)
        try:
            base.mkdir(parents=True, exist_ok=True)
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
            fd = os.open(str(pepper_path), flags, 0o600)
            try:
                os.write(fd, val.encode("utf-8"))
            finally:
                os.close(fd)
            return val.encode("utf-8")
        except FileExistsError:
            try:
                existing = pepper_path.read_text(encoding="utf-8").strip()
                if len(existing) >= 32:
                    return existing.encode("utf-8")
            except OSError:
                pass
        except OSError:
            pass
        return val.encode("utf-8")


def _hash_virtual_key(raw_key: str, *, home_dir: Path | None = None) -> str:
    pepper = _get_or_create_pepper(home_dir=home_dir)
    return hmac.new(pepper, raw_key.encode("utf-8"), hashlib.sha256).hexdigest()


_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,
        role TEXT NOT NULL DEFAULT 'owner' CHECK(role IN ('owner', 'member')),
        status TEXT NOT NULL DEFAULT 'active',
        created_ts REAL NOT NULL,
        updated_ts REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS profiles (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        role_preset TEXT NOT NULL DEFAULT 'personal',
        color TEXT NOT NULL DEFAULT '#0A84FF',
        routing_policy TEXT NOT NULL DEFAULT 'balanced',
        default_effort TEXT NOT NULL DEFAULT '',
        persona_hint TEXT NOT NULL DEFAULT '',
        monthly_budget_microusd INTEGER NOT NULL DEFAULT -1,
        monthly_token_limit INTEGER NOT NULL DEFAULT -1,
        is_active INTEGER NOT NULL DEFAULT 0,
        is_default INTEGER NOT NULL DEFAULT 0,
        created_ts REAL NOT NULL,
        updated_ts REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS virtual_api_keys (
        id TEXT PRIMARY KEY,
        prefix TEXT NOT NULL UNIQUE,
        key_hmac TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        member_label TEXT NOT NULL DEFAULT '',
        profile_id TEXT NOT NULL REFERENCES profiles(id),
        allowed_models_json TEXT NOT NULL DEFAULT '[]',
        rpm_limit INTEGER NOT NULL DEFAULT 60,
        quota_limit_tokens INTEGER NOT NULL DEFAULT -1,
        used_tokens INTEGER NOT NULL DEFAULT 0,
        reserved_tokens INTEGER NOT NULL DEFAULT 0,
        quota_limit_microusd INTEGER NOT NULL DEFAULT -1,
        used_microusd INTEGER NOT NULL DEFAULT 0,
        reserved_microusd INTEGER NOT NULL DEFAULT 0,
        period_ym TEXT NOT NULL DEFAULT '',
        expires_ts REAL NOT NULL DEFAULT 0.0,
        revoked_ts REAL NOT NULL DEFAULT 0.0,
        last_used_ts REAL NOT NULL DEFAULT 0.0,
        created_ts REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_vkeys_prefix ON virtual_api_keys(prefix)",
    "CREATE INDEX IF NOT EXISTS idx_vkeys_profile ON virtual_api_keys(profile_id)",
    """
    CREATE TABLE IF NOT EXISTS quota_reservations (
        reservation_id TEXT PRIMARY KEY,
        key_id TEXT NOT NULL REFERENCES virtual_api_keys(id) ON DELETE CASCADE,
        tokens INTEGER NOT NULL DEFAULT 0,
        microusd INTEGER NOT NULL DEFAULT 0,
        expires_ts REAL NOT NULL,
        created_ts REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_qres_exp ON quota_reservations(expires_ts)",
    """
    CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        mono_ts REAL NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        target_type TEXT NOT NULL,
        target_id TEXT NOT NULL,
        detail_json TEXT NOT NULL DEFAULT '{}',
        prev_hash TEXT NOT NULL DEFAULT '',
        entry_hash TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_logs(ts DESC)",
)


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("PRAGMA user_version").fetchone()
        ver = int(row[0]) if row else 0
        if ver < 1:
            for stmt in _SCHEMA_STATEMENTS:
                conn.execute(stmt)
            conn.execute(f"PRAGMA user_version = {IDENTITY_SCHEMA_VERSION}")
        now = time.time()
        conn.execute(
            """
            INSERT OR IGNORE INTO users (id, username, role, status, created_ts, updated_ts)
            VALUES (?, 'local_owner', 'owner', 'active', ?, ?)
            """,
            (DEFAULT_OWNER_ID, now, now),
        )
        p_cnt_row = conn.execute("SELECT COUNT(*) FROM profiles").fetchone()
        if not p_cnt_row or int(p_cnt_row[0]) == 0:
            conn.execute(
                """
                INSERT INTO profiles (
                    id, name, role_preset, color, routing_policy, default_effort, persona_hint,
                    monthly_budget_microusd, monthly_token_limit, is_active, is_default, created_ts, updated_ts
                ) VALUES (?, '个人', 'personal', '#0A84FF', 'balanced', '', '', -1, -1, 1, 1, ?, ?)
                """,
                (DEFAULT_PROFILE_ID, now, now),
            )
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise


def _connect(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    if read_only:
        if not path.is_file():
            raise FileNotFoundError(str(path))
        uri = f"file:{path.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    is_new = not path.exists()
    conn = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
    if is_new and os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    key = str(path.resolve())
    if key not in _INITIALIZED_PATHS:
        with _INIT_LOCK:
            if key not in _INITIALIZED_PATHS:
                _init_schema(conn)
                _INITIALIZED_PATHS.add(key)
    return conn


def _retry_write(fn, *, db_path: Path | None = None):
    path = db_path or get_identity_db_path()
    deadline = time.monotonic() + 3.0
    attempt = 0
    while True:
        conn: sqlite3.Connection | None = None
        try:
            conn = _connect(path, read_only=False)
            return fn(conn)
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() and time.monotonic() < deadline and attempt < 6:
                attempt += 1
                time.sleep(0.03 * attempt)
                continue
            raise
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def _get_audit_hmac_key(*, home_dir: Path | None = None) -> bytes:
    pepper = _get_or_create_pepper(home_dir=home_dir)
    return hashlib.sha256(pepper + b"|audit_chain_v1").digest()


def _append_audit_in_tx(
    conn: sqlite3.Connection,
    *,
    actor: str,
    action: str,
    target_type: str,
    target_id: str,
    detail: dict[str, Any] | None = None,
    now: float | None = None,
    home_dir: Path | None = None,
) -> None:
    ts = float(now) if now is not None else time.time()
    ts_ms = int(round(ts * 1000))
    mono = time.monotonic()
    safe_detail = json.dumps(detail or {}, ensure_ascii=False, sort_keys=True)
    safe_detail = redact_secrets(safe_detail)
    prev_row = conn.execute("SELECT entry_hash FROM audit_logs ORDER BY id DESC LIMIT 1").fetchone()
    prev_hash = str(prev_row[0]) if prev_row else "0" * 64
    payload_str = f"{prev_hash}|{ts_ms}|{actor}|{action}|{target_type}|{target_id}|{safe_detail}"
    audit_key = _get_audit_hmac_key(home_dir=home_dir)
    entry_hash = hmac.new(audit_key, payload_str.encode("utf-8"), hashlib.sha256).hexdigest()
    conn.execute(
        """
        INSERT INTO audit_logs (ts, mono_ts, actor, action, target_type, target_id, detail_json, prev_hash, entry_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (ts_ms / 1000.0, mono, actor[:64], action[:64], target_type[:32], target_id[:64], safe_detail, prev_hash, entry_hash),
    )


def _row_to_profile(r: tuple[Any, ...]) -> dict[str, Any]:
    budget_u = int(r[7])
    return {
        "id": str(r[0]),
        "name": str(r[1]),
        "role_preset": str(r[2]),
        "color": str(r[3]),
        "routing_policy": str(r[4]),
        "default_effort": str(r[5]),
        "persona_hint": str(r[6]),
        "monthly_budget_microusd": budget_u,
        "monthly_budget_usd": round(budget_u / 1_000_000.0, 2) if budget_u >= 0 else None,
        "monthly_token_limit": int(r[8]),
        "is_active": bool(r[9]),
        "is_default": bool(r[10]),
        "created_ts": float(r[11]),
        "updated_ts": float(r[12]),
    }


def list_profiles(*, db_path: Path | None = None) -> list[dict[str, Any]]:
    path = db_path or get_identity_db_path()
    # Ensure DB initialized cleanly on first read
    def _op(conn: sqlite3.Connection) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT id, name, role_preset, color, routing_policy, default_effort, persona_hint,
                   monthly_budget_microusd, monthly_token_limit, is_active, is_default, created_ts, updated_ts
            FROM profiles
            ORDER BY is_default DESC, created_ts ASC
            """
        ).fetchall()
        return [_row_to_profile(r) for r in rows]

    try:
        return _retry_write(_op, db_path=path)
    except Exception:
        return []


def get_profile_by_id(profile_id: str, *, db_path: Path | None = None) -> dict[str, Any] | None:
    target = str(profile_id or "").strip()
    if not target:
        return None
    for p in list_profiles(db_path=db_path):
        if p.get("id") == target:
            return p
    return None


def get_active_profile(*, db_path: Path | None = None) -> dict[str, Any]:
    profiles = list_profiles(db_path=db_path)
    for p in profiles:
        if p.get("is_active"):
            return p
    if profiles:
        return profiles[0]
    return {
        "id": DEFAULT_PROFILE_ID,
        "name": "个人",
        "role_preset": "personal",
        "color": "#0A84FF",
        "routing_policy": "balanced",
        "default_effort": "",
        "persona_hint": "",
        "monthly_budget_microusd": -1,
        "monthly_budget_usd": None,
        "monthly_token_limit": -1,
        "is_active": True,
        "is_default": True,
    }


def create_profile(
    *,
    name: str,
    profile_id: str | None = None,
    role_preset: str = "personal",
    color: str = "#0A84FF",
    routing_policy: str = "balanced",
    default_effort: str = "",
    persona_hint: str = "",
    monthly_budget_usd: float | None = None,
    monthly_token_limit: int = -1,
    actor: str = DEFAULT_OWNER_ID,
    db_path: Path | None = None,
) -> dict[str, Any]:
    clean_name = redact_secrets(str(name or "").strip())[:48]
    if not clean_name:
        return {"ok": False, "error": "档案名称不能为空。"}
    rp = str(role_preset or "personal").strip().lower()
    if rp not in VALID_ROLE_PRESETS:
        rp = "custom"
    pol = str(routing_policy or "balanced").strip().lower()
    if pol not in VALID_ROUTING_POLICIES:
        pol = "balanced"
    eff = str(default_effort or "").strip().lower()
    if eff not in VALID_EFFORTS:
        eff = ""
    clr = str(color or "#0A84FF").strip()[:16]
    if not clr.startswith("#") or len(clr) not in (4, 7):
        clr = "#0A84FF"
    hint = redact_secrets(str(persona_hint or "").strip())[:320]
    budget_u = int(round(float(monthly_budget_usd) * 1_000_000)) if (monthly_budget_usd is not None and float(monthly_budget_usd) >= 0) else -1
    tok_lim = int(monthly_token_limit) if int(monthly_token_limit or -1) >= 0 else -1

    if profile_id:
        pid = _SAFE_ID_RE.sub("-", str(profile_id).strip().lower()).strip("-")[:32]
    else:
        slug = _SAFE_ID_RE.sub("-", clean_name.lower()).strip("-")[:16] or rp
        pid = f"{slug}-{uuid.uuid4().hex[:6]}"
    if not pid:
        pid = f"prof-{uuid.uuid4().hex[:8]}"
    now = time.time()

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            exists = conn.execute("SELECT 1 FROM profiles WHERE id = ?", (pid,)).fetchone()
            if exists:
                conn.execute("COMMIT")
                return {"ok": False, "error": f"档案 ID 已存在：{pid}"}
            conn.execute(
                """
                INSERT INTO profiles (
                    id, name, role_preset, color, routing_policy, default_effort, persona_hint,
                    monthly_budget_microusd, monthly_token_limit, is_active, is_default, created_ts, updated_ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                """,
                (pid, clean_name, rp, clr, pol, eff, hint, budget_u, tok_lim, now, now),
            )
            _append_audit_in_tx(
                conn,
                actor=actor,
                action="profile.create",
                target_type="profile",
                target_id=pid,
                detail={"name": clean_name, "role_preset": rp, "routing_policy": pol},
                now=now,
                home_dir=db_path.parent if db_path is not None else None,
            )
            row = conn.execute(
                """
                SELECT id, name, role_preset, color, routing_policy, default_effort, persona_hint,
                       monthly_budget_microusd, monthly_token_limit, is_active, is_default, created_ts, updated_ts
                FROM profiles WHERE id = ?
                """,
                (pid,),
            ).fetchone()
            conn.execute("COMMIT")
            return {"ok": True, "profile": _row_to_profile(row)}
        except Exception:
            conn.execute("ROLLBACK")
            raise

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception as exc:
        return {"ok": False, "error": redact_secrets(str(exc))}


def set_active_profile(profile_id: str, *, actor: str = DEFAULT_OWNER_ID, db_path: Path | None = None) -> dict[str, Any]:
    pid = str(profile_id or "").strip()
    if not pid:
        return {"ok": False, "error": "请提供 profile_id。"}
    now = time.time()

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT id, name FROM profiles WHERE id = ?", (pid,)).fetchone()
            if not row:
                conn.execute("COMMIT")
                return {"ok": False, "error": f"未找到档案：{pid}"}
            conn.execute("UPDATE profiles SET is_active = 0 WHERE is_active = 1")
            conn.execute("UPDATE profiles SET is_active = 1, updated_ts = ? WHERE id = ?", (now, pid))
            _append_audit_in_tx(
                conn,
                actor=actor,
                action="profile.switch",
                target_type="profile",
                target_id=pid,
                detail={"name": str(row[1])},
                now=now,
                home_dir=db_path.parent if db_path is not None else None,
            )
            full = conn.execute(
                """
                SELECT id, name, role_preset, color, routing_policy, default_effort, persona_hint,
                       monthly_budget_microusd, monthly_token_limit, is_active, is_default, created_ts, updated_ts
                FROM profiles WHERE id = ?
                """,
                (pid,),
            ).fetchone()
            conn.execute("COMMIT")
            return {"ok": True, "profile": _row_to_profile(full)}
        except Exception:
            conn.execute("ROLLBACK")
            raise

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception as exc:
        return {"ok": False, "error": redact_secrets(str(exc))}


def delete_profile(profile_id: str, *, actor: str = DEFAULT_OWNER_ID, db_path: Path | None = None) -> dict[str, Any]:
    pid = str(profile_id or "").strip()
    if not pid:
        return {"ok": False, "error": "请提供 profile_id。"}
    now = time.time()

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT id, name, is_default, is_active FROM profiles WHERE id = ?", (pid,)).fetchone()
            if not row:
                conn.execute("COMMIT")
                return {"ok": False, "error": f"未找到档案：{pid}"}
            if int(row[2]) == 1 or pid == DEFAULT_PROFILE_ID:
                conn.execute("COMMIT")
                return {"ok": False, "error": "默认本地档案不可删除。"}
            bound_keys = conn.execute(
                "SELECT COUNT(*) FROM virtual_api_keys WHERE profile_id = ? AND revoked_ts = 0",
                (pid,),
            ).fetchone()
            if bound_keys and int(bound_keys[0]) > 0:
                conn.execute("COMMIT")
                return {"ok": False, "error": f"该档案仍绑定有 {int(bound_keys[0])} 个有效虚拟密钥，请先吊销密钥。"}
            # Reassign any revoked historical keys to default profile before deleting
            conn.execute("UPDATE virtual_api_keys SET profile_id = ? WHERE profile_id = ?", (DEFAULT_PROFILE_ID, pid))
            conn.execute("DELETE FROM profiles WHERE id = ?", (pid,))
            if int(row[3]) == 1:
                conn.execute("UPDATE profiles SET is_active = 1, updated_ts = ? WHERE id = ?", (now, DEFAULT_PROFILE_ID))
            _append_audit_in_tx(
                conn,
                actor=actor,
                action="profile.delete",
                target_type="profile",
                target_id=pid,
                detail={"name": str(row[1])},
                now=now,
                home_dir=db_path.parent if db_path is not None else None,
            )
            conn.execute("COMMIT")
            return {"ok": True, "deleted": True, "profile_id": pid}
        except Exception:
            conn.execute("ROLLBACK")
            raise

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception as exc:
        return {"ok": False, "error": redact_secrets(str(exc))}


# ---- Virtual API Keys (HMAC-SHA256 hashed, shown plaintext ONCE) ----

def _row_to_vkey(r: tuple[Any, ...], *, now: float | None = None) -> dict[str, Any]:
    cur_t = float(now) if now is not None else time.time()
    exp_ts = float(r[14])
    rev_ts = float(r[15])
    if rev_ts > 0:
        status = "revoked"
    elif exp_ts > 0 and exp_ts < cur_t:
        status = "expired"
    else:
        status = "active"
    try:
        models = json.loads(r[5] or "[]")
    except Exception:
        models = []
    lim_u = int(r[10])
    used_u = int(r[11])
    res_u = int(r[12])
    return {
        "id": str(r[0]),
        "prefix": str(r[1]),
        "name": str(r[2]),
        "member_label": str(r[3]),
        "profile_id": str(r[4]),
        "allowed_models": models if isinstance(models, list) else [],
        "rpm_limit": int(r[6]),
        "quota_limit_tokens": int(r[7]),
        "used_tokens": int(r[8]),
        "reserved_tokens": int(r[9]),
        "quota_limit_microusd": lim_u,
        "used_microusd": used_u,
        "reserved_microusd": res_u,
        "quota_limit_usd": round(lim_u / 1_000_000.0, 2) if lim_u >= 0 else None,
        "used_usd": round(used_u / 1_000_000.0, 4),
        "period_ym": str(r[13]),
        "expires_ts": exp_ts,
        "revoked_ts": rev_ts,
        "last_used_ts": float(r[16]),
        "created_ts": float(r[17]),
        "status": status,
    }


def create_virtual_key(
    *,
    name: str,
    member_label: str = "",
    profile_id: str | None = None,
    allowed_models: list[str] | None = None,
    rpm_limit: int = 60,
    quota_limit_tokens: int = -1,
    quota_limit_usd: float | None = None,
    expires_days: int = 30,
    actor: str = DEFAULT_OWNER_ID,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Mint a new Virtual API Key (`sk-dai-<8hex>.<32B>`). Plaintext is returned ONCE and NEVER persisted."""
    clean_name = redact_secrets(str(name or "").strip())[:64]
    if not clean_name:
        return {"ok": False, "error": "密钥名称不能为空。"}
    clean_member = redact_secrets(str(member_label or "").strip())[:48]
    models = [str(m).strip()[:120] for m in (allowed_models or []) if str(m).strip()]
    rpm = max(1, min(int(rpm_limit or 60), 6000))
    tok_lim = int(quota_limit_tokens) if int(quota_limit_tokens or -1) >= 0 else -1
    if quota_limit_usd is not None and float(quota_limit_usd) >= 0:
        return {
            "ok": False,
            "error": "暂不支持美元硬限额（缺乏统一上游价目表，无法保证准确扣费），请改用月 Token 配额 quota_limit_tokens。",
        }
    usd_u = -1
    now = time.time()
    exp_ts = (now + int(expires_days) * 86400) if (expires_days is not None and int(expires_days) > 0) else 0.0

    kid = f"vk_{uuid.uuid4().hex[:12]}"
    prefix = f"{VIRTUAL_KEY_PREFIX}{secrets.token_hex(4)}"
    secret_part = secrets.token_urlsafe(32)
    plaintext_key = f"{prefix}.{secret_part}"
    home_dir = db_path.parent if db_path is not None else None
    key_hmac = _hash_virtual_key(plaintext_key, home_dir=home_dir)
    ym = _current_ym(now)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            target_prof = str(profile_id or "").strip()
            if not target_prof:
                ap = conn.execute("SELECT id FROM profiles WHERE is_active = 1 LIMIT 1").fetchone()
                target_prof = str(ap[0]) if ap else DEFAULT_PROFILE_ID
            chk = conn.execute("SELECT 1 FROM profiles WHERE id = ?", (target_prof,)).fetchone()
            if not chk:
                conn.execute("COMMIT")
                return {"ok": False, "error": f"绑定的档案不存在：{target_prof}"}
            conn.execute(
                """
                INSERT INTO virtual_api_keys (
                    id, prefix, key_hmac, name, member_label, profile_id, allowed_models_json,
                    rpm_limit, quota_limit_tokens, used_tokens, reserved_tokens,
                    quota_limit_microusd, used_microusd, reserved_microusd, period_ym,
                    expires_ts, revoked_ts, last_used_ts, created_ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, 0, 0, ?, ?, 0.0, 0.0, ?)
                """,
                (
                    kid,
                    prefix,
                    key_hmac,
                    clean_name,
                    clean_member,
                    target_prof,
                    json.dumps(models, ensure_ascii=False),
                    rpm,
                    tok_lim,
                    usd_u,
                    ym,
                    exp_ts,
                    now,
                ),
            )
            _append_audit_in_tx(
                conn,
                actor=actor,
                action="vkey.create",
                target_type="virtual_key",
                target_id=kid,
                detail={
                    "prefix": prefix,
                    "name": clean_name,
                    "member_label": clean_member,
                    "profile_id": target_prof,
                    "rpm_limit": rpm,
                    "quota_limit_tokens": tok_lim,
                    "expires_days": int(expires_days or 0),
                },
                now=now,
                home_dir=home_dir,
            )
            row = conn.execute(
                """
                SELECT id, prefix, name, member_label, profile_id, allowed_models_json,
                       rpm_limit, quota_limit_tokens, used_tokens, reserved_tokens,
                       quota_limit_microusd, used_microusd, reserved_microusd, period_ym,
                       expires_ts, revoked_ts, last_used_ts, created_ts
                FROM virtual_api_keys WHERE id = ?
                """,
                (kid,),
            ).fetchone()
            conn.execute("COMMIT")
            return {
                "ok": True,
                "key": _row_to_vkey(row, now=now),
                "plaintext_key": plaintext_key,
                "one_time_notice": "此虚拟密钥明文仅展示这一次，请立即复制保存；数据库仅存不可逆 HMAC 摘要。",
            }
        except Exception:
            conn.execute("ROLLBACK")
            raise

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception as exc:
        return {"ok": False, "error": redact_secrets(str(exc))}


def verify_virtual_key(raw_key: str, *, now_ts: float | None = None, db_path: Path | None = None) -> dict[str, Any] | None:
    """Verify a `sk-dai-<prefix>.<secret>` key using HMAC-SHA256 + constant-time comparison."""
    s = str(raw_key or "").strip()
    if not s.startswith(VIRTUAL_KEY_PREFIX) or "." not in s:
        return None
    prefix, _, secret_part = s.partition(".")
    if len(prefix) < 10 or len(secret_part) < 16:
        return None
    now = float(now_ts) if now_ts is not None else time.time()
    home_dir = db_path.parent if db_path is not None else None
    computed_hmac = _hash_virtual_key(s, home_dir=home_dir)

    def _op(conn: sqlite3.Connection) -> dict[str, Any] | None:
        row = conn.execute(
            """
            SELECT id, prefix, name, member_label, profile_id, allowed_models_json,
                   rpm_limit, quota_limit_tokens, used_tokens, reserved_tokens,
                   quota_limit_microusd, used_microusd, reserved_microusd, period_ym,
                   expires_ts, revoked_ts, last_used_ts, created_ts, key_hmac
            FROM virtual_api_keys WHERE prefix = ?
            """,
            (prefix,),
        ).fetchone()
        if not row:
            return None
        stored_hmac = str(row[18])
        if not hmac.compare_digest(computed_hmac, stored_hmac):
            return None
        info = _row_to_vkey(row[:18], now=now)
        if info["status"] != "active":
            return None
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("UPDATE virtual_api_keys SET last_used_ts = ? WHERE id = ?", (now, info["id"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
        info["last_used_ts"] = now
        return info

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception:
        return None


def list_virtual_keys(*, now_ts: float | None = None, db_path: Path | None = None) -> list[dict[str, Any]]:
    now = float(now_ts) if now_ts is not None else time.time()

    def _op(conn: sqlite3.Connection) -> list[dict[str, Any]]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            _reclaim_expired_in_tx(conn, now)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
        rows = conn.execute(
            """
            SELECT id, prefix, name, member_label, profile_id, allowed_models_json,
                   rpm_limit, quota_limit_tokens, used_tokens, reserved_tokens,
                   quota_limit_microusd, used_microusd, reserved_microusd, period_ym,
                   expires_ts, revoked_ts, last_used_ts, created_ts
            FROM virtual_api_keys
            ORDER BY revoked_ts ASC, created_ts DESC
            """
        ).fetchall()
        return [_row_to_vkey(r, now=now) for r in rows]

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception:
        return []


def reclaim_expired_reservations(*, now_ts: float | None = None, db_path: Path | None = None) -> int:
    """Safely reclaim only expired quota reservation leases (never touches active in-flight leases)."""
    now = float(now_ts) if now_ts is not None else time.time()

    def _op(conn: sqlite3.Connection) -> int:
        conn.execute("BEGIN IMMEDIATE")
        try:
            n = _reclaim_expired_in_tx(conn, now)
            conn.execute("COMMIT")
            return n
        except Exception:
            conn.execute("ROLLBACK")
            raise

    try:
        return int(_retry_write(_op, db_path=db_path))
    except Exception:
        return 0


def revoke_virtual_key(key_id_or_prefix: str, *, actor: str = DEFAULT_OWNER_ID, db_path: Path | None = None) -> dict[str, Any]:
    target = str(key_id_or_prefix or "").strip()
    if not target:
        return {"ok": False, "error": "请提供 key_id 或 prefix。"}
    now = time.time()

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT id, prefix, name, revoked_ts FROM virtual_api_keys WHERE id = ? OR prefix = ? LIMIT 1",
                (target, target),
            ).fetchone()
            if not row:
                conn.execute("COMMIT")
                return {"ok": False, "error": f"未找到虚拟密钥：{target}"}
            kid, pref, kname, rev_ts = str(row[0]), str(row[1]), str(row[2]), float(row[3])
            if rev_ts > 0:
                conn.execute("COMMIT")
                return {"ok": True, "key_id": kid, "prefix": pref, "already_revoked": True}
            conn.execute("UPDATE virtual_api_keys SET revoked_ts = ? WHERE id = ?", (now, kid))
            _append_audit_in_tx(
                conn,
                actor=actor,
                action="vkey.revoke",
                target_type="virtual_key",
                target_id=kid,
                detail={"prefix": pref, "name": kname},
                now=now,
                home_dir=db_path.parent if db_path is not None else None,
            )
            conn.execute("COMMIT")
            return {"ok": True, "key_id": kid, "prefix": pref, "revoked": True}
        except Exception:
            conn.execute("ROLLBACK")
            raise

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception as exc:
        return {"ok": False, "error": redact_secrets(str(exc))}


# ---- In-Process RPM Limiter & Two-Step Atomic Quota Reservation ----

def check_rpm_limit(key_id: str, rpm_limit: int, *, now_mono: float | None = None) -> tuple[bool, int]:
    """Thread-safe 60-second sliding-window RPM check (single-process gateway)."""
    if int(rpm_limit or 0) <= 0:
        return True, 0
    now = float(now_mono) if now_mono is not None else time.monotonic()
    cutoff = now - 60.0
    with _RPM_LOCK:
        dq = _RPM_WINDOWS.setdefault(key_id, collections.deque())
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= int(rpm_limit):
            retry_after = max(1, int(60.0 - (now - dq[0])) + 1)
            return False, retry_after
        dq.append(now)
        return True, 0


def _reclaim_expired_in_tx(conn: sqlite3.Connection, now: float) -> int:
    rows = conn.execute(
        "SELECT reservation_id, key_id, tokens, microusd FROM quota_reservations WHERE expires_ts > 0 AND expires_ts <= ?",
        (now,),
    ).fetchall()
    for r in rows:
        conn.execute(
            """
            UPDATE virtual_api_keys
            SET reserved_tokens = MAX(0, reserved_tokens - ?),
                reserved_microusd = MAX(0, reserved_microusd - ?)
            WHERE id = ?
            """,
            (int(r[2]), int(r[3]), str(r[1])),
        )
        # Keep a zero-reserved tombstone (expires_ts = -1) so a late settle_key_quota after TTL expiry
        # does NOT double-release reserved_tokens yet still commits actual used_tokens idempotently.
        conn.execute(
            "UPDATE quota_reservations SET tokens = 0, microusd = 0, expires_ts = -1 WHERE reservation_id = ?",
            (str(r[0]),),
        )
    # Prune stale tombstones older than 24 hours
    conn.execute("DELETE FROM quota_reservations WHERE expires_ts < 0 AND created_ts < ?", (now - 86400.0,))
    return len(rows)


def reserve_key_quota(
    key_id: str,
    *,
    est_tokens: int = 2048,
    est_microusd: int = 0,
    ttl_sec: int = 300,
    now_ts: float | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Atomically reserve quota under BEGIN IMMEDIATE with lazy monthly reset & expired reservation reclaim."""
    now = float(now_ts) if now_ts is not None else time.time()
    ym = _current_ym(now)
    req_tok = max(0, int(est_tokens))
    req_u = max(0, int(est_microusd))
    res_id = f"qres_{uuid.uuid4().hex[:14]}"

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            _reclaim_expired_in_tx(conn, now)
            row = conn.execute(
                """
                SELECT period_ym, quota_limit_tokens, used_tokens, reserved_tokens,
                       quota_limit_microusd, used_microusd, reserved_microusd, revoked_ts, expires_ts
                FROM virtual_api_keys WHERE id = ?
                """,
                (key_id,),
            ).fetchone()
            if not row:
                conn.execute("COMMIT")
                return {"ok": False, "code": 401, "error": "虚拟密钥不存在。"}
            if float(row[7]) > 0 or (float(row[8]) > 0 and float(row[8]) < now):
                conn.execute("COMMIT")
                return {"ok": False, "code": 401, "error": "虚拟密钥已吊销或过期。"}
            p_ym, lim_t, used_t, res_t, lim_u, used_u, res_u = (
                str(row[0]),
                int(row[1]),
                int(row[2]),
                int(row[3]),
                int(row[4]),
                int(row[5]),
                int(row[6]),
            )
            if p_ym != ym:
                # Lazy monthly period rollover
                used_t = 0
                used_u = 0
                conn.execute(
                    "UPDATE virtual_api_keys SET period_ym = ?, used_tokens = 0, used_microusd = 0 WHERE id = ?",
                    (ym, key_id),
                )
            if lim_t >= 0 and (used_t + res_t + req_tok) > lim_t:
                conn.execute("COMMIT")
                return {
                    "ok": False,
                    "code": 429,
                    "error": f"虚拟密钥本月 Token 配额不足（已用 {used_t} + 预留 {res_t} / 上限 {lim_t}）。",
                }
            if lim_u >= 0 and (used_u + res_u + req_u) > lim_u:
                conn.execute("COMMIT")
                return {
                    "ok": False,
                    "code": 429,
                    "error": "虚拟密钥本月美元预算已用尽。",
                }
            conn.execute(
                """
                UPDATE virtual_api_keys
                SET reserved_tokens = reserved_tokens + ?,
                    reserved_microusd = reserved_microusd + ?
                WHERE id = ?
                """,
                (req_tok, req_u, key_id),
            )
            conn.execute(
                """
                INSERT INTO quota_reservations (reservation_id, key_id, tokens, microusd, expires_ts, created_ts)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (res_id, key_id, req_tok, req_u, now + max(30, int(ttl_sec)), now),
            )
            conn.execute("COMMIT")
            return {"ok": True, "reservation_id": res_id, "reserved_tokens": req_tok, "reserved_microusd": req_u}
        except Exception:
            conn.execute("ROLLBACK")
            raise

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception as exc:
        return {"ok": False, "code": 500, "error": redact_secrets(str(exc))}


def settle_key_quota(
    reservation_id: str,
    *,
    actual_tokens: int = 0,
    actual_microusd: int = 0,
    db_path: Path | None = None,
) -> bool:
    """Idempotently settle a reservation: release reserved delta and commit actual usage."""
    act_t = max(0, int(actual_tokens))
    act_u = max(0, int(actual_microusd))

    def _op(conn: sqlite3.Connection) -> bool:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT key_id, tokens, microusd FROM quota_reservations WHERE reservation_id = ?",
                (reservation_id,),
            ).fetchone()
            if not row:
                conn.execute("COMMIT")
                return False
            kid, res_t, res_u = str(row[0]), int(row[1]), int(row[2])
            conn.execute(
                """
                UPDATE virtual_api_keys
                SET reserved_tokens = MAX(0, reserved_tokens - ?),
                    reserved_microusd = MAX(0, reserved_microusd - ?),
                    used_tokens = used_tokens + ?,
                    used_microusd = used_microusd + ?
                WHERE id = ?
                """,
                (res_t, res_u, act_t, act_u, kid),
            )
            conn.execute("DELETE FROM quota_reservations WHERE reservation_id = ?", (reservation_id,))
            conn.execute("COMMIT")
            return True
        except Exception:
            conn.execute("ROLLBACK")
            raise

    try:
        return bool(_retry_write(_op, db_path=db_path))
    except Exception:
        return False


# ---- Audit Log & Hash Chain Verification ----

def list_audit_logs(*, limit: int = 50, db_path: Path | None = None) -> list[dict[str, Any]]:
    def _op(conn: sqlite3.Connection) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT id, ts, actor, action, target_type, target_id, detail_json, prev_hash, entry_hash
            FROM audit_logs ORDER BY id DESC LIMIT ?
            """,
            (max(1, min(int(limit), 200)),),
        ).fetchall()
        out = []
        for r in rows:
            try:
                det = json.loads(r[6] or "{}")
            except Exception:
                det = {}
            out.append(
                {
                    "id": int(r[0]),
                    "ts": float(r[1]),
                    "actor": str(r[2]),
                    "action": str(r[3]),
                    "target_type": str(r[4]),
                    "target_id": str(r[5]),
                    "detail": det,
                    "entry_hash": str(r[8])[:16],
                }
            )
        return out

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception:
        return []


def verify_audit_chain(*, db_path: Path | None = None) -> dict[str, Any]:
    """Verify full keyed HMAC-SHA256 hash chain integrity of audit_logs (integer ms timestamps)."""
    home_dir = db_path.parent if db_path is not None else None
    audit_key = _get_audit_hmac_key(home_dir=home_dir)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        rows = conn.execute(
            """
            SELECT id, ts, actor, action, target_type, target_id, detail_json, prev_hash, entry_hash
            FROM audit_logs ORDER BY id ASC
            """
        ).fetchall()
        expected_prev = "0" * 64
        for r in rows:
            eid, ts, actor, action, ttype, tid, det_json, prev_h, ent_h = r
            if str(prev_h) != expected_prev:
                return {"ok": False, "valid": False, "broken_at_id": int(eid), "count": len(rows)}
            ts_ms = int(round(float(ts) * 1000))
            payload_str = f"{prev_h}|{ts_ms}|{actor}|{action}|{ttype}|{tid}|{det_json}"
            calc = hmac.new(audit_key, payload_str.encode("utf-8"), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(calc, str(ent_h)):
                return {"ok": False, "valid": False, "broken_at_id": int(eid), "count": len(rows)}
            expected_prev = str(ent_h)
        return {"ok": True, "valid": True, "count": len(rows)}

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception as exc:
        return {"ok": False, "valid": False, "error": redact_secrets(str(exc))}


def restore_profiles_table_only(
    profiles_snapshot: list[dict[str, Any]],
    *,
    snapshot_id: str,
    actor: str = DEFAULT_OWNER_ID,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Restore ONLY the `profiles` table from a snapshot without ever rewinding quotas, keys, or audit_logs!

    Closes Claude Opus P0-2: rolling back a profile import NEVER resets spent virtual key quota or erases audit history.
    """
    now = time.time()
    home_dir = db_path.parent if db_path is not None else None

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            keep_ids = {str(p.get("id") or "").strip() for p in profiles_snapshot if isinstance(p, dict) and p.get("id")}
            keep_ids.add(DEFAULT_PROFILE_ID)
            # Protect any profile currently referenced by virtual_api_keys (reassign removed ones to default first)
            existing_rows = conn.execute("SELECT id FROM profiles").fetchall()
            for (eid,) in existing_rows:
                if str(eid) not in keep_ids:
                    conn.execute("UPDATE virtual_api_keys SET profile_id = ? WHERE profile_id = ?", (DEFAULT_PROFILE_ID, str(eid)))
                    conn.execute("DELETE FROM profiles WHERE id = ?", (str(eid),))

            for raw_p in profiles_snapshot:
                if not isinstance(raw_p, dict):
                    continue
                pid = str(raw_p.get("id") or "").strip()
                if not pid:
                    continue
                conn.execute(
                    """
                    INSERT INTO profiles (
                        id, name, role_preset, color, routing_policy, default_effort, persona_hint,
                        monthly_budget_microusd, monthly_token_limit, is_active, is_default, created_ts, updated_ts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        role_preset = excluded.role_preset,
                        color = excluded.color,
                        routing_policy = excluded.routing_policy,
                        default_effort = excluded.default_effort,
                        persona_hint = excluded.persona_hint,
                        monthly_budget_microusd = excluded.monthly_budget_microusd,
                        monthly_token_limit = excluded.monthly_token_limit,
                        is_active = excluded.is_active,
                        updated_ts = excluded.updated_ts
                    """,
                    (
                        pid,
                        str(raw_p.get("name") or pid)[:48],
                        str(raw_p.get("role_preset") or "personal")[:24],
                        str(raw_p.get("color") or "#0A84FF")[:16],
                        str(raw_p.get("routing_policy") or "balanced")[:24],
                        str(raw_p.get("default_effort") or "")[:24],
                        str(raw_p.get("persona_hint") or "")[:320],
                        int(raw_p.get("monthly_budget_microusd", -1)),
                        int(raw_p.get("monthly_token_limit", -1)),
                        1 if raw_p.get("is_active") else 0,
                        1 if (raw_p.get("is_default") or pid == DEFAULT_PROFILE_ID) else 0,
                        float(raw_p.get("created_ts") or now),
                        now,
                    ),
                )
            # Guarantee at least one active profile
            act_cnt = conn.execute("SELECT COUNT(*) FROM profiles WHERE is_active = 1").fetchone()
            if not act_cnt or int(act_cnt[0]) == 0:
                conn.execute("UPDATE profiles SET is_active = 1 WHERE id = ?", (DEFAULT_PROFILE_ID,))
            _append_audit_in_tx(
                conn,
                actor=actor,
                action="profile.rollback",
                target_type="snapshot",
                target_id=snapshot_id,
                detail={"restored_profiles": len(profiles_snapshot)},
                now=now,
                home_dir=home_dir,
            )
            conn.execute("COMMIT")
            return {"ok": True, "restored_profiles": len(profiles_snapshot)}
        except Exception:
            conn.execute("ROLLBACK")
            raise

    try:
        return _retry_write(_op, db_path=db_path)
    except Exception as exc:
        return {"ok": False, "error": redact_secrets(str(exc))}


def get_identity_summary(*, db_path: Path | None = None) -> dict[str, Any]:
    """Full trusted local UI/CLI snapshot (never contains plaintext keys or pepper)."""
    profiles = list_profiles(db_path=db_path)
    active = next((p for p in profiles if p.get("is_active")), profiles[0] if profiles else get_active_profile(db_path=db_path))
    keys = list_virtual_keys(db_path=db_path)
    active_key_count = sum(1 for k in keys if k.get("status") == "active")
    audits = list_audit_logs(limit=30, db_path=db_path)
    chain = verify_audit_chain(db_path=db_path)
    return {
        "ok": True,
        "owner_id": DEFAULT_OWNER_ID,
        "active_profile": active,
        "profiles": profiles,
        "virtual_keys": keys,
        "active_key_count": active_key_count,
        "audit_logs": audits,
        "audit_chain_valid": bool(chain.get("valid", True)),
        "audit_count": int(chain.get("count", 0)),
    }


def get_whoami_safe(*, db_path: Path | None = None) -> dict[str, Any]:
    """Strictly minimal read-only payload safe for model-visible MCP tools.

    NEVER returns Virtual Key prefixes, other members, audit logs, or file paths.
    """
    prof = get_active_profile(db_path=db_path)
    return {
        "ok": True,
        "profile_name": prof.get("name", "个人"),
        "role_preset": prof.get("role_preset", "personal"),
        "routing_policy": prof.get("routing_policy", "balanced"),
        "default_effort": prof.get("default_effort", ""),
        "has_monthly_budget": bool(prof.get("monthly_budget_microusd", -1) >= 0),
        "has_monthly_token_limit": bool(prof.get("monthly_token_limit", -1) >= 0),
    }
