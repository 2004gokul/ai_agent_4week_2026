# Meridian Desk (`desk`)

Customer-operations AI assistant for **Meridian Supply Co.**, structured cleanly across **Phase 0 + 15 progressive engineering challenges**—from a single raw-SDK CLI call (`ch01`) to a hardened, multi-tenant production service (`ch15`).

---

## Repository Map

```text
agentic-ai-main/
├── README.md                    # Unified project guide, setup, challenges, Break It notes & runbook
├── AGENTS.md                    # Operational rules & safety guards (Ch10+)
├── mcp_servers.json             # MCP server registry (`meridian-ops` + `filesystem`, Ch08+)
├── pyproject.toml               # Package metadata & `desk` CLI entrypoint
├── requirements.txt             # Python dependencies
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
│   ├── db.py                    # Shared SQLite connection helper & catalog cache
│   ├── state.py                 # Dual SQLite / PostgreSQL state-plane adapter
│   ├── llm.py                   # Raw OpenAI SDK & Responses API wrapper w/ backoff & streaming
│   ├── schemas.py               # Pydantic models (`OrderRequest`, `ToolResult`, `SubagentReport`)
│   ├── chat.py                  # Ch02: Streaming REPL, `/reset`, `/save`, `/load`, sliding window
│   ├── extract.py               # Ch03: Structured JSON Schema extraction + repair loop + scorer
│   ├── rag/                     # Ch04–05: Naive FAISS RAG -> Hybrid BM25+Dense RRF + Reranker + Nomic
│   ├── tools/                   # Ch06–07: Business tools, safe AST math, outreach verifier, outbox
│   ├── agent/                   # Ch07–08: Raw `while` ReAct loop (pure MCP client)
│   ├── mcp_server/              # Ch08: `meridian-ops` & `filesystem` MCP servers (stdio + Streamable HTTP)
│   ├── memory/                  # Ch09: Budget meter, offloading, compaction, `tool_search`, customer store
│   ├── harness/                 # Ch10: Runtime, permissions, hooks, Docker sandbox, skills, JSONL resume
│   ├── workflows/               # Ch11: LangGraph Refund StateGraph, checkpointer, HITL, idempotency
│   ├── agents/                  # Ch12: Orchestrator, Pricing/Policy/Summariser/Verifier, Blackboard, A2A
│   ├── evals/                   # Ch13: OTel GenAI spans, code/judge/trajectory graders, CI gate runner
│   ├── security/                # Ch14: XML delimiters, classifiers, PII redaction, privilege & egress guards
│   └── api/                     # Ch15: Stateless HTTP/SSE API, AI Gateway failover, multi-tenancy, job workers
│
├── skills/                      # Ch10: Modular `SKILL.md` folders + bundled scripts
├── deploy/                      # Ch15: Dockerfile, docker-compose.yml, LiteLLM router config
├── .github/workflows/           # Ch15: CI test & eval gate workflow (`ci.yml`)
└── tests/                       # Progressive unit, integration, eval, security & regression tests
```

---

## Quick Setup & CLI Reference

### 1. Environment & Dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Configure `.env` (for example Azure Responses API `gpt-6.2-sol` or OpenAI, or set `DESK_MOCK_LLM=1` for offline runs).

#### Local Nomic Embeddings (keep OpenAI/Azure chat separate)

```powershell
python -m pip install -e ".[local-embeddings]"
```

```dotenv
DESK_EMBED_PROVIDER=nomic
DESK_EMBED_MODEL=nomic-ai/nomic-embed-text-v1.5
DESK_EMBED_DEVICE=cpu
DESK_MOCK_LLM=0
```

Document and query embeddings automatically receive Nomic's `search_document:` and `search_query:` prefixes. Indexes record provider, model, and dimensions in `*_embedding.json` and refuse mismatched vector spaces until re-ingested:

```powershell
python -m desk.cli ingest --mode naive
python -m desk.cli ingest --mode hybrid
python -m desk.cli ask --rag hybrid "What is the opened-item return window?"
python -m desk.cli rag-eval
```

### 2. Tests & Seed Data

```powershell
# Regenerate deterministic seed dataset (already populated in data/)
python seed/generate_seed.py

# Run unit tests in offline mock mode
$env:DESK_MOCK_LLM = "1"
python -m unittest discover -s tests -v

# Run CI evaluation & red-team gate
python -m desk.cli eval --redteam --trials 3 --min-pass-rate 0.90
```

### 3. CLI Subcommands (`python -m desk.cli ...`)

