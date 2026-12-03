# ShopPulse — 自改進企業級 AI 電商客服平台

本專案為期末實戰專題，針對電商客服情境從零打造的企業級 Multi-Agent 系統，完整涵蓋 **自建 Agent Harness、雙自建 MCP Server（含 RAG 向量庫）、Multi-Agent + Agent Skills、自我改進實證、Docker Compose / Kubernetes 部署、Grafana + Langfuse 監測** 與 **安全治理文件**。

## 系統架構圖

```text
Customer / Web Console (FastAPI :8000)
        │
        ▼
Multi-Agent Orchestrator (src/agents/orchestrator.py)
  ├── OrderSupportWorker (Skill: order_support_v1 / v2)
  └── ComplaintEscalationWorker (Skill: complaint_triage)
        │
        ▼
Self-Built Agent Harness (src/harness/)
  ├── PermissionGuard (最小權限矩陣 / >NT$1000 退款攔截審批)
  ├── BudgetTracker   (Max 6 Steps / Max $0.05 USD 熔斷保護)
  └── SQLiteStateStore (Session 狀態持久化 + 不可竄改 Audit Logs)
        │ (JSON-RPC 2.0 over stdio)
        ├──▶ Custom MCP Server #1: kb_rag_server.py (持久化向量資料庫 RAG)
        └──▶ Custom MCP Server #2: ecommerce_ops_server.py (訂單/折扣/退款/工單)
        │
        ▼
Observability & Deployment
  ├── Prometheus + Grafana (:3001)  /  Langfuse (:3000)
  └── docker-compose.yml  &  k8s/all-in-one.yaml  &  GitHub Actions CI
```

## 期末評分項目對照表

| 評分項目 | 對應檔案與實作位置 |
| :--- | :--- |
| **Repo + AGENTS.md + README + CI** | `AGENTS.md`, `README.md`, `.github/workflows/ci.yml` |
| **自建 Agent Harness** | `src/harness/agent_loop.py`, `permissions.py`, `budget.py`, `state_store.py` |
| **≥2 自建 MCP Server + 向量庫 RAG + 評估報告** | `src/mcp_servers/kb_rag_server.py`, `ecommerce_ops_server.py`, `src/rag/vector_store.py`, `eval/run_rag_eval.py` |
| **Multi-Agent (Orchestrator + 2 Workers) + Skills** | `src/agents/orchestrator.py`, `skills/order_support_v1.md`, `order_support_v2.md`, `complaint_triage.md` |
| **自我改進實證（失敗 → Skill → Eval 改善）** | `eval/run_self_improvement.py`, `eval/results/self_improvement_report.json` |
| **Compose & K8s + Grafana & Langfuse** | `docker-compose.yml`, `k8s/all-in-one.yaml`, `monitoring/`, `src/monitoring/telemetry.py` |
| **一頁安全與治理說明** | `docs/SECURITY_GOVERNANCE.md` |

## 快速啟動

詳細零基礎步驟請見 [`docs/LAZY_START_GUIDE.md`](docs/LAZY_START_GUIDE.md)。

```bash
# 1. Docker Compose 一鍵啟動 (API + Prometheus + Grafana + Langfuse)
docker compose up --build

# 2. 執行自動化測試與評估報告
pytest -v
python eval/run_rag_eval.py
python eval/run_self_improvement.py

# 3. Kubernetes 部署
kubectl apply -f k8s/all-in-one.yaml
```
