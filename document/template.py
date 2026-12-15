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

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from docx.document import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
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
                            keep_with_next: bool = False) -> None:
    paragraph_format = style.paragraph_format
    paragraph_format.space_before = Pt(space_before)
    paragraph_format.space_after = Pt(space_after)
    paragraph_format.line_spacing = line_spacing
    paragraph_format.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    if keep_with_next:
        paragraph_format.keep_with_next = True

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
        _style_paragraph_format(style, space_before=16 if level == 1 else 12,
                                space_after=6, line_spacing=1.2,
                                keep_with_next=True)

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
                            line_spacing=1.05)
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
    begin.set(qn("w:dirty"), "true")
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
        _set_logo_alt(
            paragraph.add_run().add_picture(str(logo), width=Inches(0.55)))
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
                   kicker: str = "تفريغ ومحتوى مرئي") -> None:
    """غلاف احترافي: شعار، شريط لوني، عنوان، بيانات المصدر."""
    logo = theme.resolved_logo()
    if logo:
        logo_paragraph = document.add_paragraph()
        set_paragraph_rtl(logo_paragraph, WD_ALIGN_PARAGRAPH.CENTER)
        logo_paragraph.paragraph_format.space_before = Pt(30)
        logo_paragraph.paragraph_format.space_after = Pt(22)
        _set_logo_alt(logo_paragraph.add_run().add_picture(
            str(logo), width=Inches(theme.logo_width_inches)))
    else:
        for _ in range(2):
            document.add_paragraph()

    band = document.add_paragraph()
    set_paragraph_rtl(band, WD_ALIGN_PARAGRAPH.CENTER)
    band.paragraph_format.space_after = Pt(2)
    _shaded_band(band, theme.accent_hex)
    style_arabic_run(band.add_run(f"  {kicker}  "), theme.font, 10.5,
                     bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))

    document.add_paragraph().paragraph_format.space_after = Pt(6)

    heading = document.add_paragraph()
    heading.paragraph_format.space_after = Pt(4)
    if dominant_direction(title) == "rtl":
        set_paragraph_rtl(heading, WD_ALIGN_PARAGRAPH.CENTER)
        add_mixed_text(heading, title, theme.heading_font, 26, bold=True,
                       color=theme.accent)
    else:
        set_paragraph_ltr(heading, WD_ALIGN_PARAGRAPH.CENTER)
        style_ltr_run(heading.add_run(title), theme.heading_font, 26,
                      bold=True, color=theme.accent)

    if subtitle:
        sub = document.add_paragraph()
        sub.paragraph_format.space_after = Pt(10)
        _write_value(sub, subtitle, theme, 12, color=theme.muted,
                     align=WD_ALIGN_PARAGRAPH.CENTER)

    rule = document.add_paragraph()
    rule.paragraph_format.space_after = Pt(18)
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
        style_arabic_run(caption.add_run(label), theme.font, 9,
                         bold=True, color=theme.muted)
        line = document.add_paragraph()
        line.paragraph_format.space_after = Pt(8)
        _write_value(line, value, theme, 11, color=theme.accent,
                     align=WD_ALIGN_PARAGRAPH.CENTER)

    document.add_paragraph()
    generated = document.add_paragraph()
    set_paragraph_rtl(generated, WD_ALIGN_PARAGRAPH.CENTER)
    # صيغة عربية طبيعية: لا مجموعات أرقام مفصولة بشرطات تنعكس بصريًا
    add_mixed_text(generated, f"أُنشئ آليًا في {arabic_datetime()}",
                   theme.font, 9, color=theme.muted)

    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def add_table_of_contents(document: Document, theme: Theme,
                          heading: str = "المحتويات",
                          entries: Optional[list] = None) -> None:
    """فهرس تلقائي يتحدّث داخل Word بـ F9 أو عند الطباعة.

    **ونتيجته المخزّنة تُملأ بعناوين الأقسام فعلًا.** الحقل الفارغ كان
    يُظهر «اضغط داخل هذا الإطار ثم F9» — على صفحة كاملة، في كل مستند،
    ولكل من يفتحه في LibreOffice أو يحوّله PDF أو يعرضه في المتصفّح أو
    على هاتف: أي كل مكان لا يُحدِّث الحقول. رُصد على كل مخرجات خطّ
    الأساس. الآن يرى القارئ الأقسام نفسها، وWord يُحدّثها بأرقام
    الصفحات عند F9 كما كان.
    """
    title = document.add_paragraph()
    set_paragraph_rtl(title, WD_ALIGN_PARAGRAPH.RIGHT)
    style_arabic_run(title.add_run(heading), theme.heading_font, 17,
                     bold=True, color=theme.accent)

    entries = [str(e).strip() for e in (entries or []) if str(e).strip()]
    if not entries:
        holder = document.add_paragraph()
        set_paragraph_rtl(holder)
        _field(holder, ' TOC \\o "1-3" \\h \\z \\u ',
               "اضغط داخل هذا الإطار ثم F9 لتحديث الفهرس",
               theme, theme.body_pt, theme.muted)
        document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        return

    _multi_paragraph_field(document, ' TOC \\o "1-3" \\h \\z \\u ',
                           entries, theme)
    # فهرسٌ مملوء لا يحتاج صفحة لنفسه: الملخّص يليه في الصفحة نفسها.
    # كانت صفحة الفهرس بخمسة أسطر ثم صفحة ملخّص نصفها أبيض.
    spacer = document.add_paragraph()
    spacer.paragraph_format.space_after = Pt(18)
    _horizontal_rule(spacer, theme.rule, 6)


