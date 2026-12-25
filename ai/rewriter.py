"""إعادة صياغة التفريغ إلى نص وثيقة احترافي.

المشكلة التي تعالجها: مخرج Whisper كلام منطوق — جُمل ناقصة، تكرار،
حشو («يعني»، «طيب»)، بلا فقرات ولا عناوين. طباعته كما هو تنتج نصًا
يصعب قراءته مهما كان القالب جميلًا.

ما تفعله هذه الوحدة: تقسّم النص إلى دفعات، وتطلب من نموذج لغوي إعادة
صياغته نثرًا مكتوبًا **دون إضافة معلومات**، وتستخرج عناوين أقسامًا
وملخّصًا.

الضمانات المفروضة برمجيًا:
    * النص الخام يبقى كما هو في ``transcription.json`` (ADR-005).
    * الناتج يُحفظ في ملف منفصل ``rewritten.json``.
    * كل قسم يحمل ``segment_ids`` المصدر — التتبّع ممكن دائمًا.
    * لا صورة تُفقد: الصور تُحقن بالزمن بعد إعادة الصياغة.
    * عند فشل النموذج في أي دفعة لا يخرج نصّها الخام في المستند
      العربي (Q-2، 2026-12-24): يخرج تنبيه عربي صريح بتوقيت المقطع،
      والخام محفوظ في ``transcription.json`` لمن يحتاجه.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable, List, Optional

from ai.providers import (
    FatalProviderError,
    LLMProvider,
    ResponseTruncatedError,
    RewriteUnavailableError,
    dump_failed_response,
)
from config.schemas import (
    AudioSegment,
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    KeyframeMetadata,
    TranscriptionResult,
)
from core.exceptions import PipelineCancelledError
from document.planner import (
    _is_greeting_or_closing,
    _is_person_text,
    clean_step_sequence,
    correct_step_count,
    derived_section_title,
    is_generic_title,
    strip_enumeration,
)
from document.quality import (
    _content_tokens,
    _token_matches,
    step_support,
    unsupported_in_text,
)
from utils.logger import logger
from utils.timestamps import seconds_to_display, timestamp_to_seconds


def _figure_caption(keyframe):
    """يعيد استعمال تعليق المُخطِّط الزمنيّ المبنيّ على نصّ الشاشة.

    الاستيراد داخل الدالّة لا في رأس الملفّ: ``document.planner`` يستورد
    ``document.titles`` الذي يستورد… والحلقة تقع عند الإقلاع لا عند
    الاستعمال.
    """
    from document.planner import _figure_caption as build

    return build(keyframe)

SYSTEM_PROMPT = """أنت محرّر عربي محترف. مهمتك تحويل تفريغ صوتي خام إلى نص وثيقة مكتوبة.

القواعد الملزمة:
1. لا تضف أي معلومة غير موجودة في النص الأصلي. لا تخترع أرقامًا ولا أسماء ولا نتائج.
2. لا تحذف أي معنى. احذف الحشو فقط: التكرار، «يعني»، «طيب»، «آه»، التلعثم.
3. حوّل الكلام المنطوق إلى نثر مكتوب سليم بعلامات ترقيم صحيحة.
4. اكتب بالعربية الفصحى المعاصرة، بأسلوب تقريري محايد.
5. قسّم إلى فقرات منطقية. الفقرة 3-6 جمل.
6. إن ورد مصطلح أجنبي، أبقِه كما هو.
7. لا تخاطب القارئ ولا تعلّق على المهمة.

التفريغ **آلي** ومن كلام قد يكون عاميًّا، وفيه أخطاء سمعية متوقَّعة
(كلمة تُسمع بكلمة قريبة اللفظ بعيدة المعنى: «تحضير» ← «تخدير»،
«المدارس» ← «المتاجر»). لذلك:
9. استعمل «السياق» المُعطى (عنوان التسجيل، نصوص الشاشة، المصطلحات)
   لفهم الموضوع. إن تعارضت كلمة في التفريغ معه تعارضًا واضحًا فهي على
   الأرجح خطأ سمعي: صحّحها إلى ما يدلّ عليه السياق.
10. ما لا يُفهم من التفريغ ولا يحسمه السياق: احذفه أو اكتب [غير واضح].
    لا تخمّن له معنى، ولا تبنِ عليه جملة أو فقرة أو عنوانًا.
11. إن كان الكلام شرحًا لخطوات على شاشة نظام أو برنامج، فاكتب الخطوات
    بترتيبها بصيغة إجرائية واضحة، وأبقِ أسماء الأزرار والقوائم كما تظهر.
    كل خطوة فعل واحد فقط، ولا ترقّمها بنفسك، ولا تكرّرها أو شبهها.
    التصحيح الذاتي («اضغط Delete. لا، اضغط Archive بدل Delete») يُكتب
    بصورته النهائية وحدها. التحذير («لا تضغط Publish قبل المراجعة»)
    يوضع في "notes" لا في الخطوات. الفقرات للسياق والغرض فقط ولا
    تعيد شرح ما تقوله الخطوات. لا تحية ولا حشو ولا سؤال جانبي.
    عنوان القسم يعكس المرحلة: لا «الجزء الأول» ولا اسم شخص.

8. إن أُعطيت أزمنة لقطات شاشة، اكتب لكل زمن تعليقًا وصفيًا (6-14 كلمة)
   مأخوذًا مما يقوله النص عند ذلك الوقت — لا تصف ما لا يذكره النص.
   وإن لم تُعطَ أزمنة، اجعل "figures" قائمة فارغة.

