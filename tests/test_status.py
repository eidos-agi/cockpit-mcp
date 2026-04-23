"""Tests for ``cockpit_mcp.tools.status``."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from cockpit_mcp.tools.status import status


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


def test_status_minimal_no_state_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    repo = tmp_path / "barebones"
    repo.mkdir()
    _init_git(repo, branch="main")

    result = status(str(repo))
    assert result["project_path"] == str(repo.resolve())
    assert result["cockpit"] == {}
    assert result["pilots"] == []
    assert result["counters"] == {}
    assert result["last_session"] is None
    assert result["stepproof_run"] is None
    assert result["ecosystem"] == {"hone": False, "nightingale": False}
    assert isinstance(result["summary"], str)
    assert len(result["summary"].splitlines()) >= 8


def test_status_rich_cockpit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    repo = tmp_path / "richproj"
    repo.mkdir()
    _init_git(repo, branch="main")

    cockpit = repo / ".cockpit"
    cockpit.mkdir()
    payload = {
        "schema_version": "1.0",
        "cockpit": {
            "name": "richproj",
            "version": "0.2.0",
            "pilots": ["daniel", "vybhav"],
        },
        "watermarks": {"last_land": "2026-04-20T10:00:00Z"},
        "counters": {"landings": 5, "sessions": 12},
        "sessions": [
            {
                "id": "sess-A",
                "started": "2026-04-19T09:00:00Z",
                "landed": "2026-04-19T12:00:00Z",
                "transcript_path": ".cockpit/sessions/a/transcript.jsonl",
                "artifacts": {"ike_tasks": ["TASK-1"]},
            }
        ],
    }
    (cockpit / "state.json").write_text(json.dumps(payload), encoding="utf-8")

    # Stepproof active run.
    sp = repo / ".stepproof"
    sp.mkdir()
    (sp / "active-run.json").write_text(
        json.dumps(
            {
                "template_id": "land-sequence",
                "current_step": 2,
                "status": "in_progress",
            }
        ),
        encoding="utf-8",
    )

    # Bookmark.
    bookmarks = home / ".claude" / "bookmarks"
    bookmarks.mkdir(parents=True)
    (bookmarks / "richproj-20260421-bookmark.json").write_text(
        json.dumps({"lifecycle_state": "paused"}), encoding="utf-8"
    )

    # Ecosystem dirs.
    (repo / ".hone").mkdir()

    result = status(str(repo))

    assert result["cockpit"]["name"] == "richproj"
    assert result["pilots"] == ["daniel", "vybhav"]
    assert result["counters"]["landings"] == 5
    assert result["last_session"]["id"] == "sess-A"
    assert result["stepproof_run"]["template_id"] == "land-sequence"
    assert result["stepproof_run"]["current_step"] == 2
    assert result["bookmark"]["found"] is True
    assert result["bookmark"]["lifecycle_state"] == "paused"
    assert result["ecosystem"]["hone"] is True
    assert result["ecosystem"]["nightingale"] is False

    summary_lines = result["summary"].splitlines()
    assert 8 <= len(summary_lines) <= 15
    assert any("richproj" in line for line in summary_lines)
    assert any("daniel" in line for line in summary_lines)


def test_status_summary_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    repo = tmp_path / "fmt"
    repo.mkdir()
    _init_git(repo, branch="main")
    result = status(str(repo))

    summary = result["summary"]
    assert "COCKPIT:" in summary
    assert "Git:" in summary
    assert "Bookmark:" in summary
    assert "Stepproof:" in summary
    assert "Ecosystem:" in summary


def test_status_dirty_tree_reflected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    repo = tmp_path / "dirty"
    repo.mkdir()
    _init_git(repo, branch="main")
    (repo / "new.txt").write_text("x\n", encoding="utf-8")

    result = status(str(repo))
    assert result["git"]["dirty"] is True
    assert result["git"]["uncommitted_count"] >= 1


def test_status_rejects_missing_path(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        status(str(tmp_path / "ghost"))
