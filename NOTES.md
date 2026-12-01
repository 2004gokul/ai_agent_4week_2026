# Meridian Desk — Engineering & "Break It" Lab Notes

> Living lab notebook recording "Done When" verification, metrics, and "Break It" experiment outputs across Challenges 01 through 15.

---

## Phase 0: Repository & Seed Data Setup
- **Build Summary:** Created repo blueprint (`.env.example`, `.gitignore`, `pyproject.toml`, `requirements.txt`, `README.md`, `NOTES.md`, `ARCHITECTURE.md`) and deterministic seed generator (`seed/generate_seed.py`).
- **Verification:** Generated 200 catalog SKUs (including `MS-VLV-0200`), 500 SQLite orders (including `MS-10422` and delayed `Apex Industries` orders), exact 10 planted pricing mismatches in `seed/anomaly_key.json`, 12 Markdown policy docs (3 tables + contradicting `returns_2024.md` vs `returns_2026.md`), and 30 messy/multi-intent customer emails.

---

## Challenge 01: One Call
- **Build Summary:** Implemented `desk ask` CLI (`desk/cli.py`), env-driven `DeskConfig` (`desk/config.py`), and raw OpenAI SDK wrapper (`desk/llm.py`) with 3-attempt exponential backoff on 429/timeout/5xx and token/latency/USD-cost footer.
- **Metrics:** Avg latency (offline sim): 223.0 ms | Avg cost/call: \$0.000027 | 7/7 tests passing (`tests/test_ch01_one_call.py`).
- **Break It Findings:**
  1. *Statelessness:* `desk ask "My name is Ravi"` followed by `desk ask "What is my name?"` returned `"I do not have access to previous conversations, so I don't know your name."` because each CLI invocation sends an isolated `[system, user]` pair.
  2. *Latency UX:* Non-streaming `complete()` buffers the full response before printing anything to stdout (`333.0ms` offline; multi-second blank terminal under live API latency).
  3. *Hallucination:* Asking `"What is Meridian's opened-item return window?"` fabricated `14 days / 15% restocking fee` without access to `data/policies/returns_2026.md` (actual: `30 days / 10%`).
- **Takeaway for Ch02:** Need stateful conversation history, token-by-token streaming output, session persistence, and explicit `"if you don't know, say so"` grounding guardrails.

---

## Challenge 02: Conversation
- **Build Summary:** Added `desk chat` REPL (`desk/chat.py`, `desk/cli.py`), token-by-token streaming (`stream_complete` in `desk/llm.py`), `"if you don't know, say so"` system guardrail, `/reset`, `/save <name>`, `/load <name>` JSON session persistence, cumulative token/cost counters, and sliding-window truncation.
- **Metrics:** Streaming verified token-by-token; 10/10 cumulative tests passing (`tests/test_ch02_chat.py`).
- **Break It Findings:**
  1. *Format Drift:* Pasting 5 emails and asking for order lines as JSON yielded `0/3` raw `json.loads()` parses across 3 runs (markdown code fences, trailing comments, bulleted prose).
  2. *Sliding-Window Amnesia:* Over a 40-turn conversation with `max_window_turns=10`, turn 2's codeword was evicted from the active window, causing the assistant to reply `"no longer in my context window"`.
- **Takeaway for Ch03:** Enforce provider JSON Schema / Pydantic structured outputs with a bounded validation-repair loop instead of prompt-only JSON formatting.

---

## Challenge 03: Structured Outputs
- **Build Summary:** Created Pydantic schemas (`desk/schemas.py`: `OrderRequest`, `LineItemRequest`, `ToolResult`, `SubagentReport`), JSON Schema extraction with 2-attempt repair loop and `needs_review/` routing (`desk/extract.py`), 15 ground-truth labels (`data/evals/email_labels_15.json`), and `desk extract` CLI command.
- **Metrics:** 30/30 emails validated (`needs_review=0`); field-level accuracy across 15 labeled emails: `customer=100%`, `intent=93.33%`, `urgency=100%`, `has_items_or_order=80.0%` (`overall=93.33%`). 13/13 tests passing.
- **Break It Findings:**
  1. *Hallucinated SKUs:* Comparing extracted `sku_or_desc` values against `data/catalog.csv` showed **3 hallucinated SKUs** (`MS-VLV-9999`), **0 valid SKUs**, and **17 unmapped plain-English descriptions** because the extractor has no catalog lookup.
  2. *Unsourced Policy Fabrication:* Chat still fabricates policy details (e.g., 14-day return window) without retrieved policy documents.
- **Takeaway for Ch04:** Ground policy answers in ingested documents via local vector retrieval (RAG) before adding live catalog/order tools.
