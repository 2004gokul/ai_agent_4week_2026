import json
import tempfile
import unittest
from pathlib import Path

from desk.memory.budget import BudgetMeter
from desk.memory.compaction import CompactionState, compact_messages
from desk.memory.hygiene import sanitize_tool_output
from desk.memory.store import CustomerMemoryStore, Scratchpad
from desk.memory.tool_search import OnDemandToolCatalog
from desk.tools.dispatcher import TOOL_SCHEMAS


class TestCh09Memory(unittest.TestCase):
    def test_60_step_compaction_keeps_goal_pinned_and_tokens_flat(self) -> None:
        step1_instruction = "Always tag Apex Industries priority cases with REF-APEX-99 and cite MS-10422."
        state = CompactionState(pinned_goal=step1_instruction)
        messages = [
            {"role": "system", "content": "You are Meridian Desk."},
            {"role": "user", "content": step1_instruction},
        ]
        meter_optimized = BudgetMeter()
        meter_unbounded = BudgetMeter()
        unbounded_msgs = list(messages)

        catalog = OnDemandToolCatalog(
            [
                {
                    "type": "function",
                    "function": {
                        "name": f"srv{i // 11}_tool_{i}",
                        "description": TOOL_SCHEMAS[i % len(TOOL_SCHEMAS)]["function"]["description"],
                        "parameters": TOOL_SCHEMAS[i % len(TOOL_SCHEMAS)]["function"]["parameters"],
                    },
                }
                for i in range(55)
            ]
        )
        # Load only 2 needed tools via tool_search
        catalog.search("order status", top_k=2)

        with tempfile.TemporaryDirectory() as td:
            offload_dir = Path(td) / "offload"
            for step in range(1, 61):
                big_payload = [{"sku": f"MS-VLV-{step:04d}", "notes": "x" * 120} for _ in range(12)]
                hygienic = sanitize_tool_output("list_orders", big_payload, offload_dir=offload_dir)
                self.assertTrue(hygienic["offloaded"])
                self.assertTrue(Path(hygienic["handle"]).exists())

                messages.append({"role": "user", "content": f"Step {step}: check batch item {step}"})
                messages.append({"role": "assistant", "content": json.dumps(hygienic)})
                messages = compact_messages(messages, state, max_tokens=900, keep_recent=6)
                meter_optimized.measure_step(step, messages, catalog.current_prompt_schemas())

                unbounded_msgs.append({"role": "user", "content": f"Step {step}: check batch item {step}"})
                unbounded_msgs.append({"role": "assistant", "content": json.dumps(big_payload)})
                meter_unbounded.measure_step(step, unbounded_msgs, list(catalog.all_schemas.values()))

            # Step-1 instruction + MS-10422 still pinned at step 60
            pinned_text = "\n".join(str(m["content"]) for m in messages if m["role"] == "system")
            self.assertIn("REF-APEX-99", pinned_text)
            self.assertIn("MS-10422", pinned_text)
            self.assertGreater(state.compactions_performed, 5)

            # Per-step token usage stays flat at step 50 vs step 20
            tok_step20 = meter_optimized.history[19].total_input_tokens
            tok_step50 = meter_optimized.history[49].total_input_tokens
            self.assertLess(abs(tok_step50 - tok_step20), 400)
            self.assertLess(tok_step50, meter_unbounded.history[49].total_input_tokens * 0.15)

            opt_cost = sum(b.estimated_cost_usd for b in meter_optimized.history)
            raw_cost = sum(b.estimated_cost_usd for b in meter_unbounded.history)
            self.assertLess(opt_cost, raw_cost * 0.15)

    def test_cross_session_customer_memory_and_scratchpad(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mem_dir = Path(td) / "cust_mem"
            store_day1 = CustomerMemoryStore(mem_dir)
            store_day1.write(
                "Apex Industries",
                preferences={"preferred_carrier": "FedEx Industrial", "credit_tier": "Gold"},
                note="Escalate delays >5 days directly to procurement@apexind.in",
            )

            # Next-day fresh instance recalls preference
            store_day2 = CustomerMemoryStore(mem_dir)
            recalled = store_day2.read("Apex Industries")
            self.assertEqual(recalled["preferences"]["preferred_carrier"], "FedEx Industrial")

            pad = Scratchpad(Path(td) / "notes.md")
            pad.append("Checked 3 delayed Apex orders.")
            self.assertIn("Checked 3 delayed Apex orders", pad.read())


if __name__ == "__main__":
    unittest.main()
