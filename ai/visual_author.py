"""المؤلّف المرئيّ: مستندٌ يُكتب من الشاشة والكلام معًا.

**المشكلة التي يحلّها.** إعادة الصياغة النصّية (``ai/rewriter``) لا ترى إلا
التفريغ ونصّ OCR. وعلى تسجيل شاشة عامّيّ حقيقي («متابعة تحضير
المعلمين»، ‏PowerSchool) كان التفريغ 60٪ من الكلام وفيه «المتاجر» بدل
«المدارس» و«اشتركوا في القناة» هلوسةً — والنموذج يبني على ذلك. بينما
الشاشة نفسها تقول بوضوح: ‏Curriculum & Instruction ← Admin ← Lesson
Feedback ← اختيار المدرسة. **في تسجيل الشاشة، الصورة هي المصدر الأوثق.**

وتسجيلات بلا صوت إطلاقًا (خمسة من ستّين فيديو في مجلد المستخدم) لم
يكن لها مسار أصلًا: الصياغة ترفض «لا يوجد نص»، فيخرج المستند صورًا
بتعليق «لقطة عند 00:00:04».

**ما تفعله.** تمرّر اللقطات المختارة **صورًا** إلى نموذج مرئي **يعمل
على الجهاز نفسه فقط** (قرار الخصوصية 2026-12-25: الصور لا تخرج؛
للمزوّد السحابي يذهب النص وحده — تفريغ + نص OCR — عبر
``ai/rewriter``)، كلّ لقطة مع الكلام المصاحب لها زمنيًّا، وتطلب
دليلًا منظّمًا: أقسام، وخطوات إجرائية مرقّمة تسمّي الأزرار كما
تظهر، وتعليقات تصف ما في كل لقطة، واستبعاد اللقطات المكرّرة وغير
المتعلّقة **بإعلانٍ صريح**.

الضمانات المفروضة برمجيًّا (لا بالموجّه وحده):
    * كل لقطة إمّا في المستند مرّة واحدة أو في ``figures_omitted`` —
      ولا ثالث (‏``assert_lossless``).
    * كل مقطع تفريغ يُنسب إلى قسم واحد بزمنه — التتبّع باقٍ.
    * معرّف لقطة لم يُرسَل يُهمَل؛ لقطة لم يذكرها النموذج تُعاد إلى
      موضعها الزمني بدل أن تضيع.
    * فشل النداء يرفع ``RewriteUnavailableError``، فيسقط الـpipeline إلى
      الصياغة النصّية ثم إلى المخطّط الزمني.
"""
from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ai.providers import (
    FatalProviderError,
    LLMProvider,
    ResponseTruncatedError,
    RewriteUnavailableError,
    complete_with_retry,
    dump_failed_response,
    image_part,
    text_part,
)
from ai.rewriter import ANONYMIZE_NOTE, _extract_json, _is_degenerate_title
from config.schemas import (
    AudioSegment,
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    KeyframeMetadata,
    TranscriptionResult,
)
from document.planner import (
    TimelinePlanner,
    _is_greeting_or_closing,
    _is_person_text,
    clean_step_sequence,
    correct_step_count,
    derived_section_title,
    is_generic_title,
)
from document.quality import step_support, unsupported_in_text
from document.titles import is_garbage_title, looks_like_raw_latin
from utils.logger import logger
from utils.timestamps import seconds_to_display

SYSTEM_PROMPT = """أنت كاتب أدلّة تقنية ومحرّر عربي محترف. أمامك تسجيل مرئي مُقدَّم لك خطًّا زمنيًّا:
لقطات شاشة مرقّمة بأزمنتها، وبينها التفريغ الآلي للكلام المصاحب.

مهمّتك: كتابة مستند عربي احترافي جاهز للتوزيع على المعلّمين والموظّفين.

مصادر الحقيقة، بالترتيب:
1. **اللقطات** هي المرجع لأسماء الأنظمة والقوائم والأزرار والحقول والأرقام الظاهرة.
2. **الكلام** يشرح الغرض والترتيب. لكنه تفريغ آلي لكلام قد يكون عاميًّا، وفيه أخطاء سمعية
   (مثل «المتاجر» بدل «المدارس»، «التخدير» بدل «التحضير») وعبارات مُختلَقة لا صلة لها
   بالموضوع (مثل «اشتركوا في القناة»، «ترجمة نانسي قنقر»). ما يخالف الشاشة أو الموضوع أهمِله.
3. لا تخترع: لا ميزة ولا رقم ولا اسم ولا خطوة لا تظهر في لقطة ولا تُفهم من الكلام.
   ما لا تتأكّد منه احذفه، أو اذكره في ملاحظة (note) بصيغة حذرة.

حدّد نوع المستند:
- "procedure": شرح كيفية أداء مهمّة في نظام أو برنامج (الأغلب في تسجيلات الشاشة).
  اكتب الأقسام مهامَّ («الوصول إلى صفحة متابعة التحضير»)، وكل خطوة فعلًا واحدًا بصيغة
  الأمر («اضغط»، «اختر»، «اكتب»)، واسم العنصر كما يظهر على الشاشة بين «» ويبقى
  الاسم اللاتيني لاتينيًّا: اضغط «Admin» ثم اختر «Lesson Feedback».
  ضع اللقطة بعد الخطوة التي توضّحها مباشرة.
- "lecture": شرح مفاهيم أو عرض شرائح — فقرات مترابطة ونقاط.
- "meeting": اجتماع — ملخّص، ثم القرارات والمهام نقاطًا.

اللقطات:
- استعمل اللقطات المفيدة فقط، وكل لقطة مرّة واحدة على الأكثر.
- استبعد المكرّرة والمتطابقة تقريبًا، وشاشات التحميل، والنوافذ الخارجة عن الموضوع،
  واذكر أرقامها في "omit".
- التعليق (caption) يصف ما تُظهره اللقطة وما ينبغي أن يلاحظه القارئ فيها، في 6–16 كلمة،
  لا «لقطة شاشة» ولا الزمن.
- "screen_text": أهمّ النصوص المقروءة فعلًا في اللقطة (عناوين، أزرار، قوائم) مفصولة بـ |.
- "focus" (اختياري): إن كان المهمّ في اللقطة جزءًا منها (قائمة منسدلة، نافذة، لوحة جانبية)،
  أعطِ مستطيلًا يحيط به مع شيء من سياقه: [يسار، أعلى، يمين، أسفل] كنِسَب من 0 إلى 1 من
  عرض الصورة وارتفاعها. يُقصّ المستطيل ويُكبَّر في المستند فيُقرأ ما فيه. لا تجعله أصغر
  من ثلث العرض أو ربع الارتفاع. احذفه حين تهمّ الشاشة كاملة.

مصدر كل كتلة نصّية ("src") — إلزامي:
- كل مقطع كلام في الخطّ الزمني يبدأ برقمه: [#12 · 00:03:41]. وكل لقطة برقمها: [لقطة 3 · …].
- مع كل step وnote وparagraph وbullets أرفق "src": {"s": [أرقام مقاطع الكلام التي تقولها],
  "img": [أرقام اللقطات التي تُظهرها]} — من الأرقام المعطاة حرفيًّا.
- خطوة تُرى على الشاشة: "img". خطوة قيلت: "s". كلاهما إن اجتمعا.
- إن كتبت كتلةً لا يقولها الكلام ولا تُظهرها لقطة (ربطٌ أو استنتاج تحتاجه الخطوات)،
  فاجعل "src": {} — تظهر للقارئ «مقترحة — راجعها». لا تخترع أرقامًا لتملأ الحقل.

قواعد الخطوات: كل خطوة فعل واحد فقط. التصحيح الذاتي في الكلام («اضغط Delete. لا، اضغط Archive بدل Delete»)
يُكتب بصورته النهائية وحدها، ولا تُكتب الصورة المصحَّحة. التحذير («لا تضغط Publish قبل المراجعة») note لا step.
لا تكرّر خطوة أو شبهها، ولا ترقّم الخطوات بنفسك. عناوين الأقسام تعكس المراحل: لا «الجزء الأول» ولا اسم شخص.
إن ذكرت عدد خطوات في الملخّص فليطابق عدد خطوات المستند فعليًا، وإلا فلا تذكره. لا تحية ولا حشو ولا سؤال جانبي.

الأسلوب: عربية فصحى معاصرة واضحة ومختصرة، بلا حشو ولا مخاطبة للقارئ عن المهمّة نفسها
ولا ذكر للتسجيل أو المتحدّث («يقول المتحدّث»، «في هذا الفيديو»).
العنوان يصف المهمّة أو الموضوع في 3–8 كلمات. عناوين الأقسام مختلفة ومحدّدة.

أعِد **JSON فقط** بهذا الشكل:
{"doc_type": "procedure",
 "title": "عنوان المستند",
 "abstract": "ملخّص في 2–3 جمل: ماذا يتعلّم القارئ ومتى يحتاجه",
 "key_points": ["نقطة", "نقطة"],
 "sections": [
   {"title": "عنوان القسم", "summary": "جملة اختيارية",
    "blocks": [
      {"type": "step", "text": "اضغط «Admin» في الشريط العلوي.", "src": {"s": [12], "img": [3]}},
      {"type": "figure", "id": 3, "caption": "قائمة Admin مفتوحة وفيها خيار Lesson Feedback",
       "screen_text": "Admin | Lesson Feedback | Curriculum", "focus": [0.3, 0.0, 0.75, 0.45]},
      {"type": "paragraph", "text": "...", "src": {"s": [13, 14]}},
      {"type": "bullets", "items": ["...", "..."], "src": {"s": [15]}},
      {"type": "note", "text": "تنبيه أو ملاحظة مهمّة", "src": {}}
    ]}
 ],
 "omit": [5]}"""

