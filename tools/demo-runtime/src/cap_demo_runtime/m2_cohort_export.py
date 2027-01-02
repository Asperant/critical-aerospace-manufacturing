"""Generate and verify independent canonical Core-bound M2 v3 history cohorts (CHG-151)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from manufacturing_simulator.scenario_library import (
    SEED_SET_REGISTRY,
    ScenarioLibraryError,
    SeedSet,
)
from manufacturing_simulator.serialization import canonical_bytes

from . import core_history_export
from .core_history_export_cli import write_bundle
from .core_identity import CoreIdentitySnapshotHttpSource
from .export_telemetry import observed_export
from .history_seed import (
    DEFAULT_INDEPENDENT_HISTORY_COHORTS,
    DEFAULT_M2_TARDINESS_COHORTS,
    IndependentHistoryCohortSpec,
    M2TardinessCohortSpec,
)
from .service_auth import simulator_identity_core_credentials

COMPONENT_HISTORY_PROFILE = "component-history"
TARDINESS_COHORT_PROFILE = "m2-tardiness-cohort"
M2CohortSpec = IndependentHistoryCohortSpec | M2TardinessCohortSpec
_PROFILE_EXPORTERS = {
    COMPONENT_HISTORY_PROFILE: (
        core_history_export.export_core_bound_component_history
    ),
    TARDINESS_COHORT_PROFILE: (
        core_history_export.export_core_bound_m2_tardiness_cohort
    ),
}


class CohortLineageOverlapError(ValueError):
    """Raised when independent M2 exports violate lineage isolation or BOUND binding."""


def _bundle_digests(bundle: Mapping[str, Any]) -> tuple[str, str]:
    records = bundle.get("records")
    if not isinstance(records, list) or not records:
        raise CohortLineageOverlapError("cohort export contains no records")
    manifest = {key: value for key, value in bundle.items() if key != "records"}
    manifest_sha = hashlib.sha256(canonical_bytes(manifest) + b"\n").hexdigest()
    event_sha = hashlib.sha256(
        b"".join(canonical_bytes(dict(item)) + b"\n" for item in records)
    ).hexdigest()
    return manifest_sha, event_sha


@dataclass(frozen=True, slots=True)
class ExportedCohortRecord:
    """Immutable metadata and bundle for one independent Core-bound cohort."""

    spec: M2CohortSpec
    manifest_sha256: str
    event_history_sha256: str
    simulation_run_ids: tuple[str, ...]
    lot_ids: tuple[str, ...]
    component_ids: tuple[str, ...]
    bundle: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class IndependentCohortExportReport:
    """Cross-export verification summary proving disjoint canonical lineages."""

    world_id: str
    branch_id: str
    seed_set_id: str
    seed_set_version: str
    cohort_count: int
    lineage_group_count: int
    lineage_overlap_detected: bool
    cohorts: tuple[ExportedCohortRecord, ...]

    def to_manifest_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "cap.m2-independent-cohort-manifest/v1",
            "world_id": self.world_id,
            "branch_id": self.branch_id,
            "seed_set_id": self.seed_set_id,
            "seed_set_version": self.seed_set_version,
            "cohort_count": self.cohort_count,
            "lineage_group_count": self.lineage_group_count,
            "lineage_overlap_detected": self.lineage_overlap_detected,
            "cohorts": [
                {
                    "slug": item.spec.slug,
                    "cohort_index": item.spec.cohort_index,
                    "order_id": item.spec.order_id,
                    "lot_ids": list(item.lot_ids),
                    "component_ids": list(item.component_ids),
                    "manifest_sha256": item.manifest_sha256,
                    "event_history_sha256": item.event_history_sha256,
                    "simulation_run_ids": list(item.simulation_run_ids),
                    "core_binding_status": item.bundle["core_binding_status"],
                    "provenance_class": item.bundle["provenance_class"],
                    "oracle_data_included": item.bundle["oracle_data_included"],
                }
                for item in self.cohorts
            ],
        }


def verify_disjoint_cohort_exports(
    exported: Sequence[tuple[M2CohortSpec, Mapping[str, Any]]],
    *,
    expected_world_id: str,
    expected_branch_id: str,
    seed_set: SeedSet,
    minimum_cohorts: int = 5,
) -> IndependentCohortExportReport:
    """Validate BOUND provenance and zero canonical lineage overlap across exports."""
    if len(exported) < minimum_cohorts:
        raise CohortLineageOverlapError(
            f"at least {minimum_cohorts} independent cohorts are required, got {len(exported)}"
        )

    seen_hashes: set[tuple[str, str]] = set()
    seen_run_ids: set[str] = set()
    seen_families: set[str] = set()
    seen_routes: set[str] = set()
    seen_lots: set[str] = set()
    seen_components: set[str] = set()
    records_out: list[ExportedCohortRecord] = []

    for spec, bundle in exported:
        if (
            bundle.get("schema_version") != "simulator.operational-history-export.v3"
            or bundle.get("provenance_class") != "SYNTHETIC"
            or bundle.get("oracle_data_included") is not False
            or bundle.get("core_binding_status") != "BOUND"
        ):
            raise CohortLineageOverlapError(
                f"cohort {spec.order_id} export is not a BOUND SYNTHETIC non-Oracle v3 export"
            )
        manifest_sha, event_sha = _bundle_digests(bundle)
        if (manifest_sha, event_sha) in seen_hashes:
            raise CohortLineageOverlapError(
                f"duplicate manifest/event digest pair detected for cohort {spec.order_id}"
            )
        seen_hashes.add((manifest_sha, event_sha))

        runs = bundle.get("runs")
        if not isinstance(runs, list) or not runs:
            raise CohortLineageOverlapError(f"cohort {spec.order_id} has no runs")
        bundle_run_ids: list[str] = []
        for run in runs:
            if not isinstance(run, Mapping):
                raise CohortLineageOverlapError("invalid run entry in bundle")
            if (
                run.get("world_id") != expected_world_id
                or run.get("branch_id") != expected_branch_id
                or run.get("canonical_binding_status") != "BOUND"
            ):
                raise CohortLineageOverlapError(
                    f"cohort {spec.order_id} run binding mismatch"
                )
            run_id = run.get("simulation_run_id")
            if not isinstance(run_id, str) or not run_id or run_id in seen_run_ids:
                raise CohortLineageOverlapError(
                    f"duplicate or invalid simulation_run_id {run_id!r}"
                )
            seen_run_ids.add(run_id)
            bundle_run_ids.append(run_id)

        bundle_lots: set[str] = set()
        bundle_components: set[str] = set()
        bundle_families: set[str] = set()
        bundle_routes: set[str] = set()
        process_completed_bound = 0
        for rec in bundle["records"]:
            refs = rec.get("canonical_references")
            event = rec.get("event")
            if not isinstance(refs, Mapping) or not isinstance(event, Mapping):
                raise CohortLineageOverlapError(
                    "record missing canonical_references or event"
                )
            if event.get("kind") == "PROCESS_COMPLETED":
                if refs.get("binding_status") != "BOUND":
                    raise CohortLineageOverlapError(
                        f"PROCESS_COMPLETED record is not BOUND in cohort {spec.order_id}"
                    )
                comp = refs.get("serialized_component")
                lot = refs.get("lot")
                fam = refs.get("product_family")
                route = refs.get("route")
                for ref_name, ref_obj in (
                    ("lot", lot),
                    ("serialized_component", comp),
                    ("product_family", fam),
                    ("route", route),
                ):
                    if not isinstance(ref_obj, Mapping) or not isinstance(
                        ref_obj.get("id"), str
                    ):
                        raise CohortLineageOverlapError(
                            f"PROCESS_COMPLETED missing canonical {ref_name} id"
                        )
                assert isinstance(lot, Mapping) and isinstance(comp, Mapping)
                assert isinstance(fam, Mapping) and isinstance(route, Mapping)
                bundle_lots.add(str(lot["id"]))
                bundle_components.add(str(comp["id"]))
                bundle_families.add(str(fam["id"]))
                bundle_routes.add(str(route["id"]))
                process_completed_bound += 1
        if process_completed_bound == 0:
            raise CohortLineageOverlapError(
                f"cohort {spec.order_id} has zero BOUND PROCESS_COMPLETED records"
            )
        if (
            bundle_lots & seen_lots
            or bundle_components & seen_components
            or bundle_families & seen_families
            or bundle_routes & seen_routes
        ):
            raise CohortLineageOverlapError(
                f"canonical lineage overlap detected for cohort {spec.order_id}"
            )
        seen_lots.update(bundle_lots)
        seen_components.update(bundle_components)
        seen_families.update(bundle_families)
        seen_routes.update(bundle_routes)
        records_out.append(
            ExportedCohortRecord(
                spec=spec,
                manifest_sha256=manifest_sha,
                event_history_sha256=event_sha,
                simulation_run_ids=tuple(bundle_run_ids),
                lot_ids=tuple(sorted(bundle_lots)),
                component_ids=tuple(sorted(bundle_components)),
                bundle=bundle,
            )
        )

    return IndependentCohortExportReport(
        world_id=expected_world_id,
        branch_id=expected_branch_id,
        seed_set_id=seed_set.seed_set_id,
        seed_set_version=seed_set.version,
        cohort_count=len(records_out),
        lineage_group_count=len(records_out),
        lineage_overlap_detected=False,
        cohorts=tuple(records_out),
    )


def export_independent_m2_cohort_bundles(
    seed_set: SeedSet,
    *,
    world_id: str,
    branch_id: str,
    source: core_history_export.IdentitySnapshotQueryPort,
    cohorts: Sequence[M2CohortSpec] = DEFAULT_INDEPENDENT_HISTORY_COHORTS,
    minimum_cohorts: int = 5,
    profile: str = COMPONENT_HISTORY_PROFILE,
) -> IndependentCohortExportReport:
    """Export and verify multiple disjoint Core-bound v3 history bundles."""
    export_cohort = _PROFILE_EXPORTERS.get(profile)
    if export_cohort is None:
        raise ScenarioLibraryError(f"unknown M2 cohort profile {profile!r}")
    exported: list[tuple[M2CohortSpec, Mapping[str, Any]]] = []
    seen_orders: set[str] = set()
    for spec in cohorts:
        if spec.order_id in seen_orders:
            raise CohortLineageOverlapError(
                f"duplicate cohort order_id {spec.order_id}"
            )
        seen_orders.add(spec.order_id)
        bundle = export_cohort(
            seed_set,
            core_order_id=spec.order_id,
            world_id=world_id,
            branch_id=branch_id,
            source=source,
        )
        exported.append((spec, bundle))
    return verify_disjoint_cohort_exports(
        exported,
        expected_world_id=world_id,
        expected_branch_id=branch_id,
        seed_set=seed_set,
        minimum_cohorts=minimum_cohorts,
    )


def write_independent_cohort_bundles(
    report: IndependentCohortExportReport, output_root: Path
) -> Path:
    """Write every verified cohort bundle and top-level manifest immutably (no overwrite)."""
    output_root.mkdir(parents=True, exist_ok=True)
    for item in report.cohorts:
        write_bundle(dict(item.bundle), output_root / item.spec.slug)
    summary_path = output_root / "cohort-manifest.json"
    summary_bytes = (
        json.dumps(report.to_manifest_dict(), sort_keys=True, indent=2).encode("utf-8")
        + b"\n"
    )
    with summary_path.open("xb") as stream:
        stream.write(summary_bytes)
    return summary_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed-set-id", default="operational-development")
    parser.add_argument("--seed-set-version", default="1.0.0")
    parser.add_argument("--branch-id", default="PRIMARY")
    parser.add_argument(
        "--world-id", default=os.environ.get("CAP_WORLD_ID", "DEMO-WORLD")
    )
    parser.add_argument(
        "--core-url", default=os.environ.get("CAP_CORE_URL", "http://demo-core:8081")
    )
    parser.add_argument("--cohort-count", type=int, default=10)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument(
        "--profile",
        choices=tuple(_PROFILE_EXPORTERS),
        default=COMPONENT_HISTORY_PROFILE,
        help=(
            "history scenario to export (default: %(default)s). "
            f"{TARDINESS_COHORT_PROFILE} configures synthetic lot due dates and "
            "needs at least three Core lots, each with serialized components, "
            "in every selected order"
        ),
    )
    args = parser.parse_args()
    available_cohorts: Sequence[M2CohortSpec] = (
        DEFAULT_M2_TARDINESS_COHORTS
        if args.profile == TARDINESS_COHORT_PROFILE
        else DEFAULT_INDEPENDENT_HISTORY_COHORTS
    )
    if args.cohort_count < 5 or args.cohort_count > len(available_cohorts):
        parser.error("cohort-count must be between 5 and 10")
    with observed_export("m2_cohort") as observation:
        seed_set = SEED_SET_REGISTRY.get(args.seed_set_id, args.seed_set_version)
        source = CoreIdentitySnapshotHttpSource(
            core_url=args.core_url, tokens=simulator_identity_core_credentials()
        )
        try:
            report = export_independent_m2_cohort_bundles(
                seed_set,
                world_id=args.world_id,
                branch_id=args.branch_id,
                source=source,
                cohorts=available_cohorts[: args.cohort_count],
                profile=args.profile,
            )
            observation.event_count = sum(
                len(item.bundle["records"]) for item in report.cohorts
            )
            summary_path = write_independent_cohort_bundles(report, args.output_root)
        except (ScenarioLibraryError, OSError, ValueError, RuntimeError) as exc:
            parser.error(str(exc))
        finally:
            source.close()
    print(
        json.dumps(
            {
                "output_root": str(args.output_root),
                "cohort_manifest": str(summary_path),
                "cohort_count": report.cohort_count,
                "lineage_group_count": report.lineage_group_count,
                "lineage_overlap_detected": report.lineage_overlap_detected,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
