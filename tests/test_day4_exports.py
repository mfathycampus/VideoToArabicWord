"""اليوم الرابع: PowerPoint عرض مختصر، وHTML آمن، وبوابات لا تصمت."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PIL import Image

from config.schemas import (DocumentBlock, DocumentPlan, DocumentSection,
                            VideoMetadata)
from config.settings import DocumentConfig
from document.exporters import ExportContext, unavailable_reason, write_exports
from document.exporters.pptx_export import section_bullets


def _section(steps=10, figures=0):
    blocks = [DocumentBlock(kind="step", text=f"اضغط زر الإعدادات رقم {i} "
                            "ثم انتظر ظهور شاشة التأكيد كاملة قبل المتابعة "
                            "إلى الخطوة التالية في الإجراء الطويل")
              for i in range(1, steps + 1)]
    blocks += [DocumentBlock(kind="figure", image_id=i,
                             image_filename=f"f{i}.jpg", timestamp=float(i),
                             caption=f"لقطة {i}")
               for i in range(1, figures + 1)]
    blocks.append(DocumentBlock(kind="quote", text="اقتباس مهم للمتحدث"))
    return DocumentSection(title="إعداد الحساب", summary="ملخص القسم",
                           blocks=blocks)


def test_many_steps_grouped_into_at_most_five_short_phases():
    bullets = section_bullets(_section(10))
    assert len(bullets) <= 5
    assert all(len(b) <= 85 for b in bullets)
    # مراحل مكررة بنفس الفعل تُدمج بنطاقها الكامل لا تُحذف خطواتها
    assert bullets[0].startswith("الخطوات 1–10:")


def test_unknown_format_reported_not_silent(tmp_path):
    ctx = ExportContext(plan=DocumentPlan(title="x", sections=[_section(1)]),
                        metadata=VideoMetadata(
                            filename="a.mp4", path=tmp_path / "a.mp4",
                            duration_seconds=60.0, width=1, height=1, fps=1.0,
                            codec="h264", has_audio=True, has_video=True),
                        images_dir=tmp_path, base_path=tmp_path / "a.docx",
                        document_config=DocumentConfig())
    failures, reasons = [], {}
    assert write_exports(ctx, ["unknown"], failures=failures,
                         failure_reasons=reasons) == []
    assert failures == ["unknown"] and reasons["unknown"]
    assert unavailable_reason("unknown")


def test_pptx_deck_is_condensed_with_notes(tmp_path):
    pptx = pytest.importorskip("pptx")
    images = tmp_path / "keyframes"; images.mkdir()
    for i in range(1, 7):
        Image.new("RGB", (640, 360), (i * 30, 60, 120)).save(images / f"f{i}.jpg")
    plan = DocumentPlan(title="دليل", abstract="ملخص قصير",
                        key_points=["نقطة أولى", "نقطة ثانية"],
                        sections=[_section(10, figures=6)])
    ctx = ExportContext(plan=plan, metadata=VideoMetadata(
        filename="a.mp4", path=tmp_path / "a.mp4", duration_seconds=60.0,
        width=1, height=1, fps=1.0, codec="h264", has_audio=True,
        has_video=True), images_dir=images, base_path=tmp_path / "a.docx",
        document_config=DocumentConfig())
    from document.exporters.pptx_export import export
    path = export(ctx)
    deck = pptx.Presentation(str(path))
    # غلاف + ملخص + قسم + صورتان كحد أقصى - صورة الغلاف + ختام
    assert len(deck.slides.__iter__.__self__._sldIdLst) <= 6
    notes = "\n".join(s.notes_slide.notes_text_frame.text
                      for s in deck.slides if s.has_notes_slide)
    assert "اقتباس مهم للمتحدث" in notes
    assert "10. اضغط" in notes
    assert deck.core_properties.author == "معين"
    assert deck.core_properties.created.year >= 2026


def test_html_print_and_search_preservation_markers(tmp_path):
    from document.exporters.html_export import export
    plan = DocumentPlan(title="دليل", abstract="ملخص فيه مصطلح فريد زبرجد",
                        sections=[DocumentSection(title="قسم", blocks=[
                            DocumentBlock(kind="step", text="خطوة",
                                          source="inferred"),
                            DocumentBlock(kind="figure",
                                          image_filename="missing.jpg",
                                          caption="تسمية باقية",
                                          timestamp=-5.0)])])
    ctx = ExportContext(plan=plan, metadata=VideoMetadata(
        filename="a.mp4", path=tmp_path / "a.mp4", duration_seconds=60.0,
        width=1, height=1, fps=1.0, codec="h264", has_audio=True,
        has_video=True), images_dir=tmp_path, base_path=tmp_path / "a.docx",
        document_config=DocumentConfig())
    html = export(ctx).read_text(encoding="utf-8")
    assert "--ink:#000" in html and "_origHtml" in html
    assert "missing.jpg" not in html and 'data-t="-5' not in html


def test_phase_bullet_shows_action_sequence_not_first_step_only():
    from document.exporters.pptx_export import section_bullets as sb
    texts = ["افتح قائمة الإعدادات ثم انتظر ظهور الشاشة كاملة قبل المتابعة",
             "اختر الحساب المطلوب ثم أكّد الاختيار من النافذة المنبثقة",
             "احفظ التغييرات ثم أغلق النافذة وتأكد من ظهور رسالة النجاح",
             "راجع البيانات المدخلة ثم صحّح أي حقل ناقص قبل الإرسال",
             "أرسل الطلب ثم انتظر رسالة التأكيد على البريد الإلكتروني",
             "فعّل الرابط المرسل ثم سجّل الدخول بكلمة المرور الجديدة"]
    section = DocumentSection(title="إعداد", blocks=[
        DocumentBlock(kind="step", text=t) for t in texts])
    bullets = sb(section)
    assert bullets and all(len(b) <= 85 for b in bullets)
    joined = " ".join(bullets)
    # أفعال من أول المرحلة وآخرها حاضرة، لا أول خطوة وحدها
    assert "افتح" in joined and "←" in joined


def test_repeated_template_steps_collapse_with_numbers():
    bullets = section_bullets(_section(4))
    assert len(bullets) == 1
    assert "1" in bullets[0] and "4" in bullets[0]


def test_duplicate_section_titles_get_part_numbers():
    from document.exporters.pptx_export import display_titles, slide_summary
    sections = [_section(2), _section(2)]
    titles = display_titles(sections)
    assert titles[0] != titles[1] and "الجزء 1 من 2" in titles[0]
    # ملخص يكرر العنوان لا يظهر على الشريحة
    dup = DocumentSection(title="إعداد الحساب", summary="إعداد الحساب",
                          blocks=[])
    assert slide_summary(dup, "إعداد الحساب", []) == ""


def test_condense_off_keeps_every_step_for_reading_pages():
    bullets = section_bullets(_section(4), max_chars=600, max_items=20,
                              condense=False)
    assert len(bullets) == 4
