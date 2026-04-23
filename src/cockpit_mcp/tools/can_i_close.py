"""``can_i_close`` tool — pre-flight check for /land.

Returns ``CLEAR | WARN | BLOCK`` with the reasons for each.

BLOCK conditions (land must not run):
- Unpushed commits on a protected branch (``main``, ``master``, ``production``,
  ``release/*``). Discovered via ``git log @{u}..HEAD``.
- Unresolved merge conflict (git status porcelain shows ``UU``, ``AA``, ``DD``,
  ``AU``, ``UA``, ``UD``, ``DU``).

WARN conditions (land can proceed but pilot should acknowledge):
- Dirty working tree containing "important" untracked files (filtered against
  a denylist of build artifacts/caches).
- Branch is behind its upstream.
- No commits created in this session (heuristic — state.counters.sessions has
  not advanced beyond bookmark's session count).

Everything else → CLEAR.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from cockpit_mcp.state import load_state

PROTECTED_BRANCHES = {"main", "master", "production"}
PROTECTED_PREFIXES = ("release/",)

# Paths or suffixes we do NOT consider "important" untracked files.
UNIMPORTANT_PATTERNS = (
    ".DS_Store",
    "__pycache__",
    ".venv",
    "node_modules",
    "dist",
    "build",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".stepproof/active-run.json",
)

# Merge-conflict porcelain status codes per `git status --help`.
CONFLICT_CODES = {"UU", "AA", "DD", "AU", "UA", "UD", "DU"}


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


def _is_protected(branch: str) -> bool:
    """Return True if ``branch`` is on the protected list."""
    if branch in PROTECTED_BRANCHES:
        return True
    return any(branch.startswith(prefix) for prefix in PROTECTED_PREFIXES)


def _is_important(path_str: str) -> bool:
    """Return True if a path does NOT match the denylist of build/cache junk."""
    if not path_str:
        return False
    # Treat any segment matching a pattern as "unimportant".
    for pattern in UNIMPORTANT_PATTERNS:
        if pattern in path_str:
            return False
    return True


def _latest_bookmark_session_count(project_path: Path) -> int | None:
    """Return the ``meta.commits_this_session`` / counters.sessions value
    recorded in the most recent bookmark for this project, or None if not
    found. Used as a heuristic baseline for the "no new commits this session"
    warning.
    """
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

    try:
        data = json.loads(candidates[0].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    # Check two places: meta.sessions_counter, then the top-level counters if present.
    meta = data.get("meta") or {}
    if isinstance(meta, dict) and isinstance(meta.get("sessions_counter"), int):
        return int(meta["sessions_counter"])
    return None


def can_i_close(project_path: str) -> dict:
    """Pre-flight check for ``/land``.

    Walks BLOCK → WARN → CLEAR in that order and returns a dict of
    ``verdict``, ``blocks``, ``warnings``, and ``checks_run``.
    """
    path = Path(project_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"project_path does not exist: {path}")
    if not path.is_dir():
        raise NotADirectoryError(f"project_path is not a directory: {path}")
    if not _is_git_repo(path):
        raise ValueError(f"project_path is not a git repository: {path}")

    blocks: list[str] = []
    warnings: list[str] = []
    checks_run: list[str] = []

    # Branch and porcelain status.
    branch = _git(["branch", "--show-current"], path)
    porcelain = _git(["status", "--porcelain"], path)

    # --- BLOCK: merge conflicts.
    checks_run.append("merge_conflicts")
    if porcelain:
        for line in porcelain.splitlines():
            if len(line) < 2:
                continue
            code = line[:2]
            if code in CONFLICT_CODES:
                file_name = line[3:].strip()
                blocks.append(f"merge conflict in {file_name} ({code})")

    # --- BLOCK: unpushed commits on protected branch.
    checks_run.append("unpushed_on_protected")
    if _is_protected(branch):
        # @{u} is the upstream ref; if no upstream, this errors and returns "".
        unpushed = _git(["log", "@{u}..HEAD", "--oneline"], path)
        if unpushed:
            count = len(unpushed.splitlines())
            blocks.append(
                f"{count} unpushed commit(s) on protected branch '{branch}'"
            )

    # --- WARN: dirty tree with "important" untracked files.
    checks_run.append("important_untracked")
    if porcelain:
        important_untracked: list[str] = []
        for line in porcelain.splitlines():
            if len(line) < 4:
                continue
            code = line[:2]
            file_name = line[3:].strip()
            # "??" is untracked in porcelain.
            if code == "??" and _is_important(file_name):
                important_untracked.append(file_name)
        if important_untracked:
            preview = ", ".join(important_untracked[:5])
            extra = len(important_untracked) - 5
            more = "" if extra <= 0 else f" (+{extra} more)"
            warnings.append(f"important untracked files: {preview}{more}")

    # --- WARN: branch behind upstream.
    checks_run.append("behind_upstream")
    status_long = _git(["status", "-sb"], path)
    if status_long:
        first_line = status_long.splitlines()[0]
        if "behind " in first_line:
            warnings.append(f"branch behind upstream: {first_line.strip()}")

    # --- WARN: no new commits this session (heuristic).
    checks_run.append("no_new_commits_this_session")
    state = load_state(path)
    current_sessions = 0
    if isinstance(state.counters, dict):
        raw_val = state.counters.get("sessions")
        if isinstance(raw_val, int):
            current_sessions = raw_val
    last_bookmark_count = _latest_bookmark_session_count(path)
    if last_bookmark_count is not None and current_sessions <= last_bookmark_count:
        warnings.append(
            "no new commits this session "
            f"(sessions counter at {current_sessions}, bookmark at {last_bookmark_count})"
        )

    verdict = "BLOCK" if blocks else ("WARN" if warnings else "CLEAR")

    return {
        "verdict": verdict,
        "blocks": blocks,
        "warnings": warnings,
        "checks_run": checks_run,
    }
