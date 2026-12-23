"""فصول الفيديو — أرخص مخرج في الحزمة وأكثرها إهمالًا.

المُخطِّط يعرف أصلًا أين يبدأ كل قسم (``DocumentSection.start_timestamp``).
لصق هذه القائمة في وصف الفيديو على يوتيوب أو مكتبة المدرسة يحوّل شريط
التقدّم إلى فهرس قابل للنقر — وهي أول ما يستعمله الطالب عمليًّا حين
يعود للمراجعة.

**القواعد ليست تجميلية.** يوتيوب يرفض قائمة الفصول **كلّها** — لا
يتجاهل المخالف منها وحده — إن اختلّ أيٌّ من ثلاثة شروط: أوّل فصل عند
``00:00`` بالضبط، وثلاثة فصول على الأقل، وكل فصل عشر ثوانٍ فأكثر.
ولذلك تُفرض هنا لا تُترك للحظّ: أول فصل يُزاح إلى الصفر، والفصول
القصيرة تُدمج فيما قبلها، وقائمة تعجز عن بلوغ ثلاثة تُلغى صراحةً بدل
كتابة ملفٍّ يرفضه الموقع بلا سبب ظاهر.

**الحكم على الطابع المطبوع لا على التوقيت الخام.** يوتيوب يرى الثواني
الصحيحة المكتوبة في الوصف، فالدمج والقصّ يُحسبان بعد التقريب: فصل
يبدأ عند 89.6 من فيديو مدته 99.6 يُطبع ``1:30`` فيصير طوله كما يراه
يوتيوب 9.6 ثوانٍ ويُرفض، رغم أن الفرق الخام عشرة بالضبط. وبالمقابل
9.6 تُطبع ``0:10`` فهي فصل صالح لا يُدمج.

**الملف قائمة صافية بلا سطر تعليمات.** قبول يوتيوب للصق الملف كله لم
يُختبر حيًّا بعد، فلا يُترك للمستخدم حذف سطر رأسٍ قبل اللصق: أول سطر
هو ``0:00`` نفسه. التعليمات في سجلّ المهمة عند الكتابة.

**حدود معلنة:** مدة غير معروفة أو فاسدة (صفر/سالبة/NaN/Infinity) تعني
أن الفصل الأخير لا يُقصّ على مدة لا نعرفها؛ وقسم بتوقيت فاسد أو سالب
يُسقط من القائمة وحدها ويُبلَّغ، والمستند يحتفظ به.
"""
from __future__ import annotations

import math
import unicodedata
from pathlib import Path
from typing import List, Optional, Tuple

from config.schemas import DocumentPlan
from document.exporters import ExportContext, register, sanitized_context
from utils.logger import logger

MIN_CHAPTERS = 3
MIN_CHAPTER_SECONDS = 10.0

#: رموز صيغة (Cf) جزء من الكلمة لا تحكّم اتجاه: فاصل/واصل بلا عرض.
_KEEP_FORMAT = {"\u200c", "\u200d"}


def _clean_title(title: object) -> str:
    """عنوان سطرٍ واحد نظيف: بياض مطويّ، ورموز تحكّم/اتجاه محذوفة.

    سطر جديد داخل العنوان يزوّر فصلًا إضافيًا عند اللصق، ورمز اتجاه
    معكوس (U+202E وأخواته) أو عزل اتجاه أو ESC يقلب عرض السطر أو
    يحقن تسلسل تحكّم في الطرفية/الوصف. تُحذف فئات Cc وCf وCs
    (بدائل يتيمة تُسقط كتابة UTF-8) عدا ZWNJ/ZWJ داخل الكلمات.
    """
    # البياض (سطر جديد/جدولة) يصير مسافة لا يُحذف، وإلا التحمت
    # كلمتان حوله؛ بقية رموز التحكم تُحذف بلا أثر.
    text = "".join(
        " " if ch.isspace() else ch
        for ch in str(title or "")
        if ch.isspace() or ch in _KEEP_FORMAT
        or unicodedata.category(ch) not in ("Cc", "Cf", "Cs"))
    return " ".join(text.split())


def _stamp(seconds: float) -> str:
    """‏``M:SS`` تحت الساعة و``H:MM:SS`` فوقها — الصيغة التي يقبلها يوتيوب."""
    total = max(0, int(round(float(seconds))))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _valid_start(value: object) -> Optional[float]:
    """ثانية بداية صالحة، أو ``None`` لتوقيت فاسد يُسقط قسمه.

    ``None`` وحده يعني «بلا توقيت» فيُعامل صفرًا كما كان (قسم أول بلا
    توقيت في خطة قديمة). أما NaN فكان ``max(0, nan)`` يحوّله صفرًا
    صامتًا فيُطوى عنوانه بذريعة «قصير»، وInfinity كان يُلغي القائمة
    كلها، والسالب كان يُلصق بالصفر فيسرق موضع الفصل الأول.
    """
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return None
    try:
        start = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(start) or start < 0:
        return None
    return start


