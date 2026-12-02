# Meridian Desk — Overall Architecture & File Flowcharts

This guide maps **how requests flow end-to-end** across the codebase and **which exact files handle each step**.

---

## Overall Architecture Diagram

Open this file in a Markdown preview that supports Mermaid to view the diagrams.
The overview below groups the main entry points, execution paths, and storage;
the diagrams that follow show the individual files in more detail.

```mermaid
flowchart TB
    USER(["User / Client"])

    subgraph ENTRY["Entry points"]
        CLI["CLI commands<br/>desk/cli.py"]
        API["HTTP / SSE API<br/>desk/api/app.py"]
        AUTH["Bearer authentication and tenant isolation<br/>desk/api/tenants.py"]
    end

    subgraph EXEC["Request execution"]
        CHAT["Ask / Chat / Extract<br/>desk/chat.py + desk/extract.py"]
        GUARD["Input classification<br/>desk/security/classifiers.py"]
        GW["AI gateway<br/>Failover and usage budgets"]
        LLM["LLM client<br/>desk/llm.py"]
        RAG["Policy retrieval<br/>desk/rag/"]
        AGENT["Agent loop<br/>desk/agent/loop.py"]
        MCP["MCP client and servers<br/>desk/mcp_server/"]
        TOOLS["Business, calculation, and draft tools<br/>desk/tools/"]
        REFUND["Refund workflow<br/>desk/workflows/refund_graph.py"]
        QUEUE["Durable audit job queue<br/>desk/api/workers.py"]
        AUDIT["Audit orchestrator and workers<br/>desk/agents/"]
    end

    subgraph STORE["Data and artifacts"]
        POLICY[("Policy documents and search index")]
        DATA[("Orders SQLite database and catalog CSV")]
        STATE[("Workflow checkpoints and payout ledger")]
        OUTBOX[("Email drafts in outbox")]
    end

    USER --> CLI
    USER --> API
    API --> AUTH
    AUTH -->|"chat"| GUARD
    GUARD --> GW --> LLM
    CLI -->|"ask / chat / extract"| CHAT --> LLM
    CLI -->|"ingest / rag-eval"| RAG
    RAG <--> POLICY
    CLI -->|"run"| AGENT --> MCP --> TOOLS
    TOOLS --> DATA
    TOOLS --> OUTBOX
    CLI -->|"refund"| REFUND
    AUTH -->|"refund start / webhook"| REFUND
    REFUND --> STATE
    REFUND --> OUTBOX
    CLI -->|"audit"| AUDIT
    AUTH -->|"audit job"| QUEUE --> AUDIT
    AUDIT --> DATA

    classDef entry fill:#dbeafe,stroke:#2563eb,color:#172554;
    classDef process fill:#e0f2fe,stroke:#0284c7,color:#0c4a6e;
    classDef storage fill:#dcfce7,stroke:#16a34a,color:#14532d;
    class CLI,API,AUTH entry;
    class CHAT,GUARD,GW,LLM,RAG,AGENT,MCP,TOOLS,REFUND,QUEUE,AUDIT process;
    class POLICY,DATA,STATE,OUTBOX storage;
```

## 1. Master System & File Flow (Entry → Security → Execution → Data → Traces)

