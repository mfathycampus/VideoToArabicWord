"""بوابة القبول: الأخطاء تُحسب فشلًا، ونتائج CI تُقرأ ولا تُعاد."""
import pytest

from tools import run_acceptance as acc


@pytest.mark.parametrize("tail, expected", [
    ("1816 passed, 26 skipped in 417.99s",
     {"passed": 1816, "failed": 0, "skipped": 26, "errors": 0}),
    ("3 failed, 100 passed, 6 errors in 9s",
     {"passed": 100, "failed": 3, "skipped": 0, "errors": 6}),
    ("1 error in 0.2s", {"passed": 0, "failed": 0, "skipped": 0, "errors": 1}),
])
def test_summary_counts_errors(tail, expected):
    assert acc._count_summary(tail) == expected


def test_errors_lower_the_pass_rate(tmp_path):
    """قبل 1.26.1 كانت «6 errors» تُقرأ ولا تُحسب فتمرّ البوابة."""
    report = acc._report_tests(acc._count_summary("10 passed, 6 errors"), "", 0.0)
    assert report["failed"] == 6 and report["errors"] == 6


JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites name="pytest tests">
  <testsuite name="pytest" errors="2" failures="1" skipped="4" tests="20" time="3.1">
    <testcase classname="tests.test_x" name="test_a" time="0.1"/>
  </testsuite>
</testsuites>
"""


def test_junit_results_are_read_instead_of_rerunning(tmp_path, monkeypatch):
    path = tmp_path / "pytest-results.xml"
    path.write_text(JUNIT, encoding="utf-8")
    monkeypatch.setattr(acc.subprocess, "run",
                        lambda *a, **k: pytest.fail("أُعيد تشغيل الحزمة"))
    report = acc.read_junit(path)
    assert report["passed"] == 13          # 20 − 1 − 2 − 4
    assert report["failed"] == 3           # الفشل والأخطاء معًا
    assert report["skipped"] == 4


def test_single_testsuite_root_is_supported(tmp_path):
    path = tmp_path / "r.xml"
    path.write_text('<testsuite tests="5" failures="0" errors="0" skipped="1"/>',
                    encoding="utf-8")
    assert acc.read_junit(path)["passed"] == 4


def test_missing_junit_report_fails_the_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(acc.sys, "argv", [
        "run_acceptance.py", "--pytest-junit", str(tmp_path / "missing.xml"),
        "--output", str(tmp_path / "out.json")])
    assert acc.main() == 1


# ---- بوابات المستند (1.26.1) ----
def _document(tmp_path, *, table=None, figures=0, frames=0):
    """مستند Word صغير بعنوان، وجدول اختياري، ولقطات، وخطة بجواره."""
    import json

    from docx import Document
    from PIL import Image

    from document.rtl_utils import set_table_rtl

    job = tmp_path / f"job_{table}_{figures}_{frames}"
    job.mkdir()
    doc = Document()
    doc.add_heading("عنوان", level=1)
    doc.add_paragraph("نص")
    if table is not None:
        grid = doc.add_table(rows=1, cols=2)
        if table == "rtl":
            set_table_rtl(grid)
    for i in range(frames):
        image = job / f"f{i}.png"
        Image.new("RGB", (40, 30), (i * 40, 90, 160)).save(image)
        doc.add_picture(str(image))
    path = job / "lecture.docx"
    doc.save(str(path))
    (job / "plan.json").write_text(
        json.dumps({"sections": [], "total_figures_out": figures}),
        encoding="utf-8")
    return str(path)


def _gate(tmp_path, **kwargs):
    return acc.run_output_gates([_document(tmp_path, **kwargs)])


def test_document_without_tables_passes_the_table_gate(tmp_path):
    """المولّد لا يكتب جداول: كانت البوابة 0/27 لغياب جدول لا لخطأ فيه."""
    assert _gate(tmp_path)["gates"]["table_uses_bidivisual"] == 1


def test_every_table_must_be_rtl(tmp_path):
    assert _gate(tmp_path, table="rtl")["gates"]["table_uses_bidivisual"] == 1
    result = _gate(tmp_path, table="ltr")
    assert result["gates"]["table_uses_bidivisual"] == 0
    assert any("table_uses_bidivisual" in f for f in result["failures"])


def test_images_are_counted_against_the_plan_not_extraction(tmp_path):
    """الحجب للخصوصية قبل الخطة ليس فقدًا: المتوقَّع ما خطّطته الخطة."""
    assert _gate(tmp_path, figures=2, frames=2)["gates"]["has_embedded_images"] == 1
    dropped = _gate(tmp_path, figures=3, frames=2)      # الكاتب أسقط لقطة
    assert dropped["gates"]["has_embedded_images"] == 0


def test_a_matrix_without_any_frame_fails(tmp_path):
    """عدم الفراغ: بوابة صور لا تحمل أي وثيقة فيها صورة لا تختبر شيئًا."""
    empty = _gate(tmp_path)
    assert empty["corpus"]["some_document_embeds_frames"] is False
    assert empty["checks_passed"] < empty["checks_total"]
    assert _gate(tmp_path, figures=1, frames=1)["corpus"][
        "some_document_embeds_frames"] is True


def test_each_group_must_pass_on_its_own():
    """1816 اختبارًا لا تغطي بوابة مستند ساقطة كما كانت النسبة المجمّعة."""
    tests = {"passed": 1816, "failed": 0}
    matrix = {"passed": 29, "total": 29}
    gates = {"checks_passed": 340, "checks_total": 364}
    rates = acc.group_rates(tests, matrix, gates)
    below = {k for k, v in rates.items() if v < acc.GROUP_MIN[k]}
    assert below == {"output_gates"}
    pooled = (1816 + 29 + 340) / (1816 + 29 + 364)
    assert pooled >= 0.97          # ما كان يُمرّر البوابة قبل 1.26.1


def test_stripped_logo_is_not_counted_as_a_frame(tmp_path):
    """الشعار المضمّن مجرّد البيانات: بصمته تختلف عن ملف الأصل."""
    import json

    from docx import Document
    from PIL import Image

    from document.privacy import stripped_image_bytes

    job = tmp_path / "job_logo"
    job.mkdir()
    logo = acc.ASSETS / "logo.png"
    stripped = job / "logo_stripped.png"
    stripped.write_bytes(stripped_image_bytes(logo))
    frame = job / "frame.png"
    Image.new("RGB", (40, 30), (200, 40, 40)).save(frame)
    doc = Document()
    doc.add_heading("عنوان", level=1)
    doc.add_picture(str(stripped))
    doc.add_picture(str(frame))
    path = job / "lecture.docx"
    doc.save(str(path))
    (job / "plan.json").write_text(
        json.dumps({"sections": [], "total_figures_out": 1}),
        encoding="utf-8")
    result = acc.run_output_gates([str(path)])
    assert result["gates"]["has_embedded_images"] == 1
