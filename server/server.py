#!/usr/bin/env python3
"""Misfit offline-revival backend.

Zero-dependency HTTP service using Python's standard library and SQLite.
Provides:
  * one-time activation codes bound to a hardware id and a band serial
  * device registration / current-device / heartbeat APIs
  * profile, device settings, alarms, sync records and dashboard APIs
  * admin login, code generation, revoke, device/activation/record listing, CSV export
  * a built-in admin web UI at /admin
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import hmac
import html
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "make_misfit_alive.db")
ADMIN_HTML = os.path.join(BASE_DIR, "admin.html")
PBKDF2_ROUNDS = 200_000
ADMIN_SESSION_TTL = 86400
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS activation_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    batch_no TEXT,
    sku TEXT,
    note TEXT,
    status TEXT NOT NULL DEFAULT 'unused',
    max_uses INTEGER NOT NULL DEFAULT 1,
    used_count INTEGER NOT NULL DEFAULT 0,
    bound_hardware_id TEXT,
    bound_device_model TEXT,
    bound_band_serial TEXT,
    bound_at INTEGER,
    activated_by_ip TEXT,
    created_at INTEGER NOT NULL,
    expires_at INTEGER
);
CREATE TABLE IF NOT EXISTS activations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    hardware_id TEXT NOT NULL UNIQUE,
    device_fingerprint TEXT,
    band_serial TEXT,
    device_model TEXT,
    app_version TEXT,
    token_hash TEXT NOT NULL,
    token_prefix TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at INTEGER NOT NULL,
    last_seen_at INTEGER
);
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    activation_id INTEGER,
    hardware_id TEXT NOT NULL,
    band_serial TEXT NOT NULL,
    device_model TEXT,
    device_type INTEGER,
    firmware TEXT,
    alias TEXT,
    battery INTEGER,
    is_current INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    last_sync_at INTEGER,
    UNIQUE(hardware_id, band_serial)
);
CREATE TABLE IF NOT EXISTS profiles (
    hardware_id TEXT PRIMARY KEY,
    name TEXT,
    gender INTEGER DEFAULT 0,
    birth_date TEXT,
    height_cm REAL,
    weight_kg REAL,
    goal_steps INTEGER DEFAULT 1000,
    goal_sleep_secs INTEGER DEFAULT 28800,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS device_settings (
    hardware_id TEXT NOT NULL,
    band_serial TEXT NOT NULL,
    settings_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY(hardware_id, band_serial)
);
CREATE TABLE IF NOT EXISTS alarms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hardware_id TEXT NOT NULL,
    band_serial TEXT NOT NULL,
    server_id TEXT NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1,
    time_offset_secs INTEGER NOT NULL,
    window_secs INTEGER NOT NULL DEFAULT 0,
    repeat_type INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sync_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hardware_id TEXT NOT NULL,
    band_serial TEXT,
    record_type TEXT NOT NULL,
    source_url TEXT,
    payload_json TEXT NOT NULL,
    record_date TEXT,
    steps INTEGER NOT NULL DEFAULT 0,
    points INTEGER NOT NULL DEFAULT 0,
    calories REAL NOT NULL DEFAULT 0,
    distance_m REAL NOT NULL DEFAULT 0,
    sleep_secs INTEGER NOT NULL DEFAULT 0,
    recorded_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sync_hw_time ON sync_records(hardware_id, created_at);
CREATE INDEX IF NOT EXISTS idx_codes_status ON activation_codes(status);
CREATE TABLE IF NOT EXISTS social_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hardware_id TEXT NOT NULL,
    author_name TEXT,
    content TEXT NOT NULL,
    stats_json TEXT,
    created_at INTEGER NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_social_posts_time ON social_posts(id DESC);
CREATE TABLE IF NOT EXISTS social_likes (
    post_id INTEGER NOT NULL,
    hardware_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY(post_id, hardware_id)
);
CREATE TABLE IF NOT EXISTS social_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    hardware_id TEXT NOT NULL,
    author_name TEXT,
    content TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT,
    action TEXT NOT NULL,
    detail_json TEXT,
    ip TEXT,
    created_at INTEGER NOT NULL
);
"""


def now_ts() -> int:
    return int(time.time())


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return salt.hex(), digest.hex()


def normalize_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())


def format_code(code: str) -> str:
    raw = normalize_code(code)
    if len(raw) == 16 and raw.startswith("MFT"):
        body = raw[3:]
        return "MFT-" + "-".join(body[i:i + 4] for i in range(0, 16, 4))
    return (code or "").strip().upper()


def generate_code() -> str:
    body = "".join(secrets.choice(ALPHABET) for _ in range(16))
    return "MFT-" + "-".join(body[i:i + 4] for i in range(0, 16, 4))


def db_connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def init_db(db_path: str, *, public=False) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = db_connect(db_path)
    try:
        conn.executescript(SCHEMA)
        row = conn.execute("SELECT COUNT(*) AS n FROM admins").fetchone()
        if not public and row["n"] == 0:
            username = os.environ.get("MISFIT_ADMIN_USER", "admin")
            password = os.environ.get("MISFIT_ADMIN_PASSWORD", "")
            if len(password) < 16:
                raise ValueError("Set MISFIT_ADMIN_PASSWORD to at least 16 characters")
            salt, pwd_hash = hash_password(password)
            conn.execute(
                "INSERT INTO admins(username, password_hash, salt, created_at) VALUES(?,?,?,?)",
                (username, pwd_hash, salt, now_ts()),
            )
            print("[init] administrator created")
    finally:
        conn.close()


def audit(conn: sqlite3.Connection, actor: str, action: str, detail=None, ip: str | None = None) -> None:
    try:
        conn.execute(
            "INSERT INTO audit_logs(actor, action, detail_json, ip, created_at) VALUES(?,?,?,?,?)",
            (actor, action, json.dumps(detail or {}, ensure_ascii=False), ip, now_ts()),
        )
    except Exception:
        pass


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


def _to_float(v, default=0.0):
    try:
        if v is None or isinstance(v, bool):
            return default
        return float(v)
    except Exception:
        return default


def summarize_payload(payload, record_type: str = "") -> dict:
    """Best-effort extraction from Misfit ActivitySessionRequest / SleepSessionRequest payloads."""
    out = {"steps": 0, "points": 0, "calories": 0.0, "distance_m": 0.0, "sleep_secs": 0}
    seen = set()

    def walk(obj, depth=0):
        if depth > 6 or obj is None:
            return
        if isinstance(obj, str):
            txt = obj.strip()
            if txt.startswith("{") or txt.startswith("["):
                try:
                    walk(json.loads(txt), depth + 1)
                except Exception:
                    pass
            return
        if isinstance(obj, list):
            for x in obj:
                walk(x, depth + 1)
            return
        if not isinstance(obj, dict):
            return
        if id(obj) in seen:
            return
        seen.add(id(obj))
        # sleep metrics
        if "sleepSecs" in obj:
            out["sleep_secs"] += int(_to_float(obj.get("sleepSecs")))
        elif "sleepDuration" in obj:
            out["sleep_secs"] += int(_to_float(obj.get("sleepDuration")))
        # activity metrics
        if "steps" in obj:
            out["steps"] += int(_to_float(obj.get("steps")))
        elif "rawPoints" in obj and "points" not in obj:
            out["steps"] += int(_to_float(obj.get("rawPoints")))
        if "points" in obj:
            out["points"] += int(_to_float(obj.get("points")))
        if "calories" in obj:
            out["calories"] += _to_float(obj.get("calories"))
        if "distance" in obj:
            out["distance_m"] += _to_float(obj.get("distance"))
        elif "distance_m" in obj:
            out["distance_m"] += _to_float(obj.get("distance_m"))
        for k, v in obj.items():
            if isinstance(v, (dict, list)) or (isinstance(v, str) and (v.strip().startswith("{") or v.strip().startswith("["))):
                walk(v, depth + 1)

    walk(payload)
    return out


