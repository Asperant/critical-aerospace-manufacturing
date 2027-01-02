"""WP-DR-001 backup automation: BackupSet identity, integrity verification, off-host
copy, restore-drill records, RPO status and retention (TEST-DR-001-001).

Fakes stand in for PostgreSQL and the object store so every failure path runs
here; tests/test_backup_real.py repeats the round trip against the real stack.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cap_backup as cb  # noqa: E402

T0 = dt.datetime(2026, 12, 24, 3, 30, tzinfo=dt.UTC)


class FakePostgres:
    def __init__(self, toc: int = 12) -> None:
        self.toc = toc
        self.data = {
            "cap": (
                b"PGDMP-cap",
                {"core.order": 3, "core.audit": 7},
                {"core.alembic_version": "v1"},
            ),
            "mlflow": (
                b"PGDMP-mlflow",
                {"public.runs": 0},
                {"public.alembic_version": "m1"},
            ),
        }

    def databases(self) -> list[str]:
        return sorted(self.data)

    def dump(self, database: str, out: Path) -> tuple[dict[str, int], dict[str, str]]:
        payload, counts, versions = self.data[database]
        out.write_bytes(payload)
        return dict(counts), dict(versions)

    def list_dump(self, dump: Path) -> int:
        return self.toc


class FakeObjects:
    def __init__(self, objects: dict[str, tuple[bytes, str | None]]) -> None:
        self.objects = objects

    def keys(self, bucket: str) -> list[str]:
        assert bucket == cb.RC_B_BUCKET
        return sorted(self.objects)

    def fetch(self, bucket: str, key: str) -> tuple[bytes, str | None]:
        return self.objects[key]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


CONTEXT = cb.Context(
    "integration",
    "INTEGRATION",
    "REL-abc123def456-1",
    "argument",
    "abc123def456" + "0" * 28,
)


def make_set(
    tmp_path: Path, objects: FakeObjects | None = None, **kwargs: Any
) -> cb.CreateResult:
    if objects is None:
        objects = FakeObjects(
            {"v1/model/1/blob": (b"model-bytes", sha(b"model-bytes"))}
        )
    return cb.create_backup_set(
        tmp_path / "sets", FakePostgres(), objects, CONTEXT, clock=lambda: T0, **kwargs
    )


def test_a_backup_set_carries_the_02_minimum_metadata(tmp_path: Path) -> None:
    result = make_set(tmp_path)
    m = result.manifest
    assert result.problems == [] and result.path.name == m["backup_set_id"]
    assert cb.SET_ID.match(m["backup_set_id"])
    for key in (
        "environment_id",
        "created_at",
        "release_manifest_id",
        "git_sha",
        "backup_class",
        "included_components",
        "db_backups",
        "object_backup",
        "source_backup_ref",
        "checksums",
        "encryption_state",
        "off_host_state",
        "verification_state",
        "retention_class",
    ):
        assert m.get(key) not in (None, ""), key
    assert m["backup_class"] == ["RC-A", "RC-B"] and m["retention_class"] == "ROLLING"
    assert [d["database"] for d in m["db_backups"]] == ["cap", "mlflow"]
    assert m["db_backups"][0]["row_counts"] == {"core.order": 3, "core.audit": 7}
    assert m["object_backup"]["objects"][0]["sha256"] == sha(b"model-bytes")
    assert not (tmp_path / "sets" / (m["backup_set_id"] + ".partial")).exists()
    # Payload and manifest are owner-only.
    assert (result.path / "postgres" / "cap.dump").stat().st_mode & 0o077 == 0
    assert (result.path / "backup-set.json").stat().st_mode & 0o077 == 0


def test_sha256sums_covers_every_payload_file_and_the_manifest(tmp_path: Path) -> None:
    result = make_set(tmp_path)
    sums = cb.read_sums(result.path)
    assert set(sums) == {
        "backup-set.json",
        "postgres/cap.dump",
        "postgres/mlflow.dump",
        f"objects/{cb.RC_B_BUCKET}/v1/model/1/blob",
    }
    assert result.manifest["checksums"]["entries"] == 4
    done = subprocess.run(
        ["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=result.path, check=False
    )
    assert done.returncode == 0  # verifiable with standard tools anywhere


def test_a_fresh_set_verifies(tmp_path: Path) -> None:
    result = make_set(tmp_path)
    record = cb.verify_backup_set(result.path, FakePostgres(), clock=lambda: T0)
    assert record["result"] == "PASS" and record["files_verified"] == 4
    assert record["pg_restore_toc_entries"] == {"cap": 12, "mlflow": 12}
    assert cb.latest_verification(result.path) == record


@pytest.mark.parametrize(
    "damage",
    [
        lambda p: (p / "postgres" / "cap.dump").write_bytes(b"PGDMP-tampered"),
        lambda p: (p / "postgres" / "mlflow.dump").unlink(),
        lambda p: (p / "postgres" / "extra.dump").write_bytes(b"x"),
        lambda p: (p / "backup-set.json").write_text(
            (p / "backup-set.json").read_text().replace("integration", "evaluation")
        ),
    ],
    ids=["tampered dump", "missing dump", "unlisted file", "edited manifest"],
)
def test_any_damage_fails_verification(tmp_path: Path, damage: Any) -> None:
    result = make_set(tmp_path)
    damage(result.path)
    record = cb.verify_backup_set(result.path, FakePostgres(), clock=lambda: T0)
    assert record["result"] == "FAIL" and record["problems"]


def test_an_unreadable_archive_fails_verification(tmp_path: Path) -> None:
    result = make_set(tmp_path)
    record = cb.verify_backup_set(result.path, FakePostgres(toc=0), clock=lambda: T0)
    assert record["result"] == "FAIL"


class EmptyDatabasePostgres(FakePostgres):
    """The cluster also holds a database with no user table (the Oracle store)."""

    def __init__(self, toc: int = 12) -> None:
        super().__init__(toc)
        self.data["oracle"] = (b"PGDMP-oracle", {}, {})


def make_empty_db_set(tmp_path: Path) -> cb.CreateResult:
    objects = FakeObjects({"v1/model/1/blob": (b"model-bytes", sha(b"model-bytes"))})
    return cb.create_backup_set(
        tmp_path / "sets", EmptyDatabasePostgres(), objects, CONTEXT, clock=lambda: T0
    )


def test_a_database_without_tables_may_list_no_archive_entries(tmp_path: Path) -> None:
    result = make_empty_db_set(tmp_path)

    class Toc(EmptyDatabasePostgres):
        def list_dump(self, dump: Path) -> int:
            return 0 if dump.name == "oracle.dump" else 12

    record = cb.verify_backup_set(result.path, Toc(), clock=lambda: T0)
    assert record["result"] == "PASS", record["problems"]
    assert record["pg_restore_toc_entries"]["oracle"] == 0


def test_a_database_with_tables_still_fails_on_an_empty_archive(tmp_path: Path) -> None:
    result = make_empty_db_set(tmp_path)

    class Toc(EmptyDatabasePostgres):
        def list_dump(self, dump: Path) -> int:
            return 0 if dump.name == "cap.dump" else 12

    record = cb.verify_backup_set(result.path, Toc(), clock=lambda: T0)
    assert record["result"] == "FAIL"
    assert any("cap.dump: archive lists no entries" in p for p in record["problems"])


class CorruptArchivePostgres(FakePostgres):
    def list_dump(self, dump: Path) -> int:
        raise cb.BackupFailed(f"{dump.name}: pg_restore cannot read the archive")


def test_an_archive_pg_restore_cannot_read_fails_verification(tmp_path: Path) -> None:
    """A corrupted dump that pg_restore rejects outright is a FAIL record (NFR-REC-006)."""
    result = make_set(tmp_path)
    record = cb.verify_backup_set(
        result.path, CorruptArchivePostgres(), clock=lambda: T0
    )
    assert record["result"] == "FAIL"
    assert any("pg_restore cannot read" in p for p in record["problems"])
    assert record["pg_restore_toc_entries"] == {}


@pytest.mark.parametrize(
    "recorded", [None, sha(b"other-bytes")], ids=["unrecorded", "mismatch"]
)
def test_an_object_whose_bytes_cannot_be_proven_fails_the_set(
    tmp_path: Path, recorded: str | None
) -> None:
    result = make_set(
        tmp_path, FakeObjects({"v1/model/1/blob": (b"model-bytes", recorded)})
    )
    assert result.problems
    record = cb.verify_backup_set(result.path, FakePostgres(), clock=lambda: T0)
    assert record["result"] == "FAIL"


def test_object_keys_cannot_escape_the_set(tmp_path: Path) -> None:
    with pytest.raises(cb.Unreadable):
        make_set(tmp_path, FakeObjects({"../../etc/passwd": (b"x", sha(b"x"))}))


def test_rc_a_only_sets_are_labelled_as_such(tmp_path: Path) -> None:
    result = cb.create_backup_set(
        tmp_path / "sets", FakePostgres(), None, CONTEXT, clock=lambda: T0
    )
    assert result.manifest["backup_class"] == ["RC-A"]
    assert result.manifest["object_backup"]["state"] == "NOT_REQUESTED"


def test_a_set_whose_name_and_id_differ_is_unreadable(tmp_path: Path) -> None:
    result = make_set(tmp_path)
    moved = result.path.with_name("BKS-20991231T000000Z-00000000")
    result.path.rename(moved)
    with pytest.raises(cb.Unreadable):
        cb.load_set(moved)


def test_the_release_is_only_claimed_when_the_running_source_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = tmp_path / "release" / "records"
    records.mkdir(parents=True)
    (records / "DEP-REC-1.json").write_text(
        json.dumps(
            {
                "result": "SUCCEEDED",
                "release_id": "REL-4f56e3202eb0-47",
                "environment": {"id": "integration", "class": "INTEGRATION"},
            }
        )
    )
    monkeypatch.setattr(cb, "RELEASE_RECORDS", tmp_path / "release")
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
        ],
        check=True,
    )
    other = cb.deployment_context(None, None, repo)
    assert other.release_id is None and other.release_source.startswith(
        "unknown: stack source"
    )
    assert cb.deployment_context(None, None, None).release_id is None
    explicit = cb.deployment_context("evaluation", "REL-x-1", None)
    assert (explicit.release_id, explicit.environment_id, explicit.release_source) == (
        "REL-x-1",
        "evaluation",
        "argument",
    )


def verified_set(tmp_path: Path) -> Path:
    result = make_set(tmp_path)
    assert (
        cb.verify_backup_set(result.path, FakePostgres(), clock=lambda: T0)["result"]
        == "PASS"
    )
    return result.path


def test_offhost_refuses_an_unverified_set(tmp_path: Path) -> None:
    result = make_set(tmp_path)
    with pytest.raises(cb.BackupFailed):
        cb.offhost_copy(result.path, str(tmp_path / "elsewhere"))


def test_offhost_refuses_a_target_on_the_same_device(tmp_path: Path) -> None:
    path = verified_set(tmp_path)
    with pytest.raises(cb.BackupFailed, match="DR-INV-01"):
        cb.offhost_copy(path, str(tmp_path / "same-disk"))


def test_offhost_copies_reverifies_and_times_a_local_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = verified_set(tmp_path)
    target = tmp_path / "usb"
    real = cb._device
    monkeypatch.setattr(
        cb, "_device", lambda p: real(p) + (1 if str(p).startswith(str(target)) else 0)
    )
    ticks = iter([10.0, 12.5])
    record = cb.offhost_copy(
        path, str(target), clock=lambda: T0, monotonic=lambda: next(ticks)
    )
    assert record["result"] == "PASS" and record["duration_s"] == 2.5
    assert (target / path.name / "SHA256SUMS").is_file()
    with pytest.raises(cb.BackupFailed, match="never overwritten"):
        cb.offhost_copy(path, str(target), clock=lambda: T0 + dt.timedelta(seconds=1))


def test_offhost_over_ssh_rsyncs_then_checks_sums_remotely(tmp_path: Path) -> None:
    path = verified_set(tmp_path)
    calls: list[list[str]] = []

    def runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    record = cb.offhost_copy(
        path, "backup@vault:/srv/cap", runner=runner, clock=lambda: T0
    )
    assert (
        record["result"] == "PASS"
        and record["target"] == f"backup@vault:/srv/cap/{path.name}"
    )
    assert (
        calls[0][0] == "rsync" and calls[0][-1] == f"backup@vault:/srv/cap/{path.name}/"
    )
    assert (
        calls[1][:2] == ["ssh", "backup@vault"]
        and "sha256sum --quiet -c SHA256SUMS" in calls[1][2]
    )


def test_offhost_over_ssh_reports_a_failed_remote_check(tmp_path: Path) -> None:
    path = verified_set(tmp_path)

    def runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            list(argv), 1 if argv[0] == "ssh" else 0, "", ""
        )

    assert (
        cb.offhost_copy(path, "vault:/srv/cap", runner=runner, clock=lambda: T0)[
            "result"
        ]
        == "FAIL"
    )


class FakeScratch:
    def __init__(
        self,
        counts: dict[str, int] | None = None,
        versions: dict[str, str] | None = None,
        fail: bool = False,
    ) -> None:
        self.counts = (
            counts if counts is not None else {"core.order": 3, "core.audit": 7}
        )
        self.versions = (
            versions if versions is not None else {"core.alembic_version": "v1"}
        )
        self.fail = fail

    def restore(
        self, dump: Path, database: str
    ) -> tuple[dict[str, int], dict[str, str]]:
        if self.fail:
            raise cb.BackupFailed("pg_restore failed")
        return self.counts, self.versions


def run_drill(tmp_path: Path, scratch: FakeScratch, **kwargs: Any) -> dict[str, Any]:
    path = verified_set(tmp_path)
    ticks = iter([T0, T0 + dt.timedelta(seconds=42)])
    options: dict[str, Any] = {
        "target_release": "REL-abc123def456-1",
        "environment_id": "integration",
    }
    options.update(kwargs)
    return cb.drill_pg(
        path,
        "cap",
        scratch,
        out_dir=tmp_path / "drills",
        clock=lambda: next(ticks),
        **options,
    )


def test_a_matching_restore_is_a_complete_passing_drill_record(tmp_path: Path) -> None:
    record = run_drill(tmp_path, FakeScratch())
    assert record["validation_result"] == "PASS" and cb.drill_problems(record) == []
    assert record["backup_source"]["database"] == "cap" and record["duration_s"] == 42.0
    assert (tmp_path / "drills" / f"{record['drill_id']}.json").is_file()


@pytest.mark.parametrize(
    "scratch",
    [
        FakeScratch(counts={"core.order": 3, "core.audit": 6}),
        FakeScratch(counts={"core.order": 3}),
        FakeScratch(versions={"core.alembic_version": "v0"}),
        FakeScratch(fail=True),
    ],
    ids=[
        "row count differs",
        "table missing",
        "schema version differs",
        "restore failed",
    ],
)
def test_a_restore_that_differs_from_the_snapshot_fails_the_drill(
    tmp_path: Path, scratch: FakeScratch
) -> None:
    assert run_drill(tmp_path, scratch)["validation_result"] == "FAIL"


def test_a_drill_without_a_target_release_is_refused(tmp_path: Path) -> None:
    with pytest.raises(cb.BackupFailed, match="target_release"):
        run_drill(tmp_path, FakeScratch(), target_release=None)


def test_a_tampered_dump_is_never_restored(tmp_path: Path) -> None:
    path = verified_set(tmp_path)
    (path / "postgres" / "cap.dump").write_bytes(b"tampered")
    record = cb.drill_pg(
        path,
        "cap",
        FakeScratch(),
        target_release="REL-1",
        environment_id="integration",
        out_dir=tmp_path / "d",
        clock=lambda: T0,
    )
    assert record["validation_result"] == "FAIL"
    assert record["checks"][0]["result"] == "FAIL"


@pytest.mark.parametrize("field", cb.DRILL_REQUIRED)
def test_every_nfr_rec_010_field_is_mandatory(field: str) -> None:
    record = {
        "schema": cb.DRILL_SCHEMA,
        "drill_id": "DRILL-1",
        "backup_source": {"backup_set_id": "BKS-1", "location": "/x"},
        "target_release": "REL-1",
        "environment_id": "integration",
        "started_at": "2026-12-24T03:30:00Z",
        "ended_at": "2026-12-24T03:31:00Z",
        "validation_result": "PASS",
    }
    assert cb.drill_problems(record) == []
    record[field] = None
    assert cb.drill_problems(record)


def test_the_drill_schema_file_names_the_same_mandatory_fields() -> None:
    schema = json.loads(
        (Path(cb.__file__).parent / "restore-drill.schema.json").read_text()
    )
    assert set(cb.DRILL_REQUIRED) <= set(schema["required"])
    assert schema["properties"]["schema"]["const"] == cb.DRILL_SCHEMA


def test_status_measures_the_recovery_point_age_of_the_newest_verified_set(
    tmp_path: Path,
) -> None:
    verified_set(tmp_path)
    root = tmp_path / "sets"
    fresh = cb.status(root, clock=lambda: T0 + dt.timedelta(hours=23))
    assert fresh["result"] == "PASS" and fresh["recovery_point_age_h"] == 23.0
    stale = cb.status(root, clock=lambda: T0 + dt.timedelta(hours=25))
    assert stale["result"] == "FAIL"


def test_status_ignores_unverified_sets_and_fails_without_any(tmp_path: Path) -> None:
    make_set(tmp_path)
    record = cb.status(tmp_path / "sets", clock=lambda: T0)
    assert record["result"] == "FAIL" and record["newest_verified_set"] is None


def fake_sets(
    days: int, milestone_day: int | None = None
) -> list[tuple[Path, dict[str, Any]]]:
    sets = []
    for day in range(days):
        created = T0 - dt.timedelta(days=day)
        kind = "MILESTONE" if day == milestone_day else "ROLLING"
        sets.append(
            (
                Path(f"set-{day:02d}"),
                {"created_at": cb.stamp(created), "retention_class": kind},
            )
        )
    return sets


def test_retention_keeps_seven_dailies_four_weeklies_and_every_milestone() -> None:
    doomed = {p.name for p in cb.prune_plan(fake_sets(40, milestone_day=35))}
    kept = {f"set-{d:02d}" for d in range(40)} - doomed
    assert {f"set-{d:02d}" for d in range(7)} <= kept
    assert "set-35" in kept  # milestone
    weekly = kept - {f"set-{d:02d}" for d in range(7)} - {"set-35"}
    assert len(weekly) <= 4 and len(kept) <= 7 + 4 + 1
    assert "set-39" in doomed


def test_nothing_is_pruned_while_fewer_than_seven_sets_exist() -> None:
    assert cb.prune_plan(fake_sets(5)) == []


def test_cli_exit_codes(tmp_path: Path) -> None:
    assert cb.main(["--root", str(tmp_path / "none"), "status"]) == 1
    assert cb.main(["--root", str(tmp_path), "verify", "not-a-set-id"]) == 2
    assert cb.main(["--root", str(tmp_path / "none"), "verify", "latest"]) == 2
    assert cb.main(["--root", str(tmp_path), "offhost", "latest", "--target", ""]) == 2


def test_the_scheduled_run_backs_up_verifies_and_reports_the_rpo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        cb, "stack_env", lambda project: {"CAP_S3_ENDPOINT": "http://s3"}
    )
    monkeypatch.setattr(cb, "DockerPostgres", FakePostgres)
    monkeypatch.setattr(
        cb, "S3Objects", lambda env: FakeObjects({"v1/a": (b"a", sha(b"a"))})
    )
    monkeypatch.setattr(cb, "RELEASE_RECORDS", tmp_path / "no-records")
    assert cb.scheduled(tmp_path / "sets", tmp_path, None) == 0
    out = capsys.readouterr()
    assert "verify PASS" in out.out and "RPO:" in out.out
    assert "CAP_BACKUP_OFFHOST is not set" in out.err
    assert len(cb.backup_sets(tmp_path / "sets")) == 1


def test_the_scheduled_run_fails_when_verification_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cb, "stack_env", lambda project: {})
    monkeypatch.setattr(cb, "DockerPostgres", lambda: FakePostgres(toc=0))
    monkeypatch.setattr(cb, "S3Objects", lambda env: FakeObjects({}))
    monkeypatch.setattr(cb, "RELEASE_RECORDS", tmp_path / "no-records")
    assert cb.scheduled(tmp_path / "sets", tmp_path, None) == 1