def _fld_char(kind: str, dirty: bool = False):
    element = OxmlElement("w:fldChar")
    element.set(qn("w:fldCharType"), kind)
    if dirty:
        element.set(qn("w:dirty"), "true")
    return element


def _multi_paragraph_field(document: Document, instruction: str,
                           lines: list, theme: Theme) -> None:
    """حقل تمتدّ نتيجته المخزّنة على عدّة فقرات — شكل فهرس Word نفسه.

    بداية الحقل وتعليمته في أوّل فقرة، ونهايته في آخرها، وما بينهما
    سطر لكل مدخل. ‏Word يستبدل ما بين الحدّين كلّه عند التحديث.
    """
    count = len(lines)
    for index, line in enumerate(lines):
        paragraph = document.add_paragraph()
        set_paragraph_rtl(paragraph)
        paragraph.paragraph_format.space_after = Pt(4)
        if index == 0:
            run = paragraph.add_run()
            run._r.append(_fld_char("begin", dirty=True))
            instr = OxmlElement("w:instrText")
            instr.set(qn("xml:space"), "preserve")
            instr.text = instruction
            run._r.append(instr)
            run._r.append(_fld_char("separate"))
        number = paragraph.add_run(f"{index + 1}.  ")
        style_arabic_run(number, theme.font, theme.body_pt, bold=True,
                         color=theme.accent_soft)
        add_mixed_text(paragraph, line, theme.font, theme.body_pt,
                       color=theme.accent)
        if index == count - 1:
            paragraph.add_run()._r.append(_fld_char("end"))


def add_figure_index(document: Document, theme: Theme,
                     heading: str = "فهرس الأشكال",
                     entries: Optional[list] = None) -> None:
    """قائمة بكل الأشكال، تُبنى من حقول SEQ في التسميات.

    لمراجعة محاضرة، هذه القائمة هي أسرع طريق إلى اللقطة المطلوبة: تُقرأ
    كفهرس بصري للفيديو كله. تتحدّث داخل Word بـ F9 مثل جدول المحتويات،
    ونتيجتها المخزّنة تُملأ بتعليقات الأشكال فلا يرى القارئ «اضغط F9».

    المعرّف ``Figure`` لاتيني عمدًا رغم أن التسمية المعروضة عربية:
    معرّفات SEQ العربية تعمل في Word لكنها تنكسر عند فتح الملف في
    محرّرات أخرى، والمعرّف لا يظهر للقارئ أصلًا.
    """
    title = document.add_paragraph()
    set_paragraph_rtl(title, WD_ALIGN_PARAGRAPH.RIGHT)
    style_arabic_run(title.add_run(heading), theme.heading_font, 14,
                     bold=True, color=theme.accent)

    entries = [str(e).strip() for e in (entries or []) if str(e).strip()]
    if entries:
        _multi_paragraph_field(document, ' TOC \\h \\z \\c "Figure" ',
                               entries, theme)
    else:
        holder = document.add_paragraph()
        set_paragraph_rtl(holder)
        _field(holder, ' TOC \\h \\z \\c "Figure" ',
               "اضغط داخل هذا الإطار ثم F9 لتحديث فهرس الأشكال",
               theme, theme.body_pt, theme.muted)

    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def add_sequence_number(paragraph, identifier: str, theme: Theme,
                        size_pt: float = 9.5, fallback: int = 1,
                        color: Optional[RGBColor] = None):
    """رقم شكل محسوب بحقل ``SEQ`` بدل رقم نصّي ثابت.

    الرقم النصّي يبدو صحيحًا لكنه لا يُبنى منه فهرس أشكال، ويصير خاطئًا
    لحظة أن يحذف المستخدم صورة من المستند. حقل SEQ يعيد الترقيم تلقائيًا
    ويغذّي ``add_figure_index``.
    """
    return _field(paragraph, f" SEQ {identifier} \\* ARABIC ",
                  str(fallback), theme, size_pt, color)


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


def configure_page(document: Document, theme: Theme) -> None:
    _modernize_compatibility(document)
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
