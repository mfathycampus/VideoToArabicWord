"""تصيير خطة المستند على القالب الاحترافي.

فصل المسؤوليات:
    ``document/planner``  → *ماذا* يحتوي المستند (أقسام وكتل)
    ``ai/rewriter``       → خطة أغنى، اختياريًا
    ``document/template`` → *كيف* يبدو (أنماط، غلاف، فهرس)
    هذه الوحدة           → تُلبس الأولى بالثاني

المولّد لا يعرف مصدر الخطة، فيمكن استبدال المُخطِّط وحده أو القالب وحده.
"""
from __future__ import annotations

import io
import os
import re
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
    add_bookmark,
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
#: فوق هذا العدد يمتدّ الفهرس صفحاتٍ عدّة (128 لقطة = أربع صفحات)،
#: لكنّه **لا يُلغى**: كان حدًّا أقصى يختفي فوقه الفهرس بصمت، فدليل
#: 45 شكلًا خرج بلا فهرس أشكال إطلاقًا بينما 40 شكلًا بفهرس كامل —
#: والمستند الطويل أحوج ما يكون للتنقّل، وجدول المحتويات لا يسرد
#: الأشكال. صار عتبة تنبيه في السجلّ فقط، ومن لا يريده يعطّل
#: ``enable_figure_index`` صراحةً.
MAX_INDEX_FIGURES = 40
#: تذييل الإصدارات السابقة — يُعامل «تلقائيًّا» (``_footer_text``).
LEGACY_FOOTER = "تقرير تفريغ الفيديو"
#: ‏``generated_by`` لدليل «سجّلني» (``screenguide``): خطواتٌ مسجَّلة لا تفريغ.
RECORDED = "recording"


def _authored(plan: DocumentPlan) -> bool:
    """خطةٌ كتبها مؤلّفٌ يعرف نوع المستند (المؤلّف المرئي أو «سجّلني»)."""
    return plan.generated_by.startswith("ai:") or plan.generated_by == RECORDED


#: تعليق المخطّط الاحتياطي حين لا وصف للقطة: «لقطة عند 00:00:14».
_GENERIC_CAPTION = re.compile(r"^لقطة عند [\d:]+$")


def _derived_caption(caption: str) -> str:
    """تعليق الشكل كما يُطبع: وصفٌ حقيقي أو لا شيء (B4 v1.30.32).

    «شكل 1: لقطة عند 00:00:14» وتحته «التوقيت» تكرار لا يصف
    الصورة. العام يُحذف ويبقى «شكل N» وتوقيته؛ ولا يُشتق من النص
    السابق لأن تكرار جملة التفريغ تعليقًا يكسر ظهور كل جملة مرة.
    """
    text = (caption or "").strip()
    return "" if _GENERIC_CAPTION.match(text) else text


def _plan_counts(plan: DocumentPlan) -> tuple[int, int, int]:
    """(خطوات مرقّمة، لقطات، كتل نصّية) في الخطة كلها."""
    steps = figures = texts = 0
    for section in getattr(plan, "sections", None) or []:
        for block in section.blocks:
            if block.kind == "step":
                steps += 1
            elif block.kind == "figure":
                figures += 1
            elif block.text.strip() or block.bullets:
                texts += 1
    return steps, figures, texts


def _effective_abstract(plan: DocumentPlan) -> str:
    """ملخّصٌ لا يدّعي ما ليس في المستند (C1 v1.30.32).

    خطة صفر تفريغ (لقطات فقط) خرجت بملخّص «الخطوات كما قيلت» —
    دليل بلا خطوة يبدو مكتملًا. لا اختلاق تفريغ، بل إعلان غيابه
    صراحة في أول المستند. ونص بلا خطوات لا يُقدَّم خطواتٍ.
    """
    steps, figures, texts = _plan_counts(plan)
    if figures and not steps and not texts \
            and plan.generated_by != RECORDED:
        return ("تنبيه: لم يُستخرج تفريغ صوتي من هذا التسجيل، فلا نصّ "
                "ولا خطوات مرقّمة في هذا المستند؛ اللقطات التالية "
                "مرتّبة زمنيًا كما ظهرت في التسجيل. أعد المعالجة بعد "
                "التأكد من وجود صوت واضح في المصدر للحصول على دليل "
                "مكتوب.")
    if not steps and not _authored(plan):
        source = "التفريغ واللقطات" if figures else "التفريغ"
        return (f"أُعدّ هذا المستند محليًا من {source} دون إعادة "
                "صياغة بالذكاء الاصطناعي؛ النص كما قيل في التسجيل، "
                "ولا خطوات إجرائية مرقّمة فيه.")
    return plan.abstract


