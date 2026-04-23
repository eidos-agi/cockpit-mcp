"""Install / uninstall helpers for cockpit-mcp.

Wires cockpit-mcp into a project (or the user's global Claude Code config):

- Registers the ``cockpit`` MCP server entry so ``mcp__cockpit__*`` tools
  appear in Claude Code sessions launched from the project (or everywhere,
  for user scope).
- Registers a Stop hook that invokes ``cockpit-mcp stop-check`` so session
  close is denied until ``/land`` runs.
- Ensures the sentinel directory ``~/.claude/cockpit-mcp/`` exists.

Everything is idempotent and reversible. Existing unrelated content in the
JSON files is preserved on both install and uninstall.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

Scope = Literal["user", "project"]

# --------------------------------------------------------------------------- #
# Constants — the registration payloads. Kept at module scope so tests and
# uninstall can reference the exact same values install() writes.
# --------------------------------------------------------------------------- #

MCP_SERVER_KEY = "cockpit"
MCP_SERVER_ENTRY: dict[str, Any] = {
    "type": "stdio",
    "command": "uvx",
    "args": ["--from", "cockpit-mcp", "cockpit-mcp", "mcp"],
}

STOP_HOOK_COMMAND = "cockpit-mcp stop-check --session-id ${CLAUDE_SESSION_ID:-unknown}"
STOP_HOOK_TIMEOUT = 3
STOP_HOOK_MATCHER = ""


# --------------------------------------------------------------------------- #
# JSON helpers
# --------------------------------------------------------------------------- #


def _read_json(path: Path) -> dict[str, Any]:
    """Load ``path`` as a JSON object.

    Returns ``{}`` if the file is missing or empty. Raises ``ValueError`` with
    a clear message if the file exists but is not parseable JSON or is not an
    object — callers should let that propagate so a pilot sees the real cause
    rather than silently clobbering their config.
    """
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{path} exists but is not valid JSON (refusing to overwrite): {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object (got {type(data).__name__})")
    return data


def _write_json(path: Path, data: dict[str, Any]) -> None:
    """Write ``data`` to ``path`` as pretty-printed JSON, creating parents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- #
# Path resolution
# --------------------------------------------------------------------------- #


def _default_claude_config_dir() -> Path:
    """The real ``~/.claude`` — overridden in tests via the ``claude_config_dir`` arg."""
    return Path.home() / ".claude"


def _mcp_config_path(scope: Scope, project_path: Path, claude_config_dir: Path) -> Path:
    """Where to write the MCP server registration for ``scope``."""
    if scope == "project":
        return project_path / ".mcp.json"
    return claude_config_dir / "mcp_settings.json"


def _settings_path(scope: Scope, project_path: Path, claude_config_dir: Path) -> Path:
    """Where to write the Stop hook registration for ``scope``."""
    if scope == "project":
        return project_path / ".claude" / "settings.local.json"
    return claude_config_dir / "settings.json"


def _sentinel_dir(claude_config_dir: Path) -> Path:
    return claude_config_dir / "cockpit-mcp"


# --------------------------------------------------------------------------- #
# MCP server registration
# --------------------------------------------------------------------------- #


def _register_mcp_server(path: Path) -> bool:
    """Add the ``cockpit`` server to ``path``'s ``mcpServers`` map.

    Returns ``True`` if the file was modified, ``False`` if the entry was
    already present and identical.
    """
    data = _read_json(path)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}

    existing = servers.get(MCP_SERVER_KEY)
    if existing == MCP_SERVER_ENTRY:
        return False

    servers[MCP_SERVER_KEY] = MCP_SERVER_ENTRY
    data["mcpServers"] = servers
    _write_json(path, data)
    return True


def _unregister_mcp_server(path: Path) -> bool:
    """Remove the ``cockpit`` server from ``path``. Returns True if modified."""
    if not path.exists():
        return False
    data = _read_json(path)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or MCP_SERVER_KEY not in servers:
        return False

    del servers[MCP_SERVER_KEY]
    # Leave the ``mcpServers`` key in place even if empty — it's the canonical
    # shape Claude Code expects and removing it could surprise tools that read
    # the file expecting a dict there.
    data["mcpServers"] = servers
    _write_json(path, data)
    return True


# --------------------------------------------------------------------------- #
# Stop hook registration
# --------------------------------------------------------------------------- #


def _hook_entry() -> dict[str, Any]:
    """The inner hook dict we insert into a matcher group's ``hooks`` list."""
    return {
        "type": "command",
        "command": STOP_HOOK_COMMAND,
        "timeout": STOP_HOOK_TIMEOUT,
    }


def _register_stop_hook(path: Path) -> bool:
    """Add the cockpit-mcp Stop hook command to ``path``.

    The settings.json schema Claude Code uses for hooks is:

    ```json
    {"hooks": {"Stop": [{"matcher": "", "hooks": [{"type": "command", ...}]}]}}
    ```

    We merge our entry in while preserving any existing Stop hook groups.
    Dedupes on the literal ``command`` string so rerunning install is a no-op.

    Returns ``True`` if the file was modified.
    """
    data = _read_json(path)
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}

    stop = hooks.get("Stop")
    # Tolerate the older/alternate shape where Stop is a dict of named hooks.
    # If we see that, leave it alone and append our own list-shaped entry
    # alongside by coercing to a list. This keeps the file valid for Claude
    # Code, which accepts the list form.
    if not isinstance(stop, list):
        stop = [] if stop is None else [stop] if isinstance(stop, dict) else []

    # Check whether our command is already registered anywhere in any group.
    for group in stop:
        if not isinstance(group, dict):
            continue
        inner = group.get("hooks")
        if not isinstance(inner, list):
            continue
        for hook in inner:
            if isinstance(hook, dict) and hook.get("command") == STOP_HOOK_COMMAND:
                return False

    # Not registered. Prefer to merge into an existing group that uses our
    # matcher (""), otherwise append a new group.
    target_group: dict[str, Any] | None = None
    for group in stop:
        if isinstance(group, dict) and group.get("matcher", "") == STOP_HOOK_MATCHER:
            target_group = group
            break

    if target_group is None:
        target_group = {"matcher": STOP_HOOK_MATCHER, "hooks": []}
        stop.append(target_group)

    inner = target_group.get("hooks")
    if not isinstance(inner, list):
        inner = []
    inner.append(_hook_entry())
    target_group["hooks"] = inner

    hooks["Stop"] = stop
    data["hooks"] = hooks
    _write_json(path, data)
    return True


