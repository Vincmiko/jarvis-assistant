"""Persistent SQLite memory for J.A.R.V.I.S. notes and cross-session context."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import get_config_dir


class JarvisMemory:
    """Stores durable user notes and recent conversation highlights in SQLite."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (get_config_dir() / "memory.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT UNIQUE NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS transcript_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    device TEXT DEFAULT 'windows',
                    created_at TEXT NOT NULL
                );
                """
            )

    def remember(self, key: str, content: str, tags: str = "") -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notes (key, content, tags, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    content = excluded.content,
                    tags = excluded.tags,
                    updated_at = excluded.updated_at
                """,
                (key.strip(), content.strip(), tags.strip(), now),
            )
        return {"ok": True, "key": key.strip(), "updated_at": now}

    def recall(self, query: str = "", limit: int = 15) -> list[dict[str, Any]]:
        q = query.strip()
        with self._connect() as conn:
            if not q:
                rows = conn.execute(
                    "SELECT key, content, tags, updated_at FROM notes ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                like = f"%{q}%"
                rows = conn.execute(
                    """
                    SELECT key, content, tags, updated_at FROM notes
                    WHERE key LIKE ? OR content LIKE ? OR tags LIKE ?
                    ORDER BY updated_at DESC LIMIT ?
                    """,
                    (like, like, like, limit),
                ).fetchall()
        return [dict(r) for r in rows]

    def forget(self, key: str) -> dict[str, Any]:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM notes WHERE key = ?", (key.strip(),))
        return {"ok": True, "deleted": cur.rowcount}

    def log_turn(self, role: str, text: str, device: str = "windows") -> None:
        if not text or not text.strip():
            return
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO transcript_log (role, text, device, created_at) VALUES (?, ?, ?, ?)",
                (role, text.strip(), device, now),
            )

    def recent_turns(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, text, device, created_at FROM transcript_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return list(reversed([dict(r) for r in rows]))

    def build_context_summary(self, max_notes: int = 10) -> str:
        notes = self.recall(limit=max_notes)
        if not notes:
            return ""
        lines = ["Saved user memory notes:"]
        for n in notes:
            lines.append(f"- {n['key']}: {n['content']}")
        return "\n".join(lines)
