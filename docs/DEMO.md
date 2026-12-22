# Demo 腳本（S6 發表）

目標：在時間內走完一個完整任務，並說明架構。原則是任務短、路徑確定、事先暖機。
2026-12-22 本機實測：優化前 qwen3:8b 情境①超過 350 秒；試過 qwen3:4b 但工具呼叫不穩定
（常只敘述計畫、不真的呼叫工具），故預設維持 qwen3:8b，速度靠優化（原生介面關思考、
輸出上限 320 token、政策只查一次、無客訴關鍵字不呼叫路由模型）。
優化後實機：情境① 164 秒完整退款；情境②攔截 113 秒、主管核准續跑 61 秒完成
（截圖見 `docs/evidence/demo.png`、`demo-resume.png`）。

## 輕量模式啟動（PowerShell，demo 用這個）

只開必要服務（ollama、qdrant、api），不開 Langfuse/Grafana/Prometheus，省記憶體與 CPU。
在專案資料夾依序打（每一行打完按 Enter）：

```powershell
docker compose stop langfuse langfuse-db grafana prometheus
$env:LANGFUSE_ENABLED = "false"
docker compose up -d --build ollama qdrant shoppulse-api
docker compose ps
```

- `docker compose ps` 應該只看到 ollama、qdrant、shoppulse-api 在跑（ollama-init 已結束是正常）。
- api 不再相依 langfuse，所以重啟 api 不會把監測服務拉回來。
- 開 http://localhost:8000 ，確認上方顯示模型 `qwen3:8b`、MCP 工具 6 個。
- 先按控制台「重置示範訂單」，把訂單狀態還原（先前測試退款過的訂單會變回 DELIVERED）。
- 暖機：先送一題「買多少錢以上不用付運費？」讓模型載入記憶體（keep-alive 30 分鐘），
  順便確認回答引用 POL-005。暖機那題慢是正常的，之後不要關 Docker。
- 關閉：`docker compose down`（**不要加 `-v`**，會刪掉已下載模型）。

完整版（一行啟動，含監測）仍是 `docker compose up --build`；Grafana/Langfuse 截圖另外開完整版拍，不要在 demo 當天才第一次開。

## 計時與截圖（重測時做）

1. 情境①：按控制台情境①送出，計時到回覆完成，截圖（要看得到回覆與秒數）。
2. 情境②：按情境②（ORD-1003 大額退款）送出 → 應被攔下顯示待主管核准，截圖；
   填核准碼 `SUPERVISOR_APPROVED` 按「主管核准後續跑」，等完成後截圖。
3. 截圖存好交給 Muse 放進 `docs/evidence/`；CI 綠燈與 Trivy 截圖在 GitHub Actions 頁拍。

## 腳本（約 5–8 分鐘，依老師給的時間調整）

### 1. 一句話介紹 + 架構（1 分鐘）

「ShopPulse 是電商客服 Multi-Agent 系統：Orchestrator 把請求派給訂單客服和客訴兩個 Worker，每個 Worker 在自建 harness 裡跑 agent loop，工具透過兩個自建 MCP server 執行，權限、上限、存檔都由 harness 用程式強制，不靠模型自律。」同時秀 README 的架構圖。

### 2. 主任務：大額退款被攔下 → 人工核准 → 續跑完成（核心，約 3 分鐘）

在控制台送出：

> 我買的降噪耳機想退貨，訂單編號 ORD-1003，金額 3200 元，簽收 4 天還沒拆封，請幫我退款。

預期流程（邊等邊講）：

- Orchestrator 路由到 OrderSupportWorker。
- Worker 先呼叫 `lookup_order` 查訂單、可能查 `search_policy_kb` 確認政策。
- 呼叫 `process_refund` 時，金額 NT$3,200 超過 NT$1,000 門檻，被 PermissionGuard 攔下，狀態 `PENDING_APPROVAL`，退款沒有執行。這一步要強調：危險工具要人確認，而且是程式擋的，不是模型自己決定。
- 主管在控制台填核准碼按「續跑」，harness 執行當初被攔下的那一筆退款（狀態持久化、從存檔點續跑），模型依結果回覆顧客。
- 打開 `/api/audit` 或控制台紀錄，秀工具呼叫與權限判定的審計軌跡。

### 3. RAG 引用（約 1 分鐘）

送出：

> 買多少錢以上不用付運費？

預期：呼叫 `search_policy_kb` 檢索政策，回答免運門檻並引用 POL-005。接著秀 `docs/EVAL.md`：24 題評估 Recall@1 100%。

### 4. 自我改進與文件（約 1 分鐘）

秀 `docs/EVAL.md` 的 S3 表格：TC-06 失敗 → 改 Skill v2 → 同一份 10 題 90% 到 100%。再秀 README 評分對照表，說明每項證據在哪個檔案。

### 5. 收尾（30 秒）

一句話總結限制與下一步：CPU 延遲、知識庫只有 16 份文件、核准碼是固定字串需改正式身分驗證。

## 備用題（主任務不穩時換）

- 一般退款自動核准：ORD-1001（NT$850、簽收 3 天）退貨，應直接完成退款。
- 衛生用品拆封不退：ORD-1002（電動牙刷已拆封）退貨，應婉拒並引用 POL-002。
- 折扣上限：問 VIP 疊加活動折扣，`calculate_discount` 應套用最高 20% 上限並引用 POL-004。
- 雙 Agent：ORD-1005 玻璃濾杯破損 + 客訴情緒，應同時處理退款與客訴工單（補償券 VIP 200 元）。

## Q&A 預備

- 為什麼 RAG 是 100%？知識庫只有 16 份文件、題目與主題對應明確；這量的是檢索正確率，不是大規模場景的保證，文件裡有寫限制。
- 自我改進只跑一次可信嗎？每題 1 次、差一題 10 個百分點，所以報告同時給逐題明細和 tokens／秒數變化；重跑可加 `--repeats 3`。
- 核准碼寫死安全嗎？不安全，這是 demo 用的固定字串，治理文件有揭露；正式版要改有身分驗證、可追溯核准人的流程。防線的重點是「模型自己無法核准」，核准動作由 harness 執行。
- 為什麼不用現成 agent 框架？課程要求自建 agent loop；harness 把權限、上限、存檔、宣稱驗證都做成程式強制，這是本專案的核心。
- 模型換雲端可以嗎？可以，任何 OpenAI 相容端點改 `.env` 即可；本機 Ollama 是為了資料不出本機與零成本。
- K8s 為什麼只有 1 個副本？狀態在 SQLite 單一檔案；水平擴充要換 PostgreSQL 等共用資料庫。
