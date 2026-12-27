"""توليد الحزمة التعليمية من التفريغ — أسئلة وأهداف ومسرد وبطاقات.

**الفكرة كلّها في سطر واحد من المُوجِّه:** النموذج لا يُسأل عن التوقيت
ولا يُترك ليتحدّث عن «موضوع المحاضرة». يُعطى مقاطع **مرقّمة** بأرقامها
الحقيقية من ``transcription.json``، ويُطالَب بأن يُرفق مع كل عنصر
يكتبه أرقام المقاطع التي بناه منها. ثم تفحص ``ai/study_verify`` تلك
الأرقام فعلًا وتُسقط ما لا يصحّ.

فالنتيجة ليست «أسئلة عن الشبكات» بل أسئلة عن **ما قاله هذا المحاضر في
هذه الدقيقة**، ولكل سؤال مرجعٌ يقفز إليه المعلّم ليتأكّد بنفسه. وهذا
هو الفرق الذي يجعل الأداة تُستعمل مرّتين.

**عقد الفشل منقول من ``ai/rewriter``:** فشلُ دفعة لا يُسقط البقية،
وفشلُ الحزمة كلّها لا يُفشل المهمة — يخرج المستند كما يخرج اليوم
بالضبط. والمسار بلا نموذج (``ai/study_terms``) يظلّ يُنتج قائمة
مصطلحات لمن لا يملك مزوّدًا أصلًا.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

from ai.providers import (
    LLMProvider,
    ResponseTruncatedError,
    RewriteUnavailableError,
    complete_with_retry,
)
from ai.rewriter import _extract_json
from ai.study_terms import build_glossary
from ai.study_verify import verify
from config.schemas import (
    AudioSegment,
    DocumentPlan,
    Flashcard,
    GlossaryTerm,
    KeyframeMetadata,
    LearningObjective,
    QuizQuestion,
    StudyPack,
    TranscriptionResult,
)
from utils.logger import logger

SYSTEM_PROMPT = """أنت مصمّم مواد تعليمية عربي. أمامك مقاطع مرقّمة من تفريغ محاضرة.

القواعد الملزمة:
1. لا تكتب شيئًا ليس في المقاطع المعطاة. لا معلومة من معرفتك العامة عن الموضوع.
2. لكل عنصر تكتبه أرفق "s": قائمة أرقام المقاطع التي بنيته منها، من الأرقام
   المعطاة لك حرفيًا. أي عنصر بلا مصدر صحيح يُرفض ويُهمل.
3. أسئلة الاختيار من متعدد: أربعة خيارات، و"answer" نصٌّ **مطابق حرفيًا**
   لأحد الخيارات. لا تكتب حرفًا ولا رقمًا مكان الإجابة.
4. الخيارات الخاطئة معقولة ومن مجال المحاضرة نفسها — لا خيارات سخيفة
   يستبعدها الطالب بلا تفكير.
5. لا تسأل عن الحشو ولا عن ترتيب الكلام («ماذا ذكر المحاضر أولًا؟»)،
   ولا عن ألفاظ بعينها. اسأل عن المعنى والمفهوم.
6. الهدف التعليمي يبدأ بفعل قابل للقياس: «يشرح»، «يميّز بين»، «يحسب».
7. التعريف في المسرد جملة واحدة مما ورد في المقاطع لا من عندك.
8. اكتب بالعربية الفصحى. أبقِ المصطلح الأجنبي كما ورد حرفيًا.
9. بطاقات المراجعة: بطاقة واحدة لكل مفهوم أو مصطلح رئيسي في المقاطع —
   لا تكتفِ بثلاثة إن كانت المفاهيم أكثر. وجه كل بطاقة سؤال عربي كامل
   ينتهي بـ«؟» (لا مصطلح مفرد وحده)، وظهرها الإجابة المختصرة من
   المقاطع. لا تكرّر المفهوم نفسه بصياغتين ولا إجابة واحدة لسؤالين
   متقاربين.

