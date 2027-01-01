-- Durable agent work queue with leases and bounded retries.
-- Version: 1. Apply after 003_agent_permissions.sql.
-- Additive only; test on an isolated Neon branch before production.

CREATE TABLE IF NOT EXISTS public.agent_jobs (
    job_id text PRIMARY KEY,
    workspace_id text NOT NULL REFERENCES public.memory_workspaces(workspace_id),
    agent_id text NOT NULL REFERENCES public.agent_identities(agent_id) ON DELETE CASCADE,
    created_by text NOT NULL,
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 160),
    instructions text NOT NULL CHECK (length(instructions) BETWEEN 1 AND 10000),
    project text NOT NULL DEFAULT 'general' CHECK (length(project) BETWEEN 1 AND 80),
    input_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    result_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'cancelled')),
    attempt_count smallint NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    max_attempts smallint NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 5),
    error_code text NOT NULL DEFAULT '' CHECK (length(error_code) <= 100),
    created_at timestamptz NOT NULL DEFAULT now(),
    claimed_at timestamptz,
    lease_expires_at timestamptz,
    finished_at timestamptz,
    expires_at timestamptz NOT NULL DEFAULT (now() + interval '7 days'),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_agent_jobs_claim
ON public.agent_jobs (workspace_id, agent_id, status, created_at);

CREATE INDEX IF NOT EXISTS idx_agent_jobs_workspace_created
ON public.agent_jobs (workspace_id, created_at DESC);

INSERT INTO public.schema_meta (key, value)
VALUES ('agent_jobs_schema', '1')
ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;
