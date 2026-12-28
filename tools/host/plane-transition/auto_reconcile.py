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


def _projectctl_bin() -> str:
    from pathlib import Path

    canonical = Path("/usr/local/bin/cap-projectctl")
    return str(canonical) if canonical.is_file() else "projectctl"


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    import os
    import subprocess

    parser = argparse.ArgumentParser(
        description="Idempotent bounded post-merge lifecycle reconciler"
    )
    parser.add_argument("--wp-id", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--current-state", required=True)
    parser.add_argument("--root", default=None)
    parser.add_argument("--pr-merged", action="store_true")
    parser.add_argument("--ci-passed", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    cmd = [_projectctl_bin(), "check-done", args.wp_id]
    if args.root:
        cmd.extend(["--root", args.root])
    chk = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=60,
    )
    try:
        acc = json.loads(chk.stdout) if chk.stdout.strip() else {"result": "UNKNOWN"}
    except Exception:
        acc = {"result": "UNKNOWN", "missing_evidence": ["CHECK_DONE_PARSE_ERROR"]}

    def _apply(*, profile: str, wp_id: str, target: str) -> dict[str, Any]:
        if args.dry_run:
            return {
                "wp_id": wp_id,
                "profile": profile,
                "target": target,
                "result": "DRY_RUN_ELIGIBLE",
            }
        env = {**os.environ, "CAP_PROFILE": profile}
        res = subprocess.run(
            ["/usr/local/bin/cap-plane-reconcile", wp_id, target],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        return {
            "wp_id": wp_id,
            "result": "VERIFIED" if res.returncode == 0 else "DENIED",
            "rc": res.returncode,
        }

    out = reconcile_eligible_wp(
        wp_id=args.wp_id,
        profile=args.profile,
        current_state=args.current_state,
        acceptance_result=acc,
        pr_merged=args.pr_merged,
        ci_passed=args.ci_passed,
        apply_fn=_apply,
    )
    print(json.dumps(out, sort_keys=True))
    return 0 if out["result"] in {"VERIFIED", "UNCHANGED", "DRY_RUN_ELIGIBLE"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
