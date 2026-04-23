"""Tests for ``cockpit_mcp.extraction``.

All tests mock ``subprocess.run`` — we never actually invoke ``claude``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cockpit_mcp import extraction
from cockpit_mcp.extraction import (
    ExtractionError,
    IkeCandidate,
    _parse_candidates_json,
    _read_user_messages,
    _strip_fences,
    extract_ike_candidates,
)

# ---- helpers -----------------------------------------------------------------


def _write_transcript(path: Path, messages: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for m in messages:
            fh.write(json.dumps(m) + "\n")


def _user_msg(text: str) -> dict[str, Any]:
    return {"type": "user", "message": {"content": text}}


def _assistant_msg(text: str) -> dict[str, Any]:
    return {"type": "assistant", "message": {"content": text}}


def _fake_run_factory(stdout: str, returncode: int = 0, raises: Exception | None = None):
    def fake_run(*args, **kwargs):
        if raises is not None:
            raise raises
        return SimpleNamespace(stdout=stdout, stderr="", returncode=returncode)

    return fake_run


# ---- pure-function tests -----------------------------------------------------


def test_strip_fences_removes_json_fence() -> None:
    raw = "prose before\n```json\n[{\"title\": \"x\"}]\n```\ntrailing"
    assert _strip_fences(raw) == '[{"title": "x"}]'


def test_strip_fences_noop_without_fence() -> None:
    assert _strip_fences('[{"title": "x"}]') == '[{"title": "x"}]'


def test_parse_candidates_json_valid() -> None:
    items = _parse_candidates_json('[{"title": "do x"}, {"title": "do y"}]')
    assert len(items) == 2
    assert items[0]["title"] == "do x"


def test_parse_candidates_json_fenced() -> None:
    raw = "Here is the JSON:\n```json\n[{\"title\": \"fenced\"}]\n```"
    items = _parse_candidates_json(raw)
    assert items == [{"title": "fenced"}]


def test_parse_candidates_json_with_prose_preamble() -> None:
    raw = 'Sure, here goes: [{"title": "found"}] and that is it.'
    items = _parse_candidates_json(raw)
    assert items == [{"title": "found"}]


def test_parse_candidates_json_invalid_returns_empty() -> None:
    assert _parse_candidates_json("not json at all") == []
    assert _parse_candidates_json("") == []
    assert _parse_candidates_json("{not: valid}") == []


def test_parse_candidates_json_non_array_returns_empty() -> None:
    # Object, not array — we only accept arrays.
    assert _parse_candidates_json('{"title": "x"}') == []


def test_read_user_messages_filters_non_user(tmp_path: Path) -> None:
    transcript = tmp_path / "t.jsonl"
    _write_transcript(
        transcript,
        [
            _user_msg("first ask"),
            _assistant_msg("some reply"),
            {"type": "system", "message": {"content": "boot"}},
            _user_msg("second ask"),
        ],
    )
    text = _read_user_messages(transcript)
    assert "first ask" in text
    assert "second ask" in text
    assert "some reply" not in text
    assert "boot" not in text


def test_read_user_messages_handles_list_content(tmp_path: Path) -> None:
    transcript = tmp_path / "t.jsonl"
    _write_transcript(
        transcript,
        [
            {
                "type": "user",
                "message": {
                    "content": [
                        {"type": "text", "text": "real text"},
                        {"type": "tool_result", "content": "noise"},
                    ]
                },
            }
        ],
    )
    text = _read_user_messages(transcript)
    assert "real text" in text
    assert "noise" not in text


def test_read_user_messages_tolerates_bad_lines(tmp_path: Path) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(
        "not-json\n" + json.dumps(_user_msg("good line")) + "\n", encoding="utf-8"
    )
    text = _read_user_messages(transcript)
    assert "good line" in text


# ---- extract_ike_candidates end-to-end --------------------------------------


def test_extract_valid_json_passes_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = tmp_path / "t.jsonl"
    _write_transcript(transcript, [_user_msg("please track a thing")])

    raw = json.dumps(
        [
            {
                "title": "Track the thing",
                "description": "because the user said so",
                "confidence": 0.9,
                "transcript_quote": "please track a thing",
            }
        ]
    )
    monkeypatch.setattr(subprocess, "run", _fake_run_factory(raw))

    result = extract_ike_candidates(transcript)
    assert len(result) == 1
    assert isinstance(result[0], IkeCandidate)
    assert result[0].title == "Track the thing"
    assert result[0].confidence == pytest.approx(0.9)


def test_extract_fenced_json_parses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    transcript = tmp_path / "t.jsonl"
    _write_transcript(transcript, [_user_msg("do it later")])

    fenced = (
        "Here are the items:\n```json\n"
        + json.dumps([{"title": "fenced item", "confidence": 0.5}])
        + "\n```"
    )
    monkeypatch.setattr(subprocess, "run", _fake_run_factory(fenced))

    result = extract_ike_candidates(transcript)
    assert len(result) == 1
    assert result[0].title == "fenced item"


def test_extract_non_json_returns_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    transcript = tmp_path / "t.jsonl"
    _write_transcript(transcript, [_user_msg("hello")])

    monkeypatch.setattr(subprocess, "run", _fake_run_factory("sorry I can't produce JSON"))
    assert extract_ike_candidates(transcript) == []


def test_extract_more_than_20_trimmed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    transcript = tmp_path / "t.jsonl"
    _write_transcript(transcript, [_user_msg("ask")])

    oversized = [{"title": f"item-{i}", "confidence": 0.1} for i in range(50)]
    monkeypatch.setattr(subprocess, "run", _fake_run_factory(json.dumps(oversized)))

    result = extract_ike_candidates(transcript)
    assert len(result) == 20
    assert result[0].title == "item-0"
    assert result[-1].title == "item-19"


def test_extract_missing_transcript_returns_empty(tmp_path: Path) -> None:
    assert extract_ike_candidates(tmp_path / "nope.jsonl") == []


def test_extract_empty_transcript_skips_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("", encoding="utf-8")

    called = {"n": 0}

    def boom(*a, **k):
        called["n"] += 1
        return SimpleNamespace(stdout="[]", stderr="", returncode=0)

    monkeypatch.setattr(subprocess, "run", boom)
    assert extract_ike_candidates(transcript) == []
    assert called["n"] == 0  # no LLM call for empty transcripts


def test_extract_raises_clean_error_when_claude_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = tmp_path / "t.jsonl"
    _write_transcript(transcript, [_user_msg("needs claude")])

    monkeypatch.setattr(
        subprocess,
        "run",
        _fake_run_factory("", raises=FileNotFoundError("claude: not found")),
    )

    with pytest.raises(ExtractionError, match="claude"):
        extract_ike_candidates(transcript)


def test_extract_timeout_returns_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = tmp_path / "t.jsonl"
    _write_transcript(transcript, [_user_msg("times out")])

    monkeypatch.setattr(
        subprocess,
        "run",
        _fake_run_factory(
            "", raises=subprocess.TimeoutExpired(cmd="claude", timeout=60)
        ),
    )

    assert extract_ike_candidates(transcript) == []


def test_extract_drops_malformed_candidate_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = tmp_path / "t.jsonl"
    _write_transcript(transcript, [_user_msg("mixed")])

    raw = json.dumps(
        [
            {"title": "good"},
            {"title": "bad confidence", "confidence": 5.0},  # out of range
            "a bare string",  # not a dict
            {"title": "also good", "confidence": 0.3},
        ]
    )
    monkeypatch.setattr(subprocess, "run", _fake_run_factory(raw))

    result = extract_ike_candidates(transcript)
    assert [c.title for c in result] == ["good", "also good"]


def test_prompt_template_mentions_explicit_rules() -> None:
    # Cheap regression: the system-level rules (user-explicit, quote, JSON-only)
    # should be present in the prompt. If someone rewrites the prompt, they should
    # think about whether they broke the contract this test encodes.
    assert "USER explicitly" in extraction.PROMPT_TEMPLATE
    assert "JSON only" in extraction.PROMPT_TEMPLATE
    assert "transcript_quote" in extraction.PROMPT_TEMPLATE
