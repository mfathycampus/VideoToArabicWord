"""الترجمة المدمجة في الحاوية مصدرَ نصٍّ بتوقيتات — محليًا، بلا egress.

العطل المقيس H35 على معين v1.30.35 (2026-12-28): فيديو صامت بمسار
ترجمة ``mov_text`` عربي اكتملت معالجته لكن علامات الترجمة غابت من كل
مخرجات العميل وصفر txt/md/srt/vtt، لأن مرحلة التفريغ أعلنت
``silent_audio`` دون أن تنظر إلى مسار الترجمة أصلًا.

القاعدة هنا: الترجمة النصية المدمجة (mov_text/SRT/ASS/WebVTT داخل
الحاوية) نصٌّ حقيقي من المصدر بتوقيتات، فيدخل التفريغ كمقاطع بدل
إعلان «لا كلام». حدود صارمة:

* مسار واحد فقط يُختار (لغة الإعداد أولًا) — لا ازدواج بترجمات لغات أخرى.
* ترجمة صورية (PGS/DVD) لا تُقرأ ولا يُخترع نصها.
* إشارة بلا توقيت صالح تُسقط؛ بلا إشارات صالحة لا نص مخترعًا.
* كل إشارة تمر بتنقية الخصوصية نفسها (أسرار/أرقام دائمًا، أسماء عند
  تفعيل الإخفاء) قبل أن تصل خطة أو مخرجًا.
* مع كلام مسموع حقيقي: الكلام هو الأساس، والترجمة تملأ فجوات الصمت،
  والإشارة المختلفة عما قيل في نافذتها الزمنية تدخل مرة واحدة —
  فهي محتوى مصدر حقيقي لا يُهمل لمجرد التداخل (W32). ما يطابق
  الكلام المتداخل أو يعيد أغلبه لا يُكرَّر.
"""
from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Optional, Sequence

from config.schemas import AudioSegment, TranscriptionResult
from utils.logger import logger

#: تُرفع عند تغيير ما تنتجه هذه الوحدة فيبطل كاش تفريغ قديم صامت.
EMBEDDED_SUBTITLES_ALGORITHM = "1.1.0"

#: ترميزات ترجمة نصية يحوّلها ffmpeg إلى SRT بلا OCR.
TEXT_SUBTITLE_CODECS = frozenset({
    "mov_text", "tx3g", "subrip", "srt", "ass", "ssa", "webvtt",
    "text", "stl", "microdvd", "mpl2", "pjs", "realtext", "sami",
    "vplayer", "jacosub", "subviewer", "subviewer1",
})

_LANG3_TO_2 = {
    "ara": "ar", "eng": "en", "fra": "fr", "fre": "fr", "deu": "de",
    "ger": "de", "spa": "es", "ita": "it", "por": "pt", "rus": "ru",
    "zho": "zh", "chi": "zh", "jpn": "ja", "kor": "ko", "hin": "hi",
    "urd": "ur", "tur": "tr", "fas": "fa", "per": "fa", "heb": "he",
    "nld": "nl", "dut": "nl", "pol": "pl", "ind": "id", "msa": "ms",
    "may": "ms", "vie": "vi", "tha": "th", "ukr": "uk", "ces": "cs",
    "cze": "cs", "swe": "sv", "dan": "da", "nor": "no", "fin": "fi",
    "ell": "el", "gre": "el", "ron": "ro", "rum": "ro", "hun": "hu",
    "bul": "bg", "hrv": "hr", "srp": "sr", "slk": "sk", "slv": "sl",
    "lit": "lt", "lav": "lv", "est": "et", "cat": "ca", "eus": "eu",
    "baq": "eu", "glg": "gl", "ben": "bn", "tam": "ta", "tel": "te",
    "mar": "mr", "guj": "gu", "pan": "pa", "kan": "kn", "mal": "ml",
    "amh": "am", "swa": "sw", "hau": "ha", "yor": "yo", "ibo": "ig",
    "pus": "ps", "kur": "ku", "aze": "az", "kaz": "kk", "uzb": "uz",
    "tgk": "tg", "kir": "ky", "tuk": "tk", "mon": "mn", "nep": "ne",
    "sin": "si", "khm": "km", "lao": "lo", "mya": "my", "bur": "my",
    "kat": "ka", "geo": "ka", "hye": "hy", "arm": "hy", "mkd": "mk",
    "mac": "mk", "sqi": "sq", "alb": "sq", "bos": "bs", "isl": "is",
    "ice": "is", "gle": "ga", "cym": "cy", "wel": "cy", "mlt": "mt",
    "und": "", "mis": "", "zxx": "",
}

_CUE_TIME = re.compile(
    r"(\d{1,3}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*"
    r"(\d{1,3}):(\d{2}):(\d{2})[,.](\d{1,3})")
