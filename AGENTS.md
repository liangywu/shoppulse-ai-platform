# AGENTS.md — ShopPulse 企業級 AI Agent 協作與工程規範

本文件規範人類工程師與 AI Coding Agents 在本專案中的架構邊界、安全底線與開發工作流。

## 1. 系統架構邊界
- **自建 Harness (`src/harness/`)**：所有 LLM 推理與工具呼叫必須經過 `SelfBuiltAgentLoop`，嚴禁繞過 `PermissionGuard` 或 `BudgetTracker`。
- **MCP 工具隔離 (`src/mcp_servers/`)**：所有知識庫檢索與電商資料庫操作必須封裝於獨立的 JSON-RPC stdio MCP Server（`kb_rag_server.py` 與 `ecommerce_ops_server.py`）。
- **Agent Skills (`skills/`)**：業務規則必須宣告於 Markdown Skill 檔，並透過 `eval/run_self_improvement.py` 驗證改動是否提升 Eval 指標。

## 2. 安全與治理底線
- 不可將 `process_refund` 移出 `HIGH_RISK` 清單，亦不可移除 NT$1,000 人工審批門檻。
- 不可在程式碼或 Git 紀錄中硬編碼真實 API Key；一律透過 `.env` 或 K8s Secret 注入。
- 任何高風險或拒絕事件必須寫入 `SQLiteStateStore.audit_logs`。

## 3. 驗證指令
修改任何程式碼或 Skill 後，必須全數通過下列指令方可提交：
```bash
pytest -v
python eval/run_rag_eval.py
python eval/run_self_improvement.py
```
