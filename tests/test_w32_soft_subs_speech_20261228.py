"""W32: كلام مسموع + ترجمة soft subs مختلفة متداخلة — العلامات تصل.

العطل المقيس على معين v1.30.37 (جهاز الشغل 2026-12-28 22:06): عينة
mkv ‏12ث فيها كلام «نبدأ الدرس القصير بهدوء…» ومسار subrip مدمج
بعلامات مختلفة عنه (بنفسجية/الغيمة الفضية/الساعة الرملية/القارب
الورقي) متداخلة زمنيًا مع الكلام، فخرج Word/TXT/SRT بنص الكلام فقط
وصفر علامات ترجمة. الترجمة المدمجة محتوى مصدر حقيقي: المختلفة عن
الكلام تدخل مرة واحدة، والمطابقة له لا تُكرَّر.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

MARKERS = ("بنفسجية", "الغيمة الفضية", "الساعة الرملية", "القارب الورقي")
SPOKEN = "نبدأ الدرس القصير بهدوء ثم نراجع الخطوات معا ونختم بملخص واضح الآن"

SRT_AR = """1
00:00:00,500 --> 00:00:03,500
علامة الترجمة الأولى بنفسجية في هذا الدرس

2
00:00:03,500 --> 00:00:06,500
نراجع الغيمة الفضية قبل أن نكمل الشرح

3
00:00:06,500 --> 00:00:09,500
الساعة الرملية تظهر في مثال الترجمة

