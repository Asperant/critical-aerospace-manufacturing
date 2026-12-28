"""WP-EVT-004 pure checks: bounded summaries, ReplayRun shape, final delivery."""

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest
from cap_event_consumer.dead_letter import SUMMARY_LIMIT, summarize
from cap_event_consumer.jetstream import JetStreamDelivery
from cap_event_consumer.replay import ReplayRun, event_scope

RUN = ReplayRun(
    "r1", "scope", "shadow", "STREAM", "subject", 1, 3, "W1", "PRIMARY", "op", "why"
)


def test_summary_is_bounded_single_line_and_names_the_failure() -> None:
    assert summarize(RuntimeError("db down\nsecret detail")) == "RuntimeError: db down"
    assert summarize(ValueError()) == "ValueError"
    assert len(summarize(ValueError("x" * 2000))) == SUMMARY_LIMIT
    with pytest.raises(json.JSONDecodeError) as caught:
        json.loads(b"{bad")
    assert summarize(caught.value).startswith("JSONDecodeError: ")


@pytest.mark.parametrize(
    "change",
    [
        {"replay_id": " "},
        {"world_id": ""},
        {"initiator": ""},
        {"purpose": " "},
        {"first_sequence": 0},
        {"first_sequence": 4},
    ],
)
def test_replay_run_requires_every_field_and_an_ordered_range(
    change: dict[str, Any],
) -> None:
    with pytest.raises(ValueError):
        replace(RUN, **change).validate()


def test_event_scope_reads_envelope_or_flat_body() -> None:
    assert event_scope({"envelope": {"world_id": "W", "branch_id": "B"}}) == ("W", "B")
    assert event_scope({"world_id": "W"}) == ("W", None)
    assert event_scope({"envelope": "not-a-mapping"}) == (None, None)


@pytest.mark.parametrize(
    "delivered,limit,final",
    [(1, 3, False), (3, 3, True), (4, 3, True), (5, None, False), (1, 1, True)],
)
def test_final_delivery_follows_the_binding_limit(
    delivered: int, limit: int | None, final: bool
) -> None:
    message = SimpleNamespace(metadata=SimpleNamespace(num_delivered=delivered))
    delivery = JetStreamDelivery(cast(Any, message), 1.0, limit)
    assert delivery.attempt == delivered
    assert delivery.final is final
