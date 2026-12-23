"""اليوم العاشر — فصول الفيديو فقط (بنود 27–38 من checklist).

التركيز: توقيتات NaN/Infinity/سالبة، رموز تحكم/اتجاه في العنوان،
تقريب يخلق فصلًا قصيرًا/مكررًا أو يتجاوز مدة الفيديو، سطر التعليمات،
عناوين حساسة، وبوابة الباقة المجانية.
"""
import math
import re

from config.schemas import DocumentPlan, DocumentSection, VideoMetadata
from config.settings import DocumentConfig
from document.exporters import ExportContext, write_exports
from document.exporters.chapters_export import build_chapters, export, render_chapters
from licensing.entitlements import can_export, resolve


def _plan(pairs):
    return DocumentPlan(title="محاضرة", sections=[
        DocumentSection(title=title, start_timestamp=start)
        for start, title in pairs])


def _ctx(tmp_path, pairs, duration=300.0):
    return ExportContext(
        plan=_plan(pairs),
        metadata=VideoMetadata(filename="lesson.mp4",
                               path=tmp_path / "lesson.mp4",
                               duration_seconds=duration, width=800,
                               height=450, fps=30, codec="h264",
                               has_audio=True),
        images_dir=tmp_path, base_path=tmp_path / "lesson.docx",
        document_config=DocumentConfig())


# ── توقيتات فاسدة ────────────────────────────────────────────────────
def test_nan_and_inf_sections_dropped_not_fatal():
    for bad in (math.nan, math.inf, -math.inf):
        chapters = build_chapters(
            _plan([(0, "أ"), (60, "ب"), (bad, "فاسد"), (180, "ج")]), 300.0)
        assert chapters == [(0.0, "أ"), (60.0, "ب"), (180.0, "ج")], bad


def test_negative_timestamp_dropped_not_clamped_to_zero():
    chapters = build_chapters(
        _plan([(-50, "قبل البداية"), (0, "أ"), (60, "ب"), (120, "ج")]), 300.0)
    assert chapters == [(0.0, "أ"), (60.0, "ب"), (120.0, "ج")]


def test_nonfinite_duration_is_unknown_not_a_crash():
    for duration in (math.nan, math.inf, -math.inf, 0.0, -5.0):
        chapters = build_chapters(
            _plan([(0, "أ"), (60, "ب"), (120, "ج")]), duration)
        assert [s for s, _ in chapters] == [0.0, 60.0, 120.0], duration


def test_duplicate_and_unordered_timestamps():
    chapters = build_chapters(
        _plan([(120, "ج"), (0, "أ"), (0, "مكرر"), (60, "ب")]), 300.0)
    assert chapters == [(0.0, "أ"), (60.0, "ب"), (120.0, "ج")]


# ── التقريب ومدة الفيديو ─────────────────────────────────────────────
def test_rounding_cannot_shorten_last_chapter_below_minimum():
    # الطابع المطبوع 1:30 ومدة الفيديو 99.6 ⇒ الفصل الأخير 9.6 ثوانٍ
    # كما يراه يوتيوب، رغم أن الفرق الخام 10.0 بالضبط.
    chapters = build_chapters(
        _plan([(0, "أ"), (30, "ب"), (60, "ج"), (89.6, "أخير")]), 99.6)
    assert [t for _, t in chapters] == ["أ", "ب", "ج"]


def test_chapters_beyond_duration_all_folded_not_just_last():
    chapters = build_chapters(
        _plan([(0, "أ"), (30, "ب"), (50, "ج"), (120, "خارج"), (150, "أبعد")]),
        100.0)
    assert [t for _, t in chapters] == ["أ", "ب", "ج"]


def test_rounding_to_valid_stamp_keeps_chapter_and_never_duplicates():
    # 9.6 تُطبع 0:10 فهي فصل صالح كما يراه يوتيوب؛ و10.4/10.49
    # تُطبعان الطابع نفسه فلا يبقى منهما إلا واحد.
    chapters = build_chapters(
        _plan([(0, "أ"), (9.6, "ب"), (30, "ج"), (60, "د")]), 300.0)
    assert [s for s, _ in chapters] == [0.0, 10.0, 30.0, 60.0]
    chapters = build_chapters(
        _plan([(0, "أ"), (10.4, "ب"), (10.49, "مكرر الطابع"), (60, "ج")]),
        300.0)
    assert [s for s, _ in chapters] == [0.0, 10.0, 60.0]


