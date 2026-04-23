# cockpit-mcp

> Session-lifecycle runtime for Eidos cockpits. Owns takeoff, land, touch-and-go, can-i-close, cockpit-status.
> Enforces the contract: **nothing discussed is left behind.**

Named for the primitives it implements — takeoff, land, touch-and-go — not for what it stores. Continuity (cross-session memory) is the most important feature, but one of several; the MCP is a cockpit runtime.

## Status

**Scaffold.** Specification captured below; no code yet. Survived adversarial review (rhea_challenge debate `955d9478a4f5`) in modified form — ship in phases, human-in-the-loop MVP, thin aggregator not a new extractor.

See `docs/SPEC.md` for the full design + the rhea modifications that shaped it.

## Why

Every session we run produces a commit and a vague recollection. The commit is a machine-readable fact. The recollection dies when the session closes. Tomorrow's agent reads the commit and has to re-derive the why — or worse, doesn't know to.

cockpit-mcp closes that leak. At land time: the transcript is archived, unfinished threads become ike tasks (with confidence scores, pilot confirms), the `.cockpit/state.json` is updated, the next session's `/takeoff` has a map to the last one.

The stop hook enforces the discipline. Session close denied until `cockpit-mcp.land` has run.

## Layered architecture

| Layer | Job |
|---|---|
| **MCP** (this repo) | Runtime primitives + continuity extraction (Phase A: ike tasks only; later phases add skill diffs, incidents, summaries) |
| **Skills** (in cockpit templates — `/takeoff`, `/land`, `/touch-and-go`, `/can-i-close`) | Ceremony playbooks; call the MCP |
| **Stop hook** (in pilot's `settings.json`) | Enforcement; denies session close if MCP `.land` wasn't called this session |

MCP does the work. Skill runs the ceremony. Hook enforces the discipline.

## Phased rollout

Per rhea modifications — extraction fidelity is Poisson, not predictable. Don't ship all artifact types at once.

- **Phase A (MVP):** ike task extraction only. Explicit "TODO / track / later" mentions from the transcript. Human confirms each before commit. **Hook enforces.**
- **Phase B (weeks 3–4):** skill/runbook diff candidates. Human confirmation required. Soft suggestion, not hard stop.
- **Phase C (month 2+):** nightingale incident candidates, gated by confidence threshold.
- **Phase D (month 3+):** auto-generated `session-summary.md`, human reviews before commit.

Each phase proves fidelity before the next is added. If Phase A accuracy is <70% on real sessions, the whole premise collapses and we return to manual ike'ing. Measure, then advance.

## Composable extraction (not a new extractor)

cockpit-mcp is a thin aggregator. It does not own transcript parsing. It composes:

- **resume-resume** — transcript indexing, session search, session_timeline
- **nightingale-forge** — incident candidate extraction (Phase C)
- **stepproof** — ceremony state (which runbook, which step, what evidence)
- **ike** — task creation (the destination for extracted unfinished threads)
- **visionlog** — ADR surfacing if a session made a decision that should be recorded

New artifact type? New provider. cockpit-mcp stays thin.

## Tools (planned)

```
mcp__cockpit__takeoff       — session boot; read bookmark, drift check, brief
mcp__cockpit__land          — session close; extract, confirm, commit, write bookmark
mcp__cockpit__touch_and_go  — mid-session checkpoint; bookmark without close
mcp__cockpit__can_i_close   — pre-land safety check; returns CLEAR/WARN/BLOCK
mcp__cockpit__status        — instrument-panel summary of current state
```

NOT included (scope split per rhea):
- `cockpit_repair` — diagnosis/modification/test; lives elsewhere. Don't let repair complexity poison land.

## Stop hook contract

- Hook body: fast sentinel check (~10ms), no extraction work
- Writes `~/.claude/cockpit-mcp/<session_id>.landed` when `land` completes
- On session Stop event: hook reads sentinel; if absent, deny close with "run `/land` first"
- Hook itself must finish <5s or pilots bypass it

## Installation (future)

```bash
uvx --from cockpit-mcp cockpit-mcp install --scope user
```

Writes `settings.json` hook registration. Writes `.mcp.json` per cockpit. `mcp__cockpit__*` tools appear in any Claude Code session launched in a cockpit directory.

## License

MIT.
