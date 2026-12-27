"""لوحة الإحصاءات وإعداد مشاركتها (بلا شاشة)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from config.settings import AppConfig  # noqa: E402
from core import stats  # noqa: E402


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    from ui.main_window import MainWindow
    config = AppConfig()
    config.application.output_dir = tmp_path / "out"
    # التسجيلات تُعدّ في الإحصاءات، ومجلدها الافتراضي في المنزل الحقيقي
    # (``~/Videos/Maeen Recordings``). بلا هذا يفشل اختبار الحالة الفارغة على
    # كل جهاز سجّل فيه المستخدم بمعين — ويمرّ في CI حيث المجلد غير موجود.
    config.recording.output_dir = tmp_path / "recordings"
    win = MainWindow(config, tmp_path / "config.json")
    win.dashboard.wait()
    app.processEvents()
    yield win
    win.dashboard.wait()
    win.close()


def _facts():
    return [stats.JobFact("1", "2026-10-02T10:00:00", "completed", "أ", 3600, 1800, 82,
                          outputs=[".docx"]),
            stats.JobFact("2", "2026-10-03T10:00:00", "failed", "<b>ب</b>", 60, 5)]


def test_empty_state_before_any_job(window):
    # مطويّة افتراضيًّا (مراجعة تصميم 2026-12-23): الرئيسية للمصدر أولًا.
    assert not window.dashboard.empty.isVisibleTo(window.dashboard)
    assert not window.dashboard.content.isVisibleTo(window.dashboard)
    window.dashboard.toggle.setChecked(True)
    assert window.dashboard.empty.isVisibleTo(window.dashboard)
    assert not window.dashboard.content.isVisibleTo(window.dashboard)


def test_tiles_and_charts_show_the_numbers(window):
    board = window.dashboard
    board.toggle.setChecked(True)
    board.show_stats(stats.compute(_facts()))
    assert board.content.isVisibleTo(board)
    assert board.tile_documents.value.text() == "1"
    assert board.tile_quality.value.text() == "82"
    # لا بطاقة نسبة نجاح/فشل في الواجهة
    assert not hasattr(board, "tile_success")
    assert board.tile_speed.value.text() == "2.0×"
    # المحور تاريخ المستند لا رقمٌ ترتيبي (1.15.1)
    assert board.quality_chart.items == [("2 أكتوبر", 82.0)]
    assert "&lt;b&gt;" in board.recent.text()       # الاسم مُهرَّب
    assert "82" in board.quality_chart.accessible_summary()


def test_running_job_and_shared_denominator(window):
    """1.15.1: الجارية «قيد المعالجة»، و«من N منتهية» = مقام نسبة النجاح."""
    board = window.dashboard
    facts = _facts() + [stats.JobFact("3", "2026-10-04T10:00:00", "running", "ج", 2400)]
    board.show_stats(stats.compute(facts, busy=True))
    assert "قيد المعالجة" in board.recent.text()
    assert "لم تكتمل" not in board.recent.text()
    assert "قيد المعالجة" in board.tile_documents.note.text()
    board.show_stats(stats.compute(facts, busy=False))
    assert "توقّفت" in board.recent.text()


def test_failed_job_shows_no_quality_score(window):
    board = window.dashboard
    facts = [stats.JobFact("9", "2026-10-15T10:00:00", "failed", "د", 2400,
                           quality_score=72, outputs=[".docx"])]
    board.show_stats(stats.compute(facts))
    assert "جودة 72" not in board.recent.text()
    assert "أُنشئ قبل الفشل" in board.recent.text()


def test_logo_box_offers_the_choices(window, tmp_path, monkeypatch):
    from PIL import Image

    from document import branding

    assert window.logo_combo.count() == len(branding.CHOICES)
    window.logo_combo.setCurrentIndex(window.logo_combo.findData("none"))
    assert window.config.document.logo_choice == "none"
    assert window.logo_preview.text() == "بلا شعار"
    source = tmp_path / "school.png"
    Image.new("RGB", (400, 160), (10, 80, 160)).save(source)
    monkeypatch.setattr(branding, "branding_dir", lambda: tmp_path / "branding")
    # D-321: الاختيار يمر بـui.file_dialogs.open_file (يعيد المسار نصًّا)،
    # لا QFileDialog.getOpenFileName — تمويه القديم يفتح حوارًا حقيقيًّا يعلّق CI.
    from ui import file_dialogs
    monkeypatch.setattr(file_dialogs, "open_file",
                        lambda *a, **k: str(source))
    assert window._choose_logo()
    assert window.config.document.logo_choice == "custom"
    assert window.config.document.logo_path.parent == tmp_path / "branding"
    assert window.logo_combo.currentData() == "custom"


def test_header_promise_matches_cloud_rewrite(window):
    window.config.rewrite.enabled = False
    window.config.study.enabled = False
    window.config.document.translate_to = []
    window._refresh_privacy_header()
    assert window.privacy_header.text() == "التفريغ والمعالجة على جهازك"
    # دراسة سحابية وحدها تكسر وعد «على جهازك» أيضًا (اليوم السابع).
    window.config.study.enabled = True
    window.config.study.provider = "anthropic"
    window._refresh_privacy_header()
    assert "مزوّد سحابي" in window.privacy_header.text()
    window.config.study.enabled = False
    window.config.rewrite.enabled = True
    window.config.rewrite.provider = "anthropic"
    window.config.rewrite.send_images = True
    window.config.rewrite.send_images_opt_in = True
    window._refresh_privacy_header()
    assert "مزوّد سحابي" in window.privacy_header.text()
    assert "محلي بالكامل" not in window.windowTitle()


def test_refresh_collects_from_disk(app, window, tmp_path):
    stats.record_job(window.config, tmp_path / "out" / "x", "failed", 3.0)
    window.dashboard.refresh()
    window.dashboard.wait()
    for _ in range(10):
        app.processEvents()
    assert window.dashboard.stats.failed == 1


def test_share_stats_toggle_saves_config(window):
    window.share_stats_check.setChecked(False)
    assert window.config.application.share_usage_stats is False
    window.share_stats_check.setChecked(True)
    assert window.config.application.share_usage_stats is True


def test_share_stats_locked_by_policy(app, tmp_path):
    from ui.main_window import MainWindow
    config = AppConfig()
    config.application.share_usage_stats = False
    config.policy_locked = {"allow_usage_stats": "مفروض بسياسة الجهاز"}
    win = MainWindow(config, tmp_path / "c.json")
    win.dashboard.wait()
    assert not win.share_stats_check.isEnabled()
    assert not win.share_stats_check.isChecked()
    win.close()


def test_first_launch_asks_before_any_usage_report(window, monkeypatch):
    """1.20.0: السؤال قبل أول إرسال، والجواب يُحفظ ويُعكس في الإعدادات."""
    from utils import stats_report
    sent = []
    monkeypatch.setattr(stats_report, "should_ask", lambda config: True)
    monkeypatch.setattr(stats_report, "report_in_background",
                        lambda config, **k: sent.append(stats_report.enabled(config)))
    monkeypatch.delenv("VTAD_DISABLE_USAGE_REPORT", raising=False)
    monkeypatch.setattr("ui.main_window.arabic_question",
                        lambda *a, **k: False)
    window._ask_usage_stats_then_report()
    app_cfg = window.config.application
    assert app_cfg.usage_stats_asked is True and app_cfg.share_usage_stats is False
    assert not window.share_stats_check.isChecked() and sent == [False]
