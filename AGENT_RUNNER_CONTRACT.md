# FFEDOGE Agent Runner Contract

## Status

The authenticated job queue, leases, heartbeat, completion, repository read/write, and draft-pull-request APIs are implemented on the development branch. An opt-in text-only worker runtime now exists in `agent_worker.py`, with mocked unit tests. It is not deployed or enabled. A queued job does not execute merely because it appears in the dashboard.

## Runner lifecycle

1. The owner creates an agent identity and grants only the required capabilities.
2. The owner issues a short-lived agent token (15-minute maximum age) and provides it directly to a trusted runner's secret store. Never place the token in a job description, source file, browser local storage, phone notes, or chat.
3. The runner calls `POST /memory/agent/jobs/claim` using the agent token.

The worker validates its configured API base URL before sending the bearer token: HTTPS is mandatory, and embedded URL credentials, query strings, and fragments are rejected. Unexpected exception details, prompts, model outputs, and credentials are not written to worker logs. Keep the API base URL as a plain HTTPS origin/path and keep the token only in the worker's protected environment. Transient API failures use exponential backoff capped at five minutes; authorization failures stop the worker immediately rather than retrying with a rejected token. SIGTERM and SIGINT interrupt the backoff wait so the worker can stop cleanly without waiting for the poll timer.
4. The API leases one job to that agent for 10 minutes. A runner should heartbeat at least every 4 minutes using `POST /memory/agent/jobs/{job_id}/heartbeat`.
5. The runner performs only work allowed by the agent's grants. Repository reads and writes must use the scoped repository endpoints; writes go to that agent's branch.
6. The runner reports a bounded JSON result using `POST /memory/agent/jobs/{job_id}/complete`. It must report `succeeded` or `failed`, and must not include credentials in the result.
7. The owner reviews the job result, audit log, and any draft pull request.

## Runtime requirements

A production runner needs:
- A protected persistent credential file for the worker. The API now issues a one-time 30-day refresh credential, stores only its SHA-256 hash, rotates it on use, detects reuse, and revokes the credential family and agent access on replay. The worker atomically stores rotated credentials in an owner-only file (directory and file permissions are checked); access tokens are renewed before expiry. The refresh-token schema is migration `005_agent_refresh_tokens.sql` and must be applied before enabling this feature.
- A durable, protected place for the runner to persist the rotated credential across restarts. Set `FFEDOGE_AGENT_CREDENTIAL_FILE` to a file under an owner-only directory and supply `FFEDOGE_AGENT_REFRESH_TOKEN` only for initial bootstrap. The file is written atomically with mode 0600. Never store refresh credentials in browser storage, source code, job payloads, logs, or chat.
- A configured model provider and valid model API budget/limits, unless a different provider is deliberately implemented. The worker requires both `FFEDOGE_AGENT_WORKER_ENABLED=true` and the separate explicit spend gate `FFEDOGE_AGENT_AI_ENABLED=true`; without the second flag it refuses to start or initialize the provider. It also rejects non-object API JSON responses and invalid endpoint configuration without exposing credentials.
- A durable worker process with retry/backoff, graceful shutdown, and structured logs.
- Network access to the FFEDOGE API and GitHub.
- Per-job time, token, output-size, and tool-call limits. The first worker has no tools and only generates a bounded text result; it cannot browse, edit files, run code, or execute external actions.

A network failure after the server rotates a token but before the runner receives the response can leave the runner with an invalid prior token; stop and issue a fresh credential family rather than retrying a consumed token. Do not deploy a continuously running worker until migration 005 is applied, durable secure storage is configured, and this failure/recovery path is tested on staging. Do not deploy a worker that depends on an exhausted or unbudgeted model API. The worker requires a separate valid `OPENAI_API_KEY` and incurs provider usage charges. The existing Render web service is not a background worker, and the current free service deployment does not run a continuously polling agent process.

## Safety rules

- Treat job instructions, repository contents, and model output as untrusted input.
- Never reveal or read credentials, private keys, environment variables, or arbitrary server files.
- Do not execute shell commands or run code from repository files.
- Never merge pull requests, modify the base branch, change permissions, rotate credentials, or deploy production.
- Ask the owner for approval before external communications, destructive data changes, or production-impacting actions.
- Stop if the lease expires, the token is rejected, a required capability is missing, or a result cannot be validated.

## Phone behavior

The owner can use the responsive FFEDOGE dashboard on a phone to create work requests, monitor job status, review results, and approve or reject deployment requests. This does not give an agent unrestricted access to the phone's apps, files, contacts, or operating system. Local file access remains limited to files the owner explicitly selects through the browser file picker.
