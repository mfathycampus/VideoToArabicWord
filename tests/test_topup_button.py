"""1.22.1: «الرصيد لا يكفي» يعرض زرّ «شحن الرصيد» إلى الصفحة الصحيحة."""
import os

import pytest

from ai.providers import ProviderBillingError, billing_url
from config.settings import AppConfig
from utils.error_reporting import format_error_for_user


def test_billing_page_follows_the_chosen_provider():
    rewrite = AppConfig().rewrite
    rewrite.provider = "anthropic"
    assert "console.anthropic.com" in billing_url(rewrite)
    rewrite.provider, rewrite.preset = "openai_compatible", "openai"
    assert "platform.openai.com" in billing_url(rewrite)
    rewrite.preset = "custom"
    assert billing_url(rewrite) == ""                 # خادم الجهة: لا صفحة معروفة


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PyQt6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


def _window(tmp_path):
    from ui.main_window import MainWindow
    return MainWindow(AppConfig(), tmp_path / "c.yaml")


def _click(window, button_text):
    """حوار الخطأ غير modal (T-36): يُعرض ويبقى، والنقر زرّه فعليًا."""
    box = window._completion_box
    shown = {"buttons": [b.text() for b in box.buttons()]}
    target = next((b for b in box.buttons() if b.text() == button_text), None)
    assert target is not None, shown
    target.click()
    return shown


def test_provider_billing_error_opens_its_billing_page(qapp, monkeypatch, tmp_path):
    from PyQt6.QtGui import QDesktopServices

    window = _window(tmp_path)
    window.config.rewrite.provider = "anthropic"
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    window.on_failed(format_error_for_user(ProviderBillingError("نفد رصيد حساب Anthropic")))
    shown = _click(window, "شحن الرصيد")
    assert "شحن الرصيد" in shown["buttons"]
    assert opened == ["https://console.anthropic.com/settings/billing"]
    window.close()


def test_managed_without_topup_page_copies_a_request(qapp, monkeypatch, tmp_path):
    from PyQt6.QtWidgets import QApplication

    from ai.providers import CreditExhaustedError
    from licensing import app_gate

    monkeypatch.setattr("licensing.keys.TOPUP_URL", "")
    monkeypatch.setattr("licensing.keys.TOPUP_WHATSAPP", "")
    monkeypatch.setattr(app_gate, "current_code", lambda: "VTAW-M")
    monkeypatch.setattr(app_gate, "device_id", lambda: "DEV")
    window = _window(tmp_path)
    window.on_failed(format_error_for_user(CreditExhaustedError()))
    _click(window, "نسخ طلب الشحن")
    copied = QApplication.clipboard().text()
    assert "VTAW-M" in copied and "DEV" in copied
    window.close()


def test_other_errors_keep_the_plain_dialog(qapp, monkeypatch, tmp_path):
    window = _window(tmp_path)
    window.on_failed("[E4001] فشل التفريغ")
    box = window._completion_box
    assert box.windowTitle() == "خطأ"
    assert box.text() == "[E4001] فشل التفريغ"
    assert not box.isModal()          # T-36: لا حبس للواجهة خلف إقرار
    window.close()


def test_managed_with_whatsapp_opens_a_ready_request(qapp, monkeypatch, tmp_path):
    """الأسهل للعميل: محادثة واتساب فيها طلب الشحن جاهزًا — يضغط «إرسال» فقط."""
    from urllib.parse import unquote

    from PyQt6.QtGui import QDesktopServices

    from ai.providers import CreditExhaustedError
    from licensing import app_gate

    monkeypatch.setattr("licensing.keys.TOPUP_WHATSAPP", "+966 5 0000 0000")
    monkeypatch.setattr(app_gate, "current_code", lambda: "VTAW-M")
    monkeypatch.setattr(app_gate, "device_id", lambda: "DEV")
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString(
        url.ComponentFormattingOption.FullyDecoded)))
    window = _window(tmp_path)
    window.on_failed(format_error_for_user(CreditExhaustedError()))
    shown = _click(window, "طلب الشحن عبر واتساب")
    assert "طلب الشحن عبر واتساب" in shown["buttons"]
    assert opened and opened[0].startswith("https://wa.me/966500000000?text=")
    # اليوم السابع: الكود وبصمة الجهاز لا يسافران في رابط واتساب.
    assert "VTAW-M" not in unquote(opened[0])
    assert "DEV" not in unquote(opened[0])
    window.close()
