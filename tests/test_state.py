"""Tests for ``cockpit_mcp.state``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cockpit_mcp.state import (
    CockpitState,
    SessionEntry,
    find_transcript,
    load_state,
    save_state,
    sentinel_exists,
    sentinel_path,
    write_sentinel,
)


def test_load_state_reads_canonical_file(cockpit_project: Path) -> None:
    state = load_state(cockpit_project)
    assert state.schema_version == "1.0"
    assert state.cockpit["name"] == "test-cockpit"
    assert state.counters["landings"] == 0
    assert state.sessions == []


def test_load_state_returns_default_when_missing(tmp_path: Path) -> None:
    # tmp_path has no .cockpit/state.json — should get a default, not raise.
    state = load_state(tmp_path)
    assert isinstance(state, CockpitState)
    assert state.schema_version == "1.0"
    assert state.sessions == []


def test_load_state_reads_legacy_root_state_json(tmp_path: Path, minimal_state_dict: dict) -> None:
    (tmp_path / "state.json").write_text(
        json.dumps(minimal_state_dict, indent=2), encoding="utf-8"
    )
    state = load_state(tmp_path)
    assert state.cockpit["name"] == "test-cockpit"


def test_save_state_roundtrip(tmp_path: Path) -> None:
    state = CockpitState(
        cockpit={"name": "roundtrip"},
        counters={"landings": 3},
        sessions=[
            SessionEntry(
                id="abc-123",
                started="2026-04-22T10:00:00Z",
                landed="2026-04-22T11:30:00Z",
                transcript_path=".cockpit/sessions/2026-04-22-demo/transcript.jsonl",
                summary_path=".cockpit/sessions/2026-04-22-demo/summary.md",
                artifacts={"ike_tasks": ["TASK-0001"]},
            )
        ],
    )
    save_state(tmp_path, state)

    canonical = tmp_path / ".cockpit" / "state.json"
    assert canonical.exists()

    reloaded = load_state(tmp_path)
    assert reloaded.counters["landings"] == 3
    assert len(reloaded.sessions) == 1
    assert reloaded.sessions[0].id == "abc-123"
    assert reloaded.sessions[0].artifacts["ike_tasks"] == ["TASK-0001"]


def test_state_allows_extra_fields(tmp_path: Path) -> None:
    # Real cockpits carry many fields beyond our schema; ensure we pass them through.
    payload = {
        "schema_version": "1.0",
        "cockpit": {"name": "extra"},
        "watermarks": {"last_land": "2026-04-22T12:00:00Z"},
        "counters": {"landings": 1},
        "sessions": [],
        "custom_top_level_field": {"opaque": True},
    }
    (tmp_path / ".cockpit").mkdir()
    (tmp_path / ".cockpit" / "state.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    state = load_state(tmp_path)
    dumped = state.model_dump()
    assert dumped["custom_top_level_field"] == {"opaque": True}


def test_sentinel_write_and_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    # Path.home() reads HOME on POSIX; on some environments we need to force it.
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    sid = "session-xyz"
    assert sentinel_exists(sid) is False
    assert sentinel_path(sid) == tmp_path / ".claude" / "cockpit-mcp" / f"{sid}.landed"

    write_sentinel(sid)
    assert sentinel_exists(sid) is True
    assert sentinel_path(sid).exists()


def test_find_transcript_returns_none_for_bogus_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    # ~/.claude/projects doesn't exist under tmp_path; should return None gracefully.
    assert find_transcript("does-not-exist-session-id") is None


def test_find_transcript_locates_real_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    projects = tmp_path / ".claude" / "projects" / "-some-project"
    projects.mkdir(parents=True)
    sid = "real-session"
    target = projects / f"{sid}.jsonl"
    target.write_text("{}\n", encoding="utf-8")

    found = find_transcript(sid)
    assert found == target
