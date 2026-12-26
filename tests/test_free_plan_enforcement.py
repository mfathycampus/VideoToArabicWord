"""الخطة المجانية فعليًا: كاملة الخصائص بلا علامة، والدقائق أعلى النافذة.

السبب الجذري قبل الإصلاح: مربّعات التصدير والحزمة التعليمية كانت تُبنى من
الإعداد المحفوظ وحده فظهرت كلها مفعّلة، والدقائق لا تظهر إلا إن اختير
«معين المُدار» وفُعّلت إعادة الصياغة.
"""
import os
import time
from types import SimpleNamespace

import pytest

from licensing import app_gate, client
from licensing.lease import Lease
from licensing.signing import generate_keypair, sign
from licensing.state import StateStore

DAY = 86400


@pytest.fixture
def free_lease(tmp_path, monkeypatch):
    private, public = generate_keypair()
    monkeypatch.setattr("licensing.keys.PUBLIC_KEY_B64", public)
    monkeypatch.setattr(app_gate, "_device", "dev-1")
    monkeypatch.setattr(app_gate, "_store", StateStore(
        "dev-1", [tmp_path / "a.json", tmp_path / "b.json"],
        use_registry=False))
    now = time.time()
    lease = sign(Lease(
        code="VTAW-FREE", device="dev-1", issued_at=int(now),
        expires_at=int(now + 365 * DAY), max_days=365,
        recheck_at=int(now + 7 * DAY), grace_days=7,
        plan="مجاني · 30 دقيقة شهريًا",
        extra={"tier": "free", "watermark": True,
               "managed_remaining": 18.5}), private)
    app_gate.install_lease(lease)
    assert app_gate.is_free()
    return lease


def test_free_tier_inferred_from_plan_name():
    lease = Lease(code="VTAW-X", plan="مجاني · 30 دقيقة شهريًا")
    assert app_gate.tier_of(lease) == "free"


# ── بوابات المخرجات في خط المعالجة ───────────────────────────────────
def _host():
    from config.settings import AppConfig
    from core.pipeline_outputs import OutputsMixin

    class Host(OutputsMixin):
        def __init__(self):
            self.config = AppConfig()
            self.last_notes = []

    return Host()


def test_free_pipeline_allows_all_formats(free_lease, tmp_path):
    host = _host()
    transcript = SimpleNamespace(segments=[object()])
    assert host._allowed_formats(
        ["srt", "vtt", "docx", "pdf", "scorm", "infographic"]) == [
        "srt", "vtt", "docx", "pdf", "scorm", "infographic"]
    assert not app_gate.watermarked()


# ── الواجهة ──────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PyQt6.QtWidgets import QApplication
    except ImportError as exc:  # مكتبات Qt النظامية غائبة محليًا؛ CI يثبّتها
        pytest.skip(f"PyQt6.QtWidgets غير متاح: {exc}")

    yield QApplication.instance() or QApplication([])


def _wait_for(qapp, predicate, seconds=5.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_free_ui_full_outputs_and_shows_minutes(qapp, free_lease,
                                                 monkeypatch, tmp_path):
    from config.settings import AppConfig
    from ui.main_window import MainWindow

    balance = {"minutes": 18.5}
    monkeypatch.setattr(
        client, "managed_balance",
        lambda code, device, timeout=0: {"credit_minutes": balance["minutes"]})
    monkeypatch.setattr(MainWindow, "_auto_pick_managed", lambda self: None)

    config = AppConfig()
    config.application.output_dir = tmp_path / "out"
    config.document.export_formats = ["html", "pdf", "pptx", "scorm",
                                      "study", "flashcards"]
    config.study.enabled = True
    window = MainWindow(config, tmp_path / "c.yaml")
    window.license_verdict = app_gate.check()
    qapp.processEvents()

    # كل الصيغ مفعّلة بلا شارة باقة مدفوعة — المجانية كاملة الخصائص
    for key, box in window.export_checks.items():
        assert box.isEnabled(), key
        assert "باقة مدفوعة" not in box.text(), key
        assert "علامة مائية" not in box.text(), key
    assert "علامة مائية" not in window.export_section_label.text()
    assert "باقة مدفوعة" not in window.study_check.text()
    assert "باقة مدفوعة" not in window.batch_button.text()
    assert "باقة مدفوعة" not in window.transcript_only_check.text()
    assert "باقة مدفوعة" not in window.screen_guide_button.text()

    # الدقائق المتبقية أعلى النافذة من رصيد الخادم، بلا اختيار المُدار
    assert _wait_for(qapp, lambda: "دقائق الذكاء الاصطناعي المتبقية: 18.5" in
                     window.license_badge.text()), window.license_badge.text()

    # بعد مهمة استهلكت: قراءة جديدة تُنقص الرقم المعروض
    balance["minutes"] = 12.0
    window.report_job_usage()
    assert _wait_for(qapp, lambda: "دقائق الذكاء الاصطناعي المتبقية: 12" in
                     window.license_badge.text()), window.license_badge.text()
    window.dashboard.wait()
    window.close()


def test_free_document_is_docx_no_watermark_path(free_lease, tmp_path):
    """المجانية تنتج Word قابلًا للتحرير كالمدفوعة، بلا مسار PDF موسوم."""
    seen = {}

    class FakeGenerator:
        def generate(self, plan, metadata, images_dir, target):
            seen["target"] = target
            target.write_bytes(b"docx")
            return target

    host = _host()
    target = tmp_path / "out" / "محاضرة.docx"
    target.parent.mkdir()
    final = host._generate_document(None, None, tmp_path, target,
                                    generator=FakeGenerator())
    assert final == target and target.is_file()
    assert seen["target"] == target


def test_free_screen_guide_open(free_lease, tmp_path):
    assert app_gate.screen_guide_status() == (True, False)
