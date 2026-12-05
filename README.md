# ShopPulse：可自我改進的企業電商客服 AI Agent 平台

電商客服情境的 Multi-Agent 系統。模型在本機 Ollama 執行（`qwen3:8b` 對話、`bge-m3` embedding），外面包一層自建的 Agent Harness，負責權限、上限、存檔與續跑、驗證、審計和可觀測性。

## 系統架構

```text
顧客 / 網頁控制台（FastAPI :8000）
        │
        ▼
輸入護欄（src/harness/guardrails.py）  個資遮罩、提示注入偵測
        │
        ▼
Multi-Agent Orchestrator（src/agents/orchestrator.py）
  │  由 LLM 判斷要派哪些 Worker（模型失敗時改用關鍵字規則，並記錄 ROUTE_FALLBACK）
  ├── OrderSupportWorker        Skill：order_support_v1 / v2 / …
  └── ComplaintEscalationWorker Skill：complaint_triage / …
        │
        ▼
自建 Agent Harness（src/harness/）── 每一步：模型決定 → 權限 → 執行 → 結果回填 → 存檔
  ├── 資訊層  harness 共同規則 + Worker 的 Skill；工具清單來自 MCP tools/list
  ├── 執行層  PermissionGuard：白名單外一律拒絕；退款 > NT$1,000 需主管核准
  │           BudgetTracker：步數與成本上限（token 數取自模型 API 實際回傳）
  ├── 回饋層  宣稱驗證：回答說「已退款／已建立工單」卻沒執行對應工具 → 退回給模型修正
  └── 狀態層  SQLite：對話、每一步、每次權限判定、每個 Worker 的存檔點
              → 等待核准或超過上限的任務可以從斷點續跑（主管核准後由 harness 執行被核准的動作）
        │  MCP 協定（JSON-RPC 2.0 over stdio），兩個 server 都用官方 MCP Python SDK 實作
        ├──▶ MCP Server #1 kb_rag_server.py        政策知識庫 RAG：bge-m3 向量 + Qdrant
        └──▶ MCP Server #2 ecommerce_ops_server.py 訂單查詢、折扣計算、退款、客訴工單
        │
        ▼
模型：Ollama（qwen3:8b、bge-m3）── 任何 OpenAI 相容端點都可替換
向量資料庫：Qdrant（:6333）
可觀測：Prometheus + Grafana（:3001）、Langfuse（:3000，每次模型呼叫與工具呼叫都有紀錄）
部署：docker compose、Kubernetes（k8s/）、GitHub Actions（測試、RAG 評估閘門、Trivy 掃描、SBOM、GHCR 發布）
```

## 期末要求對照

| 要求 | 實作位置 |
|---|---|
| Repo + AGENTS.md + README + CI | `AGENTS.md`、`README.md`、`.github/workflows/ci.yml`（單元測試、真實 embedding 的 RAG 評估閘門、Docker build、Trivy、SBOM）、`release.yml`（推 tag 發布到 GHCR） |
| 自建 Harness：工具權限、步數 / 成本上限、狀態持久化 | `src/harness/agent_loop.py`、`permissions.py`、`budget.py`、`state_store.py`（含存檔點與續跑）、`guardrails.py` |
| ≥2 個自建 MCP server（含 RAG）+ 向量庫 + 評估報告 | `src/mcp_servers/kb_rag_server.py`、`ecommerce_ops_server.py`（官方 MCP SDK）、`src/rag/vector_store.py`（Qdrant）、`eval/run_rag_eval.py`、`eval/results/rag_eval_report.md` |
| Multi-Agent：Orchestrator + ≥2 Worker + Agent Skills | `src/agents/orchestrator.py`、`skills/*.md` |
| 自我改進：失敗 → 規則 / Skill → eval 改善 | `eval/run_self_improvement.py`、`eval/propose_skill_update.py`、`docs/SELF_IMPROVEMENT_LOG.md` |
| Compose 與 K8s、Grafana + Langfuse | `docker-compose.yml`、`k8s/`、`monitoring/`、`src/monitoring/telemetry.py` |
| 一頁安全與治理說明 | `docs/SECURITY_GOVERNANCE.md` |

## 評估結果

以下兩個區塊由評估腳本執行後自動寫入，數字是模型實際跑出來的結果。

### RAG 檢索評估（`python -m eval.run_rag_eval`）

<!-- RAG_EVAL:START -->
最近一次執行：Embedding `bge-m3`、16 份政策文件、24 題黃金問答集

| Recall@1 | Recall@3 | MRR |
|---|---|---|
| 100.00% | 100.00% | 1.0000 |

逐題結果：[eval/results/rag_eval_report.md](eval/results/rag_eval_report.md)
<!-- RAG_EVAL:END -->

### 自我改進實驗（`python -m eval.run_self_improvement`）

<!-- SELF_IMPROVEMENT:START -->
最近一次執行：2026-12-05T09:30:07｜模型 `qwen3:8b`｜10 題 × 1 次

