"""D-406/D-410 قبول UX (2026-12-28): H29 سبب تعطيل «ابدأ التسجيل» ظاهر،
H30 اسم الباقة ظاهر ومقروء، ومدخل مساعدة/دعم/حول داخل التطبيق.

العيوب حيًا على v1.30.35 جهاز البيت ~07:01 الرياض: زر بدء [not enabled]
بلا سبب، قسم ترخيص بلا اسم باقة محدد ظاهر، ولا مساعدة/حول.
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


def _dialog(qapp, monkeypatch, tmp_path, *, supported=True, allowed=True,
            enabled=True):
    from config.settings import AppConfig
    from licensing import app_gate
    from ui import screenguide_dialog as sg

    monkeypatch.setattr(sg, "screen_guide_supported", lambda: supported)
    monkeypatch.setattr(app_gate, "screen_guide_status",
                        lambda: (allowed, False))
    config = AppConfig()
    config.application.output_dir = tmp_path
    config.screen_guide.enabled = enabled
    config.screen_guide.last_guide = ""
    dialog = sg.ScreenGuideDialog(config)
    dialog.show()
    qapp.processEvents()
    return dialog


# ------------------------------------------------------------------ (أ) H29
def test_h29_missing_journey_reason_visible_beside_start(qapp, monkeypatch,
                                                         tmp_path):
    dialog = _dialog(qapp, monkeypatch, tmp_path)
    dialog.guide_combo.setCurrentText("دليل نظام نور")
    dialog.journey_edit.setText("")
    qapp.processEvents()
    assert not dialog.start_button.isEnabled()
    hint = dialog.start_hint_label
    assert hint.isVisible()
    assert "اسم الإجراء" in hint.text()
    assert "اسم الإجراء" in dialog.start_button.toolTip()
    dialog.close()


def test_h29_missing_both_fields_named_and_filling_enables(qapp, monkeypatch,
                                                           tmp_path):
    dialog = _dialog(qapp, monkeypatch, tmp_path)
    dialog.guide_combo.setCurrentText("   ")
    dialog.journey_edit.setText("  ")
    qapp.processEvents()
    assert not dialog.start_button.isEnabled()
    assert "اسم الدليل" in dialog.start_hint_label.text()
    assert "اسم الإجراء" in dialog.start_hint_label.text()
    dialog.guide_combo.setCurrentText("دليل نظام نور")
    dialog.journey_edit.setText("إضافة مستخدم جديد")
    qapp.processEvents()
    assert dialog.start_button.isEnabled()
    assert "اسم الإجراء" not in dialog.start_hint_label.text()
    dialog.close()


def test_h29_policy_plan_and_platform_reasons_visible(qapp, monkeypatch,
                                                      tmp_path):
    dialog = _dialog(qapp, monkeypatch, tmp_path, enabled=False)
    dialog.guide_combo.setCurrentText("دليل")
    dialog.journey_edit.setText("إجراء")
    qapp.processEvents()
    assert not dialog.start_button.isEnabled()
    assert "سياسة الجهاز" in dialog.start_hint_label.text()
    dialog.close()

    dialog = _dialog(qapp, monkeypatch, tmp_path, allowed=False)
    dialog.guide_combo.setCurrentText("دليل")
    dialog.journey_edit.setText("إجراء")
    qapp.processEvents()
    assert not dialog.start_button.isEnabled()
    assert dialog.start_hint_label.text().strip()  # سبب الباقة ظاهر لا صامت
    dialog.close()

    dialog = _dialog(qapp, monkeypatch, tmp_path, supported=False)
    dialog.guide_combo.setCurrentText("دليل")
    dialog.journey_edit.setText("إجراء")
    qapp.processEvents()
    assert not dialog.start_button.isEnabled()
    assert "Windows" in dialog.start_hint_label.text()
    dialog.close()


# ------------------------------------------------------------------ (ب) H30
def _lease(tier="education", plan="تعليمية · سنة", code="MAEEN-SECRET-1234"):
    from licensing.lease import Lease

    return Lease(code=code, device="dev-1", issued_at=1,
                 expires_at=4102444800, max_days=365,
                 recheck_at=4102444800, grace_days=3,
                 plan=plan, extra={"tier": tier} if tier else {})


def test_h30_plan_label_from_lease_and_honest_unknown():
    from licensing import app_gate

    assert app_gate.plan_label(_lease()) == "التعليمية والفرق"
    assert app_gate.plan_label(_lease("free", "مجاني")) == "المجانية"
    # عقد بلا طبقة وبلا اسم: يُقال صراحة ولا يُخترع اسم.
    assert app_gate.plan_label(_lease("", "")) == "غير مسمّاة في العقد"
    assert app_gate.plan_label(None) == ""


def test_h30_license_box_plan_prominent_and_accessible(qapp, monkeypatch):
    from PyQt6.QtWidgets import QWidget

    from licensing import app_gate
    from ui.main_window import MainWindow

    monkeypatch.setattr(app_gate, "current_lease", lambda: _lease())
    window = MainWindow.__new__(MainWindow)
    QWidget.__init__(window)
    window.change_license_code = lambda: None
    box = MainWindow._build_license_box(window)
    box.show()
    qapp.processEvents()
    assert "التعليمية والفرق" in window.license_plan_label.text()
    assert window.license_plan_label.isVisible()
    # قارئ الشاشة/UIA يقرأ الاسم الفعلي لا عنوانًا عامًا يحجب النص.
    assert "التعليمية والفرق" in window.license_plan_label.accessibleName()
    assert "التعليمية والفرق" in window.license_details_label.accessibleName()
    assert "MAEEN-SECRET-1234" not in window.license_plan_label.text()
    assert "MAEEN-SECRET-1234" not in window.license_details_label.text()
    box.close()


def test_h30_sidebar_badge_names_plan(qapp, monkeypatch):
    from PyQt6.QtWidgets import QLabel, QWidget

    from ui.main_window import MainWindow

    window = MainWindow.__new__(MainWindow)
    QWidget.__init__(window)
    window.license_badge = QLabel()
    window._credit_minutes = None
    window._credit_stale = False

    class _Verdict:
        lease = _lease()
        days_left = 30
        message = "فعّال"

        @property
        def status(self):
            from licensing.gate import Status

            return Status.ACTIVE

    window._license_verdict = _Verdict()
    window._refresh_license_badge()
    assert "التعليمية والفرق" in window.license_badge.text()
    assert "MAEEN-SECRET" not in window.license_badge.text()


# ------------------------------------------------------------------ (ج) حول
def test_help_dialog_shows_version_and_official_support(qapp):
    from ui.help_dialog import HelpDialog
    from version import APP_VERSION

    dialog = HelpDialog()
    dialog.show()
    qapp.processEvents()
    texts = " ".join(
        label.text() for label in dialog.findChildren(type(dialog.title_label)))
    assert APP_VERSION in texts
    assert "support@getmaeen.com" in texts
    assert "hello@getmaeen.com" in texts
    assert "getmaeen.com" in texts
    assert "مساعدة" in dialog.windowTitle() or "حول" in dialog.windowTitle()
    dialog.close()


def test_help_entry_visible_in_sidebar(qapp, monkeypatch, tmp_path):
    from config.settings import AppConfig
    from ui.main_window import MainWindow

    config = AppConfig()
    config.application.output_dir = tmp_path
    window = MainWindow(config)
    window.show()
    qapp.processEvents()
    button = window.help_button
    assert button.isVisible()
    assert "المساعدة والدعم" in button.text()
    assert button.accessibleName() == "المساعدة والدعم وحول معين"
    window.close()
