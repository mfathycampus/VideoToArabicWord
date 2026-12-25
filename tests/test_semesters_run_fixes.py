"""إصلاحات تجربة 1.28.0 الحقيقية (دليل PowerSIS «حذف Semesters وإضافة جديد»).

أربعة عيوب رُصدت في مستندٍ خرج بدرجة 92٪:
1. قصّ التركيز على القائمة الجانبية، والتعليق عن سحبٍ إلى «Day C» خارج القصّ.
2. ملاحظة «لم تظهر في هذا الجزء وقد تُشرح في الجزء التالي» يليها شرحها مباشرةً.
3. لقطة «Loading» فارغة تلتها النافذة نفسها محمَّلة بعد ثلاث ثوانٍ.
4. مسار صوتيّ صامت (‎-91 dBFS): تحذيرات «ضاع كلام» لفيديو بلا ميكروفون عمدًا.
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw

from ai.visual_author import (
    VisualAuthor,
    VisualAuthorConfig,
    _widen_to_change,
    drop_part_boundary_notes,
    superseded_loading_frames,
    _Authored,
)
from config.schemas import (
    AudioSegment,
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    KeyframeMetadata,
    TranscriptionResult,
)
from document.quality import completeness, evaluate


def _kf(image_id, timestamp, filename="x.jpg", ocr=""):
    return KeyframeMetadata(image_id=image_id, timestamp=timestamp, filename=filename,
                            scene_id=image_id, change_score=0.3, width=1366,
                            height=506, selection_reason="stable_frame", ocr_text=ocr)


def _screens(tmp_path: Path):
    """قائمة جانبية يسارًا وجدول يمينًا؛ في الثانية بطاقة في القائمة وأخرى في «Day C»."""
    before = Image.new("RGB", (1366, 506), "white")
    draw = ImageDraw.Draw(before)
    draw.rectangle((0, 0, 340, 506), fill=(235, 235, 235))
    before.save(tmp_path / "0012.jpg")
    after = before.copy()
    draw = ImageDraw.Draw(after)
    draw.rectangle((18, 145, 200, 158), fill=(40, 200, 60))      # سطر الحالة في القائمة
    draw.rectangle((770, 240, 950, 270), fill=(230, 120, 170))   # السحب إلى Day C
    after.save(tmp_path / "0013.jpg")


# ── 1. القصّ يشمل ما تغيّر ────────────────────────────────────────────
def test_focus_widens_to_include_the_change_outside_it(tmp_path):
    _screens(tmp_path)
    box = _widen_to_change((0.0, 0.03, 0.37, 0.57), tmp_path, "0012.jpg", "0013.jpg")
    assert box is not None and box[2] >= 950 / 1366     # «Day C» داخل القصّ الآن
    assert box[0] == 0.0                                # والقائمة باقية


def test_focus_is_kept_when_the_change_is_inside_it(tmp_path):
    _screens(tmp_path)
    mostly = (0.5, 0.3, 0.8, 0.7)          # «Day C» فيه، وسطر القائمة الصغير خارجه
    assert _widen_to_change(mostly, tmp_path, "0012.jpg", "0013.jpg") == mostly
    inside = (0.0, 0.2, 0.75, 0.6)
    assert _widen_to_change(inside, tmp_path, "0012.jpg", "0013.jpg") == inside


def test_focus_is_kept_on_a_new_screen(tmp_path):
    Image.new("RGB", (800, 400), "white").save(tmp_path / "a.jpg")
    Image.new("RGB", (800, 400), "black").save(tmp_path / "b.jpg")
    box = (0.1, 0.1, 0.4, 0.4)
    assert _widen_to_change(box, tmp_path, "a.jpg", "b.jpg") == box
    assert _widen_to_change(box, tmp_path, None, "b.jpg") == box


def test_assembled_figure_uses_the_widened_crop(tmp_path):
    _screens(tmp_path)
    Image.new("RGB", (10, 10)).save(tmp_path / "0013_focus_0.00-0.00-0.40-0.40.jpg")
    frames = [_kf(12, 82.0, "0012.jpg"), _kf(13, 85.7, "0013.jpg")]

    class Vision:
        supports_vision = True
        info = type("I", (), {"name": "fake", "is_local": True})()
        model = "m"

        def is_available(self):
            return True

        def complete(self, system_prompt, user_prompt, max_tokens=2048, timeout=180):
            return json.dumps({"sections": [{"title": "توزيع الصفوف", "blocks": [
                {"type": "figure", "id": 12, "caption": "جدول فارغ"},
                {"type": "figure", "id": 13, "caption": "سحب English إلى Day C",
                 "focus": [0.0, 0.03, 0.37, 0.57]}]}]})

    plan = VisualAuthor(Vision()).build_plan(
        TranscriptionResult(language="ar", full_text_raw="", full_text_clean="",
                            segments=[], words=[]),
        frames, tmp_path, "ملف")
    figure = [b for b in plan.sections[0].blocks if b.image_id == 13][0]
    # قصّ تشغيلٍ سابق لا يبقى في المجلّد
    assert sorted(p.name for p in tmp_path.glob("*_focus_*.jpg")) == [figure.image_filename]
    with Image.open(tmp_path / figure.image_filename) as crop:
        assert crop.width >= 950                          # يصل إلى «Day C»


def test_short_durations_show_seconds_on_the_cover():
    from utils.timestamps import humanize_duration

    assert humanize_duration(105.5, precise=True) == "دقيقة و46 ثانية"
    assert humanize_duration(105.5) == "دقيقة"                 # الواجهة كما كانت
    assert humanize_duration(3725, precise=True) == "ساعة ودقيقتان"


# ── 2. ملاحظات حدود الأجزاء ─────────────────────────────────────────
def test_part_boundary_notes_are_dropped_after_merge():
    note = {"kind": "note", "s": [], "img": [],
            "text": "خطوات السحب لم تظهر في هذا الجزء، وقد تُشرح في الجزء التالي."}
    sourced = {"kind": "note", "s": [3], "img": [],
               "text": "سنعود إليها في الجزء التالي من الشرح."}
    step = {"kind": "step", "s": [], "img": [1], "text": "اسحب الصف إلى اليوم."}
    authored = [_Authored(sections=[{"title": "أ", "summary": "",
                                     "blocks": [step, note, sourced]}]),
                _Authored(sections=[{"title": "ب", "summary": "", "blocks": [note]}])]
    assert drop_part_boundary_notes(authored) == 2
    assert authored[0].sections[0]["blocks"] == [step, sourced]   # المسنَدة تبقى
    assert authored[1].sections == []                             # قسمٌ فرغ يسقط


def test_continuation_prompt_forbids_boundary_notes():
    from ai.visual_author import CONTINUATION_NOTE

    assert "يأتي بعده" in CONTINUATION_NOTE


# ── 3. لقطات التحميل ────────────────────────────────────────────────
def test_loading_frame_followed_by_the_loaded_screen_is_dropped():
    frames = [
        _kf(7, 57.1, ocr="First, let's create a class!\nTimetable"),
        _kf(8, 61.8, ocr="Import From Schoology x\n"
                         "Step 1 of 2 - Select Schoology Classes\nO Loading"),
        _kf(9, 64.5, ocr="Chemistry\nImport From Schoology\n"
                         "Step 1 of 2 - Select Schoology Classes\nEnglish"),
    ]
    assert superseded_loading_frames(frames) == [8]


def test_loading_frame_without_a_successor_is_kept():
    frames = [_kf(1, 1.0, ocr="Reports dashboard\nLoading"),
              _kf(2, 40.0, ocr="Reports dashboard\nTotals")]       # بعد 39 ثانية
    assert superseded_loading_frames(frames) == []
    assert superseded_loading_frames([_kf(1, 1.0, ocr="Loading")]) == []


# ── 4. المصدر الصامت ────────────────────────────────────────────────
def test_silent_source_gives_one_clear_warning():
    gaps = [{"start": 0.0, "end": 105.5, "level_dbfs": -91.0, "reason": "silent"}]
    info, warnings = completeness([], 105.5, transcript_gaps=gaps,
                                  keyframe_times=[2.4, 5.0, 27.1])
    assert info["silent_source"] is True
    assert len(warnings) == 1 and warnings[0].startswith("silent_source:")
    assert not any("ضاع كلام" in w for w in warnings)


def test_silence_inside_speech_still_warns_normally():
    segment = AudioSegment(id=1, start=0.0, end=5.0, text_raw="مرحبا", text_clean="مرحبا")
    gaps = [{"start": 5.0, "end": 100.0, "reason": "silent"}]
    info, warnings = completeness([segment], 100.0, transcript_gaps=gaps)
    assert "silent_source" not in info
    assert any(w.startswith("transcript_coverage") for w in warnings)


def test_silent_source_hides_the_screen_only_provenance_warning():
    plan = DocumentPlan(title="t", generated_by="ai:x+vision", sections=[
        DocumentSection(title="حذف فصل", level=1, blocks=[
            DocumentBlock(kind="step", text="اضغط «Delete».", source="screen",
                          source_images=[1]),
            DocumentBlock(kind="figure", image_id=1, image_filename="1.jpg",
                          caption="نافذة الحذف", timestamp=1.0)])])
    gaps = [{"start": 0.0, "end": 60.0, "reason": "silent"}]
    report = evaluate(plan, [_kf(1, 1.0)], segments=[], duration_seconds=60.0,
                      transcript_gaps=gaps)
    assert not any("مصدره الشاشة وحدها" in w for w in report.warnings)
    assert any(w.startswith("silent_source") for w in report.warnings)


def test_silent_track_skips_whisper_and_says_why(tmp_path):
    """مسار صوتيّ صامت: لا يُنادى المحرّك، والتفريغ فارغ بسبب «silent_audio»."""
    import shutil
    import subprocess

    import pytest

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg غير متاح")
    source = tmp_path / "شاشة بلا صوت.m4a"
    made = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "anullsrc=r=48000:cl=mono", "-t", "3", "-c:a", "aac", str(source)],
        capture_output=True)
    if made.returncode != 0 or not source.exists():
        pytest.skip("تعذّر توليد ملف صامت للاختبار")

    from config.settings import AppConfig
    from core.pipeline import VideoToDocPipeline

    class NeverCalled:
        info = type("I", (), {"name": "faster-whisper"})()
        allow_download = False

        def transcribe(self, *_a, **_k):
            raise AssertionError("Whisper لا يُشغَّل على صمت")

    class Models:
        def ensure_available(self, *_a, **_k):
            raise AssertionError("لا حاجة إلى النموذج")

    pipeline = VideoToDocPipeline(tmp_path / "out", AppConfig(),
                                  transcriber=NeverCalled(), model_manager=Models())
    docx = pipeline.run(source, allow_audio_only=True)
    transcript = json.loads((docx.parent / "transcription.json").read_text(encoding="utf-8"))
    assert transcript["engine"]["reason"] == "silent_audio"
    assert transcript["segments"] == []
    assert transcript["engine"]["gaps"][0]["reason"] == "silent"
