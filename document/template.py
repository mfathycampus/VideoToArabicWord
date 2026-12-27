"""قالب الوثيقة الاحترافية: أنماط Word حقيقية، غلاف، فهرس، رأس وتذييل.

لماذا أنماط Word لا تنسيق يدوي لكل فقرة:
    * الفهرس التلقائي يعمل بالأنماط، ولا يعمل بالتنسيق اليدوي.
    * جزء التنقّل في Word يعرض العناوين — فيصبح مستند ساعتين قابلًا
      للتصفّح.
    * تغيير الخط أو اللون لاحقًا يتم من مكان واحد، لا بمرور على آلاف
      الفقرات.
    * حجم الملف يصغر: التنسيق يُعرَّف مرة لا مع كل run.

كل نمط يُضبط على مسار Complex Script أيضًا (``w:cs`` / ``w:szCs``)، وإلا
تجاهله النص العربي — انظر ``document/rtl_utils``.
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from docx.document import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Mm, Pt, RGBColor

from document.rtl_utils import (
    add_mixed_text,
    dominant_direction,
    set_paragraph_ltr,
    set_paragraph_rtl,
    set_section_rtl,
    style_arabic_run,
    style_ltr_run,
)
from utils.timestamps import arabic_datetime

# مسار الشعار الافتراضي داخل المشروع
DEFAULT_LOGO = Path(__file__).resolve().parents[1] / "assets" / "logo.png"


#: الشعار صورة أيضًا، ومدقّق إمكانية الوصول في Word لا يفرّق. صورةٌ
#: زخرفية بلا نصّ بديل تُبلّغ خطأً في كل صفحة — ورأسُ الصفحة يتكرّر في
#: كل صفحة، فمستندٌ من ثلاثين صفحة يُبلّغ ثلاثين خطأً عن صورة واحدة.
LOGO_ALT = "شعار الجهة"


def _set_logo_alt(picture) -> None:
    try:
        picture._inline.docPr.set("descr", LOGO_ALT)
    except Exception:
        pass


def _add_logo_picture(run, logo: Path, width):
    """يضمّن الشعار مجرّدًا من EXIF/البيانات الوصفية، أو ``None``.

    شعار جهةٍ مخصّص قد يحمل بيانات كاميرا/موقع كأي صورة؛ التضمين الخام
    كان يسرّبها في كل DOCX ولو جُرّدت اللقطات. شعارٌ لا يُقرأ يُتخطّى
    (غياب الشعار لا يُفشل التوليد) ولا يخرج خامًا.
    """
    from document.privacy import stripped_image_bytes

    data = stripped_image_bytes(Path(logo))
    if data is None:
        return None
    return run.add_picture(io.BytesIO(data), width=width)


@dataclass(frozen=True)
class Theme:
    """هوية بصرية واحدة للمستند كله.

    الألوان مشتقّة من شعار البرنامج، وهي نفسها ألوان الواجهة في
    ``ui/theme.py``: حبر حرف الواو ``#0B2E2A`` ولون مثلّث التشغيل
    ``#0F766E``. فالمعلّم يرى الهوية نفسها في شريط المهام وفي النافذة
    وفي ترويسة المستند.

    **الكحليّ السابق ``#2D2E82`` كان لون شعار مدرسة** لا لون البرنامج:
    كل مستند كان يخرج بعلامة جهة بعينها، وهو خطأ داخلها وخارجها.
    ومن أراد شعار مؤسّسته يضعه من الواجهة (``logo_path``).
    """
    font: str = "Arial"
    heading_font: str = "Arial"
    body_pt: float = 12.0
    accent: RGBColor = RGBColor(0x0B, 0x2E, 0x2A)      # حبر الشعار
    accent_soft: RGBColor = RGBColor(0x0F, 0x76, 0x6E)  # مثلّث التشغيل
    muted: RGBColor = RGBColor(0x5A, 0x70, 0x6C)
    rule: str = "DCE8E5"
    accent_hex: str = "0B2E2A"
    logo_path: Optional[Path] = None
    logo_width_inches: float = 2.1
    #: ``False`` = «بلا شعار» صراحةً (``document/branding.py``).
    logo_enabled: bool = True

    def resolved_logo(self) -> Optional[Path]:
        """يعيد مسار شعار موجود فعلًا، أو ``None``.

        غياب الشعار لا يُفشل التوليد — المستند يخرج بلا شعار فقط.
        """
        if not self.logo_enabled:
            return None
        candidate = self.logo_path or DEFAULT_LOGO
        return candidate if candidate and Path(candidate).is_file() else None


# أسماء الأنماط المخصّصة
BODY = "نص المستند"
CAPTION = "تسمية شكل"
TIMECODE = "طابع زمني"
LEAD = "مقدمة"


def _set_style_fonts(style, theme: Theme, size_pt: float, *,
                     bold: bool = False, color: Optional[RGBColor] = None,
                     font: Optional[str] = None) -> None:
    """يضبط الخط على مساري Latin و Complex Script معًا."""
    name = font or theme.font
    style.font.name = name
    style.font.size = Pt(size_pt)
    style.font.bold = bold
    if color is not None:
        style.font.color.rgb = color

    rPr = style.element.get_or_add_rPr()
    rFonts = rPr.get_or_add_rFonts()
    for attribute in ("w:ascii", "w:hAnsi", "w:cs"):
        rFonts.set(qn(attribute), name)

    half_points = str(int(round(size_pt * 2)))
    existing = rPr.find(qn("w:szCs"))
    if existing is None:
        szCs = OxmlElement("w:szCs")
        szCs.set(qn("w:val"), half_points)
        rPr.append(szCs)
    else:
        existing.set(qn("w:val"), half_points)
    if bold and rPr.find(qn("w:bCs")) is None:
        rPr.append(OxmlElement("w:bCs"))
    if rPr.find(qn("w:rtl")) is None:
        rPr.append(OxmlElement("w:rtl"))


def _style_paragraph_format(style, *, space_before: float = 0,
                            space_after: float = 6, line_spacing: float = 1.35,
                            keep_with_next: bool = False,
                            keep_together: bool = False) -> None:
    paragraph_format = style.paragraph_format
    paragraph_format.space_before = Pt(space_before)
    paragraph_format.space_after = Pt(space_after)
    paragraph_format.line_spacing = line_spacing
    paragraph_format.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    # لا سطر يتيم أعلى الصفحة التالية ولا سطر وحيد أسفل الحالية:
    # فقرة طويلة تنقسم طبيعيًا، لكن ليس بسطر واحد في أي طرف.
    paragraph_format.widow_control = True
    if keep_with_next:
        paragraph_format.keep_with_next = True
    if keep_together:
        paragraph_format.keep_together = True

    pPr = style.element.get_or_add_pPr()
    if pPr.find(qn("w:bidi")) is None:
        bidi = OxmlElement("w:bidi")
        bidi.set(qn("w:val"), "1")
        pPr.insert(0, bidi)


def build_styles(document: Document, theme: Theme) -> None:
    """يعرّف كل أنماط المستند مرة واحدة."""
    from docx.enum.style import WD_STYLE_TYPE

    normal = document.styles["Normal"]
    _set_style_fonts(normal, theme, theme.body_pt)
    _style_paragraph_format(normal)

    # العناوين المدمجة — يعتمد عليها الفهرس وجزء التنقّل
    for level, size, color in ((1, 17, theme.accent),
                               (2, 14, theme.accent_soft),
                               (3, 12.5, theme.accent_soft)):
        style = document.styles[f"Heading {level}"]
        _set_style_fonts(style, theme, size, bold=True, color=color,
                         font=theme.heading_font)
        # keep_with_next: العنوان لا يبقى وحيدًا أسفل صفحة ومحتواه في
        # التالية. keep_together: عنوان متعدد الأسطر لا ينقسم هو نفسه.
        _style_paragraph_format(style, space_before=16 if level == 1 else 12,
                                space_after=6, line_spacing=1.2,
                                keep_with_next=True, keep_together=True)

    styles = document.styles

    def ensure(name: str):
        try:
            return styles[name]
        except KeyError:
            return styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)

    body = ensure(BODY)
    body.base_style = normal
    _set_style_fonts(body, theme, theme.body_pt)
    _style_paragraph_format(body, space_after=8, line_spacing=1.45)

    lead = ensure(LEAD)
    lead.base_style = normal
    _set_style_fonts(lead, theme, theme.body_pt + 1, color=theme.muted)
    _style_paragraph_format(lead, space_after=10, line_spacing=1.4)

    caption = ensure(CAPTION)
    caption.base_style = normal
    _set_style_fonts(caption, theme, 9.5, color=theme.muted)
    _style_paragraph_format(caption, space_before=3, space_after=12,
                            line_spacing=1.05, keep_together=True)
    caption.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER

    timecode = ensure(TIMECODE)
    timecode.base_style = normal
    _set_style_fonts(timecode, theme, 9.5, bold=True, color=theme.accent_soft)
    _style_paragraph_format(timecode, space_before=10, space_after=2,
                            line_spacing=1.0, keep_with_next=True)


# ---------------------------------------------------------------------
def _field(paragraph, instruction: str, placeholder: str = "",
           theme: Optional[Theme] = None, size_pt: float = 10.0,
           color: Optional[RGBColor] = None):
    """يُدرج حقل Word ديناميكي (PAGE، TOC، …).

    نص العنصر النائب قد يكون عربيًا، فيجب أن يحمل خصائص Complex Script
    مثل أي نص آخر — وإلا خرج بخط الثيم الافتراضي وكسر بوابة الجودة.
    """
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    # D-245: لا w:dirty — الحقل «المتسخ» مع updateFields يطلق حوار Word
    # «fields that may refer to other files» عند أول فتح عند العميل.
    instruction_element = OxmlElement("w:instrText")
    instruction_element.set(qn("xml:space"), "preserve")
    instruction_element.text = instruction
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = placeholder
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for element in (begin, instruction_element, separate, text, end):
        run._r.append(element)

    if theme is not None:
        if any("؀" <= ch <= "ۿ" for ch in placeholder):
            style_arabic_run(run, theme.font, size_pt, color=color)
        else:
            style_ltr_run(run, theme.font, size_pt, color=color)
    return run


def add_page_number_footer(document: Document, theme: Theme,
                           text: str = "") -> None:
    footer = document.sections[0].footer
    paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    paragraph.text = ""
    set_paragraph_rtl(paragraph, WD_ALIGN_PARAGRAPH.CENTER)
    if text:
        style_arabic_run(paragraph.add_run(f"{text}  —  "), theme.font, 9,
                         color=theme.muted)
    style_arabic_run(paragraph.add_run("صفحة "), theme.font, 9, color=theme.muted)
    _field(paragraph, " PAGE ", "1", theme, 9, theme.muted)
    style_arabic_run(paragraph.add_run(" من "), theme.font, 9, color=theme.muted)
    _field(paragraph, " NUMPAGES ", "1", theme, 9, theme.muted)


def add_header(document: Document, theme: Theme, title: str) -> None:
    """رأس الصفحة: شعار صغير على اليمين وعنوان المستند بجانبه."""
    header = document.sections[0].header
    paragraph = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
    paragraph.text = ""
    set_paragraph_rtl(paragraph, WD_ALIGN_PARAGRAPH.RIGHT)

    logo = theme.resolved_logo()
    if logo:
        # شعار الترويسة علامةٌ لا عنوان: ‏0.95 بوصة كانت تأكل سطرين من
        # كل صفحة فوق المحتوى.
        picture = _add_logo_picture(paragraph.add_run(), logo, Inches(0.55))
        if picture is not None:
            _set_logo_alt(picture)
            style_arabic_run(paragraph.add_run("   "), theme.font, 9)

    if dominant_direction(title) == "rtl":
        add_mixed_text(paragraph, title, theme.font, 9, color=theme.muted)
    else:
        style_ltr_run(paragraph.add_run(title), theme.font, 9,
                      color=theme.muted)
    _horizontal_rule(paragraph, theme.rule, 4)


# ---------------------------------------------------------------------
#: ترتيب عناصر ``w:pPr`` في مخطّط OOXML بعد ``w:pBdr``. الإلحاق في
#: آخر العنصر (بعد ``w:bidi`` و``w:jc``) يخالف المخطّط؛ ‏LibreOffice
#: يتسامح، وWord قد يعرض «محتوى غير قابل للقراءة» ويعرض الإصلاح.
_PPR_AFTER_SHD = (
    "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap",
    "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN",
    "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
    "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc",
    "w:textDirection", "w:textAlignment", "w:textboxTightWrap",
    "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr",
    "w:pPrChange")


def insert_ppr_border(pPr, element) -> None:
    """يُدرج ``w:pBdr`` في موضعه الصحيح من ``w:pPr``."""
    pPr.insert_element_before(element, "w:shd", *_PPR_AFTER_SHD)


def insert_ppr_shading(pPr, element) -> None:
    """يُدرج ``w:shd`` في موضعه الصحيح من ``w:pPr``."""
    pPr.insert_element_before(element, *_PPR_AFTER_SHD)


def _shaded_band(paragraph, hex_color: str) -> None:
    """تظليل خلفية الفقرة — يُستخدم كشريط لوني في الغلاف."""
    pPr = paragraph._p.get_or_add_pPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), hex_color)
    insert_ppr_shading(pPr, shading)


def _horizontal_rule(paragraph, color: str, size: int = 8) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), str(size))
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), color)
    borders.append(bottom)
    insert_ppr_border(pPr, borders)


def _repeat_header_row(row) -> None:
    """يجعل الصف يتكرّر كترويسة عند انقسام الجدول بين الصفحات."""
    trPr = row._tr.get_or_add_trPr()
    header = OxmlElement("w:tblHeader")
    header.set(qn("w:val"), "true")
    trPr.append(header)


def _write_value(paragraph, text: str, theme: Theme, size_pt: float,
                 bold: bool = False, color=None,
                 align=WD_ALIGN_PARAGRAPH.RIGHT) -> None:
    """يكتب قيمة متغيّرة الاتجاه في فقرة، بالطريقة الصحيحة لكل حالة.

    قيمة لاتينية/رقمية خالصة توضع في **فقرة LTR**، فيصح ترتيبها الداخلي
    (``1920×1080`` لا ``1080×1920``) بلا أي محرف تحكّم مضاف.
    """
    if dominant_direction(text) == "rtl":
        set_paragraph_rtl(paragraph, align)
        add_mixed_text(paragraph, text, theme.font, size_pt, bold=bold,
                       color=color)
    else:
        set_paragraph_ltr(paragraph, align)
        style_ltr_run(paragraph.add_run(text), theme.font, size_pt,
                      bold=bold, color=color)


def add_cover_page(document: Document, theme: Theme, *, title: str,
                   subtitle: str, facts: list[tuple[str, str]],
                   kicker: str = "تفريغ ومحتوى مرئي",
                   compact: bool = False,
                   highlights: Optional[list[str]] = None) -> None:
    """غلاف احترافي: شعار، شريط لوني، عنوان، بيانات المصدر.

    ``compact`` لمستند قصير (D-372/D-373 على v1.30.31: عينة 36
    ثانية ودليل 4 خطوات خرجا 3 صفحات أولها وأخيرها شبه فارغتين):
    الغلاف ترويسة مضغوطة بلا كسر صفحة فيتدفق الجسم بعدها، بدل
    صفحة غلاف شبه فارغة تسبق صفحة محتوى واحدة.

    غير المضغوط موزَّع على طول الصفحة لا مكدَّسًا في نصفها الأعلى
    (B4 v1.30.32: غلاف انتهى عند 40٪ وباقيه بياض) مع أقسام حقيقية
    «في هذا الدليل»؛ الفراغ قبل سطر الإنشاء محسوب من البيانات
    والعنوان والأقسام حتى لا يفيض الغلاف لصفحة ثانية.
    """
    highlights = [h for h in (highlights or []) if h.strip()][:6]
    logo = theme.resolved_logo()
    if logo:
        logo_paragraph = document.add_paragraph()
        set_paragraph_rtl(logo_paragraph, WD_ALIGN_PARAGRAPH.CENTER)
        logo_paragraph.paragraph_format.space_before = Pt(6 if compact else 64)
        logo_paragraph.paragraph_format.space_after = Pt(8 if compact else 30)
        logo_paragraph.paragraph_format.keep_with_next = True
        picture = _add_logo_picture(
            logo_paragraph.add_run(), logo, Inches(theme.logo_width_inches))
        if picture is not None:
            _set_logo_alt(picture)
    elif not compact:
        for _ in range(2):
            document.add_paragraph()

    band = document.add_paragraph()
    set_paragraph_rtl(band, WD_ALIGN_PARAGRAPH.CENTER)
    # ارتفاع سطر واسع: التظليل يغطي ارتفاع السطر فقط، وبخط عربي
    # تُقصّ أجزاء الحروف السفلية في تحويل LibreOffice بسطر ضيّق.
    band.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    band.paragraph_format.line_spacing = Pt(24)
    band.paragraph_format.space_before = Pt(2)
    band.paragraph_format.space_after = Pt(2)
    band.paragraph_format.keep_with_next = True
    _shaded_band(band, theme.accent_hex)
    kicker_run = band.add_run(f"  {kicker}  ")
    style_arabic_run(kicker_run, theme.font, 10.5,
                     bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))
    # رفع خط الأساس: ذيول الحروف العربية تتجاوز مقياس نزول الخط البديل
    # في LibreOffice فتُقصّ عند حافة التظليل السفلية.
    _position = OxmlElement("w:position")
    _position.set(qn("w:val"), "6")  # نصف نقاط: رفع 3pt
    kicker_run._r.get_or_add_rPr().append(_position)

    if not compact:
        document.add_paragraph().paragraph_format.space_after = Pt(6)

    heading = document.add_paragraph()
    heading.paragraph_format.space_after = Pt(4)
    heading.paragraph_format.keep_with_next = True
    heading.paragraph_format.keep_together = True
    if dominant_direction(title) == "rtl":
        set_paragraph_rtl(heading, WD_ALIGN_PARAGRAPH.CENTER)
        add_mixed_text(heading, title, theme.heading_font,
                       20 if compact else 26, bold=True,
                       color=theme.accent)
    else:
        set_paragraph_ltr(heading, WD_ALIGN_PARAGRAPH.CENTER)
        style_ltr_run(heading.add_run(title), theme.heading_font,
                      20 if compact else 26, bold=True, color=theme.accent)

    if subtitle:
        sub = document.add_paragraph()
        sub.paragraph_format.space_after = Pt(10)
        sub.paragraph_format.keep_with_next = True
        _write_value(sub, subtitle, theme, 12, color=theme.muted,
                     align=WD_ALIGN_PARAGRAPH.CENTER)

    rule = document.add_paragraph()
    rule.paragraph_format.space_after = Pt(8 if compact else 18)
    rule.paragraph_format.keep_with_next = True
    set_paragraph_rtl(rule, WD_ALIGN_PARAGRAPH.CENTER)
    _horizontal_rule(rule, theme.rule, 12)

    # بيانات المصدر سطرٌ هادئ لا جدول «البيان/القيمة»: الجدول بعدد
    # الأقسام واللقطات ودقّة الفيديو واسم النموذج كان يجعل الغلاف تقريرًا
    # تقنيًّا عن البرنامج، لا غلافَ دليلٍ يوزَّع على المعلّمين.
    #
    # التسمية سطرٌ صغير والقيمة سطرٌ تحته في فقرتها الخاصة: قيمةٌ لاتينية
    # (اسم ملف) تُكتب في فقرة LTR فيصحّ ترتيبها، ولا تجاور نقطتَي تسمية
    # عربية تنقلبان حولها في سطرٍ واحد.
    for label, value in facts:
        caption = document.add_paragraph()
        set_paragraph_rtl(caption, WD_ALIGN_PARAGRAPH.CENTER)
        caption.paragraph_format.space_after = Pt(0)
        # تسمية بيان المصدر لا تنفصل عن قيمتها بسطر في صفحة تالية
        caption.paragraph_format.keep_with_next = True
        style_arabic_run(caption.add_run(label), theme.font, 9,
                         bold=True, color=theme.muted)
        line = document.add_paragraph()
        line.paragraph_format.space_after = Pt(8)
        _write_value(line, value, theme, 11, color=theme.accent,
                     align=WD_ALIGN_PARAGRAPH.CENTER)

    if highlights:
        head = document.add_paragraph()
        set_paragraph_rtl(head, WD_ALIGN_PARAGRAPH.CENTER)
        head.paragraph_format.space_before = Pt(8 if compact else 14)
        head.paragraph_format.space_after = Pt(6)
        head.paragraph_format.keep_with_next = True
        style_arabic_run(head.add_run("في هذا الدليل"), theme.heading_font,
                         12, bold=True, color=theme.accent_soft)
        for number, item in enumerate(highlights, 1):
            entry = document.add_paragraph()
            entry.paragraph_format.space_after = Pt(3)
            entry.paragraph_format.keep_with_next = number < len(highlights)
            if dominant_direction(item) == "rtl":
                set_paragraph_rtl(entry, WD_ALIGN_PARAGRAPH.CENTER)
                style_arabic_run(entry.add_run(f"{number}.  "), theme.font,
                                 11, bold=True, color=theme.accent_soft)
                add_mixed_text(entry, item, theme.font, 11,
                               color=theme.accent)
            else:
                set_paragraph_ltr(entry, WD_ALIGN_PARAGRAPH.CENTER)
                style_ltr_run(entry.add_run(f"{number}.  {item}"),
                              theme.font, 11, color=theme.accent)

    generated = document.add_paragraph()
    set_paragraph_rtl(generated, WD_ALIGN_PARAGRAPH.CENTER)
    if not compact:
        # سطر الإنشاء قرب أسفل الغلاف: فراغ تقديري من حجم ما سبقه
        # (بيان ×44pt، قسم ×24pt، سطر عنوان إضافي ×32pt) بسقف وأرضية.
        title_lines = max(1, -(-len(title.strip()) // 30))
        lead_space = (300 - 44 * len(facts) - 24 * len(highlights)
                      - 32 * (title_lines - 1) - (24 if subtitle else 0))
        generated.paragraph_format.space_before = Pt(
            max(36, min(230, lead_space)))
        generated.paragraph_format.space_after = Pt(0)
    # صيغة عربية طبيعية: لا مجموعات أرقام مفصولة بشرطات تنعكس بصريًا
    add_mixed_text(generated, f"أُنشئ آليًا في {arabic_datetime()}",
                   theme.font, 9, color=theme.muted)

    if compact:
        generated.paragraph_format.space_after = Pt(10)
    else:
        # كسر الصفحة داخل سطر الإنشاء لا فقرة بعده: فقرة كسر منفصلة
        # تفيض وحدها لصفحة بيضاء حين يقترب الغلاف من أسفل الصفحة.
        generated.add_run().add_break(WD_BREAK.PAGE)


def add_bookmark(paragraph, name: str) -> None:
    """علامة مرجعية على فقرة — هدف رابط الفهرس وحقل PAGEREF."""
    body = paragraph._p.getroottree().getroot()
    used = [int(e.get(qn("w:id"))) for e in body.iter(qn("w:bookmarkStart"))
            if (e.get(qn("w:id")) or "").lstrip("-").isdigit()]
    bid = str(max(used, default=0) + 1)
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), bid)
    start.set(qn("w:name"), name)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), bid)
    pPr = paragraph._p.find(qn("w:pPr"))
    paragraph._p.insert(1 if pPr is not None else 0, start)
    paragraph._p.append(end)


#: موضع تبويب رقم الصفحة في مدخل الفهرس (twips من هامش البداية).
#: عرض النص A4 بهوامشنا ‏9458؛ ‏9000 يترك مكانًا لرقم من ثلاث خانات
#: عند الهامش الأيسر دون أن ينزل الرقم سطرًا (رُصد بصريًا عند 9450).
_INDEX_TAB_POS = "9000"


def _index_entry(document: Document, theme: Theme, text: str,
                 bookmark: str, number: Optional[int]) -> None:
    """مدخل فهرس: عنوان رابط + نقاط + رقم صفحة بحقل PAGEREF.

    **لماذا لا حقل TOC واحد يغلّف المداخل؟** جرّبنا: LibreOffice لا
    يحدّث PAGEREF داخل نتيجة حقل TOC عند التحويل إلى PDF، فيخرج
    الفهرس بلا أرقام — وهو المخرج الأساسي (PDF المجانية). PAGEREF
    المستقل يحدّثه LibreOffice وWord معًا (Word عند الفتح بفضل
    ``updateFields``)، فالأرقام صحيحة في كل محوّل. الثمن المعلن:
    عنوان المدخل ثابت النص؛ إضافة قسم يدويًا في Word لا تضيف مدخلًا.
    """
    paragraph = document.add_paragraph()
    set_paragraph_rtl(paragraph)
    paragraph.paragraph_format.space_after = Pt(4)
    # مدخل طويل يلتف أسطره معًا ولا ينفصل رقمه عنه، بلا سلسلة ربط
    # بين المداخل (فهرس طويل مربوط يُدفع ويترك بياضًا).
    paragraph.paragraph_format.keep_together = True
    pPr = paragraph._p.get_or_add_pPr()
    tabs = OxmlElement("w:tabs")
    tab = OxmlElement("w:tab")
    tab.set(qn("w:val"), "left")
    tab.set(qn("w:leader"), "dot")
    tab.set(qn("w:pos"), _INDEX_TAB_POS)
    tabs.append(tab)
    # w:tabs بعد w:pBdr/w:shd وقبل w:bidi في مخطط pPr
    pPr.insert_element_before(tabs, *_PPR_AFTER_SHD)
    if number is not None:
        style_arabic_run(paragraph.add_run(f"{number}.  "), theme.font,
                         theme.body_pt, bold=True, color=theme.accent_soft)
    before = list(paragraph._p)
    add_mixed_text(paragraph, text, theme.font, theme.body_pt,
                   color=theme.accent)
    if bookmark:
        # العنوان نفسه رابط داخلي للقسم — في Word وPDF معًا.
        link = OxmlElement("w:hyperlink")
        link.set(qn("w:anchor"), bookmark)
        for element in list(paragraph._p):
            if element not in before:
                paragraph._p.remove(element)
                link.append(element)
        paragraph._p.append(link)
    paragraph.add_run("\t")
    if bookmark:
        _field(paragraph, f" PAGEREF {bookmark} \\h ", "…",
               theme, theme.body_pt, theme.accent_soft)


def _normalize_entries(entries) -> list:
    """مداخل الفهرس: (نص، علامة) أو (نص، علامة، مرقّم؟)."""
    normalized = []
    for entry in entries or []:
        if isinstance(entry, (tuple, list)):
            text = str(entry[0]).strip()
            bookmark = str(entry[1]) if len(entry) > 1 else ""
            numbered = bool(entry[2]) if len(entry) > 2 else True
        else:
            text, bookmark, numbered = str(entry).strip(), "", True
        if text:
            normalized.append((text, bookmark, numbered))
    return normalized


def add_table_of_contents(document: Document, theme: Theme,
                          heading: str = "المحتويات",
                          entries: Optional[list] = None) -> None:
    """فهرس بعناوين الأقسام وأرقام صفحاتها وروابط داخلية.

    الأرقام حقول PAGEREF على علامات العناوين: تظهر صحيحة في PDF
    المحوّل بـLibreOffice أو Word، وتتحدّث في Word عند الفتح/الطباعة.
    """
    title = document.add_paragraph()
    set_paragraph_rtl(title, WD_ALIGN_PARAGRAPH.RIGHT)
    title.paragraph_format.keep_with_next = True
    style_arabic_run(title.add_run(heading), theme.heading_font, 17,
                     bold=True, color=theme.accent)

    normalized = _normalize_entries(entries)
    number = 0
    for text, bookmark, numbered in normalized:
        number += 1 if numbered else 0
        _index_entry(document, theme, text, bookmark,
                     number if numbered else None)
    if normalized:
        # فهرسٌ مملوء لا يحتاج صفحة لنفسه: الملخّص يليه في الصفحة نفسها.
        spacer = document.add_paragraph()
        spacer.paragraph_format.space_after = Pt(18)
        _horizontal_rule(spacer, theme.rule, 6)


def add_figure_index(document: Document, theme: Theme,
                     heading: str = "فهرس الأشكال",
                     entries: Optional[list] = None) -> None:
    """قائمة بكل الأشكال مع أرقام صفحاتها وروابطها — كفهرس المحتويات."""
    title = document.add_paragraph()
    set_paragraph_rtl(title, WD_ALIGN_PARAGRAPH.RIGHT)
    title.paragraph_format.keep_with_next = True
    style_arabic_run(title.add_run(heading), theme.heading_font, 14,
                     bold=True, color=theme.accent)

    for index, (text, bookmark, _numbered) in enumerate(
            _normalize_entries(entries), 1):
        _index_entry(document, theme, text, bookmark, index)

    # فقرة الكسر بحجم نقطة: بحجمها العادي تفيض وحدها لصفحة بيضاء
    # حين يمتلئ الفهرس حتى أسفل الصفحة.
    breaker = document.add_paragraph()
    breaker.paragraph_format.space_before = Pt(0)
    breaker.paragraph_format.space_after = Pt(0)
    breaker.paragraph_format.line_spacing = Pt(1)
    run = breaker.add_run()
    run.font.size = Pt(1)
    run.add_break(WD_BREAK.PAGE)


def add_sequence_number(paragraph, identifier: str, theme: Theme,
                        size_pt: float = 9.5, fallback: int = 1,
                        color: Optional[RGBColor] = None):
    """رقم شكل نصّي ثابت (D-245) — لا حقل ``SEQ``.

    حقل SEQ مع ``w:updateFields`` أطلق حوار Word الإنجليزي «This document
    contains fields that may refer to other files» عند أول فتح عند عميل
    الجهاز الثالث (2026-12-26، وتأكد مجددًا بعد إعادة التثبيت ~17:13).
    فهرس الأشكال عندنا يُبنى صراحة في ``add_figure_index`` بمداخل PAGEREF
    على علامات ``_MaeenFigN`` ولا يحتاج SEQ أصلًا؛ الثمن المعلن: حذف صورة
    يدويًا في Word لا يعيد ترقيم الباقي تلقائيًا.
    """
    run = paragraph.add_run(str(fallback))
    style_ltr_run(run, theme.font, size_pt, color=color)
    return run


def _modernize_compatibility(document: Document) -> None:
    """يرفع إعدادات توافق الإصدار عن قالب python-docx الافتراضي.

    قالب python-docx المدمج (المبني على default.docx القديم) يحمل في
    ``word/settings.xml`` عنصر ``w:compat`` بقيمتين تُخرِّبان مستندات
    RTL تحديدًا:

    * ``compatibilityMode = 14`` (Word 2010) — يفتح Word الحديث الملف
      في «وضع التوافق» (Compatibility Mode) ويستخدم محرك التنسيق
      والعدالة (justification) القديم لنصوص Complex Script، فتظهر
      محاذاة الفقرات مكسورة بصريًا رغم أن ``w:jc``/``w:bidi`` صحيحان
      تمامًا في XML. رفعها إلى 15 (Word 2013+) يزيل الشارة ويشغّل
      محرك التخطيط الحديث.
    * ``doNotFlipMirrorIndents = 1`` — يمنع Word من عكس المسافات
      البادئة (``w:ind``) للفقرات ثنائية الاتجاه، فأي مسافة بادئة
      محسوبة بمنطق LTR (تعداد نقطي، اقتباس بمسافة بادئة يسراً...)
      تبقى ملتصقة بالهامش الأيسر بدل أن تنتقل تلقائيًا لليمين. هذا هو
      سبب ظهور القوائم والاقتباسات منزاحة عن الهامش الأيمن رغم صحة
      محاذاة النص نفسه. تعطيلها (0) يعيد لـ Word سلوكه الطبيعي في
      عكس المسافات البادئة لفقرات RTL.

    يُستدعى مرة واحدة عقب ``Document()`` (من ``configure_page``)، قبل
    أي فقرة أو نمط.
    """
    compat = document.settings.element.find(qn("w:compat"))
    if compat is None:
        return
    for setting in compat.findall(qn("w:compatSetting")):
        name = setting.get(qn("w:name"))
        if name == "compatibilityMode":
            setting.set(qn("w:val"), "15")
        elif name == "doNotFlipMirrorIndents":
            setting.set(qn("w:val"), "0")



def _font_fallback(document: Document, theme: Theme) -> None:
    """بديل متطابق القياس عند غياب خط المستند على جهاز التحويل.

    Arial موجود على ويندوز، وغيابه على لينكس/ماك يجعل LibreOffice
    يختار بديلًا قد يغيّر التقطيع. Liberation Sans متطابق قياسًا مع
    Arial، فيبقى التقطيع نفسه على كل جهاز.
    """
    if theme.font != "Arial":
        return
    # python-docx لا تعرض fontTable كعنصر؛ الجزء عامّ يحمل blob فقط.
    from lxml import etree

    part = next((p for p in document.part.package.iter_parts()
                 if str(p.partname) == "/word/fontTable.xml"), None)
    if part is None:
        return
    font_table = etree.fromstring(part.blob)
    arial = next((f for f in font_table.findall(qn("w:font"))
                  if f.get(qn("w:name")) == "Arial"), None)
    if arial is None:
        arial = OxmlElement("w:font")
        arial.set(qn("w:name"), "Arial")
        family = OxmlElement("w:family")
        family.set(qn("w:val"), "swiss")
        arial.append(family)
        pitch = OxmlElement("w:pitch")
        pitch.set(qn("w:val"), "variable")
        arial.append(pitch)
        font_table.append(arial)
    if arial.find(qn("w:altName")) is not None:
        return
    alt = OxmlElement("w:altName")
    alt.set(qn("w:val"), "Liberation Sans")
    # altName أول أبناء w:font في المخطط
    arial.insert(0, alt)
    part._blob = etree.tostring(font_table, xml_declaration=True,
                                 encoding="UTF-8", standalone=True)


def configure_page(document: Document, theme: Theme) -> None:
    _modernize_compatibility(document)
    # D-245: لا w:updateFields — هو مشغّل حوار Word عند أول فتح. حقول
    # PAGEREF/PAGE الباقية يحدّثها LibreOffice عند تحويل PDF وWord عند
    # الطباعة/F9، وأرقام الأشكال ثابتة نصيًا فلا تحتاج تحديثًا.
    _font_fallback(document, theme)
    section = document.sections[0]
    set_section_rtl(section)
    # A4 لا Letter: قالب python-docx الافتراضي أمريكيّ (8.5×11)، والمدارس
    # هنا تطبع على A4 — فيخرج المستند بمقاس يطلب الطابعة ورقًا غير موجود
    # أو يصغّر الصفحة. رُصد في PDF حقيقي: 612×792 نقطة.
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.top_margin = Inches(0.9)
    section.bottom_margin = Inches(0.9)
    section.left_margin = Inches(0.85)
    section.right_margin = Inches(0.85)
