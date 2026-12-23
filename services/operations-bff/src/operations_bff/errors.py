"""Typed request failures that map one-to-one onto the v1 contract envelopes."""

from __future__ import annotations

from typing import Any


class BffError(Exception):
    """Failure with a fixed HTTP status and ErrorEnvelope category."""

    status: int
    category: str
    error_code: str
    retryable = False

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details

    def envelope(self, correlation_id: str) -> dict[str, Any]:
        body: dict[str, Any] = {
            "error_code": self.error_code,
            "category": self.category,
            "message": self.message,
            "retryable": self.retryable,
            "correlation_id": correlation_id,
        }
        if self.details:
            body["details"] = self.details
        return body


class Unauthorized(BffError):
    """Missing, unknown, expired or invalidated session: 401, never data."""

    status = 401
    category = "UNAUTHORIZED"
    error_code = "SESSION_REQUIRED"


class Forbidden(BffError):
    """Authenticated request refused, e.g. a bad CSRF token: 403."""

    status = 403
    category = "FORBIDDEN"
    error_code = "CSRF_REJECTED"


class PermissionDenied(BffError):
    """Authenticated actor has no read permission for the requested operation."""

    status = 403
    category = "FORBIDDEN"
    error_code = "ACTOR_NOT_AUTHORIZED"


class BadRequest(BffError):
    """Request breaks the contract: 400."""

    status = 400
    category = "VALIDATION_ERROR"
    error_code = "INVALID_REQUEST"


class Conflict(BffError):
    """The exact approval request or decision binding changed or was replayed."""

    status = 409
    category = "CONFLICT"
    error_code = "APPROVAL_BINDING_CONFLICT"


class NotFound(BffError):
    """Participant-invisible approval request, deliberately not distinguishable."""

    status = 404
    category = "NOT_FOUND"
    error_code = "APPROVAL_NOT_FOUND"


class AgentRunNotFound(BffError):
    """Persisted run is absent or outside the caller's exact context."""

    status = 404
    category = "NOT_FOUND"
    error_code = "RESOURCE_NOT_FOUND"


class AgentRunInProgress(BffError):
    """Persisted run exists but has no readable terminal result yet."""

    status = 409
    category = "CONFLICT"
    error_code = "RESOURCE_IN_PROGRESS"


class AuthorityRejected(BadRequest):
    """Browser-supplied actor, role or identity authority: 400."""

    error_code = "BROWSER_AUTHORITY_REJECTED"


class LoginRejected(Unauthorized):
    """Login transaction or provider result refused: 401, no session created."""

    error_code = "LOGIN_REJECTED"


class Unavailable(BffError):
    """A required dependency such as the identity provider is down: 503."""

    status = 503
    category = "DEPENDENCY_UNAVAILABLE"
    error_code = "DEPENDENCY_UNAVAILABLE"
    retryable = True
