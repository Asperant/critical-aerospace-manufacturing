"""Run-bound trusted authorization for the fixed AI tool catalog."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from .tool_registry import ToolAuthority, ToolContext, ToolDefinition

AI_SERVICE_IDENTITY = "cap-ai-intelligence"
GrantResolver = Callable[[ToolContext], "RunToolGrant | None"]


@dataclass(frozen=True, slots=True)
class RunToolGrant:
    """Server-derived policy decision bound to one exact AgentRun and actor."""

    grant_id: str
    policy_version: str
    agent_run_id: str
    task_type: str
    world_id: str
    actor_subject: str
    allowed_tool_ids: frozenset[str]
    expires_at: datetime

    def __post_init__(self) -> None:
        for name in (
            "grant_id",
            "policy_version",
            "agent_run_id",
            "task_type",
            "world_id",
            "actor_subject",
        ):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be non-empty")
        if not self.allowed_tool_ids or any(
            not item.strip() for item in self.allowed_tool_ids
        ):
            raise ValueError("run grant requires exact non-empty tool IDs")
        if self.expires_at.tzinfo is None or self.expires_at.utcoffset() is None:
            raise ValueError("grant expiry must be timezone-aware")


class RunScopedToolAuthorizer:
    """Authorize each dispatch against the trusted grant for its exact run.

    The resolver is an application-owned policy store. It must return a grant
    derived from verified ActorContext and canonical AgentPolicy state; request
    or model fields are never treated as grants.
    """

    def __init__(self, resolve_grant: GrantResolver) -> None:
        self._resolve_grant = resolve_grant

    def __call__(self, definition: ToolDefinition, context: ToolContext) -> bool:
        actor = context.actor_context
        if actor is None or actor.service_identity != AI_SERVICE_IDENTITY:
            return False
        try:
            grant = self._resolve_grant(context)
        except Exception:
            return False
        if grant is None:
            return False
        actor_subject = actor.delegated_actor or actor.initiated_by
        return (
            grant.expires_at > datetime.now(grant.expires_at.tzinfo)
            and grant.agent_run_id == actor.agent_run_id
            and grant.task_type == context.task_type
            and grant.world_id == context.world_id
            and grant.actor_subject == actor_subject
            and grant.allowed_tool_ids == context.allowed_tool_ids
            and definition.tool_id in grant.allowed_tool_ids
            and definition.authority
            in {ToolAuthority.READ, ToolAuthority.SIMULATE, ToolAuthority.PROPOSE}
        )
