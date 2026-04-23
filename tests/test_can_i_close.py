"""Tests for ``cockpit_mcp.tools.can_i_close``."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from cockpit_mcp.tools.can_i_close import can_i_close


def _init_git(path: Path, branch: str = "main") -> None:
    subprocess.run(["git", "init", "-q", "-b", branch], cwd=path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "t@t.com"], cwd=path, check=True
    )
    subprocess.run(["git", "config", "user.name", "t"], cwd=path, check=True)
    subprocess.run(
        ["git", "config", "commit.gpgsign", "false"], cwd=path, check=True
    )
    (path / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "initial"], cwd=path, check=True
    )


def _setup_upstream(repo: Path, upstream: Path, branch: str = "main") -> None:
    """Create a bare repo and wire ``repo`` to push/pull against it."""
    subprocess.run(["git", "init", "-q", "--bare", "-b", branch], cwd=upstream, check=True)
    subprocess.run(
        ["git", "remote", "add", "origin", str(upstream)], cwd=repo, check=True
    )
    subprocess.run(["git", "push", "-q", "-u", "origin", branch], cwd=repo, check=True)


def test_can_i_close_clear_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    repo = tmp_path / "clean"
    upstream = tmp_path / "upstream.git"
    repo.mkdir()
    upstream.mkdir()
    _init_git(repo, branch="feat/clean")
    _setup_upstream(repo, upstream, branch="feat/clean")

    result = can_i_close(str(repo))
    assert result["verdict"] == "CLEAR"
    assert result["blocks"] == []
    assert result["warnings"] == []
    assert "merge_conflicts" in result["checks_run"]


def test_can_i_close_warns_on_important_untracked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    repo = tmp_path / "dirty"
    upstream = tmp_path / "up.git"
    repo.mkdir()
    upstream.mkdir()
    _init_git(repo, branch="feat/work")
    _setup_upstream(repo, upstream, branch="feat/work")
    # Important untracked file (not on denylist).
    (repo / "important_notes.md").write_text("TODO\n", encoding="utf-8")
    # Unimportant untracked file (ignored).
    (repo / ".DS_Store").write_text("x", encoding="utf-8")

    result = can_i_close(str(repo))
    assert result["verdict"] == "WARN"
    assert any("important_notes.md" in w for w in result["warnings"])
    # .DS_Store should not surface as a warning.
    assert not any(".DS_Store" in w for w in result["warnings"])


def test_can_i_close_blocks_on_unpushed_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    repo = tmp_path / "protected"
    upstream = tmp_path / "up.git"
    repo.mkdir()
    upstream.mkdir()
    _init_git(repo, branch="main")
    _setup_upstream(repo, upstream, branch="main")

    # Commit locally without pushing → unpushed on main.
    (repo / "file.txt").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "local-only"], cwd=repo, check=True
    )

    result = can_i_close(str(repo))
    assert result["verdict"] == "BLOCK"
    assert any(
        "unpushed" in b and "main" in b for b in result["blocks"]
    )


def test_can_i_close_blocks_on_merge_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    repo = tmp_path / "conflicted"
    repo.mkdir()
    _init_git(repo, branch="main")

    # Create a branch and diverge.
    subprocess.run(
        ["git", "checkout", "-q", "-b", "feature"], cwd=repo, check=True
    )
    (repo / "file.txt").write_text("feature branch\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "feature"], cwd=repo, check=True
    )

    subprocess.run(
        ["git", "checkout", "-q", "main"], cwd=repo, check=True
    )
    (repo / "file.txt").write_text("main branch\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "main"], cwd=repo, check=True)

    # Force a conflict by merging feature into main.
    merge = subprocess.run(
        ["git", "merge", "feature"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    # Merge must fail with conflict.
    assert merge.returncode != 0

    result = can_i_close(str(repo))
    assert result["verdict"] == "BLOCK"
    assert any("merge conflict" in b for b in result["blocks"])


def test_can_i_close_non_protected_branch_allows_unpushed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unpushed commits on a feature branch are WARN-or-CLEAR, not BLOCK."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    repo = tmp_path / "featurebranch"
    upstream = tmp_path / "up.git"
    repo.mkdir()
    upstream.mkdir()
    _init_git(repo, branch="feat/experiment")
    _setup_upstream(repo, upstream, branch="feat/experiment")

    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "wip"], cwd=repo, check=True)

    result = can_i_close(str(repo))
    # No BLOCKS — feature branch unpushed commits are fine.
    assert result["verdict"] != "BLOCK"
    assert result["blocks"] == []
