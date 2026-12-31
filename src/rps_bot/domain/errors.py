"""Domain errors."""

from __future__ import annotations


class DomainError(Exception):
    """Base error for rejected game operations."""


class PermissionDenied(DomainError):
    """The actor is not allowed to perform the operation."""


class CapacityExceeded(DomainError):
    """The lobby has no free player slots."""


class StaleAction(DomainError):
    """The action belongs to an old round, expired deadline, or expired game."""