_TAG = re.compile(r"<[^>]+>|\{\\[^}]*\}")
_WS = re.compile(r"\s+")


def normalize_language(code: str) -> str:
    code = (code or "").strip().lower().replace("_", "-")
    if not code:
        return ""
    primary = code.split("-", 1)[0]
    return _LANG3_TO_2.get(primary, primary if len(primary) == 2 else "")


def _clean_cue_text(raw: str) -> str:
    text = html.unescape(_TAG.sub("", raw or ""))
    return _WS.sub(" ", text).strip(" \t\r\n-–—")


def parse_srt_cues(srt_text: str) -> list[tuple[float, float, str]]:
    """إشارات (بداية، نهاية، نص) من SRT. بلا توقيت صالح = تُسقط."""
    cues: list[tuple[float, float, str]] = []
    blocks = re.split(r"\n\s*\n", (srt_text or "").replace("\r\n", "\n"))
    for block in blocks:
        lines = [ln for ln in block.split("\n") if ln.strip()]
        timing_at = next((i for i, ln in enumerate(lines)
                          if "-->" in ln), None)
        if timing_at is None:
            continue
        match = _CUE_TIME.search(lines[timing_at])
        if not match:
            continue
        g = [int(x) for x in match.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000.0
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000.0
        text = _clean_cue_text(" ".join(lines[timing_at + 1:]))
        if not text or end <= start:
            continue
        cues.append((start, end, text))
    cues.sort(key=lambda c: (c[0], c[1]))
    # ترجمة متدحرجة تكرر الإشارة نفسها متداخلة: واحدة تكفي.
    deduped: list[tuple[float, float, str]] = []
    for cue in cues:
        if deduped and cue[2] == deduped[-1][2] and cue[0] <= deduped[-1][1]:
            deduped[-1] = (deduped[-1][0], max(deduped[-1][1], cue[1]),
                           cue[2])
        else:
            deduped.append(cue)
    return deduped


def select_subtitle_stream(streams: Sequence[dict],
                           preferred_language: str = "") -> Optional[dict]:
    """مسار نصي واحد: لغة الإعداد، ثم الافتراضي، ثم غير القسري، ثم الأول."""
    text_streams = [s for s in streams
                    if str(s.get("codec") or "").lower()
                    in TEXT_SUBTITLE_CODECS]
    if not text_streams:
        return None
    preferred = normalize_language(preferred_language)

    def rank(item):
        order, stream = item
        lang = normalize_language(str(stream.get("language") or ""))
        return (
            0 if preferred and lang == preferred else 1,
            0 if stream.get("default") else 1,
            1 if stream.get("forced") else 0,
            order,
        )

    return min(enumerate(text_streams), key=rank)[1]


def extract_embedded_cues(ffmpeg, media_path: Path,
                          preferred_language: str = ""
                          ) -> tuple[list[tuple[float, float, str]], dict]:
    """(إشارات، وصف المسار) من الحاوية محليًا؛ فارغ عند الغياب/الفشل."""
    try:
        streams = ffmpeg.subtitle_streams(media_path)
    except Exception as exc:  # noqa: BLE001 — لا تُسقط المعالجة
        logger.warning(f"فحص الترجمة المدمجة فشل: {exc}")
        return [], {}
    stream = select_subtitle_stream(streams, preferred_language)
    if stream is None:
        return [], {}
    try:
        srt_text = ffmpeg.extract_subtitle_srt(media_path,
                                               int(stream["index"]))
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"استخراج الترجمة المدمجة فشل: {exc}")
        return [], {}
    cues = parse_srt_cues(srt_text)
    if not cues:
        logger.info("مسار ترجمة مدمجة بلا إشارات نصية موقّتة — يُتجاهل.")
        return [], {}
    info = {
        "stream_index": int(stream["index"]),
        "codec": str(stream.get("codec") or ""),
        "language": normalize_language(str(stream.get("language") or "")),
        "cues": len(cues),
    }
    return cues, info


def _scrub_cues(cues, *, anonymize: bool):
    from document.privacy import scrub_value

    cleaned = []
    for start, end, text in cues:
        text = scrub_value(text, detect_names=anonymize).strip()
        if text and any(ch.isalnum() for ch in text):
            cleaned.append((start, end, text))
    return cleaned


