import pathlib
import unittest


class AgentSchemaMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = pathlib.Path("migrations/003_agent_permissions.sql").read_text()

    def test_migration_creates_required_agent_security_tables(self):
        for table in (
            "memory_workspaces",
            "workspace_memberships",
            "agent_identities",
            "agent_capability_grants",
            "agent_approvals",
            "agent_audit_events",
        ):
            with self.subTest(table=table):
                self.assertIn(f"CREATE TABLE IF NOT EXISTS public.{table}", self.sql)

    def test_migration_seeds_existing_ffedoge_workspace_owner(self):
        self.assertIn("VALUES ('ffedoge', 'FFEDOGE CORE')", self.sql)
        self.assertIn("VALUES ('ffedoge', 'admin', 'user', 'owner')", self.sql)

    def test_agent_roles_cannot_be_owner(self):
        self.assertIn("CHECK (principal_type <> 'agent' OR role <> 'owner')", self.sql)
        self.assertIn("role IN ('maintainer', 'builder', 'researcher', 'operator', 'auditor')", self.sql)

    def test_agent_status_and_approval_states_are_constrained(self):
        self.assertIn("status IN ('active', 'suspended', 'revoked')", self.sql)
        self.assertIn("status IN ('pending', 'approved', 'rejected', 'expired', 'cancelled')", self.sql)

    def test_migration_is_non_destructive_and_versioned(self):
        upper = self.sql.upper()
        self.assertNotIn("DROP TABLE", upper)
        self.assertNotIn("TRUNCATE", upper)
        self.assertIn("('agent_permissions_schema', '1')", self.sql)
        self.assertIn("ON CONFLICT (key) DO UPDATE", self.sql)


if __name__ == "__main__":
    unittest.main()
