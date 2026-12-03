# ShopPulse 安全與治理說明（一頁式企業治理文件）

## 1. 權限控管（Least-Privilege Permission Matrix）
本平台於自建 Harness 層（`src/harness/permissions.py`）強制實施最小權限原則，不依賴 LLM 自律：

| 風險等級 | 對應 MCP 工具 | 授權策略 | 管控機制 |
| :--- | :--- | :--- | :--- |
| **READ_ONLY** | `search_policy_kb`, `list_policy_topics`, `lookup_order`, `calculate_discount` | 自動放行（ALLOW） | 寫入審計軌跡 |
| **LOW_RISK** | `create_escalation_ticket` | 自動放行（ALLOW） | 寫入工單與審計軌跡 |
| **HIGH_RISK** | `process_refund` | 條件審批（REQUIRE_APPROVAL） | 金額 $\le$ NT$1,000 自動核准；超過 **NT$1,000** 強制攔截，須財務主管核准碼（`SUPERVISOR_APPROVED`）後方可撥款 |
| **FORBIDDEN** | 未列於白名單之任何工具（如刪除資料庫） | 預設拒絕（DENY） | 立即阻斷並觸發告警計數 |

## 2. 全鏈路審計（End-to-End Auditability）
- **本地不可竄改審計庫**：每次對話皆配發唯一 `session_id`，所有 Orchestrator 路由決策、Worker 步驟、工具參數、權限判定與花費金額均持久化於 SQLite（`sessions`、`session_steps`、`audit_logs`），可透過 `GET /api/audit` 與 `GET /api/sessions/{id}` 即時調閱。
- **雲端/容器追蹤與監控**：系統同步將追蹤鏈送至 **Langfuse**，並透過 `/metrics` 暴露 Prometheus 指標至 **Grafana** 儀表板，即時監測異常攔截與成本趨勢。

## 3. 核心風險識別與緩解措施
1. **越權退款與財務損失風險**：透過硬編碼權限閘門攔截大額退款；折扣計算工具強制鎖定全站最高 20% 折扣上限（`POL-004`），杜絕提示詞誘導套利。
2. **AI 幻覺與法規違規風險**：強制透過 RAG 知識庫引用條款編號（如 `POL-002` 個人衛生用品拆封例外），並以自動化 Eval 測試集鎖定合規底線。
3. **無窮迴圈與 API 燒錢風險**：`BudgetTracker` 於每步執行前強制檢查 `MAX_AGENT_STEPS=6` 與 `MAX_SESSION_COST_USD=$0.05`，超標即安全熔斷中止。
