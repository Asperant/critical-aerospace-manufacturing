import unittest

import auto_reconcile


class AutoReconcileTests(unittest.TestCase):
    def test_never_closes_without_acceptance(self):
        called = []
        res = auto_reconcile.reconcile_eligible_wp(
            wp_id="WP-CORE-008",
            profile="asrin",
            current_state="VALIDATING",
            acceptance_result={"result": "UNKNOWN", "missing_evidence": ["DOD-WP-01"]},
            pr_merged=True,
            ci_passed=True,
            apply_fn=lambda **kw: called.append(kw),
        )
        self.assertEqual(res["result"], "UNRESOLVED")
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
