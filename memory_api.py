"""Authenticated, owner-scoped memory API for FFEDOGE CORE."""
from functools import wraps
import os
import sqlite3
import psycopg
from flask import Blueprint, current_app, jsonify, request, session
from memory_store import MemoryStore

def build_memory_store():
    backend = os.environ.get("FFEDOGE_MEMORY_BACKEND", "sqlite").strip().lower()
    if backend == "postgres":
        from postgres_memory_store import PostgresMemoryStore
        return PostgresMemoryStore()
    if backend != "sqlite":
        raise RuntimeError("FFEDOGE_MEMORY_BACKEND must be sqlite or postgres")
    return MemoryStore()

memory_api = Blueprint("memory_api", __name__)

@memory_api.app_errorhandler(psycopg.Error)
def postgres_unavailable(exc):
    current_app.logger.exception("Postgres memory operation failed")
    return jsonify({"error": "Memory storage is temporarily unavailable"}), 503


@memory_api.app_errorhandler(sqlite3.Error)
def sqlite_unavailable(exc):
    current_app.logger.exception("SQLite memory operation failed")
    return jsonify({"error": "Memory storage is temporarily unavailable"}), 503

OWNER_WORKSPACE = "ffedoge"
store = None


def get_store():
    global store
    if store is None:
        store = build_memory_store()
    return store


def owner_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if session.get("authenticated") is not True or session.get("identity") != "owner":
            return jsonify({"error": "Authentication required"}), 401
        return fn(*args, **kwargs)
    return wrapped


def csrf_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        import hmac
        expected = session.get("csrf_token", "")
        supplied = request.headers.get("X-FFEDOGE-CSRF", "")
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            return jsonify({"error": "CSRF validation failed"}), 403
        return fn(*args, **kwargs)
    return wrapped


@memory_api.get("/memory/health")
def memory_health():
    backend = os.environ.get("FFEDOGE_MEMORY_BACKEND", "sqlite").strip().lower()
    try:
        get_store()
    except (psycopg.Error, sqlite3.Error, RuntimeError):
        current_app.logger.exception("Memory readiness check failed")
        return jsonify({"status": "unavailable"}), 503
    return jsonify({"status": "ready", "backend": backend})


def payload():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError("A JSON object is required")
    # Workspace is deliberately never accepted from the client.
    return data


@memory_api.get("/memory/search")
@owner_required
def search_memories():
    try:
        query = request.args.get("q", "").strip()
        if not query:
            return jsonify({"error": "Search query is required"}), 400
        limit = int(request.args.get("limit", "20"))
        project = request.args.get("project") or None
        items = get_store().search(query, workspace=OWNER_WORKSPACE, project=project, limit=limit)
        return jsonify({"items": items, "workspace": OWNER_WORKSPACE})
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400


@memory_api.post("/memory/items")
@owner_required
@csrf_required
def create_memory():
    try:
        data = payload()
        item = get_store().save_memory(
            workspace=OWNER_WORKSPACE,
            project=data.get("project", "general"),
            kind=data.get("kind", "note"),
            title=data.get("title", ""),
            content=data.get("content", ""),
            tags=data.get("tags", []),
            source=data.get("source"),
            confidence=data.get("confidence", "user-provided"),
            record_id=data.get("id"),
        )
        return jsonify({"item": item}), 201
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400


@memory_api.get("/memory/items/<record_id>")
@owner_required
def get_memory(record_id):
    try:
        return jsonify({"item": get_store().get_memory(record_id, workspace=OWNER_WORKSPACE)})
    except KeyError:
        return jsonify({"error": "Memory not found"}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@memory_api.post("/memory/items/<record_id>/archive")
@owner_required
@csrf_required
def archive_memory(record_id):
    try:
        if not get_store().archive_memory(record_id, workspace=OWNER_WORKSPACE):
            return jsonify({"error": "Memory not found"}), 404
        return jsonify({"archived": True})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@memory_api.get("/memory/conversations/<conversation_id>")
@owner_required
def get_messages(conversation_id):
    try:
        limit = int(request.args.get("limit", "100"))
        return jsonify({"messages": get_store().get_conversation(
            conversation_id, workspace=OWNER_WORKSPACE, limit=limit
        )})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@memory_api.post("/memory/conversations/<conversation_id>/messages")
@owner_required
@csrf_required
def add_message(conversation_id):
    try:
        data = payload()
        message = get_store().record_message(
            conversation_id, data.get("role", "user"), data.get("content", ""),
            workspace=OWNER_WORKSPACE, project=data.get("project", "general")
        )
        return jsonify({"message": message}), 201
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@memory_api.post("/memory/checkpoints")
@owner_required
@csrf_required
def create_checkpoint():
    try:
        data = payload()
        checkpoint = get_store().save_checkpoint(
            workspace=OWNER_WORKSPACE,
            project=data.get("project", "general"),
            task=data.get("task", ""),
            status=data.get("status", "in_progress"),
            state=data.get("state", {}),
            next_action=data.get("next_action", ""),
        )
        return jsonify({"checkpoint": checkpoint}), 201
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@memory_api.get("/memory/checkpoints/latest")
@owner_required
def latest_checkpoint():
    try:
        project = request.args.get("project", "general")
        return jsonify({"checkpoint": get_store().latest_checkpoint(
            project, workspace=OWNER_WORKSPACE
        )})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
