from __future__ import annotations

import hashlib
import json
import stat
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import pytest
from conftest import make_env
from mfgctl import diagnose
from mfgctl import doctor as doctor_module
from mfgctl.cli import app
from mfgctl.probe import Result
from mfgctl.repo import ENV_ROOT
from typer.testing import CliRunner

TOKEN = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
PAT = "github_pat_" + "11ABCDEFG0123456789_abcdefghijklmnop"


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        (f"token {TOKEN} here", "token [REDACTED] here"),
        (f"x {PAT}", "x [REDACTED]"),
        ("AWS AKIAABCDEFGHIJKLMNOP", "AWS [REDACTED]"),
        ("PASSWORD=hunter2 next", "PASSWORD=[REDACTED] next"),
        ('api_key: "abc def"', "api_key: [REDACTED]"),
        (
            "postgresql://ci:s3cret@127.0.0.1/db",
            "postgresql://ci:[REDACTED]@127.0.0.1/db",
        ),
        ("plain text stays", "plain text stays"),
    ],
)
def test_redaction(raw: str, kept: str) -> None:
    assert diagnose.redact(raw) == kept


def test_private_key_block_is_removed() -> None:
    block = (
        "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----"
    )
    assert diagnose.redact(f"a\n{block}\nb") == "a\n[REDACTED]\nb"


