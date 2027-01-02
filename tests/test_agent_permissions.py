import unittest

from agent_permissions import (
    NEVER_AGENT_CAPABILITIES,
    capabilities_for_role,
    is_authorized,
    validate_requested_capabilities,
)


class AgentPermissionPolicyTests(unittest.TestCase):
    def test_unknown_roles_and_capabilities_are_denied(self):
        self.assertEqual(capabilities_for_role("root"), frozenset())
        self.assertFalse(is_authorized("builder", "system.shell"))
        self.assertFalse(is_authorized("builder", ""))
        self.assertFalse(is_authorized(None, "code.read"))

    def test_builder_has_only_the_autonomous_development_baseline(self):
        for capability in (
            "memory.read", "memory.write", "tasks.read", "tasks.write",
            "tasks.execute", "code.read", "code.write", "approval.request",
        ):
            with self.subTest(capability=capability):
                self.assertTrue(is_authorized("builder", capability))
        for capability in (
            "code.submit", "code.test", "deploy.request", "deploy.execute",
            "permissions.manage", "secrets.read", "recovery.restore",
            "external.send", "data.delete", "security.change", "spend.execute",
        ):
            with self.subTest(capability=capability):
                self.assertFalse(is_authorized("builder", capability))

    def test_maintainer_and_builder_cannot_exceed_the_owner_policy(self):
        for role in ("maintainer", "builder"):
            for capability in ("memory.write", "tasks.write", "code.write"):
                self.assertTrue(is_authorized(role, capability))
            self.assertFalse(is_authorized(role, "audit.read"))

    def test_researcher_and_auditor_are_read_only(self):
        for role in ("researcher", "auditor"):
            self.assertTrue(is_authorized(role, "memory.read"))
            self.assertTrue(is_authorized(role, "tasks.read"))
            self.assertTrue(is_authorized(role, "code.read"))
            self.assertTrue(is_authorized(role, "approval.request"))
            self.assertFalse(is_authorized(role, "memory.write"))
            self.assertFalse(is_authorized(role, "tasks.write"))
            self.assertFalse(is_authorized(role, "code.write"))

    def test_operator_can_manage_tasks_but_not_edit_code_or_memory(self):
        self.assertTrue(is_authorized("operator", "tasks.read"))
        self.assertTrue(is_authorized("operator", "tasks.write"))
        self.assertFalse(is_authorized("operator", "code.write"))
        self.assertFalse(is_authorized("operator", "memory.write"))

    def test_no_agent_role_can_access_sensitive_capabilities(self):
        for role in ("maintainer", "builder", "researcher", "operator", "auditor"):
            for capability in NEVER_AGENT_CAPABILITIES:
                with self.subTest(role=role, capability=capability):
                    self.assertFalse(is_authorized(role, capability))

    def test_owner_has_explicitly_elevated_authority(self):
        self.assertTrue(is_authorized("owner", "permissions.manage"))
        self.assertTrue(is_authorized("owner", "deploy.execute"))
        self.assertTrue(is_authorized("owner", "recovery.restore"))

    def test_requested_capabilities_are_intersected_with_role(self):
        self.assertEqual(
            validate_requested_capabilities(
                "builder",
                ["code.read", "code.write", "deploy.execute", "secrets.read", 7],
            ),
            ("code.read", "code.write"),
        )
        self.assertEqual(validate_requested_capabilities("builder", "code.write"), ())


if __name__ == "__main__":
    unittest.main()
