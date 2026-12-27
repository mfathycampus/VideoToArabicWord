"""انحدار D-306..D-312: صيغ الحزمة على v1.30.30 (2026-12-26).

الأدلة الحية: قائمة ب (Word/HTML صفر لقطات بلا تفسير وفراغ صفحات،
SRT/VTT جمل مقطوعة عبر المقاطع) والجهاز ج (PDF صفحات نصف فارغة،
PowerPoint قسم بلا لقطة ونهاية بلا شعار و«Investigate»، إنفوجرافيك
لقطة مكررة وبلا شعار ظاهر، Markdown يسمّي النموذج الداخلي).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image

from config.schemas import (
    AudioSegment,
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    TranscriptionResult,
    VideoMetadata,
)
from config.settings import DocumentConfig
from document.exporters import ExportContext
from document.exporters.html_export import render_html
from document.exporters.infographic_export import build_poster
from document.subtitles import build_cues, render_srt, render_vtt
from document.transcript_export import render_markdown
from document.word_generator import DocumentGenerator


def _metadata(tmp_path, has_video=True):
    return VideoMetadata(
        filename="درس.mp4", path=tmp_path / "درس.mp4",
        duration_seconds=347.0, width=1280, height=720, fps=30.0,
        codec="h264", has_audio=True, has_video=has_video)


def _short_sections(count=5, figures=0, tmp_path=None):
    sections = []
    for i in range(1, count + 1):
        blocks = [DocumentBlock(
            kind="paragraph",
            text=f"شرح قصير للقسم {i} في سطرين تقريبًا لا أكثر من ذلك.")]
        if figures and i <= figures:
            name = f"shot{i}.png"
            Image.new("RGB", (640, 360), (20 * i, 90, 80)).save(
                tmp_path / name)
            blocks.append(DocumentBlock(
                kind="figure", image_id=i, image_filename=name,
                caption=f"لقطة القسم {i}", timestamp=float(i * 10)))
        sections.append(DocumentSection(
            title=f"القسم {i}", summary=f"خلاصة القسم {i}", blocks=blocks))
    return sections


# --------------------------------------------------------------- D-312
def test_markdown_never_names_internal_model():
    text = "افتح صفحة الإعدادات ثم احفظ التغييرات."
    transcript = TranscriptionResult(
        language="ar", full_text_raw=text, full_text_clean=text,
        engine={"name": "faster-whisper", "model": "large-v3-turbo"},
        segments=[AudioSegment(id=1, start=0.0, end=5.0,
                               text_raw=text, text_clean=text)])
    markdown = render_markdown(transcript, "درس")
    assert "faster-whisper" not in markdown
    assert "large-v3" not in markdown
    assert "تفريغ آلي · أُعدّ بواسطة معين" in markdown
    assert text in markdown


# --------------------------------------------------------------- D-307
def test_cues_join_sentence_fragments_across_segments():
    fragments = [
        (0.0, 4.0, "أولًا صندوق الطوارئ يحميك"),
        (4.0, 8.0, "عند حدوث ظرف مفاجئ،"),
        (8.0, 12.0, "لذلك ادخر من ثلاثة إلى ستة أشهر."),
        (12.0, 16.0, "ثانيًا قاعدة خمسين ثلاثين عشرين"),
        (16.0, 20.0, "تقسم الدخل بين الاحتياجات والرغبات والادخار."),
    ]
    transcript = TranscriptionResult(
        language="ar", full_text_raw="", full_text_clean="",
        segments=[AudioSegment(id=i, start=start, end=end,
                               text_raw=text, text_clean=text)
                  for i, (start, end, text) in enumerate(fragments, 1)])
    cues = build_cues(transcript)
    # لا بطاقة تنتهي وسط جملة: كل بطاقة تنتهي بنهاية جملة فعلية.
    assert all(cue[2].rstrip().endswith(".") for cue in cues), cues
    joined = " ".join(cue[2] for cue in cues)
    assert "عند حدوث ظرف مفاجئ، لذلك ادخر" in joined
    # SRT وVTT متطابقان نصًّا وتوقيتًا بعد الدمج.
    for rendered in (render_srt(transcript), render_vtt(transcript)):
        assert "عند حدوث ظرف مفاجئ،" in rendered.replace("\n", " ")


def test_fragment_merge_respects_speaker_change():
    transcript = TranscriptionResult(
        language="ar", full_text_raw="", full_text_clean="",
        segments=[
            AudioSegment(id=1, start=0.0, end=4.0, speaker="متحدث 1",
                         text_raw="سؤالي عن صندوق الطوارئ،",
                         text_clean="سؤالي عن صندوق الطوارئ،"),
            AudioSegment(id=2, start=4.0, end=8.0, speaker="متحدث 2",
                         text_raw="يغطي ستة أشهر.",
                         text_clean="يغطي ستة أشهر."),
        ])
    cues = build_cues(transcript)
    assert len(cues) == 2
    assert "متحدث 1:" in cues[0][2] and "متحدث 2:" in cues[1][2]


# ----------------------------------------------------- D-306 Word/HTML
def test_word_explains_zero_figures_and_avoids_blank_pages(tmp_path):
    plan = DocumentPlan(
        title="درس بلا لقطات", abstract="ملخص قصير.",
        sections=_short_sections(5), total_figures_in=0,
        total_figures_out=0)
    out = tmp_path / "doc.docx"
    DocumentGenerator(DocumentConfig()).generate(
        plan, _metadata(tmp_path), tmp_path, out)
    from docx import Document

    document = Document(str(out))
    text = "\n".join(p.text for p in document.paragraphs)
    assert "لا لقطات شاشة في هذا المستند" in text
    assert "حُجبت حمايةً للخصوصية" in text
    # أقسام قصيرة لا يفرض أيٌّ منها كسر صفحة: لا صفحات نصف فارغة.
    headings = [p for p in document.paragraphs
                if p.style.name == "Heading 1" and "القسم" in p.text]
    assert len(headings) == 5
    assert all(not p.paragraph_format.page_break_before for p in headings)


def test_word_still_breaks_before_section_after_full_page(tmp_path):
    long_text = "شرح مفصل يملأ الصفحة. " * 90
    plan = DocumentPlan(
        title="درس طويل",
        sections=[
            DocumentSection(title="القسم الأول", blocks=[
                DocumentBlock(kind="paragraph", text=long_text)]),
            DocumentSection(title="القسم الثاني", blocks=[
                DocumentBlock(kind="paragraph", text="خاتمة قصيرة.")]),
        ])
    out = tmp_path / "doc.docx"
    DocumentGenerator(DocumentConfig()).generate(
        plan, _metadata(tmp_path), tmp_path, out)
    from docx import Document

    document = Document(str(out))
    second = next(p for p in document.paragraphs
                  if p.text.strip() == "القسم الثاني")
    assert second.paragraph_format.page_break_before is True


def test_html_explains_zero_figures_and_print_flows(tmp_path):
    plan = DocumentPlan(title="درس", sections=_short_sections(2))
    ctx = ExportContext(
        plan=plan, metadata=_metadata(tmp_path), images_dir=tmp_path,
        base_path=tmp_path / "doc.docx",
        document_config=DocumentConfig())
    html = render_html(ctx)
    assert "لا لقطات شاشة في هذا المستند" in html
    assert "section.chapter{break-before:page}" not in html


def test_no_notice_for_audio_only_or_with_figures(tmp_path):
    from document.figure_notice import no_figures_notice

    audio_plan = DocumentPlan(title="صوت", sections=_short_sections(2))
    assert no_figures_notice(audio_plan, has_video=False) == ""
    with_figures = DocumentPlan(
        title="درس",
        sections=_short_sections(2, figures=1, tmp_path=tmp_path))
    assert no_figures_notice(with_figures, has_video=True) == ""


# ---------------------------------------------------------- D-310 PPTX
def test_pptx_section_slides_have_picture_closing_logo_and_alt(tmp_path):
    from pptx import Presentation

    from document.exporters.pptx_export import export as export_pptx

    # لقطتان فقط لخمسة أقسام كما في دليل الجهاز ج.
    plan = DocumentPlan(
        title="درس الشرائح", abstract="ملخص.",
        sections=_short_sections(5, figures=2, tmp_path=tmp_path))
    ctx = ExportContext(
        plan=plan, metadata=_metadata(tmp_path), images_dir=tmp_path,
        base_path=tmp_path / "doc.docx",
        document_config=DocumentConfig())
    path = export_pptx(ctx)
    assert path is not None and Path(path).is_file()
    presentation = Presentation(str(path))
    slides = list(presentation.slides)
    section_slides = [
        slide for slide in slides
        if slide.shapes.title is not None
        and "القسم" in (slide.shapes.title.text or "")]
    assert len(section_slides) == 5
    for slide in section_slides:
        pictures = [s for s in slide.shapes if s.shape_type == 13]
        assert pictures, slide.shapes.title.text
    # كل صورة في العرض كله بنص بديل غير فارغ.
    for slide in slides:
        for shape in slide.shapes:
            if shape.shape_type == 13:
                descr = shape._element._nvXxPr.cNvPr.get("descr")
                assert descr and descr.strip(), shape.name
    # شريحة النهاية تحمل الشعار بنصه البديل.
    closing = slides[-1]
    assert "نهاية العرض" in closing.shapes.title.text
    closing_alts = [
        s._element._nvXxPr.cNvPr.get("descr")
        for s in closing.shapes if s.shape_type == 13]
    assert "شعار معين" in closing_alts


# ----------------------------------------------------- D-311 إنفوجرافيك
def test_infographic_never_repeats_a_screenshot(tmp_path):
    # قسمان بلقطات فائضة وثلاثة بلا لقطة: كل بطاقة لقطة فريدة.
    sections = _short_sections(5, figures=2, tmp_path=tmp_path)
    for i in (3, 4, 5):
        name = f"extra{i}.png"
        Image.new("RGB", (640, 360), (200, 40 * i, 60)).save(tmp_path / name)
        sections[0].blocks.append(DocumentBlock(
            kind="figure", image_id=10 + i, image_filename=name,
            caption=f"لقطة إضافية {i}"))
    poster = build_poster(
        DocumentPlan(title="ملصق", sections=sections), tmp_path)
    pictures = [step.picture for step in poster.steps]
    assert all(pictures)
    digests = [hashlib.sha256(p).hexdigest() for p in pictures]
    assert len(set(digests)) == len(digests)


def test_infographic_text_card_instead_of_repeat_when_pool_exhausted(
        tmp_path):
    sections = _short_sections(5, figures=2, tmp_path=tmp_path)
    poster = build_poster(
        DocumentPlan(title="ملصق", sections=sections), tmp_path)
    pictures = [step.picture for step in poster.steps if step.picture]
    digests = [hashlib.sha256(p).hexdigest() for p in pictures]
    assert len(pictures) == 2
    assert len(set(digests)) == 2


def test_infographic_export_carries_visible_logo(tmp_path):
    from document.exporters.infographic_export import export as export_info

    plan = DocumentPlan(
        title="ملصق", sections=_short_sections(2, figures=1,
                                              tmp_path=tmp_path))
    ctx = ExportContext(
        plan=plan, metadata=_metadata(tmp_path), images_dir=tmp_path,
        base_path=tmp_path / "doc.docx")  # بلا إعداد مستند أصلًا
    path = export_info(ctx)
    assert path is not None
    html = (tmp_path / "doc.infographic.html").read_text(encoding="utf-8")
    assert 'class="logo"' in html
    assert "data:image/" in html