def test_bundle_contents_are_redacted_and_private(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOME_SECRET_ENV", "must-never-appear")
    status = ("git", "-C", str(repo), "status", "--short")
    env = make_env(repo, {status: Result(0, f"?? leaked-{TOKEN}.txt")})
    files = diagnose.collect(env, {"MFGCTL_STATE_DIR": str(tmp_path / "state")})
    assert set(files) == {"doctor.json", "git.txt", "timings.json", "versions.json"}
    everything = "\n".join(files.values())
    assert TOKEN not in everything and "[REDACTED]" in everything
    assert "must-never-appear" not in everything

    now = datetime(2026, 10, 23, 12, 0, tzinfo=UTC)
    path = diagnose.write_bundle(files, tmp_path / "out", now)
    assert path.name == "mfgctl-diagnose-20261023T120000Z.tar.gz"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with tarfile.open(path) as archive:
        names = sorted(member.name.split("/", 1)[1] for member in archive.getmembers())
    assert names == ["doctor.json", "git.txt", "timings.json", "versions.json"]


def test_cli_writes_bundle_to_requested_directory(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_ROOT, str(repo))
    monkeypatch.setattr(
        doctor_module, "default_environment", lambda root: make_env(root)
    )
    out = tmp_path / "bundles"
    result = CliRunner().invoke(app, ["diagnose", "bundle", "--output", str(out)])
    assert result.exit_code == 0
    assert "review the archive" in result.output
    assert len(list(out.glob("mfgctl-diagnose-*.tar.gz"))) == 1
    assert not list(repo.rglob("mfgctl-diagnose-*"))  # never inside the repository


LIVE = "Zq8" + "vT2mWx9LkP4rN7s"
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _clock(*values: float):
    ticks = iter(values)
    return lambda: next(ticks)


def test_known_values_come_from_secret_env_names_and_credentials_file(
    tmp_path: Path,
) -> None:
    creds = tmp_path / "credentials.env"
    creds.write_text(f"# c\nCAP_ANY={LIVE}\nPORT=5432\n", encoding="utf-8")
    environ = {
        "CAP_DB_PASSWORD": "pw-" + LIVE,
        "CAP_QDRANT_API_KEY": "k" * 12,
        "HOME_DIRECTORY": "/home/someone-long",
        "SHORT_TOKEN": "abc",
        "CAP_CREDENTIALS_FILE": str(creds),
    }
    known = diagnose.known_secrets(environ, diagnose.credentials_files(environ))
    assert known == ["pw-" + LIVE, LIVE, "k" * 12]  # longest first
    text = f"a pw-{LIVE} b {quote('x/' + LIVE)} c {'k' * 12}"
    redacted = diagnose.redact(text, known)
    assert LIVE not in redacted and "k" * 12 not in redacted
    assert diagnose.leaks({"f": redacted}, known) == []


def test_default_credentials_file_is_the_platform_state_dir(tmp_path: Path) -> None:
    environ = {"XDG_STATE_HOME": str(tmp_path)}
    assert diagnose.credentials_files(environ) == []
    target = tmp_path / "cap-platform" / "credentials.env"
    target.parent.mkdir()
    target.write_text("", encoding="utf-8")
    assert diagnose.credentials_files(environ) == [target]


@pytest.mark.parametrize(
    ("text", "finding"),
    [
        (f"x {TOKEN}", "f: credential pattern"),
        ("Authorization: Bearer abcdefghijklmnop1234", "f: bearer credential"),
        ("password=hunter22", "f: credential assignment"),
        ("redis://u:pass1234@h/0", "f: URL credentials"),
        (f"value {LIVE}", "f: known secret value"),
    ],
)
def test_leaks_report_names_never_values(text: str, finding: str) -> None:
    found = diagnose.leaks({"f": text}, [LIVE])
    assert finding in found
    assert not any(LIVE in item or TOKEN in item for item in found)


def test_redaction_leaves_nothing_the_leak_scan_would_flag() -> None:
    text = (
        f'{{"a": "token={TOKEN}", "b": "Bearer abcdefghijklmnop1234",'
        f' "c": "postgresql://u:{LIVE}@h/db", "d": "password: \'x y\'"}}'
    )
    assert diagnose.leaks({"f": diagnose.redact(text, [LIVE])}, [LIVE]) == []


def test_assemble_adds_timed_bound_manifest(repo: Path, tmp_path: Path) -> None:
    environ = {
        "MFGCTL_STATE_DIR": str(tmp_path / "state"),
        "XDG_STATE_HOME": str(tmp_path / "xdg"),
        "CAP_RELEASE_ID": "REL-1",
        "CAP_HARDWARE_PROFILE": "HP-AILAB-01",
    }
    files = diagnose.assemble(make_env(repo), environ, NOW, _clock(10.0, 11.5))
    manifest = json.loads(files[diagnose.MANIFEST])
    assert manifest["schema"] == "mfgctl.diagnose-bundle/v1"
    assert manifest["duration_seconds"] == 1.5 and manifest["within_threshold"]
    assert manifest["leak_scan"] == "PASS"
    assert manifest["binding"]["release_id"] == "REL-1"
    assert manifest["binding"]["workload_profile"] is None
    slow = diagnose.assemble(make_env(repo), environ, NOW, _clock(0.0, 121.0))
    assert json.loads(slow[diagnose.MANIFEST])["within_threshold"] is False


def test_assemble_fails_closed_when_a_secret_survives(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    status = ("git", "-C", str(repo), "status", "--short")
    env = make_env(repo, {status: Result(0, f"?? {LIVE}.txt")})
    environ = {
        "MFGCTL_STATE_DIR": str(tmp_path / "state"),
        "XDG_STATE_HOME": str(tmp_path / "xdg"),
        "CAP_DB_PASSWORD": LIVE,
    }
    assert LIVE not in "".join(diagnose.assemble(env, environ, NOW).values())
    monkeypatch.setattr(diagnose, "redact", lambda text, known=(): text)
    with pytest.raises(diagnose.BundleLeakError) as caught:
        diagnose.assemble(env, environ, NOW)
    assert caught.value.findings == ["git.txt: known secret value"]
    assert LIVE not in str(caught.value)


def test_cli_refuses_to_write_a_leaking_bundle(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_ROOT, str(repo))
    monkeypatch.setenv("CAP_DB_PASSWORD", LIVE)
    status = ("git", "-C", str(repo), "status", "--short")
    monkeypatch.setattr(
        doctor_module,
        "default_environment",
        lambda root: make_env(root, {status: Result(0, f"?? {LIVE}")}),
    )
    monkeypatch.setattr(diagnose, "redact", lambda text, known=(): text)
    out = tmp_path / "bundles"
    result = CliRunner().invoke(app, ["diagnose", "bundle", "--output", str(out)])
    assert result.exit_code == 1
    assert "no bundle written" in result.output
    assert LIVE not in result.output
    assert not out.exists() or not list(out.iterdir())


def test_cli_measurement_record_binds_the_bundle(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_ROOT, str(repo))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("CAP_RELEASE_ID", "REL-1")
    monkeypatch.delenv("CAP_HARDWARE_PROFILE", raising=False)
    monkeypatch.delenv("CAP_WORKLOAD_PROFILE", raising=False)
    monkeypatch.setattr(
        doctor_module, "default_environment", lambda root: make_env(root)
    )
    out, record_path = tmp_path / "bundles", tmp_path / "m" / "record.json"
    result = CliRunner().invoke(
        app,
        ["diagnose", "bundle", "--output", str(out), "--measurement", str(record_path)],
    )
    assert result.exit_code == 0, result.output
    (bundle,) = out.glob("mfgctl-diagnose-*.tar.gz")
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert record["benchmark"] == "BENCH-DX-001"
    assert record["requirement"] == "NFR-DX-008"
    assert record["bundle_sha256"] == hashlib.sha256(bundle.read_bytes()).hexdigest()
    assert record["within_threshold"] is (record["observed_seconds"] <= 120.0)
    assert record["binding_missing"] == ["hardware_profile", "workload_profile"]
    with tarfile.open(bundle) as archive:
        names = {m.name.split("/", 1)[1] for m in archive.getmembers()}
    assert "bundle.json" in names
