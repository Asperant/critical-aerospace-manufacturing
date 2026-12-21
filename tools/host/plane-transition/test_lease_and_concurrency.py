import concurrent.futures
import datetime as dt
import tempfile
import unittest
from pathlib import Path

import lease
import locks


class LeaseAndConcurrencyTests(unittest.TestCase):
    def test_three_sessions_under_one_owner_and_capacity_exhausted(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "leases.json"
            lck = Path(tmp) / "lease.lock"
            l1 = lease.acquire_lease(
                wp_id="WP-CORE-001",
                canonical_owner="Asrın Dündar",
                session_id="s1",
                agent_id="a1",
                worktree_id="wt1",
                max_concurrent=3,
                store_path=store,
                lock_path=lck,
            )
            l2 = lease.acquire_lease(
                wp_id="WP-CORE-002",
                canonical_owner="Asrın Dündar",
                session_id="s2",
                agent_id="a2",
                worktree_id="wt2",
                max_concurrent=3,
                store_path=store,
                lock_path=lck,
            )
            l3 = lease.acquire_lease(
                wp_id="WP-CORE-003",
                canonical_owner="Asrın Dündar",
                session_id="s3",
                agent_id="a3",
                worktree_id="wt3",
                max_concurrent=3,
                store_path=store,
                lock_path=lck,
            )
            self.assertEqual(len({l1["lease_id"], l2["lease_id"], l3["lease_id"]}), 3)
            with self.assertRaises(lease.LeaseError) as err:
                lease.acquire_lease(
                    wp_id="WP-CORE-004",
                    canonical_owner="Asrın Dündar",
                    session_id="s4",
                    agent_id="a4",
                    worktree_id="wt4",
                    max_concurrent=3,
                    store_path=store,
                    lock_path=lck,
                )
            self.assertEqual(err.exception.code, "CAPACITY_EXHAUSTED")

    def test_duplicate_wp_acquisition_and_fencing(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "leases.json"
            lck = Path(tmp) / "lease.lock"
            l1 = lease.acquire_lease(
                wp_id="WP-CORE-001",
                canonical_owner="Asrın Dündar",
                session_id="s1",
                agent_id="a1",
                worktree_id="wt1",
                store_path=store,
                lock_path=lck,
            )
            with self.assertRaises(lease.LeaseError) as err:
                lease.acquire_lease(
                    wp_id="WP-CORE-001",
                    canonical_owner="Asrın Dündar",
                    session_id="s2",
                    agent_id="a2",
                    worktree_id="wt2",
                    store_path=store,
                    lock_path=lck,
                )
            self.assertEqual(err.exception.code, "ALREADY_LEASED")
            lease.release_lease(
                wp_id="WP-CORE-001",
                lease_id=l1["lease_id"],
                lease_generation=l1["lease_generation"],
                store_path=store,
                lock_path=lck,
            )
            l2 = lease.acquire_lease(
                wp_id="WP-CORE-001",
                canonical_owner="Asrın Dündar",
                session_id="s2",
                agent_id="a2",
                worktree_id="wt2",
                store_path=store,
                lock_path=lck,
            )
            self.assertEqual(l2["lease_generation"], l1["lease_generation"] + 1)
            with self.assertRaises(lease.LeaseError) as stale:
                lease.verify_fencing(
                    wp_id="WP-CORE-001",
                    lease_id=l1["lease_id"],
                    lease_generation=l1["lease_generation"],
                    store_path=store,
                    lock_path=lck,
                )
            self.assertEqual(stale.exception.code, "STALE_WRITER_REJECTED")

    def test_lease_expiry_and_crash_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "leases.json"
            lck = Path(tmp) / "lease.lock"
            t0 = dt.datetime(2026, 12, 21, 0, 0, tzinfo=dt.UTC)
            lease.acquire_lease(
                wp_id="WP-CORE-001",
                canonical_owner="Asrın Dündar",
                session_id="s1",
                agent_id="a1",
                worktree_id="wt1",
                ttl_seconds=60,
                store_path=store,
                lock_path=lck,
                now_fn=lambda: t0,
            )
            t1 = t0 + dt.timedelta(seconds=61)
            act = lease.active_leases(
                store_path=store, lock_path=lck, now_fn=lambda: t1
            )
            self.assertEqual(act, {})
            recovered = lease.acquire_lease(
                wp_id="WP-CORE-001",
                canonical_owner="Asrın Dündar",
                session_id="s2",
                agent_id="a2",
                worktree_id="wt2",
                store_path=store,
                lock_path=lck,
                now_fn=lambda: t1,
            )
            self.assertEqual(recovered["lease_generation"], 2)

    def test_concurrent_different_wp_locks_and_rate_limiter(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_dir = Path(tmp)
            limiter = locks.PlaneRateLimiter(min_interval_seconds=0.01)

            def worker(wp: str) -> str:
                with locks.wp_mutation_lock(wp, lock_dir=lock_dir, require_root=False):
                    limiter.wait()
                    return wp

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results = list(
                    pool.map(
                        worker, ["WP-CORE-001", "WP-HITL-001", "WP-ML-002", "WP-UI-004"]
                    )
                )
            self.assertEqual(
                sorted(results),
                ["WP-CORE-001", "WP-HITL-001", "WP-ML-002", "WP-UI-004"],
            )

    def test_configurable_capacity_five_and_cross_profile_isolation(self):
        import datetime as dt
        import tempfile
        import threading
        from pathlib import Path

        import lease
        import locks

        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "leases.json"
            lock = Path(td) / "leases.lock"
            t0 = dt.datetime(2026, 12, 21, 5, 0, tzinfo=dt.UTC)
            # Configurable capacity=5 (proves no hard-coded 3-agent limit)
            for idx in range(1, 6):
                res = lease.acquire_lease(
                    wp_id=f"WP-CORE-00{idx}",
                    canonical_owner="asrin",
                    agent_id=f"agent-{idx}",
                    session_id=f"sess-{idx}",
                    worktree_id=f"/tmp/wt-{idx}",
                    max_concurrent=5,
                    store_path=store,
                    lock_path=lock,
                    now_fn=lambda: t0,
                )
                self.assertEqual(res["execution_state"], "ACTIVE")

            # Cross-profile isolation: batuhan has independent capacity
            b_res = lease.acquire_lease(
                wp_id="WP-TWIN-001",
                canonical_owner="batuhan",
                agent_id="bat-1",
                session_id="bat-sess-1",
                worktree_id="/tmp/bat-wt-1",
                max_concurrent=2,
                store_path=store,
                lock_path=lock,
                now_fn=lambda: t0,
            )
            self.assertEqual(b_res["canonical_owner"], "batuhan")

            # Lease renewal + stale renewal rejection
            renewed = lease.renew_lease(
                wp_id="WP-TWIN-001",
                lease_id=b_res["lease_id"],
                lease_generation=b_res["lease_generation"],
                ttl_seconds=600,
                store_path=store,
                lock_path=lock,
                now_fn=lambda: t0 + dt.timedelta(seconds=60),
            )
            self.assertEqual(renewed["execution_state"], "ACTIVE")
            with self.assertRaises(lease.LeaseError) as ctx:
                lease.renew_lease(
                    wp_id="WP-TWIN-001",
                    lease_id="wrong-id",
                    lease_generation=b_res["lease_generation"],
                    store_path=store,
                    lock_path=lock,
                    now_fn=lambda: t0 + dt.timedelta(seconds=60),
                )
            self.assertEqual(str(ctx.exception), "STALE_LEASE_FENCING_REJECTED")

            # Idempotent release
            rel1 = lease.release_lease(
                wp_id="WP-TWIN-001",
                lease_id=b_res["lease_id"],
                lease_generation=b_res["lease_generation"],
                store_path=store,
                lock_path=lock,
                now_fn=lambda: t0 + dt.timedelta(seconds=90),
            )
            rel2 = lease.release_lease(
                wp_id="WP-TWIN-001",
                lease_id=b_res["lease_id"],
                lease_generation=b_res["lease_generation"],
                store_path=store,
                lock_path=lock,
                now_fn=lambda: t0 + dt.timedelta(seconds=95),
            )
            self.assertEqual(rel1["execution_state"], "RELEASED")
            self.assertEqual(rel2["execution_state"], "RELEASED")

            # Concurrent per-WP locking across two threads
            entered = []
            errors = []

            def _worker(wp_name: str) -> None:
                try:
                    with locks.wp_mutation_lock(
                        wp_name, lock_dir=Path(td), require_root=False
                    ):
                        entered.append(wp_name)
                except Exception as exc:
                    errors.append(exc)

            threads = [
                threading.Thread(target=_worker, args=(f"WP-CORE-00{i}",))
                for i in (1, 2, 3)
            ]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(errors, [])
            self.assertEqual(
                sorted(entered), ["WP-CORE-001", "WP-CORE-002", "WP-CORE-003"]
            )


if __name__ == "__main__":
    unittest.main()
