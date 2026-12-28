import unittest

import resource_preflight


class ResourcePreflightTests(unittest.TestCase):
    def test_ok_with_high_allocated_swap_but_zero_thrashing(self):
        res = resource_preflight.evaluate_resources(
            metrics_override={
                "tmp_free_mb": 4000.0,
                "tmp_inode_free": 500000,
                "workspace_free_gb": 1000.0,
                "mem_avail_mb": 8000.0,
                "swap_allocated_pct": 92.0,
                "swap_pages_per_sec": 0.0,
                "io_psi_some_avg10": 5.0,
                "io_psi_full_avg10": 1.0,
                "mem_psi_some_avg10": 0.0,
                "d_state_count": 0,
            }
        )
        self.assertEqual(res["status"], "OK")
        self.assertTrue(res["heavy_operations_allowed"])

    def test_critical_on_io_psi_and_d_state(self):
        res = resource_preflight.evaluate_resources(
            metrics_override={
                "tmp_free_mb": 3000.0,
                "tmp_inode_free": 500000,
                "workspace_free_gb": 1000.0,
                "mem_avail_mb": 8000.0,
                "swap_allocated_pct": 92.0,
                "swap_pages_per_sec": 0.0,
                "io_psi_some_avg10": 90.0,
                "io_psi_full_avg10": 55.0,
                "mem_psi_some_avg10": 0.0,
                "d_state_count": 14,
            }
        )
        self.assertEqual(res["status"], "CRITICAL")
        self.assertFalse(res["heavy_operations_allowed"])
        self.assertIn("IO_PSI_CRITICAL", res["criticals"])
        self.assertIn("D_STATE_PROCESS_CRITICAL", res["criticals"])

    def test_heavy_workload_admission_serializes_and_blocks_critical(self):
        import tempfile
        from pathlib import Path

        import resource_preflight as rp

        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "heavy.lock"
            with rp.heavy_workload_admission(
                label="unit-ok",
                lock_path=lp,
                timeout_seconds=1.0,
                preflight_fn=lambda: {
                    "heavy_operations_allowed": True,
                    "criticals": [],
                },
            ) as pf:
                self.assertTrue(pf["heavy_operations_allowed"])
                with (
                    self.assertRaises(rp.HeavyWorkloadDenied) as ctx,
                    rp.heavy_workload_admission(
                        label="unit-busy",
                        lock_path=lp,
                        timeout_seconds=0.2,
                        preflight_fn=lambda: {
                            "heavy_operations_allowed": True,
                            "criticals": [],
                        },
                    ),
                ):
                    pass
                self.assertIn("ADMISSION_BUSY", str(ctx.exception))

            with (
                self.assertRaises(rp.HeavyWorkloadDenied) as ctx2,
                rp.heavy_workload_admission(
                    label="unit-crit",
                    lock_path=lp,
                    preflight_fn=lambda: {
                        "heavy_operations_allowed": False,
                        "criticals": ["D_STATE_STALL"],
                    },
                ),
            ):
                pass
            self.assertIn("RESOURCE_PRESSURE_CRITICAL", str(ctx2.exception))

    def test_preflight_rechecked_after_lock_acquisition(self):
        import tempfile
        from pathlib import Path

        import resource_preflight as rp

        calls = []
        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "admission.lock"

            def _pf():
                calls.append("checked")
                return {"heavy_operations_allowed": True, "criticals": []}

            with rp.heavy_workload_admission(
                label="order", lock_path=lp, preflight_fn=_pf
            ):
                self.assertEqual(calls, ["checked"])

    def test_unprivileged_lock_owner_rejected_when_verified(self):
        import os
        import tempfile
        from pathlib import Path

        import resource_preflight as rp

        if os.geteuid() == 0:
            return
        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "admission.lock"
            lp.write_text("")
            with (
                self.assertRaises(rp.HeavyWorkloadDenied) as ctx,
                rp.heavy_workload_admission(
                    label="unsafe",
                    lock_path=lp,
                    verify_root=True,
                    preflight_fn=lambda: {
                        "heavy_operations_allowed": True,
                        "criticals": [],
                    },
                ),
            ):
                pass
            self.assertIn("UNSAFE_LOCK_", str(ctx.exception))

    def test_crash_recovery_sigkill_releases_admission_lock(self):
        import multiprocessing
        import os
        import signal
        import tempfile
        import time
        from pathlib import Path

        import resource_preflight as rp

        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "admission.lock"
            ready = multiprocessing.Event()

            def _holder(lock_str: str, ev) -> None:
                with rp.heavy_workload_admission(
                    label="holder",
                    lock_path=Path(lock_str),
                    preflight_fn=lambda: {
                        "heavy_operations_allowed": True,
                        "criticals": [],
                    },
                ):
                    ev.set()
                    time.sleep(30)

            proc = multiprocessing.Process(target=_holder, args=(str(lp), ready))
            proc.start()
            self.assertTrue(ready.wait(timeout=5.0))
            assert proc.pid is not None
            os.kill(proc.pid, signal.SIGKILL)
            proc.join(timeout=5.0)

            # Next caller recovers immediately because kernel released flock on SIGKILL
            with rp.heavy_workload_admission(
                label="recover",
                lock_path=lp,
                timeout_seconds=1.0,
                preflight_fn=lambda: {
                    "heavy_operations_allowed": True,
                    "criticals": [],
                },
            ) as pf:
                self.assertTrue(pf["heavy_operations_allowed"])

    def test_nested_inprocess_and_subprocess_admission_no_deadlock(self):
        import multiprocessing
        import tempfile
        from pathlib import Path

        import resource_preflight as rp

        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "admission.lock"

            def _child(lock_str: str, q) -> None:
                with rp.heavy_workload_admission(
                    label="nested-child",
                    lock_path=Path(lock_str),
                    timeout_seconds=0.5,
                    preflight_fn=lambda: {
                        "heavy_operations_allowed": True,
                        "criticals": [],
                    },
                ) as cpf:
                    q.put(cpf["heavy_operations_allowed"])

            with rp.heavy_workload_admission(
                label="outer",
                lock_path=lp,
                timeout_seconds=1.0,
                preflight_fn=lambda: {
                    "heavy_operations_allowed": True,
                    "criticals": [],
                },
            ):
                # Subprocess nested admission (ancestor holds flock) must not deadlock
                q = multiprocessing.Queue()
                proc = multiprocessing.Process(target=_child, args=(str(lp), q))
                proc.start()
                proc.join(timeout=5.0)
                self.assertEqual(proc.exitcode, 0)
                self.assertTrue(q.get(timeout=1.0))

            # Bounded cache pruning respects max_bytes
            uv_dir = Path(td) / "uv-cache"
            uv_dir.mkdir()
            (uv_dir / "blob.bin").write_bytes(b"x" * 2048)
            res = rp.prune_profile_caches(Path(td), max_bytes=1024)
            self.assertGreaterEqual(res["removed_bytes"], 2048)


if __name__ == "__main__":
    unittest.main()
