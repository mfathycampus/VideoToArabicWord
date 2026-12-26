"""D-245: فتح أول DOCX عند العميل بلا حوار حقول Word.

الجهاز الثالث 2026-12-26 (وتأكد ~17:13 بعد إعادة التثبيت): حوار
«This document contains fields that may refer to other files» Yes/No.
المشغّل: w:updateFields=true + حقول w:dirty (SEQ/PAGEREF). الإصلاح:
رقم شكل ثابت بلا SEQ، لا updateFields، لا dirty؛ PAGEREF باقٍ للفهرس.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from PIL import Image

from config.schemas import (
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    VideoMetadata,
)
from document.word_generator import DocumentGenerator


def test_docx_opens_without_field_update_prompt_triggers(tmp_path: Path):
    for name in ("1.png", "2.png"):
        Image.new("RGB", (1280, 720), (235, 242, 240)).save(tmp_path / name)
    plan = DocumentPlan(
        title="دليل D-245", subtitle="دليل إجرائي مصوّر",
        abstract="ملخص تنفيذي.", generated_by="ai:test",
        sections=[DocumentSection(
            title="القسم الأول", summary="ملخص.",
            blocks=[
                DocumentBlock(kind="step", text="اضغط زر الحفظ."),
                DocumentBlock(kind="figure", image_id=1,
                              image_filename="1.png", timestamp=30.0,
                              caption="شاشة الإعدادات"),
                DocumentBlock(kind="figure", image_id=2,
                              image_filename="2.png", timestamp=60.0,
                              caption="شاشة ثانية"),
            ])],
        total_figures_in=2, total_figures_out=2)
    metadata = VideoMetadata(
        filename="تسجيل.mp4", path=tmp_path / "v.mp4",
        duration_seconds=600.0, width=1920, height=1080, fps=30.0,
        codec="h264", has_audio=True)
    out = tmp_path / "doc.docx"
    DocumentGenerator().generate(plan, metadata, tmp_path, out)
    with zipfile.ZipFile(out) as archive:
        body = archive.read("word/document.xml").decode()
        settings = archive.read("word/settings.xml").decode()
    assert "w:updateFields" not in settings
    assert "SEQ Figure" not in body
    assert "w:dirty" not in body
    # رقم الشكل ثابت وظاهر نصيًا (PAGEREF الفهرس مغطى في test_pdf_pagination)
    assert body.count("شكل ") == 2
