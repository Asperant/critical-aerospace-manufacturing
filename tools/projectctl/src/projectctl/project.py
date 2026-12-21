"""Unified offline view. No persistent management or execution state."""

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from .control_plane import ControlItem

from .diagnostics import Diagnostic, ordered
from .enums import Severity
from .loader import load
from .parsers.wbs import Catalog
from .rendering import summary
from .validators.dependencies import hard_cycle, validate_dependencies
from .validators.requirements import validate_requirements
from .validators.schedule import validate_schedule
from .validators.wbs import validate

PARSER_VERSION = "offline-project-v1"


@dataclass
class ProjectModel:
    catalog: Catalog
    source_manifest: dict[str, str]
    control_items: list["ControlItem"] = field(default_factory=list)
    governance_diagnostics: list[Diagnostic] = field(default_factory=list)

    def diagnostics(self) -> list[Diagnostic]:
        result = validate(self.catalog) + self.governance_diagnostics
        if self.catalog.schedule is not None:
            result.extend(validate_schedule(self.catalog, self.catalog.schedule))
        if self.catalog.dependencies is not None:
            result.extend(validate_dependencies(self.catalog.dependencies))
            nodes = {n.id for n in self.catalog.dependencies.nodes}
            edges = {e.id for e in self.catalog.dependencies.edges}
            for wp in self.catalog.work_packages:
                for identity, known in [(r, nodes) for r in wp.readiness_refs or []] + [
                    (r, edges) for r in wp.dependency_refs or []
                ]:
                    if identity not in known:
                        result.append(
                            Diagnostic(
                                code="WBS_DEPENDENCY_REFERENCE",
                                severity=Severity.ERROR,
                                message=f"Unknown dependency/readiness identity: {identity}",
                                record_id=wp.id,
                                source=wp.provenance,
                            )
                        )
        if self.catalog.requirements is not None:
            result.extend(
                validate_requirements(self.catalog, self.catalog.requirements)
            )
        return ordered(result)

    def summary(self) -> dict:
        c = self.catalog
        payload = summary(c, self.diagnostics())
        payload.update(parser=PARSER_VERSION, source_manifest=self.source_manifest)
        if c.schedule:
            scheduled = {
                wp for cycle in c.schedule.cycles for wp in cycle.work_package_ids
            }
            payload.update(
                cycle_count=len(c.schedule.cycles),
                milestone_count=len(c.schedule.milestones),
                scheduled_wp_count=len(scheduled),
                unscheduled_wp_ids=sorted(
                    {wp.id for wp in c.work_packages} - scheduled
                ),
            )
        if c.dependencies:
            payload.update(
                dependency_node_count=len(c.dependencies.nodes),
                dependency_edge_count=len(c.dependencies.edges),
                hard_edge_count=sum(e.blocking for e in c.dependencies.edges),
                soft_edge_count=sum(not e.blocking for e in c.dependencies.edges),
                hard_cycle_count=int(hard_cycle(c.dependencies.edges) is not None),
            )
        if c.requirements:
            payload.update(
                requirement_count=len(c.requirements.requirements),
                fr_count=sum(r.kind == "FR" for r in c.requirements.requirements),
                nfr_count=sum(r.kind == "NFR" for r in c.requirements.requirements),
            )
        return payload

    def snapshot(self) -> dict:
        c = self.catalog
        return {
            "source": c.source_path,
            "parser_version": PARSER_VERSION,
            "source_manifest": self.source_manifest,
            "execution_status": "UNAVAILABLE (documentation only)",
            "capability_areas": [a.model_dump(mode="json") for a in c.capability_areas],
            "work_packages": [wp.model_dump(mode="json") for wp in c.work_packages],
            "schedule": c.schedule.model_dump(mode="json") if c.schedule else None,
            "dependency_nodes": [
                n.model_dump(mode="json") for n in c.dependencies.nodes
            ]
            if c.dependencies
            else None,
            "dependency_edges": [
                e.model_dump(mode="json") for e in c.dependencies.edges
            ]
            if c.dependencies
            else None,
            "requirements": [
                r.model_dump(mode="json") for r in c.requirements.requirements
            ]
            if c.requirements
            else None,
            "trace_overlays": [t.model_dump(mode="json") for t in c.requirements.traces]
            if c.requirements
            else None,
            "diagnostics": [d.model_dump(mode="json") for d in self.diagnostics()],
        }


CACHE_SCHEMA = "projectctl-cache-v1"


def _cache_dir() -> Path:
    import os

    override = os.environ.get("PROJECTCTL_CACHE_DIR")
    return Path(override) if override else Path.home() / ".cache" / "cap-projectctl"


