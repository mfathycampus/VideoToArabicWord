"""بوابة جودة تقيس **قابلية القراءة** — لا اكتمال النقل.

سبب إعادة الكتابة: النسخة السابقة كانت مثبَّتة رياضيًا. أربعة من
مقاييسها الخمسة لا تستطيع أن تنزل عن 100:

* ``text_completeness`` و``figure_coverage`` — يفرضهما
  ``TimelineMatcher.assert_lossless`` **قبل** القياس (ADR-010). قياس ما
  يضمنه فحصٌ سابق ليس قياسًا.
* ``section_quality`` — يعاقب الأقسام الفارغة، والمُخطِّط يحذفها قبل
  البناء أصلًا.
* ``provenance_coverage`` — كل كتلة تحمل ``segment_ids`` أو طابعًا
  زمنيًا بحكم بنائها.

والخامس ``ocr_coverage`` يقيس **وجود Tesseract على الجهاز**، لا جودة
المستند، ولا ينظر إلى الخطة إطلاقًا.

النتيجة: 95.0 أو 100.0 في كل تشغيلة من 27، وعتبة الرسوب 85 لا تُبلَغ
أبدًا. والأسوأ أن ``_ratio(0, 0)`` كان يُعيد 100، فمستندٌ بلا صورة
**واحدة** يحصل على 100 — أعلى من مستند فيه خمس صور (95). المقياس كان
يكافئ غياب المحتوى.

──────────────────────────────────────────────────────────────────────

المقاييس هنا مبنية على قاعدتين:

1. **كل مقياس يجب أن يستطيع الفشل.** لا مقياس يفرضه فحصٌ سابق.
2. **غير المنطبق يُستبعَد، لا يُمنَح 100.** مستند بلا صور لا يُقاس
   تعليقُ صوره — ولا يُكافأ على غيابها.

وما يفرضه ``assert_lossless`` لم يُحذف، بل عاد إلى موضعه الصحيح: فحصٌ
بنيوي في ``violations``، لا درجة.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, Optional

from config.schemas import DocumentPlan, KeyframeMetadata
from core.exceptions import QualityGateError
from document.planner import (
    _ENUM_PREFIX,
    MIN_PARAGRAPH_CHARS,
    PAUSE_BREAK_SECONDS,
    _is_person_text,
    is_generic_title,
    is_warning,
    steps_similar,
)
from document.titles import title_defects

#: نهايات الجملة العربية واللاتينية، مع علامات الاقتباس المغلقة.
_SENTENCE_END = re.compile(r'[.!?؟…:»"\')\]]\s*$')

#: تعريف «العنوان المفيد» يعيش في ``document/titles.py`` ويشترك فيه
#: المُخطِّط والمقياس. كان كلٌّ منهما يحمل تعريفه فافترقا: المُخطِّط
#: يُخرج «أخطر القلب وأخطر القلب وأخطر القلب» والمقياس يمنحه 100٪.

#: تعليق تلقائي لا يصف الصورة. الشكل الذي يولّده المُخطِّط فعلًا هو
#: «لقطة عند 00:00:03» (``document/planner.py:158``)؛ النمطان الآخران
#: احتياط لصيغ سابقة ولمخرجات إعادة الصياغة.
#:
#: ضُبط هذا النمط بعد أن أعطى المقياس **100٪ كاذبة** على كل مستند في
#: مصفوفة القبول: النمط الأول كان يطابق «صورة N» وحدها، وهي صيغة لا
#: يولّدها البرنامج إطلاقًا. مقياس لا يطابق المخرج الحقيقي لا يقيس
#: شيئًا — وهو العيب نفسه الذي أُعيدت كتابة هذا الملف من أجله.
_GENERIC_CAPTION = re.compile(
    r"^\s*(?:لقطة\s+عند|صورة|شكل)\s*[\d:—\-\s]*$")

#: حشو الكلام المنطوق. لا يدخل في الدرجة — ADR-010 يمنع حذفه أصلًا —
#: بل يُبلَّغ كقياس لحجم الفرصة، وليكون خطّ أساس إن فُتح باب الحذف.
_FILLER = re.compile(
    r"\b(?:يعني|طيب|أه+|امم+|اه+|اللي\s+هو|بقى|كده|ماشي|okay|ok)\b",
    re.IGNORECASE)

#: الحدّ الأعلى لطول الفقرة المقروءة. يمنع الجدار: قياس فعلي على محاضرة
#: ساعة بلا صور أعطى فقرة واحدة طولها 5,261 حرفًا، لأن القطع كان يشترط
#: علامة ترقيم قد لا يُخرجها النموذج.
#:
#: والحدّ الأدنى ``MIN_PARAGRAPH_CHARS`` يعيش في المُخطِّط: هو نفسه
#: العتبة التي يشترطها قبل أن يقطع عند سكتة. لو افترق التعريفان لعاقب
#: المقياسُ المُخطِّطَ على حدٍّ لا يعرفه.
MAX_PARAGRAPH_CHARS = 1400


@dataclass(frozen=True)
class Metric:
    """مقياس واحد — أو سبب عدم انطباقه.

    ``value is None`` تعني «غير منطبق»: يُستبعَد من الدرجة بدل أن
    يُمنَح 100. هذا هو الفرق الذي جعل مستندًا بلا صور يتفوّق على مستند
    فيه صور.
    """
    name: str
    value: Optional[float]
    weight: float
    detail: str = ""

    @property
    def applicable(self) -> bool:
        return self.value is not None


@dataclass(frozen=True)
class QualityReport:
    """مؤشرات قابلية القراءة، مستقلة عن صيغة DOCX/PDF."""
    overall: Optional[float]
    metrics: tuple[Metric, ...]
    diagnostics: dict = field(default_factory=dict)
    violations: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def get(self, name: str) -> Optional[float]:
        for metric in self.metrics:
            if metric.name == name:
                return metric.value
        raise KeyError(name)

    def as_dict(self) -> dict:
        return {
            "overall": None if self.overall is None else round(self.overall, 2),
            "metrics": {
                m.name: {
                    "value": None if m.value is None else round(m.value, 2),
                    "weight": m.weight,
                    "detail": m.detail,
                }
                for m in self.metrics
            },
            "diagnostics": self.diagnostics,
            "violations": list(self.violations),
            "warnings": list(self.warnings),
        }


def _pct(part: int, whole: int) -> Optional[float]:
    """نسبة مئوية، أو ``None`` حين لا يوجد ما يُقاس.

    ``None`` لا ``100`` — الفرق كله هنا: لا مكافأة على غياب المحتوى.
    """
    if whole <= 0:
        return None
    return max(0.0, min(100.0, 100.0 * part / whole))


def _text_of(block) -> str:
    if block.kind == "bullets":
        return " ".join(block.bullets)
    return block.text


# ── المقاييس ─────────────────────────────────────────────────────────

def _paragraph_flow(text_blocks: list) -> Metric:
    """أي نسبة من الفقرات تقف عند حدّ طبيعي في الكلام؟

    الفقرة المقطوعة في منتصف الفكرة أوضح عيب في المخرج الحالي: كل صورة
    تقطع الفقرة الجارية أيًّا كان موضعها من الجملة.

    **الحدّ الطبيعي ترقيمٌ أو سكتة، لا ترقيمٌ وحده.** النسخة الأولى
    اشترطت علامة نهاية جملة، وذلك يقيس ترقيمَ نموذج التفريغ لا عملَ
    المُخطِّط: على 8.5 دقائق عربية حقيقية وضع النموذج **13 علامة في
    766 كلمة**، فسقفُ المقياس محكومٌ بثلاث عشرة نقطة مهما أحسن
    المُخطِّط. والفقرة التي تقف عند سكتة من ثانية ليست مقطوعة في منتصف
    جملة — هي تقف حيث وقف المتحدّث.

    ولا تساهل بلا دليل: يُعتدّ بالسكتة **بين هذه الفقرة والتي تليها**
    محسوبةً من الطوابع الزمنية المحفوظة في الكتل نفسها، لا بتقدير.
    """
    finished = 0
    for i, block in enumerate(text_blocks):
        if _SENTENCE_END.search(_text_of(block).strip()):
            finished += 1
            continue
        if i + 1 == len(text_blocks):
            # لا إعفاء للفقرة الأخيرة. جرّبتُ اعتبار نهاية المستند وقفةً
            # بطبيعتها، فأعطى ذلك نصفَ الدرجة لمستندٍ **كلتا فقرتيه
            # مقطوعتان**. الإعفاء يجعل المقياس أعجزَ عن الفشل كلّما قلّ
            # عدد الفقرات — وهو عكس ما نريد.
            continue
        end = getattr(block, "source_end", None)
        nxt = getattr(text_blocks[i + 1], "source_start", None)
        if end is not None and nxt is not None and nxt - end >= PAUSE_BREAK_SECONDS:
            finished += 1

    broken = len(text_blocks) - finished
    return Metric(
        "paragraph_flow", _pct(finished, len(text_blocks)), 0.30,
        f"{broken} فقرة مقطوعة في منتصف الجملة من {len(text_blocks)}")


def _paragraph_balance(text_blocks: list) -> Metric:
    """أي نسبة من الفقرات ضمن طول مقروء؟

    الطرفان كلاهما عيب: الشظية بلا سياق، والجدار لا يُقرأ.
    """
    lengths = [len(_text_of(b).strip()) for b in text_blocks]
    within = sum(1 for n in lengths
                 if MIN_PARAGRAPH_CHARS <= n <= MAX_PARAGRAPH_CHARS)
    short = sum(1 for n in lengths if n < MIN_PARAGRAPH_CHARS)
    long_ = sum(1 for n in lengths if n > MAX_PARAGRAPH_CHARS)
    # التفصيل يسمّي سبب الرسوب الفعلي. النسخة السابقة كانت تذكر أطول فقرة
    # وحدها، فمستندٌ كلّ فقراته شظايا نال 0٪ برسالة «أطول فقرة 139 حرفًا
    # (الحدّ 1400)» — توحي بأن كل شيء سليم.
    return Metric(
        "paragraph_balance", _pct(within, len(lengths)), 0.20,
        f"{short} فقرة أقصر من {MIN_PARAGRAPH_CHARS} حرفًا · "
        f"{long_} أطول من {MAX_PARAGRAPH_CHARS} — من {len(lengths)}")


def _section_titling(plan: DocumentPlan) -> Metric:
    """أي نسبة من الأقسام تحمل عنوانًا يقول شيئًا؟

    «القسم الأول — من 00:00:00» يملأ خانة العنوان ولا يفيد قارئًا. مستند
    كل عناوينه كذلك فهرسُه بلا وظيفة.

    ولا يكفي أن يكون العنوان **غير** ترتيبي. النسخة الأولى اكتفت بذلك،
    فأعطت 100٪ لمستند عناوينه «أخطر القلب وأخطر القلب وأخطر القلب» —
    حلقة هلوسة من التفريغ. المقياس كان يكشف غياب العنوان لا رداءته،
    فيمرّ عليه الفشلُ نجاحًا. الآن يُحتسب العنوان المعيب رسوبًا،
    و``title_defects`` تسمّي السبب في تفصيل المقياس.
    """
    titles = [s.title for s in plan.sections]
    # عنوانٌ يتكرّر لقسمين أو أكثر لا يميّز قسمًا في الفهرس. رُصد بعد
    # تمرير عنوان التسجيل إلى الصياغة: ثلاثة أقسام من أربعة بعنوان
    # «متابعة تحضير المعلمين عبر النظام» — ومرّت بـ100٪.
    seen = Counter(" ".join(t.split()) for t in titles)
    defective = [(t, title_defects(t)
                  + (["مكرّر"] if seen[" ".join(t.split())] > 1 else [])
                  + (["عام"] if is_generic_title(t) else [])
                  + (["اسم شخص"] if t.strip() and _is_person_text(t) else []))
                 for t in titles]
    meaningful = sum(1 for t, d in defective if t.strip() and not d)

    reasons = Counter(d for _, ds in defective for d in ds)
    detail = "، ".join(f"{n} {name}" for name, n in reasons.most_common(3))
    return Metric(
        "section_titling", _pct(meaningful, len(titles)), 0.20,
        f"{len(titles) - meaningful} عنوانًا بلا فائدة من {len(titles)}"
        + (f" ({detail})" if detail else ""))


def _section_balance(plan: DocumentPlan) -> Metric:
    """هل الأقسام متقاربة الحجم؟

    قسم يبتلع نصف المحاضرة وآخر من فقرتين يعنيان أن الحدود وقعت على
    الساعة لا على المعنى.
    """
    sizes = [sum(len(_text_of(b)) for b in s.blocks) for s in plan.sections]
    sizes = [n for n in sizes if n]
    if len(sizes) < 2:
        return Metric("section_balance", None, 0.10, "قسم واحد أو لا شيء")

    mean = statistics.fmean(sizes)
    # معامل الاختلاف: 0 تطابق تام، ≥1 تفاوت شديد. نحوّله إلى درجة.
    spread = statistics.pstdev(sizes) / mean if mean else 0.0
    return Metric(
        "section_balance", max(0.0, 100.0 * (1.0 - min(spread, 1.0))), 0.10,
        f"معامل اختلاف الأحجام {spread:.2f}")


#: التعليق يُبنى «نصّ — 00:05:59». الطابع يُنزع قبل الحكم على النصّ.
_CAPTION_STAMP = re.compile(r"\s*[—-]\s*\d{1,2}:\d{2}(?::\d{2})?\s*$")


def _figure_captioning(figure_blocks: list) -> Metric:
    """أي نسبة من الصور تحمل تعليقًا يصفها؟

    غير منطبق على مستند بلا صور — لا يُكافأ ولا يُعاقب.

    **يُحكَم على التعليق نفسه، لا على وجود نصّ شاشة.** الشرط السابق كان
    ``b.ocr_text.strip()`` — أي «هل قرأ Tesseract شيئًا؟» — فأعطى
    ‏100٪ لمستند تعليقاته «timetable?semesterid=1186991» و«Bi Lessons |
    Chalk - Googke Chrome» و«ston. © Freee (ease text ner Al stern».
    خمس عشرة صورة، ولا تعليق واحد يصف صورته. وقد أعلنتُ تلك المئة
    نجاحًا في تسليم سابق، وكانت خطأً: المقياس كان يقيس **تشغيل
    Tesseract** لا جودة التعليق.

    والآن يمرّ التعليق بفحص ``title_defects`` نفسه: مسار إنترنت أو
    شريط متصفّح أو قراءة فاشلة = صورة بلا تعليق.
    """
    if not figure_blocks:
        return Metric("figure_captioning", None, 0.15, "لا صور في المستند")

    described = 0
    for block in figure_blocks:
        caption = (block.caption or "").strip()
        if not caption or _GENERIC_CAPTION.match(caption):
            continue
        if title_defects(_CAPTION_STAMP.sub("", caption)):
            continue
        described += 1
    return Metric(
        "figure_captioning", _pct(described, len(figure_blocks)), 0.15,
        f"{len(figure_blocks) - described} صورة بلا تعليق يصفها")


def _figure_distinctness(figure_blocks: list) -> Metric:
    """أي نسبة من الصور تحمل محتوى شاشة مختلفًا عن غيرها؟

    شريحة تُبنى تدريجيًا (نقطة تُضاف) تنجو من فحص التكرار البصري وتظهر
    ثلاث مرات. نصّ الشاشة يكشفها. غير منطبق بلا OCR.
    """
    texts = [b.ocr_text.strip() for b in figure_blocks if b.ocr_text.strip()]
    if len(texts) < 2:
        return Metric("figure_distinctness", None, 0.05,
                      "نصّ شاشة غير متاح (OCR معطّل أو صور أقل من اثنتين)")

    duplicates = 0
    for index, text in enumerate(texts):
        others = texts[:index] + texts[index + 1:]
        if any(text in other for other in others):
            duplicates += 1
    return Metric(
        "figure_distinctness", _pct(len(texts) - duplicates, len(texts)), 0.05,
        f"{duplicates} صورة نصّها مُحتوى داخل صورة أخرى")


# ── الاكتمال: هل وصل الكلام أصلًا؟ ───────────────────────────────────

#: تحت هذه النسبة من مدّة المصدر مغطّاةً بمقاطع مفرَّغة يُعدّ التفريغ
#: ناقصًا. قياس حقيقي: تسجيل «متابعة تحضير المعلمين» كان 57٪ من ثوانيه
#: كلامًا، وخرج مفرَّغًا 24٪ — ومرّ من البوابة بدرجة 75٪.
MIN_TRANSCRIPT_COVERAGE_PCT = 40.0

#: الكلام العربي الطبيعي 100–150 كلمة/دقيقة. محاضرةٌ فيها صمتٌ ونقرٌ على
#: الشاشة قد تنزل إلى النصف؛ ما دون ذلك يعني كلامًا لم يُفرَّغ.
MIN_WORDS_PER_MINUTE = 45.0

#: فجوة بلا تفريغ أطول من هذا تُسمّى في التحذير بزمنها.
LONG_GAP_SECONDS = 30.0

#: كلمة احتمالها أقل من هذا تُعدّ «غير واثقة». و``faster-whisper`` يُفرط في
#: الثقة على اللهجة: تسجيلٌ حقيقي نصّه ضعيف بوضوح خرج متوسّطه 0.80 و10٪
#: فقط من كلماته تحت 0.5 — فالرقم إشارة مساعدة لا حكمٌ على الجودة.
LOW_WORD_PROBABILITY = 0.5
#: نسبة الكلمات غير الواثقة التي يُحذَّر فوقها.
MAX_LOW_CONFIDENCE_WORDS_PCT = 20.0

#: أسماء أسباب الفجوة كما تظهر للمستخدم. المصدر ``engine["gaps"]`` الذي
#: يكتبه ``audio/transcriber._refill_gaps`` بعد قياس مستوى الصوت فيها.
GAP_REASON_LABELS = {
    "silent": "صمت — لا كلام فيها",
    "audible_untranscribed": "فيها صوت لم يُفرَّغ — راجعها",
    "refilled": "أُعيد تفريغ جزءٍ منها",
    "unknown": "السبب غير معروف (لم يُحفظ تحليل الصوت لهذه المهمة)",
}


def _gap_reason(a: float, b: float, transcript_gaps: Optional[list]) -> str:
    """سبب فجوة طويلة من تحليل الصوت المحفوظ — أو ``unknown``.

    فجوات المحرّك تُقاس من الكلمات وبعتبة أقصر (12 ث)، ففجوة التقرير قد
    تقابل أكثر من واحدة. أيّ صوتٍ لم يُفرَّغ فيها يغلب، لأنه وحده يعني
    أن كلامًا ربما ضاع.
    """
    overlapping = [g for g in (transcript_gaps or [])
                   if isinstance(g, dict) and g.get("reason")
                   and g.get("start", 0.0) < b and g.get("end", 0.0) > a]
    if not overlapping:
        return "unknown"
    reasons = {g["reason"] for g in overlapping}
    for reason in ("audible_untranscribed", "refilled", "silent"):
        if reason in reasons:
            return reason
    return "unknown"


def _confidence(segments: list) -> dict:
    """ثقة نموذج التفريغ بكلماته — من ``words[].probability`` المحفوظة."""
    probs = [w.probability for s in segments for w in (getattr(s, "words", None) or [])
             if getattr(w, "probability", None) is not None]
    if not probs:
        return {}
    low_segments = 0
    for s in segments:
        own = [w.probability for w in (getattr(s, "words", None) or [])
               if getattr(w, "probability", None) is not None]
        if own and statistics.fmean(own) < 0.6:
            low_segments += 1
    return {
        "mean_word_probability": round(statistics.fmean(probs), 3),
        "low_confidence_words_pct": round(
            100.0 * sum(1 for p in probs if p < LOW_WORD_PROBABILITY) / len(probs), 1),
        "low_confidence_segments": low_segments,
    }


def completeness(segments: Iterable, duration_seconds: Optional[float],
                 start_offset: float = 0.0,
                 transcript_gaps: Optional[list] = None,
                 keyframe_times: Iterable[float] = ()) -> tuple[dict, list[str]]:
    """يقيس اكتمال التفريغ نفسه — ما لا تراه مقاييس قابلية القراءة.

    مستندٌ جميل الفقرات من ربع الكلام يمرّ من كل مقياس شكلي. هذه
    الأرقام لا تدخل درجة القراءة (موضوعها مختلف)، بل تُسجَّل في
    ``diagnostics`` وتُطلق تحذيرات صريحة.
    """
    segs = sorted(segments, key=lambda s: s.start)
    if not duration_seconds or duration_seconds <= 0:
        return {}, []

    covered = sum(max(0.0, s.end - s.start) for s in segs)
    words = sum(len((s.text_clean or s.text_raw or "").split()) for s in segs)
    end = start_offset + duration_seconds

    gaps: list[tuple[float, float]] = []
    cursor = start_offset
    for seg in segs:
        if seg.start - cursor > 0:
            gaps.append((cursor, seg.start))
        cursor = max(cursor, seg.end)
    if end - cursor > 0:
        gaps.append((cursor, end))
    longest = max(gaps, key=lambda g: g[1] - g[0], default=None)

    coverage = min(100.0, 100.0 * covered / duration_seconds)
    wpm = words / (duration_seconds / 60.0)
    info = {
        "transcript_coverage_pct": round(coverage, 1),
        "transcript_words": words,
        "words_per_minute": round(wpm, 1),
        "longest_gap_seconds": (round(longest[1] - longest[0], 1)
                                if longest else 0.0),
        "long_gaps": [[round(a, 1), round(b, 1)] for a, b in gaps
                      if b - a >= LONG_GAP_SECONDS],
    }
    # الفجوة بلا سبب تبدو فشلًا في المعالجة حتى لو كانت صمتًا أثناء تسجيل
    # الدخول. السبب من تحليل الصوت، وعدد اللقطات فيها يقول إن الشاشة
    # كانت تتحرّك — أي تنقّلٌ بلا شرح، لا تسجيلٌ متوقّف.
    times = sorted(float(t) for t in keyframe_times)
    details = []
    for a, b in info["long_gaps"]:
        details.append({
            "start": a, "end": b,
            "reason": _gap_reason(a, b, transcript_gaps),
            "screen_changes": sum(1 for t in times if a <= t < b),
        })
    info["gap_details"] = details
    info.update(_confidence(segs))

    warnings: list[str] = []
    if not segs and transcript_gaps and all(
            (g or {}).get("reason") == "silent" for g in transcript_gaps):
        # المصدر بلا كلام أصلًا (تسجيل شاشة بلا ميكروفون): «ضاع كلام» و«0
        # كلمة/دقيقة» و«106 ثوانٍ بلا تفريغ» ثلاث صيغ لحقيقة واحدة، وكلّها
        # توحي بعطلٍ لم يقع. رُصد (1.28.0، دليل Semesters).
        info["silent_source"] = True
        if times:
            warnings.append(
                "silent_source: المصدر بلا كلام مسموع — المستند مبنيّ على "
                "الشاشة وحدها؛ راجع خطواته مقابل اللقطات")
        else:
            # مصدر صوتي صامت: لا شاشة ولا لقطات أصلًا، وقول «مبني على
            # الشاشة» ادعاء بصري لم يحدث.
            warnings.append(
                "silent_source: المصدر بلا كلام مسموع ولا محتوى مرئي — "
                "المستند يصرح بذلك؛ راجع التسجيل نفسه")
        return info, warnings
    if coverage < MIN_TRANSCRIPT_COVERAGE_PCT:
        warnings.append(
            f"transcript_coverage: {coverage:.0f}% فقط من مدّة المصدر مفرَّغة "
            f"(الحدّ {MIN_TRANSCRIPT_COVERAGE_PCT:.0f}٪) — غالبًا ضاع كلام")
    if wpm < MIN_WORDS_PER_MINUTE:
        warnings.append(
            f"words_per_minute: {wpm:.0f} كلمة/دقيقة "
            f"(الطبيعي 100–150) — التفريغ ناقص أو الصوت ضعيف")
    low_pct = info.get("low_confidence_words_pct")
    if low_pct is not None and low_pct >= MAX_LOW_CONFIDENCE_WORDS_PCT:
        warnings.append(
            f"transcript_confidence: {low_pct:.0f}% من الكلمات بثقة منخفضة — "
            "راجع التفريغ قبل نشره")
    for gap in details:
        a, b = gap["start"], gap["end"]
        label = GAP_REASON_LABELS.get(gap["reason"], gap["reason"])
        if gap["screen_changes"]:
            label += f"، والشاشة تتغيّر فيها ({gap['screen_changes']} لقطة)"
        warnings.append(
            f"transcript_gap: {b - a:.0f} ثانية بلا تفريغ "
            f"({seconds_label(a)} ← {seconds_label(b)}) — {label}")
    return info, warnings


def provenance(plan: DocumentPlan) -> dict:
    """أي الأقسام لا يسندها مقطع تفريغ واحد؟

    الصياغة المرئية تُلحق مقاطع القسم كلّها بأوّل كتلة فيه، فخطواته
    الباقية بلا ``segment_ids`` بحكم الشكل لا لأنها مخترعة — المصدر على
    مستوى القسم. أمّا قسمٌ لا تحمل أيُّ كتلة فيه مقطعًا فمصدره الشاشة
    وحدها (إن كان فيه شكل) أو النموذج وحده — وهذا ما يحتاج عين المراجع.
    """
    screen_only: list[str] = []
    model_only: list[str] = []
    steps = notes = steps_with_ids = 0
    #: مصدر كل خطوة وملاحظة كما تحقّق منه المؤلّف المرئي (``block.source``).
    by_source: Counter = Counter()
    for section in plan.sections:
        for block in section.blocks:
            if block.kind in ("step", "note") and getattr(block, "source", ""):
                by_source[block.source] += 1
            if block.kind == "step":
                steps += 1
                steps_with_ids += bool(block.segment_ids)
            elif block.kind == "note":
                notes += 1
        # الأدلّة المسجّلة لكل كتلة (1.19.0) قبل توزيع المقاطع بالزمن: رُصد
        # قسمٌ يبدأ عند لقطته (8:12) والكلام الذي يسند خطواته قيل قبلها
        # (7:33–8:10)، فوُزّعت مقاطعه على القسم السابق وأُنذر به «بلا كلام».
        if any(block.segment_ids or getattr(block, "evidence_segments", None)
               for block in section.blocks):
            continue
        if any(block.image_id is not None or getattr(block, "evidence_images", None)
               for block in section.blocks):
            screen_only.append(section.title)
        else:
            model_only.append(section.title)
    return {
        "step_blocks": steps,
        "note_blocks": notes,
        "step_blocks_with_segment_ids": steps_with_ids,
        "sections_screen_only": screen_only,
        "sections_model_only": model_only,
        "steps_by_source": dict(by_source),
    }


#: ذيلٌ بلا لقطة في المستند أطول من هذا (ومن ربع المدّة) يُحذَّر منه.
MIN_UNCOVERED_TAIL_SECONDS = 180.0


def content_span(plan: DocumentPlan, keyframes: list, segments: list,
                 duration_seconds: Optional[float],
                 start_offset: float = 0.0) -> tuple[dict, list[str]]:
    """إلى أين يصل المستند من التسجيل؟

    رُصد: دليلٌ مصوّر غلافه يقول «المدة 40 دقيقة»، وآخر شكلٍ فيه وآخر
    خطوة عند 17:18. ولا مقياس قال شيئًا: الكلام كلّه «مغطّى» لأن كل
    مقطعٍ يُنسب إلى قسمٍ بزمنه، ولو لم يُكتب منه حرف. فإمّا أن الشرح
    انتهى وبقي التسجيل يدور، وإمّا أن نصف الدرس ضاع — والمعلّم وحده
    يعرف أيّهما، فيُقال له.
    """
    if not duration_seconds or duration_seconds <= 0:
        return {}, []
    figure_times = [b.timestamp for s in plan.sections for b in s.blocks
                    if b.image_id is not None and b.timestamp is not None]
    if not figure_times:
        return {}, []
    end = start_offset + duration_seconds
    last_figure = max(figure_times)
    last_frame = max([k.timestamp for k in keyframes] or [last_figure])
    tail = end - last_figure
    speech_after = sum(max(0.0, s.end - max(s.start, last_figure))
                       for s in segments if s.end > last_figure)
    info = {"last_figure_seconds": round(last_figure, 1),
            "last_keyframe_seconds": round(last_frame, 1),
            "uncovered_tail_seconds": round(tail, 1),
            "speech_after_last_figure_seconds": round(speech_after, 1)}
    warnings: list[str] = []
    if tail >= max(MIN_UNCOVERED_TAIL_SECONDS, 0.25 * duration_seconds):
        reason = ("ولم تتغيّر الشاشة بعدها" if end - last_frame >= tail * 0.8
                  else "مع أن لقطاتٍ بعدها استُخرجت")
        talk = (f"، وفيه {seconds_label(speech_after)} كلام" if speech_after >= 60
                else "، ولا كلام يُذكر بعدها")
        warnings.append(
            f"content_span: آخر شكل في المستند عند {seconds_label(last_figure)} "
            f"من {seconds_label(end)} {reason}{talk} — راجع آخر التسجيل: "
            "هل انتهى الشرح أم ضاع جزء منه؟")
    return info, warnings


def seconds_label(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


# ── الوفاء للمصدر: أرقام وأسماء لاتينية لا أصل لها ─────────────────────

_LATIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9&+\-]{2,}")
_NUMBER_TOKEN = re.compile(r"[0-9٠-٩]+(?:[.,][0-9٠-٩]+)?")
_TIME_STAMP = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


#: أسماء أنظمة ومصطلحات تُنطق بالعربية وتكتبها الصياغة بحرفها اللاتيني.
#: رُصد على تشغيل حقيقي: «شير بوينت» و«تيمز» في التفريغ، و«SharePoint»
#: و«Teams» في المستند — فأنذر الفحص باختلاقٍ لم يقع.
_TRANSLITERATIONS: dict[str, tuple[str, ...]] = {
    "teams": ("تيمز",), "sharepoint": ("شير بوينت", "شيربوينت", "شيربوينت"),
    "excel": ("اكسل", "إكسل", "أكسل"), "word": ("وورد",),
    "outlook": ("اوتلوك", "أوتلوك", "آوتلوك"), "onedrive": ("ون درايف", "وان درايف"),
    "powerpoint": ("باوربوينت", "بوربوينت", "باور بوينت"),
    "google": ("جوجل", "قوقل", "غوغل"), "chrome": ("كروم",),
    "email": ("ايميل", "إيميل", "الايميل", "الإيميل"), "link": ("لينك",),
    "observation": ("اوبزرفيشن", "أوبزرفيشن", "ابزرفيشن"),
    "process": ("بروسيس", "بروسس"), "form": ("فورم",), "forms": ("فورمز",),
    "admin": ("ادمن", "أدمن"), "dashboard": ("داشبورد",),
    "upload": ("ابلود", "أبلود"), "password": ("باسورد", "باسوورد"),
    "zoom": ("زوم",), "whatsapp": ("واتساب", "واتس اب"),
}


def _transliterated_latin(source: str) -> set[str]:
    return {latin for latin, spellings in _TRANSLITERATIONS.items()
            if any(spelling in source for spelling in spellings)}


_NUMBER_FULL = re.compile(
    r"[0-9٠-٩]{1,3}(?:,[0-9٠-٩]{3})+(?:\.[0-9٠-٩]+)?"
    r"|[0-9٠-٩]+(?:[.,][0-9٠-٩]+)?")
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9&+\-]{1,}")
#: أرقام يولّدها البرنامج أو يصف بها المستند نفسه: عدد خطواته وأشكاله
#: وأقسامه وتوقيتاته — ليست ادّعاءً عن المصدر فلا تُنذر كرقم مخترع.
_SELF_NUMBERS = re.compile(
    r"(?:\d+|[٠-٩]+)\s*(?:خطوة|خطوات|خطوتان|شكل|أشكال|قسم|أقسام|صفحة|صفحات)"
    r"|(?:الشكل|شكل|القسم|قسم|الخطوة|خطوة)\s+(?:\d+|[٠-٩]+)")


def _normalize_number(raw: str) -> str:
    value = raw.translate(_ARABIC_DIGITS)
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", value):
        value = value.replace(",", "")
    elif re.fullmatch(r"\d+,\d{1,2}", value):
        value = value.replace(",", ".")
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    return value.lstrip("0") or "0"


def _numbers_in(text: str) -> set[str]:
    return {_normalize_number(n) for n in _NUMBER_FULL.findall(text or "")}


def unsupported_in_text(text: str, corpus: str) -> dict[str, list[str]]:
    """ما في ``text`` من أرقام وأسماء لاتينية لا يرد في ``corpus``.

    تُستعمل عند البناء لا عند التقرير فقط: خطوة برقم أو زرّ لا أصل له
    في مقطعها المستشهد به تُحجب عن الترقيم وتُوسم للمراجعة، بدل أن
    تصل إلى المستند ويكتفي الفحص بتحذير لا يراه القارئ.
    """
    cleaned = _TIME_STAMP.sub(" ", _SELF_NUMBERS.sub(" ", text or ""))
    source_latin = {t.lower() for t in _LATIN_WORD.findall(corpus or "")}
    source_latin |= _transliterated_latin(corpus or "")
    source_numbers = _numbers_in(corpus or "")
    latin = sorted({t for t in _LATIN_WORD.findall(cleaned)
                    if t.lower() not in source_latin})
    # اسم زرّ مركّب بين قوسين يُفحص عبارةً: «Export All» مخترع ولو وردت
    # Export وحدها في المصدر وAll في موضع آخر منه.
    corpus_folded = " ".join((corpus or "").lower().split())
    for phrase in re.findall(r"«([^»]+)»", cleaned):
        phrase = " ".join(phrase.split())
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9&+\- ]*", phrase) and \
                " " in phrase and phrase.lower() not in corpus_folded:
            latin.append(phrase)
    numbers = sorted({n for n in _NUMBER_FULL.findall(cleaned)
                      if _normalize_number(n) not in source_numbers})
    return {"latin": sorted(set(latin)), "numbers": numbers}


_AR_STOP = {"في", "من", "الى", "إلى", "على", "عن", "مع", "ثم", "او", "أو",
            "ان", "أن", "لا", "ما", "بعد", "قبل", "عند", "حتى", "لكي",
            "زر", "الزر", "حقل", "قسم", "صفحة", "شاشة", "مرة", "اخرى"}


def _content_tokens(text: str) -> set[str]:
    from document.planner import _bare

    tokens = set()
    for word in re.findall(r"[A-Za-z][A-Za-z0-9&+\-]*|[\u0600-\u06FF]+",
                           text or ""):
        token = _bare(word).lower()
        if token.startswith("ال") and len(token) > 4:
            token = token[2:]
        if len(token) >= 3 and token not in _AR_STOP:
            tokens.add(token)
    tokens |= _numbers_in(text or "")
    return tokens


def _token_matches(token: str, corpus_tokens: set[str]) -> bool:
    if token in corpus_tokens:
        return True
    # صيغ صرفية للجذر نفسه: احفظ/حفظ، تأكد/تأكيد، أرشفة/أرشف.
    for other in corpus_tokens:
        common = 0
        for a, b in zip(token, other):
            if a != b:
                break
            common += 1
        if common >= 3 and abs(len(token) - len(other)) <= 3:
            return True
        if len(token) >= 3 and len(other) >= 3 and (
                token[1:] == other or other[1:] == token
                or token[1:] == other[1:]):
            return True
        # هيكل صوامت: اختر/ونختار، اضغط/نضغط — حروف علّة وبادئة فعل.
        def skeleton(w):
            return re.sub(r"[اوي]", "", w)
        a, b = skeleton(token), skeleton(other)
        if len(a) >= 3 and len(b) >= 3 and (a.endswith(b) or b.endswith(a)):
            return True
    return False


def step_support(text: str, corpus: str) -> tuple[str, list[str]]:
    """حكم دعم خطوة من مصدرها المستشهد به: supported|marked|blocked.

    * ``blocked``: رقم أو اسم زرّ لا يرد في المصدر — تعليمة خاطئة
      محتملة، تُحجب عن الترقيم.
    * ``marked``: لا تقاطع محتوى إطلاقًا مع المقطع المستشهد به
      («أعد تشغيل الخادم» مستشهدة بمقطع عن الخصم) — تبقى موسومة
      «مقترحة — راجعها» لا خطوة عادية.
    * مصدر فارغ (لقطة بلا OCR): لا حكم، الوسم بحسب المصدر المعلن.
    """
    if not (corpus or "").strip():
        return "supported", []
    unsupported = unsupported_in_text(text, corpus)
    # اسم زرّ لاتيني لا يُحجب إن خلت المصادر المستشهد بها من أي نصّ
    # لاتيني: النموذج رأى اللقطة وOCR فارغ، فغياب الاسم من النصّ لا
    # يثبت اختراعه. الرقم وحده يُحجب دائمًا: لا مصدر بصري يبرّره صامتًا
    # إن خالف أو غاب عن الكلام المستشهد به.
    latin = unsupported["latin"] if _LATIN_WORD.search(corpus) else []
    flagged = latin + unsupported["numbers"]
    if flagged:
        return "blocked", flagged
    tokens = _content_tokens(text)
    if len(tokens) < 3:
        return "supported", []
    corpus_tokens = _content_tokens(corpus)
    matched = sum(1 for t in tokens if _token_matches(t, corpus_tokens))
    if matched == 0:
        return "marked", []
    return "supported", []


def unsupported_tokens(plan: DocumentPlan, segments: Iterable,
                       keyframes: Iterable[KeyframeMetadata] = ()
                       ) -> dict[str, list[str]]:
    """أرقامٌ وكلماتٌ لاتينية في المستند لا ترد في التفريغ ولا نصّ الشاشة.

    فحصٌ ضيّق عمدًا: إعادة الصياغة تغيّر الكلمات العربية بحقّ، فمقارنتها
    تُطلق إنذارًا على كل فقرة. أمّا الرقم واسم النظام أو الزرّ فلا
    يُعاد صوغهما — ظهورُ واحدٍ منهما بلا أصل علامةُ اختلاق.
    """
    source = " ".join((s.text_clean or s.text_raw or "") for s in segments)
    source += " " + " ".join(k.ocr_text or "" for k in keyframes)
    # في الوضع المرئي، نصّ الشاشة هو ما قرأه النموذج من اللقطة نفسها
    # (‏``screen_text``) ويُحفظ على كتلة الشكل.
    source += " " + " ".join(b.ocr_text or "" for s in plan.sections
                             for b in s.blocks if b.image_id is not None)
    # عنوان المستند نفسه مكتوبٌ يُفحص، لا مصدرٌ يُعفى به.
    written: list[str] = [plan.title or "", plan.abstract or "",
                          " ".join(plan.key_points or [])]
    for section in plan.sections:
        written.append(section.title or "")
        written.append(section.summary or "")
        for block in section.blocks:
            written.append(block.caption or "")
            text = _text_of(block) if block.image_id is None else ""
            # ملاحظة مراجعة محجوبة موسومة في المستند نفسه بما لم يرد
            # في المصدر — ليست ادّعاءً يمرّ صامتًا فلا تُنذر ثانية.
            if text.startswith("يحتاج مراجعة"):
                text = ""
            written.append(text)
    return unsupported_in_text(" ".join(written), source)


# ── التقييم ──────────────────────────────────────────────────────────

def evaluate(plan: DocumentPlan,
             keyframes: Iterable[KeyframeMetadata] = (),
             segments: Optional[Iterable] = None,
             duration_seconds: Optional[float] = None,
             start_offset: float = 0.0,
             transcript_gaps: Optional[list] = None) -> QualityReport:
    """يقيس قابلية قراءة الخطة، ويفصل الخلل البنيوي عن الدرجة."""
    text_blocks: list = []
    figure_blocks: list = []
    seen_segments: list[int] = []
    seen_figures: list[int] = []
    filler_hits = words = 0

    for section in plan.sections:
        for block in section.blocks:
            seen_segments.extend(block.segment_ids)
            if block.image_id is not None:
                seen_figures.append(block.image_id)
                figure_blocks.append(block)
            else:
                text = _text_of(block)
                if text.strip():
                    words += len(text.split())
                    filler_hits += len(_FILLER.findall(text))
                    # الخطوة والملاحظة قصيرتان **بتصميمهما**: «اضغط «Admin»
                    # في الشريط العلوي.» خطوةٌ كاملة لا شظيّة. مقاييس تدفّق
                    # الفقرة وطولها لا تنطبق عليهما.
                    if block.kind not in ("step", "note"):
                        text_blocks.append(block)

    metrics = (
        _paragraph_flow(text_blocks),
        _paragraph_balance(text_blocks),
        _section_titling(plan),
        _section_balance(plan),
        _figure_captioning(figure_blocks),
        _figure_distinctness(figure_blocks),
    )

    # المتوسط على المنطبق وحده، بأوزان مُعاد تطبيعها. مقياس غير منطبق
    # لا يرفع الدرجة ولا يخفضها — يختفي.
    applicable = [m for m in metrics if m.applicable]
    total_weight = sum(m.weight for m in applicable)
    overall = (sum(m.value * m.weight for m in applicable) / total_weight
               if total_weight else None)

    # ── الخلل البنيوي: فحص لا درجة ───────────────────────────────────
    violations: list[str] = []
    duplicate_segments = len(seen_segments) - len(set(seen_segments))
    duplicate_figures = len(seen_figures) - len(set(seen_figures))
    empty_sections = sum(1 for s in plan.sections if not s.blocks)

    if duplicate_segments:
        violations.append(f"{duplicate_segments} مقطعًا مكرّرًا داخل الخطة")
    if duplicate_figures:
        violations.append(f"{duplicate_figures} صورة مكرّرة داخل الخطة")
    if plan.total_segments_in and len(set(seen_segments)) < plan.total_segments_in:
        missing = plan.total_segments_in - len(set(seen_segments))
        violations.append(f"{missing} مقطعًا لم يصل إلى الخطة (ADR-010)")
    if not plan.sections and (plan.total_segments_in or plan.total_figures_in):
        violations.append("الخطة بلا أقسام رغم وجود محتوى مصدر")
    if not any(s.blocks for s in plan.sections) and (
            plan.total_segments_in or plan.total_figures_in):
        violations.append(
            "الدليل فارغ: لا خطوات ولا فقرات ولا لقطات — "
            "تحقق من الصوت واللقطات المحجوبة ثم أعد المعالجة")

    warnings: list[str] = []
    if empty_sections:
        warnings.append(f"{empty_sections} قسمًا فارغًا")
    actual_steps = sum(1 for s in plan.sections for b in s.blocks
                       if b.kind == "step")
    for match in re.finditer(r"(\d+|[٠-٩]+)\s*(?:خطوة|خطوات)",
                             plan.abstract or ""):
        claimed = int(match.group(1).translate(_ARABIC_DIGITS))
        if claimed != actual_steps:
            warnings.append(
                f"الملخص يذكر {claimed} خطوة والفعلي {actual_steps}")
    # عيوب خطوات كان البناة يمرّرونها صامتة: تُسمّى هنا ولو جاءت الخطة
    # من مسار لم ينظّفها، فلا يبدو المستند سليمًا وهو متناقض.
    step_texts = [b.text for s in plan.sections for b in s.blocks
                  if b.kind == "step"]
    double_numbered = sum(1 for t in step_texts if _ENUM_PREFIX.match(t or ""))
    if double_numbered:
        warnings.append(
            f"steps: {double_numbered} خطوة تحمل ترقيمًا مدمجًا يضاعف "
            "ترقيم المستند")
    warning_steps = sum(1 for t in step_texts if is_warning(t))
    if warning_steps:
        warnings.append(
            f"steps: {warning_steps} تحذير خرج خطوة مرقّمة لا ملاحظة")
    duplicate_steps = sum(
        1 for a, b in zip(step_texts, step_texts[1:]) if steps_similar(a, b))
    if duplicate_steps:
        warnings.append(
            f"steps: {duplicate_steps} خطوة مكرّرة أو شبه مكرّرة متتالية")
    generic_titles = [s.title for s in plan.sections
                      if is_generic_title(s.title)
                      or (s.title.strip() and _is_person_text(s.title))]
    if generic_titles:
        warnings.append(
            "section_titles: عناوين عامة أو باسم شخص لا تعكس المراحل: "
            + "، ".join(f"«{t}»" for t in generic_titles[:5]))
    for metric in metrics:
        if metric.applicable and metric.value < 50.0:
            warnings.append(f"{metric.name}: {metric.value:.0f}% — {metric.detail}")

    keyframes = list(keyframes)
    keyframes_for_check = keyframes
    completeness_info: dict = {}
    if segments is not None:
        segments_list = list(segments)
        completeness_info, completeness_warnings = completeness(
            segments_list, duration_seconds, start_offset,
            transcript_gaps=transcript_gaps,
            keyframe_times=[k.timestamp for k in keyframes])
        warnings.extend(completeness_warnings)
        if plan.generated_by.startswith("ai:"):
            unsupported = unsupported_tokens(plan, list(segments_list),
                                             keyframes_for_check)
            completeness_info["unsupported_tokens"] = unsupported
            flagged = unsupported["latin"] + unsupported["numbers"]
            if flagged:
                warnings.append(
                    "unsupported_tokens: في المستند ما لا يرد في التفريغ ولا "
                    "الشاشة — تحقّق منه: " + "، ".join(flagged[:8]))

    sources = provenance(plan)
    if plan.generated_by.startswith("ai:"):
        if sources["sections_model_only"]:
            warnings.append(
                f"provenance: {len(sources['sections_model_only'])} قسم بلا تفريغ "
                "ولا لقطة يسندانه (استنتاج النموذج) — راجعه: "
                + "، ".join(f"«{t}»" for t in sources["sections_model_only"][:5]))
        inferred = sources["steps_by_source"].get("inferred", 0)
        cited = sum(sources["steps_by_source"].values())
        if inferred:
            warnings.append(
                f"provenance: {inferred} من {cited} خطوة وملاحظة لا يسندها كلامٌ "
                "ولا لقطة — موسومة «مقترحة — راجعها» في المستند")
        if sources["sections_screen_only"] and not completeness_info.get("silent_source"):
            warnings.append(
                f"provenance: {len(sources['sections_screen_only'])} قسم مصدره "
                "الشاشة وحدها بلا كلام يسنده: "
                + "، ".join(f"«{t}»" for t in sources["sections_screen_only"][:5]))

    keyframe_list = list(keyframes)
    span_info, span_warnings = content_span(
        plan, keyframe_list, list(segments) if segments is not None else [],
        duration_seconds, start_offset)
    completeness_info.update(span_info)
    warnings.extend(span_warnings)
    diagnostics = {
        # ``text_blocks`` = الفقرات والقوائم التي تقيسها مقاييس الفقرة. الخطوات
        # والملاحظات خارجها عمدًا، فتُعدّ هنا صراحةً — كان غيابها يقرأ «12
        # كتلة نصّية مقابل 77 صورة» في مستندٍ فيه 135 خطوة.
        "text_blocks": len(text_blocks),
        **{k: (len(v) if isinstance(v, list) else v) for k, v in sources.items()},
        # نسبة الخطوات والملاحظات ذات المصدر — ``None`` حين لا مصادر مسجّلة
        # (المخطّط الزمني والصياغة النصّية، وخطط ما قبل 1.19.0).
        "sourced_steps_pct": (round(100.0 * (1 - sources["steps_by_source"].get(
            "inferred", 0) / sum(sources["steps_by_source"].values())), 1)
            if sources["steps_by_source"] else None),
        "sections_without_source": (sources["sections_model_only"]
                                    + sources["sections_screen_only"]),
        "figure_blocks": len(figure_blocks),
        "sections": len(plan.sections),
        "empty_sections": empty_sections,
        "duplicate_segments": duplicate_segments,
        "duplicate_figures": duplicate_figures,
        "words": words,
        # ليس مقياسًا: ADR-010 يمنع حذف الحشو أصلًا. يُبلَّغ لقياس حجم
        # الفرصة، وليكون خطّ أساس إن فُتح باب الحذف.
        "filler_per_1000_words": (round(1000.0 * filler_hits / words, 1)
                                  if words else 0.0),
        "keyframes_available": len(keyframe_list),
        "keyframes_with_screen_text": sum(
            1 for k in keyframe_list if k.ocr_text.strip()),
        **completeness_info,
    }

    return QualityReport(
        overall=overall,
        metrics=metrics,
        diagnostics=diagnostics,
        violations=tuple(violations),
        warnings=tuple(warnings),
    )


def assert_quality_gate(report: QualityReport,
                        minimum: Optional[float] = None) -> None:
    """يفشل على الخلل **البنيوي** وحده. الدرجة تُتابَع ولا تُفرَض بعد.

    ``minimum=None`` افتراضًا، وهو قرار مقصود: المقاييس الجديدة تقيس
    قابلية القراءة، والمخرج الحالي ضعيف فيها بحكم تصميمه — كل صورة
    تقطع فقرة، وكل عنوان ترتيبي. فرض عتبة اليوم يُسقط كل مهمة على جهاز
    كل معلّم، عقابًا على عيب لم يُصلَح بعد.

    العتبة تُضبط بعد أن نعرف خطّ الأساس، ثم تُرفع كلّما تحسّن المخرج —
    فتصير البوابة سقفًا للانحدار لا حكمًا تعسّفيًا.

    يرفع ``QualityGateError`` (وهي أيضًا ``AssertionError``) بدل
    ``AssertionError`` مجرّدة، ليشارك في نظام ``error_code``/``category``
    الذي يعتمده بقية التطبيق — انظر ``utils/error_reporting.py``.
    """
    if report.violations:
        raise QualityGateError(
            "فشل بوابة الجودة — خلل بنيوي: " + "؛ ".join(report.violations))
    if (minimum is not None and report.overall is not None
            and report.overall < minimum):
        raise QualityGateError(
            f"درجة قابلية القراءة {report.overall:.1f}% "
            f"أقل من الحدّ {minimum:.1f}%.")
