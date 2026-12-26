"""Reproducible experiment runner and RunManifest binder (WP-RES-001).

Wraps WP-RES-002's protocol-freeze, split-manifest and seed governance runner
without duplicating partition/seed guards, adding versioned ExperimentDefinition
validation, ReleaseManifest/EnvironmentManifest binding, HardwareProfile capture,
non-owner CLI execution, and immutable RunManifest persistence.

FR-PLAT-010: a run may bind an accepted HardwareProfile record
(tools/profiles/records, cap.hardware-profile/v1 status ACCEPTED) whose host
check against this machine is MATCH, and a canonical WorkloadProfile. Formal
runs -- an EVALUATION/DEMO EnvironmentManifest or the FINAL_TEST partition --
refuse to start without that HardwareProfile binding; a mismatch, a
non-accepted record or an unreadable host fails closed.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import resource
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

from .baseline_runner import (
    run_ai_triage_baseline,
    run_m1_history_baselines,
    run_m2_history_baselines,
    run_rag_retrieval_baselines,
    run_scheduler_dispatch_baselines,
)
from .governance import GovernanceError, content_sha256
from .runner import ExecutionPlan, RunnerConfigurationError, run_experiment

SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"
PROFILES_DIR = Path(__file__).resolve().parents[1] / "profiles"
FORMAL_ENVIRONMENT_CLASSES = {"EVALUATION", "DEMO"}
SECRET_KEY_RE = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|private[_-]?key)", re.I
)
PROSE_KEYS = {"reason", "location", "detail"}
RUNNER_VERSION = "cap.experiment-runner/v1"


class ExperimentRunnerError(GovernanceError):
    """Raised when an experiment definition, manifest binding, or run fails."""


@dataclass(frozen=True, slots=True)
class LoadedExperimentDefinition:
    """Validated versioned ExperimentDefinition resolved against source paths."""

    id: str
    version: str
    lane: str
    dataset_version: str
    scenario_version: str
    default_partition: str
    executor_id: str
    definition_path: Path
    definition_sha256: str
    split_manifest_path: Path
    seed_set_path: Path
    protocol_freeze_path: Path
    release_manifest_path: Path
    environment_manifest_path: Path


@dataclass(frozen=True, slots=True)
class BoundManifestInfo:
    """Validated release or environment manifest identity and digest."""

    id: str
    digest: str
    record: Mapping[str, Any]


LaneExecutor = Callable[
    [ExecutionPlan, LoadedExperimentDefinition, Path], Mapping[str, Any]
]


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ExperimentRunnerError("duplicate JSON object key")
        result[key] = value
    return result


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        raw = json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=_reject_duplicate_pairs
        )
    except ExperimentRunnerError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ExperimentRunnerError(f"{label}: unreadable JSON ({exc})") from exc
    if not isinstance(raw, dict):
        raise ExperimentRunnerError(f"{label}: JSON object required")
    return raw


def _validate_schema(record: Mapping[str, Any], schema_name: str, label: str) -> None:
    try:
        schema = _load_json_object(SCHEMAS_DIR / schema_name, schema_name)
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(dict(record))
    except (SchemaError, ValidationError) as exc:
        raise ExperimentRunnerError(
            f"{label}: schema validation failed: {exc.message}"
        ) from exc


def _check_no_secrets(obj: Any, path: str = "$") -> None:
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            key_str = str(key)
            if (
                key_str not in PROSE_KEYS
                and SECRET_KEY_RE.search(key_str)
                and value is not None
                and str(value).strip()
            ):
                raise ExperimentRunnerError(
                    f"bound manifest contains forbidden secret field at {path}.{key_str}"
                )
            _check_no_secrets(value, f"{path}.{key_str}")
    elif isinstance(obj, list | tuple):
        for index, item in enumerate(obj):
            _check_no_secrets(item, f"{path}[{index}]")


def _resolve_relative_path(base_dir: Path, raw_path: str, label: str) -> Path:
    candidate = Path(raw_path)
    resolved = (
        candidate.resolve()
        if candidate.is_absolute()
        else (base_dir / candidate).resolve()
    )
    if not resolved.is_file():
        raise ExperimentRunnerError(f"{label}: file not found: {resolved}")
    return resolved


def load_experiment_definition(path: Path) -> LoadedExperimentDefinition:
    """Load, schema-validate, and digest-verify an ExperimentDefinition file."""
    resolved = path.resolve()
    record = _load_json_object(resolved, "experiment definition")
    _validate_schema(
        record, "experiment-definition.v1.schema.json", "experiment definition"
    )
    expected_digest = content_sha256(record, "definition_sha256")
    if record["definition_sha256"] != expected_digest:
        raise ExperimentRunnerError("experiment definition: definition_sha256 mismatch")

    base_dir = resolved.parent
    return LoadedExperimentDefinition(
        id=str(record["id"]),
        version=str(record["version"]),
        lane=str(record["lane"]),
        dataset_version=str(record["dataset_version"]),
        scenario_version=str(record["scenario_version"]),
        default_partition=str(record["default_partition"]),
        executor_id=str(record["executor_id"]),
        definition_path=resolved,
        definition_sha256=expected_digest,
        split_manifest_path=_resolve_relative_path(
            base_dir, str(record["split_manifest_path"]), "split_manifest_path"
        ),
        seed_set_path=_resolve_relative_path(
            base_dir, str(record["seed_set_path"]), "seed_set_path"
        ),
        protocol_freeze_path=_resolve_relative_path(
            base_dir, str(record["protocol_freeze_path"]), "protocol_freeze_path"
        ),
        release_manifest_path=_resolve_relative_path(
            base_dir, str(record["release_manifest_path"]), "release_manifest_path"
        ),
        environment_manifest_path=_resolve_relative_path(
            base_dir,
            str(record["environment_manifest_path"]),
            "environment_manifest_path",
        ),
    )


def load_bound_manifest(path: Path, *, expected_kind: str) -> BoundManifestInfo:
    """Load and verify a ReleaseManifest or EnvironmentManifest without secret leakage."""
    record = _load_json_object(path, expected_kind)
    _check_no_secrets(record)
    file_digest = hashlib.sha256(path.read_bytes()).hexdigest()

    schema_value = record.get("schema")
    if expected_kind == "release":
        if schema_value != "cap.release-manifest/v1":
            raise ExperimentRunnerError(
                "release manifest: unsupported schema (expected cap.release-manifest/v1)"
            )
        manifest_id = str(
            record.get("id")
            or record.get("release_id")
            or record.get("git_sha")
            or record.get("version")
            or ""
        ).strip()
        if not manifest_id:
            raise ExperimentRunnerError("release manifest: missing release identifier")
    elif expected_kind == "environment":
        if schema_value not in {"cap.environment-manifest/v1", "cap.environment/v1"}:
            raise ExperimentRunnerError("environment manifest: unsupported schema")
        manifest_id = str(
            record.get("id")
            or record.get("environment_id")
            or record.get("environment")
            or ""
        ).strip()
        if not manifest_id:
            raise ExperimentRunnerError(
                "environment manifest: missing environment identifier"
            )
        env_digest = record.get("content_sha256")
        if (
            env_digest is not None
            and content_sha256(record, "content_sha256") != env_digest
        ):
            raise ExperimentRunnerError("environment manifest: content_sha256 mismatch")
    else:
        raise ExperimentRunnerError(f"unsupported manifest kind: {expected_kind}")

    return BoundManifestInfo(
        id=manifest_id,
        digest=file_digest,
        record=MappingProxyType(dict(record)),
    )


def _read_total_memory_bytes() -> int | None:
    try:
        if hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if (
                isinstance(pages, int)
                and isinstance(page_size, int)
                and pages > 0
                and page_size > 0
            ):
                return pages * page_size
    except (OSError, ValueError):
        return None
    return None


def capture_hardware_profile(artifact_path: Path | None = None) -> dict[str, Any]:
    """Capture deterministic host hardware capability facts for run provenance."""
    target = (artifact_path or Path.cwd()).resolve()
    while not target.exists() and target != target.parent:
        target = target.parent
    usage = shutil.disk_usage(target)
    profile: dict[str, Any] = {
        "schema": "cap.hardware-profile/v1",
        "platform_system": platform.system() or "unknown",
        "platform_release": platform.release() or "unknown",
        "machine": platform.machine() or "unknown",
        "python_version": platform.python_version(),
        "cpu_count": max(1, os.cpu_count() or 1),
        "memory_total_bytes": _read_total_memory_bytes(),
        "disk_total_bytes": int(usage.total),
        "disk_free_bytes": int(usage.free),
    }
    profile["profile_sha256"] = content_sha256(profile, "profile_sha256")
    _validate_schema(profile, "hardware-profile.v1.schema.json", "hardware profile")
    return profile


def _profiles_module() -> Any:
    """tools/profiles/profiles.py under a private name (no sys.path collision)."""
    cached = sys.modules.get("cap_tools_profiles")
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(
        "cap_tools_profiles", PROFILES_DIR / "profiles.py"
    )
    if spec is None or spec.loader is None:
        raise ExperimentRunnerError("tools/profiles/profiles.py is not loadable")
    module = importlib.util.module_from_spec(spec)
    sys.modules["cap_tools_profiles"] = module
    spec.loader.exec_module(module)
    return module


def _profile_records(records_dir: Path | None) -> dict[str, dict[str, Any]]:
    module = _profiles_module()
    if records_dir is None:
        return module.load_records()
    return module.load_records(records_dir)


def is_formal_run(environment: Mapping[str, Any], partition: str) -> bool:
    """An EnvironmentManifest ``environment_class`` EVALUATION/DEMO, or FINAL_TEST.

    The free-form ``profile`` name is not a class and never decides this.
    """
    declared = str(environment.get("environment_class") or "").strip().upper()
    return partition == "FINAL_TEST" or declared in FORMAL_ENVIRONMENT_CLASSES


RELEASE_TOOLS_DIR = Path(__file__).resolve().parents[1] / "release" / "src"


def _release_tools() -> tuple[Any, Any]:
    """cap_release's ReleaseManifest and EnvironmentManifest validators."""
    if str(RELEASE_TOOLS_DIR) not in sys.path:
        sys.path.append(str(RELEASE_TOOLS_DIR))
    try:
        manifest = importlib.import_module("cap_release.manifest")
        environment = importlib.import_module("cap_release.environment")
    except ImportError as error:
        raise ExperimentRunnerError(
            f"release tooling unavailable for formal binding: {error}"
        ) from error
    return manifest, environment