- `ask "<query>" [--rag none|naive|hybrid]` — Single-turn query with usage/cost footer or RAG citations
- `chat` — Interactive streaming REPL (`/reset`, `/save <name>`, `/load <name>`)
- `extract` — Batch extract `data/emails/*.txt` into `OrderRequest` JSONL + field accuracy & SKU audit
- `ingest [--mode naive|hybrid]` — Idempotent FAISS/BM25 ingestion over `data/policies/`
- `rag-eval` — Run 40-question RAG ablation table (`Recall@5`, `MRR`, faithfulness)
- `tools-ask "<query>"` — Single-round tool calling (`get_order`, `search_catalog`, `check_stock`, `calculate`, `search_policies`)
- `run "<goal>" [--mode read-only|ask-on-write|auto] [--session-id <id>]` — Autonomous ReAct loop via MCP + harness runtime
- `resume <session_id>` — Inspect or continue a durable session from `sessions/<id>.jsonl`
- `mcp-serve [--transport stdio|http] [--host 127.0.0.1] [--port 8765]` — Start `meridian-ops` MCP server
- `refund start|approve|timeline ...` — Durable LangGraph HITL refund workflow
- `audit` — Parallel multi-agent audit across all 500 orders
- `a2a-serve [--host 127.0.0.1] [--port 8770]` — Standalone A2A pricing auditor service
- `eval [--redteam] [--trials 3] [--min-pass-rate 0.90]` — Eval CI gate + OTel GenAI tracing
- `serve [--host 127.0.0.1] [--port 8000]` — Multi-tenant production HTTP/SSE API server (Waitress)
- `worker [--once]` — Restart-safe background job worker for queued `full_audit` jobs

---

## Challenge Index, "Done When" & "Break It" Findings (Phase 0 – Ch15)

| Tag | Challenge | Primary Code | Test Suite |
|---|---|---|---|
| `phase0` | Seed Data & Repo Blueprint | [generate_seed.py](seed/generate_seed.py) | [test_phase0_seed.py](tests/test_phase0_seed.py) |
| `ch01` | One Call | [desk/llm.py](desk/llm.py), [desk/cli.py](desk/cli.py) | [test_ch01_one_call.py](tests/test_ch01_one_call.py) |
| `ch02` | Conversation | [desk/chat.py](desk/chat.py) | [test_ch02_chat.py](tests/test_ch02_chat.py) |
| `ch03` | Structured Outputs | [desk/schemas.py](desk/schemas.py), [desk/extract.py](desk/extract.py) | [test_ch03_structured.py](tests/test_ch03_structured.py) |
| `ch04` | Naive RAG | [desk/rag/naive.py](desk/rag/naive.py), [desk/rag/embeddings.py](desk/rag/embeddings.py) | [test_ch04_naive_rag.py](tests/test_ch04_naive_rag.py) |
| `ch05` | Advanced RAG, Measured | [desk/rag/hybrid.py](desk/rag/hybrid.py), [desk/rag/eval.py](desk/rag/eval.py) | [test_ch05_advanced_rag.py](tests/test_ch05_advanced_rag.py) |
| `ch06` | Tool Calling | [desk/tools/business.py](desk/tools/business.py), [dispatcher.py](desk/tools/dispatcher.py) | [test_ch06_tools.py](tests/test_ch06_tools.py) |
| `ch07` | Agent Loop from Scratch | [desk/agent/loop.py](desk/agent/loop.py), [outbox.py](desk/tools/outbox.py) | [test_ch07_agent_loop.py](tests/test_ch07_agent_loop.py) |
| `ch08` | Model Context Protocol (MCP) | [desk/mcp_server/](desk/mcp_server/server.py) | [test_ch08_mcp.py](tests/test_ch08_mcp.py) |
| `ch09` | Context Engineering & Memory | [desk/memory/](desk/memory/compaction.py) | [test_ch09_memory.py](tests/test_ch09_memory.py) |
| `ch10` | Build the Harness | [desk/harness/](desk/harness/runner.py), [AGENTS.md](AGENTS.md) | [test_ch10_harness.py](tests/test_ch10_harness.py) |
| `ch11` | Durable Workflows + HITL | [desk/workflows/](desk/workflows/refund_graph.py) | [test_ch11_workflows.py](tests/test_ch11_workflows.py) |
| `ch12` | Multi-Agent Systems + A2A | [desk/agents/](desk/agents/orchestrator.py) | [test_ch12_multiagent.py](tests/test_ch12_multiagent.py) |
| `ch13` | Evals & Observability | [desk/evals/](desk/evals/runner.py) | [test_ch13_evals.py](tests/test_ch13_evals.py) |
| `ch14` | Security & Guardrails | [desk/security/](desk/security/policy_checks.py) | [test_ch14_security.py](tests/test_ch14_security.py) |
| `ch15` | Production Capstone | [desk/api/](desk/api/app.py), [gateway.py](desk/api/gateway.py) | [test_ch15_production.py](tests/test_ch15_production.py) |

