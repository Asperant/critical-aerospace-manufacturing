"""WP-SEC-005: secret scanning of history, tree and images (NFR-SEC-001).

Secret-shaped samples are assembled at runtime so this file itself never
contains a credential shape the scanner would (rightly) report.
"""

from __future__ import annotations

import gzip
import io
import json
import subprocess
import tarfile
from pathlib import Path
from urllib.parse import quote

import pytest
from secret_scan import (
    ALLOWLIST,
    AllowEntry,
    Finding,
    UnscannableLayer,
    allowed,
    archive_files,
    fingerprint,
    history_blobs,
    load_allowlist,
    load_known_values,
    main,
    pattern_scope,
    scan,
    scan_known,
    scan_patterns,
)

ROOT = Path(__file__).resolve().parents[2]
LIVE = "Zq8" + "vT2mWx9LkP4rN7s"  # a high-entropy 'live' value for known-value tests

SAMPLES = {
    "private-key": "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIB\n",
    "aws-access-key-id": "id = " + "AKIA" + "Q7XW2M4LZK9P3RTB",
    "github-token": "t = " + "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8",
    "slack-token": "x = " + "xoxb-" + "1234567890-abcdefghij",
    "google-api-key": "k = " + "AIza" + "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q",
    "llm-api-key": "k = " + "sk-" + "ant-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6",
    "jwt": "eyJ" + "hbGciOiJIUzI1NiJ9." + "eyJ" + "zdWIiOiIxIn0." + "Qm9n" * 6,
    "url-password": "dsn = postgresql://app:" + "Hq7" + "Lm2Xp9Rv4Tz8@db:5432/x",
    "assigned-secret": 'db_password: "' + "R7k" + 'Q2mX9vL4pW8nT3z"',
}


@pytest.mark.parametrize(("rule", "text"), sorted(SAMPLES.items()))
def test_each_rule_detects_its_credential_shape(rule: str, text: str) -> None:
    found = list(scan_patterns(text.encode(), "f.py"))
    assert [f.rule for f in found] == [rule]
    assert found[0].location == "f.py:1"


@pytest.mark.parametrize(
    "text",
    [
        "password=runtime_password",  # a code reference
        "token = secrets.token_urlsafe(32)",
        'secret = "SECRET-VALUE-1234abcd"',  # documented placeholder
        "key = " + "AKIA" + "IOSFODNN7EXAMPLE",  # AWS's documented example key
        'password: "aaaaaaaaaaaaaaaaaaaa"',  # low entropy
        "url = postgresql://app:${CAP_PASSWORD}@db/x",  # a reference, not a value
        "url = postgresql://app:$$CAP_PASSWORD@db/x",
    ],
)
def test_references_placeholders_and_low_entropy_are_not_reported(text: str) -> None:
    assert list(scan_patterns(text.encode(), "f")) == []


def test_binary_content_is_not_pattern_scanned() -> None:
    assert list(scan_patterns(b"\0" + SAMPLES["private-key"].encode(), "f")) == []


def test_findings_never_carry_the_matched_value() -> None:
    finding = next(scan_patterns(SAMPLES["url-password"].encode(), "f"))
    assert "Hq7" not in finding.render()
    assert finding.fingerprint == fingerprint(b"Hq7Lm2Xp9Rv4Tz8")


def test_known_values_are_found_raw_and_url_encoded(tmp_path: Path) -> None:
    special = "p@ss/" + "Wd3" + "nB8xQ5yK1hJ6"
    values = tmp_path / "credentials.env"
    values.write_text(
        f"# comment\nCAP_A_PASSWORD={LIVE}\nCAP_B_SECRET='{special}'\nSHORT=abc\n",
        encoding="utf-8",
    )
    known = load_known_values(values)
    assert sorted(known) == ["CAP_A_PASSWORD", "CAP_B_SECRET"]
    raw = list(scan_known(f"x\nv={LIVE}\n".encode(), "f", known))
    assert [(f.kind, f.rule, f.location) for f in raw] == [
        ("known", "CAP_A_PASSWORD", "f:2")
    ]
    encoded = f"postgresql://u:{quote(special, safe='')}@h/d".encode()
    assert [f.rule for f in scan_known(encoded, "f", known)] == ["CAP_B_SECRET"]


def test_allowlist_matches_rule_path_and_fingerprint_only() -> None:
    finding = Finding("pattern", "jwt", "abc123@tests/t.py:7", "0123456789abcdef")
    entry = AllowEntry("jwt", "tests/t.py", "0123456789abcdef")
    assert allowed(finding, {entry})
    assert not allowed(finding, {AllowEntry("jwt", "tests/t.py", "ffffffffffffffff")})
    assert not allowed(finding, {AllowEntry("jwt", "other.py", entry.fingerprint)})
    image_copy = Finding(
        "pattern", "jwt", "image:r!app/tests/t.py:7", entry.fingerprint
    )
    assert allowed(image_copy, {entry})


def test_a_known_live_value_can_never_be_allowlisted() -> None:
    finding = Finding("known", "CAP_X", "f.py:1", "0123456789abcdef")
    assert not allowed(finding, {AllowEntry("CAP_X", "f.py", "0123456789abcdef")})