NEGATIVE_SUITE_SCRIPT_DIR = Path(__file__).resolve().parents[2] / "ci" / "scripts"


def bind_security_negative_report(
    report_path: Path | None, *, code_revision: str
) -> dict[str, Any]:
    """WP-SEC-008: a formal campaign runs only after the negative suite PASSed here.

    The report must be a PASS of the current ``ci/security/negative_suite.json``
    produced from a clean tree at exactly the code revision being run.
    """
    if report_path is None:
        raise ExperimentRunnerError(
            "formal run requires a security negative suite report "
            "(ci/scripts/security_negative_suite.py run --report ...)"
        )
    if str(NEGATIVE_SUITE_SCRIPT_DIR) not in sys.path:
        sys.path.append(str(NEGATIVE_SUITE_SCRIPT_DIR))
    try:
        suite = importlib.import_module("security_negative_suite")
    except ImportError as error:
        raise ExperimentRunnerError(
            f"security negative suite tooling unavailable: {error}"
        ) from error
    try:
        raw = report_path.read_bytes()
        report = json.loads(raw)
    except (OSError, ValueError) as error:
        raise ExperimentRunnerError(
            f"security negative suite report unreadable: {type(error).__name__}"
        ) from error
    if not isinstance(report, dict):
        raise ExperimentRunnerError("security negative suite report is not an object")
    problems = suite.verify_report(report, commit=code_revision)
    if problems:
        raise ExperimentRunnerError(
            "security negative suite report does not allow a formal run: "
            + "; ".join(problems)
        )
    return {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "commit": code_revision,
        "verdict": "PASS",
        "attempts": int(report["attempts"]),
        "refused": int(report["refused"]),
    }


