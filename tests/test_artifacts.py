"""Tests for ``cockpit_mcp.artifacts``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cockpit_mcp.artifacts import (
    _project_slug,
    _sanitize_slug,
    append_session_to_state,
    write_bookmark,
    write_session_record,
)
from cockpit_mcp.state import SessionEntry, load_state

# ---- slug helpers ------------------------------------------------------------


def test_sanitize_slug_basic() -> None:
    assert _sanitize_slug("Hello World") == "hello-world"
    assert _sanitize_slug("abc_def!@#") == "abc-def"


def test_sanitize_slug_trims_to_max_len() -> None:
    raw = "a" * 100
    assert len(_sanitize_slug(raw)) == 40


def test_sanitize_slug_empty_fallback() -> None:
    assert _sanitize_slug("") == "session"
    assert _sanitize_slug("!!!") == "session"


def test_project_slug_uses_dir_name(tmp_path: Path) -> None:
    project = tmp_path / "Some_Project.Name"
    project.mkdir()
    assert _project_slug(project) == "some-project-name"


# ---- write_session_record ----------------------------------------------------


def test_write_session_record_creates_dir_and_files(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        '{"type": "user", "message": {"content": "hi"}}\n', encoding="utf-8"
    )

    artifacts = {"ike_tasks": ["TASK-1"], "prs_merged": []}
    session_dir = write_session_record(project, "abc-123", transcript, artifacts)

    assert session_dir.exists()
    assert session_dir.parent == project / ".cockpit" / "sessions"
    assert session_dir.name.endswith("-abc-123")

    # Copied transcript matches source bytes.
    copied = session_dir / "transcript.jsonl"
    assert copied.read_text(encoding="utf-8") == transcript.read_text(encoding="utf-8")

    # artifacts.json round-trips.
    saved = json.loads((session_dir / "artifacts.json").read_text(encoding="utf-8"))
    assert saved["ike_tasks"] == ["TASK-1"]

    # summary.md has headers and artifact links.
    summary = (session_dir / "summary.md").read_text(encoding="utf-8")
    assert summary.startswith("# Session ")
    assert "[transcript.jsonl]" in summary
    assert "[artifacts.json]" in summary


def test_write_session_record_tolerates_missing_transcript(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    session_dir = write_session_record(
        project, "no-transcript", tmp_path / "nope.jsonl", {}
    )
    assert (session_dir / "transcript.jsonl").exists()
    assert (session_dir / "transcript.jsonl").read_text(encoding="utf-8") == ""


def test_write_session_record_sanitizes_long_session_id(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    sid = "a" * 200
    session_dir = write_session_record(
        project, sid, tmp_path / "missing.jsonl", {}
    )
    # Slug should be at most 40 chars; the leading date is 10 chars + "-".
    slug = session_dir.name.split("-", 3)[-1]
    assert len(slug) <= 40


# ---- write_bookmark ----------------------------------------------------------


def test_write_bookmark_schema_matches_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    project = tmp_path / "cockpit-eidos"
    project.mkdir()

    ctx = {
        "summary": "shipped a thing",
        "goal": "ship the thing",
        "current_step": "Landed.",
    }
    ws = {
        "dirty": True,
        "uncommitted_files": ["foo.md"],
        "last_commit": "abc123 doing things",
        "git_branch": "main",
    }

    path = write_bookmark(
        project_path=project,
        session_id="sess-xyz",
        context=ctx,
        workspace_state=ws,
        next_actions=["do next thing"],
        blockers=[],
        lifecycle_state="done",
    )

    assert path.parent == tmp_path / ".claude" / "bookmarks"
    assert path.name.startswith("cockpit-eidos-")
    assert path.name.endswith("-bookmark.json")

    payload = json.loads(path.read_text(encoding="utf-8"))

    # The real bookmark at ~/.claude/bookmarks/cockpit-eidos-20260422-bookmark.json
    # has these top-level keys — we match the same schema.
    for key in (
        "schema_version",
        "session_id",
        "timestamp",
        "lifecycle_state",
        "project",
        "context",
        "workspace_state",
        "next_actions",
        "blockers",
        "confidence",
        "meta",
    ):
        assert key in payload, f"missing bookmark key: {key}"

    assert payload["schema_version"] == "1.1"
    assert payload["session_id"] == "sess-xyz"
    assert payload["lifecycle_state"] == "done"
    assert payload["project"]["path"] == str(project)
    assert payload["project"]["git_branch"] == "main"
    assert payload["context"]["summary"] == "shipped a thing"
    assert payload["workspace_state"]["uncommitted_files"] == ["foo.md"]
    assert payload["next_actions"] == ["do next thing"]
    assert payload["blockers"] == []
    assert payload["meta"]["created_by"] == "cockpit-mcp.land"


def test_write_bookmark_defaults_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    project = tmp_path / "proj"
    project.mkdir()

    path = write_bookmark(
        project_path=project,
        session_id="s",
        context={},
        workspace_state={},
        next_actions=[],
        blockers=[],
        lifecycle_state="paused",
    )
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["project"]["git_branch"] == "main"
    assert data["next_actions"] == []


# ---- append_session_to_state -------------------------------------------------


def test_append_session_roundtrip(cockpit_project: Path) -> None:
    entry = SessionEntry(
        id="s1",
        started="2026-04-22T10:00:00Z",
        landed="2026-04-22T11:00:00Z",
        transcript_path=".cockpit/sessions/2026-04-22-s1/transcript.jsonl",
        summary_path=".cockpit/sessions/2026-04-22-s1/summary.md",
        artifacts={"ike_tasks": ["TASK-100"]},
    )
    append_session_to_state(cockpit_project, entry)

    reloaded = load_state(cockpit_project)
    assert len(reloaded.sessions) == 1
    assert reloaded.sessions[0].id == "s1"
    assert reloaded.sessions[0].artifacts["ike_tasks"] == ["TASK-100"]
    assert reloaded.counters["landings"] == 1
    assert "last_land" in reloaded.watermarks


def test_append_session_increments_counter(cockpit_project: Path) -> None:
    for i in range(3):
        entry = SessionEntry(
            id=f"s{i}",
            started="2026-04-22T10:00:00Z",
            landed="2026-04-22T10:30:00Z",
            transcript_path=f".cockpit/sessions/2026-04-22-s{i}/transcript.jsonl",
        )
        append_session_to_state(cockpit_project, entry)

    reloaded = load_state(cockpit_project)
    assert reloaded.counters["landings"] == 3
    assert [s.id for s in reloaded.sessions] == ["s0", "s1", "s2"]
