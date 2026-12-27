"""D-325/D-345: قسم الترخيص يعرض الباقة والأجهزة والكود مقنّعًا.

العيب الحي v1.30.30: زر «تغيير كود التفعيل» وحده — العميل لا يعرف
باقته ولا حد أجهزته ولا يرى كوده مقنّعًا ولا ينسخه للدعم.
"""
import os

import pytest

from licensing import app_gate
from licensing.lease import Lease


def _lease(tier="education", plan="تعليمية · سنة", code="MAEEN-SECRET-1234"):
    return Lease(code=code, device="dev-1", issued_at=1, expires_at=4102444800,
                 max_days=365, recheck_at=4102444800, grace_days=3,
                 plan=plan, extra={"tier": tier})


def test_details_name_plan_devices_and_masked_code():
    text = app_gate.license_details_text(_lease())
    assert "الباقة: التعليمية والفرق" in text
    assert "حد الأجهزة: 5" in text
    assert "MAEEN-SECRET-1234" not in text          # لا كود صريح في العرض
    assert "1234" in text                            # آخره فقط للتعريف
    assert "ينتهي: 2100-01-01" in text


def test_details_free_plan_one_device_and_unknown_tier_honest():
    free = app_gate.license_details_text(_lease("free", "مجاني", "MAEEN-FREE-9"))
    assert "الباقة: المجانية" in free and "حد الأجهزة: 1" in free
    legacy = app_gate.license_details_text(_lease("", "", "MAEEN-OLD-7"))
    assert "غير مسمّاة في العقد" in legacy
    assert "غير محدد في العقد" in legacy            # لا ادعاء «غير محدود»


def test_mask_code_never_reveals_middle():
    assert app_gate.mask_code("MAEEN-SECRET-1234").endswith("1234")
    assert "SECRET" not in app_gate.mask_code("MAEEN-SECRET-1234")
    assert app_gate.mask_code("") == "غير مفعّل"
    assert app_gate.mask_code("AB") == "••"


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PyQt6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PyQt6.QtWidgets import QApplication
    except ImportError as exc:  # بيئة بلا مكتبات Qt الرسومية (libEGL)
        pytest.skip(f"QtWidgets غير قابل للتحميل هنا: {exc}")

    yield QApplication.instance() or QApplication([])


def test_license_box_shows_details_and_copy_button(qapp, monkeypatch):
    from ui.main_window import MainWindow

    monkeypatch.setattr(app_gate, "current_lease", lambda: _lease())
    monkeypatch.setattr(app_gate, "current_code", lambda: "MAEEN-SECRET-1234")
    box = MainWindow._build_license_box.__wrapped__ if hasattr(
        MainWindow._build_license_box, "__wrapped__") else None
    assert box is None  # لا غلاف — نبني عبر نسخة خفيفة أدناه
    window = MainWindow.__new__(MainWindow)
    from PyQt6.QtWidgets import QWidget
    QWidget.__init__(window)
    window.change_license_code = lambda: None
    built = MainWindow._build_license_box(window)
    assert "التعليمية والفرق" in window.license_details_label.text()
    assert "MAEEN-SECRET-1234" not in window.license_details_label.text()
    assert window.license_copy_button.text() == "نسخ كود التفعيل"
    window._copy_license_code()
    from PyQt6.QtWidgets import QApplication
    assert QApplication.clipboard().text() == "MAEEN-SECRET-1234"
    assert "نُسخ" in window.license_copy_button.text()
    built.deleteLater()
