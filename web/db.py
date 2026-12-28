"""SQLite persistence (WAL mode) for jobs, finding triage notes, and Q&A chat messages."""
from __future__ import annotations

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
    online INT NOT NULL DEFAULT 0,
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

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    fp TEXT,
    fp_title TEXT,
    state TEXT NOT NULL DEFAULT 'done',
    ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created DESC);
CREATE INDEX IF NOT EXISTS idx_chat_job ON chat_messages(job_id, id);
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
        try:
            path.chmod(0o600)
        except OSError:
            pass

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
            int(bool(rec.get("online", False))),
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
            self.c.execute("DELETE FROM chat_messages WHERE job_id=?", (job_id,))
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

    def list_chat(self, job_id: str) -> list[dict[str, Any]]:
        return self.all(
            "SELECT id, role, text, fp, fp_title, state, ts FROM chat_messages WHERE job_id=? ORDER BY id",
            job_id,
        )

    def close(self) -> None:
        with self.lock:
            self.c.close()
