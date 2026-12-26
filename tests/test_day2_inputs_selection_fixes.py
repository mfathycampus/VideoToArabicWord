"""إصلاحات إعادة فحص اليوم 2 — مدخلات واختيار لقطات وقصّ (قسم أ/ج).

كل اختبار يقابل عيبًا موثّقًا في تقارير day2-retest:
مقطوع قصير يمرّ كاملًا، توقيتات VFR تنحرف، تجاهل صامت لامتداد غير
مدعوم ورسائل بلا حلّ، شاشة داكنة غنية تُسقط، قائمة منسدلة عابرة
تُختار، وقصّ يبتلع العنوان ويترك شريط المهام.
"""
from __future__ import annotations

import shutil
import subprocess

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")


def _write_video(path, frames, fps=10):
    height, width = frames[0].shape[:2]
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    for frame in frames:
        writer.write(frame)
    writer.release()
    return path


def _screen(color, width=640, height=360):
    return np.full((height, width, 3), color, dtype=np.uint8)


# ----------------------------------------------------------------------
# 1) ملف مقطوع قصير
# ----------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg غير موجود")
def test_short_truncated_file_is_rejected_in_arabic(tmp_path):
    """ترويسة 12ث ومفكوك ~3ث كان يمرّ لأن الحارس اشترط >60ث."""
    from core.exceptions import MediaValidationError
    from video.scene_detector import SceneDetector

    source = tmp_path / "full.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi",
         "-i", "testsrc=duration=12:size=320x240:rate=30",
         "-c:v", "libx264", "-movflags", "+faststart", str(source)],
        check=True)
    data = source.read_bytes()
    truncated = tmp_path / "truncated.mp4"
    truncated.write_bytes(data[: int(len(data) * 0.35)])

    with pytest.raises(MediaValidationError) as excinfo:
        SceneDetector().detect(truncated, fps_hint=30.0, duration_hint=12.0)
    message = str(excinfo.value)
    assert "مقطوع" in message and "ثانية" in message
    assert "أعد تصدير" in message


def test_complete_short_file_is_not_rejected(tmp_path):
    from video.scene_detector import SceneDetector

    path = _write_video(tmp_path / "ok.mp4",
                        [_screen(200)] * 50 + [_screen(40)] * 50, fps=10)
    scenes = SceneDetector().detect(path, fps_hint=10.0, duration_hint=10.0)
    assert scenes and scenes[-1].end == pytest.approx(10.0, abs=0.5)


# ----------------------------------------------------------------------
# 2) VFR: التوقيت الحقيقي لا رقم الإطار ÷ المتوسط
# ----------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg غير موجود")
def test_vfr_scene_boundary_uses_real_timestamps(tmp_path):
    """مقطع 5fps ثم 30fps: القطع عند 3ث حقيقية لا عند 0.9ث."""
    from video.scene_detector import SceneDetector

    vfr = tmp_path / "vfr.mp4"
    base = ["ffmpeg", "-v", "error", "-f", "lavfi",
            "-i", "color=red:duration=3:size=320x240:rate=5",
            "-f", "lavfi",
            "-i", "color=blue:duration=3:size=320x240:rate=30",
            "-filter_complex", "[0][1]concat=n=2:v=1:a=0"]
    tail = ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(vfr)]
    # ‎-fps_mode في ffmpeg الحديث و-vsync في الأقدم.
    result = subprocess.run(base + ["-fps_mode", "vfr"] + tail)
    if result.returncode != 0:
        subprocess.run(base + ["-vsync", "vfr"] + tail, check=True)

    scenes = SceneDetector().detect(vfr, fps_hint=16.6, duration_hint=6.0)
    assert len(scenes) >= 2
    assert scenes[1].start == pytest.approx(3.0, abs=0.6)


# ----------------------------------------------------------------------
# 3) امتداد غير مدعوم ورسائل عربية واسم طويل
# ----------------------------------------------------------------------

