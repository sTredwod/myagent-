"""Local, private chat history stored in the application's SQLite database."""
from __future__ import annotations

import json
from contextlib import contextmanager
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from hardware_doctor.core.paths import get_database_path


class ChatHistoryStore:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else get_database_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=20)
        connection.row_factory = sqlite3.Row
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    tools_used TEXT NOT NULL DEFAULT '[]',
                    mode_label TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )"""
            )

    def append(
        self,
        role: str,
        content: str,
        tools_used: tuple[str, ...] | list[str] = (),
        mode_label: str = "",
    ) -> str:
        if role not in {"user", "assistant"}:
            raise ValueError(f"Unsupported chat role: {role}")
        created_at = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._connection() as connection:
            connection.execute(
                """INSERT INTO chat_messages(role, content, tools_used, mode_label, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    role,
                    content,
                    json.dumps(list(tools_used), ensure_ascii=False),
                    mode_label,
                    created_at,
                ),
            )
        return created_at

    def load(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT role, content, tools_used, mode_label, created_at
                   FROM chat_messages ORDER BY id DESC LIMIT ?""",
                (max(1, int(limit)),),
            ).fetchall()
        messages: list[dict[str, Any]] = []
        for row in reversed(rows):
            try:
                tools = json.loads(row["tools_used"] or "[]")
            except json.JSONDecodeError:
                tools = []
            messages.append(
                {
                    "role": row["role"],
                    "content": row["content"],
                    "tools_used": tuple(str(item) for item in tools),
                    "mode_label": row["mode_label"] or "",
                    "created_at": row["created_at"],
                }
            )
        return messages

    def clear(self) -> None:
        with self._connection() as connection:
            connection.execute("DELETE FROM chat_messages")
