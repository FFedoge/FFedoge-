"""Owner-managed, database-backed agent identities and scoped memory access.

Agent credentials are short-lived signed tokens. Every agent request re-checks
identity status, workspace membership, expiry, and the requested capability in
Postgres so suspension, revocation, or grant removal takes effect immediately.
"""
from __future__ import annotations

import time
import uuid
from functools import wraps

import psycopg
from flask import Blueprint, current_app, g, jsonify, request
from psycopg.types.json import Jsonb

import memory_api as memory
from agent_permissions import is_authorized, validate_requested_capabilities
from github_workspace import (
    GitHubWorkspaceError,
    read_agent_file,
    reject_embedded_secrets,
    validate_repository_path,
    write_agent_file,
)

agent_api = Blueprint("agent_api", __name__, url_prefix="/memory")
AGENT_TOKEN_MAX_AGE_SECONDS = 15 * 60
AGENT_ROLES = frozenset({"maintainer", "builder", "researcher", "operator", "auditor"})
ACTIVE_AGENT_CAPABILITIES = frozenset({
    "memory.read", "memory.write", "tasks.read", "tasks.write", "tasks.execute",
    "code.read", "code.write", "code.submit", "deploy.request",
})


def _error(message: str, status: int):
    return jsonify({"error": message}), status


def _audit(conn, *, workspace_id, principal_id, agent_id, capability, action,
           target="", outcome="success", details=None, approval_id=None):
    conn.execute(
        """
        INSERT INTO public.agent_audit_events
            (event_id, workspace_id, agent_id, principal_id, capability,
             action, target, outcome, approval_id, details_json, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        """,
        (
            str(uuid.uuid4()), workspace_id, agent_id, principal_id,
            capability, action, target, outcome, approval_id, Jsonb(details or {}),
        ),
    )


def require_agent_capability(capability):
    def decorate(handler):
        @wraps(handler)
        def wrapped(*args, **kwargs):
            value = request.headers.get("Authorization", "")
            scheme, separator, token = value.partition(" ")
            if not separator or scheme.lower() != "bearer" or not token.strip():
                return _error("Agent sign-in is required.", 401)
            try:
                payload = memory._serializer().loads(
                    token.strip(), max_age=AGENT_TOKEN_MAX_AGE_SECONDS
                )
            except (memory.BadSignature, memory.SignatureExpired,
                    memory.MemoryConfigurationError):
                return _error("Agent token is invalid or expired.", 401)

            agent_id = payload.get("sub")
            workspace_id = payload.get("workspace")
            issued_at_ns = payload.get("iat_ns")
            if (payload.get("scope") != "agent"
                    or not isinstance(agent_id, str)
                    or not isinstance(workspace_id, str)
                    or not isinstance(issued_at_ns, int)):
                return _error("Agent token is invalid.", 401)

            try:
                with memory._connect() as conn:
                    row = conn.execute(
                        """
                        SELECT ai.agent_id, ai.workspace_id, ai.role, ai.status,
                               ai.expires_at, ai.revoked_at, wm.status AS membership_status,
                               EXISTS (
                                   SELECT 1 FROM public.agent_capability_grants grant_row
                                   WHERE grant_row.agent_id = ai.agent_id
                                     AND grant_row.capability = %s
                               ) AS has_capability,
                               ARRAY(
                                   SELECT granted.capability
                                   FROM public.agent_capability_grants granted
                                   WHERE granted.agent_id = ai.agent_id
                                   ORDER BY granted.capability
                               ) AS granted_capabilities
                        FROM public.agent_identities ai
                        JOIN public.workspace_memberships wm
                          ON wm.workspace_id = ai.workspace_id
                         AND wm.principal_id = ai.agent_id
                         AND wm.principal_type = 'agent'
                        WHERE ai.agent_id = %s AND ai.workspace_id = %s
                        """,
                        (capability, agent_id, workspace_id),
                    ).fetchone()
                if not row:
                    return _error("Agent access is not authorized.", 403)
                if row["status"] != "active" or row["membership_status"] != "active":
                    return _error("Agent access has been suspended or revoked.", 403)
                if row["expires_at"] and row["expires_at"].timestamp() <= time.time():
                    return _error("Agent identity has expired.", 403)
                if row["revoked_at"] and issued_at_ns <= int(row["revoked_at"].timestamp() * 1_000_000_000):
                    return _error("Agent token was invalidated. Request a new token.", 401)
                if not row["has_capability"] or not is_authorized(row["role"], capability):
                    return _error("Agent lacks the required capability.", 403)
                g.agent_id = agent_id
                g.agent_workspace = workspace_id
                g.agent_role = row["role"]
                g.agent_capabilities = row["granted_capabilities"]
            except (memory.MemoryConfigurationError, psycopg.Error):
                current_app.logger.exception("Agent authorization lookup failed.")
                return _error("Agent authorization is temporarily unavailable.", 503)
            return handler(*args, **kwargs)
        return wrapped
    return decorate


