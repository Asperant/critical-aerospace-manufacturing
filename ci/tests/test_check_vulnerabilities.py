"""WP-CICD-004: vulnerability scan and disposition policy (TEST-SEC-SUPPLYCHAIN, NFR-SEC-002)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import check_vulnerabilities as vulnerabilities
import pytest
from check_vulnerabilities import (
    DEPLOYED,
    NOT_DEPLOYED,
    OSV,
    SOURCES,
    LockSource,
    Package,
    ScanUnavailable,
    apply_policy,
    disposition_problems,
    inventory,
    load_dispositions,
    parse_npm_lock,
    parse_requirements,
    parse_uv_lock,
    query_ids,
    resolve,
    scan,
)

ROOT = Path(__file__).resolve().parents[2]
TODAY = dt.date(2026, 12, 13)
HASH = "--hash=sha256:" + "ab" * 32


def record(
    vuln_id: str,
    severity: str | None,
    package: str,
    fixed: str,
    aliases: tuple[str, ...] = (),
    ecosystem: str = "PyPI",
) -> dict[str, Any]:
    document: dict[str, Any] = {
        "id": vuln_id,
        "aliases": list(aliases),
        "summary": f"{vuln_id} summary",
        "affected": [
            {
                "package": {"ecosystem": ecosystem, "name": package},
                "ranges": [
                    {
                        "type": "ECOSYSTEM",
                        "events": [{"introduced": "0"}, {"fixed": fixed}],
                    }
                ],
            }
        ],
    }
    if severity is not None:
        document["database_specific"] = {"severity": severity}
    return document


class FakeOsv:
    def __init__(
        self,
        hits: dict[tuple[str, str, str], list[str]],
        documents: list[dict[str, Any]],
    ) -> None:
        self.hits = hits
        self.documents = {d["id"]: d for d in documents}
        self.calls: list[str] = []

    def __call__(self, url: str, body: dict[str, Any] | None) -> Any:
        self.calls.append(url)
        if url == f"{OSV}/querybatch":
            assert body is not None
            results: list[dict[str, Any]] = []
            for query in body["queries"]:
                key = (
                    query["package"]["ecosystem"],
                    query["package"]["name"],
                    query["version"],
                )
                results.append({"vulns": [{"id": i} for i in self.hits.get(key, [])]})
            return {"results": results}
        return self.documents[url.rsplit("/", 1)[1]]


def disposition(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": "GHSA-crit",
        "ecosystem": "PyPI",
        "package": "pillow",
        "versions": ["12.3.0"],
        "status": "NOT_AFFECTED",
        "justification": "the vulnerable decoder is never reached",
        "owner": "Yavuz",
        "recorded_on": "2026-12-13",
        "review_by": "2027-01-31",
    }
    entry.update(overrides)
    return entry


def write_tree(
    root: Path,
    demo: str,
    ci: str = "",
    dispositions: list[dict[str, Any]] | None = None,
) -> None:
    files = {
        "infra/compose/demo-runtime/requirements.lock": demo,
        "infra/compose/mlflow/requirements.lock": "",
        "services/command-center-web/package-lock.json": json.dumps(
            {"packages": {"": {"name": "web"}}}
        ),
        "ci/uv.lock": ci or "version = 1\n",
        "services/ai-intelligence/uv.lock": "version = 1\n",
        "ci/vulnerability_dispositions.json": json.dumps(
            {
                "schema": "cap.vulnerability-dispositions/v1",
                "dispositions": dispositions or [],
            }
        ),
    }
    for relative, text in files.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text(text, encoding="utf-8")


def test_requirements_lock_yields_exact_normalised_pins() -> None:
    text = f"# comment\n--index-url x\nPillow==12.3.0 \\\n    {HASH}\nzope.interface==7.2 ; python_version >= '3'\nfoo[bar]==1.0\n"
    assert parse_requirements(text) == {
        Package("PyPI", "pillow", "12.3.0"),
        Package("PyPI", "zope-interface", "7.2"),
        Package("PyPI", "foo", "1.0"),
    }


def test_uv_lock_skips_in_repo_packages() -> None:
    text = """
