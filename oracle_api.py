"""Authenticated persistent ORACLE assignment API.

ORACLE persists owner assignments and evidence records, discovers bounded
public metadata from named providers, and generates explicitly preliminary
reports. Full-text retrieval, independent verification, and worker execution
remain unconfigured.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
import urllib.error
import urllib.request
from urllib.parse import urlencode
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
            content_excerpt text NOT NULL DEFAULT '',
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
    conn.execute("ALTER TABLE public.oracle_sources ADD COLUMN IF NOT EXISTS content_excerpt text NOT NULL DEFAULT ''")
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
                   count(*) FILTER (WHERE status = 'completed') AS completed,
                   (SELECT count(*) FROM public.oracle_sources WHERE workspace = %s) AS source_records,
                   (SELECT count(*) FROM public.oracle_findings WHERE workspace = %s) AS findings,
                   (SELECT count(*) FROM public.oracle_reports WHERE workspace = %s) AS reports
                   FROM public.oracle_assignments WHERE workspace = %s""",
                (list(ACTIVE_STATUSES), WORKSPACE_ID, WORKSPACE_ID, WORKSPACE_ID, WORKSPACE_ID),
            ).fetchone()
        return jsonify({
            "available": True,
            "persistence": "connected",
            "worker": "not_configured",
            "source_acquisition": "public_metadata_discovery",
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
    if not isinstance(depth, str) or depth not in {"quick", "standard", "deep"}:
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
                          accessed_at, retrieval_status, verification_notes, content_excerpt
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


# Owner-assisted evidence capture is available before an automated web worker.
# Submitted URLs/excerpts are explicitly unverified; this API never claims it
# fetched or independently checked a source.
from urllib.parse import urlsplit, urlunsplit
import ipaddress


def _safe_source_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        parsed = urlsplit(value.strip())
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            return None
        if parsed.username or parsed.password or parsed.port not in (None, 443):
            return None
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            return None
        if re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host):
            return None
        try:
            address = ipaddress.ip_address(host)
            if not address.is_global:
                return None
        except ValueError:
            pass
        return urlunsplit(("https", parsed.netloc.lower(), parsed.path or "/", parsed.query, ""))
    except (ValueError, TypeError):
        return None


def _compose_report(assignment, sources, findings):
    source_register = [{
        "id": str(source["id"]),
        "title": source["title"],
        "publisher": source["publisher"],
        "url": source["url"],
        "source_type": source["source_type"],
        "published_at": source["published_at"].isoformat() if source["published_at"] else None,
        "accessed_at": source["accessed_at"].isoformat() if source["accessed_at"] else None,
        "retrieval_status": source["retrieval_status"],
        "verification_notes": source["verification_notes"],
        "excerpt": source["content_excerpt"],
    } for source in sources]
    grouped = {key: [] for key in (
        "fact_claim", "estimate", "interpretation", "assumption", "unverified_lead"
    )}
    for finding in findings:
        grouped.setdefault(finding["classification"], []).append({
            "statement": finding["statement"],
            "confidence": finding["confidence"],
            "rationale": finding["rationale"],
            "source_ids": [str(item) for item in (finding["source_ids"] or [])],
        })
    report = {
        "executive_summary": (
            "This is an owner-assisted preliminary research report. "
            "Some metadata may have been retrieved from public indexes/APIs, but full source documents and claims have not been independently verified."
        ),
        "objective": assignment["objective"],
        "scope": assignment["scope"],
        "method": "Owner-assisted notes plus provider metadata retrieved from Crossref, OpenAlex, or Grants.gov where indicated; no general full-text retrieval or independent corroboration was performed.",
        "findings": grouped,
        "source_register": source_register,
        "conflicts_and_unknowns": [
            "Full source documents and grant attachments have not been independently retrieved; metadata may be provider-sourced.",
            "Claims classified as fact_claim are unverified claims, not established facts.",
            "Independent corroboration, recency checks, and contradiction analysis remain outstanding."
        ],
        "quality_assessment": {
            "source_records": len(source_register),
            "findings_recorded": sum(len(items) for items in grouped.values()),
            "verified_facts": 0,
            "independent_corroboration": False,
            "report_status": "preliminary_owner_assisted",
        },
    }
    checks = {
        "has_objective": bool(assignment["objective"]),
        "has_source_records": bool(sources),
        "has_findings": bool(findings),
        "verified_facts": 0,
        "independent_corroboration": False,
        "ready_for_decision": False,
        "limitations_disclosed": True,
    }
    return report, checks


@oracle_api.post("/assignments/<assignment_id>/sources")
@require_memory_auth
def add_source(assignment_id):
    try:
        parsed_id = uuid.UUID(assignment_id)
    except (ValueError, TypeError):
        return _json_error("Invalid assignment ID.", 400)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _json_error("A source record is required.", 400)
    url = _safe_source_url(data.get("url"))
    title, publisher = data.get("title"), data.get("publisher", "")
    source_type = data.get("source_type", "secondary")
    excerpt = data.get("excerpt", "")
    if not url:
        return _json_error("Use a valid public HTTPS source URL without credentials or a custom port.", 400)
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 300:
        return _json_error("Source title must be between 1 and 300 characters.", 400)
    if not isinstance(publisher, str) or len(publisher) > 200:
        return _json_error("Publisher must be 200 characters or fewer.", 400)
    if not isinstance(source_type, str) or source_type not in {"primary", "secondary", "tertiary", "official", "academic", "news", "other"}:
        return _json_error("Choose a valid source type.", 400)
    if not isinstance(excerpt, str) or len(excerpt) > 15000:
        return _json_error("Source excerpt must be 15,000 characters or fewer.", 400)
    source_id = uuid.uuid4()
    try:
        with _connect() as conn:
            assignment = conn.execute(
                "SELECT id FROM public.oracle_assignments WHERE id = %s AND workspace = %s",
                (parsed_id, WORKSPACE_ID),
            ).fetchone()
            if not assignment:
                return _json_error("Research assignment not found.", 404)
            row = conn.execute(
                """INSERT INTO public.oracle_sources
                   (id, assignment_id, workspace, url, title, publisher, source_type,
                    retrieval_status, verification_notes, content_excerpt)
                   VALUES (%s, %s, %s, %s, %s, %s, %s,
                           'owner_supplied_unverified',
                           'Submitted by owner; not retrieved or independently checked by ORACLE.',
                           %s)
                   RETURNING id, url, title, publisher, source_type, retrieval_status,
                             verification_notes, content_excerpt, created_at""",
                (source_id, parsed_id, WORKSPACE_ID, url, title.strip(),
                 publisher.strip(), source_type, excerpt.strip()),
            ).fetchone()
            _audit(conn, parsed_id, "source_submitted_unverified", {"source_id": str(source_id)})
        return jsonify({"source": dict(row), "notice": "Saved as owner-supplied and UNVERIFIED. ORACLE has not fetched this URL."}), 201
    except psycopg.Error:
        current_app.logger.exception("ORACLE source record creation failed.")
        return _json_error("ORACLE could not save this source record.", 503)


@oracle_api.post("/assignments/<assignment_id>/findings")
@require_memory_auth
def add_finding(assignment_id):
    try:
        parsed_id = uuid.UUID(assignment_id)
    except (ValueError, TypeError):
        return _json_error("Invalid assignment ID.", 400)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _json_error("A research finding is required.", 400)
    statement, classification = data.get("statement"), data.get("classification")
    rationale = data.get("rationale", "")
    confidence = data.get("confidence", "low")
    source_ids = data.get("source_ids", [])
    allowed_classes = {"fact_claim", "estimate", "interpretation", "assumption", "unverified_lead"}
    if not isinstance(statement, str) or not statement.strip() or len(statement.strip()) > 5000:
        return _json_error("Finding must be between 1 and 5,000 characters.", 400)
    if not isinstance(classification, str) or classification not in allowed_classes:
        return _json_error("Use fact_claim, estimate, interpretation, assumption, or unverified_lead.", 400)
    if not isinstance(confidence, str) or confidence not in {"low", "medium", "high"}:
        return _json_error("Confidence must be low, medium, or high.", 400)
    if not isinstance(rationale, str) or len(rationale) > 3000:
        return _json_error("Rationale must be 3,000 characters or fewer.", 400)
    if not isinstance(source_ids, list) or len(source_ids) > 20:
        return _json_error("Provide up to 20 source IDs.", 400)
    try:
        parsed_sources = [uuid.UUID(item) for item in source_ids]
    except (ValueError, TypeError, AttributeError):
        return _json_error("One or more source IDs are invalid.", 400)
    finding_id = uuid.uuid4()
    try:
        with _connect() as conn:
            assignment = conn.execute(
                "SELECT id FROM public.oracle_assignments WHERE id = %s AND workspace = %s",
                (parsed_id, WORKSPACE_ID),
            ).fetchone()
            if not assignment:
                return _json_error("Research assignment not found.", 404)
            if parsed_sources:
                linked = conn.execute(
                    """SELECT count(*) AS total FROM public.oracle_sources
                       WHERE assignment_id = %s AND workspace = %s AND id = ANY(%s)""",
                    (parsed_id, WORKSPACE_ID, parsed_sources),
                ).fetchone()["total"]
                if linked != len(set(parsed_sources)):
                    return _json_error("Every cited source must belong to this assignment.", 400)
            row = conn.execute(
                """INSERT INTO public.oracle_findings
                   (id, assignment_id, workspace, statement, classification,
                    confidence, rationale, source_ids)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   RETURNING id, statement, classification, confidence, rationale, source_ids, created_at""",
                (finding_id, parsed_id, WORKSPACE_ID, statement.strip(),
                 classification, confidence, rationale.strip(), Jsonb([str(x) for x in parsed_sources])),
            ).fetchone()
            _audit(conn, parsed_id, "finding_recorded_unverified", {"finding_id": str(finding_id)})
        return jsonify({"finding": dict(row), "notice": "Finding saved. It is not independently verified."}), 201
    except psycopg.Error:
        current_app.logger.exception("ORACLE finding creation failed.")
        return _json_error("ORACLE could not save this finding.", 503)


@oracle_api.post("/assignments/<assignment_id>/reports")
@require_memory_auth
def generate_preliminary_report(assignment_id):
    try:
        parsed_id = uuid.UUID(assignment_id)
    except (ValueError, TypeError):
        return _json_error("Invalid assignment ID.", 400)
    try:
        with _connect() as conn:
            assignment = conn.execute(
                """SELECT id, objective, scope FROM public.oracle_assignments
                   WHERE id = %s AND workspace = %s FOR UPDATE""",
                (parsed_id, WORKSPACE_ID),
            ).fetchone()
            if not assignment:
                return _json_error("Research assignment not found.", 404)
            sources = conn.execute(
                """SELECT id, url, title, publisher, source_type, published_at, accessed_at,
                          retrieval_status, verification_notes, content_excerpt
                   FROM public.oracle_sources WHERE assignment_id = %s AND workspace = %s
                   ORDER BY created_at""", (parsed_id, WORKSPACE_ID)
            ).fetchall()
            findings = conn.execute(
                """SELECT statement, classification, confidence, rationale, source_ids
                   FROM public.oracle_findings WHERE assignment_id = %s AND workspace = %s
                   ORDER BY created_at""", (parsed_id, WORKSPACE_ID)
            ).fetchall()
            if not sources and not findings:
                return _json_error("Add at least one source or finding before generating a preliminary report.", 409)
            report, checks = _compose_report(assignment, sources, findings)
            version = conn.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS next_version FROM public.oracle_reports WHERE assignment_id = %s AND workspace = %s",
                (parsed_id, WORKSPACE_ID),
            ).fetchone()["next_version"]
            row = conn.execute(
                """INSERT INTO public.oracle_reports
                   (id, assignment_id, workspace, version, title, body, quality_checks)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)
                   RETURNING id, version, title, body, quality_checks, created_at""",
                (uuid.uuid4(), parsed_id, WORKSPACE_ID, version,
                 "Preliminary research report", Jsonb(report), Jsonb(checks)),
            ).fetchone()
            _audit(conn, parsed_id, "preliminary_report_generated", {"version": version})
        return jsonify({"report": dict(row), "notice": "Preliminary report generated. It is not decision-ready or independently verified."}), 201
    except psycopg.Error:
        current_app.logger.exception("ORACLE preliminary report generation failed.")
        return _json_error("ORACLE could not generate this report.", 503)


