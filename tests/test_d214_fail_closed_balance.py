"""D-214: رصيد غير معروف/قديم يمنع بدء المُدارة صفر خصم + إعادة آلية.

عيب جهاز الشغل 2026-12-26 على v1.30.28: مهمة مُدارة 31 دقيقة بدأت
برصيد «آخر معروف» 30 بعد فشل قراءة شبكي ووصلت 12٪ قبل الإلغاء
(صفر خصم)، وفشل شبكي متكرر أول محاولة تفعيل/قراءة رصيد.
"""
import pytest

from licensing import app_gate, client


@pytest.fixture
def tier(monkeypatch):
    def _set(name):
        monkeypatch.setattr(app_gate, "current_tier", lambda: name)
    return _set


@pytest.mark.parametrize("name", ["free", "managed", "education"])
def test_unknown_or_stale_balance_blocks_managed_start(tier, name):
    tier(name)
    # غير مقروء أصلًا / قيمة شاذة: منع قبل البدء لا fail-open
    for bad in (None, float("nan"), -1, "كثير", True):
        assert app_gate.managed_credit_unknown(bad)
        assert app_gate.managed_credit_exhausted(bad)
        assert app_gate.managed_credit_insufficient(bad, 31)
    # آخر معروف 30 بعد فشل قراءة (stale) لا يأذن بمهمة 31 ولا بأي مهمة
    assert app_gate.managed_credit_unknown(30, stale=True)
    assert app_gate.managed_credit_exhausted(30, stale=True)
    assert app_gate.managed_credit_insufficient(30, 31, stale=True)
    assert app_gate.managed_credit_insufficient(30, 5, stale=True)
    # قراءة حديثة: الحد الصارم كما أُعلن — 30 تعني 30
    assert not app_gate.managed_credit_unknown(30)
    assert not app_gate.managed_credit_exhausted(30)
    assert app_gate.managed_credit_insufficient(30, 31)
    assert not app_gate.managed_credit_insufficient(30, 30)
    assert app_gate.managed_credit_exhausted(0)
    # مدة مهمة مجهولة مع رصيد حديث: منع مُدارة (المحلية متاحة)
    assert app_gate.managed_credit_insufficient(30, None)
    assert app_gate.managed_credit_insufficient(30, float("nan"))


def test_non_managed_tiers_never_blocked(tier):
    for name in ("solo", "trial", ""):
        tier(name)
        assert not app_gate.managed_credit_unknown(None, stale=True)
        assert not app_gate.managed_credit_exhausted(None, stale=True)
        assert not app_gate.managed_credit_insufficient(None, 999, stale=True)


def test_balance_read_retries_network_failure(monkeypatch):
    calls = {"n": 0}

    def flaky(path, code, device, timeout):
        calls["n"] += 1
        if calls["n"] < 3:
            raise client.ActivationError("لا شبكة", offline=True)
        return {"credit_minutes": 30}

    monkeypatch.setattr(client, "_get", flaky)
    monkeypatch.setattr(client, "RETRY_DELAYS", (0, 0))
    assert client.managed_balance("VTAW-X", "dev")["credit_minutes"] == 30
    assert calls["n"] == 3


def test_balance_read_gives_up_after_retries_still_unknown(monkeypatch):
    calls = {"n": 0}

    def down(path, code, device, timeout):
        calls["n"] += 1
        raise client.ActivationError("لا شبكة", offline=True)

    monkeypatch.setattr(client, "_get", down)
    monkeypatch.setattr(client, "RETRY_DELAYS", (0, 0))
    with pytest.raises(client.ActivationError) as exc:
        client.managed_balance("VTAW-X", "dev")
    assert exc.value.offline is True     # غير معروف، لا صفر مختلق
    assert calls["n"] == 3


def test_server_refusal_is_never_retried(monkeypatch):
    calls = {"n": 0}

    def refused(path, code, device, timeout):
        calls["n"] += 1
        raise client.ActivationError("الكود ملغي", offline=False)

    monkeypatch.setattr(client, "_get", refused)
    monkeypatch.setattr(client, "RETRY_DELAYS", (0, 0))
    with pytest.raises(client.ActivationError):
        client.managed_balance("VTAW-X", "dev")
    assert calls["n"] == 1


def test_activation_retries_network_failure_same_device(monkeypatch):
    seen = []

    def flaky(path, payload, timeout=client.DEFAULT_TIMEOUT, expect="lease"):
        seen.append((path, payload["device"]))
        if len(seen) < 3:
            raise client.ActivationError("لا شبكة", offline=True)
        return {"lease": "LEASE"}

    monkeypatch.setattr(client, "_post", flaky)
    monkeypatch.setattr(client, "RETRY_DELAYS", (0, 0))
    assert client.activate("VTAW-X", "dev-1", "1.30.29") == "LEASE"
    assert seen == [("/activate", "dev-1")] * 3   # نفس الجهاز كل مرة