أعِد **JSON فقط** بلا أي نص خارجه:
{"objectives": [{"text": "يميّز بين TCP و UDP", "s": [12, 13]}],
 "glossary": [{"term": "TCP", "definition": "بروتوكول يضمن الوصول والترتيب", "s": [12]}],
 "questions": [{"kind": "mcq", "q": "نص السؤال؟",
                "options": ["الأول", "الثاني", "الثالث", "الرابع"],
                "answer": "الثاني", "why": "سبب الإجابة", "level": "medium", "s": [12]},
               {"kind": "true_false", "q": "عبارة تُحكم بصح أو خطأ",
                "answer": "صح", "why": "", "s": [13]},
               {"kind": "short", "q": "سؤال إجابته سطر", "answer": "الإجابة", "s": [13]}],
 "flashcards": [{"front": "ما المقصود بالمصطلح؟", "back": "الإجابة المختصرة", "s": [12]}]}"""


@dataclass
class StudyConfig:
    enabled: bool = False
    provider: str = "ollama"
    model: str = ""
    base_url: str = ""
    api_key_env: str = ""
    api_key: str = ""
    workspace_id: str = ""
    timeout_seconds: int = 180
    #: حجم الدفعة بالحروف. أصغر من دفعة إعادة الصياغة عمدًا: كتابة سؤال
    #: تحتاج تركيزًا على مقطع بعينه، والسياق الأوسع يُنتج أسئلة عامة.
    batch_chars: int = 2500
    questions_per_batch: int = 3
    max_questions: int = 20
    max_objectives: int = 8
    max_glossary: int = 25
    max_flashcards: int = 30
    #: بطاقة لكل مفهوم في الدفعة (D-308): سقف «حتى ثلاث» القديم
    #: أعطى درس ستة مفاهيم ثلاث بطاقات فقط.
    flashcards_per_batch: int = 8
    #: استكمال المسرد إحصائيًّا بما لم يذكره النموذج. مجّاني ولا يحتاجه.
    augment_glossary: bool = True
    anonymize_names: bool = False


ProgressFn = Callable[[int, int], None]

#: سقف الرموز الأول، ثم سقف الإعادة حين يُقطع الردّ عنده.
FIRST_MAX_TOKENS = 2048
RETRY_MAX_TOKENS = 4096
_CONCISE = ("\n\nأعِد JSON صالحًا فقط، بلا أي نص قبله أو بعده، "
            "وباختصار يضمن اكتماله.")


def _batches(segments: Sequence[AudioSegment],
             batch_chars: int) -> List[List[AudioSegment]]:
    batches: List[List[AudioSegment]] = []
    current: List[AudioSegment] = []
    size = 0
    for segment in segments:
        text = segment.text_clean or segment.text_raw
        if current and size + len(text) > batch_chars:
            batches.append(current)
            current, size = [], 0
        current.append(segment)
        size += len(text)
    if current:
        batches.append(current)
    return batches


def _sample_batches(batches: List[List[AudioSegment]],
                    config: StudyConfig) -> List[List[AudioSegment]]:
    """دفعات موزّعة على كامل المدة بنفس عدد النداءات تقريبًا.

    قرار محمد 2026-12-25 (معاينة موزّعة): الحلقة كانت تمشي من أول
    الاجتماع وتتوقّف عند سقف الأسئلة، فبطاقات اجتماع 85 دقيقة غطّت
    أول 31 دقيقة فقط. عدد الدفعات اللازم لبلوغ السقف معروف سلفًا
    (السقف ÷ أسئلة الدفعة)، فتُختار الدفعات نفسها موزّعةً من أول
    دفعة إلى آخر دفعة بدل أولها متتالية — التكلفة ثابتة والتغطية
    تشمل البداية والوسط والنهاية. اجتماع قصير دفعاته دون اللازم
    يُعالج كله كما كان.
    """
    per_batch = max(1, int(config.questions_per_batch or 1))
    if config.max_questions and config.max_questions > 0:
        needed = math.ceil(config.max_questions / per_batch)
    else:
        needed = len(batches)
    if len(batches) <= needed:
        return batches
    if needed <= 1:
        return batches[:1]
    indices = sorted({round(i * (len(batches) - 1) / (needed - 1))
                      for i in range(needed)})
    logger.info(
        f"الحزمة التعليمية: معاينة موزّعة — {len(indices)} دفعة من "
        f"{len(batches)} على كامل المدة بنفس سقف النداءات.")
    rest = [i for i in range(len(batches)) if i not in set(indices)]
    return [batches[i] for i in indices + rest]


def _cap_evenly(items: list, limit: int) -> list:
    """سقفٌ يقتطع موزّعًا لا من الذيل: الأخير يبقى كما الأول.

    القصّ ``[:limit]`` بعد الفرز الزمني كان سيحذف عناصر نهاية
    الاجتماع وحدها — عكس التغطية الموزّعة التي بُنيت الدفعات لها.
    """
    if limit is None or limit < 0 or len(items) <= limit:
        return items
    if limit == 0:
        return []
    if limit == 1:
        return items[:1]
    indices = sorted({round(i * (len(items) - 1) / (limit - 1))
                      for i in range(limit)})
    return [items[i] for i in indices]


def _render_batch(batch: Sequence[AudioSegment]) -> str:
    """المقاطع مرقّمة بأرقامها الحقيقية — هي مفتاح التتبّع كلّه."""
    return "\n".join(
        f"[{s.id}] {(s.text_clean or s.text_raw).strip()}"
        for s in batch if (s.text_clean or s.text_raw).strip())


def _ints(raw) -> List[int]:
    out: List[int] = []
    for value in (raw or []):
        try:
            out.append(int(value))
        except (TypeError, ValueError):
            continue
    return out


class StudyBuilder:
    """يبني ``StudyPack`` من التفريغ. المزوّد مُحقَن ليكون قابلًا للاختبار."""

    def __init__(self, provider: LLMProvider, config: StudyConfig) -> None:
        self.provider = provider
        self.config = config

    # ------------------------------------------------------------------
    def build(self, plan: DocumentPlan, transcript: TranscriptionResult,
              keyframes: Sequence[KeyframeMetadata] = (),
              progress: Optional[ProgressFn] = None,
              cancel_token=None) -> StudyPack:
        config = self.config
        pack = StudyPack(
            title=plan.title or "",
            generated_by=f"ai:{config.provider}"
                         + (f"/{config.model}" if config.model else ""))

        batches = _sample_batches(
            _batches(transcript.segments, config.batch_chars), config)
        if not batches:
            return pack

        failures = 0
        for index, batch in enumerate(batches, start=1):
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            if progress:
                progress(index, len(batches))
            if len(pack.questions) >= config.max_questions:
                # بلغنا السقف: بقية الدفعات نداءاتٌ تُدفع ثمنها ثم
                # تُقتطع. التوقّف هنا يوفّرها كاملةً.
                break
            try:
                replies = self._request(batch, index)
            except RewriteUnavailableError as exc:
                from ai.providers import FatalProviderError

                if isinstance(exc, FatalProviderError):
                    # رصيد نافد منتصف الحزمة يصعد برسالة التجدّد.
                    raise
                failures += 1
                pack.failures.append(f"الدفعة {index}/{len(batches)}: {exc}")
                logger.warning(
                    f"تعذّرت الحزمة التعليمية للدفعة {index}/{len(batches)}: {exc}")
                # الردّ المقطوع ليس خطأً نهائيًا من المزوّد وإن حمل
                # ``retryable=False``: رُصد (1.15.1، 49 دقيقة) أن قطع الدفعة
                # الأولى عند 2048 رمزًا أوقف العشر الباقية، فخرجت «حزمة
                # تعليمية» بلا سؤال واحد. ``_request`` يعيده بسقف أعلى ثم
                # بنصفين؛ وإن بقي مقطوعًا فالدفعة التالية تستحقّ فرصتها.
                if (not getattr(exc, "retryable", True)
                        and not isinstance(exc, ResponseTruncatedError)
                        and failures == 1):
                    # خطأ نهائي (مفتاح خاطئ، نموذج غير متاح) لن تنجح
                    # معه دفعةٌ تالية. الاستمرار يعني تكرار الفشل نفسه
                    # عشرين مرّة أمام المستخدم.
                    logger.warning("خطأ نهائي من المزوّد — أُوقفت بقية الدفعات.")
                    break
                continue
            except Exception as exc:
                if type(exc).__name__ == "PipelineCancelledError":
                    raise
                failures += 1
                pack.failures.append(f"الدفعة {index}/{len(batches)}: {exc}")
                logger.warning(f"عطل غير متوقّع في الدفعة {index}: {exc}")
                continue

            if not replies:
                failures += 1
                pack.dropped.append(f"ردّ غير صالح في الدفعة {index}")
                continue
            for parsed in replies:
                self._absorb(parsed, pack)

        if failures:
            logger.info(
                f"الحزمة التعليمية: {failures} من {len(batches)} دفعة فشلت — "
                "أُكملت البقية.")

        pack = verify(pack, transcript,
                      [k.ocr_text for k in keyframes if (k.ocr_text or "").strip()])
        if config.augment_glossary:
            _augment_glossary(pack, transcript, keyframes, config.max_glossary)
        _supplement_cards_from_glossary(pack, config.max_flashcards)
        self._apply_caps(pack)
        if config.anonymize_names:
            from document.privacy import scrub_study_pack

            pack = scrub_study_pack(pack, anonymize=True)
        _log_summary(pack)
        return pack

    # ------------------------------------------------------------------
    def _ask(self, batch: Sequence[AudioSegment], max_tokens: int,
             extra: str = "") -> str:
        return complete_with_retry(
            self.provider, SYSTEM_PROMPT, self._user_prompt(batch) + extra,
            max_tokens=max_tokens, timeout=self.config.timeout_seconds)

    def _request(self, batch: Sequence[AudioSegment], index: int,
                 split: bool = True) -> List[Dict]:
        """ردود الدفعة محلّلةً — قائمة فارغة إن لم يصلح أيّ ردّ.

        الردّ المقطوع عند السقف يُعاد مرّةً بسقفٍ أعلى وتعليمة اختصار، ثم
        تُقسم الدفعة نصفين إن بقي مقطوعًا. ``ResponseTruncatedError`` لا
        يخرج من هنا إلا إن قُطع النصفان أيضًا.
        """
        try:
            raw = self._ask(batch, FIRST_MAX_TOKENS)
        except ResponseTruncatedError:
            logger.info(f"الحزمة التعليمية: قُطع ردّ الدفعة {index} عند "
                        f"{FIRST_MAX_TOKENS} رمزًا — إعادة بسقف {RETRY_MAX_TOKENS}.")
            try:
                raw = self._ask(batch, RETRY_MAX_TOKENS, _CONCISE)
            except ResponseTruncatedError:
                if not split or len(batch) < 2:
                    raise
                half = len(batch) // 2
                logger.info(f"الحزمة التعليمية: الدفعة {index} ما زالت مقطوعة "
                            "— تُقسم نصفين.")
                replies: List[Dict] = []
                for part in (batch[:half], batch[half:]):
                    replies.extend(self._request(part, index, split=False))
                return replies

        parsed = _extract_json(raw)
        if not isinstance(parsed, dict):
            # رُصد: الدفعة الوحيدة لتسجيلٍ حقيقي ردٌّ غير صالح ⇒ حزمة بلا
            # سؤال واحد. الأرجح نصٌّ حول الـJSON. محاولةٌ واحدة بسقفٍ أعلى
            # وتعليمةٍ صريحة.
            try:
                parsed = _extract_json(self._ask(batch, RETRY_MAX_TOKENS, _CONCISE))
            except Exception as exc:              # noqa: BLE001
                if type(exc).__name__ == "PipelineCancelledError":
                    raise
                logger.warning(f"فشلت إعادة محاولة الدفعة {index}: {exc}")
        return [parsed] if isinstance(parsed, dict) else []

    def _user_prompt(self, batch: Sequence[AudioSegment]) -> str:
        config = self.config
        if config.anonymize_names:
            from ai.rewriter import ANONYMIZE_NOTE
            prefix = ANONYMIZE_NOTE
        else:
            prefix = ""
        return prefix + (
            f"اكتب من المقاطع التالية: هدفًا تعليميًّا أو هدفين، وحتى ثلاثة "
            f"مصطلحات بتعريفاتها، و{config.questions_per_batch} أسئلة متنوّعة "
            f"(اختيار من متعدد، صح/خطأ، سؤال قصير)، وبطاقة مراجعة واحدة "
            f"لكل مفهوم أو مصطلح رئيسي في المقاطع (حتى "
            f"{config.flashcards_per_batch} بطاقات) وجه كل بطاقة سؤال "
            f"عربي كامل ينتهي بـ«؟» لا مصطلح مفرد، وبلا تكرار مفهوم "
            f"بصياغتين.\n"
            f"إن لم تكفِ المقاطع لعنصرٍ ما، اترك قائمته فارغة — لا تملأها "
            f"بما ليس فيها.\n\n"
            f"المقاطع:\n{_render_batch(batch)}")

    @staticmethod
    def _absorb(parsed: Dict, pack: StudyPack) -> None:
        """يحوّل ردّ النموذج إلى عناصر العقد. التحقّق يأتي لاحقًا."""
        for entry in parsed.get("objectives") or []:
            if isinstance(entry, dict) and entry.get("text"):
                pack.objectives.append(LearningObjective(
                    text=str(entry["text"]), segment_ids=_ints(entry.get("s"))))

        for entry in parsed.get("glossary") or []:
            if isinstance(entry, dict) and entry.get("term"):
                pack.glossary.append(GlossaryTerm(
                    term=str(entry["term"]),
                    definition=str(entry.get("definition") or ""),
                    origin="ai", segment_ids=_ints(entry.get("s"))))

        for entry in parsed.get("questions") or []:
            if not isinstance(entry, dict):
                continue
            question = entry.get("q") or entry.get("question")
            if not question:
                continue
            kind = str(entry.get("kind") or "mcq").strip().lower()
            if kind not in ("mcq", "true_false", "short"):
                kind = "mcq"
            level = str(entry.get("level") or "medium").strip().lower()
            pack.questions.append(QuizQuestion(
                kind=kind, question=str(question),
                options=[str(o) for o in (entry.get("options") or [])],
                answer=str(entry.get("answer") or ""),
                explanation=str(entry.get("why")
                                or entry.get("explanation") or ""),
                difficulty=level if level in ("easy", "medium", "hard")
                else "medium",
                segment_ids=_ints(entry.get("s"))))

        for entry in parsed.get("flashcards") or []:
            if isinstance(entry, dict) and entry.get("front"):
                pack.flashcards.append(Flashcard(
                    front=str(entry["front"]),
                    back=str(entry.get("back") or ""),
                    segment_ids=_ints(entry.get("s"))))

    def _apply_caps(self, pack: StudyPack) -> None:
        config = self.config
        pack.objectives = _cap_evenly(pack.objectives,
                                      config.max_objectives)
        pack.glossary = pack.glossary[:config.max_glossary]
        pack.questions = _cap_evenly(pack.questions, config.max_questions)
        pack.flashcards = _cap_evenly(pack.flashcards,
                                      config.max_flashcards)


# ---------------------------------------------------------------------
def _augment_glossary(pack: StudyPack, transcript: TranscriptionResult,
                      keyframes: Sequence[KeyframeMetadata],
                      limit: int) -> None:
    """يُكمل المسرد بمصطلحات نصّ الشاشة التي لم يذكرها النموذج.

    المصطلح المكتوب على الشاشة أوثق من المنطوق: لا يحمل خطأ تفريغ
    أصلًا. وإغفال النموذج له شائع لأنه يمرّ في الكلام عَرَضًا.
    """
    from ai.study_verify import fold

    known = {fold(term.term) for term in pack.glossary}
    for candidate in build_glossary(transcript, keyframes, limit=limit):
        if len(pack.glossary) >= limit:
            break
        if fold(candidate.term) not in known:
            known.add(fold(candidate.term))
            pack.glossary.append(candidate)


def _supplement_cards_from_glossary(pack: StudyPack, limit: int) -> None:
    """بطاقة لكل مفهوم معرّف في المسرد لم تغطِّه بطاقة (D-308).

    النموذج قد يعرّف ستة مفاهيم في المسرد ويكتب ثلاث بطاقات فقط؛
    المفهوم المعرّف بمصدر موثّق يستحق بطاقته من تعريفه نفسه بلا
    نداء إضافي ولا معلومة جديدة. مصطلح بلا تعريف أو بلا مقطع مصدر
    (مشتق إحصائيًّا) لا تُخترع له بطاقة هنا.
    """
    from ai.study_verify import fold, is_near_duplicate_card, question_front

    if limit and limit > 0 and len(pack.flashcards) >= limit:
        return
    covered = fold(" ".join(
        f"{card.front} {card.back}" for card in pack.flashcards))
    for term in pack.glossary:
        if limit and limit > 0 and len(pack.flashcards) >= limit:
            break
        definition = " ".join((term.definition or "").split())
        if not definition or not term.segment_ids:
            continue
        if fold(term.term) and fold(term.term) in covered:
            continue
        front = question_front(term.term)
        if is_near_duplicate_card(front, definition, pack.flashcards):
            continue
        pack.flashcards.append(Flashcard(
            front=front, back=definition,
            segment_ids=list(term.segment_ids),
            source_start=term.source_start, source_end=term.source_end))
        covered += " " + fold(f"{front} {definition}")
    pack.flashcards.sort(key=lambda card: (
        card.source_start is None, card.source_start or 0.0))


def _local_flashcards(plan: DocumentPlan,
                      transcript: TranscriptionResult,
                      glossary, limit: int) -> List[Flashcard]:
    """بطاقات استخراجية بلا نموذج (D-308): سؤال عن المصطلح وظهره
    نصّ المقطع الذي ورد فيه حرفيًّا — لا تعريف مخترع.

    المحلي كان يخرج صفر بطاقات فيُكتشف الغياب بعد اكتمال المعالجة.
    إن لم يُعثر على مصطلح في مقطع بعينه تُبنى بطاقة لكل قسم من
    الخطة ظهرها ملخصه أو أول مقطع فيه، فلا صفر صامت متى وُجد كلام.
    """
    from ai.study_verify import fold, is_near_duplicate_card, question_front

    cards: List[Flashcard] = []
    segments = [s for s in transcript.segments
                if (s.text_clean or s.text_raw or "").strip()]
    folded = [(s, fold(s.text_clean or s.text_raw or "")) for s in segments]
    for term in glossary:
        if limit and limit > 0 and len(cards) >= limit:
            break
        key = fold(term.term)
        if not key:
            continue
        hit = next((s for s, text in folded if key in text), None)
        if hit is None:
            continue
        back = " ".join((hit.text_clean or hit.text_raw).split())
        if len(back) > 280:
            back = back[:280].rstrip() + "…"
        front = question_front(term.term)
        if is_near_duplicate_card(front, back, cards):
            continue
        cards.append(Flashcard(
            front=front, back=back, segment_ids=[hit.id],
            source_start=hit.start, source_end=hit.end))
    if not cards:
        for section in plan.sections:
            if limit and limit > 0 and len(cards) >= limit:
                break
            title = " ".join((section.title or "").split())
            if not title:
                continue
            start = section.start_timestamp or 0.0
            hit = next((s for s in segments if s.end >= start), None)
            back = " ".join((section.summary or "").split())
            if not back and hit is not None:
                back = " ".join((hit.text_clean or hit.text_raw).split())[:280]
            if not back:
                continue
            front = f"ما أهم ما ورد في قسم «{title}»؟"
            if is_near_duplicate_card(front, back, cards):
                continue
            cards.append(Flashcard(
                front=front, back=back,
                segment_ids=[hit.id] if hit is not None else [],
                source_start=hit.start if hit is not None else start,
                source_end=hit.end if hit is not None else None))
    cards.sort(key=lambda card: (
        card.source_start is None, card.source_start or 0.0))
    return cards


def build_without_model(plan: DocumentPlan, transcript: TranscriptionResult,
                        keyframes: Sequence[KeyframeMetadata] = (),
                        limit: int = 25,
                        max_flashcards: int = 30) -> StudyPack:
    """المسار بلا مزوّد: مصطلحات وبطاقات استخراجية، بلا ادّعاء تعريفات.

    تُستدعى حين يكون التوليد مطلوبًا والمزوّد غير متاح (محلي غير
    مشغّل مثلًا). تخرج حزمة صغيرة صادقة بدل لا شيء — مصطلحاتها
    تُلصق في خانة «مصطلحات المادة» فترفع دقّة تفريغ المحاضرة
    التالية، وبطاقاتها من نصّ المقاطع نفسه (D-308).
    """
    pack = StudyPack(title=plan.title or "", generated_by="screen")
    pack.glossary = build_glossary(transcript, keyframes, limit=limit)
    pack.flashcards = _local_flashcards(
        plan, transcript, pack.glossary, max_flashcards)
    from document.privacy import scrub_study_pack
    pack = scrub_study_pack(pack, anonymize=True)
    _log_summary(pack)
    return pack


def _log_summary(pack: StudyPack) -> None:
    line = (f"الحزمة التعليمية: {len(pack.objectives)} هدفًا · "
            f"{len(pack.glossary)} مصطلحًا · {len(pack.questions)} سؤالًا · "
            f"{len(pack.flashcards)} بطاقة")
    if pack.failures:
        line += f" · تعذّرت {len(pack.failures)} دفعة عند المزوّد"
    if pack.dropped:
        # العدد يُذكر دائمًا، والأسباب في دليل المذاكرة. حزمةٌ نصفُها
        # مرفوض بلا هذا السطر تبدو حزمةً فقيرة بلا سبب ظاهر.
        line += f" · أُسقط {len(pack.dropped)} عنصرًا في التحقّق"
    logger.info(line)
