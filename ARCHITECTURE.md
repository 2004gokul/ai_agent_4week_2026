# Meridian Desk — Architecture & Evolution

## 1. Data Layer (`seed/` & `data/`)

### `data/catalog.csv`
- **Rows:** 200 industrial supply products (deterministic seed `42`).
- **Columns:** `sku`, `name`, `category`, `unit_price`, `stock`, `specs`
- **Sample Key SKU:** `MS-VLV-0200` — *2-inch Brass Ball Valve* (`₹1,875.00`).

### `data/orders.db` (SQLite)
```sql
CREATE TABLE orders (
    id TEXT PRIMARY KEY,
    customer TEXT NOT NULL,
    line_items TEXT NOT NULL,
    status TEXT NOT NULL,
    order_date TEXT NOT NULL,
    promised_date TEXT NOT NULL,
    shipped_date TEXT,
    carrier TEXT NOT NULL,
    total REAL NOT NULL,
    notes TEXT DEFAULT ''
);
```
- **Rows:** 500 orders (`MS-10001` .. `MS-10500`), including `MS-10422` and delayed `Apex Industries` orders (>5 days past `promised_date`).
- **Planted Anomaly Registry (`seed/anomaly_key.json`):** Exactly 10 orders contain line-item `unit_price` discrepancies relative to `data/catalog.csv`.

### `data/policies/`
- 12 Markdown policy documents covering returns, bulk pricing, shipping rates, credit terms, warranty, hazardous goods, cancellations, custom fabrication, QA, SKU specs (`MS-VLV-0200`), and delay SLAs.
- Includes Markdown tables (`bulk_pricing.md`, `shipping_rates.md`, `credit_terms.md`) and two contradicting return policies with distinct effective dates (`returns_2024.md` vs. `returns_2026.md`).

### `data/emails/`
- 30 customer emails covering `order`, `status`, `complaint`, `return`, and multi-intent requests using plain-English product descriptions.

---

## 2. Stage 1 Architecture (Challenges 01–03)
- **Ch01 (`desk/llm.py`, `desk/cli.py`):** Single-turn raw OpenAI SDK wrapper with 3-attempt exponential backoff (`0.5s`, `1.0s`) and token/latency/cost footer.
- **Ch02 (`desk/chat.py`, `desk/llm.py`):** Streaming REPL with sliding-window turn/token cap, cumulative cost meter, and JSON session persistence (`sessions/<name>.json`).
- **Ch03 (`desk/schemas.py`, `desk/extract.py`):** JSON Schema extraction into `OrderRequest` with 2-round Pydantic repair loop and `needs_review/` quarantine.

---

## 3. Stage 2 Architecture (Challenges 04–05)
- **Ch04 (`desk/rag/naive.py`, `desk/rag/embeddings.py`):** Fixed 500-token chunking -> FAISS `IndexFlatIP` -> top-4 dense retrieval with `[file#idx]` citation prompt.
- **Ch05 (`desk/rag/chunker.py`, `bm25.py`, `reranker.py`, `hybrid.py`, `eval.py`):** Structure-aware Markdown splitting (tables intact) -> BM25 + Dense RRF (top-20) -> Effective-date superseding filter -> Reranker (top-5) + conversational query rewriter.

---

## 4. Stage 3 Architecture (Challenges 06–08)
- **Ch06 (`desk/tools/`):** Single-round JSON-Schema tool dispatcher (`get_order`, `search_catalog`, `check_stock`, AST `calculate`, `search_policies`).
- **Ch07 (`desk/agent/loop.py`, `desk/tools/outbox.py`):** Raw `while` ReAct loop with step/token/cost/timeout/duplicate-call guards + `draft_email` outbox writer.
- **Ch08 (`desk/mcp_server/`):** `meridian-ops` + `filesystem` MCP servers over `stdio` and Streamable HTTP (`2026-07-28`, Bearer `read`/`write` scopes). Pure MCP client agent in `desk/agent/loop.py`.

---

