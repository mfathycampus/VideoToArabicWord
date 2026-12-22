"""ترجمة بطاقات الترجمة — والتوقيتات لا تُمسّ.

**القرار المركزي: لا يُسأل النموذج عن التوقيت إطلاقًا** — مطابقٌ لما في
``ai/study_builder``. البطاقات تُرقَّم، ويُطلب منه نصٌّ مترجم **لكل
رقم**، ثم تُركَّب الترجمة على التوقيتات الأصلية كما هي. نموذجٌ يُعيد
كتابة ``00:12:40 --> 00:12:44`` سيخترع أرقامًا في مكانٍ ما من ملفٍّ فيه
ألف بطاقة، ولن يظهر الخطأ إلا عند الطالب الذي يشاهد.

**وعدد البطاقات ثابت لا يتغيّر.** النموذج يميل إلى دمج بطاقتين
قصيرتين في جملة أفصح — وهو تحسينٌ لغويّ يُزيح الملفّ كلّه بعدها. فإن
عاد بعددٍ مخالف، تُقسَّم الدفعة وتُعاد أصغر؛ وما تعذّر بعد ذلك يبقى
**بنصّه الأصلي مع إعلان عدده** بدل إفساد الملفّ أو إخفاء النقص.

**وترجمة الترجمات لا ترجمة المستند.** الملفّ الذي يحتاجه موظّف لا
يتكلّم العربية هو ملفّ ترجمة يقرؤه وهو يشاهد؛ وترجمة المستند كاملًا
تعني إعادة بناء كل تنسيق RTL في اتجاه آخر، وهي ميزةٌ أخرى بحجم آخر.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from ai.providers import (
    FatalProviderError,
    LLMProvider,
    RewriteUnavailableError,
    complete_with_retry,
)
from config.schemas import TranscriptionResult
from document.subtitles import (
    _stamp,
    _wrap,
    build_cues,
    escape_cue_text,
    normalize_subtitle_formats,
)
from utils.logger import logger

#: ``الرمز: (الاسم العربي، الاسم بلغته)`` — الاسم بلغته يدخل المُوجِّه،
#: فالنموذج يفهم "English" أوثق مما يفهم "الإنجليزية".
LANGUAGES = {
    "en": ("الإنجليزية", "English"),
    "fr": ("الفرنسية", "French"),
    "es": ("الإسبانية", "Spanish"),
    "de": ("الألمانية", "German"),
    "tr": ("التركية", "Turkish"),
    "ur": ("الأردية", "Urdu"),
    "id": ("الإندونيسية", "Indonesian"),
    "hi": ("الهندية", "Hindi"),
}

#: لغات تُكتب من اليمين إلى اليسار — تُكتب لها ``<track>`` باتجاهها.
RTL_LANGUAGES = {"ar", "ur", "fa", "he"}

SYSTEM_PROMPT = """أنت مترجم محترف. أمامك بطاقات ترجمة مرقّمة من محاضرة عربية.

القواعد الملزمة:
1. ترجم كل بطاقة إلى {language} ترجمةً طبيعية لا حرفية، وحافظ على
   النفي والشرط والاستثناء وعدم اليقين كما هي تمامًا.
2. أعِد **العدد نفسه** من البطاقات بالأرقام نفسها. لا تدمج بطاقتين
   ولا تقسم بطاقة مهما بدا ذلك أفصح — الأرقام مرتبطة بتوقيتات ثابتة.
3. البطاقة تُقرأ في ثانيتين: اجعلها موجزة بقدر الأصل، ولا تتجاوز
   سطرين قصيرين.
4. الأرقام والتواريخ والأسعار والنسب تبقى مطابقة للأصل حرفيًا.
   أسماء الأشخاص والمنتجات والأزرار والقوائم والمصطلحات اللاتينية
   تبقى كما هي، واسم المتحدث قبل النقطتين يبقى كما هو.
5. أسطر السياق إن وُجدت للفهم فقط: لا تترجمها ولا تُعدها.
6. لا تضف تعليقًا ولا شرحًا ولا ترقيمًا زائدًا.

