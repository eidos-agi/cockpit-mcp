"""Tests for ``cockpit_mcp.tools.land``.

End-to-end tests stay fully offline — we mock ``extract_ike_candidates`` to
avoid any subprocess invocation of ``claude``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cockpit_mcp.extraction import IkeCandidate
from cockpit_mcp.state import load_state, sentinel_exists
from cockpit_mcp.tools import land as land_mod
from cockpit_mcp.tools.land import finalize_land, land


def _prepare_transcript(home: Path, session_id: str, body: str) -> Path:
    """Write a fake Claude Code transcript under ``~/.claude/projects/...``."""
    project_dir = home / ".claude" / "projects" / "-some-project"
    project_dir.mkdir(parents=True)
    transcript = project_dir / f"{session_id}.jsonl"
    transcript.write_text(body, encoding="utf-8")
    return transcript


@pytest.fixture
def fake_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect ``Path.home()`` under a tmp_path for the whole test."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


@pytest.fixture
def project_dir(tmp_path: Path) -> Path:
    project = tmp_path / "workdir" / "my-cockpit"
    project.mkdir(parents=True)
    # Seed a .cockpit/state.json so append_session_to_state has something to work with.
    cockpit = project / ".cockpit"
    cockpit.mkdir()
    (cockpit / "state.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "cockpit": {"name": "my-cockpit"},
                "watermarks": {},
                "counters": {"landings": 0},
                "sessions": [],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return project


def test_land_phase_1_writes_transaction_and_session_dir(
    fake_home: Path,
    project_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_id = "session-1"
    _prepare_transcript(
        fake_home,
        session_id,
        '{"type": "user", "message": {"content": "please track setting up X"}}\n',
    )

    fake_candidates = [
        IkeCandidate(
            title="Set up X",
            description="user explicitly asked",
            confidence=0.9,
            transcript_quote="please track setting up X",
        ),
        IkeCandidate(title="Write docs", confidence=0.4),
    ]
    monkeypatch.setattr(
        "cockpit_mcp.tools.land.extract_ike_candidates",
        lambda *a, **k: fake_candidates,
    )

    result = land(project_path=str(project_dir), session_id=session_id)

    assert result["session_id"] == session_id
    assert len(result["candidates"]) == 2
    assert result["candidates"][0]["title"] == "Set up X"

    # Session dir was created.
    session_dir = Path(result["session_dir"])
    assert session_dir.exists()
    assert (session_dir / "transcript.jsonl").exists()
    assert (session_dir / "artifacts.json").exists()
    assert (session_dir / "summary.md").exists()

    # Transaction file is valid JSON in /tmp.
    tx_path = Path(result["transaction_file"])
    assert tx_path.exists()
    tx = json.loads(tx_path.read_text(encoding="utf-8"))
    assert tx["session_id"] == session_id
    assert tx["project_path"] == str(project_dir)
    assert len(tx["candidates"]) == 2

    # Sentinel NOT yet written — that only happens at finalize.
    assert not sentinel_exists(session_id)

    # State not yet appended to.
    state = load_state(project_dir)
    assert state.counters.get("landings", 0) == 0
    assert state.sessions == []

    # Cleanup: remove the tx file so we don't leak into other tests.
    tx_path.unlink(missing_ok=True)


def test_land_handles_missing_transcript(
    fake_home: Path,
    project_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No transcript file on disk — land should not blow up.
    called = {"n": 0}

    def should_not_be_called(*a, **k):
        called["n"] += 1
        return []

    monkeypatch.setattr(
        "cockpit_mcp.tools.land.extract_ike_candidates", should_not_be_called
    )

    result = land(project_path=str(project_dir), session_id="ghost-session")
    assert result["candidates"] == []
    assert Path(result["transaction_file"]).exists()
    assert called["n"] == 0  # extraction skipped when no transcript
    Path(result["transaction_file"]).unlink(missing_ok=True)


def test_finalize_land_full_flow(
    fake_home: Path,
    project_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_id = "session-final"
    _prepare_transcript(
        fake_home,
        session_id,
        '{"type": "user", "message": {"content": "track A, and also B, and C"}}\n',
    )

    fake_candidates = [
        IkeCandidate(title="Do A", confidence=0.9),
        IkeCandidate(title="Do B", confidence=0.7),
        IkeCandidate(title="Do C", confidence=0.3),
    ]
    monkeypatch.setattr(
        "cockpit_mcp.tools.land.extract_ike_candidates",
        lambda *a, **k: fake_candidates,
    )

    phase1 = land(project_path=str(project_dir), session_id=session_id)
    tx_file = phase1["transaction_file"]

    # Pilot picked indices 0 and 1, skill called ike.task_create, came back with ids.
    phase2 = finalize_land(
        transaction_file=tx_file,
        confirmed_indices=[0, 1],
        created_ike_task_ids=["TASK-900", "TASK-901"],
        additional_artifacts={
            "prs_merged": ["eidosagi.com#42"],
            "nightingale_incidents": [],
        },
        lifecycle_state="done",
        pilot_notes="Session complete.",
    )

    # Sentinel now exists.
    assert sentinel_exists(session_id)
    assert phase2["sentinel_path"].endswith(f"{session_id}.landed")

    # State.json updated.
    state = load_state(project_dir)
    assert state.counters["landings"] == 1
    assert len(state.sessions) == 1
    entry = state.sessions[0]
    assert entry.id == session_id
    assert entry.artifacts["ike_tasks"] == ["TASK-900", "TASK-901"]
    assert entry.artifacts["prs_merged"] == ["eidosagi.com#42"]
    assert "last_land" in state.watermarks

    # Bookmark written.
    bookmark_path = Path(phase2["bookmark_path"])
    assert bookmark_path.exists()
    bookmark = json.loads(bookmark_path.read_text(encoding="utf-8"))
    assert bookmark["session_id"] == session_id
    assert bookmark["lifecycle_state"] == "done"
    # next_actions should mention the two confirmed titles.
    actions_text = "\n".join(bookmark["next_actions"])
    assert "Do A" in actions_text
    assert "Do B" in actions_text
    assert "Do C" not in actions_text

    # artifacts.json in session dir has audit trail.
    session_dir = Path(phase1["session_dir"])
    audit = json.loads((session_dir / "artifacts.json").read_text(encoding="utf-8"))
    assert audit["confirmed_indices"] == [0, 1]
    assert audit["created_ike_task_ids"] == ["TASK-900", "TASK-901"]
    assert audit["lifecycle_state"] == "done"
    assert len(audit["candidates_extracted"]) == 3

    # Transaction file was deleted.
    assert not Path(tx_file).exists()

    # Reported count matches.
    assert phase2["landings_count"] == 1


def test_finalize_land_missing_transaction_raises(
    fake_home: Path, project_dir: Path, tmp_path: Path
) -> None:
    with pytest.raises(FileNotFoundError):
        finalize_land(
            transaction_file=str(tmp_path / "nope.json"),
            confirmed_indices=[],
            created_ike_task_ids=[],
        )


def test_finalize_land_with_no_confirmations(
    fake_home: Path,
    project_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 'clean' session with nothing to track still lands successfully."""
    session_id = "session-empty"
    _prepare_transcript(
        fake_home,
        session_id,
        '{"type": "user", "message": {"content": "just chatting"}}\n',
    )
    monkeypatch.setattr(
        "cockpit_mcp.tools.land.extract_ike_candidates", lambda *a, **k: []
    )

    phase1 = land(project_path=str(project_dir), session_id=session_id)
    phase2 = finalize_land(
        transaction_file=phase1["transaction_file"],
        confirmed_indices=[],
        created_ike_task_ids=[],
    )
    assert sentinel_exists(session_id)
    assert phase2["landings_count"] == 1
    state = load_state(project_dir)
    assert state.sessions[0].artifacts["ike_tasks"] == []


def test_finalize_land_extra_artifact_categories(
    fake_home: Path,
    project_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Any extra artifact keys the caller invents are passed through to the audit."""
    session_id = "session-extra"
    _prepare_transcript(
        fake_home,
        session_id,
        '{"type": "user", "message": {"content": "x"}}\n',
    )
    monkeypatch.setattr(
        "cockpit_mcp.tools.land.extract_ike_candidates", lambda *a, **k: []
    )

    phase1 = land(project_path=str(project_dir), session_id=session_id)
    finalize_land(
        transaction_file=phase1["transaction_file"],
        confirmed_indices=[],
        created_ike_task_ids=[],
        additional_artifacts={"custom_category": ["thing-1"]},
    )
    session_dir = Path(phase1["session_dir"])
    audit = json.loads((session_dir / "artifacts.json").read_text(encoding="utf-8"))
    assert audit["artifacts"]["custom_category"] == ["thing-1"]


def test_land_module_exports(tmp_path: Path) -> None:
    """The module's public API is just land and finalize_land."""
    assert "land" in land_mod.__all__
    assert "finalize_land" in land_mod.__all__
