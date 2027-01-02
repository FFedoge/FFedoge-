"""Validated assignment transitions for resumable ORACLE research."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

from .models import AssignmentStatus, ResearchAssignment


class InvalidTransition(ValueError):
    """Raised when an assignment transition is not permitted."""


_ALLOWED = {
    AssignmentStatus.QUEUED: {AssignmentStatus.PLANNING, AssignmentStatus.CANCELLED},
    AssignmentStatus.PLANNING: {AssignmentStatus.ACQUIRING, AssignmentStatus.PAUSED, AssignmentStatus.FAILED, AssignmentStatus.CANCELLED},
    AssignmentStatus.ACQUIRING: {AssignmentStatus.VERIFYING, AssignmentStatus.PAUSED, AssignmentStatus.FAILED, AssignmentStatus.CANCELLED},
    AssignmentStatus.VERIFYING: {AssignmentStatus.ANALYZING, AssignmentStatus.PAUSED, AssignmentStatus.FAILED, AssignmentStatus.CANCELLED},
    AssignmentStatus.ANALYZING: {AssignmentStatus.REPORTING, AssignmentStatus.PAUSED, AssignmentStatus.FAILED, AssignmentStatus.CANCELLED},
    AssignmentStatus.REPORTING: {AssignmentStatus.COMPLETED, AssignmentStatus.PAUSED, AssignmentStatus.FAILED, AssignmentStatus.CANCELLED},
    AssignmentStatus.PAUSED: {
        AssignmentStatus.PLANNING, AssignmentStatus.ACQUIRING,
        AssignmentStatus.VERIFYING, AssignmentStatus.ANALYZING,
        AssignmentStatus.REPORTING, AssignmentStatus.CANCELLED,
    },
    AssignmentStatus.FAILED: {AssignmentStatus.QUEUED, AssignmentStatus.CANCELLED},
    AssignmentStatus.COMPLETED: set(),
    AssignmentStatus.CANCELLED: set(),
}


def transition_assignment(
    assignment: ResearchAssignment,
    target: AssignmentStatus,
    *,
    checkpoint: dict | None = None,
    current_stage: str | None = None,
    completed_tasks: int | None = None,
    total_tasks: int | None = None,
) -> ResearchAssignment:
    """Return a new assignment state; callers must persist it atomically."""
    if not isinstance(target, AssignmentStatus):
        raise InvalidTransition("target must be an AssignmentStatus")
    if target not in _ALLOWED[assignment.status]:
        raise InvalidTransition(
            f"transition {assignment.status.value} -> {target.value} is not allowed"
        )
    done = assignment.completed_tasks if completed_tasks is None else completed_tasks
    total = assignment.total_tasks if total_tasks is None else total_tasks
    if not isinstance(done, int) or isinstance(done, bool) or done < 0:
        raise InvalidTransition("completed_tasks must be a non-negative integer")
    if not isinstance(total, int) or isinstance(total, bool) or total < 0 or done > total:
        raise InvalidTransition("total_tasks must be non-negative and >= completed_tasks")
    saved_checkpoint = assignment.checkpoint if checkpoint is None else checkpoint
    if not isinstance(saved_checkpoint, dict):
        raise InvalidTransition("checkpoint must be an object")
    stage = current_stage or assignment.current_stage
    if not isinstance(stage, str) or not stage.strip() or len(stage) > 100:
        raise InvalidTransition("current_stage must be 1-100 characters")
    return replace(
        assignment,
        status=target,
        current_stage=stage,
        checkpoint=saved_checkpoint,
        completed_tasks=done,
        total_tasks=total,
        updated_at=datetime.now(timezone.utc),
    )
