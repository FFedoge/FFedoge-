# FFEDOGE Agent Permission Model

## Purpose

Define a deny-by-default permission boundary before connecting autonomous agents to memory, files, code, or deployment workflows.

## Roles

| Role | Intended work | Permission boundary |
|---|---|---|
| Owner | Full project authority | Approves agent creation, permission changes, recovery, and production deployment |
| Maintainer | Coordinate approved development | Can read/write project resources and request deployment; cannot execute production deployment |
| Builder | Edit and test approved code | Cannot change permissions, access secrets, restore recovery snapshots, or deploy |
| Researcher | Gather and summarize information | Read-only access |
| Operator | Run approved task workflows | Can read and update tasks; no code editing or deployment |
| Auditor | Verify and report | Read-only access to permitted records |

## Mandatory controls before enabling agent execution

1. Every agent receives a distinct identity; never share the owner's browser session or password.
2. Every request is authenticated server-side and checked against an explicit capability.
3. Unknown roles, capabilities, resources, and malformed requests are denied.
4. Agent credentials must be individually revocable, short-lived, and bound to an owner-approved workspace.
5. Production deployment, permission changes, secret handling, and destructive recovery actions require a separate owner approval step.
6. Agent actions must be logged with agent ID, workspace, capability, target, timestamp, result, and approval reference.
7. Agents must not receive raw environment variables, password hashes, signing keys, or database credentials.
8. A failed or unavailable authorization check must fail closed.

## Current implementation status

agent_permissions.py is a pure, unit-tested policy matrix. migrations/003_agent_permissions.sql adds the planned workspace, membership, agent identity, capability grant, approval, and audit tables. The migration was prepared and inspected on an isolated Neon branch; the existing memory, checkpoint, and conversation row counts matched the parent branch. It has not been applied to the live Neon branch.

The policy module and schema now have an owner-managed agent registry API with grant editing, short-lived signed agent tokens, per-request database checks for identity status/membership/grants, and scoped agent memory and work-checkpoint read/write routes. Revoking or suspending an identity invalidates previously issued tokens; grant changes are checked against the database on each request. Currently implemented agent capabilities are memory.read, memory.write, tasks.read, tasks.write, tasks.execute (builder, maintainer, operator), code.read, code.write, code.submit, and deploy.request (maintainer role only). Code access is restricted to allowlisted text files in the FFEDOGE repository. Agent writes create or update a dedicated ffedoge-agent/<agent-id> branch based on the integration development branch; agents cannot write to main or the integration branch. Builders and maintainers with code.submit may open a draft pull request from their own branch into the development branch for owner review; they cannot merge it. GitHub access requires a separate FFEDOGE_GITHUB_TOKEN server environment variable with repository contents read/write and pull-request creation permissions; the ChatGPT GitHub connection does not automatically provide a credential to the deployed Render service. File-picker access remains owner-driven in the browser and is not a general server file-system capability. Deployment requests enter a pending owner-approval queue; approving a request records the decision but does not itself execute a deployment. Terminal, secrets, production deploy, and unrestricted filesystem capabilities remain disabled. The API requires migrations/003_agent_permissions.sql and migrations/004_agent_jobs.sql to be applied before the full agent registry and work queue can operate. The Neon `main` branch currently has only the base schema marker (`schema_version=2`) and does not contain the agent tables; the isolated migration branch contains the agent tables and `agent_permissions_schema=1`. The agent-jobs migration is additive and has its own `agent_jobs_schema=1` marker; it also requires isolated-branch verification before production. Row counts for memory_items (3), task_checkpoints (1), and conversation_messages (0) matched between both branches during verification. The production migration has not been applied, so agent management and agent routes are not yet live. The connected Render production service `FFedoge-` still deploys `main`; its environment-variable key list does not include `FFEDOGE_GITHUB_TOKEN`, so its GitHub agent workspace integration is not configured. The current API is intentionally single-workspace (ffedoge) with a seeded admin owner; general multi-tenant workspace provisioning and identity mapping remain unfinished. A durable job queue now supports owner-created jobs, agent claims, 10-minute renewable leases, bounded retries, cancellation, and completion reports. No background agent worker is deployed yet, so queued jobs will not execute until a worker/runtime is connected. Existing owner memory routes remain owner-only.

## Next integration sequence

1. Review and explicitly approve the isolated-tested schema migration before applying it to the production Neon branch.
2. Review and approve the agent registry API before enabling it on the production service.
3. Complete cross-workspace isolation checks and GitHub integration setup; keep terminal, secrets, and production deployment disabled.
4. Keep pull requests draft-only and owner-reviewed; add a separate approval-gated deployment executor only after staging tests and owner authorization.
5. Add operational monitoring, rate limits, and end-to-end browser/API tests.
