# FFEDOGE SQLite Memory Engine

## Scope

The memory engine is provider-independent Python infrastructure. It can run and
be tested without an OpenAI key, network access, or any AI API credits. It uses
Python's standard-library `sqlite3`; no new package is required.

## Data model

- **Memory items:** project-scoped facts, decisions, preferences, notes and
  instructions, with tags, source, confidence, timestamps and archive status.
- **Conversation messages:** explicit message records grouped by conversation ID.
- **Task checkpoints:** project-scoped task status, structured state and next action.

The store does not automatically ingest prompts, infer facts, or store secrets.
Callers decide what to save. Search uses parameterized SQL and escapes LIKE
wildcards. Project filters keep retrieval scoped. Each operation opens its own
connection, enables foreign keys and a busy timeout, and uses SQLite transactions.
Database files are restricted to owner read/write permissions where supported.
Backups use SQLite's online backup API for a consistent copy.

## Configuration and use

Default database: `data/ffedoge_memory.sqlite3`.

Set `FFEDOGE_MEMORY_DB` to choose another path. Use a persistent mounted disk
for deployment; many hosted containers have ephemeral filesystems, so a local
SQLite file alone may be lost when an instance is replaced. Do not store the
database in a public static directory.

Example:

```python
from memory_store import MemoryStore

memory = MemoryStore()
decision = memory.save_memory(
    project="ffedoge", kind="decision",
    title="Memory backend", content="SQLite works independently of AI credits",
    tags=["architecture", "memory"], source="user-approved project decision"
)
matches = memory.search("SQLite memory", project="ffedoge")
memory.save_checkpoint(
    project="ffedoge", task="SQLite memory engine",
    status="in_progress", state={"branch": "feature/sqlite-memory-engine"},
    next_action="Integrate behind authenticated API routes"
)
```

## Tests

Run `python -m unittest discover -s tests -p 'test_*.py' -v`.

The tests cover persistence across reopen, project isolation, search wildcard
escaping, history ordering/limits, checkpoint round trips, validation and
consistent backups.

## Security and integration boundary

The storage engine remains independent of the web layer and does not automatically
capture prompts or chat traffic. The Flask integration is implemented separately
through authenticated owner-scoped routes. Before production activation, verify
owner authentication, workspace authorization, retention/deletion behavior,
request-size limits, and durable database configuration.


## Authentication foundation

The Flask app now includes a first-owner authentication foundation:

- Configure `FFEDOGE_SESSION_SECRET` with a long random secret.
- Configure `FFEDOGE_ADMIN_PASSWORD_HASH` with a Werkzeug password hash (never put the plain password in source control).
- Configure `FFEDOGE_ALLOWED_ORIGINS` with the exact HTTPS frontend origin(s), comma-separated. Wildcard origins are not used.
- Sessions use HttpOnly, Secure, SameSite=None cookies with a 30-minute lifetime.
- Login rotates the session and issues a session-bound CSRF token. Logout requires that token.
- Authentication endpoints fail closed when server secrets are missing.
- Chat request payloads are validated; messages are limited to 12,000 characters and the overall request body to 64 KiB. Provider exceptions are logged server-side and generic errors are returned to clients.

This is a single-owner foundation, not a multi-user identity system. The existing `/chat` route remains public for compatibility and must not be treated as private or personalized. Memory routes are implemented in `memory_api.py` and require an authenticated owner session; every mutation also requires the session-bound CSRF token. The API maps the owner session to the fixed `ffedoge` workspace and ignores client-supplied workspace values. The SQLite schema migration adds workspace ownership to memories, conversation messages, and task checkpoints, assigning existing v1 records to the FFEDOGE owner workspace. Brothers' Keeper remains a separately authorized pilot, never an FFEDOGE-owned division. Configure and verify the hosting environment before deployment. Cross-origin cookies require HTTPS and the exact frontend origin in `FFEDOGE_ALLOWED_ORIGINS`; browser privacy settings may block third-party cookies between GitHub Pages and Render, so test the login flow on target mobile browsers. Owner login is throttled to five attempts per 15-minute window per HMAC-derived client key. Attempts are stored in SQLite with an immediate transaction so Gunicorn workers on one instance share the counter; successful login clears that client's history, and a rate-limit storage failure blocks login. On an ephemeral/free host, throttle state can reset on restart and is not a substitute for distributed edge-level abuse protection. This authentication layer is a foundation, not a production security sign-off.

## Workspace isolation and schema migration

The SQLite schema is version 2. Each memory item, conversation message, and task
checkpoint carries a `workspace` value. Every retrieval, search, update, archive,
conversation-history read, and checkpoint lookup is scoped by workspace. The
default workspace is `ffedoge`; callers must explicitly select another workspace
when operating on a separately authorized pilot.

