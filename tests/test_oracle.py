import unittest
from datetime import datetime, timezone

from oracle.evidence import EvidenceValidationError, validate_finding_evidence, validate_source_url
from oracle.models import (
    AssignmentStatus, FindingClass, ResearchAssignment, ResearchFinding,
    ResearchSource, SourceKind, SourceStatus,
)
from oracle.workflow import InvalidTransition, transition_assignment


class OracleModelTests(unittest.TestCase):
    def assignment(self):
        return ResearchAssignment(
            workspace_id="workspace-a",
            requested_by="owner-1",
            objective="Research a funding opportunity",
            total_tasks=3,
        )

    def test_assignment_requires_workspace_identity_and_objective(self):
        with self.assertRaises(ValueError):
            ResearchAssignment(workspace_id="", requested_by="owner", objective="Research")
        with self.assertRaises(ValueError):
            ResearchAssignment(workspace_id="w", requested_by="owner", objective="")

    def test_valid_lifecycle_and_checkpoint_resume(self):
        item = self.assignment()
        item = transition_assignment(item, AssignmentStatus.PLANNING, checkpoint={"plan": ["a", "b"]})
        item = transition_assignment(item, AssignmentStatus.ACQUIRING, current_stage="source_acquisition")
        item = transition_assignment(item, AssignmentStatus.PAUSED, checkpoint={"next_source": 4})
        item = transition_assignment(item, AssignmentStatus.ACQUIRING)
        self.assertEqual(item.status, AssignmentStatus.ACQUIRING)
        self.assertEqual(item.checkpoint["next_source"], 4)

    def test_invalid_transition_is_rejected(self):
        with self.assertRaises(InvalidTransition):
            transition_assignment(self.assignment(), AssignmentStatus.COMPLETED)

    def test_task_counts_are_bounded(self):
        with self.assertRaises(InvalidTransition):
            transition_assignment(
                self.assignment(), AssignmentStatus.PLANNING,
                completed_tasks=4, total_tasks=3,
            )

    def test_verified_fact_requires_source(self):
        with self.assertRaises(ValueError):
            ResearchFinding(
                assignment_id="a", workspace_id="w", statement="Claim",
                classification=FindingClass.VERIFIED_FACT,
            )

    def test_evidence_must_match_workspace_and_assignment(self):
        source = ResearchSource(
            assignment_id="a", workspace_id="workspace-b",
            url="https://example.org/report", title="Official report",
            kind=SourceKind.PRIMARY, status=SourceStatus.RETRIEVED,
            accessed_at=datetime.now(timezone.utc),
        )
        finding = ResearchFinding(
            assignment_id="a", workspace_id="workspace-a", statement="A claim",
            classification=FindingClass.VERIFIED_FACT, source_ids=(source.source_id,),
        )
        with self.assertRaises(EvidenceValidationError):
            validate_finding_evidence(finding, [source])

    def test_high_confidence_needs_two_retrieved_sources(self):
        source = ResearchSource(
            assignment_id="a", workspace_id="w", url="https://example.org/a",
            title="Source A", kind=SourceKind.PRIMARY, status=SourceStatus.RETRIEVED,
            accessed_at=datetime.now(timezone.utc),
        )
        finding = ResearchFinding(
            assignment_id="a", workspace_id="w", statement="Claim",
            classification=FindingClass.VERIFIED_FACT,
            source_ids=(source.source_id,), confidence="high",
        )
        with self.assertRaises(EvidenceValidationError):
            validate_finding_evidence(finding, [source])

    def test_discovered_source_is_not_treated_as_verified_evidence(self):
        source = ResearchSource(
            assignment_id="a", workspace_id="w", url="https://example.org/a",
            title="Discovered only", kind=SourceKind.SECONDARY,
        )
        finding = ResearchFinding(
            assignment_id="a", workspace_id="w", statement="Claim",
            classification=FindingClass.VERIFIED_FACT,
            source_ids=(source.source_id,),
        )
        with self.assertRaises(EvidenceValidationError):
            validate_finding_evidence(finding, [source])

    def test_source_urls_reject_non_http_and_embedded_credentials(self):
        for url in ("javascript:alert(1)", "file:///etc/passwd", "https://user:pass@example.org"):
            with self.subTest(url=url), self.assertRaises(EvidenceValidationError):
                validate_source_url(url)

    def test_valid_source_url_is_accepted(self):
        validate_source_url("https://www.example.org/research?q=grant")


if __name__ == "__main__":
    unittest.main()
