"""Tiny SQLite storage for chat sessions.

A connection per operation keeps things thread-safe: the agent runs in a
worker thread and never shares a connection with the request handlers.
"""

from __future__ import annotations

import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

DEFAULT_DB = "data/zabbot.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    username   TEXT NOT NULL,
    title      TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
"""


class Storage:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or os.environ.get("ZABBOT_DB", DEFAULT_DB))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    # --- sessions -------------------------------------------------

    def create_session(self, username: str, title: str) -> str:
        session_id = uuid.uuid4().hex
        now = int(time.time())
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sessions (id, username, title, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (session_id, username, title[:80] or "Новый чат", now, now),
            )
        return session_id

    def list_sessions(self, username: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, title, updated_at FROM sessions"
                " WHERE username = ? ORDER BY updated_at DESC LIMIT ?",
                (username, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_session(self, username: str, session_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, title, updated_at FROM sessions"
                " WHERE id = ? AND username = ?",
                (session_id, username),
            ).fetchone()
        return dict(row) if row else None

    def rename_session(self, username: str, session_id: str, title: str) -> bool:
        cleaned = title.strip()[:80] or "Без названия"
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE sessions SET title = ? WHERE id = ? AND username = ?",
                (cleaned, session_id, username),
            )
            return cursor.rowcount > 0

    def get_messages(self, username: str, session_id: str) -> list[dict[str, Any]] | None:
        with self._connect() as conn:
            owner = conn.execute(
                "SELECT username FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if owner is None or owner["username"] != username:
                return None
            rows = conn.execute(
                "SELECT role, content, created_at FROM messages"
                " WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_session(self, username: str, session_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM sessions WHERE id = ? AND username = ?",
                (session_id, username),
            )
            return cursor.rowcount > 0

    # --- messages -------------------------------------------------

    def add_message(self, session_id: str, role: str, content: str) -> None:
        now = int(time.time())
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO messages (session_id, role, content, created_at)"
                " VALUES (?, ?, ?, ?)",
                (session_id, role, content, now),
            )
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id)
            )
