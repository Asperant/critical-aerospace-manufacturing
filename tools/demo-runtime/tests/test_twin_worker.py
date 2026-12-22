from __future__ import annotations

from cap_demo_runtime.twin_worker import _is_current_reconciliation


def test_twin_worker_reconciles_legacy_or_incomplete_same_run_snapshot() -> None:
    simulator = {"simulation_run_id": "run-1"}
    legacy = {
        "simulation_run_id": "run-1",
        "projection_status": "FRESH",
        "freshness_status": "FRESH",
        "completeness_status": "COMPLETE",
        "freshness_bound_current": None,
    }
    assert not _is_current_reconciliation(legacy, simulator)

    incomplete = {
        **legacy,
        "freshness_bound_current": True,
        "completeness_status": "PARTIAL",
    }
    assert not _is_current_reconciliation(incomplete, simulator)


def test_twin_worker_skips_only_same_run_complete_current_snapshot() -> None:
    current = {
        "simulation_run_id": "run-1",
        "projection_status": "FRESH",
        "freshness_status": "FRESH",
        "completeness_status": "COMPLETE",
        "freshness_bound_current": True,
    }
    assert _is_current_reconciliation(current, {"simulation_run_id": "run-1"})
    assert not _is_current_reconciliation(current, {"simulation_run_id": "run-2"})
