# Facetide — Full Reference, Adapters, Deployment & Legacy Migration

> Complete technical reference moved from [README.md](../README.md): MR-Mem v0.2 export adapter, JSONL read-only evidence bridge, WorkBench Summary API, Docker configuration, full first-review protocol, and the opt-in legacy 15-tool compatibility profile.

---

## 1. First Review Protocol (Default 3-Tool Profile)

The normative workflow is defined in [Agent Handoff v1](agent-handoff-v1.md):

1. Call `facetide_context(period_start, period_end)` to read the schema, goals, and prior confirmed review.
2. The host Agent reads its connected upstream tools (`Statebar-mcp`, `MR-Mem`, `Nutrition-Tracker-MCP`, etc.) and stages a sourced 7+2 interpretation via `facetide_draft`.
3. Present the draft and attribution to the user; **only the user** supplies optional 0–10 satisfaction ratings (half points allowed).
4. After explicit user approval, call `facetide_confirm` with the exact `draft_id` and `expected_hash`.
5. Resume with `facetide_context` for the same period: `confirmed_review.approved_draft` is the frozen interpretation; `latest_draft` may be a newer unapproved proposal. Use `history_limit=1..20` to load earlier confirmed reviews.

Confirmed review narratives hold user corrections; the linked `approved_draft` retains the original staged interpretation and host-attested provenance (not independently verified source truth). For revisions, pass the earlier `review_id` as `revision_of` for the same period — existing snapshots are never overwritten.

The `facetide_reflection_guide` MCP prompt documents the 3-tool workflow, and `facetide_context` returns the full handoff JSON Schema on demand (progressive disclosure). Note that exposing fewer tools improves discovery surface clarity, not a measured benchmark of live agent accuracy.

---

## 2. Read-Only Evidence Adapters

### Optional MR-Mem v0.2 Export Adapter