def formal_binding_problems(
    release: Mapping[str, Any],
    environment: Mapping[str, Any],
    *,
    code_revision: str,
    working_tree_clean: bool | None,
    hardware_profile_id: str | None,
) -> list[str]:
    """Every reason a formal run is not bound to an exact release and environment.

    FR-PLAT-010: the ReleaseManifest must be a valid digest-pinned release of the
    code being run (clean tree), and the EnvironmentManifest must be an EVALUATION
    or DEMO environment that runs exactly that release, healthy, on the bound
    HardwareProfile.
    """
    manifest_tools, environment_tools = _release_tools()
    release = json.loads(json.dumps(dict(release)))
    environment = json.loads(json.dumps(dict(environment)))
    problems = [
        f"release manifest: {item}"
        for item in manifest_tools.validate_manifest(release)
    ]
    source = release.get("source")
    commit = source.get("commit") if isinstance(source, Mapping) else None
    if commit != code_revision:
        problems.append(
            f"code revision {code_revision} is not the release commit {commit}"
        )
    if working_tree_clean is not True:
        problems.append("the working tree is not clean")
    problems += [
        f"environment manifest: {item}"
        for item in environment_tools.validate_environment_manifest(
            environment, release
        )
    ]
    if environment.get("environment_class") not in FORMAL_ENVIRONMENT_CLASSES:
        problems.append("environment class is not EVALUATION or DEMO")
    target = environment.get("execution_target")
    bound = target.get("hardware_profile_id") if isinstance(target, Mapping) else None
    if bound != hardware_profile_id:
        problems.append(
            f"environment runs on HardwareProfile {bound}, run binds {hardware_profile_id}"
        )
    health = environment.get("health")
    if not isinstance(health, Mapping) or health.get("status") != "HEALTHY":
        problems.append("environment health is not HEALTHY")
    return problems


