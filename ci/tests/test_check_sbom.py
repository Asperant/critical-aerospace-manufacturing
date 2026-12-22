"""WP-CICD-004: release image SBOM presence and lock coverage (TEST-SEC-SUPPLYCHAIN, NFR-SEC-002)."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path
from typing import Any

import pytest
from check_sbom import (
    IMAGE_LOCKS,
    SbomUnavailable,
    documents_from_imagetools,
    documents_from_oci_archive,
    main,
    os_packages,
    os_vulnerability_report,
    sbom_packages,
    verify,
)
from check_vulnerabilities import Package, ScanUnavailable

ROOT = Path(__file__).resolve().parents[2]
HASH = "--hash=sha256:" + "ab" * 32


def spdx(*packages: tuple[str, str, str | None]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for name, version, purl in packages:
        row: dict[str, Any] = {"name": name, "versionInfo": version}
        if purl:
            row["externalRefs"] = [
                {
                    "referenceCategory": "PACKAGE-MANAGER",
                    "referenceType": "purl",
                    "referenceLocator": purl,
                }
            ]
        rows.append(row)
    return {"spdxVersion": "SPDX-2.3", "SPDXID": "SPDXRef-DOCUMENT", "packages": rows}


def oci_archive(
    path: Path,
    documents: list[dict[str, Any]],
    *,
    attestation: bool = True,
    corrupt: bool = False,
) -> Path:
    blobs: dict[str, bytes] = {}

    def add(payload: Any) -> dict[str, Any]:
        data = json.dumps(payload).encode()
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        blobs[digest] = data
        return {"digest": digest, "size": len(data)}

    layers = [
        {
            "mediaType": "application/vnd.in-toto+json",
            **add(
                {
                    "_type": "https://in-toto.io/Statement/v0.1",
                    "predicateType": "https://spdx.dev/Document",
                    "predicate": d,
                }
            ),
            "annotations": {"in-toto.io/predicate-type": "https://spdx.dev/Document"},
        }
        for d in documents
    ]
    image = {
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        **add({"layers": []}),
    }
    attest = {
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        **add({"layers": layers}),
        "annotations": {
            "vnd.docker.reference.type": "attestation-manifest"
            if attestation
            else "other"
        },
    }
    index = {
        "mediaType": "application/vnd.oci.image.index.v1+json",
        **add({"manifests": [image, attest]}),
    }
    if corrupt:
        blobs[str(layers[0]["digest"])] = b"{}"
    with tarfile.open(path, "w") as archive:
        for name, data in [
            ("index.json", json.dumps({"manifests": [index]}).encode())
        ] + [(f"blobs/sha256/{d.split(':')[1]}", b) for d, b in blobs.items()]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def lock_tree(tmp_path: Path, demo: str) -> Path:
    for image, registered in IMAGE_LOCKS.items():
        if registered is None:
            continue
        target = tmp_path / registered[0]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(demo if image == "demo-runtime" else "", encoding="utf-8")
    return tmp_path


DEMO_LOCK = f"Pillow==13.0.0 \\\n    {HASH}\nzope.interface==7.2 \\\n    {HASH}\n"


def test_every_release_image_has_a_registered_lock() -> None:
    images = {
        i["name"]
        for i in json.loads((ROOT / "release/images.json").read_text())["images"]
    }
    assert set(IMAGE_LOCKS) == images
    for registered in IMAGE_LOCKS.values():
        assert registered is None or (ROOT / registered[0]).is_file()


def test_oci_archive_attestation_is_read(tmp_path: Path) -> None:
    document = spdx(("pillow", "13.0.0", "pkg:pypi/pillow@13.0.0"))
    assert documents_from_oci_archive(oci_archive(tmp_path / "i.tar", [document])) == [
        document
    ]


def test_non_attestation_manifest_is_ignored(tmp_path: Path) -> None:
    archive = oci_archive(
        tmp_path / "i.tar", [spdx(("a", "1", None))], attestation=False
    )
    assert documents_from_oci_archive(archive) == []


def test_tampered_blob_fails_closed(tmp_path: Path) -> None:
    archive = oci_archive(tmp_path / "i.tar", [spdx(("a", "1", None))], corrupt=True)
    with pytest.raises(SbomUnavailable, match="does not match its digest"):
        documents_from_oci_archive(archive)


def test_non_archive_fails_closed(tmp_path: Path) -> None:
    (tmp_path / "x.tar").write_text("nope")
    with pytest.raises(SbomUnavailable):
        documents_from_oci_archive(tmp_path / "x.tar")


@pytest.mark.parametrize(
    "shape",
    [
        "single",
        "per-platform",
        "list",
    ],
)
def test_imagetools_shapes_are_read(shape: str) -> None:
    document = spdx(("a", "1", None))
    wrapped = {
        "single": {"SPDX": document},
        "per-platform": {"linux/amd64": {"SPDX": document}},
        "list": {"SPDX": [document]},
    }[shape]
    assert documents_from_imagetools(json.dumps(wrapped)) == [document]


def test_purl_names_are_normalised() -> None:
    listed = sbom_packages(
        [
            spdx(
                ("zope.interface", "7.2", "pkg:pypi/zope.interface@7.2"),
                ("@scope/b", "1.0.0", "pkg:npm/%40scope/b@1.0.0"),
            )
        ]
    )
    assert ("pypi", "zope-interface", "7.2") in listed
    assert ("npm", "@scope/b", "1.0.0") in listed


def test_complete_sbom_covers_the_lock(tmp_path: Path) -> None:
    root = lock_tree(tmp_path, DEMO_LOCK)
    document = spdx(
        ("Pillow", "13.0.0", "pkg:pypi/pillow@13.0.0"), ("zope.interface", "7.2", None)
    )
    problems, summary = verify("demo-runtime", [document], root)
    assert problems == []
    assert (summary["locked_packages"], summary["locked_packages_in_sbom"]) == (2, 2)


def test_locked_package_absent_or_at_another_version_is_a_problem(
    tmp_path: Path,
) -> None:
    root = lock_tree(tmp_path, DEMO_LOCK)
    document = spdx(("pillow", "12.3.0", "pkg:pypi/pillow@12.3.0"))
    problems, summary = verify("demo-runtime", [document], root)
    assert summary["missing"] == ["pillow==13.0.0", "zope-interface==7.2"]
    assert len(problems) == 1 and "2 locked package(s) absent" in problems[0]


def test_image_without_sbom_is_a_problem(tmp_path: Path) -> None:
    problems, _ = verify("demo-runtime", [], lock_tree(tmp_path, DEMO_LOCK))
    assert any("carries no SPDX SBOM document" in p for p in problems)


def test_unsupported_or_empty_document_is_a_problem(tmp_path: Path) -> None:
    root = lock_tree(tmp_path, DEMO_LOCK)
    problems, _ = verify(
        "demo-runtime", [{"spdxVersion": "SPDX-3.0", "packages": []}], root
    )
    assert any("unsupported spdxVersion" in p for p in problems)
    assert any("lists no packages" in p for p in problems)


def test_empty_lock_is_a_problem(tmp_path: Path) -> None:
    problems, _ = verify(
        "mlflow", [spdx(("a", "1", None))], lock_tree(tmp_path, DEMO_LOCK)
    )
    assert any("lists no packages" in p for p in problems)


def test_unregistered_image_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(SbomUnavailable):
        verify("unknown", [spdx(("a", "1", None))], tmp_path)


def test_npm_production_packages_are_checked(tmp_path: Path) -> None:
    lock = json.dumps(
        {
            "packages": {
                "": {"name": "web"},
                "node_modules/react": {"version": "19.3.0"},
                "node_modules/vite": {"version": "8.0.0", "dev": True},
            }
        }
    )
    root = lock_tree(tmp_path, DEMO_LOCK)
    registered = IMAGE_LOCKS["command-center-web"]
    assert registered is not None
    (root / registered[0]).write_text(lock)
    ok, _ = verify(
        "command-center-web", [spdx(("react", "19.3.0", "pkg:npm/react@19.3.0"))], root
    )
    assert ok == []
    bad, summary = verify(
        "command-center-web",
        [spdx(("nginx", "1.29.1", "pkg:apk/alpine/nginx@1.29.1"))],
        root,
    )
    assert summary["missing"] == ["react==19.3.0"] and bad


def test_cli_writes_spdx_and_summary_and_exits_by_verdict(tmp_path: Path) -> None:
    root = lock_tree(tmp_path, DEMO_LOCK)
    good = oci_archive(
        tmp_path / "good.tar",
        [spdx(("pillow", "13.0.0", None), ("zope-interface", "7.2", None))],
    )
    out = [
        "--spdx-out",
        str(tmp_path / "sbom.json"),
        "--summary-out",
        str(tmp_path / "summary.json"),
        "--root",
        str(root),
    ]
    assert main(["--image", "demo-runtime", "--oci-archive", str(good), *out]) == 0
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert (
        summary["sbom_sha256"]
        == hashlib.sha256((tmp_path / "sbom.json").read_bytes()).hexdigest()
    )
    bad = oci_archive(tmp_path / "bad.tar", [spdx(("pillow", "13.0.0", None))])
    assert main(["--image", "demo-runtime", "--oci-archive", str(bad), *out]) == 1
    (tmp_path / "raw.json").write_text("not json")
    assert (
        main(
            [
                "--image",
                "demo-runtime",
                "--imagetools-json",
                str(tmp_path / "raw.json"),
                *out,
            ]
        )
        == 2
    )


DEB = "pkg:deb/debian/libssl3t64@3.5.1-1?arch=amd64&distro=debian-13.1&upstream=openssl"
APK = "pkg:apk/alpine/busybox@1.37.0-r18?arch=x86_64&distro=alpine-3.22.1"


def test_os_packages_map_to_osv_distribution_ecosystems() -> None:
    packages, unmapped = os_packages(
        [
            spdx(
                ("libssl3t64", "3.5.1-1", DEB),
                ("busybox", "1.37.0-r18", APK),
                ("odd", "1", "pkg:deb/ubuntu/odd@1?distro=ubuntu-24.04"),
                ("flask", "3.1.0", "pkg:pypi/flask@3.1.0"),
            )
        ]
    )
    assert packages == {
        Package("Debian:13", "openssl", "3.5.1-1"),
        Package("Alpine:v3.22", "busybox", "1.37.0-r18"),
    }
    assert unmapped == ["pkg:deb/ubuntu/odd@1?distro=ubuntu-24.04"]


def test_os_report_lists_findings_without_gating() -> None:
    def fetch(url: str, body: dict[str, Any] | None) -> Any:
        if url.endswith("/querybatch"):
            assert body is not None
            return {
                "results": [
                    {"vulns": [{"id": "DEBIAN-CVE-2026-0001"}]}
                    if q["package"]["name"] == "openssl"
                    else {}
                    for q in body["queries"]
                ]
            }
        return {
            "id": "DEBIAN-CVE-2026-0001",
            "affected": [
                {
                    "package": {"ecosystem": "Debian:13", "name": "openssl"},
                    "ranges": [{"events": [{"introduced": "0"}, {"fixed": "3.5.2-1"}]}],
                }
            ],
        }

    report = os_vulnerability_report(
        "demo-runtime", [spdx(("a", "1", DEB), ("b", "1", APK))], fetch
    )
    assert report["status"] == "SCANNED" and report["policy"] == "REPORT_ONLY"
    assert report["os_packages"] == 2 and report["fixable"] == 1
    assert report["severity_counts"]["UNKNOWN"] == 1
    assert report["findings"][0]["fixed"] == ["3.5.2-1"]


def test_unreachable_osv_is_reported_unavailable_not_clean() -> None:
    def fetch(url: str, body: dict[str, Any] | None) -> Any:
        raise ScanUnavailable("offline")

    report = os_vulnerability_report("mlflow", [spdx(("a", "1", DEB))], fetch)
    assert report["status"] == "UNAVAILABLE" and "severity_counts" not in report


def test_an_image_without_a_repository_lock_needs_only_a_valid_sbom(
    tmp_path: Path,
) -> None:
    assert IMAGE_LOCKS["ingress"] is None
    problems, summary = verify("ingress", [spdx(("caddy", "2.11.1", None))], tmp_path)
    assert problems == [] and summary["lock_coverage"] == "NOT_APPLICABLE"
    problems, _ = verify("ingress", [], tmp_path)
    assert problems and "no SPDX SBOM" in problems[0]