أعِد **JSON فقط** بهذا الشكل، بلا أي نص خارجه:
{"title": "عنوان هذا القسم في 3-7 كلمات — يصف ما يُشرح فيه تحديدًا، ولا يكرّر عنوان التسجيل",
 "summary": "جملة واحدة تلخّص القسم",
 "paragraphs": ["الفقرة الأولى", "الفقرة الثانية"],
 "steps": ["خطوة إجرائية واحدة بصيغة الأمر — فقط إن كان الكلام شرحًا لخطوات، وإلا قائمة فارغة"],
 "notes": ["تحذير أو ملاحظة مهمة — وإلا قائمة فارغة"],
 "figures": [{"t": "00:00:17", "caption": "تعليق وصفي قصير للقطة"}]}"""

#: يُلحق بالسياق حين يُطلب إخفاء الأسماء. الأسماء المنطوقة لا يكشفها
#: ‏video/redact.py — لا نصّ على الشاشة يطابقها («محمد يوسف»، «الحنوف
#: السبيعي» في تسجيلٍ حقيقي) — فالنموذج وحده يستطيع استبدالها.
ANONYMIZE_NOTE = (
    "خصوصية: لا تكتب اسم أي شخص (معلّم، طالب، مشرف، زميل) في أي حقل. "
    "صِف الدور بدل الاسم: «إحدى المعلمات»، «المشرف». أسماء المدارس "
    "والأنظمة والمواد مسموحة.\n\n")

OUTLINE_PROMPT = """أنت محرّر عربي محترف. أمامك عناوين أقسام وثيقة.

أعِد **JSON فقط**:
{"title": "عنوان الوثيقة كاملة في 3-8 كلمات",
 "abstract": "ملخّص تنفيذي في 2-4 جمل",
 "key_points": ["نقطة", "نقطة", "نقطة"]}

