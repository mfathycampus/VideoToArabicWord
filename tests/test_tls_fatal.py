"""مصافحة TLS قاطعة لا تُعاد ولا تُسجَّل إرسالًا (2026-12-24).

على جهاز محمد فشل الوضع المرئي بـ``WRONG_VERSION_NUMBER`` فأُعيدت
المحاولة ثلاثًا، ثم سقطت الصياغة النصية بنفس المزوّد فأُعيدت في كل
دفعة — بطء بلا فائدة، لأن بروكسي/جدارًا يعترض الاتصال لا يصلحه
الانتظار. الخطأ القاطع نهائي، وعابر الشبكة يبقى قابلًا للإعادة.
"""
from __future__ import annotations

import ssl
import urllib.error

import pytest

from ai import providers


@pytest.fixture(autouse=True)
def _clean_egress():
    providers.reset_egress()
    providers.set_egress_gate(None)
    yield
    providers.reset_egress()
    providers.set_egress_gate(None)


def _tls_url_error():
    return urllib.error.URLError(
        ssl.SSLError("[SSL: WRONG_VERSION_NUMBER] wrong version number"))


def test_tls_fatal_is_not_retryable_and_marks_unreachable():
    error = providers._connection_error("خدمة", _tls_url_error(), "عام")
    assert error.retryable is False
    assert error.provider_unreachable is True
    assert "WRONG_VERSION_NUMBER" in str(error)
    assert "لم يُرسل النص" in str(error)


def test_cert_verification_failure_is_fatal():
    exc = urllib.error.URLError(
        ssl.SSLCertVerificationError("certificate verify failed"))
    error = providers._connection_error("خدمة", exc, "عام")
    assert error.retryable is False
    assert "CERTIFICATE_VERIFY_FAILED" in str(error)


def test_ordinary_connection_error_stays_retryable():
    error = providers._connection_error(
        "خدمة", urllib.error.URLError("Name or service not known"), "عام")
    assert error.retryable is True
    assert error.provider_unreachable is False


def test_transient_ssl_cut_stays_retryable():
    # قطع أثناء المصافحة قد يكون عابرًا — القائمة ضيقة عمدًا.
    exc = urllib.error.URLError(ssl.SSLError("EOF occurred in violation"))
    error = providers._connection_error("خدمة", exc, "عام")
    assert error.retryable is True


def test_anthropic_tls_failure_is_attempt_without_egress(monkeypatch):
    calls = []

    def fake(request, timeout=None):
        calls.append(request)
        raise _tls_url_error()

    monkeypatch.setattr(providers, "_safe_urlopen", fake)
    provider = providers.AnthropicProvider(
        model="m", base_url="https://api.example", api_key="k")
    with pytest.raises(providers.RewriteUnavailableError) as info:
        provider.complete("s", "u", timeout=5)
    assert info.value.retryable is False
    assert info.value.provider_unreachable is True
    report = providers.egress_report()
    assert report["sent"] is False and report["attempts"]


def test_raw_tls_error_is_not_recorded_as_sent(monkeypatch):
    def fake(request, timeout=None):
        raise ssl.SSLError("[SSL: WRONG_VERSION_NUMBER] wrong version")

    monkeypatch.setattr(providers, "_safe_urlopen", fake)
    provider = providers.AnthropicProvider(
        model="m", base_url="https://api.example", api_key="k")
    with pytest.raises(providers.RewriteUnavailableError) as info:
        provider.complete("s", "u", timeout=5)
    assert info.value.provider_unreachable is True
    assert providers.egress_report()["sent"] is False


def test_complete_with_retry_calls_tls_fatal_once():
    calls = []

    class _Provider:
        info = providers.ProviderInfo(
            name="x", label_ar="خدمة", is_local=False, privacy_note="")

        def complete(self, *args, **kwargs):
            calls.append(1)
            raise providers._connection_error(
                "خدمة", _tls_url_error(), "عام")

    with pytest.raises(providers.RewriteUnavailableError):
        providers.complete_with_retry(_Provider(), "s", "u")
    assert len(calls) == 1
