import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from desk.api.app import create_app
from desk.api.gateway import AIGateway, ProviderRoute
from desk.api.tenants import TenantManager
from desk.api.workers import DurableJobQueue
from desk.config import DeskConfig
from desk.llm import LLMClient


class _FailingPrimarySDK:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        raise TimeoutError("Simulated primary LLM provider outage")


class TestCh15Production(unittest.TestCase):
    def _mock_cfg(self) -> DeskConfig:
        base = DeskConfig.from_env()
        return DeskConfig(**{**base.__dict__, "mock_llm": True})

    def test_50_concurrent_sessions_load_and_slo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = create_app(state_dir=Path(td), config=self._mock_cfg())

            def _hit(i: int) -> int:
                with app.test_client() as cli:
                    resp = cli.post(
                        "/v1/chat/stream",
                        headers={"Authorization": "Bearer tenant-alpha-token"},
                        json={"query": f"Status check ping {i}", "tier": "chat"},
                    )
                    self.assertIn("text/event-stream", resp.content_type)
                    self.assertIn(b'"done": true', resp.data)
                    return resp.status_code

            with ThreadPoolExecutor(max_workers=25) as pool:
                statuses = list(pool.map(_hit, range(50)))

            self.assertEqual(statuses.count(200), 50)
            with app.test_client() as cli:
                metrics = cli.get("/v1/ops/metrics", headers={"Authorization": "Bearer ops-admin-token"}).get_json()
            self.assertEqual(metrics["slo"]["requests"], 50)
            self.assertEqual(metrics["slo"]["error_rate"], 0.0)
            self.assertLess(metrics["slo"]["p95_latency_ms"], 1000.0)

    def test_provider_outage_fails_over_with_zero_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._mock_cfg()
            tm = TenantManager(Path(td))
            gw = AIGateway(
                tenant_manager=tm,
                providers=[
                    ProviderRoute("primary", LLMClient(config=cfg, client=_FailingPrimarySDK(), max_attempts=1)),
                    ProviderRoute("fallback", LLMClient(config=cfg)),
                ],
            )
            app = create_app(state_dir=Path(td), config=cfg, gateway=gw)
            with app.test_client() as cli:
                r = cli.post(
                    "/v1/chat/stream",
                    headers={"Authorization": "Bearer tenant-alpha-token"},
                    json={"query": "Explain Desk capabilities", "tier": "planning"},
                )
                self.assertEqual(r.status_code, 200)
                self.assertIn(b'"provider": "fallback"', r.data)
                self.assertIn(b'"failover_used": true', r.data)
                self.assertEqual(len(gw.failover_events), 1)

            # Tiered routing verification
            self.assertEqual(gw.select_model("extraction"), "gpt-4o-mini")
            self.assertEqual(gw.select_model("planning"), "gpt-4o")

    def test_long_audit_survives_worker_restart(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            cfg = self._mock_cfg()
            app = create_app(state_dir=sdir, config=cfg)
            with app.test_client() as cli:
                enq = cli.post(
                    "/v1/jobs/audit",
                    headers={"Authorization": "Bearer tenant-alpha-token"},
                    json={"scope": "all"},
                )
                self.assertEqual(enq.status_code, 202)
                job_id = enq.get_json()["job_id"]

            # Worker 1 starts then crashes mid-job
            w1 = DurableJobQueue(sdir / "jobs.sqlite", config=cfg)
            w1.simulate_crash_mid_job(job_id, completed_batches=4, total_batches=10)
            del w1

            # Worker 2 restarts fresh against same SQLite queue and finishes job
            w2 = DurableJobQueue(sdir / "jobs.sqlite", config=cfg)
            done_id = w2.process_next_pending(blackboard_dir=sdir / "bb")
            self.assertEqual(done_id, job_id)

            with app.test_client() as cli:
                status = cli.get(f"/v1/jobs/{job_id}", headers={"Authorization": "Bearer tenant-alpha-token"}).get_json()
                self.assertEqual(status["status"], "completed")
                self.assertEqual(status["result"]["pricing_mismatches_count"], 10)

    def test_per_tenant_spend_and_cross_tenant_isolation_and_canary_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = create_app(state_dir=Path(td), config=self._mock_cfg())
            with app.test_client() as cli:
                # Tenant A writes memory & runs a query
                cli.post(
                    "/v1/memory",
                    headers={"Authorization": "Bearer tenant-alpha-token"},
                    json={"customer": "Apex Industries", "preferences": {"carrier": "FedEx Industrial"}},
                )
                response = cli.post(
                    "/v1/chat/stream",
                    headers={"Authorization": "Bearer tenant-alpha-token"},
                    json={"query": "Hello from Alpha"},
                )
                self.assertIn(b'"done": true', response.data)
                job_a = cli.post("/v1/jobs/audit", headers={"Authorization": "Bearer tenant-alpha-token"}).get_json()["job_id"]

                # Tenant B cannot see Tenant A's memory, job, or spend
                mem_b = cli.get("/v1/memory/Apex%20Industries", headers={"Authorization": "Bearer tenant-beta-token"}).get_json()
                self.assertEqual(mem_b["preferences"], {})

                job_b = cli.get(f"/v1/jobs/{job_a}", headers={"Authorization": "Bearer tenant-beta-token"})
                self.assertEqual(job_b.status_code, 403)

                spend_b_on_a = cli.get("/v1/tenants/tenant_alpha/spend", headers={"Authorization": "Bearer tenant-beta-token"})
                self.assertEqual(spend_b_on_a.status_code, 403)

                spend_a = cli.get("/v1/tenants/tenant_alpha/spend", headers={"Authorization": "Bearer tenant-alpha-token"}).get_json()
                self.assertEqual(spend_a["requests"], 1)
                self.assertGreater(spend_a["total_cost_usd"], 0.0)

                # Canary prompt rollout & 1-step rollback
                ro = cli.post(
                    "/v1/ops/prompts/rollout",
                    headers={"Authorization": "Bearer ops-admin-token"},
                    json={"version": "v2.0", "prompt": "Canary system prompt", "canary_percent": 20},
                ).get_json()
                self.assertEqual(ro["canary_version"], "v2.0")
                rb = cli.post("/v1/ops/prompts/rollback", headers={"Authorization": "Bearer ops-admin-token"}).get_json()
                self.assertEqual(rb["active_version"], "v1.0")
                self.assertIsNone(rb["canary_version"])


if __name__ == "__main__":
    unittest.main()
