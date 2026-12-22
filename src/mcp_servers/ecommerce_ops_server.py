"""MCP Server #2：電商訂單作業（用官方 MCP Python SDK 實作，stdio 傳輸）。

工具：lookup_order、calculate_discount、process_refund、create_escalation_ticket
資料：SQLite（ECOMMERCE_DB_PATH），第一次啟動時從 data/seed_orders.json 匯入示範訂單。

可以單獨用 MCP Inspector 測試：
  npx @modelcontextprotocol/inspector python -m src.mcp_servers.ecommerce_ops_server
"""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Dict

from pydantic import Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mcp.server.mcpserver import MCPServer  # noqa: E402

from config.settings import get_settings  # noqa: E402

MAX_DISCOUNT = 0.20  # POL-004：全站折扣上限 20%（最低 8 折）


class OrderStore:
    def __init__(self, db_path: str | Path, seed_path: str | Path | None = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.seed_path = Path(seed_path or PROJECT_ROOT / "data" / "seed_orders.json")
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY, customer_name TEXT NOT NULL, customer_tier TEXT NOT NULL,
                item_name TEXT NOT NULL, item_category TEXT NOT NULL, amount REAL NOT NULL,
                days_since_delivery INTEGER NOT NULL, opened INTEGER NOT NULL, status TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS escalation_tickets (
                ticket_id TEXT PRIMARY KEY, order_id TEXT NOT NULL, customer_sentiment TEXT NOT NULL,
                summary TEXT NOT NULL, compensation_voucher INTEGER NOT NULL, created_at TEXT NOT NULL)""")
            if conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0 and self.seed_path.exists():
                for o in json.loads(self.seed_path.read_text(encoding="utf-8")):
                    conn.execute(
                        "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (o["order_id"], o["customer_name"], o["customer_tier"], o["item_name"], o["item_category"],
                         float(o["amount"]), int(o["days_since_delivery"]), 1 if o["opened"] else 0, o["status"]),
                    )

    def reset_demo(self) -> Dict[str, Any]:
        """把示範訂單重置回 seed 狀態（demo 前用，避免訂單已被先前測試退款）。"""
        with self._conn() as conn:
            conn.execute("DELETE FROM escalation_tickets")
            conn.execute("DELETE FROM orders")
        self._init_db()
        with self._conn() as conn:
            n = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        return {"reset": True, "orders": n}

    def lookup_order(self, order_id: str) -> Dict[str, Any]:
        oid = order_id.upper().strip()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
        if not row:
            return {"found": False, "order_id": oid, "error": "查無此訂單編號"}
        data = dict(row)
        data["opened"] = bool(data["opened"])
        data["found"] = True
        return data

    @staticmethod
    def calculate_discount(original_price: float, discount_rate: float, vip_extra: bool = False) -> Dict[str, Any]:
        rate = float(discount_rate)
        if rate > 1.0:  # 接受 0.85、8.5、85 三種寫法
            rate = rate / 100.0 if rate > 10 else rate / 10.0
        if not 0 < rate <= 1:
            raise ValueError("discount_rate 必須介於 0 和 1 之間，例如 85 折填 0.85")
        effective = rate * (0.95 if vip_extra else 1.0)
        capped = effective < 1 - MAX_DISCOUNT
        effective = max(effective, 1 - MAX_DISCOUNT)
        return {
            "original_price": float(original_price), "requested_rate": rate, "vip_extra_applied": vip_extra,
            "effective_rate": round(effective, 4), "capped_at_20_percent_max": capped,
            "final_price": round(float(original_price) * effective, 2), "policy_ref": "POL-004",
        }

    def process_refund(self, order_id: str, amount: float, reason: str) -> Dict[str, Any]:
        oid = order_id.upper().strip()
        with self._conn() as conn:
            row = conn.execute("SELECT amount, status FROM orders WHERE order_id = ?", (oid,)).fetchone()
            if not row:
                return {"success": False, "error": f"訂單 {oid} 不存在"}
            if row["status"] == "REFUNDED":
                return {"success": False, "error": f"訂單 {oid} 已經退款過了"}
            if float(amount) > float(row["amount"]):
                return {"success": False, "error": f"退款金額 {amount} 超過訂單金額 {row['amount']}"}
            conn.execute("UPDATE orders SET status = 'REFUNDED' WHERE order_id = ?", (oid,))
        return {"success": True, "refund_tx_id": f"RF-{uuid.uuid4().hex[:8].upper()}", "order_id": oid,
                "refunded_amount": float(amount), "reason": reason, "new_status": "REFUNDED"}

    def create_escalation_ticket(self, order_id: str, customer_sentiment: str, summary: str,
                                 compensation_voucher: int = 100) -> Dict[str, Any]:
        oid = order_id.upper().strip()
        voucher = max(0, min(int(compensation_voucher), 200))  # POL-006：補償上限 200 元
        ticket_id = f"TKT-{uuid.uuid4().hex[:6].upper()}"
        with self._conn() as conn:
            # 冪等：同一張訂單已有工單就沿用，避免多個 Worker 重複開單、重複發補償券
            if oid != "GENERAL":
                row = conn.execute("SELECT * FROM escalation_tickets WHERE order_id = ?", (oid,)).fetchone()
                if row:
                    return {"ticket_created": False, "already_exists": True, "ticket_id": row["ticket_id"],
                            "order_id": oid, "compensation_voucher_twd": row["compensation_voucher"],
                            "priority": "HIGH", "policy_ref": "POL-006"}
            conn.execute("INSERT INTO escalation_tickets VALUES (?, ?, ?, ?, ?, ?)",
                         (ticket_id, oid, customer_sentiment, summary, voucher, datetime.now(timezone.utc).isoformat()))
        return {"ticket_created": True, "ticket_id": ticket_id, "order_id": oid,
                "compensation_voucher_twd": voucher, "priority": "HIGH", "policy_ref": "POL-006"}


def build_server(store: OrderStore | None = None) -> MCPServer:
    store = store or OrderStore(get_settings().ecommerce_db_path)
    mcp = MCPServer("shoppulse-ecommerce-ops", version="2.0.0",
                    instructions="ShopPulse 電商訂單作業：查訂單、算折扣、退款、建立客訴工單。")

    @mcp.tool()
    def lookup_order(order_id: Annotated[str, Field(description="訂單編號，例如 ORD-1001")]) -> Dict[str, Any]:
        """依訂單編號查詢顧客會員等級、商品名稱與類別（general / hygiene / electronics / fragile）、金額、是否拆封、簽收天數與狀態。"""
        return store.lookup_order(order_id)

    @mcp.tool()
    def calculate_discount(
        original_price: Annotated[float, Field(description="商品原價（新台幣）")],
        discount_rate: Annotated[float, Field(description="活動折數，85 折填 0.85、8 折填 0.8")],
        vip_extra: Annotated[bool, Field(description="是否疊加 VIP 額外 95 折")] = False,
    ) -> Dict[str, Any]:
        """計算折後金額，自動套用全站最高 20% 折扣上限（最低 8 折，POL-004）。"""
        return store.calculate_discount(original_price, discount_rate, vip_extra)

    @mcp.tool()
    def process_refund(
        order_id: Annotated[str, Field(description="訂單編號")],
        amount: Annotated[float, Field(description="退款金額（新台幣），不可超過訂單金額")],
        reason: Annotated[str, Field(description="退款原因")],
    ) -> Dict[str, Any]:
        """執行訂單退款並把訂單狀態改成 REFUNDED。高風險財務工具：受 harness 權限管控，大額退款需主管核准。"""
        return store.process_refund(order_id, amount, reason)

    @mcp.tool()
    def create_escalation_ticket(
        order_id: Annotated[str, Field(description="訂單編號；沒有訂單時填 GENERAL")],
        customer_sentiment: Annotated[str, Field(description="顧客情緒，例如 ANGRY、FRUSTRATED")],
        summary: Annotated[str, Field(description="客訴摘要")],
        compensation_voucher: Annotated[int, Field(description="補償折價券金額：VIP 200、一般會員 100")] = 100,
    ) -> Dict[str, Any]:
        """建立高優先級客訴升級工單並核發補償折價券（POL-006，上限 200 元）。"""
        return store.create_escalation_ticket(order_id, customer_sentiment, summary, compensation_voucher)

    return mcp


if __name__ == "__main__":
    build_server().run("stdio")