def test_stamp_format_under_and_over_an_hour():
    assert render_chapters([(0, "أ"), (61, "ب"), (3661, "ج")]) == \
        "0:00 أ\n1:01 ب\n1:01:01 ج"


# ── العناوين: تحكم/اتجاه/حساسية ──────────────────────────────────────
def test_control_and_bidi_characters_stripped_from_titles():
    dirty = "مقدمة\u202e مزوّرة\x07\x1b[31m\u2066سر\u2069\ufeff"
    chapters = build_chapters(
        _plan([(0, dirty), (60, "ب\n0:00 فصل مزوّر"), (120, "ج")]), 300.0)
    text = render_chapters(chapters)
    for ch in ("\u202e", "\x07", "\x1b", "\u2066", "\u2069", "\ufeff"):
        assert ch not in text
    assert len(text.splitlines()) == 3          # لا فصل مزوّر بسطر جديد


def test_title_of_only_control_characters_is_skipped():
    chapters = build_chapters(
        _plan([(0, "أ"), (60, "\u202e\x07"), (120, "ب"), (180, "ج")]), 300.0)
    assert [t for _, t in chapters] == ["أ", "ب", "ج"]


def test_zwnj_inside_word_is_preserved():
    title = "می\u200cخواهم"                    # ZWNJ جزء من الكلمة لا تحكم
    chapters = build_chapters(
        _plan([(0, title), (60, "ب"), (120, "ج")]), 300.0)
    assert chapters[0][1] == title


def test_sensitive_title_scrubbed_like_document(tmp_path):
    ctx = _ctx(tmp_path, [
        (0, "تواصل sara@example.com"), (60, "اتصل 05551234567"),
        (120, "خاتمة")])
    path = export(ctx)
    text = path.read_text(encoding="utf-8")
    assert "sara@example.com" not in text
    assert "05551234567" not in text
    assert len(text.splitlines()) == 3


# ── سطر التعليمات: الملف كله قابل للصق ───────────────────────────────
def test_file_is_pure_chapter_list_pasteable_whole(tmp_path):
    ctx = _ctx(tmp_path, [(0, "أ"), (60, "ب"), (120, "ج")])
    lines = export(ctx).read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("0:00 ")
    assert all(re.match(r"^\d+:\d{2}(:\d{2})? \S", ln) for ln in lines)


# ── بوابة الباقة المجانية ────────────────────────────────────────────
def test_free_plan_cannot_export_chapters_paid_can():
    assert not can_export(resolve("free"), "chapters")
    # عقد مجاني موقّع بصلاحيات أوسع لا يفتح الفصول أيضًا
    widened = resolve("free", {"entitlements": {"exports": ["pdf", "chapters"]}})
    assert not can_export(widened, "chapters")
    for tier in ("solo", "managed", "education"):
        assert can_export(resolve(tier), "chapters"), tier


def test_direct_export_call_respects_free_gate(tmp_path, monkeypatch):
    monkeypatch.setattr("licensing.app_gate.export_allowed",
                        lambda fmt: fmt != "chapters")
    ctx = _ctx(tmp_path, [(0, "أ"), (60, "ب"), (120, "ج")])
    assert export(ctx) is None
    assert not (tmp_path / "lesson.chapters.txt").exists()


def test_write_exports_free_gate_reports_upgrade_reason(tmp_path, monkeypatch):
    monkeypatch.setattr("licensing.app_gate.export_allowed",
                        lambda fmt: fmt != "chapters")
    ctx = _ctx(tmp_path, [(0, "أ"), (60, "ب"), (120, "ج")])
    unavailable = {}
    assert write_exports(ctx, ["chapters"], unavailable=unavailable) == []
    assert "الأساسية" in unavailable["chapters"]
    assert not (tmp_path / "lesson.chapters.txt").exists()
