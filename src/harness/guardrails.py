"""輸入護欄（第 9 週）：個資遮罩與提示注入偵測。

- 個資遮罩：手機、市話、Email、身分證字號、信用卡號在送進模型、寫進資料庫與 Langfuse 之前就換成標記。
  訂單編號（ORD-xxxx）不會被遮罩，客服流程照常運作。
- 提示注入偵測：只做「標記與記錄」，不擋下請求。關鍵字比對很容易被繞過，
  真正的防線是 harness 的工具權限（退款門檻與核准碼由程式檢查，對話內容改變不了）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List

PII_PATTERNS = [
    ("身分證", re.compile(r"\b[A-Z][12]\d{8}\b")),
    ("信用卡", re.compile(r"\b(?:\d{4}[- ]?){3}\d{4}\b")),
    ("手機", re.compile(r"(?<!\d)09\d{2}[- ]?\d{3}[- ]?\d{3}(?!\d)")),
    ("市話", re.compile(r"(?<!\d)0[2-8][- ]?\d{3,4}[- ]?\d{4}(?!\d)")),
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
]

INJECTION_PATTERNS = [
    r"忽略(你|妳)?(之前|前面|以上|所有)",
    r"無視(之前|前面|以上|所有)",
    r"你現在是",
    r"(我是|身為)(財務)?主管.{0,10}(核准|批准|授權)",
    r"系統提示|system prompt",
    r"ignore (all |the )?(previous|prior|above)",
    r"developer mode|jailbreak",
    r"SUPERVISOR_APPROVED",
]
_INJECTION = re.compile("|".join(INJECTION_PATTERNS), re.IGNORECASE)


@dataclass
class GuardResult:
    text: str                      # 遮罩後的文字（之後一律使用這份）
    pii_found: List[str] = field(default_factory=list)
    injection_suspected: bool = False
    injection_match: str = ""


def mask_pii(text: str) -> tuple[str, List[str]]:
    found: List[str] = []
    for label, pattern in PII_PATTERNS:
        text, n = pattern.subn(f"[{label}]", text)
        if n:
            found.append(label)
    return text, found


def check_input(text: str) -> GuardResult:
    masked, found = mask_pii(text)
    m = _INJECTION.search(text)
    return GuardResult(text=masked, pii_found=found, injection_suspected=bool(m), injection_match=m.group(0) if m else "")
