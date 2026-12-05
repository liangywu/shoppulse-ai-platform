"""向量資料庫：Qdrant（第 10 週）。

- 向量來自 embedding 模型（預設 Ollama 的 bge-m3）。
- QDRANT_URL 決定連線方式：
    http://qdrant:6333   → Qdrant 伺服器（docker compose、K8s）
    path:./data/qdrant   → 本機檔案模式（不用另外跑伺服器）
    :memory:             → 記憶體模式（評估與測試）
- collection 名稱包含 embedding 模型名稱；每份文件的 point id 由「文件內容」決定，
  所以換模型或文件改版時會自動重建，沒變就直接沿用。
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Callable, Dict, List

from qdrant_client import QdrantClient, models

EmbedFn = Callable[[List[str]], List[List[float]]]


def doc_text(d: Dict[str, Any]) -> str:
    return f"{d.get('title', '')}\n{d.get('category', '')}\n{d.get('content', '')}"


def make_client(url: str) -> QdrantClient:
    if url == ":memory:":
        return QdrantClient(location=":memory:")
    if url.startswith("path:"):
        return QdrantClient(path=url[len("path:"):])
    return QdrantClient(url=url, timeout=30)


class QdrantVectorStore:
    def __init__(self, url: str, embed_fn: EmbedFn, model_name: str, prefix: str = "policies"):
        self.client = make_client(url)
        self.embed_fn = embed_fn
        self.model_name = model_name
        self.collection = f"{prefix}_{re.sub(r'[^a-zA-Z0-9]+', '_', model_name).strip('_').lower()}"

    @staticmethod
    def point_id(doc: Dict[str, Any]) -> str:
        digest = hashlib.sha256(json.dumps(doc, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        return str(uuid.uuid5(uuid.NAMESPACE_URL, digest))

    def _existing_ids(self) -> set[str]:
        if not self.client.collection_exists(self.collection):
            return set()
        ids, offset = set(), None
        while True:
            points, offset = self.client.scroll(self.collection, limit=256, offset=offset, with_payload=False)
            ids.update(str(p.id) for p in points)
            if offset is None:
                return ids

    def needs_reindex(self, docs: List[Dict[str, Any]]) -> bool:
        return self._existing_ids() != {self.point_id(d) for d in docs}

    def index_documents(self, docs: List[Dict[str, Any]]) -> int:
        vectors = self.embed_fn([doc_text(d) for d in docs])
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self.client.create_collection(
            self.collection,
            vectors_config=models.VectorParams(size=len(vectors[0]), distance=models.Distance.COSINE),
        )
        self.client.upsert(self.collection, points=[
            models.PointStruct(id=self.point_id(d), vector=v, payload=d) for d, v in zip(docs, vectors)
        ], wait=True)
        return len(docs)

    def ensure_index(self, docs: List[Dict[str, Any]]) -> bool:
        """文件或模型有變才重建；回傳是否重建。"""
        if self.needs_reindex(docs):
            self.index_documents(docs)
            return True
        return False

    def search(self, query: str, top_k: int = 3) -> List[Dict[str, Any]]:
        if not self.client.collection_exists(self.collection):
            return []
        vector = self.embed_fn([query])[0]
        hits = self.client.query_points(self.collection, query=vector, limit=max(1, top_k), with_payload=True).points
        return [{**h.payload, "score": round(float(h.score), 4)} for h in hits]

    def count(self) -> int:
        return self.client.count(self.collection).count if self.client.collection_exists(self.collection) else 0
