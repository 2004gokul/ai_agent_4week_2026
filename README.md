# Meridian Desk (`desk`)

Customer-operations assistant for **Meridian Supply Co.**, engineered progressively across 15 challenges from a single raw-SDK CLI call to a multi-tenant production service.

## Repository Layout

- `seed/` — Deterministic synthetic dataset generator (`generate_seed.py`) and planted anomaly key
- `data/` — Generated dataset: `catalog.csv` (200 SKUs), `orders.db` (500 orders), `policies/` (12 Markdown docs), `emails/` (30 customer emails), `evals/`
- `desk/` — Core application package (`cli.py`, `llm.py`, `schemas.py`, `rag/`, `tools/`, `mcp_server/`, `memory/`, `harness/`, `workflows/`, `agents/`, `security/`, `api/`)
- `skills/` — Modular skill folders (`SKILL.md` + scripts)
- `tests/` — Unit, integration, eval CI gate, and load/chaos tests
- `NOTES.md` — Engineering & "Break It" experiment log across all 15 challenges
- `ARCHITECTURE.md` — System evolution diagrams, data schemas, and OWASP threat model
- `RUNBOOK.md` — Production operations, deployment, and incident response checklist

## Quick Setup

```powershell
pip install -e .
Copy-Item .env.example .env
python seed/generate_seed.py
desk ask "What can Meridian Desk help me with?"
```
