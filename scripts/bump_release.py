"""رفع رقم الإصدار مع مدخل CHANGELOG في خطوة واحدة.

سبب وجوده: سير الإصدار التلقائي كان يرفع ``APP_VERSION`` وحده،
فيفشل اختبارا اتساق الإصدار في كل PR لاحق لأن أحدث مدخل في
CHANGELOG يبقى الرقم السابق. الرقم ومدخله يُكتبان معًا هنا،
ولا يُكتب أحدهما دون الآخر.
"""
from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_HEADING = re.compile(r"^## (\d+\.\d+\.\d+)", re.M)
_APP_VERSION = re.compile(r'APP_VERSION = "[^"]+"')


def bump(root: Path, version: str, summary: str, today: date) -> bool:
    """يكتب الرقم ومدخل السجل؛ يعيد True إن تغيّر شيء."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError(f"رقم إصدار غير صالح: {version}")
    version_file = root / "version.py"
    text = version_file.read_text(encoding="utf-8")
    new_text, count = _APP_VERSION.subn(f'APP_VERSION = "{version}"', text)
    if count != 1:
        raise ValueError("لم أجد APP_VERSION واحدًا في version.py")
    changed = new_text != text
    if changed:
        version_file.write_text(new_text, encoding="utf-8")

    changelog = root / "CHANGELOG.md"
    log = changelog.read_text(encoding="utf-8")
    headings = _HEADING.findall(log)
    if not headings or headings[0] != version:
        entry = (
            f"## {version} — إصدار تلقائي ({today.isoformat()})\n\n"
            f"- {summary.strip() or 'إصدار تلقائي من الدمج إلى main.'}\n\n"
        )
        changelog.write_text(entry + log, encoding="utf-8")
        changed = True
    return changed


def main(argv: list[str]) -> int:
    version = argv[1]
    summary = argv[2] if len(argv) > 2 else ""
    changed = bump(ROOT, version, summary, date.today())
    print("changed" if changed else "unchanged")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
