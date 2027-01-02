"""Deterministic evidence checks; no model call is needed."""
from __future__ import annotations

from urllib.parse import urlsplit

from .models import FindingClass, ResearchFinding, ResearchSource, SourceStatus


class EvidenceValidationError(ValueError):
    pass


def validate_source_url(url: str) -> None:
    if not isinstance(url, str) or len(url) > 2048:
        raise EvidenceValidationError("source URL must be a string under 2,048 characters")
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise EvidenceValidationError("source URL must be an absolute HTTP or HTTPS URL")
    if parsed.username or parsed.password:
        raise EvidenceValidationError("source URLs must not contain embedded credentials")


def validate_finding_evidence(
    finding: ResearchFinding,
    sources: list[ResearchSource] | tuple[ResearchSource, ...],
) -> None:
    """Ensure every linked source belongs to the same assignment and workspace."""
    by_id = {source.source_id: source for source in sources}
    missing = [source_id for source_id in finding.source_ids if source_id not in by_id]
    if missing:
        raise EvidenceValidationError("finding references unknown source IDs")
    for source_id in finding.source_ids:
        source = by_id[source_id]
        if source.assignment_id != finding.assignment_id or source.workspace_id != finding.workspace_id:
            raise EvidenceValidationError("finding/source assignment or workspace mismatch")
        validate_source_url(source.url)
    if finding.classification == FindingClass.VERIFIED_FACT:
        if not finding.source_ids:
            raise EvidenceValidationError("verified findings require linked evidence")
        retrieved = [
            by_id[source_id] for source_id in finding.source_ids
            if by_id[source_id].status == SourceStatus.RETRIEVED
        ]
        if not retrieved:
            raise EvidenceValidationError("verified findings require at least one retrieved source")
        if finding.confidence == "high" and len(retrieved) < 2:
            raise EvidenceValidationError("high-confidence findings require two retrieved sources")
