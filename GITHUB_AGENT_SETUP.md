# FFEDOGE GitHub Agent Workspace Setup

## Current state

The GitHub workspace code and owner-controlled job queue are implemented on the development branch, but they are not active in the deployed Render service. The production service currently deploys `main`, and its environment-variable key list does not include `FFEDOGE_GITHUB_TOKEN`. The production Neon main branch also does not yet contain the agent tables. Do not expect agent registry, job queue, or repository endpoints to work until migrations 003 and 004 and the application code have been reviewed and deployed. No continuously running agent worker is configured yet; an agent process must poll the job API.

The ChatGPT GitHub connection used by a ChatGPT session is separate from the credential used by the FFEDOGE backend. Connecting GitHub to ChatGPT does not automatically provide a token to Render.

## Required Render environment variables

Set these only on the FFEDOGE backend web service in the Render Dashboard:

- `FFEDOGE_GITHUB_REPOSITORY`: `FFedoge/FFedoge-`
- `FFEDOGE_GITHUB_TOKEN`: a fine-grained GitHub personal access token created for this repository only.

Do not put token values in source code, GitHub files, issue comments, chat messages, screenshots, or browser local storage. Add the value directly in Render's Environment page. Never ask an agent to print or reveal it.

## GitHub token permissions

Use a fine-grained token scoped to only `FFedoge/FFedoge-`, with the minimum permissions needed by the current API:

- Contents: Read and write
- Pull requests: Read and write
- Metadata: Read (GitHub requires this)

Do not grant administration, Actions, secrets, deployments, workflows, or organization permissions. Set a short expiration and rotate the token if it is exposed.

## Branch boundary

The backend creates one branch per agent: `ffedoge-agent/<agent-id>`. New agent branches start from `feature/autonomous-diagnostics-self-repair`, not `main`. Agent pull requests are created as drafts against that development branch. Agents cannot merge pull requests or write directly to the base branch.

Before enabling this integration, protect both `main` and the development branch in GitHub. Require owner review before merge. Keep production deployment separate from agent pull-request creation.

## Enablement sequence

1. Review and test migrations 003 and 004 on an isolated Neon branch; do not run them on production automatically.
2. Review and merge the application changes only after all CI checks pass and owner approval is given.
3. Deploy the backend to a non-production/staging service first.
4. Set the two environment variables directly in Render; do not share the token in ChatGPT.
5. Confirm `/health` reports `github_workspace_token_configured: true`. This is a boolean check only; it never returns the token.
6. Create a low-privilege test agent and verify it can claim a queued job, read an allowlisted text file, write only to its own branch, and open a draft pull request.
7. Verify the audit log and revoke the test agent. Only then consider production enablement.

## Current capability limitations

The integration is a constrained GitHub file workspace, not an unrestricted coding computer. It does not run arbitrary shell commands, execute code, read arbitrary phone storage, modify Android apps, manage GitHub secrets, merge pull requests, or deploy services. Owner-selected mobile files remain a separate browser file-picker workflow.
