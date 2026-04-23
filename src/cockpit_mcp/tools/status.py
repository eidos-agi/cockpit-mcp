"""``status`` tool — instrument-panel summary. Non-mutating.

Gathers a snapshot of the cockpit for quick pilot orientation:
- Cockpit metadata (name, version, pilots, counters) from ``.cockpit/state.json``
- Git state (branch, dirty count, unpushed count)
- Most recent landed session
- Active stepproof run (if ``.stepproof/active-run.json`` exists)
- Most recent bookmark's lifecycle state
- Presence of ``.hone/`` and ``.nightingale/`` sibling ecosystem dirs

Returns the full dict and a ``summary`` field — 8–15 lines ready to print.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from cockpit_mcp.state import load_state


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


def _find_bookmark(project_path: Path) -> Path | None:
    """Find newest bookmark matching this project's slug (by filename prefix)."""
    bookmarks_dir = Path.home() / ".claude" / "bookmarks"
    if not bookmarks_dir.exists():
        return None
    slug = project_path.name
    candidates: list[Path] = []
    for entry in bookmarks_dir.iterdir():
        if not entry.is_file() or not entry.name.endswith("-bookmark.json"):
            continue
        if entry.name.startswith(slug + "-") or entry.name.startswith(slug + "."):
            candidates.append(entry)
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _read_bookmark_state(bookmark_path: Path | None) -> dict[str, Any]:
    """Read a bookmark and extract ``lifecycle_state``. Returns a small dict."""
    if bookmark_path is None:
        return {"found": False, "lifecycle_state": None, "path": None}
    try:
        data = json.loads(bookmark_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"found": True, "lifecycle_state": None, "path": str(bookmark_path)}
    return {
        "found": True,
        "lifecycle_state": data.get("lifecycle_state"),
        "path": str(bookmark_path),
    }


def _read_stepproof_run(project_path: Path) -> dict[str, Any] | None:
    """Return a minimal view of ``.stepproof/active-run.json`` if present."""
    active = project_path / ".stepproof" / "active-run.json"
    if not active.exists():
        return None
    try:
        data = json.loads(active.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"template_id": None, "current_step": None, "status": None, "malformed": True}
    return {
        "template_id": data.get("template_id"),
        "current_step": data.get("current_step"),
        "status": data.get("status"),
    }


def _git_state(path: Path) -> dict[str, Any]:
    """Collect basic git facts: branch, dirty count, unpushed count."""
    branch = _git(["branch", "--show-current"], path)
    porcelain = _git(["status", "--porcelain"], path)
    uncommitted_count = 0
    if porcelain:
        uncommitted_count = len(porcelain.splitlines())

    unpushed_count = 0
    # @{u} errors out without an upstream; that's fine — returns "".
    unpushed = _git(["log", "@{u}..HEAD", "--oneline"], path)
    if unpushed:
        unpushed_count = len(unpushed.splitlines())

    last_commit = _git(["log", "--oneline", "-1"], path)

    return {
        "branch": branch,
        "dirty": uncommitted_count > 0,
        "uncommitted_count": uncommitted_count,
        "unpushed_count": unpushed_count,
        "last_commit": last_commit,
    }


