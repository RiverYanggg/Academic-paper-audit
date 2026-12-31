"""SQLite persistence (WAL mode) for jobs, finding triage notes, and Q&A chat messages."""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    pdf_sha256 TEXT NOT NULL DEFAULT '',
    pages INT NOT NULL DEFAULT 0,
    scanned_warning INT NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'upload',
    benchmark_id TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'full',
    harness TEXT NOT NULL DEFAULT 'program_only',
    model TEXT NOT NULL DEFAULT '',
    online INT NOT NULL DEFAULT 1,
    state TEXT NOT NULL DEFAULT 'queued',
    stage TEXT NOT NULL DEFAULT 'queued',
    created REAL NOT NULL,
    started REAL,
    finished REAL,
    error TEXT NOT NULL DEFAULT '',
    owner_id TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'member',
    enabled INT NOT NULL DEFAULT 1,
    daily_full_quota INT NOT NULL DEFAULT 10,
    created REAL NOT NULL,
    last_login REAL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created REAL NOT NULL,
    expires REAL NOT NULL,
    last_seen REAL NOT NULL,
    user_agent TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS invite_codes (
    code TEXT PRIMARY KEY,
    role TEXT NOT NULL DEFAULT 'member',
    daily_full_quota INT NOT NULL DEFAULT 10,
    max_uses INT NOT NULL DEFAULT 1,
    used_count INT NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    expires REAL
);

CREATE TABLE IF NOT EXISTS finding_triage (
    job_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    note TEXT NOT NULL DEFAULT '',
    updated REAL NOT NULL,
    PRIMARY KEY (job_id, fingerprint)
);

