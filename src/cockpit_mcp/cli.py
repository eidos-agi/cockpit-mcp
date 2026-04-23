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
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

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


_SCOPE_HELP = "'project' (default) or 'user'"
_PROJECT_PATH_HELP = "Project directory (project scope only; defaults to CWD)"

# Module-level Option singletons. typer.Option is required at default-expression
# position, but ruff's B008 flags the inline call form; hoisting to a constant
# satisfies the lint while keeping typer happy.
_SCOPE_OPT = typer.Option("project", "--scope", help=_SCOPE_HELP)
_PROJECT_PATH_OPT = typer.Option(None, "--project-path", help=_PROJECT_PATH_HELP)


@app.command("install")
def install_cmd(
    scope: str = _SCOPE_OPT,
    project_path: Path = _PROJECT_PATH_OPT,
) -> None:
    """Wire cockpit-mcp into the pilot's environment.

    Registers the MCP server entry and the Stop hook. Idempotent: rerunning is
    a no-op on already-present entries. Use ``uninstall`` to remove.
    """
    from cockpit_mcp.install import install as do_install

    if scope not in ("project", "user"):
        typer.echo(f"error: scope must be 'project' or 'user', got {scope!r}", err=True)
        raise typer.Exit(code=2)

    proj = project_path if project_path is not None else Path.cwd()

    try:
        result = do_install(scope=scope, project_path=proj)  # type: ignore[arg-type]
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    console = Console()
    table = Table(show_header=False, box=None, pad_edge=False)
    table.add_column(style="dim")
    table.add_column()
    table.add_row("scope", result["scope"])
    mcp_suffix = "  (new)" if result["mcp_changed"] else "  (already registered)"
    hook_suffix = "  (new)" if result["hook_changed"] else "  (already registered)"
    table.add_row("MCP server", f"{result['mcp_registered_at']}{mcp_suffix}")
    table.add_row("Stop hook", f"{result['hook_registered_at']}{hook_suffix}")
    table.add_row("sentinel dir", result["sentinel_dir"])
    for warning in result.get("warnings", []):
        table.add_row("warning", warning)
    console.print(Panel(table, title="cockpit-mcp installed", border_style="green"))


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
def uninstall_cmd(
    scope: str = _SCOPE_OPT,
    project_path: Path = _PROJECT_PATH_OPT,
) -> None:
    """Remove the cockpit-mcp hook registration and MCP server entries.

    Does not touch sessions, bookmarks, or state.json — only the
    registrations. Missing entries are reported, not errors.
    """
    from cockpit_mcp.install import uninstall as do_uninstall

    if scope not in ("project", "user"):
        typer.echo(f"error: scope must be 'project' or 'user', got {scope!r}", err=True)
        raise typer.Exit(code=2)

    proj = project_path if project_path is not None else Path.cwd()

    try:
        result = do_uninstall(scope=scope, project_path=proj)  # type: ignore[arg-type]
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    console = Console()
    table = Table(show_header=False, box=None, pad_edge=False)
    table.add_column(style="dim")
    table.add_column()
    table.add_row("scope", result["scope"])
    if result["removed"]:
        for item in result["removed"]:
            table.add_row("removed", item)
    else:
        table.add_row("removed", "(nothing)")
    for item in result["not_found"]:
        table.add_row("not found", item)
    console.print(Panel(table, title="cockpit-mcp uninstalled", border_style="yellow"))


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
