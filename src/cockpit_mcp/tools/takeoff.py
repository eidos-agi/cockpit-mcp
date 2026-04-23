"""``takeoff`` tool — session boot brief.

Reads the most recent bookmark for this project, runs git state queries, loads
``.cockpit/state.json``, and returns a structured brief plus a human-readable
summary suitable for printing by the ``/takeoff`` skill.

Pure-function tool: no side effects. Only reads from git and disk.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from cockpit_mcp.state import load_state


def _git(args: list[str], cwd: Path) -> str:
    """Run a git command, returning stdout (stripped) or empty string on failure."""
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
    inside = _git(["rev-parse", "--is-inside-work-tree"], path)
    return inside == "true"


def _find_bookmark(project_path: Path) -> Path | None:
    """Find newest bookmark matching this project's slug.

    Slug is the basename of ``project_path``. Bookmarks live at
    ``~/.claude/bookmarks/<anything>-bookmark.json``. We match any bookmark
    whose filename starts with the slug OR whose JSON ``project.path`` matches
    the project path. Picks most recent by mtime.
    """
    bookmarks_dir = Path.home() / ".claude" / "bookmarks"
    if not bookmarks_dir.exists():
        return None

    slug = project_path.name
    project_abs = str(project_path.resolve())

    candidates: list[Path] = []
    for entry in bookmarks_dir.iterdir():
        if not entry.is_file():
            continue
        if not entry.name.endswith("-bookmark.json"):
            continue

        # Cheap prefix match on filename slug first.
        if entry.name.startswith(slug + "-") or entry.name.startswith(slug + "."):
            candidates.append(entry)
            continue

        # Fallback: parse and compare project.path.
        try:
            raw = entry.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError):
            continue
        bm_path = (data.get("project") or {}).get("path")
        if bm_path and str(Path(bm_path).resolve()) == project_abs:
            candidates.append(entry)

    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _parse_bookmark(path: Path) -> dict[str, Any]:
    """Read and parse a bookmark JSON file, returning a subset of fields."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "found": True,
            "path": str(path),
            "summary": None,
            "next_actions": [],
            "blockers": [],
            "lifecycle_state": None,
        }

    context = data.get("context") or {}
    summary = context.get("summary") if isinstance(context, dict) else None
    next_actions = data.get("next_actions") or []
    blockers = data.get("blockers") or []
    lifecycle_state = data.get("lifecycle_state")

    if not isinstance(next_actions, list):
        next_actions = []
    if not isinstance(blockers, list):
        blockers = []

    return {
        "found": True,
        "path": str(path),
        "summary": summary,
        "next_actions": [str(a) for a in next_actions],
        "blockers": [str(b) for b in blockers],
        "lifecycle_state": lifecycle_state,
        "_raw": data,
    }


def _compute_drift(bookmark_data: dict[str, Any], branch: str, recent_commits: list[str]) -> dict:
    """Compare bookmark's recorded state against current git state.

    Returns ``{"detected": bool, "reasons": [str, ...]}``.
    """
    reasons: list[str] = []
    raw = bookmark_data.get("_raw") if bookmark_data.get("found") else None
    if not isinstance(raw, dict):
        return {"detected": False, "reasons": []}

    project = raw.get("project") or {}
    bm_branch = project.get("git_branch") if isinstance(project, dict) else None
    if bm_branch and branch and bm_branch != branch:
        reasons.append(f"branch changed from {bm_branch} to {branch}")

    workspace = raw.get("workspace_state") or {}
    bm_last_commit = workspace.get("last_commit") if isinstance(workspace, dict) else None
    if bm_last_commit and recent_commits:
        # bookmark's last_commit may be "hash message" — extract hash.
        bm_hash = str(bm_last_commit).split()[0] if bm_last_commit else ""
        current_hashes = [c.split()[0] for c in recent_commits if c]
        if bm_hash and current_hashes and bm_hash != current_hashes[0]:
            if bm_hash in current_hashes:
                idx = current_hashes.index(bm_hash)
                reasons.append(f"HEAD moved {idx} commit(s) past bookmark")
            else:
                reasons.append("HEAD no longer matches bookmark's last_commit")

    return {"detected": len(reasons) > 0, "reasons": reasons}


