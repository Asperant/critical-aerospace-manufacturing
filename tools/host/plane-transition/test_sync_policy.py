import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import sync_policy


def _make_policy(repo: Path) -> dict:
    doc = repo / "docs/04_Work_Breakdown_Structure.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("# WBS\n", encoding="utf-8")
    policy = {
        "source_manifest": {
            "docs/04_Work_Breakdown_Structure.md": hashlib.sha256(
                doc.read_bytes()
            ).hexdigest()
        },
        "contexts": {
            "WP-CORE-001": {
                "work_package": {"primary_owner": {"canonical_name": "Asrın Dündar"}}
            }
        },
    }
    policy["policy_digest"] = hashlib.sha256(
        json.dumps(policy, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    return policy


class SyncPolicyTests(unittest.TestCase):
    def test_activate_freshness_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            staged = base / "staged.json"
            p1 = _make_policy(repo)
            staged.write_text(json.dumps(p1), encoding="utf-8")
            p_dest = base / "etc/transition-policy.json"
            c_dest = base / "etc/catalog.json"
            s_dir = base / "state"

            res1 = sync_policy.activate_policy(staged, repo, p_dest, c_dest, s_dir)
            self.assertEqual(res1["status"], "FRESH")
            self.assertTrue(sync_policy.freshness_report(p_dest, repo, s_dir)["fresh"])

            # Update source & stage p2
            (repo / "docs/04_Work_Breakdown_Structure.md").write_text(
                "# WBS v2\n", encoding="utf-8"
            )
            self.assertFalse(sync_policy.freshness_report(p_dest, repo, s_dir)["fresh"])
            p2 = _make_policy(repo)
            staged.write_text(json.dumps(p2), encoding="utf-8")
            res2 = sync_policy.activate_policy(staged, repo, p_dest, c_dest, s_dir)
            self.assertEqual(res2["policy_digest"], p2["policy_digest"])

            # Rollback restores p1
            rb = sync_policy.rollback_policy(p_dest, c_dest, s_dir)
            self.assertEqual(rb["status"], "ROLLED_BACK")
            restored = json.loads(p_dest.read_text(encoding="utf-8"))
            self.assertEqual(restored["policy_digest"], p1["policy_digest"])

    def test_invalid_digest_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            p = _make_policy(repo)
            p["policy_digest"] = "0" * 64
            staged = base / "staged.json"
            staged.write_text(json.dumps(p), encoding="utf-8")
            with self.assertRaises(ValueError):
                sync_policy.activate_policy(
                    staged, repo, base / "p.json", base / "c.json", base / "state"
                )


if __name__ == "__main__":
    unittest.main()