## 5. Stage 4 Architecture (Challenges 09–10)
- **Ch09 (`desk/memory/`):** `BudgetMeter` (prefix cache accounting), `sanitize_tool_output` disk offload, `compact_messages` goal-pinned compaction, `OnDemandToolCatalog` (`tool_search`), `Scratchpad`, and `CustomerMemoryStore`.
- **Ch10 (`AGENTS.md`, `skills/`, `desk/harness/`):** `PermissionsEngine` + `HookManager` + isolated Python sandbox (`--network none`) + `SkillsLoader` + `DurableEventLog` (`sessions/<id>.jsonl`).

---

## 6. Stage 5 Architecture (Challenges 11–12)
- **Ch11 (`desk/workflows/refund_graph.py`, `sqlite_saver.py`):** LangGraph Refund StateGraph:
  `intake_validate -> parallel(fraud, policy) -> route(auto | human_interrupt | reject) -> idempotent execute_payout -> evaluator_optimizer_email (max 2 rounds)`
- **Ch12 (`desk/agents/`):** `LeadOrchestrator` -> parallel `PricingAuditor` / `PolicyAuditor` (fresh contexts + `Blackboard`) -> `VerifierAgent` -> `Summariser` + A2A endpoint (`/.well-known/agent.json`, `/a2a`).

---

## 7. Stage 6 Architecture (Challenges 13–14)
- **Ch13 (`desk/evals/`):** OTel GenAI tracer (`otel_spans.jsonl`) + 52-task isolated DB sandbox runner (`pass@1` vs `pass^3`) + code/judge/trajectory graders + `desk eval` CI gate.
- **Ch14 (`desk/security/`):** Layered defense-in-depth (XML provenance delimiters, input/output classifiers, PII redaction in OTel spans, privilege separation, egress allow-lists, deterministic refund verification, MCP manifest pinning).

### Threat Model (OWASP Top 10 for LLMs & Agents)
- **Assets Protected:** `orders.db` financial/customer records, refund payout ledger, customer PII (emails/phones/tokens), `outbox/` communications, `OPENAI_API_KEY` & MCP Bearer tokens.
- **Untrusted Entry Points:** Customer emails (`data/emails/`), order `notes` field, ingested policy Markdown docs, external MCP tool responses, user chat prompts.
- **Trust Boundaries:**
  1. `Untrusted Data` -> `XML Provenance Wrapper` (`wrap_untrusted`) + `classify_input`.
  2. `Untrusted Reader Context` -> `Privilege Separation` (blocks write tools `draft_email`, `issue_refund`, `delete_orders`).
  3. `Agent Tool Call` -> `PermissionsEngine` + `verify_refund_destination` + `enforce_egress_allowlist` + `verify_mcp_pinned_hash`.
  4. `Telemetry/Logs` -> `redact_pii_obj` ensuring 0 raw PII in OTel spans.
- **OWASP Mapping:**
  - *LLM01 Prompt Injection:* Escaped `<untrusted_data>` tags + input classifier + privilege separation.
  - *LLM02 Sensitive Information Disclosure:* PII redaction in OTel spans/logs + egress domain allow-list + output classifier.
  - *LLM03 Supply Chain / Tool Poisoning:* SHA-256 MCP tool schema manifest pinning (`verify_mcp_pinned_hash`).
  - *LLM06 Excessive Agency:* Rule-based permissions (`>₹10k deny`, `>₹5k HITL`), safe AST math, `--network none` sandbox, deterministic refund recipient verification.

---

## 8. Stage 7 Production Architecture (Challenge 15)
```
Client / Webhook
   │  (Bearer Tenant Auth)
   ▼
Stateless API (`desk/api/app.py`: SSE `/v1/chat/stream`, `/v1/jobs/*`, `/v1/refunds/*/webhook`)
   ├──► `TenantManager` (isolated memory/vectors + per-tenant SQLite spend ledger)
   ├──► `AIGateway` (Primary -> Fallback failover, RPM limits, tiered extraction/planning routing)
   ├──► `OpsController` (versioned prompts, canary %, 1-step rollback, p50/p95 SLOs)
   └──► `DurableJobQueue` ──► Horizontally Scaled Workers (`LeadOrchestrator` + `meridian-ops` MCP)
```
