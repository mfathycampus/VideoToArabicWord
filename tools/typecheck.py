r"""فحص الأنواع بمسنّنة لا ترجع (ratchet).

    python tools/typecheck.py                  # يفشل إن زادت أخطاء أي ملف
    python tools/typecheck.py --update         # يحدّث الخط الأساسي بعد تنظيف

كان mypy مهيّأً في pyproject ولا يشغّله شيء، وعند تشغيله أول مرة (1.26.1)
وُجد 409 أخطاء، منها نحو 80 من تلميحات PyQt6 المعطوبة (329 بعد استبعادها). بوابةٌ صارمة كانت ستُسقط CI فورًا فتُعطَّل، وبلا
بوابة يزيد العدد بصمت. الحل الوسط: يُحفظ عدد الأخطاء **لكل ملف** في
``tools/typecheck_baseline.json``، ويفشل الفحص إن زاد عدد أي ملف أو ظهر
ملف جديد بأخطاء. حين ينخفض العدد يطلب تحديث الخط الأساسي — فالحدّ لا ينزل
إلا إلى الأفضل.

**الأعداد تخصّ إصدارات بعينها.** إصدار mypy مختلف، أو numpy أو غيرها
بتلميحات مختلفة، يغيّر العدد بلا تغيير في الشيفرة. لذا يشغّله CI على ملف
القفل (‏requirements.lock.txt، ‏Python 3.12) مع mypy==2.4.1، ويُحدَّث الخط
الأساسي في البيئة نفسها:

    py -3.12 -m venv .venv-lock
    .venv-lock\Scripts\python -m pip install --require-hashes -r requirements.lock.txt
    .venv-lock\Scripts\python -m pip install mypy==2.4.1
    .venv-lock\Scripts\python tools/typecheck.py --update

تلميحات PyQt6 مستبعدة (pyproject): معطوبة ومتبدّلة بين إصداراتها.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BASELINE = ROOT / "tools" / "typecheck_baseline.json"
TARGETS = ["ai", "audio", "config", "core", "document", "licensing",
           "matching", "recording", "screenguide", "ui", "utils", "video",
           "version.py", "app.py"]
ERROR_LINE = re.compile(r"^(?P<path>[^:\s][^:]*\.py):\d+(?::\d+)?: error:")


def run_mypy() -> tuple[Counter, list[str]]:
    """يشغّل mypy ويعيد عدد الأخطاء لكل ملف (مسارات بصيغة posix)."""
    proc = subprocess.run(
        # ‏--platform ثابت: فروع ``sys.platform`` تُقيَّم كما في CI أينما شُغِّل
        [sys.executable, "-m", "mypy", "--platform", "linux",
         "--no-error-summary",
         "--hide-error-context", "--no-color-output", *TARGETS],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        errors="replace")
    lines = proc.stdout.splitlines()
    counts: Counter = Counter()
    for line in lines:
        match = ERROR_LINE.match(line)
        if match:
            counts[Path(match["path"]).as_posix()] += 1
    # رمز 2 = خطأ تشغيل لا أخطاء أنواع (إعداد تالف، وحدة غير موجودة…)
    if proc.returncode not in (0, 1) or (proc.returncode == 1 and not counts):
        sys.stderr.write(proc.stdout + proc.stderr)
        raise SystemExit(f"تعذّر تشغيل mypy (رمز {proc.returncode})")
    return counts, lines


def load_baseline() -> dict[str, int]:
    if not BASELINE.exists():
        return {}
    return json.loads(BASELINE.read_text(encoding="utf-8"))["files"]


def save_baseline(counts: Counter) -> None:
    data = {"_note": "عدد أخطاء mypy المسموح لكل ملف — لا يُرفع يدويًّا. "
                     "python tools/typecheck.py --update بعد التنظيف.",
            "total": sum(counts.values()),
            "files": dict(sorted(counts.items()))}
    BASELINE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")


def compare(counts: Counter, baseline: dict[str, int]):
    """(ملفات زادت أخطاؤها، ملفات تحسّنت) — كلٌّ: (مسار، قبل، بعد)."""
    worse, better = [], []
    for path in sorted(set(counts) | set(baseline)):
        before, after = baseline.get(path, 0), counts.get(path, 0)
        if after > before:
            worse.append((path, before, after))
        elif after < before:
            better.append((path, before, after))
    return worse, better


def main(argv: list[str] | None = None) -> int:
    from utils.console import enable_utf8_console
    enable_utf8_console()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--update", action="store_true",
                        help="احفظ الأعداد الحالية خطًّا أساسيًّا")
    args = parser.parse_args(argv)

    counts, lines = run_mypy()
    total = sum(counts.values())
    if args.update:
        save_baseline(counts)
        print(f"حُدّث الخط الأساسي: {total} خطأً في {len(counts)} ملفًّا")
        return 0

    baseline = load_baseline()
    worse, better = compare(counts, baseline)
    print(f"mypy: {total} خطأً (الخط الأساسي {sum(baseline.values())})")
    if worse:
        print("\nملفات زادت أخطاء أنواعها — أصلحها قبل الدمج:")
        for path, before, after in worse:
            print(f"  {path}: {before} → {after}")
            for line in lines:
                if ERROR_LINE.match(line) and \
                        Path(line.split(":", 1)[0]).as_posix() == path:
                    print(f"      {line}")
        return 1
    if better:
        print("\nتحسّن — خفّض الخط الأساسي ليثبت التحسّن:")
        for path, before, after in better:
            print(f"  {path}: {before} → {after}")
        print("  python tools/typecheck.py --update")
        # التحسّن غير المحفوظ يُفقد في أول تراجع، فلا يمرّ بصمت في CI
        return 1
    print("لا أخطاء أنواع جديدة.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
