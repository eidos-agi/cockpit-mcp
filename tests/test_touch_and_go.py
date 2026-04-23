"""Tests for ``cockpit_mcp.tools.touch_and_go``."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from cockpit_mcp.state import load_state
from cockpit_mcp.tools.touch_and_go import touch_and_go


def _init_git(path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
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


def test_touch_and_go_writes_bookmark_and_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    repo = tmp_path / "myproj"
    repo.mkdir()
    _init_git(repo)

    result = touch_and_go(str(repo), note="paused for lunch")

    bookmark_path = Path(result["bookmark_path"])
    assert bookmark_path.exists()
    assert bookmark_path.parent == home / ".claude" / "bookmarks"
    assert "touchandgo" in bookmark_path.name
    assert bookmark_path.name.startswith("myproj-touchandgo-")

    data = json.loads(bookmark_path.read_text(encoding="utf-8"))
    assert data["lifecycle_state"] == "paused"
    assert data["project"]["path"] == str(repo.resolve())
    assert data["context"]["summary"] == "paused for lunch"
    assert data["meta"]["created_by"] == "touch-and-go"
    assert data["meta"]["note"] == "paused for lunch"

    # State watermark updated.
    state = load_state(repo)
    assert "last_touch_and_go" in state.watermarks

    # Return dict surface checks.
    assert result["timestamp"].endswith("Z")
    assert result["note"] == "paused for lunch"


def test_touch_and_go_no_note_default_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    repo = tmp_path / "proj2"
    repo.mkdir()
    _init_git(repo)

    result = touch_and_go(str(repo))
    data = json.loads(Path(result["bookmark_path"]).read_text(encoding="utf-8"))
    assert data["context"]["summary"] == "mid-session checkpoint (touch-and-go)"
    assert data["meta"]["note"] == ""


def test_touch_and_go_idempotent_repeat_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    repo = tmp_path / "proj3"
    repo.mkdir()
    _init_git(repo)

    r1 = touch_and_go(str(repo), note="first")
    r2 = touch_and_go(str(repo), note="second")

    # Both calls must have succeeded with valid bookmark paths.
    assert Path(r1["bookmark_path"]).exists()
    assert Path(r2["bookmark_path"]).exists()
    # State watermark reflects the most recent call's timestamp.
    state = load_state(repo)
    assert state.watermarks.get("last_touch_and_go") == r2["timestamp"]


def test_touch_and_go_with_dirty_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    repo = tmp_path / "proj4"
    repo.mkdir()
    _init_git(repo)
    # Add an untracked file so the tree is dirty.
    (repo / "scratch.txt").write_text("wip\n", encoding="utf-8")

    result = touch_and_go(str(repo), note="wip")
    assert result["dirty"] is True
    data = json.loads(Path(result["bookmark_path"]).read_text(encoding="utf-8"))
    assert data["workspace_state"]["dirty"] is True
    assert any(
        "scratch.txt" in f for f in data["workspace_state"]["uncommitted_files"]
    )


def test_touch_and_go_rejects_non_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    with pytest.raises(ValueError, match="not a git repository"):
        touch_and_go(str(tmp_path))
