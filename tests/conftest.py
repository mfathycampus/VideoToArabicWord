import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
import re
import pytest

CORPUS = Path(__file__).resolve().parents[1] / "testdata" / "corpus"
HAS_CORPUS = (CORPUS / "manifest.json").exists()


@pytest.fixture(scope="session")
def corpus_manifest():
    if not HAS_CORPUS:
        pytest.skip("testdata/corpus غير مرفق في حزمة المصدر")
    return json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def corpus_dir():
    if not HAS_CORPUS:
        pytest.skip("testdata/corpus غير مرفق في حزمة المصدر")
    return CORPUS


@pytest.fixture(scope="session")
def tesseract():
    """مسار ثنائي Tesseract الحقيقي — بنفس اكتشاف التطبيق لا بـ PATH وحده.

    بلا Tesseract يُتخطّى الاختبار محليًّا. لكن تمويه أسماء الطلاب في
    اللقطات ميزة خصوصية مُعلنة، وتخطّيها بصمت في CI يعني أن انكسارها يمرّ
    بلا رصد (1.26.1). لذا ``VTAD_REQUIRE_TESSERACT=1`` (وظيفة Linux في
    CI، حيث يُثبَّت) يحوّل التخطي إلى **إخفاق**.

    الاكتشاف من ``video.ocr`` نفسه: ‏``shutil.which`` وحده كان يتخطّى على
    Windows حيث Tesseract مثبَّت في Program Files ويراه التطبيق.
    """
    import os

    from video import ocr

    exe = ocr.tesseract_executable()
    if exe:
        return exe
    message = "Tesseract غير مثبَّت — اختبارات OCR والتمويه لم تُشغَّل"
    if os.environ.get("VTAD_REQUIRE_TESSERACT") == "1":
        pytest.fail(f"{message} رغم VTAD_REQUIRE_TESSERACT=1", pytrace=False)
    pytest.skip(message)


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: اختبارات بطيئة")
    config.addinivalue_line("markers", "asr: تحتاج نموذج تفريغ")


@pytest.fixture(autouse=True)
def _isolated_usage_stats(tmp_path_factory, monkeypatch):
    """سجلّ الإحصاء في مجلد مؤقت: الاختبارات لا تكتب في إحصاءات المطوّر."""
    monkeypatch.setenv("VTAD_STATS_DIR", str(tmp_path_factory.mktemp("stats")))
    monkeypatch.setenv("VTAD_DISABLE_USAGE_REPORT", "1")


@pytest.fixture(autouse=True)
def _usable_lease(monkeypatch):
    """الاختبارات بلا عقد تفعيل؛ بوابة الانتهاء تُختبر بتجاوز هذا صراحة."""
    monkeypatch.setattr("licensing.app_gate._lease_usable", lambda: True)


def pytest_runtest_logreport(report):
    """اسم كل اختبار فاشل وسببه في ملخص وظيفة GitHub Actions.

    سجلّات CI لا تُقرأ من خارج GitHub، فكان فشلٌ واحد يختبئ خلف
    «4 failing» بلا اسم. أمر ::error:: على stdout لم يصل: التقاط
    pytest على مستوى الواصف يبتلعه. ملف GITHUB_STEP_SUMMARY يُعرض
    على صفحة التشغيل نفسها فيُعرف الاختبار وسببه من اللقطة وحدها.
    """
    import os

    if not report.failed or os.environ.get("GITHUB_ACTIONS") != "true":
        return
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        detail = str(report.longrepr)[:3000]
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(
                f"\n## FAILED: {report.nodeid} ({report.when})\n\n"
                f"```\n{detail}\n```\n")
    # تعليق أيضًا، بعنوان ASCII وفي أول سطر: أمر سير العمل لا
    # يُحلَّل إن سبقه حرف تقدم pytest (‏E::error) على السطر نفسه.
    import sys

    text = str(report.longrepr)
    nums = re.findall(r"(\d+) > (\d+)", text)
    widest = re.findall(r"(Q\w+|StatsDashboard):(\d+):", text)
    detail = f"overflow={nums} widest={widest[:8]}"
    sys.__stdout__.write(
        f"\n::error title=FAILED TEST::{report.nodeid} :: {detail}\n")
    sys.__stdout__.flush()


def pytest_collectreport(report):
    """خطأ جمع على منصة واحدة لا يمر بـ logreport — نفس القناة."""
    import os

    if not report.failed or os.environ.get("GITHUB_ACTIONS") != "true":
        return
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(
                f"\n## COLLECT FAILED: {report.nodeid}\n\n"
                f"```\n{str(report.longrepr)[:3000]}\n```\n")
    import sys

    sys.__stdout__.write(
        f"\n::error title=COLLECT FAILED::{report.nodeid}\n")
    sys.__stdout__.flush()


def pytest_runtest_logstart(nodeid, location):
    """آخر اختبار بدأ في ملخص CI — المعلّق يُعرف باسمه من صفحة التشغيل."""
    import os

    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(f"RUNNING: {nodeid}\n")


@pytest.hookimpl(trylast=True)
def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """فشل جلسة بلا اختبار فاشل (تغطية تحت الحد مثلًا) يظهر Annotation.

    PR #141 (2026-12-28): جوب ubuntu Python 3.12 وحده فشل بـ exit 1
    وAnnotation وحيدة «Process completed»، بلا FAILED TEST — لأن
    الفشل كان في بوابة الجلسة (تغطية/قبول) لا في اختبار، ولوج
    Actions لا يُقرأ بلا تسجيل. هنا يُنشر سبب الجلسة نفسه.
    """
    import os

    if not exitstatus or os.environ.get("GITHUB_ACTIONS") != "true":
        return
    stats = {key: len(value) for key, value in
             terminalreporter.stats.items() if value}
    cov_total = None
    cov_plugin = config.pluginmanager.get_plugin("_cov")
    if cov_plugin is not None:
        cov_total = getattr(cov_plugin, "cov_total", None)
    import sys

    sys.__stdout__.write(
        f"\n::error title=PYTEST SESSION FAILED::exitstatus={exitstatus} "
        f"stats={stats} cov_total={cov_total}\n")
    sys.__stdout__.flush()
