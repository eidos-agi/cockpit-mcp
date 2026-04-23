"""State module for cockpit-mcp.

Owns:
- Pydantic models for ``.cockpit/state.json`` and the session entries within it
- Load/save helpers (tolerant of missing files and legacy ``state.json`` paths)
- Transcript discovery under ``~/.claude/projects/*/``
- Sentinel file primitives under ``~/.claude/cockpit-mcp/`` used by the stop hook
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SessionEntry(BaseModel):
    """One entry in ``CockpitState.sessions``.

    Matches the schema in ``docs/SPEC.md`` — one per landed session, append-only.
    """

    model_config = ConfigDict(extra="allow")

    id: str
    started: str
    landed: str | None = None
    transcript_path: str
    summary_path: str | None = None
    artifacts: dict[str, list[str]] = Field(default_factory=dict)


class CockpitState(BaseModel):
    """Shape of ``.cockpit/state.json``.

    Permissive by design — real cockpits carry fields beyond this schema
    (watermarks, pilot metadata, custom counters). We keep only what the MCP
    owns and pass everything else through via ``extra="allow"``.
    """

    model_config = ConfigDict(extra="allow")

    schema_version: str = "1.0"
    cockpit: dict[str, Any] = Field(default_factory=dict)
    watermarks: dict[str, Any] = Field(default_factory=dict)
    counters: dict[str, Any] = Field(default_factory=dict)
    sessions: list[SessionEntry] = Field(default_factory=list)


def _state_file(project_path: Path) -> Path:
    """Resolve the state file location.

    Prefer ``.cockpit/state.json``. Fall back to legacy ``state.json`` at the
    project root if only that exists. If neither exists, return the canonical
    ``.cockpit/state.json`` path so callers can create it.
    """
    canonical = project_path / ".cockpit" / "state.json"
    legacy = project_path / "state.json"
    if canonical.exists():
        return canonical
    if legacy.exists():
        return legacy
    return canonical


def load_state(project_path: Path) -> CockpitState:
    """Load cockpit state for ``project_path``.

    Returns a default ``CockpitState`` if no state file exists. Never raises
    on missing file. Malformed JSON still raises (explicit corruption).
    """
    path = _state_file(project_path)
    if not path.exists():
        return CockpitState()

    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return CockpitState()

    data = json.loads(raw)
    return CockpitState.model_validate(data)


def save_state(project_path: Path, state: CockpitState) -> None:
    """Persist cockpit state to ``.cockpit/state.json``.

    Always writes to the canonical ``.cockpit/state.json`` location, even if
    the loaded file was the legacy root-level ``state.json``. Creates the
    ``.cockpit/`` directory if absent.
    """
    canonical = project_path / ".cockpit" / "state.json"
    canonical.parent.mkdir(parents=True, exist_ok=True)
    payload = state.model_dump(mode="json", exclude_none=False)
    canonical.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def find_transcript(session_id: str) -> Path | None:
    """Discover the Claude Code transcript file for ``session_id``.

    Scans ``~/.claude/projects/*/`` for ``{session_id}.jsonl``. Returns the
    first match, or ``None`` if no transcript is found.
    """
    projects_root = Path.home() / ".claude" / "projects"
    if not projects_root.exists():
        return None

    for project_dir in projects_root.iterdir():
        if not project_dir.is_dir():
            continue
        candidate = project_dir / f"{session_id}.jsonl"
        if candidate.exists():
            return candidate
    return None


def sentinel_path(session_id: str) -> Path:
    """Return the path of the sentinel file for ``session_id``.

    Does not create the file — just returns where it would live. The stop
    hook reads this; ``write_sentinel`` creates it when land completes.
    """
    return Path.home() / ".claude" / "cockpit-mcp" / f"{session_id}.landed"


def write_sentinel(session_id: str) -> None:
    """Create the ``{session_id}.landed`` sentinel file.

    Creates the parent directory if needed. Writing the file is the signal
    to the stop hook that ``land`` completed successfully for this session.
    """
    path = sentinel_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def sentinel_exists(session_id: str) -> bool:
    """Return True if the sentinel file for ``session_id`` exists."""
    return sentinel_path(session_id).exists()
