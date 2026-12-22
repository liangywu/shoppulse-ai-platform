"""自建 Agent Harness：觀察 → 規劃（模型）→ 執行（權限 → MCP 工具）→ 回饋，直到完成或碰到上限。

模型只負責「決定下一步」；權限、上限、狀態存檔、審計、可觀測性都由 harness 負責。
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Dict, List

from pydantic import BaseModel

from config.settings import Settings
from src.harness.budget import BudgetExceededError, BudgetTracker
from src.harness.permissions import PermissionDecision, PermissionGuard
from src.harness.state_store import SQLiteStateStore
from src.llm.client import LLMClient, LLMError, mcp_tools_to_openai
from src.mcp_servers.mcp_client import MCPClientManager
from src.monitoring.telemetry import TelemetryManager, TraceRecorder

HARNESS_RULES = """# Harness 規則
- 禁止輸出思考、分析或計畫敘述。你的輸出只能是工具呼叫，或給顧客的最終回覆。
- 繁體中文回覆，簡短（150 字內），引用政策編號 POL-xxx。
- 需要資料就呼叫工具，不編造訂單、政策或金額。已知訂單編號時，同一步同時呼叫 lookup_order 與 search_policy_kb（top_k=2）；search_policy_kb 全程最多呼叫一次。
- 工具結果顯示 blocked_by_governance：不要重試，向顧客說明原因與後續流程。工具錯誤就修正參數。
- 符合退貨條件就直接呼叫 process_refund 退全額（大額也照呼叫，由權限系統攔截審批），不要只告知可申請、不要詢問退款方式。
- 完成時直接輸出最終回覆，不再呼叫工具。"""


# 回饋層：回答中「宣稱已完成的動作」→ 必須成功執行過的工具
CLAIM_CHECKS = [
    ("已退款", "process_refund",
     re.compile(r"已(經)?(為您|幫您)?(完成|辦理|處理|執行)?(了)?退款(?!資格|條件|規定|政策)|退款(已|已經)(完成|成功|處理完|撥款)")),
    ("已建立客訴工單", "create_escalation_ticket",
     re.compile(r"已(經)?(為您|幫您)?(立刻|立即)?(建立|開立|成立|新增|提交|送出)(了)?.{0,12}工單"
                r"|(建立|開立|提交|送出)了.{0,8}工單|工單編號")),
]
MAX_VERIFY_RETRIES = 1


def unsupported_claims(answer: str, executed_tools: List[str]) -> List[tuple[str, str]]:
    """找出回答裡宣稱完成、但沒有成功執行對應工具的動作。"""
    return [(claim, tool) for claim, tool, pattern in CLAIM_CHECKS
            if pattern.search(answer) and tool not in executed_tools]


class AgentRunResult(BaseModel):
    session_id: str
    agent_name: str
    skill_name: str
    final_answer: str
    status: str
    steps_used: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    tools_called: List[str]
    governance_events: List[Dict[str, Any]]


def parse_arguments(raw: str) -> tuple[Dict[str, Any] | None, str | None]:
    """解析模型給的工具參數；格式錯誤時回傳錯誤訊息讓模型自己修正。"""
    try:
        args = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        return None, f"參數不是合法 JSON：{exc}"
    if not isinstance(args, dict):
        return None, "參數必須是 JSON 物件"
    return args, None


class SelfBuiltAgentLoop:
    def __init__(
        self,
        settings: Settings,
        mcp_manager: MCPClientManager,
        state_store: SQLiteStateStore,
        telemetry: TelemetryManager,
        llm: LLMClient | None = None,
    ):
        self.settings = settings
        self.mcp = mcp_manager
        self.state_store = state_store
        self.telemetry = telemetry
        self.llm = llm or LLMClient(settings)
        self.guard = PermissionGuard(refund_approval_threshold_twd=settings.refund_approval_threshold_twd)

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
        trace: TraceRecorder | None = None,
        resume: Dict[str, Any] | None = None,
        checkpoint: Callable[[Dict[str, Any]], None] | None = None,
    ) -> AgentRunResult:
        """resume：從存檔點接續（messages、budget、tools_called、note）；checkpoint：每一步之後呼叫，用來存檔。"""
        step_limit = max_steps_override or self.settings.max_agent_steps
        cost_limit = max_cost_override or self.settings.max_session_cost_usd
        if resume:
            # 從斷點續跑：沿用之前的對話與用量，再給一份新的步數與成本額度
            budget = BudgetTracker(**resume["budget"])
            budget.max_steps = budget.steps_used + step_limit
            budget.max_cost_usd = budget.cost_usd + cost_limit
            messages: List[Dict[str, Any]] = list(resume["messages"])
            if resume.get("note"):
                messages.append({"role": "user", "content": resume["note"]})
            tools_called: List[str] = list(resume.get("tools_called", []))
        else:
            budget = BudgetTracker(
                max_steps=step_limit,
                max_cost_usd=cost_limit,
                price_input_per_1m=self.settings.price_input_per_1m,
                price_output_per_1m=self.settings.price_output_per_1m,
            )
            # 資訊層：harness 共同規則 + 這個 Worker 的 Skill
            messages = [
                {"role": "system", "content": f"{HARNESS_RULES}\n\n# 你的 Skill：{skill_name}\n{skill_instructions}"},
                {"role": "user", "content": user_message},
            ]
            tools_called = []
        tools = mcp_tools_to_openai(self.mcp.all_tools)
        # 同一任務政策只查一次：續跑時若先前已查過也算數，避免重複檢索拖慢 demo
        policy_searched = "search_policy_kb" in tools_called
        governance_events: List[Dict[str, Any]] = []
        pending_actions: List[Dict[str, Any]] = []
        status = "COMPLETED"
        final_answer = ""
        verify_retries = 0

        def save(state: str) -> None:
            if checkpoint:
                checkpoint({"agent_name": agent_name, "skill_name": skill_name, "status": state,
                            "final_answer": final_answer, "messages": messages, "budget": budget.model_dump(),
                            "tools_called": tools_called, "governance_events": governance_events,
                            "pending_actions": pending_actions})

        # 續跑且帶了核准碼：先由 harness 執行「當初被攔下、現在已核准」的動作，再讓模型依結果回覆顧客
        if resume and approval_token:
            for act in resume.get("pending_actions", []):
                verdict = self.guard.authorize(act["tool"], act["args"], approval_token=approval_token)
                self.state_store.append_audit(session_id, agent_name, act["tool"], act["args"],
                                              verdict.risk_level.value, verdict.decision.value, verdict.reason)
                if verdict.decision != PermissionDecision.ALLOW:
                    pending_actions.append(act)
                    result: Dict[str, Any] = {"blocked_by_governance": True, "reason": verdict.reason}
                else:
                    try:
                        result = self.mcp.call_tool(act["tool"], act["args"])
                        tools_called.append(act["tool"])
                        self.telemetry.record_tool_call(act["tool"])
                    except Exception as exc:
                        result = {"error": f"{type(exc).__name__}: {exc}"}
                self.state_store.append_step(session_id, budget.steps_used, agent_name, "APPROVED_ACTION",
                                             {"tool": act["tool"], "args": act["args"], "decision": verdict.decision.value,
                                              "output": result})
                if trace:
                    trace.span(name=f"approved:{act['tool']}", input=act["args"], output=result,
                               metadata={"agent": agent_name, "decision": verdict.decision.value}, latency_ms=0)
                messages.append({"role": "user", "content":
                                 f"[系統通知] 主管已核准，harness 已執行 {act['tool']}，結果："
                                 f"{json.dumps(result, ensure_ascii=False)}。請依這個結果回覆顧客，不要再呼叫一次。"})

        while True:
            try:
                budget.check_before_step()
            except BudgetExceededError as exc:
                status = "BUDGET_EXCEEDED"
                final_answer = f"系統安全防護已中止任務：{exc}"
                self.state_store.append_step(session_id, budget.steps_used + 1, agent_name, "BUDGET_STOP", {"reason": str(exc)})
                self.telemetry.record_governance_event("BUDGET_EXCEEDED")
                break

            # 規劃：問模型下一步。尚未執行任何工具前強制 tool_choice=required，
            # 避免小模型只用文字敘述計畫、不真的呼叫工具（2026-12-22 qwen3:4b 實測）。
            try:
                res = self.llm.chat(messages, tools=tools,
                                    tool_choice="required" if not tools_called else "auto")
            except LLMError as exc:
                status = "LLM_ERROR"
                final_answer = f"AI 模型暫時無法使用，請稍後再試（{exc}）"
                self.state_store.append_step(session_id, budget.steps_used + 1, agent_name, "LLM_ERROR", {"error": str(exc)})
                self.telemetry.record_llm_error()
                break

            step_cost = budget.record_step(res.prompt_tokens, res.completion_tokens)
            self.telemetry.record_llm_call(res.prompt_tokens, res.completion_tokens, res.latency_ms / 1000)
            if trace:
                trace.generation(
                    name=f"{agent_name} step {budget.steps_used}",
                    model=res.model,
                    input=messages[-1],
                    output=res.assistant_message,
                    prompt_tokens=res.prompt_tokens,
                    completion_tokens=res.completion_tokens,
                    latency_ms=res.latency_ms,
                )
            messages.append(res.assistant_message)

            # 沒有工具呼叫＝模型認為完成
            if not res.tool_calls:
                final_answer = res.content.strip()
                if ((not final_answer
                        or (not governance_events
                            and res.completion_tokens >= self.settings.llm_max_tokens))
                        and not unsupported_claims(final_answer, tools_called)
                        and verify_retries < MAX_VERIFY_RETRIES):
                    # 空回覆或只敘述計畫、尚未執行任何工具：不當完成，提醒模型直接行動
                    verify_retries += 1
                    messages.append({"role": "user", "content":
                                     "[harness] 你剛才沒有呼叫任何工具。不要敘述計畫、不要思考過程，"
                                     "現在直接呼叫需要的工具。"})
                    self.state_store.append_step(session_id, budget.steps_used, agent_name, "EMPTY_ANSWER",
                                                 {"completion_tokens": res.completion_tokens},
                                                 cost_usd=step_cost, latency_ms=res.latency_ms)
                    save("RUNNING")
                    continue
                # 回饋層：不相信自我宣告。回答說「已退款／已建立工單」，就要真的有成功執行對應的工具
                unsupported = unsupported_claims(final_answer, tools_called)
                if unsupported:
                    self.telemetry.record_governance_event("UNSUPPORTED_CLAIM")
                    governance_events.append({"tool": ",".join(t for _, t in unsupported), "decision": "UNSUPPORTED_CLAIM",
                                              "risk_level": "VERIFY", "reason": "回答宣稱的動作沒有實際執行"})
                    if verify_retries < MAX_VERIFY_RETRIES:
                        verify_retries += 1
                        feedback = ("[harness 驗證] 你的回答提到「" + "、".join(c for c, _ in unsupported)
                                    + "」，但系統紀錄中沒有成功執行 " + "、".join(t for _, t in unsupported)
                                    + "。若要完成這個動作請呼叫工具；若沒有執行，請改正回答，不要宣稱已完成。")
                        messages.append({"role": "user", "content": feedback})
                        self.state_store.append_step(session_id, budget.steps_used, agent_name, "VERIFY_FAILED",
                                                     {"answer": final_answer, "claims": unsupported},
                                                     cost_usd=step_cost, latency_ms=res.latency_ms)
                        save("RUNNING")
                        continue
                    final_answer += ("\n\n（系統提醒：上述「" + "、".join(c for c, _ in unsupported)
                                     + "」尚未經系統確認執行，請以客服專員後續通知為準。）")
                self.state_store.append_step(
                    session_id, budget.steps_used, agent_name, "FINAL_ANSWER",
                    {"answer": final_answer, "prompt_tokens": res.prompt_tokens, "completion_tokens": res.completion_tokens},
                    cost_usd=step_cost, latency_ms=res.latency_ms,
                )
                break

            # 執行：每個工具呼叫都先過權限
            for call in res.tool_calls:
                t0 = time.perf_counter()
                args, err = parse_arguments(call.arguments_raw)
                if not err and call.name == "search_policy_kb" and policy_searched:
                    # 重複查政策直接攔下（不執行、不寫審計為工具呼叫），請模型用先前結果繼續
                    output = {"already_searched": True,
                              "note": "本任務已查過政策，請用先前 search_policy_kb 的結果（含 POL 編號）繼續，不要再查。"}
                    verdict_value, action = "DEDUPED", "DEDUPED_TOOL_CALL"
                elif err:
                    output: Dict[str, Any] = {"error": err, "raw_arguments": call.arguments_raw[:200]}
                    verdict_value, action = "INVALID_ARGS", "INVALID_ARGS"
                else:
                    verdict = self.guard.authorize(call.name, args, approval_token=approval_token)
                    verdict_value = verdict.decision.value
                    self.state_store.append_audit(
                        session_id, agent_name, call.name, args, verdict.risk_level.value, verdict_value, verdict.reason
                    )
                    if verdict.decision != PermissionDecision.ALLOW:
                        if verdict.decision == PermissionDecision.REQUIRE_APPROVAL:
                            status = "PENDING_APPROVAL"
                            # 記下「等待核准的那個動作」，主管核准後由 harness 原樣執行
                            if {"tool": call.name, "args": args} not in pending_actions:
                                pending_actions.append({"tool": call.name, "args": args})
                        elif status != "PENDING_APPROVAL":
                            status = "BLOCKED"
                        event = {"tool": call.name, "decision": verdict_value, "risk_level": verdict.risk_level.value, "reason": verdict.reason}
                        governance_events.append(event)
                        self.telemetry.record_governance_event(verdict_value)
                        output = {"blocked_by_governance": True, **event}
                        action = f"PERMISSION_{verdict_value}"
                    else:
                        try:
                            output = self.mcp.call_tool(call.name, args)
                        except Exception as exc:  # MCP server 回報錯誤：交還給模型處理
                            output = {"error": f"{type(exc).__name__}: {exc}"}
                        tools_called.append(call.name)
                        if call.name == "search_policy_kb":
                            # 查過一次就不再查（即使失敗）：重查在本機 CPU 上要多花數分鐘，
                            # 失敗時模型應改用其他工具或直接說明無法確認。
                            policy_searched = True
                        self.telemetry.record_tool_call(call.name)
                        action = "MCP_TOOL_CALL"

                text = json.dumps(output, ensure_ascii=False)[: self.settings.max_tool_output_chars]
                messages.append({"role": "tool", "tool_call_id": call.id, "content": text})
                latency_ms = round((time.perf_counter() - t0) * 1000, 1)
                self.state_store.append_step(
                    session_id, budget.steps_used, agent_name, action,
                    {"tool": call.name, "args": args if args is not None else call.arguments_raw, "decision": verdict_value,
                     "recovered_from_text": res.recovered_from_text, "output": output},
                    cost_usd=step_cost, latency_ms=latency_ms,
                )
                if trace:
                    trace.span(name=f"tool:{call.name}", input=args, output=output,
                               metadata={"agent": agent_name, "decision": verdict_value}, latency_ms=latency_ms)
                step_cost = 0.0  # 同一步的多個工具呼叫，成本只記一次
            save("RUNNING")  # 每一步結束都存檔：中斷、超過上限、等待審批後都能續跑

        save(status)
        return AgentRunResult(
            session_id=session_id,
            agent_name=agent_name,
            skill_name=skill_name,
            final_answer=final_answer,
            status=status,
            steps_used=budget.steps_used,
            prompt_tokens=budget.prompt_tokens,
            completion_tokens=budget.completion_tokens,
            cost_usd=budget.cost_usd,
            tools_called=tools_called,
            governance_events=governance_events,
        )
