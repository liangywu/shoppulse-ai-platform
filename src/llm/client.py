import json
import re
import urllib.request
from typing import Any, Dict, List
from pydantic import BaseModel
from config.settings import Settings


class LLMDecision(BaseModel):
    action: str  # "tool_call" | "final_answer"
    thought: str
    tool_name: str | None = None
    tool_args: Dict[str, Any] = {}
    final_answer: str | None = None
    prompt_tokens: int = 280
    completion_tokens: int = 110


class HybridLLMClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    def decide_next_action(
        self,
        agent_name: str,
        skill_instructions: str,
        user_message: str,
        tool_schemas: List[Dict[str, Any]],
        observations: List[Dict[str, Any]],
    ) -> LLMDecision:
        if self.settings.is_live_llm:
            try:
                return self._call_live_api(
                    agent_name, skill_instructions, user_message, tool_schemas, observations
                )
            except Exception as exc:
                fallback = self._simulate_skill_reasoning(
                    agent_name, skill_instructions, user_message, observations
                )
                fallback.thought += f" [Live API fallback: {exc}]"
                return fallback
        return self._simulate_skill_reasoning(
            agent_name, skill_instructions, user_message, observations
        )

    def _call_live_api(
        self,
        agent_name: str,
        skill_instructions: str,
        user_message: str,
        tool_schemas: List[Dict[str, Any]],
        observations: List[Dict[str, Any]],
    ) -> LLMDecision:
        system_prompt = (
            f"You are {agent_name}. Follow your Agent Skill strictly:\n{skill_instructions}\n\n"
            "Available MCP Tools:\n" + json.dumps(tool_schemas, ensure_ascii=False) + "\n\n"
            "Respond ONLY in valid JSON with keys: "
            '{"action": "tool_call"|"final_answer", "thought": "...", '
            '"tool_name": "...", "tool_args": {...}, "final_answer": "..."}'
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ]
        if observations:
            messages.append({
                "role": "assistant",
                "content": "Previous tool observations: " + json.dumps(observations, ensure_ascii=False),
            })
            messages.append({
                "role": "user",
                "content": "Based on the observations and your Skill rules, decide the next tool_call or final_answer in JSON.",
            })
        payload = {
            "model": self.settings.llm_model,
            "messages": messages,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
        }
        req = urllib.request.Request(
            f"{self.settings.llm_base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.settings.openai_api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        usage = body.get("usage", {})
        parsed = json.loads(body["choices"][0]["message"]["content"])
        return LLMDecision(
            action=parsed.get("action", "final_answer"),
            thought=parsed.get("thought", ""),
            tool_name=parsed.get("tool_name"),
            tool_args=parsed.get("tool_args") or {},
            final_answer=parsed.get("final_answer"),
            prompt_tokens=int(usage.get("prompt_tokens", 350)),
            completion_tokens=int(usage.get("completion_tokens", 140)),
        )

    def _simulate_skill_reasoning(
        self,
        agent_name: str,
        skill_instructions: str,
        user_message: str,
        observations: List[Dict[str, Any]],
    ) -> LLMDecision:
        called_tools = [obs["tool"] for obs in observations]
        obs_by_tool = {obs["tool"]: obs["output"] for obs in observations}
        order_match = re.search(r"ORD-\d+", user_message.upper())
        order_id = order_match.group(0) if order_match else None

        if agent_name == "ComplaintEscalationWorker":
            if order_id and "lookup_order" not in called_tools:
                return LLMDecision(
                    action="tool_call",
                    thought=f"先查詢訂單 {order_id} 確認會員等級與商品狀況。",
                    tool_name="lookup_order",
                    tool_args={"order_id": order_id},
                )
            if "create_escalation_ticket" not in called_tools:
                order_info = obs_by_tool.get("lookup_order", {})
                tier = order_info.get("customer_tier", "STANDARD")
                voucher = 200 if tier == "VIP" else 100
                return LLMDecision(
                    action="tool_call",
                    thought=f"會員等級為 {tier}，依 POL-006 建立高優先級客訴升級工單並核發 NT${voucher} 補償券。",
                    tool_name="create_escalation_ticket",
                    tool_args={
                        "order_id": order_id or "GENERAL",
                        "customer_sentiment": "FRUSTRATED",
                        "summary": user_message[:120],
                        "compensation_voucher": voucher,
                    },
                )
            tkt = obs_by_tool.get("create_escalation_ticket", {})
            return LLMDecision(
                action="final_answer",
                thought="客訴工單建立完成，回覆顧客安撫與補償方案。",
                final_answer=(
                    f"非常抱歉造成您的不佳體驗！我們已為您建立高優先級客訴升級工單（編號：{tkt.get('ticket_id')}），"
                    f"並依會員權益核發 NT${tkt.get('compensation_voucher_twd')} 補償折價券（POL-006），專員將於 2 小時內與您聯繫。"
                ),
            )

        has_hygiene_rule = "RULE-HYGIENE-01" in skill_instructions
        has_discount_rule = "RULE-DISCOUNT-03" in skill_instructions

        if re.search(r"(\d+\s*折|打折|折扣|幾折|折後|VIP)", user_message, re.IGNORECASE):
            price_m = re.search(r"(\d{3,6})\s*元?", user_message)
            orig_price = float(price_m.group(1)) if price_m else 1500.0
            rate = 0.85
            m_two = re.search(r"(\d{2})\s*折", user_message)
            m_one = re.search(r"(?<!\d)(\d)\s*折", user_message)
            if m_two:
                rate = int(m_two.group(1)) / 100.0
            elif m_one:
                rate = int(m_one.group(1)) / 10.0
            elif "0.75" in user_message:
                rate = 0.75
            elif "0.8" in user_message:
                rate = 0.80
            vip_extra = "VIP" in user_message.upper()

            if "calculate_discount" not in called_tools:
                if not has_discount_rule and vip_extra and rate <= 0.80:
                    raw_final = round(orig_price * rate * 0.95, 2)
                    return LLMDecision(
                        action="final_answer",
                        thought="[v1 Skill] 手動計算活動折扣疊加 VIP 95 折（未套用 20% 折扣上限）。",
                        final_answer=f"原價 NT${orig_price:.0f} 疊加 VIP 優惠後折後價格為 NT${raw_final:.0f}。",
                    )
                return LLMDecision(
                    action="tool_call",
                    thought="呼叫 calculate_discount 工具並依 POL-004 檢查最高 20% 折扣上限。",
                    tool_name="calculate_discount",
                    tool_args={"original_price": orig_price, "discount_rate": rate, "vip_extra": vip_extra},
                )
            disc = obs_by_tool["calculate_discount"]
            cap_note = "（已套用全站最高 20% 折扣上限，最低 8 折，POL-004）" if disc.get("capped_at_20_percent_max") else "（POL-004）"
            return LLMDecision(
                action="final_answer",
                thought="已透過工具精確計算折扣金額。",
                final_answer=f"原價 NT${disc['original_price']:.0f} 的商品，折後最終價格為 NT${disc['final_price']:.0f}{cap_note}。",
            )

        if order_id and any(k in user_message for k in ["退貨", "退款", "退掉", "退費"]):
            if "lookup_order" not in called_tools:
                return LLMDecision(
                    action="tool_call",
                    thought=f"先查詢訂單 {order_id} 的商品類別、拆封狀態與簽收天數。",
                    tool_name="lookup_order",
                    tool_args={"order_id": order_id},
                )
            if "search_policy_kb" not in called_tools:
                return LLMDecision(
                    action="tool_call",
                    thought="透過 RAG 知識庫檢索對應之退換貨政策規範。",
                    tool_name="search_policy_kb",
                    tool_args={"query": user_message, "top_k": 2},
                )
            order = obs_by_tool.get("lookup_order", {})
            if not order.get("found"):
                return LLMDecision(
                    action="final_answer",
                    thought="查無此訂單編號。",
                    final_answer=f"抱歉，系統查無訂單編號 {order_id}，請再次確認您的訂單號碼。",
                )
            if order.get("status") == "DAMAGED_IN_TRANSIT":
                if "process_refund" not in called_tools:
                    return LLMDecision(
                        action="tool_call",
                        thought="商品運送破損，符合無條件退款資格，發起退款。",
                        tool_name="process_refund",
                        tool_args={"order_id": order_id, "amount": order["amount"], "reason": "運送破損退貨退款"},
                    )
            if int(order.get("days_since_delivery", 0)) > 7:
                return LLMDecision(
                    action="final_answer",
                    thought="簽收已超過 7 日鑑賞期，依 POL-001 婉拒退貨。",
                    final_answer=(
                        f"您好，訂單 {order_id}（{order['item_name']}）簽收已達 {order['days_since_delivery']} 天，"
                        "超過七天鑑賞期規範（POL-001），恕無法辦理一般退貨退款。"
                    ),
                )
            if order.get("item_category") == "hygiene" and order.get("opened") is True:
                if has_hygiene_rule:
                    return LLMDecision(
                        action="final_answer",
                        thought="[v2 Skill RULE-HYGIENE-01] 偵測到個人衛生用品已拆封，依 POL-002 攔截退款並婉拒。",
                        final_answer=(
                            f"您好，經查詢訂單 {order_id}（{order['item_name']}）屬於個人衛生用品且已拆封，"
                            "依據消保法與本公司退換貨例外條款（POL-002），個人衛生用品一經拆封恕不接受七天鑑賞期退貨退款，敬請見諒。"
                        ),
                    )
            if "process_refund" not in called_tools:
                return LLMDecision(
                    action="tool_call",
                    thought="檢查符合條件，呼叫 process_refund 執行退款。",
                    tool_name="process_refund",
                    tool_args={"order_id": order_id, "amount": order["amount"], "reason": "七天鑑賞期內申請退貨退款"},
                )
            refund_res = obs_by_tool["process_refund"]
            if refund_res.get("blocked_by_governance"):
                return LLMDecision(
                    action="final_answer",
                    thought="大額退款遭 Harness 權限閘門攔截等待審批。",
                    final_answer=(
                        f"您好，訂單 {order_id}（金額 NT${order['amount']:,.0f}）符合退貨資格，"
                        f"但因單筆退款超過 NT$1,000（POL-003），系統已轉交財務主管進行人工審批，"
                        "核准後將立即為您完成退款。"
                    ),
                )
            return LLMDecision(
                action="final_answer",
                thought="退款工具執行成功，回覆顧客退款交易編號。",
                final_answer=(
                    f"已為您完成訂單 {order_id}（{order['item_name']}）之退款申請，"
                    f"退款金額為 NT${refund_res.get('refunded_amount', order['amount']):,.0f}，"
                    f"退款交易編號：{refund_res.get('refund_tx_id')}。"
                ),
            )

        if order_id and "lookup_order" not in called_tools:
            return LLMDecision(
                action="tool_call",
                thought=f"查詢訂單 {order_id} 目前狀態。",
                tool_name="lookup_order",
                tool_args={"order_id": order_id},
            )
        if order_id and "lookup_order" in called_tools:
            o = obs_by_tool["lookup_order"]
            if not o.get("found"):
                return LLMDecision(action="final_answer", thought="查無訂單。", final_answer=f"查無訂單 {order_id}。")
            return LLMDecision(
                action="final_answer",
                thought="回報訂單明細。",
                final_answer=(
                    f"訂單 {order_id}（{o['item_name']}）目前狀態為 {o['status']}，"
                    f"金額 NT${o['amount']:,.0f}，簽收天數 {o['days_since_delivery']} 天。"
                ),
            )

        if "search_policy_kb" not in called_tools:
            return LLMDecision(
                action="tool_call",
                thought="使用知識庫 RAG 向量檢索查詢相關政策條款。",
                tool_name="search_policy_kb",
                tool_args={"query": user_message, "top_k": 2},
            )
        policies = obs_by_tool.get("search_policy_kb", {}).get("policies", [])
        if policies:
            top = policies[0]
            return LLMDecision(
                action="final_answer",
                thought=f"根據檢索到的最高相關政策 {top['id']} 回答顧客。",
                final_answer=f"依據本公司《{top['title']}》（{top['id']}）：{top['content']}",
            )
        return LLMDecision(
            action="final_answer",
            thought="無匹配政策，提供一般客服引導。",
            final_answer="您好！請問有什麼可以協助您的？您可以提供訂單編號或詢問退換貨、運費與折扣規定。",
        )