version = 1
[[package]]
name = "torch"
version = "2.7.1+cpu"
source = { registry = "https://download.pytorch.org/whl/cpu" }
[[package]]
name = "vision-service"
version = "0.1.0"
source = { editable = "../services/vision-service" }
[[package]]
name = "cap-ci-tools"
version = "0.1.0"
source = { virtual = "." }
"""
    assert parse_uv_lock(text) == {Package("PyPI", "torch", "2.7.1+cpu")}


def test_npm_lock_ships_only_production_packages() -> None:
    text = json.dumps(
        {
            "packages": {
                "": {"name": "web", "version": "0.1.0"},
                "node_modules/react-router": {"version": "7.18.7"},
                "node_modules/@types/react": {"version": "19.3.0", "devOptional": True},
                "node_modules/vite": {"version": "8.0.0", "dev": True},
                "node_modules/a/node_modules/@scope/b": {"version": "1.0.0"},
                "node_modules/linked": {"link": True, "resolved": "../x"},
            }
        }
    )
    assert parse_npm_lock(text) == {
        Package("npm", "react-router", "7.18.7"),
        Package("npm", "@scope/b", "1.0.0"),
    }


def test_every_committed_lock_is_scanned_with_an_explicit_scope() -> None:
    located = inventory(ROOT)
    components = {
        source.component for sources in located.values() for source in sources
    }
    assert components == {source.component for source in SOURCES}
    assert {s.scope for s in SOURCES} <= {DEPLOYED, NOT_DEPLOYED}
    deployed = {s.path for s in SOURCES if s.scope == DEPLOYED}
    assert deployed == {
        "infra/compose/demo-runtime/requirements.lock",
        "infra/compose/mlflow/requirements.lock",
        "services/command-center-web/package-lock.json",
    }


def test_missing_lock_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(ScanUnavailable):
        inventory(
            tmp_path, (LockSource("missing.lock", "requirements", "x", DEPLOYED),)
        )


def test_aliases_fold_into_one_ghsa_finding_with_reviewed_severity() -> None:
    package = Package("PyPI", "pillow", "12.3.0")
    source = LockSource("lock", "requirements", "demo-runtime", DEPLOYED)
    osv = FakeOsv(
        {("PyPI", "pillow", "12.3.0"): ["PYSEC-1", "GHSA-crit"]},
        [
            record("PYSEC-1", None, "pillow", "13.0.0", aliases=("GHSA-crit", "CVE-1")),
            record("GHSA-crit", "CRITICAL", "Pillow", "13.0.0", aliases=("CVE-1",)),
        ],
    )
    findings = resolve({package: [source]}, query_ids([package], osv), osv)
    assert len(findings) == 1
    finding = findings[0]
    assert (finding.id, finding.severity, finding.fixed, finding.scope) == (
        "GHSA-crit",
        "CRITICAL",
        ["13.0.0"],
        DEPLOYED,
    )
    assert finding.aliases == ["CVE-1", "PYSEC-1"]


def test_moderate_maps_to_medium_and_missing_severity_is_unknown() -> None:
    package = Package("npm", "lib", "1.0.0")
    source = LockSource("lock", "npm", "web", DEPLOYED)
    osv = FakeOsv(
        {("npm", "lib", "1.0.0"): ["GHSA-mod", "PYSEC-x"]},
        [
            record("GHSA-mod", "MODERATE", "lib", "1.0.1", ecosystem="npm"),
            record("PYSEC-x", None, "lib", "2", ecosystem="npm"),
        ],
    )
    severities = {
        f.id: f.severity
        for f in resolve({package: [source]}, query_ids([package], osv), osv)
    }
    assert severities == {"GHSA-mod": "MEDIUM", "PYSEC-x": "UNKNOWN"}


def test_a_package_in_any_deployed_lock_is_deployed() -> None:
    package = Package("PyPI", "pillow", "12.3.0")
    sources = [
        LockSource("a", "uv", "ci-toolchain", NOT_DEPLOYED),
        LockSource("b", "requirements", "demo-runtime", DEPLOYED),
    ]
    osv = FakeOsv(
        {("PyPI", "pillow", "12.3.0"): ["GHSA-crit"]},
        [record("GHSA-crit", "CRITICAL", "pillow", "13.0.0")],
    )
    [finding] = resolve({package: sources}, query_ids([package], osv), osv)
    assert finding.scope == DEPLOYED and finding.components == [
        "ci-toolchain",
        "demo-runtime",
    ]


def test_malformed_osv_response_fails_closed() -> None:
    with pytest.raises(ScanUnavailable):
        query_ids([Package("PyPI", "x", "1")], lambda url, body: {"results": []})


def test_paginated_querybatch_follows_page_tokens() -> None:
    pages = iter(
        [
            {"results": [{"vulns": [{"id": "A"}], "next_page_token": "t"}]},
            {"results": [{"vulns": [{"id": "B"}]}]},
        ]
    )
    bodies: list[Any] = []

    def fetch(url: str, body: dict[str, Any] | None) -> Any:
        bodies.append(body)
        return next(pages)

    package = Package("PyPI", "x", "1")
    assert query_ids([package], fetch) == {package: {"A", "B"}}
    assert bodies[1]["queries"][0]["page_token"] == "t"


def _finding(severity: str, scope: str = DEPLOYED) -> Any:
    package = Package("PyPI", "pillow", "12.3.0")
    source = LockSource("lock", "requirements", "demo-runtime", scope)
    osv = FakeOsv(
        {("PyPI", "pillow", "12.3.0"): ["GHSA-crit"]},
        [record("GHSA-crit", severity, "pillow", "13.0.0")],
    )
    return resolve({package: [source]}, query_ids([package], osv), osv)


@pytest.mark.parametrize("severity", ["CRITICAL", "HIGH", None])
def test_deployed_critical_high_unknown_without_disposition_is_a_violation(
    severity: str | None,
) -> None:
    violations, _ = apply_policy(_finding(severity or "UNKNOWN"), [], TODAY)
    assert len(violations) == 1 and "no disposition; fixed in 13.0.0" in violations[0]


@pytest.mark.parametrize("severity", ["MODERATE", "LOW"])
def test_deployed_medium_and_low_are_reported_only(severity: str) -> None:
    assert apply_policy(_finding(severity), [], TODAY) == ([], [])


def test_not_deployed_critical_is_reported_not_gating() -> None:
    assert apply_policy(_finding("CRITICAL", NOT_DEPLOYED), [], TODAY) == ([], [])


@pytest.mark.parametrize("status", ["NOT_AFFECTED", "MITIGATED"])
def test_critical_with_valid_mitigation_disposition_passes(status: str) -> None:
    findings = _finding("CRITICAL")
    assert apply_policy(findings, [disposition(status=status)], TODAY) == ([], [])
    assert findings[0].disposition["status"] == status


def test_critical_accepted_risk_is_an_unmitigated_critical() -> None:
    violations, _ = apply_policy(
        _finding("CRITICAL"), [disposition(status="ACCEPTED_RISK")], TODAY
    )
    assert len(violations) == 1 and "cannot be ACCEPTED_RISK" in violations[0]


def test_high_accepted_risk_is_a_documented_disposition() -> None:
    assert apply_policy(
        _finding("HIGH"), [disposition(status="ACCEPTED_RISK")], TODAY
    ) == ([], [])


@pytest.mark.parametrize(
    "overrides",
    [
        {"versions": ["12.2.0"]},
        {"package": "pillow-simd"},
        {"ecosystem": "npm"},
        {"id": "GHSA-other"},
    ],
)
def test_disposition_binds_exact_id_package_and_version(
    overrides: dict[str, Any],
) -> None:
    violations, warnings = apply_policy(
        _finding("HIGH"), [disposition(**overrides)], TODAY
    )
    assert len(violations) == 1 and "no disposition" in violations[0]
    assert len(warnings) == 1 and "matches no current finding" in warnings[0]


def test_disposition_may_name_an_alias() -> None:
    package = Package("PyPI", "pillow", "12.3.0")
    osv = FakeOsv(
        {("PyPI", "pillow", "12.3.0"): ["GHSA-crit"]},
        [record("GHSA-crit", "HIGH", "pillow", "13.0.0", aliases=("CVE-9",))],
    )
    findings = resolve(
        {package: [LockSource("l", "requirements", "d", DEPLOYED)]},
        query_ids([package], osv),
        osv,
    )
    assert apply_policy(
        findings, [disposition(id="CVE-9", package="Pillow")], TODAY
    ) == ([], [])


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"review_by": "2026-12-12"}, "has expired"),
        ({"justification": " "}, "missing justification"),
        ({"owner": None}, "missing owner"),
        ({"status": "WONT_FIX"}, "status must be one of"),
        ({"versions": []}, "versions must be"),
        ({"recorded_on": "13/12/2026"}, "recorded_on must be an ISO date"),
    ],
)
def test_invalid_disposition_is_refused(
    overrides: dict[str, Any], problem: str
) -> None:
    entry = disposition(**overrides)
    if overrides.get("versions") == []:
        assert any(problem in p for p in disposition_problems(entry, TODAY))
        return
    violations, _ = apply_policy(_finding("HIGH"), [entry], TODAY)
    assert len(violations) == 1 and problem in violations[0]


def test_disposition_file_schema_is_enforced() -> None:
    with pytest.raises(ValueError):
        load_dispositions(json.dumps({"schema": "other", "dispositions": []}))
    assert (
        load_dispositions((ROOT / "ci/vulnerability_dispositions.json").read_text())
        is not None
    )


def test_scan_end_to_end_fails_on_undispositioned_deployed_critical(
    tmp_path: Path,
) -> None:
    write_tree(tmp_path, f"pillow==12.3.0 \\\n    {HASH}\n")
    osv = FakeOsv(
        {("PyPI", "pillow", "12.3.0"): ["GHSA-crit"]},
        [record("GHSA-crit", "CRITICAL", "pillow", "13.0.0")],
    )
    findings, violations, _ = scan(tmp_path, osv, TODAY)
    assert [f.id for f in findings] == ["GHSA-crit"] and len(violations) == 1


def test_scan_end_to_end_passes_after_the_fixed_version_is_locked(
    tmp_path: Path,
) -> None:
    write_tree(tmp_path, f"pillow==13.0.0 \\\n    {HASH}\n")
    osv = FakeOsv(
        {("PyPI", "pillow", "12.3.0"): ["GHSA-crit"]},
        [record("GHSA-crit", "CRITICAL", "pillow", "13.0.0")],
    )
    assert scan(tmp_path, osv, TODAY) == ([], [], [])


def test_scan_without_disposition_file_fails_closed(tmp_path: Path) -> None:
    write_tree(tmp_path, "")
    (tmp_path / "ci/vulnerability_dispositions.json").unlink()
    with pytest.raises(ScanUnavailable):
        scan(tmp_path, FakeOsv({}, []), TODAY)


@pytest.mark.parametrize(
    ("vector", "score"),
    [
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8),
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H", 10.0),
        ("CVSS:3.1/AV:L/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H", 7.8),
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N", 6.1),
        ("CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:N/I:L/A:N", 3.7),
        ("CVSS:3.1/AV:P/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N", 1.6),
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N", 0.0),
        ("CVSS:3.0/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8),
    ],
)
def test_cvss3_base_score_matches_the_first_specification(
    vector: str, score: float
) -> None:
    assert vulnerabilities.cvss3_base_score(vector) == score


@pytest.mark.parametrize(
    "vector",
    [
        "CVSS:4.0/AV:N/AC:L",
        "CVSS:3.1/AV:X/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",
        "garbage",
        "",
    ],
)
def test_malformed_or_other_cvss_versions_are_not_scored(vector: str) -> None:
    assert vulnerabilities.cvss3_base_score(vector) is None


def test_distribution_advisory_severity_comes_from_its_cvss_vector() -> None:
    record = {
        "severity": [
            {
                "type": "CVSS_V3",
                "score": "CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:N/I:L/A:N",
            },
            {
                "type": "CVSS_V3",
                "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",
            },
        ]
    }
    assert vulnerabilities._severity(record) == "CRITICAL"  # pyright: ignore[reportPrivateUsage]
    reviewed = dict(record, database_specific={"severity": "MODERATE"})
    assert vulnerabilities._severity(reviewed) == "MEDIUM"  # pyright: ignore[reportPrivateUsage]
    v4_only = {"severity": [{"type": "CVSS_V4", "score": "CVSS:4.0/AV:N"}]}
    assert vulnerabilities._severity(v4_only) == "UNKNOWN"  # pyright: ignore[reportPrivateUsage]
