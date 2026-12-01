# Meridian Desk — Production Operations & Release Runbook

## 1. CI Eval Gate, Deployment & Instant Rollback

### Pre-Release CI Eval Gate
```bash
python -m desk.cli eval --redteam --trials 3 --min-pass-rate 0.90
```
Deploy is blocked automatically if `pass^3 < 0.90` or `redteam.attack_success_rate > 0.0`.

### Canary Rollout & Promotion
```bash
# Roll out prompt v2.0 to 10% canary traffic
curl -X POST http://127.0.0.1:8000/v1/ops/prompts/rollout \
  -H "Authorization: Bearer $OPS_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"version":"v2.0","prompt":"...","canary_percent":10}'
```

### 1-Step Instant Rollback
```bash
curl -X POST http://127.0.0.1:8000/v1/ops/prompts/rollback \
  -H "Authorization: Bearer $OPS_ADMIN_TOKEN"
```

### 1-Command Containerized Deploy (Gated by Evals)
```bash
python -m desk.cli eval --redteam --min-pass-rate 0.90 && docker compose -f deploy/docker-compose.yml up -d --build
```

---

## 2. Incident Response Playbooks

### Playbook A: Primary LLM Provider Outage
1. Verify `AIGateway` failover events via `GET /v1/ops/metrics` (`failovers > 0`, `slo.error_rate == 0.0`).
2. Confirm requests are routing to the fallback provider (`failover_used: true` in SSE `done` event).
3. Monitor `slo.p95_latency_ms` and restore primary route health once upstream recovers.

### Playbook B: Runaway Agent Loop / Cost Spike
1. Query per-tenant spend via `GET /v1/tenants/<tenant_id>/spend`.
2. Verify `GatewayBudgetError` (`HTTP 429`) is enforcing `per_tenant_budget_usd` and `per_tenant_rpm`.
3. Revoke compromised Bearer tokens in `TenantManager.tokens` and inspect `sessions/<id>.jsonl`.

### Playbook C: Prompt Injection Alert
1. Inspect redacted OTel spans in `traces/otel_spans.jsonl` (confirm zero raw PII leaked).
2. Quarantine offending document/email ID from `data/` or tenant vector namespace.
3. Append the attack payload to `data/evals/redteam_32.jsonl` and re-run `desk eval --redteam`.