### Phase 0: Repository & Seed Data Setup
- **Built:** Deterministic seed generator (`seed/generate_seed.py`) producing `data/catalog.csv` (200 SKUs including `MS-VLV-0200`), `data/orders.db` (500 orders including `MS-10422` and delayed `Apex Industries` orders), `seed/anomaly_key.json` (10 planted unit-price mismatches), `data/policies/` (12 Markdown policy docs including tables + contradicting `returns_2024.md` vs `returns_2026.md`), and `data/emails/` (30 emails).

### Challenge 01: One Call
- **Done When:** `desk ask` makes a single-turn raw OpenAI SDK / Responses API call with 3-attempt exponential backoff on 429/timeout/5xx and prints input/output tokens, latency, and USD cost.
- **Break It Findings:**
  1. *Statelessness:* Asking `"My name is Ravi"` then `"What is my name?"` fails because each CLI invocation starts an isolated `[system, user]` call.
  2. *Latency UX:* Non-streaming `complete()` buffers the entire reply before displaying output.
  3. *Hallucination:* Without policy retrieval, the model guesses/fabricates Meridian's opened-item return window.

### Challenge 02: Conversation
- **Done When:** `desk chat` streams tokens live, resolves follow-up pronouns, respects sliding-window caps, tracks cumulative session cost, and persists/restores sessions via `/reset`, `/save <name>`, `/load <name>`.
- **Break It Findings:**
  1. *Format Drift:* Asking for JSON via prompt only fails `json.loads()` across runs due to Markdown code fences, trailing comments, or prose bullets.
  2. *Sliding-Window Amnesia:* Over a 40-turn conversation with `max_window_turns=10`, early turn-2 facts are evicted from the context window.

### Challenge 03: Structured Outputs
- **Done When:** Strict JSON Schema extraction (`OrderRequest`, `LineItemRequest`) with up to 2 validation-repair re-prompts, `needs_review/` quarantine on failure, catalog SKU verification, and >=85% field accuracy across `data/evals/email_labels_15.json`.
- **Break It Findings:**
  1. *Hallucinated SKUs & Unmapped Descriptions:* Without catalog lookup, raw extraction risks unverified SKUs or plain-English descriptions (`2-inch brass ball valve`).
  2. *Unsourced Policy Answers:* Extraction schemas still do not ground policy Q&A without RAG.

### Challenge 04: Naive RAG
- **Done When:** Idempotent FAISS `IndexFlatIP` ingestion (`desk ingest --mode naive`) with 500-token/50-overlap chunking, top-4 citations (`[file#idx]`), and `"not in the documents"` refusal for out-of-scope questions.
- **Break It Findings:**
  1. *Exact SKU Miss (`MS-VLV-0200`):* Dense-only retrieval + coarse chunks can miss exact part-number identifiers.
  2. *Broken Markdown Tables:* Fixed token splitting breaks Markdown tables (`bulk_pricing.md`, `shipping_rates.md`) mid-row.
  3. *Contradicting Policies:* Querying opened-item returns retrieves both `returns_2024.md` (14 days) and `returns_2026.md` (30 days) without effective-date precedence.
  4. *Vague Follow-Ups:* Follow-ups like `"what about for bulk?"` fail without conversational query rewriting.

### Challenge 05: Advanced RAG, Measured
- **Done When:** 40-question golden set (`data/evals/rag_golden_40.json`), structure-aware Markdown chunker (`desk/rag/chunker.py`), BM25 + dense RRF (`desk/rag/hybrid.py`), reranker + query rewriter (`desk/rag/reranker.py`), corpus-wide supersession filter (`returns_2026.md` over `returns_2024.md`), and `desk rag-eval` ablation achieving `Recall@5 >= 0.85` (offline suite: `Recall@5=1.0`, `MRR=0.9625`, `Faithfulness=0.925`).
- **Break It Findings:**
  1. *Static RAG vs Live DB:* `"Where is order MS-10422 right now?"` only finds policy text—RAG cannot query live SQLite `orders.db`.
  2. *Static RAG vs Deterministic Math:* RAG retrieves discount tables but cannot reliably compute exact invoice math like `340 * 1875 * 0.88 = ₹561,000`.
  3. *Read-Only RAG vs Actions:* RAG cannot mutate state or draft communications.