@agent_api.get("/agents")
@memory.require_memory_auth
def list_agents():
    try:
        with memory._connect() as conn:
            rows = conn.execute(
                """
                SELECT ai.agent_id, ai.workspace_id, ai.display_name, ai.role,
                       ai.status, ai.created_at, ai.updated_at, ai.expires_at,
                       ai.revoked_at,
                       COALESCE(array_agg(grant_row.capability)
                           FILTER (WHERE grant_row.capability IS NOT NULL), ARRAY[]::text[])
                           AS capabilities
                FROM public.agent_identities ai
                LEFT JOIN public.agent_capability_grants grant_row
                  ON grant_row.agent_id = ai.agent_id
                WHERE ai.workspace_id = 'ffedoge'
                GROUP BY ai.agent_id
                ORDER BY ai.created_at DESC
                """
            ).fetchall()
        return jsonify({"agents": rows})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to list FFEDOGE agents.")
        return _error("Agent registry is temporarily unavailable.", 503)


@agent_api.post("/agents")
@memory.require_memory_auth
def create_agent():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("An agent configuration is required.", 400)
    name, role, requested = data.get("display_name"), data.get("role"), data.get("capabilities", [])
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        return _error("Agent name must be between 1 and 100 characters.", 400)
    if not isinstance(role, str) or role.strip().lower() not in AGENT_ROLES:
        return _error("Choose a valid non-owner agent role.", 400)
    role = role.strip().lower()
    if not isinstance(requested, list) or len(requested) > 30:
        return _error("Capabilities must be a list of up to 30 entries.", 400)
    approved = validate_requested_capabilities(role, requested)
    normalized_requested = [
        item.strip().lower() for item in requested if isinstance(item, str)
    ]
    if (len(normalized_requested) != len(requested)
            or len(set(normalized_requested)) != len(normalized_requested)
            or set(approved) != set(normalized_requested)):
        return _error("One or more requested capabilities are not permitted for this role.", 400)
    if not set(normalized_requested).issubset(ACTIVE_AGENT_CAPABILITIES):
        return _error(
            "Only capabilities with implemented, tested enforcement routes can be granted.",
            400,
        )

    agent_id = str(uuid.uuid4())
    try:
        with memory._connect() as conn:
            conn.execute(
                """
                INSERT INTO public.agent_identities
                    (agent_id, workspace_id, display_name, role, status, created_at, updated_at)
                VALUES (%s, 'ffedoge', %s, %s, 'active', now(), now())
                """,
                (agent_id, name.strip(), role),
            )
            conn.execute(
                """
                INSERT INTO public.workspace_memberships
                    (workspace_id, principal_id, principal_type, role, status, created_at, updated_at)
                VALUES ('ffedoge', %s, 'agent', %s, 'active', now(), now())
                """,
                (agent_id, role),
            )
            for item in approved:
                conn.execute(
                    """
                    INSERT INTO public.agent_capability_grants
                        (agent_id, capability, granted_by, created_at)
                    VALUES (%s, %s, 'admin', now())
                    """,
                    (agent_id, item),
                )
            _audit(
                conn, workspace_id="ffedoge", principal_id="admin",
                agent_id=agent_id, capability="agents.manage",
                action="agent.created", target=agent_id,
                details={"role": role, "capabilities": list(approved)},
            )
        return jsonify({
            "agent": {
                "agent_id": agent_id, "display_name": name.strip(),
                "role": role, "status": "active", "capabilities": list(approved),
            }
        }), 201
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to create FFEDOGE agent.")
        return _error("Agent could not be created. Try again shortly.", 503)


