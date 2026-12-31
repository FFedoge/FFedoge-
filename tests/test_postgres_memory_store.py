import unittest
from datetime import datetime, timezone

from postgres_memory_store import PostgresMemoryStore, _iso_rows


class PostgresMemoryStoreUnitTests(unittest.TestCase):
    def test_json_fields_and_timestamps_match_sqlite_store_shape(self):
        stamp = datetime(2026, 12, 31, 12, 30, tzinfo=timezone.utc)
        row = _iso_rows({
            "id": "fixture", "tags_json": ["memory"], "archived": False,
            "created_at": stamp, "state_json": {"step": 2},
        })
        self.assertEqual(row["tags"], ["memory"])
        self.assertEqual(row["state"], {"step": 2})
        self.assertFalse(row["archived"])
        self.assertEqual(row["created_at"], "2026-12-31T12:30:00+00:00")
        self.assertNotIn("tags_json", row)
        self.assertNotIn("state_json", row)

    def test_postgres_backend_requires_database_url(self):
        with self.assertRaisesRegex(RuntimeError, "DATABASE_URL"):
            PostgresMemoryStore(database_url="")


if __name__ == "__main__":
    unittest.main()
