"""P-06: نفاد دقائق معين بلا CTA شراء؛ حساب مزوّد العميل وحده له زر مراجعة."""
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
    shown = _click(window, "مراجعة حساب المزوّد")
    assert "مراجعة حساب المزوّد" in shown["buttons"]
    assert opened == ["https://console.anthropic.com/settings/billing"]
    window.close()


def test_managed_credit_exhausted_has_no_purchase_cta(qapp, monkeypatch, tmp_path):
    from ai.providers import CreditExhaustedError

    window = _window(tmp_path)
    window.on_failed(format_error_for_user(CreditExhaustedError()))
    box = window._completion_box
    assert [b.text() for b in box.buttons()] == ["حسنًا"]
    assert "اشحن" not in box.text() and "ريال" not in box.text()
    window.close()


def test_other_errors_keep_the_plain_dialog(qapp, monkeypatch, tmp_path):
    window = _window(tmp_path)
    window.on_failed("[E4001] فشل التفريغ")
    box = window._completion_box
    assert box.windowTitle() == "خطأ"
    assert box.text() == "[E4001] فشل التفريغ"
    assert not box.isModal()          # T-36: لا حبس للواجهة خلف إقرار
    window.close()


def test_managed_credit_exhausted_never_opens_whatsapp(qapp, monkeypatch, tmp_path):
    from PyQt6.QtGui import QDesktopServices

    from ai.providers import CreditExhaustedError

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    window = _window(tmp_path)
    window.on_failed(format_error_for_user(CreditExhaustedError()))
    assert opened == []
    assert [b.text() for b in window._completion_box.buttons()] == ["حسنًا"]
    window.close()
