# Facetide architecture (one-page map)

A short map for someone about to change the code: how the `facetide` modules depend on each other, the
MCP and HTTP contracts, and the mistakes already made once. Evidence and review invariants are in
[docs/architecture.md](docs/architecture.md); the agent workflow is
[docs/agent-handoff-v1.md](docs/agent-handoff-v1.md).

Checked against `main` on 2026-12-05.

## 1. Core module dependencies

One package, `src/facetide/`, one SQLite file shared by the MCP server and the web workbench.
Arrows mean "imports".

```mermaid
flowchart TB
  MAIN["__main__.py"] --> SRV["server.py<br/>MCP stdio: 3 tools by default"]
  SRV --> CORE
  WEB["web.py<br/>local workbench + /api/summary/v1"] --> CORE
  CORE["core.py<br/>LifeStore: goals, drafts,<br/>confirmed reviews (SQLite)"] --> HO["handoff.py<br/>7+2 draft validation"] & SRC["sources.py<br/>EvidenceSource protocol, JSONL"] & AD["adapters.py<br/>MR-Mem AML, Nutrition (read-only)"] & CMP["compiler.py<br/>legacy compilation"] & STATE["state.py<br/>legacy state synthesis"]
  HO --> CON["contract.py<br/>handoff JSON Schema"]
  AD --> SRC
  STATE --> CMP
```

| Module | Owns |
|---|---|
| [`core.py`](src/facetide/core.py) | The store and every write: goals, staged drafts, confirmed reviews, corrections |
| [`handoff.py`](src/facetide/handoff.py), [`contract.py`](src/facetide/contract.py) | The 7+2 draft shape (seven sourced domain observations, two unscored axes) and its JSON Schema |
| [`sources.py`](src/facetide/sources.py), [`adapters.py`](src/facetide/adapters.py) | Read-only evidence: JSONL bridge, MR-Mem AML adapter, Nutrition-Tracker 7/30-day report adapter |
| [`server.py`](src/facetide/server.py) | MCP tool profiles (`compact` default, `legacy` opt-in) |
| [`web.py`](src/facetide/web.py) | Four-view workbench and the read-only summary API |
| [`compiler.py`](src/facetide/compiler.py), [`state.py`](src/facetide/state.py) | Legacy semantic compilation and state synthesis, kept for compatibility, not the recommended path |

## 2. Interface contracts

**MCP (default `FACETIDE_TOOL_PROFILE=compact`)**: exactly three tools.

| Tool | Contract |
|---|---|
| `facetide_context(period_start, period_end, history_limit=0)` | Goals, earlier confirmed reviews, latest staged draft, the period's confirmed review with its frozen draft; schema only on demand |
| `facetide_draft(period_start, period_end, evidence, domains, axes)` | Stage exactly 7 + 2 sourced observations; the host LLM does the interpretation |
| `facetide_confirm(draft_id, expected_hash, domain_scores, user_confirmed)` | Freeze the user's own 0–10 ratings against that exact draft (`expected_hash`); the review and its draft link commit together |

`FACETIDE_ENABLE_GOAL_TOOL=1` adds one goal-edit tool; `FACETIDE_TOOL_PROFILE=legacy` adds the original
fifteen tools for migration.

**Summary API for WorkBench**: `GET /api/summary/v1` with `FACETIDE_SUMMARY_TOKEN`. Read-only; never
returns drafts, notes, evidence refs, conversation, nutrition or clinical data
([docs/summary-v1.md](docs/summary-v1.md)). Agent-WorkBench's Life view reads it.

**Evidence**: `source_type + source_ref` identifies an observation; a later record with the same pair
supersedes it. Only reference metadata, never the body, is frozen into a confirmed review.

## 3. Pitfalls already hit

| What went wrong | Fix | Guard now |
|---|---|---|
| After a newer draft was staged, the interpretation behind an already confirmed review could no longer be retrieved; a failed link write could leave an orphaned confirmed review. | [#7](https://github.com/Jasonatafricanow/facetide-mcp/pull/7): history returns the frozen approved draft; review and link commit in one transaction. | [`tests/test_agent_handoff.py`](tests/test_agent_handoff.py), [`tests/test_core.py`](tests/test_core.py) |
| Concurrent goal updates could change domain links before the conflict was noticed; the browser kept a confirmation valid after the dates changed. | [#7](https://github.com/Jasonatafricanow/facetide-mcp/pull/7) | [`tests/test_goal_concurrency.py`](tests/test_goal_concurrency.py), [`tests/test_workbench.cjs`](tests/test_workbench.cjs) |
| Missing records and stale versions came back as generic errors. | [#9](https://github.com/Jasonatafricanow/facetide-mcp/pull/9): typed 404 / 409. | [`tests/test_web.py`](tests/test_web.py) |
| Fifteen MCP tools made the agent's tool choice noisy. | [#6](https://github.com/Jasonatafricanow/facetide-mcp/pull/6): three by default. Not yet measured: whether live agent accuracy actually improved. | [`tests/test_mcp_protocol.py`](tests/test_mcp_protocol.py) |

## 4. Rules a change must keep

- The model drafts; only the user scores, and only after confirming the exact draft.
- No automatic happiness score, no write-back to MR-Mem, no copy of raw conversations or health records.
- Confirmed reviews are immutable; a correction is a new record linked by `revision_of`.
- Missing evidence is not deterioration, and incomplete timelines are not filled with guessed times.
- Single-user, local process; the stdio server must not be exposed as a network endpoint.
