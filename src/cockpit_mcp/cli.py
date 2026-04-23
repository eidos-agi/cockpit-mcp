"""cockpit-mcp CLI.

Subcommands:
- ``mcp``         — run the MCP server over stdio
- ``install``     — write settings.json hook registration + .mcp.json (stub)
- ``stop-check``  — fast sentinel check used by the Stop hook (<50ms)
- ``uninstall``   — remove settings.json/.mcp.json entries (stub)
- ``version``     — print the package version
"""

from __future__ import annotations

import sys

import typer

from cockpit_mcp import __version__
from cockpit_mcp.state import sentinel_exists

app = typer.Typer(
    name="cockpit-mcp",
    help="Session-lifecycle runtime for Eidos cockpits.",
    no_args_is_help=True,
    add_completion=False,
)


@app.command("mcp")
def mcp_cmd() -> None:
    """Run the cockpit-mcp MCP server over stdio."""
    # Import lazily so `stop-check` does not pay the MCP import cost.
    from cockpit_mcp.server import run

    run()


@app.command("install")
def install_cmd() -> None:
    """Register the cockpit-mcp hook and MCP server for the current user."""
    typer.echo("install: not yet implemented")


@app.command("stop-check")
def stop_check_cmd(
    session_id: str = typer.Option(..., "--session-id", help="Claude Code session id"),
) -> None:
    """Fast sentinel check. Exits 0 if land ran, 1 otherwise.

    Must be bare — the Stop hook invokes this and needs <50ms latency.
    No MCP imports here.
    """
    if sentinel_exists(session_id):
        raise typer.Exit(code=0)
    # stderr so the hook message reaches the pilot without polluting stdout.
    typer.echo(
        f"run `/land` before closing — nothing has been encoded for session {session_id}.",
        err=True,
    )
    raise typer.Exit(code=1)


@app.command("uninstall")
def uninstall_cmd() -> None:
    """Remove the cockpit-mcp hook registration and MCP server entries."""
    typer.echo("uninstall: not yet implemented")


@app.command("version")
def version_cmd() -> None:
    """Print the cockpit-mcp version."""
    typer.echo(__version__)


def main() -> None:
    """Entry point registered in ``pyproject.toml`` as ``cockpit-mcp``."""
    app()


if __name__ == "__main__":
    main()
    sys.exit(0)