@agent_api.post("/agents/<agent_id>/token")
@memory.require_memory_auth
def issue_agent_token(agent_id):
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                SELECT ai.agent_id, ai.workspace_id, ai.status, ai.role,
                       ai.expires_at, ai.revoked_at, wm.status AS membership_status
                FROM public.agent_identities ai
                JOIN public.workspace_memberships wm
                  ON wm.workspace_id = ai.workspace_id
                 AND wm.principal_id = ai.agent_id
                 AND wm.principal_type = 'agent'
                WHERE ai.agent_id = %s AND ai.workspace_id = 'ffedoge'
                """,
                (agent_id,),
            ).fetchone()
            if not row or row["status"] != "active" or row["membership_status"] != "active":
                return _error("Active agent not found.", 404)
            if row["expires_at"] and row["expires_at"].timestamp() <= time.time():
                return _error("Agent identity has expired.", 403)
            grants = conn.execute(
                "SELECT capability FROM public.agent_capability_grants WHERE agent_id = %s ORDER BY capability",
                (agent_id,),
            ).fetchall()
            capabilities = [item["capability"] for item in grants]
            issued_at_ns = time.time_ns()
            token = memory._serializer().dumps({
                "sub": agent_id, "scope": "agent", "workspace": row["workspace_id"],
                "iat_ns": issued_at_ns,
            })
            _audit(
                conn, workspace_id=row["workspace_id"], principal_id="admin",
                agent_id=agent_id, capability="agents.manage",
                action="agent.token_issued", target=agent_id,
            )
        return jsonify({
            "agent_id": agent_id, "token": token,
            "token_type": "Bearer", "expires_in": AGENT_TOKEN_MAX_AGE_SECONDS,
            "capabilities": capabilities,
        })
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to issue FFEDOGE agent token.")
        return _error("Agent token could not be issued.", 503)


@agent_api.patch("/agents/<agent_id>")
@memory.require_memory_auth
def update_agent_status(agent_id):
    data = request.get_json(silent=True)
    status = data.get("status") if isinstance(data, dict) else None
    if status not in {"active", "suspended", "revoked"}:
        return _error("Choose active, suspended, or revoked.", 400)
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                UPDATE public.agent_identities
                SET status = %s, updated_at = now(), revoked_at = now()
                WHERE agent_id = %s AND workspace_id = 'ffedoge'
                RETURNING agent_id, role, status
                """,
                (status, agent_id),
            ).fetchone()
            if not row:
                return _error("Agent not found.", 404)
            conn.execute(
                """
                UPDATE public.workspace_memberships
                SET status = %s, updated_at = now()
                WHERE workspace_id = 'ffedoge' AND principal_id = %s
                  AND principal_type = 'agent'
                """,
                (status, agent_id),
            )
            _audit(
                conn, workspace_id="ffedoge", principal_id="admin",
                agent_id=agent_id, capability="agents.manage",
                action="agent.status_changed", target=agent_id,
                details={"status": status},
            )
        return jsonify({"agent": dict(row)})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to update FFEDOGE agent status.")
        return _error("Agent status could not be updated.", 503)


@agent_api.get("/agent/session")
@require_agent_capability("memory.read")
def agent_session():
    return jsonify({
        "agent_id": g.agent_id,
        "workspace": g.agent_workspace,
        "role": g.agent_role,
        "capabilities": list(g.agent_capabilities),
    })


