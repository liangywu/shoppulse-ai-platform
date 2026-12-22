# AGENTS.md

給在這個 repo 工作的人與 coding agent 的專案說明。

## 專案結構
- `src/harness/`：自建 Agent Harness（agent loop、權限、上限、存檔與續跑、宣稱驗證、輸入護欄）
- `src/agents/orchestrator.py`：Multi-Agent 路由與 Worker 執行
- `src/llm/client.py`：唯一呼叫模型的地方（OpenAI 相容端點，預設本機 Ollama）
- `src/mcp_servers/`：兩個自建 MCP server（官方 MCP Python SDK，stdio）與自建的輕量 client
- `src/rag/vector_store.py`：Qdrant 向量資料庫（embedding 模型 + cosine 檢索）
- `skills/`：Worker 的 Skill（Markdown），`order_support_vN`、`complaint_triage_vN` 依版本號遞增
- `compose.yaml`：全套服務一行啟動（`docker compose up --build`，不需要先建立 `.env`，模型由 `ollama-init` 自動下載）
- `k8s/`：Kubernetes manifest，含 `kustomization.yaml`；CI 以 kustomize build + kubeconform 驗證
- `docs/EVAL.md`：S2 RAG 評估與 S3 自我改進前後數字
- `docs/GOVERNANCE.md`：一頁治理說明（工具權限、主要風險、留下哪些紀錄）；詳細版 `docs/SECURITY_GOVERNANCE.md`
- `docs/AI_USAGE.md`、`CONTRIBUTIONS.md`：AI 使用說明與分工（個人專案）
- `docs/DEMO.md`：S6 發表腳本與 Q&A 預備
- `docs/evidence/`：截圖與匯出檔證據（必須來自本機實際執行）
- `docs/SELF_IMPROVEMENT_LOG.md`：每次 eval 與 Skill 修改的紀錄
- `eval/`：RAG 評估、自我改進實驗、Skill 改進草擬
- `tests/`：harness 機制的單元測試（用 FakeLLM，不需要模型）

## 開發環境
- Python 3.12；相依：`pip install -r requirements.txt`
- 整套啟動：`docker compose up --build`（自動下載 qwen3:8b、bge-m3 模型）
- 只起模型與向量庫：`docker compose up -d ollama qdrant` 後 `ollama pull qwen3:8b`、`ollama pull bge-m3`
- 不想在本機裝 Python：`docker compose run --rm eval <指令>`

## 送出前必須通過
```bash
pytest -v
python -m eval.run_rag_eval --baseline eval/results/rag_baseline.json
```
改了 `skills/`、`src/harness/` 或 `src/agents/` 時，另外跑 `python -m eval.run_self_improvement`，並把報告一起提交。
改了 `compose.yaml` 或 `k8s/` 時，確認 CI 的 `compose-validate` 與 `k8s-validate` job 通過。

## 版本
- 評分只看 `v1.0` tag。main 的 CI 全部通過後，`.github/workflows/tag-v1.yml` 會在 `v1.0` 不存在時自動建立；tag 已存在時不移動。改版若要更新評分版本：先確認 main 的 CI 通過，再把 `v1.0` 移到該 commit（或先刪除遠端 `v1.0` tag，讓 CI 重新建立）。

## 規則
- 所有模型呼叫都經過 `src/llm/client.py`；模型失敗要回報 `LLM_ERROR`，不可退回寫死的規則假裝成功。
- 所有工具呼叫都經過 `SelfBuiltAgentLoop` 與 `PermissionGuard`，不可繞過。
- 不可把 `process_refund` 移出 `HIGH_RISK`，不可移除 NT$1,000 人工審批門檻。
- 真實金鑰與密碼只放 `.env`（或 K8s Secret），不寫進程式碼；`compose.yaml` 裡的預設值僅供本機 demo 一行啟動，正式環境必須用 `.env` 覆蓋，不可把真實密碼填進預設值。
- 評估報告的數字必須來自實際執行；不可手改報告或在評估程式裡寫死結果。
- 修改 Skill 要建立新版本檔（例如 `order_support_v3.md`），保留舊版以便比較，並在 `docs/SELF_IMPROVEMENT_LOG.md` 寫下人工說明。
- 不可移除輸入護欄、宣稱驗證或存檔點；新增會改變外部狀態的工具時，要同步加進 `PermissionGuard` 與 `CLAIM_CHECKS`。
- README 的評分對照（S1–S6 與加分項目）必須指到實際存在的檔案或截圖；新增證據時同步更新對照表與 `docs/evidence/README.md`。