def test_allowlist_entries_require_a_reason(tmp_path: Path) -> None:
    (tmp_path / ALLOWLIST).parent.mkdir(parents=True)
    (tmp_path / ALLOWLIST).write_text(
        json.dumps({"entries": [{"rule": "jwt", "path": "a", "fingerprint": "b"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="reason"):
        load_allowlist(tmp_path)


def test_committed_allowlist_is_reasoned_and_value_free() -> None:
    entries = json.loads((ROOT / ALLOWLIST).read_text(encoding="utf-8"))["entries"]
    assert entries and all(item["reason"].strip() for item in entries)
    assert list(scan_patterns((ROOT / ALLOWLIST).read_bytes(), "allowlist")) == []


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


def test_a_secret_deleted_from_the_tree_is_still_found_in_history(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(tmp_path, "init", "-q")
    leaked = tmp_path / "config.env"
    leaked.write_text(f"CAP_DB_PASSWORD={LIVE}\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "leak")
    leaked.unlink()
    _git(tmp_path, "commit", "-qam", "remove")
    values = tmp_path.parent / "live.env"
    values.write_text(f"CAP_DB_PASSWORD={LIVE}\n", encoding="utf-8")

    assert [path for path, _ in history_blobs(tmp_path)][0].endswith("@config.env")
    assert main(["--root", str(tmp_path), "--tree"]) == 0
    assert main(["--root", str(tmp_path), "--history"]) == 1
    code = main(
        [
            "--root",
            str(tmp_path),
            "--history",
            "--no-patterns",
            "--known-values",
            str(values),
        ]
    )
    out = capsys.readouterr()
    assert code == 1
    assert "known:CAP_DB_PASSWORD at " in out.err
    assert "@config.env:1" in out.err
    assert LIVE not in out.out + out.err


def _tar(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _image(layers: dict[str, bytes], config: bytes) -> io.BytesIO:
    return io.BytesIO(_tar({"blobs/sha256/cfg": config, **layers}))


def test_image_layers_gzip_and_legacy_and_config_are_all_scanned() -> None:
    app_layer = gzip.compress(_tar({"app/svc/settings.py": SAMPLES["jwt"].encode()}))
    vendor_layer = _tar(
        {"usr/lib/python3/site-packages/lib.py": f"k={LIVE}\n".encode()}
    )
    config = json.dumps({"config": {"Env": [f"CAP_TOKEN={LIVE}"]}}).encode()
    files = dict(
        archive_files(
            _image({"blobs/sha256/l1": app_layer, "x/layer.tar": vendor_layer}, config),
            "ref",
        )
    )
    assert set(files) == {
        "image:ref#blobs/sha256/cfg",
        "image:ref!app/svc/settings.py",
        "image:ref!usr/lib/python3/site-packages/lib.py",
    }
    findings, scanned = scan(
        files.items(),
        patterns=True,
        known={"CAP_TOKEN": [LIVE.encode()]},
        allowlist=set(),
    )
    assert scanned == 3
    assert sorted((f.kind, f.location.split(":")[1]) for f in findings) == [
        ("known", "ref!usr/lib/python3/site-packages/lib.py"),
        ("known", "ref#blobs/sha256/cfg"),
        ("pattern", "ref!app/svc/settings.py"),
        ("pattern", "ref#blobs/sha256/cfg"),  # CAP_TOKEN=<value> in the image Env
    ]


def test_patterns_skip_vendored_image_content_but_not_app_or_config() -> None:
    assert pattern_scope("tracked/file.py")
    assert pattern_scope("image:r#blobs/sha256/cfg")
    assert pattern_scope("image:r!app/services/x.py")
    assert pattern_scope("image:r!usr/share/nginx/html/index.js")
    assert not pattern_scope("image:r!usr/local/lib/python3.11/site-packages/x.py")


def test_an_unreadable_layer_fails_closed() -> None:
    zstd = b"\x28\xb5\x2f\xfd" + b"\0" * 600
    with pytest.raises(UnscannableLayer):
        list(archive_files(_image({"blobs/sha256/l1": zstd}, b"{}"), "ref"))


def test_the_current_tree_has_no_unreviewed_secret_shapes() -> None:
    assert main(["--root", str(ROOT), "--tree"]) == 0


def test_path_mode_scans_logs_gz_and_bundles_and_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """WP-OBS-005 / TEST-OBS-REDACTION: logs, bundles and evidence before sealing."""
    clean = tmp_path / "clean"
    clean.mkdir()
    (clean / "service.log").write_text("started ok\n", encoding="utf-8")
    assert main(["--root", str(tmp_path), "--path", str(clean)]) == 0

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "rotated.log.gz").write_bytes(
        gzip.compress(f"connect {SAMPLES['url-password']}\n".encode())
    )
    bundle = tmp_path / "bundle.tar.gz"
    bundle.write_bytes(gzip.compress(_tar({"b/doctor.json": f"x {LIVE} y".encode()})))
    values = tmp_path / "live.env"
    values.write_text(f"CAP_DB_PASSWORD={LIVE}\n", encoding="utf-8")
    code = main(
        [
            "--root",
            str(tmp_path),
            "--path",
            str(logs),
            "--path",
            str(bundle),
            "--known-values",
            str(values),
        ]
    )
    out = capsys.readouterr()
    assert code == 1
    assert "pattern:url-password" in out.err and "rotated.log.gz:1" in out.err
    assert (
        "known:CAP_DB_PASSWORD" in out.err and "bundle.tar.gz!b/doctor.json" in out.err
    )
    assert LIVE not in out.out + out.err

    assert main(["--root", str(tmp_path), "--path", str(tmp_path / "missing")]) == 2
    (tmp_path / "x.zst").write_bytes(b"\x28\xb5\x2f\xfd" + b"\0" * 600)
    assert main(["--root", str(tmp_path), "--path", str(tmp_path / "x.zst")]) == 2
