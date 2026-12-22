# AI 使用說明

本專案為個人專案。以下說明開發與改版過程中 AI 工具的使用方式，以及系統執行期使用的模型（兩者分開列，避免混淆）。

## 開發與改版使用的 AI 工具

| 工具 | 用在哪些部分 |
|---|---|
| Muse（Meta 的個人 AI 助理） | 對照期末評分標準逐項檢查 repo（S1–S6 與加分項目、必備檔案、tag）；依檢查結果協助改版：compose 一行啟動設定、README 評分對照、評估與治理文件彙整、CI 的 K8s 驗證（kustomize build + kubeconform）與 compose 設定驗證、demo 腳本；執行測試並協助推送到 GitHub、確認 CI 結果；2026-12-22 依作者本機實測做速度與穩定性修正：輸出上限、提示詞精簡、政策查詢去重、路由快速路徑、輕量模式、改走 Ollama 原生介面關思考、示範訂單重置按鈕；試過 qwen3:4b 但工具呼叫不穩定，預設維持 qwen3:8b |
| Claude（Anthropic 的 AI 助理） | 2026-12-05 改版：模型呼叫改走真實模型端點、harness 的原生工具呼叫迴圈、RAG 改用真實 embedding 與 24 題評估集、自我改進實驗腳本、單元測試、Langfuse／Grafana 監測、compose／K8s／CI 設定、README 與治理文件初版 |

作者負責：決定專案主題與架構方向、確認改版內容是否符合課程要求、現場 demo 與 Q&A。評估數字（RAG Recall、自我改進通過率）來自實際執行評估腳本的報告，AI 未代填或修改數字。

## 系統執行期使用的模型（專案本身的元件，不是開發工具）

| 模型 | 用途 |
|---|---|
| `qwen3:8b`（本機 Ollama 預設） | 對話模型：Orchestrator 路由、Worker 決定下一步與工具呼叫、回覆顧客 |
| `bge-m3`（本機 Ollama） | Embedding 模型：政策文件與查詢轉向量，供 Qdrant 檢索 |

模型在本機執行，顧客對話不送到雲端。任何 OpenAI 相容端點都可透過 `.env` 替換對話與 embedding 模型。
