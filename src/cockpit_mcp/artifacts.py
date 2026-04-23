"""Artifact writers — session records, bookmarks, and state updates.

Three pure functions that persist the bookkeeping side of land:

- ``write_session_record`` — the per-session directory under
  ``<project>/.cockpit/sessions/<YYYY-MM-DD>-<slug>/`` with transcript,
  artifacts.json, and a Phase A stub summary.md.
- ``write_bookmark`` — the ``~/.claude/bookmarks/<slug>-<YYYYMMDD>-bookmark.json``
  file matching the schema the existing ``/land`` skill writes by hand.
- ``append_session_to_state`` — append a ``SessionEntry`` to ``.cockpit/state.json``,
  bump counters, update watermarks. Uses ``state.load_state`` / ``state.save_state``.

All writers are idempotent enough to be safe to retry — they overwrite what
they own, they never mutate what they don't.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cockpit_mcp.state import CockpitState, SessionEntry, load_state, save_state

SLUG_MAX_LEN = 40
BOOKMARK_SCHEMA_VERSION = "1.1"


def _utc_now_iso() -> str:
    """Return current UTC time as an ISO 8601 string with trailing ``Z``."""
    return datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_today_compact() -> str:
    """Return today's UTC date as ``YYYYMMDD``."""
    return datetime.now(tz=UTC).strftime("%Y%m%d")


def _utc_today_iso_date() -> str:
    """Return today's UTC date as ``YYYY-MM-DD``."""
    return datetime.now(tz=UTC).strftime("%Y-%m-%d")


def _sanitize_slug(raw: str, max_len: int = SLUG_MAX_LEN) -> str:
    """Lowercase and replace non-alphanumeric-or-dash characters with ``-``.

    Trims to ``max_len``. Empty or all-punctuation inputs fall back to
    ``"session"`` so the directory name is always valid.
    """
    if not raw:
        return "session"
    cleaned = re.sub(r"[^a-zA-Z0-9-]+", "-", raw).strip("-").lower()
    if not cleaned:
        return "session"
    return cleaned[:max_len]


def _project_slug(project_path: Path) -> str:
    """Derive a project slug from the directory name, sanitized."""
    return _sanitize_slug(project_path.name) or "project"


def write_session_record(
    project_path: Path,
    session_id: str,
    transcript_src: Path,
    artifacts: dict,
) -> Path:
    """Create ``<project>/.cockpit/sessions/<YYYY-MM-DD>-<slug>/`` and fill it.

    Writes:
      - ``transcript.jsonl`` — copy of ``transcript_src``
      - ``artifacts.json`` — the provided artifacts dict verbatim
      - ``summary.md`` — Phase A stub with headers + artifact links

    Returns the session directory path.
    """
    project_path = Path(project_path)
    transcript_src = Path(transcript_src)

    slug = _sanitize_slug(session_id)
    session_dir_name = f"{_utc_today_iso_date()}-{slug}"
    session_dir = project_path / ".cockpit" / "sessions" / session_dir_name
    session_dir.mkdir(parents=True, exist_ok=True)

    transcript_dst = session_dir / "transcript.jsonl"
    if transcript_src.exists():
        shutil.copy2(transcript_src, transcript_dst)
    else:
        # Leave an empty marker so downstream tooling doesn't trip on a missing file.
        transcript_dst.write_text("", encoding="utf-8")

    (session_dir / "artifacts.json").write_text(
        json.dumps(artifacts, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    (session_dir / "summary.md").write_text(
        _stub_summary_markdown(session_id, session_dir_name, artifacts),
        encoding="utf-8",
    )

    return session_dir


def _stub_summary_markdown(session_id: str, session_dir_name: str, artifacts: dict) -> str:
    """Build the Phase A summary.md stub.

    Phase D will replace this with an auto-generated recap. For now it is a
    minimal index: headers + links to the artifacts.json and transcript so the
    directory is human-navigable the moment it is created.
    """
    lines: list[str] = [
        f"# Session {session_id}",
        "",
        f"Directory: `{session_dir_name}`",
        "",
        "## Summary",
        "",
        "_Phase D will auto-generate a recap here. For now, see the transcript and artifacts."
        "_",
        "",
        "## Artifacts",
        "",
        "- [transcript.jsonl](./transcript.jsonl)",
        "- [artifacts.json](./artifacts.json)",
        "",
    ]

    if artifacts:
        lines.append("### Summary of artifacts")
        lines.append("")
        for key, value in sorted(artifacts.items()):
            if isinstance(value, list):
                lines.append(f"- **{key}** ({len(value)}): {', '.join(map(str, value)) or '—'}")
            else:
                lines.append(f"- **{key}**: {value}")
        lines.append("")

    return "\n".join(lines)


def write_bookmark(
    project_path: Path,
    session_id: str,
    context: dict,
    workspace_state: dict,
    next_actions: list[str],
    blockers: list[str],
    lifecycle_state: str,
) -> Path:
    """Write a bookmark under ``~/.claude/bookmarks/`` matching schema 1.1.

    The schema mirrors what the existing ``/land`` skill writes today — see
    ``/Users/dshanklinbv/.claude/bookmarks/cockpit-eidos-20260422-bookmark.json``
    for a real example. Callers provide the semantic fields; we stamp the
    timestamp, session id, and project metadata.

    Returns the bookmark path.
    """
    project_path = Path(project_path)

    bookmark_dir = Path.home() / ".claude" / "bookmarks"
    bookmark_dir.mkdir(parents=True, exist_ok=True)

    slug = _project_slug(project_path)
    bookmark_path = bookmark_dir / f"{slug}-{_utc_today_compact()}-bookmark.json"

    # Project block is normalized; callers may have passed a git_branch via
    # workspace_state or we infer it (we do not shell out — leave branch to caller).
    git_branch = workspace_state.get("git_branch", "main") if workspace_state else "main"

    payload: dict[str, Any] = {
        "schema_version": BOOKMARK_SCHEMA_VERSION,
        "session_id": session_id,
        "timestamp": _utc_now_iso(),
        "lifecycle_state": lifecycle_state,
        "project": {
            "path": str(project_path),
            "git_branch": git_branch,
        },
        "context": context or {},
        "workspace_state": workspace_state or {},
        "next_actions": list(next_actions or []),
        "blockers": list(blockers or []),
        "confidence": {"level": "medium", "risk_areas": []},
        "meta": {"created_by": "cockpit-mcp.land"},
    }

    bookmark_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return bookmark_path


def append_session_to_state(project_path: Path, entry: SessionEntry) -> None:
    """Append ``entry`` to ``state.sessions``, bump landings, update watermark.

    Uses ``state.load_state`` + ``state.save_state`` so this cooperates with the
    canonical/legacy file-location logic already in place.
    """
    project_path = Path(project_path)
    state: CockpitState = load_state(project_path)

    state.sessions.append(entry)

    landings = int(state.counters.get("landings", 0) or 0)
    state.counters["landings"] = landings + 1

    state.watermarks["last_land"] = _utc_now_iso()

    save_state(project_path, state)