def _render_brief(
    branch: str,
    dirty: bool,
    uncommitted_count: int,
    bookmark: dict[str, Any],
    drift: dict,
    last_session: dict | None,
) -> str:
    """Compose a 3–5 line human-readable brief."""
    lines: list[str] = []

    if bookmark.get("found") and bookmark.get("summary"):
        summary = str(bookmark["summary"])
        # Truncate long summaries to keep the brief tight.
        if len(summary) > 240:
            summary = summary[:237] + "..."
        lifecycle = bookmark.get("lifecycle_state") or "unknown"
        lines.append(f"RESUME: {summary} | State: {lifecycle}")
    elif last_session is not None:
        lines.append(
            f"RESUME: prior session {last_session.get('id', '?')} landed at "
            f"{last_session.get('landed', '?')}"
        )
    else:
        lines.append("RESUME: no prior bookmark or session found — fresh takeoff")

    dirty_label = f"yes ({uncommitted_count} files)" if dirty else "no"
    lines.append(f"Branch: {branch or '?'} | Dirty: {dirty_label}")

    next_actions = bookmark.get("next_actions") or []
    if next_actions:
        numbered = "  ".join(f"{i + 1}. {a}" for i, a in enumerate(next_actions[:3]))
        lines.append(f"Next: {numbered}")

    blockers = bookmark.get("blockers") or []
    if blockers:
        lines.append(f"Blockers: {blockers[0]}")

    if drift.get("detected"):
        lines.append("DRIFT DETECTED: " + "; ".join(drift.get("reasons", [])))

    return "\n".join(lines)


def takeoff(project_path: str) -> dict:
    """Session boot — brief the agent on where we left off.

    Resolves the project path, queries git, reads the latest bookmark matching
    this project's slug, loads ``.cockpit/state.json``, and computes drift.

    Returns a dict with git state, bookmark fields, last session entry, drift
    detection, and a human-readable ``brief`` string.
    """
    path = Path(project_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"project_path does not exist: {path}")
    if not path.is_dir():
        raise NotADirectoryError(f"project_path is not a directory: {path}")
    if not _is_git_repo(path):
        raise ValueError(f"project_path is not a git repository: {path}")

    # Git state.
    branch = _git(["branch", "--show-current"], path)
    porcelain = _git(["status", "--porcelain"], path)
    uncommitted_files: list[str] = []
    if porcelain:
        for line in porcelain.splitlines():
            # porcelain format: 2 status chars + space + path
            if len(line) >= 4:
                uncommitted_files.append(line[3:].strip())
    dirty = len(uncommitted_files) > 0

    recent_raw = _git(["log", "--oneline", "-5"], path)
    recent_commits = recent_raw.splitlines() if recent_raw else []
    last_commit = recent_commits[0] if recent_commits else ""

    # Bookmark.
    bookmark_path = _find_bookmark(path)
    if bookmark_path is None:
        bookmark: dict[str, Any] = {
            "found": False,
            "path": None,
            "summary": None,
            "next_actions": [],
            "blockers": [],
            "lifecycle_state": None,
        }
    else:
        bookmark = _parse_bookmark(bookmark_path)

    # Cockpit state — last session entry if any.
    state = load_state(path)
    last_session: dict | None = None
    if state.sessions:
        entry = state.sessions[-1]
        last_session = {
            "id": entry.id,
            "landed": entry.landed or "",
            "artifacts": entry.artifacts,
        }

    # Drift.
    drift = _compute_drift(bookmark, branch, recent_commits)

    # Brief.
    brief = _render_brief(
        branch=branch,
        dirty=dirty,
        uncommitted_count=len(uncommitted_files),
        bookmark=bookmark,
        drift=drift,
        last_session=last_session,
    )

    # Strip internal _raw field before returning.
    bookmark_out = {k: v for k, v in bookmark.items() if not k.startswith("_")}

    return {
        "project_path": str(path),
        "branch": branch,
        "dirty": dirty,
        "uncommitted_files": uncommitted_files,
        "last_commit": last_commit,
        "recent_commits": recent_commits,
        "bookmark": bookmark_out,
        "last_session": last_session,
        "drift": drift,
        "brief": brief,
    }