def _render_summary(
    cockpit_meta: dict[str, Any],
    git_state: dict[str, Any],
    last_session: dict | None,
    stepproof_run: dict[str, Any] | None,
    bookmark_state: dict[str, Any],
    ecosystem_presence: dict[str, bool],
    pilots: list[str],
    counters: dict[str, Any],
) -> str:
    """Compose the human-readable summary (8–15 lines)."""
    name = cockpit_meta.get("name") or "(unnamed)"
    version = cockpit_meta.get("version") or "-"
    lines: list[str] = []
    lines.append(f"COCKPIT: {name} (v{version})")

    pilot_str = ", ".join(pilots) if pilots else "(none)"
    lines.append(f"Pilots: {pilot_str}")

    landings = counters.get("landings", 0) if isinstance(counters, dict) else 0
    sessions_ct = counters.get("sessions", 0) if isinstance(counters, dict) else 0
    lines.append(f"Counters: landings={landings}  sessions={sessions_ct}")

    branch = git_state.get("branch") or "?"
    dirty_label = "dirty" if git_state.get("dirty") else "clean"
    lines.append(
        f"Git: branch={branch}  {dirty_label}  "
        f"uncommitted={git_state.get('uncommitted_count', 0)}  "
        f"unpushed={git_state.get('unpushed_count', 0)}"
    )
    if git_state.get("last_commit"):
        lines.append(f"HEAD: {git_state['last_commit']}")

    if last_session:
        lines.append(
            f"Last session: {last_session.get('id', '?')} landed {last_session.get('landed', '?')}"
        )
    else:
        lines.append("Last session: (none recorded)")

    if bookmark_state.get("found"):
        lines.append(
            f"Bookmark: {bookmark_state.get('lifecycle_state') or '(no lifecycle_state)'}"
        )
    else:
        lines.append("Bookmark: (none found)")

    if stepproof_run:
        lines.append(
            f"Stepproof: {stepproof_run.get('template_id') or '?'} "
            f"step={stepproof_run.get('current_step') or '?'} "
            f"status={stepproof_run.get('status') or '?'}"
        )
    else:
        lines.append("Stepproof: (no active run)")

    eco_bits = []
    if ecosystem_presence.get("hone"):
        eco_bits.append(".hone")
    if ecosystem_presence.get("nightingale"):
        eco_bits.append(".nightingale")
    lines.append("Ecosystem: " + (", ".join(eco_bits) if eco_bits else "(none detected)"))

    return "\n".join(lines)


def status(project_path: str) -> dict:
    """Instrument-panel summary. Non-mutating.

    Works even on a bare project with no ``.cockpit/state.json`` — fields
    default to sensible empty values. The ``summary`` field is a multi-line
    string ready for direct printing.
    """
    path = Path(project_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"project_path does not exist: {path}")
    if not path.is_dir():
        raise NotADirectoryError(f"project_path is not a directory: {path}")

    # Cockpit metadata from state.json (tolerant of missing file).
    state = load_state(path)
    cockpit_meta = dict(state.cockpit) if isinstance(state.cockpit, dict) else {}
    counters = dict(state.counters) if isinstance(state.counters, dict) else {}
    watermarks = dict(state.watermarks) if isinstance(state.watermarks, dict) else {}

    # Pilots list — look in cockpit.pilots (list) or top-level pilots.
    pilots_val = cockpit_meta.get("pilots")
    if isinstance(pilots_val, list):
        pilots = [str(p) for p in pilots_val]
    else:
        extra_pilots = state.model_dump().get("pilots")
        pilots = [str(p) for p in extra_pilots] if isinstance(extra_pilots, list) else []

    # Git state (only if this is a git repo — otherwise return a placeholder).
    if _is_git_repo(path):
        git_state = _git_state(path)
    else:
        git_state = {
            "branch": "",
            "dirty": False,
            "uncommitted_count": 0,
            "unpushed_count": 0,
            "last_commit": "",
            "is_git_repo": False,
        }

    # Most recent session entry.
    last_session: dict | None = None
    if state.sessions:
        entry = state.sessions[-1]
        last_session = {
            "id": entry.id,
            "started": entry.started,
            "landed": entry.landed or "",
            "artifacts": entry.artifacts,
        }

    # Stepproof active run.
    stepproof_run = _read_stepproof_run(path)

    # Bookmark lifecycle state.
    bookmark_path = _find_bookmark(path)
    bookmark_state = _read_bookmark_state(bookmark_path)

    # Ecosystem presence.
    ecosystem_presence = {
        "hone": (path / ".hone").exists(),
        "nightingale": (path / ".nightingale").exists(),
    }

    summary = _render_summary(
        cockpit_meta=cockpit_meta,
        git_state=git_state,
        last_session=last_session,
        stepproof_run=stepproof_run,
        bookmark_state=bookmark_state,
        ecosystem_presence=ecosystem_presence,
        pilots=pilots,
        counters=counters,
    )

    return {
        "project_path": str(path),
        "cockpit": cockpit_meta,
        "pilots": pilots,
        "counters": counters,
        "watermarks": watermarks,
        "git": git_state,
        "last_session": last_session,
        "stepproof_run": stepproof_run,
        "bookmark": bookmark_state,
        "ecosystem": ecosystem_presence,
        "summary": summary,
    }
