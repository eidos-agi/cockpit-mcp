"""The ``land`` flow — the load-bearing tool.

Two phases, separated by pilot confirmation:

1. ``land(project_path, session_id, pilot_notes)`` — find the transcript,
   archive it into the session directory, extract candidate follow-ups via
   ``claude -p``, and drop a transaction file in ``/tmp`` describing what was
   done so the caller can pass state back in phase 2.

2. ``finalize_land(transaction_file, confirmed_indices, created_ike_task_ids,
   additional_artifacts, lifecycle_state, pilot_notes)`` — the ``/land`` skill
   has shown candidates, pilot has picked the ones to commit, skill called
   ``ike.task_create`` for each, and now we stamp the session record with the
   real task ids, append to state, write the bookmark, and drop the Stop-hook
   sentinel.

The transaction file is a plain JSON blob; its path is returned from phase 1
and passed back to phase 2. This keeps both functions stateless — the skill
carries the handle between calls, and a crash between phases leaves a
recoverable file rather than lost work.
"""

from __future__ import annotations

import json
import logging
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cockpit_mcp.artifacts import (
    _utc_now_iso,
    append_session_to_state,
    write_bookmark,
    write_session_record,
)
from cockpit_mcp.extraction import ExtractionError, extract_ike_candidates
from cockpit_mcp.state import (
    SessionEntry,
    find_transcript,
    sentinel_path,
    write_sentinel,
)

logger = logging.getLogger(__name__)

TRANSACTION_PREFIX = "cockpit-mcp-"
TRANSACTION_SUFFIX = ".json"


def _transaction_path(session_id: str) -> Path:
    """Return the ``/tmp`` transaction path for a given session id."""
    tmp_root = Path(tempfile.gettempdir())
    return tmp_root / f"{TRANSACTION_PREFIX}{session_id}{TRANSACTION_SUFFIX}"