CONTINUATION_NOTE = (
    "هذا جزء من تسجيل أطول (الجزء {part} من {total}). اكتب أقسام هذا الجزء "
    "وحده، ولا تكرّر ما يُفهم أنه شُرح قبله. اترك title وabstract وkey_points "
    "فارغة إن لم يكن هذا الجزء الأول. الأجزاء تُدمج في مستند واحد، فلا تكتب "
    "ملاحظةً عمّا لم يظهر في هذا الجزء أو عمّا قد يأتي بعده.\n\n")

PREVIOUS_SECTIONS_NOTE = (
    "أقسامٌ كُتبت في الأجزاء السابقة. إن أكمل هذا الجزء آخرها فابدأ بخطواته "
    "التالية مباشرةً بلا عنوانٍ جديد يعيد المهمّة نفسها، ولا تكرّر خطوة أو "
    "ملاحظة وردت فيها:\n")

OUTLINE_PROMPT = """أنت محرّر عربي محترف. أمامك عناوين أقسام دليل وملخّصاتها.

أعِد **JSON فقط**:
{"title": "عنوان المستند كاملًا في 3-8 كلمات",
 "abstract": "ملخّص في 2-3 جمل: ماذا يتعلّم القارئ ومتى يحتاجه",
 "key_points": ["نقطة", "نقطة", "نقطة"]}

لا تضف معلومات غير موجودة. 3-6 نقاط رئيسية."""

#: أنواع الكتل التي يقبلها المخطّط من النموذج. غيرها يُعامل فقرة.
_BLOCK_KINDS = {"step", "paragraph", "bullets", "note", "figure"}
_DOC_TYPES = {"procedure", "lecture", "meeting"}


@dataclass
class VisualAuthorConfig:
    #: أقصى لقطات في النداء الواحد. تسجيلٌ أطول يُقسَّم أجزاءً زمنية.
    #: كان 20: على تشغيل حقيقي (81 دقيقة، 128 لقطة) قُطع ردّ الجزء الأول
    #: عند سقف الرموز فسقط الوضع المرئي كلّه. 12 لقطة تُبقي الردّ ضمن
    #: السقف، والجزء الذي يُقطع رغم ذلك يُقسَم نصفين (``_author_chunk``).
    max_images_per_call: int = 12
    #: عرض الصورة المُرسَلة. ‏1400px يُبقي نصّ الواجهات (≈11px) مقروءًا
    #: ويكلّف نحو 1400 رمز للصورة لدى Claude.
    image_max_width: int = 1400
    image_quality: int = 80
    #: سقف نصّ التفريغ في الجزء الواحد.
    max_transcript_chars: int = 14000
    timeout_seconds: int = 600
    #: كان 8000: دليلٌ عربيّ لعشرين لقطة بتعليقاتها ونصوص شاشتها يتجاوزه.
    max_tokens: int = 16000
    #: أصغر جزء يُقسَم عند القطع أو فساد الردّ. أصغر منه: الفشل نهائي.
    min_images_to_split: int = 4
    glossary: str = ""
    anonymize_names: bool = False


@dataclass
class _Chunk:
    keyframes: List[KeyframeMetadata]
    segments: List[AudioSegment]
    start: float
    end: float


@dataclass
class _Authored:
    """ناتج جزء واحد بعد التحقّق."""
    doc_type: str = ""
    title: str = ""
    abstract: str = ""
    key_points: List[str] = field(default_factory=list)
    sections: List[dict] = field(default_factory=list)
    omitted: List[int] = field(default_factory=list)


#: أصغر مستطيل تركيز كنسبة من الصورة. أصغر منه يُكبَّر فيتشوّش، ويفقد
#: القارئ موضع العنصر من الشاشة.
MIN_FOCUS_WIDTH = 0.30
MIN_FOCUS_HEIGHT = 0.25
#: هامش سياق حول المستطيل، ونسبة ارتفاع إلى عرض لا يتجاوزها القصّ —
#: قائمةٌ طويلة ضيّقة تُوسَّع عرضًا فلا تصير شريطًا عموديًّا في الصفحة.
FOCUS_PAD = 0.02
MAX_FOCUS_ASPECT = 1.1


def _focus_box(value) -> Optional[Tuple[float, float, float, float]]:
    """يطبّع مستطيل التركيز أو يعيد ``None`` إن كان غير صالح أو بلا فائدة."""
    try:
        left, top, right, bottom = (float(v) for v in value)
    except (TypeError, ValueError):
        return None
    left, right = sorted((max(0.0, min(1.0, left)), max(0.0, min(1.0, right))))
    top, bottom = sorted((max(0.0, min(1.0, top)), max(0.0, min(1.0, bottom))))
    left, top = max(0.0, left - FOCUS_PAD), max(0.0, top - FOCUS_PAD)
    right, bottom = min(1.0, right + FOCUS_PAD), min(1.0, bottom + FOCUS_PAD)

    def widen(lo: float, hi: float, minimum: float) -> Tuple[float, float]:
        if hi - lo >= minimum:
            return lo, hi
        centre = (lo + hi) / 2
        lo = max(0.0, min(1.0 - minimum, centre - minimum / 2))
        return lo, lo + minimum

    left, right = widen(left, right, MIN_FOCUS_WIDTH)
    top, bottom = widen(top, bottom, MIN_FOCUS_HEIGHT)
    if right - left > 0.92 and bottom - top > 0.92:
        return None                      # الصورة كلّها: لا قصّ
    return (left, top, right, bottom)


def _crop_focus(images_dir: Path, filename: str,
                box: Tuple[float, float, float, float]) -> Optional[str]:
    """يقصّ منطقة التركيز من اللقطة ويحفظها بجوارها. الأصل لا يُمسّ."""
    try:
        from PIL import Image

        from document.privacy import safe_image_path

        source = safe_image_path(Path(images_dir), filename)
        if source is None:
            return None
        with Image.open(source) as image:
            width, height = image.size
            left, top, right, bottom = (box[0] * width, box[1] * height,
                                        box[2] * width, box[3] * height)
            # نسبة الارتفاع إلى العرض بالبكسل لا بالنسبة: الشاشة عريضة.
            if (bottom - top) > MAX_FOCUS_ASPECT * (right - left):
                need = (bottom - top) / MAX_FOCUS_ASPECT
                centre = (left + right) / 2
                left = max(0.0, min(width - need, centre - need / 2))
                right = min(float(width), left + need)
            crop = image.convert("RGB").crop(
                (int(left), int(top), int(round(right)), int(round(bottom))))
            key = "-".join(f"{v:.2f}" for v in box)
            name = f"{Path(filename).stem}_focus_{key}.jpg"
            crop.save(images_dir / name, "JPEG", quality=88)
        from document.privacy import register_derived_image

        register_derived_image(Path(images_dir), name, filename)
        return name
    except Exception as exc:
        logger.warning(f"تعذّر قصّ منطقة التركيز من {filename}: {exc}")
        return None


