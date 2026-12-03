import time
import uuid
from typing import Any, Dict, List
from pydantic import BaseModel

from config.settings import Settings
from skills.skill_loader import load_skill
from src.harness.agent_loop import AgentRunResult, SelfBuiltAgentLoop
from src.harness.state_store import SQLiteStateStore
from src.mcp_servers.mcp_client import MCPClientManager
from src.monitoring.telemetry import TelemetryManager


class OrchestrationResponse(BaseModel):
    session_id: str
    routed_workers: List[str]
    support_skill_used: str
    status: str
    final_answer: str
    total_steps: int
    total_cost_usd: float
    tools_called: List[str]
    governance_events: List[Dict[str, Any]]
    latency_ms: float


class MultiAgentOrchestrator:
    COMPLAINT_KEYWORDS = ["生氣", "太扯", "爛", "客訴", "破損", "破掉", "摔碎", "延遲", "投訴", "賠償", "補償"]
    SUPPORT_KEYWORDS = ["退貨", "退款", "退掉", "折扣", "打折", "幾折", "運費", "免運", "政策", "訂單", "ORD-"]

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
        self.loop = SelfBuiltAgentLoop(settings, mcp_manager, state_store, telemetry)

    def plan_workers(self, user_message: str) -> List[str]:
        has_complaint = any(k in user_message for k in self.COMPLAINT_KEYWORDS)
        has_support = any(k in user_message for k in self.SUPPORT_KEYWORDS)
        if has_complaint and has_support:
            return ["OrderSupportWorker", "ComplaintEscalationWorker"]
        if has_complaint:
            return ["ComplaintEscalationWorker"]
        return ["OrderSupportWorker"]

    def handle_request(
        self,
        user_message: str,
        session_id: str | None = None,
        support_skill_name: str | None = None,
        approval_token: str | None = None,
        max_steps_override: int | None = None,
    ) -> OrchestrationResponse:
        t0 = time.perf_counter()
        sid = session_id or f"SES-{uuid.uuid4().hex[:8].upper()}"
        skill_ver = support_skill_name or self.settings.active_support_skill
        workers = self.plan_workers(user_message)

        self.state_store.upsert_session(
            session_id=sid,
            user_message=user_message,
            skill_version=skill_ver,
            status="RUNNING",
        )
        self.state_store.append_step(
            session_id=sid,
            step_num=0,
            agent_name="Orchestrator",
            action_type="ROUTE_PLAN",
            detail={"routed_workers": workers, "support_skill": skill_ver},
        )

        worker_results: List[AgentRunResult] = []
        for worker_name in workers:
            if worker_name == "OrderSupportWorker":
                skill = load_skill(skill_ver)
            else:
                skill = load_skill("complaint_triage")

            res = self.loop.run(
                session_id=sid,
                agent_name=worker_name,
                skill_name=skill.name,
                skill_instructions=skill.instructions,
                user_message=user_message,
                approval_token=approval_token,
                max_steps_override=max_steps_override,
            )
            worker_results.append(res)

        combined_answer = "\n\n".join(r.final_answer for r in worker_results if r.final_answer)
        total_steps = sum(r.steps_used for r in worker_results)
        total_cost = round(sum(r.cost_usd for r in worker_results), 6)
        all_tools = [t for r in worker_results for t in r.tools_called]
        all_gov = [g for r in worker_results for g in r.governance_events]

        statuses = [r.status for r in worker_results]
        if "BUDGET_EXCEEDED" in statuses:
            final_status = "BUDGET_EXCEEDED"
        elif "PENDING_APPROVAL" in statuses:
            final_status = "PENDING_APPROVAL"
        elif "BLOCKED" in statuses:
            final_status = "BLOCKED"
        else:
            final_status = "COMPLETED"

        latency_sec = time.perf_counter() - t0
        latency_ms = round(latency_sec * 1000, 2)

        self.state_store.upsert_session(
            session_id=sid,
            user_message=user_message,
            skill_version=skill_ver,
            status=final_status,
            total_steps=total_steps,
            total_cost_usd=total_cost,
            final_answer=combined_answer,
        )
        self.telemetry.record_request(
            status=final_status, skill=skill_ver, latency_sec=latency_sec, cost_usd=total_cost
        )
        self.telemetry.emit_langfuse_trace(
            session_id=sid,
            user_message=user_message,
            final_answer=combined_answer,
            metadata={
                "routed_workers": workers,
                "support_skill": skill_ver,
                "status": final_status,
                "total_steps": total_steps,
                "total_cost_usd": total_cost,
                "tools_called": all_tools,
                "governance_events": all_gov,
            },
        )

        return OrchestrationResponse(
            session_id=sid,
            routed_workers=workers,
            support_skill_used=skill_ver,
            status=final_status,
            final_answer=combined_answer,
            total_steps=total_steps,
            total_cost_usd=total_cost,
            tools_called=all_tools,
            governance_events=all_gov,
            latency_ms=latency_ms,
        )
