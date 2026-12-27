"""تصدير ملفات الترجمة من عقد التفريغ.

لماذا هذه الوحدة رخيصة جدًا: التفريغ يعمل أصلًا بـ
``word_timestamps=True`` — وهو خيار يُبطئ Whisper بشكل ملموس — ويحفظ
لكل كلمة زمن بدايتها ونهايتها في ``transcription.json``. ثم لم تكن أي
وحدة تقرأ ``words`` إطلاقًا. أي أن البيانات مدفوعة الثمن وغير مستعملة.

ما تفتحه: مشاهدة المحاضرة بترجمة، رفعها على منصة تعليمية، والبحث داخل
الفيديو نفسه بدل البحث في المستند وحده.

الصيغتان:
    SRT — الأوسع دعمًا (VLC، YouTube، مشغّلات سطح المكتب)
    VTT — صيغة الويب (‏<track> في HTML5)
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from config.schemas import AudioSegment, TranscriptionResult

# أقصى طول للسطر الواحد في الترجمة. الأطول منه يُقسَم على سطرين.
MAX_LINE_CHARS = 42
MAX_CUE_CHARS = MAX_LINE_CHARS * 2
# جملة كاملة واحدة أطول من سطرين تُعرض على ثلاثة أسطر بدل قطعها
# نصفين عبر بطاقتين (D-274)؛ ما فوق ذلك يُقسَّم كما كان.
MAX_SENTENCE_CUE_CHARS = MAX_LINE_CHARS * 3
# أقصى مدة لبطاقة واحدة — بطاقة طويلة تبقى على الشاشة بعد انتهاء الكلام
MAX_CUE_SECONDS = 7.0
#: جملة كاملة واحدة تُعرض بطاقة واحدة ولو طال نطقها لضعف السقف
#: (D-307): قطعها نصفين عند 7 ثوانٍ ترك نصف جملة على الشاشة، وهو
#: العيب المرفوض صارمًا؛ بقاؤها حتى نهاية نطقها أصدق تزامنًا.
MAX_SENTENCE_CUE_SECONDS = MAX_CUE_SECONDS * 2
MIN_CUE_SECONDS = 0.7

_GENERIC_SPEAKER = re.compile(
    r"^(?:متحدث|متحدّث|speaker)\s*\d*$", re.IGNORECASE)

# نهاية جملة فعلية لا اختصارًا عابرًا: نقطة/استفهام/تعجب/حذف، وقد
# يليها قوس أو علامة اقتباس ختامية. البطاقة التي تنتهي هنا تُقرأ وحدة
# كاملة؛ قطعها قبلها يترك نصف جملة على الشاشة ونصفها في البطاقة التالية.
_SENTENCE_END = re.compile(r"[.؟?!…]+[»\"”’)]*$")


def _ends_sentence(token: str) -> bool:
    return bool(_SENTENCE_END.search(token or ""))


_CLAUSE_END = re.compile(r"[،؛:]+[»\"”’)]*$")


def _ends_clause(token: str) -> bool:
    return bool(_CLAUSE_END.search(token or ""))


def _is_single_sentence_cue(text: str) -> bool:
    """جملة واحدة كاملة تستحق بطاقة واحدة ولو على ثلاثة أسطر."""
    tokens = text.split()
    return (bool(tokens) and len(text) <= MAX_SENTENCE_CUE_CHARS
            and _ends_sentence(tokens[-1])
            and sum(1 for token in tokens if _ends_sentence(token)) == 1)


def _finite(value: object) -> Optional[float]:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _stamp(seconds: float, separator: str) -> str:
    """``HH:MM:SS,mmm`` لـ SRT و ``HH:MM:SS.mmm`` لـ VTT."""
    value = _finite(seconds)
    if value is None:
        raise ValueError("طابع زمني غير صالح في ملف الترجمة")
    total_ms = max(0, int(round(value * 1000)))
    hours, rest = divmod(total_ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def _clean_text(text: object) -> str:
    value = str(text or "")
    value = "".join(
        ch for ch in value
        if (ch in "\n\t" or ord(ch) >= 32)
        and ch not in "\u202a\u202b\u202c\u202d\u202e"
                      "\u2066\u2067\u2068\u2069\ufeff")
    return " ".join(value.split())


def _wrap(text: str, width: int = MAX_LINE_CHARS) -> str:
    """يقسم النص على سطرين متوازنين عند حدود الكلمات.

    لا يترك السطر الثاني فقرة كاملة كما كانت القسمة عند أول تجاوز
    للسطر الأول تفعل. كلمة واحدة أطول من الحد تبقى كما هي؛ قطعها
    حرفيًا يفسدها، وبطاقة بهذا الشكل تُقسَّم قبل الوصول إلى هنا.
    """
    text = _clean_text(text)
    if len(text) <= width:
        return text
    words = text.split(" ")
    if len(words) == 1:
        return text
    if len(text) > width * 2:
        # جملة كاملة على ثلاثة أسطر متوازنة بدل سطرين فائضين.
        lines: List[str] = []
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if current and len(candidate) > width and len(lines) < 2:
                lines.append(current)
                current = word
            else:
                current = candidate
        lines.append(current)
        return "\n".join(lines)
    best_index = 1
    best_score = None
    for index in range(1, len(words)):
        first = " ".join(words[:index])
        second = " ".join(words[index:])
        overflow = max(0, len(first) - width) + max(0, len(second) - width)
        score = (overflow, abs(len(first) - len(second)))
        if best_score is None or score < best_score:
            best_index, best_score = index, score
    return (" ".join(words[:best_index]) + "\n"
            + " ".join(words[best_index:]))


def escape_cue_text(text: str, *, vtt: bool) -> str:
    """نص بطاقة لا يكسر بنية SRT/VTT ولا يتحول إلى وسم تنسيق."""
    clean = _clean_text(text).replace("-->", "→")
    if vtt:
        return (clean.replace("&", "&amp;")
                .replace("<", "&lt;").replace(">", "&gt;"))
    # مشغّلات SRT تتفاوت في فهم كيانات HTML؛ الأقواس المشابهة تحفظ
    # المعنى بصريًا ولا تُقرأ وسمًا.
    return clean.replace("<", "‹").replace(">", "›")


def normalize_subtitle_formats(formats: Sequence[str]) -> List[str]:
    """صيغ SRT/VTT مطبّعة ومزالة التكرار، أو خطأ واضح لصيغة مجهولة."""
    normalized: List[str] = []
    unknown: List[str] = []
    for item in formats or []:
        name = str(item or "").strip().lower().lstrip(".")
        if not name:
            continue
        if name not in ("srt", "vtt"):
            unknown.append(name)
        elif name not in normalized:
            normalized.append(name)
    if unknown:
        raise ValueError(
            "صيغة ملف ترجمة غير مدعومة: " + "، ".join(sorted(set(unknown)))
            + " — المدعوم SRT وVTT فقط.")
    return normalized


def _token_chunks(tokens: List[str], parts: int) -> List[List[str]]:
    """يوزع الكلمات على البطاقات بتوازن الحروف لا بعدد الكلمات وحده."""
    parts = max(1, min(parts, len(tokens)))
    chunks: List[List[str]] = []
    start = 0
    remaining_chars = sum(len(token) + 1 for token in tokens)
    for part in range(parts):
        if part == parts - 1:
            chunks.append(tokens[start:])
            break
        target = remaining_chars / (parts - part)
        end = start
        size = 0
        # اترك كلمة واحدة على الأقل لكل بطاقة تالية.
        while end < len(tokens) - (parts - part - 1):
            token_size = len(tokens[end]) + 1
            if end > start and size + token_size > target:
                break
            size += token_size
            end += 1
            if size >= target:
                break
        # نهاية جملة قريبة من الهدف تسبق التوازن الحسابي: بطاقة تنتهي
        # عند حدّ جملة تُقرأ كاملة، وبطاقة متوازنة الحروف تقطع الجملة
        # نصفين (D-274). النافذة واسعة لكنها لا تسرق بطاقة تالية كاملة.
        limit = len(tokens) - (parts - part - 1)
        # نهاية الجملة أولًا، فإن غابت فحدّ عبارة (فاصلة/فاصلة منقوطة)
        # خير من قطع وسط عبارة حين تطول الجملة عن بطاقة (D-307).
        for boundary in (_ends_sentence, _ends_clause):
            best_end, best_gap = end, None
            running = 0
            for candidate in range(start + 1, limit + 1):
                running += len(tokens[candidate - 1]) + 1
                if not boundary(tokens[candidate - 1]):
                    continue
                if not 0.5 * target <= running <= 1.6 * target:
                    continue
                gap = abs(running - target)
                if best_gap is None or gap < best_gap:
                    best_end, best_gap = candidate, gap
            if best_gap is not None:
                break
        if best_gap is not None:
            end = best_end
            size = sum(len(token) + 1 for token in tokens[start:end])
        chunks.append(tokens[start:end])
        remaining_chars -= size
        start = end
    return [chunk for chunk in chunks if chunk]


def _split_by_tokens(start: float, end: float,
                     text: str) -> List[Tuple[float, float, str]]:
    tokens = text.split()
    if not tokens:
        return []
    duration = max(0.0, end - start)
    if (_is_single_sentence_cue(text)
            and duration <= MAX_SENTENCE_CUE_SECONDS):
        return [(start, end, text)]
    parts = max(
        1,
        math.ceil(duration / MAX_CUE_SECONDS) if duration else 1,
        math.ceil(len(text) / MAX_CUE_CHARS),
    )
    chunks = _token_chunks(tokens, parts)
    total_weight = sum(len(" ".join(chunk)) + 1 for chunk in chunks)
    cues: List[Tuple[float, float, str]] = []
    cursor = start
    consumed = 0
    for index, chunk in enumerate(chunks):
        piece = " ".join(chunk)
        weight = len(piece) + 1
        if index == len(chunks) - 1:
            piece_end = end
        else:
            consumed += weight
            piece_end = start + duration * consumed / total_weight
        # كلام قليل في مقطع طويل: لا تبقى كلمة على الشاشة نصف دقيقة.
        # البطاقة الأخيرة استثناء مقيّد: تجاوز معتدل للسقف حتى نهاية
        # المقطع أصدق من اختفائها قبل آخر كلام بثوانٍ (D-274)، أما
        # ذيل صمت طويل فعلًا فيبقى مقصوصًا عند السقف.
        if index == len(chunks) - 1 and end - cursor <= MAX_CUE_SECONDS * 1.5:
            piece_end = end
        else:
            piece_end = min(piece_end, cursor + MAX_CUE_SECONDS)
        if piece_end <= cursor:
            piece_end = min(end, cursor + MIN_CUE_SECONDS)
        cues.append((cursor, piece_end, piece))
        cursor = piece_end
    return cues


def _valid_words(segment: AudioSegment, start: float, end: float):
    words = []
    for word in segment.words or []:
        text = _clean_text(word.word)
        word_start = _finite(word.start)
        word_end = _finite(word.end)
        if not text or word_start is None or word_end is None:
            continue
        word_start = min(max(word_start, start), end)
        word_end = min(max(word_end, word_start), end)
        if word_end > word_start:
            words.append((word_start, word_end, text))
    words.sort(key=lambda item: (item[0], item[1]))
    return words


def _split_segment(segment: AudioSegment
                   ) -> List[Tuple[float, float, str]]:
    """يقسّم مقطعًا بحسب المدة وطول النص، بتوقيت الكلمات إن صلح."""
    text = _clean_text(segment.text_clean) or _clean_text(segment.text_raw)
    start = _finite(segment.start)
    end = _finite(segment.end)
    if not text or start is None or end is None:
        return []
    if end <= 0:
        return []
    start = max(0.0, start)
    end = max(start, end)
    if end <= start:
        end = start + MIN_CUE_SECONDS
    if end - start <= MAX_CUE_SECONDS and (
            len(text) <= MAX_CUE_CHARS or _is_single_sentence_cue(text)):
        return [(start, end, text)]
    if (_is_single_sentence_cue(text)
            and end - start <= MAX_SENTENCE_CUE_SECONDS):
        return [(start, end, text)]

    words = _valid_words(segment, start, end)
    # توقيت الكلمات يفيد حين يغطي المقطع فعلًا؛ كلمات قليلة من مقطع
    # طويل تعني نصًا مفقودًا إن بُنيت البطاقات منها وحدها.
    words_text = " ".join(word[2] for word in words)
    if (words and end - start > MAX_CUE_SECONDS and len(words) >= 4
            and len(words_text) >= len(text) * 0.8):
        cues: List[Tuple[float, float, str]] = []
        current: List[Tuple[float, float, str]] = []
        for position, word in enumerate(words):
            word_start, word_end, word_text = word
            candidate = " ".join(
                [item[2] for item in current] + [word_text])
            # جملة واحدة طويلة تُكمل حتى نهايتها ضمن حدّ الثلاثة أسطر
            # ومرة ونصف سقف المدة، بدل قطعها قبل كلماتها الأخيرة.
            completes_sentence = False
            if current and not any(
                    _ends_sentence(item[2]) for item in current):
                ahead = [item[2] for item in current]
                for next_word in words[position:]:
                    ahead.append(next_word[2])
                    if _ends_sentence(next_word[2]):
                        completes_sentence = (
                            _is_single_sentence_cue(" ".join(ahead))
                            and next_word[1] - current[0][0]
                            <= MAX_SENTENCE_CUE_SECONDS)
                        break
            if current and not completes_sentence and (
                    word_end - current[0][0] > MAX_CUE_SECONDS
                    or len(candidate) > MAX_CUE_CHARS
                    or word_start - current[-1][1] > 2.5):
                # القطع القسري عند آخر نهاية جملة داخل البطاقة، وذيل
                # الجملة التالية يبدأ البطاقة الجديدة بتوقيت كلماته —
                # لا نصف جملة هنا ونصفها هناك (D-274). بلا نهاية جملة
                # في المتناول يبقى القطع كما كان.
                split_at = None
                for index in range(len(current) - 1, 0, -1):
                    if _ends_sentence(current[index - 1][2]):
                        split_at = index
                        break
                if split_at is not None:
                    head, current = current[:split_at], current[split_at:]
                    cues.append((head[0][0], head[-1][1],
                                 " ".join(item[2] for item in head)))
                else:
                    cues.append((current[0][0], current[-1][1],
                                 " ".join(item[2] for item in current)))
                    current = []
            current.append(word)
        if current:
            text = " ".join(item[2] for item in current)
            cue_end = current[-1][1]
            if not (_is_single_sentence_cue(text)
                    and cue_end - current[0][0] <= MAX_SENTENCE_CUE_SECONDS):
                cue_end = min(cue_end, current[0][0] + MAX_CUE_SECONDS)
            cues.append((current[0][0], cue_end, text))
        return cues
    return _split_by_tokens(start, end, text)


# الاسم القديم يبقى لأي مستدعٍ خارجي/اختبار قديم.
_split_long_segment = _split_segment


#: سقف دمج شظايا الجملة الواحدة عبر المقاطع: ثلاث بطاقات تقريبًا.
#: أطول من ذلك جملةٌ لا تنتهي فعلًا، وتقسيمها القسري أهون من بطاقة
#: واحدة تبقى نصف دقيقة.
MAX_MERGED_SECONDS = MAX_CUE_SECONDS * 3
MAX_MERGED_CHARS = MAX_SENTENCE_CUE_CHARS * 2
#: فجوة صمت أطول من هذا حدُّ جملة طبيعي ولو غابت علامة الترقيم.
MAX_FRAGMENT_GAP_SECONDS = 2.5


def _merge_sentence_fragments(
        segments: List[AudioSegment]) -> List[AudioSegment]:
    """يدمج مقاطع التفريغ التي تقطع جملة واحدة عبر حدودها (D-307).

    ‏Whisper يقطع عند الصمت القصير لا عند نهاية الجملة، فخرجت بطاقة
    تنتهي «عند حدوث ظرف مفاجئ،» وتكملتها في البطاقة التالية — وكل
    مقطع وحده سليم التوقيت فلم يره أي فحص داخل المقطع. الدمج قبل
    التقسيم يجعل حدود البطاقات حدود جمل: مقطع لا ينتهي بعلامة نهاية
    جملة يلتحق بتاليه إن كان المتحدث نفسه والفجوة قصيرة، ثم يقسّم
    ``_split_segment`` المدمج عند نهايات الجمل بتوقيت الكلمات إن وُجد.
    """
    merged: List[AudioSegment] = []
    for segment in segments:
        text = _clean_text(segment.text_clean) or _clean_text(
            segment.text_raw)
        if not text:
            continue
        # مقطع بتوقيت فاسد/قبل البداية لا يلتحق ولا يُلتحق به: كان
        # يُسقَط وحده في _split_segment، ودمجه يسرّب نصه لبطاقة سليمة.
        valid = (_finite(segment.start) is not None
                 and _finite(segment.end) is not None
                 and segment.end > 0)
        if merged and valid:
            previous = merged[-1]
            previous_text = _clean_text(previous.text_clean)
            gap = segment.start - previous.end
            same_speaker = (
                _clean_text(previous.speaker) == _clean_text(segment.speaker))
            if (same_speaker
                    and _finite(previous.start) is not None
                    and _finite(previous.end) is not None
                    and previous.end > 0
                    and not _ends_sentence(previous_text.split()[-1])
                    and -1.0 <= gap <= MAX_FRAGMENT_GAP_SECONDS
                    and segment.end - previous.start <= MAX_MERGED_SECONDS
                    and len(previous_text) + 1 + len(text)
                    <= MAX_MERGED_CHARS):
                joined = f"{previous_text} {text}"
                merged[-1] = previous.model_copy(update={
                    "end": max(previous.end, segment.end),
                    "text_raw": joined,
                    "text_clean": joined,
                    "words": list(previous.words or [])
                    + list(segment.words or []),
                })
                continue
        merged.append(segment.model_copy(update={
            "text_clean": text, "text_raw": text}))
    return merged


def _speaker_prefix(segment: AudioSegment) -> str:
    # «متحدث 1/2» نسبة حقيقية في اجتماع: حذفها يضيّع من قال ماذا.
    # تظهر عند تغيّر الدور فقط (build_cues)، فلا تتكرر كل بطاقة.
    return _clean_text(segment.speaker)


def build_cues(transcript: TranscriptionResult
               ) -> List[Tuple[float, float, str]]:
    """يحوّل المقاطع إلى بطاقات نظيفة مرتبة، بلا تداخل أو حذف صامت."""
    segments = sorted(
        transcript.segments,
        key=lambda segment: (
            _finite(segment.start) if _finite(segment.start) is not None
            else float("inf"),
            _finite(segment.end) if _finite(segment.end) is not None
            else float("inf"),
            segment.id,
        ))
    # متحدث مرقّم وحيد لا يُقدَّم كشخص؛ اثنان فأكثر نسبة اجتماع حقيقية.
    generic = {_clean_text(s.speaker) for s in segments
               if _GENERIC_SPEAKER.match(_clean_text(s.speaker))}
    raw: List[Tuple[float, float, str]] = []
    previous_speaker = ""
    for segment in _merge_sentence_fragments(segments):
        pieces = _split_segment(segment)
        speaker = _speaker_prefix(segment)
        if _GENERIC_SPEAKER.match(speaker) and len(generic) < 2:
            speaker = ""
        if pieces and speaker and speaker != previous_speaker:
            first_start, first_end, first_text = pieces[0]
            pieces[0] = (first_start, first_end, f"{speaker}: {first_text}")
        if speaker:
            previous_speaker = speaker
        raw.extend(pieces)

    cleaned: List[Tuple[float, float, str]] = []
    for start, end, text in sorted(raw, key=lambda cue: (cue[0], cue[1])):
        text = _clean_text(text)
        if not text or end <= start:
            continue
        if cleaned and start < cleaned[-1][1]:
            prev_start, prev_end, prev_text = cleaned[-1]
            if end <= prev_end:
                # كلام متزامن/مقطع محتوى: يُدمج ولا يُحذف بصمت.
                if text not in prev_text:
                    cleaned[-1] = (prev_start, prev_end,
                                   f"{prev_text} / {text}")
                continue
            start = prev_end
        cleaned.append((start, end, text))

    # دمج الكلام المتزامن قد يصنع بطاقة أطول من سطرين؛ تُقسَّم داخل
    # مدتها بدل خروجها فقرة واحدة.
    expanded: List[Tuple[float, float, str]] = []
    for start, end, text in cleaned:
        if len(text) > MAX_CUE_CHARS and not _is_single_sentence_cue(text):
            expanded.extend(_split_by_tokens(start, end, text))
        else:
            expanded.append((start, end, text))
    cleaned = expanded

    # تناوب أسرع من حد القراءة: تُدمج البطاقات المتجاورة بدل بطاقة
    # خاطفة لا تُقرأ أو تداخل يخفيها.
    merged: List[Tuple[float, float, str]] = []
    for start, end, text in cleaned:
        if (merged and merged[-1][1] - merged[-1][0] < MIN_CUE_SECONDS
                and start <= merged[-1][0] + MIN_CUE_SECONDS):
            prev_start, _prev_end, prev_text = merged[-1]
            merged[-1] = (prev_start, end, f"{prev_text} / {text}")
        else:
            merged.append((start, end, text))

    # حد أدنى للقراءة دون تجاوز البطاقة التالية أو خلق تداخل، وتكميم
    # للمللي ثانية حتى لا تُطبع بداية ونهاية متطابقتان.
    result: List[Tuple[float, float, str]] = []
    for index, (start, end, text) in enumerate(merged):
        desired_end = max(end, start + MIN_CUE_SECONDS)
        if index + 1 < len(merged):
            desired_end = min(desired_end, merged[index + 1][0])
        start_ms = int(round(start * 1000))
        end_ms = int(round(desired_end * 1000))
        if end_ms <= start_ms:
            end_ms = start_ms + 1
        result.append((start_ms / 1000, end_ms / 1000, text))
    return result


def render_srt_cues(cues) -> str:
    blocks = []
    for index, (start, end, text) in enumerate(cues, start=1):
        blocks.append(
            f"{index}\n"
            f"{_stamp(start, ',')} --> {_stamp(end, ',')}\n"
            f"{_wrap(escape_cue_text(text, vtt=False))}\n")
    return "\n".join(blocks)


def render_vtt_cues(cues) -> str:
    blocks = ["WEBVTT\n"]
    for start, end, text in cues:
        blocks.append(
            f"{_stamp(start, '.')} --> {_stamp(end, '.')}\n"
            f"{_wrap(escape_cue_text(text, vtt=True))}\n")
    return "\n".join(blocks)


def render_srt(transcript: TranscriptionResult) -> str:
    return render_srt_cues(build_cues(transcript))


def render_vtt(transcript: TranscriptionResult) -> str:
    return render_vtt_cues(build_cues(transcript))


def write_subtitles(transcript: TranscriptionResult, base_path: Path,
                    formats: Sequence[str] = ("srt", "vtt"),
                    cancel_token=None, anonymize: bool = False,
                    on_written=None) -> List[Path]:
    """يكتب ملفات الترجمة بجوار المستند ويعيد مساراتها.

    الأسرار تُنقّى دائمًا، والأسماء عند تفعيل الإخفاء. الصيغة المجهولة
    خطأ واضح لا تخطٍّ صامت يظن معه المستخدم أن الملف كُتب.
    """
    from document.privacy import (
        atomic_write_text,
        check_cancel,
        scrub_transcript,
        scrub_value,
    )

    normalized = normalize_subtitle_formats(formats)
    if not normalized:
        return []
    transcript = scrub_transcript(transcript, anonymize=anonymize)
    # تنقية البطاقة كاملة بعد بنائها: رقم مقسوم على كلمات بتوقيتات
    # منفصلة يعود إن نُقّيت كل كلمة وحدها.
    cues = [(start, end, scrub_value(text, detect_names=anonymize))
            for start, end, text in build_cues(transcript)]
    cues = [cue for cue in cues if cue[2].strip()]
    renderers = {"srt": render_srt_cues, "vtt": render_vtt_cues}
    written: List[Path] = []
    for name in normalized:
        check_cancel(cancel_token)
        content = renderers[name](cues)
        if not content.strip() or content.strip() == "WEBVTT":
            continue
        base = Path(base_path)
        # جذع ينتهي برمز لغة (lesson.en) لا يصطدم بترجمة إنجليزية
        # لمستند lesson في المجلد نفسه.
        stem = base.stem
        if "." in stem and stem.rsplit(".", 1)[1].lower() in {
                "ar", "en", "fr", "es", "de", "tr", "ur", "id", "hi"}:
            path = base.with_name(f"{stem}.ar.{name}")
        else:
            path = base.with_suffix(f".{name}")
        try:
            atomic_write_text(path, content)
        except PermissionError as exc:
            raise PermissionError(
                f"تعذّرت كتابة {path.name} — الملف مقفل أو للقراءة فقط؛ "
                "أغلقه في المشغّل ثم أعد التصدير.") from exc
        written.append(path)
        if on_written is not None:
            on_written(path)
    return written
