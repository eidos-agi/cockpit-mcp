"""Shared pytest fixtures for cockpit-mcp tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.fixture
def minimal_state_dict() -> dict:
    """A minimal, valid cockpit state.json payload."""
    return {
        "schema_version": "1.0",
        "cockpit": {"name": "test-cockpit"},
        "watermarks": {},
        "counters": {"landings": 0},
        "sessions": [],
    }


@pytest.fixture
def cockpit_project(tmp_path: Path, minimal_state_dict: dict) -> Path:
    """Build a temp cockpit project with a ``.cockpit/state.json`` file."""
    cockpit_dir = tmp_path / ".cockpit"
    cockpit_dir.mkdir()
    (cockpit_dir / "state.json").write_text(
        json.dumps(minimal_state_dict, indent=2), encoding="utf-8"
    )
    return tmp_path
