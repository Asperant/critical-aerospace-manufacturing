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

    def test_adopt_and_caller_profile_ownership_enforcement(self):
        import json
        import tempfile
        from pathlib import Path

        import lease

        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "leases.json"
            lp = Path(td) / "leases.lock"
            pol = Path(td) / "policy.json"
            pol.write_text(
                json.dumps(
                    {
                        "contexts": {
                            "WP-ML-001": {
                                "work_package": {
                                    "primary_owner": {"canonical_name": "Asrın Dündar"}
                                }
                            },
                            "WP-SIM-007": {
                                "work_package": {
                                    "primary_owner": {"canonical_name": "Batuhan Kaya"}
                                }
                            },
                        }
                    }
                )
            )
            # Canonical ownership check passes for asrin on WP-ML-001, fails for batuhan
            lease._verify_canonical_wp_owner("WP-ML-001", "asrin", policy_path=pol)
            with self.assertRaises(lease.LeaseError) as ctx:
                lease._verify_canonical_wp_owner(
                    "WP-ML-001", "batuhan", policy_path=pol
                )
            self.assertEqual(ctx.exception.code, "OWNERSHIP_CONFLICT")

            # Adopt is idempotent for same session+worktree, rejects different session
            a1 = lease.adopt_lease(
                wp_id="WP-ML-001",
                canonical_owner="asrin",
                session_id="codex-1",
                agent_id="agent-2",
                worktree_id="/wt/ml001",
                store_path=sp,
                lock_path=lp,
            )
            a2 = lease.adopt_lease(
                wp_id="WP-ML-001",
                canonical_owner="asrin",
                session_id="codex-1",
                agent_id="agent-2",
                worktree_id="/wt/ml001",
                store_path=sp,
                lock_path=lp,
            )
            self.assertEqual(a1["lease_id"], a2["lease_id"])
            with self.assertRaises(lease.LeaseError) as ctx2:
                lease.adopt_lease(
                    wp_id="WP-ML-001",
                    canonical_owner="asrin",
                    session_id="codex-2",
                    agent_id="agent-3",
                    worktree_id="/wt/other",
                    store_path=sp,
                    lock_path=lp,
                )
            self.assertEqual(ctx2.exception.code, "ALREADY_LEASED")

    def test_default_policy_path_and_fail_closed_missing_policy(self):
        import lease

        self.assertEqual(
            lease.DEFAULT_POLICY_PATH,
            Path("/etc/cap-plane-queue/transition-policy.json"),
        )
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "missing-policy.json"
            with self.assertRaises(lease.LeaseError) as ctx:
                lease._verify_canonical_wp_owner(
                    "WP-ML-001", "asrin", policy_path=missing
                )
            self.assertEqual(ctx.exception.code, "POLICY_UNAVAILABLE")

    def test_cli_main_rejects_wrong_profile_against_policy(self):
        import io
        import json
        from contextlib import redirect_stdout

        import lease

        with tempfile.TemporaryDirectory() as td:
            pol = Path(td) / "transition-policy.json"
            pol.write_text(
                json.dumps(
                    {
                        "contexts": {
                            "WP-ML-003": {
                                "work_package": {
                                    "primary_owner": {"canonical_name": "Asrın Dündar"}
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = lease._main(
                    [
                        "--caller-profile",
                        "batuhan",
                        "--policy-path",
                        str(pol),
                        "acquire",
                        "--wp-id",
                        "WP-ML-003",
                        "--session-id",
                        "s1",
                        "--agent-id",
                        "a1",
                        "--worktree-id",
                        "/tmp/w1",
                    ]
                )
            self.assertEqual(rc, 2)
            self.assertEqual(json.loads(buf.getvalue())["reason"], "OWNERSHIP_CONFLICT")


if __name__ == "__main__":
    unittest.main()