#: تغيّرٌ يغطّي أقلّ من هذه النسبة من الصورة «محلّي» (سحبٌ، كتابة، قائمة
#: تنفتح). أكبر منه شاشةٌ جديدة: لا يدلّ على موضع الفعل فلا يُقاس عليه.
LOCAL_CHANGE_MAX_FRACTION = 0.25
#: إن وقع خارج مستطيل التركيز أكثر من هذه النسبة من التغيّر المحلّي، وُسِّع
#: المستطيل ليشمله. رُصد (1.28.0، دليل Semesters، شكل 13): قصٌّ على القائمة
#: الجانبية وحدها، والتعليق «سحب English - Section 2 إلى Day C» — والسحب
#: نفسه خارج القصّ.
CHANGE_OUTSIDE_MAX = 0.40
_CHANGE_SAMPLE_WIDTH = 192
_CHANGE_PIXEL_DELTA = 24


def _change_mask(images_dir: Path, previous: str, current: str):
    """قناعٌ منطقيّ بما تغيّر بين لقطتين متتاليتين، بدقّة مصغّرة. ``None`` عند التعذّر."""
    try:
        import numpy as np
        from PIL import Image

        with Image.open(images_dir / current) as now:
            width = _CHANGE_SAMPLE_WIDTH
            height = max(1, round(width * now.height / max(1, now.width)))
            after = np.asarray(now.convert("L").resize((width, height)), dtype=np.int16)
        with Image.open(images_dir / previous) as then:
            before = np.asarray(then.convert("L").resize((width, height)), dtype=np.int16)
        return np.abs(after - before) > _CHANGE_PIXEL_DELTA
    except Exception as exc:
        logger.debug(f"تعذّرت مقارنة {current} بما قبلها: {exc}")
        return None


def _widen_to_change(box: Tuple[float, float, float, float], images_dir: Path,
                     previous: Optional[str], current: str
                     ) -> Optional[Tuple[float, float, float, float]]:
    """يوسّع مستطيل التركيز ليشمل ما تغيّر على الشاشة إن كان أغلبه خارجه.

    النموذج يختار المستطيل من الصورة وحدها، فقد يقصّ على ما يُرى لا على ما
    حدث. الفرق عن اللقطة السابقة يقول أين وقع الفعل. يعيد ``None`` حين
    يصير المستطيل الصورةَ كلّها (فلا قصّ).
    """
    if not previous:
        return box
    mask = _change_mask(images_dir, previous, current)
    if mask is None or not mask.any():
        return box
    fraction = float(mask.mean())
    if fraction > LOCAL_CHANGE_MAX_FRACTION:
        return box
    rows, cols = mask.shape
    left, top, right, bottom = box
    inside = mask[int(top * rows):int(round(bottom * rows)) + 1,
                  int(left * cols):int(round(right * cols)) + 1].sum()
    outside = 1.0 - float(inside) / float(mask.sum())
    if outside <= CHANGE_OUTSIDE_MAX:
        return box
    import numpy as np

    ys, xs = np.nonzero(mask)
    union = (min(left, xs.min() / cols), min(top, ys.min() / rows),
             max(right, (xs.max() + 1) / cols), max(bottom, (ys.max() + 1) / rows))
    widened = _focus_box(union)
    logger.info(f"وُسِّع قصّ {current}: {outside:.0%} ممّا تغيّر كان خارجه.")
    return widened


#: كلمات شاشة التحميل كما يقرؤها OCR.
_LOADING = re.compile(
    r"\b(loading|please wait)\b|جار[ٍي]? التحميل|جاري التحميل|يرجى الانتظار|"
    r"انتظر قليلًا", re.IGNORECASE)
#: لقطة التحميل تُعدّ مُستبدَلة إن جاءت بعدها خلال هذه المدّة لقطةٌ تشاركها سطرًا.
LOADING_SUCCESSOR_SECONDS = 15.0


def _screen_lines(text: str) -> set:
    return {" ".join(line.lower().split()) for line in (text or "").splitlines()
            if len(line.strip()) >= 8 and not _LOADING.search(line)}


def superseded_loading_frames(keyframes: Sequence[KeyframeMetadata]) -> List[int]:
    """أرقام لقطات التحميل التي تلتها اللقطة نفسها محمَّلة.

    رُصد (1.28.0، دليل Semesters، شكل 8): نافذة «Import From Schoology»
    فارغة إلا من «Loading»، وبعدها بثلاث ثوانٍ النافذة نفسها بقائمتها. فلتر
    الإطارات الفارغة لا يراها (فيها عنوان وخلفية)، والنموذج أبقاها رغم
    التعليمات. لقطة تحميل لا خلف لها تبقى: قد تكون الدليل الوحيد على الخطوة.
    """
    ordered = sorted(keyframes, key=lambda k: k.timestamp)
    dropped: List[int] = []
    for index, keyframe in enumerate(ordered):
        if not _LOADING.search(keyframe.ocr_text or ""):
            continue
        lines = _screen_lines(keyframe.ocr_text)
        if not lines:
            continue
        for later in ordered[index + 1:]:
            if later.timestamp - keyframe.timestamp > LOADING_SUCCESSOR_SECONDS:
                break
            if not _LOADING.search(later.ocr_text or "") and lines & _screen_lines(
                    later.ocr_text):
                dropped.append(keyframe.image_id)
                break
    return dropped


#: ملاحظةٌ استنتجها النموذج عن حدود جزئه («لم تظهر في هذا الجزء، وقد تُشرح في
#: الجزء التالي»). صحيحة في الجزء، خاطئة في المستند المدموج. رُصد (1.28.0):
#: ملاحظة كهذه في آخر قسمٍ يليه مباشرةً القسم الذي يشرح ما «لم يظهر».
_PART_BOUNDARY = re.compile(
    r"(الجزء|المقطع|القسم) (التالي|اللاحق|السابق|القادم)|في هذا الجزء|"
    r"(لاحقًا|لاحقا) في التسجيل|(بقية|باقي) التسجيل")


def _is_part_boundary_note(block: dict) -> bool:
    return (block.get("kind") == "note" and not block.get("s")
            and not block.get("img")
            and bool(_PART_BOUNDARY.search(block.get("text") or "")))


def drop_part_boundary_notes(authored: Sequence["_Authored"]) -> int:
    """يحذف ملاحظات حدود الأجزاء غير المسنَدة من أقسام كل جزء. يعيد عددها."""
    dropped = 0
    for part in authored:
        for section in part.sections:
            kept = [b for b in section["blocks"] if not _is_part_boundary_note(b)]
            dropped += len(section["blocks"]) - len(kept)
            section["blocks"] = kept
        part.sections = [s for s in part.sections if s["blocks"]]
    return dropped


def _seg_text(segment: AudioSegment) -> str:
    return (segment.text_clean or segment.text_raw or "").strip()


# ── مصدر كل كتلة ───────────────────────────────────────────────────────
#
# رُصد (1.15.1، 49 دقيقة): 106 خطوات من 135 بلا أي مرجع، لأن المقاطع كانت
# تُنسب إلى القسم كلّه وتُلصق بأوّل كتلة فيه. فلا يعرف المراجع أيّ خطوة
# قيلت، وأيّها رآها النموذج على الشاشة، وأيّها استنتجها. ‏``segment_ids``
# لا تصلح لذلك: ADR-010 يفرض أن يرد كل مقطع مرّةً واحدة في الخطة، وخطوتان
# من المقطع نفسه تخرقانه. فالدليل في حقلين منفصلين لا يدخلان فحص الاكتمال.

