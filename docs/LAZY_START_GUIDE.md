# 完全外行也能拿高分：懶人啟動與 12 分鐘錄影操作手冊

你不需要懂任何程式碼，只要照著下面 4 個步驟複製貼上指令即可完成展示與繳交。

## 步驟 1：在本機啟動系統（免 API Key 即可跑）
打開終端機（Windows 可用 PowerShell 或 WSL2，Mac 用終端機），進入解壓縮後的 `shoppulse-ai-platform` 資料夾，執行：

### 方法 A：使用 Docker 一鍵啟動（最推薦，Grafana + Langfuse 一次全開）
```bash
docker compose up --build
```
啟動後打開瀏覽器：
- **AI 客服控制台**：http://localhost:8000
- **Grafana 監控儀表板**：http://localhost:3001 （帳密皆為 `admin`）
- **Langfuse 追蹤介面**：http://localhost:3000

### 方法 B：單純用 Python 啟動（若電腦沒裝 Docker）
```bash
pip install -r requirements.txt
uvicorn src.api.server:app --reload --port 8000
```
打開瀏覽器：http://localhost:8000

## 步驟 2：執行自動化測試與「自我改進」實驗
開另一個終端機視窗，貼上這三行指令（錄影時可直接照做）：
```bash
pytest -v
python eval/run_rag_eval.py
python eval/run_self_improvement.py
```
你會親眼看到：
- RAG 向量檢索 **Recall@3 = 100%**
- 自我改進實驗：**v1 基準版 62.5%（暴露衛生用品誤退款與折扣超限失敗） → v2 改進版 100.0%（+37.5% 提升）**

## 步驟 3：K8s 部署展示指令（若使用 Docker Desktop 內建 Kubernetes 或 Minikube）
```bash
docker build -t shoppulse-ai-platform:latest .
kubectl apply -f k8s/all-in-one.yaml
kubectl get pods,svc -n shoppulse
```
接著打開 http://localhost:30080 即可證明 K8s 正常運行。

## 步驟 4：12 分鐘 Demo 影片照唸腳本
1. **0:00 – 2:30（GitHub 與 CI）**：打開你的 GitHub Repo，滑過 `README.md`、`AGENTS.md`，點開 **Actions** 頁籤展示全綠燈的 CI 自動化測試。
2. **2:30 – 6:30（網頁控制台實測）**：打開 http://localhost:8000，依序點畫面上的 4 個預設按鈕按「送出執行」：
   - 按鈕 ①：展示一般退貨自動完成。
   - 按鈕 ②：展示超過 1000 元退款被 Harness 攔截（`PENDING_APPROVAL`）；接著在主管核准碼填入 `SUPERVISOR_APPROVED` 再按一次，展示核准後成功退款。
   - 按鈕 ③：先把下拉選單切到 `v1` 展示它違規退款，再切回 `v2` 展示它成功引用 `POL-002` 婉拒。
   - 按鈕 ④：展示生氣破損客訴同時觸發兩個 Worker（退款 + VIP 200 元補償工單）。
3. **6:30 – 9:30（自我改進與 RAG 評估）**：切到終端機執行 `python eval/run_rag_eval.py` 與 `python eval/run_self_improvement.py`，打開 `eval/results/self_improvement_report.json` 說明改進前後數據。
4. **9:30 – 12:00（監測、K8s 與治理）**：打開 Grafana（http://localhost:3001）展示即時請求與權限攔截圖表、展示 `kubectl get pods -n shoppulse` 畫面，最後打開 `docs/SECURITY_GOVERNANCE.md` 總結收尾。
