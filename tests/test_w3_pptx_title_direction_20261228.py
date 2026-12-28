"""W3 (جهاز الشغل DESKTOP-5JKGEUB، v1.30.35، 2026-12-28): عنوان الغلاف
اللاتيني «maeen work w1» ظهر في PowerPoint مقلوبًا «1maeen work w»،
وتذييل الشريحة الثانية نفسه.

السبب: كل فقرات PPTX تُفرض ``rtl="1"`` مهما كانت لغة النص، فالعنوان
اللاتيني المنتهي برقم ملتصق بحرف يُعاد ترتيبه بصريًا في PowerPoint.
العقد المطلوب: اتجاه الفقرة يتبع أول حرف قوي في النص (dir=auto)،
والنص يُخزَّن كاملًا بلا قصّ، والعنوان الطويل يُصغَّر خطه حتى يسع
صندوقه بدل أن يفيض/يُقصّ، والتذييل الطويل يسع سطرًا واحدًا.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PIL import Image

from config.schemas import (
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    VideoMetadata,
)
from config.settings import DocumentConfig
from document.exporters import ExportContext

pytest.importorskip("pptx", reason="python-pptx اختيارية")


def _deck(tmp_path: Path, title: str):
    from pptx import Presentation

    from document.exporters.pptx_export import export

    images = tmp_path / "keyframes"
    images.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (640, 360), (40, 60, 120)).save(images / "f1.jpg")
    plan = DocumentPlan(
        title=title, subtitle="", abstract="ملخص تجريبي نظيف.",
        key_points=["نقطة أولى"],
        sections=[DocumentSection(
            title="القسم الأول", start_timestamp=0.0, summary="ملخص القسم.",
            blocks=[
                DocumentBlock(kind="paragraph", segment_ids=[1],
                              text="نص عربي تجريبي نظيف بلا أسماء."),
                DocumentBlock(kind="figure", image_id=1,
                              image_filename="f1.jpg", timestamp=51.0,
                              caption="شكل 1"),
            ])])
    ctx = ExportContext(
        plan=plan,
        metadata=VideoMetadata(
            filename="sample.mp4", path=tmp_path / "sample.mp4",
            duration_seconds=56.0, width=1920, height=1080, fps=30.0,
            codec="h264", has_audio=True, has_video=True),
        images_dir=images, base_path=tmp_path / "sample.docx",
        document_config=DocumentConfig())
    path = export(ctx)
    assert path is not None and path.stat().st_size > 0
    return Presentation(str(path))


def _paragraph(shape):
    return shape.text_frame.paragraphs[0]


def _rtl(shape):
    return _paragraph(shape)._p.get_or_add_pPr().get("rtl")


def _footer_shape(deck, title_fragment: str):
    # التذييل على شريحة الملخص (الثانية): الشكل الحامل لعنوان العرض
    for shape in deck.slides[1].shapes:
        if shape.has_text_frame and title_fragment in shape.text:
            return shape
    raise AssertionError("لا شكل تذييل يحمل عنوان العرض")


def _est_lines(text: str, width_in: float, size_pt: float) -> int:
    """تقدير محافظ لالتفاف الكلمات: لاتيني عريض ≈0.0076 بوصة/حرف/نقطة."""
    import math
    import unicodedata

    def char_w(ch: str) -> float:
        if ch == " ":
            return size_pt * 0.0038
        if unicodedata.bidirectional(ch) in ("R", "AL", "AN"):
            return size_pt * 0.0066
        return size_pt * 0.0076

    lines, current = 1, 0.0
    for word in text.split():
        word_w = sum(char_w(c) for c in word)
        add = word_w if current == 0 else current + char_w(" ") + word_w
        if add > width_in and current > 0:
            lines += 1
            current = word_w
        else:
            current = add
        while current > width_in:  # كلمة أطول من السطر تنكسر
            lines += 1
            current -= width_in
    return max(1, lines)


def test_w3_latin_cover_title_is_ltr_and_intact(tmp_path):
    deck = _deck(tmp_path, "maeen work w1")
    title_shape = deck.slides[0].shapes.title
    assert title_shape.text == "maeen work w1"
    assert _rtl(title_shape) in (None, "0"), (
        "عنوان لاتيني داخل فقرة rtl=1 يقلبه PowerPoint إلى "
        "«1maeen work w» كما حدث على جهاز الشغل W3")


def test_w3_latin_footer_is_ltr_and_intact(tmp_path):
    deck = _deck(tmp_path, "maeen work w1")
    footer = _footer_shape(deck, "maeen work w1")
    assert footer.text == "maeen work w1"
    assert _rtl(footer) in (None, "0")


def test_w3_arabic_cover_title_stays_rtl(tmp_path):
    deck = _deck(tmp_path, "مقدّمة في الشبكات 2026")
    title_shape = deck.slides[0].shapes.title
    assert "مقدّمة في الشبكات" in title_shape.text
    assert _rtl(title_shape) == "1"


def test_w3_mixed_titles_follow_first_strong_character(tmp_path):
    arabic_first = _deck(tmp_path / "a", "شرح نظام PowerSchool SIS الإصدار 2")
    assert _rtl(arabic_first.slides[0].shapes.title) == "1"
    latin_first = _deck(tmp_path / "b", "PowerSchool SIS شرح التسجيل 2026")
    assert _rtl(latin_first.slides[0].shapes.title) in (None, "0")


def test_w3_long_latin_title_fits_cover_box_without_clipping(tmp_path):
    long_title = ("Advanced Network Administration and Security "
                  "Fundamentals Course Part 12")
    deck = _deck(tmp_path, long_title)
    shape = deck.slides[0].shapes.title
    assert shape.text == long_title  # لا قصّ صامت
    size = _paragraph(shape).runs[0].font.size.pt
    width_in = shape.width / 914400
    height_in = shape.height / 914400
    lines = _est_lines(shape.text, width_in, size)
    assert lines * size * 1.05 / 72 <= height_in + 0.01, (
        f"عنوان {lines} أسطر بخط {size} يفيض صندوقًا ارتفاعه {height_in}")


def test_w3_long_footer_title_fits_one_line(tmp_path):
    long_title = ("Advanced Network Administration and Security "
                  "Fundamentals Course Part 12")
    deck = _deck(tmp_path, long_title)
    footer = _footer_shape(deck, "Advanced Network")
    size = _paragraph(footer).runs[0].font.size.pt
    width_in = footer.width / 914400
    assert _est_lines(footer.text, width_in, size) == 1, (
        "تذييل طويل يلتفّ لسطرين في صندوق 0.3 بوصة فيُقصّ")
