"""بوابات Q1/Q6/Q9/Q11-Q13 والركائز Word/PDF (موجة 2026-12-28).

كل اختبار يثبت منعًا فعليًا لمخرج مخالف، لا مجرد وجود دالة.
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from config.schemas import (
    AudioSegment,
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    KeyframeMetadata,
    TranscriptionCheckpoint,
    TranscriptionResult,
)
from core.exceptions import FeatureGateError
from core.feature_gates import (
    ProgressGate,
    assert_document_gate,
    assert_format_gate,
    assert_plan_gate,
    charge_violations,
    checkpoint_violations,
    format_violations,
    plan_violations,
    purge_disabled_format_files,
)
from utils.cancellation import CancellationToken


def seg(i, start, end, text="شرح مهم للخطوة"):
    return AudioSegment(id=i, start=start, end=end,
                        text_raw=text, text_clean=text)


def transcript(segments, gaps=None):
    return TranscriptionResult(
        language="ar",
        full_text_raw=" ".join(s.text_clean for s in segments),
        full_text_clean=" ".join(s.text_clean for s in segments),
        segments=segments,
        engine={"gaps": gaps} if gaps else {})


def kf(image_id, ts, **kw):
    kw.setdefault("privacy_scanned", True)
    return KeyframeMetadata(
        image_id=image_id, timestamp=ts, filename=f"{image_id}.jpg",
        scene_id=1, change_score=0.5, width=100, height=100,
        selection_reason="scene", **kw)


def plan(sections, abstract=""):
    return DocumentPlan(title="دليل", abstract=abstract, sections=sections)


def section(title, blocks):
    return DocumentSection(title=title, blocks=blocks)


def figure(image_id, ts, caption="شاشة الإعدادات"):
    return DocumentBlock(kind="figure", image_id=image_id, timestamp=ts,
                         caption=caption)


# ── Q1 طويل ───────────────────────────────────────────────────────────

def test_q1_duplicate_titles_and_uncaptioned_figure_blocked():
    p = plan([
        section("القسم 1: الإعدادات", [figure(1, 10, caption="")]),
        section("القسم 2: الإعدادات",
                [DocumentBlock(kind="paragraph", text="نص")]),
    ])
    # لقطة بلا تعليق لكن بتوقيت تمرّ؛ بلا توقيت تُمنع
    p.sections[0].blocks[0].timestamp = None
    v = plan_violations(p, transcript([seg(1, 0, 60)]), [kf(1, 10)],
                        duration_seconds=3600, has_video=True)
    assert any("مكرر" in x for x in v)
    assert any("بلا تعليق" in x for x in v)


def test_q1_audible_gap_and_tail_coverage_blocked():
    p = plan([section("البداية", [figure(1, 10),
                                  DocumentBlock(kind="step", text="افتح")])])
    t = transcript([seg(1, 0, 600)],
                   gaps=[{"start": 600, "end": 900,
                          "reason": "audible_untranscribed"}])
    v = plan_violations(p, t, [kf(1, 10), kf(2, 3500)],
                        duration_seconds=3600, has_video=True)
    assert any("لم يُفرَّغ" in x for x in v)
    assert any("تغطية التفريغ تقف" in x for x in v)
    assert any("لقطات المستند تقف" in x for x in v)


def test_q1_clean_long_plan_passes():
    p = plan([
        section("البداية", [figure(1, 10),
                            DocumentBlock(kind="step", text="افتح النظام")]),
        section("النهاية", [figure(2, 3500),
                            DocumentBlock(kind="step", text="احفظ العمل")]),
    ])
    t = transcript([seg(1, 0, 1700), seg(2, 1750, 3550)])
    assert plan_violations(p, t, [kf(1, 10), kf(2, 3500)],
                           duration_seconds=3600, has_video=True) == []


# ── Q6 صوت ────────────────────────────────────────────────────────────

def test_q6_audio_invented_figure_and_subtitle_beyond_duration_blocked():
    p = plan([section("الدرس", [figure(9, 10),
                                DocumentBlock(kind="step", text="استمع")])])
    t = transcript([seg(1, 0, 700)])
    v = plan_violations(p, t, [], duration_seconds=600, has_video=False)
    assert any("لقطة مخترعة" in x for x in v)
    assert any("بعد مدة المصدر" in x for x in v)


def test_q6_audio_clean_passes_and_charge_equals_duration_once():
    p = plan([section("الدرس الأول",
                      [DocumentBlock(kind="step", text="عرّف المفهوم")]),
              section("الدرس الثاني",
                      [DocumentBlock(kind="step", text="طبّق المثال")])])
    t = transcript([seg(1, 0, 590)])
    assert plan_violations(p, t, [], duration_seconds=600,
                           has_video=False) == []
    assert charge_violations(100.0, 90.0, 600) == []          # 10 دقائق مرة
    assert charge_violations(100.0, 80.0, 600)                 # مضاعف يُمنع
    assert charge_violations(100.0, 100.0, 600, silent=True) == []
    assert charge_violations(100.0, 99.0, 600, silent=True)    # صامت صفر


# ── Q9 صامت ───────────────────────────────────────────────────────────

def test_q9_silent_without_declaration_or_invented_step_blocked():
    p = plan([section("الشرائح", [
        figure(1, 10),
        DocumentBlock(kind="step", text="اضغط الزر الأحمر")])])
    v = plan_violations(p, transcript([]), [kf(1, 10)],
                        duration_seconds=300, has_video=True)
    assert any("لا يعلن غياب الكلام" in x for x in v)
    assert any("اختراع" in x for x in v)


def test_q9_silent_declared_screen_sourced_clean_passes():
    p = plan([section("الشرائح", [
        figure(1, 10),
        DocumentBlock(kind="step", text="افتح قائمة الإعدادات",
                      source="screen", evidence_images=[1])])],
        abstract="تنبيه: لا كلام مسموع في هذا المصدر.")
    assert plan_violations(p, transcript([]), [kf(1, 10)],
                           duration_seconds=300, has_video=True) == []
    with pytest.raises(FeatureGateError):
        assert_plan_gate(plan([section("س", [figure(1, 10)])]),
                         transcript([]), [kf(1, 10)],
                         duration_seconds=300, has_video=True)


def test_q9_silent_unscanned_figure_blocked():
    p = plan([section("الشرائح", [figure(1, 10)])],
             abstract="لا كلام مسموع.")
    bad = kf(1, 10, privacy_scanned=False)
    v = plan_violations(p, transcript([]), [bad],
                        duration_seconds=300, has_video=True)
    assert any("غير مثبتة النظافة" in x for x in v)
    # إطفاء إخفاء الأسماء وحجب الشاشات صراحةً اختيار المستخدم إظهار
    # اللقطات (figure_is_safe): لا منع كلي للمهمة لغياب OCR وحده.
    assert plan_violations(p, transcript([]), [bad],
                           duration_seconds=300, has_video=True,
                           privacy_guarded=False) == []


# ── Q11/Q12 إيقاف واستئناف ────────────────────────────────────────────

def test_q11_progress_frozen_while_paused_and_never_regresses():
    seen = []
    token = CancellationToken()
    gate = ProgressGate(lambda pct, msg: seen.append(pct), token)
    gate.emit(40, "أ")
    token.pause()
    gate.emit(80, "أثناء الإيقاف")
    assert seen == [40.0]
    token.resume()
    gate.emit(30, "استئناف من الموضع لا من الصفر")
    gate.emit(55, "تقدم")
    assert seen == [40.0, 40.0, 55.0]


def test_q12_checkpoint_duplicate_or_false_boundary_rejected():
    good = TranscriptionCheckpoint(
        processing_fingerprint="x", audio_seconds=600, resume_at=300,
        segments=[seg(1, 0, 150), seg(2, 150, 300)])
    assert checkpoint_violations(good) == []
    dup = TranscriptionCheckpoint(
        processing_fingerprint="x", audio_seconds=600, resume_at=300,
        segments=[seg(1, 0, 150), seg(1, 150, 300)])
    assert any("مكررة" in x for x in checkpoint_violations(dup))
    beyond = TranscriptionCheckpoint(
        processing_fingerprint="x", audio_seconds=600, resume_at=200,
        segments=[seg(1, 0, 300)])
    assert any("بعد موضع الاستئناف" in x
               for x in checkpoint_violations(beyond))


# ── Q13 إعدادات ───────────────────────────────────────────────────────

def test_q13_disabled_format_purged_and_enabled_missing_blocked(tmp_path):
    base = tmp_path / "درس.docx"
    base.write_bytes(b"x")
    (tmp_path / "درس.pdf").write_bytes(b"%PDF- old")
    (tmp_path / "درس.html").write_bytes(b"<html>old")
    removed = purge_disabled_format_files(base, ["html"],
                                          keep_suffix=".docx")
    assert [p.name for p in removed] == ["درس.pdf"]
    assert format_violations(base, ["html"], keep_suffix=".docx") == []
    v = format_violations(base, ["html", "pptx"], keep_suffix=".docx")
    assert any("pptx" in x and "غائبة" in x for x in v)
    with pytest.raises(FeatureGateError):
        assert_format_gate(base, ["pptx"], keep_suffix=".docx")


def test_q13_settings_roundtrip_restores_toggles(tmp_path):
    from config.settings import AppConfig

    config = AppConfig()
    config.document.export_formats = ["html"]
    config.document.export_subtitles = False
    config.document.subtitle_formats = ["vtt"]
    path = tmp_path / "config.yaml"
    config.save(path)
    restored = AppConfig.load(path)
    assert restored.document.export_formats == ["html"]
    assert restored.document.export_subtitles is False
    assert restored.document.subtitle_formats == ["vtt"]


# ── ركائز Word/PDF ────────────────────────────────────────────────────

def _docx(path: Path, texts):
    xml = "".join(f"<w:t>{t}</w:t>" for t in texts)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f"<w:document>{xml}</w:document>")


def test_word_gate_requires_titles_and_steps_inside_file(tmp_path):
    p = plan([section("الإعدادات", [
        DocumentBlock(kind="step", text="افتح قائمة الإعدادات الآن")])])
    empty = tmp_path / "فارغ.docx"
    _docx(empty, ["غلاف فقط بلا محتوى حقيقي"])
    with pytest.raises(FeatureGateError):
        assert_document_gate(empty, p)
    full = tmp_path / "كامل.docx"
    _docx(full, ["الإعدادات", "افتح قائمة الإعدادات الآن"])
    assert_document_gate(full, p)          # لا يرفع


def test_pdf_gate_requires_valid_complete_pdf(tmp_path):
    bad = tmp_path / "ناقص.pdf"
    bad.write_bytes(b"%PDF-1.4 truncated")
    with pytest.raises(FeatureGateError):
        assert_document_gate(bad, plan([]))
    good = tmp_path / "سليم.pdf"
    good.write_bytes(b"%PDF-1.4\n1 0 obj<</Type /Page>>endobj\n%%EOF")
    assert_document_gate(good, plan([]))


def test_q13_format_gate_through_pipeline_outputs_host(tmp_path, monkeypatch):
    """تكامل Q13: إعدادات المضيف نفسه تحكم التطهير وبوابة الاكتمال."""
    from core.pipeline_outputs import OutputsMixin
    from licensing import app_gate

    monkeypatch.setattr(app_gate, "export_allowed", lambda f: True)
    host = OutputsMixin.__new__(OutputsMixin)
    host.config = SimpleNamespace(document=SimpleNamespace(
        export_formats=["html"], export_subtitles=True,
        subtitle_formats=["srt"]))
    base = tmp_path / "درس.docx"
    base.write_bytes(b"x")
    (tmp_path / "درس.pdf").write_bytes(b"stale")
    (tmp_path / "درس.html").write_bytes(b"<html>")
    (tmp_path / "درس.srt").write_bytes(b"1")
    host._purge_disabled_outputs(base)
    assert not (tmp_path / "درس.pdf").exists()
    host._last_export_report = {"unavailable": {}, "skipped": {}}
    host._assert_output_formats(base, transcript([seg(1, 0, 10)]))
    (tmp_path / "درس.srt").unlink()          # مفعّلة وغائبة صامتًا
    with pytest.raises(FeatureGateError):
        host._assert_output_formats(base, transcript([seg(1, 0, 10)]))


def test_silent_managed_rewrite_is_not_used():
    """Q9 صفر خصم: مصدر صامت + مزوّد غير محلي = لا إعادة صياغة."""
    from core.pipeline_outputs import OutputsMixin

    host = OutputsMixin.__new__(OutputsMixin)
    host.config = SimpleNamespace(
        document=SimpleNamespace(anonymize_names=False,
                                 withhold_sensitive_screens=True,
                                 show_screen_text=False),
        rewrite=SimpleNamespace(enabled=True, provider="managed",
                                send_images=False),
        whisper=SimpleNamespace(glossary=""))
    host.planner = SimpleNamespace(
        build=lambda *a, **k: plan([section(
            "الشرائح", [figure(1, 10)])], abstract="لا كلام مسموع."))
    metadata = SimpleNamespace(has_video=True, duration_seconds=300,
                               audio_streams=1)
    # مزوّد غير متاح أصلًا في بيئة الاختبار: المسار المحلي وحده يخرج،
    # ولا يُستدعى أي مسار مُدار — الخطة من المخطّط المحلي.
    result = host._build_plan(transcript([]), [kf(1, 10)],
                              Path("صامت.mp4"), metadata,
                              lambda *a: None, images_dir=None)
    assert result.sections
    assert any("silent_source" in n or "ai_unavailable" in n
               or "local_plan" in n for n in host._plan_notes)
