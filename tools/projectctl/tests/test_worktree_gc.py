"""Tests for safe fail-closed Git worktree GC (CHG-130)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path


def _load_wgc():
    path = Path(__file__).resolve().parents[2] / "operations/worktree_gc.py"
    spec = importlib.util.spec_from_file_location("worktree_gc", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def test_worktree_gc_protects_dirty_unmerged_active_and_leased(tmp_path: Path) -> None:
    wgc = _load_wgc()
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    (repo / "f.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-m", "base")

    clean_merged = tmp_path / "wt-clean-merged"
    dirty_merged = tmp_path / "wt-dirty-merged"
    unmerged = tmp_path / "wt-unmerged"
    active_cwd = tmp_path / "wt-active"
    leased = tmp_path / "wt-leased"

    for p in (clean_merged, dirty_merged, active_cwd, leased):
        _git(repo, "worktree", "add", "--detach", str(p), "main")
    _git(repo, "worktree", "add", "-b", "feat/unmerged", str(unmerged), "main")
    (unmerged / "new.txt").write_text("work\n", encoding="utf-8")
    _git(unmerged, "add", "new.txt")
    _git(unmerged, "commit", "-m", "unmerged work")
    (dirty_merged / "untracked.txt").write_text("keep\n", encoding="utf-8")

    decisions = wgc.evaluate_worktrees(
        repo,
        target_ref="main",
        cwds={active_cwd.resolve()},
        leased_paths={leased.resolve()},
    )
    by_path = {Path(d.path).name: d for d in decisions}
    assert by_path["wt-clean-merged"].eligible is True
    assert "DIRTY_OR_UNTRACKED" in by_path["wt-dirty-merged"].reasons
    assert "NOT_ANCESTOR_OF_MAIN" in by_path["wt-unmerged"].reasons
    assert "ACTIVE_PROCESS_CWD" in by_path["wt-active"].reasons
    assert "ACTIVE_EXECUTION_LEASE" in by_path["wt-leased"].reasons

    after = wgc.apply_gc(repo, decisions)
    after_by_name = {Path(d.path).name: d for d in after}
    assert after_by_name["wt-clean-merged"].removed is True
    assert not clean_merged.exists()
    for kept in (dirty_merged, unmerged, active_cwd, leased):
        assert kept.exists()
        assert after_by_name[kept.name].removed is False
