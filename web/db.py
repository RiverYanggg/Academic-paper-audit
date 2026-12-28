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
    error TEXT NOT NULL DEFAULT ''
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
                state, stage, created, started, finished, error
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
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
        )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM jobs WHERE id=?", job_id)

    def list_jobs(self) -> list[dict[str, Any]]:
        return self.all("SELECT * FROM jobs ORDER BY created DESC")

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
