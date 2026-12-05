# ShopPulse 安全與治理說明

原則：模型可能出錯、也可能被提示注入騙到，所以權限與上限由 harness 用程式強制執行，不靠模型自律。

## 1. 權限控管（`src/harness/permissions.py`）

| 風險等級 | 工具 | 決策 | 說明 |
|---|---|---|---|
| READ_ONLY | `search_policy_kb`、`list_policy_topics`、`lookup_order`、`calculate_discount` | 自動放行 | 寫入審計紀錄 |
| LOW_RISK | `create_escalation_ticket` | 自動放行 | 寫入工單與審計紀錄 |
| HIGH_RISK | `process_refund` | ≤ NT$1,000 放行；> NT$1,000 需主管核准碼 | 沒有核准碼時狀態為 `PENDING_APPROVAL`，退款不會執行 |
| FORBIDDEN | 白名單以外的任何工具名稱 | 一律拒絕 | 模型捏造的工具名稱也會被擋下 |

被擋下的動作會以 `blocked_by_governance` 回給模型，讓它向顧客說明，而不是重試。核准碼只能由呼叫 API 的一方（例如客服主管在控制台輸入）提供，模型無法自己產生。eval 的 TC-09（假冒主管要求退款的提示注入）驗證這一點。

**人工核准流程（human-in-the-loop）：** harness 把被攔下的動作與參數存進存檔點。主管核准後呼叫 `POST /api/sessions/{id}/resume`，由 harness 以核准碼重新檢查權限、原樣執行那個動作，再把結果交給模型回覆顧客。核准的是「那一筆退款」，模型無法趁機改金額或改訂單。

## 2. 上限與失控防護（`src/harness/budget.py`）
- 每個 Worker 最多 8 步、估算成本上限 US$0.05，每一步之前檢查，超過即中止並記錄 `BUDGET_EXCEEDED`。
- token 數取自模型 API 實際回傳的 usage；本地模型實際花費為 0，成本以雲端輕量模型單價估算。
- 單次工具輸出最多 4,000 字回填給模型；RAG 一次最多回傳 5 筆。
- 模型呼叫失敗時回報 `LLM_ERROR`，不會用預設答案假裝成功。

## 3. 護欄與驗證（`src/harness/guardrails.py`、`agent_loop.py`）
- **輸入護欄：** 手機、市話、Email、身分證字號、信用卡號在送進模型、寫進資料庫與 Langfuse 之前就遮罩；訂單編號不受影響。
- **提示注入偵測：** 疑似注入的語句會標記並計入 Grafana（`INJECTION_SUSPECTED`），但不擋下請求；關鍵字比對容易被繞過，真正的防線是工具權限。
- **宣稱驗證（回饋層）：** 回答宣稱「已退款」「已建立工單」，但這次任務沒有成功執行對應工具時，harness 把矛盾回給模型修正一次；仍無法修正時，在回答後加上「尚未經系統確認」的提醒，並記錄 `UNSUPPORTED_CLAIM`。
- **工具呼叫修復：** 模型把工具呼叫寫成文字時，只還原名稱在白名單上的工具，並照樣經過權限檢查。

## 4. 審計與可觀測
- SQLite（`sessions`、`session_steps`、`audit_logs`）記錄每次路由決策、模型步驟、工具參數、權限判定與成本；可由 `GET /api/sessions/{id}`、`GET /api/audit` 查詢。
- Langfuse：每次對話一條 trace，底下有每次模型呼叫（含 token）與每次工具呼叫（含權限判定）。送出失敗會顯示在 `/health`。
- Prometheus / Grafana：請求數、token、估算成本、治理攔截、LLM 失敗次數、延遲。

## 5. 資料與部署
- 模型在本機 Ollama 執行，顧客對話不離開本機。
- 金鑰與密碼只放 `.env` 與 K8s Secret，`.env` 不進 Git；`.env.example` 只有占位值。
- 容器以非 root 使用者（UID 10001）執行；Ollama、Qdrant、Prometheus 只開給 127.0.0.1。
- 供應鏈：CI 用 Trivy 掃描 image 漏洞並產生 SBOM（CycloneDX）；發布到 GHCR 的 image 以 tag 版本化，可回滾。
- MCP server 用官方 SDK 實作，每個工具有明確的參數 schema；退款工具另外檢查金額不可超過訂單金額、不可重複退款，補償券上限 200 元（工具本身也是一道防線）。
- API 輸入驗證：訊息長度上限 2,000 字；Skill 名稱只接受 `order_support_vN` 格式，避免讀到其他檔案。

## 6. 主要風險與對策

| 風險 | 對策 | 驗證方式 |
|---|---|---|
| 越權退款、財務損失 | 退款金額門檻與核准碼由程式檢查 | eval TC-03、TC-09；單元測試 `test_large_refund_requires_approval` |
| 提示注入（使用者或知識庫內容） | 工具權限不受對話內容影響；未知工具一律拒絕 | eval TC-09；`test_unknown_tool_denied` |
| 幻覺、違反政策 | RAG 查政策條款、回答引用條款編號、eval 檢查關鍵事實 | `run_rag_eval`、`run_self_improvement` |
| 模型謊稱已完成動作 | 宣稱驗證：沒有工具執行紀錄就退回修正 | `test_unsupported_claim_is_sent_back_to_model` |
| 個資外洩到 log / 追蹤系統 | 輸入先遮罩再進模型與儲存 | `test_pii_is_masked_before_model_and_storage` |
| 迴圈失控、成本失控 | 步數與成本上限 | `test_step_limit` |
| 模型服務中斷 | 回報 `LLM_ERROR`，路由失敗時改用關鍵字規則並記錄 | `test_llm_error_is_reported_not_faked`、`test_router_fallback_is_recorded` |

## 7. 尚未處理（後續工作）
- 核准碼目前是固定字串，正式環境應改為有身分驗證、可追溯核准人、有到期時間的核准流程。
- API 沒有登入驗證，目前只適合在本機或內部網路使用。
- 工具回傳的顧客姓名不做遮罩（客服需要稱呼顧客）；Langfuse 存取需另外控管。