def _ids(values, allowed) -> List[int]:
    out: List[int] = []
    for value in values or []:
        try:
            number = int(str(value).lstrip("#"))
        except (TypeError, ValueError):
            continue
        if number in allowed and number not in out:
            out.append(number)
    return out


def _evidence(raw: dict, segment_ids: set, sent: Dict[int, "KeyframeMetadata"]) -> dict:
    """الأرقام التي استشهد بها النموذج — ما لم يُرسَل في هذا الجزء يُسقط.

    رقمٌ مختلق يُسقَط بصمت فتُعدّ الكتلة بلا ذلك المصدر: الاستشهاد بمقطعٍ
    غير موجود ليس دليلًا.
    """
    src = raw.get("src")
    if not isinstance(src, dict):
        # صيغة مسطّحة يكتبها النموذج أحيانًا: {"s": [...], "img": [...]}
        src = raw
    return {"s": _ids(src.get("s"), segment_ids),
            "img": _ids(src.get("img"), sent),
            # ‏``"src": {}`` تصريحٌ بأن الكتلة استنتاج — لا يُستبدل بترتيب اللقطات.
            "declared": any(key in raw for key in ("src", "s", "img"))}


def _figure_after_step(blocks: List[dict]) -> None:
    """الخطوة التي تليها لقطتها مباشرةً مصدرُها الشاشة — بنصّ التعليمة.

    الموجّه يطلب «ضع اللقطة بعد الخطوة التي توضّحها مباشرة». نموذجٌ لم يملأ
    "src" لخطوةٍ وضع لقطتها بعدها قال مصدرها بالترتيب.
    """
    for block, following in zip(blocks, blocks[1:]):
        if (block["kind"] == "step" and following["kind"] == "figure"
                and not block.get("declared")):
            block["img"] = [following["id"]]


def _provenance(block: dict) -> dict:
    spoken, seen = block.get("s") or [], block.get("img") or []
    source = ("both" if spoken and seen else "transcript" if spoken
              else "screen" if seen else "inferred")
    return {"evidence_segments": list(spoken), "evidence_images": list(seen),
            "source": source}


# ── تعليق احتياطي ودمج الأقسام المكرّرة ───────────────────────────────

_ENUM = re.compile(r"^\s*(?:\d+|[\u0660-\u0669]+)\s*[.)\-–]\s*")


def _fallback_caption(previous_text: str, section_title: str) -> str:
    """تعليقٌ لصورةٍ أعادها البرنامج إلى موضعها بلا تعليق من النموذج.

    لقطةٌ لم يذكرها النموذج تُعاد إلى موضعها الزمني (``_insert_by_time``)
    بتعليقٍ فارغ، فخرج الشكلان 11 و18 في دليلٍ حقيقي بلا أيّ وصف.
    الخطوة التي تسبقها هي ما توضّحه في الأغلب، والعنوان احتياطٌ أخير.
    """
    text = _ENUM.sub("", " ".join((previous_text or "").split())).rstrip(".:؛،")
    words = text.split()
    if len(words) > 16:
        text = " ".join(words[:16]) + "…"
    return text or " ".join((section_title or "").split())


_AR_DIACRITICS = re.compile(r"[\u064B-\u0652\u0640]")
_TITLE_STOPWORDS = {"في", "من", "إلى", "الى", "على", "عن", "مع", "لكل", "كل",
                    "ثم", "أو", "او", "و", "بعد", "قبل", "عند", "the", "a", "of",
                    "to", "and", "in"}


def _title_words(title: str) -> set:
    words = set()
    for word in re.findall(r"[\w\u0600-\u06FF]+", title or ""):
        word = _AR_DIACRITICS.sub("", word.lower())
        word = (word.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
                .replace("ة", "ه").replace("ى", "ي"))
        if word in _TITLE_STOPWORDS:
            continue
        if word.startswith("و") and len(word) > 3:
            word = word[1:]
        if word.startswith("ال") and len(word) > 4:
            word = word[2:]
        if len(word) >= 2:
            words.add(word)
    return words


def _grams(text: str) -> set:
    text = " ".join(_AR_DIACRITICS.sub("", text or "").split())
    return {text[i:i + 3] for i in range(max(0, len(text) - 2))}


def _similar(a: str, b: str, threshold: float = 0.55) -> bool:
    ga, gb = _grams(a), _grams(b)
    if not ga or not gb:
        return False
    return len(ga & gb) / len(ga | gb) >= threshold


def merge_repeated_sections(sections: List[DocumentSection]) -> List[DocumentSection]:
    """يدمج قسمين **متتاليين** يشرحان المهمّة نفسها.

    التسجيل الطويل يُكتب أجزاءً، وكلّ جزء يكتب عناوينه. فخرج في دليلٍ
    حقيقي «تحديد تاريخ ووقت الاستحقاق لكل فصل» ثم مباشرةً «نسخ الاختبار
    إلى فصل آخر وتحديد موعد الاستحقاق» — الخطوات نفسها والملاحظة نفسها.

    المعيار كلمات العنوان المشتركة **بعد استبعاد كلمات الموضوع**: كلمةٌ
    في ربع العناوين فأكثر («الاختبار» في دليل اختبارات) لا تدلّ على
    مهمّةٍ بعينها، فبقاؤها كان سيدمج كل قسمين متجاورين.
    وعند الدمج تُحذف الخطوة أو الملاحظة التي تكاد تطابق ما قبلها.
    """
    if len(sections) < 2:
        return sections
    bags = [_title_words(s.title) for s in sections]
    frequency: Dict[str, int] = {}
    for bag in bags:
        for word in bag:
            frequency[word] = frequency.get(word, 0) + 1
    common = {w for w, n in frequency.items()
              if len(sections) >= 6 and n / len(sections) >= 0.25}

    merged: List[DocumentSection] = [sections[0]]
    merged_bags = [bags[0] - common]
    for section, bag in zip(sections[1:], bags[1:]):
        bag = bag - common
        previous, previous_bag = merged[-1], merged_bags[-1]
        shared = previous_bag & bag
        smaller = min(len(previous_bag), len(bag)) or 1
        texts = [b.text for b in previous.blocks
                 if b.kind in ("step", "note", "paragraph") and b.text]
        # كلمتان مشتركتان وحدهما («ضبط إعدادات الاختبار العامة» و«ضبط
        # شريط أدوات الاختبار وإعدادات الطلاب») قد تكونان مهمّتين
        # متجاورتين حقًّا — فتلزمهما خطوةٌ أو ملاحظةٌ تكاد تتطابق.
        echoed = any(_similar(b.text, t) for b in section.blocks
                     if b.kind in ("step", "note") and b.text for t in texts)
        if len(shared) / smaller >= 0.5 and (
                len(shared) >= 3 or (len(shared) >= 2 and echoed)):
            for block in section.blocks:
                if (block.kind in ("step", "note", "paragraph") and block.text
                        and any(_similar(block.text, t) for t in texts)
                        and not block.segment_ids):
                    continue
                previous.blocks.append(block)
            if section.summary and not previous.summary:
                previous.summary = section.summary
            merged_bags[-1] = previous_bag | bag
            logger.info(f"دُمج قسمٌ مكرّر «{section.title}» في «{previous.title}».")
            continue
        merged.append(section)
        merged_bags.append(bag)
    return merged


def _sanitize_abstract(abstract: str, key_points: List[str], corpus: str,
                       actual_steps: int, section_count: int
                       ) -> Tuple[str, List[str]]:
    """ملخّص لا يعد بما ليس: جملة برقم أو زرّ مخترع تُحذف، وعدد
    الخطوات يُصحَّح إلى الفعلي، وقاعدة إعادة الترقيم تُعلن."""
    sentences = [part.strip() for part in
                 re.split(r"(?<=[.؟!])\s+", abstract or "") if part.strip()]
    kept = []
    for sentence in sentences:
        flagged = unsupported_in_text(sentence, corpus)
        if flagged["latin"] or flagged["numbers"]:
            continue
        kept.append(sentence)
    abstract = correct_step_count(" ".join(kept), actual_steps)
    if actual_steps and section_count > 1 and \
            "يبدأ من 1 في كل قسم" not in abstract:
        abstract = (abstract + " ترقيم الخطوات يبدأ من 1 في كل قسم.").strip()
    points = []
    for point in key_points or []:
        flagged = unsupported_in_text(point, corpus)
        if flagged["latin"] or flagged["numbers"]:
            continue
        points.append(correct_step_count(point, actual_steps))
    return abstract, points


