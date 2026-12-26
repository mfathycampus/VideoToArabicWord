"""سدّ ثغرتي تعميم T-03 (مراجعة مستقلة 2026-12-25 23:13) + إصلاح T-16
(تشخيص 23:43)، بعينات فيها المشكلة فعلًا:

1. شارة حساب يسارًا (RTL) على شريط داكن بلا قطعة انتحال كانت تعتمد
   OCR الأحرف وحده فتتسرب إن فوّتها.
2. صورة لا تُفتح كانت تتخطى طبقات البكسل صامتة حتى مع strict.
3. إلغاء «سجّلني» كان يعرض حوارًا فارغًا 108px (استثناء بلا رسالة).
4. تعليق خطوة مقتبس «Clear» حُكم عليه قمامة شريط تنقّل، والتوقيت
   الحقيقي at_seconds كان يُسقط فخرج كل بديل 00:00:00.
5. تذييل دليل «سجّلني» كان «تقرير تفريغ تسجيل صوتي» لترتيب شروط.

عينات اصطناعية بالكامل — لا اسم ولا وجه حقيقي.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from video.redact import redact_keyframe


def _rtl_bar(path):
    """شريط أزرق داكن، شارة حساب يسارًا بأحرف بيضاء، بلا أي قطعة عنابية."""
    image = Image.new("RGB", (1366, 641), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 1366, 36], fill=(2, 110, 211))
    draw.ellipse([8, 2, 44, 38], fill=(160, 30, 90),
                 outline=(255, 255, 255), width=2)
    draw.text((17, 13), "ZQ", fill=(255, 255, 255))
    draw.text((80, 220), "Dashboard content stays", fill=(20, 20, 20))
    image.save(path)
    return path


def test_left_account_badge_without_banner_covered(tmp_path):
    path = _rtl_bar(tmp_path / "rtl.png")
    # OCR فوّت الأحرف الصغيرة البيضاء تمامًا — كما حدث حيًّا.
    redact_keyframe(path, [], "", strict=True)
    with Image.open(path) as out:
        assert out.getpixel((26, 20)) != (160, 30, 90)     # الشارة غُطّيت
        left_zone = [out.getpixel((x, y)) for x in range(6, 70)
                     for y in range(6, 34)]
        assert (255, 255, 255) not in left_zone            # لا أحرف باقية
        assert out.getpixel((400, 18)) == (2, 110, 211)    # وسط الشريط باقٍ
        assert out.getpixel((100, 230)) != (160, 30, 90)   # المحتوى باقٍ


def test_unreadable_image_strict_raises_not_silent(tmp_path):
    path = tmp_path / "broken.png"
    path.write_bytes(b"not an image at all")
    with pytest.raises(OSError):
        redact_keyframe(path, [], "", strict=True)
    # غير الصارم لا يرمي لكنه لا يدّعي تمويهًا: النص يمرّ منقّى فقط.
    text, names = redact_keyframe(path, [], "Dashboard")
    assert names == []


def test_missing_image_strict_raises(tmp_path):
    with pytest.raises(OSError):
        redact_keyframe(tmp_path / "nope.png", [], "", strict=True)


# --------------------------------------------------------------------- T-16
def test_quoted_step_caption_is_not_nav_garbage():
    from document.titles import is_garbage_title

    assert not is_garbage_title("الخطوة 1: اضغط «Clear»")
    assert not is_garbage_title("الخطوة 2: اختر «Seven» ثم «Equals»")
    # شريط تنقّل OCR الحقيقي (سهم مفرد خارج اقتباس) ما زال قمامة.
    assert is_garbage_title(
        "Curriculum & Instruction Lessons v Curriculum Reports »")


def test_cancel_error_message_never_empty():
    from screenguide.recorder import RecordingCancelled
    from utils.error_reporting import format_error_for_user

    assert format_error_for_user(RecordingCancelled()).strip()
    assert format_error_for_user(RuntimeError()).strip()
    assert format_error_for_user(RuntimeError("سبب حقيقي")) == "سبب حقيقي"


def test_record_cancel_returns_cancelled_result_not_failure(tmp_path):
    """_record يحوّل RecordingCancelled لنتيجة إلغاء لا استثناء فشل."""
    pytest.importorskip("PyQt6.QtWidgets")
    from types import SimpleNamespace

    from screenguide.recorder import RecordingCancelled
    from ui.screenguide_dialog import ScreenGuideDialog

    class _Source:
        def close(self):
            pass

    dialog = ScreenGuideDialog.__new__(ScreenGuideDialog)
    dialog.config = SimpleNamespace(
        screen_guide=SimpleNamespace(
            max_steps=50, export_formats=None, infographic=False),
        document=SimpleNamespace(anonymize_names=True))
    dialog._cancel = SimpleNamespace(is_cancelled=lambda: True)
    dialog._source = None
    guide = SimpleNamespace(
        folder=tmp_path, language="ar",
        new_journey_folder=lambda rid: tmp_path / "journeys" / rid)

    import screenguide
    import screenguide.recorder as recorder_mod

    orig_open = screenguide.open_screen_recorder
    orig_cls = recorder_mod.ScreenGuideRecorder
    screenguide.open_screen_recorder = lambda **kw: _Source()

    class _Cancelling:
        def __init__(self, **kw):
            pass

        def record(self, *a, **kw):
            raise RecordingCancelled

    recorder_mod.ScreenGuideRecorder = _Cancelling
    try:
        result = dialog._record(lambda *a: None, guide, "إجراء")
    finally:
        screenguide.open_screen_recorder = orig_open
        recorder_mod.ScreenGuideRecorder = orig_cls
    assert result["cancelled"] is True
    assert result["recording"] is None
    # لا مجلد رحلة مؤقت باقٍ.
    journeys = tmp_path / "journeys"
    assert not journeys.exists() or not list(journeys.glob("_new-*"))


def _guide_with_timed_steps(tmp_path):
    from screenguide.guide import Guide
    from screenguide.model import CLICK, RecordedStep, Recording

    guide = Guide.open(tmp_path, "دليل الحاسبة", "ar")
    recording = Recording(title="مسح الحاسبة", language="ar")
    folder = guide.new_journey_folder(recording.id)
    (folder / "shots").mkdir(parents=True)
    for index, (label, at) in enumerate(
            [("Clear", 3.5), ("Seven", 9.25), ("Equals", 21.0)], start=1):
        shot = f"shots/{index:03d}.png"
        Image.new("RGB", (800, 600), "white").save(folder / shot)
        recording.steps.append(RecordedStep(
            index=index, action=CLICK, label=label, role="button",
            shot=shot, box=(100.0, 100.0, 80.0, 30.0),
            app="Calculator", window="Calculator",
            at_seconds=at, redacted=True))
    recording.save(folder)
    guide.add(recording)
    return guide


def test_step_timestamps_and_quoted_captions_reach_plan(tmp_path):
    from document.titles import is_garbage_title
    from screenguide.guide import build_plan

    guide = _guide_with_timed_steps(tmp_path)
    plan, total = build_plan(guide, guide.folder / "keyframes")
    assert total == 3
    section = plan.sections[0]
    steps = [b for b in section.blocks if b.kind == "step"]
    figures = [b for b in section.blocks if b.kind == "figure"]
    assert [b.timestamp for b in steps] == [3.5, 9.25, 21.0]
    assert [b.timestamp for b in figures] == [3.5, 9.25, 21.0]
    assert section.start_timestamp == 3.5
    # التعليقات نصوص خطوات مقتبسة لا قمامة تُستبدل بلقطة عند صفر.
    assert all("«" in b.caption for b in figures)
    assert not any(is_garbage_title(b.caption) for b in figures)
    assert plan.generated_by == "recording"


def test_footer_recorded_guide_is_not_audio_report(tmp_path):
    from config.schemas import DocumentPlan, VideoMetadata
    from document.word_generator import DocumentGenerator

    gen = DocumentGenerator()
    recorded = DocumentPlan(
        title="دليل الحاسبة",
        subtitle="دليل إجرائي مصوّر — مسجَّل من تنفيذ فعلي",
        generated_by="recording")
    meta = VideoMetadata(
        filename="screen", path=tmp_path / "screen", duration_seconds=1.0,
        width=0, height=0, fps=0.0, codec="screen",
        has_audio=False, has_video=False)
    assert gen._footer_text(recorded, meta) == "دليل إجرائي مصوّر"

    audio = DocumentPlan(title="اجتماع", subtitle="مستند مُولَّد من تسجيل صوتي",
                         generated_by="ai:test")
    meta_audio = VideoMetadata(
        filename="اجتماع.m4a", path=tmp_path / "اجتماع.m4a",
        duration_seconds=60.0, width=0, height=0, fps=0.0, codec="aac",
        has_audio=True, has_video=False)
    assert gen._footer_text(audio, meta_audio) == "تقرير تفريغ تسجيل صوتي"
