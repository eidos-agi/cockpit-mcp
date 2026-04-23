"""Tests for cockpit_mcp.install.

Uses ``tmp_path`` for project roots and a sandboxed ``claude_config_dir`` for
user-scope paths so real ``~/.claude`` is never touched.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cockpit_mcp.install import (
    MCP_SERVER_ENTRY,
    MCP_SERVER_KEY,
    STOP_HOOK_COMMAND,
    install,
    uninstall,
)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# install — project scope
# --------------------------------------------------------------------------- #


def test_install_project_writes_mcp_and_hook(tmp_path: Path) -> None:
    claude = tmp_path / "claude-home"
    result = install(scope="project", project_path=tmp_path, claude_config_dir=claude)

    mcp_path = tmp_path / ".mcp.json"
    hook_path = tmp_path / ".claude" / "settings.local.json"

    assert mcp_path.exists()
    assert hook_path.exists()
    assert (claude / "cockpit-mcp").is_dir()

    mcp_data = _read(mcp_path)
    assert mcp_data["mcpServers"][MCP_SERVER_KEY] == MCP_SERVER_ENTRY

    hook_data = _read(hook_path)
    stop_groups = hook_data["hooks"]["Stop"]
    commands = [
        h.get("command")
        for group in stop_groups
        for h in group.get("hooks", [])
    ]
    assert STOP_HOOK_COMMAND in commands

    assert result["mcp_changed"] is True
    assert result["hook_changed"] is True


def test_install_project_is_idempotent(tmp_path: Path) -> None:
    claude = tmp_path / "claude-home"
    install(scope="project", project_path=tmp_path, claude_config_dir=claude)
    mcp_first = _read(tmp_path / ".mcp.json")
    hook_first = _read(tmp_path / ".claude" / "settings.local.json")

    # Rerun — should be a no-op.
    result = install(scope="project", project_path=tmp_path, claude_config_dir=claude)

    assert result["mcp_changed"] is False
    assert result["hook_changed"] is False

    assert _read(tmp_path / ".mcp.json") == mcp_first
    assert _read(tmp_path / ".claude" / "settings.local.json") == hook_first

    # Ensure we didn't duplicate the hook entry.
    stop_groups = _read(tmp_path / ".claude" / "settings.local.json")["hooks"]["Stop"]
    commands = [
        h.get("command")
        for group in stop_groups
        for h in group.get("hooks", [])
    ]
    assert commands.count(STOP_HOOK_COMMAND) == 1


def test_install_preserves_existing_mcp_keys(tmp_path: Path) -> None:
    claude = tmp_path / "claude-home"
    mcp_path = tmp_path / ".mcp.json"
    mcp_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "other": {
                        "type": "stdio",
                        "command": "uvx",
                        "args": ["--from", "other-mcp", "other-mcp"],
                    }
                },
                "notes": "leave me alone",
            }
        ),
        encoding="utf-8",
    )

    install(scope="project", project_path=tmp_path, claude_config_dir=claude)

    data = _read(mcp_path)
    assert "other" in data["mcpServers"]
    assert MCP_SERVER_KEY in data["mcpServers"]
    assert data["mcpServers"]["other"]["command"] == "uvx"
    assert data["notes"] == "leave me alone"


def test_install_preserves_existing_stop_hooks(tmp_path: Path) -> None:
    claude = tmp_path / "claude-home"
    hook_path = tmp_path / ".claude" / "settings.local.json"
    hook_path.parent.mkdir(parents=True)
    hook_path.write_text(
        json.dumps(
            {
                "hooks": {
                    "Stop": [
                        {
                            "matcher": "",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "echo 'existing hook'",
                                    "timeout": 5,
                                }
                            ],
                        }
                    ]
                },
                "theme": "dark",
            }
        ),
        encoding="utf-8",
    )

    install(scope="project", project_path=tmp_path, claude_config_dir=claude)

    data = _read(hook_path)
    assert data["theme"] == "dark"
    commands = [
        h.get("command")
        for group in data["hooks"]["Stop"]
        for h in group.get("hooks", [])
    ]
    assert "echo 'existing hook'" in commands
    assert STOP_HOOK_COMMAND in commands


# --------------------------------------------------------------------------- #
# install — user scope
# --------------------------------------------------------------------------- #


def test_install_user_scope_writes_to_config_dir(tmp_path: Path) -> None:
    claude = tmp_path / "claude-home"
    result = install(scope="user", claude_config_dir=claude)

    mcp_path = claude / "mcp_settings.json"
    hook_path = claude / "settings.json"
    sentinel = claude / "cockpit-mcp"

    assert mcp_path.exists()
    assert hook_path.exists()
    assert sentinel.is_dir()

    mcp_data = _read(mcp_path)
    assert mcp_data["mcpServers"][MCP_SERVER_KEY] == MCP_SERVER_ENTRY

    hook_data = _read(hook_path)
    commands = [
        h.get("command")
        for group in hook_data["hooks"]["Stop"]
        for h in group.get("hooks", [])
    ]
    assert STOP_HOOK_COMMAND in commands

    assert result["scope"] == "user"


# --------------------------------------------------------------------------- #
# uninstall
# --------------------------------------------------------------------------- #


def test_uninstall_project_removes_only_cockpit(tmp_path: Path) -> None:
    claude = tmp_path / "claude-home"
    # Pre-seed with an unrelated server so we can verify it survives.
    mcp_path = tmp_path / ".mcp.json"
    mcp_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "other": {
                        "type": "stdio",
                        "command": "uvx",
                        "args": ["--from", "other-mcp", "other-mcp"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    hook_path = tmp_path / ".claude" / "settings.local.json"
    hook_path.parent.mkdir(parents=True)
    hook_path.write_text(
        json.dumps(
            {
                "hooks": {
                    "Stop": [
                        {
                            "matcher": "",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "echo 'existing hook'",
                                    "timeout": 5,
                                }
                            ],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    install(scope="project", project_path=tmp_path, claude_config_dir=claude)
    result = uninstall(scope="project", project_path=tmp_path, claude_config_dir=claude)

    assert any("mcpServers" in r for r in result["removed"])
    assert any("Stop hook" in r for r in result["removed"])

    data = _read(mcp_path)
    assert MCP_SERVER_KEY not in data["mcpServers"]
    assert "other" in data["mcpServers"]

    data = _read(hook_path)
    commands = [
        h.get("command")
        for group in data.get("hooks", {}).get("Stop", [])
        for h in group.get("hooks", [])
    ]
    assert STOP_HOOK_COMMAND not in commands
    assert "echo 'existing hook'" in commands


def test_uninstall_reports_not_found_when_clean(tmp_path: Path) -> None:
    claude = tmp_path / "claude-home"
    result = uninstall(scope="project", project_path=tmp_path, claude_config_dir=claude)
    assert result["removed"] == []
    assert len(result["not_found"]) == 2


def test_install_then_uninstall_restores_file_contents(tmp_path: Path) -> None:
    claude = tmp_path / "claude-home"
    mcp_path = tmp_path / ".mcp.json"
    hook_path = tmp_path / ".claude" / "settings.local.json"

    original_mcp = {
        "mcpServers": {
            "other": {
                "type": "stdio",
                "command": "uvx",
                "args": ["--from", "other-mcp", "other-mcp"],
            }
        }
    }
    original_hook = {
        "hooks": {
            "Stop": [
                {
                    "matcher": "",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "echo 'existing hook'",
                            "timeout": 5,
                        }
                    ],
                }
            ]
        }
    }
    mcp_path.write_text(json.dumps(original_mcp), encoding="utf-8")
    hook_path.parent.mkdir(parents=True)
    hook_path.write_text(json.dumps(original_hook), encoding="utf-8")

    install(scope="project", project_path=tmp_path, claude_config_dir=claude)
    uninstall(scope="project", project_path=tmp_path, claude_config_dir=claude)

    assert _read(mcp_path) == original_mcp
    assert _read(hook_path) == original_hook


def test_install_refuses_malformed_mcp_json(tmp_path: Path) -> None:
    claude = tmp_path / "claude-home"
    mcp_path = tmp_path / ".mcp.json"
    mcp_path.write_text("this is not { valid json", encoding="utf-8")

    with pytest.raises(ValueError, match="not valid JSON"):
        install(scope="project", project_path=tmp_path, claude_config_dir=claude)

    # File must not have been overwritten.
    assert mcp_path.read_text(encoding="utf-8") == "this is not { valid json"


def test_install_rejects_bad_scope(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="scope must be"):
        install(scope="global", project_path=tmp_path, claude_config_dir=tmp_path)  # type: ignore[arg-type]
