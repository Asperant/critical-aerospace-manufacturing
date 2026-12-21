#!/usr/bin/python3
"""Idempotent bounded post-merge lifecycle reconciler (CHG-110 / F-004, F-006)."""

from typing import Any


def reconcile_eligible_wp(
    *,
    wp_id: str,
    profile: str,
    current_state: str,
    acceptance_result: dict[str, Any],
    pr_merged: bool,
    ci_passed: bool,
    apply_fn,
) -> dict[str, Any]:
    """Advance only when trusted acceptance, merge, and CI are all verified."""
    if current_state in {"BLOCKED", "CANCELED"}:
        return {
            "wp_id": wp_id,
            "result": "DENIED",
            "reason": f"STATE_NOT_ELIGIBLE:{current_state}",
        }
    if current_state == "DONE":
        return {"wp_id": wp_id, "result": "UNCHANGED", "reason": "ALREADY_DONE"}
    if not pr_merged:
        return {"wp_id": wp_id, "result": "SKIPPED", "reason": "PR_NOT_MERGED"}
    if not ci_passed:
        return {"wp_id": wp_id, "result": "SKIPPED", "reason": "REQUIRED_CI_NOT_PASS"}
    if acceptance_result.get("result") != "PASS":
        return {
            "wp_id": wp_id,
            "result": "UNRESOLVED",
            "reason": "ACCEPTANCE_NOT_PASS",
            "missing": acceptance_result.get("missing_evidence", []),
        }
    return apply_fn(profile=profile, wp_id=wp_id, target="DONE")