def test_batch_reports_ignored_files_with_arabic_solution(tmp_path):
    from core.batch import ignored_files, iter_media, unsupported_message

    (tmp_path / "درس.mp4").write_bytes(b"x")
    (tmp_path / "تسجيل.xyz").write_bytes(b"x")
    (tmp_path / ".مخفي.xyz").write_bytes(b"x")

    assert [p.name for p in iter_media(tmp_path)] == ["درس.mp4"]
    assert [p.name for p in ignored_files(tmp_path)] == ["تسجيل.xyz"]
    message = unsupported_message(tmp_path / "تسجيل.xyz")
    assert "غير مدعوم" in message and ".mp4" in message


def test_watcher_reports_unsupported_once(tmp_path):
    from core.watcher import process_once

    inbox, out = tmp_path / "in", tmp_path / "out"
    inbox.mkdir()
    (inbox / "تسجيل.xyz").write_bytes(b"x" * 10)
    events: list[str] = []

    assert process_once(inbox, out, on_event=events.append) == []
    assert len(events) == 1 and "غير مدعوم" in events[0]
    # الدورة التالية لا تكرر الإبلاغ نفسه.
    assert process_once(inbox, out, on_event=events.append) == []
    assert len(events) == 1


def _validator(tmp_path, ffmpeg, monkeypatch):
    from collections import namedtuple

    import core.pipeline_media as pipeline_media
    from core.pipeline_media import MediaStagesMixin

    # بيئة الاختبار قد تكون ممتلئة فعلًا؛ فحص المساحة ليس موضوعنا هنا.
    usage = namedtuple("usage", "total used free")(0, 0, 100 * 1024 ** 3)
    monkeypatch.setattr(pipeline_media.shutil, "disk_usage",
                        lambda _path: usage)
    obj = MediaStagesMixin.__new__(MediaStagesMixin)
    obj.ffmpeg = ffmpeg
    obj.output_base_dir = tmp_path
    return obj


def test_validate_input_generic_failure_is_arabic_not_swallowed(tmp_path, monkeypatch):
    from core.exceptions import MediaValidationError

    class Boom:
        def validate_readable(self, path, expect_video=True):
            raise RuntimeError("Command timed out after 120 seconds")

    source = tmp_path / "درس.mp4"
    source.write_bytes(b"x" * 10)
    with pytest.raises(MediaValidationError) as excinfo:
        _validator(tmp_path, Boom(), monkeypatch)._validate_input(source)
    assert "مهلة" in str(excinfo.value)
    assert "MP4" in str(excinfo.value)


def test_validate_input_unknown_extension_rejected_before_decode(
        tmp_path, monkeypatch):
    # D-271: كان المحتوى هو الحكم فمرّ ‎.xyz‎ حتى فك الترميز وأسقط
    # البرنامج حيًا عند البدء (T-51)؛ الآن يُرفض قبل أي فك ترميز
    # برسالة عربية تسمّي الصيغ المدعومة، ولا يُستدعى ffmpeg أصلًا.
    from core.exceptions import MediaValidationError

    class MustNotDecode:
        def validate_readable(self, path, expect_video=True):
            raise AssertionError("لا فك ترميز لامتداد مرفوض")

    source = tmp_path / "تسجيل.xyz"
    source.write_bytes(b"x" * 10)
    with pytest.raises(MediaValidationError) as excinfo:
        _validator(tmp_path, MustNotDecode(), monkeypatch)._validate_input(source)
    message = str(excinfo.value)
    assert ".xyz" in message and "غير مدعوم" in message
    assert ".mp4" in message and ".mkv" in message


def test_safe_output_stem_caps_bytes_and_avoids_collisions():
    from core.pipeline_media import safe_output_stem

    assert safe_output_stem("درس قصير") == "درس قصير"
    long_a = "شرح " * 60 + "أ"
    long_b = "شرح " * 60 + "ب"
    capped_a, capped_b = safe_output_stem(long_a), safe_output_stem(long_b)
    assert len(capped_a.encode("utf-8")) <= 180
    assert capped_a != capped_b


# ----------------------------------------------------------------------
# 4) شاشة داكنة غنية
# ----------------------------------------------------------------------

def _dark_rich():
    frame = np.full((720, 1280, 3), 28, dtype=np.uint8)
    rng = np.random.default_rng(3)
    for row in range(60, 680, 46):            # أسطر نصّ باهتة التباين
        for _ in range(14):
            x = int(rng.integers(60, 1100))
            frame[row:row + 9, x:x + int(rng.integers(30, 90))] = 95
    return frame


