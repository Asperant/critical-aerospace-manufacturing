"""Tests for M2 v3 multi-cohort nominal-work profile compatibility."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from ai_intelligence.predictive.history_v3 import HistoryV3Error  # noqa: E402
from train_m2_history_v3 import _read_profile  # noqa: E402


def _export(
    config_sha256: str,
    *,
    scenario_family: str = "component-follows-canonical-lot-route-v1",
) -> SimpleNamespace:
    return SimpleNamespace(
        manifest={
            "scenario": {
                "scenario_id": "core-bound-component-history",
                "scenario_version": "1.0.0",
                "scenario_family": scenario_family,
                "simulator_version": "opsem-1",
                "simulation_time_unit": "us",
                "config_sha256": config_sha256,
            }
        }
    )


def test_v1_profile_rejects_cross_export_config_mismatch(tmp_path: Path) -> None:
    profile_path = tmp_path / "profile.v1.json"
    profile_path.write_text(
        json.dumps(
            {
                "schema_version": "m2-nominal-work-profile.v1",
                "profile_id": "p1",
                "scenario_id": "core-bound-component-history",
                "scenario_version": "1.0.0",
                "scenario_config_sha256": "sha256:" + ("a" * 64),
                "time_unit": "us",
                "source": "unit-test",
                "routes": [{"id": "R1", "revision": "r1", "nominal_remaining_work": 4}],
            }
        ),
        encoding="utf-8",
    )
    exports = (_export("sha256:" + ("a" * 64)), _export("sha256:" + ("b" * 64)))
    with pytest.raises(
        HistoryV3Error, match="M2_CROSS_EXPORT_SCENARIO_CONFIG_MISMATCH"
    ):
        _read_profile(profile_path, exports)


def test_v2_profile_accepts_explicit_cohort_config_allowlist(tmp_path: Path) -> None:
    cfg_a = "sha256:" + ("a" * 64)
    cfg_b = "sha256:" + ("b" * 64)
    profile_path = tmp_path / "profile.v2.json"
    profile_path.write_text(
        json.dumps(
            {
                "schema_version": "m2-nominal-work-profile.v2",
                "profile_id": "p2",
                "scenario_id": "core-bound-component-history",
                "scenario_version": "1.0.0",
                "scenario_family": "component-follows-canonical-lot-route-v1",
                "simulator_version": "opsem-1",
                "time_unit": "us",
                "allowed_scenario_config_sha256s": [cfg_a, cfg_b],
                "source": "unit-test",
                "routes": [
                    {"id": "R1", "revision": "r1", "nominal_remaining_work": 4},
                    {"id": "R2", "revision": "r1", "nominal_remaining_work": 4},
                ],
            }
        ),
        encoding="utf-8",
    )
    values, profile = _read_profile(profile_path, (_export(cfg_a), _export(cfg_b)))
    assert profile["profile_id"] == "p2"
    assert values == {("R1", "r1"): 4.0, ("R2", "r1"): 4.0}

    with pytest.raises(
        HistoryV3Error, match="M2_NOMINAL_WORK_PROFILE_SCENARIO_MISMATCH"
    ):
        _read_profile(profile_path, (_export(cfg_a), _export("sha256:" + ("c" * 64))))

    with pytest.raises(HistoryV3Error, match="M2_CROSS_EXPORT_SCENARIO_MISMATCH"):
        _read_profile(
            profile_path,
            (_export(cfg_a), _export(cfg_b, scenario_family="different-family")),
        )
