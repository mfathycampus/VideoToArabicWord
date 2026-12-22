"""عقدٌ واحد لكل مزوّد يرسل عبر الشبكة — المرحلة 1 من خطة 18 نوفمبر.

كل مزوّد يُضاف يجب أن يحقّق الشيء نفسه، فالاختبار واحدٌ يدور عليها كلها:

1. ``http://`` إلى غير الجهاز نفسه يُرفض **قبل** فتح أي اتصال، ولا يُسجَّل خروج.
2. فشل الاتصال قبل الإرسال (``URLError``) يُسجَّل محاولةً **بلا** خروج.
3. ردٌّ بخطأ HTTP يعني أن الطلب وصل: يُسجَّل خروجًا.
4. انقطاعٌ بعد الإرسال (مهلة القراءة) يُسجَّل خروجًا.
5. المفتاح لا يظهر في رسالة الخطأ ولا في السجلّ.
6. بوّابة التدقيق الإلزامية تمنع الطلب قبل الاتصال.

``ollama`` المحلي خارج العقد عمدًا (لا خروج)؛ ``ollama`` على جهاز آخر داخله.
"""
from __future__ import annotations

import io
import logging
import urllib.error
import urllib.request

import pytest

from ai import providers

KEY = "sk-contract-SECRET-0123456789"


def _openai(base):
    return providers.OpenAICompatibleProvider(model="m", base_url=base, api_key=KEY)


def _azure(base):
    return providers.AzureOpenAIProvider(endpoint=base, deployment="d", api_key=KEY)


def _anthropic(base):
    return providers.AnthropicProvider(model="m", base_url=base, api_key=KEY)


def _managed(base, monkeypatch):
    from licensing import app_gate, client

    monkeypatch.setattr(client, "server_url", lambda: base)
    monkeypatch.setattr(app_gate, "current_code", lambda: KEY)
    monkeypatch.setattr(app_gate, "device_id", lambda: "device-1")
    return providers.MaeenManagedProvider()


def _ollama_remote(base):
    return providers.OllamaProvider(model="m", host=base)


FACTORIES = {
    "openai_compatible": _openai,
    "azure_openai": _azure,
    "anthropic": _anthropic,
    "maeen_managed": _managed,
    "ollama_remote": _ollama_remote,
}


def _build(name, base, monkeypatch):
    factory = FACTORIES[name]
    if name == "maeen_managed":
        return factory(base, monkeypatch)
    return factory(base)


@pytest.fixture(autouse=True)
def _clean_egress():
    providers.reset_egress()
    providers.set_egress_gate(None)
    yield
    providers.reset_egress()
    providers.set_egress_gate(None)


def _urlopen_raising(exc, calls):
    def fake(request, timeout=None):
        calls.append(request)
        raise exc
    return fake


def _http_error(code=500):
    return urllib.error.HTTPError("https://x.example/", code, "err", {},
                                  io.BytesIO(b'{"error": "boom"}'))


ALL = sorted(FACTORIES)


@pytest.mark.parametrize("name", ALL)
def test_plain_http_to_a_remote_host_never_connects(name, monkeypatch):
    calls = []
    monkeypatch.setattr(providers, "_safe_urlopen",
                        _urlopen_raising(AssertionError("اتصال!"), calls))
    provider = _build(name, "http://203.0.113.7:8080", monkeypatch)
    with pytest.raises(providers.FatalProviderError) as info:
        provider.complete("s", "u", timeout=5)
    assert calls == []
    assert providers.egress_report()["attempts"] == []
    assert KEY not in str(info.value)


@pytest.mark.parametrize("name", ALL)
def test_connection_failure_is_an_attempt_without_egress(name, monkeypatch):
    calls = []
    monkeypatch.setattr(providers, "_safe_urlopen", _urlopen_raising(
        urllib.error.URLError("Name or service not known"), calls))
    provider = _build(name, "https://unreachable.example", monkeypatch)
    with pytest.raises(Exception) as info:
        provider.complete("s", "u", timeout=5)
    report = providers.egress_report()
    assert calls, "يجب أن يُحاوَل الاتصال"
    assert report["sent"] is False and report["attempts"]
    assert KEY not in str(info.value)


@pytest.mark.parametrize("name", ALL)
def test_http_error_reply_counts_as_egress(name, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(providers, "_safe_urlopen",
                        _urlopen_raising(_http_error(500), calls))
    provider = _build(name, "https://api.example", monkeypatch)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(Exception) as info:
            provider.complete("s", "u", timeout=5)
    report = providers.egress_report()
    assert report["sent"] is True
    expected = "ollama" if name == "ollama_remote" else provider.info.name
    assert expected in report["providers"]
    assert KEY not in str(info.value)
    assert KEY not in caplog.text


@pytest.mark.parametrize("name", ALL)
def test_timeout_after_send_counts_as_egress(name, monkeypatch):
    calls = []
    monkeypatch.setattr(providers, "_safe_urlopen",
                        _urlopen_raising(TimeoutError("read timed out"), calls))
    provider = _build(name, "https://api.example", monkeypatch)
    with pytest.raises(Exception) as info:
        provider.complete("s", "u", timeout=5)
    assert providers.egress_report()["sent"] is True
    assert KEY not in str(info.value)


@pytest.mark.parametrize("name", ALL)
def test_audit_gate_blocks_before_connecting(name, monkeypatch):
    calls = []
    monkeypatch.setattr(providers, "_safe_urlopen",
                        _urlopen_raising(AssertionError("اتصال!"), calls))

    def gate():
        raise providers.FatalProviderError("سجلّ التدقيق غير قابل للكتابة")

    providers.set_egress_gate(gate)
    provider = _build(name, "https://api.example", monkeypatch)
    with pytest.raises(providers.FatalProviderError):
        provider.complete("s", "u", timeout=5)
    assert calls == []
    assert providers.egress_report()["sent"] is False


@pytest.mark.parametrize("name", ALL)
def test_remote_providers_are_never_labelled_local(name, monkeypatch):
    provider = _build(name, "https://api.example", monkeypatch)
    assert provider.info.is_local is False


# ── Ollama على الجهاز نفسه: خارج العقد، ولا يتغيّر سلوكه ───────────────
@pytest.mark.parametrize("host", ["http://127.0.0.1:11434", "http://localhost:11434",
                                  "http://[::1]:11434"])
def test_local_ollama_stays_local_and_records_nothing(host, monkeypatch):
    calls = []
    monkeypatch.setattr(providers, "_safe_urlopen", _urlopen_raising(
        urllib.error.URLError("refused"), calls))
    provider = providers.OllamaProvider(model="m", host=host)
    assert provider.info.is_local is True
    with pytest.raises(providers.RewriteUnavailableError):
        provider.complete("s", "u", timeout=5)
    assert calls and providers.egress_report()["attempts"] == []


def test_remote_ollama_counts_as_permitted_cloud_in_the_audit():
    from config.settings import AppConfig
    from utils.audit import cloud_providers_in_use

    config = AppConfig()
    config.rewrite.enabled = True
    config.rewrite.provider = "ollama"
    config.rewrite.base_url = "https://gpu-box.example:11434"
    assert cloud_providers_in_use(config) == ["ollama"]
    config.rewrite.base_url = "http://127.0.0.1:11434"
    assert cloud_providers_in_use(config) == []
