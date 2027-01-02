import base64
import unittest
from unittest.mock import patch

import github_workspace as workspace


class GitHubWorkspacePathTests(unittest.TestCase):
    def test_allows_supported_project_files(self):
        for path in ("app.py", "index.html", "tests/test_agent_api.py", "migrations/003_agent_permissions.sql"):
            with self.subTest(path=path):
                self.assertEqual(workspace.validate_repository_path(path), path)

    def test_rejects_traversal_and_hidden_or_sensitive_paths(self):
        for path in (
            "../app.py", "/app.py", "src/../../app.py",
            ".github/workflows/test.yml", "config/.env.production",
            "keys/private.pem", "credentials/token.txt", "secrets.txt",
            "config/api-token.json", "private-config/settings.py",
            "passwords.csv", "keys.txt",
            "node_modules/pkg/index.js", "app.exe",
        ):
            with self.subTest(path=path):
                with self.assertRaises(workspace.GitHubWorkspaceError):
                    workspace.validate_repository_path(path)

    def test_rejects_invalid_agent_ids(self):
        with self.assertRaises(workspace.GitHubWorkspaceError):
            workspace.agent_branch("../main")

    def test_repository_allowlist_cannot_be_overridden(self):
        with patch.dict("os.environ", {"FFEDOGE_GITHUB_REPOSITORY": "someone/else"}):
            with self.assertRaises(workspace.GitHubWorkspaceError):
                workspace._repository()


