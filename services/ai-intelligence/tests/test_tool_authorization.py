from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from ai_intelligence.tool_authorization import RunScopedToolAuthorizer, RunToolGrant
from ai_intelligence.tool_registry import (
    ActorContext,
    ToolContext,
    ToolRegistry,
    WorldKind,
)

ROOT = Path(__file__).resolve().parents[3]
RUN_ID = "19e92f64-81ee-4e2e-b68f-91689ed21045"


def _context(
    *,
    run_id: str = RUN_ID,
    subject: str = "operator:asrin",
    tools: frozenset[str] | None = None,
) -> ToolContext:
    return ToolContext(
        world_id="world-primary-001",
        world_kind=WorldKind.PRIMARY,
        task_type="ROOT_CAUSE_ANALYSIS",
        allowed_tool_ids=tools or frozenset({"core.order.read"}),
        actor_context=ActorContext(
            initiated_by="service:cap-ai-intelligence",
            service_identity="cap-ai-intelligence",
            delegated_actor=subject,
            correlation_id="corr-001",
            agent_run_id=run_id,
        ),
    )


def test_run_scoped_authorizer_requires_exact_live_grant() -> None:
    registry = ToolRegistry.load(ROOT, authorizer=lambda _definition, _context: True)
    context = _context()
    grant = RunToolGrant(
        grant_id="grant-001",
        policy_version="rca-tools-v1",
        agent_run_id=RUN_ID,
        task_type="ROOT_CAUSE_ANALYSIS",
        world_id="world-primary-001",
        actor_subject="operator:asrin",
        allowed_tool_ids=frozenset({"core.order.read"}),
        expires_at=datetime.now(UTC) + timedelta(minutes=2),
    )
    authorizer = RunScopedToolAuthorizer(lambda _context: grant)
    assert authorizer(registry.definitions["core.order.read"], context)
    assert not authorizer(registry.definitions["ai.recovery.propose"], context)


def test_run_scoped_authorizer_denies_foreign_run_actor_or_widened_allowlist() -> None:
    registry = ToolRegistry.load(ROOT, authorizer=lambda _definition, _context: True)
    grant = RunToolGrant(
        grant_id="grant-001",
        policy_version="rca-tools-v1",
        agent_run_id=RUN_ID,
        task_type="ROOT_CAUSE_ANALYSIS",
        world_id="world-primary-001",
        actor_subject="operator:asrin",
        allowed_tool_ids=frozenset({"core.order.read"}),
        expires_at=datetime.now(UTC) + timedelta(minutes=2),
    )
    authorizer = RunScopedToolAuthorizer(lambda _context: grant)
    definition = registry.definitions["core.order.read"]
    assert not authorizer(
        definition, _context(run_id="419e92f6-81ee-4e2e-b68f-91689ed21045")
    )
    assert not authorizer(definition, _context(subject="operator:other"))
    assert not authorizer(
        definition,
        _context(tools=frozenset({"core.order.read", "twin.scheduling_snapshot.read"})),
    )


def test_run_scoped_authorizer_denies_expired_and_unavailable_policy() -> None:
    registry = ToolRegistry.load(ROOT, authorizer=lambda _definition, _context: True)
    context = _context()
    definition = registry.definitions["core.order.read"]
    expired = RunToolGrant(
        grant_id="grant-expired",
        policy_version="rca-tools-v1",
        agent_run_id=RUN_ID,
        task_type="ROOT_CAUSE_ANALYSIS",
        world_id="world-primary-001",
        actor_subject="operator:asrin",
        allowed_tool_ids=frozenset({"core.order.read"}),
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    assert not RunScopedToolAuthorizer(lambda _context: expired)(definition, context)
    assert not RunScopedToolAuthorizer(lambda _context: None)(definition, context)
    no_actor = ToolContext(
        world_id=context.world_id,
        world_kind=context.world_kind,
        task_type=context.task_type,
        allowed_tool_ids=context.allowed_tool_ids,
    )
    assert not RunScopedToolAuthorizer(lambda _context: expired)(definition, no_actor)
