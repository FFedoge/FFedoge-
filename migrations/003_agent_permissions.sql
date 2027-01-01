-- FFEDOGE agent identity, workspace membership, grants, approvals, and audit schema.
-- Version: 1
-- Tested on an isolated Neon branch. Do not apply to production without owner approval.

CREATE TABLE IF NOT EXISTS public.memory_workspaces (
    workspace_id text PRIMARY KEY,
    display_name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO public.memory_workspaces (workspace_id, display_name)
VALUES ('ffedoge', 'FFEDOGE CORE')
ON CONFLICT (workspace_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS public.workspace_memberships (
    workspace_id text NOT NULL REFERENCES public.memory_workspaces(workspace_id),
    principal_id text NOT NULL,
    principal_type text NOT NULL CHECK (principal_type IN ('user', 'agent')),
    role text NOT NULL CHECK (role IN ('owner', 'maintainer', 'builder', 'researcher', 'operator', 'auditor')),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'revoked')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, principal_id),
    CHECK (principal_type <> 'agent' OR role <> 'owner')
);

INSERT INTO public.workspace_memberships (workspace_id, principal_id, principal_type, role)
VALUES ('ffedoge', 'admin', 'user', 'owner')
ON CONFLICT (workspace_id, principal_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS public.agent_identities (
    agent_id text PRIMARY KEY,
    workspace_id text NOT NULL REFERENCES public.memory_workspaces(workspace_id),
    display_name text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 100),
    role text NOT NULL CHECK (role IN ('maintainer', 'builder', 'researcher', 'operator', 'auditor')),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'revoked')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,
    revoked_at timestamptz
);

CREATE INDEX IF NOT EXISTS idx_agent_identities_workspace_status
ON public.agent_identities (workspace_id, status);

CREATE TABLE IF NOT EXISTS public.agent_capability_grants (
    agent_id text NOT NULL REFERENCES public.agent_identities(agent_id) ON DELETE CASCADE,
    capability text NOT NULL CHECK (length(capability) BETWEEN 1 AND 80),
    granted_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (agent_id, capability)
);

CREATE TABLE IF NOT EXISTS public.agent_approvals (
    approval_id text PRIMARY KEY,
    workspace_id text NOT NULL REFERENCES public.memory_workspaces(workspace_id),
    requested_by text NOT NULL,
    capability text NOT NULL,
    action text NOT NULL,
    target text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'expired', 'cancelled')),
    requested_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    decided_at timestamptz,
    decided_by text,
    decision_note text NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_agent_approvals_workspace_status
ON public.agent_approvals (workspace_id, status, requested_at DESC);

CREATE TABLE IF NOT EXISTS public.agent_audit_events (
    event_id text PRIMARY KEY,
    workspace_id text NOT NULL REFERENCES public.memory_workspaces(workspace_id),
    agent_id text REFERENCES public.agent_identities(agent_id) ON DELETE SET NULL,
    principal_id text NOT NULL,
    capability text NOT NULL,
    action text NOT NULL,
    target text NOT NULL DEFAULT '',
    outcome text NOT NULL CHECK (outcome IN ('success', 'denied', 'error', 'approval_required')),
    approval_id text REFERENCES public.agent_approvals(approval_id) ON DELETE SET NULL,
    details_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_agent_audit_workspace_created
ON public.agent_audit_events (workspace_id, created_at DESC);

INSERT INTO public.schema_meta (key, value)
VALUES ('agent_permissions_schema', '1')
ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;
