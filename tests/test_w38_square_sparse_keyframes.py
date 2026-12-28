"""W38 (2026-12-28): فيديو مربع 1080×1080 بشرائح نصية بسيطة خرج بلا لقطات.

العينة الحية maeen-work-w38-v13035.mp4 (شرائح Blue Boat 246 /
Small Garden 357 / Red Lamp 468) عولجت كاملة على v1.30.35 وv1.30.37
وخرج Word بملاحظة «لا لقطات شاشة» وkeyframes.json فارغًا (51 بايت)،
بينما نظيرتها 1280×720 (W44) أخرجت لقطة. اختبار القبول هذا يعيد
بناء العينة نفسها محليًا: لقطة مربعة نظيفة واحدة على الأقل،
ولا لقطة لفيديو فارغ/تحميل فعلًا.
"""
import cv2
import numpy as np
import pytest
from PIL import Image

from video.keyframe_selector import KeyframeSelector
from video.scene_detector import SceneDetector

SLIDES = ["Blue Boat 246", "Small Garden 357", "Red Lamp 468"]


def _write_video(path, frames, fps=10):
    height, width = frames[0].shape[:2]
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    assert writer.isOpened()
    for frame in frames:
        writer.write(frame)
    writer.release()
    return path


def _slide(text, size=1080):
    frame = np.full((size, size, 3), 255, np.uint8)
    (text_w, text_h), _ = cv2.getTextSize(
        text, cv2.FONT_HERSHEY_SIMPLEX, 2.0, 4)
    cv2.putText(frame, text, ((size - text_w) // 2, (size + text_h) // 2),
                cv2.FONT_HERSHEY_SIMPLEX, 2.0, (0, 0, 0), 4, cv2.LINE_AA)
    return frame


def _extract(tmp_path, video):
    scenes = SceneDetector().detect(video)
    out = tmp_path / "keyframes"
    return KeyframeSelector().extract(video, scenes, out), out


def test_square_sparse_slides_yield_square_keyframe(tmp_path):
    frames = [frame for text in SLIDES for frame in [_slide(text)] * 50]
    video = _write_video(tmp_path / "w38-square.mp4", frames)
    keyframes, out = _extract(tmp_path, video)
    assert keyframes, "فيديو مربع بشرائح نصية بسيطة خرج بلا أي لقطة (W38)"
    for kf in keyframes:
        with Image.open(out / kf.filename) as image:
            assert image.width == image.height, \
                f"لقطة مشوهة النسبة: {image.size}"


def test_uniform_blank_video_yields_no_keyframe(tmp_path):
    frames = [np.full((1080, 1080, 3), 235, np.uint8)] * 50
    video = _write_video(tmp_path / "blank.mp4", frames)
    keyframes, _ = _extract(tmp_path, video)
    assert not keyframes


def test_loading_box_only_video_yields_no_keyframe(tmp_path):
    frame = np.full((1080, 1080, 3), 255, np.uint8)
    cv2.rectangle(frame, (500, 500), (580, 580), (180, 180, 180), 3)
    video = _write_video(tmp_path / "loading.mp4", [frame] * 50)
    keyframes, _ = _extract(tmp_path, video)
    assert not keyframes
