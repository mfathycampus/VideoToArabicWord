"""الخطة المجانية فعليًا: PDF فقط في الواجهة والمخرجات، والدقائق أعلى النافذة.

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


def test_free_pipeline_gates_subtitles_study_and_transcript(free_lease,
                                                            tmp_path):
    host = _host()
    transcript = SimpleNamespace(segments=[object()])
    assert host._allowed_formats(["srt", "vtt", "docx", "pdf"]) == ["pdf"]

    host._write_subtitles(transcript, tmp_path / "a.docx", None)
    assert any("PDF فقط" in note for note in host.last_notes)

    host.config.study.enabled = True
    assert host._build_study_pack(None, transcript, [], None,
                                  lambda *a: None) is None
    assert any("الحزمة التعليمية" in note for note in host.last_notes)

    with pytest.raises(ValueError, match="PDF فقط"):
        host._write_transcript_files(transcript, tmp_path / "a", "عنوان")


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


def test_free_ui_locks_outputs_and_shows_minutes(qapp, free_lease,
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

    # كل ما خارج PDF مطفأ ومُعلَّم؛ وPDF وحده مفعّل ومقفل كمخرج وحيد
    for key, box in window.export_checks.items():
        if key == "pdf":
            assert box.isChecked() and not box.isEnabled()
            assert "PDF فقط" in box.text()
        else:
            assert not box.isChecked(), key
            assert "باقة مدفوعة" in box.text(), key
    assert window.config.document.export_formats == ["pdf"]
    assert "PDF فقط بعلامة مائية" in window.export_section_label.text()
    assert not window.study_check.isChecked()
    assert "باقة مدفوعة" in window.study_check.text()
    assert not window.study_provider.isEnabled()
    assert "باقة مدفوعة" in window.batch_button.text()
    assert "باقة مدفوعة" in window.transcript_only_check.text()
    assert "باقة مدفوعة" in window.screen_guide_button.text()

    # محاولة التفعيل تُرفض برسالة ترقية ولا تُفعَّل
    shown = []
    monkeypatch.setattr(window, "_show_upgrade", shown.append)
    window.export_checks["scorm"].setChecked(True)
    assert not window.export_checks["scorm"].isChecked()
    assert shown == ["scorm"]
    window.study_check.setChecked(True)
    assert not window.study_check.isChecked()
    assert shown[-1] == "education"

    # الدقائق المتبقية أعلى النافذة من رصيد الخادم، بلا اختيار المُدار
    assert _wait_for(qapp, lambda: "الدقائق المتبقية: 18.5" in
                     window.license_badge.text()), window.license_badge.text()

    # بعد مهمة استهلكت: قراءة جديدة تُنقص الرقم المعروض
    balance["minutes"] = 12.0
    window.report_job_usage()
    assert _wait_for(qapp, lambda: "الدقائق المتبقية: 12" in
                     window.license_badge.text()), window.license_badge.text()
    window.dashboard.wait()
    window.close()


def test_free_document_is_pdf_only_no_docx_left(free_lease, monkeypatch,
                                                tmp_path):
    """يُبنى Word موسوم مؤقتًا خارج المخرجات ويُحوَّل؛ لا DOCX يبقى."""
    from document.exporters import pdf_export

    seen = {}

    class FakeGenerator:
        def generate(self, plan, metadata, images_dir, target):
            seen["temp_docx"] = target
            target.write_bytes(b"docx")
            return target

    def fake_convert(docx_path, output_dir):
        seen["converted_from"] = docx_path
        pdf = output_dir / f"{docx_path.stem}.pdf"
        pdf.write_bytes(b"%PDF-fake")
        return pdf

    monkeypatch.setattr(pdf_export, "find_soffice",
                        lambda: tmp_path / "soffice")
    monkeypatch.setattr(pdf_export, "convert", fake_convert)
    host = _host()
    target = tmp_path / "out" / "محاضرة.docx"
    target.parent.mkdir()
    target.write_bytes(b"old editable docx")
    final = host._generate_document(None, None, tmp_path, target,
                                    generator=FakeGenerator())
    assert final == target.with_suffix(".pdf") and final.is_file()
    assert not target.exists()                      # لا DOCX في المخرجات
    assert seen["temp_docx"].parent != target.parent
    assert not seen["temp_docx"].exists()           # المؤقت حُذف


def test_free_document_without_converter_fails_without_word(free_lease,
                                                            monkeypatch,
                                                            tmp_path):
    """غياب LibreOffice/Word: رسالة واضحة، ولا Word بديلًا."""
    from core.exceptions import DocumentGenerationError
    from document.exporters import pdf_export

    monkeypatch.setattr(pdf_export, "find_soffice", lambda: None)
    monkeypatch.setattr(pdf_export, "word_installed", lambda: False)
    host = _host()
    target = tmp_path / "out" / "محاضرة.docx"
    target.parent.mkdir()
    target.write_bytes(b"old editable docx")
    with pytest.raises(DocumentGenerationError, match="LibreOffice"):
        host._generate_document(None, None, tmp_path, target,
                                generator=object())
    assert not target.exists()
    assert not target.with_suffix(".pdf").exists()


def test_free_screen_guide_closed_entirely(free_lease, tmp_path):
    assert app_gate.screen_guide_status() == (False, False)
    from screenguide.guide import Guide, write_guide

    with pytest.raises(ValueError, match="سجّلني"):
        write_guide(Guide(folder=tmp_path, title="دليل"), object())
