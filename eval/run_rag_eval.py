"""RAG 檢索評估：用黃金問答集（eval/rag_golden.jsonl）量測向量檢索找不找得到正確政策。

指標（全部用程式算，不需要 LLM 評審）：
  - Recall@1、Recall@3：正確政策是否出現在前 1 / 前 3 名
  - MRR：正確政策名次的倒數平均（第 1 名 = 1、第 2 名 = 0.5…）

用法：
  python -m eval.run_rag_eval                    # 跑評估，寫出報告
  python -m eval.run_rag_eval --save-baseline    # 把這次結果存成基準（CI 會拿來比）
  python -m eval.run_rag_eval --baseline eval/results/rag_baseline.json   # 比基準，退步超過 0.05 就失敗
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import get_settings  # noqa: E402
from src.llm.client import Embedder  # noqa: E402
from src.rag.vector_store import QdrantVectorStore  # noqa: E402
from eval.readme_block import update_readme_block  # noqa: E402

RESULTS = PROJECT_ROOT / "eval" / "results"
METRICS = ("recall_at_1", "recall_at_3", "mrr")


def load_golden() -> list[dict]:
    lines = (PROJECT_ROOT / "eval" / "rag_golden.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines if x.strip()]


def run_eval() -> dict:
    settings = get_settings()
    docs = json.loads((PROJECT_ROOT / "data" / "kb_docs.json").read_text(encoding="utf-8"))
    golden = load_golden()
    t0 = time.perf_counter()
    # 用記憶體裡的 Qdrant 暫時索引：每次從零建立，不影響正式資料
    store = QdrantVectorStore(":memory:", Embedder(settings).embed, settings.embed_model)
    store.index_documents(docs)
    details, r1, r3, mrr = [], 0, 0, 0.0
    for item in golden:
        hits = store.search(item["query"], top_k=len(docs))
        ids = [h["id"] for h in hits]
        rank = ids.index(item["expected_policy"]) + 1 if item["expected_policy"] in ids else 0
        r1 += rank == 1
        r3 += 1 <= rank <= 3
        mrr += 1 / rank if rank else 0
        details.append({
            "id": item["id"], "query": item["query"], "expected": item["expected_policy"],
            "rank": rank, "top3": ids[:3], "top3_scores": [h["score"] for h in hits[:3]],
        })
    n = len(golden)
    return {
        "embed_model": settings.embed_model,
        "documents": len(docs),
        "total_queries": n,
        "recall_at_1": round(r1 / n, 4),
        "recall_at_3": round(r3 / n, 4),
        "mrr": round(mrr / n, 4),
        "seconds": round(time.perf_counter() - t0, 1),
        "misses_at_1": [d for d in details if d["rank"] != 1],
        "details": details,
    }


def write_reports(rep: dict) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "rag_eval_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# RAG 檢索評估報告",
        "",
        f"- Embedding 模型：`{rep['embed_model']}`｜文件數：{rep['documents']}｜題數：{rep['total_queries']}｜耗時 {rep['seconds']} 秒",
        "",
        "| Recall@1 | Recall@3 | MRR |",
        "|---|---|---|",
        f"| {rep['recall_at_1']:.2%} | {rep['recall_at_3']:.2%} | {rep['mrr']:.4f} |",
        "",
        "## 第 1 名不是正確答案的題目",
        "",
        "| 題號 | 問題 | 正確 | 名次 | 實際前 3 名 |",
        "|---|---|---|---|---|",
    ]
    for d in rep["misses_at_1"]:
        lines.append(f"| {d['id']} | {d['query']} | {d['expected']} | {d['rank'] or '未找到'} | {', '.join(d['top3'])} |")
    if not rep["misses_at_1"]:
        lines.append("| - | 全部題目第 1 名都正確 | | | |")
    (RESULTS / "rag_eval_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", help="基準檔路徑；任一指標比基準低超過 --tolerance 就回傳失敗")
    ap.add_argument("--tolerance", type=float, default=0.05)
    ap.add_argument("--save-baseline", action="store_true", help="把這次結果存成 eval/results/rag_baseline.json")
    a = ap.parse_args()

    rep = run_eval()
    write_reports(rep)
    update_readme_block("RAG_EVAL", "\n".join([
        f"最近一次執行：Embedding `{rep['embed_model']}`、{rep['documents']} 份政策文件、{rep['total_queries']} 題黃金問答集",
        "",
        "| Recall@1 | Recall@3 | MRR |",
        "|---|---|---|",
        f"| {rep['recall_at_1']:.2%} | {rep['recall_at_3']:.2%} | {rep['mrr']:.4f} |",
        "",
        "逐題結果：[eval/results/rag_eval_report.md](eval/results/rag_eval_report.md)",
    ]))
    print(f"[RAG Eval] 模型 {rep['embed_model']}｜{rep['total_queries']} 題｜"
          f"Recall@1 {rep['recall_at_1']:.2%}｜Recall@3 {rep['recall_at_3']:.2%}｜MRR {rep['mrr']:.4f}")
    for d in rep["misses_at_1"]:
        print(f"  第 1 名錯誤 {d['id']} {d['query']} → 正確 {d['expected']} 排第 {d['rank'] or '-'}，實際 {d['top3']}")
    print("報告：eval/results/rag_eval_report.md")

    if a.save_baseline:
        base = {k: rep[k] for k in ("embed_model",) + METRICS}
        (RESULTS / "rag_baseline.json").write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
        print("已存成基準：eval/results/rag_baseline.json")

    if a.baseline:
        path = Path(a.baseline)
        if not path.exists():
            print(f"找不到基準檔 {path}：這次只產生報告，不做比較")
            return 0
        base = json.loads(path.read_text(encoding="utf-8"))
        failed = [k for k in METRICS if rep[k] < base[k] - a.tolerance]
        for k in METRICS:
            print(f"  {k}: 基準 {base[k]:.4f} → 本次 {rep[k]:.4f}")
        if failed:
            print(f"退步超過 {a.tolerance}：{failed}")
            return 1
        print("沒有退步，通過")
    return 0


if __name__ == "__main__":
    sys.exit(main())
