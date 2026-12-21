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


if __name__ == "__main__":
    unittest.main()
