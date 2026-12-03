# Meridian Desk (`desk`)

Customer-operations AI assistant for **Meridian Supply Co.**, structured cleanly across 15 progressive engineering challenges—from a single raw-SDK CLI call (`ch01`) to a hardened, multi-tenant production service (`ch15`).

---

## Repository Map

```text
meridian-desk/
├── README.md                    # Project guide, challenge index, CLI reference
├── FLOWCHART.md                 # End-to-end visual flowcharts & file-to-file maps
├── ARCHITECTURE.md              # System evolution, schemas, RAG/agent diagrams, OWASP threat model
├── NOTES.md                     # Engineering metrics & "Break It" experiment notebook (Ch01–Ch15)
├── RUNBOOK.md                   # Production deployment, canary rollback & incident playbooks (Ch15)
├── AGENTS.md                    # Operational rules & safety guards (Ch10+)
├── mcp_servers.json             # MCP server registry (`meridian-ops` + `filesystem`, Ch08+)
├── pyproject.toml               # Package metadata & `desk` CLI entrypoint
├── requirements.txt             # Python dependencies
├── .env.example                 # Provider & local path environment variables
│
├── seed/                        # Deterministic synthetic dataset generator
│   ├── generate_seed.py         # Generates catalog.csv, orders.db, policies/, emails/
│   └── anomaly_key.json         # Ground-truth key of the 10 planted pricing mismatches
│
├── data/                        # Generated operational & evaluation datasets
│   ├── catalog.csv              # 200 industrial supply products (anchor: MS-VLV-0200)
│   ├── orders.db                # SQLite: 500 orders (anchor: MS-10422 + 10 price mismatches)
│   ├── policies/                # 12 Markdown policy docs (tables + 2024 vs 2026 returns)
│   ├── emails/                  # 30 customer emails (multi-intent, plain-English items)
│   └── evals/                   # Golden datasets, judge calibration, red-team attacks
│
├── desk/                        # Core Python application package
│   ├── cli.py                   # Unified CLI (`ask`, `chat`, `extract`, `ingest`, `run`, `eval`, `serve`, ...)
│   ├── config.py                # Env-driven `DeskConfig`
│   ├── llm.py                   # Raw OpenAI SDK wrapper w/ exponential backoff & streaming
│   ├── schemas.py               # Pydantic models (`OrderRequest`, `ToolResult`, `SubagentReport`)
│   ├── chat.py                  # Ch02: Streaming REPL, `/reset`, `/save`, `/load`, sliding window
│   ├── extract.py               # Ch03: Structured JSON Schema extraction + repair loop + scorer
│   ├── rag/                     # Ch04–05: Naive FAISS RAG -> Hybrid BM25+Dense RRF + Reranker
│   ├── tools/                   # Ch06–07: Business tools, safe AST math evaluator, outbox writer
│   ├── agent/                   # Ch07–08: Raw `while` ReAct loop (pure MCP client)
│   ├── mcp_server/              # Ch08: `meridian-ops` & `filesystem` MCP servers (stdio + Streamable HTTP)
│   ├── memory/                  # Ch09: Budget meter, output offloading, compaction, `tool_search`, customer store
│   ├── harness/                 # Ch10: Permissions engine, hooks, isolated sandbox, skills loader, JSONL resume
│   ├── workflows/               # Ch11: LangGraph Refund StateGraph, SQLite checkpointer, HITL, idempotency
│   ├── agents/                  # Ch12: Orchestrator, Pricing/Policy/Summariser/Verifier, Blackboard, A2A
│   ├── evals/                   # Ch13: OTel GenAI spans, code/judge/trajectory graders, CI gate runner
│   ├── security/                # Ch14: XML delimiters, classifiers, PII redaction, privilege separation, red-team
│   └── api/                     # Ch15: Stateless HTTP/SSE API, AI Gateway failover, multi-tenancy, job workers
│
├── skills/                      # Ch10: Modular `SKILL.md` folders + bundled scripts
├── deploy/                      # Ch15: Dockerfile, docker-compose.yml, LiteLLM router config
├── .github/workflows/           # Ch15: CI test & eval gate workflow (`ci.yml`)
└── tests/                       # Progressive unit, integration, eval, security & load tests (`test_phase0_*`..`test_ch15_*`)
```

---

## Challenge Index & Git Tags

