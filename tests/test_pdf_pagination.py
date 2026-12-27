"""تقطيع صفحات PDF/Word: العنوان لا ينفصل عن محتواه، ولا بياض مفرط.

رُصد بصريًا على عيّنة 8 أقسام: كل خطوة كانت مربوطة بالتالية بسلسلة
keepNext، فدُفعت مجموعات الخطوات لصفحات تالية تاركة نصف صفحة أبيض
(18 صفحة بدل 15 بعد الإصلاح). وملخص القسم لم يكن مربوطًا بأول كتلة،
فيبقى العنوان وملخصه أسفل صفحة والخطوات في التالية.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from docx import Document
from PIL import Image

from config.schemas import (
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    VideoMetadata,
)
from config.settings import DocumentConfig
from document.word_generator import DocumentGenerator


def _build(tmp_path: Path) -> Document:
    Image.new("RGB", (1280, 720), (235, 242, 240)).save(tmp_path / "1.png")
    plan = DocumentPlan(
        title="دليل فحص التقطيع", subtitle="دليل إجرائي مصوّر",
        abstract="ملخص تنفيذي.", key_points=["نقطة أولى."],
        generated_by="ai:test",
        sections=[DocumentSection(
            title="القسم الأول", summary="ملخص القسم قبل الخطوات.",
            blocks=[
                DocumentBlock(kind="step", text="اضغط زر الحفظ."),
                DocumentBlock(kind="step", text="انتظر رسالة التأكيد."),
                DocumentBlock(kind="figure", image_id=1,
                              image_filename="1.png", timestamp=30.0,
                              caption="شاشة الإعدادات",
                              ocr_text="نص ظاهر على الشاشة"),
                DocumentBlock(kind="note", text="لا تغلق النافذة أثناء الحفظ."),
                DocumentBlock(kind="bullets", bullets=["تأكد من الحفظ."]),
            ])],
        total_figures_in=1, total_figures_out=1)
    metadata = VideoMetadata(
        filename="تسجيل.mp4", path=tmp_path / "v.mp4",
        duration_seconds=600.0, width=1920, height=1080, fps=30.0,
        codec="h264", has_audio=True)
    out = tmp_path / "doc.docx"
    DocumentGenerator(DocumentConfig(show_screen_text=True)).generate(
        plan, metadata, tmp_path, out)
    assert zipfile.is_zipfile(out)
    return Document(str(out))


def _find(document: Document, needle: str):
    for paragraph in document.paragraphs:
        if needle in paragraph.text:
            return paragraph
    raise AssertionError(f"فقرة غير موجودة: {needle}")


def test_heading_and_summary_stay_with_content(tmp_path):
    document = _build(tmp_path)
    heading_style = document.styles["Heading 1"].paragraph_format
    assert heading_style.keep_with_next is True
    assert heading_style.keep_together is True
    assert heading_style.widow_control is True
    summary = _find(document, "ملخص القسم قبل الخطوات")
    assert summary.paragraph_format.keep_with_next is True
    # مخرج حقيقي 2026-12-21: العنوان وملخصه أسفل صفحتي 2 و3
    # والخطوات في التالية رغم keepNext — LibreOffice لم يحترم
    # السلسلة. القسم الرئيسي يبدأ صفحة جديدة ضمانًا — عدا الأول:
    # Q24 (2026-12-26) فرضها بعد الغلاف/الملخص ترك صفحة شبه فارغة
    # في مقطع قصير، فالأول يتبع الملخص والأقسام التالية تبدأ صفحة.
    heading = _find(document, "القسم الأول")
    assert heading.paragraph_format.page_break_before is not True
    assert heading.paragraph_format.keep_with_next is True


def test_steps_do_not_chain_into_page_sized_block(tmp_path):
    """الخطوة تُربط بلقطتها التالية فقط، ولا سلسلة خطوات بحجم صفحة.

    التجهيزة: خطوة ثم خطوة ثم شكل (صورة+تسمية+توقيت+OCR) ثم ملاحظة.
    الخطوة الأولى تليها خطوة فلا ربط؛ الثانية تليها لقطتها فتُربط بها
    عبر حدّ الصفحة (تغيير اليوم 2 المقصود)؛ وسلسلة الشكل تنتهي عند
    OCR فلا يمتدّ الربط إلى الملاحظة وما بعدها.
    """
    document = _build(tmp_path)
    first = _find(document, "اضغط زر الحفظ").paragraph_format
    second = _find(document, "انتظر رسالة التأكيد").paragraph_format
    # أسطر كل خطوة معًا دائمًا
    assert first.keep_together is True
    assert second.keep_together is True
    # خطوة→خطوة: بلا ربط (سلسلة خطوات = بياض مفرط)
    assert not first.keep_with_next
    # خطوة→لقطتها: مربوطة بها فلا تنفصل عنها عند حدّ الصفحة
    assert second.keep_with_next is True
    # نهاية سلسلة الشكل: OCR لا يربط بما بعده
    ocr = _find(document, "نص ظاهر على الشاشة").paragraph_format
    assert not ocr.keep_with_next


def test_figure_caption_timestamp_and_ocr_stay_together(tmp_path):
    document = _build(tmp_path)
    caption = _find(document, "شاشة الإعدادات")
    assert caption.paragraph_format.keep_with_next is True
    stamp = _find(document, "التوقيت")
    assert stamp.paragraph_format.keep_with_next is True


def test_note_and_bullet_do_not_split(tmp_path):
    document = _build(tmp_path)
    assert _find(document, "لا تغلق النافذة").paragraph_format.keep_together
    assert _find(document, "تأكد من الحفظ").paragraph_format.keep_together


def test_core_properties_are_professional(tmp_path):
    document = _build(tmp_path)
    props = document.core_properties
    assert props.title == "دليل فحص التقطيع"
    assert props.author == "معين"
    assert props.language == "ar"


def test_toc_has_page_number_fields_links_and_no_update_on_open(tmp_path):
    """الفهرس: PAGEREF + علامات + روابط + بديل خط؛ D-245: لا updateFields."""
    import re

    Image.new("RGB", (1280, 720), (235, 242, 240)).save(tmp_path / "1.png")
    sections = [DocumentSection(
        title=f"القسم {n}", summary="ملخص.",
        blocks=[DocumentBlock(kind="step", text="خطوة.")])
        for n in (1, 2, 3)]
    plan = DocumentPlan(
        title="دليل الفهرس", subtitle="دليل إجرائي مصوّر",
        abstract="ملخص تنفيذي.", generated_by="ai:test",
        sections=sections)
    metadata = VideoMetadata(
        filename="تسجيل.mp4", path=tmp_path / "v.mp4",
        duration_seconds=600.0, width=1920, height=1080, fps=30.0,
        codec="h264", has_audio=True)
    out = tmp_path / "toc.docx"
    DocumentGenerator().generate(plan, metadata, tmp_path, out)
    with zipfile.ZipFile(out) as archive:
        body = archive.read("word/document.xml").decode()
        settings = archive.read("word/settings.xml").decode()
        fonts = archive.read("word/fontTable.xml").decode()
    # ملخص + 3 أقسام، كل مدخل برقم صفحة وعلامة ورابط داخلي
    assert body.count("PAGEREF _Maeen") == 4
    for name in ("_MaeenAbstract", "_MaeenToc1", "_MaeenToc3"):
        assert f'w:name="{name}"' in body
        assert f'w:anchor="{name}"' in body
    # D-245: updateFields أطلق حوار Word عند أول فتح عند العميل
    assert "w:updateFields" not in settings
    assert "w:dirty" not in body
    assert re.search(r'w:name="Arial">\s*<w:altName w:val="Liberation Sans"',
                     fonts)


def _figures_plan(tmp_path: Path, count: int) -> Path:
    """مستند بعدد أشكال معيّن — لفحص عتبات فهرس الأشكال."""
    Image.new("RGB", (640, 360), (235, 242, 240)).save(tmp_path / "1.png")
    blocks = [DocumentBlock(
        kind="figure", image_id=n, image_filename="1.png",
        timestamp=n * 60.0, caption=f"لقطة فحص {n}")
        for n in range(1, count + 1)]
    plan = DocumentPlan(
        title="دليل أشكال كثيرة", subtitle="دليل إجرائي مصوّر",
        generated_by="ai:test",
        sections=[DocumentSection(title="القسم", summary="ملخص.",
                                  blocks=blocks)],
        total_figures_in=count, total_figures_out=count)
    metadata = VideoMetadata(
        filename="تسجيل.mp4", path=tmp_path / "v.mp4",
        duration_seconds=3600.0, width=1920, height=1080, fps=30.0,
        codec="h264", has_audio=True)
    out = tmp_path / f"fig{count}.docx"
    DocumentGenerator().generate(plan, metadata, tmp_path, out)
    return out


def test_figure_index_survives_above_forty_figures(tmp_path):
    """45 شكلًا: الفهرس موجود كاملًا، لا يختفي بصمت فوق حدّ الأربعين."""
    out = _figures_plan(tmp_path, 45)
    with zipfile.ZipFile(out) as archive:
        body = archive.read("word/document.xml").decode()
    assert "فهرس الأشكال" in body
    assert body.count("PAGEREF _MaeenFig") == 45
    assert 'w:name="_MaeenFig45"' in body
    assert 'w:anchor="_MaeenFig45"' in body


def test_figure_index_thresholds(tmp_path):
    """دون العتبة الدنيا لا فهرس، وعندها يظهر — بلا حدّ أقصى يلغيه."""
    from document.word_generator import MAX_INDEX_FIGURES, MIN_INDEX_FIGURES

    below = _figures_plan(tmp_path, MIN_INDEX_FIGURES - 1)
    with zipfile.ZipFile(below) as archive:
        assert "PAGEREF _MaeenFig" not in archive.read(
            "word/document.xml").decode()
    above_cap = _figures_plan(tmp_path, MAX_INDEX_FIGURES + 1)
    with zipfile.ZipFile(above_cap) as archive:
        body = archive.read("word/document.xml").decode()
    assert body.count("PAGEREF _MaeenFig") == MAX_INDEX_FIGURES + 1


# ---------------------------------------------------------------------
# محوّل PDF: مدخل تالف أو ناتج فاسد لا يستبدل PDF صالحًا سابقًا
# ---------------------------------------------------------------------
def _valid_docx(path: Path) -> Path:
    document = Document()
    document.add_paragraph("محتوى تجريبي للتحويل.")
    document.save(str(path))
    return path


def test_corrupt_docx_does_not_replace_previous_pdf(tmp_path):
    """ملف نصّي باسم .docx: LibreOffice كان يصدّره PDF قمامة فوق الصالح."""
    from document.exporters import pdf_export

    corrupt = tmp_path / "corrupt.docx"
    corrupt.write_bytes(b"not a docx")
    previous = tmp_path / "corrupt.pdf"
    previous.write_bytes(b"%PDF-previous-good\n%%EOF")
    assert pdf_export.convert(corrupt, tmp_path) is None
    assert previous.read_bytes() == b"%PDF-previous-good\n%%EOF"
    assert not list(tmp_path.glob("*.part"))


def test_non_ooxml_zip_does_not_replace_previous_pdf(tmp_path):
    """ZIP سليم لكنه ليس مستند Word — يُرفض قبل أي تحويل."""
    from document.exporters import pdf_export

    fake = tmp_path / "fake.docx"
    with zipfile.ZipFile(fake, "w") as archive:
        archive.writestr("hello.txt", "مرحبًا")
    previous = tmp_path / "fake.pdf"
    previous.write_bytes(b"%PDF-previous-good\n%%EOF")
    assert pdf_export.convert(fake, tmp_path) is None
    assert previous.read_bytes() == b"%PDF-previous-good\n%%EOF"
    assert not list(tmp_path.glob("*.part"))


def _fake_soffice(tmp_path: Path, payload: bytes) -> Path:
    """محوّل وهمي يكتب ``payload`` في مجلد الإخراج كما يفعل soffice."""
    import sys

    script = tmp_path / "fake_soffice.py"
    script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "out = Path(sys.argv[sys.argv.index('--outdir') + 1])\n"
        f"(out / 'doc.pdf').write_bytes({payload!r})\n",
        encoding="utf-8")
    wrapper = tmp_path / "fake_soffice"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
                       encoding="utf-8")
    wrapper.chmod(0o755)
    return wrapper


def test_garbage_converter_output_does_not_replace_previous_pdf(tmp_path):
    """ناتج بلا ترويسة/خاتمة PDF لا يطمس السابق مهما قال رمز الخروج."""
    import sys

    import pytest

    if sys.platform.startswith("win"):
        pytest.skip("المحوّل الوهمي هنا سكربت shell — POSIX")
    from document.exporters import pdf_export

    source = _valid_docx(tmp_path / "doc.docx")
    previous = tmp_path / "doc.pdf"
    previous.write_bytes(b"%PDF-previous-good\n%%EOF")
    for payload in (b"garbage, not a pdf", b"%PDF-1.7 truncated"):
        fake = _fake_soffice(tmp_path, payload)
        assert pdf_export.convert(source, tmp_path, soffice=fake) is None
        assert previous.read_bytes() == b"%PDF-previous-good\n%%EOF"
        assert not list(tmp_path.glob("*.part"))


def test_valid_converter_output_replaces_previous_pdf(tmp_path):
    """الناتج السليم وحده يستبدل السابق — التحقق لا يعطّل التحويل."""
    import sys

    import pytest

    if sys.platform.startswith("win"):
        pytest.skip("المحوّل الوهمي هنا سكربت shell — POSIX")
    from document.exporters import pdf_export

    source = _valid_docx(tmp_path / "doc.docx")
    previous = tmp_path / "doc.pdf"
    previous.write_bytes(b"%PDF-previous-good\n%%EOF")
    fake = _fake_soffice(tmp_path, b"%PDF-1.7\nnew body\n%%EOF")
    produced = pdf_export.convert(source, tmp_path, soffice=fake)
    assert produced == previous
    assert previous.read_bytes() == b"%PDF-1.7\nnew body\n%%EOF"
    assert not list(tmp_path.glob("*.part"))


# ---------------------------------------------------------------------
# B4/C1 ‏v1.30.32: غلاف نصف فارغ، صفحة ملخّص شبه بيضاء، تعليق
# «لقطة عند»، صفر تفريغ/خطوات بلا إعلان، ونص إنجليزي مقلوب الترقيم
# ---------------------------------------------------------------------
def _short_plan(tmp_path: Path, blocks, *, title="دليل قصير"):
    Image.new("RGB", (1280, 720), (235, 242, 240)).save(tmp_path / "1.png")
    Image.new("RGB", (1280, 720), (220, 230, 240)).save(tmp_path / "2.png")
    figures = sum(1 for b in blocks if b.kind == "figure")
    plan = DocumentPlan(
        title=title, subtitle="دليل إجرائي مصوّر",
        abstract=("أُعدّ هذا المستند محليًا من التفريغ واللقطات دون إعادة "
                  "صياغة بالذكاء الاصطناعي؛ الخطوات كما قيلت في التسجيل."),
        generated_by="timeline",
        sections=[DocumentSection(
            title="القسم الأول — من 00:00:14", start_timestamp=14.0,
            blocks=blocks)],
        total_figures_in=figures, total_figures_out=figures)
    metadata = VideoMetadata(
        filename="demo.mp4", path=tmp_path / "v.mp4",
        duration_seconds=45.0, width=1280, height=720, fps=30.0,
        codec="h264", has_audio=True)
    out = tmp_path / "short.docx"
    DocumentGenerator().generate(plan, metadata, tmp_path, out)
    return Document(str(out))


def _all_text(document: Document) -> str:
    return "\n".join(p.text for p in document.paragraphs)


def test_zero_transcript_declares_absence_and_drops_generic_captions(
        tmp_path):
    """C1: لقطات فقط — إعلان صريح، لا «لقطة عند» ولا ادعاء خطوات."""
    document = _short_plan(tmp_path, [
        DocumentBlock(kind="figure", image_id=1, image_filename="1.png",
                      timestamp=14.0, caption="لقطة عند 00:00:14"),
        DocumentBlock(kind="figure", image_id=2, image_filename="2.png",
                      timestamp=29.0, caption="لقطة عند 00:00:29"),
    ])
    text = _all_text(document)
    assert "لم يُستخرج تفريغ صوتي" in text
    assert "لا خطوات مرقّمة" in text
    assert "الخطوات كما قيلت" not in text
    assert "لقطة عند" not in text
    # الغلاف يعدّ المحتوى الحقيقي ويعلن غياب التفريغ
    assert "لقطتان بلا تفريغ صوتي" in text
    # القسم الأول لا يكسر صفحة بعد الغلاف/الملخّص
    heading = _find(document, "القسم الأول")
    assert not heading.paragraph_format.page_break_before


def test_english_transcript_is_ltr_and_generic_caption_dropped(
        tmp_path):
    """B4: فقرة إنجليزية LTR، ولا تعليق «لقطة عند» مكرر مع التوقيت."""
    document = _short_plan(tmp_path, [
        DocumentBlock(
            kind="paragraph",
            text="In this demonstration the ligand binds on screen.",
            timestamp=11.0),
        DocumentBlock(kind="figure", image_id=1, image_filename="1.png",
                      timestamp=11.0, caption="لقطة عند 00:00:11"),
    ])
    paragraph = _find(document, "ligand")
    p_pr = paragraph._p.find(
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pPr")
    bidi = p_pr.find(
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}bidi")
    assert bidi is not None and bidi.get(
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val"
    ) == "0"
    text = _all_text(document)
    assert "لقطة عند" not in text
    # الشرح الإنجليزي لا يُشتق تعليقًا مكررًا معكوس الترتيب
    assert text.count("ligand binds") == 1
    assert "00:00:11" in text
    # نص بلا خطوات لا يُقدَّم خطواتٍ
    assert "ولا خطوات إجرائية مرقّمة فيه" in text
    # والتعليق العام يُحذف دون تكرار نص الخطوة تعليقًا (كل جملة مرة)
    document = _short_plan(tmp_path, [
        DocumentBlock(kind="step", text="افتح قائمة الإعدادات من الشريط العلوي.",
                      timestamp=11.0),
        DocumentBlock(kind="figure", image_id=1, image_filename="1.png",
                      timestamp=11.0, caption="لقطة عند 00:00:11"),
    ])
    text = _all_text(document)
    assert "لقطة عند" not in text
    assert text.count("افتح قائمة الإعدادات") == 1
    assert "1.  افتح" in text          # الخطوة مرقّمة فعلًا


def test_second_section_still_starts_new_page(tmp_path):
    """كسر الصفحة للفصول اللاحقة باقٍ؛ الأول وحده بلا كسر مزدوج."""
    document = _build(tmp_path)
    assert not _find(document, "القسم الأول").paragraph_format \
        .page_break_before
    Image.new("RGB", (640, 360), (235, 242, 240)).save(tmp_path / "1.png")
    plan = DocumentPlan(
        title="دليل قسمين", subtitle="دليل إجرائي مصوّر",
        abstract="ملخّص.", generated_by="ai:test",
        sections=[
            DocumentSection(title="القسم الأول", blocks=[
                # قسم أول يملأ الصفحة تقديريًا: كسر الثاني مشروط
                # بالامتلاء (D-306) لا لمجرد بدء قسم.
                DocumentBlock(kind="step", text="خطوة أولى. " * 150)]),
            DocumentSection(title="القسم الثاني", blocks=[
                DocumentBlock(kind="step", text="خطوة ثانية.")]),
        ])
    metadata = VideoMetadata(
        filename="v.mp4", path=tmp_path / "v.mp4", duration_seconds=60.0,
        width=1280, height=720, fps=30.0, codec="h264", has_audio=True)
    out = tmp_path / "two.docx"
    DocumentGenerator().generate(plan, metadata, tmp_path, out)
    document = Document(str(out))
    heading = next(p for p in document.paragraphs
                   if p.style.name == "Heading 1"
                   and "القسم الثاني" in p.text)
    assert heading.paragraph_format.page_break_before is True
    # غلاف بقسمين حقيقيين يعرضهما «في هذا الدليل»
    assert "في هذا الدليل" in _all_text(document)


def test_textless_docx_is_not_converted_to_pdf(tmp_path):
    """PDF بلا نص لا يُسلَّم ولا يطمس سابقًا صالحًا."""
    from document.exporters import pdf_export

    source = tmp_path / "empty.docx"
    document = Document()
    document.add_paragraph()
    document.save(str(source))
    previous = tmp_path / "empty.pdf"
    previous.write_bytes(b"%PDF-previous-good\n%%EOF")
    assert pdf_export.convert(source, tmp_path) is None
    assert previous.read_bytes() == b"%PDF-previous-good\n%%EOF"