@agent_api.get("/agent/items")
@require_agent_capability("memory.read")
def agent_list_memories():
    query = request.args.get("q", "").strip()[:200]
    try:
        limit = min(max(int(request.args.get("limit", "50")), 1), 100)
    except ValueError:
        return _error("Invalid pagination values.", 400)
    like = f"%{query}%"
    try:
        with memory._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, project, kind, title, content, tags_json, source,
                       confidence, created_at, updated_at
                FROM public.memory_items
                WHERE workspace = %s AND archived = false
                  AND (%s = '' OR title ILIKE %s OR content ILIKE %s)
                ORDER BY updated_at DESC LIMIT %s
                """,
                (g.agent_workspace, query, like, like, limit),
            ).fetchall()
            _audit(
                conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                agent_id=g.agent_id, capability="memory.read",
                action="memory.list", outcome="success",
            )
        return jsonify({"items": rows, "limit": limit})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Agent memory read failed.")
        return _error("Agent memory is temporarily unavailable.", 503)


@agent_api.post("/agent/items")
@require_agent_capability("memory.write")
def agent_create_memory():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("A memory record is required.", 400)
    title, content = data.get("title"), data.get("content")
    kind = data.get("kind", "other")
    project = data.get("project", "general")
    tags = data.get("tags", [])
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
        return _error("Title must be between 1 and 200 characters.", 400)
    if not isinstance(content, str) or not 1 <= len(content.strip()) <= 50000:
        return _error("Memory content must be between 1 and 50,000 characters.", 400)
    if not isinstance(kind, str) or kind not in memory.ALLOWED_KINDS:
        return _error("Choose a valid memory category.", 400)
    if not isinstance(project, str) or not 1 <= len(project.strip()) <= 80:
        return _error("Project must be between 1 and 80 characters.", 400)
    if not isinstance(tags, list) or len(tags) > 30 or any(
        not isinstance(tag, str) or len(tag) > 50 for tag in tags
    ):
        return _error("Tags must be a list of up to 30 short text labels.", 400)
    item_id = str(uuid.uuid4())
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO public.memory_items
                    (id, workspace, project, kind, title, content, tags_json,
                     source, confidence, created_at, updated_at, archived)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now(), now(), false)
                RETURNING id, project, kind, title, content, tags_json, created_at
                """,
                (
                    item_id, g.agent_workspace, project.strip(), kind,
                    title.strip(), content.strip(), Jsonb(tags),
                    "agent:" + g.agent_id, "agent-generated",
                ),
            ).fetchone()
            _audit(
                conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                agent_id=g.agent_id, capability="memory.write",
                action="memory.created", target=item_id,
            )
        return jsonify({"item": row}), 201
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Agent memory write failed.")
        return _error("Agent memory could not be saved.", 503)



