"""Typed, dependency-free ORACLE research records."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AssignmentStatus(str, Enum):
    QUEUED = "queued"
    PLANNING = "planning"
    ACQUIRING = "acquiring"
    VERIFYING = "verifying"
    ANALYZING = "analyzing"
    REPORTING = "reporting"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SourceKind(str, Enum):
    PRIMARY = "primary"
    SECONDARY = "secondary"
    TERTIARY = "tertiary"
    OWNER_PROVIDED = "owner_provided"
    CONNECTED_SERVICE = "connected_service"


class SourceStatus(str, Enum):
    DISCOVERED = "discovered"
    RETRIEVED = "retrieved"
    INACCESSIBLE = "inaccessible"
    REQUIRES_AUTH = "requires_auth"
    FAILED = "failed"


class FindingClass(str, Enum):
    VERIFIED_FACT = "verified_fact"
    ESTIMATE = "estimate"
    INTERPRETATION = "interpretation"
    ASSUMPTION = "assumption"
    UNVERIFIED_LEAD = "unverified_lead"


@dataclass(frozen=True)
class ResearchAssignment:
    workspace_id: str
    requested_by: str
    objective: str
    scope: str = ""
    assignment_id: str = field(default_factory=lambda: str(uuid4()))
    status: AssignmentStatus = AssignmentStatus.QUEUED
    current_stage: str = "intake"
    idempotency_key: str = ""
    priority: int = 3
    completed_tasks: int = 0
    total_tasks: int = 0
    checkpoint: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        for name in ("workspace_id", "requested_by", "objective", "assignment_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required")
        if len(self.objective) > 8000:
            raise ValueError("objective must be 8,000 characters or fewer")
        if not 1 <= self.priority <= 5:
            raise ValueError("priority must be between 1 and 5")
        if self.completed_tasks < 0 or self.total_tasks < 0:
            raise ValueError("task counts cannot be negative")
        if self.total_tasks and self.completed_tasks > self.total_tasks:
            raise ValueError("completed_tasks cannot exceed total_tasks")


@dataclass(frozen=True)
class ResearchSource:
    assignment_id: str
    workspace_id: str
    url: str
    title: str
    kind: SourceKind
    source_id: str = field(default_factory=lambda: str(uuid4()))
    publisher: str = ""
    published_at: datetime | None = None
    accessed_at: datetime | None = None
    status: SourceStatus = SourceStatus.DISCOVERED
    content_hash: str = ""
    verification_notes: str = ""

    def __post_init__(self) -> None:
        for name in ("assignment_id", "workspace_id", "url", "title", "source_id"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError(f"{name} is required")
        if len(self.url) > 2048:
            raise ValueError("source URL is too long")
        if self.status == SourceStatus.RETRIEVED and self.accessed_at is None:
            raise ValueError("retrieved sources require an accessed_at timestamp")


@dataclass(frozen=True)
class ResearchFinding:
    assignment_id: str
    workspace_id: str
    statement: str
    classification: FindingClass
    finding_id: str = field(default_factory=lambda: str(uuid4()))
    source_ids: tuple[str, ...] = ()
    confidence: str = "low"
    confidence_rationale: str = ""
    impact: str = "normal"
    stale_after: datetime | None = None

    def __post_init__(self) -> None:
        for name in ("assignment_id", "workspace_id", "statement", "finding_id"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError(f"{name} is required")
        if len(self.statement) > 10000:
            raise ValueError("finding statement is too long")
        if self.confidence not in {"low", "moderate", "high"}:
            raise ValueError("confidence must be low, moderate, or high")
        if self.impact not in {"low", "normal", "high", "critical"}:
            raise ValueError("unsupported impact level")
        if self.classification == FindingClass.VERIFIED_FACT and not self.source_ids:
            raise ValueError("verified facts must link at least one source")


@dataclass(frozen=True)
class ResearchReport:
    assignment_id: str
    workspace_id: str
    title: str
    executive_summary: str
    finding_ids: tuple[str, ...] = ()
    source_ids: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    report_id: str = field(default_factory=lambda: str(uuid4()))
    version: int = 1
    quality_checks: dict[str, bool] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        for name in ("assignment_id", "workspace_id", "title", "report_id"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError(f"{name} is required")
        if self.version < 1:
            raise ValueError("report version must be positive")
