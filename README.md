# FFedoge-

Ego Death — Freedom from the limitations of the ego.

## Mission

To humbly bring consciousness to the masses of the Black community while living it in my relationship with family, friends, associates, and the self. Bringing the world back into balance.

## Purpose

FFEDOGE is an independent-minded AI assistant designed to help with personal affairs, business management, creative content, branding, marketing, and income opportunities.

## Personality

- Loyal but never blindly agreeable.
- Intelligent, honest, and independent-minded.
- Respectfully challenges poor decisions.
- Focused on growth, solutions, and practical results.

## ORACLE — development status

ORACLE is a native FFEDOGE CORE research workspace, not a separate application.

### Available in the current development branch

- Authenticated research assignment creation, listing, detail, pause, requeue, and cancellation.
- PostgreSQL persistence for assignments, source records, findings, preliminary reports, and audit events.
- Scholarly metadata discovery from public Crossref and OpenAlex APIs with bounded result counts and timeouts. These are metadata records, not full-text retrieval or verification.
- Official federal grant opportunity discovery through Grants.gov public search and detail APIs. Records include official notice links and available status, dates, award, applicant-type, and synopsis metadata.
- Owner-assisted source capture with HTTPS URL validation, source type, publisher, and relevant excerpt.
- Structured finding capture with classifications for fact claims, estimates, interpretations, assumptions, and unverified leads.
- Deterministic preliminary report generation with a source register, findings, explicit limitations, and quality checks.
- Owner-initiated publishing of a preliminary report into Memory Center, preserving its preliminary/unverified status.
- Dashboard controls for these workflows.

### Evidence integrity

Crossref and OpenAlex results are scholarly metadata, not proof that a claim is true. Grants.gov records come from its public APIs, but the complete notice, attachments, eligibility rules, current deadline, and applicant-specific fit still require review. Owner-submitted sources are stored as `owner_supplied_unverified`. Findings classified as `fact_claim` remain unverified claims. Preliminary reports record zero verified facts, no independent corroboration, and `ready_for_decision: false`.

The API does not fetch arbitrary owner-submitted URLs. The source URL validator accepts only HTTPS URLs without embedded credentials, localhost/private literal IPs, or nonstandard ports. Research questions are sent to public Crossref, OpenAlex, or Grants.gov APIs only when the owner explicitly launches discovery; do not include confidential or sensitive details in those queries.

### API routes

All ORACLE routes require the existing authenticated Memory bearer session.

- `GET /oracle/status`
- `GET /oracle/assignments`
- `POST /oracle/assignments`
- `GET /oracle/assignments/<id>`
- `POST /oracle/assignments/<id>/transition`
- `POST /oracle/assignments/<id>/discover` — Crossref/OpenAlex scholarly metadata
- `POST /oracle/assignments/<id>/grants/discover` — official Grants.gov search and detail metadata
- `POST /oracle/assignments/<id>/sources`
- `POST /oracle/assignments/<id>/findings`
- `POST /oracle/assignments/<id>/reports`

### Not yet implemented

General web search, full-text source retrieval, independent source verification, contradiction detection, autonomous synthesis, background workers, true multi-user workspace membership, and autonomous Memory Center publishing are not yet operational. The current server identity and workspace are single-owner only. Do not use this build for other customer workspaces or treat its reports as independently verified intelligence.

No production deployment or merge to `main` is authorized by this development PR.


### Public provider documentation

- Crossref REST API: https://www.crossref.org/documentation/retrieve-metadata/rest-api/
- OpenAlex API reference: https://help.openalex.org/api/
- Grants.gov API guide: https://www.grants.gov/api/api-guide
- Grants.gov search2: https://www.grants.gov/api/common/search2
- Grants.gov fetchOpportunity: https://www.grants.gov/api/common/fetchopportunity