@agent_api.get("/agent/checkpoints")
@require_agent_capability("tasks.read")
def agent_list_checkpoints():
    project = request.args.get("project", "").strip()[:80]
    try:
        with memory._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, project, task, status, state_json, next_action, created_at
                FROM public.task_checkpoints
                WHERE workspace = %s AND (%s = '' OR project = %s)
                ORDER BY created_at DESC LIMIT 100
                """,
                (g.agent_workspace, project, project),
            ).fetchall()
            _audit(
                conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                agent_id=g.agent_id, capability="tasks.read",
                action="checkpoint.list",
            )
        return jsonify({"checkpoints": rows})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Agent checkpoint read failed.")
        return _error("Agent checkpoints are temporarily unavailable.", 503)


@agent_api.post("/agent/checkpoints")
@require_agent_capability("tasks.write")
def agent_create_checkpoint():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("A task checkpoint is required.", 400)
    project, task = data.get("project"), data.get("task")
    status = data.get("status", "active")
    state = data.get("state", {})
    next_action = data.get("next_action", "")
    if not isinstance(project, str) or not project.strip() or len(project) > 80:
        return _error("Project is required (80 characters maximum).", 400)
    if not isinstance(task, str) or not task.strip() or len(task) > 200:
        return _error("Task is required (200 characters maximum).", 400)
    if not isinstance(status, str) or status not in memory.ALLOWED_CHECKPOINT_STATES:
        return _error("Invalid checkpoint status.", 400)
    if not isinstance(state, dict) or len(str(state)) > 50000:
        return _error("Checkpoint state must be a JSON object under 50,000 characters.", 400)
    if not isinstance(next_action, str) or len(next_action) > 2000:
        return _error("Next action must be 2,000 characters or less.", 400)
    checkpoint_id = str(uuid.uuid4())
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO public.task_checkpoints
                    (id, workspace, project, task, status, state_json, next_action, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, now())
                RETURNING id, project, task, status, state_json, next_action, created_at
                """,
                (
                    checkpoint_id, g.agent_workspace, project.strip(), task.strip(),
                    status, Jsonb(state), next_action,
                ),
            ).fetchone()
            _audit(
                conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                agent_id=g.agent_id, capability="tasks.write",
                action="checkpoint.created", target=checkpoint_id,
            )
        return jsonify({"checkpoint": row}), 201
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Agent checkpoint write failed.")
        return _error("Agent checkpoint could not be saved.", 503)



@agent_api.post("/agent/approvals")
@require_agent_capability("deploy.request")
def agent_request_approval():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("An approval request is required.", 400)
    action = data.get("action")
    target = data.get("target", "")
    details = data.get("details", {})
    if action != "deploy":
        return _error("Only deployment requests are currently supported.", 400)
    if target not in {"staging", "production"}:
        return _error("Approval target must be staging or production.", 400)
    if not isinstance(details, dict) or len(str(details)) > 10000:
        return _error("Approval details must be a small JSON object.", 400)
    safe_details = {
        key: value[:2000]
        for key, value in details.items()
        if key in {"reason", "commit_sha", "change_summary"}
        and isinstance(value, str)
    }
    approval_id = str(uuid.uuid4())
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO public.agent_approvals
                    (approval_id, workspace_id, requested_by, capability,
                     action, target, status, requested_at, expires_at)
                VALUES (%s, %s, %s, 'deploy.request', 'deploy', %s,
                        'pending', now(), now() + interval '24 hours')
                RETURNING approval_id, workspace_id, requested_by, capability,
                          action, target, status, requested_at, expires_at
                """,
                (approval_id, g.agent_workspace, g.agent_id, target),
            ).fetchone()
            _audit(
                conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                agent_id=g.agent_id, capability="deploy.request",
                action="approval.requested", target=target,
                outcome="approval_required", approval_id=approval_id,
                details=safe_details,
            )
        return jsonify({"approval": row}), 201
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Agent approval request failed.")
        return _error("Approval request could not be saved.", 503)


@agent_api.get("/approvals")
@memory.require_memory_auth
def owner_list_approvals():
    status = request.args.get("status", "pending").strip().lower()
    if status not in {"pending", "approved", "rejected", "expired", "cancelled", "all"}:
        return _error("Invalid approval status filter.", 400)
    try:
        with memory._connect() as conn:
            rows = conn.execute(
                """
                SELECT approval_id, workspace_id, requested_by, capability,
                       action, target, status, requested_at, expires_at,
                       decided_at, decided_by, decision_note
                FROM public.agent_approvals
                WHERE workspace_id = 'ffedoge'
                  AND (%s = 'all' OR status = %s)
                  AND (%s <> 'pending' OR expires_at > now())
                ORDER BY requested_at DESC LIMIT 100
                """,
                (status, status, status),
            ).fetchall()
        return jsonify({"approvals": rows})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to list agent approval requests.")
        return _error("Approval queue is temporarily unavailable.", 503)


@agent_api.patch("/approvals/<approval_id>")
@memory.require_memory_auth
def owner_decide_approval(approval_id):
    data = request.get_json(silent=True)
    status = data.get("status") if isinstance(data, dict) else None
    note = data.get("decision_note", "") if isinstance(data, dict) else ""
    if status not in {"approved", "rejected"}:
        return _error("Choose approved or rejected.", 400)
    if not isinstance(note, str) or len(note) > 1000:
        return _error("Decision note must be 1,000 characters or less.", 400)
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                UPDATE public.agent_approvals
                SET status = %s, decided_at = now(), decided_by = 'admin',
                    decision_note = %s
                WHERE approval_id = %s AND workspace_id = 'ffedoge'
                  AND status = 'pending' AND expires_at > now()
                RETURNING approval_id, status, decided_at, decided_by, decision_note
                """,
                (status, note, approval_id),
            ).fetchone()
            if not row:
                return _error("Approval request was not found, has expired, or was already decided.", 409)
            _audit(
                conn, workspace_id="ffedoge", principal_id="admin",
                agent_id=None, capability="permissions.manage",
                action="approval." + status, target=approval_id,
                approval_id=approval_id, details={"decision_note": note},
            )
        return jsonify({"approval": row})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to decide agent approval request.")
        return _error("Approval decision could not be saved.", 503)



