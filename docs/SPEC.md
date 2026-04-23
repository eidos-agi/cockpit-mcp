# cockpit-mcp — Design Spec

Status: **scaffold, not yet implemented.** This doc captures the design after one round of adversarial review (rhea_challenge debate `955d9478a4f5`, Doubter abstained, Decider ruled survives-modified).

## The gap being closed

Claude Code sessions are artifact factories. Every session produces commits, which are machine-readable. But every session also produces reasoning, course-corrections, dead-ends, and unfinished threads — all of which die when the session closes. Tomorrow's agent can read the commits; it cannot re-read the thinking.

cockpit-mcp's contract: **nothing discussed is left behind**.

## Layered architecture

| Layer | Role | Form |
|---|---|---|
| MCP (this repo) | Work: extract, aggregate, write artifacts, update state | `mcp__cockpit__*` tools |
| Skills | Ceremony: orchestrate the MCP calls with pre-flight + reporting | `/takeoff`, `/land`, `/touch-and-go`, `/can-i-close` |
| Stop hook | Enforcement: deny session close if `land` didn't run | `settings.json` hook entry |

The principle: **MCP owns logic, skill owns ceremony, hook owns discipline.** Same shape stepproof uses.

## Tools

### `mcp__cockpit__takeoff(project_path)`