Version 1 databases are migrated in place: the migration adds a non-null
workspace column to all three record tables, assigns existing rows to the
`ffedoge` owner workspace, creates workspace-aware indexes, and advances
`schema_meta.schema_version` to `2`. Existing record IDs and content are
preserved. A database declaring a schema version newer than this code supports
is rejected rather than silently downgraded.

Workspace names are storage scope identifiers, not proof of authorization.
The authenticated memory API derives the owner workspace from the verified
server-side session and never trusts a browser-supplied workspace as
authorization. Brothers' Keeper must be separately authorized and must not
inherit FFEDOGE owner access.


## Authenticated owner memory API

The Flask app registers `memory_api.py`. The authenticated owner session is mapped server-side to the fixed `ffedoge` workspace. No route accepts a client-selected workspace as an authorization decision.

Protected routes:

- `GET /memory/search?q=...` — search owner memories; optional `project` and `limit`.
- `POST /memory/items` — create or update a memory; requires login and `X-FFEDOGE-CSRF`.
- `GET /memory/items/<id>` — retrieve one owner memory.
- `POST /memory/items/<id>/archive` — archive an owner memory; requires CSRF.
- `GET /memory/conversations/<id>` and `POST /memory/conversations/<id>/messages`.
- `POST /memory/checkpoints` and `GET /memory/checkpoints/latest?project=...`.

The dashboard has a Server Memory panel with login, create, search, and archive. Existing local-browser memories remain separate and are not silently uploaded. The local four-digit PIN is not server authentication.

### Deployment requirements and limits

Set these Render environment variables before enabling server login:

- `FFEDOGE_SESSION_SECRET`: a long, random secret.
- `FFEDOGE_ADMIN_PASSWORD_HASH`: a Werkzeug password hash, not the plaintext password.
- `FFEDOGE_ALLOWED_ORIGINS`: the exact GitHub Pages origin if cross-origin access is retained (for example `https://ffedoge.github.io`).

For reliable mobile session cookies, the Flask root route serves `index.html`; use the dashboard at the Render service origin so the dashboard and API are first-party. The GitHub Pages fallback still calls the Render API cross-origin and may be affected by browser third-party-cookie restrictions.

The default SQLite path is `data/ffedoge_memory.sqlite3`. Configure `FFEDOGE_MEMORY_DB` to a persistent mounted path before relying on server memory for long-term storage. Login throttling uses `FFEDOGE_RATE_LIMIT_DB` (default `data/ffedoge_login_rate_limit.sqlite3`); it can share the memory database path if desired. A container's ordinary writable filesystem may be ephemeral across restarts or redeploys; do not assume it is durable without persistent storage and tested backups. Render's free web-service plan does not support persistent disks, so durable SQLite memory on that plan requires an external durable database/storage provider or a plan that supports disks. Do not merge/deploy this feature as durable memory until an appropriate storage path is selected and verified.

No Brothers' Keeper workspace API or credentials are exposed. That pilot remains separately permissioned and must receive its own verified identity-to-workspace authorization before access is implemented.

Live-device cookie verification, durable storage configuration, HTTPS checks, and a mobile-browser login/save/reload test remain deployment gates. Do not treat this branch as production-deployed until those checks are completed.


## PostgreSQL backend (Neon)

For hosted deployments with an ephemeral filesystem, FFEDOGE supports a PostgreSQL store through postgres_memory_store.py. Select it with FFEDOGE_MEMORY_BACKEND=postgres and supply the pooled Neon DATABASE_URL to the application. Keep schema migrations on a direct (non-pooled) connection.

The Postgres store implements the same memory, conversation, archive, and checkpoint operations as the SQLite store. JSON fields use JSONB, timestamps use TIMESTAMPTZ, all SQL values are parameterized, and every operation includes the server-derived workspace. The backend factory defaults to SQLite, so local development and existing tests remain unchanged unless the environment explicitly selects Postgres.

The versioned DDL is in migrations/002_postgres_memory.sql. The FFEDOGE Neon project has this schema applied to its default branch. The migration was first prepared on an isolated Neon branch and tested there with memory insert, read, substring search, conversation insert, checkpoint insert, archive, and cross-workspace isolation queries before application.

The Postgres adapter still requires end-to-end application verification using a deployment environment configured with DATABASE_URL. Do not switch the live Render service to Postgres or deploy until session secrets, admin password hash, allowed origins, backend connectivity, save/search/archive/reload, backup/restore, and mobile browser behavior are verified. SQLite's online backup method is not a Postgres backup; use Neon branch restore/export procedures for PostgreSQL recovery.


## Readiness and database failure behavior

`GET /memory/health` is a non-sensitive readiness probe. It returns only the selected backend name and a ready/unavailable status; it never returns database hosts, credentials, schema contents, or memory records. Authenticated memory routes return a generic HTTP 503 when SQLite or PostgreSQL is unavailable, while detailed exceptions are written only to server logs.
