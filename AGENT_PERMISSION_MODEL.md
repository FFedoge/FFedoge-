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

agent_permissions.py is a pure, unit-tested policy matrix. It is not yet connected to an agent-token issuer or an execution endpoint. Existing memory API access remains owner-only. Do not interpret this policy module as granting any agent access.

## Next integration sequence

1. Add persistent agent identities, workspace membership, capability grants, revocation, and audit records to the database schema.
2. Add owner-only agent management endpoints and tests.
3. Issue scoped credentials only after persistence and revocation are working.
4. Enforce workspace and capability checks on every memory, file, code, and task endpoint.
5. Add an approval queue for deployment and destructive actions.
6. Verify with negative tests that cross-workspace access and privilege escalation are impossible.