@agent_api.put("/agents/<agent_id>/capabilities")
@memory.require_memory_auth
def update_agent_capabilities(agent_id):
    data = request.get_json(silent=True)
    requested = data.get("capabilities") if isinstance(data, dict) else None
    if not isinstance(requested, list) or len(requested) > 30:
        return _error("Capabilities must be a list of up to 30 entries.", 400)
    try:
        with memory._connect() as conn:
            agent = conn.execute(
                """
                SELECT role, status FROM public.agent_identities
                WHERE agent_id = %s AND workspace_id = 'ffedoge'
                """,
                (agent_id,),
            ).fetchone()
            if not agent:
                return _error("Agent not found.", 404)
            role = agent["role"]
            approved = validate_requested_capabilities(role, requested)
            normalized = [
                item.strip().lower() for item in requested if isinstance(item, str)
            ]
            if (len(normalized) != len(requested)
                    or len(set(normalized)) != len(normalized)
                    or set(approved) != set(normalized)):
                return _error("One or more capabilities are not permitted for this role.", 400)
            if not set(normalized).issubset(ACTIVE_AGENT_CAPABILITIES):
                return _error(
                    "Only capabilities with implemented, tested enforcement routes can be granted.",
                    400,
                )
            conn.execute(
                "DELETE FROM public.agent_capability_grants WHERE agent_id = %s",
                (agent_id,),
            )
            for capability in approved:
                conn.execute(
                    """
                    INSERT INTO public.agent_capability_grants
                        (agent_id, capability, granted_by, created_at)
                    VALUES (%s, %s, 'admin', now())
                    """,
                    (agent_id, capability),
                )
            _audit(
                conn, workspace_id="ffedoge", principal_id="admin",
                agent_id=agent_id, capability="agents.manage",
                action="agent.capabilities_changed", target=agent_id,
                details={"capabilities": list(approved)},
            )
        return jsonify({"agent_id": agent_id, "capabilities": list(approved)})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to update agent capability grants.")
        return _error("Agent capabilities could not be updated.", 503)



@agent_api.get("/agent/repository/file")
@require_agent_capability("code.read")
def agent_read_repository_file():
    path = request.args.get("path", "")
    try:
        safe_path = validate_repository_path(path)
    except GitHubWorkspaceError as exc:
        return _error(str(exc), 400)
    try:
        result = read_agent_file(g.agent_id, safe_path)
        with memory._connect() as conn:
            _audit(
                conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                agent_id=g.agent_id, capability="code.read",
                action="repository.file_read", target=safe_path,
            )
        return jsonify(result)
    except GitHubWorkspaceError as exc:
        current_app.logger.warning("Agent repository read unavailable: %s", str(exc))
        return _error("GitHub repository access is not configured or temporarily unavailable.", 503)
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to record agent repository read.")
        return _error("Repository access is temporarily unavailable.", 503)


