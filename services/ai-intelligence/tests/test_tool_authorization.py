from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ai_intelligence.tool_authorization import (
    RequestScopedRunGrantBroker,
    RunScopedToolAuthorizer,
    RunToolGrant,
)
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


def test_request_scoped_broker_resolves_only_during_exact_bound_run() -> None:
    registry = ToolRegistry.load(ROOT, authorizer=lambda _definition, _context: True)
    context = _context()
    broker = RequestScopedRunGrantBroker()
    grant = broker.issue(
        policy_version="rca-tools-v2",
        context=context,
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )
    authorizer = RunScopedToolAuthorizer(broker.resolve)
    definition = registry.definitions["core.order.read"]

    assert broker.resolve(context) is None
    with broker.bind(grant):
        assert broker.resolve(context) == grant
        assert authorizer(definition, context)
        assert not authorizer(
            definition,
            _context(run_id="419e92f6-81ee-4e2e-b68f-91689ed21045"),
        )
    assert broker.resolve(context) is None


def test_request_scoped_broker_rejects_unverified_context_and_nested_duplicate() -> (
    None
):
    broker = RequestScopedRunGrantBroker()
    context = _context()
    grant = broker.issue(
        policy_version="rca-tools-v2",
        context=context,
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )
    no_actor = ToolContext(
        world_id=context.world_id,
        world_kind=context.world_kind,
        task_type=context.task_type,
        allowed_tool_ids=context.allowed_tool_ids,
    )
    try:
        broker.issue(
            policy_version="rca-tools-v2",
            context=no_actor,
            expires_at=datetime.now(UTC) + timedelta(minutes=1),
        )
    except ValueError as error:
        assert str(error) == "verified AI service actor context is required"
    else:
        raise AssertionError("unverified context unexpectedly issued a grant")

    with broker.bind(grant):
        try:
            with broker.bind(grant):
                raise AssertionError("duplicate run grant unexpectedly bound")
        except ValueError as error:
            assert str(error) == "run grant is already bound in this request context"


def test_request_scoped_broker_isolates_concurrent_async_invocations() -> None:
    broker = RequestScopedRunGrantBroker()
    context_a = _context()
    context_b = _context(run_id="419e92f6-81ee-4e2e-b68f-91689ed21045")
    grants = tuple(
        broker.issue(
            policy_version="rca-tools-v2",
            context=context,
            expires_at=datetime.now(UTC) + timedelta(minutes=1),
        )
        for context in (context_a, context_b)
    )
    rendezvous = asyncio.Event()
    arrivals = 0

    async def invoke(context: ToolContext, grant: RunToolGrant) -> RunToolGrant:
        nonlocal arrivals
        with broker.bind(grant):
            arrivals += 1
            if arrivals == 2:
                rendezvous.set()
            await rendezvous.wait()
            resolved = broker.resolve(context)
            assert resolved == grant
            return resolved

    async def run_both() -> tuple[RunToolGrant, RunToolGrant]:
        return await asyncio.gather(
            invoke(context_a, grants[0]), invoke(context_b, grants[1])
        )

    resolved_a, resolved_b = asyncio.run(run_both())
    assert resolved_a.agent_run_id == context_a.actor_context.agent_run_id
    assert resolved_b.agent_run_id == context_b.actor_context.agent_run_id
