"""Authenticated persistent ORACLE assignment API.

This first operational slice persists owner-created research assignments in
the existing PostgreSQL database. It deliberately does not claim that a
research worker or live web-source acquisition is configured.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

import psycopg
from flask import Blueprint, current_app, g, jsonify, request
from psycopg.types.json import Jsonb

from memory_api import _connect, _json_error, require_memory_auth

oracle_api = Blueprint("oracle_api", __name__, url_prefix="/oracle")
# Until multi-workspace membership is implemented, use the same server-owned
# single-owner workspace boundary as the current authenticated Memory API.
WORKSPACE_ID = "ffedoge"
ACTIVE_STATUSES = {"queued", "planning", "acquiring", "verifying", "analyzing", "reporting"}
TRANSITIONS = {
    "queued": {"paused", "cancelled"},
    "planning": {"paused", "cancelled"},
    "acquiring": {"paused", "cancelled"},
    "verifying": {"paused", "cancelled"},
    "analyzing": {"paused", "cancelled"},
    "reporting": {"paused", "cancelled"},
    "paused": {"queued", "cancelled"},
    "failed": {"queued", "cancelled"},
    "completed": set(),
    "cancelled": set(),
}


def _ensure_schema(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS public.oracle_assignments (
            id uuid PRIMARY KEY,
            workspace text NOT NULL,
            requested_by text NOT NULL,
            objective text NOT NULL,
            scope text NOT NULL DEFAULT '',
            depth text NOT NULL DEFAULT 'standard',
            status text NOT NULL DEFAULT 'queued',
            current_stage text NOT NULL DEFAULT 'queued',
            idempotency_key text NOT NULL,
            checkpoint jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (workspace, idempotency_key)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS public.oracle_sources (
            id uuid PRIMARY KEY,
            assignment_id uuid NOT NULL REFERENCES public.oracle_assignments(id) ON DELETE CASCADE,
            workspace text NOT NULL,
            url text NOT NULL,
            title text NOT NULL,
            publisher text NOT NULL DEFAULT '',
            source_type text NOT NULL DEFAULT 'secondary',
            published_at timestamptz,
            accessed_at timestamptz,
            retrieval_status text NOT NULL DEFAULT 'discovered',
            verification_notes text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS public.oracle_findings (
            id uuid PRIMARY KEY,
            assignment_id uuid NOT NULL REFERENCES public.oracle_assignments(id) ON DELETE CASCADE,
            workspace text NOT NULL,
            statement text NOT NULL,
            classification text NOT NULL,
            confidence text NOT NULL DEFAULT 'low',
            rationale text NOT NULL DEFAULT '',
            source_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS public.oracle_reports (
            id uuid PRIMARY KEY,
            assignment_id uuid NOT NULL REFERENCES public.oracle_assignments(id) ON DELETE CASCADE,
            workspace text NOT NULL,
            version integer NOT NULL DEFAULT 1,
            title text NOT NULL,
            body jsonb NOT NULL,
            quality_checks jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (assignment_id, version)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS public.oracle_audit_events (
            id bigserial PRIMARY KEY,
            assignment_id uuid,
            workspace text NOT NULL,
            actor text NOT NULL,
            action text NOT NULL,
            details jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS oracle_assignments_workspace_updated ON public.oracle_assignments(workspace, updated_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS oracle_sources_assignment ON public.oracle_sources(assignment_id, workspace)")
    conn.execute("CREATE INDEX IF NOT EXISTS oracle_findings_assignment ON public.oracle_findings(assignment_id, workspace)")
    conn.execute("CREATE INDEX IF NOT EXISTS oracle_reports_assignment ON public.oracle_reports(assignment_id, workspace)")


def _audit(conn, assignment_id, action, details=None):
    conn.execute(
        """INSERT INTO public.oracle_audit_events
           (assignment_id, workspace, actor, action, details)
           VALUES (%s, %s, %s, %s, %s)""",
        (assignment_id, WORKSPACE_ID, getattr(g, "memory_user", "owner"),
         action, Jsonb(details or {})),
    )


def _assignment_dict(row):
    if not row:
        return None
    return {key: (str(value) if key == "id" else value) for key, value in dict(row).items()}


@oracle_api.get("/status")
@require_memory_auth
def oracle_status():
    try:
        with _connect() as conn:
            _ensure_schema(conn)
            row = conn.execute(
                """SELECT count(*) AS total,
                   count(*) FILTER (WHERE status = ANY(%s)) AS active,
                   count(*) FILTER (WHERE status = 'completed') AS completed
                   FROM public.oracle_assignments WHERE workspace = %s""",
                (list(ACTIVE_STATUSES), WORKSPACE_ID),
            ).fetchone()
        return jsonify({
            "available": True,
            "persistence": "connected",
            "worker": "not_configured",
            "source_acquisition": "not_configured",
            "workspace": "owner",
            "counts": dict(row),
        })
    except psycopg.Error:
        current_app.logger.exception("ORACLE status database check failed.")
        return _json_error("ORACLE storage is temporarily unavailable.", 503)


@oracle_api.get("/assignments")
@require_memory_auth
def list_assignments():
    try:
        limit = min(max(int(request.args.get("limit", "30")), 1), 100)
    except ValueError:
        return _json_error("Invalid limit.", 400)
    try:
        with _connect() as conn:
            _ensure_schema(conn)
            rows = conn.execute(
                """SELECT id, objective, scope, depth, status, current_stage,
                          checkpoint, created_at, updated_at
                   FROM public.oracle_assignments
                   WHERE workspace = %s
                   ORDER BY updated_at DESC LIMIT %s""",
                (WORKSPACE_ID, limit),
            ).fetchall()
        return jsonify({"assignments": [_assignment_dict(row) for row in rows]})
    except psycopg.Error:
        current_app.logger.exception("ORACLE assignment list failed.")
        return _json_error("ORACLE assignments are temporarily unavailable.", 503)


@oracle_api.post("/assignments")
@require_memory_auth
def create_assignment():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _json_error("A research assignment is required.", 400)
    objective = data.get("objective")
    scope = data.get("scope", "")
    depth = data.get("depth", "standard")
    key = data.get("idempotency_key", "")
    if not isinstance(objective, str) or not objective.strip() or len(objective.strip()) > 8000:
        return _json_error("Research objective must be between 1 and 8,000 characters.", 400)
    if not isinstance(scope, str) or len(scope) > 12000:
        return _json_error("Research scope must be 12,000 characters or fewer.", 400)
    if depth not in {"quick", "standard", "deep"}:
        return _json_error("Choose quick, standard, or deep research depth.", 400)
    if not isinstance(key, str) or len(key) > 120:
        return _json_error("Invalid idempotency key.", 400)
    if not key:
        key = str(uuid.uuid4())
    assignment_id = uuid.uuid4()
    try:
        with _connect() as conn:
            _ensure_schema(conn)
            row = conn.execute(
                """INSERT INTO public.oracle_assignments
                   (id, workspace, requested_by, objective, scope, depth,
                    status, current_stage, idempotency_key)
                   VALUES (%s, %s, %s, %s, %s, %s, 'queued', 'awaiting_worker', %s)
                   ON CONFLICT (workspace, idempotency_key)
                   DO UPDATE SET idempotency_key = EXCLUDED.idempotency_key
                   RETURNING id, objective, scope, depth, status, current_stage,
                             checkpoint, created_at, updated_at""",
                (assignment_id, WORKSPACE_ID, getattr(g, "memory_user", "owner"),
                 objective.strip(), scope.strip(), depth, key),
            ).fetchone()
            _audit(conn, row["id"], "assignment_created_or_reused",
                   {"depth": depth, "worker": "not_configured"})
        return jsonify({
            "assignment": _assignment_dict(row),
            "execution": "queued_not_started",
            "notice": "Assignment is saved. Research execution is not yet connected to a worker.",
        }), 201
    except psycopg.Error:
        current_app.logger.exception("ORACLE assignment creation failed.")
        return _json_error("ORACLE could not save this assignment.", 503)


@oracle_api.get("/assignments/<assignment_id>")
@require_memory_auth
def get_assignment(assignment_id):
    try:
        parsed_id = uuid.UUID(assignment_id)
    except (ValueError, TypeError):
        return _json_error("Invalid assignment ID.", 400)
    try:
        with _connect() as conn:
            _ensure_schema(conn)
            assignment = conn.execute(
                """SELECT id, objective, scope, depth, status, current_stage,
                          checkpoint, created_at, updated_at
                   FROM public.oracle_assignments WHERE id = %s AND workspace = %s""",
                (parsed_id, WORKSPACE_ID),
            ).fetchone()
            if not assignment:
                return _json_error("Research assignment not found.", 404)
            sources = conn.execute(
                """SELECT id, url, title, publisher, source_type, published_at,
                          accessed_at, retrieval_status, verification_notes
                   FROM public.oracle_sources WHERE assignment_id = %s AND workspace = %s
                   ORDER BY created_at""", (parsed_id, WORKSPACE_ID)
            ).fetchall()
            findings = conn.execute(
                """SELECT id, statement, classification, confidence, rationale, source_ids
                   FROM public.oracle_findings WHERE assignment_id = %s AND workspace = %s
                   ORDER BY created_at""", (parsed_id, WORKSPACE_ID)
            ).fetchall()
            reports = conn.execute(
                """SELECT id, version, title, body, quality_checks, created_at
                   FROM public.oracle_reports WHERE assignment_id = %s AND workspace = %s
                   ORDER BY version DESC""", (parsed_id, WORKSPACE_ID)
            ).fetchall()
        return jsonify({
            "assignment": _assignment_dict(assignment),
            "sources": [dict(row) for row in sources],
            "findings": [dict(row) for row in findings],
            "reports": [dict(row) for row in reports],
        })
    except psycopg.Error:
        current_app.logger.exception("ORACLE assignment detail failed.")
        return _json_error("ORACLE assignment details are temporarily unavailable.", 503)


@oracle_api.post("/assignments/<assignment_id>/transition")
@require_memory_auth
def transition_assignment(assignment_id):
    try:
        parsed_id = uuid.UUID(assignment_id)
    except (ValueError, TypeError):
        return _json_error("Invalid assignment ID.", 400)
    data = request.get_json(silent=True)
    target = data.get("status") if isinstance(data, dict) else None
    if not isinstance(target, str):
        return _json_error("A target status is required.", 400)
    try:
        with _connect() as conn:
            _ensure_schema(conn)
            row = conn.execute(
                """SELECT id, status FROM public.oracle_assignments
                   WHERE id = %s AND workspace = %s FOR UPDATE""",
                (parsed_id, WORKSPACE_ID),
            ).fetchone()
            if not row:
                return _json_error("Research assignment not found.", 404)
            current = row["status"]
            if target not in TRANSITIONS.get(current, set()):
                return _json_error("That assignment status change is not allowed.", 409)
            stage = "paused_by_owner" if target == "paused" else (
                "cancelled_by_owner" if target == "cancelled" else "awaiting_worker"
            )
            updated = conn.execute(
                """UPDATE public.oracle_assignments
                   SET status = %s, current_stage = %s, updated_at = now()
                   WHERE id = %s AND workspace = %s
                   RETURNING id, objective, scope, depth, status, current_stage,
                             checkpoint, created_at, updated_at""",
                (target, stage, parsed_id, WORKSPACE_ID),
            ).fetchone()
            _audit(conn, parsed_id, "status_changed", {"from": current, "to": target})
        return jsonify({"assignment": _assignment_dict(updated)})
    except psycopg.Error:
        current_app.logger.exception("ORACLE assignment transition failed.")
        return _json_error("ORACLE could not update this assignment.", 503)
