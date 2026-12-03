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
