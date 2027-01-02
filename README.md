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


## ORACLE — development status

ORACLE is a native FFEDOGE CORE research workspace, not a separate application.

### Available in the current development branch

- Authenticated owner-only research assignment creation, listing, detail, pause, resume/requeue, and cancellation.
- Workspace-scoped PostgreSQL records for assignments, source records, findings, reports, and audit events.
- Scholarly metadata discovery from public Crossref and OpenAlex APIs (bounded result counts/timeouts); results are saved as metadata-discovered but not full-text retrieved or verified.\n- Official federal grant opportunity discovery through Grants.gov's public search and detail APIs; records include the official notice link, posted/forecasted status, available dates, award information, and applicant types returned by the API. Full notice review is still required.\n- Owner-assisted source capture: an owner can record a public HTTPS URL, publisher, source type, and relevant excerpt.
- Structured finding capture with classifications for fact claims, estimates, interpretations, assumptions, and unverified leads.
- Deterministic preliminary report generation with a source register, findings, quality checks, and explicit limitations.
- Dashboard controls for the above workflows.

### Evidence integrity

Owner-submitted sources are stored as `owner_supplied_unverified`. Saving a URL or excerpt does not mean ORACLE retrieved or inspected the linked page. Findings classified as `fact_claim` remain unverified claims. The preliminary report deliberately records zero verified facts and is not marked decision-ready. The source URL validator accepts only HTTPS URLs with no embedded credentials, localhost/private literal IPs, or nonstandard ports. The current API does not fetch external URLs.

### API routes (all except Memory login require the existing Memory bearer session)

- `GET /oracle/status`
- `GET /oracle/assignments`
- `POST /oracle/assignments`
- `GET /oracle/assignments/<id>`
- `POST /oracle/assignments/<id>/transition`
- `POST /oracle/assignments/<id>/discover` (Crossref/OpenAlex scholarly metadata)\n- `POST /oracle/assignments/<id>/grants/discover` (official Grants.gov search and detail metadata)\n- `POST /oracle/assignments/<id>/grants/discover` (official Grants.gov opportunity metadata)\n- `POST /oracle/assignments/<id>/sources`
- `POST /oracle/assignments/<id>/findings`
- `POST /oracle/assignments/<id>/reports`

### Not yet implemented

General web search, full-text source retrieval, independent source verification, contradiction detection, autonomous synthesis, background workers, true multi-user workspace membership, and approval-based Memory Center publishing are not yet operational. The current server identity and workspace are single-owner only. Do not use this build for other customer workspaces or treat its reports as independently verified intelligence.

No production deployment or merge to `main` is authorized by this development PR.