أعِد كل بطاقة في سطر واحد بالشكل:  رقم|النصّ المترجم
ولا شيء غير ذلك."""

_LINE = re.compile(r"^\s*(\d+)\s*\|\s*(.+?)\s*$")


@dataclass
class TranslationConfig:
    target: str = "en"
    anonymize_names: bool = False
    #: بطاقات الدفعة الواحدة. ستّون بطاقة ≈ ثلاث دقائق كلام — سياق كافٍ
    #: للضمائر والإحالة، وأصغر من أن يفقد النموذج فيه ترقيمه.
    batch_size: int = 60
    timeout_seconds: int = 180


@dataclass
class TranslationReport:
    """ما حدث فعلًا، ليصل للمستخدم لا للسجل وحده."""

    total: int = 0
    translated: int = 0
    fallback: int = 0
    unreadable: int = 0
    provider_calls: int = 0
    cached: bool = False
    reasons: List[str] = field(default_factory=list)


def normalize_language(target: str) -> str:
    code = str(target or "").strip().lower()
    if code not in LANGUAGES:
        raise ValueError(
            f"لغة ترجمة غير مدعومة: «{target}» — المدعوم: "
            + "، ".join(LANGUAGES) + ".")
    return code


def _render_batch(cues: Sequence[Tuple[int, float, float, str]],
                  before: Sequence[str] = (),
                  after: Sequence[str] = ()) -> str:
    lines: List[str] = []
    if before:
        lines.append("[سياق سابق للفهم فقط — لا تترجمه]")
        lines.extend(before)
    lines.append("[البطاقات المطلوبة]")
    lines.extend(f"{index}|{text}" for index, _s, _e, text in cues)
    if after:
        lines.append("[سياق لاحق للفهم فقط — لا تترجمه]")
        lines.extend(after)
    return "\n".join(lines)


def _parse(raw: str, expected: Sequence[int],
           target: str = "en") -> Optional[dict]:
    """يقرأ ``رقم|نصّ`` بصرامة: نقص/تكرار/زيادة/فراغ = رفض الدفعة."""
    expected_set = set(expected)
    found: dict = {}
    for line in (raw or "").splitlines():
        if not line.strip():
            continue
        match = _LINE.match(line)
        if not match:
            logger.warning(
                "رد الترجمة فيه سطر غير مرقّم — تُرفض الدفعة حتى لا "
                "تُقبل ترجمة مقطوعة بصمت.")
            return None
        index = int(match.group(1))
        value = match.group(2).strip()
        if index not in expected_set or index in found or not value:
            logger.warning(
                "رد الترجمة فيه رقم مكرر/زائد أو نص فارغ — "
                "تُرفض الدفعة وتُعاد أصغر إن أمكن.")
            return None
        found[index] = value
    if target != "ur":
        # رد عربي كامل لهدف غير أردي ليس ترجمة، ولو صحّ ترقيمه.
        for value in found.values():
            letters = [ch for ch in value if ch.isalpha()]
            arabic = [ch for ch in letters if "\u0600" <= ch <= "\u06ff"]
            if len(arabic) >= 3 and len(arabic) > len(letters) / 2:
                logger.warning(
                    "رد الترجمة بقي عربيًا رغم لغة الهدف — تُرفض الدفعة.")
                return None
    missing = [index for index in expected if index not in found]
    if missing:
        logger.warning(
            f"الترجمة أعادت {len(found)} بطاقة من {len(expected)} — "
            "تُرفض الدفعة وتُعاد أصغر إن أمكن.")
        return None
    return found


def translate_cues(cues: Sequence[Tuple[float, float, str]],
                   provider: LLMProvider,
                   config: TranslationConfig,
                   cancel_token=None,
                   report: Optional[TranslationReport] = None,
                   ) -> List[Tuple[float, float, str]]:
    """يترجم النصوص ويُعيدها على التوقيتات الأصلية بلا مسّها."""
    target = normalize_language(config.target)
    if config.batch_size < 1:
        raise ValueError("حجم دفعة الترجمة يجب أن يكون موجبًا.")
    if config.timeout_seconds < 1:
        raise ValueError("مهلة الترجمة يجب أن تكون موجبة.")
    language = LANGUAGES[target][1]
    system = SYSTEM_PROMPT.format(language=language)
    report = report if report is not None else TranslationReport()
    report.total = len(cues)

    from document.privacy import scrub_value

    # التنقية قبل أي خروج للمزوّد: الأسرار دائمًا، والأسماء عند الإخفاء.
    # كانت سابقًا على الناتج وحده، فيصل الاسم للمزوّد ثم يُحذف من الملف.
    def clean(value: str) -> str:
        value = scrub_value(value, detect_names=config.anonymize_names)
        value = re.sub(
            r"(?i)(اسم المستخدم|username|user name)(\s*[:：]\s*)\S+",
            r"\1\2[اسم محذوف]", value)
        for placeholder in ("[Name removed]", "[name removed]",
                            "[Nom supprimé]", "[Nombre eliminado]"):
            value = value.replace(placeholder, "[اسم محذوف]")
        return value

    numbered = [
        (index, start, end, clean(text))
        for index, (start, end, text) in enumerate(cues, start=1)
    ]
    translated_by_index: dict = {}

    def run_batch(batch, before, after) -> None:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        expected = [index for index, _s, _e, _t in batch]
        prompt = _render_batch(batch, before, after)
        max_tokens = max(3000, min(8000, len(prompt) // 2 + 1000))
        parse_failed = False
        try:
            report.provider_calls += 1
            raw = complete_with_retry(
                provider, system, prompt,
                max_tokens=max_tokens, timeout=config.timeout_seconds,
                cancel_token=cancel_token)
            translated = _parse(raw, expected, target)
            parse_failed = translated is None
        except FatalProviderError:
            # رصيد/مفتاح: لا سقوط صامت للنصّ الأصلي ولا تكرار لكل دفعة.
            raise
        except RewriteUnavailableError as exc:
            logger.warning(f"تعذّرت ترجمة دفعة: {exc}")
            report.reasons.append(str(exc)[:160])
            translated = None
        except Exception as exc:
            if type(exc).__name__ == "PipelineCancelledError":
                raise
            logger.warning(f"عطل غير متوقّع في الترجمة: {exc}")
            report.reasons.append(str(exc)[:160])
            translated = None

        if translated is not None:
            translated_by_index.update(translated)
            return
        if parse_failed and len(batch) > 1:
            # رد مقطوع/مختل الترقيم غالبًا يصلح أصغر، خصوصًا في لغة
            # متمددة. التقسيم محدود بطبيعته ولا يعيد الدفعة كلها بلا نهاية.
            middle = len(batch) // 2
            left, right = batch[:middle], batch[middle:]
            run_batch(left, before, [text for _i, _s, _e, text in right[:2]])
            run_batch(right, [text for _i, _s, _e, text in left[-2:]], after)

    for offset in range(0, len(numbered), config.batch_size):
        batch = numbered[offset:offset + config.batch_size]
        before = [text for _i, _s, _e, text
                  in numbered[max(0, offset - 2):offset]]
        after = [text for _i, _s, _e, text
                 in numbered[offset + len(batch):
                             offset + len(batch) + 2]]
        run_batch(batch, before, after)

    out: List[Tuple[float, float, str]] = []
    for index, start, end, text in numbered:
        value = translated_by_index.get(index)
        if value:
            report.translated += 1
        else:
            # السقوط إلى النصّ الأصلي لا إلى الحذف، مع عدّ معلن.
            value = text
            report.fallback += 1
        value = clean(value)
        duration = max(0.0, end - start)
        if len(value) > 84 or (duration and len(value) / duration > 25):
            report.unreadable += 1
        out.append((start, end, value))
    if report.fallback:
        logger.warning(
            f"بقيت {report.fallback} بطاقة من {report.total} بنصها "
            "الأصلي في الترجمة.")
    if report.unreadable:
        logger.warning(
            f"{report.unreadable} بطاقة مترجمة أطول من حد القراءة المريح.")
    return out


def render_srt(cues: Sequence[Tuple[float, float, str]]) -> str:
    return "\n".join(
        f"{index}\n{_stamp(start, ',')} --> {_stamp(end, ',')}\n"
        f"{_wrap(escape_cue_text(text, vtt=False))}\n"
        for index, (start, end, text) in enumerate(cues, start=1))


def render_vtt(cues: Sequence[Tuple[float, float, str]]) -> str:
    blocks = ["WEBVTT\n"]
    for start, end, text in cues:
        blocks.append(
            f"{_stamp(start, '.')} --> {_stamp(end, '.')}\n"
            f"{_wrap(escape_cue_text(text, vtt=True))}\n")
    return "\n".join(blocks)


def translate_subtitles(transcript: TranscriptionResult, base_path: Path,
                        provider: LLMProvider,
                        config: TranslationConfig,
                        formats: Sequence[str] = ("srt", "vtt"),
                        cancel_token=None,
                        report: Optional[TranslationReport] = None,
                        cache_path: Optional[Path] = None,
                        on_written=None,
                        ) -> List[Path]:
    """يكتب ``<الاسم>.<الرمز>.srt`` بجوار المستند ويعيد ما كُتب.

    اللغة والصيغ تُتحقق قبل استدعاء المزوّد، فلا تُدفع تكلفة ترجمة
    ثم يُكتشف أن لا ملف سيُكتب.
    """
    target = normalize_language(config.target)
    normalized = normalize_subtitle_formats(formats)
    if not normalized:
        raise ValueError("اختر صيغة ملف ترجمة واحدة على الأقل: SRT أو VTT.")
    config = TranslationConfig(
        target=target,
        anonymize_names=config.anonymize_names,
        batch_size=config.batch_size,
        timeout_seconds=config.timeout_seconds)
    cues = build_cues(transcript)
    if not cues:
        if report is not None:
            report.total = 0
            report.reasons.append("لا بطاقات ترجمة في التفريغ")
        return []

    report = report if report is not None else TranslationReport()
    fingerprint = hashlib.sha256(json.dumps({
        "cues": cues,
        "target": target,
        "anonymize": config.anonymize_names,
        "prompt": SYSTEM_PROMPT,
    }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    translated = None
    if cache_path is not None and Path(cache_path).is_file() \
            and not Path(cache_path).is_symlink():
        try:
            cached = json.loads(Path(cache_path).read_text(encoding="utf-8"))
            if cached.get("fingerprint") == fingerprint:
                rows = cached.get("cues") or []
                if len(rows) == len(cues) and all(
                        len(row) == 3 for row in rows):
                    translated = [(float(a), float(b), str(c))
                                  for a, b, c in rows]
                    report.total = len(cues)
                    report.translated = int(cached.get("translated") or 0)
                    report.fallback = int(cached.get("fallback") or 0)
                    report.unreadable = int(cached.get("unreadable") or 0)
                    report.cached = True
                    logger.info(
                        f"ترجمة {LANGUAGES[target][0]} محفوظة بالبصمة "
                        "نفسها — أُعيد استعمالها بلا استدعاء مزوّد.")
        except Exception as exc:
            logger.warning(f"تعذّرت قراءة ذاكرة الترجمة: {exc}")
    if translated is None:
        translated = translate_cues(cues, provider, config,
                                    cancel_token=cancel_token, report=report)
        if cache_path is not None:
            try:
                from document.privacy import atomic_write_text

                atomic_write_text(Path(cache_path), json.dumps({
                    "fingerprint": fingerprint,
                    "cues": translated,
                    "translated": report.translated,
                    "fallback": report.fallback,
                    "unreadable": report.unreadable,
                }, ensure_ascii=False))
            except Exception as exc:
                logger.warning(f"تعذّر حفظ ذاكرة الترجمة: {exc}")
    renderers = {"srt": render_srt, "vtt": render_vtt}
    from document.privacy import atomic_write_text, check_cancel

    written: List[Path] = []
    for name in normalized:
        check_cancel(cancel_token)
        # ‏``.en.srt`` لا ``.srt``: المشغّلات تقرأ رمز اللغة من الاسم
        # فتعرض «English» في قائمة الترجمات بدل «Track 2».
        path = Path(base_path).with_suffix(f".{target}.{name}")
        try:
            atomic_write_text(path, renderers[name](translated))
        except PermissionError as exc:
            raise PermissionError(
                f"تعذّرت كتابة {path.name} — الملف مقفل أو للقراءة فقط؛ "
                "أغلقه في المشغّل ثم أعد التصدير.") from exc
        written.append(path)
        if on_written is not None:
            on_written(path)
    if written:
        label = LANGUAGES[target][0]
        logger.info(f"ترجمة إلى {label}: "
                    + "، ".join(p.name for p in written))
    return written
