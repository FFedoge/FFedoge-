"""ORACLE deep-research domain primitives for FFEDOGE CORE.

Provider, persistence, and web-acquisition adapters are intentionally injected
at integration time; importing this package performs no network or API calls.
"""

from .models import (
    AssignmentStatus,
    FindingClass,
    ResearchAssignment,
    ResearchFinding,
    ResearchSource,
    ResearchReport,
    SourceKind,
    SourceStatus,
)
from .workflow import InvalidTransition, transition_assignment
from .evidence import EvidenceValidationError, validate_finding_evidence

__all__ = [
    "AssignmentStatus", "FindingClass", "ResearchAssignment",
    "ResearchFinding", "ResearchSource", "ResearchReport", "SourceKind",
    "SourceStatus", "InvalidTransition", "transition_assignment",
    "EvidenceValidationError", "validate_finding_evidence",
]