4
00:00:09,500 --> 00:00:11,500
آخر علامة هي القارب الورقي الصغير
"""


def _ffmpeg(*args: str) -> None:
    made = subprocess.run(["ffmpeg", "-y", "-v", "error", *args],
                          capture_output=True, text=True)
    if made.returncode != 0:
        pytest.skip(f"تعذّر توليد عينة الاختبار: {made.stderr[:200]}")


@pytest.fixture(autouse=True)
def _need_ffmpeg():
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg/ffprobe غير متاحين")


def _make_mkv(tmp_path: Path) -> Path:
    """شكل عينة W32: فيديو + صوت + مسار subrip مدمج (mkv)."""
    srt = tmp_path / "subs_ar.srt"
    srt.write_text(SRT_AR, encoding="utf-8")
    out = tmp_path / "w32-soft-subs.mkv"
    _ffmpeg("-f", "lavfi", "-i", "color=c=navy:s=640x360:r=10:d=12",
            "-f", "lavfi", "-i",
            "sine=frequency=440:sample_rate=44100:duration=12",
            "-i", str(srt),
            "-map", "0:v", "-map", "1:a", "-map", "2:s",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-t", "12",
            "-c:a", "aac", "-c:s", "srt",
            "-metadata:s:s:0", "language=ara", str(out))
    return out


class _FakeSpeech:
    """كلام واحد متداخل زمنيًا مع كل إشارات الترجمة ومختلف عنها."""

    info = type("I", (), {"name": "fake-local"})()
    allow_download = False

    def transcribe(self, *_a, **_k):
        from config.schemas import AudioSegment, TranscriptionResult

        return TranscriptionResult(
            language="ar", full_text_raw=SPOKEN, full_text_clean=SPOKEN,
            segments=[AudioSegment(id=1, start=0.5, end=11.5,
                                   text_raw=SPOKEN, text_clean=SPOKEN)],
            words=[], engine={"name": "fake-local"})


class _NeverCalled:
    info = type("I", (), {"name": "fake-local"})()
    allow_download = False

    def transcribe(self, *_a, **_k):
        raise AssertionError("لا إعادة تفريغ: الكاش صالح والترجمة تُدمج فيه")


class _Models:
    def ensure_available(self, *_a, **_k):
        raise AssertionError("لا حاجة إلى النموذج")


def _run(tmp_path: Path, source: Path, transcriber=None):
    from config.settings import AppConfig
    from core.pipeline import VideoToDocPipeline

    pipeline = VideoToDocPipeline(
        tmp_path / "out", AppConfig(),
        transcriber=transcriber or _FakeSpeech(), model_manager=_Models())
    return pipeline.run(source)


def _docx_text(docx: Path) -> str:
    with zipfile.ZipFile(docx) as z:
        return z.read("word/document.xml").decode("utf-8")


def _transcript(docx: Path) -> dict:
    return json.loads((docx.parent / "transcription.json")
                      .read_text(encoding="utf-8"))


def test_w32_distinct_soft_subs_reach_word_and_txt_with_speech(tmp_path):
    """قبول W32: علامات الترجمة المختلفة تصل مرة واحدة مع نص الكلام."""
    source = _make_mkv(tmp_path)
    docx = _run(tmp_path, source)

    transcript = _transcript(docx)
    full = transcript["full_text_clean"]
    assert "نبدأ الدرس القصير" in full
    for marker in MARKERS:
        assert full.count(marker) == 1, f"علامة غائبة/مكررة: {marker}"

    word = _docx_text(docx)
    txt = "\n".join(p.read_text(encoding="utf-8")
                    for p in docx.parent.glob("*.txt"))
    for marker in MARKERS:
        assert marker in word, f"علامة الترجمة غائبة من Word: {marker}"
        assert marker in txt, f"علامة الترجمة غائبة من TXT: {marker}"


def test_overlapping_distinct_cues_merge_with_speech_unit():
    """قبول وحدة: إشارات مختلفة متداخلة مع الكلام تدخل مرة واحدة."""
    from audio.embedded_subtitles import merge_cues_into_speech
    from config.schemas import AudioSegment, TranscriptionResult

    transcript = TranscriptionResult(
        language="ar", full_text_raw=SPOKEN, full_text_clean=SPOKEN,
        segments=[AudioSegment(id=1, start=0.5, end=11.5,
                               text_raw=SPOKEN, text_clean=SPOKEN)],
        words=[], engine={"name": "fake-local"})
    cues = [(0.5, 3.5, "علامة الترجمة الأولى بنفسجية في هذا الدرس"),
            (3.5, 6.5, "نراجع الغيمة الفضية قبل أن نكمل الشرح"),
            (6.5, 9.5, "الساعة الرملية تظهر في مثال الترجمة"),
            (9.5, 11.5, "آخر علامة هي القارب الورقي الصغير")]
    merged = merge_cues_into_speech(
        transcript, cues, {"codec": "subrip", "language": "ar"})
    assert "نبدأ الدرس القصير" in merged.full_text_clean
    for marker in MARKERS:
        assert merged.full_text_clean.count(marker) == 1, marker
    # الدمج ثانية (كاش/استئناف) لا يكرر العلامات.
    again = merge_cues_into_speech(
        merged, cues, {"codec": "subrip", "language": "ar"})
    for marker in MARKERS:
        assert again.full_text_clean.count(marker) == 1, marker


def test_overlapping_cue_matching_speech_is_not_duplicated():
    """خصم: ترجمة تطابق الكلام المتداخل (نفس النص) لا تُكرَّر."""
    from audio.embedded_subtitles import merge_cues_into_speech
    from config.schemas import AudioSegment, TranscriptionResult

    spoken = "نبدأ الدرس القصير بهدوء ثم نراجع الخطوات"
    transcript = TranscriptionResult(
        language="ar", full_text_raw=spoken, full_text_clean=spoken,
        segments=[AudioSegment(id=1, start=0.5, end=6.5,
                               text_raw=spoken, text_clean=spoken)],
        words=[], engine={"name": "fake-local"})
    merged = merge_cues_into_speech(
        transcript,
        [(0.5, 3.5, "نبدأ الدرس القصير بهدوء"),
         (3.5, 6.5, "ثم نراجع الخطوات معًا")],
        {"codec": "subrip", "language": "ar"})
    assert merged.full_text_clean.count("نبدأ الدرس القصير") == 1
    assert merged.full_text_clean.count("نراجع الخطوات") == 1


def test_stale_cached_speech_without_subtitles_gets_cues_merged(tmp_path):
    """خصم كاش: تفريغ محفوظ بكلام بلا ترجمة لا يحجب soft subs للأبد.

    إعادة W32 على v1.30.37 أعادت استعمال مجلد المخرج نفسه؛ كاش كلام
    قديم بلا أي أثر للترجمة يجب أن تُدمج فيه الإشارات دون إعادة
    تفريغ Whisper، وأن تصل العلامات للمخرج المعاد بناؤه.
    """
    source = _make_mkv(tmp_path)
    docx = _run(tmp_path, source)

    # محاكاة كاش ما قبل الإصلاح: كلام فقط، صفر أثر للترجمة المدمجة.
    path = docx.parent / "transcription.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["segments"] = [s for s in data["segments"]
                        if "نبدأ الدرس" in s["text_clean"]]
    data["full_text_raw"] = SPOKEN
    data["full_text_clean"] = SPOKEN
    data["engine"] = {"name": "fake-local"}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    # بصمة الملف تغيرت: حدّث checksum الحالة كما لو كان هذا هو المحفوظ.
    from core.job_state import file_checksum

    state_path = next(docx.parent.glob("*.json"))
    for candidate in docx.parent.glob("*.json"):
        try:
            state = json.loads(candidate.read_text(encoding="utf-8"))
        except Exception:
            continue
        ref = (state.get("artifacts") or {}).get("transcription")
        if ref:
            state_path = candidate
            ref["checksum"] = file_checksum(path)
            candidate.write_text(
                json.dumps(state, ensure_ascii=False, indent=2),
                encoding="utf-8")
            break

    docx2 = _run(tmp_path, source, transcriber=_NeverCalled())
    transcript = _transcript(docx2)
    for marker in MARKERS:
        assert transcript["full_text_clean"].count(marker) == 1, marker
    word = _docx_text(docx2)
    for marker in MARKERS:
        assert marker in word, f"علامة غائبة من Word بعد الكاش: {marker}"