class RateLimiter:
    """Small in-memory sliding-window limiter for login/activation endpoints."""
    def __init__(self):
        self._events = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window: int) -> tuple[bool, int]:
        now = time.time()
        cutoff = now - window
        with self._lock:
            dq = self._events.get(key)
            if dq is None:
                dq = collections.deque()
                self._events[key] = dq
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry = max(1, int(dq[0] + window - now) + 1)
                return False, retry
            dq.append(now)
            if len(self._events) > 10000:
                for k in list(self._events.keys())[:2000]:
                    if not self._events[k]:
                        self._events.pop(k, None)
            return True, 0


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class Backend:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.init_lock = threading.Lock()

    def conn(self) -> sqlite3.Connection:
        return db_connect(self.db_path)

    # ---------- auth helpers ----------
    def activation_from_request(self, headers) -> dict:
        auth = headers.get("Authorization", "")
        if not auth.lower().startswith("bearer "):
            raise ApiError(401, "UNAUTHORIZED", "missing activation token")
        token = auth[7:].strip()
        if not token:
            raise ApiError(401, "UNAUTHORIZED", "empty activation token")
        conn = self.conn()
        try:
            row = conn.execute(
                """SELECT a.*, c.status AS code_status, c.bound_band_serial, c.expires_at, c.sku, c.batch_no
                   FROM activations a JOIN activation_codes c ON c.code = a.code
                   WHERE a.token_hash = ?""",
                (hash_token(token),),
            ).fetchone()
            if not row:
                raise ApiError(401, "INVALID_TOKEN", "activation token is invalid")
            if row["status"] != "active" or row["code_status"] != "bound":
                raise ApiError(403, "ACTIVATION_REVOKED", "activation has been revoked")
            if row["expires_at"] and row["expires_at"] < now_ts():
                raise ApiError(403, "CODE_EXPIRED", "activation code expired")
            conn.execute("UPDATE activations SET last_seen_at=? WHERE id=?", (now_ts(), row["id"]))
            return dict(row)
        finally:
            conn.close()

    def admin_from_request(self, headers) -> dict:
        token = headers.get("X-Admin-Token", "").strip()
        if not token:
            auth = headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
        if not token:
            raise ApiError(401, "ADMIN_UNAUTHORIZED", "admin login required")
        conn = self.conn()
        try:
            row = conn.execute(
                """SELECT s.username, s.expires_at, a.id AS admin_id
                   FROM admin_sessions s JOIN admins a ON a.username = s.username
                   WHERE s.token_hash = ?""",
                (hash_token(token),),
            ).fetchone()
            if not row or row["expires_at"] < now_ts():
                if row:
                    conn.execute("DELETE FROM admin_sessions WHERE token_hash=?", (hash_token(token),))
                raise ApiError(401, "ADMIN_SESSION_EXPIRED", "admin session expired, login again")
            return dict(row)
        finally:
            conn.close()

    # ---------- public community registration (no activation code) ----------
    def public_register(self, body: dict, ip: str) -> dict:
        hardware_id = str(body.get("hardware_id", "") or "").strip()
        device_model = str(body.get("device_model", "") or "").strip()
        fingerprint = str(body.get("device_fingerprint", "") or "").strip()
        app_version = str(body.get("app_version", "") or "").strip()
        if len(hardware_id) < 4 or len(hardware_id) > 256:
            raise ApiError(400, "BAD_HARDWARE_ID", "hardware_id length is invalid")
        code = "PUBLIC-" + hashlib.sha256(hardware_id.encode("utf-8")).hexdigest()[:16].upper()
        token = secrets.token_urlsafe(32)
        ts = now_ts()
        conn = self.conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM activations WHERE hardware_id=?", (hardware_id,)).fetchone()
            if row:
                raise ApiError(409, "ALREADY_REGISTERED", "Existing registrations require the original token")
            conn.execute(
                """INSERT OR IGNORE INTO activation_codes(code, batch_no, sku, note, status, max_uses, used_count,
                   bound_hardware_id, bound_device_model, bound_at, activated_by_ip, created_at)
                   VALUES(?, 'PUBLIC', 'PUBLIC', 'Public community auto registration', 'bound', 0, 1, ?, ?, ?, ?, ?)""",
                (code, hardware_id, device_model or None, ts, ip, ts),
            )
            cur = conn.execute(
                """INSERT INTO activations(code, hardware_id, device_fingerprint, device_model, app_version,
                   token_hash, token_prefix, status, created_at, last_seen_at)
                   VALUES(?,?,?,?,?,?,?,'active',?,?)""",
                (code, hardware_id, fingerprint, device_model or None, app_version or None, hash_token(token), token[:8], ts, ts),
            )
            activation_id = cur.lastrowid
            conn.execute("COMMIT")
            audit(conn, hardware_id, "public_register", {"code": code}, ip)
            return {"ok": True, "token": token, "hardware_id": hardware_id, "code": code,
                    "activation": {"code": code, "hardware_id": hardware_id, "status": "active", "bound_at": ts, "expires_at": None}}
        except ApiError:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    # ---------- activation ----------
    def activate(self, body: dict, ip: str) -> dict:
        raw_code = body.get("code", "")
        code = format_code(raw_code)
        hardware_id = str(body.get("hardware_id", "")).strip()
        band_serial = str(body.get("band_serial", "") or "").strip()
        device_model = str(body.get("device_model", "") or "").strip()
        fingerprint = str(body.get("device_fingerprint", "") or "").strip()
        app_version = str(body.get("app_version", "") or "").strip()
        if not code or not hardware_id:
            raise ApiError(400, "BAD_REQUEST", "code and hardware_id are required")
        if len(hardware_id) < 4 or len(hardware_id) > 256:
            raise ApiError(400, "BAD_HARDWARE_ID", "hardware_id length is invalid")
        if len(band_serial) > 128:
            raise ApiError(400, "BAD_BAND_SERIAL", "band_serial is too long")

        conn = self.conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM activation_codes WHERE code=?", (code,)).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise ApiError(404, "CODE_NOT_FOUND", "激活码不存在")
            if row["status"] == "revoked":
                conn.execute("ROLLBACK")
                raise ApiError(403, "CODE_REVOKED", "激活码已被撤销")
            if row["expires_at"] and row["expires_at"] < now_ts():
                conn.execute("ROLLBACK")
                raise ApiError(410, "CODE_EXPIRED", "激活码已过期")
            pre_bound_band = row["bound_band_serial"] or ""
            if pre_bound_band and band_serial and pre_bound_band != band_serial:
                conn.execute("ROLLBACK")
                raise ApiError(409, "BAND_MISMATCH", "激活码已预绑定到其他手环序列号")
            if row["status"] == "bound":
                if row["bound_hardware_id"] != hardware_id:
                    conn.execute("ROLLBACK")
                    raise ApiError(409, "CODE_ALREADY_BOUND", "激活码已被其他设备使用")
                # same hardware + same code: idempotent re-issue token (reinstall recovery)
                token = secrets.token_urlsafe(32)
                act = conn.execute("SELECT * FROM activations WHERE code=? AND hardware_id=?", (code, hardware_id)).fetchone()
                final_band = pre_bound_band or band_serial or (act["band_serial"] if act else "") or ""
                if act:
                    conn.execute(
                        """UPDATE activations SET token_hash=?, token_prefix=?, status='active', last_seen_at=?,
                           device_fingerprint=COALESCE(NULLIF(?,''),device_fingerprint),
                           band_serial=COALESCE(NULLIF(?,''),band_serial),
                           device_model=COALESCE(NULLIF(?,''),device_model),
                           app_version=COALESCE(NULLIF(?,''),app_version)
                           WHERE id=?""",
                        (hash_token(token), token[:8], now_ts(), fingerprint, final_band, device_model, app_version, act["id"]),
                    )
                    activation_id = act["id"]
                else:
                    cur = conn.execute(
                        """INSERT INTO activations(code, hardware_id, device_fingerprint, band_serial, device_model,
                           app_version, token_hash, token_prefix, status, created_at, last_seen_at)
                           VALUES(?,?,?,?,?,?,?,?, 'active', ?, ?)""",
                        (code, hardware_id, fingerprint, final_band, device_model, app_version, hash_token(token), token[:8], now_ts(), now_ts()),
                    )
                    activation_id = cur.lastrowid
                if final_band:
                    conn.execute(
                        "UPDATE activation_codes SET bound_band_serial=? WHERE code=? AND (bound_band_serial IS NULL OR bound_band_serial='')",
                        (final_band, code),
                    )
                    conn.execute(
                        """INSERT INTO devices(activation_id, hardware_id, band_serial, device_model, created_at, updated_at, is_current)
                           VALUES(?,?,?,?,?,?,1)
                           ON CONFLICT(hardware_id, band_serial) DO UPDATE SET device_model=COALESCE(excluded.device_model, devices.device_model), updated_at=excluded.updated_at""",
                        (activation_id, hardware_id, final_band, device_model or None, now_ts(), now_ts()),
                    )
                conn.execute("COMMIT")
                audit(conn, hardware_id, "activate_reissue", {"code": code, "band_serial": final_band}, ip)
                return self._activation_response(code, hardware_id, final_band, token, row["bound_at"] or now_ts(), row["expires_at"])

            # unused -> bind atomically
            existing = conn.execute("SELECT * FROM activations WHERE hardware_id=? AND status='active'", (hardware_id,)).fetchone()
            if existing:
                conn.execute("ROLLBACK")
                raise ApiError(409, "HARDWARE_ALREADY_ACTIVATED", "该设备已使用其他激活码激活")
            token = secrets.token_urlsafe(32)
            final_band = pre_bound_band or band_serial
            ts = now_ts()
            cur = conn.execute(
                """UPDATE activation_codes SET status='bound', used_count=used_count+1, bound_hardware_id=?,
                   bound_device_model=?, bound_band_serial=?, bound_at=?, activated_by_ip=?
                   WHERE code=? AND status='unused' AND used_count < max_uses""",
                (hardware_id, device_model or None, final_band or None, ts, ip, code),
            )
            if cur.rowcount != 1:
                conn.execute("ROLLBACK")
                raise ApiError(409, "CODE_CONFLICT", "激活码状态已变化，请重试")
            cur = conn.execute(
                """INSERT INTO activations(code, hardware_id, device_fingerprint, band_serial, device_model,
                   app_version, token_hash, token_prefix, status, created_at, last_seen_at)
                   VALUES(?,?,?,?,?,?,?,?, 'active', ?, ?)""",
                (code, hardware_id, fingerprint, final_band or None, device_model or None, app_version or None, hash_token(token), token[:8], ts, ts),
            )
            activation_id = cur.lastrowid
            if final_band:
                conn.execute(
                    """INSERT INTO devices(activation_id, hardware_id, band_serial, device_model, created_at, updated_at, is_current)
                       VALUES(?,?,?,?,?,?,1)
                       ON CONFLICT(hardware_id, band_serial) DO UPDATE SET device_model=COALESCE(excluded.device_model, devices.device_model), updated_at=excluded.updated_at""",
                    (activation_id, hardware_id, final_band, device_model or None, ts, ts),
                )
            conn.execute("COMMIT")
            audit(conn, hardware_id, "activate", {"code": code, "band_serial": final_band}, ip)
            return self._activation_response(code, hardware_id, final_band, token, ts, row["expires_at"])
        except ApiError:
            raise
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    @staticmethod
    def _activation_response(code, hardware_id, band_serial, token, bound_at, expires_at) -> dict:
        return {
            "ok": True,
            "token": token,
            "activation": {
                "code": code,
                "hardware_id": hardware_id,
                "band_serial": band_serial or None,
                "bound_at": bound_at,
                "expires_at": expires_at,
            },
            "message": "激活成功",
        }

    # ---------- app APIs ----------
    def me(self, act: dict) -> dict:
        conn = self.conn()
        try:
            row = conn.execute(
                """SELECT a.code, a.hardware_id, a.band_serial, a.device_model, a.app_version, a.status, a.created_at, a.last_seen_at,
                          c.status AS code_status, c.bound_at, c.expires_at, c.sku, c.batch_no
                   FROM activations a JOIN activation_codes c ON c.code=a.code WHERE a.id=?""",
                (act["id"],),
            ).fetchone()
            return {"ok": True, "activation": dict(row) if row else None}
        finally:
            conn.close()

    def profile_get(self, act: dict) -> dict:
        conn = self.conn()
        try:
            row = conn.execute("SELECT * FROM profiles WHERE hardware_id=?", (act["hardware_id"],)).fetchone()
            if not row:
                return {"ok": True, "profile": {"hardware_id": act["hardware_id"], "name": "", "gender": 0, "goal_steps": 1000, "goal_sleep_secs": 28800}}
            return {"ok": True, "profile": dict(row)}
        finally:
            conn.close()

    def profile_put(self, act: dict, body: dict) -> dict:
        fields = ["name", "gender", "birth_date", "height_cm", "weight_kg", "goal_steps", "goal_sleep_secs"]
        data = body.get("profile") if isinstance(body.get("profile"), dict) else body
        conn = self.conn()
        try:
            row = conn.execute("SELECT * FROM profiles WHERE hardware_id=?", (act["hardware_id"],)).fetchone()
            cur = dict(row) if row else {"hardware_id": act["hardware_id"], "name": "", "gender": 0, "birth_date": None, "height_cm": None, "weight_kg": None, "goal_steps": 1000, "goal_sleep_secs": 28800}
            for k in fields:
                if k in data and data[k] is not None:
                    cur[k] = data[k]
            cur["updated_at"] = now_ts()
            conn.execute(
                """INSERT INTO profiles(hardware_id, name, gender, birth_date, height_cm, weight_kg, goal_steps, goal_sleep_secs, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(hardware_id) DO UPDATE SET name=excluded.name, gender=excluded.gender, birth_date=excluded.birth_date,
                     height_cm=excluded.height_cm, weight_kg=excluded.weight_kg, goal_steps=excluded.goal_steps,
                     goal_sleep_secs=excluded.goal_sleep_secs, updated_at=excluded.updated_at""",
                (act["hardware_id"], cur.get("name"), cur.get("gender"), cur.get("birth_date"), cur.get("height_cm"), cur.get("weight_kg"), cur.get("goal_steps"), cur.get("goal_sleep_secs"), cur["updated_at"]),
            )
            return {"ok": True, "profile": cur}
        finally:
            conn.close()

    def devices_list(self, act: dict) -> dict:
        conn = self.conn()
        try:
            rows = conn.execute("SELECT * FROM devices WHERE hardware_id=? ORDER BY is_current DESC, id ASC", (act["hardware_id"],)).fetchall()
            return {"ok": True, "devices": [dict(r) for r in rows]}
        finally:
            conn.close()

    def device_register(self, act: dict, body: dict, ip: str) -> dict:
        band_serial = str(body.get("band_serial", "") or "").strip()
        if not band_serial:
            raise ApiError(400, "BAD_BAND_SERIAL", "band_serial is required")
        device_model = str(body.get("device_model", "") or "").strip() or None
        firmware = str(body.get("firmware", "") or "").strip() or None
        alias = str(body.get("alias", "") or "").strip() or None
        try:
            device_type = int(body.get("device_type")) if body.get("device_type") is not None else None
        except Exception:
            device_type = None
        try:
            battery = int(body.get("battery")) if body.get("battery") is not None else None
        except Exception:
            battery = None
        ts = now_ts()
        conn = self.conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            code_row = conn.execute("SELECT bound_band_serial FROM activation_codes WHERE code=?", (act["code"],)).fetchone()
            bound_band = (code_row["bound_band_serial"] or "").strip() if code_row else ""
            if bound_band and bound_band != band_serial:
                conn.execute("ROLLBACK")
                raise ApiError(409, "BAND_ALREADY_BOUND", "该激活码已绑定到其他手环序列号")
            if not bound_band:
                conn.execute("UPDATE activation_codes SET bound_band_serial=? WHERE code=?", (band_serial, act["code"]))
            conn.execute(
                """UPDATE activations SET band_serial=?, device_model=COALESCE(NULLIF(?,''),device_model),
                   last_seen_at=? WHERE id=?""",
                (band_serial, device_model or "", ts, act["id"]),
            )
            conn.execute(
                """INSERT INTO devices(activation_id, hardware_id, band_serial, device_model, device_type, firmware, alias, battery, is_current, created_at, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,1,?,?)
                   ON CONFLICT(hardware_id, band_serial) DO UPDATE SET
                     device_model=COALESCE(excluded.device_model, devices.device_model),
                     device_type=COALESCE(excluded.device_type, devices.device_type),
                     firmware=COALESCE(excluded.firmware, devices.firmware),
                     alias=COALESCE(excluded.alias, devices.alias),
                     battery=COALESCE(excluded.battery, devices.battery),
                     updated_at=excluded.updated_at""",
                (act["id"], act["hardware_id"], band_serial, device_model, device_type, firmware, alias, battery, ts, ts),
            )
            conn.execute("UPDATE devices SET is_current=0 WHERE hardware_id=?", (act["hardware_id"],))
            conn.execute("UPDATE devices SET is_current=1 WHERE hardware_id=? AND band_serial=?", (act["hardware_id"], band_serial))
            conn.execute("COMMIT")
            audit(conn, act["hardware_id"], "device_register", {"band_serial": band_serial, "model": device_model}, ip)
            dev = conn.execute("SELECT * FROM devices WHERE hardware_id=? AND band_serial=?", (act["hardware_id"], band_serial)).fetchone()
            return {"ok": True, "device": dict(dev), "bound_band_serial": band_serial}
        except ApiError:
            raise
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def device_set_current(self, act: dict, body: dict) -> dict:
        band_serial = str(body.get("band_serial", "") or "").strip()
        if not band_serial:
            raise ApiError(400, "BAD_BAND_SERIAL", "band_serial is required")
        conn = self.conn()
        try:
            row = conn.execute("SELECT id FROM devices WHERE hardware_id=? AND band_serial=?", (act["hardware_id"], band_serial)).fetchone()
            if not row:
                raise ApiError(404, "DEVICE_NOT_FOUND", "device not registered")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE devices SET is_current=0 WHERE hardware_id=?", (act["hardware_id"],))
            conn.execute("UPDATE devices SET is_current=1, updated_at=? WHERE id=?", (now_ts(), row["id"]))
            conn.execute("COMMIT")
            return self.devices_list(act)
        finally:
            conn.close()

    def device_heartbeat(self, act: dict, body: dict) -> dict:
        band_serial = str(body.get("band_serial", "") or "").strip()
        if not band_serial:
            raise ApiError(400, "BAD_BAND_SERIAL", "band_serial is required")
        conn = self.conn()
        try:
            fields = []
            args = []
            for key in ("firmware", "alias", "device_model"):
                if body.get(key) is not None:
                    fields.append(f"{key}=?")
                    args.append(str(body.get(key)))
            if body.get("battery") is not None:
                fields.append("battery=?")
                args.append(int(body.get("battery")))
            if body.get("device_type") is not None:
                fields.append("device_type=?")
                args.append(int(body.get("device_type")))
            fields.append("updated_at=?")
            args.append(now_ts())
            args.extend([act["hardware_id"], band_serial])
            conn.execute(f"UPDATE devices SET {', '.join(fields)} WHERE hardware_id=? AND band_serial=?", args)
            conn.execute("UPDATE activations SET last_seen_at=? WHERE id=?", (now_ts(), act["id"]))
            dev = conn.execute("SELECT * FROM devices WHERE hardware_id=? AND band_serial=?", (act["hardware_id"], band_serial)).fetchone()
            if not dev:
                raise ApiError(404, "DEVICE_NOT_FOUND", "device not registered")
            return {"ok": True, "device": dict(dev)}
        finally:
            conn.close()

    def settings_get(self, act: dict, band_serial: str) -> dict:
        conn = self.conn()
        try:
            row = conn.execute("SELECT settings_json, updated_at FROM device_settings WHERE hardware_id=? AND band_serial=?", (act["hardware_id"], band_serial)).fetchone()
            if not row:
                return {"ok": True, "band_serial": band_serial, "settings": {}, "updated_at": None}
            try:
                settings = json.loads(row["settings_json"])
            except Exception:
                settings = {}
            return {"ok": True, "band_serial": band_serial, "settings": settings, "updated_at": row["updated_at"]}
        finally:
            conn.close()

    def settings_put(self, act: dict, band_serial: str, body: dict) -> dict:
        settings = body.get("settings") if isinstance(body.get("settings"), dict) else body
        ts = now_ts()
        conn = self.conn()
        try:
            conn.execute(
                """INSERT INTO device_settings(hardware_id, band_serial, settings_json, updated_at) VALUES(?,?,?,?)
                   ON CONFLICT(hardware_id, band_serial) DO UPDATE SET settings_json=excluded.settings_json, updated_at=excluded.updated_at""",
                (act["hardware_id"], band_serial, json.dumps(settings, ensure_ascii=False), ts),
            )
            conn.execute("UPDATE devices SET updated_at=? WHERE hardware_id=? AND band_serial=?", (ts, act["hardware_id"], band_serial))
            return {"ok": True, "band_serial": band_serial, "settings": settings, "updated_at": ts}
        finally:
            conn.close()

    def alarms_list(self, act: dict, band_serial: str | None) -> dict:
        conn = self.conn()
        try:
            if band_serial:
                rows = conn.execute("SELECT * FROM alarms WHERE hardware_id=? AND band_serial=? AND deleted=0 ORDER BY time_offset_secs", (act["hardware_id"], band_serial)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM alarms WHERE hardware_id=? AND deleted=0 ORDER BY band_serial, time_offset_secs", (act["hardware_id"],)).fetchall()
            return {"ok": True, "alarms": [dict(r) for r in rows]}
        finally:
            conn.close()

    def alarm_create(self, act: dict, body: dict) -> dict:
        band_serial = str(body.get("band_serial", "") or "").strip()
        if not band_serial:
            raise ApiError(400, "BAD_BAND_SERIAL", "band_serial is required")
        server_id = str(body.get("server_id") or ("srv-" + secrets.token_hex(8)))
        ts = now_ts()
        conn = self.conn()
        try:
            conn.execute(
                """INSERT INTO alarms(hardware_id, band_serial, server_id, enabled, time_offset_secs, window_secs, repeat_type, deleted, created_at, updated_at)
                   VALUES(?,?,?,?,?,?,?,0,?,?)
                   ON CONFLICT(server_id) DO UPDATE SET enabled=excluded.enabled, time_offset_secs=excluded.time_offset_secs,
                     window_secs=excluded.window_secs, repeat_type=excluded.repeat_type, deleted=0, updated_at=excluded.updated_at
                   WHERE alarms.hardware_id=excluded.hardware_id""",
                (act["hardware_id"], band_serial, server_id, 1 if body.get("enabled", True) else 0, int(body.get("time_offset_secs", 0)), int(body.get("window_secs", 0)), int(body.get("repeat_type", 0)), ts, ts),
            )
            row = conn.execute("SELECT * FROM alarms WHERE server_id=?", (server_id,)).fetchone()
            return {"ok": True, "alarm": dict(row)}
        finally:
            conn.close()

    def alarm_update(self, act: dict, alarm_id: int, body: dict) -> dict:
        conn = self.conn()
        try:
            row = conn.execute("SELECT * FROM alarms WHERE id=? AND hardware_id=?", (alarm_id, act["hardware_id"])).fetchone()
            if not row:
                raise ApiError(404, "ALARM_NOT_FOUND", "alarm not found")
            cur = dict(row)
            for k in ("enabled", "time_offset_secs", "window_secs", "repeat_type", "band_serial"):
                if k in body:
                    cur[k] = body[k]
            conn.execute(
                "UPDATE alarms SET band_serial=?, enabled=?, time_offset_secs=?, window_secs=?, repeat_type=?, updated_at=? WHERE id=?",
                (cur["band_serial"], 1 if cur["enabled"] else 0, int(cur["time_offset_secs"]), int(cur["window_secs"]), int(cur["repeat_type"]), now_ts(), alarm_id),
            )
            return {"ok": True, "alarm": dict(conn.execute("SELECT * FROM alarms WHERE id=?", (alarm_id,)).fetchone())}
        finally:
            conn.close()

    def alarm_delete(self, act: dict, alarm_id: int) -> dict:
        conn = self.conn()
        try:
            cur = conn.execute("UPDATE alarms SET deleted=1, updated_at=? WHERE id=? AND hardware_id=?", (now_ts(), alarm_id, act["hardware_id"]))
            if cur.rowcount != 1:
                raise ApiError(404, "ALARM_NOT_FOUND", "alarm not found")
            return {"ok": True, "deleted": alarm_id}
        finally:
            conn.close()

    def alarm_delete_by_server_id(self, act: dict, body: dict) -> dict:
        server_id = str(body.get("server_id", "") or "").strip()
        if not server_id:
            raise ApiError(400, "BAD_SERVER_ID", "server_id is required")
        conn = self.conn()
        try:
            cur = conn.execute("UPDATE alarms SET deleted=1, updated_at=? WHERE hardware_id=? AND server_id=?", (now_ts(), act["hardware_id"], server_id))
            return {"ok": True, "deleted": int(cur.rowcount), "server_id": server_id}
        finally:
            conn.close()

    def sync_post(self, act: dict, body: dict, ip: str) -> dict:
        band_serial = str(body.get("band_serial", "") or "").strip() or (act.get("band_serial") or "")
        records = body.get("records")
        if not isinstance(records, list):
            records = [{
                "type": body.get("record_type") or body.get("type") or "generic",
                "source_url": body.get("url"),
                "payload": body.get("payload", body),
                "recorded_at": body.get("recorded_at") or body.get("timestamp") or now_ts(),
                "record_date": body.get("record_date"),
                "steps": body.get("steps", 0),
                "points": body.get("points", 0),
                "calories": body.get("calories", 0),
                "distance_m": body.get("distance_m", 0),
                "sleep_secs": body.get("sleep_secs", 0),
            }]
        ts = now_ts()
        conn = self.conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            inserted = []
            for rec in records:
                if not isinstance(rec, dict):
                    continue
                payload = rec.get("payload", rec.get("data", rec))
                payload_text = json.dumps(payload, ensure_ascii=False) if not isinstance(payload, str) else payload
                rtype = str(rec.get("type") or rec.get("record_type") or "generic")
                summary = summarize_payload(payload, rtype)
                recorded_at = int(rec.get("recorded_at") or rec.get("timestamp") or ts)
                payload_date = None
                if isinstance(payload, dict):
                    payload_date = payload.get("date")
                record_date = rec.get("record_date") or payload_date or datetime.fromtimestamp(recorded_at, tz=timezone.utc).strftime("%Y-%m-%d")
                steps = int(rec.get("steps") or summary["steps"] or 0)
                points = int(rec.get("points") or summary["points"] or 0)
                calories = float(rec.get("calories") or summary["calories"] or 0)
                distance_m = float(rec.get("distance_m") or summary["distance_m"] or 0)
                sleep_secs = int(rec.get("sleep_secs") or summary["sleep_secs"] or 0)
                cur = conn.execute(
                    """INSERT INTO sync_records(hardware_id, band_serial, record_type, source_url, payload_json, record_date,
                       steps, points, calories, distance_m, sleep_secs, recorded_at, created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (act["hardware_id"], band_serial or None, rtype, rec.get("source_url") or rec.get("url"), payload_text, record_date,
                     steps, points, calories, distance_m, sleep_secs, recorded_at, ts),
                )
                inserted.append(cur.lastrowid)
            if band_serial:
                conn.execute("UPDATE devices SET last_sync_at=?, updated_at=? WHERE hardware_id=? AND band_serial=?", (ts, ts, act["hardware_id"], band_serial))
            conn.execute("COMMIT")
            audit(conn, act["hardware_id"], "sync", {"count": len(inserted), "band_serial": band_serial}, ip)
            return {"ok": True, "accepted": len(inserted), "ids": inserted, "server_time": ts}
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def sync_get(self, act: dict, params: dict) -> dict:
        since = int(params.get("since", [0])[0] or 0)
        limit = min(max(int(params.get("limit", [200])[0] or 200), 1), 1000)
        band_serial = params.get("band_serial", [None])[0]
        conn = self.conn()
        try:
            if band_serial:
                rows = conn.execute("SELECT * FROM sync_records WHERE hardware_id=? AND band_serial=? AND id>? ORDER BY id ASC LIMIT ?", (act["hardware_id"], band_serial, since, limit)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM sync_records WHERE hardware_id=? AND id>? ORDER BY id ASC LIMIT ?", (act["hardware_id"], since, limit)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["payload"] = json.loads(d.pop("payload_json"))
                except Exception:
                    d["payload"] = None
                out.append(d)
            return {"ok": True, "records": out, "server_time": now_ts()}
        finally:
            conn.close()

    def dashboard(self, act: dict, days: int = 7) -> dict:
        days = max(1, min(days, 90))
        since = now_ts() - days * 86400
        conn = self.conn()
        try:
            totals = conn.execute(
                """SELECT COUNT(*) AS records, COALESCE(SUM(steps),0) AS steps, COALESCE(SUM(points),0) AS points,
                          COALESCE(SUM(calories),0) AS calories, COALESCE(SUM(distance_m),0) AS distance_m,
                          COALESCE(SUM(sleep_secs),0) AS sleep_secs
                   FROM sync_records WHERE hardware_id=? AND created_at>=?""",
                (act["hardware_id"], since),
            ).fetchone()
            series = conn.execute(
                """SELECT record_date AS date, COUNT(*) AS records, COALESCE(SUM(steps),0) AS steps, COALESCE(SUM(points),0) AS points,
                          COALESCE(SUM(calories),0) AS calories, COALESCE(SUM(distance_m),0) AS distance_m,
                          COALESCE(SUM(sleep_secs),0) AS sleep_secs
                   FROM sync_records WHERE hardware_id=? AND created_at>=? GROUP BY record_date ORDER BY record_date""",
                (act["hardware_id"], since),
            ).fetchall()
            devs = conn.execute("SELECT COUNT(*) AS n FROM devices WHERE hardware_id=?", (act["hardware_id"],)).fetchone()
            return {"ok": True, "days": days, "totals": dict(totals), "series": [dict(r) for r in series], "device_count": devs["n"], "server_time": now_ts()}
        finally:
            conn.close()

    def bootstrap(self, act: dict) -> dict:
        devices = self.devices_list(act)["devices"]
        current = next((d for d in devices if d["is_current"]), devices[0] if devices else None)
        band = current["band_serial"] if current else (act.get("bound_band_serial") or "")
        alarms = self.alarms_list(act, band)["alarms"] if band else []
        settings = self.settings_get(act, band)["settings"] if band else {}
        return {
            "ok": True,
            "activation": self.me(act)["activation"],
            "profile": self.profile_get(act)["profile"],
            "devices": devices,
            "alarms": alarms,
            "settings": settings,
            "server_time": now_ts(),
        }

    # ---------- social / leaderboard ----------
    def _author_name(self, conn, act: dict) -> str:
        row = conn.execute("SELECT name FROM profiles WHERE hardware_id=?", (act["hardware_id"],)).fetchone()
        name = (row["name"] or "").strip() if row else ""
        return name or "Misfit User"

    def leaderboard(self, act: dict, period: str = "weekly", metric: str = "steps", limit: int = 50) -> dict:
        metric = metric if metric in ("steps", "points", "distance_m", "calories", "sleep_secs") else "steps"
        period = period if period in ("today", "weekly", "monthly", "all") else "weekly"
        limit = max(1, min(int(limit or 50), 100))
        now = now_ts()
        if period == "today":
            t = time.localtime(now)
            start = int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))
        elif period == "weekly":
            start = now - 7 * 86400
        elif period == "monthly":
            start = now - 30 * 86400
        else:
            start = 0
        conn = self.conn()
        try:
            rows = conn.execute(
                """SELECT s.hardware_id AS hw, COALESCE(NULLIF(p.name,''),'Misfit User') AS name,
                          COALESCE(SUM(s.steps),0) AS steps, COALESCE(SUM(s.points),0) AS points,
                          COALESCE(SUM(s.distance_m),0) AS distance_m, COALESCE(SUM(s.calories),0) AS calories,
                          COALESCE(SUM(s.sleep_secs),0) AS sleep_secs
                   FROM sync_records s LEFT JOIN profiles p ON p.hardware_id=s.hardware_id
                   WHERE s.created_at >= ? GROUP BY s.hardware_id
                   ORDER BY """ + metric + """ DESC, steps DESC, points DESC""",
                (start,),
            ).fetchall()
            board = []
            me = None
            for idx, r in enumerate(rows, 1):
                item = {
                    "rank": idx,
                    "name": r["name"],
                    "steps": int(r["steps"]), "points": int(r["points"]),
                    "distance_m": float(r["distance_m"]), "calories": float(r["calories"]),
                    "sleep_secs": int(r["sleep_secs"]),
                    "is_me": r["hw"] == act["hardware_id"],
                }
                if item["is_me"]:
                    me = item
                if len(board) < limit:
                    board.append(item)
            return {"ok": True, "period": period, "metric": metric, "leaderboard": board, "me": me, "total_users": len(rows), "server_time": now}
        finally:
            conn.close()

    def _post_dict(self, conn, row, act: dict) -> dict:
        stats = {}
        try:
            stats = json.loads(row["stats_json"] or "{}")
        except Exception:
            pass
        return {
            "id": row["id"], "author_name": row["author_name"] or "Misfit User",
            "content": row["content"], "stats": stats, "likes": int(row["likes"]),
            "comments": int(row["comments"]), "liked_by_me": bool(row["liked_by_me"]),
            "is_mine": row["hw"] == act["hardware_id"], "created_at": row["created_at"],
            "share_path": f"/share/{row['id']}",
        }

    def _fetch_post(self, conn, post_id: int, act: dict):
        return conn.execute(
            """SELECT p.id, p.hardware_id AS hw, p.author_name, p.content, p.stats_json, p.created_at,
                      (SELECT COUNT(*) FROM social_likes l WHERE l.post_id=p.id) AS likes,
                      (SELECT COUNT(*) FROM social_comments c WHERE c.post_id=p.id AND c.deleted=0) AS comments,
                      EXISTS(SELECT 1 FROM social_likes l2 WHERE l2.post_id=p.id AND l2.hardware_id=?) AS liked_by_me
               FROM social_posts p WHERE p.id=? AND p.deleted=0""",
            (act["hardware_id"], post_id),
        ).fetchone()

    def social_feed(self, act: dict, limit: int = 50, offset: int = 0) -> dict:
        limit = max(1, min(int(limit or 50), 100))
        offset = max(0, int(offset or 0))
        conn = self.conn()
        try:
            rows = conn.execute(
                """SELECT p.id, p.hardware_id AS hw, p.author_name, p.content, p.stats_json, p.created_at,
                          (SELECT COUNT(*) FROM social_likes l WHERE l.post_id=p.id) AS likes,
                          (SELECT COUNT(*) FROM social_comments c WHERE c.post_id=p.id AND c.deleted=0) AS comments,
                          EXISTS(SELECT 1 FROM social_likes l2 WHERE l2.post_id=p.id AND l2.hardware_id=?) AS liked_by_me
                   FROM social_posts p WHERE p.deleted=0 ORDER BY p.id DESC LIMIT ? OFFSET ?""",
                (act["hardware_id"], limit, offset),
            ).fetchall()
            return {"ok": True, "posts": [self._post_dict(conn, r, act) for r in rows], "server_time": now_ts()}
        finally:
            conn.close()

    def social_create_post(self, act: dict, body: dict) -> dict:
        content = str(body.get("content", "") or "").strip()
        if not content:
            raise ApiError(400, "EMPTY_CONTENT", "动态内容不能为空")
        if len(content) > 1000:
            raise ApiError(400, "CONTENT_TOO_LONG", "动态内容最多 1000 字")
        conn = self.conn()
        try:
            author = self._author_name(conn, act)
            today = time.strftime("%Y-%m-%d")
            row = conn.execute(
                """SELECT COALESCE(SUM(steps),0) AS steps, COALESCE(SUM(points),0) AS points,
                          COALESCE(SUM(distance_m),0) AS distance_m, COALESCE(SUM(calories),0) AS calories,
                          COALESCE(SUM(sleep_secs),0) AS sleep_secs
                   FROM sync_records WHERE hardware_id=? AND record_date=?""",
                (act["hardware_id"], today),
            ).fetchone()
            stats = {"date": today, "steps": int(row["steps"]), "points": int(row["points"]), "distance_m": float(row["distance_m"]), "calories": float(row["calories"]), "sleep_secs": int(row["sleep_secs"])}
            cur = conn.execute(
                "INSERT INTO social_posts(hardware_id, author_name, content, stats_json, created_at) VALUES(?,?,?,?,?)",
                (act["hardware_id"], author, content, json.dumps(stats, ensure_ascii=False), now_ts()),
            )
            post = self._fetch_post(conn, cur.lastrowid, act)
            return {"ok": True, "post": self._post_dict(conn, post, act)}
        finally:
            conn.close()

    def social_toggle_like(self, act: dict, post_id: int) -> dict:
        conn = self.conn()
        try:
            post = conn.execute("SELECT id FROM social_posts WHERE id=? AND deleted=0", (post_id,)).fetchone()
            if not post:
                raise ApiError(404, "POST_NOT_FOUND", "动态不存在")
            exists = conn.execute("SELECT 1 FROM social_likes WHERE post_id=? AND hardware_id=?", (post_id, act["hardware_id"])).fetchone()
            if exists:
                conn.execute("DELETE FROM social_likes WHERE post_id=? AND hardware_id=?", (post_id, act["hardware_id"]))
                liked = False
            else:
                conn.execute("INSERT INTO social_likes(post_id, hardware_id, created_at) VALUES(?,?,?)", (post_id, act["hardware_id"], now_ts()))
                liked = True
            likes = conn.execute("SELECT COUNT(*) FROM social_likes WHERE post_id=?", (post_id,)).fetchone()[0]
            return {"ok": True, "post_id": post_id, "liked": liked, "likes": likes}
        finally:
            conn.close()

    def social_comments(self, act: dict, post_id: int) -> dict:
        conn = self.conn()
        try:
            post = conn.execute("SELECT id FROM social_posts WHERE id=? AND deleted=0", (post_id,)).fetchone()
            if not post:
                raise ApiError(404, "POST_NOT_FOUND", "动态不存在")
            rows = conn.execute("SELECT id, author_name, content, created_at FROM social_comments WHERE post_id=? AND deleted=0 ORDER BY id ASC", (post_id,)).fetchall()
            return {"ok": True, "comments": [dict(r) for r in rows]}
        finally:
            conn.close()

    def social_add_comment(self, act: dict, post_id: int, body: dict) -> dict:
        content = str(body.get("content", "") or "").strip()
        if not content:
            raise ApiError(400, "EMPTY_COMMENT", "评论不能为空")
        if len(content) > 300:
            raise ApiError(400, "COMMENT_TOO_LONG", "评论最多 300 字")
        conn = self.conn()
        try:
            post = conn.execute("SELECT id FROM social_posts WHERE id=? AND deleted=0", (post_id,)).fetchone()
            if not post:
                raise ApiError(404, "POST_NOT_FOUND", "动态不存在")
            author = self._author_name(conn, act)
            cur = conn.execute("INSERT INTO social_comments(post_id, hardware_id, author_name, content, created_at) VALUES(?,?,?,?,?)", (post_id, act["hardware_id"], author, content, now_ts()))
            row = conn.execute("SELECT id, author_name, content, created_at FROM social_comments WHERE id=?", (cur.lastrowid,)).fetchone()
            return {"ok": True, "comment": dict(row)}
        finally:
            conn.close()

    def social_share_html(self, post_id: int) -> bytes | None:
        conn = self.conn()
        try:
            row = conn.execute("SELECT id, author_name, content, stats_json, created_at FROM social_posts WHERE id=? AND deleted=0", (post_id,)).fetchone()
            if not row:
                return None
            try:
                stats = json.loads(row["stats_json"] or "{}")
            except Exception:
                stats = {}
            e = html.escape
            author = e(str(row["author_name"] or "Misfit User"))
            content = e(str(row["content"]))
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["created_at"]))
            steps = int(stats.get("steps") or 0)
            points = int(stats.get("points") or 0)
            distance = float(stats.get("distance_m") or 0)
            calories = float(stats.get("calories") or 0)
            sleep_h = float(stats.get("sleep_secs") or 0) / 3600.0
            page = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{author} 的运动动态</title>
<style>body{{margin:0;background:#0b1020;color:#e8eeff;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif;padding:24px}} .card{{max-width:640px;margin:40px auto;background:linear-gradient(180deg,#17223f,#121a31);border:1px solid #253358;border-radius:20px;padding:28px}} .brand{{color:#22d3a6;font-weight:700;letter-spacing:.08em}} h1{{font-size:22px;margin:8px 0 2px}} .time{{color:#8fa0c4;font-size:13px}} .content{{font-size:19px;line-height:1.6;margin:24px 0;white-space:pre-wrap}} .grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}} .stat{{background:#0d1428;border:1px solid #253358;border-radius:14px;padding:14px}} .v{{font-size:24px;font-weight:750}} .k{{color:#8fa0c4;font-size:12px;margin-top:2px}} .foot{{color:#8fa0c4;font-size:12px;margin-top:24px}}</style></head><body><div class="card"><div class="brand">MISFIT REVIVAL</div><h1>{author} 的运动动态</h1><div class="time">{e(when)}</div><div class="content">{content}</div>
<div class="grid"><div class="stat"><div class="v">{steps}</div><div class="k">步数</div></div><div class="stat"><div class="v">{points}</div><div class="k">活动点数</div></div><div class="stat"><div class="v">{distance:.1f} km</div><div class="k">距离</div></div><div class="stat"><div class="v">{calories:.0f}</div><div class="k">卡路里</div></div><div class="stat"><div class="v">{sleep_h:.1f} h</div><div class="k">睡眠</div></div><div class="stat"><div class="v">#{row['id']}</div><div class="k">动态编号</div></div></div><div class="foot">由 Misfit Revival 离线手环社区生成</div></div></body></html>"""
            return page.encode("utf-8")
        finally:
            conn.close()

    # ---------- admin ----------
    def admin_login(self, body: dict, ip: str) -> dict:
        username = str(body.get("username", "")).strip()
        password = str(body.get("password", ""))
        conn = self.conn()
        try:
            row = conn.execute("SELECT * FROM admins WHERE username=?", (username,)).fetchone()
            if not row:
                raise ApiError(401, "BAD_CREDENTIALS", "用户名或密码错误")
            _, digest = hash_password(password, row["salt"])
            if not hmac.compare_digest(digest, row["password_hash"]):
                raise ApiError(401, "BAD_CREDENTIALS", "用户名或密码错误")
            token = secrets.token_urlsafe(32)
            ts = now_ts()
            conn.execute("INSERT INTO admin_sessions(token_hash, username, created_at, expires_at) VALUES(?,?,?,?)", (hash_token(token), username, ts, ts + ADMIN_SESSION_TTL))
            audit(conn, username, "admin_login", {}, ip)
            return {"ok": True, "token": token, "username": username, "expires_at": ts + ADMIN_SESSION_TTL}
        finally:
            conn.close()

    def admin_logout(self, headers) -> dict:
        token = headers.get("X-Admin-Token", "").strip()
        if token:
            conn = self.conn()
            try:
                conn.execute("DELETE FROM admin_sessions WHERE token_hash=?", (hash_token(token),))
            finally:
                conn.close()
        return {"ok": True}

    def admin_change_password(self, admin: dict, body: dict) -> dict:
        old = str(body.get("old_password", ""))
        new = str(body.get("new_password", ""))
        if len(new) < 10:
            raise ApiError(400, "WEAK_PASSWORD", "new password must be at least 10 characters")
        conn = self.conn()
        try:
            row = conn.execute("SELECT * FROM admins WHERE username=?", (admin["username"],)).fetchone()
            if not row:
                raise ApiError(401, "ADMIN_UNAUTHORIZED", "admin not found")
            _, digest = hash_password(old, row["salt"])
            if not hmac.compare_digest(digest, row["password_hash"]):
                raise ApiError(401, "BAD_CREDENTIALS", "old password is incorrect")
            salt, pwd_hash = hash_password(new)
            conn.execute("UPDATE admins SET password_hash=?, salt=? WHERE id=?", (pwd_hash, salt, row["id"]))
            conn.execute("DELETE FROM admin_sessions WHERE username=?", (admin["username"],))
            return {"ok": True, "message": "password changed, login again"}
        finally:
            conn.close()

    def admin_overview(self) -> dict:
        conn = self.conn()
        try:
            def count(sql, args=()):
                return conn.execute(sql, args).fetchone()[0]
            ts = now_ts()
            codes = {
                "total": count("SELECT COUNT(*) FROM activation_codes"),
                "unused": count("SELECT COUNT(*) FROM activation_codes WHERE status='unused'"),
                "bound": count("SELECT COUNT(*) FROM activation_codes WHERE status='bound'"),
                "revoked": count("SELECT COUNT(*) FROM activation_codes WHERE status='revoked'"),
            }
            activations = {
                "active": count("SELECT COUNT(*) FROM activations WHERE status='active'"),
                "total": count("SELECT COUNT(*) FROM activations"),
            }
            devices = count("SELECT COUNT(*) FROM devices")
            records = count("SELECT COUNT(*) FROM sync_records")
            day_start = ts - 86400
            activations_24h = count("SELECT COUNT(*) FROM activations WHERE created_at>=?", (day_start,))
            syncs_24h = count("SELECT COUNT(*) FROM sync_records WHERE created_at>=?", (day_start,))
            since = ts - 7 * 86400
            act_series = [dict(r) for r in conn.execute(
                "SELECT date(created_at,'unixepoch','localtime') AS date, COUNT(*) AS count FROM activations WHERE created_at>=? GROUP BY date ORDER BY date",
                (since,),
            ).fetchall()]
            sync_series = [dict(r) for r in conn.execute(
                "SELECT date(created_at,'unixepoch','localtime') AS date, COUNT(*) AS count FROM sync_records WHERE created_at>=? GROUP BY date ORDER BY date",
                (since,),
            ).fetchall()]
            recent_codes = [dict(r) for r in conn.execute("SELECT * FROM activation_codes ORDER BY id DESC LIMIT 8").fetchall()]
            recent_devices = [dict(r) for r in conn.execute("SELECT * FROM devices ORDER BY updated_at DESC LIMIT 8").fetchall()]
            return {
                "ok": True, "server_time": ts, "codes": codes, "activations": activations,
                "devices": devices, "records": records, "activations_24h": activations_24h, "syncs_24h": syncs_24h,
                "activation_series": act_series, "sync_series": sync_series,
                "recent_codes": recent_codes, "recent_devices": recent_devices,
            }
        finally:
            conn.close()

    def admin_generate(self, admin: dict, body: dict, ip: str) -> dict:
        try:
            count = int(body.get("count", 1))
        except Exception:
            count = 1
        if count < 1 or count > 500:
            raise ApiError(400, "BAD_COUNT", "count must be 1..500")
        batch_no = str(body.get("batch_no") or ("B" + time.strftime("%Y%m%d%H%M%S")))
        sku = str(body.get("sku") or "").strip() or None
        note = str(body.get("note") or "").strip() or None
        expires_at = body.get("expires_at")
        try:
            expires_at = int(expires_at) if expires_at not in (None, "") else None
        except Exception:
            expires_at = None
        pre_bound_band = str(body.get("band_serial") or "").strip() or None
        ts = now_ts()
        conn = self.conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            created = []
            for _ in range(count):
                for _try in range(20):
                    code = generate_code()
                    try:
                        cur = conn.execute(
                            """INSERT INTO activation_codes(code, batch_no, sku, note, status, max_uses, used_count, bound_band_serial, created_at, expires_at)
                               VALUES(?,?,?,?,'unused',1,0,?,?,?)""",
                            (code, batch_no, sku, note, pre_bound_band, ts, expires_at),
                        )
                        created.append({"id": cur.lastrowid, "code": code, "batch_no": batch_no, "sku": sku, "note": note, "band_serial": pre_bound_band, "expires_at": expires_at, "status": "unused"})
                        break
                    except sqlite3.IntegrityError:
                        continue
            conn.execute("COMMIT")
            audit(conn, admin["username"], "generate_codes", {"count": count, "batch_no": batch_no, "sku": sku}, ip)
            return {"ok": True, "batch_no": batch_no, "count": len(created), "codes": created}
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def admin_codes(self, params: dict) -> dict:
        status = params.get("status", [None])[0]
        q = (params.get("q", [""])[0] or "").strip()
        limit = min(max(int(params.get("limit", [100])[0] or 100), 1), 1000)
        offset = max(int(params.get("offset", [0])[0] or 0), 0)
        sql = """SELECT c.*, a.hardware_id AS activation_hardware_id, a.last_seen_at, a.band_serial AS activation_band_serial,
                        a.token_prefix, a.status AS activation_status
                 FROM activation_codes c LEFT JOIN activations a ON a.code=c.code WHERE 1=1"""
        args = []
        if status:
            sql += " AND c.status=?"
            args.append(status)
        if q:
            sql += " AND (c.code LIKE ? OR c.batch_no LIKE ? OR c.bound_hardware_id LIKE ? OR c.bound_band_serial LIKE ?)"
            like = f"%{q}%"
            args += [like, like, like, like]
        sql += " ORDER BY c.id DESC LIMIT ? OFFSET ?"
        args += [limit, offset]
        conn = self.conn()
        try:
            total = conn.execute("SELECT COUNT(*) FROM (" + sql.rsplit(" ORDER BY ", 1)[0] + ")", args[:-2]).fetchone()[0]
            rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
            return {"ok": True, "total": total, "limit": limit, "offset": offset, "codes": rows}
        finally:
            conn.close()

    def admin_revoke(self, admin: dict, code: str, ip: str) -> dict:
        code = format_code(code)
        conn = self.conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM activation_codes WHERE code=?", (code,)).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise ApiError(404, "CODE_NOT_FOUND", "激活码不存在")
            conn.execute("UPDATE activation_codes SET status='revoked' WHERE code=?", (code,))
            conn.execute("UPDATE activations SET status='revoked' WHERE code=?", (code,))
            conn.execute("COMMIT")
            audit(conn, admin["username"], "revoke_code", {"code": code}, ip)
            return {"ok": True, "code": code, "status": "revoked"}
        finally:
            conn.close()

    def admin_activations(self, params: dict) -> dict:
        limit = min(max(int(params.get("limit", [200])[0] or 200), 1), 1000)
        conn = self.conn()
        try:
            rows = [dict(r) for r in conn.execute(
                """SELECT a.id, a.code, a.hardware_id, a.device_fingerprint, a.band_serial, a.device_model, a.app_version,
                          a.token_prefix, a.status, a.created_at, a.last_seen_at, c.sku, c.batch_no, c.bound_band_serial
                   FROM activations a JOIN activation_codes c ON c.code=a.code ORDER BY a.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()]
            return {"ok": True, "activations": rows}
        finally:
            conn.close()

    def admin_devices(self, params: dict) -> dict:
        limit = min(max(int(params.get("limit", [200])[0] or 200), 1), 1000)
        q = (params.get("q", [""])[0] or "").strip()
        sql = """SELECT d.*, a.code AS activation_code, a.last_seen_at, a.device_model AS activated_model
                 FROM devices d LEFT JOIN activations a ON a.hardware_id=d.hardware_id WHERE 1=1"""
        args = []
        if q:
            sql += " AND (d.hardware_id LIKE ? OR d.band_serial LIKE ? OR d.alias LIKE ?)"
            like = f"%{q}%"
            args += [like, like, like]
        sql += " ORDER BY d.updated_at DESC LIMIT ?"
        args.append(limit)
        conn = self.conn()
        try:
            rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
            for r in rows:
                st = conn.execute("SELECT settings_json FROM device_settings WHERE hardware_id=? AND band_serial=?", (r["hardware_id"], r["band_serial"])).fetchone()
                r["settings"] = json.loads(st["settings_json"]) if st else {}
                al = conn.execute("SELECT COUNT(*) FROM alarms WHERE hardware_id=? AND band_serial=? AND deleted=0", (r["hardware_id"], r["band_serial"])).fetchone()[0]
                r["alarm_count"] = al
            return {"ok": True, "devices": rows}
        finally:
            conn.close()

    def admin_records(self, params: dict) -> dict:
        limit = min(max(int(params.get("limit", [100])[0] or 100), 1), 500)
        conn = self.conn()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM sync_records ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
            return {"ok": True, "records": rows}
        finally:
            conn.close()

    def admin_audit(self, params: dict) -> dict:
        limit = min(max(int(params.get("limit", [100])[0] or 100), 1), 500)
        conn = self.conn()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
            return {"ok": True, "logs": rows}
        finally:
            conn.close()

    def admin_export_codes(self) -> bytes:
        conn = self.conn()
        try:
            rows = conn.execute(
                """SELECT c.code, c.status, c.batch_no, c.sku, c.note, c.bound_hardware_id, c.bound_device_model,
                          c.bound_band_serial, c.bound_at, c.used_count, c.max_uses, c.created_at, c.expires_at,
                          a.token_prefix, a.last_seen_at, a.status AS activation_status
                   FROM activation_codes c LEFT JOIN activations a ON a.code=c.code ORDER BY c.id ASC"""
            ).fetchall()
            out = io.StringIO()
            writer = csv.writer(out)
            writer.writerow(["code", "status", "batch_no", "sku", "note", "hardware_id", "device_model", "band_serial", "bound_at", "used_count", "max_uses", "created_at", "expires_at", "token_prefix", "last_seen_at", "activation_status"])
            for r in rows:
                writer.writerow([r[k] for k in r.keys()])
            return out.getvalue().encode("utf-8-sig")
        finally:
            conn.close()


def make_handler(backend: Backend, public_mode: bool = False):
    limiter = RateLimiter()
    allowed_origins = {x.strip() for x in os.environ.get("MISFIT_CORS_ORIGINS", "").split(",") if x.strip()}

    class Handler(BaseHTTPRequestHandler):
        server_version = "MakeMisfitAlive/1.0"

        def log_message(self, fmt, *args):
            pass  # Avoid logging request paths and client addresses.

        def _send(self, status: int, body: bytes, content_type: str, extra_headers=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            origin = self.headers.get("Origin")
            if origin and origin in allowed_origins:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Admin-Token")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def json(self, status: int, payload: dict):
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def error(self, status: int, code: str, message: str):
            self.json(status, {"ok": False, "error": code, "message": message})

        def read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > 1_000_000:
                raise ApiError(413, "TOO_LARGE", "request body too large")
            raw = self.rfile.read(length) if length else b""
            if not raw:
                return {}
            try:
                val = json.loads(raw.decode("utf-8"))
            except Exception:
                raise ApiError(400, "BAD_JSON", "invalid JSON body")
            if not isinstance(val, dict):
                raise ApiError(400, "BAD_JSON", "JSON body must be an object")
            return val

        def client_ip(self) -> str:
            return self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()

        def rate_ip(self) -> str:
            # Do not trust spoofable X-Forwarded-For unless a reverse proxy is explicitly configured.
            if os.environ.get("MISFIT_TRUST_PROXY") == "1":
                return self.client_ip()
            return self.client_address[0]

        def do_OPTIONS(self):
            self._send(204, b"", "text/plain")

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PUT(self):
            self._dispatch("PUT")

        def do_DELETE(self):
            self._dispatch("DELETE")

        def _dispatch(self, method: str):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            params = parse_qs(parsed.query)
            ip = self.client_ip()
            try:
                # global anti-flood limit per direct client IP
                ok, retry = limiter.allow("global:" + self.rate_ip(), 240 if public_mode else 600, 60)
                if not ok:
                    raise ApiError(429, "RATE_LIMITED", f"请求过于频繁，请 {retry} 秒后重试")
                if len(self.path) > 4096:
                    raise ApiError(414, "URI_TOO_LONG", "request URI too long")
                # static / health
                if path == "/" and method == "GET":
                    self.json(200, {"ok": True, "status": "ok", "service": "make-misfit-alive",
                                    "mode": "public" if public_mode else "private",
                                    "name": "Make Misfit Alive", "server_time": now_ts()})
                    return
                if path == "/admin" and method == "GET":
                    if public_mode:
                        raise ApiError(404, "NOT_FOUND", "route not found")
                    try:
                        data = open(ADMIN_HTML, "rb").read()
                    except OSError:
                        data = b"<h1>admin.html missing</h1>"
                    self._send(200, data, "text/html; charset=utf-8", {
                        "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'",
                        "Cache-Control": "no-store",
                    })
                    return
                if path == "/health" and method == "GET":
                    self.json(200, {"ok": True, "status": "ok", "service": "make-misfit-alive", "mode": "public" if public_mode else "private", "name": "Make Misfit Alive", "server_time": now_ts()})
                    return

                m_share = re.fullmatch(r"/share/(\d+)", path)
                if m_share and method == "GET":
                    page = backend.social_share_html(int(m_share.group(1)))
                    if page is None:
                        raise ApiError(404, "POST_NOT_FOUND", "动态不存在")
                    self._send(200, page, "text/html; charset=utf-8", {"Cache-Control": "no-store"})
                    return

                if public_mode and path == "/api/v1/public/register" and method == "POST":
                    ok, retry = limiter.allow("public_register:" + self.rate_ip(), 10, 60)
                    if not ok:
                        raise ApiError(429, "RATE_LIMITED", f"请求过于频繁，请 {retry} 秒后重试")
                    self.json(200, backend.public_register(self.read_json(), ip))
                    return

                if public_mode and (path.startswith("/api/admin/") or path == "/api/v1/activate"):
                    raise ApiError(404, "NOT_FOUND", "route not found")

                # public activation
                if path == "/api/v1/activate" and method == "POST":
                    ok, retry = limiter.allow("activate:" + self.rate_ip(), 12, 60)
                    if not ok:
                        raise ApiError(429, "RATE_LIMITED", f"激活请求过于频繁，请 {retry} 秒后重试")
                    self.json(200, backend.activate(self.read_json(), ip))
                    return
                if path == "/api/admin/login" and method == "POST":
                    ok, retry = limiter.allow("admin_login:" + self.rate_ip(), 15, 300)
                    if not ok:
                        raise ApiError(429, "RATE_LIMITED", f"登录尝试过多，请 {retry} 秒后重试")
                    self.json(200, backend.admin_login(self.read_json(), ip))
                    return

                # admin routes
                if path.startswith("/api/admin/"):
                    if path == "/api/admin/logout" and method == "POST":
                        self.json(200, backend.admin_logout(self.headers))
                        return
                    admin = backend.admin_from_request(self.headers)
                    if path == "/api/admin/overview" and method == "GET":
                        self.json(200, backend.admin_overview())
                    elif path == "/api/admin/password" and method == "POST":
                        self.json(200, backend.admin_change_password(admin, self.read_json()))
                    elif path == "/api/admin/codes/generate" and method == "POST":
                        self.json(200, backend.admin_generate(admin, self.read_json(), ip))
                    elif path == "/api/admin/codes" and method == "GET":
                        self.json(200, backend.admin_codes(params))
                    elif path == "/api/admin/activations" and method == "GET":
                        self.json(200, backend.admin_activations(params))
                    elif path == "/api/admin/devices" and method == "GET":
                        self.json(200, backend.admin_devices(params))
                    elif path == "/api/admin/records" and method == "GET":
                        self.json(200, backend.admin_records(params))
                    elif path == "/api/admin/audit" and method == "GET":
                        self.json(200, backend.admin_audit(params))
                    elif path == "/api/admin/export/codes.csv" and method == "GET":
                        data = backend.admin_export_codes()
                        self._send(200, data, "text/csv; charset=utf-8", {"Content-Disposition": 'attachment; filename="activation_codes.csv"'})
                    else:
                        m = re.fullmatch(r"/api/admin/codes/([^/]+)/revoke", path)
                        if m and method == "POST":
                            self.json(200, backend.admin_revoke(admin, m.group(1), ip))
                        else:
                            raise ApiError(404, "NOT_FOUND", "admin route not found")
                    return

                # app routes requiring activation token
                if path.startswith("/api/v1/"):
                    act = backend.activation_from_request(self.headers)
                    if path == "/api/v1/me" and method == "GET":
                        self.json(200, backend.me(act))
                    elif path == "/api/v1/bootstrap" and method == "GET":
                        self.json(200, backend.bootstrap(act))
                    elif path == "/api/v1/profile" and method == "GET":
                        self.json(200, backend.profile_get(act))
                    elif path == "/api/v1/profile" and method == "PUT":
                        self.json(200, backend.profile_put(act, self.read_json()))
                    elif path == "/api/v1/devices" and method == "GET":
                        self.json(200, backend.devices_list(act))
                    elif path == "/api/v1/devices/register" and method == "POST":
                        self.json(200, backend.device_register(act, self.read_json(), ip))
                    elif path == "/api/v1/devices/current" and method == "POST":
                        self.json(200, backend.device_set_current(act, self.read_json()))
                    elif path == "/api/v1/devices/heartbeat" and method == "POST":
                        self.json(200, backend.device_heartbeat(act, self.read_json()))
                    elif path == "/api/v1/alarms" and method == "GET":
                        band = params.get("band_serial", [None])[0]
                        self.json(200, backend.alarms_list(act, band))
                    elif path == "/api/v1/alarms" and method == "POST":
                        self.json(200, backend.alarm_create(act, self.read_json()))
                    elif path == "/api/v1/alarms/delete" and method == "POST":
                        self.json(200, backend.alarm_delete_by_server_id(act, self.read_json()))
                    elif re.fullmatch(r"/api/v1/alarms/\d+", path):
                        alarm_id = int(path.rsplit("/", 1)[1])
                        if method == "PUT":
                            self.json(200, backend.alarm_update(act, alarm_id, self.read_json()))
                        elif method == "DELETE":
                            self.json(200, backend.alarm_delete(act, alarm_id))
                        else:
                            raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
                    elif re.fullmatch(r"/api/v1/settings/([^/]+)", path):
                        band = re.fullmatch(r"/api/v1/settings/([^/]+)", path).group(1)
                        if method == "GET":
                            self.json(200, backend.settings_get(act, band))
                        elif method == "PUT":
                            self.json(200, backend.settings_put(act, band, self.read_json()))
                        else:
                            raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
                    elif path == "/api/v1/sync" and method == "POST":
                        self.json(200, backend.sync_post(act, self.read_json(), ip))
                    elif path == "/api/v1/sync" and method == "GET":
                        self.json(200, backend.sync_get(act, params))
                    elif path == "/api/v1/leaderboard" and method == "GET":
                        period = params.get("period", ["weekly"])[0]
                        metric = params.get("metric", ["steps"])[0]
                        try:
                            lim = int(params.get("limit", ["50"])[0])
                        except Exception:
                            lim = 50
                        self.json(200, backend.leaderboard(act, period, metric, lim))
                    elif path == "/api/v1/social/feed" and method == "GET":
                        try:
                            lim = int(params.get("limit", ["50"])[0])
                            off = int(params.get("offset", ["0"])[0])
                        except Exception:
                            lim, off = 50, 0
                        self.json(200, backend.social_feed(act, lim, off))
                    elif path == "/api/v1/social/posts" and method == "POST":
                        self.json(200, backend.social_create_post(act, self.read_json()))
                    elif re.fullmatch(r"/api/v1/social/posts/\d+/like", path) and method == "POST":
                        post_id = int(path.split("/")[-2])
                        self.json(200, backend.social_toggle_like(act, post_id))
                    elif re.fullmatch(r"/api/v1/social/posts/\d+/comments", path):
                        post_id = int(path.split("/")[-2])
                        if method == "GET":
                            self.json(200, backend.social_comments(act, post_id))
                        elif method == "POST":
                            self.json(200, backend.social_add_comment(act, post_id, self.read_json()))
                        else:
                            raise ApiError(405, "METHOD_NOT_ALLOWED", "method not allowed")
                    elif path == "/api/v1/dashboard" and method == "GET":
                        try:
                            days = int(params.get("days", ["7"])[0])
                        except Exception:
                            days = 7
                        self.json(200, backend.dashboard(act, days))
                    else:
                        raise ApiError(404, "NOT_FOUND", "app route not found")
                    return

                raise ApiError(404, "NOT_FOUND", "route not found")
            except ApiError as e:
                self.error(e.status, e.code, e.message)
            except Exception:
                self.error(500, "INTERNAL_ERROR", "Request failed")

    return Handler


def main():
    parser = argparse.ArgumentParser(description="Make Misfit Alive service")
    parser.add_argument("--host", default=os.environ.get("MISFIT_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("MISFIT_PORT", "8088")))
    parser.add_argument("--db", default=os.environ.get("MISFIT_DB", DEFAULT_DB))
    parser.add_argument("--public", action="store_true", help="public community mode: no admin UI, no activation endpoints")
    args = parser.parse_args()
    init_db(args.db, public=args.public)
    backend = Backend(args.db)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(backend, public_mode=args.public))
    print(f"[ready] Make Misfit Alive service mode={'public' if args.public else 'private'} on http://{args.host}:{args.port}  db={args.db}")
    if not args.public:
        print(f"[ready] Make Misfit Alive admin UI: http://127.0.0.1:{args.port}/admin")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[stop] shutting down")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
