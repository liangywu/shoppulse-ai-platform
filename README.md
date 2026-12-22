# ShopPulse：可自我改進的企業電商客服 AI Agent 平台

電商客服情境的 Multi-Agent 系統，個人期末專案。模型在本機 Ollama 執行（預設 `qwen3:8b` 對話、`bge-m3` embedding；2026-12-22 實測 4b 工具呼叫不穩定（常只敘述計畫）、8b 加速度優化後情境① 164 秒、情境②攔截 113 秒加續跑 61 秒，見 `docs/DEMO.md`），外面包一層自建的 Agent Harness，負責權限、上限、存檔與續跑、驗證、審計和可觀測性。

## 一行指令啟動

需要 Docker 與 Docker Compose v2.24 以上。在 repo 根目錄執行：

```bash
docker compose up --build
```

不需要先建立 `.env`，也不用手動下載模型：`ollama-init` 服務會自動 pull `qwen3:8b` 與 `bge-m3`（`.env` 改 `LLM_MODEL` 時 pull 對應模型），API 等模型就緒後才啟動。第一次啟動要下載約 6.4 GB 模型，請等控制台能打開再操作：http://localhost:8000

想改密碼或模型時，再複製 `.env.example` 成 `.env` 覆蓋預設值（`.env` 不進 Git）。compose 裡的預設密碼僅供本機 demo，正式環境必須改掉。

## 系統架構

```mermaid
flowchart TD
    U[顧客 / 網頁控制台 FastAPI :8000] --> G[輸入護欄 guardrails.py<br/>個資遮罩、提示注入偵測]
    G --> O[Multi-Agent Orchestrator<br/>orchestrator.py]
    O --> W1[OrderSupportWorker<br/>Skill: order_support_v2]
    O --> W2[ComplaintEscalationWorker<br/>Skill: complaint_triage]
    W1 --> H[自建 Agent Harness<br/>agent_loop / permissions / budget / state_store]
    W2 --> H
    H -->|MCP JSON-RPC over stdio| M1[MCP Server: kb_rag_server.py<br/>政策 RAG]
    H -->|MCP JSON-RPC over stdio| M2[MCP Server: ecommerce_ops_server.py<br/>訂單 / 折扣 / 退款 / 工單]
    M1 --> Q[(Qdrant 向量資料庫)]
    H --> L[Ollama qwen3:8b / bge-m3]
    H --> S[(SQLite 狀態與審計)]
    H --> T[Prometheus + Grafana / Langfuse]
```

每一步的流程是「模型決定 → 權限檢查 → 執行工具 → 結果回填 → 存檔」，直到任務完成、等待人工核准，或碰到步數／成本上限。等待核准或超過上限的任務可以從存檔點續跑。

## 評分對照（S1–S6 與加分項目）

| 代碼 | 項目 | 證據（檔案或截圖） |
|---|---|---|
| S1 | Agent 與工具 | 自建 loop：[`src/harness/agent_loop.py`](src/harness/agent_loop.py)；步數上限 8 步：[`src/harness/budget.py`](src/harness/budget.py)；兩個自建 MCP server 共 6 個工具：[`src/mcp_servers/kb_rag_server.py`](src/mcp_servers/kb_rag_server.py)、[`src/mcp_servers/ecommerce_ops_server.py`](src/mcp_servers/ecommerce_ops_server.py)；危險工具人工確認（退款 > NT$1,000 需核准）：[`src/harness/permissions.py`](src/harness/permissions.py)；實際畫面：[`docs/evidence/demo.png`](docs/evidence/demo.png)（大額退款被攔下）、[`docs/evidence/demo-resume.png`](docs/evidence/demo-resume.png)（主管核准後完成） |
| S2 | RAG 與小型評估 | 向量檢索：[`src/rag/vector_store.py`](src/rag/vector_store.py)（Qdrant + bge-m3，回傳政策編號 POL-xxx 作為引用來源）；24 題評估集：[`eval/rag_golden.jsonl`](eval/rag_golden.jsonl)；正確率數字：[`docs/EVAL.md`](docs/EVAL.md) |
| S3 | 一次自我改進 | 失敗案例 TC-06 → 改 Skill → 同一份 10 題重跑 90% → 100%：[`docs/EVAL.md`](docs/EVAL.md)、[`skills/order_support_v1.md`](skills/order_support_v1.md)、[`skills/order_support_v2.md`](skills/order_support_v2.md)、[`eval/results/self_improvement_report.md`](eval/results/self_improvement_report.md) |
| S4 | 容器化與 CI | 一行啟動：[`compose.yaml`](compose.yaml)；GitHub Actions 跑測試：[`.github/workflows/ci.yml`](.github/workflows/ci.yml)（單元測試、RAG 評估閘門、compose 設定驗證、K8s 驗證、Docker build、Trivy、SBOM）；綠燈證據：[`docs/evidence/ci-green.png`](docs/evidence/ci-green.png) |
| S5 | 文件 | 本 README（啟動步驟、架構圖、評分對照）；一頁治理說明：[`docs/GOVERNANCE.md`](docs/GOVERNANCE.md)（工具權限、主要風險、留下哪些紀錄） |
| S6 | 發表 | Demo 腳本、計時與備案：[`docs/DEMO.md`](docs/DEMO.md)；現場走完一個任務並說明架構 |
| 加分 | Multi-Agent | Orchestrator + 2 個 Worker，使用 Agent Skills：[`src/agents/orchestrator.py`](src/agents/orchestrator.py)、[`skills/`](skills/)；雙 Worker 執行紀錄見自我改進報告 TC-08 |
| 加分 | 狀態持久化 | 每步 checkpoint 存 SQLite，中斷／等待核准可續跑：[`src/harness/state_store.py`](src/harness/state_store.py)、`tests/test_platform.py` 的 resume 測試；續跑實際畫面：[`docs/evidence/demo-resume.png`](docs/evidence/demo-resume.png) |
| 加分 | K8s | Manifest：[`k8s/`](k8s/)（含 `kustomization.yaml`）；CI 以 kustomize build + kubeconform 驗證：[`.github/workflows/ci.yml`](.github/workflows/ci.yml) 的 `k8s-validate` job |
| 加分 | 監測 | Grafana dashboard 與 Langfuse trace 設定：[`monitoring/`](monitoring/)、[`src/monitoring/telemetry.py`](src/monitoring/telemetry.py)；本機截圖：[`docs/evidence/grafana.png`](docs/evidence/grafana.png) |
| 加分 | 安全 | CI 以 Trivy 掃描映像並產生 SBOM：[`.github/workflows/ci.yml`](.github/workflows/ci.yml) 的 `docker-build` job；掃描結果證據：[`docs/evidence/trivy.png`](docs/evidence/trivy.png) |

