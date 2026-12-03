import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List
import numpy as np


class PersistentVectorStore:
    """
    Lightweight persistent Dense Vector Store using NumPy + JSON/NPZ storage.
    Generates 256-dim L2-normalized semantic n-gram + domain-keyword embeddings.
    """

    DIM = 256

    DOMAIN_SYNONYMS = {
        "退貨": ["退款", "退掉", "退回", "退費", "鑑賞期"],
        "衛生": ["電動牙刷", "耳機", "貼身", "美妝", "拆封", "開封"],
        "折扣": ["打折", "優惠", "折抵", "vip", "折數", "幾折"],
        "運費": ["免運", "宅配", "物流", "配送", "出貨", "延遲"],
        "客訴": ["抱怨", "生氣", "破損", "壞掉", "補償", "折價券"],
        "審批": ["主管", "核准", "大額", "1000", "權限"],
    }

    def __init__(self, store_dir: str | Path):
        self.store_dir = Path(store_dir)
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self.docs_path = self.store_dir / "documents.json"
        self.vectors_path = self.store_dir / "embeddings.npz"
        self.documents: List[Dict[str, Any]] = []
        self.vectors: np.ndarray = np.zeros((0, self.DIM), dtype=np.float32)
        if self.docs_path.exists() and self.vectors_path.exists():
            self._load()

    def _expand_text(self, text: str) -> str:
        lowered = text.lower()
        extras = []
        for canonical, variants in self.DOMAIN_SYNONYMS.items():
            if canonical in lowered or any(v in lowered for v in variants):
                extras.append(canonical)
                extras.extend(variants)
        return lowered + " " + " ".join(extras)

    def embed_text(self, text: str) -> np.ndarray:
        enriched = self._expand_text(text)
        compact = re.sub(r"\s+", "", enriched)
        tokens: List[str] = []
        for n in (1, 2, 3):
            for i in range(max(0, len(compact) - n + 1)):
                tokens.append(f"c{n}:{compact[i:i+n]}")
        for w in re.findall(r"[a-z0-9_]+", enriched):
            tokens.append(f"w:{w}")

        vec = np.zeros(self.DIM, dtype=np.float32)
        for tok in tokens:
            digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.DIM
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            weight = 1.5 if tok.startswith("c2:") else (1.2 if tok.startswith("w:") else 0.7)
            vec[idx] += sign * weight

        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec = vec / norm
        return vec

    def index_documents(self, docs: List[Dict[str, Any]]) -> int:
        self.documents = docs
        if not docs:
            self.vectors = np.zeros((0, self.DIM), dtype=np.float32)
        else:
            mat = []
            for d in docs:
                combined = f"{d.get('category', '')} {d.get('title', '')} {d.get('content', '')}"
                mat.append(self.embed_text(combined))
            self.vectors = np.vstack(mat).astype(np.float32)
        self._save()
        return len(self.documents)

    def search(self, query: str, top_k: int = 3) -> List[Dict[str, Any]]:
        if len(self.documents) == 0:
            return []
        q_vec = self.embed_text(query)
        scores = self.vectors @ q_vec
        top_indices = np.argsort(-scores)[:top_k]
        results = []
        for idx in top_indices:
            doc = dict(self.documents[int(idx)])
            doc["score"] = round(float(scores[int(idx)]), 4)
            results.append(doc)
        return results

    def _save(self) -> None:
        self.docs_path.write_text(
            json.dumps(self.documents, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        np.savez_compressed(self.vectors_path, vectors=self.vectors)

    def _load(self) -> None:
        self.documents = json.loads(self.docs_path.read_text(encoding="utf-8"))
        data = np.load(self.vectors_path)
        self.vectors = data["vectors"].astype(np.float32)
