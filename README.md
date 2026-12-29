# Facetide

[LLM Guide](llms.txt)

[![PyPI](https://img.shields.io/pypi/v/facetide-mcp?style=flat-square&color=3775A9&logo=pypi&logoColor=white)](https://pypi.org/project/facetide-mcp/)
[![Official MCP Registry](https://img.shields.io/badge/MCP%20Registry-Official-0A66C2?style=flat-square)](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.Jasonatafricanow%2Ffacetide-mcp/versions/latest)
[![Glama](https://img.shields.io/badge/Glama-Claimed%20%C2%B7%20License%20A-2563EB?style=flat-square)](https://glama.ai/mcp/servers/@Jasonatafricanow/facetide-mcp)
[![M8ven Score](https://m8ven.ai/badge/mcp/jasonatafricanow/facetide-mcp)](https://m8ven.ai/mcp/jasonatafricanow/facetide-mcp?s=readme)
[![CI](https://img.shields.io/github/actions/workflow/status/Jasonatafricanow/facetide-mcp/ci.yml?branch=main&style=flat-square&label=CI)](https://github.com/Jasonatafricanow/facetide-mcp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-059669?style=flat-square)](LICENSE)

<!-- mcp-name: io.github.Jasonatafricanow/facetide-mcp -->

**Evidence-backed periodic life reflection as a local-first MCP server — your agent organizes the facts across 7 life domains + 2 narrative axes, and only you decide what counts as "enough".**

<p align="center">
  <img src="docs/images/facetide-demo.gif" alt="Facetide 4-view local workbench demo: 7-domain life wheel, periodic review, goals with enough conditions, and longitudinal score trajectory" width="880">
</p>
<p align="center"><sub>Live capture of <code>facetide-web</code> on fictional demo data: 7-domain radar wheel, reflections, "enough" goal boundaries, and immutable multi-period trajectory.</sub></p>

---

## Why Facetide

| Pain Point in Habit Trackers & AI Journals | What Facetide Does Differently |
| :--- | :--- |
| **Daily check-in fatigue & streak guilt** | **Periodic, evidence-backed reflection.** Pulls existing records from `MR-Mem`, `Statebar`, `Nutrition`, or JSONL when you actually want to zoom out — zero daily nagging. |
| **AI invents a "happiness score" for you** | **The model drafts, only the user scores.** Your host agent stages a sourced 7+2 draft; ratings (0–10, half points) are frozen only after your explicit confirmation against that exact draft hash. |
| **15 bloated MCP tools confuse agents** | **Exactly 3 MCP tools by default** (`facetide_context`, `facetide_draft`, `facetide_confirm`) with progressive JSON Schema disclosure; legacy 15-tool compatibility stays behind an opt-in flag. |
| **Goals without stopping criteria cause burnout** | **Explicit "enough" conditions & guardrails.** Every goal pairs `building / maintaining / reflecting / simplifying` status with what counts as enough and spans multiple domains. |
| **Cloud lock-in & silent history rewrites** | **100% local SQLite + immutable snapshots.** One database shared by `facetide-mcp` (stdio) and `facetide-web` (4-view browser UI); revisions append, never overwrite past judgment. |

---

## 30-Second Quickstart

```sh
uvx facetide-mcp                  # zero-install MCP server over stdio
# or: pip install facetide-mcp
facetide-web                      # local 4-view workbench at http://127.0.0.1:8765
```

Wire into **Claude Desktop**, **Cursor**, **Claude Code**, or **Gemini CLI**:

```json
{
  "mcpServers": {
    "facetide": {
      "command": "uvx",
      "args": ["facetide-mcp"]
    }
  }
}
```

<details>
<summary><strong>Docker Deployment (non-root container + optional WorkBench Summary API)</strong></summary>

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
  -e FACETIDE_SUMMARY_LISTEN="0.0.0.0:8768" \
  -e FACETIDE_SUMMARY_TOKEN="<summary-token>" \
  facetide-mcp:0.6.1
```

Full adapter, JSONL bridge, and WorkBench `/api/summary/v1` details: [docs/REFERENCE.md](docs/REFERENCE.md).

</details>

---

## The 3-Tool Agent Loop

Facetide is **not** a second LLM engine. Your host agent reads upstream MCP tools (`Statebar-mcp`, `MR-Mem`, `Nutrition-Tracker-MCP`), interprets the period against your values, and hands off one standardized **7 domains + 2 narrative axes** draft:

| Tool | Role in the Loop |
| :--- | :--- |
| `facetide_context(period_start, period_end, history_limit=0)` | Start or resume a period; returns protocol, goals, prior confirmed review, staged draft, and optional history |
| `facetide_draft(period_start, period_end, evidence, domains, axes)` | Stage 7 sourced domain observations + 2 unscored axes (`personal_growth`, `self_realization`) with explicit value-judgment attribution |
| `facetide_confirm(draft_id, expected_hash, domain_scores, user_confirmed)` | Freeze your optional 0–10 ratings and narrative against the exact approved draft hash |

Need chat-driven goal edits (`FACETIDE_ENABLE_GOAL_TOOL=1`) or the backward-compatible 15-tool migration profile (`FACETIDE_TOOL_PROFILE=legacy`)? See [docs/REFERENCE.md](docs/REFERENCE.md#5-legacy-15-tool-profile--migration-guide).

---

## Honest Boundaries & Verification

- **User owns every rating, interpretation, and goal change** — evidence never auto-updates scores.
- **No daily habit gate, gamification, automatic happiness composite, or medical/financial advice.**
- **No independent chat memory & no automatic write-back** to `MR-Mem` slow state.
- **Single-user local process** — never expose stdio or unauthenticated local ports publicly.

```sh
git clone https://github.com/Jasonatafricanow/facetide-mcp.git && cd facetide-mcp
python -m pip install -e .
python -m unittest discover -s tests -v
```

---

## Documentation

| Document | Contents |
| :--- | :--- |
| [ARCHITECTURE.md](ARCHITECTURE.md) | One-page module map, interface contracts, and known pitfalls |
| [docs/REFERENCE.md](docs/REFERENCE.md) | MR-Mem v0.2 export adapter, JSONL bridge, WorkBench `/api/summary/v1`, Docker config, and legacy 15-tool profile |
| [docs/agent-handoff-v1.md](docs/agent-handoff-v1.md) | Normative 7+2 Agent Handoff v1 schema and workflow |
| [docs/product-workbench.md](docs/product-workbench.md) | 4-view local browser workbench and MR-Mem setup |
| [docs/summary-v1.md](docs/summary-v1.md) | Read-only summary contract for Agent-WorkBench Life view |

---

## Local-First Personal Agent Stack

Facetide runs standalone or composes across a 5-server Official MCP Registry suite (full Docker Compose stack in [Agent-WorkBench](https://github.com/Jasonatafricanow/Agent-WorkBench)):

| Server | Role | Install / Registry |
| --- | --- | --- |
| **[facetide-mcp](https://github.com/Jasonatafricanow/facetide-mcp)** | Evidence-backed periodic reflection (3-tool loop + 4-view workbench) | [PyPI](https://pypi.org/project/facetide-mcp/) · [MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.Jasonatafricanow%2Ffacetide-mcp/versions/latest) |
| **[MR-Mem](https://github.com/Jasonatafricanow/MR-Mem)** | Long-term source-backed semantic memory (`TrueSpan`) | [PyPI](https://pypi.org/project/mr-mem/) · [MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.Jasonatafricanow%2Fmr-mem/versions/latest) |
| **[Statebar-mcp](https://github.com/Jasonatafricanow/Statebar-mcp)** | Short-lived current state (deterministic reconciler + sleep-aligned biological day) | [PyPI](https://pypi.org/project/statebar-mcp/) · [MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.Jasonatafricanow%2Fstatebar-mcp/versions/latest) |
| **[miband11-personal-terminal](https://github.com/Jasonatafricanow/miband11-personal-terminal)** | Cloud-free wearable terminal & governed `miband-mcp` health agent server | [GitHub](https://github.com/Jasonatafricanow/miband11-personal-terminal) · [MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.Jasonatafricanow%2Fmiband-mcp/versions/latest) |
| **[Nutrition-Tracker-MCP](https://github.com/Jasonatafricanow/Nutrition-Tracker-MCP)** | Agent-first household SQLite nutrition & health ledger | [GitHub](https://github.com/Jasonatafricanow/Nutrition-Tracker-MCP) · [MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.Jasonatafricanow%2Fnutrition-tracker-mcp/versions/latest) |

---

*If evidence-backed, user-owned reflection resonates with you, consider giving the repo a ⭐.*
