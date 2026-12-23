"""اليوم العاشر — رصيد الدقائق فقط: هوية الكود، فشل القراءة،
القيم الشاذة/الكسور، ومفتاح منع تكرار النداء المُدار.

بنود checklist: 3، 4، 41، 44–46، 49، 78. اختبارات الواجهة تتطلب
PyQt6 وتُتخطى بدونه؛ منطق الرصيد نفسه بلا Qt.
"""
import math

import pytest

from licensing.client import (
    ActivationError, format_credit_minutes, valid_credit_minutes)


# ── قيم شاذة وكسور (بندا 3، 46) ──────────────────────────────────────
@pytest.mark.parametrize("value", [
    -1, -0.5, math.nan, math.inf, -math.inf, None, True, False,
    "nan", "inf", "-5", "abc", "", "  ", 10 ** 12, object(),
])
def test_invalid_credit_values_rejected(value):
    assert valid_credit_minutes(value) is None
    assert format_credit_minutes(value) == "غير معروف"


@pytest.mark.parametrize("value,shown", [
    (0, "0"), (30, "30"), (42.5, "42.5"), ("17.25", "17.25"),
    (29.999, "29.99"),          # لا تضخيم إلى 30
    (9.75, "9.75"), (0.004, "أقل من 0.01"),   # بقاء صغير لا يصير صفرًا
    (0.01, "0.01"), (1800, "1800"), (1e-5, "أقل من 0.01"),
])
def test_credit_format_floors_and_never_hides(value, shown):
    assert format_credit_minutes(value) == shown


def test_managed_balance_invalid_reply_is_failure_not_zero(monkeypatch):
    from licensing import client

    for bad in ({"credit_minutes": -3}, {"credit_minutes": float("nan")},
                {}, {"credit_minutes": "كثير"}):
        monkeypatch.setattr(client, "_get", lambda *a, _b=bad, **k: _b)
        with pytest.raises(ActivationError):
            client.managed_balance("VTAW-AAAA", "dev-1")
    monkeypatch.setattr(client, "_get",
                        lambda *a, **k: {"credit_minutes": "12.5"})
    assert client.managed_balance("VTAW-AAAA", "dev-1")["credit_minutes"] == 12.5


# ── هوية الكود في حالة الرصيد (بند 45) ───────────────────────────────
def test_credit_state_carries_code_identity():
    import ai.providers as providers

    providers._managed_credit.clear()
    providers._managed_credit.update(
        minutes=12.5, at=1.0, code="VTAW-OLD")
    assert providers.managed_credit_state("VTAW-OLD")["minutes"] == 12.5
    assert providers.managed_credit_state(" vtaw-old ")["minutes"] == 12.5
    assert providers.managed_credit_state("VTAW-NEW") == {}
    providers._managed_credit.clear()


def test_bad_credit_header_keeps_last_known():
    import ai.providers as providers

    provider = object.__new__(providers.MaeenManagedProvider)
    providers._REQUEST_CODE.set("VTAW-AAAA")
    providers._managed_credit.clear()
    provider._on_response_headers({"x-maeen-credit-minutes": "42.5"})
    assert providers.managed_credit_state("VTAW-AAAA")["minutes"] == 42.5
    for bad in ("nan", "-5", "inf", "abc", None, "1e12"):
        provider._on_response_headers({"x-maeen-credit-minutes": bad})
        state = providers.managed_credit_state("VTAW-AAAA")
        assert state["minutes"] == 42.5, bad   # آخر معروف لا يُمحى
    providers._managed_credit.clear()


# ── منع التكرار عبر إعادات النداء المنطقي (بند 49) ──────────────────
def test_retry_reuses_one_idempotency_key(monkeypatch):
    import ai.providers as providers

    monkeypatch.setattr(providers, "BACKOFF_SECONDS", 0)
    seen = []

    class Flaky:
        info = providers.ProviderInfo("x", "x", True, "")

        def complete(self, system, user, max_tokens=2048, timeout=180):
            seen.append(providers._IDEMPOTENCY_KEY.get())
            if len(seen) % 2 == 1:
                raise providers.RewriteUnavailableError("عابر", retryable=True)
            return "تم"

    assert providers.complete_with_retry(Flaky(), "s", "u") == "تم"
    assert seen[0] and seen[0] == seen[1]          # إعادة = المفتاح نفسه
    assert providers.complete_with_retry(Flaky(), "s", "u") == "تم"
    assert seen[2] and seen[2] != seen[0]          # نداء جديد = مفتاح جديد
    assert providers._IDEMPOTENCY_KEY.get() is None


# ── الواجهة: فشل القراءة وتبديل الكود (بنود 41، 44، 45) ─────────────
def _panel():
    pytest.importorskip("PyQt6")
    from ui.rewrite_panel import RewritePanelMixin

    panel = object.__new__(RewritePanelMixin)
    panel._credit_text = ""
    panel._credit_minutes = None
    panel._credit_stale = False
    panel._credit_for = "VTAW-AAAA"
    panel._credit_seq = 1
    panel._job_credit_start = None
    panel._job_report_pending = False
    panel._update_rewrite_note = lambda: None
    panel.append_log = lambda _text: None
    return panel


def test_credit_failure_keeps_last_known_labelled():
    panel = _panel()
    panel._set_credit(12.5)
    panel._credit_failed("لا شبكة")
    assert panel._credit_minutes == 12.5            # لا يُمحى ولا يصير صفرًا
    assert panel._credit_stale is True
    assert "12.5" in panel._credit_text and "آخر معروف" in panel._credit_text


def test_credit_failure_without_known_shows_error_only():
    panel = _panel()
    panel._credit_failed("لا شبكة")
    assert panel._credit_minutes is None
    assert "تعذّرت قراءة الرصيد" in panel._credit_text


def test_stale_or_foreign_code_reading_rejected():
    panel = _panel()
    panel._set_credit(12.5)
    panel._set_credit_latest(99, "VTAW-OTHER", 1)   # كود سابق
    assert panel._credit_minutes == 12.5
    panel._set_credit_latest(99, "VTAW-AAAA", 0)    # قراءة قديمة
    assert panel._credit_minutes == 12.5
    panel._credit_failed_latest("خطأ", "VTAW-OTHER", 1)
    assert panel._credit_stale is False
    panel._set_credit_latest(9.99, "VTAW-AAAA", 1)
    assert panel._credit_minutes == 9.99


def test_invalid_credit_value_keeps_last_known():
    panel = _panel()
    panel._set_credit(12.5)
    panel._set_credit(float("nan"))
    assert panel._credit_minutes == 12.5
    assert "آخر معروف" in panel._credit_text


def test_usage_rows_invalid_values_not_zero_or_crash():
    pytest.importorskip("PyQt6")
    from ui.rewrite_panel import format_usage_rows

    text = format_usage_rows({
        "credit_minutes": float("nan"),
        "calls": [{"at": 1_760_000_000, "minutes": -2},
                  {"at": "x", "minutes": 1.5}, "junk"]})
    assert "غير معروف" in text.splitlines()[0]
    assert "1.50" in text and "مجموعها: 1.50" in text