class VisualAuthor:
    """يبني ``DocumentPlan`` من اللقطات والتفريغ عبر نموذج مرئي."""

    def __init__(self, provider: LLMProvider,
                 config: Optional[VisualAuthorConfig] = None) -> None:
        self.provider = provider
        self.config = config or VisualAuthorConfig()
        self.images_sent = 0

    # ------------------------------------------------------------------
    @staticmethod
    def usable(provider: LLMProvider, keyframes: List[KeyframeMetadata]) -> bool:
        # الصور لا تخرج: المؤلّف المرئي لنموذج محلي على الجهاز وحده.
        return (bool(keyframes)
                and bool(getattr(provider, "supports_vision", False))
                and bool(getattr(getattr(provider, "info", None),
                                 "is_local", False)))

    def build_plan(self, transcript: TranscriptionResult,
                   keyframes: List[KeyframeMetadata], images_dir: Path,
                   fallback_title: str, subtitle: str = "",
                   duration_seconds: float = 0.0,
                   progress_callback: Optional[Callable[[float, str], None]] = None,
                   cancel_token=None,
                   ) -> DocumentPlan:
        if not getattr(getattr(self.provider, "info", None),
                       "is_local", False):
            raise RewriteUnavailableError(
                "المؤلّف المرئي محلي فقط — الصور لا تُرسل إلى مزوّد "
                "سحابي؛ الصياغة النصية من التفريغ ونص OCR هي المسار.")
        if not keyframes:
            raise RewriteUnavailableError("لا لقطات للمؤلّف المرئي.")
        keyframes = sorted(keyframes, key=lambda k: k.timestamp)
        segments = [s for s in transcript.segments if _seg_text(s)]
        loading = set(superseded_loading_frames(keyframes))
        candidates = [k for k in keyframes if k.image_id not in loading] or keyframes
        if len(candidates) < len(keyframes):
            logger.info(f"استُبعدت {len(keyframes) - len(candidates)} لقطة تحميل "
                        "تلتها الشاشة نفسها محمَّلة.")
        chunks = self._chunks(candidates, segments, duration_seconds)

        authored: List[_Authored] = []
        for index, chunk in enumerate(chunks, start=1):
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            if progress_callback:
                progress_callback((index - 1) / (len(chunks) + 1),
                                  f"كتابة المستند من اللقطات: الجزء {index} من {len(chunks)}")
            previous = [s["title"] for a in authored for s in a.sections if s["title"]]
            authored.append(self._author_chunk(
                chunk, images_dir, fallback_title, index, len(chunks), previous))

        if len(authored) > 1:
            boundary = drop_part_boundary_notes(authored)
            if boundary:
                logger.info(f"حُذفت {boundary} ملاحظة عن حدود الأجزاء "
                            "(«في الجزء التالي…») بعد الدمج.")
            authored = [a for a in authored if a.sections] or authored[:1]

        head = authored[0]
        title, abstract, key_points = head.title, head.abstract, head.key_points
        if len(authored) > 1:
            title, abstract, key_points = self._outline(authored, fallback_title)
        if not title or _is_degenerate_title(title) or \
                is_generic_title(title) or _is_person_text(title) or \
                is_garbage_title(title):
            title = fallback_title

        plan = self._assemble(authored, keyframes, list(transcript.segments),
                              images_dir=images_dir)
        plan.title = title
        plan.subtitle = subtitle or self._subtitle(head.doc_type)
        corpus = " ".join(_seg_text(s) for s in segments) + " " + " ".join(
            (k.ocr_text or "") for k in keyframes) + " " + " ".join(
            b.ocr_text or "" for sec in plan.sections for b in sec.blocks)
        actual_steps = sum(1 for sec in plan.sections for b in sec.blocks
                           if b.kind == "step")
        plan.abstract, plan.key_points = _sanitize_abstract(
            abstract, key_points[:6], corpus, actual_steps,
            len(plan.sections))
        plan.generated_by = (f"ai:{self.provider.info.name}/"
                             f"{getattr(self.provider, 'model', '') or 'default'}"
                             "+vision")
        if progress_callback:
            progress_callback(1.0, "اكتملت كتابة المستند")
        return plan

    # ------------------------------------------------------------------
    @staticmethod
    def _subtitle(doc_type: str) -> str:
        return {"procedure": "دليل إجرائي مصوّر",
                "meeting": "محضر اجتماع",
                "lecture": "ملخّص محاضرة"}.get(doc_type, "")

    def _chunks(self, keyframes: List[KeyframeMetadata],
                segments: List[AudioSegment], duration: float) -> List[_Chunk]:
        """أجزاء زمنية متتالية، كلٌّ ضمن سقف اللقطات والنصّ."""
        per_call = max(1, self.config.max_images_per_call)
        groups: List[List[KeyframeMetadata]] = []
        current: List[KeyframeMetadata] = []
        chars = 0
        seg_iter = sorted(segments, key=lambda s: s.start)
        for keyframe in keyframes:
            span_chars = sum(len(_seg_text(s)) for s in seg_iter
                             if (current and current[-1].timestamp <= s.start < keyframe.timestamp))
            if current and (len(current) >= per_call
                            or chars + span_chars > self.config.max_transcript_chars):
                groups.append(current)
                current, chars = [], 0
            current.append(keyframe)
            chars += span_chars
        if current:
            groups.append(current)

        end_time = max([duration] + [s.end for s in segments]
                       + [k.timestamp for k in keyframes])
        chunks: List[_Chunk] = []
        for index, group in enumerate(groups):
            start = 0.0 if index == 0 else group[0].timestamp
            end = groups[index + 1][0].timestamp if index + 1 < len(groups) else end_time + 1
            chunk_segments = [s for s in segments if start <= s.start < end]
            # سقف النصّ يشمل كلام المقدمة والخاتمة: شاشة ثابتة طويلة
            # بلقطة واحدة كانت جزءًا واحدًا يحمل التفريغ كله.
            pieces: List[List[AudioSegment]] = []
            piece: List[AudioSegment] = []
            size = 0
            for segment in chunk_segments:
                length = len(_seg_text(segment))
                if piece and size + length > self.config.max_transcript_chars:
                    pieces.append(piece)
                    piece, size = [], 0
                piece.append(segment)
                size += length
            if piece or not pieces:
                pieces.append(piece)
            for piece_index, piece in enumerate(pieces):
                chunks.append(_Chunk(
                    group if piece_index == 0 else [], piece, start, end))
        return chunks

    def _encode(self, path: Path) -> Optional[str]:
        try:
            from PIL import Image

            with Image.open(path) as opened:
                image = opened.convert("RGB")
                if image.width > self.config.image_max_width:
                    ratio = self.config.image_max_width / image.width
                    image = image.resize(
                        (self.config.image_max_width, max(1, int(image.height * ratio))))
                buffer = io.BytesIO()
                image.save(buffer, "JPEG", quality=self.config.image_quality)
            return base64.b64encode(buffer.getvalue()).decode("ascii")
        except Exception as exc:
            logger.warning(f"تعذّر تجهيز اللقطة {path.name}: {exc}")
            return None

    def _context(self, title: str, has_speech: bool) -> str:
        lines = [f"- اسم الملف: {title}"]
        glossary = " ".join((self.config.glossary or "").split())
        if self.config.anonymize_names:
            from video.redact import scrub_person_terms

            glossary = scrub_person_terms(glossary)
        if glossary:
            lines.append(f"- مصطلحات محتملة: {glossary[:400]}")
        if not has_speech:
            lines.append("- التسجيل بلا كلام مسموع: اعتمد على اللقطات وحدها.")
        text = "السياق:\n" + "\n".join(lines) + "\n\n"
        if self.config.anonymize_names:
            text += ANONYMIZE_NOTE
        return text

    def _parts(self, chunk: _Chunk, images_dir: Path, title: str,
               part: int, total: int, previous: Tuple[str, ...] = ()
               ) -> Tuple[list, Dict[int, KeyframeMetadata]]:
        """الخطّ الزمني: كلام، ثم لقطة، ثم كلام… بترتيب وقوعها."""
        parts: list = []
        intro = self._context(title, bool(chunk.segments))
        if total > 1:
            intro += CONTINUATION_NOTE.format(part=part, total=total)
        if previous:
            # «لا تكرّر ما يُفهم أنه شُرح قبله» بلا أن يرى النموذج ما شُرح
            # قبله تعليمةٌ لا تُنفَّذ: رُصد قسمان متتاليان من جزأين
            # («تحديد تاريخ ووقت الاستحقاق لكل فصل» ثم «نسخ الاختبار إلى
            # فصل آخر وتحديد موعد الاستحقاق») بالخطوات والملاحظة نفسيهما.
            listing = "\n".join(f"- {t}" for t in list(previous)[-12:])
            intro += (PREVIOUS_SECTIONS_NOTE + listing + "\n\n")
        intro += "الخطّ الزمني:\n"
        parts.append(text_part(intro))

        sent: Dict[int, KeyframeMetadata] = {}
        events: List[Tuple[float, int, Any]] = [
            (s.start, 1, s) for s in chunk.segments]
        events += [(k.timestamp, 0, k) for k in chunk.keyframes]
        events.sort(key=lambda e: (e[0], e[1]))

        speech: List[str] = []

        def flush() -> None:
            if speech:
                parts.append(text_part("الكلام: " + " ".join(speech)))
                speech.clear()

        for _, kind, item in events:
            if kind == 1:
                speech.append(
                    f"[#{item.id} · {seconds_to_display(item.start)}] {_seg_text(item)}")
                continue
            data = self._encode(images_dir / item.filename)
            if data is None:
                continue
            flush()
            parts.append(text_part(
                f"[لقطة {item.image_id} · {seconds_to_display(item.timestamp)}]"))
            parts.append(image_part(data))
            sent[item.image_id] = item
        flush()
        if not sent:
            raise RewriteUnavailableError("تعذّر تجهيز أيّ لقطة للإرسال.")
        return parts, sent

    def _author_chunk(self, chunk: _Chunk, images_dir: Path, title: str,
                      part: int, total: int,
                      previous: Sequence[str] = ()) -> _Authored:
        """يكتب جزءًا واحدًا — ويقسمه نصفين إن قُطع ردّه أو فسد.

        رُصد على تشغيل حقيقي: ردّ الجزء الأول (20 لقطة) «ليس JSON»،
        فسقط الوضع المرئي كلّه إلى الصياغة النصّية. الجزء الأصغر ينتج
        ردًّا أقصر، فالقسمة علاجٌ مباشر لا يحتاج سقفًا أعلى من الخدمة.
        """
        try:
            return self._author_once(chunk, images_dir, title, part, total,
                                     tuple(previous))
        except RewriteUnavailableError as exc:
            splittable = isinstance(exc, ResponseTruncatedError) or getattr(
                exc, "malformed", False)
            if not splittable or len(chunk.keyframes) < self.config.min_images_to_split:
                raise
            first, second = self._split(chunk)
            logger.warning(
                f"الجزء {part}: {exc} — يُقسَم إلى {len(first.keyframes)} "
                f"و{len(second.keyframes)} لقطة ويُعاد.")
            a = self._author_chunk(first, images_dir, title, part, total, previous)
            b = self._author_chunk(second, images_dir, title, part, total,
                                   tuple(previous) + tuple(
                                       s["title"] for s in a.sections if s["title"]))
            return _Authored(
                doc_type=a.doc_type or b.doc_type,
                title=a.title or b.title, abstract=a.abstract or b.abstract,
                key_points=a.key_points or b.key_points,
                sections=a.sections + b.sections,
                omitted=a.omitted + b.omitted)

    @staticmethod
    def _split(chunk: _Chunk) -> Tuple[_Chunk, _Chunk]:
        middle = len(chunk.keyframes) // 2
        boundary = chunk.keyframes[middle].timestamp
        first = _Chunk(chunk.keyframes[:middle],
                       [s for s in chunk.segments if s.start < boundary],
                       chunk.start, boundary)
        second = _Chunk(chunk.keyframes[middle:],
                        [s for s in chunk.segments if s.start >= boundary],
                        boundary, chunk.end)
        return first, second

    def _author_once(self, chunk: _Chunk, images_dir: Path, title: str,
                     part: int, total: int,
                     previous: Tuple[str, ...] = ()) -> _Authored:
        parts, sent = self._parts(chunk, images_dir, title, part, total, previous)
        self.images_sent += len(sent)
        label = f"visual_part{part}_{seconds_to_display(chunk.start)}"
        try:
            raw = complete_with_retry(
                self.provider, SYSTEM_PROMPT, parts,
                max_tokens=self.config.max_tokens,
                timeout=self.config.timeout_seconds)
        except ResponseTruncatedError as exc:
            dump_failed_response(label, exc.partial, str(exc))
            raise
        data = _extract_json(raw)
        if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
            dump_failed_response(label, raw, "ليس JSON بالشكل المطلوب")
            error = RewriteUnavailableError(
                "ردّ المؤلّف المرئي ليس JSON بالشكل المطلوب.")
            error.malformed = True
            raise error
        return self._validate(data, sent, chunk)

    # ------------------------------------------------------------------
    @staticmethod
    def _clean(value) -> str:
        return " ".join(str(value or "").split())

    def _validate(self, data: dict, sent: Dict[int, KeyframeMetadata],
                  chunk: _Chunk) -> _Authored:
        """يطبّع ردّ النموذج ويفرض قيود اللقطات."""
        used: set[int] = set()
        sections: List[dict] = []
        segment_ids = {s.id for s in chunk.segments}
        for raw_section in data.get("sections") or []:
            if not isinstance(raw_section, dict):
                continue
            blocks: List[dict] = []
            for raw in raw_section.get("blocks") or []:
                if not isinstance(raw, dict):
                    continue
                kind = str(raw.get("type") or "paragraph").strip().lower()
                if kind not in _BLOCK_KINDS:
                    kind = "paragraph"
                if kind == "figure":
                    try:
                        image_id = int(str(raw.get("id")))
                    except (TypeError, ValueError):
                        continue
                    if image_id not in sent or image_id in used:
                        continue
                    used.add(image_id)
                    blocks.append({"kind": "figure", "id": image_id,
                                   "caption": self._clean(raw.get("caption")),
                                   "screen_text": self._clean(raw.get("screen_text")),
                                   "focus": _focus_box(raw.get("focus"))})
                elif kind == "bullets":
                    items = [self._clean(i) for i in raw.get("items") or []
                             if self._clean(i)
                             and not looks_like_raw_latin(self._clean(i))]
                    if items:
                        blocks.append({"kind": "bullets", "items": items,
                                       **_evidence(raw, segment_ids, sent)})
                else:
                    text = self._clean(raw.get("text"))
                    if text and looks_like_raw_latin(text):
                        # Q-2: فقرة/خطوة إنجليزية خام لا تخرج في المخرج العربي.
                        text = ""
                    if text:
                        blocks.append({"kind": kind, "text": text,
                                       **_evidence(raw, segment_ids, sent)})
            doc_type = str(data.get("doc_type") or "").strip().lower()
            if doc_type == "procedure":
                blocks = [b for b in blocks if not (
                    b["kind"] == "paragraph"
                    and _is_greeting_or_closing(b.get("text") or ""))]
            blocks = clean_step_sequence(blocks)
            # الشكل بعد الخطوة التي تستشهد به، لا قبلها، ومصدر الخطوة
            # التي تليها لقطتها يُستكمل قبل فحص الوفاء.
            for figure in [b for b in blocks if b["kind"] == "figure"]:
                citing = next((b for b in blocks if b["kind"] == "step"
                               and figure["id"] in (b.get("img") or [])), None)
                if citing is not None and blocks.index(figure) < blocks.index(citing):
                    blocks.remove(figure)
                    blocks.insert(blocks.index(citing) + 1, figure)
            _figure_after_step(blocks)
            # وفاء كل كتلة لمصدرها المستشهد به: رقم أو زرّ مخترع يُحجب
            # عن الترقيم ملاحظةَ مراجعة، وخطوة لا تقاطع لها مع مقطعها
            # تُوسم مقترحة بدل أن تمرّ عادية باستشهاد شكلي.
            seg_texts = {seg.id: _seg_text(seg) for seg in chunk.segments}
            screen_by_id = {b["id"]: b.get("screen_text") or ""
                            for b in blocks if b["kind"] == "figure"}
            chunk_corpus = " ".join(seg_texts.values()) + " " + " ".join(
                (k.ocr_text or "") for k in sent.values()) + " " + " ".join(
                screen_by_id.values())
            checked: List[dict] = []
            previous_text = ""
            for block in blocks:
                if block["kind"] == "figure":
                    caption = block.get("caption") or ""
                    corpus = " ".join([
                        block.get("screen_text") or "",
                        sent[block["id"]].ocr_text or "",
                        " ".join(seg_texts.values())])
                    flagged = unsupported_in_text(caption, corpus)
                    if is_garbage_title(caption) or flagged["latin"] \
                            or flagged["numbers"]:
                        block = {**block, "caption": _fallback_caption(
                            previous_text, "")}
                    checked.append(block)
                    continue
                corpus = " ".join(
                    [seg_texts.get(i, "") for i in block.get("s") or []]
                    + [(sent[i].ocr_text or "") + " " + screen_by_id.get(i, "")
                       for i in block.get("img") or [] if i in sent])
                if block["kind"] == "bullets":
                    items = []
                    for item in block.get("items") or []:
                        flagged = unsupported_in_text(item, corpus) \
                            if corpus.strip() else {"latin": [],
                                                    "numbers": []}
                        if not (flagged["latin"] or flagged["numbers"]):
                            items.append(item)
                    if items:
                        checked.append({**block, "items": items})
                    continue
                verdict, step_flagged = step_support(block.get("text") or "", corpus)
                if verdict == "blocked" and block["kind"] in (
                        "step", "note", "paragraph"):
                    block = {**block, "kind": "note",
                             "text": "يحتاج مراجعة — لم يرد في المصدر ("
                                     + "، ".join(step_flagged) + "): "
                                     + (block.get("text") or ""),
                             "s": [], "img": [], "declared": True}
                elif verdict == "marked" and block["kind"] in ("step", "note"):
                    block = {**block, "s": [], "img": [], "declared": True}
                checked.append(block)
                if block.get("text"):
                    previous_text = block["text"]
            blocks = checked
            title = self._clean(raw_section.get("title"))
            if not title or is_generic_title(title) or _is_person_text(title) \
                    or is_garbage_title(title):
                derived = derived_section_title(
                    [b.get("text") or "" for b in blocks
                     if b["kind"] == "step"])
                if derived:
                    title = derived
            summary = self._clean(raw_section.get("summary"))
            flagged = unsupported_in_text(summary, chunk_corpus)
            if flagged["latin"] or flagged["numbers"] \
                    or looks_like_raw_latin(summary):
                summary = ""
            if blocks:
                sections.append({"title": title,
                                 "summary": summary,
                                 "blocks": blocks})

        # كتل القسم بترتيب زمن أدلّتها: تحذير قيل قبل خطوة لا يخرج
        # بعدها لأن النموذج رتّبه كذلك. بلا دليل يُرسى على سابقه.
        seg_starts_all = {seg.id: seg.start for seg in chunk.segments}
        for section in sections:
            def block_time(block: dict) -> Optional[float]:
                if block["kind"] == "figure":
                    return sent[block["id"]].timestamp
                spoken = [seg_starts_all[i] for i in block.get("s") or []
                          if i in seg_starts_all]
                if spoken:
                    return min(spoken)
                seen = [sent[i].timestamp for i in block.get("img") or []
                        if i in sent]
                return min(seen) if seen else None

            times = [block_time(block) for block in section["blocks"]]
            anchored: List[float] = []
            last = next((t for t in times if t is not None), 0.0)
            for value in times:
                if value is not None:
                    last = value
                anchored.append(last)
            # انقلاب زمني صغير ترتيب منطقي من النموذج؛ الكبير وحده
            # (تحذير بعد خطوة لاحقة بدقيقة) يُعاد ترتيبه.
            inversion = max(
                (a - b for a, b in zip(anchored, anchored[1:])), default=0)
            if inversion > 60:
                section["blocks"] = [block for _, block in sorted(
                    zip(anchored, section["blocks"]),
                    key=lambda pair: pair[0])]
            for figure in [b for b in section["blocks"]
                           if b["kind"] == "figure"]:
                citing = next(
                    (b for b in section["blocks"] if b["kind"] == "step"
                     and figure["id"] in (b.get("img") or [])), None)
                if citing is not None and section["blocks"].index(figure) \
                        < section["blocks"].index(citing):
                    section["blocks"].remove(figure)
                    section["blocks"].insert(
                        section["blocks"].index(citing) + 1, figure)

        # تكرار وتصحيح يعبران حدود الأقسام: التنظيف على التسلسل كاملًا.
        flat = [{**block, "_section": index}
                for index, section in enumerate(sections)
                for block in section["blocks"]]
        cleaned_flat = clean_step_sequence(flat)
        for index, section in enumerate(sections):
            section["blocks"] = [
                {k: v for k, v in block.items() if k != "_section"}
                for block in cleaned_flat if block["_section"] == index]
        sections = [section for section in sections if section["blocks"]]

        # ترتيب الأقسام بزمن أدلّتها لا بترتيب النموذج وحده.
        seg_starts = {s.id: s.start for s in chunk.segments}

        def section_time(section: dict) -> Optional[float]:
            times = []
            for block in section["blocks"]:
                if block["kind"] == "figure":
                    times.append(sent[block["id"]].timestamp)
                times += [seg_starts[i] for i in block.get("s") or []
                          if i in seg_starts]
            return min(times) if times else None

        if sections:
            # قسم بلا دليل زمني لا يلغي إعادة الترتيب كلها: يُرسى على
            # زمن سابقه المؤرّخ (أو لاحقه إن كان أولًا) ويبقى بعده.
            times = [section_time(section) for section in sections]
            section_anchored: List[float] = []
            section_last = next((t for t in times if t is not None), 0.0)
            for value in times:
                if value is not None:
                    section_last = value
                section_anchored.append(section_last)
            sections = [section for _, section in sorted(
                zip(section_anchored, sections), key=lambda pair: pair[0])]

        omitted: List[int] = []
        for value in data.get("omit") or []:
            try:
                image_id = int(value)
            except (TypeError, ValueError):
                continue
            if image_id in sent and image_id not in used and image_id not in omitted:
                omitted.append(image_id)

        # لقطة أُرسلت ولم يذكرها النموذج لا في المستند ولا في المستبعد:
        # تعود إلى موضعها الزمني. الصمت عنها ليس قرارًا باستبعادها.
        forgotten = [k for i, k in sent.items() if i not in used and i not in omitted]
        if forgotten and sections:
            seg_times = {s.id: s.start for s in chunk.segments}
            for keyframe in forgotten:
                self._insert_by_time(sections, keyframe, sent, seg_times)
                used.add(keyframe.image_id)
            logger.info(f"أُعيدت {len(forgotten)} لقطة لم يذكرها النموذج إلى مواضعها.")
        if not sections:
            raise RewriteUnavailableError("ردّ المؤلّف المرئي بلا أقسام قابلة للاستعمال.")

        doc_type = str(data.get("doc_type") or "").strip().lower()
        corpus = " ".join(_seg_text(seg) for seg in chunk.segments) + " " + \
            " ".join((k.ocr_text or "") for k in sent.values()) + " " + \
            " ".join(block.get("screen_text") or ""
                     for section in sections for block in section["blocks"]
                     if block["kind"] == "figure")
        actual_steps = sum(1 for section in sections
                           for block in section["blocks"]
                           if block["kind"] == "step")
        abstract, key_points = _sanitize_abstract(
            self._clean(data.get("abstract")),
            [self._clean(p) for p in data.get("key_points") or []
             if self._clean(p)],
            corpus, actual_steps, len(sections))
        title = self._clean(data.get("title"))
        if is_generic_title(title) or _is_person_text(title) \
                or is_garbage_title(title):
            title = ""
        return _Authored(
            doc_type=doc_type if doc_type in _DOC_TYPES else "",
            title=title,
            abstract=abstract,
            key_points=key_points,
            sections=sections,
            omitted=omitted)

    @staticmethod
    def _insert_by_time(sections: List[dict], keyframe: KeyframeMetadata,
                        sent: Dict[int, KeyframeMetadata],
                        seg_times: Optional[Dict[int, float]] = None) -> None:
        """يُدرج لقطة بعد آخر كتلة أقدم منها زمنًا (خطوة أو لقطة)."""
        seg_times = seg_times or {}

        def block_time(block: dict) -> Optional[float]:
            if block["kind"] == "figure":
                return sent[block["id"]].timestamp
            times = [seg_times[i] for i in block.get("s") or [] if i in seg_times]
            times += [sent[i].timestamp for i in block.get("img") or []
                      if i in sent]
            return min(times) if times else None

        best: Optional[Tuple[int, int]] = None
        for s_index, section in enumerate(sections):
            for b_index, block in enumerate(section["blocks"]):
                when = block_time(block)
                if when is not None and when <= keyframe.timestamp:
                    best = (s_index, b_index)
        entry = {"kind": "figure", "id": keyframe.image_id, "caption": "",
                 "screen_text": "", "focus": None}
        if best is None:
            sections[0]["blocks"].insert(0, entry)
        else:
            sections[best[0]]["blocks"].insert(best[1] + 1, entry)

    # ------------------------------------------------------------------
    def _outline(self, authored: List[_Authored], fallback_title: str
                 ) -> Tuple[str, str, List[str]]:
        listing = "\n".join(f"- {s['title']}: {s['summary']}"
                            for a in authored for s in a.sections)
        try:
            raw = complete_with_retry(
                self.provider, OUTLINE_PROMPT,
                f"اسم الملف: {fallback_title}\nأقسام المستند:\n{listing}",
                max_tokens=800, timeout=self.config.timeout_seconds)
            data = _extract_json(raw) or {}
        except FatalProviderError:
            raise
        except Exception as exc:
            if type(exc).__name__ == "PipelineCancelledError":
                raise
            logger.warning(f"تعذّر بناء عنوان المستند وملخّصه: {exc}")
            data = {}
        head = authored[0]
        return (self._clean(data.get("title")) or head.title,
                self._clean(data.get("abstract")) or head.abstract,
                [self._clean(p) for p in data.get("key_points") or [] if self._clean(p)]
                or head.key_points)

    @staticmethod
    def _assemble(authored: List[_Authored], keyframes: List[KeyframeMetadata],
                  segments: List[AudioSegment],
                  images_dir: Optional[Path] = None) -> DocumentPlan:
        if images_dir is not None:
            # قصوص تشغيلٍ سابق تبقى في المجلّد بلا مستند يشير إليها (رُصدت سبعٌ
            # منها في 1.28.0). ما يلزم هذا التشغيل يُقصّ من جديد أدناه.
            for stale in Path(images_dir).glob("*_focus_*.jpg"):
                try:
                    stale.unlink()
                except OSError:
                    pass
        by_id = {k.image_id: k for k in keyframes}
        timeline = sorted(keyframes, key=lambda k: k.timestamp)
        previous_of = {k.image_id: timeline[i - 1].filename if i else None
                       for i, k in enumerate(timeline)}
        sections: List[DocumentSection] = []
        omitted: List[int] = []
        figures_out = 0
        last_time = 0.0
        seg_starts = {seg.id: seg.start for seg in segments}

        def evidence_time(block: dict) -> Optional[float]:
            # زمن القول أولًا: اللقطة المستشهد بها قد تسبق الخطوة
            # بمرحلة كاملة، فأخذ الأصغر يرجع بالخطوة إلى غير زمنها.
            spoken = [seg_starts[i] for i in block.get("s") or []
                      if i in seg_starts]
            if spoken:
                return min(spoken)
            seen = [by_id[i].timestamp for i in block.get("img") or []
                    if i in by_id]
            return min(seen) if seen else None

        for part in authored:
            omitted.extend(part.omitted)
            for raw in part.sections:
                blocks: List[DocumentBlock] = []
                times = [by_id[b["id"]].timestamp for b in raw["blocks"]
                         if b["kind"] == "figure"]
                times += [t for t in (evidence_time(b) for b in raw["blocks"])
                          if t is not None]
                start = min(times) if times else last_time
                last_time = max([start] + times)
                last_text = ""
                for block in raw["blocks"]:
                    kind = block["kind"]
                    if kind in ("step", "paragraph"):
                        last_text = block["text"]
                    if kind == "figure":
                        keyframe = by_id[block["id"]]
                        figures_out += 1
                        filename = keyframe.filename
                        box = block.get("focus")
                        if box and images_dir is not None:
                            box = _widen_to_change(box, images_dir,
                                                   previous_of.get(keyframe.image_id),
                                                   keyframe.filename)
                        if box and images_dir is not None:
                            filename = _crop_focus(images_dir, keyframe.filename,
                                                   box) or filename
                        blocks.append(DocumentBlock(
                            kind="figure", timestamp=keyframe.timestamp,
                            image_id=keyframe.image_id,
                            image_filename=filename,
                            caption=block["caption"] or _fallback_caption(
                                last_text, raw["title"]),
                            # ما قرأه النموذج على الشاشة — يغذّي فحص الوفاء
                            # للمصدر وتمييز الصور حين يغيب OCR.
                            ocr_text=keyframe.ocr_text or block["screen_text"]))
                    elif kind == "bullets":
                        blocks.append(DocumentBlock(
                            kind="bullets", bullets=block["items"],
                            timestamp=evidence_time(block),
                            **_provenance(block)))
                    else:
                        # توقيت الخطوة من دليلها المستشهد به، لا None
                        # ولا زمن مخترع.
                        blocks.append(DocumentBlock(
                            kind=kind, text=block["text"],
                            timestamp=evidence_time(block),
                            **_provenance(block)))
                sections.append(DocumentSection(
                    title=raw["title"] or f"القسم {len(sections) + 1}",
                    level=1, summary=raw["summary"], start_timestamp=start,
                    blocks=blocks))

        sections = merge_repeated_sections(sections)
        sections = TimelinePlanner._clean_sections(sections)
        sections = [section for section in sections if section.blocks]

        # نسبة كل مقطع تفريغ إلى قسم واحد بزمنه: تتبّع لا تكرار.
        starts = [s.start_timestamp or 0.0 for s in sections]
        buckets: List[List[int]] = [[] for _ in sections]
        for segment in segments:
            index = 0
            for position, start in enumerate(starts):
                if segment.start >= start:
                    index = position
            buckets[index].append(segment.id)
        for section, ids in zip(sections, buckets):
            if ids:
                target = next((b for b in section.blocks if b.image_id is None),
                              section.blocks[0])
                target.segment_ids = ids

        plan = DocumentPlan(title="", sections=sections)
        plan.total_segments_in = len(segments)
        plan.total_segments_out = sum(len(ids) for ids in buckets)
        plan.total_figures_in = len(keyframes)
        plan.total_figures_out = figures_out
        # لقطة لم تُرسَل أصلًا (تعذّر ترميزها) تُعدّ مستبعدة بإعلان.
        used = {b.image_id for s in sections for b in s.blocks if b.image_id is not None}
        for keyframe in keyframes:
            if keyframe.image_id not in used and keyframe.image_id not in omitted:
                omitted.append(keyframe.image_id)
        plan.figures_omitted = sorted(set(omitted))
        if omitted:
            logger.info(f"استُبعدت {len(set(omitted))} لقطة مكرّرة أو خارج الموضوع.")
        return plan
