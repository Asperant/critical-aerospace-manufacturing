#!/usr/bin/env python3
"""Safe Git worktree inventory and garbage collector (FND-13 / CHG-130).

Read-only dry-run by default. Never force-removes worktrees, never touches
dirty/untracked/unmerged/active/protected directories, and only prunes clean
worktrees whose HEAD commit is a verified ancestor of origin/main.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

PROTECTED_BASENAMES = frozenset(
    {
        "project",
        "s7-auto003-chg109",
        "s7-core005-simulator-history-reader",
    }
)


@dataclass(frozen=True)
class WorktreeDecision:
    path: str
    head: str
    branch: str
    eligible: bool
    reasons: tuple[str, ...]
    removed: bool = False


def parse_worktree_porcelain(text: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for line in text.splitlines() + [""]:
        if not line.strip():
            if cur:
                entries.append(cur)
                cur = {}
            continue
        if " " in line:
            k, v = line.split(" ", 1)
            cur[k] = v
        else:
            cur[line] = "1"
    return entries


def active_process_cwds() -> set[Path]:
    cwds: set[Path] = set()
    proc = Path("/proc")
    if not proc.is_dir():
        return cwds
    for child in proc.iterdir():
        if not child.name.isdigit():
            continue
        try:
            cwds.add(Path(os.path.realpath(child / "cwd")))
        except OSError:
            continue
    return cwds


def active_lease_worktrees() -> set[Path]:
    out: set[Path] = set()
    cli = Path("/usr/local/bin/cap-plane-lease")
    if not cli.is_file():
        return out
    res = subprocess.run(
        [str(cli), "list"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip().startswith("{"):
        return out
    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return out
    if isinstance(data, dict):
        for rec in data.values():
            if isinstance(rec, dict) and rec.get("worktree_id"):
                out.add(Path(str(rec["worktree_id"])).resolve())
    return out


def _is_under_any(path: Path, parents: set[Path]) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    for parent in parents:
        if rp == parent or parent in rp.parents or rp in parent.parents:
            return True
    return False


def evaluate_worktrees(
    repo: Path,
    *,
    target_ref: str = "origin/main",
    current_user: str | None = None,
    cwds: set[Path] | None = None,
    leased_paths: set[Path] | None = None,
) -> list[WorktreeDecision]:
    user = current_user or getpass.getuser()
    raw = subprocess.check_output(
        ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
        text=True,
    )
    entries = parse_worktree_porcelain(raw)
    proc_cwds = active_process_cwds() if cwds is None else cwds
    leases = active_lease_worktrees() if leased_paths is None else leased_paths
    decisions: list[WorktreeDecision] = []

    for idx, entry in enumerate(entries):
        wt = Path(entry["worktree"])
        head = entry.get("HEAD", "")
        branch = entry.get("branch", "DETACHED")
        reasons: list[str] = []

        if idx == 0:
            reasons.append("PRIMARY_WORKTREE")
        if wt.name in PROTECTED_BASENAMES:
            reasons.append("PROTECTED_NAME")
        if "prunable" in entry or not wt.exists():
            reasons.append("MISSING_OR_PRUNABLE")
            decisions.append(
                WorktreeDecision(str(wt), head, branch, False, tuple(reasons))
            )
            continue
        if "locked" in entry:
            reasons.append("GIT_WORKTREE_LOCKED")
        try:
            owner = wt.owner()
            if owner != user:
                reasons.append(f"OWNER_MISMATCH:{owner}")
        except (OSError, KeyError):
            reasons.append("OWNER_UNVERIFIABLE")
        if _is_under_any(wt, proc_cwds):
            reasons.append("ACTIVE_PROCESS_CWD")
        if _is_under_any(wt, leases):
            reasons.append("ACTIVE_EXECUTION_LEASE")

        git_dir_file = wt / ".git"
        if git_dir_file.is_file():
            git_ref = git_dir_file.read_text(encoding="utf-8", errors="ignore").strip()
            if git_ref.startswith("gitdir:"):
                gd = Path(git_ref.split(":", 1)[1].strip())
                if not gd.is_absolute():
                    gd = wt / gd
                if (gd / "index.lock").exists():
                    reasons.append("INDEX_LOCK_PRESENT")

        st = subprocess.run(
            ["git", "-C", str(wt), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )
        if st.returncode != 0:
            reasons.append("GIT_STATUS_ERROR")
        elif st.stdout.strip():
            reasons.append("DIRTY_OR_UNTRACKED")

        if not head:
            reasons.append("MISSING_HEAD")
        else:
            anc = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "merge-base",
                    "--is-ancestor",
                    head,
                    target_ref,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if anc.returncode != 0:
                reasons.append("NOT_ANCESTOR_OF_MAIN")

        decisions.append(
            WorktreeDecision(
                path=str(wt),
                head=head,
                branch=branch,
                eligible=(len(reasons) == 0),
                reasons=tuple(reasons),
            )
        )
    return decisions


def apply_gc(
    repo: Path,
    decisions: Sequence[WorktreeDecision],
    *,
    limit: int | None = None,
) -> list[WorktreeDecision]:
    updated: list[WorktreeDecision] = []
    removed_count = 0
    for item in decisions:
        if not item.eligible or (limit is not None and removed_count >= limit):
            updated.append(item)
            continue
        res = subprocess.run(
            ["git", "-C", str(repo), "worktree", "remove", item.path],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and not Path(item.path).exists():
            removed_count += 1
            updated.append(
                WorktreeDecision(
                    path=item.path,
                    head=item.head,
                    branch=item.branch,
                    eligible=True,
                    reasons=item.reasons,
                    removed=True,
                )
            )
        else:
            updated.append(
                WorktreeDecision(
                    path=item.path,
                    head=item.head,
                    branch=item.branch,
                    eligible=True,
                    reasons=(*item.reasons, "REMOVE_FAILED_NON_FORCED"),
                    removed=False,
                )
            )
    return updated


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--target-ref", default="origin/main")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args(argv)

    decisions = evaluate_worktrees(args.repo, target_ref=args.target_ref)
    if args.apply:
        decisions = apply_gc(args.repo, decisions, limit=args.limit)

    payload = {
        "schema_version": "cap-worktree-gc-v1",
        "repo": str(args.repo),
        "target_ref": args.target_ref,
        "apply": args.apply,
        "total": len(decisions),
        "eligible_count": sum(1 for d in decisions if d.eligible),
        "removed_count": sum(1 for d in decisions if d.removed),
        "preserved_count": sum(1 for d in decisions if not d.removed),
        "items": [asdict(d) for d in decisions],
    }
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
