"""Deterministic paired inference and multiplicity correction."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class PairedBootstrapV1:
    unit_ids: tuple[str, ...]
    baseline: tuple[Decimal, ...]
    candidate: tuple[Decimal, ...]
    resamples: int = 10_000
    confidence_level: Decimal = Decimal("0.95")

    def __post_init__(self) -> None:
        if (
            not self.unit_ids
            or len(self.unit_ids) != len(self.baseline)
            or len(self.baseline) != len(self.candidate)
        ):
            raise ValueError("paired arrays must be nonempty and have equal length")
        if len(set(self.unit_ids)) != len(self.unit_ids):
            raise ValueError("analysis unit IDs must be unique")
        if type(self.resamples) is not int or self.resamples != 10_000:
            raise ValueError("v1 requires exactly 10,000 bootstrap resamples")
        if self.confidence_level != Decimal("0.95"):
            raise ValueError("v1 requires a 95% confidence interval")


@dataclass(frozen=True, slots=True)
class PairedSummaryV1:
    unit_count: int
    baseline_mean: Decimal
    candidate_mean: Decimal
    mean_delta_candidate_minus_baseline: Decimal
    ci_low: Decimal
    ci_high: Decimal
    resamples: int
    confidence_level: Decimal


def _u64(seed: bytes, counter: int) -> int:
    return int.from_bytes(
        hashlib.sha256(seed + counter.to_bytes(8, "big")).digest()[:8], "big"
    )


def _quantile(values: Sequence[Decimal], q: Decimal) -> Decimal:
    ordered = sorted(values)
    position = Decimal(len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    fraction = position - low
    return ordered[low] + fraction * (ordered[high] - ordered[low])


def paired_bootstrap_v1(
    data: PairedBootstrapV1, *, seed_material: str
) -> PairedSummaryV1:
    if not seed_material.strip():
        raise ValueError("seed material must be explicit")
    pairs = tuple(
        candidate - baseline
        for baseline, candidate in zip(data.baseline, data.candidate, strict=True)
    )
    seed = hashlib.sha256(seed_material.encode("utf-8")).digest()
    n = len(pairs)
    deltas: list[Decimal] = []
    counter = 0
    modulus = (1 << 64) - ((1 << 64) % n)
    for _ in range(data.resamples):
        total = Decimal(0)
        for _ in range(n):
            while True:
                value = _u64(seed, counter)
                counter += 1
                if value < modulus:
                    total += pairs[value % n]
                    break
        deltas.append(total / Decimal(n))
    alpha_tail = (Decimal(1) - data.confidence_level) / 2
    baseline_mean = sum(data.baseline, Decimal(0)) / Decimal(n)
    candidate_mean = sum(data.candidate, Decimal(0)) / Decimal(n)
    return PairedSummaryV1(
        unit_count=n,
        baseline_mean=baseline_mean,
        candidate_mean=candidate_mean,
        mean_delta_candidate_minus_baseline=candidate_mean - baseline_mean,
        ci_low=_quantile(deltas, alpha_tail),
        ci_high=_quantile(deltas, Decimal(1) - alpha_tail),
        resamples=data.resamples,
        confidence_level=data.confidence_level,
    )


def holm_adjust_v1(p_values: dict[str, Decimal]) -> dict[str, Decimal]:
    """Return monotone Holm-adjusted p-values for one predeclared test family."""
    if not p_values or any(value < 0 or value > 1 for value in p_values.values()):
        raise ValueError("p-values must be a nonempty mapping in [0, 1]")
    ordered = sorted(p_values.items(), key=lambda item: (item[1], item[0]))
    adjusted: dict[str, Decimal] = {}
    running = Decimal(0)
    count = len(ordered)
    for index, (identity, value) in enumerate(ordered):
        running = max(running, min(Decimal(1), Decimal(count - index) * value))
        adjusted[identity] = running
    return adjusted