| Tag | Challenge | Primary Code | Test Suite |
|---|---|---|---|
| `phase0` | Seed Data & Repo Blueprint | [seed/generate_seed.py](seed/generate_seed.py) | [tests/test_phase0_seed.py](tests/test_phase0_seed.py) |
| `ch01` | One Call | [desk/llm.py](desk/llm.py), [desk/cli.py](desk/cli.py) | [tests/test_ch01_one_call.py](tests/test_ch01_one_call.py) |
| `ch02` | Conversation | [desk/chat.py](desk/chat.py) | [tests/test_ch02_chat.py](tests/test_ch02_chat.py) |
| `ch03` | Structured Outputs | [desk/schemas.py](desk/schemas.py), [desk/extract.py](desk/extract.py) | [tests/test_ch03_structured.py](tests/test_ch03_structured.py) |
| `ch04` | Naive RAG | [desk/rag/naive.py](desk/rag/naive.py) | [tests/test_ch04_naive_rag.py](tests/test_ch04_naive_rag.py) |
| `ch05` | Advanced RAG, Measured | [desk/rag/hybrid.py](desk/rag/hybrid.py), [desk/rag/eval.py](desk/rag/eval.py) | [tests/test_ch05_advanced_rag.py](tests/test_ch05_advanced_rag.py) |
| `ch06` | Tool Calling | [desk/tools/business.py](desk/tools/business.py), [dispatcher.py](desk/tools/dispatcher.py) | [tests/test_ch06_tools.py](tests/test_ch06_tools.py) |
| `ch07` | Agent Loop from Scratch | [desk/agent/loop.py](desk/agent/loop.py), [outbox.py](desk/tools/outbox.py) | [tests/test_ch07_agent_loop.py](tests/test_ch07_agent_loop.py) |
| `ch08` | Model Context Protocol (MCP) | [desk/mcp_server/](desk/mcp_server/server.py) | [tests/test_ch08_mcp.py](tests/test_ch08_mcp.py) |
| `ch09` | Context Engineering & Memory | [desk/memory/](desk/memory/compaction.py) | [tests/test_ch09_memory.py](tests/test_ch09_memory.py) |
| `ch10` | Build the Harness | [desk/harness/](desk/harness/runner.py), [AGENTS.md](AGENTS.md) | [tests/test_ch10_harness.py](tests/test_ch10_harness.py) |
| `ch11` | Durable Workflows + HITL | [desk/workflows/](desk/workflows/refund_graph.py) | [tests/test_ch11_workflows.py](tests/test_ch11_workflows.py) |
| `ch12` | Multi-Agent Systems + A2A | [desk/agents/](desk/agents/orchestrator.py) | [tests/test_ch12_multiagent.py](tests/test_ch12_multiagent.py) |
| `ch13` | Evals & Observability | [desk/evals/](desk/evals/runner.py) | [tests/test_ch13_evals.py](tests/test_ch13_evals.py) |
| `ch14` | Security & Guardrails | [desk/security/](desk/security/policy_checks.py) | [tests/test_ch14_security.py](tests/test_ch14_security.py) |
| `ch15` | Production Capstone | [desk/api/](desk/api/app.py), [RUNBOOK.md](RUNBOOK.md) | [tests/test_ch15_production.py](tests/test_ch15_production.py) |

---

## Quick Setup & CLI Reference

### Local Nomic embeddings (OpenAI chat remains separate)

Install the local embedding extra; Ollama and an embedding API key are not required:

```powershell
python -m pip install -e ".[local-embeddings]"
```

Set these values in `.env`, keeping your existing OpenAI chat settings:

```dotenv
DESK_EMBED_PROVIDER=nomic
DESK_EMBED_MODEL=nomic-ai/nomic-embed-text-v1.5
DESK_EMBED_DEVICE=cpu
DESK_MOCK_LLM=0
```

The model downloads from Hugging Face on first use and is reused in memory.
Document and query embeddings automatically receive Nomic's `search_document:`
and `search_query:` prefixes. Mock mode continues to use deterministic test
vectors without downloading the model. To return to OpenAI embeddings, set
`DESK_EMBED_PROVIDER=openai` and `DESK_EMBED_MODEL=text-embedding-3-small`.

Rebuild both indexes whenever changing embedding providers or models:

```powershell
python -m desk.cli ingest --mode naive
python -m desk.cli ingest --mode hybrid
python -m desk.cli ask --rag hybrid "What is the opened-item return window?"
python -m desk.cli rag-eval
```

Indexes record the embedding provider, model and dimensions. Incompatible
indexes return a rebuild instruction instead of mixing vector spaces.

```powershell
# 1. Install dependencies & configure environment
pip install -r requirements.txt
Copy-Item .env.example .env
# Add OPENAI_API_KEY in .env (or set DESK_MOCK_LLM=1 for deterministic offline runs)

# 2. Regenerate deterministic seed dataset (already populated in data/)
python seed/generate_seed.py

# 3. Run full test suite (51 tests)
python -m unittest discover -s tests -v

# 4. Run CI evaluation & red-team gate
python -m desk.cli eval --redteam --trials 3 --min-pass-rate 0.90
```

### Key CLI Commands (`python -m desk.cli ...`)

- `ask "<query>" [--rag none|naive|hybrid]` — Single-turn query with usage/cost footer or RAG citations
- `chat` — Interactive streaming REPL (`/reset`, `/save <name>`, `/load <name>`)
- `extract` — Batch extract `data/emails/*.txt` into `OrderRequest` JSONL + field accuracy
- `ingest [--mode naive|hybrid]` — Idempotent FAISS/BM25 ingestion over `data/policies/`
- `rag-eval` — Run 40-question RAG ablation table (Recall@5, MRR, faithfulness)
- `tools-ask "<query>"` — Single-round parallel tool calling
- `run "<goal>"` — Autonomous ReAct loop backed by MCP (`mcp_servers.json`)
- `mcp-serve [--transport stdio|http]` — Start `meridian-ops` MCP server
- `resume <session_id>` — Inspect/resume durable `sessions/<id>.jsonl` state
- `refund start|approve|timeline ...` — Durable LangGraph HITL refund workflow
- `audit` — Parallel multi-agent audit across all 500 orders
- `eval [--redteam] [--min-pass-rate 0.90]` — Eval CI gate + OTel GenAI tracing
- `serve` — Start multi-tenant production HTTP/SSE API server
