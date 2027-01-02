import os
import stat
import tempfile
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import agent_worker


class AgentWorkerTests(unittest.TestCase):
    def test_agent_api_requires_https(self):
        with self.assertRaises(agent_worker.WorkerError):
            agent_worker.AgentApi("http://api.example.test", "token")

    def test_agent_api_rejects_embedded_credentials_and_url_parameters(self):
        for url in (
            "https://user:password@api.example.test",
            "https://api.example.test?token=secret",
            "https://api.example.test#fragment",
        ):
            with self.subTest(url=url):
                with self.assertRaises(agent_worker.WorkerError):
                    agent_worker.AgentApi(url, "token")

    def test_agent_api_accepts_clean_https_endpoint_and_trims_token(self):
        api = agent_worker.AgentApi(" https://api.example.test/ ", " token ")
        self.assertEqual(api.base_url, "https://api.example.test")
        self.assertEqual(api.token, "token")

    def test_worker_uses_bounded_exponential_backoff_for_transient_api_errors(self):
        env = {
            "FFEDOGE_AGENT_WORKER_ENABLED": "true",
            "FFEDOGE_AGENT_AI_ENABLED": "true",
            "FFEDOGE_API_BASE_URL": "https://api.example.test",
            "FFEDOGE_AGENT_CREDENTIAL_FILE": "/tmp/ffedoge-worker-test/credentials.json",
            "FFEDOGE_AGENT_REFRESH_TOKEN": "r" * 60,
        }
        failures = [
            agent_worker.WorkerError("unavailable", status=503),
            agent_worker.WorkerError("unavailable", status=503),
            agent_worker.WorkerError("denied", status=401),
        ]
        with patch.dict(os.environ, env, clear=True), \
             patch.object(agent_worker, "_load_refresh_token", return_value="r" * 60), \
             patch.object(agent_worker, "_save_refresh_token"), \
             patch.object(agent_worker.AgentApi, "refresh", return_value={"refresh_token": "r" * 60, "expires_in": 900}), \
             patch.object(agent_worker, "run_once", side_effect=failures), \
             patch.object(agent_worker.logger, "warning"), \
             patch.object(agent_worker.logger, "error"), \
             patch.object(agent_worker.Event, "wait") as sleep:
            self.assertEqual(agent_worker.main(), 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [15, 30])

    def test_worker_stops_on_agent_authorization_failure(self):
        env = {
            "FFEDOGE_AGENT_WORKER_ENABLED": "true",
            "FFEDOGE_AGENT_AI_ENABLED": "true",
            "FFEDOGE_API_BASE_URL": "https://api.example.test",
            "FFEDOGE_AGENT_CREDENTIAL_FILE": "/tmp/ffedoge-worker-test/credentials.json",
            "FFEDOGE_AGENT_REFRESH_TOKEN": "r" * 60,
        }
        with patch.dict(os.environ, env, clear=True), \
             patch.object(agent_worker, "_load_refresh_token", return_value="r" * 60), \
             patch.object(agent_worker, "_save_refresh_token"), \
             patch.object(agent_worker.AgentApi, "refresh", return_value={"refresh_token": "r" * 60, "expires_in": 900}), \
             patch.object(agent_worker, "run_once", side_effect=agent_worker.WorkerError("denied", status=401)), \
             patch.object(agent_worker.logger, "error"), \
             patch.object(agent_worker.Event, "wait") as sleep:
            self.assertEqual(agent_worker.main(), 3)
        sleep.assert_not_called()

    def test_worker_stops_cleanly_when_shutdown_signal_arrives(self):
        env = {
            "FFEDOGE_AGENT_WORKER_ENABLED": "true",
            "FFEDOGE_AGENT_AI_ENABLED": "true",
            "FFEDOGE_API_BASE_URL": "https://api.example.test",
            "FFEDOGE_AGENT_CREDENTIAL_FILE": "/tmp/ffedoge-worker-test/credentials.json",
            "FFEDOGE_AGENT_REFRESH_TOKEN": "r" * 60,
        }
        handlers = {}
        def capture_signal(signum, handler):
            handlers[signum] = handler
        def request_stop(_api):
            handlers[agent_worker.signal.SIGTERM](None, None)
            return False
        with patch.dict(os.environ, env, clear=True), \
             patch.object(agent_worker, "_load_refresh_token", return_value="r" * 60), \
             patch.object(agent_worker, "_save_refresh_token"), \
             patch.object(agent_worker.AgentApi, "refresh", return_value={"refresh_token": "r" * 60, "expires_in": 900}), \
             patch.object(agent_worker.signal, "signal", side_effect=capture_signal), \
             patch.object(agent_worker, "run_once", side_effect=request_stop), \
             patch.object(agent_worker.Event, "wait") as wait:
            self.assertEqual(agent_worker.main(), 0)
        wait.assert_not_called()

    def test_worker_does_not_log_unexpected_exception_details(self):
        env = {
            "FFEDOGE_AGENT_WORKER_ENABLED": "true",
            "FFEDOGE_AGENT_AI_ENABLED": "true",
            "FFEDOGE_API_BASE_URL": "https://api.example.test",
            "FFEDOGE_AGENT_CREDENTIAL_FILE": "/tmp/ffedoge-worker-test/credentials.json",
            "FFEDOGE_AGENT_REFRESH_TOKEN": "r" * 60,
        }
        handlers = {}
        def capture_signal(signum, handler):
            handlers[signum] = handler
        def fail_and_stop(_api):
            handlers[agent_worker.signal.SIGTERM](None, None)
            raise RuntimeError("sensitive request payload")
        with patch.dict(os.environ, env, clear=True), \
             patch.object(agent_worker, "_load_refresh_token", return_value="r" * 60), \
             patch.object(agent_worker, "_save_refresh_token"), \
             patch.object(agent_worker.AgentApi, "refresh", return_value={"refresh_token": "r" * 60, "expires_in": 900}), \
             patch.object(agent_worker.signal, "signal", side_effect=capture_signal), \
             patch.object(agent_worker, "run_once", side_effect=fail_and_stop), \
             patch.object(agent_worker.logger, "error") as log_error, \
             patch.object(agent_worker.logger, "exception") as log_exception:
            self.assertEqual(agent_worker.main(), 0)
        log_exception.assert_not_called()
        self.assertNotIn("sensitive request payload", str(log_error.call_args_list))

    def test_worker_requires_explicit_ai_spend_enablement(self):
        env = {
            "FFEDOGE_AGENT_WORKER_ENABLED": "true",
            "FFEDOGE_API_BASE_URL": "https://api.example.test",
        }
        with patch.dict(os.environ, env, clear=True), \
             patch.object(agent_worker.logger, "error"):
            self.assertEqual(agent_worker.main(), 2)

    def test_worker_rejects_invalid_https_url_without_traceback(self):
        env = {
            "FFEDOGE_AGENT_WORKER_ENABLED": "true",
            "FFEDOGE_AGENT_AI_ENABLED": "true",
            "FFEDOGE_API_BASE_URL": "https://user:password@api.example.test",
            "FFEDOGE_AGENT_CREDENTIAL_FILE": "/tmp/ffedoge-worker-test/credentials.json",
            "FFEDOGE_AGENT_REFRESH_TOKEN": "r" * 60,
            "FFEDOGE_AGENT_TOKEN": "short-lived-token",
        }
        with patch.dict(os.environ, env, clear=True), \
             patch.object(agent_worker, "_load_refresh_token", return_value="r" * 60), \
             patch.object(agent_worker, "_save_refresh_token"), \
             patch.object(agent_worker.logger, "error"):
            self.assertEqual(agent_worker.main(), 2)

    def test_refresh_token_file_is_owner_only_and_round_trips(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "agent-credentials.json")
            token = "r" * 60
            agent_worker._save_refresh_token(path, token)
            self.assertEqual(agent_worker._load_refresh_token(path), token)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_refresh_token_file_bootstraps_once_and_reloads_rotated_value(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "agent-credentials.json")
            initial = "i" * 60
            rotated = "n" * 60
            self.assertEqual(agent_worker._load_refresh_token(path, initial), initial)
            agent_worker._save_refresh_token(path, rotated)
            self.assertEqual(agent_worker._load_refresh_token(path, initial), rotated)

    def test_refresh_token_file_rejects_permissive_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "agent-credentials.json")
            agent_worker._save_refresh_token(path, "r" * 60)
            os.chmod(path, 0o644)
            with self.assertRaisesRegex(agent_worker.WorkerError, "permissions"):
                agent_worker._load_refresh_token(path)

    def test_agent_api_rejects_non_object_json_response(self):
        response = MagicMock()
        response.read.return_value = b"[]"
        context = MagicMock()
        context.__enter__.return_value = response
        with patch.object(agent_worker, "urlopen", return_value=context):
            api = agent_worker.AgentApi("https://api.example.test", "token")
            with self.assertRaises(agent_worker.WorkerError):
                api.request("GET", "/health")

    def test_refresh_request_does_not_send_old_access_bearer(self):
        payload = {
            "token": "new-access-token",
            "refresh_token": "n" * 60,
            "expires_in": 900,
        }
        response = MagicMock()
        response.read.return_value = __import__("json").dumps(payload).encode()
        context = MagicMock()
        context.__enter__.return_value = response
        with patch.object(agent_worker, "urlopen", return_value=context) as open_url:
            api = agent_worker.AgentApi("https://api.example.test", "old-access-token")
            result = api.refresh("r" * 60)
        request = open_url.call_args.args[0]
        self.assertNotIn("Authorization", request.headers)
        self.assertEqual(api.token, "new-access-token")
        self.assertEqual(result["refresh_token"], "n" * 60)

    def test_worker_is_disabled_by_default(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(agent_worker.logger, "error"):
            self.assertEqual(agent_worker.main(), 2)

    def test_run_once_returns_false_when_queue_is_empty(self):
        api = MagicMock()
        api.claim.return_value = {"job": None}
        self.assertFalse(agent_worker.run_once(api))
        api.complete.assert_not_called()

    def test_run_once_completes_a_valid_claimed_job(self):
        job_id = str(uuid.uuid4())
        api = MagicMock()
        api.claim.return_value = {"job": {"job_id": job_id}}
        result = {"summary": "Prepared plan", "output": "Detailed plan", "model": "test"}
        with patch.object(agent_worker, "_generate", return_value=result):
            self.assertTrue(agent_worker.run_once(api))
        api.complete.assert_called_once_with(job_id, "succeeded", result)

    def test_run_once_records_bounded_failure_without_leaking_exception(self):
        job_id = str(uuid.uuid4())
        api = MagicMock()
        api.claim.return_value = {"job": {"job_id": job_id}}
        with patch.object(agent_worker, "_generate", side_effect=RuntimeError("private key text")), patch.object(agent_worker.logger, "warning"):
            self.assertTrue(agent_worker.run_once(api))
        args = api.complete.call_args.args
        self.assertEqual(args[0], job_id)
        self.assertEqual(args[1], "failed")
        self.assertEqual(args[2], {"message": "The agent could not complete this task."})
        self.assertNotIn("private key text", str(args))

    def test_run_once_rejects_invalid_job_id_before_processing(self):
        api = MagicMock()
        api.claim.return_value = {"job": {"job_id": "../../admin"}}
        with self.assertRaises(agent_worker.WorkerError):
            agent_worker.run_once(api)
        api.complete.assert_not_called()

    def test_generator_rejects_oversized_job_before_model_call(self):
        job = {"title": "Test", "project": "general", "instructions": "x" * 13000, "input_json": {}}
        client = MagicMock()
        with self.assertRaises(agent_worker.WorkerError):
            agent_worker._generate(job, client=client, model="test")
        client.responses.create.assert_not_called()


    def test_generator_requires_ai_spend_gate_before_provider_initialization(self):
        job = {"title": "Summarize", "project": "research", "instructions": "Summarize this topic.", "input_json": {}}
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(agent_worker.WorkerError, "FFEDOGE_AGENT_AI_ENABLED"):
                agent_worker._generate(job)

    def test_generator_requires_explicit_model_configuration(self):
        client = MagicMock()
        job = {"title": "Summarize", "project": "research", "instructions": "Summarize this topic.", "input_json": {}}
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(agent_worker.WorkerError, "OPENAI_MODEL"):
                agent_worker._generate(job, client=client)
        client.responses.create.assert_not_called()

    def test_generator_uses_no_tools_and_returns_bounded_text(self):
        client = MagicMock()
        client.responses.create.return_value = SimpleNamespace(output_text="Task result")
        job = {"title": "Summarize", "project": "research", "instructions": "Summarize this topic.", "input_json": {"topic": "memory"}}
        result = agent_worker._generate(job, client=client, model="test-model")
        self.assertEqual(result["output"], "Task result")
        kwargs = client.responses.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "test-model")
        self.assertNotIn("tools", kwargs)
        self.assertLessEqual(kwargs["max_output_tokens"], 2500)

    def test_generator_rejects_empty_provider_output(self):
        client = MagicMock()
        client.responses.create.return_value = SimpleNamespace(output_text="  ")
        with self.assertRaises(agent_worker.WorkerError):
            agent_worker._generate(
                {"title": "x", "instructions": "do work", "input_json": {}},
                client=client,
                model="test",
            )


if __name__ == "__main__":
    unittest.main()
