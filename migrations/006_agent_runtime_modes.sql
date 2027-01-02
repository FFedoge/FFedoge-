-- FFEDOGE agent runtime modes and supervised job approvals.
-- Version: 1. Additive only. Test on an isolated Neon branch before production.

CREATE TABLE IF NOT EXISTS public.agent_runtime_controls (
    workspace_id text PRIMARY KEY
        REFERENCES public.memory_workspaces(workspace_id),
    mode text NOT NULL DEFAULT 'supervised'
        CHECK (mode IN ('autonomous', 'supervised', 'emergency')),
    updated_by text NOT NULL DEFAULT 'admin',
    note text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO public.agent_runtime_controls (workspace_id, mode, updated_by, note)
VALUES ('ffedoge', 'supervised', 'system', 'Safe default: owner approval required for each queued job.')
ON CONFLICT (workspace_id) DO NOTHING;

ALTER TABLE public.agent_jobs
    ADD COLUMN IF NOT EXISTS owner_approved_at timestamptz;

CREATE INDEX IF NOT EXISTS idx_agent_jobs_supervised_claim
ON public.agent_jobs (workspace_id, agent_id, status, owner_approved_at, created_at);

INSERT INTO public.schema_meta (key, value)
VALUES ('agent_runtime_controls_schema', '1')
ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;
