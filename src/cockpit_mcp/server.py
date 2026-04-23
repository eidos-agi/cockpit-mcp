"""cockpit-mcp MCP server — Phase A.

Exposes six tools over MCP stdio using FastMCP:
    takeoff, land, finalize_land, touch_and_go, can_i_close, status

``land`` is split into two phases (``land`` + ``finalize_land``) so the
``/land`` skill can surface extracted candidates to the pilot for
confirmation before they become durable artifacts. Everything else is a
single-call tool. See ``docs/SPEC.md`` for the full contract.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from cockpit_mcp.tools import can_i_close as can_i_close_impl
from cockpit_mcp.tools import land as land_impl
from cockpit_mcp.tools import status as status_impl
from cockpit_mcp.tools import takeoff as takeoff_impl
from cockpit_mcp.tools import touch_and_go as touch_and_go_impl

mcp = FastMCP("cockpit-mcp")


@mcp.tool()
def takeoff(project_path: str) -> dict:
    """Session boot — read bookmark, drift check, return a brief.

    Reads the latest bookmark under ``~/.claude/bookmarks/``, the current
    ``.cockpit/state.json`` (or legacy ``state.json``), git status, and
    returns a rich dict with a 3–5 line ``brief`` field suitable for the
    ``/takeoff`` skill to print, plus lifecycle state, drift detection,
    and last-session artifact links.
    """
    return takeoff_impl.takeoff(project_path)


@mcp.tool()
def land(project_path: str, session_id: str, pilot_notes: str = "") -> dict:
    """Phase 1 of land — archive transcript, extract ike candidates, return them.

    Copies the Claude Code session transcript into
    ``.cockpit/sessions/<date>-<slug>/transcript.jsonl``, runs a Phase A
    extraction pass (explicit "TODO / track / later" mentions only) via
    ``claude -p``, and returns up to 20 candidates with confidence scores
    plus a transaction-file path.

    The ``/land`` skill shows the candidates to the pilot for confirmation,
    creates the confirmed ones as ike tasks (via the ike MCP), then calls
    :func:`finalize_land` with the resulting task ids to commit the rest
    of the session record.
    """
    return land_impl.land(project_path, session_id, pilot_notes)


@mcp.tool()
def finalize_land(
    transaction_file: str,
    confirmed_indices: list[int],
    created_ike_task_ids: list[str],
    additional_artifacts: dict | None = None,
    lifecycle_state: str = "done",
    pilot_notes: str = "",
) -> dict:
    """Phase 2 of land — record artifacts, append session entry, drop sentinel.

    The ``/land`` skill calls this after it has created the confirmed ike
    tasks. Appends a session entry to ``.cockpit/state.json`` with all
    artifact links, writes the bookmark under ``~/.claude/bookmarks/``,
    writes the Stop-hook sentinel at
    ``~/.claude/cockpit-mcp/<session_id>.landed``, and deletes the
    transaction file.
    """
    return land_impl.finalize_land(
        transaction_file,
        confirmed_indices,
        created_ike_task_ids,
        additional_artifacts,
        lifecycle_state,
        pilot_notes,
    )


@mcp.tool()
def touch_and_go(project_path: str, note: str = "") -> dict:
    """Mid-session checkpoint — write a touch-and-go bookmark without closing.

    Snapshots branch, dirty state, and last commit into a bookmark tagged
    ``lifecycle_state="paused"``. Updates ``watermarks.last_touch_and_go``
    in state. Does NOT write the Stop-hook sentinel — session remains open.
    """
    return touch_and_go_impl.touch_and_go(project_path, note)


@mcp.tool()
def can_i_close(project_path: str) -> dict:
    """Pre-flight for /land — returns verdict CLEAR | WARN | BLOCK with reasons.

    BLOCK on unpushed commits on protected branches or unresolved merge
    conflicts. WARN on dirty tree with potentially-important untracked
    files, being behind upstream, or a session with no apparent progress.
    CLEAR otherwise. Non-mutating.
    """
    return can_i_close_impl.can_i_close(project_path)


@mcp.tool()
def status(project_path: str) -> dict:
    """Instrument-panel summary — what's dirty, active, who's flying.

    Non-mutating read: cockpit metadata, git state, most recent session,
    active stepproof run if any, bookmark lifecycle, ecosystem-tool
    presence (``.hone/``, ``.nightingale/``). Returns a rich dict with an
    8–15 line ``summary`` field ready to print.
    """
    return status_impl.status(project_path)


def run() -> None:
    """Run the MCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    run()
