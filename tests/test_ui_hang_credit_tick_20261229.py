"""D-449: ui_hang 11 ثانية 2026-12-29 22:20 على v1.30.42.

السلسلة: _credit_tick كل 4 ثوانٍ ← _managed_allowed ←
_lease_usable ← app_gate.check() ← record_use ← كتابة حالة
الترخيص في 3 مواضع على خيط الواجهة. قرص بطيء/فحص مضاد
فيروسات = واجهة محجوبة.
"""
from __future__ import annotations

import threading
import time

from licensing.gate import Status, Verdict, record_use


class _CountingStore:
    def __init__(self, state=None):
        self.state = dict(state or {})
        self.writes = 0

    def read(self):
        return dict(self.state)

    def write(self, state):
        self.writes += 1
        self.state = dict(state)


def test_check_does_not_block_ui_thread_on_slow_state_write(monkeypatch):
    from licensing import app_gate

    started = threading.Event()
    release = threading.Event()
    ran_on = {}

    def slow_record_use(store, now=None, lease_text=None):
        ran_on["thread"] = threading.current_thread()
        started.set()
        release.wait(5)

    monkeypatch.setattr(app_gate, "licensing_enabled", lambda: True)
    monkeypatch.setattr(app_gate, "store", lambda: object())
    monkeypatch.setattr(app_gate, "device_id", lambda: "dev")
    monkeypatch.setattr(
        app_gate, "evaluate",
        lambda store, device, now=None: Verdict(Status.ACTIVE, "فعّال"))
    monkeypatch.setattr(app_gate, "record_use", slow_record_use)

    t0 = time.monotonic()
    verdict = app_gate.check()
    elapsed = time.monotonic() - t0
    assert verdict.can_process
    assert elapsed < 1.0, f"check حجب خيط الواجهة {elapsed:.1f}s"
    assert started.wait(2), "تسجيل الاستخدام لم يبدأ أصلًا"
    assert ran_on["thread"] is not threading.main_thread()
    release.set()
    app_gate._flush_record_use(2)


def test_record_use_skips_write_when_nothing_material_changed():
    now = 1_800_000_000.0
    store = _CountingStore()
    record_use(store, now, "lease-a")
    assert store.writes == 1
    # tick الرصيد كل 4 ثوانٍ: نفس اليوم وlast_seen حديث = صفر كتابة
    for step in (4, 8, 30, 59):
        record_use(store, now + step)
    assert store.writes == 1, "كتابة حالة كل tick بلا تغيير مادي"
    # بعد نافذة التحديث تُكتب من جديد (كشف إرجاع الساعة يبقى حيًّا)
    record_use(store, now + 121)
    assert store.writes == 2
    assert store.state["last_seen"] == int(now + 121)


def test_record_use_still_writes_on_lease_switch_and_new_day():
    now = 1_800_000_000.0
    store = _CountingStore()
    record_use(store, now, "lease-a")
    record_use(store, now + 4, "lease-b")
    assert store.writes == 2
    assert store.state["lease"] == "lease-b"
    record_use(store, now + 90000)  # يوم جديد
    assert store.writes == 3
    assert len(store.state["days"]) == 2


def test_recheck_refusal_clearing_lease_is_serialized_with_record_use(
        monkeypatch):
    """رفض الخادم الصريح يمسح العقد: كتابته تحت قفل التسجيل نفسه،
    وإلا كتب تسجيل خلفي مجدول الحالة القديمة فوق المسح فعاد العقد."""
    from types import SimpleNamespace

    from licensing import app_gate
    from licensing.client import ActivationError

    store = _CountingStore({"lease": "old-lease", "days": ["2026-12-29"]})

    def refuse(*args, **kwargs):
        raise ActivationError("أُلغي الكود", offline=False)

    monkeypatch.setattr(app_gate, "store", lambda: store)
    monkeypatch.setattr(app_gate, "verify",
                        lambda text: SimpleNamespace(code="CODE"))
    monkeypatch.setattr(app_gate, "machine_ids", lambda: ("dev",))
    monkeypatch.setattr(app_gate, "_previous_id", lambda: "")
    monkeypatch.setattr(app_gate.client, "recheck", refuse)

    result = {}
    app_gate._record_lock.acquire()
    try:
        thread = threading.Thread(
            target=lambda: result.setdefault(
                "verdict", app_gate.refresh_online()))
        thread.start()
        thread.join(0.5)
        assert thread.is_alive(), "مسح العقد جرى خارج قفل التسجيل"
    finally:
        app_gate._record_lock.release()
    thread.join(2)
    assert not thread.is_alive()
    assert result["verdict"].status is Status.NEEDS_ACTIVATION
    assert store.state["lease"] == ""