```mermaid
flowchart TD
    User(["User / HTTP Client / CI"]) --> CLI["desk/cli.py (CLI Commands)"]
    User --> API["desk/api/app.py (HTTP/SSE API)"]

    CLI --> CFG["desk/config.py (.env + DeskConfig)"]
    API --> AUTH["desk/api/tenants.py (Bearer Auth + Isolation)"]
    AUTH --> SEC_IN["desk/security/classifiers.py + delimiters.py"]
    SEC_IN --> GW["desk/api/gateway.py (Failover + Budgets + Tiered Routing)"]
    CFG --> LLM["desk/llm.py (OpenAI Chat / Responses API + Retries)"]
    GW --> LLM

    CLI -->|"ask / chat"| CHAT["desk/chat.py (Streaming + Sliding Window)"]
    CLI -->|"extract"| EXT["desk/extract.py + desk/schemas.py"]
    EXT -->|"valid"| RES["data/evals/results.jsonl"]
    EXT -->|"invalid after 2 repairs"| NR["needs_review/*.json"]

    CLI -->|"ingest / rag-eval"| RAG["desk/rag/ (chunker -> bm25 + embeddings -> hybrid RRF -> reranker)"]
    RAG --> POL[("data/policies/*.md + .index/")]

    CLI -->|"run"| AGENT["desk/agent/loop.py (Raw ReAct Loop)"]
    AGENT --> HARNESS["desk/harness/ (permissions + hooks + sandbox + skills + event_log)"]
    HARNESS --> RULES["AGENTS.md + skills/*/SKILL.md"]
    AGENT --> MCP_C["desk/mcp_server/client.py (mcp_servers.json)"]
    MCP_C --> MCP_S["desk/mcp_server/server.py + fs_server.py"]
    MCP_S --> TOOLS["desk/tools/ (business.py + math_eval.py + outbox.py)"]

    CLI -->|"refund"| WF["desk/workflows/refund_graph.py (LangGraph HITL)"]
    API -->|"refund webhook"| WF
    WF --> SAVER["desk/workflows/sqlite_saver.py (Checkpoints + IdempotencyLedger)"]

    CLI -->|"audit"| ORCH["desk/agents/orchestrator.py (500-Order Batch Split)"]
    API -->|"async job"| QUEUE["desk/api/workers.py (DurableJobQueue)"]
    QUEUE --> ORCH
    ORCH --> WORKERS["desk/agents/workers.py + verifier.py + blackboard.py"]
    ORCH --> A2A["desk/agents/a2a.py (Agent Card + /a2a)"]

    TOOLS --> DB[("data/orders.db + data/catalog.csv + desk/db.py")]
    TOOLS --> OUT[("outbox/*.json")]
    WORKERS --> DB

    CLI -->|"eval --redteam"| EVAL["desk/evals/runner.py + graders.py + security/redteam.py"]
    EVAL --> PII["desk/security/pii.py (Redact Secrets & PII)"]
    PII --> TRACES[("traces/otel_spans.jsonl")]
```

---

## 2. File-by-File Flows by Subsystem

### A. LLM & Configuration Flow (`Ch01–Ch03` + Azure Responses API)
```mermaid
flowchart LR
    ENV[".env / .env.example"] --> CFG["desk/config.py: DeskConfig.from_env()"]
    CFG --> LLM["desk/llm.py: create_raw_openai_client()"]
    LLM -->|"DESK_MOCK_LLM=1"| SIM["_OfflineSimulator.respond()"]
    LLM -->|"DESK_API_MODE=responses"| RESP["client.responses.create()"]
    LLM -->|"DESK_API_MODE=chat"| CHATAPI["client.chat.completions.create()"]
    LLM -->|"desk chat"| CHAT["desk/chat.py: ChatSession"]
    LLM -->|"desk extract"| EXT["desk/extract.py: extract_order_request()"]
    EXT --> SCH["desk/schemas.py: OrderRequest"]
```

### B. Hybrid RAG Pipeline (`Ch04–Ch05`)
```mermaid
flowchart LR
    DOCS["data/policies/*.md"] --> CHUNK["desk/rag/chunker.py (Heading split + whole tables + effective_date)"]
    CHUNK --> BM25["desk/rag/bm25.py (BM25Index)"]
    CHUNK --> EMB["desk/rag/embeddings.py (EmbeddingClient -> FAISS)"]
    Q["User Query + History"] --> REW["desk/rag/reranker.py: rewrite_query()"]
    REW --> RRF["desk/rag/hybrid.py: rrf_search()"]
    BM25 --> RRF
    EMB --> RRF
    RRF --> SUP["filter_superseded() (Prefer returns_2026.md over returns_2024.md)"]
    SUP --> RRK["rerank_candidates() (Top-20 -> Top-5)"]
    RRK --> EVAL["desk/rag/eval.py (40-Q Golden Set: Recall@5, MRR, Faithfulness)"]
```

### C. Agent Loop, MCP, Memory & Harness (`Ch06–Ch10`)
```mermaid
flowchart TD
    GOAL["User Goal"] --> LOOP["desk/agent/loop.py: run_agent_loop()"]
    LOOP --> MEM["desk/memory/ (budget.py + compaction.py + hygiene.py + tool_search.py + store.py)"]
    LOOP --> PERM["desk/harness/permissions.py (allow / ask / deny)"]
    PERM -->|"allowed"| HOOK["desk/harness/hooks.py (pre_tool -> post_tool audit -> on_stop)"]
    HOOK --> MCP["desk/mcp_server/client.py -> server.py (Bearer read/write scopes)"]
    MCP --> BIZ["desk/tools/business.py + desk/db.py (cached catalog + SQLite)"]
    MCP --> MATH["desk/tools/math_eval.py (safe AST math)"]
    MCP --> MAIL["desk/tools/outbox.py (draft_email -> outbox/)"]
    HOOK --> LOG["desk/harness/event_log.py (sessions/<id>.jsonl -> desk resume)"]
    HOOK --> SB["desk/harness/sandbox.py (Docker --network none / isolated Python)"]
```

