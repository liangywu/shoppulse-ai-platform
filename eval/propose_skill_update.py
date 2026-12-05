"""自我改進的「失敗 → 規則」步驟：把 eval 的失敗軌跡交給模型，草擬新版 Skill。

草稿只寫成檔案，不會自動上線：人工審核、修改後，再用 run_self_improvement 比較新舊版本。

用法：
  python -m eval.propose_skill_update --skill order_support_v2 --new-name order_support_v3
  → 產生 skills/order_support_v3.md（若已存在則改寫成 order_support_v3.proposed.md）
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import get_settings  # noqa: E402
from skills.skill_loader import SKILLS_DIR, load_skill  # noqa: E402
from src.llm.client import LLMClient  # noqa: E402
from eval.readme_block import append_log  # noqa: E402

PROMPT = """你是負責改進客服 Agent 的工程師。下面是目前的 Skill（給 Agent 的操作指引），以及它在自動化評估中失敗的案例。
請找出失敗的共同原因，修改 Skill：
- 保留原本正確的規則，新增或改寫規則來修正失敗。
- 每條規則要具體、可驗證（例如「呼叫 X 工具後檢查 Y 欄位」），用 [RULE-xxx] 編號。
- 不要針對單一題目寫死答案，要寫成通用規則。
- 只能使用這些工具：lookup_order、calculate_discount、process_refund、create_escalation_ticket、search_policy_kb、list_policy_topics。不可以發明其他工具。
- 不要把失敗案例的內容、顧客姓名或回答原文寫進 Skill。
- 只輸出新版 Skill 的 Markdown 本文（不要 front matter、不要解釋）。"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", default="order_support_v2", help="報告裡要看哪一列的失敗（Skill 版本名稱）")
    ap.add_argument("--base", default=None,
                    help="要改寫的 Skill，預設同 --skill；改客訴 Worker 時填 complaint_triage")
    ap.add_argument("--cases", nargs="*", help="只用這些題號的失敗，例如 TC-08")
    ap.add_argument("--new-name", default=None, help="新版 Skill 名稱，預設為原名加 _next")
    ap.add_argument("--report", default=str(PROJECT_ROOT / "eval" / "results" / "self_improvement_report.json"))
    a = ap.parse_args()

    report = json.loads(Path(a.report).read_text(encoding="utf-8"))
    result = next((r for r in report["results"] if r["skill"] == a.skill), None)
    if result is None:
        print(f"報告裡沒有 {a.skill} 的結果，請先執行：python -m eval.run_self_improvement --skills {a.skill}")
        return 1
    fails = [c for c in result["cases"] if not c["passed"] and (not a.cases or c["id"] in a.cases)]
    if not fails:
        print(f"{a.skill} 在這份報告裡沒有（符合條件的）失敗題目，不需要改進。")
        return 0

    base = a.base or a.skill
    skill = load_skill(base)
    cases = "\n\n".join(
        f"### {c['id']} {c['name']}\n- 預期：{c['expect']}\n- 實際呼叫的工具：{c['tools_called'] or '無'}\n"
        f"- 狀態：{c['status']}\n- 實際回答：{c['answer'][:500]}"
        for c in fails
    )
    user = f"# 目前的 Skill（{base}）\n{skill.instructions}\n\n# 失敗案例\n{cases}"
    llm = LLMClient(get_settings())
    print(f"把 {len(fails)} 個失敗案例交給 {llm.model} 草擬新版 Skill…")
    res = llm.chat([{"role": "system", "content": PROMPT}, {"role": "user", "content": user}], temperature=0.2)

    new_name = a.new_name or f"{base}_next"
    out = SKILLS_DIR / f"{new_name}.md"
    if out.exists():
        out = SKILLS_DIR / f"{new_name}.proposed.md"
    failed_ids = ", ".join(c["id"] for c in fails)
    out.write_text(
        f"---\nname: {new_name}\nversion: draft\ndescription: 以 {base} 為底、依 {a.skill} 的失敗案例（{failed_ids}）草擬，需人工審核\n---\n\n"
        f"{res.content.strip()}\n",
        encoding="utf-8",
    )
    print(f"已寫出草稿：{out.relative_to(PROJECT_ROOT)}")
    append_log("\n".join([
        f"## {datetime.now().isoformat(timespec='seconds')}｜草擬新版 Skill（自動紀錄）", "",
        f"- 依據：{a.skill} 在 `{Path(a.report).name}` 的失敗題目 {failed_ids}",
        f"- 草稿：`{out.relative_to(PROJECT_ROOT).as_posix()}`（模型 `{llm.model}` 產生，需人工審核）", "",
        "**人工說明：**（審核時刪改了哪些規則、為什麼）", "",
    ]))
    print("下一步：人工檢查並修改草稿，再執行")
    if base.startswith("complaint_triage"):
        print(f"  python -m eval.run_self_improvement --skills {a.skill} {a.skill} --complaint-skills {base} {new_name}")
    else:
        print(f"  python -m eval.run_self_improvement --skills {a.skill} {new_name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