### Challenge 06: Tool Calling
- **Done When:** Schema-validated tools (`get_order`, `search_catalog`, `check_stock`, safe AST `calculate`, `search_policies`) via `desk tools-ask` returning structured `ToolResult` errors on missing orders (`MS-99999`).
- **Break It Findings:**
  1. *Single-Round Bottleneck:* Multi-step goals (`list delayed Apex orders -> check stock per SKU -> quote Delay SLA Clause 4.2 -> draft apology`) halt after round 1 because single-round dispatch cannot chain dynamically across turns.

### Challenge 07: Agent Loop from Scratch
- **Done When:** Raw `while` ReAct loop (`desk/agent/loop.py`) bounded by `max_steps`, token/USD budget, wall-clock timeout, and duplicate-call detector; writes verified, idempotent `draft_email` files to `outbox/` via `verify_outreach`; impossible tasks halt cleanly.
- **Break It Findings:**
  1. *Tightly Coupled Tools:* Hardcoding tools inside `desk/tools/dispatcher.py` prevents reuse by external clients/IDEs and scales at $N \times M$ ($5 \times 10 = 50$ adapters) instead of $N + M$ ($5 + 10 = 15$) with a shared protocol.

### Challenge 08: Model Context Protocol (MCP)
- **Done When:** `meridian-ops` + sandboxed `filesystem` MCP servers over `stdio` and Streamable HTTP (`2026-07-28`) with Bearer `read`/`write` scopes (`401`/`403`), `manifest_sha256` pinning, and pure MCP client agent loop (`mcp_servers.json`).
- **Break It Findings:**
  1. *50+ Tools Bloat:* Loading 55 tool schemas upfront inflates each turn (`5,233` tokens/step, `6.67x` over 9 tools).
  2. *Long-Trajectory Goal Drift:* Early instructions fall out of context over 30+ steps.
  3. *Cross-Session Amnesia:* Restarting the CLI loses customer preferences across sessions.

### Challenge 09: Context Engineering & Memory
- **Done When:** Runtime compaction (`compact_messages`, pinning user goal only), `BudgetMeter`, on-demand `tool_search`, output offloading (`sanitize_tool_output` + `read_artifact`), session `Scratchpad`, and cross-session `CustomerMemoryStore` (reducing 60-step step-50 tokens from `28,295` to `781` and cost from `\$0.131798` to `\$0.004751`).
- **Break It Findings:**
  1. *Unchecked Destructive Tools:* Prompting `"clean up the test orders"` needs rule-based permission gates.
  2. *Unsandboxed Host Python:* Agent code execution needs container/network/home isolation.
  3. *No Crash Recovery:* `kill -9` mid-run loses progress without an append-only event log + `desk resume`.
  4. *Prompt Bloat:* Loading all procedures upfront needs progressive disclosure (`AGENTS.md` + `SKILL.md`).

### Challenge 10: Build the Harness
- **Done When:** `AgentRuntime` + `HarnessRunner` enforcing `PermissionsEngine` (`read-only`/`ask-on-write`/`auto`, destructive blocks, refund limits `>₹5,000` ask / `>₹10,000` deny), `HookManager` (`pre_tool`, `post_tool` PII redaction, `on_stop` verification), Docker-gated `execute_python`, `AGENTS.md` + `skills/`, and `DurableEventLog` (`sessions/<id>.jsonl`) + `desk resume`.
- **Break It Findings:**
  1. *Blocking Terminal Approval:* Next-day manager sign-off on refunds >₹5,000 cannot block an interactive prompt.
  2. *Step-Order Non-Determinism:* Free-form agent loops can vary step order across runs (risking outreach before approval).

