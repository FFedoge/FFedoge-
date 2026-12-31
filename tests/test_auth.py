import os
import tempfile
import unittest
from unittest.mock import patch

from app import app


class AuthenticationRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "FFEDOGE_RATE_LIMIT_DB": os.path.join(self.temp_dir.name, "login.sqlite3"),
            "FFEDOGE_SESSION_SECRET": "test-only-secret-key",
            "FFEDOGE_ADMIN_PASSWORD_HASH": "pbkdf2:sha256:600000$test$invalid",
            "FFEDOGE_ALLOWED_ORIGINS": "https://ffedoge.github.io",
        })
        self.env.start()
        app.config.update(
            TESTING=True,
            SECRET_KEY="test-only-secret-key",
            SESSION_COOKIE_SECURE=False,
            SESSION_COOKIE_SAMESITE="Lax",
        )
        self.client = app.test_client()

    def tearDown(self):
        self.env.stop()
        self.temp_dir.cleanup()
        app.config.update(TESTING=False, SECRET_KEY=os.environ.get("FFEDOGE_SESSION_SECRET", ""))

    def test_root_serves_command_center_dashboard(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"FFEDOGE CORE", response.data)
        self.assertIn(b"MEMORY CENTER", response.data)
        response.close()

    def test_auth_status_fails_closed_when_not_configured(self):
        with patch.dict(os.environ, {"FFEDOGE_ADMIN_PASSWORD_HASH": ""}):
            response = self.client.post("/auth/login", json={"password": "x"})
        self.assertEqual(response.status_code, 503)

    def test_login_rejects_missing_or_wrong_password(self):
        self.assertEqual(self.client.post("/auth/login", json={}).status_code, 400)
        self.assertEqual(self.client.post("/auth/login", json={"password": "wrong"}).status_code, 401)

    def test_private_session_endpoints_require_login(self):
        self.assertEqual(self.client.get("/auth/me").status_code, 401)
        self.assertEqual(self.client.post("/auth/logout").status_code, 401)

    def test_chat_rejects_invalid_payload_and_oversized_message(self):
        self.assertEqual(self.client.post("/chat", json=[]).status_code, 400)
        self.assertEqual(self.client.post("/chat", json={"message": " "}).status_code, 400)
        self.assertEqual(self.client.post("/chat", json={"message": "x" * 12001}).status_code, 413)

    def test_chat_accepts_documented_maximum_message_size(self):
        from unittest.mock import patch
        with patch("app.assistant.respond", return_value="test reply") as respond:
            response = self.client.post("/chat", json={"message": "x" * 12000})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["reply"], "test reply")
        respond.assert_called_once_with("x" * 12000)

    def test_chat_rejects_request_body_over_global_limit(self):
        response = self.client.post(
            "/chat",
            data='{"message":"' + ("x" * (64 * 1024)) + '"}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 413)


    def test_login_rate_limit_blocks_sixth_attempt(self):
        for _ in range(5):
            response = self.client.post("/auth/login", json={"password": "wrong"})
            self.assertEqual(response.status_code, 401)
        blocked = self.client.post("/auth/login", json={"password": "wrong"})
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["Retry-After"]), 0)

    def test_successful_login_clears_rate_limit_history(self):
        from werkzeug.security import generate_password_hash
        for _ in range(4):
            self.assertEqual(
                self.client.post("/auth/login", json={"password": "wrong"}).status_code,
                401,
            )
        with patch.dict(os.environ, {
            "FFEDOGE_ADMIN_PASSWORD_HASH": generate_password_hash("correct horse battery staple")
        }):
            success = self.client.post(
                "/auth/login", json={"password": "correct horse battery staple"}
            )
        self.assertEqual(success.status_code, 200)
        self.client.post("/auth/logout", headers={
            "X-FFEDOGE-CSRF": success.get_json()["csrf_token"]
        })
        self.assertEqual(
            self.client.post("/auth/login", json={"password": "wrong"}).status_code,
            401,
        )

    def test_login_with_real_hash_and_csrf_protected_logout(self):
        from werkzeug.security import generate_password_hash
        with patch.dict(os.environ, {"FFEDOGE_ADMIN_PASSWORD_HASH": generate_password_hash("correct horse battery staple")}):
            response = self.client.post("/auth/login", json={"password": "correct horse battery staple"})
            self.assertEqual(response.status_code, 200)
            token = response.get_json()["csrf_token"]
            self.assertTrue(token)
            self.assertEqual(self.client.get("/auth/me").status_code, 200)
            self.assertEqual(self.client.post("/auth/logout").status_code, 403)
            self.assertEqual(self.client.post("/auth/logout", headers={"X-FFEDOGE-CSRF": token}).status_code, 200)
            self.assertEqual(self.client.get("/auth/me").status_code, 401)


if __name__ == "__main__":
    unittest.main()
