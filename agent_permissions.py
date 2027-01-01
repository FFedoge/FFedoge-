"""Deny-by-default permission policy for FFEDOGE automation agents.

Autonomous permissions are intentionally limited to the owner's approved
baseline. Sensitive actions are never agent capabilities; agents may only
submit an approval request for an owner to review.
"""
from __future__ import annotations

ROLE_CAPABILITIES = {
    "owner": frozenset({
        "memory.read", "memory.write", "memory.archive",
        "tasks.read", "tasks.write", "tasks.execute", "files.read", "files.write",
        "code.read", "code.write", "code.test", "deploy.request",
        "deploy.execute", "agents.read", "agents.manage",
        "permissions.manage", "audit.read", "recovery.restore",
        "approval.request",
    }),
    "maintainer": frozenset({
        "memory.read", "memory.write", "tasks.read", "tasks.write", "tasks.execute",
        "code.read", "code.write", "approval.request",
    }),
    "builder": frozenset({
        "memory.read", "memory.write", "tasks.read", "tasks.write", "tasks.execute",
        "code.read", "code.write", "approval.request",
    }),
    "researcher": frozenset({
        "memory.read", "tasks.read", "code.read", "approval.request",
    }),
    "operator": frozenset({
        "memory.read", "tasks.read", "tasks.write", "tasks.execute", "approval.request",
    }),
    "auditor": frozenset({
        "memory.read", "tasks.read", "code.read", "approval.request",
    }),
}

# These actions must be approved by the owner for each individual request.
# Approval requests are records for owner review, not executable grants.
NEVER_AGENT_CAPABILITIES = frozenset({
    "secrets.read", "secrets.export", "secrets.rotate",
    "permissions.manage", "agents.manage", "deploy.request", "deploy.execute",
    "code.submit", "code.test", "files.write.unscoped",
    "recovery.restore", "external.send", "data.delete",
    "security.change", "spend.execute", "private_data.read",
})


def capabilities_for_role(role: str) -> frozenset[str]:
    """Return a role's capabilities; unknown roles receive no capabilities."""
    if not isinstance(role, str):
        return frozenset()
    return ROLE_CAPABILITIES.get(role.strip().lower(), frozenset())


def is_authorized(role: str, capability: str) -> bool:
    """Authorize only explicitly listed capabilities and deny unknown input."""
    if not isinstance(capability, str) or not capability.strip():
        return False
    normalized = capability.strip().lower()
    normalized_role = role.strip().lower() if isinstance(role, str) else ""
    if normalized in NEVER_AGENT_CAPABILITIES and normalized_role != "owner":
        return False
    return normalized in capabilities_for_role(normalized_role)


def validate_requested_capabilities(role: str, requested: object) -> tuple[str, ...]:
    """Return the approved subset; invalid entries are never silently promoted."""
    if not isinstance(requested, (list, tuple, set, frozenset)):
        return ()
    approved = {
        item.strip().lower()
        for item in requested
        if isinstance(item, str) and is_authorized(role, item)
    }
    return tuple(sorted(approved))