### D. Durable Refund Workflow & Multi-Agent Audit (`Ch11–Ch12`)
```mermaid
flowchart TD
    REQ["Refund Request"] --> N1["1. intake_validate (desk/tools/business.py)"]
    N1 --> N2["2. parallel_checks (Fraud + Policy RAG)"]
    N2 --> N3{"3. route_decision"}
    N3 -->|"<= ₹5,000"| N5["5. execute_payout (IdempotencyLedger)"]
    N3 -->|"₹5,001–₹10,000"| N4["4. human_approval_gate (interrupt -> SQLiteCheckpointSaver)"]
    N4 -->|"approve / edit webhook"| N5
    N4 -->|"reject"| N5R["5. finalize_rejected"]
    N3 -->|"> ₹10,000 or invalid"| N5R
    N5 --> N6["6. evaluator_optimizer_email (max 2 rounds -> outbox/)"]
    N5R --> N6
```

```mermaid
flowchart LR
    ORDERS[("500 Orders in data/orders.db")] --> ORCH["desk/agents/orchestrator.py (10 Batches x 50)"]
    ORCH --> PA["PricingAuditor (desk/agents/workers.py)"]
    ORCH --> POA["PolicyAuditor (desk/agents/workers.py)"]
    PA --> BB["desk/agents/blackboard.py (Artifacts)"]
    POA --> BB
    BB --> VER["desk/agents/verifier.py (Cross-check catalog.csv + orders.db)"]
    VER --> SUM["Summariser -> Customer Summary"]
    A2A["desk/agents/a2a.py (/.well-known/agent.json, /a2a)"] -.-> PA
```

### E. Evals, Security Guardrails & Production Service (`Ch13–Ch15`)
```mermaid
flowchart TD
    REQ["Incoming Request + Bearer Token"] --> TM["desk/api/tenants.py (TenantIdentity + Spend + Isolated Memory)"]
    TM --> CLF["desk/security/classifiers.py + delimiters.py"]
    CLF --> POL["desk/security/policy_checks.py (Privilege Sep + Egress Allowlist + Refund Check + MCP Pin)"]
    POL --> GW["desk/api/gateway.py (Primary -> Fallback Failover + RPM/USD Caps)"]
    GW --> OPS["desk/api/ops.py (Canary Rollout / 1-Step Rollback / p50 & p95)"]
    GW --> TR["desk/evals/tracing.py + desk/security/pii.py -> traces/otel_spans.jsonl"]
    CI["desk eval --redteam (desk/evals/runner.py + security/redteam.py)"] --> TR
```

---

## 3. Quick Directory Lookup

| If you want to understand... | Open this file first |
|---|---|
| All CLI commands | [desk/cli.py](desk/cli.py) |
| Live LLM / Azure Responses API / Retry logic | [desk/llm.py](desk/llm.py) |
| Shared SQLite & cached catalog loader | [desk/db.py](desk/db.py) |
| Hybrid RAG & ablation metrics | [desk/rag/hybrid.py](desk/rag/hybrid.py), [desk/rag/eval.py](desk/rag/eval.py) |
| MCP server & Bearer scope auth | [desk/mcp_server/server.py](desk/mcp_server/server.py), [desk/mcp_server/client.py](desk/mcp_server/client.py) |
| Permissions, hooks, sandbox & resume | [desk/harness/runner.py](desk/harness/runner.py) |
| LangGraph HITL Refund workflow | [desk/workflows/refund_graph.py](desk/workflows/refund_graph.py) |
| Parallel 500-order audit & A2A | [desk/agents/orchestrator.py](desk/agents/orchestrator.py), [desk/agents/a2a.py](desk/agents/a2a.py) |
| Evals, OTel traces & Red-team security | [desk/evals/runner.py](desk/evals/runner.py), [desk/security/policy_checks.py](desk/security/policy_checks.py) |
| Production HTTP/SSE service & AI Gateway | [desk/api/app.py](desk/api/app.py), [desk/api/gateway.py](desk/api/gateway.py) |
