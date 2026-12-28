"""H35: ترجمة مدمجة (mov_text/SRT داخل الحاوية) يجب أن تصل لمخرج العميل.

العطل المقيس على معين v1.30.35 (جهاز البيت 2026-12-28): فيديو صامت
بمسار ترجمة mov_text عربي اكتمل محليًا لكن العلامات غابت من كل مخرجات
العميل وصفر txt/md/srt/vtt، وtranscription.json قال silent_audio.
الترجمة المدمجة مصدر نص مشروع بتوقيتات — لا تُهمل ولا يُخترع كلام.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

MARKERS = ("4821", "خريطة الحديقة", "مفتاح البوابة الزرقاء")

SRT_AR = """1
00:00:00,500 --> 00:00:03,500
الترجمة المدمجة تحمل علامة النجوم 4821 في هذا المقطع

2
00:00:04,500 --> 00:00:07,500
نراجع خريطة الحديقة قبل غروب الشمس في المساء

3
00:00:08,500 --> 00:00:11,500
العلامة الأخيرة هي مفتاح البوابة الزرقاء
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


def _make_mp4(tmp_path: Path, srt_text: str = SRT_AR, *,
              audio: str = "silent", name: str = "embedded.mp4",
              sub_codec: str = "mov_text", extra_subs=()) -> Path:
    """فيديو خلفية سادة + صوت (صامت/نغمة/لا شيء) + مسارات ترجمة مدمجة."""
    srt = tmp_path / "subs_ar.srt"
    srt.write_text(srt_text, encoding="utf-8")
    inputs = ["-f", "lavfi", "-i", "color=c=navy:s=640x360:r=10:d=12"]
    maps = ["-map", "0:v"]
    if audio == "silent":
        inputs += ["-f", "lavfi", "-t", "12", "-i",
                   "anullsrc=r=44100:cl=stereo"]
        maps += ["-map", "1:a"]
    elif audio == "tone":
        inputs += ["-f", "lavfi", "-i",
                   "sine=frequency=440:sample_rate=44100:duration=12"]
        maps += ["-map", "1:a"]
    sub_inputs = [srt]
    for i, (text, _lang) in enumerate(extra_subs):
        p = tmp_path / f"subs_extra_{i}.srt"
        p.write_text(text, encoding="utf-8")
        sub_inputs.append(p)
    base = 2 if audio != "none" else 1
    for i, p in enumerate(sub_inputs):
        inputs += ["-i", str(p)]
        maps += ["-map", f"{base + i}:s"]
    meta = ["-metadata:s:s:0", "language=ara"]
    for i, (_text, lang) in enumerate(extra_subs, start=1):
        meta += [f"-metadata:s:s:{i}", f"language={lang}"]
    out = tmp_path / name
    codec_args = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-t", "12"]
    if audio != "none":
        codec_args += ["-c:a", "aac"]
    codec_args += ["-c:s", sub_codec]
    _ffmpeg(*inputs, *maps, *codec_args, *meta, str(out))
    return out


class _NeverCalled:
    info = type("I", (), {"name": "faster-whisper"})()
    allow_download = False

    def transcribe(self, *_a, **_k):
        raise AssertionError("Whisper لا يُشغَّل: لا كلام مسموع في العينة")


class _Models:
    def ensure_available(self, *_a, **_k):
        raise AssertionError("لا حاجة إلى النموذج")


def _run(tmp_path: Path, source: Path, transcriber=None):
    from config.settings import AppConfig
    from core.pipeline import VideoToDocPipeline

    pipeline = VideoToDocPipeline(
        tmp_path / "out", AppConfig(),
        transcriber=transcriber or _NeverCalled(), model_manager=_Models())
    return pipeline.run(source)


def _docx_text(docx: Path) -> str:
    with zipfile.ZipFile(docx) as z:
        return z.read("word/document.xml").decode("utf-8")


def _transcript(docx: Path) -> dict:
    return json.loads((docx.parent / "transcription.json")
                      .read_text(encoding="utf-8"))


