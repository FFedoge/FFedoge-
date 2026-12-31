"""Authenticated, database-backed FFEDOGE memory API.

Authentication uses the configured Werkzeug password hash and a timed,
signed bearer token. Memory data is stored in Neon Postgres, never in the
AI provider or browser localStorage.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import uuid
from datetime import datetime, timezone
from functools import wraps

import psycopg
from flask import Blueprint, current_app, g, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from psycopg.rows import dict_row
from werkzeug.security import check_password_hash

memory_api = Blueprint("memory_api", __name__, url_prefix="/memory")
TOKEN_MAX_AGE_SECONDS = 8 * 60 * 60
LOGIN_WINDOW_SECONDS = 15 * 60
MAX_LOGIN_FAILURES = 5
ALLOWED_KINDS = {
    "Personal", "Business", "Creative", "Mission", "Research",
    "Important Instructions", "decision", "instruction", "fact",
    "preference", "project", "reference", "other"
}
ALLOWED_CHECKPOINT_STATES = {"active", "paused", "completed", "blocked"}


class MemoryConfigurationError(RuntimeError):
    pass


def _configuration():
    database_url = os.environ.get("DATABASE_URL", "").strip()
    password_hash = os.environ.get("FFEDOGE_ADMIN_PASSWORD_HASH", "").strip()
    session_secret = os.environ.get("FFEDOGE_SESSION_SECRET", "").strip()
    if not database_url or not password_hash or not session_secret:
        raise MemoryConfigurationError(
            "Memory authentication is not configured on the server."
        )
    return database_url, password_hash, session_secret


def _connect():
    database_url, _, _ = _configuration()
    return psycopg.connect(
        database_url,
        connect_timeout=8,
        sslmode="require",
        row_factory=dict_row,
    )


def _serializer():
    _, _, secret = _configuration()
    return URLSafeTimedSerializer(secret, salt="ffedoge-memory-session-v1")


def _json_error(message, status):
    return jsonify({"error": message}), status


def _bearer_token():
    value = request.headers.get("Authorization", "")
    scheme, separator, token = value.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def require_memory_auth(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        try:
            token = _bearer_token()
            if not token:
                return _json_error("Sign in to access FFEDOGE Memory.", 401)
            payload = _serializer().loads(token, max_age=TOKEN_MAX_AGE_SECONDS)
            if payload.get("sub") != "admin" or payload.get("scope") != "memory":
                return _json_error("Invalid sign-in token.", 401)
            g.memory_user = "admin"
        except SignatureExpired:
            return _json_error("Your sign-in expired. Please sign in again.", 401)
        except (BadSignature, MemoryConfigurationError):
            return _json_error("Invalid sign-in token or unavailable authentication.", 401)
        return handler(*args, **kwargs)
    return wrapped


def _client_ip_hash(secret):
    # Store a keyed digest, not the visitor's raw IP address.
    address = request.remote_addr or "unknown"
    return hmac.new(secret.encode(), address.encode(), hashlib.sha256).hexdigest()


def _is_locked(conn, ip_hash):
    row = conn.execute(
        "SELECT locked_until FROM public.memory_auth_attempts WHERE ip_hash = %s",
        (ip_hash,),
    ).fetchone()
    return bool(row and row["locked_until"] and row["locked_until"] > datetime.now(timezone.utc))


def _record_failure(conn, ip_hash):
    conn.execute(
        """
        INSERT INTO public.memory_auth_attempts
            (ip_hash, failed_attempts, window_started_at, locked_until, updated_at)
        VALUES (%s, 1, now(), NULL, now())
        ON CONFLICT (ip_hash) DO UPDATE SET
            failed_attempts = CASE
                WHEN public.memory_auth_attempts.window_started_at < now() - interval '15 minutes'
                THEN 1 ELSE public.memory_auth_attempts.failed_attempts + 1 END,
            window_started_at = CASE
                WHEN public.memory_auth_attempts.window_started_at < now() - interval '15 minutes'
                THEN now() ELSE public.memory_auth_attempts.window_started_at END,
            locked_until = CASE
                WHEN (CASE
                    WHEN public.memory_auth_attempts.window_started_at < now() - interval '15 minutes'
                    THEN 1 ELSE public.memory_auth_attempts.failed_attempts + 1 END) >= 5
                THEN now() + interval '15 minutes' ELSE NULL END,
            updated_at = now()
        """,
        (ip_hash,),
    )


@memory_api.get("/auth/status")
def auth_status():
    try:
        _configuration()
        return jsonify({"configured": True, "method": "password", "token_ttl_seconds": TOKEN_MAX_AGE_SECONDS})
    except MemoryConfigurationError:
        return jsonify({"configured": False, "method": "password"}), 503


@memory_api.post("/auth/login")
def auth_login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _json_error("A JSON password is required.", 400)
    password = data.get("password")
    if not isinstance(password, str) or not 8 <= len(password) <= 1024:
        return _json_error("Enter your memory sign-in password.", 400)

    try:
        _, password_hash, secret = _configuration()
        ip_hash = _client_ip_hash(secret)
        with _connect() as conn:
            if _is_locked(conn, ip_hash):
                return _json_error("Too many attempts. Wait 15 minutes before trying again.", 429)
            try:
                valid = check_password_hash(password_hash, password)
            except (ValueError, TypeError):
                current_app.logger.error("FFEDOGE admin password hash is not a supported Werkzeug hash.")
                return _json_error("Memory sign-in is not configured correctly. Contact the administrator.", 503)
            if not valid:
                _record_failure(conn, ip_hash)
                return _json_error("Incorrect password.", 401)
            conn.execute("DELETE FROM public.memory_auth_attempts WHERE ip_hash = %s", (ip_hash,))
        token = _serializer().dumps({"sub": "admin", "scope": "memory"})
        return jsonify({"token": token, "expires_in": TOKEN_MAX_AGE_SECONDS})
    except MemoryConfigurationError as exc:
        return _json_error(str(exc), 503)
    except psycopg.Error:
        current_app.logger.exception("FFEDOGE memory database unavailable during sign-in.")
        return _json_error("Memory database is temporarily unavailable. Try again shortly.", 503)


@memory_api.get("/items")
@require_memory_auth
def list_memories():
    query = request.args.get("q", "").strip()[:200]
    project = request.args.get("project", "").strip()[:80]
    kind = request.args.get("kind", "").strip()[:80]
    try:
        limit = min(max(int(request.args.get("limit", "50")), 1), 100)
        offset = min(max(int(request.args.get("offset", "0")), 0), 10000)
    except ValueError:
        return _json_error("Invalid pagination values.", 400)

    sql = """
        SELECT id, workspace, project, kind, title, content, tags_json,
               source, confidence, created_at, updated_at, archived
        FROM public.memory_items
        WHERE workspace = 'ffedoge' AND archived = false
          AND (%s = '' OR project = %s)
          AND (%s = '' OR kind = %s)
          AND (%s = '' OR title ILIKE %s OR content ILIKE %s OR project ILIKE %s)
        ORDER BY updated_at DESC
        LIMIT %s OFFSET %s
    """
    like = f"%{query}%"
    try:
        with _connect() as conn:
            rows = conn.execute(sql, (project, project, kind, kind, query, like, like, like, limit, offset)).fetchall()
        return jsonify({"items": rows, "limit": limit, "offset": offset})
    except (MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to search FFEDOGE memories.")
        return _json_error("Memory storage is temporarily unavailable.", 503)


@memory_api.post("/items")
@require_memory_auth
def create_memory():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _json_error("A memory record is required.", 400)
    title = data.get("title")
    content = data.get("content")
    kind = data.get("kind", data.get("category", "other"))
    project = data.get("project", "general")
    tags = data.get("tags", [])
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
        return _json_error("Title must be between 1 and 200 characters.", 400)
    if not isinstance(content, str) or not content.strip() or len(content.strip()) > 50000:
        return _json_error("Memory content must be between 1 and 50,000 characters.", 400)
    if not isinstance(kind, str) or kind not in ALLOWED_KINDS:
        return _json_error("Choose a valid memory category.", 400)
    if not isinstance(project, str) or not project.strip() or len(project.strip()) > 80:
        return _json_error("Project must be between 1 and 80 characters.", 400)
    if not isinstance(tags, list) or len(tags) > 30 or any(not isinstance(t, str) or len(t) > 50 for t in tags):
        return _json_error("Tags must be a list of up to 30 short text labels.", 400)

    memory_id = str(uuid.uuid4())
    try:
        with _connect() as conn:
            row = conn.execute(
                """
                INSERT INTO public.memory_items
                    (id, workspace, project, kind, title, content, tags_json,
                     source, confidence, created_at, updated_at, archived)
                VALUES (%s, 'ffedoge', %s, %s, %s, %s, %s::jsonb,
                        %s, %s, now(), now(), false)
                RETURNING id, project, kind, title, content, tags_json,
                          source, confidence, created_at, updated_at, archived
                """,
                (memory_id, project.strip(), kind, title.strip(), content.strip(),
                 psycopg.types.json.Jsonb(tags), data.get("source"), data.get("confidence", "user-provided")),
            ).fetchone()
        return jsonify({"item": row}), 201
    except (MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to save FFEDOGE memory.")
        return _json_error("Memory could not be saved. Try again shortly.", 503)


@memory_api.post("/items/import")
@require_memory_auth
def import_browser_memories():
    data = request.get_json(silent=True)
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) > 500:
        return _json_error("Provide up to 500 existing browser memories.", 400)
    imported = 0
    skipped = 0
    try:
        with _connect() as conn:
            for item in items:
                if not isinstance(item, dict):
                    skipped += 1
                    continue
                title = item.get("title")
                content = item.get("content")
                if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
                    skipped += 1
                    continue
                if not isinstance(content, str) or not content.strip() or len(content.strip()) > 50000:
                    skipped += 1
                    continue
                legacy_id = str(item.get("id", ""))[:120]
                source = "browser-local:" + legacy_id if legacy_id else "browser-local:" + hashlib.sha256(
                    (title.strip() + "\\0" + content.strip()).encode()
                ).hexdigest()
                existing = conn.execute(
                    "SELECT id FROM public.memory_items WHERE workspace = 'ffedoge' AND source = %s LIMIT 1",
                    (source,),
                ).fetchone()
                if existing:
                    skipped += 1
                    continue
                kind = item.get("category", "other")
                if not isinstance(kind, str) or kind not in ALLOWED_KINDS:
                    kind = "other"
                memory_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "ffedoge:" + source))
                conn.execute(
                    """
                    INSERT INTO public.memory_items
                        (id, workspace, project, kind, title, content, tags_json,
                         source, confidence, created_at, updated_at, archived)
                    VALUES (%s, 'ffedoge', 'general', %s, %s, %s, '[]'::jsonb,
                            %s, 'imported-browser', now(), now(), false)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (memory_id, kind, title.strip(), content.strip(), source),
                )
                imported += 1
        return jsonify({"imported": imported, "skipped": skipped})
    except (MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to import browser memories.")
        return _json_error("Browser memories could not be imported.", 503)


@memory_api.delete("/items/<memory_id>")
@require_memory_auth
def archive_memory(memory_id):
    try:
        with _connect() as conn:
            row = conn.execute(
                """
                UPDATE public.memory_items
                SET archived = true, updated_at = now()
                WHERE id = %s AND workspace = 'ffedoge' AND archived = false
                RETURNING id
                """,
                (memory_id,),
            ).fetchone()
        if not row:
            return _json_error("Memory not found.", 404)
        return jsonify({"archived": True, "id": memory_id})
    except (MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to archive FFEDOGE memory.")
        return _json_error("Memory could not be archived. Try again shortly.", 503)


@memory_api.post("/items/<memory_id>/restore")
@require_memory_auth
def restore_memory(memory_id):
    try:
        with _connect() as conn:
            row = conn.execute(
                """
                UPDATE public.memory_items
                SET archived = false, updated_at = now()
                WHERE id = %s AND workspace = 'ffedoge' AND archived = true
                RETURNING id
                """,
                (memory_id,),
            ).fetchone()
        if not row:
            return _json_error("Archived memory not found.", 404)
        return jsonify({"restored": True, "id": memory_id})
    except (MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to restore FFEDOGE memory.")
        return _json_error("Memory could not be restored. Try again shortly.", 503)


@memory_api.get("/checkpoints")
@require_memory_auth
def list_checkpoints():
    project = request.args.get("project", "").strip()[:80]
    try:
        with _connect() as conn:
            rows = conn.execute(
                """
                SELECT id, project, task, status, state_json, next_action, created_at
                FROM public.task_checkpoints
                WHERE workspace = 'ffedoge' AND (%s = '' OR project = %s)
                ORDER BY created_at DESC LIMIT 100
                """,
                (project, project),
            ).fetchall()
        return jsonify({"checkpoints": rows})
    except (MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to retrieve FFEDOGE checkpoints.")
        return _json_error("Task checkpoints are temporarily unavailable.", 503)


@memory_api.post("/checkpoints")
@require_memory_auth
def create_checkpoint():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _json_error("A task checkpoint is required.", 400)
    project, task = data.get("project"), data.get("task")
    status = data.get("status", "active")
    state = data.get("state", {})
    next_action = data.get("next_action", "")
    if not isinstance(project, str) or not project.strip() or len(project) > 80:
        return _json_error("Project is required (80 characters maximum).", 400)
    if not isinstance(task, str) or not task.strip() or len(task) > 200:
        return _json_error("Task is required (200 characters maximum).", 400)
    if not isinstance(status, str) or status not in ALLOWED_CHECKPOINT_STATES:
        return _json_error("Invalid checkpoint status.", 400)
    if not isinstance(state, dict) or len(str(state)) > 50000:
        return _json_error("Checkpoint state must be a JSON object under 50,000 characters.", 400)
    if not isinstance(next_action, str) or len(next_action) > 2000:
        return _json_error("Next action must be 2,000 characters or less.", 400)
    checkpoint_id = str(uuid.uuid4())
    try:
        with _connect() as conn:
            row = conn.execute(
                """
                INSERT INTO public.task_checkpoints
                    (id, workspace, project, task, status, state_json, next_action, created_at)
                VALUES (%s, 'ffedoge', %s, %s, %s, %s, %s, now())
                RETURNING id, project, task, status, state_json, next_action, created_at
                """,
                (checkpoint_id, project.strip(), task.strip(), status,
                 psycopg.types.json.Jsonb(state), next_action),
            ).fetchone()
        return jsonify({"checkpoint": row}), 201
    except (MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to save FFEDOGE checkpoint.")
        return _json_error("Task checkpoint could not be saved.", 503)


@memory_api.get("/conversations/<conversation_id>/messages")
@require_memory_auth
def list_messages(conversation_id):
    if len(conversation_id) > 120:
        return _json_error("Invalid conversation ID.", 400)
    try:
        with _connect() as conn:
            rows = conn.execute(
                """
                SELECT id, conversation_id, project, role, content, created_at
                FROM public.conversation_messages
                WHERE workspace = 'ffedoge' AND conversation_id = %s
                ORDER BY created_at ASC LIMIT 200
                """,
                (conversation_id,),
            ).fetchall()
        return jsonify({"messages": rows})
    except (MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to retrieve FFEDOGE conversation.")
        return _json_error("Conversation history is temporarily unavailable.", 503)


@memory_api.post("/conversations/<conversation_id>/messages")
@require_memory_auth
def save_message(conversation_id):
    data = request.get_json(silent=True)
    if len(conversation_id) > 120 or not isinstance(data, dict):
        return _json_error("Invalid conversation message.", 400)
    role, content = data.get("role"), data.get("content")
    project = data.get("project", "general")
    if not isinstance(role, str) or role not in {"user", "assistant", "system", "tool"}:
        return _json_error("Invalid conversation role.", 400)
    if not isinstance(content, str) or not content.strip() or len(content) > 30000:
        return _json_error("Message content must be between 1 and 30,000 characters.", 400)
    if not isinstance(project, str) or not project.strip() or len(project) > 80:
        return _json_error("Invalid project.", 400)
    message_id = str(uuid.uuid4())
    try:
        with _connect() as conn:
            row = conn.execute(
                """
                INSERT INTO public.conversation_messages
                    (id, workspace, conversation_id, project, role, content, created_at)
                VALUES (%s, 'ffedoge', %s, %s, %s, %s, now())
                RETURNING id, conversation_id, project, role, content, created_at
                """,
                (message_id, conversation_id, project.strip(), role, content.strip()),
            ).fetchone()
        return jsonify({"message": row}), 201
    except (MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to save FFEDOGE conversation message.")
        return _json_error("Conversation message could not be saved.", 503)