Configure `FACETIDE_MRMEM_URL`, `FACETIDE_MRMEM_USER_ID`, and bearer token `FACETIDE_MRMEM_TOKEN` (or `MR_MEM_TOKEN`; optional `FACETIDE_MRMEM_POLICY_PROFILE`, default `production_assistant`). It projects verified canonical memories via `POST /v1/export/memories` (using `mr-mem>=0.2.0`'s `MrMemClient` on Python 3.12+ when installed, or a zero-dependency stdlib HTTP client on Python 3.11+) with server-enforced multi-tenant isolation, SHA-256 provenance verification, forgotten-edge pruning, and `time_given=False -> occurred_at=null` filtering. Direct SQLite directory access (`FACETIDE_MRMEM_DIR`) has been retired. Missing life-domain classification is left unclassified, never fabricated.

### Read-Only JSONL Evidence Bridge

Set `FACETIDE_EVIDENCE_FILE` to a UTF-8 **JSONL** file containing one standardized observation per line (sample: [`examples/evidence.jsonl`](../examples/evidence.jsonl)):

```json
{
  "source_type": "mr-memory",
  "source_ref": "event-123",
  "occurred_at": "2026-10-17",
  "known_at": "2026-11-02T10:00:00+00:00",
  "domain_ids": ["health", "leisure"],
  "evidence_kind": "user_statement",
  "resolution_status": "active",
  "change": "new",
  "summary": "A brief and source-grounded description"
}
```

- `source_type + source_ref` identifies an observation; a later line supersedes its earlier version. Retracted/superseded records cannot be linked as active evidence in a new confirmed review.
- `change` (`new`, `stable`, `receding`, or omitted) is source-supplied, never guessed. Missing observations are **not** treated as deterioration.
- Only minimal reference metadata (no body/summary) is frozen into a confirmed review.
- Custom adapters implement `EvidenceSource.query(start, end, domains)` in `src/facetide/sources.py` (see [architecture.md](architecture.md)).

---

## 3. Read-Only Summary API for Agent-WorkBench

`GET /api/summary/v1` on `facetide-web` gives an outside dashboard (Agent-WorkBench's Life view) the latest and previous user-confirmed reviews, the seven domain scores (`null` when unscored), the two reflection axes, and current goals. It requires `FACETIDE_SUMMARY_TOKEN` (at least 24 chars), has no write path, and never returns drafts, notes, evidence refs, conversation, nutrition, or clinical data. Contract: [`docs/summary-v1.md`](summary-v1.md).

---

## 4. Local Install, MCP Host Config & Docker

Database defaults to `~/.local/share/facetide/facetide.sqlite3` (override via `FACETIDE_DB_PATH`).

```json
{
  "mcpServers": {
    "facetide": {
      "command": "facetide-mcp",
      "env": {
        "FACETIDE_DB_PATH": "/absolute/private/path/facetide.sqlite3",
        "FACETIDE_EVIDENCE_FILE": "/absolute/private/path/observations.jsonl"
      }
    }
  }
}
```

Container deployment (`Dockerfile`, non-root user `facetide`, default `facetide-web --no-browser --port 8765` binding `FACETIDE_HOST` / `127.0.0.1`; set `FACETIDE_HOST=0.0.0.0` + `FACETIDE_WEB_TOKEN` for mapped container ports, or override CMD `["facetide-mcp"]` for stdio):

```sh
docker build -t facetide-mcp:0.6.1 .
docker run -d --name facetide \
  -p 127.0.0.1:8766:8765 \
  -v facetide-data:/var/lib/facetide \
  -e FACETIDE_HOST="0.0.0.0" \
  -e FACETIDE_WEB_TOKEN="<web-token>" \
  -e FACETIDE_DB_PATH="/var/lib/facetide/facetide.sqlite3" \
  -e FACETIDE_MRMEM_URL="http://mr-mem:8765" \
  -e FACETIDE_MRMEM_USER_ID="default" \
  -e FACETIDE_MRMEM_TOKEN="<token>" \
  -e FACETIDE_ALLOWED_HOSTS="127.0.0.1:8766,localhost:8766" \
  -e FACETIDE_ALLOWED_ORIGINS="" \
  -e FACETIDE_SUMMARY_LISTEN="0.0.0.0:8768" \
  -e FACETIDE_SUMMARY_TOKEN="<summary-token>" \
  facetide-mcp:0.6.1
```

Key container env vars: `FACETIDE_HOST`, `FACETIDE_WEB_TOKEN`, `FACETIDE_DB_PATH`, `FACETIDE_MRMEM_URL`, `FACETIDE_MRMEM_USER_ID`, `FACETIDE_ALLOWED_HOSTS`, `FACETIDE_ALLOWED_ORIGINS`, `FACETIDE_SUMMARY_LISTEN`, `FACETIDE_SUMMARY_TOKEN`, and `FACETIDE_ENABLE_GOAL_TOOL=1` (optional chat goal-edit tool).

---

## 5. Legacy 15-Tool Profile & Migration Guide

Default profile is `FACETIDE_TOOL_PROFILE=compact` (3 tools). Setting `FACETIDE_TOOL_PROFILE=legacy` exposes the 3 current tools **plus all 15 original tools** without SQLite schema changes:

```sh
FACETIDE_TOOL_PROFILE=legacy facetide-mcp
```

### Legacy Experimental Longitudinal State Synthesis

Uses `facetide_get_state_context` and `facetide_compile_state_report` to stage whole-period domain states with source-sensitive context tokens. Without a verified prior baseline, invented improvement/decline/stability claims are rejected. State reports are append-only model proposals whose cited sources are rechecked at read time. Details: [Longitudinal State Contract](longitudinal-state.md).

### Legacy Optional Semantic Compilation

Uses `facetide_get_compilation_batch`, `facetide_compile_batch`, and `facetide_prepare_review` to build a rebuildable materialized projection with source hash validation (never mutating canonical MR-Mem or auto-scoring). Details: [Semantic Assembly](semantic-assembly.md).

### Legacy Host Source Bridge (Opt-In)

Enable with `FACETIDE_TOOL_PROFILE=legacy` and an explicit allowlist:

```sh
export FACETIDE_BRIDGE_ALLOWED_SOURCES=calendar,github
```

Forwards compact provider-referenced observations (`facetide_publish_source_bundle`); host-attested observations are not independently verified by Facetide, and revisions must be republished. Never send full transcripts, clinical records, or secrets.

### Legacy Tool Reference

| MCP tool | Operation |
| --- | --- |
| `facetide_get_snapshot` | Seven domains, latest ratings, goals, and status |
| `facetide_publish_source_bundle` | Optional host-bridged source projections from allowed providers |
| `facetide_get_compilation_batch` | Read bounded multi-source records for host Agent classification |
| `facetide_compile_batch` | Persist source-verified provisional 7+2 mappings and narrative proposals |
| `facetide_prepare_review` | Time-bounded evidence + previous snapshot + candidate changes |
| `facetide_upsert_goal` | Create/replace a user-approved goal, checking version on edits |
| `facetide_save_review` | Freeze a user-approved review with source refs |
| `facetide_get_history` | Review history and optional domain filter |

Input dates are inclusive `YYYY-MM-DD`. Omit unscored domains rather than guessing. Every write requires `user_confirmed=true` and actual user approval in the calling Agent.

---

## 6. Workbench Screenshot (Fresh Unscored State)

<p align="center"><img src="images/workbench-overview.png" alt="Facetide workbench overview on a fresh database: zero unscored domains until the user rates them" width="820"></p>
<p align="center"><sub>Fresh database state (<code>facetide-web</code>): no domain receives an automatic score until you review evidence and rate it yourself.</sub></p>
