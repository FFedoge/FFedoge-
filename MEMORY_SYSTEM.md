# FFEDOGE SQLite Memory Engine

## Scope

The memory engine is provider-independent Python infrastructure. It can run and
be tested without an OpenAI key, network access, or any AI API credits. It uses
Python's standard-library `sqlite3`; no new package is required.

## Data model

- **Memory items:** project-scoped facts, decisions, preferences, notes and
  instructions, with tags, source, confidence, timestamps and archive status.
- **Conversation messages:** explicit message records grouped by conversation ID.
- **Task checkpoints:** project-scoped task status, structured state and next action.

The store does not automatically ingest prompts, infer facts, or store secrets.
Callers decide what to save. Search uses parameterized SQL and escapes LIKE
wildcards. Project filters keep retrieval scoped. Each operation opens its own
connection, enables foreign keys and a busy timeout, and uses SQLite transactions.
Database files are restricted to owner read/write permissions where supported.
Backups use SQLite's online backup API for a consistent copy.

## Configuration and use

Default database: `data/ffedoge_memory.sqlite3`.

Set `FFEDOGE_MEMORY_DB` to choose another path. Use a persistent mounted disk
for deployment; many hosted containers have ephemeral filesystems, so a local
SQLite file alone may be lost when an instance is replaced. Do not store the
database in a public static directory.

Example:

```python
from memory_store import MemoryStore

memory = MemoryStore()
decision = memory.save_memory(
    project="ffedoge", kind="decision",
    title="Memory backend", content="SQLite works independently of AI credits",
    tags=["architecture", "memory"], source="user-approved project decision"
)
matches = memory.search("SQLite memory", project="ffedoge")
memory.save_checkpoint(
    project="ffedoge", task="SQLite memory engine",
    status="in_progress", state={"branch": "feature/sqlite-memory-engine"},
    next_action="Integrate behind authenticated API routes"
)
```

## Tests

Run `python -m unittest discover -s tests -p 'test_*.py' -v`.

The tests cover persistence across reopen, project isolation, search wildcard
escaping, history ordering/limits, checkpoint round trips, validation and
consistent backups.

## Security and integration boundary

This commit adds the storage layer only. It deliberately does not expose public
Flask routes or automatically capture chat traffic: the current Flask app has
no user authentication, so adding memory endpoints now would expose private
records. Before UI/API integration, implement and test authentication,
authorization, per-user/project access controls, retention/deletion controls,
request-size limits, and deployment persistent-disk configuration.
