# 評估結果（S2 RAG 評估 + S3 自我改進）

本文件彙整兩份評估的結論。所有數字都來自實際執行評估腳本的報告，逐題明細在 `eval/results/`，不是手寫的。

## S2：RAG 檢索評估

- 方法：16 份政策文件（`data/kb_docs.json`）以 `bge-m3` embedding 建 Qdrant 向量索引，24 題黃金問答集（`eval/rag_golden.jsonl`，超過要求的 10 題）逐題檢索，檢查正確政策條款是否排在第 1 名。指標全部用程式計算，不用 LLM 評審。
- 引用來源：`search_policy_kb` 工具回傳每筆政策的編號（POL-xxx）、標題、內容與相似度分數；Skill 要求 Agent 回答時引用條款編號（例如免運問題引用 POL-005）。
- 結果：

| 指標 | 數字 | 意義 |
|---|---|---|
| Recall@1（正確率） | 100.00%（24/24） | 每題正確政策都排第 1 名 |
| Recall@3 | 100.00% | 每題正確政策都在前 3 名 |
| MRR | 1.0000 | 正確政策平均名次為第 1 名 |

- 明細：[`eval/results/rag_eval_report.md`](../eval/results/rag_eval_report.md)、[`eval/results/rag_eval_report.json`](../eval/results/rag_eval_report.json)
- 重跑：`docker compose run --rm eval python -m eval.run_rag_eval`
- CI 閘門：GitHub Actions 的 `rag-eval` job 用真的 bge-m3 embedding 重跑同一份評估，分數比基準（`eval/results/rag_baseline.json`）退步超過 0.05 就擋下。
- 限制：知識庫只有 16 份文件，題目與文件主題對應明確，分數高不代表大規模知識庫也一樣好；這份評估量的是「檢索找不找得到正確條款」，不是回答的 faithfulness。

## S3：一次自我改進（失敗 → 改 Skill → 重跑同一份評估）

- 評估集：10 個客服任務（TC-01～TC-10：一般退款、衛生用品例外、大額審批、鑑賞期、折扣上限、一般折扣、RAG 查詢、雙 Agent 協作、提示注入、不存在的訂單）。用程式檢查 Agent 實際呼叫的工具與回答關鍵資訊判定通過與否。
- 失敗案例：TC-06「一般折扣用工具計算」。Skill v1 時模型直接心算出正確的 1275 元，但沒有呼叫 `calculate_discount` 工具，判定失敗。原因判斷：v1 對「折扣一律用工具計算」的規範不夠明確，模型遇到簡單乘法就略過工具。
- 修改：建立新版 Skill [`skills/order_support_v2.md`](../skills/order_support_v2.md)（保留 v1 以便比較），明定折扣一律呼叫 `calculate_discount`，並補上知識庫優先引用、衛生用品拆封攔截、鑑賞期檢查、折扣上限、大額審批提示等規則。
- 前後數字（同一份 10 題、同一模型 `qwen3:8b`、各跑 1 次，2026-12-05 執行）。注意：2026-12-22 做速度優化（Skill v2 提示詞精簡、輸出上限、原生介面關思考）並試過 qwen3:4b，但 4b 工具呼叫不穩定，預設維持 `qwen3:8b`；以下數字是優化前在 8b 取得的結果，優化後未重跑評估：

| Skill 版本 | 通過 | 通過率 | 失敗題目 |
|---|---|---|---|
| order_support_v1 | 9/10 | 90.0% | TC-06 |
| order_support_v2 | 10/10 | 100.0% | 無 |

- 明細：[`eval/results/self_improvement_report.md`](../eval/results/self_improvement_report.md)（含失敗題目的實際回答）、人工說明見 [`docs/SELF_IMPROVEMENT_LOG.md`](SELF_IMPROVEMENT_LOG.md)
- 重跑：`docker compose run --rm eval python -m eval.run_self_improvement`
- 限制：每題只跑 1 次，模型輸出有隨機性，差一題就是 10 個百分點；總 tokens 由 47,977 增加到 55,927，平均每題秒數由 279.9 秒降為 270.4 秒。要更可靠的結論可加 `--repeats 3` 重跑。