其他文件：[`AGENTS.md`](AGENTS.md)（給 coding agent 的專案說明）、[`docs/AI_USAGE.md`](docs/AI_USAGE.md)（AI 使用說明）、[`CONTRIBUTIONS.md`](CONTRIBUTIONS.md)（分工）、[`docs/SECURITY_GOVERNANCE.md`](docs/SECURITY_GOVERNANCE.md)（治理詳細版）、[`docs/SELF_IMPROVEMENT_LOG.md`](docs/SELF_IMPROVEMENT_LOG.md)（自我改進紀錄）。

評分版本為 `v1.0` tag，指向 main 上 CI 全部通過的 commit。`v1.0` 不存在時，[`.github/workflows/tag-v1.yml`](.github/workflows/tag-v1.yml) 會在 CI 通過後自動建立；之後改版，則在確認 CI 通過後把 `v1.0` 移到新的 commit。

## 評估結果

以下兩個區塊由評估腳本執行後自動寫入，數字是模型實際跑出來的結果。完整說明見 [`docs/EVAL.md`](docs/EVAL.md)。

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

## 測試與評估指令

```bash
docker compose run --rm eval pytest -v                                  # harness 單元測試（不需要模型）
docker compose run --rm eval python -m eval.run_rag_eval --save-baseline
docker compose run --rm eval python -m eval.run_self_improvement
```

Kubernetes（Docker Desktop 內建；模型與向量庫沿用 compose 那一套）：

```bash
kubectl apply -k k8s/
kubectl create secret generic shoppulse-secret -n shoppulse --from-env-file=.env
kubectl get pods,svc -n shoppulse          # http://localhost:30080
```

## 網址

| 服務 | 網址 | 說明 |
|---|---|---|
| 客服控制台 | http://localhost:8000 | 上方顯示模型連線狀態 |
| Grafana | http://localhost:3001 | 帳號 admin，密碼預設 admin（可用 `.env` 的 `GRAFANA_ADMIN_PASSWORD` 改）；Dashboards → ShopPulse Enterprise AI Agent Overview |
| Langfuse | http://localhost:3000 | 帳號 admin@shoppulse.local，密碼預設 change-me-please（可用 `.env` 改）；左側 Tracing |
| Qdrant | http://localhost:6333/dashboard | 看得到 `policies_bge_m3` collection |
| K8s 版 API | http://localhost:30080 | |

兩個 MCP server 也可以單獨用 MCP Inspector 測試：`npx @modelcontextprotocol/inspector python -m src.mcp_servers.kb_rag_server`。

## 已知限制

- 本機 CPU 推論延遲高：優化前 qwen3:8b 單一任務超過 350 秒；加上原生介面關思考、輸出上限、政策查詢去重、路由快速路徑後，2026-12-22 實機情境① 164 秒、情境② 113+61 秒（證據見 `docs/evidence/`）。Demo 前請照 [`docs/DEMO.md`](docs/DEMO.md) 輕量模式暖機。
- 知識庫只有 16 份政策文件，RAG 分數高不代表大規模時也一樣好。
- 宣稱驗證與提示注入偵測都是規則比對，只涵蓋已知的說法；真正的防線是工具權限。
- 狀態存在 SQLite，所以 K8s 只跑 1 個副本；要水平擴充需改用 PostgreSQL。
- 核准碼是固定字串，正式環境應改成有身分驗證的核准流程。
- compose 裡的預設密碼僅供本機 demo；要對外開放前必須用 `.env` 全部改掉。
