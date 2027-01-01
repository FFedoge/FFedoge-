import hashlib
import os
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from flask import Flask
from werkzeug.security import generate_password_hash

import agent_api
import memory_api


class AgentApiAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            "DATABASE_URL": "postgresql://test:test@localhost/test",
            "FFEDOGE_ADMIN_PASSWORD_HASH": generate_password_hash("correct-horse-battery"),
            "FFEDOGE_SESSION_SECRET": "test-only-session-secret-that-is-long-enough",
        })
        self.env.start()
        app = Flask(__name__)
        app.register_blueprint(memory_api.memory_api)
        app.register_blueprint(agent_api.agent_api)
        app.config.update(TESTING=True)
        self.client = app.test_client()
        self.owner_token = memory_api._serializer().dumps(
            {"sub": "admin", "scope": "memory"}
        )
        self.owner_headers = {"Authorization": "Bearer " + self.owner_token}

    def tearDown(self):
        self.env.stop()

    def agent_token(self, issued_at=None):
        return memory_api._serializer().dumps({
            "sub": "agent-123",
            "scope": "agent",
            "workspace": "ffedoge",
            "iat_ns": time.time_ns() if issued_at is None else issued_at,
        })

    @staticmethod
    def database_context(row):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = row
        context = MagicMock()
        context.__enter__.return_value = conn
        context.__exit__.return_value = False
        return context, conn

    def test_owner_token_issue_returns_one_time_refresh_credential(self):
        row = {
            "agent_id": "agent-123",
            "workspace_id": "ffedoge",
            "status": "active",
            "role": "builder",
            "expires_at": None,
            "revoked_at": None,
            "membership_status": "active",
        }
        context, conn = self.database_context(row)
        conn.execute.return_value.fetchall.return_value = [{"capability": "memory.read"}]
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agents/agent-123/token", headers=self.owner_headers
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["token"])
        self.assertTrue(data["refresh_token"])
        self.assertEqual(data["refresh_token_expires_in"], 30 * 24 * 60 * 60)
        self.assertEqual(data["capabilities"], ["memory.read"])
        inserts = [
            call for call in conn.execute.call_args_list
            if "INSERT INTO public.agent_refresh_tokens" in call.args[0]
        ]
        self.assertEqual(len(inserts), 1)
        self.assertNotIn(data["refresh_token"], str(inserts[0].args[1]))

    def test_refresh_endpoint_rejects_missing_or_short_credentials(self):
        response = self.client.post("/memory/agent/token/refresh", json={"refresh_token": "short"})
        self.assertEqual(response.status_code, 400)

    def test_refresh_endpoint_rejects_unknown_credential(self):
        context, _ = self.database_context(None)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/token/refresh", json={"refresh_token": "r" * 60}
            )
        self.assertEqual(response.status_code, 401)

    def test_refresh_endpoint_rotates_credential_and_persists_digest(self):
        row = {
            "refresh_token_id": "old-refresh-id",
            "family_id": "family-123",
            "workspace_id": "ffedoge",
            "agent_id": "agent-123",
            "expires_at": datetime.fromtimestamp(time.time() + 3600, timezone.utc),
            "used_at": None,
            "revoked_at": None,
            "agent_status": "active",
            "role": "builder",
            "agent_expires_at": None,
            "agent_revoked_at": None,
            "membership_status": "active",
        }
        context, conn = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/token/refresh", json={"refresh_token": "r" * 60}
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["token"])
        self.assertTrue(data["refresh_token"])
        self.assertNotEqual(data["refresh_token"], "r" * 60)
        inserts = [
            call for call in conn.execute.call_args_list
            if "INSERT INTO public.agent_refresh_tokens" in call.args[0]
        ]
        self.assertEqual(len(inserts), 1)
        calls = conn.execute.call_args_list
        insert_index = next(i for i, call in enumerate(calls) if "INSERT INTO public.agent_refresh_tokens" in call.args[0])
        link_index = next(i for i, call in enumerate(calls) if "SET used_at = now(), replaced_by = %s" in call.args[0])
        self.assertLess(insert_index, link_index)
        stored_hash = inserts[0].args[1][4]
        self.assertEqual(stored_hash, hashlib.sha256(data["refresh_token"].encode()).hexdigest())
        self.assertNotEqual(stored_hash, data["refresh_token"])

    def test_used_refresh_credential_invalidates_its_family(self):
        row = {
            "refresh_token_id": "used-refresh-id",
            "family_id": "family-123",
            "workspace_id": "ffedoge",
            "agent_id": "agent-123",
            "expires_at": datetime.fromtimestamp(time.time() + 3600, timezone.utc),
            "used_at": datetime.now(timezone.utc),
            "revoked_at": None,
            "agent_status": "active",
            "role": "builder",
            "agent_expires_at": None,
            "agent_revoked_at": None,
            "membership_status": "active",
        }
        context, conn = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/token/refresh", json={"refresh_token": "r" * 60}
            )
        self.assertEqual(response.status_code, 401)
        sql_calls = [call.args[0] for call in conn.execute.call_args_list]
        self.assertTrue(any("UPDATE public.agent_refresh_tokens" in sql for sql in sql_calls))
        self.assertTrue(any("UPDATE public.agent_identities" in sql for sql in sql_calls))

    def test_agent_management_requires_owner_authentication(self):
        response = self.client.get("/memory/agents")
        self.assertEqual(response.status_code, 401)

    def test_agent_creation_rejects_owner_role_before_database_access(self):
        response = self.client.post(
            "/memory/agents",
            headers=self.owner_headers,
            json={
                "display_name": "Unsafe Agent",
                "role": "owner",
                "capabilities": ["memory.read"],
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_agent_creation_rejects_escalated_capability_before_database_access(self):
        response = self.client.post(
            "/memory/agents",
            headers=self.owner_headers,
            json={
                "display_name": "Builder",
                "role": "builder",
                "capabilities": ["code.write", "deploy.execute"],
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_agent_creation_rejects_unimplemented_file_capability(self):
        response = self.client.post(
            "/memory/agents",
            headers=self.owner_headers,
            json={
                "display_name": "Builder",
                "role": "builder",
                "capabilities": ["files.write"],
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("not permitted for this role", response.get_json()["error"])

    def test_agent_memory_endpoint_requires_token(self):
        response = self.client.get("/memory/agent/items")
        self.assertEqual(response.status_code, 401)

    def test_agent_memory_endpoint_rejects_invalid_token(self):
        response = self.client.get(
            "/memory/agent/items",
            headers={"Authorization": "Bearer not-a-token"},
        )
        self.assertEqual(response.status_code, 401)

    def test_active_agent_with_grant_can_open_scoped_session(self):
        row = {
            "agent_id": "agent-123",
            "workspace_id": "ffedoge",
            "role": "builder",
            "status": "active",
            "expires_at": None,
            "revoked_at": None,
            "membership_status": "active",
            "has_capability": True,
            "granted_capabilities": ["memory.read"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.get(
                "/memory/agent/session",
                headers={"Authorization": "Bearer " + self.agent_token()},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["agent_id"], "agent-123")
        self.assertEqual(response.get_json()["workspace"], "ffedoge")
        self.assertEqual(response.get_json()["role"], "builder")
        self.assertEqual(response.get_json()["capabilities"], ["memory.read"])

    def test_agent_without_persisted_capability_is_denied(self):
        row = {
            "agent_id": "agent-123",
            "workspace_id": "ffedoge",
            "role": "builder",
            "status": "active",
            "expires_at": None,
            "revoked_at": None,
            "membership_status": "active",
            "has_capability": False,
            "granted_capabilities": [],
        }
        context, conn = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.get(
                "/memory/agent/session",
                headers={"Authorization": "Bearer " + self.agent_token()},
            )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(any(
            "INSERT INTO public.agent_audit_events" in call.args[0]
            and "authorization.denied" in call.args[1]
            for call in conn.execute.call_args_list
        ))

    def test_active_builder_can_save_a_work_checkpoint(self):
        row = {
            "agent_id": "agent-123",
            "workspace_id": "ffedoge",
            "role": "builder",
            "status": "active",
            "expires_at": None,
            "revoked_at": None,
            "membership_status": "active",
            "has_capability": True,
            "granted_capabilities": ["tasks.write"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/checkpoints",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={
                    "project": "FFEDOGE-CORE",
                    "task": "Continue agent foundation",
                    "status": "active",
                    "state": {"verified": True},
                    "next_action": "Connect task execution controls",
                },
            )
        self.assertEqual(response.status_code, 201)

    def test_maintainer_can_request_deployment_approval_but_not_execute_it(self):
        row = {
            "agent_id": "agent-123",
            "workspace_id": "ffedoge",
            "role": "maintainer",
            "status": "active",
            "expires_at": None,
            "revoked_at": None,
            "membership_status": "active",
            "has_capability": True,
            "granted_capabilities": ["approval.request"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/approvals",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={"action": "deploy", "target": "staging"},
            )
        self.assertEqual(response.status_code, 201)

    def test_agent_can_request_code_submission_approval_but_cannot_submit_it(self):
        row = {
            "agent_id": "agent-123",
            "workspace_id": "ffedoge",
            "role": "builder",
            "status": "active",
            "expires_at": None,
            "revoked_at": None,
            "membership_status": "active",
            "has_capability": True,
            "granted_capabilities": ["approval.request"],
        }
        context, conn = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/approvals",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={
                    "action": "code.submit",
                    "target": "ffedoge-agent/agent-123",
                    "details": {"reason": "Request review of tested changes."},
                },
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["execution"], "not_performed")
        insert_calls = [
            call for call in conn.execute.call_args_list
            if "INSERT INTO public.agent_approvals" in call.args[0]
        ]
        self.assertEqual(len(insert_calls), 1)
        self.assertIn("code.submit", insert_calls[0].args[1])
        self.assertIn("ffedoge-agent/agent-123", insert_calls[0].args[1])

    def test_agent_cannot_submit_arbitrary_approval_target(self):
        row = {
            "agent_id": "agent-123",
            "workspace_id": "ffedoge",
            "role": "maintainer",
            "status": "active",
            "expires_at": None,
            "revoked_at": None,
            "membership_status": "active",
            "has_capability": True,
            "granted_capabilities": ["approval.request"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/approvals",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={"action": "deploy", "target": "https://example.com/secret"},
            )
        self.assertEqual(response.status_code, 400)

    def test_agent_audit_log_requires_owner_authentication(self):
        response = self.client.get("/memory/agent/audit")
        self.assertEqual(response.status_code, 401)

    def test_owner_can_read_recent_agent_audit_events(self):
        context, conn = self.database_context(None)
        conn.execute.return_value.fetchall.return_value = [
            {"event_id": "event-1", "action": "repository.file_written"}
        ]
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.get("/memory/agent/audit?limit=10", headers=self.owner_headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["events"][0]["event_id"], "event-1")

    def test_agent_audit_log_rejects_invalid_limit(self):
        response = self.client.get(
            "/memory/agent/audit?limit=1000", headers=self.owner_headers
        )
        self.assertEqual(response.status_code, 400)

    def test_owner_approval_decision_requires_valid_status(self):
        response = self.client.patch(
            "/memory/approvals/request-123",
            headers=self.owner_headers,
            json={"status": "execute"},
        )
        self.assertEqual(response.status_code, 400)

    def test_owner_can_update_agent_capability_grants(self):
        row = {"role": "builder", "status": "active"}
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.put(
                "/memory/agents/agent-123/capabilities",
                headers=self.owner_headers,
                json={"capabilities": ["memory.read", "tasks.read", "tasks.write"]},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json()["capabilities"],
            ["memory.read", "tasks.read", "tasks.write"],
        )

    def test_owner_can_grant_agent_code_write_scope(self):
        row = {"role": "builder", "status": "active"}
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.put(
                "/memory/agents/agent-123/capabilities",
                headers=self.owner_headers,
                json={"capabilities": ["code.write"]},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["capabilities"], ["code.write"])

    def test_owner_cannot_grant_agent_file_scope_before_file_route_exists(self):
        row = {"role": "builder", "status": "active"}
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.put(
                "/memory/agents/agent-123/capabilities",
                headers=self.owner_headers,
                json={"capabilities": ["files.write"]},
            )
        self.assertEqual(response.status_code, 400)

    def test_researcher_cannot_read_repository_code_without_grant(self):
        row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "researcher",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": False,
            "granted_capabilities": ["memory.read"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context), patch.object(
            agent_api, "read_agent_file"
        ) as read_file:
            response = self.client.get(
                "/memory/agent/repository/file?path=README.md",
                headers={"Authorization": "Bearer " + self.agent_token()},
            )
        self.assertEqual(response.status_code, 403)
        read_file.assert_not_called()

    def test_builder_cannot_read_repository_path_traversal(self):
        row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["code.read"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context), patch.object(
            agent_api, "read_agent_file"
        ) as read_file:
            response = self.client.get(
                "/memory/agent/repository/file?path=..%2Fapp.py",
                headers={"Authorization": "Bearer " + self.agent_token()},
            )
        self.assertEqual(response.status_code, 400)
        read_file.assert_not_called()

    def test_builder_can_read_repository_file_on_scoped_branch(self):
        row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["code.read"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context), patch.object(
            agent_api, "read_agent_file",
            return_value={"path": "app.py", "branch": "ffedoge-agent/agent-123", "content": "print(1)", "sha": "blob"},
        ):
            response = self.client.get(
                "/memory/agent/repository/file?path=app.py",
                headers={"Authorization": "Bearer " + self.agent_token()},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["content"], "print(1)")

    def test_builder_cannot_submit_pull_request_without_owner_approval(self):
        row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["code.submit"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context), patch(
            "github_workspace.create_agent_pull_request"
        ) as create_pr:
            response = self.client.post(
                "/memory/agent/repository/pull-request",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={
                    "title": "Review changes",
                    "body": "Credential: ghp_" + "a" * 36,
                },
            )
        self.assertEqual(response.status_code, 403)
        create_pr.assert_not_called()

    def test_builder_cannot_submit_draft_pull_request_without_owner_approval(self):
        row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["code.submit"],
        }
        context, _ = self.database_context(row)
        result = {
            "number": 17,
            "html_url": "https://github.com/FFedoge/FFedoge-/pull/17",
            "title": "Agent changes",
            "base": "feature/autonomous-diagnostics-self-repair",
            "head": "ffedoge-agent/agent-123",
        }
        with patch.object(agent_api.memory, "_connect", return_value=context), patch(
            "github_workspace.create_agent_pull_request", return_value=result
        ):
            response = self.client.post(
                "/memory/agent/repository/pull-request",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={"title": "Agent changes", "body": "Review requested."},
            )
        self.assertEqual(response.status_code, 403)

    def test_builder_repository_write_rejects_secret_content_before_github_call(self):
        row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["code.write"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context), patch.object(
            agent_api, "write_agent_file"
        ) as write_file:
            response = self.client.put(
                "/memory/agent/repository/file",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={
                    "path": "app.py",
                    "content": "ghp_" + "a" * 36,
                    "message": "Add file",
                },
            )
        self.assertEqual(response.status_code, 400)
        write_file.assert_not_called()

    def test_builder_can_write_repository_file_on_scoped_branch(self):
        row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["code.write"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context), patch.object(
            agent_api, "write_agent_file",
            return_value={"path": "app.py", "branch": "ffedoge-agent/agent-123", "commit_sha": "commit"},
        ):
            response = self.client.put(
                "/memory/agent/repository/file",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={"path": "app.py", "content": "print(2)", "message": "Update app"},
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["branch"], "ffedoge-agent/agent-123")

    def test_agent_repository_read_requires_code_read_capability(self):
        row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": False,
            "granted_capabilities": ["memory.read"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.get(
                "/memory/agent/repository/file?path=README.md",
                headers={"Authorization": "Bearer " + self.agent_token()},
            )
        self.assertEqual(response.status_code, 403)

    def test_agent_repository_write_rejects_secret_content(self):
        row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["code.write"],
        }
        context, _ = self.database_context(row)
        secret = "ghp_" + "a" * 36
        with patch.object(agent_api.memory, "_connect", return_value=context), \
             patch.object(agent_api, "write_agent_file") as write_file:
            response = self.client.put(
                "/memory/agent/repository/file",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={"path": "app.py", "content": secret, "message": "test"},
            )
        self.assertEqual(response.status_code, 400)
        write_file.assert_not_called()

    def test_agent_repository_pull_request_is_draft_and_scoped_to_dev(self):
        row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["code.submit"],
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context), \
             patch("github_workspace.create_agent_pull_request", return_value={
                 "number": 41, "html_url": "https://github.com/FFedoge/FFedoge-/pull/41",
                 "title": "Review agent changes",
                 "base": "feature/autonomous-diagnostics-self-repair",
                 "head": "ffedoge-agent/agent-123",
             }) as create_pr:
            response = self.client.post(
                "/memory/agent/repository/pull-request",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={"title": "Review agent changes", "body": "Please review."},
            )
        self.assertEqual(response.status_code, 403)
        create_pr.assert_not_called()

    def test_owner_can_queue_job_for_agent_with_execution_grant(self):
        row = {
            "role": "builder", "status": "active", "membership_status": "active",
            "has_execution_grant": True, "expires_at": None, "revoked_at": None,
            "job_id": "job-123", "agent_id": "agent-123", "title": "Inspect dashboard",
            "project": "FFEDOGE-CORE", "attempt_count": 0, "max_attempts": 3,
            "created_at": None, "expires_at": None,
        }
        context, conn = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/jobs",
                headers=self.owner_headers,
                json={
                    "agent_id": "agent-123",
                    "title": "Inspect dashboard",
                    "instructions": "Review the dashboard and report issues.",
                    "project": "FFEDOGE-CORE",
                    "input": {"branch": "development"},
                },
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["job"]["title"], "Inspect dashboard")

    def test_owner_cannot_queue_job_for_expired_agent(self):
        row = {
            "role": "builder", "status": "active", "membership_status": "active",
            "has_execution_grant": True,
            "expires_at": datetime(2020, 1, 1, tzinfo=timezone.utc),
            "revoked_at": None,
        }
        context, conn = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/jobs",
                headers=self.owner_headers,
                json={
                    "agent_id": "agent-123",
                    "title": "Expired agent task",
                    "instructions": "This must not be queued.",
                },
            )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(conn.execute.call_count, 1)

    def test_owner_cannot_queue_job_for_suspended_or_revoked_agent(self):
        for status in ("suspended", "revoked"):
            row = {
                "role": "builder", "status": status, "membership_status": status,
                "has_execution_grant": True, "expires_at": None, "revoked_at": None,
            }
            context, conn = self.database_context(row)
            with self.subTest(status=status), patch.object(
                agent_api.memory, "_connect", return_value=context
            ):
                response = self.client.post(
                    "/memory/agent/jobs",
                    headers=self.owner_headers,
                    json={
                        "agent_id": "agent-123",
                        "title": "Inactive agent task",
                        "instructions": "This must not be queued.",
                    },
                )
            self.assertEqual(response.status_code, 404)
            self.assertEqual(conn.execute.call_count, 1)

    def test_owner_cannot_queue_job_with_secret_in_instructions(self):
        with patch.object(agent_api.memory, "_connect") as connect:
            response = self.client.post(
                "/memory/agent/jobs",
                headers=self.owner_headers,
                json={
                    "agent_id": "agent-123",
                    "title": "Unsafe job",
                    "instructions": "Use this token ghp_" + "a" * 36,
                },
            )
        self.assertEqual(response.status_code, 400)
        connect.assert_not_called()

    def test_owner_job_list_includes_agent_result_for_review(self):
        conn = MagicMock()
        conn.execute.return_value.fetchall.return_value = [{
            "job_id": "job-123",
            "agent_id": "agent-123",
            "title": "Inspect dashboard",
            "project": "FFEDOGE-CORE",
            "status": "succeeded",
            "result_json": {"summary": "Review complete"},
            "attempt_count": 1,
            "max_attempts": 3,
            "error_code": "",
            "created_at": datetime.now(timezone.utc),
            "claimed_at": datetime.now(timezone.utc),
            "finished_at": datetime.now(timezone.utc),
            "expires_at": datetime.now(timezone.utc),
        }]
        context = MagicMock()
        context.__enter__.return_value = conn
        context.__exit__.return_value = False
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.get(
                "/memory/agent/jobs?status=all",
                headers=self.owner_headers,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json()["jobs"][0]["result_json"]["summary"],
            "Review complete",
        )

    def test_owner_cannot_queue_job_without_execution_grant(self):
        row = {
            "role": "researcher", "status": "active", "membership_status": "active",
            "has_execution_grant": False, "expires_at": None, "revoked_at": None,
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/jobs",
                headers=self.owner_headers,
                json={
                    "agent_id": "agent-123",
                    "title": "Do work",
                    "instructions": "Perform approved work.",
                },
            )
        self.assertEqual(response.status_code, 403)

    def test_agent_can_claim_scoped_job_with_execution_grant(self):
        row = {
            "mode": "autonomous",
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["tasks.execute"],
            "job_id": "job-123", "title": "Inspect dashboard",
            "instructions": "Review the dashboard.", "project": "FFEDOGE-CORE",
            "input_json": {}, "attempt_count": 1, "max_attempts": 3,
            "lease_expires_at": None,
        }
        context, _ = self.database_context(row)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/jobs/claim",
                headers={"Authorization": "Bearer " + self.agent_token()},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["job"]["job_id"], "job-123")

    def test_agent_can_renew_its_active_job_lease(self):
        auth_row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["tasks.execute"],
        }
        lease_row = {"job_id": "job-123", "status": "running", "lease_expires_at": None}
        conn = MagicMock()
        auth_result, update_result = MagicMock(), MagicMock()
        auth_result.fetchone.return_value = auth_row
        update_result.fetchone.return_value = lease_row
        conn.execute.side_effect = [auth_result, update_result]
        context = MagicMock()
        context.__enter__.return_value = conn
        context.__exit__.return_value = False
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/jobs/job-123/heartbeat",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["job"]["status"], "running")

    def test_agent_cannot_renew_another_agents_job_lease(self):
        auth_row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["tasks.execute"],
        }
        conn = MagicMock()
        auth_result, update_result = MagicMock(), MagicMock()
        auth_result.fetchone.return_value = auth_row
        update_result.fetchone.return_value = None
        conn.execute.side_effect = [auth_result, update_result]
        context = MagicMock()
        context.__enter__.return_value = conn
        context.__exit__.return_value = False
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/jobs/job-other/heartbeat",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={},
            )
        self.assertEqual(response.status_code, 409)

    def test_agent_can_complete_only_its_running_job(self):
        auth_row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["tasks.execute"],
        }
        job_row = {
            "job_id": "job-123", "status": "succeeded",
            "finished_at": None, "error_code": "",
        }
        conn = MagicMock()
        auth_result, update_result, audit_result = MagicMock(), MagicMock(), MagicMock()
        auth_result.fetchone.return_value = auth_row
        update_result.fetchone.return_value = job_row
        conn.execute.side_effect = [auth_result, update_result, audit_result]
        context = MagicMock()
        context.__enter__.return_value = conn
        context.__exit__.return_value = False
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/jobs/job-123/complete",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={"status": "succeeded", "result": {"summary": "Complete"}},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["job"]["status"], "succeeded")

    def test_revoked_token_is_rejected_even_if_agent_is_reactivated(self):
        row = {
            "agent_id": "agent-123",
            "workspace_id": "ffedoge",
            "role": "builder",
            "status": "active",
            "expires_at": None,
            "revoked_at": datetime.now(timezone.utc),
            "membership_status": "active",
            "has_capability": True,
            "granted_capabilities": ["memory.read"],
        }
        context, _ = self.database_context(row)
        old_token = self.agent_token(issued_at=time.time_ns() - 60_000_000_000)
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.get(
                "/memory/agent/session",
                headers={"Authorization": "Bearer " + old_token},
            )
        self.assertEqual(response.status_code, 401)


    def test_owner_can_switch_runtime_modes_and_audit_the_change(self):
        context, conn = self.database_context(None)
        conn.execute.return_value.fetchone.side_effect = [
            {"mode": "supervised"},
            {"workspace_id": "ffedoge", "mode": "autonomous",
             "updated_by": "admin", "note": "Approved continuous task processing.",
             "updated_at": None},
        ]
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.patch(
                "/memory/agent/runtime", headers=self.owner_headers,
                json={"mode": "autonomous", "note": "Approved continuous task processing."},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["runtime"]["mode"], "autonomous")
        self.assertTrue(any(
            "agent.runtime_mode_changed" in str(call.args)
            for call in conn.execute.call_args_list
        ))

    def test_runtime_mode_rejects_unknown_values_without_database_access(self):
        with patch.object(agent_api.memory, "_connect") as connect:
            response = self.client.patch(
                "/memory/agent/runtime", headers=self.owner_headers,
                json={"mode": "unrestricted"},
            )
        self.assertEqual(response.status_code, 400)
        connect.assert_not_called()

    def test_owner_can_approve_one_job_only_in_supervised_mode(self):
        context, conn = self.database_context(None)
        conn.execute.return_value.fetchone.side_effect = [
            {"mode": "supervised"},
            {"job_id": "job-123", "agent_id": "agent-123", "title": "Review task",
             "status": "pending", "owner_approved_at": None},
        ]
        with patch.object(agent_api.memory, "_connect", return_value=context):
            response = self.client.post(
                "/memory/agent/jobs/job-123/approve", headers=self.owner_headers
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["job"]["job_id"], "job-123")
        self.assertTrue(any(
            "agent.job_owner_approved" in str(call.args)
            for call in conn.execute.call_args_list
        ))

    def test_emergency_mode_blocks_claims_before_queue_access(self):
        auth_row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["tasks.execute"],
        }
        auth_context, _ = self.database_context(auth_row)
        runtime_context, runtime_conn = self.database_context({"mode": "emergency"})
        with patch.object(
            agent_api.memory, "_connect", side_effect=[auth_context, runtime_context]
        ):
            response = self.client.post(
                "/memory/agent/jobs/claim",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"job": None, "mode": "emergency"})
        self.assertEqual(runtime_conn.execute.call_count, 1)

    def test_supervised_mode_claim_query_requires_owner_approval(self):
        auth_row = {
            "agent_id": "agent-123", "workspace_id": "ffedoge", "role": "builder",
            "status": "active", "expires_at": None, "revoked_at": None,
            "membership_status": "active", "has_capability": True,
            "granted_capabilities": ["tasks.execute"],
        }
        auth_context, _ = self.database_context(auth_row)
        runtime_conn = MagicMock()
        runtime_result, claim_result = MagicMock(), MagicMock()
        runtime_result.fetchone.return_value = {"mode": "supervised"}
        claim_result.fetchone.return_value = None
        runtime_conn.execute.side_effect = [runtime_result, MagicMock(), MagicMock(), claim_result]
        runtime_context = MagicMock()
        runtime_context.__enter__.return_value = runtime_conn
        runtime_context.__exit__.return_value = False
        with patch.object(
            agent_api.memory, "_connect", side_effect=[auth_context, runtime_context]
        ):
            response = self.client.post(
                "/memory/agent/jobs/claim",
                headers={"Authorization": "Bearer " + self.agent_token()},
                json={},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"job": None, "mode": "supervised"})
        claim_sql = runtime_conn.execute.call_args_list[3].args[0]
        self.assertIn("owner_approved_at IS NOT NULL", claim_sql)
        self.assertEqual(runtime_conn.execute.call_args_list[3].args[1][-1], "supervised")


if __name__ == "__main__":
    unittest.main()
