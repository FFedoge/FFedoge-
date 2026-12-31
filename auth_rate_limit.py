"""SQLite-backed login throttling shared by Gunicorn workers on one instance.

The rate-limit database is operational state, not user memory. It may live on
the service's writable filesystem; if that filesystem is reset, throttling
state resets too. Production deployments should place it on durable storage.
"""
from __future__ import annotations

import math
import os
import sqlite3
import time
from pathlib import Path


WINDOW_SECONDS = 15 * 60
MAX_ATTEMPTS = 5


def _database_path() -> str:
    configured = (
        os.environ.get("FFEDOGE_RATE_LIMIT_DB")
        or os.environ.get("FFEDOGE_MEMORY_DB")
        or "data/ffedoge_login_rate_limit.sqlite3"
    )
    if configured == ":memory:":
        return configured
    path = Path(configured).expanduser()
    path.resolve().parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def record_login_attempt(client_key: str) -> tuple[bool, int]:
    """Record an attempt; return (allowed, retry_after_seconds)."""
    if not isinstance(client_key, str) or not client_key:
        raise ValueError("client_key is required")
    now = time.time()
    cutoff = now - WINDOW_SECONDS
    with sqlite3.connect(_database_path(), timeout=10) as db:
        db.execute("PRAGMA busy_timeout = 10000")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS login_attempts (
                client_key TEXT NOT NULL,
                attempted_at REAL NOT NULL
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_login_attempts_client_time
            ON login_attempts(client_key, attempted_at)
        """)
        db.execute("DELETE FROM login_attempts WHERE attempted_at <= ?", (cutoff,))
        db.execute(
            "INSERT INTO login_attempts(client_key, attempted_at) VALUES (?, ?)",
            (client_key, now),
        )
        row = db.execute("""
            SELECT COUNT(*) AS attempts, MIN(attempted_at) AS oldest
            FROM login_attempts WHERE client_key=?
        """, (client_key,)).fetchone()
        attempts, oldest = row
        db.commit()

    if attempts > MAX_ATTEMPTS:
        retry_after = max(1, math.ceil(WINDOW_SECONDS - (now - oldest)))
        return False, retry_after
    return True, 0


def clear_login_attempts(client_key: str) -> None:
    """Clear throttling history after a successful owner login."""
    with sqlite3.connect(_database_path(), timeout=10) as db:
        db.execute("PRAGMA busy_timeout = 10000")
        db.execute("DELETE FROM login_attempts WHERE client_key=?", (client_key,))
