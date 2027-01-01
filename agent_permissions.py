"""Deny-by-default permission policy for FFEDOGE automation agents.

This module is deliberately independent of Flask and database state so the
permission matrix can be tested before any agent execution endpoint is enabled.
It does not issue credentials or grant an agent access by itself.
"""
from __future__ import annotations

ROLE_CAPABILITIES = {
    "owner": frozenset({
        "memory.read", "memory.write", "memory.archive",
        "tasks.read", "tasks.write", "tasks.execute", "files.read", "files.write",
        "code.read", "code.write", "code.test", "deploy.request",
        "deploy.execute", "agents.read", "agents.manage",
        "permissions.manage", "audit.read", "recovery.restore",
    }),
    "maintainer": frozenset({
        "memory.read", "memory.write", "tasks.read", "tasks.write", "tasks.execute",
        "files.read", "files.write", "code.read", "code.write",
        "code.test", "code.submit", "deploy.request", "audit.read",
    }),
    "builder": frozenset({
        "memory.read", "memory.write", "tasks.read", "tasks.write", "tasks.execute",
        "files.read", "files.write", "code.read", "code.write",
        "code.test", "code.submit", "audit.read",
    }),
    "researcher": frozenset({
        "memory.read", "tasks.read", "files.read", "code.read", "audit.read",
    }),
    "operator": frozenset({
        "memory.read", "tasks.read", "tasks.write", "tasks.execute", "files.read", "audit.read",
    }),
    "auditor": frozenset({
        "memory.read", "tasks.read", "files.read", "code.read", "audit.read",
    }),
}

NEVER_AGENT_CAPABILITIES = frozenset({
    "secrets.read", "secrets.export", "secrets.rotate",
    "permissions.manage", "agents.manage", "deploy.execute",
    "recovery.restore",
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
