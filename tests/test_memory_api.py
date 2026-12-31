import os
import tempfile
import unittest
from unittest.mock import patch
import psycopg
from werkzeug.security import generate_password_hash

from app import app
import memory_api
from memory_store import MemoryStore


class MemoryApiSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_store = memory_api.store
        memory_api.store = MemoryStore(os.path.join(self.tmp.name, "test.sqlite3"))
        self.env = patch.dict(os.environ, {
            "FFEDOGE_SESSION_SECRET": "test-session-secret",
            "FFEDOGE_ADMIN_PASSWORD_HASH": generate_password_hash("test-password"),
            "FFEDOGE_ALLOWED_ORIGINS": "https://ffedoge.github.io",
        })
        self.env.start()
        app.config.update(TESTING=True, SECRET_KEY="test-session-secret",
                          SESSION_COOKIE_SECURE=False, SESSION_COOKIE_SAMESITE="Lax")
        self.client = app.test_client()

    def tearDown(self):
        memory_api.store = self.old_store
        self.env.stop()
        self.tmp.cleanup()
        app.config.update(TESTING=False, SECRET_KEY=os.environ.get("FFEDOGE_SESSION_SECRET", ""))

    def login(self):
        response = self.client.post("/auth/login", json={"password": "test-password"})
        self.assertEqual(response.status_code, 200)
        return response.get_json()["csrf_token"]

    def test_every_memory_read_route_requires_owner_login(self):
        paths = [
            "/memory/search?q=test",
            "/memory/items/not-real",
            "/memory/conversations/demo",
            "/memory/checkpoints/latest?project=general",
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 401)

    def test_every_memory_write_route_requires_owner_login(self):
        requests = [
            ("/memory/items", {"title": "x", "content": "y"}),
            ("/memory/items/x/archive", {}),
            ("/memory/conversations/demo/messages", {"content": "x"}),
            ("/memory/checkpoints", {"task": "x", "state": {}}),
        ]
        for path, body in requests:
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path, json=body).status_code, 401)

    def test_mutations_require_csrf_and_ignore_client_workspace(self):
        token = self.login()
        body = {
            "title": "Owner-only note", "content": "private memory",
            "workspace": "brothers-keeper", "project": "general",
        }
        self.assertEqual(self.client.post("/memory/items", json=body).status_code, 403)
        response = self.client.post("/memory/items", json=body,
                                    headers={"X-FFEDOGE-CSRF": token})
        self.assertEqual(response.status_code, 201)
        item = response.get_json()["item"]
        self.assertEqual(item["workspace"], "ffedoge")
        self.assertEqual(self.client.get("/memory/search?q=private").status_code, 200)
        self.assertEqual(self.client.get("/memory/items/" + item["id"]).get_json()["item"]["workspace"], "ffedoge")

    def test_archive_requires_csrf_and_does_not_leak_missing_records(self):
        token = self.login()
        self.assertEqual(self.client.post("/memory/items/missing/archive",
                                          headers={"X-FFEDOGE-CSRF": token}).status_code, 404)
        created = self.client.post("/memory/items", json={"title": "Archive me", "content": "text"},
                                   headers={"X-FFEDOGE-CSRF": token})
        item_id = created.get_json()["item"]["id"]
        self.assertEqual(self.client.post(f"/memory/items/{item_id}/archive").status_code, 403)
        self.assertEqual(self.client.post(f"/memory/items/{item_id}/archive",
                                          headers={"X-FFEDOGE-CSRF": token}).status_code, 200)
        self.assertEqual(self.client.get("/memory/items/" + item_id).status_code, 200)
        self.assertEqual(self.client.get("/memory/search?q=Archive").get_json()["items"], [])

    def test_memory_health_reports_ready_without_exposing_database_details(self):
        response = self.client.get("/memory/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ready", "backend": "sqlite"})

    def test_database_outages_return_generic_503_without_leaking_details(self):
        self.login()
        failures = [
            psycopg.OperationalError("private database hostname and credentials"),
            __import__("sqlite3").OperationalError("private local database path"),
        ]
        for failure in failures:
            with self.subTest(error=type(failure).__name__):
                with patch.object(memory_api, "get_store", side_effect=failure):
                    response = self.client.get("/memory/search?q=private")
                self.assertEqual(response.status_code, 503)
                self.assertEqual(
                    response.get_json()["error"],
                    "Memory storage is temporarily unavailable",
                )
                self.assertNotIn("private", response.get_data(as_text=True).lower())

    def test_conversation_and_checkpoint_routes_are_owner_scoped(self):
        token = self.login()
        headers = {"X-FFEDOGE-CSRF": token}
        response = self.client.post("/memory/conversations/demo/messages",
                                    json={"role": "user", "content": "hello", "workspace": "other"},
                                    headers=headers)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["message"]["workspace"], "ffedoge")
        self.assertEqual(len(self.client.get("/memory/conversations/demo").get_json()["messages"]), 1)
        checkpoint = self.client.post("/memory/checkpoints",
                                      json={"project": "core", "task": "API", "state": {"step": 1},
                                            "workspace": "brothers-keeper"}, headers=headers)
        self.assertEqual(checkpoint.status_code, 201)
        self.assertEqual(checkpoint.get_json()["checkpoint"]["workspace"], "ffedoge")
        self.assertEqual(self.client.get("/memory/checkpoints/latest?project=core")
                         .get_json()["checkpoint"]["workspace"], "ffedoge")


if __name__ == "__main__":
    unittest.main()
