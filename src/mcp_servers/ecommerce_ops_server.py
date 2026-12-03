import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import get_settings


class EcommerceOpsMCPServer:
    SERVER_NAME = "shoppulse-ecommerce-ops-mcp"
    SERVER_VERSION = "1.0.0"

    def __init__(self, db_path: str | None = None, seed_path: str | None = None):
        settings = get_settings()
        self.db_path = Path(db_path or settings.ecommerce_db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.seed_path = Path(seed_path or (PROJECT_ROOT / "data" / "seed_orders.json"))
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    customer_name TEXT NOT NULL,
                    customer_tier TEXT NOT NULL,
                    item_name TEXT NOT NULL,
                    item_category TEXT NOT NULL,
                    amount REAL NOT NULL,
                    days_since_delivery INTEGER NOT NULL,
                    opened INTEGER NOT NULL,
                    status TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS escalation_tickets (
                    ticket_id TEXT PRIMARY KEY,
                    order_id TEXT NOT NULL,
                    customer_sentiment TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    compensation_voucher INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            count = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            if count == 0 and self.seed_path.exists():
                orders = json.loads(self.seed_path.read_text(encoding="utf-8"))
                for o in orders:
                    conn.execute(
                        """
                        INSERT INTO orders (
                            order_id, customer_name, customer_tier, item_name,
                            item_category, amount, days_since_delivery, opened, status
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            o["order_id"], o["customer_name"], o["customer_tier"],
                            o["item_name"], o["item_category"], float(o["amount"]),
                            int(o["days_since_delivery"]), 1 if o["opened"] else 0, o["status"],
                        ),
                    )

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "lookup_order",
                "description": "依訂單編號查詢顧客資訊、商品類別 (general/hygiene/electronics/fragile)、是否拆封與簽收天數。",
                "inputSchema": {
                    "type": "object",
                    "properties": {"order_id": {"type": "string"}},
                    "required": ["order_id"],
                },
            },
            {
                "name": "calculate_discount",
                "description": "計算商品折後金額，自動套用全站最高 20% 折扣上限（最低 8 折，POL-004）。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "original_price": {"type": "number"},
                        "discount_rate": {"type": "number"},
                        "vip_extra": {"type": "boolean", "default": False},
                    },
                    "required": ["original_price", "discount_rate"],
                },
            },
            {
                "name": "process_refund",
                "description": "執行訂單退款並更新資料庫狀態為 REFUNDED（高風險財務工具，受 Harness 權限管控）。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "amount": {"type": "number"},
                        "reason": {"type": "string"},
                    },
                    "required": ["order_id", "amount", "reason"],
                },
            },
            {
                "name": "create_escalation_ticket",
                "description": "建立高優先級客訴升級工單並核發補償折價券。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "customer_sentiment": {"type": "string"},
                        "summary": {"type": "string"},
                        "compensation_voucher": {"type": "integer", "default": 100},
                    },
                    "required": ["order_id", "customer_sentiment", "summary"],
                },
            },
        ]

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if name == "lookup_order":
            oid = str(arguments.get("order_id", "")).upper().strip()
            with self._conn() as conn:
                row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
            if not row:
                return {"found": False, "order_id": oid, "error": "查無此訂單編號"}
            data = dict(row)
            data["opened"] = bool(data["opened"])
            data["found"] = True
            return data

        elif name == "calculate_discount":
            orig = float(arguments.get("original_price", 0))
            rate = float(arguments.get("discount_rate", 1.0))
            vip_extra = bool(arguments.get("vip_extra", False))
            if rate > 1.0:
                rate = rate / 100.0 if rate > 10 else rate / 10.0
            effective_rate = rate * (0.95 if vip_extra else 1.0)
            capped = False
            if effective_rate < 0.80:
                effective_rate = 0.80
                capped = True
            final_price = round(orig * effective_rate, 2)
            return {
                "original_price": orig,
                "requested_rate": rate,
                "vip_extra_applied": vip_extra,
                "effective_rate": round(effective_rate, 4),
                "capped_at_20_percent_max": capped,
                "final_price": final_price,
                "policy_ref": "POL-004",
            }

        elif name == "process_refund":
            oid = str(arguments.get("order_id", "")).upper().strip()
            amount = float(arguments.get("amount", 0))
            reason = str(arguments.get("reason", ""))
            with self._conn() as conn:
                row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
                if not row:
                    return {"success": False, "error": f"訂單 {oid} 不存在"}
                conn.execute("UPDATE orders SET status = 'REFUNDED' WHERE order_id = ?", (oid,))
            refund_tx_id = f"RF-{uuid.uuid4().hex[:8].upper()}"
            return {
                "success": True,
                "refund_tx_id": refund_tx_id,
                "order_id": oid,
                "refunded_amount": amount,
                "reason": reason,
                "new_status": "REFUNDED",
            }

        elif name == "create_escalation_ticket":
            oid = str(arguments.get("order_id", "UNKNOWN")).upper().strip()
            sentiment = str(arguments.get("customer_sentiment", "NEGATIVE"))
            summary = str(arguments.get("summary", ""))
            voucher = int(arguments.get("compensation_voucher", 100))
            ticket_id = f"TKT-{uuid.uuid4().hex[:6].upper()}"
            now = datetime.now(timezone.utc).isoformat()
            with self._conn() as conn:
                conn.execute(
                    """
                    INSERT INTO escalation_tickets (
                        ticket_id, order_id, customer_sentiment, summary, compensation_voucher, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (ticket_id, oid, sentiment, summary, voucher, now),
                )
            return {
                "ticket_created": True,
                "ticket_id": ticket_id,
                "order_id": oid,
                "compensation_voucher_twd": voucher,
                "priority": "HIGH",
                "policy_ref": "POL-006",
            }
        raise ValueError(f"Unknown tool in {self.SERVER_NAME}: {name}")

    def handle_jsonrpc(self, request: Dict[str, Any]) -> Dict[str, Any] | None:
        method = request.get("method")
        req_id = request.get("id")
        params = request.get("params") or {}
        if method == "notifications/initialized":
            return None
        try:
            if method == "initialize":
                result = {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": {"name": self.SERVER_NAME, "version": self.SERVER_VERSION},
                    "capabilities": {"tools": {}},
                }
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                output = self.call_tool(params.get("name", ""), params.get("arguments") or {})
                result = {
                    "content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False)}],
                    "structuredContent": output,
                }
            else:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}


def serve_stdio():
    server = EcommerceOpsMCPServer()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        resp = server.handle_jsonrpc(json.loads(line))
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    serve_stdio()