def _request_json_from_fixed_host(url, expected_host):
    """Bounded JSON GET to a hard-coded public metadata provider; redirects stay on-host."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != expected_host:
        raise ValueError("Unapproved metadata provider URL.")

    class SameHostRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            target = urlsplit(newurl)
            if target.scheme != "https" or target.hostname != expected_host:
                raise urllib.error.HTTPError(newurl, code, "Cross-host redirect blocked", headers, fp)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    request_obj = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "FFEDOGE-ORACLE/0.1 (research metadata discovery)"},
    )
    opener = urllib.request.build_opener(SameHostRedirect)
    with opener.open(request_obj, timeout=8) as response:
        payload = response.read(2_000_001)
    if len(payload) > 2_000_000:
        raise ValueError("Metadata provider response exceeded the size limit.")
    return json.loads(payload.decode("utf-8"))


def _crossref_candidate(item):
    titles = item.get("title") or []
    title = titles[0].strip() if titles and isinstance(titles[0], str) else ""
    url = _safe_source_url(item.get("URL", ""))
    if not title or not url:
        return None
    date_parts = (
        (item.get("published") or {}).get("date-parts")
        or (item.get("published-print") or {}).get("date-parts")
        or []
    )
    published_at = None
    if date_parts and date_parts[0]:
        parts = date_parts[0]
        try:
            year, month, day = (parts + [1, 1])[:3]
            published_at = datetime(int(year), int(month), int(day), tzinfo=timezone.utc)
        except (ValueError, TypeError, OverflowError):
            published_at = None
    return {
        "url": url, "title": title[:300], "publisher": str(item.get("publisher") or "")[:200],
        "published_at": published_at, "source_type": "academic",
        "provider": "Crossref",
    }


def _openalex_candidate(item):
    title = item.get("title")
    doi = item.get("doi")
    url = _safe_source_url(doi or "")
    if not isinstance(title, str) or not title.strip() or not url:
        return None
    year = item.get("publication_year")
    published_at = None
    if isinstance(year, int) and 1000 <= year <= 9999:
        published_at = datetime(year, 1, 1, tzinfo=timezone.utc)
    return {
        "url": url, "title": title.strip()[:300], "publisher": "OpenAlex-indexed work",
        "published_at": published_at, "source_type": "academic",
        "provider": "OpenAlex",
    }


@oracle_api.post("/assignments/<assignment_id>/discover")
@require_memory_auth
def discover_academic_sources(assignment_id):
    """Find scholarly metadata from fixed public indexes; do not claim full-text retrieval."""
    try:
        parsed_id = uuid.UUID(assignment_id)
    except (ValueError, TypeError):
        return _json_error("Invalid assignment ID.", 400)
    try:
        with _connect() as conn:
            assignment = conn.execute(
                """SELECT id, objective, scope FROM public.oracle_assignments
                   WHERE id = %s AND workspace = %s""",
                (parsed_id, WORKSPACE_ID),
            ).fetchone()
            if not assignment:
                return _json_error("Research assignment not found.", 404)

            query = (assignment["objective"] + " " + assignment["scope"]).strip()[:1800]
            crossref_url = "https://api.crossref.org/works?" + urlencode({
                "query.bibliographic": query, "rows": 6,
                "select": "DOI,title,publisher,published,published-print,URL,type",
            })
            openalex_url = "https://api.openalex.org/works?" + urlencode({
                "search": query, "per-page": 6,
                "select": "id,doi,title,publication_year",
            })
            candidates, warnings = [], []
            for provider, url, host, parser, result_path in (
                ("Crossref", crossref_url, "api.crossref.org", _crossref_candidate, ("message", "items")),
                ("OpenAlex", openalex_url, "api.openalex.org", _openalex_candidate, ("results",)),
            ):
                try:
                    payload = _request_json_from_fixed_host(url, host)
                    records = payload
                    for key in result_path:
                        records = records[key]
                    for item in records:
                        candidate = parser(item)
                        if candidate:
                            candidates.append(candidate)
                except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError) as exc:
                    current_app.logger.warning("ORACLE %s metadata discovery failed: %s", provider, type(exc).__name__)
                    warnings.append(provider + " metadata search was unavailable.")

            saved, seen = [], set()
            for candidate in candidates:
                if candidate["url"] in seen:
                    continue
                seen.add(candidate["url"])
                exists = conn.execute(
                    """SELECT id FROM public.oracle_sources
                       WHERE assignment_id = %s AND workspace = %s AND url = %s LIMIT 1""",
                    (parsed_id, WORKSPACE_ID, candidate["url"]),
                ).fetchone()
                if exists:
                    continue
                source_id = uuid.uuid4()
                row = conn.execute(
                    """INSERT INTO public.oracle_sources
                       (id, assignment_id, workspace, url, title, publisher, source_type,
                        published_at, accessed_at, retrieval_status, verification_notes, content_excerpt)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now(),
                               'metadata_discovered_unretrieved', %s, '')
                       RETURNING id, url, title, publisher, source_type, published_at,
                                 retrieval_status, verification_notes""",
                    (source_id, parsed_id, WORKSPACE_ID, candidate["url"],
                     candidate["title"], candidate["publisher"], candidate["source_type"],
                     candidate["published_at"],
                     "Metadata discovered through " + candidate["provider"] +
                     "; full text not retrieved and claims not verified."),
                ).fetchone()
                saved.append(dict(row))
            _audit(conn, parsed_id, "academic_metadata_discovery", {
                "saved": len(saved), "providers": ["Crossref", "OpenAlex"],
                "warnings": warnings,
            })
        return jsonify({
            "sources": saved, "discovered": len(saved),
            "providers": ["Crossref", "OpenAlex"], "warnings": warnings,
            "notice": "Scholarly metadata discovered. Full source retrieval and claim verification are not performed."
        })
    except psycopg.Error:
        current_app.logger.exception("ORACLE academic discovery database operation failed.")
        return _json_error("ORACLE could not save discovered metadata.", 503)


def _post_json_to_fixed_host(url, expected_host, body):
    """Bounded POST to a fixed public API host; block cross-host redirects."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != expected_host:
        raise ValueError("Unapproved API provider URL.")

    class SameHostRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            target = urlsplit(newurl)
            if target.scheme != "https" or target.hostname != expected_host:
                raise urllib.error.HTTPError(newurl, code, "Cross-host redirect blocked", headers, fp)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    request_obj = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Accept": "application/json", "Content-Type": "application/json",
                 "User-Agent": "FFEDOGE-ORACLE/0.1 (official grant metadata search)"},
    )
    opener = urllib.request.build_opener(SameHostRedirect)
    with opener.open(request_obj, timeout=10) as response:
        payload = response.read(2_000_001)
    if len(payload) > 2_000_000:
        raise ValueError("Grants.gov response exceeded the size limit.")
    return json.loads(payload.decode("utf-8"))


