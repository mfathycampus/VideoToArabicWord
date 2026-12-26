"""التفريغ الصوتي المحلي.

التصحيحان الجوهريان مقابل الحزمة الأصلية:

1. **الـ fallback يغطي التنفيذ لا التحميل فقط.** ``try/except`` الأصلي
   يلفّ ``_load_model()`` وحده، بينما أخطاء CUDA OOM و cuDNN تقع غالبًا
   أثناء ``.transcribe()``. المواصفة نفسها تنص على "فشل التحميل
   **/التنفيذ**" — والكود كان ينفّذ نصفها.

2. **إعدادات عربية حاسمة**: ``condition_on_previous_text=False`` يمنع
   حلقات التكرار الهلوسي على فترات الصمت، وهي أشهر أعطال Whisper مع
   العربية. ولأن ``segments`` مولّد كسول (generator)، فإن الاستهلاك
   داخل try هو ما يجعل الالتقاط ممكنًا أصلًا.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable, List, Optional

from faster_whisper import WhisperModel

from audio.text_cleaner import (
    MIN_LOOP_SEGMENTS,
    clean_segment_text,
    find_repeated_runs,
)
from config.schemas import (
    AudioSegment,
    TranscriptionCheckpoint,
    TranscriptionResult,
    WordTimestamp,
)
from config.settings import TranscriptionConfig
from core.exceptions import ResourceAllocationError
from utils import gpu_runtime
from utils.cancellation import CancellationToken
from utils.gpu_manager import GPUManager
from utils.logger import logger
from utils.timestamps import estimate_remaining, humanize_duration

#: أقصى طول لمقطع تفريغ بالثواني قبل أن يُقسَّم على حدود الكلمات.
#:
#: سبب وجوده: التفريغ المُجمَّع أسرع كثيرًا، لكنه يُنتج مقاطع أطول
#: بكثير — قياس على 132 ثانية من كلام حقيقي: وسيط 29.8ث وأقصى 32.9ث،
#: مقابل 9.1ث و10.3ث في المسار المتسلسل. وذلك انحدار حقيقي في مكانين:
#:
#:   * **ملفات الترجمة** تُبنى من حدود المقاطع مباشرةً. سطر ترجمة مدّته
#:     ثلاثون ثانية لا يُقرأ ولا يُتابَع.
#:   * **تقسيم الفقرات** في ``document/planner`` يعتمد الحدود نفسها،
#:     فتصير الفقرة أخشن ثلاث مرات.
#:
#: القيمة تقارب وسيط المسار المتسلسل، فلا يشعر المستخدم بفرق في المخرج
#: بين المسارين — وهو شرط قبول التسريع أصلًا.
MAX_SEGMENT_SECONDS = 12.0

#: لا نُنتج شظايا: مقطع أقصر من هذا لا يُقسَّم ولا يَنتج عن قسمة.
MIN_SEGMENT_SECONDS = 2.5

#: فجوة صمت داخل المقطع تستوجب قسمته مهما كانت مدّته الكلية.
#:
#: وُجد هذا على مادّة حقيقية: مقطع «ثم ندخل خاصة. أولا بيدخل معنا
#: الموقع.» يمتدّ 16 ثانية على سبع كلمات، وبينها فجوة صامتة **12.6
#: ثانية**. حدُّ المدّة وحده لا يكفي: مقطع مدّته تسع ثوانٍ بداخله فجوة
#: أربع ثوانٍ يمرّ منه، ويخرج سطر ترجمة معلّق على الشاشة طوال الصمت،
#: وفقرةً في المستند تجمع كلامًا لا صلة بين طرفيه.
#:
#: القيمة محافظة: الوقفة الطبيعية بين جملتين في المحاضرة أقصر من
#: ثانيتين، فلا نقسم كلامًا متّصلًا.
MAX_INTERNAL_GAP_SECONDS = 2.5

#: حدّ ``hotwords`` في faster-whisper هو ``max_length // 2 - 1`` = 223
#: رمزًا. العربية تُرمَّز بكثافة أعلى من اللاتينية، فنبقى دون الحدّ
#: بهامش واسع بالحروف بدل محاولة عدّ الرموز خارج المُرمِّز.
_HOTWORDS_CHAR_LIMIT = 400

#: كل كم ثانية من زمن **المعالجة** تُحفظ نقطة استئناف.
#:
#: الحدّ على زمن المعالجة لا على زمن الصوت، لأن ما يهمّ المستخدم هو ما
#: يخسره الانقطاع بالدقائق — لا كم ثانية صوت فُرّغت. وستّون ثانية تعني
#: أن أسوأ خسارة دقيقةٌ واحدة من أربع ساعات ونصف.
#:
#: والكتابة رخيصة أمام ذلك: مقاطع محاضرة ثلاث ساعات نحو 3–5 ميغابايت
#: من JSON، تُكتب كتابةً ذرّية كل دقيقة. أي أقل من واحد بالألف من زمن
#: المعالجة على القرص.
CHECKPOINT_SECONDS = 60.0

# أنماط أخطاء تستدعي السقوط إلى CPU
_GPU_ERROR_MARKERS = (
    "cuda", "cublas", "cudnn", "out of memory", "device", "gpu", "nvrtc",
)


def _is_gpu_error(exc: BaseException) -> bool:
    message = f"{type(exc).__name__} {exc}".lower()
    return any(marker in message for marker in _GPU_ERROR_MARKERS)


def collapse_repeated_segments(segments: List[AudioSegment]
                               ) -> List[AudioSegment]:
    """يطوي حلقة هلوسية ممتدّة عبر مقاطع متتالية إلى مقطع واحد.

    ‏Whisper على الصمت أو الموسيقى لا يُكرّر داخل المقطع بل **يُنتج
    مقاطع**: ثمانية مقاطع نصّ كلٍّ منها «شكرًا لكم». الطيّ داخل المقطع
    لا يراها إطلاقًا، فتصل صفحةً كاملة إلى المستند.

    **النصّ الخام لا يُمسّ** (ADR-005): المقطع الناتج يحمل تجميع كل
    النصوص الخام، والمطويّ هو ``text_clean`` وحده — أي أن ما قاله
    المتحدّث محفوظ في ``transcription.json`` كما سُمع، والمستند وحده هو
    ما ينظّف.

    توقيت الكلمات يبقى كاملًا: تُستعمل في وضع الصور، فحذفها يُزيح
    اللقطات عن مواضعها.
    """
    if len(segments) < MIN_LOOP_SEGMENTS:
        return segments

    runs = dict(find_repeated_runs([s.text_clean for s in segments]))
    if not runs:
        return segments

    result: List[AudioSegment] = []
    index = 0
    while index < len(segments):
        end = runs.get(index)
        if end is None:
            result.append(segments[index])
            index += 1
            continue

        run = segments[index:end]
        logger.info("طُويت حلقة تكرار: %d مقاطع ← 1 عند %.1f ث (%r)",
                    len(run), run[0].start, run[0].text_clean[:40])
        result.append(AudioSegment(
            id=run[0].id, start=run[0].start, end=run[-1].end,
            # الخام كاملًا — ADR-005
            text_raw=" ".join(s.text_raw for s in run if s.text_raw),
            text_clean=run[0].text_clean,
            words=[w for s in run for w in s.words],
        ))
        index = end

    for number, segment in enumerate(result, start=1):
        segment.id = number
    return result


def _widest_gap(words: List[WordTimestamp]) -> Optional[int]:
    """موضع أوسع فجوة صمت تتجاوز الحدّ، أو ``None``.

    مستقلّ عن ``_split_point`` عمدًا: هذا يقسم على **عطل** (صمت طويل
    داخل مقطع)، وذاك يقسم على **طول** (مقطع أطول من سطر ترجمة مقروء).
    الأول لا يحترم ``MIN_SEGMENT_SECONDS`` لأن الشظية أهون من سطر
    معلّق على الشاشة اثنتي عشرة ثانية.
    """
    widest, index = MAX_INTERNAL_GAP_SECONDS, None
    for position in range(1, len(words)):
        gap = words[position].start - words[position - 1].end
        if gap > widest:
            widest, index = gap, position
    return index


def _split_point(words: List[WordTimestamp]) -> Optional[int]:
    """أفضل موضع لقسمة مقطع، أو ``None`` إن لم يوجد موضع صالح.

    نفضّل الصمت: أكبر فجوة بين كلمتين هي على الأرجح نهاية جملة أو
    وقفة المحاضر. والكلمة المنتهية بعلامة ترقيم تُرجَّح، لأن القسمة
    عندها تُنتج سطر ترجمة وفقرةً يبدآن من أول الكلام لا من وسطه.
    """
    span_start, span_end = words[0].start, words[-1].end
    midpoint = (span_start + span_end) / 2.0
    half = max(1e-6, (span_end - span_start) / 2.0)

    best_index: Optional[int] = None
    best_score = -1.0
    for index in range(1, len(words)):
        previous, current = words[index - 1], words[index]
        # لا نقسم قسمةً تُنتج شظية على أيّ من الطرفين
        if (previous.end - span_start < MIN_SEGMENT_SECONDS
                or span_end - current.start < MIN_SEGMENT_SECONDS):
            continue

        gap = max(0.0, current.start - previous.end)
        # علامة الترقيم تساوي نصف ثانية صمت في الترجيح — تكفي لتفضيل
        # نهاية جملة على فجوة أطول قليلًا في منتصفها.
        sentence = 0.5 if previous.word.rstrip()[-1:] in ".!?؟،؛:…" else 0.0
        # ترجيح القرب من المنتصف. بدونه يفوز آخر موضع صالح دائمًا حين
        # تتساوى الفجوات — لأن خطأ الفاصلة العائمة يتراكم فيجعل الفجوة
        # الأخيرة أكبر بمقدار لا معنى له — فتخرج قسمة مائلة تمامًا
        # (32.8ث و6.8ث) بدل نصفين متوازنين.
        centrality = 0.25 * (1.0 - abs(current.start - midpoint) / half)

        score = gap + sentence + centrality
        if score > best_score + 1e-9:
            best_score, best_index = score, index
    return best_index


def split_long_segments(segments: List[AudioSegment],
                        max_seconds: float = MAX_SEGMENT_SECONDS,
                        prompt: str = "",
                        ) -> List[AudioSegment]:
    """يقسّم المقاطع الأطول من الحدّ على حدود الكلمات، ويعيد الترقيم.

    يحافظ على النصّ كاملًا: القسمة تعيد توزيع الكلمات نفسها، ولا تحذف
    ولا تضيف حرفًا — ``assert_lossless`` (ADR-010) يعتمد على ذلك.

    مقطع بلا توقيت كلمات يُترك كما هو: لا معلومات تكفي لقسمته بأمان.
    """
    result: List[AudioSegment] = []
    queue = list(segments)
    while queue:
        segment = queue.pop(0)
        if len(segment.words) < 2:
            result.append(segment)
            continue

        # فجوة صمت كبيرة تستوجب القسمة مهما كانت المدّة: مقطع من تسع
        # ثوانٍ بداخله صمت أربع ثوانٍ يمرّ من حدّ المدّة، ويُخرج سطر
        # ترجمة معلّقًا على الشاشة طوال الصمت.
        gap_index = _widest_gap(segment.words)
        if segment.end - segment.start <= max_seconds and gap_index is None:
            result.append(segment)
            continue

        index = gap_index if gap_index is not None else _split_point(segment.words)
        if index is None:
            result.append(segment)
            continue

        left_words, right_words = segment.words[:index], segment.words[index:]
        left_text = " ".join(w.word for w in left_words).strip()
        right_text = " ".join(w.word for w in right_words).strip()
        # **كلا** الجزأين يعود إلى الطابور. إعادة الأيمن وحده كانت تترك
        # جزءًا أيسر أطول من الحدّ بلا فحص ثانٍ، فتخرج قسمة واحدة عقيمة
        # (32.8ث و6.8ث) بدل قسمة كاملة. القسمة تُنقص عدد الكلمات دائمًا،
        # فالتكرار ينتهي حتمًا.
        queue[:0] = [
            AudioSegment(id=segment.id, start=segment.start,
                         end=left_words[-1].end, text_raw=left_text,
                         # مقطعٌ مُحي نصُّه النظيف (صدى موجّه أو هلوسة)
                         # لا يعود نصُّه بالقسمة. القسمة تعيد توزيع
                         # الكلمات، لا تُحيي ما حُذف.
                         #
                         # و``prompt`` يُمرَّر هنا لا لأنه أنيق: النصّ
                         # النظيف يُعاد بناؤه من الكلمات **الخام**، فما
                         # حذفه المسار الرئيسي من صدى الموجّه كان يعود
                         # حيًّا كلّما قُسم مقطع — ومقطعٌ مُنظَّف جزئيًّا
                         # (بقي فيه كلامٌ حقيقي) يمرّ من حارس
                         # ``if segment.text_clean`` أعلاه. قيس على
                         # تسجيلات حقيقية (17 نوفمبر 2026): خرج في مستندٍ
                         # «محاضرة تعليمية باللغة العربية الفصحى.» و«نص
                         # مكتوب بعلامات ترقيم صحيحة.» — كلماتُ موجّهنا
                         # تُنسب إلى المعلّم.
                         text_clean=(clean_segment_text(left_text, prompt)
                                     if segment.text_clean else ""),
                         words=left_words),
            AudioSegment(id=segment.id, start=right_words[0].start,
                         end=segment.end, text_raw=right_text,
                         text_clean=(clean_segment_text(right_text, prompt)
                                     if segment.text_clean else ""),
                         words=right_words),
        ]

    for number, segment in enumerate(result, start=1):
        segment.id = number
    return result


class TranscriptionEngine:
    # نموذج واحد مشترك طوال عمر العملية (D-243): كان كل مهمة تُنشئ
    # محرّكًا جديدًا وتُفرّغ النموذج الأصلي (CTranslate2/OpenMP) في
    # خيطها ثم تعيد تحميله في خيط المهمة التالية، وانهار البرنامج
    # أصليًّا عند بدء المهمة الثانية في الجلسة نفسها مرارًا. يبقى
    # النموذج محمّلًا بين المهام ويُحرَّر صراحة عند إغلاق النافذة
    # (release_shared_model) لا في مدمّر نهاية العملية (D-254).
    _shared_cache: dict = {}
    _shared_lock = threading.RLock()

    @classmethod
    def release_shared_model(cls) -> None:
        with cls._shared_lock:
            cls._shared_cache.clear()
        GPUManager.release_memory()

    def __init__(self, config: Optional[TranscriptionConfig] = None) -> None:
        self.config = config or TranscriptionConfig()
        # الإنتاج يُسقط النموذج بعد كل مهمة لتحرير VRAM. أدوات القياس
        # الدفعية تضبط هذه الراية لتحميله مرة واحدة.
        self.keep_model_loaded = False
        # حاجز ثانٍ ضد التنزيل الصامت (ADR-014): حتى لو أخطأ فحص التوفّر،
        # ``local_files_only`` يمنع faster-whisper من الاتصال بالشبكة.
        # يرفعه الـ pipeline فقط بعد إذن صريح من المستخدم.
        self.allow_download = False
        self._cached: Optional[tuple[str, str, WhisperModel]] = None
        #: أسباب فجوات آخر تفريغ — يملؤها ``_refill_gaps``.
        self._gap_report: list[dict] = []
        if self.config.download_root is None:
            from audio.model_manager import default_cache_root
            self.config = self.config.model_copy(
                update={"download_root": default_cache_root()})

    def _effective_prompt(self) -> Optional[str]:
        """موجّه البداية — أسلوب الكتابة فقط، بلا مصطلحات.

        المصطلحات كانت تُدمج هنا، وكان ذلك **عطلًا لا ميزة ضعيفة**:
        ‏faster-whisper يقرأ ``initial_prompt`` من ``previous_tokens``،
        ثم يُصفّر ``prompt_reset_since`` بعد **كل** نافذة لأن إعدادنا
        ``condition_on_previous_text=False``. فالقاموس يصل نافذة واحدة
        (~30 ثانية) ثم يُهمَل إلى الأبد: 0.3٪ من محاضرة ثلاث ساعات.

        المصطلحات انتقلت إلى ``hotwords`` — انظر ``_effective_hotwords``.
        """
        base = (self.config.initial_prompt or "").strip()
        return base or None

    def _effective_hotwords(self) -> Optional[str]:
        """المصطلحات كـ hotwords — تُحقَن في موجّه **كل** نافذة.

        ‏``get_prompt`` في faster-whisper يُدرج ``hotwords`` بلا شرط،
        مستقلةً تمامًا عن ``previous_tokens`` وعن
        ``condition_on_previous_text``. هذا هو المعامل الذي كان يجب
        استعماله منذ البداية.

        الحدّ في المكتبة ``max_length // 2 - 1`` = 223 رمزًا. نقصّ على
        حدود الكلمات لا على حرف عشوائي: قصّ مصطلح في منتصفه يُدخل
        الضجيج بدل أن يمنعه.
        """
        glossary = " ".join((self.config.glossary or "").split())
        if not glossary:
            return None
        if len(glossary) <= _HOTWORDS_CHAR_LIMIT:
            return glossary
        kept: List[str] = []
        length = 0
        for term in glossary.split(" "):
            extra = len(term) + (1 if kept else 0)
            if length + extra > _HOTWORDS_CHAR_LIMIT:
                break
            kept.append(term)
            length += extra
        return " ".join(kept) or None

    def _resolve_threads(self) -> int:
        """عدد الخيوط: الإعداد إن حُدّد، وإلا أنوية المعالج الفعلية.

        الرقم الثابت لا يناسب جهازين مختلفين: أربعة خيوط على معالج
        بثمانية أنوية تترك نصف الأداء، وعلى نواتين تُثقِله بتبديل سياق.
        نترك نواةً للنظام والواجهة حتى لا يتجمّد الجهاز أثناء ساعات
        التفريغ.
        """
        configured = int(self.config.cpu_threads or 0)
        if configured > 0:
            return configured
        import os

        cores = os.cpu_count() or 4
        return max(1, cores - 1) if cores > 2 else cores

    def _vad_options(self) -> Optional[dict]:
        """معاملات VAD الصريحة، أو ``None`` حين يكون VAD معطّلًا.

        كان VAD يعمل بقيم المكتبة الافتراضية بلا وسيلة لضبطه. القيم
        الافتراضية هنا مطابقة لها تمامًا، فالترقية لا تُغيّر سلوكًا —
        لكنها تفتح الباب للقياس والضبط على مادّة حقيقية.
        """
        if not self.config.vad_filter:
            return None
        cfg = self.config
        options = {
            "threshold": cfg.vad_threshold,
            "min_speech_duration_ms": cfg.vad_min_speech_duration_ms,
            "min_silence_duration_ms": cfg.vad_min_silence_duration_ms,
            "speech_pad_ms": cfg.vad_speech_pad_ms,
        }
        # صفر يعني «بلا حدّ» — وهو افتراضي المكتبة (``inf``). لا نمرّر
        # ``inf`` من الإعداد لأن YAML لا يحمله بشكل محمول.
        if cfg.vad_max_speech_duration_s > 0:
            options["max_speech_duration_s"] = cfg.vad_max_speech_duration_s
        return options

    def _resolve_batch_size(self, device: str) -> int:
        """حجم الدفعة الفعلي. ``1`` يعني المسار المتسلسل — وهو الافتراضي.

        ‏CTranslate2 يستطيع فكّ عدّة نوافذ معًا. أعطى ذلك 2.3–6.6× على
        كلام **إنجليزي** بنموذج ``tiny``؛ وعلى المادّة الحقيقية — شرح
        عربي بنموذج الإنتاج ``large-v3-turbo`` — لم يُعطِ مكسبًا
        إطلاقًا (182.7 ث متسلسلًا مقابل 217.7 ث مُجمَّعًا، والتشتّت على
        هذه الآلة أوسع من الفرق).

        فالافتراضي متسلسل: تغييرٌ يُبدّل حدود المقاطع والنصّ بلا مكسب
        مُثبَت لا يصلح افتراضيًا. ``batch_size: 8`` متاح لمن يقيسه على
        عتاده — وعلى بطاقة رسومية قد تختلف الصورة، ولم يُقَس ذلك بعد.

        الدفعة تشترط VAD: المسار المُجمَّع يبني دفعاته من مقاطع الكلام
        التي يكشفها. لو عُطّل VAD نسقط إلى المتسلسل بدل أن ننهار.
        """
        configured = int(getattr(self.config, "batch_size", 0) or 0)
        if configured == 1:
            return 1
        if not self.config.vad_filter:
            if configured > 1:
                logger.warning("التفريغ المُجمَّع يحتاج VAD — العودة إلى المتسلسل.")
            return 1
        if configured > 1:
            return configured
        # تلقائي: الذاكرة على المعالج أضيق منها على البطاقة.
        return 16 if device == "cuda" else 8

    @staticmethod
    def _batched(model: WhisperModel):
        from faster_whisper import BatchedInferencePipeline

        return BatchedInferencePipeline(model=model)

    def _model_reference(self) -> str:
        """مجلد النموذج المحلي إن وُجد، وإلا اسمه.

        التحميل من المجلد لا يمرّ بمخبأ ``huggingface_hub`` إطلاقًا — انظر
        ``ModelManager.local_path``: في 1.16.1 أسقط ``huggingface_hub`` 2.x
        التفريغ على نموذجٍ كامل لأنه رأى روابط المخبأ الرمزية مفقودة. والاسم
        يبقى للتنزيل الأول (بإذن المستخدم) ولنموذجٍ غائب عن المخبأ.
        """
        name = self.config.model_size
        if Path(name).is_dir():
            return name
        from audio.model_manager import ModelManager

        try:
            folder = ModelManager(
                Path(self.config.download_root) if self.config.download_root else None
            ).local_path(name)
        except Exception as exc:                          # noqa: BLE001
            logger.debug(f"تعذّر البحث عن مجلد النموذج المحلي: {exc}")
            folder = None
        if folder is None:
            return name
        logger.info(f"النموذج من مجلده المحلي: {folder}")
        return str(folder)

    def _load_model(self, device: str, compute_type: str) -> WhisperModel:
        if (self.keep_model_loaded and self._cached
                and self._cached[0] == device and self._cached[1] == compute_type):
            return self._cached[2]
        threads = self._resolve_threads()
        reference = self._model_reference()
        key = (reference, device, compute_type, threads,
               str(self.config.download_root or ""))
        with self._shared_lock:
            shared = self._shared_cache.get(key)
        if shared is not None:
            self._cached = (device, compute_type, shared)
            return shared
        logger.info(f"تحميل Whisper ({self.config.model_size}) على "
                    f"{device}/{compute_type} · خيوط={threads} · "
                    f"beam={self.config.beam_size}")

        # تشخيص صريح لأخطر سبب بطء غير مرئي: بيئتا OpenMP في عملية واحدة.
        # بلا هذا السطر يظهر العطل كـ«التفريغ بطيء بلا سبب» ولا شيء
        # يدلّ عليه في السجلّ.
        import sys as _sys

        if "torch" in _sys.modules:
            logger.warning(
                "‏PyTorch محمَّل في هذه العملية مع CTranslate2 — بيئتا "
                "OpenMP تتنازعان الأنوية وقد يتضاعف زمن التفريغ. "
                "لا تُفعّل المحرّكات الاختيارية إلا عند استعمالها فعلًا.")
        if device == "cuda":
            gpu_runtime.activate()
        model = WhisperModel(
            reference,
            device=device,
            compute_type=compute_type,
            cpu_threads=self._resolve_threads(),
            download_root=str(self.config.download_root)
            if self.config.download_root else None,
            local_files_only=not self.allow_download,
        )
        with self._shared_lock:
            # خيطان حمّلا معًا: الأول يبقى المشترك حتى لا يعيش نموذجان.
            model = self._shared_cache.setdefault(key, model)
        self._cached = (device, compute_type, model)
        return model

    def transcribe(
        self,
        audio_path: Path,
        cancel_token: Optional[CancellationToken] = None,
        progress_callback: Optional[Callable[[float, str], None]] = None,
        checkpoint: Optional[Callable[[List[AudioSegment],
                                       List[WordTimestamp], float],
                                      None]] = None,
        resume: Optional[TranscriptionCheckpoint] = None,
    ) -> TranscriptionResult:
        """``checkpoint`` يُستدعى دوريًّا بما اكتمل حتى الآن.

        ``resume`` مقاطعُ تشغيلٍ سابق انقطع؛ حين يُمرَّر يكون
        ``audio_path`` هو **بقيّة** الصوت وحدها، وتُزاح توقيتات المقاطع
        الجديدة بـ ``resume.resume_at`` لتبقى بزمن الصوت الكامل.
        """
        device, compute_type = GPUManager.resolve_device_config(
            self.config.device, self.config.compute_type)
        fallback_used = False
        if device == "cuda":
            # الفحص يسبق العمل: كرتٌ معطوب يُكتشف في ثوانٍ وفي عملية منفصلة،
            # لا بعد دقائق ولا بإسقاط البرنامج.
            if progress_callback:
                progress_callback(0.0, "تجهيز كرت الشاشة للتسريع…")
            reference = self._model_reference()
            if (gpu_runtime.repeatedly_interrupted(reference)
                    or not gpu_runtime.verify(reference, compute_type)):
                logger.info("كرت الشاشة غير صالح للتفريغ الآن — العمل على المعالج.")
                device, compute_type = GPUManager.resolve_device_config("cpu")
                fallback_used = True

        try:
            if device == "cuda":
                with gpu_runtime.running_on_gpu(self._model_reference()):
                    return self._run(audio_path, device, compute_type,
                                     cancel_token, progress_callback,
                                     fallback_used, checkpoint, resume)
            return self._run(audio_path, device, compute_type,
                             cancel_token, progress_callback, fallback_used,
                             checkpoint, resume)
        except Exception as exc:
            # الإلغاء ليس خطأ عتاد — يُمرَّر كما هو
            from core.exceptions import PipelineCancelledError
            if isinstance(exc, PipelineCancelledError):
                raise
            # على الكرت يُعاد **أي** عطل على المعالج: رسائل برامج التعريف لا
            # تُحصر، وعطلٌ سببه الملف نفسه يعود من المعالج برسالته الصحيحة.
            if device != "cuda":
                if isinstance(exc, MemoryError) or "Unable to allocate" in str(exc):
                    raise ResourceAllocationError(
                        "ذاكرة الجهاز لم تكفِ للتفريغ — أغلق البرامج المفتوحة "
                        "(المتصفح وOBS خاصةً) ثم اضغط «ابدأ المعالجة»؛ يُستأنف "
                        f"من حيث توقّف. ({exc})") from exc
                raise ResourceAllocationError(f"فشل التفريغ الصوتي: {exc}") from exc

            logger.warning(f"فشل على CUDA أثناء التحميل أو التنفيذ ({exc}); السقوط إلى CPU.")
            if _is_gpu_error(exc) and "out of memory" not in str(exc).lower():
                gpu_runtime.record_failure(self._model_reference(), str(exc))
            self._cached = None            # يحرّر ذاكرة الكرت قبل الإعادة
            self.release_shared_model()
            device, compute_type = GPUManager.resolve_device_config("cpu")
            fallback_used = True
            if progress_callback:
                progress_callback(0.0, "تعذّر استخدام كرت الشاشة — التحويل إلى المعالج.")
            return self._run(audio_path, device, compute_type,
                             cancel_token, progress_callback, fallback_used,
                             checkpoint, resume)

    # ------------------------------------------------------------------
    @staticmethod
    def find_gaps(segments: List[AudioSegment], start: float, end: float,
                  min_seconds: float) -> List[tuple[float, float]]:
        """فجوات بلا مقاطع أطول من ``min_seconds`` داخل [start, end]."""
        gaps: List[tuple[float, float]] = []
        cursor = start
        for seg in sorted(segments, key=lambda sg: sg.start):
            if seg.start - cursor >= min_seconds:
                gaps.append((cursor, seg.start))
            cursor = max(cursor, seg.end)
        if end - cursor >= min_seconds:
            gaps.append((cursor, end))
        return gaps

    @staticmethod
    def _read_wav_slice(path: Path, start: float, end: float):
        """مقطع من WAV أحادي 16 بت كمصفوفة float32 — بلا تحميل الملفّ كلّه.

        محاضرة ثلاث ساعات مفكوكةً كاملةً ≈ 700MB ذاكرة؛ الفجوة ثوانٍ.
        """
        import wave

        import numpy as np

        with wave.open(str(path), "rb") as handle:
            if handle.getsampwidth() != 2 or handle.getnchannels() != 1:
                return None, 0
            rate = handle.getframerate()
            first = max(0, int(start * rate))
            handle.setpos(min(first, handle.getnframes()))
            frames = handle.readframes(max(0, int((end - start) * rate)))
        samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32)
        return samples / 32768.0, rate

    #: عتبات Whisper المرجعية لرفض فكٍّ فاشل — تُطبَّق هنا يدويًّا لأن
    #: ``temperature=0`` يُلغي إعادة المحاولة التي كانت تستعملها.
    REFILL_MAX_COMPRESSION = 2.4
    REFILL_MIN_AVG_LOGPROB = -1.0

    def _untrustworthy(self, piece) -> bool:
        """مقطعٌ مكرَّر (نسبة ضغط عالية) أو منخفض الثقة جدًّا."""
        ratio = getattr(piece, "compression_ratio", None)
        logprob = getattr(piece, "avg_logprob", None)
        no_speech = getattr(piece, "no_speech_prob", None)
        if isinstance(ratio, (int, float)) and ratio > self.REFILL_MAX_COMPRESSION:
            return True
        if isinstance(logprob, (int, float)) and logprob < self.REFILL_MIN_AVG_LOGPROB:
            return True
        return (isinstance(no_speech, (int, float)) and no_speech > 0.6
                and isinstance(logprob, (int, float)) and logprob < -0.5)

    def _refill_gaps(self, model, options: dict, audio_path: Path,
                     segments: List[AudioSegment], offset: float,
                     duration: float, cancel_token, progress_callback
                     ) -> List[AudioSegment]:
        """يعيد تفريغ الفجوات التي فيها صوت، بلا VAD. انظر ``gap_refill``."""
        import numpy as np

        cfg = self.config
        # الأزمنة هنا بزمن الملفّ الممرَّر (بقيّة الصوت عند الاستئناف)
        # الفجوة تُقاس من **الكلمات** لا من حدود المقاطع الخام. رُصد في
        # تشغيل الواجهة: مقطعٌ خام واحد امتدّ فوق الفجوة 3:13–4:42 كلّها
        # (كلمات قليلة في طرفيه)، فلم تُرَ فجوةٌ فلم يُسَدّ شيء — ثم كشفتها
        # ``split_long_segments`` بعد ذلك بتقسيمه على توقيت الكلمات.
        local: List[AudioSegment] = []
        for sg in segments:
            spans = ([(w.start, w.end) for w in sg.words if w.end > w.start]
                     or [(sg.start, sg.end)])
            for start, end in spans:
                local.append(AudioSegment(id=sg.id, start=start - offset,
                                          end=end - offset, text_raw="",
                                          text_clean=""))
        gaps = self.find_gaps(local, 0.0, duration, cfg.gap_refill_min_seconds)
        #: سبب كل فجوة يُحفظ في ``engine["gaps"]`` فيقرؤه تقرير الجودة. كان
        #: يُكتب في السجلّ وحده («3 فيها صوت · 3 صامتة»)، فيرى المستخدم في
        #: quality.json «47 ثانية بلا تفريغ» ولا يعرف أهي صمتٌ أم كلامٌ ضاع.
        report = self._gap_report
        if not gaps:
            logger.info(f"سدّ الفجوات: لا فجوة ≥ {cfg.gap_refill_min_seconds:.0f} ث "
                        f"(مدّة {duration:.0f} ث، {len(local)} مقطعًا).")
            return []

        # ‏``temperature=0``: بلا تسلسل الحرارات الاحتياطي. على صوتٍ صعب
        # يُعاد فكّ النافذة حتى ستّ مرّات — وهو ما جعل السدّ يستغرق
        # ~8 دقائق لـ4 فجوات في القياس الأول، وأنتج حلقة «ونشونا» ×37.
        refill_options = dict(options, vad_filter=False, vad_parameters=None,
                              temperature=0.0)
        added: List[AudioSegment] = []
        audible = skipped = rejected = 0
        for number, (gap_start, gap_end) in enumerate(gaps, start=1):
            if cancel_token:
                cancel_token.raise_if_cancelled()
            try:
                samples, rate = self._read_wav_slice(audio_path, gap_start, gap_end)
            except Exception as exc:                # noqa: BLE001
                logger.warning(f"سدّ الفجوات أُوقف: تعذّرت قراءة الصوت ({exc}).")
                return added
            if samples is None or rate != 16000 or not len(samples):
                logger.warning(
                    f"سدّ الفجوات أُوقف: الصوت ليس WAV أحاديًّا 16kHz "
                    f"({audio_path.name}، معدّل {rate}).")
                return added
            rms = float(np.sqrt(np.mean(np.square(samples))))
            level = 20.0 * np.log10(max(rms, 1e-9))
            entry = {"start": round(gap_start + offset, 1),
                     "end": round(gap_end + offset, 1),
                     "level_dbfs": round(level, 1)}
            report.append(entry)
            if level < cfg.gap_refill_min_rms_dbfs:
                skipped += 1
                entry["reason"] = "silent"
                continue
            audible += 1
            added_before = len(added)
            if progress_callback:
                progress_callback(
                    min(1.0, gap_end / duration) if duration else 1.0,
                    f"سدّ فجوات التفريغ {number} من {len(gaps)}…")
            pieces, _info = model.transcribe(samples, **refill_options)
            shift = gap_start + offset
            for piece in pieces:
                if self._untrustworthy(piece):
                    rejected += 1
                    continue
                start = piece.start + shift
                end = min(piece.end + shift, gap_end + offset)
                raw = piece.text.strip()
                clean = clean_segment_text(raw, self._effective_prompt() or "")
                if not clean or end <= start:
                    continue
                piece_words = [
                    WordTimestamp(word=w.word.strip(), start=w.start + shift,
                                  end=w.end + shift,
                                  probability=getattr(w, "probability", None))
                    for w in (piece.words or [])]
                added.append(AudioSegment(id=0, start=start, end=end,
                                          text_raw=raw, text_clean=clean,
                                          words=piece_words))
            # صوتٌ أُعيد تفريغه فأضاف كلامًا، أو صوتٌ لم يُخرج شيئًا موثوقًا
            # (موسيقى، ضجيج، كلام غير مفهوم) — الثاني هو ما يستحقّ المراجعة.
            entry["reason"] = ("refilled" if len(added) > added_before
                               else "audible_untranscribed")
        covered = sum(sg.end - sg.start for sg in added)
        logger.info(
            f"سدّ الفجوات: {len(gaps)} فجوة ≥ {cfg.gap_refill_min_seconds:.0f} ث · "
            f"{audible} فيها صوت · {skipped} صامتة · "
            f"أُضيف {len(added)} مقطعًا ({covered:.0f} ث) · "
            f"رُفض {rejected} غير موثوق")
        return added

    # ------------------------------------------------------------------
    #: 1.21.1: faster-whisper يحسب طيف الصوت **كلّه** دفعةً واحدة قبل أوّل
    #: مقطع. تسجيل 77 دقيقة طلب 1.38 GiB لمصفوفة واحدة فسقط التفريغ على
    #: جهازٍ ذاكرته مشغولة (E4001). الصوت الطويل يُفرَّغ نوافذَ متتالية.
    WINDOW_SECONDS = 600.0
    #: لا تقسيم تحت هذا: مقطعٌ قصير يتّسع في الذاكرة، والحدّ يكلّف قليلًا.
    WINDOW_MIN_TOTAL = 900.0
    #: يُقطع عند أهدأ نصف ثانية في آخر هذه المدّة من النافذة — لا وسط كلمة.
    WINDOW_SEARCH_SECONDS = 30.0

    #: أهدأ نصف ثانية تُعدّ صمتًا تحت هذا (RMS ≈ −40 dBFS). فوقه: الكلام
    #: متّصل عبر الحدّ، فيُعاد آخر مقطع في النافذة التالية (انظر ``_windowed``).
    SILENCE_RMS = 0.01

    _window_total = 0.0

    def _quiet_cut(self, audio_path: Path, target: float) -> tuple[float, bool]:
        """أهدأ لحظة في [target - بحث، target]، وهل هي صمتٌ فعلًا."""
        import numpy as np

        start = max(0.0, target - self.WINDOW_SEARCH_SECONDS)
        samples, rate = self._read_wav_slice(audio_path, start, target)
        if samples is None or not rate or len(samples) < rate:
            return target, False
        step = rate // 2
        usable = len(samples) - len(samples) % step
        energy = (samples[:usable].reshape(-1, step) ** 2).mean(axis=1)
        quietest = int(np.argmin(energy))
        silent = float(np.sqrt(energy[quietest])) < self.SILENCE_RMS
        return start + quietest * 0.5 + 0.25, silent

    def _windowed(self, run_one, audio_path: Path, cancel_token=None):
        """``(مولّد (مقطع، إزاحة), info)`` — نافذة واحدة أو نوافذ متتالية.

        النوافذ تُقرأ من WAV مباشرةً (‏``_read_wav_slice``)، فلا يُفكّ الملف
        كلّه ولا يُحسب طيفه كلّه. غير WAV (أو قصير) ⇒ الطريق القديم كما هو.

        **الحدّ لا يقطع كلامًا.** يُختار عند أهدأ نصف ثانية؛ فإن لم تكن صمتًا
        (كلامٌ متّصل) يُسقَط آخر مقطع في النافذة وتبدأ التالية من بدايته،
        فتُفرَّغ الكلمة العابرة للحدّ كاملةً مرّةً واحدة — لا مقطوعةً ولا مكرّرة.
        """
        import wave

        self._window_total = 0.0
        try:
            with wave.open(str(audio_path), "rb") as handle:
                total = handle.getnframes() / float(handle.getframerate())
                # faster-whisper يفترض 16 kHz للمصفوفات (يُعيد عيّنة الملفّات وحدها)
                plain = (handle.getsampwidth() == 2 and handle.getnchannels() == 1
                         and handle.getframerate() == 16000)
        except Exception:                               # noqa: BLE001
            total, plain = 0.0, False
        if not plain or total < self.WINDOW_MIN_TOTAL:
            segments, info = run_one(str(audio_path))
            return ((seg, 0.0) for seg in segments), info

        self._window_total = total
        windows = max(2, round(total / self.WINDOW_SECONDS))
        logger.info(f"الصوت {humanize_duration(total)} — يُفرَّغ على نحو "
                    f"{windows} نوافذ لتوفير الذاكرة.")

        def plan(start: float) -> tuple[float, bool]:
            """نهاية النافذة التي تبدأ عند ``start``، وهل الحدّ صمت."""
            if total - start <= self.WINDOW_SECONDS * 1.5:
                return total, True
            cut, silent = self._quiet_cut(audio_path, start + self.WINDOW_SECONDS)
            return max(cut, start + self.WINDOW_SEARCH_SECONDS), silent

        def run(start: float, end: float):
            samples, _rate = self._read_wav_slice(audio_path, start, end)
            try:
                return run_one(samples)
            finally:
                del samples

        first_end, first_silent = plan(0.0)
        first_segments, info = run(0.0, first_end)

        def generate():
            start, end, silent, segments = 0.0, first_end, first_silent, first_segments
            while True:
                held = None
                for seg in segments:
                    if held is not None:
                        yield held, start
                    held = seg
                next_start = end
                if held is not None:
                    restart = start + float(held.start)
                    # حدٌّ وسط كلام: المقطع الأخير قد يحمل كلمة مبتورة —
                    # يُعاد مع النافذة التالية بدل أن يُكتب ناقصًا. الشرط
                    # الثاني يضمن التقدّم (مقطعٌ يملأ النافذة كلّها يُبقى).
                    if (end < total and not silent
                            and restart > start + self.WINDOW_SEARCH_SECONDS):
                        next_start = restart
                    else:
                        yield held, start
                if end >= total:
                    return
                if cancel_token:
                    cancel_token.raise_if_cancelled()
                start = next_start
                end, silent = plan(start)
                segments, _info = run(start, end)

        return generate(), info

    # ------------------------------------------------------------------
    def _run(
        self,
        audio_path: Path,
        device: str,
        compute_type: str,
        cancel_token: Optional[CancellationToken],
        progress_callback: Optional[Callable[[float, str], None]],
        fallback_used: bool,
        checkpoint: Optional[Callable] = None,
        resume: Optional[TranscriptionCheckpoint] = None,
    ) -> TranscriptionResult:
        model: Optional[WhisperModel] = None
        try:
            model = self._load_model(device, compute_type)
            cfg = self.config
            options = dict(
                language=cfg.language,
                vad_filter=cfg.vad_filter,
                vad_parameters=self._vad_options(),
                word_timestamps=cfg.word_timestamps,
                beam_size=cfg.beam_size,
                # حاسم للعربية: يمنع تسرّب السياق وحلقات التكرار
                condition_on_previous_text=cfg.condition_on_previous_text,
                no_speech_threshold=cfg.no_speech_threshold,
                compression_ratio_threshold=cfg.compression_ratio_threshold,
                initial_prompt=self._effective_prompt(),
                # المصطلحات تصل كل نافذة، لا أول ثلاثين ثانية فقط
                hotwords=self._effective_hotwords(),
                # يمنع اختلاق نصّ فوق الصمت — أشهر عطل عربي: «شكرًا لكم»
                # تتكرّر صفحةً كاملة. شرطه (توقيت الكلمات) مُفعَّل أصلًا.
                hallucination_silence_threshold=cfg.hallucination_silence_threshold,
            )
            batch_size = self._resolve_batch_size(device)
            if batch_size > 1:
                transcriber = self._batched(model)

                def run_one(audio):
                    return transcriber.transcribe(audio, batch_size=batch_size, **options)
            else:
                def run_one(audio):
                    return model.transcribe(audio, **options)
            segments_iter, info = self._windowed(run_one, audio_path, cancel_token)

            # ``offset`` زمنُ ما فُرّغ في تشغيلٍ سابق. الصوت المُمرَّر
            # هنا بقيّةٌ تبدأ من الصفر، فتوقيتاتها تُزاح لتبقى بزمن
            # الصوت الكامل — وإلا حملت الصورُ والترجمة توقيتًا خاطئًا.
            offset = resume.resume_at if resume else 0.0
            remaining_total = float(self._window_total
                                    or getattr(info, "duration", 0.0) or 0.0)
            # المقام هو الصوت **الكامل**: بعد استئنافٍ عند الساعة الرابعة
            # يجب أن يبدأ الشريط من 80٪ لا من الصفر.
            total = ((resume.audio_seconds if resume else 0.0)
                     or (remaining_total + offset))
            started_at = time.monotonic()
            if remaining_total > 0:
                if offset > 0:
                    logger.info(
                        f"استئناف التفريغ من {humanize_duration(offset)} — "
                        f"بقي {humanize_duration(remaining_total)}")
                else:
                    logger.info(
                        f"مدة الصوت {humanize_duration(total)} — بدء التفريغ")
            segments: List[AudioSegment] = list(resume.segments) if resume else []
            words: List[WordTimestamp] = list(resume.words) if resume else []
            raw_parts: List[str] = []
            clean_parts: List[str] = []
            last_emit = -1.0
            last_checkpoint = time.monotonic()

            # استهلاك المولّد داخل try — هنا تقع أخطاء CUDA فعليًا
            for index, (seg, shift) in enumerate(segments_iter,
                                                 start=len(segments) + 1):
                # ``shift``: بداية النافذة داخل الصوت المُمرَّر (1.21.1).
                base = offset + shift
                if cancel_token:
                    cancel_token.raise_if_cancelled()
                    cancel_token.wait_if_paused()

                raw = seg.text.strip()
                # الموجّه يُمرَّر: النموذج يُعيده بدل الكلام حين يضعف
                # الصوت، فيصل نصّ موجّهنا إلى مستند المعلّم.
                clean = clean_segment_text(raw, self._effective_prompt() or "")
                raw_parts.append(raw)
                if clean:
                    clean_parts.append(clean)

                seg_words = [
                    WordTimestamp(word=w.word.strip(),
                                  start=w.start + base, end=w.end + base,
                                  probability=getattr(w, "probability", None))
                    for w in (seg.words or [])
                ]
                words.extend(seg_words)
                segments.append(AudioSegment(
                    id=index, start=seg.start + base, end=seg.end + base,
                    text_raw=raw, text_clean=clean, words=seg_words,
                ))

                # نقطة الحفظ: كل ``CHECKPOINT_SECONDS`` من زمن **المعالجة**
                # لا من زمن الصوت. الحدّ على الأول لأن المطلوب تحديد ما
                # يُفقد بالانقطاع، وهو يُقاس بالدقائق الضائعة لا بالثواني
                # المُفرَّغة. وتُمرَّر المقاطع الخام قبل إعادة التشكيل.
                now = time.monotonic()
                if checkpoint and now - last_checkpoint >= CHECKPOINT_SECONDS:
                    last_checkpoint = now
                    checkpoint(list(segments), list(words),
                               segments[-1].end)

                # خنق التحديثات: مرة كل ثانيتين من زمن الفيديو، لا كل مقطع
                if (progress_callback and total > 0
                        and seg.end + base - last_emit >= 2.0):
                    last_emit = seg.end + base
                    fraction = min(1.0, (seg.end + base) / total)
                    # الوقت المتبقي: بدونه تبدو النسبة الزاحفة وكأن
                    # البرنامج متجمد، والمستخدم يلغي عملًا سليمًا
                    # المعدّل من صوت **هذا التشغيل** وحده: بعد استئنافٍ عند
                    # 80٪ كانت النسبة الكلّية تُقسَم على دقائق قليلة من
                    # العمل فيخرج «متبقٍ» أقصر من الحقيقة بأضعاف.
                    run_fraction = (min(1.0, (seg.end + shift) / remaining_total)
                                    if remaining_total > 0 else fraction)
                    remaining = estimate_remaining(
                        time.monotonic() - started_at, run_fraction)
                    eta = (f" · متبقٍ ~{humanize_duration(remaining)}"
                           if remaining is not None else "")
                    progress_callback(
                        fraction,
                        f"التفريغ {fraction * 100:.1f}% "
                        f"({(seg.end + base) / 60:.0f} من "
                        f"{total / 60:.0f} دقيقة){eta}")

            self._gap_report = []
            if not (cfg.vad_filter and cfg.gap_refill):
                logger.info(f"سدّ الفجوات معطَّل (vad_filter={cfg.vad_filter}، "
                            f"gap_refill={cfg.gap_refill}).")
            if cfg.vad_filter and cfg.gap_refill:
                local = [sg for sg in segments if sg.end > offset]
                refilled = self._refill_gaps(
                    model, options, audio_path, local, offset,
                    remaining_total, cancel_token, progress_callback)
                if refilled:
                    segments = sorted(segments + refilled, key=lambda sg: sg.start)
                    for new_id, sg in enumerate(segments, start=1):
                        sg.id = new_id
                    words = sorted((w for sg in segments for w in sg.words),
                                   key=lambda w: w.start)

            # ترتيب مقصود: الطيّ أولًا ثم القسمة. حلقة التكرار تُطوى
            # إلى مقطع واحد قد يكون طويلًا، فتقسمه الخطوة التالية.
            before = len(segments)
            segments = collapse_repeated_segments(segments)
            segments = split_long_segments(
                segments, prompt=self._effective_prompt() or "")
            if len(segments) != before:
                logger.info("إعادة تشكيل المقاطع: %d ← %d", before, len(segments))
            # يُعاد بناء النصّ المجمّع دائمًا: الطيّ يغيّر ``text_clean``
            # حتى حين لا يتغيّر عدد المقاطع.
            raw_parts = [s.text_raw for s in segments if s.text_raw]
            clean_parts = [s.text_clean for s in segments if s.text_clean]

            return TranscriptionResult(
                language=getattr(info, "language", self.config.language),
                full_text_raw=" ".join(raw_parts),
                full_text_clean=" ".join(clean_parts),
                segments=segments,
                words=words,
                engine={
                    "name": "faster-whisper",
                    "model": self.config.model_size,
                    "device": device,
                    "compute_type": compute_type,
                    "fallback_used": fallback_used,
                    "gaps": list(self._gap_report),
                },
            )
        finally:
            # النموذج المشترك لا يُفرَّغ بين مهمتين (D-243)؛ تحريره
            # الصريح عند إغلاق النافذة. غير المشترك يُفرَّغ كما كان.
            with self._shared_lock:
                shared = model is not None and any(
                    cached is model
                    for cached in self._shared_cache.values())
            if not shared and not self.keep_model_loaded:
                del model
                GPUManager.release_memory()
