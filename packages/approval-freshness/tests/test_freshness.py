from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Lock
from uuid import uuid4

import pytest
from cap_approval_freshness import (
    ApprovalFreshnessPolicy,
    ApprovalFreshnessRequest,
    ApprovalFreshnessStatus,
    ApprovalRiskClass,
    FreshnessFailureCode,
    new_approval_nonce,
    verify_for_execution,
)

NOW = datetime(2026, 12, 7, 20, 0, tzinfo=UTC)
TEST_POLICY = ApprovalFreshnessPolicy(
    # Test-only values. Production values must come from the approved risk policy.
    max_validity_by_risk={risk: timedelta(minutes=5) for risk in ApprovalRiskClass}
)


class MemoryReplayStore:
    """Atomic test double; it does not satisfy the production durability obligation."""

    def __init__(self) -> None:
        self._seen: set[str] = set()
        self._lock = Lock()

    def consume_once(
        self, *, nonce_sha256: str, approval_id: str, consumed_at: datetime
    ) -> bool:
        del approval_id, consumed_at
        with self._lock:
            if nonce_sha256 in self._seen:
                return False
            self._seen.add(nonce_sha256)
            return True


class UnavailableReplayStore:
    def consume_once(
        self, *, nonce_sha256: str, approval_id: str, consumed_at: datetime
    ) -> bool:
        del nonce_sha256, approval_id, consumed_at
        raise OSError("storage detail must not escape")


def request(*, nonce: str | None = None, expires_at: datetime | None = None):
    return ApprovalFreshnessRequest(
        approval_id=str(uuid4()),
        nonce=nonce or new_approval_nonce(),
        risk_class=ApprovalRiskClass.L3,
        issued_at=NOW - timedelta(minutes=1),
        expires_at=expires_at or NOW + timedelta(minutes=1),
        binding={"binding_ref": "opaque-test-binding"},
    )


def check(
    item: ApprovalFreshnessRequest,
    store: MemoryReplayStore | UnavailableReplayStore,
    *,
    current_binding: object | None = None,
    binding_is_current=lambda _approved, _current: True,
    now: datetime = NOW,
):
    return verify_for_execution(
        item,
        policy=TEST_POLICY,
        now=now,
        current_binding=item.binding if current_binding is None else current_binding,
        binding_is_current=binding_is_current,
        replay_store=store,
    )


def test_valid_context_is_reserved_once_and_raw_nonce_is_not_returned() -> None:
    item = request()
    store = MemoryReplayStore()

    result = check(item, store)
    replay = check(item, store)

    assert result.status is ApprovalFreshnessStatus.FRESH_AND_UNREPLAYED
    assert result.failure_code is None
    assert result.nonce_sha256 != item.nonce
    assert item.nonce not in repr(item)
    assert replay.failure_code is FreshnessFailureCode.REPLAYED_NONCE


@pytest.mark.parametrize(
    ("issued_at", "expires_at", "now", "expected"),
    [
        (
            NOW - timedelta(minutes=2),
            NOW,
            NOW,
            FreshnessFailureCode.EXPIRED,
        ),
        (
            NOW + timedelta(seconds=1),
            NOW + timedelta(minutes=2),
            NOW,
            FreshnessFailureCode.ISSUED_IN_FUTURE,
        ),
        (
            NOW - timedelta(minutes=1),
            NOW - timedelta(minutes=1),
            NOW,
            FreshnessFailureCode.INVALID_EXPIRY,
        ),
        (
            NOW - timedelta(minutes=10),
            NOW + timedelta(minutes=1),
            NOW,
            FreshnessFailureCode.EXCEEDS_POLICY,
        ),
    ],
)
def test_invalid_time_windows_fail_closed(
    issued_at: datetime,
    expires_at: datetime,
    now: datetime,
    expected: FreshnessFailureCode,
) -> None:
    item = ApprovalFreshnessRequest(
        approval_id=str(uuid4()),
        nonce=new_approval_nonce(),
        risk_class=ApprovalRiskClass.L3,
        issued_at=issued_at,
        expires_at=expires_at,
        binding=object(),
    )

    result = check(item, MemoryReplayStore(), now=now)

    assert result.status is ApprovalFreshnessStatus.REJECTED
    assert result.failure_code is expected


def test_stale_or_unverifiable_binding_rejects_before_nonce_consumption() -> None:
    item = request()
    store = MemoryReplayStore()

    stale = check(item, store, binding_is_current=lambda _approved, _current: False)
    current = check(item, store)
    unavailable = check(
        request(), store, binding_is_current=lambda _approved, _current: 1 / 0
    )

    assert stale.failure_code is FreshnessFailureCode.STALE_BINDING
    assert current.status is ApprovalFreshnessStatus.FRESH_AND_UNREPLAYED
    assert unavailable.failure_code is FreshnessFailureCode.BINDING_UNVERIFIABLE


def test_replay_store_failure_rejects_without_leaking_storage_error() -> None:
    item = request()

    result = check(item, UnavailableReplayStore())

    assert result.failure_code is FreshnessFailureCode.REPLAY_STORE_UNAVAILABLE
    assert "storage detail" not in repr(result)


def test_policy_must_explicitly_cover_all_risk_classes() -> None:
    with pytest.raises(ValueError, match="every risk class"):
        ApprovalFreshnessPolicy({ApprovalRiskClass.L0: timedelta(minutes=1)})


def test_policy_copies_and_freezes_the_callers_mapping() -> None:
    values = {risk: timedelta(minutes=5) for risk in ApprovalRiskClass}
    policy = ApprovalFreshnessPolicy(values)
    values[ApprovalRiskClass.L3] = timedelta(minutes=30)

    assert policy.max_validity_by_risk[ApprovalRiskClass.L3] == timedelta(minutes=5)
    with pytest.raises(TypeError):
        policy.max_validity_by_risk[ApprovalRiskClass.L3] = timedelta(minutes=30)  # type: ignore[index]


def test_nonce_is_generated_as_a_256_bit_url_safe_token() -> None:
    first = new_approval_nonce()
    second = new_approval_nonce()

    assert len(first) == 43
    assert first != second


def test_concurrent_replay_reservation_allows_exactly_one_attempt() -> None:
    item = request()
    store = MemoryReplayStore()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: check(item, store), range(8)))

    assert (
        sum(
            result.status is ApprovalFreshnessStatus.FRESH_AND_UNREPLAYED
            for result in results
        )
        == 1
    )
    assert (
        sum(
            result.failure_code is FreshnessFailureCode.REPLAYED_NONCE
            for result in results
        )
        == 7
    )
