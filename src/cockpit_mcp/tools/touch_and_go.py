"""``touch_and_go`` tool — mid-session checkpoint.

Bookmark the current workspace state without closing the session. Does NOT
write the land sentinel; this is explicitly a "still flying" marker.

Writes ``~/.claude/bookmarks/<slug>-touchandgo-<timestamp>-bookmark.json`` and
updates ``.cockpit/state.json`` watermark ``last_touch_and_go``.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from cockpit_mcp.state import load_state, save_state


def _git(args: list[str], cwd: Path) -> str:
    """Run a git command, returning stdout (stripped) or empty on failure."""
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def _is_git_repo(path: Path) -> bool:
    """Return True if ``path`` is inside a git working tree."""
    return _git(["rev-parse", "--is-inside-work-tree"], path) == "true"


def _now_iso() -> str:
    """ISO 8601 UTC timestamp, seconds precision, with ``Z`` suffix."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _compact_timestamp() -> str:
    """Filesystem-safe timestamp for bookmark filenames."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def touch_and_go(project_path: str, note: str = "") -> dict:
    """Mid-session checkpoint. Bookmark without closing the session.

    Writes a ``touchandgo`` bookmark with ``lifecycle_state = "paused"`` and
    bumps ``watermarks.last_touch_and_go`` in ``.cockpit/state.json``. Does
    NOT write the land sentinel (this is not a close).

    Idempotent on repeat calls in the same second: the filename includes a
    UTC timestamp, so two quick calls will overwrite the same file — that's
    fine, it's a checkpoint, not a ledger.
    """
    path = Path(project_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"project_path does not exist: {path}")
    if not path.is_dir():
        raise NotADirectoryError(f"project_path is not a directory: {path}")
    if not _is_git_repo(path):
        raise ValueError(f"project_path is not a git repository: {path}")

    slug = path.name
    timestamp_iso = _now_iso()
    timestamp_tag = _compact_timestamp()

    # Git state.
    branch = _git(["branch", "--show-current"], path)
    porcelain = _git(["status", "--porcelain"], path)
    uncommitted_files: list[str] = []
    if porcelain:
        for line in porcelain.splitlines():
            if len(line) >= 4:
                uncommitted_files.append(line[3:].strip())
    dirty = len(uncommitted_files) > 0
    last_commit = _git(["log", "--oneline", "-1"], path)

    # Build bookmark payload.
    bookmark_payload = {
        "schema_version": "1.1",
        "session_id": f"{slug}-touchandgo-{timestamp_tag}",
        "timestamp": timestamp_iso,
        "lifecycle_state": "paused",
        "project": {
            "path": str(path),
            "git_branch": branch,
        },
        "context": {
            "summary": note or "mid-session checkpoint (touch-and-go)",
        },
        "workspace_state": {
            "dirty": dirty,
            "uncommitted_files": uncommitted_files,
            "last_commit": last_commit,
        },
        "next_actions": [],
        "blockers": [],
        "confidence": {"level": "medium"},
        "meta": {
            "created_by": "touch-and-go",
            "note": note,
        },
    }

    # Write bookmark.
    bookmarks_dir = Path.home() / ".claude" / "bookmarks"
    bookmarks_dir.mkdir(parents=True, exist_ok=True)
    bookmark_path = (
        bookmarks_dir / f"{slug}-touchandgo-{timestamp_tag}-bookmark.json"
    )
    bookmark_path.write_text(
        json.dumps(bookmark_payload, indent=2) + "\n", encoding="utf-8"
    )

    # Update state.json watermark.
    state = load_state(path)
    if not isinstance(state.watermarks, dict):
        state.watermarks = {}
    state.watermarks["last_touch_and_go"] = timestamp_iso
    save_state(path, state)

    return {
        "bookmark_path": str(bookmark_path),
        "timestamp": timestamp_iso,
        "branch": branch,
        "dirty": dirty,
        "note": note,
    }
