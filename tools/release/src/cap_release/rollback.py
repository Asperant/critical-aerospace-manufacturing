"""Operator rollback to a known-good release (WP-CICD-005, NFR-REC-005).

A rollback is a deployment of an earlier release that already SUCCEEDED in this
environment: the same digest-pinned rollout, health and smoke stages, the same
supply-chain preflight, and a DeploymentRecord with ``operation: ROLLBACK`` and the
time from the rollback decision (the command start) to the last stage.

Rollback-safe migration policy (02 Expand -> Migrate -> Contract). The schema is
never reverted by a rollback; the earlier release has to run on the schema the
database holds now. Before anything is rolled out the database ledger is compared
with the target release's migrations:

* ``NOT_APPLICABLE`` - the target release binds no database schema;
* ``SAME_SCHEMA`` - the ledger is exactly the target release's migrations;
* ``EXPAND_ONLY`` - the ledger is the target's migrations followed only by migrations
  that the replaced release declares compatible with the release before it, in
  ``release/migration_compatibility.json`` at the replaced release's commit;
* ``UNSAFE`` - the ledger is behind the target, diverges from it, or holds a newer
  migration that is not declared compatible (undeclared means incompatible);
* ``UNKNOWN`` - the database or the declarations could not be read.

Only the first three allow the rollback. ``UNSAFE`` and ``UNKNOWN`` refuse it
before any rollout: returning such an environment to a known-good state is a
restore (WP-DR), not a rollback, and the refusal says so instead of hiding it.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Protocol, cast

from cap_release.deploy import (
    DeployError,
    Host,
    Outcome,
    render_override,
    run_rollout,
)
from cap_release.environment import build_environment_manifest
from cap_release.manifest import fingerprint, validate_manifest
from cap_release.migrations import Entry
from cap_release.record import (
    SAFE_COMPATIBILITY,
    STAGES,
    new_record_id,
    not_run,
    stage,
    timestamp,
    validate_record,
)
from cap_release.registry import ImageRegistry

COMPATIBILITY_FILE = "release/migration_compatibility.json"
COMPATIBILITY_SCHEMA = "cap.migration-compatibility/v1"


class RollbackError(Exception):
    """No rollback can be attempted: nothing deployed, or no known-good target."""


class RollbackHost(Host, Protocol):
    def history(self) -> list[dict[str, Any]]:
        """Every DeploymentRecord of this environment, oldest first."""
        ...

    def stored_release(self, release_id: str) -> dict[str, Any] | None: ...

    def schema_compatibility(
        self, target: Mapping[str, Any], replaced: Mapping[str, Any] | None
    ) -> tuple[str, str]: ...


def compatible_versions(text: str | None) -> dict[str, set[str]]:
    """Per migration component, the versions declared compatible with the previous release.

    A missing file declares nothing. A malformed one is an error, never an empty list.
    """
    if text is None:
        return {}
    data: Any = json.loads(text)
    if (
        not isinstance(data, dict)
        or cast("dict[str, Any]", data).get("schema") != COMPATIBILITY_SCHEMA
    ):
        raise ValueError(f"{COMPATIBILITY_FILE} is not {COMPATIBILITY_SCHEMA}")
    components: Any = cast("dict[str, Any]", data).get("migrations")
    if not isinstance(components, dict):
        raise ValueError(f"{COMPATIBILITY_FILE}: migrations must be an object")
    declared: dict[str, set[str]] = {}
    for component, versions in cast("dict[str, Any]", components).items():
        if not isinstance(versions, dict):
            raise ValueError(f"{COMPATIBILITY_FILE}: {component} must be an object")
        declared[component] = set()
        for version, entry in cast("dict[str, Any]", versions).items():
            if (
                not isinstance(entry, dict)
                or not isinstance(
                    cast("dict[str, Any]", entry).get("previous_release_compatible"),
                    bool,
                )
                or not str(cast("dict[str, Any]", entry).get("reason", "")).strip()
            ):
                raise ValueError(
                    f"{COMPATIBILITY_FILE}: {component} {version} needs a boolean"
                    " previous_release_compatible and a reason"
                )
            if cast("dict[str, Any]", entry)["previous_release_compatible"]:
                declared[component].add(version)
    return declared


def migration_compatibility(
    expected: Sequence[Entry],
    ledger: Sequence[Entry] | None,
    compatible: Collection[str],
) -> tuple[str, str]:
    """Whether a release whose migrations are ``expected`` can run on ``ledger``."""
    if not ledger:
        return (
            "UNSAFE",
            "the database holds no migration; this is a restore, not a rollback",
        )
    for position, want in enumerate(expected):
        if position >= len(ledger):
            return (
                "UNSAFE",
                f"the database is behind the target release (missing {want.version})",
            )
        row = ledger[position]
        if (row.version, row.sha256) != (want.version, want.sha256):
            return (
                "UNSAFE",
                f"position {position + 1} holds {row.version}, the target release expects {want.version}",
            )
    newer = [row.version for row in ledger[len(expected) :]]
    if not newer:
        return (
            "SAME_SCHEMA",
            f"the database is at the target schema {expected[-1].version if expected else '-'}",
        )
    undeclared = [version for version in newer if version not in compatible]
    if undeclared:
        return (
            "UNSAFE",
            f"newer migration(s) {', '.join(undeclared)} are not declared compatible with the earlier release",
        )
    return (
        "EXPAND_ONLY",
        f"newer migration(s) {', '.join(newer)} are declared compatible with the earlier release",
    )


def _rolled_out(record: Mapping[str, Any]) -> bool:
    return any(
        s.get("stage") == "rollout" and s.get("result") in {"PASSED", "FAILED"}
        for s in cast("list[dict[str, Any]]", record.get("stages", []))
    )


def current_release(history: Sequence[Mapping[str, Any]]) -> str | None:
    """The release the environment runs now, as the records tell it."""
    for record in reversed(history):
        rollback = record.get("rollback")
        if record.get("result") == "SUCCEEDED":
            return str(record["release_id"])
        if isinstance(rollback, dict):
            back = cast("dict[str, Any]", rollback)
            if back.get("result") == "SUCCEEDED":
                return str(back["to_release_id"])
        if _rolled_out(record):
            return str(record["release_id"])
    return None


def known_good(history: Sequence[Mapping[str, Any]]) -> list[str]:
    """Releases whose latest event in this environment is a success, newest first.

    A release that was later rolled back from (by the deploy's own rollback or by an
    operator ROLLBACK) is no longer known-good until it succeeds again.
    """
    status: dict[str, tuple[int, bool]] = {}
    for index, record in enumerate(history):
        release = str(record.get("release_id"))
        if record.get("result") == "SUCCEEDED":
            status[release] = (index, True)
            origin = record.get("rollback_of_release_id")
            if record.get("operation") == "ROLLBACK" and isinstance(origin, str):
                status[origin] = (index, False)
        elif record.get("result") == "ROLLED_BACK" or _rolled_out(record):
            status[release] = (index, False)
    good = [(index, release) for release, (index, ok) in status.items() if ok]
    return [release for _, release in sorted(good, reverse=True)]


def choose_target(
    history: Sequence[Mapping[str, Any]], current: str, requested: str | None
) -> str:
    candidates = [release for release in known_good(history) if release != current]
    if requested is not None:
        if requested not in candidates:
            raise RollbackError(
                f"{requested} is not a known-good release other than the current {current};"
                f" known-good: {candidates or 'none'}"
            )
        return requested
    if not candidates:
        raise RollbackError(
            f"no known-good release other than the current {current} is recorded"
        )
    return candidates[0]


def _success_record(
    history: Sequence[Mapping[str, Any]], release_id: str
) -> Mapping[str, Any]:
    return next(
        r
        for r in reversed(history)
        if r.get("release_id") == release_id and r.get("result") == "SUCCEEDED"
    )


def rollback(
    registry: ImageRegistry,
    host: RollbackHost,
    *,
    to: str | None = None,
    environment_id: str = "integration",
    environment_class: str = "INTEGRATION",
    plan_only: bool = False,
    runtime_profile: str = "full",
    hardware_profile_id: str | None = None,
    host_name: str | None = None,
) -> Outcome:
    """Roll the environment back to a known-good release, or with ``plan_only`` only check.

    A SUCCEEDED rollback also rebuilds the EnvironmentManifest (WP-PLAT-005) for the
    target release from what the host observes, so the environment no longer names
    the release it was rolled back from. A FAILED rollback leaves it alone: the drift
    check of the next ``environment`` run reports what actually runs.
    """
    decided = host.now()
    history = host.history()
    current = current_release(history)
    if current is None:
        raise RollbackError(
            "no deployed release is recorded; there is nothing to roll back"
        )
    target_id = choose_target(history, current, to)
    manifest = host.stored_release(target_id)
    if manifest is None:
        raise RollbackError(f"the manifest of {target_id} is not stored on this host")
    known = _success_record(history, target_id)
    if fingerprint(manifest) != known.get("manifest_sha256"):
        raise RollbackError(
            f"the stored manifest of {target_id} differs from the one that SUCCEEDED"
        )
    replaced = host.stored_release(current)
    commit = str(cast("dict[str, Any]", manifest.get("source", {})).get("commit", ""))

    # --- preflight: the deploy's supply-chain checks plus schema compatibility ---------
    p_start = host.now()
    checked_out = host.checked_out_commit()
    patches = host.tree_changes()
    failures = [f"manifest: {problem}" for problem in validate_manifest(manifest)]
    if checked_out != commit:
        failures.append(
            f"the host checkout {checked_out[:12]} is not the target release commit;"
            f" run: git checkout --detach {commit}"
        )
    if patches:
        failures.append(
            f"{len(patches)} manual change(s) in the host source tree (NFR-DEP-003): {patches[:3]}"
        )
    chain: dict[str, Any] = {
        "main_derived": host.commit_on_main(commit),
        "ci_gate": "unknown",
        "digests_in_registry": False,
        "tags_trusted": False,
    }
    if not chain["main_derived"]:
        failures.append("the target release commit is not on main")
    try:
        chain["ci_gate"] = host.ci_gate_conclusion(commit) or "missing"
    except DeployError as exc:
        chain["ci_gate"] = "unreadable"
        failures.append(f"ci-gate could not be read from GitHub: {exc}")
    else:
        if chain["ci_gate"] != "success":
            failures.append(
                f"ci-gate at the target commit is {chain['ci_gate']}, not success"
            )
    references = [
        str(i["reference"])
        for i in cast("list[dict[str, Any]]", manifest.get("service_images", []))
    ]
    absent = [ref for ref in references if not host.digest_in_registry(ref)]
    chain["digests_in_registry"] = bool(references) and not absent
    if absent:
        failures.append(f"digest not found in the registry: {absent}")
    if checked_out == commit:
        verdict, why = host.schema_compatibility(manifest, replaced)
    else:
        verdict, why = (
            "UNKNOWN",
            "not checked: the host checkout is not the target release",
        )
    if verdict not in SAFE_COMPATIBILITY:
        failures.append(f"schema {verdict}: {why}")
    stages: list[dict[str, Any]] = [
        stage(
            "preflight",
            "FAILED" if failures else "PASSED",
            "; ".join(failures)
            or f"known-good {target_id}, main-derived, ci-gate green, digests present, schema {verdict}",
            p_start,
            host.now(),
        )
    ]
    if plan_only:
        plan = {
            "schema": "cap.rollback-plan/v1",
            "from_release_id": current,
            "to_release_id": target_id,
            "target_commit": commit,
            "migration_compatibility": {"verdict": verdict, "detail": why},
            "preflight": stages[0],
            "would_roll_back": not failures,
        }
        return Outcome(record=plan, exit_code=1 if failures else 0)

    if failures:
        for name in STAGES[1:]:
            stages.append(not_run(name, "preflight failed; nothing was rolled back"))
    else:
        m_start = host.now()
        stages.append(
            stage(
                "migrate",
                "SKIPPED",
                f"a rollback never reverts the schema; {verdict}: {why}",
                m_start,
                host.now(),
            )
        )
        run_rollout(host, render_override(registry, manifest), stages)
        for name in STAGES[len(stages) :]:
            stages.append(not_run(name, "an earlier stage did not pass"))
    result = (
        "SUCCEEDED"
        if all(s["result"] in {"PASSED", "SKIPPED"} for s in stages)
        else "FAILED"
    )
    finished = host.now()
    record: dict[str, Any] = {
        "schema": "cap.deployment-record/v1",
        "record_id": new_record_id(decided),
        "release_id": target_id,
        "manifest_sha256": fingerprint(manifest),
        "environment": {"id": environment_id, "class": environment_class},
        "host_source": {
            "checked_out_commit": checked_out,
            "release_commit": commit,
            "manual_patches": len(patches),
        },
        "supply_chain_verification": chain,
        "stages": stages,
        "result": result,
        "previous_release_id": current,
        "rollback": None,
        "started_at": timestamp(decided),
        "finished_at": timestamp(finished),
        "operation": "ROLLBACK",
        "rollback_of_release_id": current,
        "migration_compatibility": {"verdict": verdict, "detail": why},
        "duration_seconds": (finished - decided).total_seconds(),
    }
    problems = validate_record(record, manifest)
    if problems:
        raise DeployError(f"the rollback record would be inconsistent: {problems}")
    host.save(manifest, record)
    if result == "SUCCEEDED":
        host.save_environment(
            build_environment_manifest(
                environment_id=environment_id,
                environment_class=environment_class,
                runtime_profile=runtime_profile,
                host=host_name or socket.gethostname(),
                hardware_profile_id=hardware_profile_id,
                release=manifest,
                registry=registry,
                observed=host.observed_services(),
                unhealthy=host.unhealthy(),
                generated_at=timestamp(host.now()),
                deployment_record_id=str(record["record_id"]),
            )
        )
    return Outcome(record=record, exit_code=0 if result == "SUCCEEDED" else 1)
