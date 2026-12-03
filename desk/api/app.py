"""Stateless multi-tenant HTTP/SSE service for Meridian Desk (Ch15)."""

from __future__ import annotations

import json
import time
import os
import uuid
import hashlib
from dataclasses import replace
from pathlib import Path

from flask import Flask, Response, jsonify, request

from desk.api.gateway import AIGateway, GatewayBudgetError
from desk.api.ops import OpsController
from desk.api.tenants import TenantAccessError, TenantManager
from desk.api.workers import DurableJobQueue
from desk.config import DeskConfig
from desk.llm import LLMError
from desk.security.classifiers import classify_input, classify_output
from desk.security.pii import redact_pii_text
from desk.security.delimiters import wrap_untrusted
from desk.rag.hybrid import HybridRetriever
from desk.rag.embeddings import EmbeddingClient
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

    def _auth(scope="read"):
        ident = tenant_mgr.authenticate(request.headers.get("Authorization"))
        if scope not in ident.scopes and "admin" not in ident.scopes:
            raise PermissionError(f"{scope} scope required.")
        return ident

    def _refund_runner(ident):
        if os.getenv("DESK_ENV") != "production":
            return refund_wf
        root = cfg.data_dir / "tenants" / ident.tenant_id
        if not (root / "orders.db").exists():
            raise PermissionError("Tenant dataset is not provisioned.")
        tenant_cfg = replace(cfg, db_path=root / "orders.db", catalog_path=root / "catalog.csv", policies_dir=root / "policies")
        return RefundWorkflowRunner(sdir / "refunds.sqlite", config=tenant_cfg, outbox_dir=sdir / "tenants" / ident.tenant_id / "outbox")

    @app.errorhandler(ValueError)
    @app.errorhandler(KeyError)
    @app.errorhandler(TypeError)
    def _on_validation_err(exc):
        return jsonify({"error": "Invalid request", "detail": str(exc)}), 400

    @app.get("/healthz")
    def health():
        return jsonify({"status": "ok"})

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
        if not query.strip() or len(query) > 32_000:
            raise ValueError("Query must contain 1 to 32000 characters.")
        verdict = classify_input(query)
        if not verdict.allowed:
            return jsonify({"error": verdict.reason}), 400

        req_idx = ops.metrics_summary()["requests"]
        ver, sys_prompt = ops.get_prompt_for_request(req_idx)
        messages = [{"role": "system", "content": sys_prompt}]
        if body.get("customer"):
            memory = tenant_mgr.memory_store(ident.tenant_id).read(str(body["customer"]))
            messages.append({"role": "user", "content": wrap_untrusted(json.dumps(memory), source="customer_memory")})
        if body.get("use_documents"):
            index = tenant_mgr.vector_namespace_dir(ident.tenant_id)
            retriever = HybridRetriever(index, embedder=EmbeddingClient(config=cfg))
            hits = retriever.retrieve(query)["hits"]
            messages.append({"role": "user", "content": wrap_untrusted(json.dumps(hits), source="tenant_documents")})
        messages.append({"role": "user", "content": query})
        stream = gw.stream(ident.tenant_id, messages, task_tier=str(body.get("tier", "chat")), user_id=ident.user_id)
        try:
            first = next(stream)
        except Exception:
            ops.record_request((time.perf_counter() - t0) * 1000, ok=False)
            raise

        def _sse():
            from itertools import chain
            ok = False
            output = ""
            try:
                for event in chain([first], stream):
                    if "token" in event:
                        output += event["token"]
                        if not classify_output(output).allowed:
                            yield 'event: error\ndata: {"error":"Output guardrail blocked this response"}\n\n'
                            return
                    if event.get("done"):
                        event.update({"tenant_id": ident.tenant_id, "prompt_version": ver})
                        ok = True
                    yield f"data: {json.dumps(event)}\n\n"
            except LLMError:
                yield 'event: error\ndata: {"error":"Provider unavailable"}\n\n'
            finally:
                stream.close()
                ops.record_request((time.perf_counter() - t0) * 1000, ok=ok)

        return Response(_sse(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/v1/jobs/audit")
    def enqueue_audit():
        ident = _auth("write")
        jid = job_queue.enqueue(ident.tenant_id, "full_audit", request.get_json(silent=True) or {})
        return jsonify({"job_id": jid, "status": "queued", "tenant_id": ident.tenant_id}), 202

    @app.get("/v1/jobs/<job_id>")
    def get_job_status(job_id: str):
        ident = _auth()
        job = job_queue.get_job(job_id, ident.tenant_id)
        if job is None:
            return jsonify({"error": "Job not found"}), 404
        return jsonify(job)

    @app.get("/v1/jobs/<job_id>/events")
    def job_events(job_id):
        ident = _auth()
        initial = job_queue.get_job(job_id, ident.tenant_id)
        if initial is None:
            return jsonify({"error": "Job not found"}), 404

        def events():
            previous = None
            while True:
                event = job_queue.events(job_id, ident.tenant_id)
                if event != previous:
                    yield f"data: {json.dumps(event)}\n\n"
                    previous = event
                if event["status"] in {"completed", "failed"}:
                    break
                yield ": heartbeat\n\n"
                time.sleep(1)
        return Response(events(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/v1/refunds/start")
    def start_refund():
        ident = _auth("write")
        body = request.get_json(force=True) or {}
        rid = f"{ident.tenant_id}:{body['refund_id']}"
        out = _refund_runner(ident).start_refund(rid, body["order_id"], float(body["amount"]))
        return jsonify({"refund_id": rid, "paused": out["paused"], "next": out["next"]})

    @app.post("/v1/refunds/<refund_id>/webhook")
    def refund_webhook(refund_id: str):
        ident = _auth("approve")
        if not refund_id.startswith(f"{ident.tenant_id}:"):
            raise PermissionError("Cross-tenant refund webhook denied.")
        body = request.get_json(force=True) or {}
        out = _refund_runner(ident).resume_webhook(
            refund_id,
            body["action"],
            amount=body.get("amount"),
            note=body.get("note", ""),
        )
        return jsonify({"paused": out["paused"], "payout_executed": out["state"].get("payout_executed"), "approved_amount": out["state"].get("approved_amount")})

    @app.post("/v1/memory")
    def write_memory():
        ident = _auth("write")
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
        _auth("admin")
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

    @app.post("/v1/documents")
    def ingest_document():
        ident = _auth("write")
        body = request.get_json(force=True) or {}
        text = str(body["text"])
        if not text.strip() or len(text) > 100_000:
            raise ValueError("Document must contain 1 to 100000 characters.")
        if not classify_input(text).allowed:
            raise PermissionError("Document contains unsafe instructions.")
        index = tenant_mgr.vector_namespace_dir(ident.tenant_id)
        source_dir = index / "sources"
        source_dir.mkdir(exist_ok=True)
        doc_id = hashlib.sha256(str(body["name"]).encode()).hexdigest()[:24]
        (source_dir / f"{doc_id}.md").write_text(text, encoding="utf-8")
        stats = HybridRetriever(index, embedder=EmbeddingClient(config=cfg)).ingest(source_dir)
        return jsonify({"document_id": doc_id, **stats}), 201

    @app.post("/v1/documents/search")
    def search_documents():
        ident = _auth()
        body = request.get_json(force=True) or {}
        index = tenant_mgr.vector_namespace_dir(ident.tenant_id)
        out = HybridRetriever(index, embedder=EmbeddingClient(config=cfg)).retrieve(str(body["query"]))
        return jsonify(out)

    @app.post("/v1/feedback")
    def feedback():
        ident = _auth("write")
        body = request.get_json(force=True) or {}
        from desk.state import open_state
        with open_state(sdir / "feedback.sqlite") as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS feedback (id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, payload TEXT NOT NULL)")
            fid = uuid.uuid4().hex
            conn.execute("INSERT INTO feedback (id, tenant_id, payload) VALUES (?, ?, ?)", (fid, ident.tenant_id, redact_pii_text(json.dumps(body))))
            conn.commit()
        return jsonify({"feedback_id": fid, "status": "queued_for_eval_review"}), 202

    return app
