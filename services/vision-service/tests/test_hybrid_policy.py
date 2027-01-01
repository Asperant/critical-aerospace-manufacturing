import pytest
from vision_service.hybrid import Signal, decide


@pytest.mark.parametrize(
    ("c", "a", "expected"),
    [
        (0.2, 0.1, "NO_ALERT"),
        (0.4, 0.1, "CLASSIFIER_REVIEW"),
        (0.1, 2.0, "UNKNOWN_REVIEW"),
        (0.4, 2.0, "BOTH_REVIEW"),
    ],
)
def test_independent_thresholds(c, a, expected):
    result = decide(
        Signal("image", "a" * 64, c, 0.4), Signal("image", "b" * 64, a, 2.0)
    )
    assert result.reason == expected
    assert (
        result.request_localization == result.needs_review == (expected != "NO_ALERT")
    )


@pytest.mark.parametrize(
    "signal",
    [
        None,
        Signal("image", "a" * 64, 0.1, 0.5),
        Signal("other", "b" * 64, 0.1, 0.5),
        Signal("image", "b" * 64, None, 0.5),
        Signal("image", "b" * 64, float("nan"), 0.5),
        Signal("image", "bad", 0.1, 0.5),
    ],
)
def test_refer_missing_or_misaligned_for_review(signal):
    decision = decide(Signal("image", "a" * 64, 0.2, 0.4), signal)
    assert decision.needs_review and not decision.request_localization
    assert decision.reason == "NOT_EVALUATED_REVIEW"
