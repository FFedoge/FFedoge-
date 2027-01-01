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




class AgentJobsMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = pathlib.Path("migrations/004_agent_jobs.sql").read_text()

    def test_migration_creates_durable_agent_jobs_table(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS public.agent_jobs", self.sql)
        self.assertIn("REFERENCES public.agent_identities(agent_id)", self.sql)
        self.assertIn("input_json jsonb", self.sql)
        self.assertIn("result_json jsonb", self.sql)

    def test_jobs_have_bounded_attempts_and_leases(self):
        self.assertIn("attempt_count smallint", self.sql)
        self.assertIn("max_attempts smallint", self.sql)
        self.assertIn("lease_expires_at timestamptz", self.sql)
        self.assertIn("max_attempts BETWEEN 1 AND 5", self.sql)

    def test_job_states_are_constrained_and_indexed(self):
        self.assertIn("status IN ('pending', 'running', 'succeeded', 'failed', 'cancelled')", self.sql)
        self.assertIn("idx_agent_jobs_claim", self.sql)
        self.assertIn("idx_agent_jobs_workspace_created", self.sql)

    def test_job_migration_is_additive_and_versioned(self):
        upper = self.sql.upper()
        self.assertNotIn("DROP TABLE", upper)
        self.assertNotIn("TRUNCATE", upper)
        self.assertIn("('agent_jobs_schema', '1')", self.sql)


class AgentRefreshTokensMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = pathlib.Path("migrations/005_agent_refresh_tokens.sql").read_text()

    def test_migration_stores_only_hashes_and_supports_rotation(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS public.agent_refresh_tokens", self.sql)
        self.assertIn("token_hash char(64) NOT NULL UNIQUE", self.sql)
        self.assertIn("parent_token_id uuid", self.sql)
        self.assertIn("replaced_by uuid", self.sql)
        self.assertIn("family_id uuid NOT NULL", self.sql)

    def test_refresh_token_migration_is_additive_and_versioned(self):
        upper = self.sql.upper()
        self.assertNotIn("DROP TABLE", upper)
        self.assertNotIn("TRUNCATE", upper)
        self.assertIn("('agent_refresh_tokens_schema', '1')", self.sql)
        self.assertIn("ON CONFLICT (key) DO UPDATE", self.sql)

if __name__ == "__main__":
    unittest.main()
