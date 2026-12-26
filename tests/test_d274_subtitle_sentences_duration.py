"""D-274: بطاقات SRT/VTT على حدود الجمل وفارق مدة HTML مفسر.

الدليل الحي (الجهاز الثالث، v1.30.29، 2026-12-26 19:13): خمس بطاقات
آخرها ينتهي 27.500ث بينما مدة HTML المعروضة 34ث بلا تفسير، وجملتان
مقطوعتان عبر البطاقات 1-2 و4-5. ذيل الوسائط صمت بعد آخر كلام، فلا
تُمدّ بطاقة فوقه؛ يُفسَّر الفارق حيث يراه العميل في HTML، وتُقسَّم
البطاقات عند نهاية جملة متى وُجدت قريبة من حد التقسيم.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.schemas import (
    AudioSegment,
    DocumentPlan,
    DocumentSection,
    TranscriptionResult,
    VideoMetadata,
    WordTimestamp,
)
from config.settings import DocumentConfig
from document.exporters import ExportContext
from document.exporters.html_export import render_html
from document.subtitles import build_cues, render_srt, render_vtt

SENTENCES = [
    "الخطوة الأولى افتح صفحة الإعدادات من القائمة الرئيسية.",
    "الخطوة الثانية اختر إعدادات الخصوصية ثم فعل خيار إخفاء الأسماء والوجوه قبل المعالجة.",
    "الخطوة الثالثة احفظ التغييرات ثم ارجع إلى الصفحة الرئيسية وابدأ المعالجة.",
    "بعد الانتهاء افتح المستند وراجع الخطوات المرقمة واللقطات ثم صدر النتيجة بالصيغة التي تناسبك.",
]
TEXT = " ".join(SENTENCES)


def _transcript(end=27.5):
    segment = AudioSegment(
        id=1, start=0.0, end=end, text_raw=TEXT, text_clean=TEXT)
    return TranscriptionResult(
        language="ar", full_text_raw=TEXT, full_text_clean=TEXT,
        segments=[segment])


def test_cues_split_on_sentence_boundaries_not_mid_sentence():
    cues = build_cues(_transcript())
    assert " ".join(cue[2] for cue in cues) == TEXT
    # لا بطاقة تنتهي وسط جملة ما دامت نهاية جملة في متناول التقسيم.
    assert all(cue[2].endswith(".") for cue in cues), cues
    assert cues[-1][1] == 27.5


def test_word_timed_cues_also_break_on_sentence_boundaries():
    tokens = TEXT.split()
    step = 27.5 / len(tokens)
    words = [WordTimestamp(word=token, start=index * step,
                           end=(index + 1) * step)
             for index, token in enumerate(tokens)]
    segment = AudioSegment(
        id=1, start=0.0, end=27.5, text_raw=TEXT, text_clean=TEXT,
        words=words)
    transcript = TranscriptionResult(
        language="ar", full_text_raw=TEXT, full_text_clean=TEXT,
        segments=[segment])
    cues = build_cues(transcript)
    assert " ".join(cue[2] for cue in cues) == TEXT
    assert all(cue[2].endswith(".") for cue in cues), cues


def test_srt_and_vtt_stay_identical_after_sentence_split():
    srt = render_srt(_transcript())
    vtt = render_vtt(_transcript())
    for sentence in SENTENCES:
        assert sentence in srt.replace("\n", " ")
        assert sentence in vtt.replace("\n", " ")
    assert "00:00:27,500" in srt
    assert "00:00:27.500" in vtt


def _html(tmp_path, duration, speech_end):
    images = tmp_path / "keyframes"
    images.mkdir(exist_ok=True)
    plan = DocumentPlan(
        title="دليل", sections=[DocumentSection(title="القسم الأول")])
    metadata = VideoMetadata(
        filename="clip.mp4", path=tmp_path / "clip.mp4",
        duration_seconds=duration, width=1280, height=720, fps=30.0,
        codec="h264", has_audio=True, has_video=True)
    ctx = ExportContext(
        plan=plan, metadata=metadata, images_dir=images,
        base_path=tmp_path / "clip.docx", transcript=_transcript(speech_end),
        document_config=DocumentConfig())
    return render_html(ctx)


def test_html_explains_silent_tail_after_last_speech(tmp_path):
    text = _html(tmp_path, duration=34.0, speech_end=27.5)
    assert "المدة: 00:00:34" in text
    assert "الكلام حتى 00:00:27" in text


def test_html_no_tail_note_when_speech_reaches_end(tmp_path):
    text = _html(tmp_path, duration=34.0, speech_end=33.5)
    assert "المدة: 00:00:34" in text
    assert "الكلام حتى" not in text
