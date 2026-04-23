# Installing cockpit-mcp

## Prerequisite

[uv](https://docs.astral.sh/uv/) (for `uvx`):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

## Project install (default)

From inside a cockpit/project directory:

```bash
uvx --from cockpit-mcp cockpit-mcp install
# or, once cockpit-mcp is on PATH:
cockpit-mcp install
```

Touches:

- `<project>/.mcp.json` — adds `mcpServers.cockpit` (stdio via `uvx`)
- `<project>/.claude/settings.local.json` — adds a `Stop` hook that invokes `cockpit-mcp stop-check`
- `~/.claude/cockpit-mcp/` — sentinel directory (created if missing)

## User install (global)

```bash
cockpit-mcp install --scope user
```

Touches:

- `~/.claude/mcp_settings.json`
- `~/.claude/settings.json`
- `~/.claude/cockpit-mcp/`

## Idempotency

Reruns are no-ops when entries already exist. Unrelated keys in the JSON files are preserved.

## Uninstall

```bash
cockpit-mcp uninstall              # project scope
cockpit-mcp uninstall --scope user # user scope
```

Removes only the `cockpit` MCP entry and the cockpit-mcp Stop hook. Sessions, bookmarks, and `state.json` are left untouched.

## Where state lives

- `~/.claude/cockpit-mcp/<session_id>.landed` — sentinels written by `land`, read by the Stop hook
- `~/.claude/bookmarks/` — session bookmarks
- `<project>/.cockpit/state.json` — per-project state and session log
