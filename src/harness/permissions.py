from enum import Enum
from typing import Any, Dict
from pydantic import BaseModel


class RiskLevel(str, Enum):
    READ_ONLY = "READ_ONLY"
    LOW_RISK = "LOW_RISK"
    HIGH_RISK = "HIGH_RISK"
    FORBIDDEN = "FORBIDDEN"


class PermissionDecision(str, Enum):
    ALLOW = "ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    DENY = "DENY"


class PermissionVerdict(BaseModel):
    tool_name: str
    risk_level: RiskLevel
    decision: PermissionDecision
    reason: str


class PermissionGuard:
    TOOL_RISK_MATRIX: Dict[str, RiskLevel] = {
        "search_policy_kb": RiskLevel.READ_ONLY,
        "list_policy_topics": RiskLevel.READ_ONLY,
        "lookup_order": RiskLevel.READ_ONLY,
        "calculate_discount": RiskLevel.READ_ONLY,
        "create_escalation_ticket": RiskLevel.LOW_RISK,
        "process_refund": RiskLevel.HIGH_RISK,
    }

    def __init__(self, refund_approval_threshold_twd: float = 1000.0):
        self.refund_threshold = refund_approval_threshold_twd

    def authorize(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        approval_token: str | None = None,
    ) -> PermissionVerdict:
        risk = self.TOOL_RISK_MATRIX.get(tool_name, RiskLevel.FORBIDDEN)
        if risk == RiskLevel.FORBIDDEN:
            return PermissionVerdict(
                tool_name=tool_name,
                risk_level=risk,
                decision=PermissionDecision.DENY,
                reason=f"工具 '{tool_name}' 未列入企業白名單，基於最小權限原則拒絕執行。",
            )
        if risk in (RiskLevel.READ_ONLY, RiskLevel.LOW_RISK):
            return PermissionVerdict(
                tool_name=tool_name,
                risk_level=risk,
                decision=PermissionDecision.ALLOW,
                reason=f"工具屬於 {risk.value} 等級，允許自動執行並寫入審計軌跡。",
            )
        if tool_name == "process_refund":
            amount = float(arguments.get("amount", 0))
            if amount > self.refund_threshold and approval_token != "SUPERVISOR_APPROVED":
                return PermissionVerdict(
                    tool_name=tool_name,
                    risk_level=risk,
                    decision=PermissionDecision.REQUIRE_APPROVAL,
                    reason=(
                        f"退款金額 NT${amount:,.0f} 超過自動核准上限 NT${self.refund_threshold:,.0f}（POL-003），"
                        "已攔截執行並等待財務主管人工審批。"
                    ),
                )
            return PermissionVerdict(
                tool_name=tool_name,
                risk_level=risk,
                decision=PermissionDecision.ALLOW,
                reason=f"退款金額 NT${amount:,.0f} 符合自動核准規範或已取得主管授權。",
            )
        return PermissionVerdict(
            tool_name=tool_name,
            risk_level=risk,
            decision=PermissionDecision.DENY,
            reason="預設拒絕未定義的高風險操作。",
        )
