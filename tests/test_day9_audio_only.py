"""اليوم التاسع — الصوت فقط إلى مستند.

عيوب مؤكدة بعينات حقيقية قبل الإصلاح:
- غلاف ألبوم attached_pic يُحسب فيديو فيشغّل المسار البصري.
- فيديو حقيقي داخل منتقي الصوت يمرّ بمسار الفيديو صامتًا.
- امتدادات واجهة الصوت لا تطابق الدفعات (.dts/.ra/.webm).
- مستند صوتي يحمل «محتوى مرئي» و«اللقطات»، والصامت يخرج فارغًا
  مضللًا بتحذير «مبني على الشاشة».
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from config.schemas import AudioSegment, TranscriptionResult, VideoMetadata
from config.settings import AppConfig
from core.exceptions import MediaValidationError
from document.planner import TimelinePlanner
from document.quality import completeness
from utils.media_probe import extract_video_facts, probe_raw


def _facts(streams, allow=True):
    return extract_video_facts(
        {"format": {"duration": "120.0"}, "streams": streams},
        allow_audio_only=allow)


AUDIO = {"codec_type": "audio", "codec_name": "aac", "sample_rate": "44100"}
COVER = {"codec_type": "video", "codec_name": "mjpeg", "width": 320,
         "height": 240, "avg_frame_rate": "90000/1",
         "disposition": {"attached_pic": 1}}
VIDEO = {"codec_type": "video", "codec_name": "h264", "width": 320,
         "height": 240, "avg_frame_rate": "10/1",
         "disposition": {"attached_pic": 0}}


def test_album_cover_is_not_a_video_stream():
    facts = _facts([AUDIO, COVER])
    assert facts["has_video"] is False
    assert facts["width"] == 0 and facts["codec"] == "aac"


def test_real_video_in_audio_path_is_rejected_clearly():
    with pytest.raises(MediaValidationError) as info:
        _facts([VIDEO, AUDIO])
    assert "مسار فيديو حقيقي" in str(info.value)


def test_audio_path_without_audio_stream_is_rejected_clearly():
    with pytest.raises(MediaValidationError) as info:
        _facts([COVER])
    assert "لا يوجد مسار صوتي" in str(info.value)


def test_multiple_audio_streams_are_counted():
    facts = _facts([AUDIO, dict(AUDIO)])
    assert facts["audio_streams"] == 2


def test_audio_extensions_match_between_ui_and_batch():
    from core.batch import AUDIO_SUFFIXES
    from ui.main_window import AUDIO_FILTER

    import re

    listed = {"." + ext for ext in
              re.findall(r"\*\.([a-z0-9]+)", AUDIO_FILTER)}
    assert listed == AUDIO_SUFFIXES


def _transcript(texts):
    return TranscriptionResult(
        language="ar", full_text_raw=" ".join(texts),
        full_text_clean=" ".join(texts),
        segments=[AudioSegment(id=i + 1, start=i * 10.0, end=i * 10.0 + 8,
                               text_raw=t, text_clean=t)
                  for i, t in enumerate(texts)])


def test_audio_plan_abstract_claims_no_screenshots():
    plan = TimelinePlanner().build(
        _transcript(["قررنا تأجيل الإطلاق إلى الأحد."]), [],
        "اجتماع", "مستند مُولَّد من تسجيل صوتي")
    assert "لقطات" not in plan.abstract
    assert "صوتي" in plan.abstract


def test_silent_audio_plan_declares_no_speech():
    empty = TranscriptionResult(language="ar", full_text_raw="",
                                full_text_clean="", segments=[])
    plan = TimelinePlanner().build(empty, [], "صامت",
                                   "مستند مُولَّد من تسجيل صوتي")
    assert len(plan.sections) == 1
    assert "لا كلام" in plan.sections[0].title
    assert "لم يُرصد كلام" in plan.sections[0].blocks[0].text
    assert "لقطات" not in plan.abstract


def test_silent_warning_without_keyframes_claims_no_screen():
    gaps = [{"start": 0.0, "end": 60.0, "reason": "silent"}]
    _info, warnings = completeness([], 60.0, transcript_gaps=gaps,
                                   keyframe_times=[])
    assert any("لا محتوى مرئي" in w for w in warnings)
    assert not any("مبنيّ على الشاشة" in w for w in warnings)


def test_audio_cover_kicker_is_not_visual(tmp_path):
    from document.word_generator import DocumentGenerator

    plan = TimelinePlanner().build(
        _transcript(["أهلا بالجميع في الاجتماع."]), [], "اجتماع",
        "مستند مُولَّد من تسجيل صوتي")
    metadata = VideoMetadata(
        filename="اجتماع.m4a", path=tmp_path / "اجتماع.m4a",
        duration_seconds=60.0, width=0, height=0, fps=0.0, codec="aac",
        has_audio=True, has_video=False)
    out = tmp_path / "اجتماع.docx"
    DocumentGenerator().generate(plan, metadata, tmp_path, out)
    from docx import Document

    doc = Document(str(out))
    text = "\n".join(p.text for p in doc.paragraphs)
    footer = "\n".join(
        p.text for s in doc.sections for p in s.footer.paragraphs)
    assert "تقرير تفريغ تسجيل صوتي" in footer
    assert "تفريغ تسجيل صوتي" in text
    assert "محتوى مرئي" not in text
    assert "اللقطات" not in text


def _ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-y", "-v", "error", *args],
                          capture_output=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg غير متاح")
def test_real_cover_mp3_probes_as_audio(tmp_path):
    source = tmp_path / "بغلاف.mp3"
    made = _ffmpeg(
        "-f", "lavfi", "-i", "color=c=red:s=320x240:d=0.04",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-map", "1:a", "-map", "0:v", "-c:a", "libmp3lame",
        "-c:v", "mjpeg", "-id3v2_version", "3",
        "-disposition:v", "attached_pic", str(source))
    if made.returncode != 0 or not source.exists():
        pytest.skip("تعذّر توليد MP3 بغلاف")
    facts = extract_video_facts(probe_raw(source), allow_audio_only=True)
    assert facts["has_video"] is False


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg غير متاح")
def test_silent_audio_document_declares_no_speech(tmp_path):
    source = tmp_path / "silent.m4a"
    made = _ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
                   "-t", "3", "-c:a", "aac", str(source))
    if made.returncode != 0:
        pytest.skip("تعذّر توليد ملف صامت")

    from core.pipeline import VideoToDocPipeline

    class NeverCalled:
        info = type("I", (), {"name": "faster-whisper"})()
        allow_download = False

        def transcribe(self, *_a, **_k):
            raise AssertionError("لا تفريغ على صمت")

    class Models:
        def ensure_available(self, *_a, **_k):
            raise AssertionError("لا حاجة إلى النموذج")

        def is_available(self, *_a, **_k):
            return True

    pipeline = VideoToDocPipeline(tmp_path / "out", AppConfig(),
                                  transcriber=NeverCalled(),
                                  model_manager=Models())
    docx = pipeline.run(source, allow_audio_only=True)
    from docx import Document

    text = "\n".join(p.text for p in Document(str(docx)).paragraphs)
    assert "لا كلام في المصدر" in text
    assert "محتوى مرئي" not in text
    assert not any("مبنيّ على الشاشة" in n for n in pipeline.last_notes)
    transcript = json.loads(
        (docx.parent / "transcription.json").read_text(encoding="utf-8"))
    assert transcript["engine"]["reason"] == "silent_audio"


def test_default_audio_stream_is_chosen_not_first():
    second = dict(AUDIO, disposition={"default": 1})
    facts = _facts([AUDIO, second])
    assert facts["audio_stream_index"] == 1


def test_broken_policy_locks_meeting_recording(tmp_path):
    from config.policy import load

    bad = tmp_path / "policy.yaml"
    bad.write_text("allow_cloud_ai: [", encoding="utf-8")
    policy = load(bad)
    assert policy.allow_meeting_recording is False
    assert "allow_meeting_recording" in policy.locked


def test_empty_export_lock_is_restrictive(tmp_path):
    from config.policy import load

    path = tmp_path / "policy.yaml"
    path.write_text("lock_export_formats: []\n", encoding="utf-8")
    policy = load(path)
    assert policy.lock_export_formats == []
    assert "lock_export_formats" in policy.locked


def test_zero_byte_diarization_model_is_missing(tmp_path):
    from audio.diarization import MODELS, ensure_models

    target = tmp_path / MODELS[0].name
    target.write_bytes(b"")
    with pytest.raises(Exception) as info:
        ensure_models(False, root=tmp_path)
    assert "غير مثبّت" in str(info.value)


def test_subtitles_keep_numbered_speaker_on_turn_change():
    from document.subtitles import build_cues

    transcript = TranscriptionResult(
        language="ar", full_text_raw="", full_text_clean="",
        segments=[
            AudioSegment(id=1, start=0, end=4, text_raw="هل نؤجل؟",
                         text_clean="هل نؤجل؟", speaker="متحدث 1"),
            AudioSegment(id=2, start=4, end=8, text_raw="نعم، للأحد.",
                         text_clean="نعم، للأحد.", speaker="متحدث 2"),
        ])
    cues = build_cues(transcript)
    assert cues[0][2].startswith("متحدث 1:")
    assert cues[1][2].startswith("متحدث 2:")


def test_chapters_shift_whole_list_not_first_only():
    from config.schemas import DocumentPlan, DocumentSection
    from document.exporters.chapters_export import build_chapters

    plan = DocumentPlan(title="اجتماع", sections=[
        DocumentSection(title="أ", start_timestamp=1800),
        DocumentSection(title="ب", start_timestamp=2400),
        DocumentSection(title="ج", start_timestamp=3000)])
    assert build_chapters(plan, 3600) == [(0, "أ"), (600, "ب"), (1200, "ج")]


def test_pptx_note_reaches_slide_bullets():
    from config.schemas import DocumentBlock, DocumentSection
    from document.exporters.pptx_export import section_bullets

    section = DocumentSection(title="قرارات", blocks=[
        DocumentBlock(kind="note", text="قررنا تأجيل الإطلاق إلى الأحد."),
        DocumentBlock(kind="paragraph",
                      text="ناقش الفريق خطة الإطلاق والميزانية مطولًا اليوم.")])
    bullets = section_bullets(section)
    assert bullets and "تأجيل الإطلاق" in bullets[0]
