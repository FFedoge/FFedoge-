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

    def test_builder_can_edit_and_test_but_not_deploy(self):
        self.assertTrue(is_authorized("builder", "memory.write"))
        self.assertTrue(is_authorized("builder", "code.write"))
        self.assertFalse(is_authorized("builder", "code.test"))
        self.assertTrue(is_authorized("builder", "code.submit"))
        self.assertTrue(is_authorized("builder", "tasks.execute"))
        self.assertTrue(is_authorized("operator", "tasks.execute"))
        self.assertFalse(is_authorized("builder", "deploy.execute"))
        self.assertFalse(is_authorized("builder", "permissions.manage"))

    def test_unimplemented_capabilities_are_not_granted_to_agents(self):
        for role in ("maintainer", "builder", "researcher", "operator", "auditor"):
            with self.subTest(role=role):
                self.assertFalse(is_authorized(role, "files.read"))
                self.assertFalse(is_authorized(role, "files.write"))
                self.assertFalse(is_authorized(role, "code.test"))

    def test_researcher_is_read_only(self):
        self.assertTrue(is_authorized("researcher", "memory.read"))
        self.assertFalse(is_authorized("researcher", "files.read"))
        self.assertFalse(is_authorized("researcher", "memory.write"))
        self.assertFalse(is_authorized("researcher", "tasks.write"))

    def test_no_agent_role_can_access_secret_capabilities(self):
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
