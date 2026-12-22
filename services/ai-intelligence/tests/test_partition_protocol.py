from __future__ import annotations

import pytest
from ai_intelligence.predictive.dataset import M1DataError, Partition, SplitManifest
from ai_intelligence.predictive.partition_protocol import calibration_binding


def test_v1_keeps_validation_as_explicit_legacy_calibration_role() -> None:
    binding = calibration_binding(
        "1", {"train-a": Partition.TRAIN, "validation-a": Partition.VALIDATION}
    )
    assert binding.partition == "VALIDATION"
    assert binding.protocol_version == "legacy-validation-calibration-v1"
    assert binding.group_count == 1


def test_v2_binds_cal_without_aliasing_validation() -> None:
    assignments = {
        "train-a": Partition.TRAIN,
        "validation-a": Partition.VALIDATION,
        "cal-a": Partition.CAL,
        "test-a": Partition.TEST,
    }
    manifest = SplitManifest.build("split-v2", "2", assignments)
    binding = calibration_binding(manifest.version, manifest.assignments)
    assert binding.partition == "CAL"
    assert binding.protocol_version == "disjoint-calibration-v2"
    assert binding.group_count == 1
    assert manifest.assignments["validation-a"] is Partition.VALIDATION
    assert manifest.assignments["cal-a"] is Partition.CAL


def test_v2_rejects_missing_calibration_or_unknown_version() -> None:
    with pytest.raises(M1DataError, match="CAL"):
        SplitManifest.build(
            "split-v2", "2", {"train-a": Partition.TRAIN, "test-a": Partition.TEST}
        )
    with pytest.raises(ValueError, match="unsupported split version"):
        calibration_binding("3", {"cal-a": Partition.CAL})
