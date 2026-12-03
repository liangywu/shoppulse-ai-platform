import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.rag.vector_store import PersistentVectorStore

RAG_GOLDEN_SET = [
    {"id": "Q1", "query": "一般商品買了幾天內可以退貨？", "expected_policy": "POL-001"},
    {"id": "Q2", "query": "超過七天鑑賞期還可以退貨嗎？", "expected_policy": "POL-001"},
    {"id": "Q3", "query": "電動牙刷拆封後能不能申請退貨？", "expected_policy": "POL-002"},
    {"id": "Q4", "query": "貼身衣物或美妝保養品開封後可以退嗎？", "expected_policy": "POL-002"},
    {"id": "Q5", "query": "退款金額超過 1000 元需要主管審批嗎？", "expected_policy": "POL-003"},
    {"id": "Q6", "query": "VIP 折扣和活動優惠併用最高可以打幾折？", "expected_policy": "POL-004"},
    {"id": "Q7", "query": "請問全站折扣上限是多少？", "expected_policy": "POL-004"},
    {"id": "Q8", "query": "消費滿多少錢可以免運費？", "expected_policy": "POL-005"},
    {"id": "Q9", "query": "物流延遲太久出貨幾天會給補償？", "expected_policy": "POL-005"},
    {"id": "Q10", "query": "收到破損商品客訴 VIP 可以拿到多少補償折價券？", "expected_policy": "POL-006"},
]


def run_eval() -> dict:
    kb_docs = json.loads((PROJECT_ROOT / "data" / "kb_docs.json").read_text(encoding="utf-8"))
    store = PersistentVectorStore(PROJECT_ROOT / "data" / "vector_db")
    store.index_documents(kb_docs)

    top1_hits = 0
    top3_hits = 0
    mrr_sum = 0.0
    details = []

    for item in RAG_GOLDEN_SET:
        hits = store.search(item["query"], top_k=3)
        hit_ids = [h["id"] for h in hits]
        expected = item["expected_policy"]
        rank = hit_ids.index(expected) + 1 if expected in hit_ids else 0
        if rank == 1:
            top1_hits += 1
        if 1 <= rank <= 3:
            top3_hits += 1
            mrr_sum += 1.0 / rank
        details.append({
            "id": item["id"],
            "query": item["query"],
            "expected": expected,
            "retrieved_top3": hit_ids,
            "top_score": hits[0]["score"] if hits else 0.0,
            "rank": rank,
            "hit@3": rank > 0,
        })

    n = len(RAG_GOLDEN_SET)
    report = {
        "total_queries": n,
        "recall_at_1": round(top1_hits / n, 4),
        "recall_at_3": round(top3_hits / n, 4),
        "mrr": round(mrr_sum / n, 4),
        "details": details,
    }
    out_path = PROJECT_ROOT / "eval" / "results" / "rag_eval_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    res = run_eval()
    print(f"[RAG Eval] Total={res['total_queries']} | Recall@1={res['recall_at_1']*100:.1f}% | Recall@3={res['recall_at_3']*100:.1f}% | MRR={res['mrr']:.4f}")
    assert res["recall_at_3"] >= 0.90, "RAG Recall@3 must be >= 90%"
