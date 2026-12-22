import json
import tempfile
import unittest
from pathlib import Path

import telemetry


class TelemetryTests(unittest.TestCase):
    def test_record_failure_writes_sanitized_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "failures.jsonl"
            entry = telemetry.record_failure(
                operation="DONE",
                profile="asrin",
                wp_id="WP-CORE-008",
                result="DENIED",
                reason_code="GITHUB_AUTH_HTTP_401",
                duration_ms=42,
                log_path=log_file,
            )
            self.assertEqual(entry["category"], "HTTP_401")
            lines = log_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            parsed = json.loads(lines[0])
            self.assertEqual(parsed["wp_id"], "WP-CORE-008")
            self.assertEqual(parsed["result"], "DENIED")

    def test_emit_telemetry_records_lease_conflict_and_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "failures.jsonl"
            e1 = telemetry.emit_telemetry(
                operation="TRANSITION",
                profile="asrin",
                wp_id="WP-ML-001",
                result="DENIED",
                reason_code="LEASE_CONFLICT:STALE_WRITER_REJECTED",
                log_path=log_file,
            )
            e2 = telemetry.emit_telemetry(
                operation="RECONCILE_DONE",
                profile="asrin",
                wp_id="WP-ML-001",
                result="SUCCESS",
                reason_code="VERIFIED",
                log_path=log_file,
            )
            self.assertEqual(e1["category"], "CONCURRENCY_CONFLICT")
            self.assertEqual(e2["category"], "SUCCESS")
            rows = [
                json.loads(x) for x in log_file.read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(len(rows), 2)


if __name__ == "__main__":
    unittest.main()