def bind_hardware_profile(
    profile_id: str,
    *,
    records_dir: Path | None = None,
    observe: Callable[[], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Bind an ACCEPTED HardwareProfile record whose host check is MATCH."""
    records = _profile_records(records_dir)
    record = records.get(profile_id)
    if record is None or record.get("schema") != "cap.hardware-profile/v1":
        raise ExperimentRunnerError(
            f"hardware profile {profile_id}: not a profile record"
        )
    if record.get("status") != "ACCEPTED":
        raise ExperimentRunnerError(f"hardware profile {profile_id}: not ACCEPTED")
    module = _profiles_module()
    try:
        observed = observe() if observe is not None else module.observe_host()
        mismatches, drift = module.compare_host(record, observed)
    except Exception as exc:  # noqa: BLE001 - an unreadable host is never MATCH
        raise ExperimentRunnerError(
            f"hardware profile {profile_id}: host check UNKNOWN ({type(exc).__name__})"
        ) from exc
    if mismatches:
        raise ExperimentRunnerError(
            f"hardware profile {profile_id}: host MISMATCH ({'; '.join(mismatches)})"
        )
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"))
    return {
        "id": profile_id,
        "record_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "host_check": "MATCH",
        "drift": list(drift),
    }


def bind_workload_profile(profile_id: str, *, records_dir: Path | None = None) -> str:
    record = _profile_records(records_dir).get(profile_id)
    if (
        record is None
        or record.get("schema") != "cap.workload-profile/v1"
        or record.get("status") != "CANONICAL"
    ):
        raise ExperimentRunnerError(
            f"workload profile {profile_id}: not a canonical record"
        )
    return profile_id


def _git_provenance(repo_root: Path | None) -> tuple[str, bool | None]:
    if repo_root is None:
        return "UNKNOWN", None
    try:
        sha = subprocess.check_output(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        dirty = subprocess.check_output(
            ["git", "-C", str(repo_root), "status", "--porcelain"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return (sha or "UNKNOWN"), (len(dirty) == 0)
    except (OSError, subprocess.SubprocessError):
        return "UNKNOWN", None


def _development_smoke_executor(
    plan: ExecutionPlan,
    definition: LoadedExperimentDefinition,
    run_dir: Path,
) -> Mapping[str, Any]:
    """Deterministic non-FINAL dry-run executor validating plan handoff."""
    summary = {
        "schema": "cap.experiment-smoke-summary/v1",
        "experiment_definition_id": plan.experiment_definition_id,
        "lane": definition.lane,
        "partition": plan.partition,
        "seed_count": len(plan.seeds),
        "seeds": list(plan.seeds),
        "baseline_definitions": list(plan.baseline_definitions),
        "primary_metrics": list(plan.primary_metrics),
        "hard_gates": list(plan.hard_gates),
        "dry_run": True,
    }
    artifact = run_dir / "lane-summary.json"
    encoded = json.dumps(summary, indent=2, sort_keys=True).encode("utf-8")
    with artifact.open("xb") as handle:
        handle.write(encoded)
    return {
        "summary_sha256": hashlib.sha256(encoded).hexdigest(),
        "artifact_files": ["lane-summary.json"],
        "seed_count": len(plan.seeds),
        "dry_run": True,
    }


BASELINE_EXECUTOR_IDS = frozenset(
    {
        "scheduler-dispatch-baselines",
        "ai-triage-baseline",
        "m1-history-baselines",
    }
)


BUILTIN_EXECUTORS: Mapping[str, LaneExecutor] = MappingProxyType(
    {
        "development-smoke": _development_smoke_executor,
        "calibration-dry-run": _development_smoke_executor,
        "baseline-dry-run": _development_smoke_executor,
        "scheduler-dispatch-baselines": run_scheduler_dispatch_baselines,
        "ai-triage-baseline": run_ai_triage_baseline,
        "m1-history-baselines": run_m1_history_baselines,
        "m2-history-baselines": run_m2_history_baselines,
        "rag-retrieval-baselines": run_rag_retrieval_baselines,
    }
)


def execute_experiment_definition(
    definition_path: Path,
    *,
    output_dir: Path,
    partition_override: str | None = None,
    run_id: str | None = None,
    executor: LaneExecutor | None = None,
    executor_registry: Mapping[str, LaneExecutor] | None = None,
    allow_final_evaluation: bool = False,
    repo_root: Path | None = None,
    hardware_profile_id: str | None = None,
    workload_profile_id: str | None = None,
    profile_records_dir: Path | None = None,
    host_observer: Callable[[], Mapping[str, Any]] | None = None,
    security_negative_report: Path | None = None,
) -> dict[str, Any]:
    """Validate protocol/manifests, execute lane callable, and emit immutable RunManifest."""
    definition = load_experiment_definition(definition_path)
    release = load_bound_manifest(
        definition.release_manifest_path, expected_kind="release"
    )
    environment = load_bound_manifest(
        definition.environment_manifest_path, expected_kind="environment"
    )
    partition = partition_override or definition.default_partition
    if partition == "FINAL_TEST" and not allow_final_evaluation:
        raise ExperimentRunnerError(
            "FINAL_TEST partition execution is disabled without explicit FINAL_EVALUATION authorization"
        )

    if is_formal_run(environment.record, partition) and not hardware_profile_id:
        raise ExperimentRunnerError(
            "formal EVALUATION/DEMO/FINAL_TEST run requires an accepted HardwareProfile binding"
        )
    hardware_binding = (
        bind_hardware_profile(
            hardware_profile_id, records_dir=profile_records_dir, observe=host_observer
        )
        if hardware_profile_id
        else None
    )
    if is_formal_run(environment.record, partition):
        formal_revision, formal_clean = _git_provenance(repo_root)
        refused = formal_binding_problems(
            release.record,
            environment.record,
            code_revision=formal_revision,
            working_tree_clean=formal_clean,
            hardware_profile_id=hardware_profile_id,
        )
        if refused:
            raise ExperimentRunnerError(
                "formal run is not bound to an exact release and environment: "
                + "; ".join(refused)
            )
        negative_binding: dict[str, Any] | None = bind_security_negative_report(
            security_negative_report, code_revision=formal_revision
        )
    else:
        negative_binding = None
    workload = (
        bind_workload_profile(workload_profile_id, records_dir=profile_records_dir)
        if workload_profile_id
        else None
    )

    registry = executor_registry if executor_registry is not None else BUILTIN_EXECUTORS
    selected_executor = (
        executor if executor is not None else registry.get(definition.executor_id)
    )
    if selected_executor is None:
        raise ExperimentRunnerError(
            f"unknown experiment executor_id: {definition.executor_id}"
        )

    resolved_run_id = (
        run_id.strip()
        if isinstance(run_id, str) and run_id.strip()
        else f"run-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    )
    run_dir = output_dir.resolve() / resolved_run_id
    manifest_path = run_dir / "run-manifest.json"
    if manifest_path.exists():
        raise ExperimentRunnerError(
            f"immutable RunManifest already exists for run_id={resolved_run_id}"
        )

    run_dir.mkdir(parents=True, exist_ok=True)
    hardware = capture_hardware_profile(run_dir)
    code_revision, working_tree_clean = _git_provenance(repo_root)
    started_at = datetime.now(UTC).isoformat()
    perf_start = time.perf_counter()
    ru_start = resource.getrusage(resource.RUSAGE_SELF)

    status = "SUCCEEDED"
    outputs: dict[str, Any] = {}
    error_record: dict[str, str] | None = None
    captured_plan: list[ExecutionPlan] = []
    caught_error: Exception | None = None

    def _adapter(plan: ExecutionPlan) -> Any:
        captured_plan.append(plan)
        return selected_executor(plan, definition, run_dir)

    try:
        raw_outputs = run_experiment(
            split_manifest_path=definition.split_manifest_path,
            seed_set_path=definition.seed_set_path,
            protocol_freeze_path=definition.protocol_freeze_path,
            experiment_definition_id=definition.id,
            dataset_version=definition.dataset_version,
            scenario_version=definition.scenario_version,
            partition=partition,
            executor=_adapter,
        )
        if isinstance(raw_outputs, Mapping):
            outputs = {str(k): v for k, v in raw_outputs.items()}
        elif raw_outputs is not None:
            outputs = {"result": raw_outputs}
    except Exception as exc:
        status = "FAILED"
        caught_error = exc
        error_record = {
            "error_type": type(exc).__name__,
            "message": str(exc)[:500],
        }

    completed_at = datetime.now(UTC).isoformat()
    ru_end = resource.getrusage(resource.RUSAGE_SELF)
    wall_clock_seconds = max(0.0, round(time.perf_counter() - perf_start, 6))
    cpu_user_seconds = max(0.0, round(ru_end.ru_utime - ru_start.ru_utime, 6))
    cpu_system_seconds = max(0.0, round(ru_end.ru_stime - ru_start.ru_stime, 6))
    peak_rss_bytes = max(0, int(ru_end.ru_maxrss) * 1024)
    plan_ref = captured_plan[0] if captured_plan else None
    manifest: dict[str, Any] = {
        "schema": "cap.run-manifest/v1",
        "run_id": resolved_run_id,
        "experiment_definition_id": definition.id,
        "experiment_definition_version": definition.version,
        "experiment_definition_sha256": definition.definition_sha256,
        "lane": definition.lane,
        "executor_id": definition.executor_id,
        "partition": partition,
        "dataset_version": definition.dataset_version,
        "scenario_version": definition.scenario_version,
        "split_manifest_id": plan_ref.split_manifest_id if plan_ref else "UNVALIDATED",
        "seed_set_id": plan_ref.seed_set_id if plan_ref else "UNVALIDATED",
        "seeds": list(plan_ref.seeds) if plan_ref else [0],
        "protocol_freeze_id": plan_ref.protocol_freeze_id
        if plan_ref
        else "UNVALIDATED",
        "protocol_freeze_version": (
            plan_ref.protocol_freeze_version if plan_ref else "0.0.0"
        ),
        "protocol_sha256": plan_ref.protocol_sha256 if plan_ref else ("0" * 64),
        "release_manifest_id": release.id,
        "release_manifest_sha256": release.digest,
        "environment_manifest_id": environment.id,
        "environment_manifest_sha256": environment.digest,
        "code_revision": code_revision,
        "working_tree_clean": working_tree_clean,
        "hardware_profile": hardware,
        "status": status,
        "started_at": started_at,
        "completed_at": completed_at,
        "outputs": outputs,
        "error": error_record,
    }
    if hardware_binding is not None:
        manifest["hardware_profile_binding"] = hardware_binding
    if workload is not None:
        manifest["workload_profile"] = workload
    if negative_binding is not None:
        manifest["security_negative_report"] = negative_binding
    manifest["manifest_sha256"] = content_sha256(manifest, "manifest_sha256")
    _validate_schema(manifest, "run-manifest.v1.schema.json", "run manifest")
    manifest_bytes = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8")
    with manifest_path.open("xb") as handle:
        handle.write(manifest_bytes)

    if (
        definition.executor_id in BASELINE_EXECUTOR_IDS
        or "baseline_definition_id" in outputs
    ) and partition in {"DEVELOPMENT", "CALIBRATION"}:
        evidence_refs = [
            {
                "path": "run-manifest.json",
                "sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                "bytes": len(manifest_bytes),
            }
        ]
        raw_refs = outputs.get("evidence_refs", [])
        if isinstance(raw_refs, list):
            for item in raw_refs:
                if isinstance(item, Mapping):
                    evidence_refs.append(dict(item))
        baseline_record: dict[str, Any] = {
            "schema": "cap.baseline-run/v1",
            "baseline_run_id": f"bl-{resolved_run_id}",
            "baseline_definition_id": str(
                outputs.get("baseline_definition_id") or definition.id
            ),
            "baseline_definition_version": str(
                outputs.get("baseline_definition_version") or definition.version
            ),
            "baseline_category": str(outputs.get("baseline_category") or "BASELINE"),
            "comparator_class": str(
                outputs.get("comparator_class") or "LOCAL_BASELINE"
            ),
            "experiment_definition_id": definition.id,
            "run_manifest_id": resolved_run_id,
            "run_manifest_sha256": manifest["manifest_sha256"],
            "dataset_version": definition.dataset_version,
            "scenario_version": definition.scenario_version,
            "split_manifest_id": manifest["split_manifest_id"],
            "seed_set_id": manifest["seed_set_id"],
            "seeds": manifest["seeds"],
            "partition": partition,
            "environment_id": environment.id,
            "release_manifest_id": release.id,
            "hardware_profile": hardware,
            "started_at": started_at,
            "completed_at": completed_at,
            "resource_usage": {
                "wall_clock_seconds": wall_clock_seconds,
                "cpu_user_seconds": cpu_user_seconds,
                "cpu_system_seconds": cpu_system_seconds,
                "peak_rss_bytes": peak_rss_bytes,
                "tokens_used": int(outputs.get("tokens_used", 0)),
                "api_spend_usd": float(outputs.get("api_spend_usd", 0.0)),
            },
            "metric_results": dict(outputs.get("metric_results", {})),
            "status": status,
            "error": error_record,
            "evidence_refs": evidence_refs,
        }
        baseline_record["baseline_run_sha256"] = content_sha256(
            baseline_record, "baseline_run_sha256"
        )
        _validate_schema(baseline_record, "baseline-run.v1.schema.json", "baseline run")
        with (run_dir / "baseline-run.json").open("xb") as handle:
            handle.write(
                json.dumps(baseline_record, indent=2, sort_keys=True).encode("utf-8")
            )

    if caught_error is not None and error_record is not None:
        raise ExperimentRunnerError(
            f"experiment run failed ({error_record['error_type']}): {error_record['message']}"
        ) from caught_error
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    hw_p = sub.add_parser(
        "hardware-profile", help="Print captured HardwareProfile JSON."
    )
    hw_p.add_argument("--path", type=Path, default=None)

    val_p = sub.add_parser(
        "validate-definition",
        help="Validate an ExperimentDefinition and linked manifests.",
    )
    val_p.add_argument("--definition", type=Path, required=True)

    run_p = sub.add_parser(
        "run",
        help="Execute a non-FINAL experiment definition and write an immutable RunManifest.",
    )
    run_p.add_argument("--definition", type=Path, required=True)
    run_p.add_argument("--output-dir", type=Path, required=True)
    run_p.add_argument(
        "--partition", choices=["DEVELOPMENT", "CALIBRATION"], default=None
    )
    run_p.add_argument("--run-id", default=None)
    run_p.add_argument("--repo-root", type=Path, default=None)
    run_p.add_argument(
        "--hardware-profile",
        default=None,
        help="accepted HardwareProfile record id (required for EVALUATION/DEMO)",
    )
    run_p.add_argument("--workload-profile", default=None)
    run_p.add_argument(
        "--security-negative-report",
        type=Path,
        default=None,
        help="PASS report of ci/scripts/security_negative_suite.py at this revision"
        " (required for EVALUATION/DEMO)",
    )

    args = parser.parse_args(argv)
    try:
        if args.command == "hardware-profile":
            print(
                json.dumps(
                    capture_hardware_profile(args.path), indent=2, sort_keys=True
                )
            )
            return 0
        if args.command == "validate-definition":
            defn = load_experiment_definition(args.definition)
            rel = load_bound_manifest(
                defn.release_manifest_path, expected_kind="release"
            )
            env = load_bound_manifest(
                defn.environment_manifest_path, expected_kind="environment"
            )
            print(
                json.dumps(
                    {
                        "state": "VALID",
                        "experiment_definition_id": defn.id,
                        "definition_sha256": defn.definition_sha256,
                        "release_manifest_id": rel.id,
                        "environment_manifest_id": env.id,
                    },
                    indent=2,
                    sort_keys=True,
                )
            )
            return 0
        if args.command == "run":
            manifest = execute_experiment_definition(
                args.definition,
                output_dir=args.output_dir,
                partition_override=args.partition,
                run_id=args.run_id,
                repo_root=args.repo_root,
                hardware_profile_id=args.hardware_profile,
                workload_profile_id=args.workload_profile,
                security_negative_report=args.security_negative_report,
            )
            print(json.dumps(manifest, indent=2, sort_keys=True))
            return 0
    except (ExperimentRunnerError, RunnerConfigurationError) as exc:
        print(json.dumps({"state": "ERROR", "error": str(exc)}), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
