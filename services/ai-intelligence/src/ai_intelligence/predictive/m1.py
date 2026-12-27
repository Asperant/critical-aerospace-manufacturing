"""Deterministic M1 baselines, calibration, and frozen-split evaluation."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from .dataset import (
    FinalPartitionAccessDenied,
    M1DataError,
    M1Dataset,
    M1Example,
    M1Target,
    M1TargetKind,
    Partition,
)
from .partition_protocol import calibration_binding


class M1TrainingError(ValueError):
    """The requested baseline cannot be fit from its declared training rows."""


class M1Algorithm(StrEnum):
    HISTORICAL_PRIOR = "B0_HISTORICAL_EVENT_PRIOR"
    THRESHOLD = "B1_DETERMINISTIC_THRESHOLD"
    LOGISTIC = "B2_LOGISTIC_CLASSIFIER"


class ThresholdOperator(StrEnum):
    GREATER_OR_EQUAL = ">="
    LESS_OR_EQUAL = "<="


@dataclass(frozen=True, slots=True)
class ThresholdRule:
    feature_name: str
    operator: ThresholdOperator
    threshold: float

    def __post_init__(self) -> None:
        if not isinstance(self.feature_name, str) or not self.feature_name.strip():
            raise M1TrainingError("threshold feature name must be non-empty")
        object.__setattr__(self, "operator", ThresholdOperator(self.operator))
        if (
            isinstance(self.threshold, bool)
            or not isinstance(self.threshold, int | float)
            or not math.isfinite(float(self.threshold))
        ):
            raise M1TrainingError("threshold must be finite")


@dataclass(frozen=True, slots=True)
class CalibrationBin:
    lower_score: float
    upper_score: float
    probability: float


@dataclass(frozen=True, slots=True)
class IsotonicCalibrator:
    """Monotone, validation-fitted calibration map using pooled adjacent violators."""

    bins: tuple[CalibrationBin, ...]
    validation_sample_count: int
    version: str
    dataset_version: str
    split_manifest_sha256: str
    fit_partition: str = "VALIDATION"
    calibration_protocol_version: str = "legacy-validation-calibration-v1"
    calibration_partition_sha256: str = ""
    calibration_group_count: int = 0

    @classmethod
    def fit(
        cls,
        scores: Sequence[float],
        labels: Sequence[bool],
        version: str,
        *,
        dataset_version: str,
        split_manifest_sha256: str,
        fit_partition: str = "VALIDATION",
        calibration_protocol_version: str = "legacy-validation-calibration-v1",
        calibration_partition_sha256: str = "",
        calibration_group_count: int = 0,
    ) -> IsotonicCalibrator:
        if not version.strip():
            raise M1TrainingError("calibration version must be non-empty")
        if not dataset_version.strip() or not split_manifest_sha256.strip():
            raise M1TrainingError(
                "calibration requires DatasetVersion and SplitManifest lineage"
            )
        if len(scores) != len(labels) or len(scores) < 2:
            raise M1TrainingError("calibration requires at least two score/label pairs")
        if any(not isinstance(label, bool) for label in labels):
            raise M1TrainingError("calibration labels must be boolean")
        if len(set(labels)) < 2:
            raise M1TrainingError(
                "calibration requires positive and negative validation labels"
            )
        pairs = sorted(
            (_probability(score), bool(label))
            for score, label in zip(scores, labels, strict=True)
        )
        blocks: list[list[float]] = []  # lower score, upper score, positives, count
        for score, label in pairs:
            if blocks and score == blocks[-1][1]:
                blocks[-1][2] += int(label)
                blocks[-1][3] += 1
            else:
                blocks.append([score, score, float(label), 1.0])
            while len(blocks) > 1:
                left, right = blocks[-2], blocks[-1]
                if left[2] / left[3] <= right[2] / right[3]:
                    break
                blocks[-2:] = [
                    [
                        left[0],
                        right[1],
                        left[2] + right[2],
                        left[3] + right[3],
                    ]
                ]
        bins = tuple(
            CalibrationBin(lower, upper, positives / count)
            for lower, upper, positives, count in blocks
        )
        return cls(
            bins,
            len(scores),
            version,
            dataset_version,
            split_manifest_sha256,
            fit_partition,
            calibration_protocol_version,
            calibration_partition_sha256,
            calibration_group_count,
        )

    def apply(self, score: float) -> float:
        score = _probability(score)
        if not self.bins:
            raise M1TrainingError("calibration map is empty")
        for calibration_bin in self.bins:
            if score <= calibration_bin.upper_score:
                return calibration_bin.probability
        return self.bins[-1].probability


@dataclass(frozen=True, slots=True)
class M1Estimator:
    target: M1Target
    algorithm: M1Algorithm
    feature_names: tuple[str, ...]
    dataset_version: str
    feature_set_version: str
    split_manifest_sha256: str
    means: tuple[float, ...] = ()
    scales: tuple[float, ...] = ()
    coefficients: tuple[float, ...] = ()  # intercept followed by feature weights
    prior_probability: float | None = None
    threshold_rule: ThresholdRule | None = None
    calibrator: IsotonicCalibrator | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "algorithm", M1Algorithm(self.algorithm))
        object.__setattr__(self, "feature_names", tuple(self.feature_names))
        object.__setattr__(self, "means", tuple(self.means))
        object.__setattr__(self, "scales", tuple(self.scales))
        object.__setattr__(self, "coefficients", tuple(self.coefficients))
        if not self.dataset_version.strip() or not self.feature_set_version.strip():
            raise M1TrainingError(
                "fitted estimator requires DatasetVersion and FeatureSetVersion"
            )
        if len(self.split_manifest_sha256) != 64 or any(
            character not in "0123456789abcdef"
            for character in self.split_manifest_sha256
        ):
            raise M1TrainingError("fitted estimator requires a SplitManifest SHA-256")

    def raw_score(self, features: Mapping[str, float]) -> float:
        if self.algorithm is M1Algorithm.HISTORICAL_PRIOR:
            if self.prior_probability is None:
                raise M1TrainingError("historical prior is not fitted")
            return self.prior_probability
        if self.algorithm is M1Algorithm.THRESHOLD:
            if self.threshold_rule is None:
                raise M1TrainingError("threshold baseline is not fitted")
            value = features.get(self.threshold_rule.feature_name)
            if value is None or not math.isfinite(value):
                raise M1DataError(
                    f"missing or invalid threshold feature {self.threshold_rule.feature_name}"
                )
            if self.threshold_rule.operator is ThresholdOperator.GREATER_OR_EQUAL:
                return float(value >= self.threshold_rule.threshold)
            return float(value <= self.threshold_rule.threshold)
        if len(self.coefficients) != len(self.feature_names) + 1:
            raise M1TrainingError("logistic baseline is not fitted")
        linear = self.coefficients[0]
        for name, mean, scale, weight in zip(
            self.feature_names,
            self.means,
            self.scales,
            self.coefficients[1:],
            strict=True,
        ):
            value = features.get(name)
            if value is None or not math.isfinite(value):
                raise M1DataError(f"missing or invalid logistic feature {name}")
            linear += weight * ((value - mean) / scale)
        return _sigmoid(linear)

    def predict(self, features: Mapping[str, float]) -> float:
        if self.calibrator is None:
            raise M1TrainingError(
                "probability output requires a validation-fitted calibrator"
            )
        return self.calibrator.apply(self.raw_score(features))


@dataclass(frozen=True, slots=True)
class M1RiskEstimate:
    """A calibrated probability whose target meaning and horizon stay explicit."""

    target_kind: M1TargetKind
    horizon_id: str
    probability: float
    calibration_version: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "target_kind", M1TargetKind(self.target_kind))
        if not isinstance(self.horizon_id, str) or not self.horizon_id.strip():
            raise M1TrainingError("risk estimate requires an explicit horizon")
        if (
            not isinstance(self.calibration_version, str)
            or not self.calibration_version.strip()
        ):
            raise M1TrainingError("risk estimate requires a calibration version")
        object.__setattr__(self, "probability", _probability(self.probability))


@dataclass(frozen=True, slots=True)
class M1RiskPredictor:
    """A calibrated multi-horizon predictor; it does not select an action threshold."""

    estimators: tuple[M1Estimator, ...]

    def __post_init__(self) -> None:
        if not self.estimators:
            raise M1TrainingError(
                "M1 predictor requires at least one calibrated estimator"
            )
        if any(estimator.calibrator is None for estimator in self.estimators):
            raise M1TrainingError("M1 predictor requires calibrated estimators")
        target_keys = [estimator.target.key for estimator in self.estimators]
        if len(target_keys) != len(set(target_keys)):
            raise M1TrainingError("M1 predictor target/horizon pairs must be unique")
        if (
            len(
                {
                    estimator.target.label_definition_version
                    for estimator in self.estimators
                }
            )
            != 1
        ):
            raise M1TrainingError("M1 predictor cannot mix label-definition versions")
        data_lineage = {
            (
                estimator.dataset_version,
                estimator.feature_set_version,
                estimator.split_manifest_sha256,
            )
            for estimator in self.estimators
        }
        if len(data_lineage) != 1:
            raise M1TrainingError(
                "M1 predictor estimators must share dataset and split lineage"
            )
        ordered = tuple(
            sorted(
                self.estimators,
                key=lambda estimator: (
                    estimator.target.kind.value,
                    estimator.target.horizon_id,
                ),
            )
        )
        object.__setattr__(self, "estimators", ordered)

    def predict(self, features: Mapping[str, float]) -> tuple[M1RiskEstimate, ...]:
        estimates: list[M1RiskEstimate] = []
        for estimator in self.estimators:
            calibrator = estimator.calibrator
            if calibrator is None:
                raise M1TrainingError("M1 predictor lost its fitted calibrator")
            estimates.append(
                M1RiskEstimate(
                    target_kind=estimator.target.kind,
                    horizon_id=estimator.target.horizon_id,
                    probability=estimator.predict(features),
                    calibration_version=calibrator.version,
                )
            )
        return tuple(estimates)


@dataclass(frozen=True, slots=True)
class M1Evaluation:
    target_key: str
    algorithm: M1Algorithm
    partition: Partition
    dataset_version: str
    split_manifest_id: str
    sample_count: int
    positive_count: int
    negative_count: int
    censored_count: int
    pr_auc: float | None
    brier_score: float
    calibration_error: float
    calibration_curve: tuple[CalibrationPoint, ...]
    precision: float
    recall: float
    recall_at_false_alarm_rate_limit: float | None
    max_false_alarms_per_exposure_unit: float
    exposure_unit: str
    false_alarms_per_exposure_unit: float | None
    mean_detected_event_lead_time_seconds: float | None


@dataclass(frozen=True, slots=True)
class M1BaselineComparison:
    reference: M1Evaluation
    candidate: M1Evaluation
    pr_auc_delta: float | None
    brier_score_delta: float
    promotion_decision: str = "NOT_MADE_BY_TRAINING_OR_EVALUATION"


@dataclass(frozen=True, slots=True)
class CalibrationPoint:
    predicted_probability: float
    observed_event_rate: float
    sample_count: int


def fit_historical_prior(dataset: M1Dataset, target: M1Target) -> M1Estimator:
    rows = dataset.labeled_rows(target, Partition.TRAIN)
    if not rows:
        raise M1TrainingError("B0 requires labeled TRAIN rows")
    probability = sum(int(label) for _, label in rows) / len(rows)
    return M1Estimator(
        target=target,
        algorithm=M1Algorithm.HISTORICAL_PRIOR,
        feature_names=(),
        dataset_version=dataset.dataset_version,
        feature_set_version=dataset.feature_set_version,
        split_manifest_sha256=dataset.split_manifest.manifest_sha256,
        prior_probability=probability,
    )


def fit_threshold_baseline(
    dataset: M1Dataset,
    target: M1Target,
    rule: ThresholdRule,
) -> M1Estimator:
    rows = dataset.labeled_rows(target, Partition.TRAIN)
    if not rows:
        raise M1TrainingError("B1 requires labeled TRAIN rows")
    if rule.feature_name not in dataset.feature_names():
        raise M1TrainingError(
            "B1 threshold feature is absent from the FeatureSetVersion"
        )
    return M1Estimator(
        target=target,
        algorithm=M1Algorithm.THRESHOLD,
        feature_names=(rule.feature_name,),
        dataset_version=dataset.dataset_version,
        feature_set_version=dataset.feature_set_version,
        split_manifest_sha256=dataset.split_manifest.manifest_sha256,
        threshold_rule=rule,
    )


def fit_logistic_baseline(
    dataset: M1Dataset,
    target: M1Target,
    feature_names: Sequence[str],
    *,
    learning_rate: float = 0.2,
    l2_penalty: float = 0.001,
    max_iterations: int = 1500,
) -> M1Estimator:
    if not feature_names or len(set(feature_names)) != len(feature_names):
        raise M1TrainingError("B2 requires a unique, non-empty feature list")
    if (
        isinstance(learning_rate, bool)
        or not isinstance(learning_rate, int | float)
        or not math.isfinite(float(learning_rate))
        or not 0 < learning_rate <= 1
        or isinstance(l2_penalty, bool)
        or not isinstance(l2_penalty, int | float)
        or not math.isfinite(float(l2_penalty))
        or l2_penalty < 0
        or isinstance(max_iterations, bool)
        or not isinstance(max_iterations, int)
        or max_iterations < 1
    ):
        raise M1TrainingError("invalid deterministic logistic training configuration")
    rows = sorted(
        dataset.labeled_rows(target, Partition.TRAIN),
        key=lambda pair: pair[0].sample_id,
    )
    if len(rows) < 2 or len({label for _, label in rows}) != 2:
        raise M1TrainingError("B2 requires both classes in the TRAIN partition")
    if any(name not in dataset.feature_names() for name in feature_names):
        raise M1TrainingError("B2 feature is absent from the FeatureSetVersion")
    vectors = [_vector(row, feature_names) for row, _ in rows]
    labels = [float(label) for _, label in rows]
    count = len(vectors)
    means = [
        sum(vector[index] for vector in vectors) / count
        for index in range(len(feature_names))
    ]
    scales = []
    for index, mean in enumerate(means):
        variance = sum((vector[index] - mean) ** 2 for vector in vectors) / count
        scales.append(math.sqrt(variance) if variance > 1e-24 else 1.0)
    standardized = [
        [(value - means[index]) / scales[index] for index, value in enumerate(vector)]
        for vector in vectors
    ]
    prevalence = sum(labels) / count
    intercept = math.log(prevalence / (1.0 - prevalence))
    weights = [0.0] * len(feature_names)
    for _ in range(max_iterations):
        gradient_intercept = 0.0
        gradients = [0.0] * len(weights)
        for vector, label in zip(standardized, labels, strict=True):
            error = (
                _sigmoid(
                    intercept + sum(w * x for w, x in zip(weights, vector, strict=True))
                )
                - label
            )
            gradient_intercept += error
            for index, value in enumerate(vector):
                gradients[index] += error * value
        gradient_intercept /= count
        gradients = [
            gradient / count + l2_penalty * weight
            for gradient, weight in zip(gradients, weights, strict=True)
        ]
        max_step = abs(learning_rate * gradient_intercept)
        intercept -= learning_rate * gradient_intercept
        for index, gradient in enumerate(gradients):
            step = learning_rate * gradient
            weights[index] -= step
            max_step = max(max_step, abs(step))
        if max_step < 1e-9:
            break
    return M1Estimator(
        target=target,
        algorithm=M1Algorithm.LOGISTIC,
        feature_names=tuple(feature_names),
        dataset_version=dataset.dataset_version,
        feature_set_version=dataset.feature_set_version,
        split_manifest_sha256=dataset.split_manifest.manifest_sha256,
        means=tuple(means),
        scales=tuple(scales),
        coefficients=(intercept, *weights),
    )


def calibrate_on_validation(
    estimator: M1Estimator, dataset: M1Dataset, calibration_version: str
) -> M1Estimator:
    _validate_estimator_dataset(estimator, dataset)
    try:
        binding = calibration_binding(
            dataset.split_manifest.version, dataset.split_manifest.assignments
        )
    except ValueError as exc:
        raise M1TrainingError(str(exc)) from exc
    if binding.partition != "VALIDATION":
        raise M1TrainingError("SplitManifest v2 requires calibrate_on_cal")
    rows = dataset.labeled_rows(estimator.target, Partition(binding.partition))
    if not rows:
        raise M1TrainingError("calibration requires labeled VALIDATION rows")
    scores = [estimator.raw_score(_feature_vector(row)) for row, _ in rows]
    labels = [label for _, label in rows]
    return replace(
        estimator,
        calibrator=IsotonicCalibrator.fit(
            scores,
            labels,
            calibration_version,
            dataset_version=dataset.dataset_version,
            split_manifest_sha256=dataset.split_manifest.manifest_sha256,
            fit_partition=binding.partition,
            calibration_protocol_version=binding.protocol_version,
            calibration_partition_sha256=binding.assignment_sha256,
            calibration_group_count=binding.group_count,
        ),
    )


def calibrate_on_cal(
    estimator: M1Estimator, dataset: M1Dataset, calibration_version: str
) -> M1Estimator:
    """Fit M1 calibration on CAL under the disjoint SplitManifest v2 contract."""
    _validate_estimator_dataset(estimator, dataset)
    try:
        binding = calibration_binding(
            dataset.split_manifest.version, dataset.split_manifest.assignments
        )
    except ValueError as exc:
        raise M1TrainingError(str(exc)) from exc
    if binding.partition != "CAL":
        raise M1TrainingError("calibrate_on_cal requires SplitManifest v2")
    rows = dataset.labeled_rows(estimator.target, Partition.CAL)
    if not rows:
        raise M1TrainingError("calibration requires labeled CAL rows")
    return replace(
        estimator,
        calibrator=IsotonicCalibrator.fit(
            [estimator.raw_score(_feature_vector(row)) for row, _ in rows],
            [label for _, label in rows],
            calibration_version,
            dataset_version=dataset.dataset_version,
            split_manifest_sha256=dataset.split_manifest.manifest_sha256,
            fit_partition=binding.partition,
            calibration_protocol_version=binding.protocol_version,
            calibration_partition_sha256=binding.assignment_sha256,
            calibration_group_count=binding.group_count,
        ),
    )


def evaluate_on_test(
    estimator: M1Estimator,
    dataset: M1Dataset,
    *,
    decision_threshold: float,
    max_false_alarms_per_exposure_unit: float,
) -> M1Evaluation:
    return evaluate_on_partition(
        estimator,
        dataset,
        partition=Partition.TEST,
        decision_threshold=decision_threshold,
        max_false_alarms_per_exposure_unit=max_false_alarms_per_exposure_unit,
    )


def evaluate_on_partition(
    estimator: M1Estimator,
    dataset: M1Dataset,
    *,
    partition: Partition,
    decision_threshold: float,
    max_false_alarms_per_exposure_unit: float,
) -> M1Evaluation:
    """Evaluate an explicitly named development partition; FINAL stays sealed."""
    _validate_estimator_dataset(estimator, dataset)
    partition = Partition(partition)
    if partition is Partition.FINAL:
        raise FinalPartitionAccessDenied("FINAL partition is sealed")
    decision_threshold = _probability(decision_threshold)
    if (
        isinstance(max_false_alarms_per_exposure_unit, bool)
        or not math.isfinite(max_false_alarms_per_exposure_unit)
        or max_false_alarms_per_exposure_unit < 0
    ):
        raise M1TrainingError(
            "operational false-alarm limit must be finite and non-negative"
        )
    all_rows = dataset.rows(partition)
    labeled = dataset.labeled_rows(estimator.target, partition)
    if not labeled:
        raise M1TrainingError(f"evaluation requires labeled {partition.value} rows")
    scored = [
        (row, label, estimator.predict(_feature_vector(row))) for row, label in labeled
    ]
    positives = sum(int(label) for _, label, _ in scored)
    negatives = len(scored) - positives
    true_positive = sum(
        label and score >= decision_threshold for _, label, score in scored
    )
    false_positive = sum(
        (not label) and score >= decision_threshold for _, label, score in scored
    )
    precision = (
        true_positive / (true_positive + false_positive)
        if true_positive + false_positive
        else 0.0
    )
    recall = true_positive / positives if positives else 0.0
    exposure_units = {row.exposure_unit for row, _, _ in scored}
    if len(exposure_units) != 1:
        raise M1DataError("test rows must use a single operational exposure unit")
    exposure_unit = next(iter(exposure_units))
    negative_exposure = sum(
        row.operational_exposure for row, label, _ in scored if not label
    )
    false_alarm_rate = (
        false_positive / negative_exposure if negative_exposure > 0 else None
    )
    detected_lead_times: list[float] = []
    for row, label, score in scored:
        event_time = row.outcomes[estimator.target.key].event_time
        if label and score >= decision_threshold and event_time is not None:
            detected_lead_times.append(
                (event_time - row.prediction_time).total_seconds()
            )
    brier = sum((score - float(label)) ** 2 for _, label, score in scored) / len(scored)
    calibration_curve = _calibration_curve(scored)
    calibration_error = sum(
        point.sample_count
        / len(scored)
        * abs(point.predicted_probability - point.observed_event_rate)
        for point in calibration_curve
    )
    return M1Evaluation(
        target_key=estimator.target.key,
        algorithm=estimator.algorithm,
        partition=partition,
        dataset_version=dataset.dataset_version,
        split_manifest_id=dataset.split_manifest.split_id,
        sample_count=len(scored),
        positive_count=positives,
        negative_count=negatives,
        censored_count=len(all_rows) - len(scored),
        pr_auc=_average_precision(scored),
        brier_score=brier,
        calibration_error=calibration_error,
        calibration_curve=calibration_curve,
        precision=precision,
        recall=recall,
        recall_at_false_alarm_rate_limit=_recall_at_false_alarm_rate(
            scored, max_false_alarms_per_exposure_unit
        ),
        max_false_alarms_per_exposure_unit=max_false_alarms_per_exposure_unit,
        exposure_unit=exposure_unit,
        false_alarms_per_exposure_unit=false_alarm_rate,
        mean_detected_event_lead_time_seconds=(
            sum(detected_lead_times) / len(detected_lead_times)
            if detected_lead_times
            else None
        ),
    )


def compare_baselines(
    reference: M1Estimator,
    candidate: M1Estimator,
    dataset: M1Dataset,
    *,
    decision_threshold: float,
    max_false_alarms_per_exposure_unit: float,
) -> M1BaselineComparison:
    if reference.target != candidate.target:
        raise M1TrainingError(
            "baseline comparison requires the same target and horizon"
        )
    reference_metrics = evaluate_on_test(
        reference,
        dataset,
        decision_threshold=decision_threshold,
        max_false_alarms_per_exposure_unit=max_false_alarms_per_exposure_unit,
    )
    candidate_metrics = evaluate_on_test(
        candidate,
        dataset,
        decision_threshold=decision_threshold,
        max_false_alarms_per_exposure_unit=max_false_alarms_per_exposure_unit,
    )
    pr_auc_delta = (
        candidate_metrics.pr_auc - reference_metrics.pr_auc
        if candidate_metrics.pr_auc is not None and reference_metrics.pr_auc is not None
        else None
    )
    return M1BaselineComparison(
        reference=reference_metrics,
        candidate=candidate_metrics,
        pr_auc_delta=pr_auc_delta,
        brier_score_delta=candidate_metrics.brier_score - reference_metrics.brier_score,
    )


def _vector(example: M1Example, feature_names: Sequence[str]) -> list[float]:
    values: list[float] = []
    for name in feature_names:
        feature = example.features.get(name)
        if feature is None:
            raise M1DataError(
                f"missing feature {name}; missingness is not imputed as zero"
            )
        values.append(float(feature.value))
    return values


def _validate_estimator_dataset(estimator: M1Estimator, dataset: M1Dataset) -> None:
    if estimator.dataset_version != dataset.dataset_version:
        raise M1TrainingError(
            "estimator DatasetVersion does not match the evaluation dataset"
        )
    if estimator.feature_set_version != dataset.feature_set_version:
        raise M1TrainingError(
            "estimator FeatureSetVersion does not match the evaluation dataset"
        )
    if estimator.split_manifest_sha256 != dataset.split_manifest.manifest_sha256:
        raise M1TrainingError(
            "estimator SplitManifest does not match the evaluation dataset"
        )


def _feature_vector(example: M1Example) -> dict[str, float]:
    return {name: float(feature.value) for name, feature in example.features.items()}


def _probability(value: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(float(value))
        or not 0.0 <= value <= 1.0
    ):
        raise M1TrainingError(
            "probability or risk threshold must be finite and in [0, 1]"
        )
    return float(value)


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp_value = math.exp(value)
    return exp_value / (1.0 + exp_value)


def _average_precision(scored: Sequence[tuple[M1Example, bool, float]]) -> float | None:
    positives = sum(int(label) for _, label, _ in scored)
    if positives == 0:
        return None
    ranked = sorted(scored, key=lambda item: item[2], reverse=True)
    true_positive = 0
    false_positive = 0
    previous_recall = 0.0
    area = 0.0
    index = 0
    while index < len(ranked):
        score = ranked[index][2]
        end = index
        while end < len(ranked) and ranked[end][2] == score:
            if ranked[end][1]:
                true_positive += 1
            else:
                false_positive += 1
            end += 1
        recall = true_positive / positives
        precision = true_positive / (true_positive + false_positive)
        area += (recall - previous_recall) * precision
        previous_recall = recall
        index = end
    return area


def _recall_at_false_alarm_rate(
    scored: Sequence[tuple[M1Example, bool, float]],
    max_false_alarms_per_exposure_unit: float,
) -> float | None:
    positives = sum(int(label) for _, label, _ in scored)
    negative_exposure = sum(
        row.operational_exposure for row, label, _ in scored if not label
    )
    if positives == 0 or negative_exposure <= 0:
        return None
    best_recall = 0.0
    for threshold in {score for _, _, score in scored}:
        true_positive = sum(label and score >= threshold for _, label, score in scored)
        false_alarms = sum(
            (not label) and score >= threshold for _, label, score in scored
        )
        false_alarm_rate = false_alarms / negative_exposure
        if false_alarm_rate <= max_false_alarms_per_exposure_unit:
            best_recall = max(best_recall, true_positive / positives)
    return best_recall


def _calibration_curve(
    scored: Sequence[tuple[M1Example, bool, float]],
) -> tuple[CalibrationPoint, ...]:
    groups: dict[float, list[int]] = {}
    for _, label, score in scored:
        aggregate = groups.setdefault(score, [0, 0])
        aggregate[0] += int(label)
        aggregate[1] += 1
    return tuple(
        CalibrationPoint(
            predicted_probability=score,
            observed_event_rate=positives / count,
            sample_count=count,
        )
        for score, (positives, count) in sorted(groups.items())
    )