def test_dark_rich_frame_density_is_measured_fairly():
    from video.frame_quality import measure

    quality = measure(_dark_rich())
    assert quality.brightness < 80
    assert quality.content_density >= 0.008


def test_weak_outlier_filter_keeps_dark_rich_drops_loading():
    from video.keyframe_selector import KeyframeSelector

    candidates = [
        {"score": 6.0, "brightness": 230, "content_density": 0.03,
         "dominant_color_ratio": 0.5},
        {"score": 3.8, "brightness": 230, "content_density": 0.022,
         "dominant_color_ratio": 0.6},
        {"score": 4.0, "brightness": 230, "content_density": 0.022,
         "dominant_color_ratio": 0.55},
        # داكن غني درجته دون العتبة النسبية: يبقى.
        {"score": 2.1, "brightness": 31, "content_density": 0.01,
         "dominant_color_ratio": 0.49},
        # تحميل فاتح ضعيف: يُسقط كما قبل.
        {"score": 1.5, "brightness": 250, "content_density": 0.004,
         "dominant_color_ratio": 0.93},
    ]
    kept = KeyframeSelector._drop_weak_outliers(candidates, 0.75)
    assert [c["score"] for c in kept] == [6.0, 3.8, 4.0, 2.1]


# ----------------------------------------------------------------------
# 5) قائمة منسدلة عابرة
# ----------------------------------------------------------------------

def _candidate(start, end, thumb_value, overlay=False):
    from video.scene_detector import Scene

    thumb = np.full((36, 64), thumb_value, dtype=np.uint8)
    if overlay:
        thumb[20:28, 36:56] = 120
    return {"scene": Scene(1, start, end, 0.0, (start + end) / 2),
            "thumb": thumb, "score": 4.0, "timestamp": (start + end) / 2}


def test_transient_dropdown_is_dropped_but_held_menu_kept():
    from video.keyframe_selector import KeyframeSelector

    base = _candidate(0, 3, 230)
    dropdown = _candidate(3, 3.9, 230, overlay=True)
    back = _candidate(3.9, 7, 230)
    kept, dropped = KeyframeSelector._drop_transient_overlays(
        [base, dropdown, back])
    assert dropped == 1 and len(kept) == 2

    held = _candidate(3, 6, 230, overlay=True)   # قائمة بقيت: خطوة
    kept, dropped = KeyframeSelector._drop_transient_overlays(
        [base, held, back])
    assert dropped == 0 and len(kept) == 3


# ----------------------------------------------------------------------
# 6) قصّ المتصفح وشريط المهام
# ----------------------------------------------------------------------

def test_crop_removes_chrome_and_taskbar_keeps_title():
    """زينة 92 + عنوان باهت + محتوى متغير + شريط مهام 48 (عيّنة ج)."""
    from video.screen_crop import detect

    frames = []
    for index in range(4):
        frame = np.full((720, 1280, 3), 246, dtype=np.uint8)   # الصفحة
        frame[:40] = 214                                        # تبويبات
        frame[40:92] = 255                                      # شريط عنوان
        frame[52:82, 150:1150] = 238                            # حبّة الرابط
        frame[128:150, 900:1240] = 255                          # عنوان باهت
        stripes = ((np.arange(490)[:, None] // 24 + index) % 2) * 34 + 206
        frame[170:660] = stripes[:, :, None]                    # محتوى يتحرك
        for row in range(6):                                    # محتوى متغير
            top = 190 + row * 72
            frame[top:top + 48, 60:1220] = 222 + index * 9
            frame[top + 14:top + 34, 90:90 + 90 * (row + 1) + index * 170] = 60
        frame[660:672] = 200 + index * 10                       # محتوى للأسفل
        frame[672:] = 30                                        # شريط مهام
        frames.append(frame)

    box = detect(frames)
    assert 88 <= box.top <= 100, box
    assert 44 <= box.bottom <= 52, box
    cropped = box.apply(frames[0])
    assert cropped.shape[0] == 720 - box.top - box.bottom
