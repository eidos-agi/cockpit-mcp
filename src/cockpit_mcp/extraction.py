"""Candidate extraction from Claude Code transcripts.

Phase A: extract explicit "TODO / track this / let's later / we should X" items
the user asked to track. The transcript is the JSONL file Claude Code writes
under ``~/.claude/projects/<project-hash>/<session-id>.jsonl``.

Calls ``claude -p`` via subprocess (fixed-cost tool — do not import the
``anthropic`` SDK). The LLM is used strictly to parse explicit user asks;
nothing is invented. If the CLI is missing, subprocess times out, or the
response cannot be parsed, we return an empty list (fail safe; the pilot can
still land by hand).
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

MAX_CANDIDATES = 20
CLAUDE_TIMEOUT_SECONDS = 60

PROMPT_TEMPLATE = """Below is a transcript from a Claude Code session (user turns only).
Return ONLY a JSON array of explicit follow-up items the user asked to track.
Rules:
  - Each item must be something the USER explicitly said to do later or track.
  - Do NOT invent tasks from inference. Quote the user's phrasing where possible.
  - If nothing is trackable, return [].
  - Each item: {{title, description, confidence (0.0-1.0), transcript_quote}}
JSON only, no prose.

Transcript:
{text}
"""


class ExtractionError(RuntimeError):
    """Raised when extraction cannot proceed (e.g. ``claude`` CLI missing)."""


class IkeCandidate(BaseModel):
    """An extracted follow-up candidate the pilot may confirm into an ike task."""

    title: str
    description: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    transcript_quote: str = ""


def _read_user_messages(transcript_path: Path) -> str:
    """Concatenate user message text from a Claude Code JSONL transcript.

    Each line is a JSON object. We keep only lines whose ``type`` is ``user``
    and whose message has text content. Tool results and system messages are
    noise for candidate extraction.
    """
    chunks: list[str] = []
    with transcript_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue

            if obj.get("type") != "user":
                continue

            message = obj.get("message")
            if not isinstance(message, dict):
                continue

            content = message.get("content")
            text = _content_to_text(content)
            if text:
                chunks.append(text)

    return "\n\n".join(chunks)


def _content_to_text(content: object) -> str:
    """Normalize Claude Code ``message.content`` into plain text.

    The ``content`` field can be a string, a list of blocks (each block has a
    ``type``; ``text`` blocks carry ``text``), or nested structures. We skip
    tool-result blocks — those are noise.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                text = block.get("text", "")
                if isinstance(text, str) and text:
                    parts.append(text)
            # tool_use / tool_result blocks are noise for user intent
        return "\n".join(parts)
    return ""


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def _strip_fences(raw: str) -> str:
    """Pull the first fenced block out of ``raw``; return ``raw`` unchanged
    if there is no fenced block.
    """
    match = _FENCE_RE.search(raw)
    if match:
        return match.group(1).strip()
    return raw.strip()


def _parse_candidates_json(raw: str) -> list[dict]:
    """Tolerantly parse the LLM response into a list of dicts.

    Handles:
      - Plain JSON array
      - JSON array wrapped in ``` or ```json fences
      - Prose preamble before the JSON (we locate the first ``[`` and last ``]``)

    Returns an empty list on any parse failure.
    """
    if not raw:
        return []

    stripped = _strip_fences(raw)

    # Try direct parse first.
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        # Locate the outermost array brackets as a fallback.
        start = stripped.find("[")
        end = stripped.rfind("]")
        if start == -1 or end == -1 or end <= start:
            return []
        try:
            data = json.loads(stripped[start : end + 1])
        except json.JSONDecodeError:
            return []

    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _call_claude(prompt: str) -> str:
    """Invoke ``claude -p`` and return stdout.

    Raises ``ExtractionError`` if the CLI is missing. Returns the empty string
    on timeout or non-zero exit — callers treat that as "no candidates".
    """
    try:
        result = subprocess.run(
            ["claude", "-p", prompt],
            capture_output=True,
            text=True,
            timeout=CLAUDE_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        raise ExtractionError(
            "`claude` CLI not found on PATH. Install Claude Code "
            "(https://docs.claude.com/claude-code) or set PATH to include it."
        ) from exc
    except subprocess.TimeoutExpired:
        logger.warning(
            "claude -p timed out after %s seconds; returning no candidates",
            CLAUDE_TIMEOUT_SECONDS,
        )
        return ""

    if result.returncode != 0:
        logger.warning(
            "claude -p exited %s: %s", result.returncode, (result.stderr or "").strip()
        )
        return ""

    return result.stdout or ""


def extract_ike_candidates(transcript_path: Path) -> list[IkeCandidate]:
    """Extract explicit follow-up candidates from a Claude Code transcript.

    Pure-ish: reads the transcript, calls the ``claude`` CLI, and returns
    validated candidates. Never raises on empty/malformed transcripts; only
    ``ExtractionError`` when the CLI itself is missing.

    The result is capped at ``MAX_CANDIDATES`` items — defense against a model
    that ignores the prompt cap.
    """
    transcript_path = Path(transcript_path)
    if not transcript_path.exists():
        logger.warning("transcript not found: %s", transcript_path)
        return []

    text = _read_user_messages(transcript_path)
    if not text.strip():
        return []

    prompt = PROMPT_TEMPLATE.format(text=text)
    raw = _call_claude(prompt)
    if not raw.strip():
        return []

    items = _parse_candidates_json(raw)

    candidates: list[IkeCandidate] = []
    for item in items[:MAX_CANDIDATES]:
        try:
            candidates.append(IkeCandidate.model_validate(item))
        except Exception as exc:  # pydantic ValidationError
            logger.debug("skipping malformed candidate %r: %s", item, exc)
            continue

    return candidates
