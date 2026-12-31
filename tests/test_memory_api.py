import os
import unittest
from unittest.mock import patch

from flask import Flask
from werkzeug.security import generate_password_hash

from memory_api import memory_api, _serializer


class MemoryApiSecurityTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            "DATABASE_URL": "postgresql://test:test@localhost/test",
            "FFEDOGE_ADMIN_PASSWORD_HASH": generate_password_hash("correct-horse-battery"),
            "FFEDOGE_SESSION_SECRET": "test-only-session-secret-that-is-long-enough",
        })
        self.env.start()
        app = Flask(__name__)
        app.register_blueprint(memory_api)
        app.config.update(TESTING=True)
        self.client = app.test_client()
        self.token = _serializer().dumps({"sub": "admin", "scope": "memory"})
        self.headers = {"Authorization": "Bearer " + self.token}

    def tearDown(self):
        self.env.stop()

    def test_auth_status_reports_configured_without_exposing_secrets(self):
        response = self.client.get("/memory/auth/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["configured"], True)
        self.assertNotIn("password", response.get_json())
        self.assertNotIn("token", response.get_json())

    def test_memory_endpoints_reject_missing_authorization(self):
        response = self.client.get("/memory/items")
        self.assertEqual(response.status_code, 401)

    def test_memory_endpoints_reject_invalid_bearer_token(self):
        response = self.client.get(
            "/memory/items",
            headers={"Authorization": "Bearer not-a-valid-token"},
        )
        self.assertEqual(response.status_code, 401)

    def test_login_requires_a_password(self):
        response = self.client.post("/memory/auth/login", json={})
        self.assertEqual(response.status_code, 400)

    def test_create_memory_validates_fields_before_database_access(self):
        response = self.client.post(
            "/memory/items",
            headers=self.headers,
            json={"title": "Test", "content": "Test body", "kind": "not-a-category"},
        )
        self.assertEqual(response.status_code, 400)

    def test_checkpoint_rejects_invalid_status(self):
        response = self.client.post(
            "/memory/checkpoints",
            headers=self.headers,
            json={
                "project": "test",
                "task": "test",
                "status": "not-a-status",
                "state": {},
                "next_action": "continue",
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_conversation_rejects_invalid_role(self):
        response = self.client.post(
            "/memory/conversations/test/messages",
            headers=self.headers,
            json={"role": "attacker", "content": "test"},
        )
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
