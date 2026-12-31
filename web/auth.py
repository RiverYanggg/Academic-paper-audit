"""Lightweight multi-user authentication, scrypt password hashing, session helpers, and CLI admin tool.

Uses Python's standard library only (hashlib.scrypt, hmac, secrets).
CLI usage:
    python -m web.auth --data .local/web_data create-admin --username admin --password ...
    python -m web.auth --data .local/web_data create-user  --username alice --password ...
    python -m web.auth --data .local/web_data create-invite --max-uses 5 --days 7 --note "组内成员"
    python -m web.auth --data .local/web_data reset-password --username alice --password ...
    python -m web.auth --data .local/web_data list-users
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from .config import DEFAULT_DAILY_FULL_QUOTA, DEFAULT_DATA_DIR

COOKIE_NAME = "pa_session"
SESSION_TTL_SEC = 14 * 86400
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,31}$")
VALID_ROLES = ("admin", "member")
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def normalize_username(raw: Any) -> str:
    username = str(raw or "").strip().lower()
    if not USERNAME_RE.fullmatch(username):
        raise ValueError("用户名须为 3–32 位小写字母、数字、点、下划线或连字符，且以字母或数字开头")
    return username


def validate_password(raw: Any) -> str:
    pw = str(raw or "")
    if len(pw) < 8:
        raise ValueError("密码至少需要 8 位字符")
    if len(pw) > 128:
        raise ValueError("密码不能超过 128 位字符")
    return pw


def normalize_display_name(raw: Any, fallback: str) -> str:
    name = " ".join(str(raw or "").split())[:40].strip()
    return name or fallback


def hash_password(password: str) -> str:
    pw = validate_password(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        pw.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if not password or not stored:
        return False
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
    except ValueError:
        return False
    try:
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
    except ValueError:
        return False
    return hmac.compare_digest(actual, expected)


def new_session_token() -> tuple[str, str]:
    """Return `(raw_cookie_token, sha256_token_hash)`."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_session_token(raw)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_invite_code() -> str:
    return "INV-" + secrets.token_hex(4).upper() + "-" + secrets.token_hex(4).upper()


def public_user(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "enabled": bool(row.get("enabled", 1)),
        "daily_full_quota": int(row.get("daily_full_quota", DEFAULT_DAILY_FULL_QUOTA)),
        "created": row.get("created"),
        "last_login": row.get("last_login"),
    }


class LoginRateLimiter:
    """In-memory sliding-window limiter for failed login/register attempts."""

    def __init__(self, max_attempts: int = 10, window_sec: float = 300.0):
        self.max_attempts = max_attempts
        self.window_sec = window_sec
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float) -> deque[float]:
        dq = self._buckets.get(key)
        if dq is None:
            dq = deque()
            self._buckets[key] = dq
        cutoff = now - self.window_sec
        while dq and dq[0] < cutoff:
            dq.popleft()
        return dq

    def is_limited(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            dq = self._prune(key, now)
            return len(dq) >= self.max_attempts

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            dq = self._prune(key, now)
            dq.append(now)
            if len(self._buckets) > 4096:
                stale = [k for k, v in self._buckets.items() if not v or v[-1] < now - self.window_sec]
                for k in stale:
                    self._buckets.pop(k, None)

    def clear(self, key: str) -> None:
        with self._lock:
            self._buckets.pop(key, None)


def _cli(argv: list[str] | None = None) -> int:
    from .db import DB

    p = argparse.ArgumentParser(prog="python -m web.auth", description="Manage Academic Paper Audit Studio users & invites")
    p.add_argument("--data", type=Path, default=DEFAULT_DATA_DIR, help="Web Studio data directory")
    sub = p.add_subparsers(dest="cmd", required=True)

    for cmd_name, def_role in (("create-admin", "admin"), ("create-user", "member")):
        sp = sub.add_parser(cmd_name)
        sp.add_argument("--username", required=True)
        sp.add_argument("--display-name", default="")
        sp.add_argument("--password", default="")
        sp.add_argument("--quota", type=int, default=0 if def_role == "admin" else DEFAULT_DAILY_FULL_QUOTA)

    sp_pw = sub.add_parser("reset-password")
    sp_pw.add_argument("--username", required=True)
    sp_pw.add_argument("--password", default="")

    sp_inv = sub.add_parser("create-invite")
    sp_inv.add_argument("--max-uses", type=int, default=1)
    sp_inv.add_argument("--days", type=int, default=7)
    sp_inv.add_argument("--quota", type=int, default=DEFAULT_DAILY_FULL_QUOTA)
    sp_inv.add_argument("--role", choices=VALID_ROLES, default="member")
    sp_inv.add_argument("--note", default="")

    sub.add_parser("list-users")

    args = p.parse_args(argv)
    db = DB(args.data.expanduser().resolve() / "studio.db")
    try:
        if args.cmd in ("create-admin", "create-user"):
            uname = normalize_username(args.username)
            pw = args.password or getpass.getpass(f"Password for {uname}: ")
            pw_hash = hash_password(pw)
            role = "admin" if args.cmd == "create-admin" else "member"
            u = db.create_user(
                username=uname,
                display_name=normalize_display_name(args.display_name, uname),
                password_hash=pw_hash,
                role=role,
                daily_full_quota=max(0, int(args.quota)),
            )
            if role == "admin":
                claimed = db.assign_orphan_jobs(u["id"])
                if claimed:
                    print(f"Assigned {claimed} existing unowned job(s) to {uname}")
            print(f"Created {role} user: {u['username']} (id={u['id']})")
            return 0

        if args.cmd == "reset-password":
            uname = normalize_username(args.username)
            u = db.get_user_by_username(uname)
            if not u:
                raise SystemExit(f"User not found: {uname}")
            pw = args.password or getpass.getpass(f"New password for {uname}: ")
            db.update_user(u["id"], password_hash=hash_password(pw))
            db.delete_user_sessions(u["id"])
            print(f"Password reset and sessions revoked for {uname}")
            return 0

        if args.cmd == "create-invite":
            exp = time.time() + max(1, int(args.days)) * 86400 if args.days > 0 else None
            inv = db.create_invite(
                code=new_invite_code(),
                role=args.role,
                daily_full_quota=max(0, int(args.quota)),
                max_uses=max(1, int(args.max_uses)),
                note=str(args.note or "")[:120],
                created_by="cli",
                expires=exp,
            )
            print(f"Invite code: {inv['code']} (role={inv['role']}, max_uses={inv['max_uses']}, quota={inv['daily_full_quota']})")
            return 0

        if args.cmd == "list-users":
            rows = db.list_users()
            if not rows:
                print("(no users)")
            for r in rows:
                st = "enabled" if r["enabled"] else "disabled"
                print(f"{r['id']}  {r['username']:<18}  {r['role']:<6}  {st:<8}  quota={r['daily_full_quota']}  {r['display_name']}")
            return 0
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