def _unregister_stop_hook(path: Path) -> bool:
    """Remove any Stop hook entry matching our command. Returns True if modified."""
    if not path.exists():
        return False
    data = _read_json(path)
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return False
    stop = hooks.get("Stop")
    if not isinstance(stop, list):
        return False

    modified = False
    new_stop: list[Any] = []
    for group in stop:
        if not isinstance(group, dict):
            new_stop.append(group)
            continue
        inner = group.get("hooks")
        if not isinstance(inner, list):
            new_stop.append(group)
            continue
        filtered = [
            h
            for h in inner
            if not (isinstance(h, dict) and h.get("command") == STOP_HOOK_COMMAND)
        ]
        if len(filtered) != len(inner):
            modified = True
        # Drop groups that become empty as a result — they're pure noise.
        if filtered:
            group["hooks"] = filtered
            new_stop.append(group)
        elif inner and not filtered:
            # This group only contained our hook; drop the whole group.
            continue
        else:
            new_stop.append(group)

    if not modified:
        return False

    if new_stop:
        hooks["Stop"] = new_stop
    else:
        # Remove the empty Stop key to keep the file tidy.
        hooks.pop("Stop", None)
    data["hooks"] = hooks
    _write_json(path, data)
    return True


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #


def install(
    scope: Scope = "project",
    project_path: Path | None = None,
    claude_config_dir: Path | None = None,
) -> dict[str, Any]:
    """Wire cockpit-mcp into a project (or user globally).

    ``project`` scope (default) writes/merges ``.mcp.json`` in ``project_path``
    and adds a Stop hook entry to ``<project>/.claude/settings.local.json``.

    ``user`` scope writes/merges ``<claude_config_dir>/mcp_settings.json`` and
    adds a Stop hook entry to ``<claude_config_dir>/settings.json``.

    Everything is idempotent: rerunning ``install`` is a no-op on already-
    present entries. Preserves any existing unrelated content in the JSON
    files.

    Returns a summary dict:
        {
            "mcp_registered_at": str,
            "hook_registered_at": str,
            "sentinel_dir": str,
            "mcp_changed": bool,
            "hook_changed": bool,
            "warnings": [str, ...],
        }
    """
    if scope not in ("project", "user"):
        raise ValueError(f"scope must be 'project' or 'user', got {scope!r}")

    cfg_dir = claude_config_dir if claude_config_dir is not None else _default_claude_config_dir()
    proj = project_path if project_path is not None else Path.cwd()

    mcp_path = _mcp_config_path(scope, proj, cfg_dir)
    hook_path = _settings_path(scope, proj, cfg_dir)
    sentinel = _sentinel_dir(cfg_dir)

    warnings: list[str] = []
    if scope == "project" and not proj.exists():
        warnings.append(f"project_path {proj} does not exist; creating on write")

    mcp_changed = _register_mcp_server(mcp_path)
    hook_changed = _register_stop_hook(hook_path)
    sentinel.mkdir(parents=True, exist_ok=True)

    return {
        "scope": scope,
        "mcp_registered_at": str(mcp_path),
        "hook_registered_at": str(hook_path),
        "sentinel_dir": str(sentinel),
        "mcp_changed": mcp_changed,
        "hook_changed": hook_changed,
        "warnings": warnings,
    }


def uninstall(
    scope: Scope = "project",
    project_path: Path | None = None,
    claude_config_dir: Path | None = None,
) -> dict[str, Any]:
    """Remove cockpit-mcp entries. Inverse of :func:`install`.

    Does NOT delete sessions, bookmarks, or ``state.json`` — only the
    registrations. Leaves the sentinel directory in place (it may still hold
    landings from prior sessions that other tools care about).

    Returns:
        {
            "scope": str,
            "removed": [str, ...],    # human-readable descriptions
            "not_found": [str, ...],  # descriptions of things that weren't registered
        }
    """
    if scope not in ("project", "user"):
        raise ValueError(f"scope must be 'project' or 'user', got {scope!r}")

    cfg_dir = claude_config_dir if claude_config_dir is not None else _default_claude_config_dir()
    proj = project_path if project_path is not None else Path.cwd()

    mcp_path = _mcp_config_path(scope, proj, cfg_dir)
    hook_path = _settings_path(scope, proj, cfg_dir)

    removed: list[str] = []
    not_found: list[str] = []

    if _unregister_mcp_server(mcp_path):
        removed.append(f"mcpServers.{MCP_SERVER_KEY} in {mcp_path}")
    else:
        not_found.append(f"mcpServers.{MCP_SERVER_KEY} in {mcp_path}")

    if _unregister_stop_hook(hook_path):
        removed.append(f"Stop hook in {hook_path}")
    else:
        not_found.append(f"Stop hook in {hook_path}")

    return {
        "scope": scope,
        "removed": removed,
        "not_found": not_found,
    }