def _cache_key(root: Path, manifest: dict[str, str]) -> str:
    payload = {
        "schema": CACHE_SCHEMA,
        "parser_version": PARSER_VERSION,
        "root": str(root.resolve()),
        "manifest": manifest,
    }
    import json

    return sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def load_project(root: Path) -> ProjectModel:
    import json
    import os

    from .control_plane import load_registry
    from .governance import review_policy_diagnostics

    paths = [
        "docs/01_Master_Project_Specification.md",
        "docs/03_Requirements_Traceability_Matrix.md",
        "docs/04_Work_Breakdown_Structure.md",
        "docs/05_Dependency_Graph.md",
        "docs/06A_Asrin_Engineering_Roadmap.md",
        "docs/06B_Selman_Engineering_Roadmap.md",
        "docs/06C_Batu_Engineering_Roadmap.md",
        "docs/06D_Yavuz_Engineering_Roadmap.md",
        "docs/07_Milestone_and_Release_Plan.md",
        "docs/08_Definition_of_Ready_and_Done.md",
        "docs/09_Change_Control_Process.md",
        "09_change/development_review_policy.json",
    ]
    manifest_probe = {
        p: sha256((root / p).read_bytes()).hexdigest()
        for p in sorted(paths)
        if (root / p).is_file()
    }
    pref_probe = root / "project_control/execution_preferences.yaml"
    if pref_probe.exists():
        manifest_probe["project_control/execution_preferences.yaml"] = sha256(
            pref_probe.read_bytes()
        ).hexdigest()
    if os.environ.get("PROJECTCTL_NO_CACHE") != "1":
        try:
            cfile = _cache_dir() / f"{_cache_key(root, manifest_probe)}.json"
            if cfile.is_file():
                cached = json.loads(cfile.read_text(encoding="utf-8"))
                if (
                    cached.get("schema") == CACHE_SCHEMA
                    and cached.get("parser_version") == PARSER_VERSION
                ):
                    from pydantic import TypeAdapter

                    from .parsers.dependencies import DependencyGraph
                    from .parsers.requirements import RequirementCatalog
                    from .schedule_models import ScheduleProjection

                    pm = TypeAdapter(cast(Any, ProjectModel)).validate_python(
                        cached["model"]
                    )
                    if isinstance(pm.catalog.schedule, dict):
                        pm.catalog.schedule = TypeAdapter(
                            cast(Any, ScheduleProjection)
                        ).validate_python(pm.catalog.schedule)
                    if isinstance(pm.catalog.dependencies, dict):
                        pm.catalog.dependencies = TypeAdapter(
                            cast(Any, DependencyGraph)
                        ).validate_python(pm.catalog.dependencies)
                    if isinstance(pm.catalog.requirements, dict):
                        pm.catalog.requirements = TypeAdapter(
                            cast(Any, RequirementCatalog)
                        ).validate_python(pm.catalog.requirements)
                    return pm
        except Exception:
            pass
    catalog = load(root)
    paths = [
        "docs/01_Master_Project_Specification.md",
        "docs/03_Requirements_Traceability_Matrix.md",
        "docs/04_Work_Breakdown_Structure.md",
        "docs/05_Dependency_Graph.md",
        "docs/06A_Asrin_Engineering_Roadmap.md",
        "docs/06B_Selman_Engineering_Roadmap.md",
        "docs/06C_Batu_Engineering_Roadmap.md",
        "docs/06D_Yavuz_Engineering_Roadmap.md",
        "docs/07_Milestone_and_Release_Plan.md",
        "docs/08_Definition_of_Ready_and_Done.md",
        "docs/09_Change_Control_Process.md",
        "09_change/development_review_policy.json",
    ]
    project = ProjectModel(
        catalog=catalog,
        control_items=load_registry(root),
        governance_diagnostics=review_policy_diagnostics(root),
        source_manifest={
            p: sha256((root / p).read_bytes()).hexdigest()
            for p in sorted(paths)
            if (root / p).is_file()
        },
    )

    preferences = root / "project_control/execution_preferences.yaml"
    if preferences.exists():
        import yaml

        from .execution_queue import project_view, validate_preferences

        project.source_manifest["project_control/execution_preferences.yaml"] = sha256(
            preferences.read_bytes()
        ).hexdigest()
        findings = validate_preferences(
            project_view(project), yaml.safe_load(preferences.read_text())
        )
        project.governance_diagnostics.extend(
            Diagnostic(
                code="EXECUTION_PREFERENCES", severity=Severity.ERROR, message=message
            )
            for message in findings
        )
    import json
    import os
    import tempfile

    if os.environ.get("PROJECTCTL_NO_CACHE") != "1":
        try:
            cdir = _cache_dir()
            cdir.mkdir(parents=True, exist_ok=True)
            key = _cache_key(root, project.source_manifest)
            cfile = cdir / f"{key}.json"
            if not cfile.exists():
                from pydantic import TypeAdapter

                blob = json.dumps(
                    {
                        "schema": CACHE_SCHEMA,
                        "parser_version": PARSER_VERSION,
                        "model": TypeAdapter(cast(Any, ProjectModel)).dump_python(
                            project, mode="json"
                        ),
                    },
                    sort_keys=True,
                ).encode("utf-8")
                fd, tmp_name = tempfile.mkstemp(
                    prefix=".cache-", suffix=".json", dir=cdir
                )
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(blob)
                        stream.flush()
                    os.replace(tmp_name, cfile)
                except OSError:
                    if Path(tmp_name).exists():
                        Path(tmp_name).unlink()
        except Exception:
            pass
    return project
