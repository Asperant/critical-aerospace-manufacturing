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


if __name__ == "__main__":
    unittest.main()
