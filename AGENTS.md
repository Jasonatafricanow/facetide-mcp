# facetide-mcp Agent Instructions

Concise engineering contract for code-changing agents working in `facetide-mcp`. See `ARCHITECTURE.md` for the module map.

## Core Invariants & SSOT
- **Compact 3-tool MCP surface**: Default `FACETIDE_TOOL_PROFILE=compact` (`src/facetide/server.py`) must expose exactly 3 tools (`facetide_context`, `facetide_draft`, `facetide_confirm`).
- **No legacy expansion**: Do NOT add new legacy compilers or expand `src/facetide/compiler.py` / `src/facetide/state.py`; host LLMs draft while users score.
- **SSOT paths**: `src/facetide/contract.py` + `handoff.py` own the 7+2 draft schema; `LifeStore` (`src/facetide/core.py`) owns all SQLite writes and atomic review+draft commits. Confirmed reviews are immutable (`revision_of` for corrections) and user-scored only.

## Untrusted Boundaries
- Parse and validate once at boundaries: MCP stdio (`src/facetide/server.py`), web workbench & `/api/summary/v1` (`src/facetide/web.py`), external read-only evidence sources (`src/facetide/sources.py`, `adapters.py`), and browser state (`src/facetide/static/app.js`).
- **Non-loopback guard**: Non-loopback `facetide-web` binds MUST require `FACETIDE_WEB_TOKEN` (UTF-8 constant-time `hmac.compare_digest` compare) alongside strict `Host`/`Origin` allowlists.
- Never write back to MR-Mem, compute automatic happiness scores, or leak raw drafts/notes via `/api/summary/v1`.

## Testing Law
- Test via `LifeStore`, MCP protocol calls, HTTP server endpoints (`unittest`), and `node --test tests/test_workbench.cjs`.
- Do not mock private `_methods` on core store, handoff, or adapter internals; never weaken existing assertions.

## Static Ratchets & Net LOC
- `scripts/check_ruff_baseline.py` enforces `E, F, I, UP, B, BLE001, C901` across `src/` and `tests/`, plus `SLF001` on `src/`, against `scripts/ruff-baseline.json`.
- Never add `BLE001`, `C901`, or `SLF001` to global Ruff `ignore`; existing debt may only shrink monotonically.
- Review Net LOC on bugfixes and refactors (prefer shrinking or neutral diffs); avoid unnecessary layers.