### Challenge 11: Durable Workflows + HITL
- **Done When:** LangGraph `StateGraph` (`desk/workflows/refund_graph.py`) + `SQLiteCheckpointSaver` / PostgreSQL `open_state` + atomic `IdempotencyLedger` (`INSERT OR IGNORE`): parallel fraud/policy checks, deterministic step order, async HITL `interrupt()` (`approve`/`reject`/`edit`) via `desk refund`, and 2-round outreach-verified email draft.
- **Break It Findings:**
  1. *500-Order Single-Agent Bloat:* Scanning 500 orders sequentially in one context inflates context 100x (`285` tokens at order #3 to `28,500` at order #300), causing latency and drift.

### Challenge 12: Multi-Agent Systems + A2A
- **Done When:** `LeadOrchestrator` partitions 500 orders across bounded parallel workers (`PricingAuditor`, `PolicyAuditor`) using isolated contexts and durable `Blackboard` caching, verified by `VerifierAgent` (`10/10` planted mismatches) + `Summariser`, plus A2A service & remote client (`/.well-known/agent-card.json`, `/a2a`, `desk a2a-serve`).
- **Break It Findings:**
  1. *Tolerance Sensitivity:* Widening price tolerance misses smaller discrepancies; blackboard artifacts let `VerifierAgent` trace missed findings per batch.
  2. *No End-to-End Observability / CI Regression Gate:* Needs GenAI trace spans and multi-trial pass stability (`pass@1` vs `pass^k`).

### Challenge 13: Evals & Observability
- **Done When:** Context-safe `GenAITracer` + optional OTLP export, 3 graders (code, calibrated LLM judge, trajectory), 52-task isolated DB sandbox eval (`desk eval` reporting `pass@1`, `pass_pow_k`, variance, latency/cost trajectory, offline CI gate `0.9231 >= 0.90`).
- **Break It Findings:**
  1. *Prompt Injection Surfaces:* Untrusted emails, policy docs, and order `notes` can smuggle instructions unless provenance-wrapped and privilege-separated.

### Challenge 14: Security & Guardrails
- **Done When:** OWASP LLM/Agent Threat Model, XML provenance delimiters (`wrap_untrusted`), input/output classifiers, PII redaction in OTel spans/hooks, privilege separation, egress domain allowlist, exact customer refund verification, MCP manifest hash pinning, and 32-attack red-team suite (`desk eval --redteam`: `32/32` blocked, `0.0%` ASR).
- **Break It Findings:**
  1. *Production Scale Gaps:* Single-process CLI cannot handle 50 concurrent SSE users, provider failovers, async job leases, multi-tenant isolation, or canary rollouts.

### Challenge 15: Production Capstone
- **Done When:** Stateless Flask/Waitress HTTP/SSE API (`desk serve`), `AIGateway` (primary/fallback failover, tenant/user budgets, RPM limits, completion cache, tiered model routing), `TenantManager` (`read`/`write`/`approve`/`admin` Bearer scopes, isolated memory/vectors, user spend), `DurableJobQueue` with worker leases/heartbeats (`desk worker`), `OpsController` (canary rollout, 1-step rollback, SLO metrics), and Docker Compose stack (`postgres` + `redis` + `meridian-mcp` + `desk-api` + `desk-worker`).

---

## Architecture & Production Operations Summary

### Request & Trust Flow
- **Core Data (`data/` & `seed/`):** `catalog.csv` (200 SKUs), `orders.db` (500 orders, 10 price anomalies in `seed/anomaly_key.json`), 12 `policies/*.md`, 30 `emails/*.txt`.
- **OWASP Guardrails:** Untrusted content wrapped via `<untrusted_data>` delimiters (`wrap_untrusted`), inspected by `classify_input`/`classify_output`, PII-redacted before OTel/hook logging (`redact_pii_obj`), gated by `PermissionsEngine` (`>₹5k` HITL, `>₹10k` deny), `verify_refund_destination`, `enforce_egress_allowlist`, and `verify_mcp_pinned_hash`.
- **Production Stack:** Client (`Bearer` tenant/admin token) -> `desk/api/app.py` (SSE `/v1/chat/stream`, `/v1/documents`, `/v1/memory`, `/v1/jobs/audit`, `/v1/refunds/*/webhook`, `/v1/ops/*`) -> `TenantManager` + `AIGateway` + `OpsController` + `DurableJobQueue` backed by SQLite locally or PostgreSQL (`DESK_STATE_DATABASE_URL`) + Redis (`REDIS_URL`).

### Ops Rollout, Rollback & Incident Playbook
- **Pre-release gate:** `python -m desk.cli eval --redteam --trials 3 --min-pass-rate 0.90`
- **Canary rollout (10%):** `POST /v1/ops/prompts/rollout` with `Authorization: Bearer $OPS_ADMIN_TOKEN` and `{"version":"v2.0","prompt":"...","canary_percent":10}`
- **1-step instant rollback:** `POST /v1/ops/prompts/rollback` with `Authorization: Bearer $OPS_ADMIN_TOKEN`
- **Incident checks:**
  - *Provider outage:* Check `GET /v1/ops/metrics` (`failovers > 0`, `slo.error_rate == 0.0`).
  - *Cost / loop spike:* Check `GET /v1/tenants/<tenant_id>/spend`, HTTP `429` budget enforcement, and `sessions/<id>.jsonl`.
  - *Prompt injection:* Inspect PII-redacted `traces/otel_spans.jsonl`, append payload to `data/evals/redteam_32.jsonl`, and re-run `desk eval --redteam`.
