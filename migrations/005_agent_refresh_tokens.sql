-- Rotating one-time refresh credentials for long-running FFEDOGE agent runners.
-- Version: 1. Additive only; apply after migrations 003 and 004.
-- Test on an isolated Neon branch before production. Never store plaintext refresh tokens.

CREATE TABLE IF NOT EXISTS public.agent_refresh_tokens (
    refresh_token_id uuid PRIMARY KEY,
    family_id uuid NOT NULL,
    workspace_id text NOT NULL REFERENCES public.memory_workspaces(workspace_id),
    agent_id text NOT NULL REFERENCES public.agent_identities(agent_id) ON DELETE CASCADE,
    token_hash char(64) NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    parent_token_id uuid REFERENCES public.agent_refresh_tokens(refresh_token_id),
    issued_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    revoked_at timestamptz,
    replaced_by uuid REFERENCES public.agent_refresh_tokens(refresh_token_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (expires_at > issued_at)
);

CREATE INDEX IF NOT EXISTS idx_agent_refresh_family
ON public.agent_refresh_tokens (family_id);

CREATE INDEX IF NOT EXISTS idx_agent_refresh_active
ON public.agent_refresh_tokens (workspace_id, agent_id, expires_at)
WHERE used_at IS NULL AND revoked_at IS NULL;

INSERT INTO public.schema_meta (key, value)
VALUES ('agent_refresh_tokens_schema', '1')
ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;
