import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from memory_store import MemoryStore


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "memory.sqlite3"
        self.store = MemoryStore(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def test_memory_create_update_search_archive_and_project_isolation(self):
        item = self.store.save_memory(project="ffedoge", kind="decision",
            title="SQLite memory", content="Use durable SQLite storage",
            tags=["architecture", "memory"])
        self.assertEqual(self.store.get_memory(item["id"])["tags"], ["architecture", "memory"])
        self.store.save_memory(project="brothers-keeper", kind="note",
            title="Separate workspace", content="Keep organization data separate")
        self.assertEqual(len(self.store.search("SQLite durable", project="ffedoge")), 1)
        self.assertEqual(self.store.search("SQLite", project="brothers-keeper"), [])
        self.assertTrue(self.store.archive_memory(item["id"]))
        self.assertEqual(self.store.search("SQLite"), [])
        self.assertFalse(self.store.archive_memory("missing"))

    def test_search_escapes_like_wildcards(self):
        self.store.save_memory(kind="note", title="Literal percent", content="100% complete")
        self.assertEqual(len(self.store.search("100%")), 1)
        self.assertEqual(self.store.search("100x"), [])

    def test_conversation_history_is_ordered_and_bounded(self):
        self.store.record_message("c1", "user", "First")
        self.store.record_message("c1", "assistant", "Second")
        self.store.record_message("c2", "user", "Other conversation")
        history = self.store.get_conversation("c1")
        self.assertEqual([m["content"] for m in history], ["First", "Second"])
        self.assertEqual(len(self.store.get_conversation("c1", limit=1)), 1)

    def test_checkpoint_round_trip_and_missing_checkpoint(self):
        self.assertIsNone(self.store.latest_checkpoint("ffedoge"))
        saved = self.store.save_checkpoint(project="ffedoge", task="Memory engine",
            status="in_progress", state={"tests": 4, "branch": "feature/sqlite-memory-engine"},
            next_action="Implement integration")
        restored = self.store.latest_checkpoint("ffedoge")
        self.assertEqual(restored["id"], saved["id"])
        self.assertEqual(restored["state"]["tests"], 4)

    def test_validation_rejects_bad_input_and_limits(self):
        with self.assertRaises(ValueError):
            self.store.save_memory(kind="", title="x", content="y")
        with self.assertRaises(ValueError):
            self.store.search("x", limit=101)
        with self.assertRaises(ValueError):
            self.store.record_message("c", "root", "bad role")

    def test_backup_is_readable_and_contains_records(self):
        self.store.save_memory(kind="fact", title="Backup fixture", content="Private test record")
        destination = Path(self.temp.name) / "exports" / "backup.sqlite3"
        self.store.backup_to(destination)
        with sqlite3.connect(destination) as db:
            row = db.execute("SELECT content FROM memory_items").fetchone()
        self.assertEqual(row[0], "Private test record")

    def test_tilde_database_path_is_expanded(self):
        with tempfile.TemporaryDirectory() as home:
            path = Path(home) / "nested" / "memory.sqlite3"
            store = MemoryStore(path)
            store.save_memory(kind="fact", title="Expanded path", content="Stored")
            self.assertEqual(store.search("Stored")[0]["title"], "Expanded path")

    def test_backup_rejects_live_database_as_destination(self):
        saved = self.store.save_memory(kind="fact", title="Keep database safe", content="Still readable")
        with self.assertRaises(ValueError):
            self.store.backup_to(self.db)
        self.assertEqual(self.store.get_memory(saved["id"])["content"], "Still readable")

    def test_checkpoint_requires_object_state_and_bounded_next_action(self):
        with self.assertRaises(ValueError):
            self.store.save_checkpoint(project="p", task="t", status="open", state=["not", "an object"])
        with self.assertRaises(ValueError):
            self.store.save_checkpoint(project="p", task="t", status="open", state={}, next_action="x" * 2001)

    def test_role_and_tags_are_validated_and_normalized(self):
        with self.assertRaises(ValueError):
            self.store.record_message("c", ["user"], "bad role")
        with self.assertRaises(ValueError):
            self.store.save_memory(kind="note", title="Bad tag", content="x", tags=[" "])
        item = self.store.save_memory(kind="note", title="Tags", content="x", tags=[" one ", "one"])
        self.assertEqual(item["tags"], ["one"])


    def test_workspace_isolation_covers_memories_history_and_checkpoints(self):
        owner = self.store.save_memory(
            workspace="ffedoge", project="shared-project", kind="fact",
            title="Owner secret", content="Only owner workspace can read this",
            record_id="stable-owner-record",
        )
        pilot = self.store.save_memory(
            workspace="brothers-keeper", project="shared-project", kind="fact",
            title="Pilot record", content="Separate authorized pilot data",
        )
        self.assertEqual(self.store.search("Only owner", workspace="ffedoge")[0]["id"], owner["id"])
        self.assertEqual(self.store.search("Separate authorized", workspace="brothers-keeper")[0]["id"], pilot["id"])
        self.assertEqual(self.store.search("Only owner", workspace="brothers-keeper"), [])
        with self.assertRaises(KeyError):
            self.store.get_memory(owner["id"], workspace="brothers-keeper")
        self.assertFalse(self.store.archive_memory(owner["id"], workspace="brothers-keeper"))
        self.assertFalse(self.store.archive_memory(pilot["id"], workspace="ffedoge"))
        with self.assertRaises(ValueError):
            self.store.save_memory(
                workspace="brothers-keeper", kind="fact", title="Overwrite",
                content="Attempted cross-workspace overwrite", record_id=owner["id"],
            )
        self.assertEqual(self.store.get_memory(owner["id"])["content"], "Only owner workspace can read this")

        self.store.record_message("shared-conversation", "user", "Owner message", workspace="ffedoge")
        self.store.record_message("shared-conversation", "user", "Pilot message", workspace="brothers-keeper")
        self.assertEqual([m["content"] for m in self.store.get_conversation("shared-conversation")], ["Owner message"])
        self.assertEqual(
            [m["content"] for m in self.store.get_conversation("shared-conversation", workspace="brothers-keeper")],
            ["Pilot message"],
        )

        self.store.save_checkpoint(project="shared-project", task="Owner task", status="open", state={"owner": True})
        self.store.save_checkpoint(
            workspace="brothers-keeper", project="shared-project", task="Pilot task",
            status="open", state={"pilot": True},
        )
        self.assertEqual(self.store.latest_checkpoint("shared-project")["task"], "Owner task")
        self.assertEqual(
            self.store.latest_checkpoint("shared-project", workspace="brothers-keeper")["task"],
            "Pilot task",
        )

    def test_v1_database_migrates_existing_rows_into_owner_workspace(self):
        legacy = Path(self.temp.name) / "legacy-v1.sqlite3"
        with sqlite3.connect(legacy) as db:
            db.executescript("""
                CREATE TABLE memory_items (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL DEFAULT 'general',
                    kind TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]', source TEXT,
                    confidence TEXT NOT NULL DEFAULT 'user-provided',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0,1))
                );
                CREATE TABLE conversation_messages (
                    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL,
                    project TEXT NOT NULL DEFAULT 'general',
                    role TEXT NOT NULL CHECK (role IN ('user','assistant','system','tool')),
                    content TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE task_checkpoints (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, task TEXT NOT NULL,
                    status TEXT NOT NULL, state_json TEXT NOT NULL,
                    next_action TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
                );
                CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO schema_meta VALUES ('schema_version', '1');
                INSERT INTO memory_items
                    (id,project,kind,title,content,created_at,updated_at)
                    VALUES ('legacy-memory','legacy-project','fact','Legacy title','Legacy memory','2026-01-01','2026-01-01');
                INSERT INTO conversation_messages
                    (id,conversation_id,project,role,content,created_at)
                    VALUES ('legacy-message','legacy-conversation','legacy-project','user','Legacy message','2026-01-01');
                INSERT INTO task_checkpoints
                    (id,project,task,status,state_json,created_at)
                    VALUES ('legacy-checkpoint','legacy-project','Legacy task','open','{}','2026-01-01');
            """)
        migrated = MemoryStore(legacy)
        self.assertEqual(migrated.get_memory("legacy-memory")["workspace"], "ffedoge")
        self.assertEqual(migrated.get_conversation("legacy-conversation")[0]["workspace"], "ffedoge")
        self.assertEqual(migrated.latest_checkpoint("legacy-project")["workspace"], "ffedoge")
        with self.assertRaises(KeyError):
            migrated.get_memory("legacy-memory", workspace="brothers-keeper")
        with sqlite3.connect(legacy) as db:
            version = db.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()[0]
        self.assertEqual(version, "2")

    def test_newer_schema_version_is_rejected_without_downgrade(self):
        future = Path(self.temp.name) / "future.sqlite3"
        with sqlite3.connect(future) as db:
            db.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO schema_meta VALUES ('schema_version', '999')")
        with self.assertRaises(RuntimeError):
            MemoryStore(future)
        with sqlite3.connect(future) as db:
            self.assertEqual(
                db.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],
                "999",
            )

    def test_data_survives_store_reopen(self):
        self.store.save_memory(kind="decision", title="Persist", content="Survives restart")
        reopened = MemoryStore(self.db)
        self.assertEqual(reopened.search("Survives")[0]["title"], "Persist")


if __name__ == "__main__":
    unittest.main()