def test_h35_mov_text_markers_reach_word_and_txt(tmp_path):
    """قبول H35: علامات الترجمة وحدها تصل Word وTXT بتوقيتاتها."""
    source = _make_mp4(tmp_path)
    docx = _run(tmp_path, source)

    transcript = _transcript(docx)
    assert transcript["engine"]["name"] == "embedded_subtitles"
    starts = [s["start"] for s in transcript["segments"]]
    assert starts == pytest.approx([0.5, 4.5, 8.5], abs=0.2)

    word = _docx_text(docx)
    for marker in MARKERS:
        assert marker in word, f"علامة الترجمة غائبة من Word: {marker}"

    txt_files = list(docx.parent.glob("*.txt"))
    assert txt_files, "صفر TXT رغم وجود نص ترجمة مدمجة"
    txt = "\n".join(p.read_text(encoding="utf-8") for p in txt_files)
    for marker in MARKERS:
        assert marker in txt, f"علامة الترجمة غائبة من TXT: {marker}"

    srt_files = list(docx.parent.glob("*.srt"))
    assert srt_files, "صفر SRT رغم توقيتات الترجمة المدمجة"
    srt = "\n".join(p.read_text(encoding="utf-8") for p in srt_files)
    assert "4821" in srt and "-->" in srt


# ── خصم مستقل ────────────────────────────────────────────────────────
def test_cues_without_valid_timing_are_dropped_not_invented():
    from audio.embedded_subtitles import parse_srt_cues

    assert parse_srt_cues("نص بلا توقيت أصلًا\n\nسطر آخر") == []
    assert parse_srt_cues(
        "1\n00:00:05,000 --> 00:00:05,000\nنهاية تساوي البداية\n") == []
    assert parse_srt_cues(
        "1\nوقت فاسد --> وقت فاسد\nنص\n") == []
    cues = parse_srt_cues(
        "1\n00:00:01,000 --> 00:00:02,000\n<i>نص</i> {\\an8}نظيف\n")
    assert cues == [(1.0, 2.0, "نص نظيف")]


def test_stream_selection_prefers_config_language_and_skips_bitmap():
    from audio.embedded_subtitles import select_subtitle_stream

    streams = [
        {"index": 2, "codec": "hdmv_pgs_subtitle", "language": "ara",
         "default": True, "forced": False},
        {"index": 3, "codec": "mov_text", "language": "eng",
         "default": True, "forced": False},
        {"index": 4, "codec": "mov_text", "language": "ara",
         "default": False, "forced": False},
    ]
    # العربية النصية تفوز على الإنجليزية الافتراضية وعلى الصورية.
    assert select_subtitle_stream(streams, "ar")["index"] == 4
    # لغة أخرى وحدها تُستخدم — مصدر نص حقيقي لا يُهمل.
    assert select_subtitle_stream(streams[1:2], "ar")["index"] == 3
    # صورية وحدها: لا اختراع.
    assert select_subtitle_stream(streams[:1], "ar") is None
    assert select_subtitle_stream([], "ar") is None


def test_srt_inside_mkv_container_extracts_with_timings(tmp_path):
    from audio.embedded_subtitles import cues_to_transcript, extract_embedded_cues
    from utils.ffmpeg_service import FFmpegService

    source = _make_mp4(tmp_path, name="embedded.mkv", sub_codec="srt")
    cues, info = extract_embedded_cues(FFmpegService(), source, "ar")
    assert info["codec"] == "subrip"
    assert [c[0] for c in cues] == pytest.approx([0.5, 4.5, 8.5], abs=0.2)
    transcript = cues_to_transcript(cues, info, language="ar")
    assert transcript is not None
    for marker in MARKERS:
        assert marker in transcript.full_text_clean


