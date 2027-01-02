import os
import unittest
from unittest.mock import patch

from flask import Flask
from werkzeug.security import generate_password_hash

from memory_api import _serializer
from oracle_api import oracle_api, _safe_source_url, _compose_report, _crossref_candidate, _openalex_candidate, _parse_grants_posted_date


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

    def test_source_url_policy_requires_public_https_shape(self):
        self.assertEqual(_safe_source_url("https://example.org/research#section"),
                         "https://example.org/research")
        self.assertIsNone(_safe_source_url("http://example.org"))
        self.assertIsNone(_safe_source_url("https://user:pass@example.org"))
        self.assertIsNone(_safe_source_url("https://localhost/private"))
        self.assertIsNone(_safe_source_url("https://127.0.0.1/private"))
        self.assertIsNone(_safe_source_url("https://2130706433/private"))
        self.assertIsNone(_safe_source_url("https://0x7f000001/private"))
        self.assertIsNone(_safe_source_url("https://example.org:8443/private"))

    def test_crossref_metadata_parser_preserves_title_doi_and_date(self):
        item = {
            "title": ["A Research Study"], "URL": "https://doi.org/10.1234/example",
            "publisher": "Example Press", "published": {"date-parts": [[2024, 5, 2]]}
        }
        candidate = _crossref_candidate(item)
        self.assertEqual(candidate["title"], "A Research Study")
        self.assertEqual(candidate["url"], "https://doi.org/10.1234/example")
        self.assertEqual(candidate["published_at"].year, 2024)
        self.assertEqual(candidate["provider"], "Crossref")

    def test_openalex_metadata_parser_requires_public_doi_url(self):
        candidate = _openalex_candidate({
            "title": "Open research", "doi": "https://doi.org/10.5555/example",
            "publication_year": 2022
        })
        self.assertEqual(candidate["source_type"], "academic")
        self.assertEqual(candidate["published_at"].year, 2022)
        self.assertIsNone(_openalex_candidate({"title": "No DOI", "id": "https://openalex.org/W123"}))

    def test_grants_posting_date_parser_does_not_confuse_open_date_with_posted_date(self):
        parsed = _parse_grants_posted_date("2027-01-02-00-00-00")
        self.assertEqual((parsed.year, parsed.month, parsed.day), (2027, 1, 2))
        self.assertIsNone(_parse_grants_posted_date("01/02/2027"))
        self.assertIsNone(_parse_grants_posted_date(""))

    def test_report_builder_never_promotes_claims_to_verified_facts(self):
        assignment = {"objective": "Assess a funding program", "scope": "Gary, Indiana"}
        sources = [{
            "id": "source-1", "title": "Program page", "publisher": "Funder",
            "url": "https://example.org/program", "source_type": "official",
            "published_at": None, "accessed_at": None,
            "retrieval_status": "owner_supplied_unverified",
            "verification_notes": "Not independently checked.",
            "content_excerpt": "Owner supplied excerpt"
        }]
        findings = [{
            "statement": "The program may fund shelter services.",
            "classification": "fact_claim", "confidence": "low",
            "rationale": "Needs official eligibility confirmation.", "source_ids": ["source-1"]
        }]
        report, checks = _compose_report(assignment, sources, findings)
        self.assertEqual(report["quality_assessment"]["verified_facts"], 0)
        self.assertFalse(checks["ready_for_decision"])
        self.assertIn("unverified", report["conflicts_and_unknowns"][1].lower())


if __name__ == "__main__":
    unittest.main()
