import os
import unittest
from unittest.mock import patch

from flask import Flask
from werkzeug.security import generate_password_hash

from memory_api import _serializer
from oracle_api import oracle_api


class OracleApiTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            "DATABASE_URL": "postgresql://test:test@localhost/test",
            "FFEDOGE_ADMIN_PASSWORD_HASH": generate_password_hash("correct-horse-battery"),
            "FFEDOGE_SESSION_SECRET": "test-only-session-secret-that-is-long-enough",
        })
        self.env.start()
        app = Flask(__name__)
        app.register_blueprint(oracle_api)
        app.config.update(TESTING=True)
        self.client = app.test_client()
        self.token = _serializer().dumps({"sub": "admin", "scope": "memory"})
        self.headers = {"Authorization": "Bearer " + self.token}

    def tearDown(self):
        self.env.stop()

    def test_status_rejects_unauthenticated_access(self):
        response = self.client.get("/oracle/status")
        self.assertEqual(response.status_code, 401)

    def test_assignment_list_rejects_unauthenticated_access(self):
        response = self.client.get("/oracle/assignments")
        self.assertEqual(response.status_code, 401)

    def test_assignment_validation_happens_before_database_access(self):
        response = self.client.post("/oracle/assignments", headers=self.headers, json={"objective": ""})
        self.assertEqual(response.status_code, 400)
        response = self.client.post("/oracle/assignments", headers=self.headers, json={"objective": "Research", "depth": "unlimited"})
        self.assertEqual(response.status_code, 400)

    def test_invalid_assignment_id_is_rejected(self):
        response = self.client.get("/oracle/assignments/not-a-uuid", headers=self.headers)
        self.assertEqual(response.status_code, 400)

    def test_invalid_transition_body_is_rejected(self):
        response = self.client.post(
            "/oracle/assignments/not-a-uuid/transition",
            headers=self.headers, json={"status": "completed"},
        )
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
