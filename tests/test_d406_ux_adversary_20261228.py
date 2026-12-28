"""خصم D-406 (2026-12-28): محاولة كسر إصلاحات H29/H30/المساعدة.

منفذ بعمق 2 لا يولّد طفل خصم، فهذا ملف خصم منفصل مسمّى صراحة
(بديل D-410 المسموح في المهمة) — لا مراجعة مستقلة بشرية.
"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PyQt6")
    try:
        from PyQt6.QtWidgets import QApplication
    except ImportError as exc:
        pytest.skip(f"QtWidgets غير قابل للتحميل هنا: {exc}")
    yield QApplication.instance() or QApplication([])


def _dialog(qapp, monkeypatch, tmp_path, **kw):
    from tests.test_d406_ux_h29_h30_help_20261228 import _dialog as make

    return make(qapp, monkeypatch, tmp_path, **kw)


def test_adversary_whitespace_only_fields_stay_disabled_with_reason(
        qapp, monkeypatch, tmp_path):
    dialog = _dialog(qapp, monkeypatch, tmp_path)
    for guide, journey in [("\t\n", "إجراء"), ("دليل", " \t "), ("", "")]:
        dialog.guide_combo.setCurrentText(guide)
        dialog.journey_edit.setText(journey)
        qapp.processEvents()
        assert not dialog.start_button.isEnabled()
        assert dialog.start_hint_label.text().strip()
    # مسح بعد الجاهزية يعيد التعطيل وسببه (لا حالة عالقة).
    dialog.guide_combo.setCurrentText("دليل")
    dialog.journey_edit.setText("إجراء")
    qapp.processEvents()
    assert dialog.start_button.isEnabled()
    dialog.journey_edit.clear()
    qapp.processEvents()
    assert not dialog.start_button.isEnabled()
    assert "اسم الإجراء" in dialog.start_hint_label.text()
    dialog.close()


def test_adversary_busy_reason_named_even_with_fields_filled(
        qapp, monkeypatch, tmp_path):
    dialog = _dialog(qapp, monkeypatch, tmp_path)
    dialog.guide_combo.setCurrentText("دليل")
    dialog.journey_edit.setText("إجراء")
    dialog._busy = True
    dialog._refresh_setup()
    qapp.processEvents()
    assert not dialog.start_button.isEnabled()
    assert "جارٍ عمل آخر" in dialog.start_hint_label.text()
    dialog._busy = False
    dialog._refresh_setup()
    assert dialog.start_button.isEnabled()
    dialog.close()


def test_adversary_unknown_tier_and_raw_plan_never_invent_or_leak():
    from licensing import app_gate
    from tests.test_d406_ux_h29_h30_help_20261228 import _lease

    gold = _lease("gold", "")
    assert app_gate.plan_label(gold) == "غير مسمّاة في العقد"
    raw = _lease("", "خطة خاصة بالجامعة · سنة")
    assert app_gate.plan_label(raw) == "خطة خاصة بالجامعة · سنة"
    for lease in (gold, raw, _lease(), _lease("free", "مجاني")):
        text = app_gate.license_details_text(lease)
        assert "MAEEN-SECRET-1234" not in text
        assert "SECRET" not in text


def test_adversary_license_box_no_lease_and_unknown_plan(qapp, monkeypatch):
    from PyQt6.QtWidgets import QWidget

    from licensing import app_gate
    from tests.test_d406_ux_h29_h30_help_20261228 import _lease
    from ui.main_window import MainWindow

    for lease, expected in [(None, "لا كود مفعّل"),
                            (_lease("", ""), "غير مسمّاة في العقد")]:
        monkeypatch.setattr(app_gate, "current_lease", lambda lease=lease: lease)
        window = MainWindow.__new__(MainWindow)
        QWidget.__init__(window)
        window.change_license_code = lambda: None
        box = MainWindow._build_license_box(window)
        box.show()
        qapp.processEvents()
        assert expected in window.license_plan_label.text()
        assert "SECRET" not in window.license_details_label.text()
        if lease is None:
            assert not window.license_copy_button.isEnabled()
        box.close()


def test_adversary_help_copy_exact_and_no_send_surface(qapp):
    from PyQt6.QtWidgets import QApplication

    from ui.help_dialog import HelpDialog

    dialog = HelpDialog()
    dialog.show()
    qapp.processEvents()
    dialog.copy_support_button.click()
    assert QApplication.clipboard().text() == "support@getmaeen.com"
    assert "support@getmaeen.com" in dialog.support_label.accessibleName()
    assert "hello@getmaeen.com" in dialog.hello_label.accessibleName()
    assert "https://getmaeen.com" in dialog.site_label.accessibleName()
    # لا حقل إدخال/إرسال في الحوار: عرض ونسخ وفتح موقع بضغطة فقط.
    from PyQt6.QtWidgets import QLineEdit, QTextEdit

    assert not dialog.findChildren(QLineEdit)
    assert not dialog.findChildren(QTextEdit)
    dialog.close()


def test_adversary_help_button_full_name_accessible(qapp, tmp_path):
    from config.settings import AppConfig
    from ui.main_window import MainWindow

    config = AppConfig()
    config.application.output_dir = tmp_path
    window = MainWindow(config)
    window.show()
    qapp.processEvents()
    assert window.help_button.accessibleName() == "المساعدة والدعم وحول معين"
    assert window.help_button.isEnabled()
    window.close()
