"""بوابة ما قبل الدفع — مرآة محلية لـ CI، تفشل مغلقة.

    python tools/check_before_push.py            # كل البوابات، تقرير واحد
    python tools/check_before_push.py --setup    # + توليد المصفوفة ونماذج التمييز
    python tools/check_before_push.py --install-hook

لماذا وُجدت (PR #84، ديسمبر 2026): فشل CI أربع مرّات متتالية رغم
«إصلاح» بعد كل مرّة، لأن الفحص المحلي لم يكن مرآة CI أصلًا:

1. كل إصلاح استهدف الفشل الظاهر في لقطة الشاشة وحده (أسلوب/أنواع، ثم
   اختبارات، ثم اختبار واحد) بدل تشغيل كل البوابات وجمع كل الفشل دفعة
   واحدة — فظهر الفشل التالي بعد الدفع لا قبله.
2. البيئة المحلية نقصها ما يثبّته CI (libEGL وTesseract ونماذج تمييز
   المتحدّثين ومصفوفة الفيديو)، فانهارت 13 وحدة اختبار واجهة عند الجمع
   وتخطّت اختبارات OCR والتمويه — وسُمّي ذلك «فشلًا بيئيًا معروفًا»
   ومضى الدفع. هنا النقص البيئي **فشل** لا تخطٍّ صامت.
3. الشجرة المفحوصة لم تكن الشجرة المدفوعة: دفعات اللقطة (snapshot)
   عبر موصّل GitHub أنشأت التزامات على الفرع البعيد لم تكن في النسخة
   المحلية، وبقيت تعديلات مرحّلة (staged) محليًا. فاختُبرت شجرة
   ودُفعت أخرى. هنا الشجرة غير النظيفة أو الفرع المتباعد عن أصله
   البعيد يوقف البوابة قبل أي فحص.

القواعد:
- تُشغَّل كل البوابات حتى لو فشلت أولاها، ويُجمع كل الفشل في تقرير
  واحد (``prepush_report.json``) — لا إصلاح على دفعات.
- لا «ناجح» مع نقص بيئي: ما يثبّته CI يجب أن يكون حاضرًا هنا، وإلا
  فالحكم «غير مُثبت» برمز خروج غير صفري وسبب مكتوب وعلاج مكتوب.
- فحص الأنواع يعمل بمفسّر ``.venv-lock`` وحده (اعتماديات ملف القفل +
  mypy==2.4.1 كما في CI)؛ تشغيله في بيئة التطوير يعطي أعدادًا أخرى.
- الحكم المحلي يثبت وظيفة Ubuntu/Python 3.12 (الأشمل: تغطية وقبول)
  فقط. Windows وPython 3.10 لا يُثبتان محليًا على Linux ويبقيان
  لCI — يُقال ذلك في التقرير صراحة لا يُخفى خلف كلمة «ناجح».
- إن تغيّر CI ولم تتغيّر هذه البوابة، يُسقط اختبار
  ``tests/test_check_before_push.py`` الفحصَ — المرآة لا تنحرف بصمت.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: ما يثبّته CI ولا يجوز غيابه محليًا (انظر .github/workflows/ci.yml).
CI_ENV = {"VTAD_REQUIRE_TESSERACT": "1", "VTAD_REQUIRE_DIARIZATION": "1",
          "QT_QPA_PLATFORM": "offscreen",
          # ‏/tmp المحلي قد يكون tmpfs صغيرًا (512MB هنا) فتسقط اختبارات
          # المعالجة كلها بـ«مساحة غير كافية» لا علاقة لها بالشيفرة،
          # بينما عدّاء CI قرصه واسع. المؤقت داخل المشروع على قرصه.
          "TMPDIR": str(ROOT / ".prepush-tmp")}
MYPY_PIN = "2.4.1"
COVERAGE_MIN = "80"


@dataclass
class Gate:
    name: str
    command: list[str]
    ok: bool | None = None          # None = لم تُشغَّل (مانع قبلها)
    seconds: float = 0.0
    tail: str = ""


@dataclass
class Report:
    head: str = ""
    branch: str = ""
    blockers: list[str] = field(default_factory=list)
    gates: list[Gate] = field(default_factory=list)
    skipped_tests: list[str] = field(default_factory=list)
    unproven: list[str] = field(default_factory=lambda: [
        "Windows (ubuntu محلي لا يثبته)", "Python 3.10 (المحلي 3.12)"])

    @property
    def ok(self) -> bool:
        return not self.blockers and all(g.ok for g in self.gates)


def _run(cmd: list[str], env: dict | None = None,
         cwd: Path = ROOT) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              env={**os.environ, **(env or {})})
    except OSError as exc:
        # أداة/مفسّر غائب (python3.12 على Windows أو وظيفة 3.10 مثلًا)
        # مانعٌ يُبلَّغ لا انهيار: البوابة تفشل مغلقة ولا تسقط باستثناء.
        return subprocess.CompletedProcess(
            cmd, 127, "", f"{cmd[0]}: {exc.strerror or exc}")


def _git(*args: str) -> str:
    proc = _run(["git", *args])
    return proc.stdout.strip() if proc.returncode == 0 else ""


def check_tree(report: Report) -> None:
    """الشجرة المفحوصة يجب أن تكون هي المدفوعة حرفيًا."""
    report.head = _git("rev-parse", "HEAD")
    report.branch = _git("branch", "--show-current") or "(detached)"
    dirty = _git("status", "--porcelain")
    if dirty:
        lines = dirty.splitlines()
        report.blockers.append(
            f"شجرة غير نظيفة ({len(lines)} ملفًا مرحّلًا/معدّلًا/غير متتبَّع) — "
            "الفحص على شجرة والدفع من أخرى هو عطل PR #84 نفسه. "
            "التزم أو نظّف أولًا:\n    " + "\n    ".join(lines[:20]))
    upstream = _git("rev-parse", "--abbrev-ref", "--symbolic-full-name",
                    "@{upstream}")
    if upstream:
        behind = _git("rev-list", "--count", f"HEAD..{upstream}")
        if behind and behind != "0":
            report.blockers.append(
                f"الفرع متأخر {behind} التزامًا عن {upstream} — "
                "ادمج/زامن قبل الفحص، فالبعيد فيه ما ليس عندك.")
    elif report.branch != "(detached)":
        remote = f"origin/{report.branch}"
        if _git("rev-parse", "--verify", "--quiet", remote):
            behind = _git("rev-list", "--count", f"HEAD..{remote}")
            if behind and behind != "0":
                report.blockers.append(
                    f"الفرع متأخر {behind} التزامًا عن {remote} بلا upstream "
                    "مضبوط — زامن قبل الفحص (دفعة لقطة سابقة؟).")


def check_environment(report: Report, python: str, lock_python: str) -> None:
    """كل ما يثبّته CI حاضر هنا، وإلا فالحكم «غير مُثبت» لا «ناجح»."""
    version = _run([python, "-c",
                    "import sys; print(f'{sys.version_info[0]}."
                    "{sys.version_info[1]}')"]).stdout.strip()
    if version != "3.12":
        report.blockers.append(
            f"مفسّر الفحص Python {version or '?'} لا 3.12 — وظيفة CI "
            "الأشمل (تغطية + قبول) على 3.12، فلا مرآة بغيره.")
    for tool, remedy in [
            ("ffmpeg", "ثبّت ffmpeg كما في CI"),
            ("tesseract", "ثبّت tesseract-ocr وtesseract-ocr-ara و-eng"),
            ("node", "ثبّت Node 22 لاختبارات الخادم")]:
        if not shutil.which(tool):
            report.blockers.append(f"{tool} غائب — {remedy}.")
    if shutil.which("tesseract"):
        langs = _run(["tesseract", "--list-langs"]).stdout
        for lang in ("ara", "eng"):
            if lang not in langs.split():
                report.blockers.append(
                    f"حزمة لغة Tesseract ‏{lang} غائبة — اختبارات OCR "
                    "والتمويه ستتخطى أو تفشل في CI لا هنا.")
    qt = _run([python, "-c", "from PyQt6 import QtWidgets; "
                             "print(QtWidgets.QApplication)"],
              env={"QT_QPA_PLATFORM": "offscreen"})
    if qt.returncode != 0:
        report.blockers.append(
            "PyQt6.QtWidgets لا يُستورد (libEGL غالبًا) — 13 وحدة اختبار "
            "واجهة تنهار عند الجمع. ثبّت libegl1 libgl1 libxkbcommon0 "
            "libdbus-1-3 كما في CI.\n    "
            + (qt.stderr.strip().splitlines() or [""])[-1])
    if not Path(lock_python).exists():
        report.blockers.append(
            f"مفسّر القفل غائب ({lock_python}) — فحص الأنواع في CI يعمل "
            "على requirements.lock.txt + mypy==" + MYPY_PIN + " وحدهما:\n"
            "    python3.12 -m venv .venv-lock\n"
            "    .venv-lock/bin/pip install --require-hashes "
            "-r requirements.lock.txt\n"
            f"    .venv-lock/bin/pip install mypy=={MYPY_PIN}")
    else:
        mypy = _run([lock_python, "-m", "mypy", "--version"]).stdout
        if MYPY_PIN not in mypy:
            report.blockers.append(
                f"mypy في بيئة القفل ليس {MYPY_PIN}: {mypy.strip() or 'غائب'}")
    free_gb = shutil.disk_usage(ROOT).free / 1e9
    if free_gb < 10:
        report.blockers.append(
            f"مساحة القرص الحرة {free_gb:.1f}GB فقط — اختبارات المعالجة "
            "تشترط 2GB لكل مهمة وتسقط جماعيًا بلا علاقة بالشيفرة.")
    if not (ROOT / "testdata" / "corpus" / "manifest.json").exists():
        report.blockers.append(
            "مصفوفة الفيديو غير مولّدة — شغّل --setup أو "
            "python tools/make_test_corpus.py (CI يولّدها قبل الاختبارات).")


def build_gates(python: str, lock_python: str) -> list[Gate]:
    """بوابات CI كلها، بأوامرها نفسها — لا مختصر ولا منتقى."""
    return [
        Gate("الأسلوب (ruff)", [python, "-m", "ruff", "check", "."]),
        Gate("الأنواع (mypy على القفل)",
             [lock_python, "tools/typecheck.py"]),
        # CI يمرّ بصدفة توسّع النمط؛ هنا بلا صدفة فيُوسَّع صراحة —
        # نمط غير موسَّع يجعل node يفشل أو يمرّ بلا اختبار واحد.
        Gate("اختبارات الخادم",
             ["node", "--test",
              *[f"test/{p.name}" for p in
                sorted((ROOT / "server" / "test").glob("*.test.mjs"))]]),
        Gate("فحص البيئة (doctor)", [python, "tools/doctor.py"]),
        Gate("الاختبارات + التغطية",
             [python, "-m", "pytest", "tests/", "-q",
              "--cov", "--cov-report=term:skip-covered",
              "--cov-report=xml", "--junitxml=pytest-results.xml",
              f"--cov-fail-under={COVERAGE_MIN}",
              # انحراف محلي وحيد عن أمر CI: ‏tmp_path على /tmp الصغير
              # يسقط اختبارات المعالجة بالمساحة لا بالشيفرة. وخارج
              # المستودع لا داخله: حارس eval_real يرفض مجلد قياس داخل
              # Git (أصوات آخرين)، فأسقط اختبارين بلا عيب في الشيفرة.
              f"--basetemp={ROOT.parent / ('.prepush-tmp-' + ROOT.name) / 'pytest'}",
              "-p", "no:cacheprovider"]),
        Gate("بوابات القبول",
             [python, "tools/run_acceptance.py",
              "--pytest-junit", "pytest-results.xml"]),
    ]


def _skipped_from_junit(path: Path) -> list[str]:
    if not path.exists():
        return []
    from xml.etree import ElementTree
    names = []
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        if case.find("skipped") is not None:
            names.append(f"{case.get('classname')}::{case.get('name')}")
    return names


def run_gates(report: Report, python: str, lock_python: str) -> None:
    """كل البوابات تُشغَّل مهما فشل قبلها — الفشل يُجمع لا يُقطَّر."""
    # pytest/conftest ينشئ basetemp نفسه بلا parents: أبوه يجب أن يوجد.
    (ROOT.parent / (".prepush-tmp-" + ROOT.name)).mkdir(
        parents=True, exist_ok=True)
    for gate in build_gates(python, lock_python):
        cwd = ROOT / "server" if gate.name == "اختبارات الخادم" else ROOT
        print(f"\n▶ {gate.name}: {' '.join(gate.command)}")
        start = time.time()
        proc = _run(gate.command, env=CI_ENV, cwd=cwd)
        gate.seconds = round(time.time() - start, 1)
        gate.ok = proc.returncode == 0
        out = (proc.stdout + proc.stderr).strip().splitlines()
        gate.tail = "\n".join(out[-25:])
        print(f"  {'✓' if gate.ok else '✗ فشلت'} ({gate.seconds}s)")
        if not gate.ok:
            print("\n".join("    " + ln for ln in out[-25:]))
        report.gates.append(gate)
    report.skipped_tests = _skipped_from_junit(ROOT / "pytest-results.xml")


def setup(python: str) -> None:
    """ما يجهّزه CI قبل الاختبارات: نماذج التمييز ومصفوفة الفيديو."""
    for cmd in ([python, "tools/setup_diarization.py", "--reference"],
                [python, "tools/make_test_corpus.py"]):
        print(f"\n▶ تجهيز: {' '.join(cmd)}")
        proc = _run(cmd, env=CI_ENV)
        print((proc.stdout + proc.stderr).strip()[-2000:])
        if proc.returncode != 0:
            raise SystemExit(f"فشل التجهيز: {' '.join(cmd)}")


def install_hook() -> int:
    hooks = ROOT / ".githooks"
    hooks.mkdir(exist_ok=True)
    hook = hooks / "pre-push"
    hook.write_text(
        "#!/bin/sh\n"
        "# بوابة ما قبل الدفع — مرآة CI المحلية (tools/check_before_push.py)\n"
        "exec python3 tools/check_before_push.py\n", encoding="utf-8")
    hook.chmod(0o755)
    _run(["git", "config", "core.hooksPath", ".githooks"])
    print("ثُبّت خطّاف pre-push (.githooks) — كل دفع يمرّ بالبوابة أولًا.")
    return 0


def main(argv: list[str] | None = None) -> int:
    sys.path.insert(0, str(ROOT))
    from utils.console import enable_utf8_console
    enable_utf8_console()
    Path(CI_ENV["TMPDIR"]).mkdir(exist_ok=True)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--python", default=sys.executable,
                        help="مفسّر بيئة التطوير (3.12)")
    parser.add_argument("--lock-python",
                        default=str(ROOT / ".venv-lock" / "bin" / "python"),
                        help="مفسّر بيئة القفل لفحص الأنواع")
    parser.add_argument("--setup", action="store_true",
                        help="جهّز نماذج التمييز ومصفوفة الفيديو أولًا")
    parser.add_argument("--install-hook", action="store_true",
                        help="ثبّت خطّاف pre-push واخرج")
    args = parser.parse_args(argv)
    if args.install_hook:
        return install_hook()
    if args.setup:
        setup(args.python)

    report = Report()
    check_tree(report)
    check_environment(report, args.python, args.lock_python)
    if report.blockers:
        print("\n✗ موانع قبل الفحص — الحكم: غير مُثبت، لا تدفع:")
        for blocker in report.blockers:
            print(f"  - {blocker}")
    else:
        run_gates(report, args.python, args.lock_python)

    (ROOT / "prepush_report.json").write_text(
        json.dumps({**asdict(report), "ok": report.ok},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    failed = [g.name for g in report.gates if not g.ok]
    print("\n" + "=" * 62)
    if report.ok:
        print(f"✓ مرآة Ubuntu/Python 3.12 ناجحة على {report.head[:9]} "
              f"({report.branch}).")
        print("  غير مُثبت محليًا ويبقى لCI: " + "، ".join(report.unproven))
        if report.skipped_tests:
            print(f"  متخطّى ({len(report.skipped_tests)}) — في التقرير "
                  "بالأسماء، لا بصمت.")
        return 0
    print("✗ البوابة فشلت — لا تدفع. كل الفشل دفعة واحدة:")
    for blocker in report.blockers:
        print(f"  - مانع: {blocker.splitlines()[0]}")
    for name in failed:
        print(f"  - بوابة فاشلة: {name}")
    print("  التفاصيل: prepush_report.json")
    return 1


if __name__ == "__main__":
    sys.exit(main())
