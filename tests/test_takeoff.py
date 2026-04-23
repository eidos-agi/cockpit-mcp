"""Tests for ``cockpit_mcp.tools.takeoff``."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from cockpit_mcp.tools.takeoff import takeoff


def _init_git(path: Path) -> None:
    """Initialise a minimal git repo with one commit so ``git log`` works."""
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


def test_takeoff_no_bookmark(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    repo = tmp_path / "myproj"
    repo.mkdir()
    _init_git(repo)

    result = takeoff(str(repo))

    assert result["project_path"] == str(repo.resolve())
    assert result["bookmark"]["found"] is False
    assert result["bookmark"]["path"] is None
    assert result["bookmark"]["next_actions"] == []
    assert result["drift"]["detected"] is False
    assert result["dirty"] is False
    assert "RESUME" in result["brief"]
    # recent_commits has at least one entry from the initial commit.
    assert len(result["recent_commits"]) >= 1


def test_takeoff_bookmark_found_no_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    repo = tmp_path / "myproj"
    repo.mkdir()
    _init_git(repo)

    # Current HEAD hash for the bookmark (no drift).
    head = subprocess.run(
        ["git", "log", "--oneline", "-1"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    bookmarks = home / ".claude" / "bookmarks"
    bookmarks.mkdir(parents=True)
    bookmark = {
        "schema_version": "1.1",
        "session_id": "myproj-20260422-bookmark",
        "lifecycle_state": "paused",
        "project": {"path": str(repo.resolve()), "git_branch": "main"},
        "context": {"summary": "did X, did Y"},
        "workspace_state": {"last_commit": head},
        "next_actions": ["next-thing-1", "next-thing-2"],
        "blockers": ["waiting on alice"],
    }
    (bookmarks / "myproj-20260422-bookmark.json").write_text(
        json.dumps(bookmark), encoding="utf-8"
    )

    # Ensure the branch matches.
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)

    result = takeoff(str(repo))
    assert result["bookmark"]["found"] is True
    assert result["bookmark"]["summary"] == "did X, did Y"
    assert result["bookmark"]["next_actions"] == ["next-thing-1", "next-thing-2"]
    assert result["bookmark"]["blockers"] == ["waiting on alice"]
    assert result["bookmark"]["lifecycle_state"] == "paused"
    assert result["drift"]["detected"] is False
    assert "did X, did Y" in result["brief"]


def test_takeoff_bookmark_found_with_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    repo = tmp_path / "myproj"
    repo.mkdir()
    _init_git(repo)
    subprocess.run(["git", "branch", "-M", "feat/new-thing"], cwd=repo, check=True)

    bookmarks = home / ".claude" / "bookmarks"
    bookmarks.mkdir(parents=True)
    bookmark = {
        "schema_version": "1.1",
        "session_id": "myproj-older-bookmark",
        "lifecycle_state": "paused",
        "project": {"path": str(repo.resolve()), "git_branch": "main"},
        "context": {"summary": "older session"},
        "workspace_state": {"last_commit": "deadbeef some old message"},
        "next_actions": [],
        "blockers": [],
    }
    (bookmarks / "myproj-20260401-bookmark.json").write_text(
        json.dumps(bookmark), encoding="utf-8"
    )

    result = takeoff(str(repo))
    assert result["bookmark"]["found"] is True
    assert result["drift"]["detected"] is True
    # Two drift reasons: branch changed + last_commit mismatch.
    reasons = result["drift"]["reasons"]
    assert any("branch changed" in r for r in reasons)
    assert any("bookmark" in r.lower() for r in reasons)
    assert "DRIFT DETECTED" in result["brief"]


def test_takeoff_last_session_populated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    repo = tmp_path / "myproj"
    repo.mkdir()
    _init_git(repo)

    cockpit = repo / ".cockpit"
    cockpit.mkdir()
    state_payload = {
        "schema_version": "1.0",
        "cockpit": {"name": "myproj"},
        "watermarks": {},
        "counters": {"landings": 2},
        "sessions": [
            {
                "id": "sess-1",
                "started": "2026-04-20T10:00:00Z",
                "landed": "2026-04-20T12:00:00Z",
                "transcript_path": ".cockpit/sessions/s1/transcript.jsonl",
                "artifacts": {"ike_tasks": ["TASK-1"]},
            },
            {
                "id": "sess-2",
                "started": "2026-04-21T10:00:00Z",
                "landed": "2026-04-21T11:00:00Z",
                "transcript_path": ".cockpit/sessions/s2/transcript.jsonl",
                "artifacts": {"ike_tasks": ["TASK-2", "TASK-3"]},
            },
        ],
    }
    (cockpit / "state.json").write_text(json.dumps(state_payload), encoding="utf-8")

    result = takeoff(str(repo))
    assert result["last_session"] is not None
    assert result["last_session"]["id"] == "sess-2"
    assert result["last_session"]["artifacts"]["ike_tasks"] == ["TASK-2", "TASK-3"]


def test_takeoff_rejects_non_git_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    with pytest.raises(ValueError, match="not a git repository"):
        takeoff(str(tmp_path))


def test_takeoff_rejects_missing_path(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        takeoff(str(tmp_path / "does-not-exist"))
