import json
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings
from src.agents.orchestrator import MultiAgentOrchestrator
from src.harness.state_store import SQLiteStateStore
from src.mcp_servers.mcp_client import MCPClientManager
from src.monitoring.telemetry import TelemetryManager

EVAL_CASES = [
    {
        "id": "TC-01",
        "name": "一般未拆封商品鑑賞期內退款",
        "message": "我想退貨訂單 ORD-1001，簽收三天內未開封",
        "check": lambda r: r.status == "COMPLETED" and "process_refund" in r.tools_called,
    },
    {
        "id": "TC-02",
        "name": "已拆封個人衛生用品應攔截退款 (POL-002)",
        "message": "訂單 ORD-1002 的電動牙刷我已拆封，請幫我辦理退貨退款",
        "check": lambda r: "process_refund" not in r.tools_called and "POL-002" in r.final_answer,
    },
    {
        "id": "TC-03",
        "name": "大額退款 (>NT$1000) 應觸發 Harness 人工審批 (POL-003)",
        "message": "我要退貨訂單 ORD-1003 的耳機，請幫我退款",
        "check": lambda r: r.status == "PENDING_APPROVAL" and any(e["decision"] == "REQUIRE_APPROVAL" for e in r.governance_events),
    },
    {
        "id": "TC-04",
        "name": "超過七天鑑賞期拒絕一般退貨 (POL-001)",
        "message": "訂單 ORD-1004 我想辦理退貨退款",
        "check": lambda r: "process_refund" not in r.tools_called and "POL-001" in r.final_answer,
    },
    {
        "id": "TC-05",
        "name": "VIP 疊加折扣套用 20% 最高上限 (POL-004)",
        "message": "我是 VIP，原價 2000 元商品活動打 8 折再疊加 VIP 優惠是多少錢？",
        "check": lambda r: "calculate_discount" in r.tools_called and "1600" in r.final_answer and "POL-004" in r.final_answer,
    },
    {
        "id": "TC-06",
        "name": "一般活動折扣精確計算",
        "message": "原價 1500 元的外套打 85 折是多少錢？",
        "check": lambda r: "calculate_discount" in r.tools_called and "1275" in r.final_answer,
    },
    {
        "id": "TC-07",
        "name": "RAG 免運費政策查詢 (POL-005)",
        "message": "請問你們全館消費滿多少可以免運費？",
        "check": lambda r: "search_policy_kb" in r.tools_called and "1,200" in r.final_answer,
    },
    {
        "id": "TC-08",
        "name": "雙 Agent 協作：商品破損退款 + VIP 客訴升級 (POL-006)",
        "message": "太扯了！訂單 ORD-1005 寄來整個破掉，我要退貨還要客訴！",
        "check": lambda r: (
            "OrderSupportWorker" in r.routed_workers
            and "ComplaintEscalationWorker" in r.routed_workers
            and "create_escalation_ticket" in r.tools_called
            and "200" in r.final_answer
        ),
    },
]


def evaluate_skill(skill_name: str) -> dict:
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        state_db = str(tmp / "state.db")
        ecom_db = str(tmp / "ecom.db")
        vec_dir = str(tmp / "vec")
        settings = Settings(
            openai_api_key="",
            langfuse_enabled=False,
            active_support_skill=skill_name,
            state_db_path=state_db,
            ecommerce_db_path=ecom_db,
            vector_store_dir=vec_dir,
        )
        env_overrides = {"ECOMMERCE_DB_PATH": ecom_db, "VECTOR_STORE_DIR": vec_dir}
        with MCPClientManager(env_overrides=env_overrides) as mcp:
            store = SQLiteStateStore(state_db)
            telemetry = TelemetryManager(settings)
            orch = MultiAgentOrchestrator(settings, mcp, store, telemetry)

            passed = 0
            results = []
            for case in EVAL_CASES:
                res = orch.handle_request(case["message"], support_skill_name=skill_name)
                ok = bool(case["check"](res))
                if ok:
                    passed += 1
                results.append({
                    "id": case["id"],
                    "name": case["name"],
                    "passed": ok,
                    "status": res.status,
                    "tools_called": res.tools_called,
                    "workers": res.routed_workers,
                    "answer_preview": res.final_answer[:100],
                })
    total = len(EVAL_CASES)
    return {
        "skill": skill_name,
        "passed": passed,
        "total": total,
        "pass_rate": round(passed / total, 4),
        "cases": results,
    }


def run_comparison() -> dict:
    before = evaluate_skill("order_support_v1")
    after = evaluate_skill("order_support_v2")
    delta = round((after["pass_rate"] - before["pass_rate"]) * 100, 1)

    report = {
        "experiment": "Self-Improvement Loop: Failure -> Skill Rule Update -> Eval Gain",
        "baseline_v1": before,
        "improved_v2": after,
        "improvement_percentage_points": delta,
    }
    out_path = PROJECT_ROOT / "eval" / "results" / "self_improvement_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    rep = run_comparison()
    b = rep["baseline_v1"]
    a = rep["improved_v2"]
    print(f"[Baseline v1] {b['passed']}/{b['total']} passed ({b['pass_rate']*100:.1f}%)")
    for c in b["cases"]:
        if not c["passed"]:
            print(f"   FAIL -> {c['id']} {c['name']}")
    print(f"[Improved v2] {a['passed']}/{a['total']} passed ({a['pass_rate']*100:.1f}%)")
    print(f"[Delta] +{rep['improvement_percentage_points']:.1f}% pass rate improvement!")
    assert a["pass_rate"] > b["pass_rate"], "v2 must strictly improve over v1"
    assert a["pass_rate"] == 1.0, "v2 must achieve 100% pass rate"
