"""عنوان الخادم: لا يظهر للمستخدم، وينتقل العميل إلى بديل تلقائيًا."""
import json
import urllib.error

import pytest

from licensing import client


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("VTAW_LICENSE_SERVER", raising=False)
    monkeypatch.setattr("licensing.keys.SERVER_URL", "https://license.getmaeen.com")
    monkeypatch.setattr("licensing.keys.FALLBACK_URLS", ("https://backup.getmaeen.com",),
                        raising=False)


class _Resp:
    def __init__(self, body):
        self._b = json.dumps(body).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_order_env_then_hint_then_builtin(monkeypatch):
    client.remember_servers(["https://hint.getmaeen.com/"])
    monkeypatch.setenv("VTAW_LICENSE_SERVER", "https://dev.getmaeen.com")
    assert client.server_urls() == [
        "https://dev.getmaeen.com", "https://hint.getmaeen.com",
        "https://license.getmaeen.com", "https://backup.getmaeen.com"]


def test_non_https_hints_are_ignored():
    client.remember_servers(["http://evil.example", "ftp://x"])
    assert client.server_urls()[0] == "https://license.getmaeen.com"


def test_falls_back_when_primary_unreachable(monkeypatch):
    seen = []

    def fake(request, timeout=0):
        seen.append(request.full_url)
        if "license.getmaeen" in request.full_url:
            raise urllib.error.URLError("down")
        return _Resp({"lease": "L", "servers": ["https://new.getmaeen.com"]})

    monkeypatch.setattr(client, "_urlopen", fake)
    assert client.activate("VTAW-AAAA", "dev") == "L"
    assert seen[0].startswith("https://license.getmaeen.com")
    assert seen[1].startswith("https://backup.getmaeen.com")
    assert client.server_urls()[0] == "https://new.getmaeen.com"   # حُفظ التلميح


def test_error_messages_never_contain_the_url(monkeypatch):
    def boom(request, timeout=0):
        raise urllib.error.URLError("failed https://license.getmaeen.com/activate")

    monkeypatch.setattr(client, "_urlopen", boom)
    with pytest.raises(client.ActivationError) as info:
        client.activate("VTAW-AAAA", "dev")
    assert "getmaeen" not in str(info.value) and "http" not in str(info.value)

    def refused(request, timeout=0):
        raise urllib.error.HTTPError(
            request.full_url, 403, "x", {},
            __import__("io").BytesIO(json.dumps(
                {"error": "راجع https://license.getmaeen.com/help"}).encode()))

    monkeypatch.setattr(client, "_urlopen", refused)
    with pytest.raises(client.ActivationError) as info:
        client.activate("VTAW-AAAA", "dev")
    assert "getmaeen" not in str(info.value)
