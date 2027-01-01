# FFEDOGE Autonomous Diagnostics & Self-Repair

## Current implementation boundary

The first release is a deterministic, browser-local diagnostics and recovery engine integrated into the Cyber Defense panel. It is not an unrestricted AI agent and does not modify server code, deployment settings, credentials, database records, or phone security settings.

## Checks

- Browser local-storage read/write availability.
- JSON integrity of FFEDOGE-owned browser data.
- Secure-context availability.
- Web Crypto API availability.
- Explicitly identifies unknown damaged keys for owner review.

## Safe repair policy

Only a fixed allowlist of collection keys can be reset automatically:
- memories
- business_tasks
- opportunities
- income_entries
- creative_projects
- ideas
- home_leads
- contractors
- mined_records

A repair requires an explicit owner confirmation. Before a supported collection is initialized, the exact original raw value is copied into a timestamped `ffedoge_repair_quarantine_*` record. The repair is skipped if the source value changed after diagnostics. Authentication keys, recovery snapshots, unknown keys, server data, and secrets are never automatically modified.

## Run locally

Open Cyber Defense in the FFEDOGE dashboard, choose **RUN SYSTEM DIAGNOSTICS**, review the report, and choose **REPAIR VERIFIED SAFE ISSUES** only when the proposed repair is understood.

## Tests

Run:

```sh
node --test tests/self_repair.test.js
```

The tests cover healthy data, malformed data detection, explicit approval, quarantine preservation, protected-key exclusions, and stale-report protection.

## Not yet autonomous

This release does not let AI agents write or deploy code, change permissions, repair Neon/Postgres, rotate secrets, or modify Render services. Those operations require separate authenticated server-side tooling, scoped credentials, backups, approval gates, and integration tests. The dashboard reports these boundaries rather than pretending those capabilities exist.
