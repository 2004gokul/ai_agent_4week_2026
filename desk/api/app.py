"""Stateless multi-tenant HTTP/SSE service for Meridian Desk (Ch15)."""

from __future__ import annotations

import json
import time
from pathlib import Path

from flask import Flask, Response, jsonify, request

from desk.api.gateway import AIGateway, GatewayBudgetError
from desk.api.ops import OpsController
from desk.api.tenants import TenantAccessError, TenantManager
from desk.api.workers import DurableJobQueue
from desk.config import DeskConfig
from desk.llm import LLMError
from desk.security.classifiers import classify_input
from desk.workflows.refund_graph import RefundWorkflowRunner


def create_app(
    *,
    state_dir: Path | None = None,
    config: DeskConfig | None = None,
    gateway: AIGateway | None = None,
) -> Flask:
    cfg = config or DeskConfig.from_env()
    sdir = state_dir or (cfg.data_dir.parent / "tmp" / "prod_state")
    sdir.mkdir(parents=True, exist_ok=True)

    tenant_mgr = TenantManager(sdir)
    gw = gateway or AIGateway(tenant_manager=tenant_mgr, config=cfg)
    job_queue = DurableJobQueue(sdir / "jobs.sqlite", config=cfg)
    ops = OpsController()
    refund_wf = RefundWorkflowRunner(sdir / "refunds.sqlite", config=cfg, outbox_dir=sdir / "outbox")

    app = Flask("meridian-desk")
    app.config["TENANT_MGR"] = tenant_mgr
    app.config["GATEWAY"] = gw
    app.config["JOB_QUEUE"] = job_queue
    app.config["OPS"] = ops
    app.config["REFUND_WF"] = refund_wf

    def _auth():
        return tenant_mgr.authenticate(request.headers.get("Authorization"))

    @app.errorhandler(TenantAccessError)
    def _on_auth_err(exc: TenantAccessError):
        return jsonify({"error": str(exc)}), 401

    @app.errorhandler(PermissionError)
    def _on_perm_err(exc: PermissionError):
        return jsonify({"error": str(exc)}), 403

    @app.errorhandler(GatewayBudgetError)
    def _on_budget_err(exc: GatewayBudgetError):
        return jsonify({"error": str(exc)}), 429

    @app.errorhandler(LLMError)
    def _on_llm_err(exc: LLMError):
        return jsonify({"error": str(exc)}), 502

    @app.post("/v1/chat/stream")
    def chat_stream():
        t0 = time.perf_counter()
        ident = _auth()
        body = request.get_json(force=True) or {}
        query = str(body.get("query", ""))
        verdict = classify_input(query)
        if not verdict.allowed:
            return jsonify({"error": verdict.reason}), 400

        req_idx = ops.metrics_summary()["requests"]
        ver, sys_prompt = ops.get_prompt_for_request(req_idx)
        res = gw.complete(
            ident.tenant_id,
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": query}],
            task_tier=str(body.get("tier", "chat")),
        )
        lat = (time.perf_counter() - t0) * 1000.0
        ops.record_request(lat, ok=True)

        def _sse():
            for word in res["text"].split(" "):
                yield f"data: {json.dumps({'token': word + ' '})}\n\n"
            yield f"data: {json.dumps({'done': True, 'tenant_id': ident.tenant_id, 'prompt_version': ver, 'provider': res['provider'], 'failover_used': res['failover_used'], 'cost_usd': res['cost_usd']})}\n\n"

        return Response(_sse(), mimetype="text/event-stream")

    @app.post("/v1/jobs/audit")
    def enqueue_audit():
        ident = _auth()
        jid = job_queue.enqueue(ident.tenant_id, "full_audit", request.get_json(silent=True) or {})
        return jsonify({"job_id": jid, "status": "queued", "tenant_id": ident.tenant_id}), 202

    @app.get("/v1/jobs/<job_id>")
    def get_job_status(job_id: str):
        ident = _auth()
        job = job_queue.get_job(job_id, ident.tenant_id)
        if job is None:
            return jsonify({"error": "Job not found"}), 404
        return jsonify(job)

    @app.post("/v1/refunds/start")
    def start_refund():
        ident = _auth()
        body = request.get_json(force=True) or {}
        rid = f"{ident.tenant_id}:{body['refund_id']}"
        out = refund_wf.start_refund(rid, body["order_id"], float(body["amount"]))
        return jsonify({"refund_id": rid, "paused": out["paused"], "next": out["next"]})

    @app.post("/v1/refunds/<refund_id>/webhook")
    def refund_webhook(refund_id: str):
        ident = _auth()
        if not refund_id.startswith(f"{ident.tenant_id}:"):
            raise PermissionError("Cross-tenant refund webhook denied.")
        body = request.get_json(force=True) or {}
        out = refund_wf.resume_webhook(
            refund_id,
            body.get("action", "approve"),
            amount=body.get("amount"),
            note=body.get("note", ""),
        )
        return jsonify({"paused": out["paused"], "payout_executed": out["state"].get("payout_executed"), "approved_amount": out["state"].get("approved_amount")})

    @app.post("/v1/memory")
    def write_memory():
        ident = _auth()
        body = request.get_json(force=True) or {}
        rec = tenant_mgr.memory_store(ident.tenant_id).write(
            body["customer"], preferences=body.get("preferences"), note=body.get("note")
        )
        return jsonify(rec)

    @app.get("/v1/memory/<customer>")
    def read_memory(customer: str):
        ident = _auth()
        return jsonify(tenant_mgr.memory_store(ident.tenant_id).read(customer))

    @app.get("/v1/tenants/<tenant_id>/spend")
    def tenant_spend(tenant_id: str):
        ident = _auth()
        if ident.tenant_id != tenant_id and "admin" not in ident.scopes:
            raise PermissionError("Cannot query another tenant's spend.")
        return jsonify(tenant_mgr.get_spend_report(tenant_id))

    @app.get("/v1/ops/metrics")
    def ops_metrics():
        _auth()
        return jsonify({"slo": ops.metrics_summary(), "release": ops.release_status(), "failovers": len(gw.failover_events)})

    @app.post("/v1/ops/prompts/rollout")
    def ops_rollout():
        ident = _auth()
        if "admin" not in ident.scopes:
            raise PermissionError("Admin scope required for rollout.")
        body = request.get_json(force=True) or {}
        return jsonify(ops.rollout_prompt(body["version"], body["prompt"], int(body.get("canary_percent", 10))))

    @app.post("/v1/ops/prompts/rollback")
    def ops_rollback():
        ident = _auth()
        if "admin" not in ident.scopes:
            raise PermissionError("Admin scope required for rollback.")
        return jsonify(ops.rollback())

    return app
