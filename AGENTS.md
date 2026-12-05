# AGENTS.md

給在這個 repo 工作的人與 coding agent 的專案說明。

## 專案結構
- `src/harness/`：自建 Agent Harness（agent loop、權限、上限、存檔與續跑、宣稱驗證、輸入護欄）
- `src/agents/orchestrator.py`：Multi-Agent 路由與 Worker 執行
- `src/llm/client.py`：唯一呼叫模型的地方（OpenAI 相容端點，預設本機 Ollama）
- `src/mcp_servers/`：兩個自建 MCP server（官方 MCP Python SDK，stdio）與自建的輕量 client
- `src/rag/vector_store.py`：Qdrant 向量資料庫（embedding 模型 + cosine 檢索）
- `skills/`：Worker 的 Skill（Markdown），`order_support_vN`、`complaint_triage_vN` 依版本號遞增
- `docs/SELF_IMPROVEMENT_LOG.md`：每次 eval 與 Skill 修改的紀錄
- `eval/`：RAG 評估、自我改進實驗、Skill 改進草擬
- `tests/`：harness 機制的單元測試（用 FakeLLM，不需要模型）

## 開發環境
- Python 3.12；相依：`pip install -r requirements.txt`
- 模型與向量庫：`docker compose up -d ollama qdrant` 後 `ollama pull qwen3:8b`、`ollama pull bge-m3`
- 不想在本機裝 Python：`docker compose run --rm eval <指令>`

## 送出前必須通過
```bash
pytest -v
python -m eval.run_rag_eval --baseline eval/results/rag_baseline.json
```
改了 `skills/`、`src/harness/` 或 `src/agents/` 時，另外跑 `python -m eval.run_self_improvement`，並把報告一起提交。

## 規則
- 所有模型呼叫都經過 `src/llm/client.py`；模型失敗要回報 `LLM_ERROR`，不可退回寫死的規則假裝成功。
- 所有工具呼叫都經過 `SelfBuiltAgentLoop` 與 `PermissionGuard`，不可繞過。
- 不可把 `process_refund` 移出 `HIGH_RISK`，不可移除 NT$1,000 人工審批門檻。
- 金鑰與密碼只放 `.env`（或 K8s Secret），不寫進程式碼與 `.env.example`。
- 評估報告的數字必須來自實際執行；不可手改報告或在評估程式裡寫死結果。
- 修改 Skill 要建立新版本檔（例如 `order_support_v3.md`），保留舊版以便比較，並在 `docs/SELF_IMPROVEMENT_LOG.md` 寫下人工說明。
- 不可移除輸入護欄、宣稱驗證或存檔點；新增會改變外部狀態的工具時，要同步加進 `PermissionGuard` 與 `CLAIM_CHECKS`。