def _parse_grants_posted_date(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d-%H-%M-%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


@oracle_api.post("/assignments/<assignment_id>/grants/discover")
@require_memory_auth
def discover_grants_gov(assignment_id):
    """Search the official, unauthenticated Grants.gov public search API."""
    try:
        parsed_id = uuid.UUID(assignment_id)
    except (ValueError, TypeError):
        return _json_error("Invalid assignment ID.", 400)
    try:
        with _connect() as conn:
            assignment = conn.execute(
                """SELECT id, objective, scope FROM public.oracle_assignments
                   WHERE id = %s AND workspace = %s""",
                (parsed_id, WORKSPACE_ID),
            ).fetchone()
            if not assignment:
                return _json_error("Research assignment not found.", 404)
            query = (assignment["objective"] + " " + assignment["scope"]).strip()[:1500]
            search = _post_json_to_fixed_host(
                "https://api.grants.gov/v1/api/search2", "api.grants.gov",
                {"keyword": query, "rows": 5, "startRecordNum": 0,
                 "oppStatuses": "forecasted|posted", "fundingInstruments": "G"},
            )
            if search.get("errorcode") != 0:
                return _json_error("Grants.gov did not return a successful search response.", 502)
            hits = ((search.get("data") or {}).get("oppHits") or [])
            saved, seen, warnings = [], set(), []
            for hit in hits:
                opportunity_id = str(hit.get("id", ""))
                if not opportunity_id.isdigit() or opportunity_id in seen:
                    continue
                seen.add(opportunity_id)
                detail = None
                try:
                    detail_response = _post_json_to_fixed_host(
                        "https://api.grants.gov/v1/api/fetchOpportunity", "api.grants.gov",
                        {"opportunityId": int(opportunity_id)},
                    )
                    if detail_response.get("errorcode") == 0:
                        detail = detail_response.get("data") or {}
                except (OSError, ValueError, TypeError, urllib.error.URLError):
                    warnings.append("Some opportunity detail records could not be retrieved.")
                synopsis = (detail or {}).get("synopsis") or {}
                title = str((detail or {}).get("opportunityTitle") or hit.get("title") or "Untitled opportunity")[:300]
                agency = str(synopsis.get("agencyName") or hit.get("agencyName") or "Grants.gov")[:200]
                opportunity_number = str((detail or {}).get("opportunityNumber") or hit.get("number") or "")
                status = str(hit.get("oppStatus") or "unknown")
                eligible = [
                    str(item.get("description", "")) for item in (synopsis.get("applicantTypes") or [])
                    if isinstance(item, dict) and item.get("description")
                ]
                alns = [
                    str(item.get("alnNumber", "")) for item in ((detail or {}).get("alns") or [])
                    if isinstance(item, dict) and item.get("alnNumber")
                ]
                excerpt = {
                    "opportunity_id": opportunity_id,
                    "opportunity_number": opportunity_number,
                    "title": title,
                    "agency": agency,
                    "status_at_search": status,
                    "open_date": hit.get("openDate"),
                    "close_date": hit.get("closeDate"),
                    "deadline_detail": synopsis.get("responseDateDesc"),
                    "posted_date": synopsis.get("postingDateStr"),
                    "last_updated_date": synopsis.get("lastUpdatedDate"),
                    "award_floor": synopsis.get("awardFloorFormatted") or synopsis.get("awardFloor"),
                    "award_ceiling": synopsis.get("awardCeilingFormatted") or synopsis.get("awardCeiling"),
                    "cost_sharing_required": synopsis.get("costSharing"),
                    "eligible_applicants_from_api": eligible,
                    "assistance_listings": alns,
                    "description_excerpt": str(synopsis.get("synopsisDesc") or "")[:7000],
                    "official_detail_retrieved": bool(detail),
                }
                url = "https://www.grants.gov/search-results-detail/" + opportunity_id
                existing = conn.execute(
                    """SELECT id FROM public.oracle_sources
                       WHERE assignment_id = %s AND workspace = %s AND url = %s LIMIT 1""",
                    (parsed_id, WORKSPACE_ID, url),
                ).fetchone()
                if existing:
                    continue
                source_id = uuid.uuid4()
                retrieval_status = "official_api_retrieved_metadata_only" if detail else "metadata_discovered_unretrieved"
                notes = (
                    "Official Grants.gov search and fetchOpportunity API metadata retrieved; "
                    "the complete funding notice, attachments, eligibility details, and current application status still require review."
                    if detail else
                    "Official Grants.gov search result only; full opportunity details were not retrieved."
                )
                row = conn.execute(
                    """INSERT INTO public.oracle_sources
                       (id, assignment_id, workspace, url, title, publisher, source_type,
                        published_at, accessed_at, retrieval_status, verification_notes, content_excerpt)
                       VALUES (%s, %s, %s, %s, %s, %s, 'official', %s, now(), %s, %s, %s)
                       RETURNING id, url, title, publisher, source_type, published_at,
                                 retrieval_status, verification_notes, content_excerpt""",
                    (source_id, parsed_id, WORKSPACE_ID, url, title, agency,
                     _parse_grants_posted_date(synopsis.get("postingDateStr")), retrieval_status,
                     notes, json.dumps(excerpt, ensure_ascii=False)),
                ).fetchone()
                saved.append(dict(row))
            _audit(conn, parsed_id, "grants_gov_discovery", {
                "saved": len(saved), "search_hit_count": (search.get("data") or {}).get("hitCount", 0),
                "warnings": warnings,
            })
        return jsonify({
            "sources": saved, "discovered": len(saved),
            "hit_count": (search.get("data") or {}).get("hitCount", 0),
            "warnings": warnings,
            "notice": "Official Grants.gov opportunity metadata saved. Review each official notice; eligibility and availability are not certified."
        })
    except (OSError, ValueError, TypeError, KeyError, urllib.error.URLError):
        current_app.logger.exception("ORACLE Grants.gov discovery failed.")
        return _json_error("Grants.gov search is temporarily unavailable.", 502)
    except psycopg.Error:
        current_app.logger.exception("ORACLE Grants.gov database operation failed.")
        return _json_error("ORACLE could not save Grants.gov results.", 503)