| Skill 版本 | 通過 | 通過率 | 失敗題目 |
|---|---|---|---|
| order_support_v1 | 9/10 | 90.0% | TC-06 |
| order_support_v2 | 10/10 | 100.0% | 無 |

逐題結果與失敗題目的實際回答：[eval/results/self_improvement_report.md](eval/results/self_improvement_report.md)
<!-- SELF_IMPROVEMENT:END -->

**怎麼讀這個實驗：** 10 個客服任務（退款資格、衛生用品例外、大額審批、折扣上限、RAG 查詢、雙 Agent 協作、提示注入、不存在的訂單），用程式檢查 Agent 實際呼叫了哪些工具、回答裡有沒有關鍵資訊，不看模型自己說了什麼。模型輸出有隨機性，題數也少，差一題就是 10 個百分點；要更可靠可加 `--repeats 3`。每次執行與人工說明都記在 [`docs/SELF_IMPROVEMENT_LOG.md`](docs/SELF_IMPROVEMENT_LOG.md)。

**自我改進的流程：**
1. `python -m eval.run_self_improvement`：跑 eval，報告列出失敗題目與模型的實際回答。
2. `python -m eval.propose_skill_update --skill order_support_v2 --new-name order_support_v3`：把失敗軌跡交給模型草擬新版 Skill（客訴 Worker 的問題用 `--skill complaint_triage --new-name complaint_triage_v2`）。
3. 人工審核草稿後，執行 `python -m eval.run_self_improvement --skills order_support_v2 order_support_v3` 比較新舊版本（客訴 Skill 加 `--complaint-skills complaint_triage complaint_triage_v2`）。
4. 在自我改進紀錄寫下人工說明。

## 主要功能

| 功能 | 說明 | 在哪裡看得到 |
|---|---|---|
| 權限與人工核准 | 大額退款被擋下，狀態 `PENDING_APPROVAL`；主管在控制台填核准碼按「續跑」，harness 執行被核准的退款 | 控制台情境 ②、`/api/audit` |
| 從斷點續跑 | 每個 Worker 每一步都存檔；等待核准、超過步數上限、模型中斷的任務都能接續 | `POST /api/sessions/{id}/resume` |
| 宣稱驗證 | 回答說「已退款／已建立工單」卻沒成功執行對應工具，harness 退回給模型修正 | 狀態紀錄 `VERIFY_FAILED`、Grafana 治理事件 |
| 輸入護欄 | 手機、Email、身分證、卡號在進模型前遮罩；疑似提示注入會標記 | 控制台的黃色標籤 |
| 工具呼叫修復 | 本地模型把工具呼叫寫成文字時，harness 只還原「已登錄工具」的呼叫並標記 | 狀態紀錄 `recovered_from_text` |

## 快速開始

完整步驟見操作手冊。最短流程：

```bash
cp .env.example .env                       # 修改裡面的密碼
docker compose up -d --build
docker compose exec ollama ollama pull qwen3:8b
docker compose exec ollama ollama pull bge-m3
# 打開 http://localhost:8000

docker compose run --rm eval pytest -v                                  # harness 單元測試（不需要模型）
docker compose run --rm eval python -m eval.run_rag_eval --save-baseline
docker compose run --rm eval python -m eval.run_self_improvement
```

Kubernetes（Docker Desktop 內建）：

```bash
kubectl apply -f k8s/namespace.yaml
kubectl create secret generic shoppulse-secret -n shoppulse --from-env-file=.env
kubectl apply -f k8s/all-in-one.yaml
kubectl get pods,svc -n shoppulse          # http://localhost:30080
```

發布 image 到 GHCR：`git tag v1.0.0 && git push origin v1.0.0`。

## 網址

| 服務 | 網址 | 說明 |
|---|---|---|
| 客服控制台 | http://localhost:8000 | 上方顯示模型連線狀態 |
| Grafana | http://localhost:3001 | 帳號 admin，密碼為 `.env` 的 `GRAFANA_ADMIN_PASSWORD`；Dashboards → ShopPulse Enterprise AI Agent Overview |
| Langfuse | http://localhost:3000 | 帳密為 `.env` 的 `LANGFUSE_INIT_USER_EMAIL` / `PASSWORD`；左側 Tracing |
| Qdrant | http://localhost:6333/dashboard | 看得到 `policies_bge_m3` collection |
| K8s 版 API | http://localhost:30080 | |

兩個 MCP server 也可以單獨用 MCP Inspector 測試：`npx @modelcontextprotocol/inspector python -m src.mcp_servers.kb_rag_server`。

## 已知限制

- 本機 CPU 推論，一個請求通常要 1–3 分鐘；有 NVIDIA 顯卡會快很多。
- 知識庫只有 16 份政策文件，RAG 分數高不代表大規模時也一樣好。
- 宣稱驗證與提示注入偵測都是規則比對，只涵蓋已知的說法；真正的防線是工具權限。
- 狀態存在 SQLite，所以 K8s 只跑 1 個副本；要水平擴充需改用 PostgreSQL。
- 核准碼是固定字串，正式環境應改成有身分驗證的核准流程。
