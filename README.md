# FFedoge-


Ego Death — Freedom from the limitations of the ego.

Mission

To humbly bring consciousness to the masses of the Black community while living it in my relationship with family, friends, associates, and the self. Bringing the world back into balance.

Purpose

FFEDOGE is an independent-minded AI assistant designed to help with personal affairs, business management, creative content, branding, marketing, and income opportunities.

Personality

- Loyal but never blindly agreeable.
- Intelligent, honest, and independent-minded.
- Respectfully challenges poor decisions.
- Focused on growth, solutions, and practical results.


## Agent development and security status

Agent identities use separate short-lived credentials and explicit capability grants. The development branch now includes a durable job queue with per-agent claims, renewable leases, bounded retries, owner cancellation, and result reporting. The dashboard exposes three owner-controlled runtime modes: **autonomous** claims all queued jobs, **supervised** requires an individual owner approval for each job, and **emergency** blocks new job claims without deleting queued records. A job already in progress when emergency mode is activated may finish and be recorded. The worker remains a separate opt-in service and is not deployed. Repository writes remain on per-agent development branches, never on `main`. Sensitive actions remain approval-gated and are not executed merely because an approval record exists.

The GitHub workspace integration requires a server-side `FFEDOGE_GITHUB_TOKEN` with repository contents read/write and pull-request creation permissions. A GitHub connection inside ChatGPT does not automatically supply credentials to the FFEDOGE Render service. The direct service-variable listing did not show this key; linked environment-group values were not included in that listing, so use the in-dashboard backend readiness check to confirm the runtime value is present. Do not commit tokens or place them in browser storage. Configure secrets only through the hosting provider's protected environment-variable settings.

**Not production-enabled:** agent endpoints depend on `migrations/003_agent_permissions.sql` and `migrations/004_agent_jobs.sql`, which has not been applied to the production Neon database. The current API is single-workspace only. Terminal access, secret access, unrestricted filesystem access, and direct production deployment are disabled. Deployment approval records do not execute deployments.


## Agent worker foundation

The development branch includes an opt-in, text-only worker runtime in `agent_worker.py`. It claims one authorized task at a time, sends bounded task context to the configured OpenAI provider, and reports a result to the authenticated queue. It obeys the persisted runtime mode: autonomous processes queued jobs; supervised processes only jobs with an owner approval timestamp; emergency returns no jobs. It has no shell, browser, arbitrary tools, repository file access, or deployment ability. The worker is disabled unless `FFEDOGE_AGENT_WORKER_ENABLED=true` and `FFEDOGE_AGENT_AI_ENABLED=true` are both set in its own server-side environment. The second flag is a separate explicit spend gate; without it, the worker refuses to start or initialize the provider.

The worker requires `FFEDOGE_API_BASE_URL`, `FFEDOGE_AGENT_CREDENTIAL_FILE`, a one-time bootstrap `FFEDOGE_AGENT_REFRESH_TOKEN` for first setup (or an existing credential file), a separately funded `OPENAI_API_KEY`, and an explicitly configured `OPENAI_MODEL`. It does not guess a default model. Agent access tokens expire after 15 minutes and are renewed using one-time rotating refresh tokens. The API stores only SHA-256 hashes of refresh credentials; reuse of a consumed token revokes its credential family and agent access. The worker persists each rotated refresh token atomically in a protected owner-only credential file. The worker also requires a clean HTTPS API URL (no embedded credentials, query, or fragment) and uses bounded exponential backoff for transient API failures.

The public model-backed `/chat` endpoint has a configurable per-process rate limit (`FFEDOGE_CHAT_RATE_LIMIT_PER_MINUTE`, default 20) to reduce accidental or abusive request bursts. This in-memory control resets on process restart and is not a distributed rate limiter; production multi-instance deployments still need a shared edge/API gateway limit. Do not deploy it until migrations `003`–`006` are applied and verified on staging, the credential file is on durable protected storage, a valid provider budget is set, and a dedicated background-worker service is ready. Migration 006 creates persisted runtime-mode state and the supervised per-job approval timestamp. These controls are development-branch code only; production has not been changed. It is intentionally not enabled on the production service.


## Voice dictation

The dashboard's Intelligence Center, Idea Capture, and Agent Command Center support browser speech dictation where the browser implements the Web Speech API. Use the HTTPS GitHub Pages site in a supported browser, allow microphone access, and review/edit the recognized text before sending a message, saving a note, or queueing an agent job. Dictation does not auto-submit. If speech recognition is unavailable, use the Android keyboard microphone as a fallback.

Agent dictation currently fills the selected agent's job-instructions field; it does not create a live, back-and-forth agent chat. Jobs remain queued until the separately configured background worker is running. The worker is not currently production-enabled.