لا تضف معلومات غير موجودة. 3-6 نقاط رئيسية. إن ذكرت عدد خطوات
في الملخّص فليطابق عدد خطوات المستند فعليًا، وإلا فلا تذكره."""

_JSON_BLOCK = re.compile(r"\{.*\}", re.S)


#: عبارات تدلّ على أن النموذج لم يجد ما يعنونه. عنوانٌ كهذا على غلاف
#: مستندٍ يُسلَّم لمعلّم أسوأ من اسم الملفّ الخام بكثير.
_DEGENERATE_TITLE_HINTS = (
    "بدون محتوى", "بلا محتوى", "لا يوجد محتوى", "غير محدد", "غير واضح",
    "فارغ", "بدون عنوان", "بلا عنوان", "مقطع زمني", "no content",
    "untitled", "unknown",
)


def _is_degenerate_title(title: str) -> bool:
    folded = " ".join(title.split()).lower()
    return any(hint in folded for hint in _DEGENERATE_TITLE_HINTS)


@dataclass
class RewriteConfig:
    enabled: bool = False
    provider: str = "ollama"
    model: str = ""
    base_url: str = ""
    api_key_env: str = ""
    # حجم الدفعة بالحروف — يوازن بين سياق كافٍ وحدود النموذج
    batch_chars: int = 3500
    make_outline: bool = True
    timeout_seconds: int = 180
    #: مصطلحات المادة — تُمرَّر سياقًا يساعد على تصحيح الأخطاء السمعية.
    glossary: str = ""
    #: يُرسل نصّ الشاشة (OCR) سياقًا مع كل دفعة. أقوى دليل على موضوع
    #: المحاضرة، لكنه قد يحمل أسماء أشخاص ظاهرة على الشاشة — فيُعطَّل
    #: حيث تمنع السياسة إرسالها إلى مزوّد سحابي.
    include_screen_text: bool = True
    #: لا أسماء أشخاص في المستند: يُوصف الدور بدل الاسم.
    anonymize_names: bool = False


def _extract_json(raw: str) -> Optional[dict]:
    """يستخرج JSON من رد النموذج حتى لو أحاطه بنص أو أسوار شيفرة.

    يجرّب بالترتيب: النصّ كلّه، ثم ما بين أسوار الشيفرة أينما وقعت، ثم
    أوّل كائن JSON كامل يبدأ عند أيّ «{» (``raw_decode``) — فشرحٌ قبل
    الكائن أو بعده، أو قوسٌ معقوف في ملاحظة ختامية، لا يُسقط ردًّا سليمًا.
    """
    if not raw:
        return None
    cleaned = raw.strip()
    fenced = re.search(r"```(?:json|JSON)?\s*(.*?)```", cleaned, re.S)
    candidates = [cleaned]
    if fenced:
        candidates.insert(0, fenced.group(1).strip())
    for candidate in candidates:
        try:
            value = json.loads(candidate)
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            pass
    decoder = json.JSONDecoder()
    for text in candidates:
        position = text.find("{")
        while position != -1:
            try:
                value, _ = decoder.raw_decode(text, position)
                if isinstance(value, dict):
                    return value
            except json.JSONDecodeError:
                pass
            position = text.find("{", position + 1)
    match = _JSON_BLOCK.search(cleaned)
    if match:
        try:
            value = json.loads(match.group(0))
            return value if isinstance(value, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def _looks_like_person(text: str) -> bool:
    from video.redact import looks_like_person_name

    return looks_like_person_name(text)


def _arabic_paragraphs(parsed: Optional[dict]) -> List[str]:
    """فقرات النموذج بعد إسقاط الخام اللاتيني غير المُعاد صياغته (Q-2).

    نموذج يعيد شظية التفريغ الإنجليزية كما هي لم يُعد الصياغة؛
    إبقاؤها يخرج قسمًا إنجليزيًا خامًا في مستند عربي (رُصد 2026-12-23).
    إسقاطها يجعل الدفعة «بلا فقرات» فتُعاد المحاولة بطلب العربية،
    وإن فشلت خرج تنبيه عربي لا الخام.
    """
    from document.titles import looks_like_raw_latin

    if not parsed:
        return []
    paragraphs = [p.strip() for p in parsed.get("paragraphs", [])
                  if isinstance(p, str) and p.strip()]
    kept = [p for p in paragraphs if not looks_like_raw_latin(p)]
    if len(kept) < len(paragraphs):
        logger.warning(
            f"أُسقطت {len(paragraphs) - len(kept)} فقرة لاتينية خام "
            "غير مُعاد صياغتها بالعربية.")
    return kept


def raw_paragraphs(segments: List[AudioSegment],
                   max_chars: int = 700) -> List[str]:
    """النصّ الخام لدفعة مقسومًا فقرات عند حدود المقاطع.

    السقوط إلى الخام كان يضع الدفعة كلّها فقرةً واحدة: على تشغيل حقيقي
    خرجت 14 فقرة من 22 أطول من 1400 حرف. حدود مقاطع التفريغ سكتاتٌ
    فعلية، فالقطع عندها يُقرأ، ويُفضَّل مقطعٌ ينتهي بعلامة نهاية جملة.
    """
    paragraphs: List[str] = []
    current: List[str] = []
    size = 0
    for segment in segments:
        text = (segment.text_clean or segment.text_raw or "").strip()
        if not text:
            continue
        ends_sentence = bool(current) and current[-1][-1:] in ".؟?!…"
        if current and (size + len(text) + 1 > max_chars
                        or (ends_sentence and size >= max_chars * 0.6)):
            paragraphs.append(" ".join(current))
            current, size = [], 0
        current.append(text)
        size += len(text) + 1
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


#: سقف الفقرة المدموجة. يطابق ``DocumentConfig.paragraph_max_chars``.
MERGED_PARAGRAPH_MAX_CHARS = 700


def merge_short_paragraphs(blocks: List[DocumentBlock]) -> List[DocumentBlock]:
    """يدمج الفقرات القصيرة المتجاورة داخل القسم.

    رُصد على تسجيلٍ حقيقي: 8 فقرات من 10 أقصر من 180 حرفًا — جملةٌ لكل
    فقرة، وصورةٌ بين كل اثنتين. التفريغ الشحيح يجعل النموذج يكتب جملة
    واحدة لكل فكرة، والصور تقطع ما تبقّى.

    القاعدتان: فقرتان متتاليتان تُدمجان إن كانت إحداهما قصيرة ولم يتجاوز
    المجموع السقف. وفقرةٌ قصيرة تليها صورةٌ ثم فقرة تُدمج مع التالية
    وتنتقل الصورة بعدهما — ترتيبٌ زمنيّ يتأخّر ثوانيَ مقابل فقرةٍ تُقرأ.
    """
    from document.planner import MIN_PARAGRAPH_CHARS

    def is_text(block):
        return block.image_id is None and block.kind == "paragraph" and block.text.strip()

    def can_merge(a, b):
        short = min(len(a.text), len(b.text)) < MIN_PARAGRAPH_CHARS
        return short and len(a.text) + len(b.text) + 1 <= MERGED_PARAGRAPH_MAX_CHARS

    def merged(a, b):
        return a.model_copy(update={
            "text": f"{a.text.rstrip()} {b.text.lstrip()}",
            "segment_ids": list(dict.fromkeys(a.segment_ids + b.segment_ids))})

    out: List[DocumentBlock] = []
    i = 0
    while i < len(blocks):
        block = blocks[i]
        if out and is_text(block) and is_text(out[-1]) and can_merge(out[-1], block):
            out[-1] = merged(out[-1], block)
            i += 1
            continue
        # فقرة قصيرة ← صورة ← فقرة: تُدمج الفقرتان وتلحقهما الصورة
        if (out and not is_text(block) and block.image_id is not None
                and is_text(out[-1]) and i + 1 < len(blocks)
                and is_text(blocks[i + 1]) and can_merge(out[-1], blocks[i + 1])):
            out[-1] = merged(out[-1], blocks[i + 1])
            out.append(block)
            i += 2
            continue
        out.append(block)
        i += 1
    return out


class TranscriptRewriter:
    # إعادة المحاولة على الأخطاء العابرة فقط (تحديد معدّل، عطل خدمة،
    # انقطاع شبكة). التراجع الأسّي يمنع إغراق خدمة تشتكي أصلًا.
    MAX_ATTEMPTS = 3
    BACKOFF_SECONDS = 3.0
    #: سقف رموز ردّ الدفعة. كان 2048 (الافتراضي): دفعةٌ من 3500 حرف
    #: عربي مع تعليقات لثماني لقطات فأكثر تتجاوزه، فيُقطع JSON في منتصفه
    #: — وهذا ما أسقط 14 من 16 دفعة على تشغيل حقيقي. والعربية تكلّف
    #: رموزًا أكثر من الإنجليزية للحرف نفسه.
    MAX_TOKENS = 8192
    #: سقف المحاولة الثانية حين يُقطع الردّ رغم ذلك.
    MAX_TOKENS_RETRY = 16000

    def __init__(self, provider: LLMProvider, config: RewriteConfig) -> None:
        self.provider = provider
        self.config = config
        #: سبب آخر فشل دفعة — يُرفَع مع الاستثناء النهائي ليصل للمستخدم.
        self._last_failure: str = ""
        #: عنوان التسجيل (من اسم الملفّ) — يُضبط في ``build_plan``.
        self._source_title: str = ""
        #: عدد الدفعات التي بقيت خامًا من كلّها — يقرؤه الـ pipeline.
        self.raw_batches = 0
        self.total_batches = 0

    @property
    def last_failure(self) -> str:
        return self._last_failure

    def _complete_with_retry(self, system_prompt: str, user_prompt: str,
                             max_tokens: int = 2048) -> str:
        """نداء المزوّد مع إعادة محاولة للأخطاء العابرة.

        المنطق نفسه انتقل إلى ``ai.providers.complete_with_retry`` حين
        احتاجته الحزمة التعليمية أيضًا. الغلاف باقٍ هنا لأن ``MAX_ATTEMPTS``
        و``BACKOFF_SECONDS`` صفتا صنفٍ تستبدلهما الاختبارات.
        """
        from ai import providers

        attempts, backoff = providers.MAX_ATTEMPTS, providers.BACKOFF_SECONDS
        providers.MAX_ATTEMPTS = self.MAX_ATTEMPTS
        providers.BACKOFF_SECONDS = self.BACKOFF_SECONDS
        try:
            return providers.complete_with_retry(
                self.provider, system_prompt, user_prompt,
                max_tokens=max_tokens, timeout=self.config.timeout_seconds)
        finally:
            providers.MAX_ATTEMPTS, providers.BACKOFF_SECONDS = attempts, backoff

    def _ask(self, user_prompt: str, label: str) -> Optional[dict]:
        """نداءٌ واحد يعيد JSON محلَّلًا أو ``None`` — ويتعافى من القطع.

        ردٌّ قُطع عند سقف الرموز يُعاد مرّة بسقفٍ أعلى بدل أن يُعامل
        ردًّا فارغًا. وكل ردٍّ لم يُستعمل يُحفظ في ``ai_debug`` للتشخيص.
        """
        budget = self.MAX_TOKENS
        while True:
            try:
                raw = self._complete_with_retry(
                    SYSTEM_PROMPT, user_prompt, max_tokens=budget)
            except ResponseTruncatedError as exc:
                if budget < self.MAX_TOKENS_RETRY:
                    logger.warning(f"دفعة {label}: قُطع الردّ عند سقف {budget} "
                                   f"رمزًا — إعادة بسقف {self.MAX_TOKENS_RETRY}.")
                    budget = self.MAX_TOKENS_RETRY
                    continue
                dump_failed_response(f"rewrite_{label}", exc.partial,
                                     f"قُطع عند {budget} رمزًا")
                raise
            parsed = _extract_json(raw)
            if parsed is None:
                dump_failed_response(f"rewrite_{label}", raw, "ليس JSON")
            return parsed

    # ------------------------------------------------------------------
    # عدد الأقسام المستهدف — فهرس مفيد بلا تفتيت
    TARGET_SECTIONS = 5
    MIN_BATCH_CHARS = 700
    #: فوق هذه المدّة يُعدّ التسجيل «محاضرة» تستحقّ فهرسًا مهما شحّ نصّها.
    SPARSE_SPAN_SECONDS = 180.0

    def _effective_batch_chars(self, segments: List[AudioSegment]) -> int:
        """حجم الدفعة مشتقّ من طول النص.

        قيمة ثابتة (3500 حرفًا) تبتلع تفريغ فيديو قصير كاملًا في دفعة
        واحدة، فيخرج المستند بقسم وحيد عنوانه هو عنوان الوثيقة نفسه —
        بلا بنية ولا فهرس مفيد.
        """
        total = sum(len((s.text_clean or s.text_raw).strip()) for s in segments)
        if total <= 0:
            return self.config.batch_chars
        # الإعداد المُصرّح به يبقى سقفًا دائمًا (تحكّم المستخدم في الكلفة)،
        # والاشتقاق التلقائي يخفضه فقط — ولا ينزل تحت الحد الأدنى المفيد.
        # الحدّ الأدنى يُخفَّض لتفريغٍ **شحيحٍ على مدى طويل** وحده.
        #
        # رُصد على تسجيل حقيقي مدّته 5:12 خرج بـ597 حرفًا فقط (كلامٌ
        # متقطّع وصوتٌ هادئ): 597 < 700 فصار دفعةً واحدة — أي **قسمًا
        # وحيدًا لمحاضرة كاملة**، بينما المُخطِّط الزمنيّ على البيانات
        # نفسها يُخرج خمسة أقسام.
        #
        # والشرط على **المدّة** لا على عدد الحروف وحده، وهذا هو الفرق
        # الصحيح: مقطعٌ من ثلاثين ثانية فيه ثلاثمئة حرف قسمٌ واحد بحقّ،
        # ومحاضرةٌ من خمس دقائق فيه ثلاثمئة حرف مقرّرٌ متقطّع يستحقّ
        # فهرسًا. الحدّ الأدنى وُضع ليمنع دفعات تافهة لا ليبتلع محاضرة.
        span = 0.0
        if segments:
            span = max(0.0, segments[-1].end - segments[0].start)
        floor = float(self.MIN_BATCH_CHARS)
        if span >= self.SPARSE_SPAN_SECONDS and total < self.MIN_BATCH_CHARS * 2:
            floor = min(floor, max(150.0, total / 3.0))
        target = max(floor, total / self.TARGET_SECTIONS)
        return int(min(self.config.batch_chars, target))

    def _batch(self, segments: List[AudioSegment]) -> List[List[AudioSegment]]:
        batches: List[List[AudioSegment]] = []
        current: List[AudioSegment] = []
        size = 0
        limit = self._effective_batch_chars(segments)
        for segment in segments:
            text = (segment.text_clean or segment.text_raw).strip()
            if not text:
                continue
            if current and size + len(text) > limit:
                batches.append(current)
                current, size = [], 0
            current.append(segment)
            size += len(text)
        if current:
            batches.append(current)
        return batches

    def _rewrite_batch(self, batch: List[AudioSegment],
                       figures: Optional[List[KeyframeMetadata]] = None) -> dict:
        source = " ".join((s.text_clean or s.text_raw).strip() for s in batch)
        start = seconds_to_display(batch[0].start)
        figures = figures or []
        # التعليق الوصفي يُطلب مع النص نفسه: النموذج يرى الكلام المصاحب
        # للحظة اللقطة، فيكتب تسمية تشرحها بدل «لقطة عند 00:00:17».
        note = ""
        if figures:
            stamps = "، ".join(seconds_to_display(f.timestamp) for f in figures)
            note = ("\n\nلقطات الشاشة المرافقة لهذا المقطع عند الأزمنة التالية: "
                    f"{stamps}\nاكتب تعليقًا وصفيًا لكل زمن في حقل figures، "
                    "بنفس صيغة الزمن المعطاة.")
        context = self._context_block(figures)
        if self.config.anonymize_names:
            context += ANONYMIZE_NOTE
        failed = False
        try:
            parsed = self._ask(
                f"{context}التفريغ الخام (يبدأ عند {start}):\n\n{source}{note}",
                start)
        except (FatalProviderError, PipelineCancelledError):
            raise                       # سياسة الانقطاع/الإلغاء: توقّف لا نصّ خام
        except Exception as exc:
            # الفشل معزول عند حدود الدفعة. النسخة السابقة كانت تُعيد رفع
            # ``RewriteUnavailableError`` فتنتشر إلى الـ pipeline: تحديدُ
            # معدّل عند الدفعة الثانية عشرة كان يرمي إحدى عشرة دفعة
            # مدفوعة الثمن ويُخرج مستندًا خامًا بالكامل.
            logger.warning(f"فشل إعادة صياغة دفعة {start}: {exc}")
            parsed = None
            failed = True
            # السبب يُحفظ ليصل إلى المستخدم: تحذيرٌ يقول «تعذّرت» بلا
            # سبب لا يُمكّنه من فعل شيء — مفتاح؟ شبكة؟ نموذج؟
            self._last_failure = f"{type(exc).__name__}: {exc}"

        paragraphs = _arabic_paragraphs(parsed)

        if not paragraphs and not failed:
            # ردٌّ سليم بلا فقرات: رُصد على أوّل دفعة من تسجيلٍ عامّيّ مشوَّه
            # — النموذج أحجم عن الكتابة كليًّا بعد تعليمة «لا تخمّن»، فخرج
            # القسم الأول خامًا بـ«المتاجر». محاولةٌ ثانية تطلب المفهوم وحده.
            # وردٌّ ليس JSON أصلًا (``parsed is None``) يستحقّ المحاولة نفسها:
            # كان يسقط إلى الخام بلا إعادة.
            try:
                retry = self._ask(
                    f"{context}التفريغ الخام (يبدأ عند {start}):\n\n{source}{note}"
                    "\n\nتنبيه: أعِد JSON صالحًا فقط بالشكل المطلوب، وفيه فقرةٌ "
                    "واحدة على الأقل **بالعربية** تلخّص ما يُفهم من هذا المقطع "
                    "بمساعدة السياق، ولو جملة قصيرة، وضع [غير واضح] مكان ما لا "
                    "يُفهم. لا تُعِد paragraphs فارغة ولا نصًّا إنجليزيًا خامًا.",
                    f"{start}_retry")
                if retry:
                    parsed = retry
                    paragraphs = _arabic_paragraphs(retry)
            except (FatalProviderError, PipelineCancelledError):
                raise
            except Exception as exc:
                logger.warning(f"دفعة {start}: فشلت المحاولة الثانية: {exc}")

        if not paragraphs:
            # Q-2 (2026-12-24): لا فقرة تفريغ خام في المخرج العربي —
            # كان السقوط إلى الخام يُخرج قسمًا إنجليزيًا كما قيل في
            # مستند يُسلَّم لعميل. البديل تنبيه عربي صريح بتوقيت
            # المقطع؛ الخام محفوظ في transcription.json، ومعرّفات
            # المقاطع تبقى على كتلة التنبيه فلا يضيع التتبّع.
            #
            # **و``failed`` تُرفع هنا أيضًا** — وهذا إصلاح عطلٍ رُصد على
            # مخرج حقيقي: كانت تُرفع عند الاستثناء وحده، فردٌّ سليم
            # الشكل وفارغ المحتوى (``{}`` أو ``paragraphs: []``) يُعدّ
            # نجاحًا. وبدفعةٍ واحدة فاشلة بهذا الشكل كان حارس «فشلت كل
            # الدفعات» لا يُطلق أبدًا، فيخرج المستند خامًا بالكامل
            # موسومًا ``ai:`` — ويُطبع على غلافه «صياغة النص: ai:…».
            logger.warning(
                f"دفعة {start}: ردٌّ بلا فقرات عربية — خرج تنبيه صريح "
                "بدل النص الخام.")
            end = seconds_to_display(batch[-1].end)
            paragraphs = [
                f"[تعذّرت إعادة صياغة هذا المقطع آليًا — راجع التسجيل "
                f"من {start} إلى {end}.]"]
            parsed = parsed or {}
            failed = True
            self._last_failure = self._last_failure or "ردٌّ بلا فقرات قابلة للاستعمال"

        corpus = source + " " + " ".join(
            f.ocr_text or "" for f in figures)
        captions: dict[str, str] = {}
        for item in (parsed.get("figures") or []) if parsed else []:
            if not isinstance(item, dict):
                continue
            stamp = str(item.get("t", "")).strip()
            text = strip_enumeration(str(item.get("caption", "")).strip())
            if not (stamp and text):
                continue
            from document.titles import is_garbage_title

            if is_garbage_title(text):
                continue          # تعليق قمامة واجهة: يسقط إلى تعليق OCR
            flagged = unsupported_in_text(text, corpus)
            if flagged["latin"] or flagged["numbers"]:
                continue          # تعليق مخترع: يسقط إلى تعليق OCR
            try:                       # نطبّع الزمن: قد يعيده النموذج MM:SS
                key = seconds_to_display(timestamp_to_seconds(stamp))
            except (ValueError, IndexError):
                continue
            captions[key] = text

        from document.titles import looks_like_raw_latin

        raw_steps = [x.strip() for x in ((parsed or {}).get("steps") or [])
                     if isinstance(x, str) and x.strip()
                     and not looks_like_raw_latin(x)]
        raw_notes = [x.strip() for x in ((parsed or {}).get("notes") or [])
                     if isinstance(x, str) and x.strip()
                     and not looks_like_raw_latin(x)]
        sequence = clean_step_sequence(
            [{"kind": "step", "text": x} for x in raw_steps]
            + [{"kind": "note", "text": x} for x in raw_notes])
        # وفاء للدفعة: رقم أو زرّ مخترع يُحجب ملاحظةَ مراجعة، وخطوة
        # بلا تقاطع مع كلام الدفعة تُوسم مقترحة لا عادية.
        for item in sequence:
            verdict, flagged = step_support(item["text"], corpus)
            if verdict == "blocked":
                item["kind"] = "note"
                item["text"] = ("يحتاج مراجعة — لم يرد في المصدر ("
                                + "، ".join(flagged) + "): " + item["text"])
                item["source"] = "inferred"
            elif verdict == "marked":
                item["source"] = "inferred"
            else:
                item["source"] = "transcript"
        steps = [i["text"] for i in sequence if i["kind"] == "step"]

        if steps:
            # الفقرة للسياق لا لإعادة شرح الخطوات، والتحية لا تبقى.
            step_tokens = _content_tokens(" ".join(
                i["text"] for i in sequence))
            cleaned_paragraphs = []
            for paragraph in paragraphs:
                if _is_greeting_or_closing(paragraph):
                    continue
                sentences = [part.strip() for part in re.split(
                    r"(?<=[.؟!])\s+", paragraph) if part.strip()]
                kept = []
                for sentence in sentences:
                    tokens = _content_tokens(sentence)
                    concrete = {t for t in tokens
                                if re.search(r"[A-Za-z0-9]", t)}
                    if len(concrete) >= 2 and len(
                            concrete & step_tokens) / len(concrete) >= 0.6:
                        continue
                    kept.append(sentence)
                if kept:
                    cleaned_paragraphs.append(" ".join(kept))
            paragraphs = cleaned_paragraphs

        from document.titles import is_garbage_title

        title = (parsed.get("title") or "").strip() if parsed else ""
        if not title or is_generic_title(title) or _is_person_text(title) \
                or is_garbage_title(title):
            title = derived_section_title(steps) or \
                self._fallback_title(figures, batch[0].start)
        summary = (parsed.get("summary") or "").strip() if parsed else ""
        flagged = unsupported_in_text(summary, corpus)
        if flagged["latin"] or flagged["numbers"] \
                or looks_like_raw_latin(summary):
            summary = ""

        return {
            "failed": failed,
            "captions": captions,
            "title": title,
            "summary": summary,
            "paragraphs": paragraphs,
            "steps": steps,
            "sequence": sequence,
            "segment_ids": [s.id for s in batch],
            "segments": [(s.id, s.start, s.end,
                          (s.text_clean or s.text_raw or "").strip())
                         for s in batch],
            "start": batch[0].start,
            "end": batch[-1].end,
            # مرجع زمني لتوزيع الفقرات: الصياغة تدمج عدة مقاطع في فقرة،
            # فتفقد الفقرة توقيتها. نحتفظ بتوقيت المقاطع الأصلية لنعيد
            # اشتقاق توقيت كل فقرة لاحقًا.
            "spans": [(s.start, s.end,
                       len((s.text_clean or s.text_raw).strip()))
                      for s in batch],
        }

    #: ترتيب الدفعة الجارية (من 1) — للعنوان الترتيبي عند السقوط.
    _current_index = 1

    def _fallback_title(self, figures: List[KeyframeMetadata],
                        start: float) -> str:
        """عنوان دفعةٍ لم يُعنونها النموذج: من نصّ الشاشة، وإلا ترتيبي.

        كان «المقطع الزمني 00:05:10» — لا يقول شيئًا، ولم يكن مقياس
        العناوين يعرفه فأعطى 100٪ لمستندٍ أربعة عشر من عناوينه كذلك.
        الترتيبي الآن يعرفه المقياس (``document.titles.ORDINAL_TITLE``).
        """
        from document.planner import _ordinal_title
        from document.titles import clean_title_candidate

        for figure in figures[:3]:
            for line in (figure.ocr_text or "").splitlines():
                candidate = clean_title_candidate(line)
                if candidate and not (self.config.anonymize_names
                                      and _looks_like_person(candidate)):
                    return candidate
        return _ordinal_title(self._current_index, start)

    @staticmethod
    def _paragraph_times(entry: dict) -> List[float]:
        """يقدّر زمن بداية كل فقرة مُعاد صياغتها.

        الصياغة تعيد فقرات بلا توقيت. توزيعها على مدى الدفعة **بنسبة
        طول كل فقرة** يعطي كل واحدة زمنًا تقريبيًا، فتتداخل مع الصور
        بترتيب زمني صحيح.

        بدون هذا، تُدرَج كل الصور أولًا ثم كل النص — فيظهر المستند
        بصور متتالية بلا شرح، والشرح كله في آخر القسم.
        """
        paragraphs = entry["paragraphs"]
        spans = entry.get("spans") or []
        if not paragraphs:
            return []
        if not spans:
            return [entry["start"]] * len(paragraphs)

        # خريطة: حرف تراكمي في المصدر → زمن بدايته
        total_source = sum(length for _, _, length in spans) or 1
        lengths = [max(1, len(p)) for p in paragraphs]
        total_output = sum(lengths)

        times: List[float] = []
        consumed = 0
        for length in lengths:
            # موضع بداية هذه الفقرة كنسبة من المخرج، مسقطة على المصدر
            target = (consumed / total_output) * total_source
            walked = 0.0
            chosen = spans[0][0]
            for start, end, span_length in spans:
                if walked + span_length >= target:
                    # استيفاء خطّي داخل المقطع: دفعة من مقطع واحد كانت
                    # تمنح كل فقراتها نفس الزمن، فتتكدّس الصور بعدها.
                    ratio = ((target - walked) / span_length
                             if span_length else 0.0)
                    chosen = start + max(0.0, min(1.0, ratio)) * (end - start)
                    break
                walked += span_length
                chosen = end
            times.append(chosen)
            consumed += length
        return times

    @staticmethod
    def _partition_figures(starts: List[float],
                           keyframes: List[KeyframeMetadata],
                           ) -> List[List[KeyframeMetadata]]:
        """توزيع الصور على الدفعات — مرجع واحد يستخدمه الطلب والتجميع معًا.

        الصور السابقة لأول قسم تلحق به، واللاحقة لآخر قسم تلحق بآخره.
        """
        groups: List[List[KeyframeMetadata]] = [[] for _ in starts]
        if not starts:
            return groups
        for keyframe in keyframes:
            index = 0
            for position, start in enumerate(starts):
                if keyframe.timestamp >= start:
                    index = position
            groups[index].append(keyframe)
        return groups

    def _build_outline(self, sections: List[dict], fallback_title: str) -> dict:
        if not self.config.make_outline:
            return {"title": fallback_title, "abstract": "", "key_points": []}
        listing = "\n".join(
            f"- {s['title']}: {s['summary']}" for s in sections)
        try:
            head = (f"عنوان التسجيل: {self._source_title}\n"
                    if self._source_title else "")
            raw = self._complete_with_retry(
                OUTLINE_PROMPT, f"{head}أقسام الوثيقة:\n{listing}", max_tokens=800)
            parsed = _extract_json(raw) or {}
        except (FatalProviderError, PipelineCancelledError):
            raise
        except Exception as exc:
            # الملخّص التنفيذي تحسين لا شرط: فشله لا يُفشل الصياغة كلها
            logger.warning(f"تعذّر بناء الملخّص التنفيذي: {exc}")
            parsed = {}

        # عنوانٌ يصف **عجز النموذج** لا محتوى المحاضرة يُرفض. رُصد
        # حرفيًّا على مخرج حقيقي: خرج المستند بعنوان «مقطع زمني بدون
        # محتوى» مطبوعًا على غلافه وفي رأس كل صفحة.
        from document.titles import is_garbage_title, looks_like_raw_latin

        title = (parsed.get("title") or "").strip()
        if title and (_is_degenerate_title(title) or is_garbage_title(title)):
            logger.warning(
                f"عنوانٌ يصف الفراغ لا المحتوى («{title}») — "
                f"استُعمل اسم الملفّ بدلًا منه.")
            title = ""
        abstract = (parsed.get("abstract") or "").strip()
        return {
            "title": title or fallback_title,
            "abstract": "" if looks_like_raw_latin(abstract) else abstract,
            "key_points": [p.strip() for p in parsed.get("key_points", [])
                           if isinstance(p, str) and p.strip()
                           and not looks_like_raw_latin(p)][:6],
        }

    #: سقف نصّ الشاشة المُرسَل مع الدفعة الواحدة. كان 700 حين كانت
    #: اللقطات نفسها تذهب سحابيًا؛ بعد قرار النص-فقط (2026-12-25)
    #: نص OCR هو عين النموذج الوحيدة على الشاشة، فرُفع السقف مع
    #: بقائه أقل بكثير من كلفة الصور التي أُلغيت.
    SCREEN_CONTEXT_CHARS = 2400

    def _context_block(self, figures: List[KeyframeMetadata]) -> str:
        """سياق يحسم الأخطاء السمعية: العنوان، ونصّ الشاشة، والمصطلحات.

        رُصد على تسجيل حقيقي («متابعة تحضير المعلمين»): النموذج لم يرَ
        إلا التفريغ المشوَّه، فكتب «لوحة إدارة المتاجر» و«المعلمات
        الإحصائية كالميدل والمتوسط» — بينما نصّ الشاشة المحفوظ يقول
        «High School» و«Lesson Planner» و«Math Education».
        """
        lines: List[str] = []
        if self._source_title:
            lines.append(f"- عنوان التسجيل: {self._source_title}")
        if self.config.include_screen_text:
            seen: set[str] = set()
            screen: List[str] = []
            for figure in figures:
                figure_lines: List[str] = []
                for line in (figure.ocr_text or "").splitlines():
                    line = " ".join(line.split())
                    if len(line) >= 4 and line.lower() not in seen:
                        seen.add(line.lower())
                        figure_lines.append(line)
                if figure_lines:
                    stamp = seconds_to_display(figure.timestamp)
                    screen.append(f"[{stamp}] " + " | ".join(figure_lines))
            text = " ;; ".join(screen)[:self.SCREEN_CONTEXT_CHARS]
            if text:
                lines.append(
                    "- نصوص ظاهرة على الشاشة بزمن كل لقطة (قُرئت محليًا "
                    f"بـOCR، قد تحوي أخطاء): {text}")
        glossary = " ".join((self.config.glossary or "").split())
        if self.config.anonymize_names:
            # مصطلحات الشاشة الآلية تحمل أسماء المعلّمات كما في القوائم.
            from video.redact import scrub_person_terms

            glossary = scrub_person_terms(glossary)
        if glossary:
            lines.append(f"- مصطلحات محتملة: {glossary[:400]}")
        if not lines:
            return ""
        return "السياق:\n" + "\n".join(lines) + "\n\n"

    # ------------------------------------------------------------------
    def build_plan(
        self,
        transcript: TranscriptionResult,
        keyframes: List[KeyframeMetadata],
        fallback_title: str,
        subtitle: str = "",
        progress_callback: Optional[Callable[[float, str], None]] = None,
        cancel_token=None,
    ) -> DocumentPlan:
        self._source_title = fallback_title
        batches = self._batch(transcript.segments)
        if not batches:
            raise RewriteUnavailableError("لا يوجد نص لإعادة صياغته.")

        groups = self._partition_figures([b[0].start for b in batches],
                                         keyframes)
        rewritten: List[dict] = []
        for index, batch in enumerate(batches, start=1):
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            self._current_index = index
            rewritten.append(self._rewrite_batch(batch, groups[index - 1]))
            if progress_callback:
                progress_callback(
                    index / (len(batches) + 1),
                    f"إعادة الصياغة: القسم {index} من {len(batches)}")

        failures = sum(1 for entry in rewritten if entry.get("failed"))
        self.raw_batches, self.total_batches = failures, len(rewritten)
        if failures == len(rewritten):
            # لا فائدة من مستند يحمل وسم «ai:» ومحتواه خام بالكامل
            reason = self._last_failure or "لم يُعد النموذج نصًّا قابلًا للاستعمال"
            raise RewriteUnavailableError(
                f"فشلت كل دفعات إعادة الصياغة ({reason}) — "
                "المتابعة بالنص الخام.")
        if failures:
            logger.warning(
                f"{failures} من {len(rewritten)} دفعة استُخدم نصها الخام"
                + (f" ({self._last_failure})" if self._last_failure else "."))

        outline = self._build_outline(rewritten, fallback_title)
        if progress_callback:
            progress_callback(1.0, "اكتملت إعادة الصياغة")

        sections = self._assemble(rewritten, keyframes)
        corpus = " ".join(
            (seg.text_clean or seg.text_raw or "")
            for seg in transcript.segments) + " " + " ".join(
            k.ocr_text or "" for k in keyframes)
        actual_steps = sum(1 for sec in sections for b in sec.blocks
                           if b.kind == "step")
        abstract_sentences = [
            part.strip() for part in re.split(
                r"(?<=[.؟!])\s+", outline["abstract"] or "") if part.strip()]
        abstract = " ".join(
            sentence for sentence in abstract_sentences
            if not (unsupported_in_text(sentence, corpus)["latin"]
                    or unsupported_in_text(sentence, corpus)["numbers"]))
        abstract = correct_step_count(abstract, actual_steps)
        if actual_steps and len(sections) > 1 and \
                "يبدأ من 1 في كل قسم" not in abstract:
            abstract = (abstract
                        + " ترقيم الخطوات يبدأ من 1 في كل قسم.").strip()
        key_points = [
            correct_step_count(point, actual_steps)
            for point in outline["key_points"]
            if not (unsupported_in_text(point, corpus)["latin"]
                    or unsupported_in_text(point, corpus)["numbers"])]
        title = outline["title"]
        if is_generic_title(title) or _is_person_text(title):
            title = fallback_title
        plan = DocumentPlan(
            title=title,
            subtitle=subtitle,
            abstract=abstract,
            key_points=key_points,
            sections=sections,
            generated_by=(f"ai:{self.provider.info.name}/"
                          f"{getattr(self.provider, 'model', '') or 'default'}"),
            total_segments_in=len(transcript.segments),
            total_figures_in=len(keyframes),
        )
        self._count_outputs(plan)
        return plan

    # ------------------------------------------------------------------
    @staticmethod
    def _matched_time(text: str, entry: dict) -> Optional[float]:
        """زمن المقطع الذي تقوله الخطوة بمطابقة المحتوى، أو لا زمن.

        التوزيع المتساوي على الدفعة كان يخترع توقيتات ويضع الشكل بين
        خطوتي تصحيح. مطابقة اسم زرّ أو رقم أو كلمتين محتوى تكفي؛
        وما لا يطابق شيئًا يبقى بلا توقيت بدل توقيت كاذب.
        """
        tokens = _content_tokens(text)
        if not tokens:
            return None
        best_time, best_score = None, 0
        for _seg_id, start, _end, seg_text in entry.get("segments") or []:
            seg_tokens = _content_tokens(seg_text)
            score = 0
            for token in tokens:
                if _token_matches(token, seg_tokens):
                    score += 3 if re.search(r"[A-Za-z0-9]", token) else 1
            if score > best_score:
                best_time, best_score = start, score
        return best_time if best_score >= 2 else None

    @staticmethod
    def _assemble(rewritten: List[dict],
                  keyframes: List[KeyframeMetadata]) -> List[DocumentSection]:
        """يبني الأقسام ويحقن الصور بجوار خطواتها.

        كل صورة تدخل قسمًا واحدًا بالضبط. ترتيب الخطوات كما كتبها
        النموذج، والشكل بعد آخر خطوة زمنها المطابق لا يتجاوز زمنه.
        """
        sections: List[DocumentSection] = []
        boundaries: List[float] = [entry["start"] for entry in rewritten]
        groups = TranscriptRewriter._partition_figures(boundaries, keyframes)

        for index, entry in enumerate(rewritten):
            section = DocumentSection(
                title=entry["title"], level=1, summary=entry["summary"],
                start_timestamp=entry["start"], blocks=[])
            captions = entry.get("captions") or {}
            figures = []
            for keyframe in groups[index]:
                stamp = seconds_to_display(keyframe.timestamp)
                figures.append(DocumentBlock(
                    kind="figure",
                    timestamp=keyframe.timestamp,
                    image_id=keyframe.image_id,
                    image_filename=keyframe.filename,
                    caption=(captions.get(stamp)
                             or _figure_caption(keyframe)),
                    ocr_text=keyframe.ocr_text))

            sequence = entry.get("sequence") or [
                {"kind": "step", "text": step, "source": ""}
                for step in entry.get("steps") or []]
            sequence_blocks = []
            for item in sequence:
                sequence_blocks.append(DocumentBlock(
                    kind=item["kind"], text=item["text"],
                    timestamp=TranscriptRewriter._matched_time(
                        item["text"], entry),
                    source=item.get("source") or ""))

            paragraph_blocks = []
            for position, paragraph in enumerate(entry["paragraphs"]):
                paragraph_blocks.append(DocumentBlock(
                    kind="paragraph", text=paragraph,
                    timestamp=TranscriptRewriter._matched_time(
                        paragraph, entry),
                    segment_ids=entry["segment_ids"] if position == 0 else []))
            if not paragraph_blocks and sequence_blocks:
                sequence_blocks[0].segment_ids = list(entry["segment_ids"])
            elif not paragraph_blocks and figures:
                figures[0].segment_ids = list(entry["segment_ids"])

            if sequence_blocks:
                blocks = list(paragraph_blocks)
                pending = list(figures)
                for block in sequence_blocks:
                    if block.timestamp is not None:
                        # الشكل قبل أول خطوة زمنها بعده: بجوار الخطوة
                        # السابقة التي يوضحها، لا بعد خطوة لاحقة.
                        ready = [f for f in pending
                                 if (f.timestamp or 0) < block.timestamp]
                        blocks.extend(ready)
                        pending = [f for f in pending if f not in ready]
                    blocks.append(block)
                blocks.extend(pending)
            else:
                # بلا خطوات: فقرات وشكل بترتيب زمني تقديري للعرض فقط،
                # والتوقيت المعروض مطابق أو فارغ.
                times = TranscriptRewriter._paragraph_times(entry)
                events = [(times[i] if i < len(times) else entry["start"],
                           1, block)
                          for i, block in enumerate(paragraph_blocks)]
                events += [(f.timestamp or entry["start"], 0, f)
                           for f in figures]
                events.sort(key=lambda e: (e[0], e[1]))
                blocks = [block for _, _, block in events]

            section.blocks = merge_short_paragraphs(blocks)
            sections.append(section)

        from document.planner import TimelinePlanner

        sections = TimelinePlanner._clean_sections(sections)
        return [section for section in sections if section.blocks]

    @staticmethod
    def _count_outputs(plan: DocumentPlan) -> None:
        segments, figures = set(), set()
        for section in plan.sections:
            for block in section.blocks:
                segments.update(block.segment_ids)
                if block.image_id is not None:
                    figures.add(block.image_id)
        plan.total_segments_out = len(segments)
        plan.total_figures_out = len(figures)
