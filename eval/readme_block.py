"""把評估結果寫進 README 指定區塊（<!-- NAME:START --> 與 <!-- NAME:END --> 之間），避免手動抄數字。"""

from pathlib import Path

README = Path(__file__).resolve().parent.parent / "README.md"


def update_readme_block(name: str, markdown: str) -> bool:
    if not README.exists():
        return False
    start, end = f"<!-- {name}:START -->", f"<!-- {name}:END -->"
    text = README.read_text(encoding="utf-8")
    if start not in text or end not in text:
        return False
    head, rest = text.split(start, 1)
    README.write_text(f"{head}{start}\n{markdown.strip()}\n{end}{rest.split(end, 1)[1]}", encoding="utf-8")
    return True


LOG = README.parent / "docs" / "SELF_IMPROVEMENT_LOG.md"


def append_log(markdown: str) -> None:
    """把一筆紀錄加到自我改進紀錄檔最後面（只增不改，保留完整歷史）。"""
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write("\n" + markdown.strip() + "\n")
