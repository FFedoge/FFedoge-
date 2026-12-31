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

    def test_data_survives_store_reopen(self):
        self.store.save_memory(kind="decision", title="Persist", content="Survives restart")
        reopened = MemoryStore(self.db)
        self.assertEqual(reopened.search("Survives")[0]["title"], "Persist")


if __name__ == "__main__":
    unittest.main()