Called at session start by the `/takeoff` skill (or auto-invoked by cockpit-mcp's own session-start hook, future phase).

Reads:
- Latest bookmark under `~/.claude/bookmarks/<project-slug>-*-bookmark.json`
- `.cockpit/state.json` (watermarks, counters, pilots)
- `.cockpit/sessions/<latest>/session-summary.md` if it exists (Phase D)
- `git status`, `git log origin/main..HEAD`

Returns: a brief (3–5 lines) + lifecycle state + drift report.

### `mcp__cockpit__land(project_path, pilot_notes?)`

Called at session end. The big one. Does:

1. **Extract session transcript.** Read `~/.claude/projects/<project-hash>/<session-id>.jsonl`. Copy to `.cockpit/sessions/<YYYY-MM-DD>-<slug>.jsonl` in the project.

2. **Candidate extraction (Phase A).** Pass transcript to `claude -p` with a structured-output prompt asking: "What ike tasks did the user explicitly ask to track? Return JSON: `[{title, description, confidence, transcript_span}]`." Hard upper bound on output: 20 tasks.

3. **Return candidates to the skill for pilot confirmation.** The `/land` skill shows each candidate with its confidence score; pilot checks ones to commit. Unchecked ones are dropped.

4. **Commit confirmed candidates.** For each confirmed task, call `mcp__ike__task_create` with `description` including the transcript span as citation.

5. **Write `.cockpit/sessions/<YYYY-MM-DD>-<slug>/`:**
   - `transcript.jsonl` — raw
   - `summary.md` — 300-word human-readable recap (Phase D; Phase A writes just a stub)
   - `artifacts.json` — links to every created ike task, every PR merged this session, every nightingale incident filed, every skill diff made

6. **Update `.cockpit/state.json`:**
   - `watermarks.last_land` → now
   - `counters.landings` += 1
   - `sessions` array gets a new entry linking to this session's directory

7. **Write sentinel file** `~/.claude/cockpit-mcp/<session_id>.landed` so the stop hook knows `land` ran.

8. **Write bookmark** to `~/.claude/bookmarks/<project-slug>-<date>-bookmark.json` (the existing format; cockpit-mcp takes over what the /land skill does by hand today).

### `mcp__cockpit__touch_and_go(project_path, note?)`

Mid-session checkpoint. Same as `land` steps 1–2 + 5–8 **but keeps the session open**. No pilot confirmation prompt; all extracted candidates are saved as "pending" and surfaced at actual land.

### `mcp__cockpit__can_i_close(project_path)`

Pre-flight for `/land`. Returns `CLEAR | WARN | BLOCK` with reasons:

- BLOCK: uncommitted production-critical files, unpushed commits on protected branches, open stepproof run whose current step isn't advanced
- WARN: untracked files that might want committing, ike tasks created but not assigned a milestone
- CLEAR: everything in a shippable state

### `mcp__cockpit__status(project_path)`

Instrument-panel summary. What's dirty, what's active, what pilots are in the repo, what runs are live. Non-mutating.

## Stop hook

Registered in `settings.json`:

```json
{
  "hooks": {
    "Stop": {
      "cockpit-mcp-enforce": {
        "command": "cockpit-mcp stop-check --session-id ${CLAUDE_SESSION_ID}",
        "timeout": 3
      }
    }
  }
}
```

`cockpit-mcp stop-check` does one thing: check for `~/.claude/cockpit-mcp/<session_id>.landed`. If absent, exit non-zero with message "run `/land` before closing — nothing has been encoded." Fast (<50ms), no extraction.

Pilot can bypass with `--force-close` if they really mean it. Bypass is logged.

## Composability

cockpit-mcp is a thin aggregator, not a new extractor. Providers it calls:

| Provider | What it gives us |
|---|---|
| **resume-resume** | Transcript file discovery, session search, existing session_timeline/session_xray structure |
| **ike** | `task_create`, `task_search` |
| **nightingale-forge** (Phase C) | Incident candidate extraction (reuse their study() logic) |
| **stepproof** | Active run status for `can_i_close` blocking |
| **visionlog** | ADR surfacing if session made decisions |

New artifact type? New provider. cockpit-mcp stays <500 LoC.

## Phased rollout

Per rhea: don't ship all artifact types at once. Measure fidelity per phase.

| Phase | Adds | Gate to next |
|---|---|---|
| **A** | ike task extraction (explicit only); stop hook enforcement | Accuracy >70% on 10 real sessions; pilot trust survey |
| **B** | Skill/runbook diff candidates; soft suggestion (no hard stop) | Same gate |
| **C** | Nightingale incident candidates, confidence-threshold gated | Same gate |
| **D** | Auto-generated session summary with pilot review | Same gate |

**If Phase A accuracy <70%, abandon the automation path** and return to manual ike'ing. The infrastructure exists for when extraction fidelity crosses the bar; until it does, it's scaffolding.

## Schema: `.cockpit/state.json` additions

```json
{
  "sessions": [
    {
      "id": "<session-id>",
      "started": "<ISO 8601>",
      "landed": "<ISO 8601>",
      "transcript_path": ".cockpit/sessions/2026-04-22-slack-cc/transcript.jsonl",
      "summary_path": ".cockpit/sessions/2026-04-22-slack-cc/summary.md",
      "artifacts": {
        "ike_tasks": ["TASK-0085", "TASK-0086"],
        "prs_merged": ["eidosagi.com#3", "eidosagi.com#4", "eidosagi.com#29"],
        "nightingale_incidents": ["INC-001"],
        "skill_diffs": ["eidosagi.com/.claude/skills/add-tool/skill.md"],
        "visionlog_decisions": []
      }
    }
  ]
}
```

Schema evolution risk (rhea-flagged): version the schema from day one. `schema_version: "1.0"` in every session entry.

## Multi-pilot conflicts (rhea-flagged)

The `sessions` array is append-only, so merge-conflict-free. Each entry has its own `id`. Pilots writing concurrent sessions into the same `.cockpit/state.json` just append; git merges cleanly.

## What this replaces

- The current `/land` skill's hand-written markdown ceremony in every cockpit template — replaced by `cockpit-mcp.land` invoked from a thin `/land` skill
- Ad-hoc bookmark file writing — now a defined schema managed by the MCP
- "I'll remember to ike that" — now the extraction step surfaces it for confirm

## What this does NOT do

- **Cockpit-repair** — deliberately separate tool. Diagnosis/modification/test is a different problem.
- **Auto-extraction without pilot confirmation** — never. The ceremony is show → confirm → commit. Silent writes are a lie the system tells itself.
- **Full-transcript storage without indexing** — the raw JSONL is there for forensic re-read but the primary resume path is the summary + artifact links. Never force a future agent to grep 50K tokens.

## Open questions (rhea unresolved)

1. **Extraction quality floor.** Empirical. Measure in Phase A.
2. **MCP reliability at the stop-hook layer.** The hook runs `cockpit-mcp stop-check` as a subprocess. If the MCP binary is slow to start on first invocation, hook times out → pilot perceives broken. Mitigation: hook calls a tiny Python script, not a full MCP spawn.
3. **Adversarial bypass patterns.** What happens when a pilot really needs to close without running `/land`? `--force-close` with logged bypass is the current answer; may need more thought.

## Name justification

Considered: `continuity-mcp`, `heir-mcp`, `lifecycle-mcp`.

Chose `cockpit-mcp` because:
- Aligns with existing cockpit mental model in the ecosystem
- Functions map directly to cockpit skills (takeoff/land/touch-and-go already exist)
- Continuity is the most important feature, but one of several — `cockpit-mcp` accommodates growth without rename
- Discoverable: someone browsing `~/repos-eidos-agi/` sees it and immediately knows what it's for

## License

MIT.
