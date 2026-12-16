"""تصيير خطة المستند على القالب الاحترافي.

فصل المسؤوليات:
    ``document/planner``  → *ماذا* يحتوي المستند (أقسام وكتل)
    ``ai/rewriter``       → خطة أغنى، اختياريًا
    ``document/template`` → *كيف* يبدو (أنماط، غلاف، فهرس)
    هذه الوحدة           → تُلبس الأولى بالثاني

المولّد لا يعرف مصدر الخطة، فيمكن استبدال المُخطِّط وحده أو القالب وحده.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Optional

try:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt
except ImportError as _exc:  # pragma: no cover - مسار بيئة معطوبة
    raise ImportError(
        "تعذر تحميل python-docx.\n"
        f"السبب الأصلي: {_exc}\n\n"
        "إن ذكر الخطأ وحدة «exceptions» فالسبب حزمة «docx» القديمة "
        "المهجورة، وهي تحجب python-docx. الإصلاح:\n"
        "    python -m pip uninstall -y docx\n"
        "    python -m pip install --upgrade --force-reinstall python-docx\n\n"
        "للتشخيص الكامل: python tools/doctor.py"
    ) from _exc

from PIL import Image

from config.schemas import DocumentPlan, VideoMetadata
from config.settings import DocumentConfig
from core.exceptions import DocumentGenerationError
from document.alt_text import describe
from document.branding import resolve_logo
from document.planner import assert_lossless
from document.rtl_utils import (
    add_mixed_text,
    dominant_direction,
    set_paragraph_ltr,
    set_paragraph_rtl,
    style_arabic_run,
    style_ltr_run,
)
from document.template import (
    BODY,
    CAPTION,
    LEAD,
    Theme,
    add_cover_page,
    add_figure_index,
    add_header,
    add_page_number_footer,
    add_sequence_number,
    add_table_of_contents,
    build_styles,
    configure_page,
    insert_ppr_border,
    insert_ppr_shading,
)
from utils.logger import logger
from utils.timestamps import humanize_duration, seconds_to_display

#: دون هذا العدد من الأقسام لا يُكتب جدول محتويات: ثلاثة أقسام تُرى
#: كلّها في صفحة ونصف، والفهرس لها صفحةٌ ضائعة.
MIN_TOC_SECTIONS = 3
#: وكذلك فهرس الأشكال. كان ستّة: دليلٌ من سبع لقطات خرج بصفحة كاملة
#: لفهرس أشكال لا يُحدَّث إلا بـF9، والتعليق تحت كل صورة يؤدّي عمله.
#: الفهرس البصري يفيد المحاضرة الطويلة وحدها.
MIN_INDEX_FIGURES = 20
#: وفوق هذا العدد يصير الفهرس عبئًا: على تسجيلٍ حقيقي من 128 لقطة شغل
#: أربع صفحات قبل أول سطر من المحتوى. جدول المحتويات يكفي للتنقّل.
MAX_INDEX_FIGURES = 40
#: تذييل الإصدارات السابقة — يُعامل «تلقائيًّا» (``_footer_text``).
LEGACY_FOOTER = "تقرير تفريغ الفيديو"
#: ‏``generated_by`` لدليل «سجّلني» (``screenguide``): خطواتٌ مسجَّلة لا تفريغ.
RECORDED = "recording"


def _authored(plan: DocumentPlan) -> bool:
    """خطةٌ كتبها مؤلّفٌ يعرف نوع المستند (المؤلّف المرئي أو «سجّلني»)."""
    return plan.generated_by.startswith("ai:") or plan.generated_by == RECORDED


def _set_alt_text(picture, alt: str) -> None:
    """يكتب النصّ البديل في ``wp:docPr`` — موضعه الرسمي في OOXML.

    ‏python-docx لا تعرض خاصيّة له إطلاقًا، فالصور تخرج بـ``descr``
    فارغ. وWord يعرض حينها «لا يوجد نص بديل» في مدقّق إمكانية الوصول
    المدمج فيه، وهو أوّل ما يشغّله مسؤول الامتثال في أي مؤسسة.

    ``title`` يُكتب أيضًا: بعض قارئات الشاشة القديمة تقرؤه بدل
    ``descr``، وكتابته لا تكلّف شيئًا.
    """
    if not alt:
        return
    try:
        doc_pr = picture._inline.docPr
        doc_pr.set("descr", alt)
        doc_pr.set("title", alt[:120])
    except Exception:
        # النصّ البديل لا يستحقّ إسقاط مستند. بنية python-docx الداخلية
        # قد تتغيّر بين الإصدارات، والمستند بلا بديل أفضل من لا مستند.
        pass


class DocumentGenerator:
    def __init__(self, config: Optional[DocumentConfig] = None,
                 theme: Optional[Theme] = None) -> None:
        self.config = config or DocumentConfig()
        self.theme = theme or Theme(
            font=self.config.font_family,
            heading_font=self.config.font_family,
            body_pt=self.config.body_size_pt,
            logo_path=resolve_logo(self.config),
            logo_enabled=resolve_logo(self.config) is not None,
            logo_width_inches=self._logo_width())

    # ------------------------------------------------------------------
    def generate(self, plan: DocumentPlan, metadata: VideoMetadata,
                 images_dir: Path, output_path: Path) -> Path:
        assert_lossless(plan)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        document = Document()
        configure_page(document, self.theme)
        build_styles(document, self.theme)

        cover_kwargs = {}
        if plan.subtitle and _authored(plan):
            # نوع المستند («دليل إجرائي مصوّر») في شريط الغلاف بدل عبارة
            # عامّة، ولا يتكرّر سطرًا تحت العنوان.
            cover_kwargs["kicker"] = plan.subtitle
        add_cover_page(
            document, self.theme,
            title=plan.title,
            subtitle="" if cover_kwargs else plan.subtitle,
            facts=self._cover_facts(plan, metadata), **cover_kwargs)
        # الغلاف بلا رأس ولا تذييل: شعارٌ صغير ورقم «صفحة 1 من 8» فوق
        # الشعار الكبير والعنوان يجعلان الغلاف صفحةً عادية.
        document.sections[0].different_first_page_header_footer = True

        add_header(document, self.theme, plan.title)
        add_page_number_footer(document, self.theme, self._footer_text(plan))

        # فهرسٌ لا يملأ سطرين يأكل صفحة كاملة. رُصد على مخرج حقيقي:
        # سبع صفحات، **اثنتان منها** فهرسان بسطرٍ واحد لكلٍّ منهما —
        # لأن الفهرس يبدأ صفحة جديدة بطبعه. الفهرس دليلٌ على بنية، وما
        # دون العتبة لا بنية فيه أصلًا.
        if self.config.enable_toc and len(plan.sections) >= MIN_TOC_SECTIONS:
            add_table_of_contents(
                document, self.theme,
                entries=[s.title for s in plan.sections if s.level == 1])
        # عدد الأشكال **في المستند** لا الداخلة: المؤلّف المرئي يستبعد
        # نصفها أحيانًا، فكان فهرسٌ يُبنى لعشرين لقطة والمستند فيه إحدى عشرة.
        if (getattr(self.config, "enable_figure_index", False)
                and MIN_INDEX_FIGURES <= plan.total_figures_out <= MAX_INDEX_FIGURES):
            add_figure_index(document, self.theme, entries=[
                (b.caption or "").strip() or f"لقطة عند {seconds_to_display(b.timestamp or 0)}"
                for s in plan.sections for b in s.blocks if b.image_id is not None])

        self._add_abstract(document, plan)
        missing = self._add_body(document, plan, images_dir)

        if missing:
            raise DocumentGenerationError(
                f"{missing} صورة مُشار إليها غير موجودة على القرص.")

        # لا نكتب الملف النهائي مباشرة. نكتب نسخة مؤقتة في نفس المجلد،
        # ثم نتحقق من أنها ZIP صالح لـ OOXML ونستبدل الهدف ذريًا.
        # هذا يمنع بقاء DOCX ناقص بعد انقطاع الكهرباء/العملية.
        from document.rtl_utils import finalize_bidi_alignment
        finalize_bidi_alignment(document)
        # باقة «تجربة»: علامة مائية على كل مستند (ومنه PDF).
        from document.trial_mark import mark_docx_object
        mark_docx_object(document)

        fd, tmp_name = tempfile.mkstemp(
            dir=str(output_path.parent), suffix=".docx.tmp")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            document.save(str(tmp_path))
            import zipfile
            with zipfile.ZipFile(tmp_path) as archive:
                if archive.testzip() is not None:
                    raise DocumentGenerationError("ملف Word المؤقت تالف.")
                if "[Content_Types].xml" not in archive.namelist():
                    raise DocumentGenerationError("ملف Word المؤقت ليس حزمة OOXML صالحة.")
            os.replace(tmp_path, output_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        logger.info(f"تم إنشاء المستند: {output_path}")
        return output_path

    def _logo_width(self) -> float:
        """الشعار العريض (العلامة مع الاسم، أو شعار جهةٍ أفقي) يُعرض أعرض."""
        width = float(self.config.logo_width_inches or 2.1)
        path = resolve_logo(self.config)
        try:
            with Image.open(path) as image:
                ratio = image.width / max(1, image.height)
        except Exception:                             # noqa: BLE001
            return width
        return min(3.2, width * 1.35) if ratio >= 1.8 else width

    # ------------------------------------------------------------------
    def _footer_text(self, plan: DocumentPlan) -> str:
        """نصّ التذييل يسمّي المستند بنوعه.

        كان ثابتًا «تقرير تفريغ الفيديو» على كل صفحة — ومنها دليلٌ إجرائي
        مصوّر لا تفريغ فيه أصلًا. القيمة الافتراضية القديمة تُعامل «تلقائيًّا»
        (هي محفوظة في ملفّات إعداد المستخدمين كما هي)، فيصير التذييل نوعَ
        المستند الذي كتبه المؤلّف المرئي. ومن كتب نصًّا خاصًّا يبقى نصّه.
        """
        text = (self.config.footer_text or "").strip()
        if text in ("", LEGACY_FOOTER) and plan.subtitle and _authored(plan):
            if plan.generated_by == RECORDED:
                return plan.subtitle.split(" — ")[0]
            return plan.subtitle
        return text or LEGACY_FOOTER

    def _cover_facts(self, plan, metadata) -> list[tuple[str, str]]:
        """ما يحتاجه قارئ الدليل عن مصدره — لا ما يحتاجه مطوّر البرنامج.

        كان الغلاف جدولًا فيه الدقّة وعدد الأقسام وعدد اللقطات واسم
        النموذج (‏«ai:anthropic/claude-…»). هذه بيانات تشخيص مكانها
        ``plan.json`` و``quality.json``، لا غلافٌ يوزَّع على المعلّمين.
        """
        if plan.generated_by == RECORDED:
            # دليل «سجّلني»: لا ملف مصدر ولا مدة فيديو — ما يعني القارئ عدد
            # الإجراءات والخطوات وتاريخ التسجيل.
            from datetime import date

            steps = sum(1 for s in plan.sections for b in s.blocks if b.kind == "step")
            return [("المصدر", metadata.filename),
                    ("الإجراءات", str(len(plan.sections))),
                    ("الخطوات", str(steps)),
                    ("التاريخ", date.today().isoformat())]
        # اسم ملف عربي بامتداده يُعرض «mp4.متابعة…» في سطر RTL؛ الامتداد
        # لا يعني القارئ، فيُكتفى بالاسم.
        name = metadata.filename
        stem = Path(name).stem
        if dominant_direction(stem) == "rtl":
            name = stem
        facts = [("المصدر", name)]
        if metadata.duration_seconds:
            facts.append(("المدة", humanize_duration(metadata.duration_seconds,
                                                     precise=True)))
        return facts

    def _add_abstract(self, document, plan: DocumentPlan) -> None:
        if not (plan.abstract or plan.key_points):
            return
        heading = document.add_paragraph(style="Heading 1")
        set_paragraph_rtl(heading)
        style_arabic_run(heading.add_run("ملخّص تنفيذي"),
                         self.theme.heading_font, 17, bold=True,
                         color=self.theme.accent)

        if plan.abstract:
            paragraph = document.add_paragraph(style=LEAD)
            set_paragraph_rtl(paragraph)
            style_arabic_run(paragraph.add_run(plan.abstract),
                             self.theme.font, self.theme.body_pt + 1)

        if plan.key_points:
            for point in plan.key_points:
                bullet = document.add_paragraph(style="List Bullet")
                set_paragraph_rtl(bullet)
                style_arabic_run(bullet.add_run(point), self.theme.font,
                                 self.theme.body_pt)

    # ------------------------------------------------------------------
    def _add_body(self, document, plan: DocumentPlan, images_dir: Path) -> int:
        missing = 0
        figure_number = 0

        for section in plan.sections:
            heading = document.add_paragraph(
                style=f"Heading {min(3, max(1, section.level))}")
            size = 17 if section.level == 1 else 14
            color = (self.theme.accent if section.level == 1
                     else self.theme.accent_soft)
            if dominant_direction(section.title) == "rtl":
                set_paragraph_rtl(heading)
                add_mixed_text(heading, section.title, self.theme.heading_font,
                               size, bold=True, color=color)
            else:
                set_paragraph_ltr(heading, WD_ALIGN_PARAGRAPH.RIGHT)
                style_ltr_run(heading.add_run(section.title),
                              self.theme.heading_font, size, bold=True,
                              color=color)

            if section.summary:
                lead = document.add_paragraph(style=LEAD)
                set_paragraph_rtl(lead)
                style_arabic_run(lead.add_run(section.summary),
                                 self.theme.font, self.theme.body_pt + 1,
                                 color=self.theme.muted)

            step_number = 0
            for block in section.blocks:
                if block.kind == "step":
                    step_number += 1
                    self._add_step(document, block.text, step_number,
                                   inferred=block.source == "inferred")
                    continue
                if block.kind == "note":
                    self._add_note(document, block.text,
                                   inferred=block.source == "inferred")
                    continue
                if block.kind == "figure":
                    path = images_dir / (block.image_filename or "")
                    if not path.exists():
                        missing += 1
                        logger.warning(f"صورة مفقودة: {block.image_filename}")
                        continue
                    figure_number += 1
                    self._add_figure(document, path, block, figure_number)
                elif block.kind == "bullets":
                    for item in block.bullets:
                        bullet = document.add_paragraph(style="List Bullet")
                        set_paragraph_rtl(bullet)
                        style_arabic_run(bullet.add_run(item), self.theme.font,
                                         self.theme.body_pt)
                elif block.kind == "quote":
                    quote = document.add_paragraph(style=LEAD)
                    set_paragraph_rtl(quote)
                    quote.paragraph_format.left_indent = Inches(0.35)
                    style_arabic_run(quote.add_run(f"«{block.text}»"),
                                     self.theme.font, self.theme.body_pt,
                                     italic=True, color=self.theme.muted)
                elif block.text:
                    paragraph = document.add_paragraph(style=BODY)
                    set_paragraph_rtl(paragraph)
                    style_arabic_run(paragraph.add_run(block.text),
                                     self.theme.font, self.theme.body_pt)
        return missing

    def _review_mark(self, paragraph) -> None:
        """وسمٌ خافت بعد الكتلة التي لا يسندها كلامٌ ولا لقطة.

        المؤلّف المرئي يستنتج أحيانًا خطوةً تربط ما قبلها بما بعدها. قد تكون
        صحيحة، لكن المراجع يجب أن يعرف أنها لم تُقل ولم تُرَ — انظر
        ``DocumentBlock.source``.
        """
        style_arabic_run(paragraph.add_run("  (مقترحة — راجعها)"), self.theme.font,
                         max(8.0, self.theme.body_pt - 2), color=self.theme.muted)

    def _add_step(self, document, text: str, number: int,
                  inferred: bool = False) -> None:
        """خطوة إجرائية: رقمٌ بلون الهوية ثم الفعل، بمسافة معلّقة.

        الخطوات المرقّمة هي ما يجعل الدليل دليلًا: القارئ ينفّذ ويعود إلى
        موضعه. والنصّ يُكتب مختلط الاتجاه («اضغط «Admin» ثم…») فيبقى
        اسم الزرّ اللاتيني سليم الترتيب داخل الجملة العربية.
        """
        paragraph = document.add_paragraph(style=BODY)
        set_paragraph_rtl(paragraph)
        fmt = paragraph.paragraph_format
        fmt.space_before = Pt(3)
        fmt.space_after = Pt(5)
        fmt.keep_with_next = True
        style_arabic_run(paragraph.add_run(f"{number}.  "), self.theme.font,
                         self.theme.body_pt, bold=True,
                         color=self.theme.accent_soft)
        add_mixed_text(paragraph, text, self.theme.font, self.theme.body_pt)
        if inferred:
            self._review_mark(paragraph)

    def _add_note(self, document, text: str, inferred: bool = False) -> None:
        """ملاحظة أو تنبيه في إطارٍ مظلَّل — تُرى ولا تختلط بالخطوات."""
        paragraph = document.add_paragraph(style=BODY)
        set_paragraph_rtl(paragraph)
        paragraph.paragraph_format.space_before = Pt(4)
        paragraph.paragraph_format.space_after = Pt(8)
        p_pr = paragraph._p.get_or_add_pPr()
        shading = OxmlElement("w:shd")
        shading.set(qn("w:val"), "clear")
        shading.set(qn("w:color"), "auto")
        shading.set(qn("w:fill"), "EEF6F4")
        borders = OxmlElement("w:pBdr")
        edge = OxmlElement("w:right")          # بداية السطر في فقرة RTL
        edge.set(qn("w:val"), "single")
        edge.set(qn("w:sz"), "18")
        edge.set(qn("w:space"), "8")
        edge.set(qn("w:color"), "0F766E")
        borders.append(edge)
        insert_ppr_border(p_pr, borders)
        insert_ppr_shading(p_pr, shading)
        style_arabic_run(paragraph.add_run("ملاحظة: "), self.theme.font,
                         self.theme.body_pt, bold=True,
                         color=self.theme.accent_soft)
        add_mixed_text(paragraph, text, self.theme.font, self.theme.body_pt)
        if inferred:
            self._review_mark(paragraph)

    def _add_figure(self, document, path: Path, block, number: int) -> None:
        """الصورة + تسمية واحدة تحمل الرقم والتوقيت.

        فقرة توقيت منفصلة كانت تضخّم مجموعة الشكل، فتُدفع المجموعة كاملة
        إلى الصفحة التالية ويبقى نصف صفحة أبيض. دمجها في التسمية يوفّر
        سطرين لكل صورة ويسمح بشكلين في الصفحة.
        """
        paragraph = document.add_paragraph()
        set_paragraph_rtl(paragraph, WD_ALIGN_PARAGRAPH.CENTER)
        paragraph.paragraph_format.keep_with_next = True
        run = paragraph.add_run()

        width, height = self._fit(path)
        picture = run.add_picture(str(path), width=Inches(width),
                                  height=Inches(height))
        _set_alt_text(picture, describe(block, number))
        self._add_image_border(run)

        # التسمية: «شكل N: وصف» في فقرةٍ واحدة. **هذه الفقرة هي ما يقرؤه
        # فهرس الأشكال** (حقل TOC بمفتاح c و"Figure" يأخذ نصّ الفقرة التي فيها حقل
        # SEQ). كانت الفقرة «شكل N · التوقيت 00:11:32» والوصف في فقرةٍ
        # تحتها، فحين يحدّث Word الحقول (وهو يفعل عند الحفظ PDF) صار
        # الفهرس 36 سطرًا من التوقيتات لا يفيد قارئ الدليل شيئًا.
        # والتوقيت سطرٌ صغير مستقلّ تحتها، خارج الفهرس.
        text = (block.caption or "").strip()
        caption = document.add_paragraph(style=CAPTION)
        set_paragraph_rtl(caption, WD_ALIGN_PARAGRAPH.CENTER)
        style_arabic_run(caption.add_run("شكل "), self.theme.font, 9.5,
                         bold=True, color=self.theme.muted)
        # حقل SEQ لا رقم نصّي: يعيد الترقيم تلقائيًا ويغذّي فهرس الأشكال
        add_sequence_number(caption, "Figure", self.theme, 9.5,
                            fallback=number, color=self.theme.muted)
        if text:
            style_arabic_run(caption.add_run(": "), self.theme.font, 9.5,
                             bold=True, color=self.theme.muted)
            add_mixed_text(caption, text, self.theme.font, 9.5,
                           color=self.theme.muted)
        show_time = bool(self.config.show_timecodes and block.timestamp is not None)
        # رقم الشكل لا ينفصل عن توقيته: سطرٌ يتيم أعلى الصفحة التالية
        # بعيدًا عن صورته رُصد من قبل.
        caption.paragraph_format.keep_with_next = show_time
        if show_time:
            stamp = document.add_paragraph(style=CAPTION)
            set_paragraph_ltr(stamp, WD_ALIGN_PARAGRAPH.CENTER)
            stamp.paragraph_format.keep_with_next = False
            style_arabic_run(stamp.add_run("التوقيت "), self.theme.font, 8.5,
                             color=self.theme.muted)
            style_ltr_run(stamp.add_run(seconds_to_display(block.timestamp)),
                          self.theme.font, 8.5, bold=True,
                          color=self.theme.accent_soft)

        # نص الشاشة عبر OCR (اختياري — video/ocr.py). فقرة منفصلة عن
        # التسمية أعلاه عمدًا: مصدرها مختلف تمامًا — هذا حرفيًا ما هو
        # مكتوب على الشاشة، لا ما يُحسب من الكلام المصاحب للحظة اللقطة.
        ocr_text = (block.ocr_text or "").strip()
        if ocr_text and getattr(self.config, "show_screen_text", False):
            max_chars = 400
            if len(ocr_text) > max_chars:
                ocr_text = ocr_text[:max_chars].rstrip() + " …"
            ocr_note = document.add_paragraph(style=CAPTION)
            set_paragraph_rtl(ocr_note, WD_ALIGN_PARAGRAPH.CENTER)
            ocr_note.paragraph_format.keep_with_next = False
            style_arabic_run(ocr_note.add_run("النص الظاهر على الشاشة: "),
                             self.theme.font, 9.0, bold=True,
                             color=self.theme.muted)
            add_mixed_text(ocr_note, ocr_text, self.theme.font, 9.0,
                           color=self.theme.muted)

    def _fit(self, path: Path) -> tuple[float, float]:
        """يلائم الصورة داخل صندوق الصفحة مع الحفاظ على النسبة."""
        max_width = self.config.max_image_width_inches
        max_height = self.config.max_image_height_inches
        try:
            with Image.open(path) as image:
                width_px, height_px = image.size
        except Exception:
            return max_width, max_width * 0.5625

        ratio = height_px / width_px
        # لا تكبير فوق ~110 نقطة/بوصة: لقطةٌ مقصوصة (قائمة منسدلة بعرض
        # 450 بكسل) تُمدّ إلى عرض الصفحة كاملًا فتتشوّش حروفها.
        width = min(max_width, max(2.5, width_px / 110.0))
        height = width * ratio
        if height > max_height:
            height = max_height
            width = height / ratio
        return width, height

    @staticmethod
    def _add_image_border(run) -> None:
        """إطار رفيع حول الصورة — يفصل لقطة الشاشة عن بياض الصفحة."""
        try:
            inline = run._r.find(qn("w:drawing"))
            if inline is None:
                return
            for pic in inline.iter(
                    "{http://schemas.openxmlformats.org/drawingml/2006/picture}spPr"):
                line = OxmlElement("a:ln")
                line.set("w", "9525")
                fill = OxmlElement("a:solidFill")
                color = OxmlElement("a:srgbClr")
                color.set("val", "C8D0DA")
                fill.append(color)
                line.append(fill)
                pic.append(line)
                break
        except Exception:  # pragma: no cover - تحسين تجميلي فقط
            pass
