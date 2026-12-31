"""PostgreSQL implementation of FFEDOGE's provider-independent memory store."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from memory_store import DEFAULT_WORKSPACE, MemoryStore


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_rows(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    for key, value in result.items():
        if isinstance(value, datetime):
            result[key] = value.isoformat(timespec="seconds")
    if "tags_json" in result:
        result["tags"] = result.pop("tags_json")
    if "archived" in result:
        result["archived"] = bool(result["archived"])
    if "state_json" in result:
        result["state"] = result.pop("state_json")
    return result


class PostgresMemoryStore:
    """Postgres-backed store with the same public contract as MemoryStore."""

    def __init__(self, database_url: str | None = None):
        self.database_url = database_url or os.environ.get("DATABASE_URL")
        if not self.database_url:
            raise RuntimeError("DATABASE_URL is required for the Postgres memory backend")
        self._initialize()

    def _connect(self):
        return psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=10)

    def _initialize(self):
        with self._connect() as db:
            row = db.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()
            if not row or str(row["value"]) != "2":
                raise RuntimeError("Postgres memory schema is missing or unsupported; apply migrations first")

    @staticmethod
    def _required(value: str, field: str, limit: int = 100_000) -> str:
        return MemoryStore._required(value, field, limit)

    @classmethod
    def _workspace(cls, workspace: str) -> str:
        return MemoryStore._workspace(workspace)

    def save_memory(
        self, *, workspace: str = DEFAULT_WORKSPACE, project: str = "general",
        kind: str, title: str, content: str, tags: list[str] | None = None,
        source: str | None = None, confidence: str = "user-provided",
        record_id: str | None = None
    ) -> dict[str, Any]:
        workspace = self._workspace(workspace)
        project = self._required(project, "project", 200)
        kind = self._required(kind, "kind", 80)
        title = self._required(title, "title", 500)
        content = self._required(content, "content")
        confidence = self._required(confidence, "confidence", 80)
        tags = [] if tags is None else tags
        if not isinstance(tags, list) or any(not isinstance(t, str) or not t.strip() or len(t) > 80 for t in tags):
            raise ValueError("tags must be a list of non-empty strings (maximum 80 characters each)")
        tags = list(dict.fromkeys(t.strip() for t in tags))
        if source is not None:
            source = self._required(source, "source", 500)
        if record_id is not None:
            record_id = self._required(record_id, "record_id", 200)
        item_id, now = record_id or str(uuid.uuid4()), _now()
        with self._connect() as db:
            cur = db.execute("""
                INSERT INTO memory_items
                (id,workspace,project,kind,title,content,tags_json,source,confidence,created_at,updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(id) DO UPDATE SET
                    project=EXCLUDED.project, kind=EXCLUDED.kind, title=EXCLUDED.title,
                    content=EXCLUDED.content, tags_json=EXCLUDED.tags_json,
                    source=EXCLUDED.source, confidence=EXCLUDED.confidence,
                    updated_at=EXCLUDED.updated_at, archived=FALSE
                WHERE memory_items.workspace=EXCLUDED.workspace
            """, (item_id, workspace, project, kind, title, content, Jsonb(tags),
                  source, confidence, now, now))
            if cur.rowcount != 1:
                raise ValueError("record ID already belongs to another workspace")
        return self.get_memory(item_id, workspace=workspace)

    def get_memory(self, record_id: str, *, workspace: str = DEFAULT_WORKSPACE) -> dict[str, Any]:
        workspace = self._workspace(workspace)
        record_id = self._required(record_id, "record_id", 200)
        with self._connect() as db:
            row = db.execute("SELECT * FROM memory_items WHERE id=%s AND workspace=%s",
                             (record_id, workspace)).fetchone()
        if row is None:
            raise KeyError(record_id)
        return _iso_rows(row)

    def search(self, query: str, *, workspace: str = DEFAULT_WORKSPACE,
               project: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        workspace = self._workspace(workspace)
        query = self._required(query, "query", 500)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100")
        terms = [part for part in query.split() if part]
        if not terms:
            return []
        clauses, args = ["archived=FALSE", "workspace=%s"], [workspace]
        for term in terms:
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("(title ILIKE %s ESCAPE '\\\\' OR content ILIKE %s ESCAPE '\\\\')")
            args.extend([f"%{escaped}%", f"%{escaped}%"])
        if project is not None:
            clauses.append("project=%s")
            args.append(self._required(project, "project", 200))
        args.append(limit)
        with self._connect() as db:
            rows = db.execute("SELECT * FROM memory_items WHERE " + " AND ".join(clauses) +
                              " ORDER BY updated_at DESC,id DESC LIMIT %s", args).fetchall()
        return [_iso_rows(row) for row in rows]

    def archive_memory(self, record_id: str, *, workspace: str = DEFAULT_WORKSPACE) -> bool:
        workspace = self._workspace(workspace)
        record_id = self._required(record_id, "record_id", 200)
        with self._connect() as db:
            cur = db.execute("UPDATE memory_items SET archived=TRUE,updated_at=%s WHERE id=%s AND workspace=%s",
                             (_now(), record_id, workspace))
        return cur.rowcount == 1

    def record_message(self, conversation_id: str, role: str, content: str, *,
                       workspace: str = DEFAULT_WORKSPACE, project: str = "general") -> dict[str, Any]:
        workspace = self._workspace(workspace)
        conversation_id = self._required(conversation_id, "conversation_id", 200)
        if not isinstance(role, str) or role not in {"user", "assistant", "system", "tool"}:
            raise ValueError("unsupported message role")
        content, project = self._required(content, "content"), self._required(project, "project", 200)
        item = {"id": str(uuid.uuid4()), "workspace": workspace, "conversation_id": conversation_id,
                "project": project, "role": role, "content": content, "created_at": _now()}
        with self._connect() as db:
            db.execute("""INSERT INTO conversation_messages
                (id,workspace,conversation_id,project,role,content,created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""", tuple(item.values()))
        return _iso_rows(item)

    def get_conversation(self, conversation_id: str, *, workspace: str = DEFAULT_WORKSPACE,
                         limit: int = 100) -> list[dict[str, Any]]:
        workspace = self._workspace(workspace)
        conversation_id = self._required(conversation_id, "conversation_id", 200)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
            raise ValueError("limit must be an integer between 1 and 500")
        with self._connect() as db:
            rows = db.execute("""SELECT * FROM conversation_messages
                WHERE conversation_id=%s AND workspace=%s
                ORDER BY created_at DESC,id DESC LIMIT %s""",
                (conversation_id, workspace, limit)).fetchall()
        return [_iso_rows(row) for row in reversed(rows)]

    def save_checkpoint(self, *, project: str, task: str, status: str, state: dict[str, Any],
                        workspace: str = DEFAULT_WORKSPACE, next_action: str = "") -> dict[str, Any]:
        workspace = self._workspace(workspace)
        project, task = self._required(project, "project", 200), self._required(task, "task", 500)
        status = self._required(status, "status", 80)
        if not isinstance(state, dict):
            raise ValueError("state must be a dictionary")
        if not isinstance(next_action, str) or len(next_action) > 2000:
            raise ValueError("next_action must be a string of at most 2000 characters")
        item = {"id": str(uuid.uuid4()), "workspace": workspace, "project": project,
                "task": task, "status": status, "state": state,
                "next_action": next_action, "created_at": _now()}
        with self._connect() as db:
            db.execute("""INSERT INTO task_checkpoints
                (id,workspace,project,task,status,state_json,next_action,created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (item["id"], workspace, project, task, status, Jsonb(state), next_action, item["created_at"]))
        return _iso_rows({**item, "state_json": item["state"]})

    def latest_checkpoint(self, project: str, *, workspace: str = DEFAULT_WORKSPACE) -> dict[str, Any] | None:
        workspace, project = self._workspace(workspace), self._required(project, "project", 200)
        with self._connect() as db:
            row = db.execute("""SELECT * FROM task_checkpoints
                WHERE project=%s AND workspace=%s ORDER BY created_at DESC,id DESC LIMIT 1""",
                (project, workspace)).fetchone()
        return _iso_rows(row)
