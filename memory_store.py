"""SQLite-backed, provider-independent memory for FFEDOGE.

This module has no AI-provider dependency. It stores only records explicitly
submitted by the caller; it never silently captures prompts or secrets.
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


class MemoryStore:
    """Small, transaction-safe SQLite store for memories, history and checkpoints."""

    def __init__(self, db_path: str | os.PathLike[str] | None = None):
        configured = db_path or os.environ.get("FFEDOGE_MEMORY_DB", "data/ffedoge_memory.sqlite3")
        expanded = Path(configured).expanduser() if str(configured) != ":memory:" else None
        self.db_path = str(expanded) if expanded is not None else ":memory:"
        if expanded is not None:
            expanded.resolve().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        return conn

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS memory_items (
                    id TEXT PRIMARY KEY,
                    project TEXT NOT NULL DEFAULT 'general',
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    source TEXT,
                    confidence TEXT NOT NULL DEFAULT 'user-provided',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0,1))
                );
                CREATE INDEX IF NOT EXISTS idx_memory_project_kind
                    ON memory_items(project, kind, archived, updated_at);
                CREATE TABLE IF NOT EXISTS conversation_messages (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    project TEXT NOT NULL DEFAULT 'general',
                    role TEXT NOT NULL CHECK (role IN ('user','assistant','system','tool')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_conversation
                    ON conversation_messages(conversation_id, created_at);
                CREATE TABLE IF NOT EXISTS task_checkpoints (
                    id TEXT PRIMARY KEY,
                    project TEXT NOT NULL,
                    task TEXT NOT NULL,
                    status TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    next_action TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_checkpoint_project
                    ON task_checkpoints(project, created_at);
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                INSERT OR REPLACE INTO schema_meta(key, value)
                    VALUES ('schema_version', '1');
            """)
        if self.db_path != ":memory:":
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass

    @staticmethod
    def _required(value: str, field: str, limit: int = 100_000) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} is required")
        value = value.strip()
        if len(value) > limit:
            raise ValueError(f"{field} exceeds {limit} characters")
        return value

    def save_memory(
        self, *, project: str = "general", kind: str, title: str,
        content: str, tags: list[str] | None = None, source: str | None = None,
        confidence: str = "user-provided", record_id: str | None = None
    ) -> dict[str, Any]:
        project = self._required(project, "project", 200)
        kind = self._required(kind, "kind", 80)
        title = self._required(title, "title", 500)
        content = self._required(content, "content")
        confidence = self._required(confidence, "confidence", 80)
        if tags is None:
            tags = []
        if not isinstance(tags, list) or any(not isinstance(t, str) or not t.strip() or len(t) > 80 for t in tags):
            raise ValueError("tags must be a list of non-empty strings (maximum 80 characters each)")
        tags = list(dict.fromkeys(t.strip() for t in tags))
        if source is not None:
            source = self._required(source, "source", 500)
        now = _now()
        item_id = record_id or str(uuid.uuid4())
        with self._connect() as db:
            db.execute("""
                INSERT INTO memory_items
                (id,project,kind,title,content,tags_json,source,confidence,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    project=excluded.project, kind=excluded.kind, title=excluded.title,
                    content=excluded.content, tags_json=excluded.tags_json,
                    source=excluded.source, confidence=excluded.confidence,
                    updated_at=excluded.updated_at, archived=0
            """, (item_id, project, kind, title, content, _json(tags), source,
                  confidence, now, now))
        return self.get_memory(item_id)

    def get_memory(self, record_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM memory_items WHERE id=?", (record_id,)).fetchone()
        if row is None:
            raise KeyError(record_id)
        item = dict(row)
        item["tags"] = json.loads(item.pop("tags_json"))
        item["archived"] = bool(item["archived"])
        return item

    def search(self, query: str, *, project: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        query = self._required(query, "query", 500)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100")
        terms = [part for part in query.split() if part]
        if not terms:
            return []
        where = ["archived=0"] + ["(title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')"] * len(terms)
        args: list[Any] = []
        for term in terms:
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            args.extend([f"%{escaped}%", f"%{escaped}%"])
        if project is not None:
            where.append("project=?")
            args.append(self._required(project, "project", 200))
        args.append(limit)
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM memory_items WHERE " + " AND ".join(where) +
                " ORDER BY updated_at DESC LIMIT ?", args
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["tags"] = json.loads(item.pop("tags_json"))
            item["archived"] = bool(item["archived"])
            results.append(item)
        return results

    def archive_memory(self, record_id: str) -> bool:
        with self._connect() as db:
            cur = db.execute("UPDATE memory_items SET archived=1, updated_at=? WHERE id=?",
                             (_now(), record_id))
        return cur.rowcount == 1

    def record_message(self, conversation_id: str, role: str, content: str,
                       *, project: str = "general") -> dict[str, Any]:
        conversation_id = self._required(conversation_id, "conversation_id", 200)
        if not isinstance(role, str) or role not in {"user", "assistant", "system", "tool"}:
            raise ValueError("unsupported message role")
        content = self._required(content, "content")
        project = self._required(project, "project", 200)
        item = {"id": str(uuid.uuid4()), "conversation_id": conversation_id,
                "project": project, "role": role, "content": content, "created_at": _now()}
        with self._connect() as db:
            db.execute("""INSERT INTO conversation_messages
                (id,conversation_id,project,role,content,created_at) VALUES (?,?,?,?,?,?)""",
                tuple(item.values()))
        return item

    def get_conversation(self, conversation_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        conversation_id = self._required(conversation_id, "conversation_id", 200)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
            raise ValueError("limit must be an integer between 1 and 500")
        with self._connect() as db:
            rows = db.execute("""SELECT * FROM conversation_messages
                WHERE conversation_id=?
                ORDER BY created_at DESC, rowid DESC LIMIT ?""",
                (conversation_id, limit)).fetchall()
        return [dict(row) for row in reversed(rows)]

    def save_checkpoint(self, *, project: str, task: str, status: str,
                        state: dict[str, Any], next_action: str = "") -> dict[str, Any]:
        project = self._required(project, "project", 200)
        task = self._required(task, "task", 500)
        status = self._required(status, "status", 80)
        if not isinstance(state, dict):
            raise ValueError("state must be a dictionary")
        if not isinstance(next_action, str) or len(next_action) > 2000:
            raise ValueError("next_action must be a string of at most 2000 characters")
        item = {"id": str(uuid.uuid4()), "project": project, "task": task,
                "status": status, "state": state, "next_action": next_action,
                "created_at": _now()}
        with self._connect() as db:
            db.execute("""INSERT INTO task_checkpoints
                (id,project,task,status,state_json,next_action,created_at)
                VALUES (?,?,?,?,?,?,?)""",
                (item["id"], project, task, status, _json(state), next_action, item["created_at"]))
        return item

    def latest_checkpoint(self, project: str) -> dict[str, Any] | None:
        project = self._required(project, "project", 200)
        with self._connect() as db:
            row = db.execute("""SELECT * FROM task_checkpoints
                WHERE project=? ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                (project,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["state"] = json.loads(item.pop("state_json"))
        return item

    def backup_to(self, destination: str | os.PathLike[str]) -> str:
        """Create a consistent SQLite backup using SQLite's online backup API."""
        target = Path(destination).expanduser().resolve()
        if self.db_path != ":memory:" and target == Path(self.db_path).expanduser().resolve():
            raise ValueError("backup destination must differ from the live database")
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as source, sqlite3.connect(str(target)) as backup:
            source.backup(backup)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        return str(target)
