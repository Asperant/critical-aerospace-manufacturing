"""Unit tests for DemoVisionInspectionReader and Core effects endpoint wiring."""

from __future__ import annotations

from cap_demo_runtime.vision_bff_reader import DemoVisionInspectionReader


def test_vision_bff_reader_from_env_without_s3_config(monkeypatch) -> None:
    monkeypatch.delenv("CAP_S3_ENDPOINT", raising=False)
    monkeypatch.delenv("CAP_S3_READER_ACCESS_KEY", raising=False)
    monkeypatch.delenv("CAP_S3_READER_SECRET_KEY", raising=False)
    reader = DemoVisionInspectionReader.from_env("postgresql://u:p@127.0.0.1:5432/cap")
    assert reader._store is None


def test_vision_bff_reader_from_env_with_reader_s3_config(monkeypatch) -> None:
    monkeypatch.setenv("CAP_S3_ENDPOINT", "http://seaweedfs:8333")
    monkeypatch.setenv("CAP_S3_READER_ACCESS_KEY", "cap-artifacts-reader")
    monkeypatch.setenv("CAP_S3_READER_SECRET_KEY", "reader-test-val")
    reader = DemoVisionInspectionReader.from_env("postgresql://u:p@127.0.0.1:5432/cap")
    assert reader._store is not None