CREATE TABLE IF NOT EXISTS chat_sessions (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '新对话',
    created REAL NOT NULL,
    updated REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    fp TEXT,
    fp_title TEXT,
    state TEXT NOT NULL DEFAULT 'done',
    ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS attestations (
    job_id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    updated REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created DESC);
CREATE INDEX IF NOT EXISTS idx_chat_job ON chat_messages(job_id, id);
CREATE INDEX IF NOT EXISTS idx_chat_sessions_job ON chat_sessions(job_id, updated DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires);
"""


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.c = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.execute("PRAGMA foreign_keys=ON")
        self.c.executescript(SCHEMA)
        self._migrate_chat_sessions()
        self._migrate_multiuser()
        try:
            path.chmod(0o600)
        except OSError:
            pass

    def _migrate_chat_sessions(self) -> None:
        """Idempotently add chat_messages.session_id and backfill legacy rows into a session."""
        with self.lock:
            cols = {r[1] for r in self.c.execute("PRAGMA table_info(chat_messages)").fetchall()}
            if "session_id" not in cols:
                self.c.execute("ALTER TABLE chat_messages ADD COLUMN session_id TEXT NOT NULL DEFAULT ''")
            self.c.execute("CREATE INDEX IF NOT EXISTS idx_chat_session ON chat_messages(job_id, session_id, id)")

            legacy_jobs = [
                r[0]
                for r in self.c.execute(
                    "SELECT DISTINCT job_id FROM chat_messages WHERE session_id=''"
                ).fetchall()
            ]
            now = time.time()
            for jid in legacy_jobs:
                sid = f"s_{jid[:8]}_0"
                agg = self.c.execute(
                    "SELECT MIN(ts) AS min_ts, MAX(ts) AS max_ts FROM chat_messages WHERE job_id=? AND session_id=''",
                    (jid,),
                ).fetchone()
                first_user = self.c.execute(
                    "SELECT text FROM chat_messages WHERE job_id=? AND session_id='' AND role='user' ORDER BY id LIMIT 1",
                    (jid,),
                ).fetchone()
                raw_title = (first_user["text"].strip() if first_user and first_user["text"] else "")
                title = " ".join(raw_title.split())[:24] or "历史对话"
                created = float(agg["min_ts"]) if agg and agg["min_ts"] is not None else now
                updated = float(agg["max_ts"]) if agg and agg["max_ts"] is not None else created
                self.c.execute(
                    "INSERT OR IGNORE INTO chat_sessions(id, job_id, title, created, updated) VALUES(?,?,?,?,?)",
                    (sid, jid, title, created, updated),
                )
                self.c.execute(
                    "UPDATE chat_messages SET session_id=? WHERE job_id=? AND session_id=''",
                    (sid, jid),
                )

    def _migrate_multiuser(self) -> None:
        """Idempotently add jobs.owner_id for multi-user tenancy."""
        with self.lock:
            cols = {r[1] for r in self.c.execute("PRAGMA table_info(jobs)").fetchall()}
            if "owner_id" not in cols:
                self.c.execute("ALTER TABLE jobs ADD COLUMN owner_id TEXT NOT NULL DEFAULT ''")
            self.c.execute("CREATE INDEX IF NOT EXISTS idx_jobs_owner ON jobs(owner_id, created DESC)")

    def all(self, query: str, *args: Any) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.c.execute(query, args).fetchall()]

    def one(self, query: str, *args: Any) -> dict[str, Any] | None:
        rows = self.all(query, *args)
        return rows[0] if rows else None

    def run(self, query: str, *args: Any) -> int:
        with self.lock:
            cur = self.c.execute(query, args)
            return cur.rowcount

    def insert_id(self, query: str, *args: Any) -> int:
        with self.lock:
            cur = self.c.execute(query, args)
            return int(cur.lastrowid)

    def create_job(self, rec: dict[str, Any]) -> None:
        self.run(
            """INSERT INTO jobs(
                id, title, filename, pdf_sha256, pages, scanned_warning,
                source, benchmark_id, mode, harness, model, online,
                state, stage, created, started, finished, error, owner_id
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            rec["id"],
            rec["title"],
            rec["filename"],
            rec.get("pdf_sha256", ""),
            int(rec.get("pages", 0)),
            int(bool(rec.get("scanned_warning", False))),
            rec.get("source", "upload"),
            rec.get("benchmark_id", ""),
            rec.get("mode", "full"),
            rec.get("harness", "program_only"),
            rec.get("model", ""),
            int(bool(rec.get("online", True))),
            rec.get("state", "queued"),
            rec.get("stage", "queued"),
            float(rec.get("created", time.time())),
            rec.get("started"),
            rec.get("finished"),
            rec.get("error", ""),
            str(rec.get("owner_id") or ""),
        )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM jobs WHERE id=?", job_id)

    def list_jobs(self, owner_id: str | None = None) -> list[dict[str, Any]]:
        if owner_id is not None:
            return self.all("SELECT * FROM jobs WHERE owner_id=? ORDER BY created DESC", owner_id)
        return self.all("SELECT * FROM jobs ORDER BY created DESC")

    def count_user_active_jobs(self, owner_id: str) -> int:
        row = self.one(
            "SELECT COUNT(*) AS n FROM jobs WHERE owner_id=? AND state IN ('queued', 'running')",
            owner_id,
        )
        return int(row["n"]) if row else 0

    def count_user_recent_full_jobs(self, owner_id: str, since_ts: float) -> int:
        row = self.one(
            "SELECT COUNT(*) AS n FROM jobs WHERE owner_id=? AND mode='full' AND source != 'precomputed' AND created >= ?",
            owner_id,
            float(since_ts),
        )
        return int(row["n"]) if row else 0

    def assign_orphan_jobs(self, owner_id: str) -> int:
        return self.run("UPDATE jobs SET owner_id=? WHERE owner_id=''", owner_id)

    # ------------------------------------------------------------ Users / Sessions / Invites
    def count_users(self) -> int:
        row = self.one("SELECT COUNT(*) AS n FROM users")
        return int(row["n"]) if row else 0

    def create_user(
        self,
        *,
        username: str,
        display_name: str,
        password_hash: str,
        role: str = "member",
        daily_full_quota: int = 10,
    ) -> dict[str, Any]:
        uid = "u_" + secrets.token_hex(6)
        now = time.time()
        self.run(
            """INSERT INTO users(id, username, display_name, password_hash, role, enabled, daily_full_quota, created, last_login)
               VALUES(?,?,?,?,?,1,?,?,NULL)""",
            uid,
            username,
            display_name,
            password_hash,
            role,
            int(daily_full_quota),
            now,
        )
        return self.get_user(uid) or {}

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM users WHERE id=?", user_id)

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM users WHERE username=?", username.strip().lower())

    def list_users(self) -> list[dict[str, Any]]:
        return self.all(
            """SELECT u.*,
                      (SELECT COUNT(*) FROM jobs j WHERE j.owner_id = u.id) AS job_count
               FROM users u
               ORDER BY CASE WHEN u.role='admin' THEN 0 ELSE 1 END, u.created ASC"""
        )

    def update_user(self, user_id: str, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [user_id]
        self.run(f"UPDATE users SET {cols} WHERE id=?", *vals)

    def create_session(self, user_id: str, token_hash: str, ttl_sec: float, user_agent: str = "") -> None:
        now = time.time()
        self.run(
            "INSERT INTO sessions(token_hash, user_id, created, expires, last_seen, user_agent) VALUES(?,?,?,?,?,?)",
            token_hash,
            user_id,
            now,
            now + float(ttl_sec),
            now,
            (user_agent or "")[:200],
        )

    def get_session_user(self, token_hash: str) -> dict[str, Any] | None:
        now = time.time()
        row = self.one(
            """SELECT u.*, s.expires AS session_expires
               FROM sessions s
               JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = ? AND s.expires > ? AND u.enabled = 1""",
            token_hash,
            now,
        )
        if row:
            self.run("UPDATE sessions SET last_seen=? WHERE token_hash=?", now, token_hash)
        return row

    def delete_session(self, token_hash: str) -> None:
        self.run("DELETE FROM sessions WHERE token_hash=?", token_hash)

    def delete_user_sessions(self, user_id: str, *, except_hash: str | None = None) -> None:
        if except_hash:
            self.run("DELETE FROM sessions WHERE user_id=? AND token_hash != ?", user_id, except_hash)
        else:
            self.run("DELETE FROM sessions WHERE user_id=?", user_id)

    def prune_sessions(self) -> int:
        return self.run("DELETE FROM sessions WHERE expires <= ?", time.time())

    def create_invite(
        self,
        *,
        code: str,
        role: str = "member",
        daily_full_quota: int = 10,
        max_uses: int = 1,
        note: str = "",
        created_by: str = "",
        expires: float | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        self.run(
            """INSERT INTO invite_codes(code, role, daily_full_quota, max_uses, used_count, note, created_by, created, expires)
               VALUES(?,?,?,?,0,?,?,?,?)""",
            code,
            role,
            int(daily_full_quota),
            int(max_uses),
            note,
            created_by,
            now,
            expires,
        )
        return self.get_invite(code) or {}

    def get_invite(self, code: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM invite_codes WHERE code=?", code.strip().upper())

    def list_invites(self) -> list[dict[str, Any]]:
        return self.all("SELECT * FROM invite_codes ORDER BY created DESC")

    def consume_invite(self, code: str) -> dict[str, Any] | None:
        """Atomically verify and increment used_count on a valid invite code."""
        now = time.time()
        norm_code = code.strip().upper()
        with self.lock:
            row = self.c.execute("SELECT * FROM invite_codes WHERE code=?", (norm_code,)).fetchone()
            if not row:
                return None
            d = dict(row)
            if d["expires"] is not None and float(d["expires"]) <= now:
                return None
            if int(d["used_count"]) >= int(d["max_uses"]):
                return None
            self.c.execute("UPDATE invite_codes SET used_count = used_count + 1 WHERE code=?", (norm_code,))
            return d

    def delete_invite(self, code: str) -> int:
        return self.run("DELETE FROM invite_codes WHERE code=?", code.strip().upper())

    def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [job_id]
        self.run(f"UPDATE jobs SET {cols} WHERE id=?", *vals)

    def delete_job(self, job_id: str) -> None:
        with self.lock:
            self.c.execute("DELETE FROM finding_triage WHERE job_id=?", (job_id,))
            self.c.execute("DELETE FROM attestations WHERE job_id=?", (job_id,))
            self.c.execute("DELETE FROM chat_messages WHERE job_id=?", (job_id,))
            self.c.execute("DELETE FROM chat_sessions WHERE job_id=?", (job_id,))
            self.c.execute("DELETE FROM jobs WHERE id=?", (job_id,))

    def get_triage(self, job_id: str) -> dict[str, dict[str, Any]]:
        rows = self.all("SELECT fingerprint, status, note, updated FROM finding_triage WHERE job_id=?", job_id)
        return {
            r["fingerprint"]: {"status": r["status"], "note": r["note"], "updated": r["updated"]}
            for r in rows
        }

    def set_triage(self, job_id: str, fingerprint: str, status: str, note: str) -> dict[str, dict[str, Any]]:
        self.run(
            """INSERT INTO finding_triage(job_id, fingerprint, status, note, updated)
               VALUES(?,?,?,?,?)
               ON CONFLICT(job_id, fingerprint) DO UPDATE SET
                   status=excluded.status,
                   note=excluded.note,
                   updated=excluded.updated""",
            job_id,
            fingerprint,
            status,
            note,
            time.time(),
        )
        return self.get_triage(job_id)

    def get_attest(self, job_id: str) -> dict[str, Any] | None:
        row = self.one("SELECT state FROM attestations WHERE job_id=?", job_id)
        if not row:
            return None
        try:
            return json.loads(row["state"])
        except (TypeError, ValueError):
            return None

    def set_attest(self, job_id: str, state: dict[str, Any]) -> None:
        self.run(
            """INSERT INTO attestations(job_id, state, updated) VALUES(?,?,?)
               ON CONFLICT(job_id) DO UPDATE SET state=excluded.state, updated=excluded.updated""",
            job_id,
            json.dumps(state, ensure_ascii=False),
            time.time(),
        )

    def list_chat_sessions(self, job_id: str) -> list[dict[str, Any]]:
        return self.all(
            """SELECT s.id, s.job_id, s.title, s.created, s.updated,
                      COUNT(m.id) AS message_count
               FROM chat_sessions s
               LEFT JOIN chat_messages m ON m.session_id = s.id AND m.job_id = s.job_id
               WHERE s.job_id = ?
               GROUP BY s.id
               ORDER BY s.updated DESC, s.created DESC""",
            job_id,
        )

    def get_chat_session(self, job_id: str, session_id: str) -> dict[str, Any] | None:
        return self.one(
            "SELECT id, job_id, title, created, updated FROM chat_sessions WHERE job_id=? AND id=?",
            job_id,
            session_id,
        )

    def create_chat_session(self, job_id: str, title: str = "新对话") -> dict[str, Any]:
        sid = "s_" + secrets.token_hex(6)
        now = time.time()
        clean_title = (title or "").strip()[:60] or "新对话"
        self.run(
            "INSERT INTO chat_sessions(id, job_id, title, created, updated) VALUES(?,?,?,?,?)",
            sid,
            job_id,
            clean_title,
            now,
            now,
        )
        return {"id": sid, "job_id": job_id, "title": clean_title, "message_count": 0, "created": now, "updated": now}

    def touch_chat_session(self, session_id: str, title: str | None = None) -> None:
        now = time.time()
        if title is not None:
            clean_title = title.strip()[:60] or "新对话"
            self.run("UPDATE chat_sessions SET title=?, updated=? WHERE id=?", clean_title, now, session_id)
        else:
            self.run("UPDATE chat_sessions SET updated=? WHERE id=?", now, session_id)

    def delete_chat_session(self, job_id: str, session_id: str) -> int:
        with self.lock:
            self.c.execute("DELETE FROM chat_messages WHERE job_id=? AND session_id=?", (job_id, session_id))
            cur = self.c.execute("DELETE FROM chat_sessions WHERE job_id=? AND id=?", (job_id, session_id))
            return cur.rowcount

    def list_chat(self, job_id: str, session_id: str | None = None) -> list[dict[str, Any]]:
        if session_id is not None:
            return self.all(
                "SELECT id, session_id, role, text, fp, fp_title, state, ts FROM chat_messages WHERE job_id=? AND session_id=? ORDER BY id",
                job_id,
                session_id,
            )
        return self.all(
            "SELECT id, session_id, role, text, fp, fp_title, state, ts FROM chat_messages WHERE job_id=? ORDER BY id",
            job_id,
        )

    def close(self) -> None:
        with self.lock:
            self.c.close()
