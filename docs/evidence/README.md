# 證據索引（docs/evidence）

本資料夾放評分對照指到的截圖與匯出檔。截圖必須來自本機實際執行，不使用示意圖。

## 應放入的證據

| 檔名 | 內容 | 對應項目 |
|---|---|---|
| `grafana.png` | ✅ 2026-12-22 本機實測：ShopPulse dashboard，客服請求 3、tokens 17070、治理攔截 1 | 加分：監測 |
| `langfuse-trace.png` | 本機 Langfuse（http://localhost:3000）一條 trace 截圖，看得到模型呼叫與工具呼叫 | 加分：監測（與 Grafana 擇一即可，兩個都有更好） |
| `ci-green.png` | ✅ 2026-12-22 ShopPulse CI #29 Success，五個 job 全綠 | S4 |
| `trivy.png` | ✅ 2026-12-22 CI Trivy 掃描 summary（HIGH/CRITICAL 已有修補者 0 個） | 加分：安全 |
| `demo.png` | ✅ 2026-12-22 本機實測：大額退款被攔截（PENDING_APPROVAL、POL-003） | S6 備案 |
| `demo-resume.png` | ✅ 2026-12-22 本機實測：主管核准後從存檔點續跑完成退款 | S6 備案、加分：狀態保存 |

## 線上證據連結

- GitHub Actions：https://github.com/liangywu/shoppulse-ai-platform/actions
- 評估報告：[`eval/results/`](../../eval/results/)（RAG 與自我改進逐題明細）
- 評分版本：`v1.0` tag，指向 CI 全部通過的 main commit

## 截圖方式

1. `docker compose up --build` 啟動整套，等模型就緒。
2. 在控制台（http://localhost:8000）送一到兩個請求，讓 Grafana 與 Langfuse 有數據。
3. 開 Grafana（admin / 預設密碼 admin）→ Dashboards → ShopPulse Enterprise AI Agent Overview，截圖存為 `grafana.png`。
4. 開 Langfuse（admin@shoppulse.local / 預設密碼 change-me-please）→ Tracing，點一條 trace 截圖存為 `langfuse-trace.png`。
5. 到 GitHub Actions 頁截最新一次綠燈存為 `ci-green.png`；點進 `docker-build` job 的 summary 截 Trivy 結果存為 `trivy.png`。
