"""Owner-managed, database-backed agent identities and scoped memory access.

Agent credentials are short-lived signed tokens. Every agent request re-checks
identity status, workspace membership, expiry, and the requested capability in
Postgres so suspension, revocation, or grant removal takes effect immediately.
"""
from __future__ import annotations

import hashlib
import secrets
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
AGENT_REFRESH_TOKEN_MAX_AGE_SECONDS = 30 * 24 * 60 * 60
AGENT_ROLES = frozenset({"maintainer", "builder", "researcher", "operator", "auditor"})
ACTIVE_AGENT_CAPABILITIES = frozenset({
    "memory.read", "memory.write", "tasks.read", "tasks.write", "tasks.execute",
    "code.read", "code.write", "approval.request",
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
                    denial = None
                    denial_status = 403
                    if row["status"] != "active" or row["membership_status"] != "active":
                        denial = "agent_inactive"
                    elif row["expires_at"] and row["expires_at"].timestamp() <= time.time():
                        denial = "agent_expired"
                    elif row["revoked_at"] and issued_at_ns <= int(row["revoked_at"].timestamp() * 1_000_000_000):
                        denial = "token_revoked"
                        denial_status = 401
                    elif not row["has_capability"] or not is_authorized(row["role"], capability):
                        denial = "capability_not_granted"
                    if denial:
                        _audit(
                            conn, workspace_id=workspace_id, principal_id=agent_id,
                            agent_id=agent_id, capability=capability,
                            action="authorization.denied", target=request.path,
                            outcome="denied", details={"reason": denial},
                        )
                        message = (
                            "Agent token was invalidated. Request a new token."
                            if denial == "token_revoked"
                            else "Agent access has been denied by its current status or permissions."
                        )
                        return _error(message, denial_status)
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
            # A newly issued credential family invalidates any prior refresh family.
            conn.execute(
                """
                UPDATE public.agent_refresh_tokens
                SET revoked_at = COALESCE(revoked_at, now())
                WHERE agent_id = %s AND workspace_id = %s
                  AND used_at IS NULL AND revoked_at IS NULL
                """,
                (agent_id, row["workspace_id"]),
            )
            refresh_token = secrets.token_urlsafe(48)
            refresh_token_id = str(uuid.uuid4())
            refresh_family_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO public.agent_refresh_tokens
                    (refresh_token_id, family_id, workspace_id, agent_id,
                     token_hash, expires_at)
                VALUES (%s, %s, %s, %s, %s, now() + interval '30 days')
                """,
                (
                    refresh_token_id, refresh_family_id, row["workspace_id"],
                    agent_id, hashlib.sha256(refresh_token.encode("utf-8")).hexdigest(),
                ),
            )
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
            "refresh_token": refresh_token,
            "refresh_token_expires_in": AGENT_REFRESH_TOKEN_MAX_AGE_SECONDS,
            "capabilities": capabilities,
        })
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to issue FFEDOGE agent token.")
        return _error("Agent token could not be issued.", 503)


@agent_api.post("/agent/token/refresh")
def refresh_agent_token():
    data = request.get_json(silent=True)
    refresh_token = data.get("refresh_token") if isinstance(data, dict) else None
    if not isinstance(refresh_token, str) or not 40 <= len(refresh_token) <= 256:
        return _error("A valid agent refresh credential is required.", 400)

    token_hash = hashlib.sha256(refresh_token.encode("utf-8")).hexdigest()
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                SELECT rt.refresh_token_id, rt.family_id, rt.workspace_id,
                       rt.agent_id, rt.expires_at, rt.used_at, rt.revoked_at,
                       ai.status AS agent_status, ai.role, ai.expires_at AS agent_expires_at,
                       ai.revoked_at AS agent_revoked_at,
                       wm.status AS membership_status
                FROM public.agent_refresh_tokens rt
                JOIN public.agent_identities ai
                  ON ai.agent_id = rt.agent_id AND ai.workspace_id = rt.workspace_id
                JOIN public.workspace_memberships wm
                  ON wm.workspace_id = rt.workspace_id
                 AND wm.principal_id = rt.agent_id AND wm.principal_type = 'agent'
                WHERE rt.token_hash = %s
                FOR UPDATE OF rt
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                return _error("Agent refresh credential is invalid or expired.", 401)

            if row["used_at"] is not None:
                # Reuse indicates a copied/replayed token. Revoke the entire family
                # and invalidate all outstanding access tokens immediately.
                conn.execute(
                    "UPDATE public.agent_refresh_tokens SET revoked_at = COALESCE(revoked_at, now()) WHERE family_id = %s",
                    (row["family_id"],),
                )
                conn.execute(
                    "UPDATE public.agent_identities SET revoked_at = now(), updated_at = now() WHERE agent_id = %s",
                    (row["agent_id"],),
                )
                _audit(
                    conn, workspace_id=row["workspace_id"], principal_id=row["agent_id"],
                    agent_id=row["agent_id"], capability="agent.refresh",
                    action="agent.refresh_replay_detected", target=row["agent_id"],
                    outcome="denied",
                )
                return _error("Agent refresh credential reuse detected; the credential family was revoked.", 401)

            if row["revoked_at"] is not None or row["expires_at"].timestamp() <= time.time():
                return _error("Agent refresh credential is invalid or expired.", 401)
            if (row["agent_status"] != "active" or row["membership_status"] != "active"
                    or (row["agent_expires_at"] and row["agent_expires_at"].timestamp() <= time.time())
                    or row["agent_revoked_at"] is not None):
                return _error("Agent identity is suspended, revoked, or expired.", 403)

            next_refresh_token = secrets.token_urlsafe(48)
            next_refresh_id = str(uuid.uuid4())
            # Insert the successor before linking it from the consumed token;
            # replaced_by is a self-referential foreign key.
            conn.execute(
                """
                INSERT INTO public.agent_refresh_tokens
                    (refresh_token_id, family_id, workspace_id, agent_id,
                     token_hash, parent_token_id, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, now() + interval '30 days')
                """,
                (
                    next_refresh_id, row["family_id"], row["workspace_id"],
                    row["agent_id"],
                    hashlib.sha256(next_refresh_token.encode("utf-8")).hexdigest(),
                    row["refresh_token_id"],
                ),
            )
            conn.execute(
                """
                UPDATE public.agent_refresh_tokens
                SET used_at = now(), replaced_by = %s
                WHERE refresh_token_id = %s AND used_at IS NULL AND revoked_at IS NULL
                """,
                (next_refresh_id, row["refresh_token_id"]),
            )
            issued_at_ns = time.time_ns()
            access_token = memory._serializer().dumps({
                "sub": row["agent_id"], "scope": "agent",
                "workspace": row["workspace_id"], "iat_ns": issued_at_ns,
            })
            _audit(
                conn, workspace_id=row["workspace_id"], principal_id=row["agent_id"],
                agent_id=row["agent_id"], capability="agent.refresh",
                action="agent.token_refreshed", target=row["agent_id"],
            )
        return jsonify({
            "agent_id": row["agent_id"], "token": access_token,
            "token_type": "Bearer", "expires_in": AGENT_TOKEN_MAX_AGE_SECONDS,
            "refresh_token": next_refresh_token,
            "refresh_token_expires_in": AGENT_REFRESH_TOKEN_MAX_AGE_SECONDS,
        })
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to refresh agent credentials.")
        return _error("Agent credentials could not be refreshed.", 503)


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
@require_agent_capability("approval.request")
def agent_request_approval():
    """Create a one-action owner review request; this never executes the action."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("An approval request is required.", 400)
    action = data.get("action")
    target = data.get("target", "")
    details = data.get("details", {})
    requested_actions = {
        "code.submit": ("code.submit", "code.submit"),
        "deploy": ("deploy.execute", "deploy"),
        "external.communication": ("external.send", "external.communication"),
        "data.delete": ("data.delete", "data.delete"),
        "security.change": ("security.change", "security.change"),
        "spend": ("spend.execute", "spend"),
        "private_data.access": ("private_data.read", "private_data.access"),
    }
    if not isinstance(action, str) or action not in requested_actions:
        return _error("This action is not available for approval requests.", 400)
    if not isinstance(target, str) or not 1 <= len(target.strip()) <= 200:
        return _error("Approval target must be between 1 and 200 characters.", 400)
    target = target.strip()
    if action == "deploy" and target not in {"staging", "production"}:
        return _error("Deployment target must be staging or production.", 400)
    if action == "code.submit" and target != "ffedoge-agent/" + g.agent_id:
        return _error("Code submission approval must target this agent's development branch.", 400)
    if not isinstance(details, dict) or len(str(details)) > 10000:
        return _error("Approval details must be a small JSON object.", 400)
    capability, stored_action = requested_actions[action]
    safe_details = {
        key: value[:2000]
        for key, value in details.items()
        if key in {"reason", "commit_sha", "change_summary", "requested_amount"}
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
                VALUES (%s, %s, %s, %s, %s, %s,
                        'pending', now(), now() + interval '24 hours')
                RETURNING approval_id, workspace_id, requested_by, capability,
                          action, target, status, requested_at, expires_at
                """,
                (approval_id, g.agent_workspace, g.agent_id, capability,
                 stored_action, target),
            ).fetchone()
            _audit(
                conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                agent_id=g.agent_id, capability="approval.request",
                action="approval.requested", target=target,
                outcome="approval_required", approval_id=approval_id,
                details={"requested_capability": capability, **safe_details},
            )
        return jsonify({
            "approval": row,
            "execution": "not_performed",
            "message": "This request is waiting for owner review. Approval does not execute the action.",
        }), 201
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
                SELECT approval_row.approval_id, approval_row.workspace_id,
                       approval_row.requested_by, approval_row.capability,
                       approval_row.action, approval_row.target, approval_row.status,
                       approval_row.requested_at, approval_row.expires_at,
                       approval_row.decided_at, approval_row.decided_by,
                       approval_row.decision_note,
                       COALESCE((
                           SELECT audit_event.details_json
                           FROM public.agent_audit_events audit_event
                           WHERE audit_event.approval_id = approval_row.approval_id
                             AND audit_event.action = 'approval.requested'
                           ORDER BY audit_event.created_at DESC
                           LIMIT 1
                       ), '{}'::jsonb) AS request_details
                FROM public.agent_approvals approval_row
                WHERE approval_row.workspace_id = 'ffedoge'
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
        reject_embedded_secrets(title.strip() + " " + body)
    except GitHubWorkspaceError as exc:
        return _error(str(exc), 400)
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


@agent_api.get("/agent/runtime")
@memory.require_memory_auth
def owner_get_agent_runtime():
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                SELECT workspace_id, mode, updated_by, note, updated_at
                FROM public.agent_runtime_controls
                WHERE workspace_id = 'ffedoge'
                """
            ).fetchone()
        if not row:
            return _error("Agent runtime controls are not installed. Apply migration 006 in staging first.", 503)
        return jsonify({"runtime": row})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to read agent runtime mode.")
        return _error("Agent runtime controls are temporarily unavailable.", 503)


@agent_api.patch("/agent/runtime")
@memory.require_memory_auth
def owner_update_agent_runtime():
    data = request.get_json(silent=True)
    mode = data.get("mode") if isinstance(data, dict) else None
    note = data.get("note", "") if isinstance(data, dict) else ""
    if mode not in {"autonomous", "supervised", "emergency"}:
        return _error("Choose autonomous, supervised, or emergency mode.", 400)
    if not isinstance(note, str) or len(note) > 500:
        return _error("Runtime note must be 500 characters or less.", 400)
    try:
        with memory._connect() as conn:
            previous = conn.execute(
                "SELECT mode FROM public.agent_runtime_controls WHERE workspace_id = 'ffedoge'"
            ).fetchone()
            if not previous:
                return _error("Agent runtime controls are not installed. Apply migration 006 in staging first.", 503)
            row = conn.execute(
                """
                UPDATE public.agent_runtime_controls
                SET mode = %s, updated_by = 'admin', note = %s, updated_at = now()
                WHERE workspace_id = 'ffedoge'
                RETURNING workspace_id, mode, updated_by, note, updated_at
                """,
                (mode, note.strip()),
            ).fetchone()
            _audit(
                conn, workspace_id="ffedoge", principal_id="admin",
                agent_id=None, capability="permissions.manage",
                action="agent.runtime_mode_changed", target=mode,
                details={"previous_mode": previous["mode"], "mode": mode, "note": note.strip()},
            )
        return jsonify({
            "runtime": row,
            "worker_effect": (
                "New job claims are blocked. A job already being processed may finish and be recorded."
                if mode == "emergency"
                else "The worker will apply this mode on its next queue poll."
            ),
        })
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to update agent runtime mode.")
        return _error("Agent runtime mode could not be changed.", 503)


@agent_api.post("/agent/jobs")
@memory.require_memory_auth
def owner_create_agent_job():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("An agent job is required.", 400)
    agent_id = data.get("agent_id")
    title = data.get("title")
    instructions = data.get("instructions")
    project = data.get("project", "general")
    input_data = data.get("input", {})
    max_attempts = data.get("max_attempts", 3)
    if not isinstance(agent_id, str) or not 1 <= len(agent_id) <= 80:
        return _error("Choose a valid agent identity.", 400)
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 160:
        return _error("Job title must be between 1 and 160 characters.", 400)
    if not isinstance(instructions, str) or not 1 <= len(instructions.strip()) <= 10000:
        return _error("Job instructions must be between 1 and 10,000 characters.", 400)
    if not isinstance(project, str) or not 1 <= len(project.strip()) <= 80:
        return _error("Project must be between 1 and 80 characters.", 400)
    if not isinstance(input_data, dict) or len(str(input_data)) > 50000:
        return _error("Job input must be a JSON object under 50,000 characters.", 400)
    try:
        reject_embedded_secrets(instructions + "\\n" + str(input_data))
    except GitHubWorkspaceError as exc:
        return _error(str(exc), 400)
    if not isinstance(max_attempts, int) or isinstance(max_attempts, bool) or not 1 <= max_attempts <= 5:
        return _error("Maximum attempts must be between 1 and 5.", 400)
    job_id = str(uuid.uuid4())
    try:
        with memory._connect() as conn:
            agent = conn.execute(
                """
                SELECT ai.role, ai.status, ai.expires_at, ai.revoked_at,
                       wm.status AS membership_status,
                       EXISTS (
                           SELECT 1 FROM public.agent_capability_grants grant_row
                           WHERE grant_row.agent_id = ai.agent_id
                             AND grant_row.capability = 'tasks.execute'
                       ) AS has_execution_grant
                FROM public.agent_identities ai
                JOIN public.workspace_memberships wm
                  ON wm.workspace_id = ai.workspace_id
                 AND wm.principal_id = ai.agent_id
                 AND wm.principal_type = 'agent'
                WHERE ai.agent_id = %s AND ai.workspace_id = 'ffedoge'
                """,
                (agent_id,),
            ).fetchone()
            if not agent or agent["status"] != "active" or agent["membership_status"] != "active":
                return _error("Active agent not found.", 404)
            if agent["expires_at"] is not None and agent["expires_at"].timestamp() <= time.time():
                return _error("Agent identity has expired and cannot receive new work.", 403)
            if not agent["has_execution_grant"] or not is_authorized(agent["role"], "tasks.execute"):
                return _error("This agent has not been granted task execution.", 403)
            row = conn.execute(
                """
                INSERT INTO public.agent_jobs
                    (job_id, workspace_id, agent_id, created_by, title,
                     instructions, project, input_json, status, max_attempts,
                     created_at, expires_at, updated_at)
                VALUES (%s, 'ffedoge', %s, 'admin', %s, %s, %s, %s,
                        'pending', %s, now(), now() + interval '7 days', now())
                RETURNING job_id, agent_id, title, project, status,
                          attempt_count, max_attempts, created_at, expires_at
                """,
                (
                    job_id, agent_id, title.strip(), instructions.strip(),
                    project.strip(), Jsonb(input_data), max_attempts,
                ),
            ).fetchone()
            _audit(
                conn, workspace_id="ffedoge", principal_id="admin",
                agent_id=agent_id, capability="tasks.write",
                action="agent.job_created", target=job_id,
                details={"title": title.strip(), "project": project.strip()},
            )
        return jsonify({"job": row}), 201
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to create agent job.")
        return _error("Agent job could not be queued.", 503)


@agent_api.get("/agent/jobs")
@memory.require_memory_auth
def owner_list_agent_jobs():
    status = request.args.get("status", "all").strip().lower()
    agent_id = request.args.get("agent_id", "").strip()
    if status not in {"all", "pending", "running", "succeeded", "failed", "cancelled"}:
        return _error("Invalid job status filter.", 400)
    if len(agent_id) > 80:
        return _error("Agent ID filter is too long.", 400)
    try:
        limit = int(request.args.get("limit", "50"))
    except (TypeError, ValueError):
        return _error("Job limit must be a number.", 400)
    if not 1 <= limit <= 100:
        return _error("Job limit must be between 1 and 100.", 400)
    try:
        with memory._connect() as conn:
            rows = conn.execute(
                """
                SELECT job_id, agent_id, title, project, status, result_json,
                       attempt_count, max_attempts, error_code, owner_approved_at,
                       created_at, claimed_at, finished_at, expires_at
                FROM public.agent_jobs
                WHERE workspace_id = 'ffedoge'
                  AND (%s = 'all' OR status = %s)
                  AND (%s = '' OR agent_id = %s)
                ORDER BY created_at DESC LIMIT %s
                """,
                (status, status, agent_id, agent_id, limit),
            ).fetchall()
        return jsonify({"jobs": rows})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to list agent jobs.")
        return _error("Agent job queue is temporarily unavailable.", 503)


@agent_api.post("/agent/jobs/<job_id>/cancel")
@memory.require_memory_auth
def owner_cancel_agent_job(job_id):
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                UPDATE public.agent_jobs
                SET status = 'cancelled', finished_at = now(),
                    lease_expires_at = NULL, updated_at = now()
                WHERE job_id = %s AND workspace_id = 'ffedoge'
                  AND status IN ('pending', 'running')
                RETURNING job_id, agent_id, title, status, updated_at
                """,
                (job_id,),
            ).fetchone()
            if not row:
                return _error("Job was not found or is already finished.", 409)
            _audit(
                conn, workspace_id="ffedoge", principal_id="admin",
                agent_id=row["agent_id"], capability="tasks.write",
                action="agent.job_cancelled", target=job_id,
            )
        return jsonify({"job": row})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to cancel agent job.")
        return _error("Agent job could not be cancelled.", 503)


@agent_api.post("/agent/jobs/<job_id>/approve")
@memory.require_memory_auth
def owner_approve_agent_job(job_id):
    try:
        with memory._connect() as conn:
            runtime = conn.execute(
                "SELECT mode FROM public.agent_runtime_controls WHERE workspace_id = 'ffedoge'"
            ).fetchone()
            if not runtime or runtime["mode"] != "supervised":
                return _error("Individual job approval is available only in supervised mode.", 409)
            row = conn.execute(
                """
                UPDATE public.agent_jobs
                SET owner_approved_at = now(), updated_at = now()
                WHERE job_id = %s AND workspace_id = 'ffedoge'
                  AND status = 'pending' AND expires_at > now()
                RETURNING job_id, agent_id, title, status, owner_approved_at
                """,
                (job_id,),
            ).fetchone()
            if not row:
                return _error("Pending job was not found or has expired.", 409)
            _audit(
                conn, workspace_id="ffedoge", principal_id="admin",
                agent_id=row["agent_id"], capability="tasks.execute",
                action="agent.job_owner_approved", target=job_id,
            )
        return jsonify({"job": row})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to approve agent job.")
        return _error("Agent job approval could not be saved.", 503)


@agent_api.post("/agent/jobs/claim")
@require_agent_capability("tasks.execute")
def agent_claim_job():
    try:
        with memory._connect() as conn:
            runtime = conn.execute(
                "SELECT mode FROM public.agent_runtime_controls WHERE workspace_id = %s",
                (g.agent_workspace,),
            ).fetchone()
            if not runtime:
                return _error("Agent runtime controls are not installed.", 503)
            mode = runtime["mode"]
            if mode == "emergency":
                return jsonify({"job": None, "mode": mode})
            conn.execute(
                """
                UPDATE public.agent_jobs
                SET status = 'failed', error_code = 'job_expired',
                    finished_at = now(), lease_expires_at = NULL, updated_at = now()
                WHERE workspace_id = %s AND agent_id = %s
                  AND status IN ('pending', 'running') AND expires_at <= now()
                """,
                (g.agent_workspace, g.agent_id),
            )
            conn.execute(
                """
                UPDATE public.agent_jobs
                SET status = 'failed', error_code = 'lease_expired',
                    finished_at = now(), lease_expires_at = NULL, updated_at = now()
                WHERE workspace_id = %s AND agent_id = %s
                  AND status = 'running' AND lease_expires_at <= now()
                  AND attempt_count >= max_attempts
                """,
                (g.agent_workspace, g.agent_id),
            )
            row = conn.execute(
                """
                WITH candidate AS (
                    SELECT job_id
                    FROM public.agent_jobs
                    WHERE workspace_id = %s AND agent_id = %s
                      AND expires_at > now()
                      AND (
                          status = 'pending'
                          OR (status = 'running' AND lease_expires_at <= now()
                              AND attempt_count < max_attempts)
                      )
                      AND (%s <> 'supervised' OR owner_approved_at IS NOT NULL)
                    ORDER BY created_at
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE public.agent_jobs job
                SET status = 'running', attempt_count = job.attempt_count + 1,
                    claimed_at = now(), lease_expires_at = now() + interval '10 minutes',
                    updated_at = now()
                FROM candidate
                WHERE job.job_id = candidate.job_id
                RETURNING job.job_id, job.title, job.instructions, job.project,
                          job.input_json, job.attempt_count, job.max_attempts,
                          job.lease_expires_at
                """,
                (g.agent_workspace, g.agent_id, mode),
            ).fetchone()
            if row:
                _audit(
                    conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                    agent_id=g.agent_id, capability="tasks.execute",
                    action="agent.job_claimed", target=row["job_id"],
                )
        return jsonify({"job": row, "mode": mode})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to claim agent job.")
        return _error("Agent job queue is temporarily unavailable.", 503)


@agent_api.post("/agent/jobs/<job_id>/heartbeat")
@require_agent_capability("tasks.execute")
def agent_heartbeat_job(job_id):
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                UPDATE public.agent_jobs
                SET lease_expires_at = now() + interval '10 minutes',
                    updated_at = now()
                WHERE job_id = %s AND workspace_id = %s AND agent_id = %s
                  AND status = 'running' AND lease_expires_at > now()
                RETURNING job_id, status, lease_expires_at
                """,
                (job_id, g.agent_workspace, g.agent_id),
            ).fetchone()
            if not row:
                return _error("Job lease is no longer active.", 409)
        return jsonify({"job": row})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to renew agent job lease.")
        return _error("Agent job lease could not be renewed.", 503)


@agent_api.post("/agent/jobs/<job_id>/complete")
@require_agent_capability("tasks.execute")
def agent_complete_job(job_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("A job result is required.", 400)
    status = data.get("status")
    result = data.get("result", {})
    error_code = data.get("error_code", "")
    if status not in {"succeeded", "failed"}:
        return _error("Job status must be succeeded or failed.", 400)
    if not isinstance(result, dict) or len(str(result)) > 50000:
        return _error("Job result must be a JSON object under 50,000 characters.", 400)
    try:
        reject_embedded_secrets(str(result))
    except GitHubWorkspaceError as exc:
        return _error(str(exc), 400)
    if not isinstance(error_code, str) or len(error_code) > 100:
        return _error("Error code must be 100 characters or less.", 400)
    try:
        with memory._connect() as conn:
            row = conn.execute(
                """
                UPDATE public.agent_jobs
                SET status = %s, result_json = %s, error_code = %s,
                    finished_at = now(), lease_expires_at = NULL, updated_at = now()
                WHERE job_id = %s AND workspace_id = %s AND agent_id = %s
                  AND status = 'running' AND lease_expires_at > now()
                RETURNING job_id, status, finished_at, error_code
                """,
                (
                    status, Jsonb(result), error_code, job_id,
                    g.agent_workspace, g.agent_id,
                ),
            ).fetchone()
            if not row:
                return _error("Job is not active for this agent.", 409)
            _audit(
                conn, workspace_id=g.agent_workspace, principal_id=g.agent_id,
                agent_id=g.agent_id, capability="tasks.execute",
                action="agent.job_" + status, target=job_id,
                outcome="error" if status == "failed" else "success",
                details={"error_code": error_code},
            )
        return jsonify({"job": row})
    except (memory.MemoryConfigurationError, psycopg.Error):
        current_app.logger.exception("Unable to complete agent job.")
        return _error("Agent job result could not be saved.", 503)
