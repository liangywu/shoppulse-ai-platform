import time
from typing import Any, Dict, List
from pydantic import BaseModel

from config.settings import Settings
from src.harness.budget import BudgetExceededError, BudgetTracker
from src.harness.permissions import PermissionDecision, PermissionGuard
from src.harness.state_store import SQLiteStateStore
from src.llm.client import HybridLLMClient
from src.mcp_servers.mcp_client import MCPClientManager
from src.monitoring.telemetry import TelemetryManager


class AgentRunResult(BaseModel):
    session_id: str
    agent_name: str
    skill_name: str
    final_answer: str
    status: str
    steps_used: int
    cost_usd: float
    tools_called: List[str]
    governance_events: List[Dict[str, Any]]


class SelfBuiltAgentLoop:
    def __init__(
        self,
        settings: Settings,
        mcp_manager: MCPClientManager,
        state_store: SQLiteStateStore,
        telemetry: TelemetryManager,
    ):
        self.settings = settings
        self.mcp = mcp_manager
        self.state_store = state_store
        self.telemetry = telemetry
        self.llm = HybridLLMClient(settings)
        self.guard = PermissionGuard(
            refund_approval_threshold_twd=settings.refund_approval_threshold_twd
        )

    def run(
        self,
        session_id: str,
        agent_name: str,
        skill_name: str,
        skill_instructions: str,
        user_message: str,
        approval_token: str | None = None,
        max_steps_override: int | None = None,
        max_cost_override: float | None = None,
    ) -> AgentRunResult:
        budget = BudgetTracker(
            max_steps=max_steps_override or self.settings.max_agent_steps,
            max_cost_usd=max_cost_override or self.settings.max_session_cost_usd,
        )
        observations: List[Dict[str, Any]] = []
        tools_called: List[str] = []
        governance_events: List[Dict[str, Any]] = []
        status = "COMPLETED"
        final_answer = ""

        while True:
            t0 = time.perf_counter()
            try:
                budget.check_before_step()
            except BudgetExceededError as exc:
                status = "BUDGET_EXCEEDED"
                final_answer = f"系統安全防護已中止任務：{exc}"
                self.state_store.append_step(
                    session_id=session_id,
                    step_num=budget.steps_used + 1,
                    agent_name=agent_name,
                    action_type="BUDGET_STOP",
                    detail={"reason": str(exc)},
                )
                self.telemetry.record_governance_event("BUDGET_EXCEEDED")
                break

            decision = self.llm.decide_next_action(
                agent_name=agent_name,
                skill_instructions=skill_instructions,
                user_message=user_message,
                tool_schemas=self.mcp.all_tools,
                observations=observations,
            )
            step_cost = budget.record_step(decision.prompt_tokens, decision.completion_tokens)
            latency_ms = round((time.perf_counter() - t0) * 1000, 2)

            if decision.action == "final_answer" or not decision.tool_name:
                final_answer = decision.final_answer or ""
                self.state_store.append_step(
                    session_id=session_id,
                    step_num=budget.steps_used,
                    agent_name=agent_name,
                    action_type="FINAL_ANSWER",
                    detail={"thought": decision.thought, "answer": final_answer},
                    cost_usd=step_cost,
                    latency_ms=latency_ms,
                )
                break

            tool_name = decision.tool_name
            tool_args = decision.tool_args
            verdict = self.guard.authorize(tool_name, tool_args, approval_token=approval_token)

            self.state_store.append_audit(
                session_id=session_id,
                agent_name=agent_name,
                tool_name=tool_name,
                arguments=tool_args,
                risk_level=verdict.risk_level.value,
                decision=verdict.decision.value,
                reason=verdict.reason,
            )

            if verdict.decision != PermissionDecision.ALLOW:
                status = (
                    "PENDING_APPROVAL"
                    if verdict.decision == PermissionDecision.REQUIRE_APPROVAL
                    else "BLOCKED"
                )
                gov_event = {
                    "tool": tool_name,
                    "decision": verdict.decision.value,
                    "risk_level": verdict.risk_level.value,
                    "reason": verdict.reason,
                }
                governance_events.append(gov_event)
                self.telemetry.record_governance_event(verdict.decision.value)
                observations.append({
                    "tool": tool_name,
                    "args": tool_args,
                    "output": {
                        "blocked_by_governance": True,
                        "decision": verdict.decision.value,
                        "reason": verdict.reason,
                    },
                })
                self.state_store.append_step(
                    session_id=session_id,
                    step_num=budget.steps_used,
                    agent_name=agent_name,
                    action_type=f"PERMISSION_{verdict.decision.value}",
                    detail={"thought": decision.thought, **gov_event},
                    cost_usd=step_cost,
                    latency_ms=latency_ms,
                )
                continue

            tool_output = self.mcp.call_tool(tool_name, tool_args)
            tools_called.append(tool_name)
            observations.append({"tool": tool_name, "args": tool_args, "output": tool_output})
            self.telemetry.record_tool_call(tool_name)

            self.state_store.append_step(
                session_id=session_id,
                step_num=budget.steps_used,
                agent_name=agent_name,
                action_type="MCP_TOOL_CALL",
                detail={
                    "thought": decision.thought,
                    "tool": tool_name,
                    "args": tool_args,
                    "output": tool_output,
                },
                cost_usd=step_cost,
                latency_ms=latency_ms,
            )

        return AgentRunResult(
            session_id=session_id,
            agent_name=agent_name,
            skill_name=skill_name,
            final_answer=final_answer,
            status=status,
            steps_used=budget.steps_used,
            cost_usd=budget.cost_usd,
            tools_called=tools_called,
            governance_events=governance_events,
        )