class GitHubWorkspaceOperationTests(unittest.TestCase):
    def test_read_uses_base_branch_without_creating_agent_branch(self):
        encoded = base64.b64encode(b"print('hello')").decode("ascii")
        with patch.object(
            workspace,
            "_api",
            side_effect=[
                workspace.GitHubWorkspaceError("not found", status=404),
                {"type": "file", "content": encoded, "sha": "file-sha"},
            ],
        ) as api:
            result = workspace.read_agent_file("agent-123", "app.py")
        self.assertEqual(result["content"], "print('hello')")
        self.assertEqual(result["branch"], "feature/autonomous-diagnostics-self-repair")
        self.assertEqual(api.call_count, 2)
        self.assertEqual(api.call_args_list[0].args[1], "git/ref/heads/ffedoge-agent%2Fagent-123")

    def test_read_rejects_repository_file_with_detected_secret(self):
        encoded = base64.b64encode(("ghp_" + "a" * 36).encode()).decode("ascii")
        with patch.object(
            workspace,
            "_api",
            side_effect=[
                {"ref": "refs/heads/agent"},
                {"type": "file", "content": encoded},
            ],
        ):
            with self.assertRaises(workspace.GitHubWorkspaceError):
                workspace.read_agent_file("agent-123", "README.md")

    def test_read_uses_agent_branch_when_it_exists(self):
        encoded = base64.b64encode(b"# branch copy").decode("ascii")
        with patch.object(
            workspace,
            "_api",
            side_effect=[{"ref": "refs/heads/agent"}, {"type": "file", "content": encoded}],
        ):
            result = workspace.read_agent_file("agent-123", "README.md")
        self.assertEqual(result["branch"], "ffedoge-agent/agent-123")
        self.assertEqual(result["content"], "# branch copy")

    def test_write_creates_isolated_branch_and_commits_file(self):
        def fake_api(method, path, payload=None):
            if method == "GET" and path == "git/ref/heads/ffedoge-agent%2Fagent-123":
                raise workspace.GitHubWorkspaceError("not found", status=404)
            if method == "GET" and path == "git/ref/heads/feature%2Fautonomous-diagnostics-self-repair":
                return {"object": {"sha": "base-sha"}}
            if method == "POST" and path == "git/refs":
                self.assertEqual(payload["ref"], "refs/heads/ffedoge-agent/agent-123")
                self.assertEqual(payload["sha"], "base-sha")
                return {}
            if method == "GET" and path.startswith("contents/app.py?ref="):
                raise workspace.GitHubWorkspaceError("not found", status=404)
            if method == "PUT" and path == "contents/app.py":
                self.assertEqual(payload["branch"], "ffedoge-agent/agent-123")
                self.assertNotIn("sha", payload)
                self.assertEqual(base64.b64decode(payload["content"]), b"print('new')")
                return {"commit": {"sha": "commit-sha"}, "content": {"sha": "blob-sha"}}
            self.fail("Unexpected GitHub API call: " + method + " " + path)

        with patch.object(workspace, "_api", side_effect=fake_api):
            result = workspace.write_agent_file("agent-123", "app.py", "print('new')", "Add test file")
        self.assertEqual(result["branch"], "ffedoge-agent/agent-123")
        self.assertEqual(result["commit_sha"], "commit-sha")

    def test_agent_pull_request_targets_development_branch_and_stays_draft(self):
        def fake_api(method, path, payload=None):
            self.assertEqual(method, "POST")
            self.assertEqual(path, "pulls")
            self.assertEqual(payload["head"], "ffedoge-agent/agent-123")
            self.assertEqual(payload["base"], workspace.DEFAULT_BASE_BRANCH)
            self.assertTrue(payload["draft"])
            return {
                "number": 17,
                "html_url": "https://github.com/FFedoge/FFedoge-/pull/17",
                "title": payload["title"],
                "base": {"ref": workspace.DEFAULT_BASE_BRANCH},
                "head": {"ref": "ffedoge-agent/agent-123"},
            }
        with patch.object(workspace, "_api", side_effect=fake_api):
            result = workspace.create_agent_pull_request("agent-123", "Agent changes", "Please review.")
        self.assertEqual(result["number"], 17)
        self.assertEqual(result["base"], workspace.DEFAULT_BASE_BRANCH)
        self.assertEqual(result["head"], "ffedoge-agent/agent-123")

    def test_agent_pull_request_rejects_unexpected_base_branch(self):
        with patch.object(
            workspace,
            "_api",
            return_value={
                "number": 19,
                "html_url": "https://github.com/FFedoge/FFedoge-/pull/19",
                "title": "Unexpected target",
                "base": {"ref": "main"},
                "head": {"ref": "ffedoge-agent/agent-123"},
            },
        ):
            with self.assertRaises(workspace.GitHubWorkspaceError):
                workspace.create_agent_pull_request("agent-123", "Unexpected target")

    def test_agent_pull_request_rejects_unexpected_head_branch(self):
        with patch.object(
            workspace,
            "_api",
            return_value={
                "number": 20,
                "html_url": "https://github.com/FFedoge/FFedoge-/pull/20",
                "title": "Unexpected head",
                "base": {"ref": workspace.DEFAULT_BASE_BRANCH},
                "head": {"ref": "main"},
            },
        ):
            with self.assertRaises(workspace.GitHubWorkspaceError):
                workspace.create_agent_pull_request("agent-123", "Unexpected head")

    def test_agent_pull_request_rejects_embedded_secret_before_network(self):
        with patch.object(workspace, "_api") as api:
            with self.assertRaises(workspace.GitHubWorkspaceError):
                workspace.create_agent_pull_request(
                    "agent-123", "Review request", "Credential: ghp_" + "a" * 36
                )
        api.assert_not_called()

    def test_agent_pull_request_rejects_invalid_title_before_network(self):
        with patch.object(workspace, "_api") as api:
            with self.assertRaises(workspace.GitHubWorkspaceError):
                workspace.create_agent_pull_request("agent-123", "", "body")
        api.assert_not_called()

    def test_write_rejects_known_secret_patterns_before_network_access(self):
        secret_samples = (
            "ghp_" + "a" * 36,
            "github_pat_" + "a" * 40,
            "sk-proj-" + "a" * 40,
            "AKIA" + "A" * 16,
            "-----BEGIN PRIVATE KEY-----",
            "postgresql://user:password@db.example.com/app",
        )
        for sample in secret_samples:
            with self.subTest(sample=sample[:8]), patch.object(workspace, "_api") as api:
                with self.assertRaises(workspace.GitHubWorkspaceError):
                    workspace.write_agent_file("agent-123", "app.py", sample, "Add file")
                api.assert_not_called()

    def test_write_rejects_oversized_content_before_network_access(self):
        with patch.object(workspace, "_api") as api:
            with self.assertRaises(workspace.GitHubWorkspaceError):
                workspace.write_agent_file("agent-123", "app.py", "x" * (workspace.MAX_FILE_BYTES + 1), "Too large")
        api.assert_not_called()

    def test_missing_server_token_disables_integration(self):
        with patch.dict("os.environ", {"FFEDOGE_GITHUB_TOKEN": ""}):
            with self.assertRaises(workspace.GitHubWorkspaceError):
                workspace._token()


if __name__ == "__main__":
    unittest.main()
