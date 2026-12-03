import json
import sys
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import get_settings
from src.rag.vector_store import PersistentVectorStore


class KBRagMCPServer:
    SERVER_NAME = "shoppulse-kb-rag-mcp"
    SERVER_VERSION = "1.0.0"

    def __init__(self, vector_dir: str | None = None, kb_path: str | None = None):
        settings = get_settings()
        self.vector_dir = Path(vector_dir or settings.vector_store_dir)
        self.kb_path = Path(kb_path or (PROJECT_ROOT / "data" / "kb_docs.json"))
        self.store = PersistentVectorStore(self.vector_dir)
        if len(self.store.documents) == 0 and self.kb_path.exists():
            docs = json.loads(self.kb_path.read_text(encoding="utf-8"))
            self.store.index_documents(docs)

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "search_policy_kb",
                "description": "使用語意向量檢索 (RAG) 查詢 ShopPulse 電商退換貨、個人衛生用品例外、折扣上限、運費與客訴規範。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "顧客問題或關鍵字"},
                        "top_k": {"type": "integer", "default": 3},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "list_policy_topics",
                "description": "列出知識庫中所有政策分類與文件編號。",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if name == "search_policy_kb":
            query = str(arguments.get("query", ""))
            top_k = int(arguments.get("top_k", 3))
            hits = self.store.search(query=query, top_k=top_k)
            return {"query": query, "matched_count": len(hits), "policies": hits}
        elif name == "list_policy_topics":
            return {
                "topics": [
                    {"id": d["id"], "category": d["category"], "title": d["title"]}
                    for d in self.store.documents
                ]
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
    server = KBRagMCPServer()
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
