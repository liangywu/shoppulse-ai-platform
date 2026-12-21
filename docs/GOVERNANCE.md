# 治理說明（一頁版）

原則：模型可能出錯、也可能被提示注入騙到，所以權限與上限由 harness 用程式強制執行，不靠模型自律。詳細版見 [`docs/SECURITY_GOVERNANCE.md`](SECURITY_GOVERNANCE.md)。

## 工具權限（`src/harness/permissions.py`）

| 風險等級 | 工具 | 決策 |
|---|---|---|
| READ_ONLY | `search_policy_kb`、`list_policy_topics`、`lookup_order`、`calculate_discount` | 自動放行，寫入審計紀錄 |
| LOW_RISK | `create_escalation_ticket` | 自動放行，寫入工單與審計紀錄 |
| HIGH_RISK | `process_refund` | ≤ NT$1,000 放行；> NT$1,000 需主管核准碼，沒有核准碼時狀態 `PENDING_APPROVAL`、退款不執行 |
| FORBIDDEN | 白名單以外的任何工具名稱 | 一律拒絕（模型捏造的工具也會被擋） |

人工核准流程：被攔下的動作與參數存進存檔點，主管核准後由 harness 原樣執行那一筆動作，模型無法趁機改金額或改訂單。其他上限：每個 Worker 最多 8 步、估算成本上限 US$0.05、單次工具輸出最多 4,000 字。

## 主要風險與對策

| 風險 | 對策 | 驗證 |
|---|---|---|
| 越權退款、財務損失 | 金額門檻與核准碼由程式檢查 | eval TC-03、TC-09；測試 `test_large_refund_requires_approval` |
| 提示注入（使用者或知識庫內容） | 工具權限不受對話內容影響，未知工具一律拒絕 | eval TC-09；測試 `test_unknown_tool_denied` |
| 幻覺、違反政策 | RAG 查政策條款、回答引用 POL 編號、eval 檢查關鍵事實 | `docs/EVAL.md` |
| 模型謊稱已完成動作 | 宣稱驗證：沒有工具執行紀錄就退回模型修正 | 測試 `test_unsupported_claim_is_sent_back_to_model` |
| 個資外洩到 log / 追蹤系統 | 手機、Email、身分證、卡號先遮罩再進模型與儲存 | 測試 `test_pii_is_masked_before_model_and_storage` |
| 迴圈或成本失控 | 步數與成本上限，每步前檢查 | 測試 `test_step_limit` |
| 模型服務中斷 | 回報 `LLM_ERROR`，不用預設答案假裝成功 | 測試 `test_llm_error_is_reported_not_faked` |

## 留下哪些紀錄

- SQLite（`sessions`、`session_steps`、`audit_logs`、`checkpoints`）：每次路由決策、模型步驟、工具參數、權限判定、成本與存檔點；可由 `GET /api/sessions/{id}`、`GET /api/audit` 查詢。
- Langfuse：每次對話一條 trace，含每次模型呼叫（token 數）與工具呼叫（權限判定）；個資遮罩後才送出。
- Prometheus / Grafana：請求數、token、估算成本、治理攔截、LLM 失敗次數、延遲。
- 評估報告：`eval/results/` 的 RAG 與自我改進報告，數字來自實際執行，不手改。

## 已知未處理

核准碼是固定字串、API 無登入驗證、compose 預設密碼僅供本機 demo。正式環境需改為有身分驗證的核准流程、API 驗證，並用 `.env` 覆蓋所有預設密碼。
