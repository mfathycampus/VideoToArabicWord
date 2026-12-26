"""D-244 — لوحة اسم سفلية داكنة بنص فاتح تُغطّى بكسليًا بلا OCR.

حيًّا على الجهاز الثالث v1.30.29 (2026-12-26): شريط سفلي أسود
«المقدم أحمد التجريبي» خرج في DOCX غير مموه. قاعدة الاسم العربي
تلتقطه لو قرأه OCR؛ الفشل في قراءة أبيض على أسود، فالحارس بكسلي
كشريط الانتحال العلوي، وختم الخوارزمية يرتفع فيُعاد فحص القائم.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from config.schemas import REDACTION_ALGORITHM_VERSION
from video.redact import _lower_third_nameplate_boxes, redact_keyframe


def _slide():
    return Image.new("RGB", (1280, 720), (240, 244, 248))


def _plate(image, box, fill=(10, 10, 10), glyphs=True):
    draw = ImageDraw.Draw(image)
    draw.rectangle(box, fill=fill)
    if glyphs:
        x0, y0, x1, y1 = box
        for i in range(6):
            gx = x0 + 40 + i * 60
            if gx + 40 < x1:
                draw.rectangle([gx, y0 + 30, gx + 40, y0 + 55],
                               fill=(255, 255, 255))
    return image


def test_actual_geometry_black_lower_third_is_covered():
    # هندسة اللقطة الحية نفسها: x 40..520، y 600..680 في 1280×720.
    boxes = _lower_third_nameplate_boxes(_plate(_slide(), [40, 600, 520, 680]))
    assert len(boxes) == 1
    box = boxes[0]
    assert box["left"] <= 40 and box["top"] <= 600
    assert box["left"] + box["width"] >= 520
    assert box["top"] + box["height"] >= 680


def test_rtl_blue_nameplate_is_covered():
    boxes = _lower_third_nameplate_boxes(
        _plate(_slide(), [760, 600, 1240, 680], fill=(15, 40, 90)))
    assert len(boxes) == 1


def test_content_is_not_swallowed():
    assert _lower_third_nameplate_boxes(_slide()) == []
    # مستطيل داكن زخرفي بلا حروف فاتحة
    assert _lower_third_nameplate_boxes(
        _plate(_slide(), [40, 600, 520, 680], glyphs=False)) == []
    # تذييل كامل العرض
    assert _lower_third_nameplate_boxes(
        _plate(_slide(), [0, 640, 1279, 719])) == []
    # لوحة في النصف العلوي (عنوان/محتوى)
    assert _lower_third_nameplate_boxes(
        _plate(_slide(), [40, 100, 520, 180])) == []
    # زر صغير
    assert _lower_third_nameplate_boxes(
        _plate(_slide(), [40, 600, 150, 650])) == []


def test_redact_keyframe_covers_plate_without_ocr_words(tmp_path):
    path = tmp_path / "frame.jpg"
    _plate(_slide(), [40, 600, 520, 680]).save(path)
    redact_keyframe(path, [], "", strict=True)
    with Image.open(path) as image:
        crop = image.convert("RGB").crop((40, 600, 521, 681))
        pixels = list(crop.getdata())
    dark = sum(1 for r, g, b in pixels if (r + g + b) / 3 <= 80)
    assert dark / len(pixels) < 0.02


def test_algorithm_version_bumped_so_old_frames_recheck():
    assert int(REDACTION_ALGORITHM_VERSION.split(".")[0]) >= 10