@agent_api.put("/agent/repository/file")
@require_agent_capability("code.write")
def agent_write_repository_file():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("A repository file change is required.", 400)
    path, content, message = data.get("path"), data.get("content"), data.get("message")
    try:
        safe_path = validate_repository_path(path)
    except GitHubWorkspaceError as exc:
        return _error(str(exc), 400)
    if not isinstance(content, str) or len(content.encode("utf-8")) > 200000:
        return _error("File content must be text under 200 KB.", 400)
    if not isinstance(message, str) or not 1 <= len(message.strip()) <= 120:
        return _error("Commit message must be between 1 and 120 characters.", 400)
    try:
        reject_embedded_secrets(content)
    except GitHubWorkspaceError as exc:
        return _error(str(exc), 400)
    try:
        result = write_agent_file(g.agent_id, safe_path, content, message)
        with memory._connect() as conn:
            _audit(
                conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                agent_id=g.agent_id, capability="code.write",
                action="repository.file_written", target=safe_path,
                details={"branch": result["branch"], "commit_sha": result["commit_sha"] or ""},
            )
        return jsonify(result), 201
    except GitHubWorkspaceError as exc:
        current_app.logger.warning("Agent repository write unavailable: %s", str(exc))
        return _error(str(exc), 503)
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to record agent repository write.")
        return _error("Repository change could not be recorded.", 503)



@agent_api.get("/agent/audit")
@memory.require_memory_auth
def owner_list_agent_audit():
    agent_id = request.args.get("agent_id", "").strip()
    if len(agent_id) > 80:
        return _error("Agent ID filter is too long.", 400)
    try:
        limit = int(request.args.get("limit", "50"))
    except (TypeError, ValueError):
        return _error("Audit limit must be a number.", 400)
    if not 1 <= limit <= 100:
        return _error("Audit limit must be between 1 and 100.", 400)
    try:
        with memory._connect() as conn:
            rows = conn.execute(
                """
                SELECT event_id, workspace_id, agent_id, principal_id,
                       capability, action, target, outcome, approval_id,
                       details_json, created_at
                FROM public.agent_audit_events
                WHERE workspace_id = 'ffedoge'
                  AND (%s = '' OR agent_id = %s)
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (agent_id, agent_id, limit),
            ).fetchall()
        return jsonify({"events": rows})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to read agent audit events.")
        return _error("Agent audit log is temporarily unavailable.", 503)



@agent_api.post("/agent/repository/pull-request")
@require_agent_capability("code.submit")
def agent_request_repository_pull_request():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("A pull request request is required.", 400)
    title, body = data.get("title"), data.get("body", "")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
        return _error("Pull request title must be between 1 and 120 characters.", 400)
    if not isinstance(body, str) or len(body) > 5000:
        return _error("Pull request description must be 5,000 characters or less.", 400)
    try:
        from github_workspace import create_agent_pull_request
        result = create_agent_pull_request(g.agent_id, title.strip(), body)
        with memory._connect() as conn:
            _audit(
                conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                agent_id=g.agent_id, capability="code.submit",
                action="repository.pull_request_created",
                target=result.get("html_url", ""),
                details={"number": str(result.get("number", "")), "base": result.get("base", "")},
            )
        return jsonify({
            "number": result.get("number"),
            "html_url": result.get("html_url"),
            "title": result.get("title"),
            "base": result.get("base", ""),
            "head": result.get("head", ""),
        }), 201
    except GitHubWorkspaceError as exc:
        current_app.logger.warning("Agent pull request creation unavailable: %s", str(exc))
        return _error("Agent pull request could not be created: " + str(exc), 503)
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to record agent pull request.")
        return _error("Pull request could not be recorded.", 503)
