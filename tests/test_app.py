import unittest
from unittest.mock import patch

import app as app_module


class ChatEndpointValidationTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config.update(TESTING=True)
        with app_module._chat_rate_lock:
            app_module._chat_request_times.clear()
        self.client = app_module.app.test_client()

    def test_sensitive_api_responses_receive_security_headers_and_no_store(self):
        response = self.client.get("/health")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_health_reports_configuration_presence_without_secrets(self):
        with patch.dict("os.environ", {
            "DATABASE_URL": "postgresql://private",
            "FFEDOGE_ADMIN_PASSWORD_HASH": "private-hash",
            "FFEDOGE_SESSION_SECRET": "private-secret",
            "OPENAI_API_KEY": "private-openai-key",
            "FFEDOGE_AGENT_WORKER_ENABLED": "true",
        }):
            response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["status"], "online")
        self.assertTrue(data["ai_provider_configured"])
        self.assertTrue(data["agent_worker_opt_in"])
        self.assertEqual(data["chat_rate_limit_scope"], "per_process")
        self.assertGreaterEqual(data["chat_rate_limit_per_minute"], 1)
        self.assertTrue(data["memory_auth_configured"])
        self.assertTrue(data["memory_database_configured"])
        self.assertFalse(data["github_workspace_token_configured"])
        self.assertNotIn("private", response.get_data(as_text=True))

    def test_health_reports_github_token_presence_without_exposing_it(self):
        with patch.dict("os.environ", {
            "FFEDOGE_GITHUB_TOKEN": "private-github-token",
            "FFEDOGE_GITHUB_REPOSITORY": "FFedoge/FFedoge-",
        }):
            response = self.client.get("/health")
        self.assertTrue(response.get_json()["github_workspace_token_configured"])
        self.assertNotIn("private-github-token", response.get_data(as_text=True))

    def test_health_reports_missing_memory_configuration(self):
        with patch.dict("os.environ", {
            "DATABASE_URL": "",
            "FFEDOGE_ADMIN_PASSWORD_HASH": "",
            "FFEDOGE_SESSION_SECRET": "",
        }):
            response = self.client.get("/health")
        self.assertFalse(response.get_json()["memory_auth_configured"])
        self.assertFalse(response.get_json()["memory_database_configured"])

    def test_cors_preflight_allows_put_for_agent_controls(self):
        response = self.client.options(
            "/memory/agent/repository/file",
            headers={
                "Origin": "https://ffedoge.github.io",
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("PUT", response.headers.get("Access-Control-Allow-Methods", ""))
        self.assertEqual(
            response.headers.get("Access-Control-Allow-Origin"),
            "https://ffedoge.github.io",
        )

    def test_rejects_request_bodies_over_global_limit(self):
        limit = app_module.app.config["MAX_CONTENT_LENGTH"]
        response = self.client.post(
            "/chat",
            data=b"x" * (limit + 1),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 413)

    def test_rejects_non_json_and_non_object_payloads(self):
        response = self.client.post("/chat", data="not json", content_type="text/plain")
        self.assertEqual(response.status_code, 400)
        response = self.client.post("/chat", json=["hello"])
        self.assertEqual(response.status_code, 400)

    def test_rejects_missing_or_non_string_message(self):
        for payload in ({}, {"message": 123}, {"message": None}, {"message": ["hi"]}):
            with self.subTest(payload=payload):
                response = self.client.post("/chat", json=payload)
                self.assertEqual(response.status_code, 400)

    def test_rejects_empty_message(self):
        response = self.client.post("/chat", json={"message": "   "})
        self.assertEqual(response.status_code, 400)

    def test_rejects_message_over_limit_before_provider_call(self):
        with patch.object(app_module.assistant, "respond") as respond:
            response = self.client.post(
                "/chat",
                json={"message": "x" * (app_module.MAX_CHAT_MESSAGE_LENGTH + 1)},
            )
        self.assertEqual(response.status_code, 413)
        respond.assert_not_called()

    def test_trims_message_and_returns_provider_reply(self):
        with patch.object(app_module.assistant, "respond", return_value="Hello from FFEDOGE") as respond:
            response = self.client.post("/chat", json={"message": "  hello  "})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"reply": "Hello from FFEDOGE"})
        respond.assert_called_once_with("hello")

    def test_chat_rate_limit_blocks_excess_provider_calls(self):
        with patch.object(app_module, "CHAT_RATE_LIMIT_PER_MINUTE", 1), \
             patch.object(app_module.assistant, "respond", return_value="First reply") as respond:
            first = self.client.post("/chat", json={"message": "first"})
            second = self.client.post("/chat", json={"message": "second"})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertGreaterEqual(int(second.headers["Retry-After"]), 1)
        respond.assert_called_once_with("first")

    def test_sanitizes_provider_failures(self):
        with patch.object(app_module.assistant, "respond", side_effect=RuntimeError("private provider detail")):
            response = self.client.post("/chat", json={"message": "hello"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.get_json(),
            {"error": "AI response is currently unavailable."},
        )
        self.assertNotIn("private provider detail", response.get_data(as_text=True))

    def test_rejects_empty_provider_response(self):
        with patch.object(app_module.assistant, "respond", return_value="  "):
            response = self.client.post("/chat", json={"message": "hello"})
        self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()
