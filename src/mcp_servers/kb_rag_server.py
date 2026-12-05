"""MCP Server #1：政策知識庫 RAG（用官方 MCP Python SDK 實作，stdio 傳輸）。

工具：search_policy_kb、list_policy_topics
檢索：embedding 模型（預設 bge-m3）把政策文件與問題轉成向量，存在 Qdrant 向量資料庫，以 cosine 相似度檢索。

可以單獨用 MCP Inspector 測試：
  npx @modelcontextprotocol/inspector python -m src.mcp_servers.kb_rag_server
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated, Any, Dict

from pydantic import Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mcp.server.mcpserver import MCPServer  # noqa: E402

from config.settings import get_settings  # noqa: E402
from src.llm.client import Embedder  # noqa: E402
from src.rag.vector_store import QdrantVectorStore  # noqa: E402

KB_PATH = PROJECT_ROOT / "data" / "kb_docs.json"


class PolicyKB:
    def __init__(self, store: QdrantVectorStore, kb_path: Path = KB_PATH):
        self.store = store
        self.kb_path = kb_path
        self._ready = False

    def _ensure_index(self) -> None:
        """第一次查詢時才建立索引：模型服務還沒啟動時 server 仍能列出工具。"""
        if not self._ready:
            self.store.ensure_index(json.loads(self.kb_path.read_text(encoding="utf-8")))
            self._ready = True

    def search(self, query: str, top_k: int = 3) -> Dict[str, Any]:
        self._ensure_index()
        k = min(max(int(top_k or 3), 1), 5)  # 限制範圍，避免一次塞爆 context
        hits = self.store.search(query, k)
        return {"query": query, "matched_count": len(hits), "policies": hits}

    def topics(self) -> Dict[str, Any]:
        docs = json.loads(self.kb_path.read_text(encoding="utf-8"))
        return {"topics": [{"id": d["id"], "category": d["category"], "title": d["title"]} for d in docs]}


def build_server(kb: PolicyKB | None = None) -> MCPServer:
    if kb is None:
        s = get_settings()
        kb = PolicyKB(QdrantVectorStore(s.qdrant_url, Embedder(s).embed, s.embed_model))
    mcp = MCPServer("shoppulse-kb-rag", version="2.0.0",
                    instructions="ShopPulse 公司政策知識庫：用語意向量檢索查詢退換貨、退款審批、折扣、運費、客訴、保固等政策。")

    @mcp.tool()
    def search_policy_kb(
        query: Annotated[str, Field(description="顧客的問題或要查的政策關鍵字")],
        top_k: Annotated[int, Field(description="回傳幾筆，1 到 5，預設 3")] = 3,
    ) -> Dict[str, Any]:
        """用語意向量檢索（RAG）查詢 ShopPulse 公司政策，回傳最相關的政策條款（含條款編號 POL-xxx 與相似度分數）。"""
        return kb.search(query, top_k)

    @mcp.tool()
    def list_policy_topics() -> Dict[str, Any]:
        """列出知識庫裡所有政策的編號、分類與標題。"""
        return kb.topics()

    return mcp


if __name__ == "__main__":
    build_server().run("stdio")
