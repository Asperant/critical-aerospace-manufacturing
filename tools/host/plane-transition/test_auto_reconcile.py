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

    def test_blocked_canceled_and_concurrent_reconciliation(self):
        import concurrent.futures
        import threading

        import auto_reconcile

        for st in ("BLOCKED", "CANCELED"):
            res = auto_reconcile.reconcile_eligible_wp(
                wp_id="WP-CORE-008",
                profile="asrin",
                current_state=st,
                acceptance_result={"result": "PASS"},
                pr_merged=True,
                ci_passed=True,
                apply_fn=lambda **kw: {"result": "VERIFIED"},
            )
            self.assertEqual(res["result"], "DENIED")
            self.assertIn(st, res["reason"])

        # Concurrent reconciliation idempotency
        state = {"current": "VALIDATING", "calls": 0}
        lock = threading.Lock()

        def _apply(**kw):
            with lock:
                state["calls"] += 1
                if state["current"] == "DONE":
                    return {
                        "wp_id": kw["wp_id"],
                        "result": "UNCHANGED",
                        "reason": "ALREADY_DONE",
                    }
                state["current"] = "DONE"
                return {"wp_id": kw["wp_id"], "result": "VERIFIED"}

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(
                pool.map(
                    lambda _: auto_reconcile.reconcile_eligible_wp(
                        wp_id="WP-CORE-008",
                        profile="asrin",
                        current_state="VALIDATING",
                        acceptance_result={"result": "PASS"},
                        pr_merged=True,
                        ci_passed=True,
                        apply_fn=_apply,
                    ),
                    range(4),
                )
            )
        self.assertEqual(sum(1 for r in results if r["result"] == "VERIFIED"), 1)
        self.assertEqual(sum(1 for r in results if r["result"] == "UNCHANGED"), 3)


if __name__ == "__main__":
    unittest.main()
