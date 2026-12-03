"""Harness runner integrating PermissionsEngine, HookManager, SkillsLoader, and DurableEventLog."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from desk.config import DeskConfig, ROOT_DIR
from desk.harness.event_log import DurableEventLog
from desk.harness.hooks import HookContext, HookManager
from desk.harness.permissions import PermissionMode, PermissionsEngine
from desk.harness.skills import SkillsLoader


class HarnessRunner:
    def __init__(
        self,
        *,
        mode: PermissionMode = "ask-on-write",
        sessions_dir: Path | None = None,
        skills_dir: Path | None = None,
        agents_md_path: Path | None = None,
        approval_callback: Callable[[str, dict[str, Any]], bool] | None = None,
    ) -> None:
        cfg = DeskConfig.from_env()
        self.sessions_dir = sessions_dir or cfg.sessions_dir
        self.permissions = PermissionsEngine(mode=mode)
        self.hooks = HookManager(audit_log_path=self.sessions_dir / "audit.jsonl")
        self.hooks.register_default_hooks()
        self.skills = SkillsLoader(
            skills_dir=skills_dir or (ROOT_DIR / "skills"),
            agents_md_path=agents_md_path or (ROOT_DIR / "AGENTS.md"),
        )
        self.approval_callback = approval_callback

    def execute_guarded_step(
        self,
        log: DurableEventLog,
        step: int,
        tool_name: str,
        args: dict[str, Any],
        executor: Callable[[str, dict[str, Any]], Any],
        *,
        user_prompt: str = "",
        trace: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        perm = self.permissions.evaluate(tool_name, args, user_prompt=user_prompt)
        if perm.decision == "deny":
            out = {"ok": False, "blocked": True, "reason": perm.reason}
            log.append("permission_denied", {"step": step, "tool": tool_name, "reason": perm.reason})
            return out
        if perm.decision == "ask":
            if self.approval_callback is None:
                out = {"ok": False, "needs_approval": True, "reason": perm.reason}
                log.append("approval_required", {"step": step, "tool": tool_name, "reason": perm.reason})
                return out
            approved = self.approval_callback(tool_name, args)
            if not approved:
                out = {"ok": False, "blocked": True, "reason": "User/manager rejected action."}
                log.append("approval_rejected", {"step": step, "tool": tool_name})
                return out

        ctx = HookContext(tool_name=tool_name, arguments=args, trace=trace or [])
        ok, hook_msg = self.hooks.run_pre_tool(ctx)
        if not ok:
            return {"ok": False, "blocked": True, "reason": hook_msg}

        res = executor(tool_name, args)
        ctx.result = res
        self.hooks.run_post_tool(ctx)
        log.append("tool_result", {"step": step, "tool": tool_name, "result": str(res)[:300]})
        log.append("step_completed", {"step": step})
        succeeded = res.get("ok", True) if isinstance(res, dict) else getattr(res, "ok", True)
        return {"ok": succeeded, "result": res, "reason": getattr(res, "error", None)}

    def run_plan(
        self,
        session_id: str,
        goal: str,
        steps_plan: list[tuple[str, dict[str, Any]]],
        executor: Callable[[str, dict[str, Any]], Any],
        *,
        crash_after_step: int | None = None,
    ) -> dict[str, Any]:
        """Run a multi-step plan with JSONL logging; supports resuming after simulated kill -9."""
        log = DurableEventLog(session_id, self.sessions_dir)
        if not log.path.exists() or not log.read_events():
            log.append("run_started", {"goal": goal, "total_steps": len(steps_plan)})
            start_idx = 0
        else:
            state = log.reconstruct_state()
            if state["finished"]:
                return {"session_id": session_id, "resumed": True, "already_finished": True, "state": state}
            start_idx = state["last_completed_step"]

        trace: list[dict[str, Any]] = []
        outputs: list[dict[str, Any]] = []
        for idx in range(start_idx, len(steps_plan)):
            step_num = idx + 1
            tool_name, args = steps_plan[idx]
            out = self.execute_guarded_step(
                log, step_num, tool_name, args, executor, user_prompt=goal, trace=trace
            )
            trace.append({"tool_name": tool_name, "ok": out.get("ok")})
            outputs.append(out)
            if not out.get("ok"):
                log.append("run_stopped", {"step": step_num, "reason": out.get("reason")})
                return {"session_id": session_id, "outputs": outputs, "stop_ok": False, "resumed_from_step": start_idx}
            if crash_after_step is not None and step_num == crash_after_step:
                raise RuntimeError(f"Simulated kill -9 crash after step {step_num}")

        stop_ok, stop_msg = self.hooks.run_on_stop(trace)
        log.append("run_finished" if stop_ok else "run_stopped", {"answer": f"Completed {len(steps_plan)} steps", "stop_ok": stop_ok, "stop_msg": stop_msg})
        return {"session_id": session_id, "resumed_from_step": start_idx, "outputs": outputs, "stop_ok": stop_ok}