def build_chapters(plan: DocumentPlan,
                   duration_seconds: float) -> List[Tuple[float, str]]:
    """يعيد ``[(ثانية مطبوعة, عنوان)]`` مطابقًا لقواعد يوتيوب، أو فارغة."""
    raw: List[Tuple[float, str]] = []
    dropped: List[str] = []
    for section in plan.sections:
        title = _clean_title(section.title)
        if not title:
            continue
        start = _valid_start(section.start_timestamp)
        if start is None:
            dropped.append(title)
            continue
        raw.append((start, title))
    if dropped:
        shown = "، ".join(f"«{t}»" for t in dropped[:5])
        more = f" و{len(dropped) - 5} أخرى" if len(dropped) > 5 else ""
        logger.warning(
            f"فصول الفيديو: أُسقط {len(dropped)} قسم بتوقيت فاسد "
            f"(NaN/Infinity/سالب) من القائمة وحدها: {shown}{more}")
    if not raw:
        return []

    raw.sort(key=lambda item: item[0])
    # الشرط الأول: البداية عند الصفر. تُزاح القائمة كلها بمقدار أول
    # قسم (مقطع مقصوص/كلام يبدأ متأخرًا) لا أول فصل وحده، وإلا
    # اختلطت توقيتات مطلقة بقائمة تبدأ من الصفر.
    offset = raw[0][0]
    if offset:
        raw = [(start - offset, title) for start, title in raw]
    try:
        duration = float(duration_seconds)
    except (TypeError, ValueError):
        duration = 0.0
    if not math.isfinite(duration) or duration <= 0:
        duration = 0.0                     # مدة مجهولة: لا قصّ عليها
    elif offset:
        duration = max(0.0, duration - offset)

    # من هنا الحكم بالثواني الصحيحة التي ستُطبع فعلًا.
    stamped = [(int(round(start)), title) for start, title in raw]
    merged: List[Tuple[int, str]] = [stamped[0]]
    folded: List[str] = []
    for start, title in stamped[1:]:
        if start - merged[-1][0] < MIN_CHAPTER_SECONDS:
            folded.append(title)   # فصل أقصر من الحد: يُدمج فيما قبله
            continue
        merged.append((start, title))

    # وآخر فصل كذلك يحتاج مدى كافيًا قبل نهاية الفيديو — وكل فصل
    # يتجاوز المدة أو يقصر عنها بعد التقريب يُطوى، لا الأخير وحده:
    # فصلان بعد النهاية كان يبقى أولهما في القائمة مكسورًا.
    if duration > 0:
        while (len(merged) > 1
               and merged[-1][0] + MIN_CHAPTER_SECONDS > duration):
            folded.append(merged.pop()[1])

    if folded:
        # حذفٌ صامت يجعل المعلّم يبحث عن فصلٍ كتبه ولم يجده في القائمة.
        # المستند يحتفظ بكل الأقسام؛ القائمة وحدها تلتزم قاعدة يوتيوب.
        shown = "، ".join(f"«{t}»" for t in folded[:5])
        more = f" و{len(folded) - 5} أخرى" if len(folded) > 5 else ""
        logger.info(
            f"فصول الفيديو: دُمج {len(folded)} قسم قصير (دون "
            f"{int(MIN_CHAPTER_SECONDS)} ثوانٍ بعد التقريب أو خارج مدة "
            f"الفيديو) فيما قبله لأن يوتيوب يرفض القائمة كلّها إن قصر "
            f"فصل: {shown}{more}")

    if len(merged) < MIN_CHAPTERS:
        return []
    return [(float(start), title) for start, title in merged]


def render_chapters(chapters: List[Tuple[float, str]]) -> str:
    return "\n".join(f"{_stamp(start)} {_clean_title(title)}"
                     for start, title in chapters)


def export(ctx: ExportContext) -> Optional[Path]:
    from document.privacy import atomic_write_text, check_cancel
    from licensing.app_gate import export_allowed, upgrade_message

    check_cancel(ctx.cancel_token)
    # بوابة الباقة هنا أيضًا لا في write_exports وحده: استدعاء مباشر
    # للمصدّر لا يفتح الفصول للمجانية (PDF فقط) من باب خلفي.
    if not export_allowed("chapters"):
        logger.info(f"فصول الفيديو خارج الباقة: {upgrade_message('chapters')}")
        return None
    ctx = sanitized_context(ctx)
    chapters = build_chapters(ctx.plan, ctx.metadata.duration_seconds)
    if not chapters:
        logger.info(
            f"أقسام المستند لا تبلغ {MIN_CHAPTERS} فصول صالحة — "
            "تُخطّى قائمة الفصول (يوتيوب يرفض الأقصر).")
        return None
    path = ctx.sibling(".chapters.txt")
    atomic_write_text(path, render_chapters(chapters) + "\n")
    logger.info(
        "فصول الفيديو: الصق محتوى ملف الفصول كله في وصف التسجيل لتصير "
        "الفصول قابلة للنقر على شريط التقدّم.")
    return path


register("chapters", export)