def _write_transaction(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _read_transaction(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"transaction file did not contain a JSON object: {path}")
    return data


def land(
    project_path: str,
    session_id: str,
    pilot_notes: str = "",
) -> dict:
    """Phase 1 of land — archive + extract, return candidates for confirmation.

    The caller (the ``/land`` skill) surfaces the candidates to the pilot and
    then calls :func:`finalize_land` with the confirmed indices and the
    resulting ike task ids.

    Returns a dict with the session directory, archived transcript path, the
    candidate list, and the transaction file path the caller must pass back to
    ``finalize_land``.
    """
    project = Path(project_path)

    # Resolve transcript. Do not raise if missing — we still want to land
    # something; write_session_record copes with a missing source.
    transcript_src = find_transcript(session_id)

    candidates: list[dict] = []
    extraction_error: str | None = None

    if transcript_src is None:
        logger.warning(
            "no transcript found for session %s; skipping extraction", session_id
        )
    else:
        try:
            extracted = extract_ike_candidates(transcript_src)
            candidates = [c.model_dump() for c in extracted]
        except ExtractionError as exc:
            extraction_error = str(exc)
            logger.warning("extraction skipped: %s", exc)

    # Seed artifacts with empty lists for each type the schema expects.
    initial_artifacts: dict[str, list[str]] = {
        "ike_tasks": [],
        "prs_merged": [],
        "nightingale_incidents": [],
        "skill_diffs": [],
        "visionlog_decisions": [],
    }

    session_dir = write_session_record(
        project,
        session_id,
        transcript_src if transcript_src is not None else Path("/nonexistent"),
        initial_artifacts,
    )

    archived_transcript = session_dir / "transcript.jsonl"

    transaction_path = _transaction_path(session_id)
    payload = {
        "schema_version": "1.0",
        "session_id": session_id,
        "project_path": str(project),
        "session_dir": str(session_dir),
        "transcript_path": str(archived_transcript),
        "candidates": candidates,
        "extraction_error": extraction_error,
        "pilot_notes": pilot_notes,
        "started": _utc_now_iso(),
    }
    _write_transaction(transaction_path, payload)

    return {
        "session_id": session_id,
        "session_dir": str(session_dir),
        "transcript_path": str(archived_transcript),
        "candidates": candidates,
        "transaction_file": str(transaction_path),
        "extraction_error": extraction_error,
    }


def finalize_land(
    transaction_file: str,
    confirmed_indices: list[int],
    created_ike_task_ids: list[str],
    additional_artifacts: dict | None = None,
    lifecycle_state: str = "done",
    pilot_notes: str = "",
) -> dict:
    """Phase 2 of land — record created tasks, bookmark, drop sentinel.

    ``confirmed_indices`` is carried for auditability (we write it into the
    artifacts file), but ``created_ike_task_ids`` is the source of truth for
    what actually got filed in ike — the skill is responsible for the real
    ``ike.task_create`` calls.

    ``additional_artifacts`` may include ``prs_merged``, ``nightingale_incidents``,
    ``skill_diffs``, ``visionlog_decisions`` — anything the skill wants recorded
    against this session.
    """
    tx_path = Path(transaction_file)
    if not tx_path.exists():
        raise FileNotFoundError(f"transaction file missing: {tx_path}")

    tx = _read_transaction(tx_path)

    session_id: str = tx["session_id"]
    project_path = Path(tx["project_path"])
    session_dir = Path(tx["session_dir"])
    candidates: list[dict] = tx.get("candidates", []) or []
    started: str = tx.get("started") or _utc_now_iso()

    # Build the final artifacts dict.
    extras = dict(additional_artifacts or {})
    artifacts: dict[str, Any] = {
        "ike_tasks": list(created_ike_task_ids or []),
        "prs_merged": list(extras.pop("prs_merged", []) or []),
        "nightingale_incidents": list(extras.pop("nightingale_incidents", []) or []),
        "skill_diffs": list(extras.pop("skill_diffs", []) or []),
        "visionlog_decisions": list(extras.pop("visionlog_decisions", []) or []),
    }
    # Pass through any additional artifact categories the caller invented.
    for key, value in extras.items():
        artifacts[key] = value

    # Audit trail inside the session directory.
    landed_at = _utc_now_iso()
    audit: dict[str, Any] = {
        "session_id": session_id,
        "started": started,
        "landed": landed_at,
        "lifecycle_state": lifecycle_state,
        "pilot_notes": pilot_notes or tx.get("pilot_notes", ""),
        "candidates_extracted": candidates,
        "confirmed_indices": list(confirmed_indices or []),
        "created_ike_task_ids": list(created_ike_task_ids or []),
        "artifacts": artifacts,
    }
    (session_dir / "artifacts.json").write_text(
        json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # Append session entry to state.json.
    # Paths in the entry are stored relative to the project root when possible
    # — the bookmark and state references are more portable that way.
    entry = SessionEntry(
        id=session_id,
        started=started,
        landed=landed_at,
        transcript_path=_relative_to(session_dir / "transcript.jsonl", project_path),
        summary_path=_relative_to(session_dir / "summary.md", project_path),
        artifacts={k: v for k, v in artifacts.items() if isinstance(v, list)},
    )
    append_session_to_state(project_path, entry)

    # Bookmark.
    confirmed_titles = [
        candidates[i].get("title", f"candidate[{i}]")
        for i in confirmed_indices
        if 0 <= i < len(candidates)
    ]
    next_actions = [
        f"Track: {title}" for title in confirmed_titles if title
    ] or ["Resume where last session left off"]

    summary = (
        pilot_notes
        or tx.get("pilot_notes", "")
        or "Session landed via cockpit-mcp."
    )
    bookmark_path = write_bookmark(
        project_path=project_path,
        session_id=session_id,
        context={
            "summary": summary,
            "goal": "",
            "current_step": f"landed ({lifecycle_state})",
        },
        workspace_state={
            "dirty": False,
            "git_branch": "main",
            "session_dir": str(session_dir),
        },
        next_actions=next_actions,
        blockers=[],
        lifecycle_state=lifecycle_state,
    )

    # Stop-hook sentinel — must be the last side effect so the hook can only
    # "release" the session once everything above succeeded.
    write_sentinel(session_id)
    sentinel = sentinel_path(session_id)

    # Remove the transaction file — it has served its purpose.
    try:
        tx_path.unlink()
    except FileNotFoundError:
        pass

    # Re-read state just to report the post-commit count.
    from cockpit_mcp.state import load_state

    landings = int(load_state(project_path).counters.get("landings", 0) or 0)

    return {
        "session_dir": str(session_dir),
        "bookmark_path": str(bookmark_path),
        "sentinel_path": str(sentinel),
        "landings_count": landings,
        "created_ike_task_ids": list(created_ike_task_ids or []),
    }


def _relative_to(path: Path, root: Path) -> str:
    """Best-effort relative path; fall back to absolute if ``path`` is outside
    ``root``.
    """
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


# Silence unused-import warnings for helpers imported for side-effect ergonomics.
__all__ = ["land", "finalize_land"]

# `datetime`/`timezone` not used here directly but kept importable for tests
# that patch the module-level _utc_now_iso reference.
_ = (datetime, timezone)