def cues_to_transcript(cues, info: dict, *, language: str = "",
                       anonymize: bool = True,
                       clip_start: float = 0.0,
                       clip_end: Optional[float] = None
                       ) -> Optional[TranscriptionResult]:
    """تفريغ من إشارات الترجمة وحدها، مقصوصًا على نطاق المقطع المعالج."""
    selected = []
    for start, end, text in _scrub_cues(cues, anonymize=anonymize):
        if end <= clip_start or (clip_end is not None
                                 and start >= clip_end):
            continue
        start = max(start, clip_start)
        if clip_end is not None:
            end = min(end, clip_end)
        if end > start:
            selected.append((start, end, text))
    if not selected:
        return None
    segments = [AudioSegment(id=i + 1, start=round(s, 3), end=round(e, 3),
                             text_raw=t, text_clean=t)
                for i, (s, e, t) in enumerate(selected)]
    full = " ".join(t for _s, _e, t in selected)
    return TranscriptionResult(
        language=info.get("language") or normalize_language(language)
        or "ar",
        full_text_raw=full, full_text_clean=full, segments=segments,
        words=[],
        engine={"name": "embedded_subtitles", "source": "embedded",
                **info})


_ARABIC_MARKS = re.compile(r"[ً-ٰٟـ]")
_ARABIC_UNIFY = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي",
                               "ة": "ه", "ؤ": "و", "ئ": "ي"})


def _norm_text(text: str) -> str:
    text = _ARABIC_MARKS.sub("", (text or "").lower())
    text = text.translate(_ARABIC_UNIFY)
    return _WS.sub(" ", re.sub(r"[^\w\s]", " ", text)).strip()


def _cue_repeats_speech(cue_norm: str, spoken_norm: str) -> bool:
    """إشارة تعيد الكلام المتداخل معها — لا تُضاف ثانية.

    مطابقة حرفية بعد التنقية، أو أغلب كلمات الإشارة (70٪+) موجودة في
    الكلام المتداخل: ترجمةٌ هي نص الكلام نفسه بصياغة قريبة. إشارة
    مختلفة المحتوى (W32) نسبتها أدنى بكثير فتدخل.
    """
    if not cue_norm or not spoken_norm:
        return False
    if cue_norm in spoken_norm or spoken_norm in cue_norm:
        return True
    cue_tokens = cue_norm.split()
    if not cue_tokens:
        return False
    spoken_tokens = set(spoken_norm.split())
    present = sum(1 for token in cue_tokens if token in spoken_tokens)
    return present / len(cue_tokens) >= 0.7


def merge_cues_into_speech(transcript: TranscriptionResult, cues,
                           info: dict, *, anonymize: bool = True,
                           clip_start: float = 0.0,
                           clip_end: Optional[float] = None
                           ) -> TranscriptionResult:
    """كلام حقيقي + ترجمة مدمجة: بلا ازدواج وبلا إهمال محتوى.

    إشارة في فجوة بلا كلام تدخل، وإشارة متداخلة زمنيًا مع كلام لكن
    مختلفة عنه تدخل مرة واحدة (W32: علامات الترجمة غابت كلها لأن
    التداخل وحده كان سبب إسقاط). ما يعيد نص الكلام المتداخل أو
    أغلبه يُسقط فلا ازدواج. المصدر مسمى في ``engine``.
    """
    speech = [s for s in transcript.segments
              if (s.text_clean or s.text_raw or "").strip()]
    if not speech:
        built = cues_to_transcript(
            cues, info, language=transcript.language,
            anonymize=anonymize, clip_start=clip_start, clip_end=clip_end)
        return built if built is not None else transcript
    added: list[AudioSegment] = []
    gap_added = 0
    for start, end, text in _scrub_cues(cues, anonymize=anonymize):
        if end <= clip_start or (clip_end is not None
                                 and start >= clip_end):
            continue
        start = max(start, clip_start)
        if clip_end is not None:
            end = min(end, clip_end)
        if end <= start:
            continue
        overlapping = [s for s in speech
                       if s.start < end and start < s.end]
        if overlapping:
            spoken = _norm_text(" ".join(
                s.text_clean or s.text_raw for s in overlapping))
            # التداخل وحده ليس ازدواجًا (W32): تُسقط الإشارة فقط إن
            # أعادت الكلام المتداخل؛ المختلفة عنه محتوى مصدر يدخل.
            if _cue_repeats_speech(_norm_text(text), spoken):
                continue
        else:
            gap_added += 1
        added.append(AudioSegment(id=0, start=round(start, 3),
                                  end=round(end, 3),
                                  text_raw=text, text_clean=text))
    if not added:
        return transcript
    merged = sorted([*transcript.segments, *added],
                    key=lambda s: (s.start, s.end))
    for i, segment in enumerate(merged, start=1):
        segment.id = i
    transcript.segments = merged
    full = " ".join((s.text_clean or s.text_raw).strip()
                    for s in merged if (s.text_clean or s.text_raw).strip())
    transcript.full_text_raw = full
    transcript.full_text_clean = full
    engine = dict(transcript.engine or {})
    engine["embedded_subtitles"] = {
        **info, "cues_added": len(added), "gap_cues_added": gap_added,
        "overlapping_cues_added": len(added) - gap_added}
    transcript.engine = engine
    return transcript
