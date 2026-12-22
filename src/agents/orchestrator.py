"""Multi-Agent Orchestrator：由 LLM 判斷這個請求要交給哪些 Worker，再依序執行。

- OrderSupportWorker：訂單、退換貨、折扣、政策查詢（Skill：order_support_v1 / v2 / …）
- ComplaintEscalationWorker：客訴安撫、補償與升級工單（Skill：complaint_triage）

路由由模型以 JSON 輸出；模型失敗或輸出不合法時，改用關鍵字規則並在狀態紀錄寫明「ROUTE_FALLBACK」。
每個 Worker 每一步都存檔（checkpoint），等待主管核准或超過上限的任務可以用 resume_session() 從斷點續跑。
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List

from pydantic import BaseModel

from config.settings import Settings
from skills.skill_loader import load_skill
from src.harness.agent_loop import AgentRunResult, SelfBuiltAgentLoop
from src.harness.guardrails import check_input
from src.harness.state_store import SQLiteStateStore
from src.llm.client import LLMClient, LLMError
from src.mcp_servers.mcp_client import MCPClientManager
from src.monitoring.telemetry import TelemetryManager, TraceRecorder

WORKERS = {
    "OrderSupportWorker": "處理訂單查詢、退貨退款、折扣計算、運費與各項政策問題。",
    "ComplaintEscalationWorker": "處理顧客抱怨與情緒不滿、商品破損、嚴重延遲：安撫、補償折價券、建立客訴升級工單。",
}

ROUTER_PROMPT = """你是 Orchestrator，把顧客訊息分派給 Worker：
{workers}
一般問題只派 OrderSupportWorker；明顯不滿、破損或要求補償派 ComplaintEscalationWorker；兩者都有就都派（OrderSupportWorker 在前）。
只輸出 JSON：{{"workers": ["名稱"], "reason": "一句話"}}"""

COMPLAINT_KEYWORDS = ["生氣", "太扯", "爛", "客訴", "破損", "破掉", "摔碎", "延遲", "投訴", "賠償", "補償"]
RESUMABLE = {"PENDING_APPROVAL", "BUDGET_EXCEEDED", "LLM_ERROR", "BLOCKED"}

CONTINUE_NOTE = "[系統通知] 系統已恢復並提高步數上限，請從上次中斷的地方繼續完成任務。"


class ResumeError(ValueError):
    pass


class OrchestrationResponse(BaseModel):
    session_id: str
    routed_workers: List[str]
    routing_method: str
    routing_reason: str
    support_skill_used: str
    status: str
    final_answer: str
    total_steps: int
    prompt_tokens: int
    completion_tokens: int
    total_cost_usd: float
    tools_called: List[str]
    governance_events: List[Dict[str, Any]]
    guardrail: Dict[str, Any]
    resumed: bool
    worker_results: List[Dict[str, Any]]
    latency_ms: float


class MultiAgentOrchestrator:
    def __init__(
        self,
        settings: Settings,
        mcp_manager: MCPClientManager,
        state_store: SQLiteStateStore,
        telemetry: TelemetryManager,
        llm: LLMClient | None = None,
    ):
        self.settings = settings
        self.state_store = state_store
        self.telemetry = telemetry
        self.llm = llm or LLMClient(settings)
        self.loop = SelfBuiltAgentLoop(settings, mcp_manager, state_store, telemetry, llm=self.llm)

    # ---------- 路由 ----------
    def plan_workers(self, user_message: str) -> tuple[List[str], str, str, int, int]:
        """回傳 (workers, 方法, 理由, prompt_tokens, completion_tokens)。"""
        # 快速路徑：沒有客訴關鍵字的一般訂單/政策問題確定只派 OrderSupportWorker，
        # 不必多花一次 LLM 路由呼叫（本機 CPU 每多一次呼叫就多等一輪）。
        # 有客訴訊號時仍由 LLM 判斷派一個還是兩個 Worker。
        if not any(k in user_message for k in COMPLAINT_KEYWORDS):
            return ["OrderSupportWorker"], "KEYWORD_FAST_PATH", "無客訴關鍵字，一般訂單/政策問題", 0, 0
        workers_desc = "\n".join(f"- {k}：{v}" for k, v in WORKERS.items())
        try:
            data, res = self.llm.chat_json(ROUTER_PROMPT.format(workers=workers_desc), user_message)
            picked = list(dict.fromkeys(w for w in data.get("workers", []) if w in WORKERS))
            if picked:
                if "OrderSupportWorker" in picked:
                    picked.remove("OrderSupportWorker")
                    picked.insert(0, "OrderSupportWorker")
                return picked, "LLM", str(data.get("reason", "")), res.prompt_tokens, res.completion_tokens
            reason = f"模型輸出沒有合法的 Worker 名稱：{data}"
        except LLMError as exc:
            reason = f"路由模型失敗：{exc}"
        workers = ["OrderSupportWorker"]
        if any(k in user_message for k in COMPLAINT_KEYWORDS):
            workers.append("ComplaintEscalationWorker")
        return workers, "KEYWORD_FALLBACK", reason, 0, 0

    # ---------- 新請求 ----------
    def handle_request(
        self,
        user_message: str,
        session_id: str | None = None,
        support_skill_name: str | None = None,
        approval_token: str | None = None,
        max_steps_override: int | None = None,
        complaint_skill_name: str = "complaint_triage",
    ) -> OrchestrationResponse:
        t0 = time.perf_counter()
        sid = session_id or f"SES-{uuid.uuid4().hex[:8].upper()}"
        skill_ver = support_skill_name or self.settings.active_support_skill

        # 護欄：個資先遮罩（之後模型、資料庫、Langfuse 都只看到遮罩後的文字），可疑的注入語句記錄下來
        guard = check_input(user_message)
        message = guard.text
        guard_info = {"pii_masked": guard.pii_found, "injection_suspected": guard.injection_suspected,
                      "injection_match": guard.injection_match}
        self.state_store.upsert_session(sid, message, skill_ver, "RUNNING")
        if guard.pii_found or guard.injection_suspected:
            self.state_store.append_step(sid, 0, "Guardrail", "GUARDRAIL", guard_info)
            if guard.injection_suspected:
                self.telemetry.record_governance_event("INJECTION_SUSPECTED")

        trace = self.telemetry.new_trace(sid, message)
        workers, method, reason, r_pt, r_ct = self.plan_workers(message)
        self.state_store.append_step(
            sid, 0, "Orchestrator", "ROUTE_FALLBACK" if method == "KEYWORD_FALLBACK" else "ROUTE_PLAN",
            {"routed_workers": workers, "method": method, "reason": reason, "support_skill": skill_ver},
        )
        if trace:
            trace.span("orchestrator:route", input=message, output={"workers": workers, "reason": reason},
                       metadata={"method": method}, latency_ms=0)

        results: List[AgentRunResult] = []
        for idx, worker in enumerate(workers):
            skill = load_skill(skill_ver if worker == "OrderSupportWorker" else complaint_skill_name)
            results.append(self.loop.run(
                session_id=sid, agent_name=worker, skill_name=skill.name, skill_instructions=skill.instructions,
                user_message=message, approval_token=approval_token, max_steps_override=max_steps_override,
                trace=trace, checkpoint=lambda st, i=idx: self.state_store.save_checkpoint(sid, i, st),
            ))
        router_cost = (r_pt * self.settings.price_input_per_1m + r_ct * self.settings.price_output_per_1m) / 1_000_000
        return self._finish(sid, message, skill_ver, workers, method, reason, results, r_pt, r_ct, router_cost,
                            guard_info, trace, t0, resumed=False)

    # ---------- 從斷點續跑 ----------
    def resume_session(
        self,
        session_id: str,
        approval_token: str | None = None,
        max_steps_override: int | None = None,
    ) -> OrchestrationResponse:
        """主管核准後（或提高上限後）接續同一個 session：已完成的 Worker 沿用結果，其餘從存檔點繼續。"""
        t0 = time.perf_counter()
        session = self.state_store.get_session(session_id)
        if not session:
            raise ResumeError(f"找不到 session {session_id}")
        if session["status"] not in RESUMABLE:
            raise ResumeError(f"session 狀態是 {session['status']}，不需要續跑")
        checkpoints = self.state_store.load_checkpoints(session_id)
        if not checkpoints:
            raise ResumeError("這個 session 沒有存檔點")

        message, skill_ver = session["user_message"], session["skill_version"]
        trace = self.telemetry.new_trace(session_id, f"[resume] {message}")
        self.state_store.append_step(session_id, 0, "Orchestrator", "RESUME",
                                     {"approval_token_provided": bool(approval_token), "from_status": session["status"]})
        results: List[AgentRunResult] = []
        for idx, cp in enumerate(checkpoints):
            if cp["status"] == "COMPLETED":  # 已完成的 Worker 不重跑，沿用結果
                results.append(AgentRunResult(
                    session_id=session_id, agent_name=cp["agent_name"], skill_name=cp["skill_name"],
                    final_answer=cp["final_answer"], status="COMPLETED", steps_used=0, prompt_tokens=0,
                    completion_tokens=0, cost_usd=0.0, tools_called=cp["tools_called"], governance_events=[],
                ))
                continue
            skill = load_skill(cp["skill_name"])
            # 有核准碼且有等待核准的動作：harness 會先執行該動作並告知模型結果；其他情況提醒模型繼續
            cp["note"] = None if (approval_token and cp.get("pending_actions")) else CONTINUE_NOTE
            results.append(self.loop.run(
                session_id=session_id, agent_name=cp["agent_name"], skill_name=cp["skill_name"],
                skill_instructions=skill.instructions, user_message=message, approval_token=approval_token,
                max_steps_override=max_steps_override, trace=trace, resume=cp,
                checkpoint=lambda st, i=idx: self.state_store.save_checkpoint(session_id, i, st),
            ))
        workers = [cp["agent_name"] for cp in checkpoints]
        return self._finish(session_id, message, skill_ver, workers, "RESUME", "從存檔點續跑", results, 0, 0, 0.0,
                            {}, trace, t0, resumed=True)

    # ---------- 共用收尾 ----------
    def _finish(self, sid: str, message: str, skill_ver: str, workers: List[str], method: str, reason: str,
                results: List[AgentRunResult], r_pt: int, r_ct: int, router_cost: float,
                guard_info: Dict[str, Any], trace: TraceRecorder | None, t0: float, resumed: bool) -> OrchestrationResponse:
        statuses = [r.status for r in results]
        final_status = next(
            (s for s in ("LLM_ERROR", "BUDGET_EXCEEDED", "PENDING_APPROVAL", "BLOCKED") if s in statuses), "COMPLETED"
        )
        combined = "\n\n".join(r.final_answer for r in results if r.final_answer)
        prompt_tokens = r_pt + sum(r.prompt_tokens for r in results)
        completion_tokens = r_ct + sum(r.completion_tokens for r in results)
        total_cost = round(router_cost + sum(r.cost_usd for r in results), 8)
        total_steps = sum(r.steps_used for r in results)
        tools = [t for r in results for t in r.tools_called]
        gov = [g for r in results for g in r.governance_events]
        latency_sec = time.perf_counter() - t0

        self.state_store.upsert_session(sid, message, skill_ver, final_status, total_steps, total_cost, combined)
        self.telemetry.record_request(final_status, skill_ver, latency_sec, total_cost)
        if trace:
            trace.finish(output={"answer": combined}, metadata={
                "status": final_status, "workers": workers, "routing": method, "skill": skill_ver,
                "tools_called": tools, "governance_events": gov, "cost_usd": total_cost,
                "guardrail": guard_info, "resumed": resumed,
            })
            self.telemetry.flush_trace(trace)

        return OrchestrationResponse(
            session_id=sid, routed_workers=workers, routing_method=method, routing_reason=reason,
            support_skill_used=skill_ver, status=final_status, final_answer=combined, total_steps=total_steps,
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, total_cost_usd=total_cost,
            tools_called=tools, governance_events=gov, guardrail=guard_info, resumed=resumed,
            worker_results=[r.model_dump() for r in results], latency_ms=round(latency_sec * 1000, 1),
        )
