"""Non-publishing review signals. A quiet pair never authorizes release."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Literal

Reason = Literal[
    "NOT_EVALUATED_REVIEW",
    "BOTH_REVIEW",
    "UNKNOWN_REVIEW",
    "CLASSIFIER_REVIEW",
    "NO_ALERT",
]


@dataclass(frozen=True)
class Signal:
    image_id: str
    model_sha256: str
    score: float | None
    threshold: float

    def valid(self) -> bool:
        return (
            bool(self.image_id.strip())
            and len(self.model_sha256) == 64
            and all(ch in "0123456789abcdef" for ch in self.model_sha256)
            and self.score is not None
            and all(
                type(v) in (int, float) and isfinite(v) and v >= 0
                for v in (self.score, self.threshold)
            )
        )


@dataclass(frozen=True)
class Review:
    reason: Reason

    @property
    def needs_review(self) -> bool:
        return self.reason != "NO_ALERT"

    @property
    def request_localization(self) -> bool:
        return self.reason in ("BOTH_REVIEW", "UNKNOWN_REVIEW", "CLASSIFIER_REVIEW")


def decide(classifier: Signal | None, anomaly: Signal | None) -> Review:
    """Require two valid, aligned signals, with each model's own threshold."""
    if (
        classifier is None
        or anomaly is None
        or not classifier.valid()
        or not anomaly.valid()
        or classifier.score is None
        or anomaly.score is None
        or classifier.threshold > 1
        or classifier.score > 1
        or classifier.image_id != anomaly.image_id
        or classifier.model_sha256 == anomaly.model_sha256
    ):
        return Review("NOT_EVALUATED_REVIEW")
    hit = classifier.score >= classifier.threshold
    if anomaly.score >= anomaly.threshold:
        return Review("BOTH_REVIEW" if hit else "UNKNOWN_REVIEW")
    return Review("CLASSIFIER_REVIEW" if hit else "NO_ALERT")
