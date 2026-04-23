"""cockpit-mcp MCP server entry point.

Exposes five tools over MCP stdio using FastMCP. Tools are currently stubs —
other agents fill in the implementations per the phased rollout in
``docs/SPEC.md``. The surface and docstrings are frozen here so skills and
hooks can be written against a stable contract.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("cockpit-mcp")


@mcp.tool()
def takeoff(project_path: str) -> dict:
    """Session boot — read bookmark, drift check, return a brief.

    Reads the latest bookmark, ``.cockpit/state.json``, git status, and
    returns a 3-5 line brief plus lifecycle state and any drift detected.
    """
    raise NotImplementedError("takeoff: not yet implemented")


@mcp.tool()
def land(project_path: str, pilot_notes: str = "") -> dict:
    """Session close — extract candidates, pilot confirms, commit, bookmark.

    Archives the transcript, extracts ike-task candidates from the session,
    surfaces them for pilot confirmation, commits the confirmed ones, updates
    state, writes the sentinel file, and writes the bookmark.
    """
    raise NotImplementedError("land: not yet implemented")


@mcp.tool()
def touch_and_go(project_path: str, note: str = "") -> dict:
    """Mid-session checkpoint — archive + candidates without closing.

    Same extraction as ``land`` but keeps the session open. All candidates
    are saved as pending and surfaced at the actual land.
    """
    raise NotImplementedError("touch_and_go: not yet implemented")


@mcp.tool()
def can_i_close(project_path: str) -> dict:
    """Pre-flight for /land — returns CLEAR | WARN | BLOCK with reasons.

    BLOCK on uncommitted production-critical files, unpushed commits on
    protected branches, or open stepproof runs whose current step is not
    advanced. WARN on untracked files or unassigned ike tasks.
    """
    raise NotImplementedError("can_i_close: not yet implemented")


@mcp.tool()
def status(project_path: str) -> dict:
    """Instrument-panel summary — what's dirty, active, who's flying.

    Non-mutating read of current cockpit state: dirty files, active runs,
    pilots present, open sessions.
    """
    raise NotImplementedError("status: not yet implemented")


def run() -> None:
    """Run the MCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    run()
