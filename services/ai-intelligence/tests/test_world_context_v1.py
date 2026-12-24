from datetime import UTC, datetime, timedelta

import pytest
from cap_service_auth.actor_context import VerifiedActorContext

from ai_intelligence.tool_registry import WorldKind
from ai_intelligence.world_context_v1 import (
    SimulatorWorldContextError,
    SimulatorWorldContextRequestV1,
    SimulatorWorldKindResolverV1,
    map_simulator_world_context_v1,
    parse_simulator_world_context_v1,
)


def actor() -> VerifiedActorContext:
    now = datetime.now(UTC)
    return VerifiedActorContext(
        subject="operator-1",
        roles=frozenset(),
        audience="cap-ai-intelligence",
        world_id="world-1",
        run_id="run-1",
        branch_id="branch-1",
        correlation_id="corr-1",
        assertion_id="assertion-1",
        authenticated_at=now,
        expires_at=now + timedelta(minutes=1),
    )


def record(world_kind: str, **updates: object) -> dict[str, object]:
    value: dict[str, object] = {
        "world_id": "world-1",
        "world_kind": world_kind,
        "simulation_run_id": "run-1",
        "branch_id": "branch-1",
        "parent_world_id": None,
    }
    value.update(updates)
    return value


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("PRIMARY", WorldKind.PRIMARY),
        ("WHAT_IF", WorldKind.WHAT_IF),
        ("REPLAY", WorldKind.REPLAY),
        ("EVALUATION", WorldKind.EVALUATION),
    ],
)
def test_canonical_top_level_kinds_map_explicitly(kind: str, expected: WorldKind) -> None:
    context = parse_simulator_world_context_v1(record(kind))
    assert map_simulator_world_context_v1(
        context,
        expected_world_id="world-1",
        expected_simulation_run_id="run-1",
        expected_branch_id="branch-1",
    ) is expected


def test_replay_never_maps_to_primary_and_unknown_classification_fails_closed() -> None:
    replay = map_simulator_world_context_v1(
        parse_simulator_world_context_v1(record("REPLAY")),
        expected_world_id="world-1",
        expected_simulation_run_id="run-1",
        expected_branch_id="branch-1",
    )
    assert replay is WorldKind.REPLAY
    with pytest.raises(SimulatorWorldContextError, match="WORLD_KIND_UNSUPPORTED"):
        map_simulator_world_context_v1(
            parse_simulator_world_context_v1(record("SYNTHETIC")),
            expected_world_id="world-1",
            expected_simulation_run_id="run-1",
            expected_branch_id="branch-1",
        )


def test_context_mismatch_and_inconsistent_primary_parent_are_rejected() -> None:
    with pytest.raises(SimulatorWorldContextError, match="BINDING_MISMATCH"):
        map_simulator_world_context_v1(
            parse_simulator_world_context_v1(record("PRIMARY", branch_id="branch-other")),
            expected_world_id="world-1",
            expected_simulation_run_id="run-1",
            expected_branch_id="branch-1",
        )
    with pytest.raises(SimulatorWorldContextError, match="INCONSISTENT_PARENT"):
        map_simulator_world_context_v1(
            parse_simulator_world_context_v1(record("PRIMARY", parent_world_id="parent-1")),
            expected_world_id="world-1",
            expected_simulation_run_id="run-1",
            expected_branch_id="branch-1",
        )


def test_resolver_uses_only_verified_actor_context_and_exact_v1_fields() -> None:
    calls: list[SimulatorWorldContextRequestV1] = []

    def read(request: SimulatorWorldContextRequestV1) -> dict[str, object]:
        calls.append(request)
        return record("REPLAY")

    resolved = SimulatorWorldKindResolverV1(read)(actor())
    assert resolved is WorldKind.REPLAY
    assert calls == [SimulatorWorldContextRequestV1("world-1", "run-1", "branch-1")]
    with pytest.raises(SimulatorWorldContextError, match="SCHEMA_MISMATCH"):
        parse_simulator_world_context_v1({**record("PRIMARY"), "provenance_class": "SYNTHETIC"})


def test_ai_counterfactual_and_synthetic_are_not_top_level_simulator_kinds() -> None:
    for value in ("COUNTERFACTUAL", "SYNTHETIC"):
        with pytest.raises(SimulatorWorldContextError, match="WORLD_KIND_UNSUPPORTED"):
            map_simulator_world_context_v1(
                parse_simulator_world_context_v1(record(value)),
                expected_world_id="world-1",
                expected_simulation_run_id="run-1",
                expected_branch_id="branch-1",
            )
