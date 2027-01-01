# FFEDOGE Agent Permission Model

## Owner-approved autonomous policy

The owner has approved this autonomous baseline for agents, limited to assigned workspaces and supported API routes:

1. Read approved project files and information.
2. Create and edit files only in approved development workspaces.
3. Create, assign, and update tasks.
4. Save and organize memory; protected records cannot be deleted.
5. Run tests and diagnostics in development environments.

Every other sensitive action requires a separate owner approval before each action. An approval applies only to the specific request; it is not a standing grant. Agents cannot approve their own requests, approve another agent's request, change their own grants, or elevate their role.

## Role boundaries

| Role | Autonomous scope |
|---|---|
| Owner | Final authority; manages agents, permissions, approvals, recovery, and production actions |
| Maintainer | Read/write approved memory and tasks; read/write allowlisted files on its isolated development branch |
| Builder | Read/write approved memory and tasks; read/write allowlisted files on its isolated development branch |
| Researcher | Read approved memory, tasks, and project code |
| Operator | Read and update approved tasks; read approved memory |
| Auditor | Read approved memory, tasks, and project code |

The owner assigns exact capabilities when creating or updating an agent. Role membership is only an upper bound; a missing database grant always denies the request.

## Mandatory enforcement

- Every agent has a distinct identity and short-lived credential.
- Every protected request is authenticated server-side and rechecks agent status, workspace membership, expiry, and its persisted capability grant.
- Unknown roles, capabilities, malformed requests, missing grants, and unavailable authorization checks are denied.
- Repository reads/writes use a fixed repository allowlist, a text-file path allowlist, secret-pattern screening, and per-agent development branches. Agent writes never target the default branch or integration branch.
- Agent code submission / pull-request creation is not an autonomous capability. It requires a separate owner approval request; the current approval API records the request and owner decision but does not execute the submission.
- Deployment, spending, external communications, private-data access outside assigned scope, destructive deletion, credential changes, permission changes, recovery restoration, and production-impacting actions are denied to agents unless a future, separately reviewed executor verifies a specific unexpired owner approval.
- Agents cannot read secrets or environment variables, use a terminal, execute arbitrary shell commands, or access unrestricted server files.
- Agent actions are audited with identity, workspace, capability, action, target, outcome, and approval reference. Secrets and sensitive payloads must not be written to audit details.
- Owner approval is per request, expires, and is never a permanent capability grant.

## Agent operating modes

The persisted runtime mode is owner-controlled and applies to the FFEDOGE workspace:

- **Autonomous:** the worker may claim any eligible owner-queued job. Sensitive actions remain separately denied and require a distinct approval request; autonomous mode does not expand agent capabilities.
- **Supervised:** the worker may claim only jobs with an explicit owner approval timestamp. The dashboard provides a per-job approval action. Approval authorizes that bounded job only, not deployments, spending, external messages, deletion, or other sensitive operations.
- **Emergency:** the claim endpoint returns no work and preserves pending jobs. A task already in an external model request may finish and be recorded; emergency mode prevents subsequent claims but cannot retroactively cancel a request already in progress.

The database default is supervised. The dashboard can change modes only after owner authentication. Mode changes and individual job approvals are audited. Migration 006 adds the runtime control table and job approval timestamp. These controls are not live until the migration and application are deployed to a verified staging environment.

## Test and diagnostic boundary

Both GitHub Actions workflows run automatically on pushes to the development branch and validate JavaScript syntax, encrypted backup and command tests, Python compilation, and backend security tests. This provides development-branch CI after file commits. Agents do not receive arbitrary shell access or a general-purpose test execution capability. A future restricted test-runner endpoint must invoke only named, preconfigured test suites in an isolated development environment before a `code.test` capability can be granted.

## Current implementation status

The deny-by-default role matrix now excludes `code.submit`, `deploy.request`, `deploy.execute`, `code.test`, secrets, spending, external communications, destructive deletion, private-data access, permission management, and recovery restoration from non-owner agents. A narrow `approval.request` capability allows agents to create owner-review records only; creating a request does not perform the requested action.

The agent registry, per-request database authorization, scoped memory/checkpoint APIs, repository workspace, approval records, audit events, and development-branch runtime-mode controls are implemented on the development branch. The owner approval endpoint can approve or reject a pending request. It currently records the decision only: there is no general action executor and no approval can be used to perform an action through the current API.

The current API remains single-workspace (`ffedoge`); general multi-tenant workspace provisioning and authenticated owner-to-workspace mapping are unfinished. Migrations 003–006 are not applied to the production Neon branch. The agent registry and approval/audit APIs are therefore not live in production. The Render production service still deploys `main`; no production migration, merge, or deployment is authorized by this policy.

## Verification requirements before activation

1. Run policy unit tests and API tests for allowed and denied capabilities.
2. Verify agent A cannot read or write agent B's workspace or branch.
3. Verify suspended, revoked, expired, or grant-reduced agents lose access immediately.
4. Verify sensitive approval requests are recorded, owner-only decisions are audited, and no action occurs merely because a request is approved.
5. Add a one-time approval-consumption mechanism before any future sensitive action executor is introduced.
6. Test migration 006 and all three runtime modes on an isolated staging database, including emergency activation during an active job.
7. Keep the production database and service unchanged until the owner separately approves the migration and deployment.
