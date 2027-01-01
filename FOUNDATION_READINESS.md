# FFEDOGE Foundation Readiness

Last reviewed: 2027-01-01
Branch: `feature/autonomous-diagnostics-self-repair`
Pull request: #6 (draft; not merged)

## Completed in the development branch

- Browser-local diagnostics and owner-confirmed, allowlisted repairs with original-data quarantine.
- Owner-selected mobile text-file workspace; edits are downloaded as copies and are not uploaded automatically.
- Chat API input validation and safer error responses.
- Health endpoint reports AI-provider configuration, worker opt-in, and chat rate-limit settings as non-secret readiness indicators; it does not expose credential values or claim that a worker is running.
- Model-backed `/chat` now has a configurable, in-memory per-process request limit (default 20 per minute) and returns HTTP 429 with `Retry-After` when exceeded. This is a best-effort spend guard, not a replacement for a shared edge/API gateway limiter.
- Deny-by-default agent capability policy and owner-managed agent registry.
- Deny-by-default agent capability policy aligned to the owner's five autonomous categories; sensitive capabilities such as code submission, deployment, spending, external communications, deletion, security changes, and out-of-scope private-data access are denied to non-owner agents.
- Agents can submit per-action approval requests; the API records the request and owner decision but does not execute an action merely because it is approved.
- Agent repository writes remain restricted to allowlisted text files on per-agent development branches. Both GitHub Actions workflows run on pushes and provide automated development-branch checks; agents have no arbitrary shell or direct test-runner capability.
- Short-lived signed agent access tokens; every agent request rechecks identity, workspace membership, status, expiry, and capability grants.
- Scoped memory/checkpoint routes, audit events, owner approvals, and a durable agent job queue.
- Owner-controlled runtime modes on the development branch: autonomous processes eligible queued jobs, supervised requires an individual owner approval timestamp, and emergency blocks new claims while preserving queued work.
- Dashboard controls for reading/changing runtime mode and approving a single pending job while supervised; mode changes and job approvals are audited.
- Additive migration 006 creates persisted runtime-mode state (safe default: supervised) and the per-job owner approval timestamp.
- Job leases, bounded retries, owner cancellation, and completion reporting.
- Restricted GitHub file workspace with allowlisted text files, per-agent branches, secret-pattern screening, and draft pull requests; no merge or deployment.
- Opt-in text-only worker with mocked tests, bounded inputs/outputs, graceful shutdown, no shell/tools/browser access, a separate explicit AI-spend enablement gate, automatic access-token renewal using rotating one-time refresh credentials persisted in a protected owner-only file, and log redaction that avoids recording unexpected exception details.
- Worker API configuration now rejects non-HTTPS endpoints and URLs containing embedded credentials, query strings, or fragments; it rejects non-object API responses and tests cover endpoint validation, spend-gate enforcement, and fail-closed behavior on expired/revoked credentials.
- Code commit `afa395e7af4181fca6f710c0487522e0ab2e91c8` passed both GitHub Actions workflows: frontend code tests succeeded and backend checks succeeded (111 tests).
- Migrations 003, 004, and 005 were applied successfully to a disposable Neon branch cloned from the current default branch. The schema markers, refresh-token table constraints/indexes, and a parent/successor token-chain insert/link test succeeded. The disposable branch was deleted without applying changes to its parent.

## Free work still possible before production

- Finish the owner-approved policy integration tests, verify one-action approval semantics, and add a restricted test-runner only if it can invoke fixed suites without shell access.
- Test migration 006 and autonomous/supervised/emergency runtime transitions against an isolated staging database; verify emergency mode blocks subsequent claims and preserves queued work.
- Apply migration 005 to the target database and test credential rotation/recovery on staging; configure durable protected storage for the worker credential file.
- Add multi-workspace identity mapping and enforce workspace isolation across every owner and agent endpoint.
- Replace the per-process chat throttle with a shared edge/API-gateway rate limiter before multi-instance production use; add operational metrics and end-to-end tests against a disposable staging environment.
- Review GitHub path restrictions and add optimistic concurrency checks to repository writes.
- Complete memory update/organization semantics and a fixed, isolated test/diagnostic runner; keep all changes on the development branch until owner review.

## Explicit blockers (not completed)

1. **Credential renewal deployment:** One-time 30-day refresh tokens, hash-only storage, rotation, replay detection/family revocation, and atomic 0600 worker-side persistence are implemented and CI-tested. Migrations 003–005 have been validated on a disposable Neon branch, but have not been applied to production. A durable protected credential path has not been configured. A lost refresh response after server-side rotation requires owner re-issuance; this recovery path still needs staging verification.
2. **Production schema:** Migrations 003 and 004 have not been applied to production Neon. The agent registry and job queue are not live there.
3. **Production code:** PR #6 is a draft and has not been merged. The Render service still runs `main`.
4. **GitHub backend credential:** Render does not have `FFEDOGE_GITHUB_TOKEN`; the backend GitHub workspace is not configured. ChatGPT's GitHub connection is separate.
5. **Background execution:** No worker is deployed. Queued jobs do not execute by themselves.
6. **Model budget:** The worker's OpenAI provider call is not free by default and needs a valid funded API key or a deliberately integrated no-cost provider with its own limits. Do not enable an unbudgeted provider.
7. **Phone access:** The mobile workspace is user-selected file import/edit/download only. Agents cannot directly control Android, other apps, or arbitrary phone storage.
8. **Tenant model:** The current API is still effectively a single FFEDOGE workspace with a seeded `admin` owner. General multi-user and multi-workspace provisioning is not complete.

## Required safety gates before any live enablement

- Owner reviews and explicitly authorizes merging PR #6.
- Review and approve production migrations separately; verify backups and rollback plan first.
- Establish real owner identity/membership mapping and prove cross-workspace isolation with tests.
- Provide GitHub credentials directly to the server secret manager; never through chat or source code.
- Apply migration 005 to an isolated staging database and verify credential issuance, rotation, replay revocation, lost-response recovery, and durable worker credential storage before continuous operation.
- Choose a provider only after confirming cost, quota, data handling, and a hard spending limit.
- Test on staging; verify audit trails, revocation, cancellation, job expiry, rate limits, and failure recovery.
- Keep production deployment, merges, secrets, destructive recovery, and permission changes owner-controlled.

## Current decision

The development foundation is partially implemented. Runtime-mode controls and supervised job approvals are implemented in development code, but migration 006 and runtime behavior still require CI and isolated-database verification. The owner permission matrix, generic per-action approval-request recording, sanitized approval context in the owner queue, and denied-authorization audit events are implemented on the development branch. Latest verification passed both GitHub Actions workflows: 125 backend tests passed and frontend code tests succeeded. Memory update/organization, a fixed agent-runner test executor, multi-workspace owner mapping, and one-time approval consumption by any future sensitive-action executor remain incomplete. The current branch is **not production-ready** and must remain unmerged/undeployed until the blockers and safety gates above are resolved. No paid service, production database, live deployment, or production data was changed during this review.
