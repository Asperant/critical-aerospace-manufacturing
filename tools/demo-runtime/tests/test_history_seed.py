from __future__ import annotations

from typing import TypeVar, cast

import pytest
from cap_demo_runtime.history_seed import (
    HISTORY_COMPONENT_IDS,
    HISTORY_FAMILY_ID,
    HISTORY_LOT_ID,
    HISTORY_ORDER_ID,
    HISTORY_ROUTE_ID,
    HISTORY_SEED_ENV,
    HistoryIdentityConflict,
    ensure_history_identity_seed,
    ensure_history_identity_seed_if_enabled,
    history_identity_entities,
    synthetic_history_seed_enabled,
)
from manufacturing_core.domain import Entity

EntityModel = TypeVar("EntityModel", bound=Entity)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0", False), ("1", True)],
)
def test_history_seed_flag_values(value: str, expected: bool) -> None:
    assert synthetic_history_seed_enabled(value) is expected


def test_history_seed_defaults_off_when_environment_is_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(HISTORY_SEED_ENV, raising=False)

    assert not synthetic_history_seed_enabled()


def test_history_seed_reads_explicit_compose_environment_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(HISTORY_SEED_ENV, "1")

    assert synthetic_history_seed_enabled()


def test_disabled_history_seed_does_not_insert_into_general_demo_core() -> None:
    repository = Repository()

    assert not ensure_history_identity_seed_if_enabled(repository, "0")
    assert repository.inserts == 0


def test_enabled_history_seed_inserts_only_for_explicit_history_scenario() -> None:
    repository = Repository()

    assert ensure_history_identity_seed_if_enabled(repository, "1")
    assert repository.inserts == 7


@pytest.mark.parametrize("value", ["", "true", "yes", "2"])
def test_history_seed_rejects_ambiguous_configuration(value: str) -> None:
    with pytest.raises(ValueError, match="must be exactly 0 or 1"):
        synthetic_history_seed_enabled(value)


class Repository:
    def __init__(self) -> None:
        self.entities: dict[tuple[type[Entity], str], Entity] = {}
        self.inserts = 0

    def get(self, model: type[EntityModel], identity: str) -> EntityModel | None:
        return cast(EntityModel | None, self.entities.get((model, identity)))

    def insert(self, entity: Entity) -> None:
        self.entities[(type(entity), entity.id)] = entity
        self.inserts += 1


def test_history_seed_inserts_a_complete_canonical_closure_once() -> None:
    repository = Repository()

    ensure_history_identity_seed(repository)
    first_insert_count = repository.inserts
    ensure_history_identity_seed(repository)

    assert repository.inserts == first_insert_count == 7
    entities = history_identity_entities()
    assert any(item.id == HISTORY_FAMILY_ID for item in entities)
    assert any(item.id == HISTORY_ORDER_ID for item in entities)
    assert any(item.id == HISTORY_ROUTE_ID for item in entities)
    assert any(item.id == HISTORY_LOT_ID for item in entities)
    assert {item.id for item in entities if item.id in HISTORY_COMPONENT_IDS} == set(
        HISTORY_COMPONENT_IDS
    )


def test_history_seed_fails_closed_without_rewriting_conflicting_core_identity() -> (
    None
):
    repository = Repository()
    repository.insert(
        history_identity_entities()[0].model_copy(update={"revision": "other-r1"})
    )

    with pytest.raises(
        HistoryIdentityConflict, match="synthetic Core identity conflicts"
    ):
        ensure_history_identity_seed(repository)

    assert (
        repository.entities[
            (type(history_identity_entities()[0]), HISTORY_FAMILY_ID)
        ].revision
        == "other-r1"
    )