def test_multiple_tracks_only_preferred_language_reaches_transcript(tmp_path):
    from audio.embedded_subtitles import cues_to_transcript, extract_embedded_cues
    from utils.ffmpeg_service import FFmpegService

    english = ("1\n00:00:00,500 --> 00:00:03,500\n"
               "ENGLISHONLYMARKER should not duplicate\n")
    source = _make_mp4(tmp_path, extra_subs=[(english, "eng")])
    cues, info = extract_embedded_cues(FFmpegService(), source, "ar")
    transcript = cues_to_transcript(cues, info, language="ar")
    assert transcript is not None
    assert "ENGLISHONLYMARKER" not in transcript.full_text_clean
    assert "4821" in transcript.full_text_clean


def test_sensitive_subtitle_text_is_scrubbed_by_privacy_gate():
    from audio.embedded_subtitles import cues_to_transcript

    cues = [(0.5, 3.5,
             "راسلني على secret.person@example.com أو 0551234567 "
             "ورقم الهوية 1234567890 ثم نكمل الشرح")]
    transcript = cues_to_transcript(
        cues, {"codec": "mov_text", "language": "ar"}, anonymize=True)
    assert transcript is not None
    text = transcript.full_text_clean
    assert "secret.person@example.com" not in text
    assert "0551234567" not in text
    assert "1234567890" not in text
    assert "نكمل الشرح" in text


def test_no_subtitles_silent_and_no_audio_reasons_preserved(tmp_path):
    silent = tmp_path / "silent.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=c=navy:s=640x360:r=10:d=6",
            "-f", "lavfi", "-t", "6", "-i", "anullsrc=r=44100:cl=stereo",
            "-map", "0:v", "-map", "1:a", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "6",
            str(silent))
    docx = _run(tmp_path / "a", silent)
    transcript = _transcript(docx)
    assert transcript["engine"]["reason"] == "silent_audio"
    assert transcript["segments"] == []

    no_audio = tmp_path / "noaudio.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=c=navy:s=640x360:r=10:d=6",
            "-map", "0:v", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-t", "6", str(no_audio))
    docx2 = _run(tmp_path / "b", no_audio)
    transcript2 = _transcript(docx2)
    assert transcript2["engine"]["reason"] == "no_audio_stream"
    assert transcript2["segments"] == []


def test_no_audio_stream_with_subtitles_uses_subtitles(tmp_path):
    source = _make_mp4(tmp_path, audio="none")
    docx = _run(tmp_path, source)
    transcript = _transcript(docx)
    assert transcript["engine"]["name"] == "embedded_subtitles"
    assert transcript["engine"]["audio_reason"] == "no_audio_stream"
    txt = "\n".join(p.read_text(encoding="utf-8")
                    for p in docx.parent.glob("*.txt"))
    for marker in MARKERS:
        assert marker in txt


def test_real_speech_plus_subtitles_no_duplication(tmp_path):
    from config.schemas import AudioSegment, TranscriptionResult

    spoken = "الترجمة المدمجة تحمل علامة النجوم 4821 في هذا المقطع"

    class FakeSpeech:
        info = type("I", (), {"name": "fake-local"})()
        allow_download = False

        def transcribe(self, *_a, **_k):
            return TranscriptionResult(
                language="ar", full_text_raw=spoken, full_text_clean=spoken,
                segments=[AudioSegment(id=1, start=0.5, end=3.5,
                                       text_raw=spoken, text_clean=spoken)],
                words=[], engine={"name": "fake-local"})

    source = _make_mp4(tmp_path, audio="tone")
    docx = _run(tmp_path, source, transcriber=FakeSpeech())
    transcript = _transcript(docx)
    full = transcript["full_text_clean"]
    # ما قيل وترجمته معًا مرة واحدة؛ إشارتا الفجوة تدخلان مرة واحدة.
    assert full.count("4821") == 1
    assert full.count("خريطة الحديقة") == 1
    assert full.count("مفتاح البوابة الزرقاء") == 1
    assert transcript["engine"]["embedded_subtitles"]["gap_cues_added"] == 2