def _set_alt_text(picture, alt: str) -> None:
    """يكتب النصّ البديل في ``wp:docPr`` — موضعه الرسمي في OOXML.

    ‏python-docx لا تعرض خاصيّة له إطلاقًا، فالصور تخرج بـ``descr``
    فارغ. وWord يعرض حينها «لا يوجد نص بديل» في مدقّق إمكانية الوصول
    المدمج فيه، وهو أوّل ما يشغّله مسؤول الامتثال في أي مؤسسة.

    ‏D-323: ``descr`` فقط بلا ``title`` — كتابتهما بالنص نفسه جعلت
    شجرة وصول Word تقرأ اسم كل صورة مرتين (مثبت حيًا 5/5 على
    v1.30.30). أي ``title`` قائم يُحذف حتى لا يبقى التكرار من قالب.
    """
    if not alt:
        return
    try:
        doc_pr = picture._inline.docPr
        doc_pr.set("descr", alt)
        if doc_pr.get("title") is not None:
            del doc_pr.attrib["title"]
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
        # بوابة الخصوصية عند المولّد نفسه لا عند مستدعيه فقط: الاستدعاء
        # المباشر خارج pipeline (و«سجّلني») كان يُخرج اسم المصدر الشخصي
        # في الغلاف/الخصائص ونصّ الخطة خامًا، والصور بـEXIFها حرفيًّا.
        # التنقية على نسخة — خطة المستدعي وميتاداتاه لا تُمسّان، ومن
        # مرّر منقّاةً أصلًا (pipeline) لا يتغيّر ناتجه.
        from document.privacy import scrub_metadata, scrub_plan

        anonymize = bool(getattr(self.config, "anonymize_names", True))
        plan = scrub_plan(plan, anonymize=anonymize)
        metadata = scrub_metadata(metadata, anonymize=anonymize)
        assert_lossless(plan)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        document = Document()
        configure_page(document, self.theme)
        build_styles(document, self.theme)
        # بيانات وصفية تظهر في خصائص PDF/Word: بلا هذا يخرج المؤلف
        # «python-docx» والعنوان فارغًا في كل مستند يُوزَّع.
        props = document.core_properties
        props.title = plan.title
        props.author = "معين"
        props.subject = plan.subtitle or "دليل إجرائي"
        props.keywords = "معين, دليل إجرائي, توثيق"
        props.language = "ar"
        props.comments = "أُنشئ بمعين من تسجيل شاشة أو اجتماع."
        props.last_modified_by = "معين"
        props.category = ""
        props.version = "1"
        props.revision = 1
        from datetime import datetime, timezone
        _now = datetime.now(timezone.utc)
        props.created = _now
        props.modified = _now

        cover_kwargs = {}
        if (metadata is not None and not metadata.has_video
                and plan.generated_by != RECORDED):
            # غلاف مستند صوتي لا يعلن «محتوى مرئي» لم يحدث.
            cover_kwargs["kicker"] = "تفريغ تسجيل صوتي"
        if plan.subtitle and _authored(plan):
            # نوع المستند («دليل إجرائي مصوّر») في شريط الغلاف بدل عبارة
            # عامّة، ولا يتكرّر سطرًا تحت العنوان.
            cover_kwargs["kicker"] = plan.subtitle
        # مستند قصير: غلاف صفحة كاملة + جسم صفحة = صفحتان شبه
        # فارغتين من ثلاث (D-372 عينة 36ث، D-373 دليل 4 خطوات).
        body_height = sum(self._estimated_height_inches(sec)
                          for sec in plan.sections)
        compact_cover = body_height <= 7.5 and len(plan.sections) <= 4
        # أقسام حقيقية على الغلاف («في هذا الدليل») لا عناوين
        # ترتيبية («القسم الأول — من…») لا تقول للقارئ شيئًا.
        highlights = [s.title for s in plan.sections if s.level == 1
                      and not re.match(r"^القسم \S+ — من [\d:]+$",
                                       s.title.strip())]
        add_cover_page(
            document, self.theme,
            title=plan.title,
            subtitle="" if cover_kwargs else plan.subtitle,
            facts=self._cover_facts(plan, metadata),
            compact=compact_cover,
            highlights=highlights if len(highlights) >= 2 else None,
            **cover_kwargs)
        # الغلاف بلا رأس ولا تذييل: شعارٌ صغير ورقم «صفحة 1 من 8» فوق
        # الشعار الكبير والعنوان يجعلان الغلاف صفحةً عادية.
        document.sections[0].different_first_page_header_footer = True

        add_header(document, self.theme, plan.title)
        add_page_number_footer(document, self.theme,
                               self._footer_text(plan, metadata))

        # فهرسٌ لا يملأ سطرين يأكل صفحة كاملة. رُصد على مخرج حقيقي:
        # سبع صفحات، **اثنتان منها** فهرسان بسطرٍ واحد لكلٍّ منهما —
        # لأن الفهرس يبدأ صفحة جديدة بطبعه. الفهرس دليلٌ على بنية، وما
        # دون العتبة لا بنية فيه أصلًا.
        if self.config.enable_toc and len(plan.sections) >= MIN_TOC_SECTIONS:
            entries: list[tuple[str, str, bool]] = []
            if _effective_abstract(plan) or plan.key_points:
                entries.append(("ملخّص تنفيذي", "_MaeenAbstract", False))
            entries += [
                (s.title, f"_MaeenToc{index}", True)
                for index, s in enumerate(
                    (s for s in plan.sections if s.level == 1), 1)]
            add_table_of_contents(document, self.theme, entries=entries)
        # عدد الأشكال **في المستند** لا الداخلة: المؤلّف المرئي يستبعد
        # نصفها أحيانًا، فكان فهرسٌ يُبنى لعشرين لقطة والمستند فيه إحدى عشرة.
        if (getattr(self.config, "enable_figure_index", False)
                and plan.total_figures_out >= MIN_INDEX_FIGURES):
            if plan.total_figures_out > MAX_INDEX_FIGURES:
                logger.info(
                    f"فهرس الأشكال طويل ({plan.total_figures_out} شكلًا) "
                    "وسيمتدّ صفحاتٍ عدّة قبل المحتوى؛ لتعطيله أوقف "
                    "enable_figure_index في الإعدادات.")
            fig_entries: list[tuple[str, str]] = []
            for section in plan.sections:
                for block in section.blocks:
                    if block.image_id is not None:
                        caption = _derived_caption(block.caption)
                        fig_entries.append((
                            caption or "لقطة من التسجيل عند "
                            + seconds_to_display(block.timestamp or 0),
                            f"_MaeenFig{len(fig_entries) + 1}"))
            add_figure_index(document, self.theme, entries=fig_entries)

        self._add_abstract(document, plan)
        # D-306: صفر لقطات بعد حجب الوحيدة كان يخرج بلا تفسير داخل
        # المستند؛ التفسير هنا حيث يراه القارئ لا في السجل وحده.
        from document.figure_notice import no_figures_notice

        notice = no_figures_notice(
            plan, has_video=bool(getattr(metadata, "has_video", True)))
        if notice:
            self._add_note(document, notice)
        missing = self._add_body(document, plan, images_dir)

        if missing:
            raise DocumentGenerationError(
                f"{missing} صورة مُشار إليها غير موجودة على القرص.")

        # لا نكتب الملف النهائي مباشرة. نكتب نسخة مؤقتة في نفس المجلد،
        # ثم نتحقق من أنها ZIP صالح لـ OOXML ونستبدل الهدف ذريًا.
        # هذا يمنع بقاء DOCX ناقص بعد انقطاع الكهرباء/العملية.
        from document.rtl_utils import finalize_bidi_alignment
        finalize_bidi_alignment(document)
        # باقة موسومة (مجانية/تجربة): علامة مائية على كل مستند (ومنه
        # PDF). fail-closed: فشل الوسم يوقف التسليم بدل خروج مستند
        # نظيف بلا علامة — العلامة شرط الباقة لا زخرفة اختيارية.
        from document.trial_mark import is_trial, mark_docx_object
        if is_trial() and not mark_docx_object(document):
            raise DocumentGenerationError(
                "تعذّر وضع العلامة المائية المطلوبة لباقتك على المستند، "
                "فلن يُسلَّم بلا علامة. أعد المحاولة، وإن تكرّر الأمر "
                "رقِّ باقتك من https://getmaeen.com.")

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
            try:
                os.replace(tmp_path, output_path)
            except PermissionError:
                # T-18 bulk: المستند مفتوح في Word فقفل الاستبدال،
                # فسقط الملف كله برسالة إنجليزية. البديل الجذري: اسم
                # جديد بجانبه يصل العميل، لا فشل بعد معالجة كاملة.
                for suffix in ("-جديد", "-جديد-2", "-جديد-3"):
                    alternative = output_path.with_name(
                        f"{output_path.stem}{suffix}{output_path.suffix}")
                    try:
                        os.replace(tmp_path, alternative)
                    except PermissionError:
                        continue
                    logger.warning(
                        f"المستند {output_path.name} مفتوح في Word؛ "
                        f"حُفظت النسخة الجديدة باسم {alternative.name}")
                    return alternative
                raise DocumentGenerationError(
                    f"المستند «{output_path.name}» مفتوح في Word ولا "
                    "يمكن استبداله — أغلقه في Word ثم أعد البناء.") from None
        except DocumentGenerationError:
            tmp_path.unlink(missing_ok=True)
            raise
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        logger.info(f"تم إنشاء المستند: {output_path}")
        return output_path

    def _logo_width(self) -> float:
        """الشعار العريض (العلامة مع الاسم، أو شعار جهةٍ أفقي) يُعرض أعرض."""
        width = float(self.config.logo_width_inches or 2.1)
        path = resolve_logo(self.config)
        if path is None:
            return width
        try:
            with Image.open(path) as image:
                ratio = image.width / max(1, image.height)
        except Exception:                             # noqa: BLE001
            return width
        return min(3.2, width * 1.35) if ratio >= 1.8 else width

    # ------------------------------------------------------------------
    def _footer_text(self, plan: DocumentPlan, metadata=None) -> str:
        """نصّ التذييل يسمّي المستند بنوعه.

        كان ثابتًا «تقرير تفريغ الفيديو» على كل صفحة — ومنها دليلٌ إجرائي
        مصوّر لا تفريغ فيه أصلًا. القيمة الافتراضية القديمة تُعامل «تلقائيًّا»
        (هي محفوظة في ملفّات إعداد المستخدمين كما هي)، فيصير التذييل نوعَ
        المستند الذي كتبه المؤلّف المرئي. ومن كتب نصًّا خاصًّا يبقى نصّه.
        """
        text = (self.config.footer_text or "").strip()
        # T-16 حيًّا: دليل «سجّلني» has_video=False لأنه بلا ملف فيديو،
        # ففحص الصوتي أولًا سمّاه «تقرير تفريغ تسجيل صوتي». نوع
        # المستند المسجَّل يُفحص قبل «لا فيديو» — لا فيديو لا يعني صوتي.
        if text in ("", LEGACY_FOOTER) and plan.generated_by == RECORDED:
            return (plan.subtitle.split(" — ")[0] if plan.subtitle
                    else "دليل إجرائي مصوّر")
        if (text in ("", LEGACY_FOOTER) and metadata is not None
                and not metadata.has_video):
            return "تقرير تفريغ تسجيل صوتي"
        if text in ("", LEGACY_FOOTER) and plan.subtitle and _authored(plan):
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
        processed = float(getattr(plan, "processed_duration_seconds", 0.0)
                          or 0.0)
        if processed and metadata.duration_seconds and \
                processed < metadata.duration_seconds - 1:
            facts.append(("مدة المقطع المعالج",
                          humanize_duration(processed, precise=True)))
            facts.append(("مدة الملف الأصلي",
                          humanize_duration(metadata.duration_seconds,
                                            precise=True)))
        elif metadata.duration_seconds:
            facts.append(("المدة", humanize_duration(metadata.duration_seconds,
                                                     precise=True)))
        # ما سيجده القارئ فعلًا بعدّه الحقيقي لا بوعد النوع: غلاف
        # «دليل إجرائي» لمستند صفر خطوات كان ادعاءً بلا محتوى.
        steps, figures, texts = _plan_counts(plan)

        def counted(count: int, one: str, two: str, many: str) -> str:
            if count == 1:
                return one
            if count == 2:
                return two
            return f"{count} {many}"

        parts = []
        if steps:
            parts.append(counted(steps, "خطوة مرقّمة واحدة",
                                 "خطوتان مرقّمتان", "خطوات مرقّمة"))
        if figures:
            parts.append(counted(figures, "لقطة واحدة", "لقطتان", "لقطات"))
        if parts:
            content = " · ".join(parts)
            if figures and not steps and not texts:
                content += " بلا تفريغ صوتي"
            facts.append(("المحتوى", content))
        return facts

    def _write_directional(self, paragraph, text: str, size: float,
                           *, bold: bool = False, italic: bool = False,
                           color=None) -> None:
        """فقرة باتجاه نصّها: عربي RTL وإنجليزي خالص LTR (B4)."""
        if dominant_direction(text) == "rtl":
            set_paragraph_rtl(paragraph)
            add_mixed_text(paragraph, text, self.theme.font, size,
                           bold=bold, color=color)
            if italic:
                for run in paragraph.runs:
                    run.italic = True
        else:
            set_paragraph_ltr(paragraph, WD_ALIGN_PARAGRAPH.LEFT)
            run = paragraph.add_run(text)
            style_ltr_run(run, self.theme.font, size, bold=bold,
                          color=color)
            run.italic = italic

    def _add_abstract(self, document, plan: DocumentPlan) -> None:
        abstract = _effective_abstract(plan)
        if not (abstract or plan.key_points):
            return
        heading = document.add_paragraph(style="Heading 1")
        heading.paragraph_format.keep_with_next = True
        heading.paragraph_format.keep_together = True
        set_paragraph_rtl(heading)
        add_bookmark(heading, "_MaeenAbstract")
        style_arabic_run(heading.add_run("ملخّص تنفيذي"),
                         self.theme.heading_font, 17, bold=True,
                         color=self.theme.accent)

        if abstract:
            paragraph = document.add_paragraph(style=LEAD)
            paragraph.paragraph_format.keep_with_next = bool(plan.key_points)
            self._write_directional(paragraph, abstract,
                                    self.theme.body_pt + 1)

        if plan.key_points:
            for point in plan.key_points:
                bullet = document.add_paragraph(style="List Bullet")
                bullet.paragraph_format.keep_together = True
                bullet.paragraph_format.widow_control = True
                self._write_directional(bullet, point, self.theme.body_pt)

    # ------------------------------------------------------------------
    @staticmethod
    def _estimated_height_inches(section) -> float:
        """تقدير ارتفاع قسم على الصفحة — لقرار كسر الصفحة وحده.

        ‏python-docx لا يعرف التقطيع الفعلي، فالتقدير بالحروف والأشكال:
        سطر جسم ~85 حرفًا و~0.30 بوصة، وشكل ~3.2 بوصة بتسميته.
        يكفي لتمييز قسم قصير يترك نصف صفحة بيضاء من فصل ممتلئ.
        """
        chars = len(section.title or "") + len(section.summary or "")
        figures = 0
        for block in section.blocks:
            if block.kind == "figure":
                figures += 1
                chars += len(block.caption or "")
            elif block.bullets:
                chars += sum(len(item) for item in block.bullets)
            else:
                chars += len(block.text or "")
        lines = chars / 85.0
        return 0.55 + lines * 0.30 + figures * 3.2

    def _add_body(self, document, plan: DocumentPlan, images_dir: Path) -> int:
        missing = 0
        figure_number = 0
        toc_number = 0
        # امتلاء الصفحة الحالية تقديريًّا منذ آخر كسر: الملخص والفهرس
        # قبل أول قسم. D-306/D-309: كسر صفحة قبل كل قسم رئيسي ترك
        # صفحات نصف فارغة في Word وPDF (قسم قصير ثم كسر)، فالكسر
        # الآن حين امتلأت الصفحة فعلًا لا لمجرد بدء قسم.
        page_fill = 0.0
        if plan.abstract or plan.key_points:
            page_fill += 0.6 + (len(plan.abstract or "") / 85.0) * 0.30
            page_fill += sum(
                0.30 * max(1.0, len(point) / 85.0)
                for point in plan.key_points)
        if self.config.enable_toc and len(plan.sections) >= MIN_TOC_SECTIONS:
            page_fill += 0.6 + 0.32 * sum(
                1 for s in plan.sections if s.level == 1)

        for section in plan.sections:
            heading = document.add_paragraph(
                style=f"Heading {min(3, max(1, section.level))}")
            # قسم رئيسي بعد صفحة ممتلئة يبدأ صفحة جديدة: keepNext وحده
            # لم يمنع LibreOffice من ترك العنوان وملخصه أسفل صفحة
            # والخطوات في التالية (مخرج حقيقي 2026-12-21). أما الكسر
            # قبل كل قسم فترك صفحات نصف فارغة لقسم قصير (D-306 Word
            # وD-309 PDF على v1.30.30: صفحتان نصف فارغتين من سبع).
            # الكسر إذن مشروط بامتلاء تقديري يقارب ثلاثة أرباع الصفحة
            # القابلة للطباعة (~9.5 بوصة)؛ والقسم القصير يتدفق بعد
            # سابقه وعنوانه مربوط بمحتواه بـkeepNext كما كان.
            section_height = self._estimated_height_inches(section)
            if section.level == 1 and toc_number > 0 and page_fill >= 7.0:
                heading.paragraph_format.page_break_before = True
                page_fill = section_height
            else:
                page_fill += section_height
            # تجاوز صفحة كاملة: الباقي يملأ الصفحة التالية جزئيًّا.
            while page_fill > 9.5:
                page_fill -= 9.5
            heading.paragraph_format.keep_with_next = True
            heading.paragraph_format.keep_together = True
            if section.level == 1:
                toc_number += 1
                add_bookmark(heading, f"_MaeenToc{toc_number}")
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
                if dominant_direction(section.summary) == "rtl":
                    set_paragraph_rtl(lead)
                else:
                    set_paragraph_ltr(lead)
                # العنوان مربوط بالملخص، والملخص مربوط بأول كتلة:
                # بلا هذا يبقى العنوان وملخصه أسفل صفحة والخطوات في التالية.
                lead.paragraph_format.keep_with_next = bool(section.blocks)
                add_mixed_text(lead, section.summary, self.theme.font,
                               self.theme.body_pt + 1, color=self.theme.muted)

            # قسم فيه شكلان فأكثر: سقف ارتفاع أصغر لكل شكل حتى لا
            # يُدفع الثاني وحده لصفحة تالية ويترك نصف صفحة أبيض
            # (D-270: صفحتا 2 و3 بفراغ كبير أسفلهما). الشكل الوحيد
            # في قسمه يبقى بسقف الإعداد كاملًا لقابلية القراءة.
            figure_count = sum(1 for b in section.blocks
                               if b.kind == "figure")
            figure_cap = (min(self.config.max_image_height_inches, 2.75)
                          if figure_count > 1 else None)
            step_number = 0
            for position, block in enumerate(section.blocks):
                if block.kind == "step":
                    step_number += 1
                    following = section.blocks[position + 1] \
                        if position + 1 < len(section.blocks) else None
                    self._add_step(
                        document, block.text, step_number,
                        inferred=block.source == "inferred",
                        keep_with_next=bool(following
                                            and following.kind == "figure"))
                    continue
                if block.kind == "note":
                    self._add_note(document, block.text,
                                   inferred=block.source == "inferred")
                    continue
                if block.kind == "figure":
                    path = images_dir / Path(block.image_filename or "").name
                    if not path.exists():
                        missing += 1
                        logger.warning(f"صورة مفقودة: {block.image_filename}")
                        continue
                    figure_number += 1
                    self._add_figure(
                        document, path, block, figure_number,
                        max_height=figure_cap,
                        caption_override=_derived_caption(block.caption))
                elif block.kind == "bullets":
                    for item in block.bullets:
                        bullet = document.add_paragraph(style="List Bullet")
                        if dominant_direction(item) == "rtl":
                            set_paragraph_rtl(bullet)
                        else:
                            set_paragraph_ltr(bullet)
                        bullet.paragraph_format.keep_together = True
                        bullet.paragraph_format.widow_control = True
                        add_mixed_text(bullet, item, self.theme.font,
                                       self.theme.body_pt)
                elif block.kind == "quote":
                    quote = document.add_paragraph(style=LEAD)
                    if dominant_direction(block.text) == "rtl":
                        set_paragraph_rtl(quote)
                    else:
                        set_paragraph_ltr(quote)
                    quote.paragraph_format.left_indent = Inches(0.35)
                    quote.paragraph_format.keep_together = True
                    add_mixed_text(quote, f"«{block.text}»",
                                   self.theme.font, self.theme.body_pt,
                                   italic=True, color=self.theme.muted)
                elif block.text:
                    # نص إنجليزي في فقرة RTL قسرًا انكسر ترقيمه وترتيبه
                    # بصريًا (D-372)؛ الاتجاه من النص نفسه.
                    paragraph = document.add_paragraph(style=BODY)
                    if dominant_direction(block.text) == "rtl":
                        set_paragraph_rtl(paragraph)
                    else:
                        set_paragraph_ltr(paragraph)
                    add_mixed_text(paragraph, block.text, self.theme.font,
                                   self.theme.body_pt)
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
                  inferred: bool = False,
                  keep_with_next: bool = False) -> None:
        """خطوة إجرائية: رقمٌ بلون الهوية ثم الفعل، بمسافة معلّقة.

        الخطوات المرقّمة هي ما يجعل الدليل دليلًا: القارئ ينفّذ ويعود إلى
        موضعه. والنصّ يُكتب مختلط الاتجاه («اضغط «Admin» ثم…») فيبقى
        اسم الزرّ اللاتيني سليم الترتيب داخل الجملة العربية.
        """
        paragraph = document.add_paragraph(style=BODY)
        # خطوة إنجليزية: فقرة LTR فيظهر «1.» يسارًا سليمًا لا «.1»
        # مقلوبًا في فقرة RTL (D-372 نص إنجليزي بترقيم مكسور).
        if dominant_direction(text) == "rtl":
            set_paragraph_rtl(paragraph)
        else:
            set_paragraph_ltr(paragraph)
        fmt = paragraph.paragraph_format
        fmt.space_before = Pt(3)
        fmt.space_after = Pt(5)
        # أسطر الخطوة الواحدة لا تنقسم بين صفحتين، لكن الخطوات لا
        # تُربط كلها بسلسلة keep_with_next: سلسلة أطول من بقية الصفحة
        # تُدفع كاملة للتالية تاركة نصف صفحة أبيض (رُصد بصريًا)، ثم
        # تنقسم رغمًا عند امتلاء الصفحة.
        fmt.keep_together = True
        fmt.widow_control = True
        # الخطوة ولقطتها التالية معًا عبر حدّ الصفحة — دون سلسلة خطوات.
        fmt.keep_with_next = keep_with_next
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
        paragraph.paragraph_format.keep_together = True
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

    def _add_figure(self, document, path: Path, block, number: int,
                    max_height: Optional[float] = None,
                    caption_override: Optional[str] = None) -> None:
        """الصورة + تسمية واحدة تحمل الرقم والتوقيت.

        فقرة توقيت منفصلة كانت تضخّم مجموعة الشكل، فتُدفع المجموعة كاملة
        إلى الصفحة التالية ويبقى نصف صفحة أبيض. دمجها في التسمية يوفّر
        سطرين لكل صورة ويسمح بشكلين في الصفحة.
        """
        paragraph = document.add_paragraph()
        set_paragraph_rtl(paragraph, WD_ALIGN_PARAGRAPH.CENTER)
        paragraph.paragraph_format.keep_with_next = True
        run = paragraph.add_run()

        width, height = self._fit(path, max_height=max_height)
        # لا تضمين خامًا أبدًا: إعادة الترميز تجرّد EXIF/البيانات الوصفية
        # ولو وصلت الصورة من خارج بوابة pipeline. الفشل fail-closed —
        # صورة لا تُقرأ لا تخرج ببياناتها، والمستند لا يكتمل بصمت ناقصًا.
        from document.privacy import stripped_image_bytes

        data = stripped_image_bytes(path)
        if data is None:
            raise DocumentGenerationError(
                f"تعذّرت قراءة الصورة {path.name} لتجريد بياناتها الوصفية، "
                "فلن تُضمَّن خامًا في المستند. استبدلها بلقطة سليمة ثم أعد "
                "التوليد.")
        picture = run.add_picture(io.BytesIO(data), width=Inches(width),
                                  height=Inches(height))
        _set_alt_text(picture, describe(block, number))
        self._add_image_border(run)

        # التسمية: «شكل N: وصف» في فقرةٍ واحدة. **هذه الفقرة هي ما يقرؤه
        # فهرس الأشكال** (حقل TOC بمفتاح c و"Figure" يأخذ نصّ الفقرة التي فيها حقل
        # SEQ). كانت الفقرة «شكل N · التوقيت 00:11:32» والوصف في فقرةٍ
        # تحتها، فحين يحدّث Word الحقول (وهو يفعل عند الحفظ PDF) صار
        # الفهرس 36 سطرًا من التوقيتات لا يفيد قارئ الدليل شيئًا.
        # والتوقيت سطرٌ صغير مستقلّ تحتها، خارج الفهرس.
        # التعليق الحقيقي (أو لا تعليق) يحلّ محلّ «لقطة عند…» العام.
        text = (block.caption or "").strip() if caption_override is None \
            else caption_override.strip()
        caption = document.add_paragraph(style=CAPTION)
        set_paragraph_rtl(caption, WD_ALIGN_PARAGRAPH.CENTER)
        add_bookmark(caption, f"_MaeenFig{number}")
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
        has_ocr = bool((block.ocr_text or "").strip()
                       and getattr(self.config, "show_screen_text", False))
        # رقم الشكل لا ينفصل عن توقيته ولا عن نص الشاشة: سطرٌ يتيم أعلى
        # الصفحة التالية بعيدًا عن صورته رُصد من قبل.
        caption.paragraph_format.keep_with_next = show_time or has_ocr
        if show_time:
            stamp = document.add_paragraph(style=CAPTION)
            set_paragraph_ltr(stamp, WD_ALIGN_PARAGRAPH.CENTER)
            stamp.paragraph_format.keep_with_next = has_ocr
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

    def _fit(self, path: Path,
             max_height: Optional[float] = None) -> tuple[float, float]:
        """يلائم الصورة داخل صندوق الصفحة مع الحفاظ على النسبة."""
        max_width = self.config.max_image_width_inches
        if max_height is None:
            max_height = self.config.max_image_height_inches
        try:
            with Image.open(path) as image:
                width_px, height_px = image.size
        except Exception:
            return max_width, max_width * 0.5625

        ratio = height_px / width_px
        # لا تكبير فوق ~110 نقطة/بوصة: لقطةٌ مقصوصة (قائمة منسدلة بعرض
        # 450 بكسل) تُمدّ إلى عرض الصفحة كاملًا فتتشوّش حروفها.
        width = min(max_width, width_px / 110.0)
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
