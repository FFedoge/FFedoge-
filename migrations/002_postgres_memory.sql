-- FFEDOGE Postgres memory schema v2. Apply with a direct Neon connection.
CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memory_items (
 id TEXT PRIMARY KEY, workspace TEXT NOT NULL DEFAULT 'ffedoge', project TEXT NOT NULL DEFAULT 'general',
 kind TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
 source TEXT, confidence TEXT NOT NULL DEFAULT 'user-provided', created_at TIMESTAMPTZ NOT NULL,
 updated_at TIMESTAMPTZ NOT NULL, archived BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE TABLE IF NOT EXISTS conversation_messages (
 id TEXT PRIMARY KEY, workspace TEXT NOT NULL DEFAULT 'ffedoge', conversation_id TEXT NOT NULL,
 project TEXT NOT NULL DEFAULT 'general', role TEXT NOT NULL CHECK (role IN ('user','assistant','system','tool')),
 content TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS task_checkpoints (
 id TEXT PRIMARY KEY, workspace TEXT NOT NULL DEFAULT 'ffedoge', project TEXT NOT NULL, task TEXT NOT NULL,
 status TEXT NOT NULL, state_json JSONB NOT NULL, next_action TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL
);
INSERT INTO schema_meta(key,value) VALUES ('schema_version','2')
ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value;
CREATE INDEX IF NOT EXISTS idx_memory_workspace_project ON memory_items(workspace,project,archived,updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_workspace_conversation ON conversation_messages(workspace,conversation_id,created_at);
CREATE INDEX IF NOT EXISTS idx_checkpoint_workspace_project ON task_checkpoints(workspace,project,created_at DESC);
