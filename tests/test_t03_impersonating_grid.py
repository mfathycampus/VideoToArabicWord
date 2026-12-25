"""T-03 حيًّا على v1.30.22 (فحص بصري 17 صورة، 2026-12-25 19:23):

- image3: شبكة مشاركين، وجهان واضحان + أحرف «HA» مرّت كلها.
  آلية الفلتة: YuNet بمرور دقة كاملة فوّت الوجهين، ودليل الشبكة
  اشترط بطاقتين/اسمين فبطاقة HA واحدة + واجهة اجتماع لم تكفِ،
  وعتبة وجهي الشبكة 6٪ أعلى من وجه بطاقة ~90px على 1920.
- image11/12: اسم كامل في شريط «Impersonating» الأحمر العلوي،
  وimage13 الاسم جزئيًا مقروء رغم صندوق. آلية الفلتة: لا قاعدة
  تعرف الشريط، والاسم خارج قوائم الأسماء الأولى، وأبيض على أحمر
  قد لا يقرأه OCR أصلًا.

العينات اصطناعية بالكامل — لا اسم ولا وجه حقيقي. الحاسبة وشرح
نظيف بلا شريط أحمر/شبكة يجب ألا يُحجبا ولا يُغطّى محتواهما.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from video.faces import is_meeting_grid_faces, meeting_grid_evidence
from video.redact import (
    find_name_boxes,
    impersonation_banner_boxes,
    redact_keyframe,
    red_top_banner_box,
)


def w(text, left, top, width=None, height=18, line=1):
    return {"text": text, "conf": 95.0, "line": (1, 1, line),
            "left": float(left), "top": float(top),
            "width": float(width or max(18, 11 * len(text))),
            "height": float(height)}


# ------------------------------------------------------------ شبكة image3
def test_single_large_tile_initials_with_meeting_ui_is_grid():
    """HA كبيرة + Mute/Leave = شبكة ولو فوّت الكاشف الوجهين."""
    words = [w("HA", 300, 250, 110, 76, 1),
             w("Mute", 760, 1010, 60, 20, 2),
             w("Leave", 980, 1010, 60, 20, 2),
             w("Report", 850, 900, 90, 20, 3)]
    evidence = meeting_grid_evidence(words)
    assert evidence["grid"] is True, evidence
    assert evidence["large_tile_initials"] == 1, evidence


def test_small_initials_without_meeting_context_not_grid():
    """حرفا اختصار صغيران في شرح نظيف لا يحجبان اللقطة."""
    words = [w("AI", 300, 250, 30, 20, 1),
             w("Report", 850, 900, 90, 20, 2),
             w("Dashboard", 200, 400, 130, 22, 3)]
    assert meeting_grid_evidence(words)["grid"] is False


def test_large_initials_alone_without_context_not_grid():
    """أحرف كبيرة وحدها (عنوان شريحة) بلا واجهة اجتماع لا تُحجب."""
    words = [w("HA", 300, 250, 110, 76, 1),
             w("Report", 850, 900, 90, 20, 2)]
    assert meeting_grid_evidence(words)["grid"] is False


def test_two_tile_faces_90px_on_1920_are_grid():
    faces = [{"left": 100, "top": 100, "width": 90, "height": 90},
             {"left": 900, "top": 100, "width": 90, "height": 90}]
    assert is_meeting_grid_faces(faces, 1920) is True


def test_two_small_content_faces_still_not_grid():
    faces = [{"left": 100, "top": 100, "width": 50, "height": 50},
             {"left": 900, "top": 100, "width": 50, "height": 50}]
    assert is_meeting_grid_faces(faces, 1920) is False


# ------------------------------------------------------- شريط Impersonating
def banner_words():
    return [w("Impersonating", 60, 8, 150, 20, 1),
            w("Zorvane", 230, 8, 90, 20, 1),
            w("Qwertyui", 340, 8, 100, 20, 1),
            w("Dashboard", 60, 200, 120, 24, 2),
            w("Reports", 60, 260, 100, 24, 3)]


def test_impersonating_unknown_name_full_width_strip():
    boxes, names = impersonation_banner_boxes(banner_words())
    assert len(boxes) == 1, boxes
    box = boxes[0]
    assert box["left"] == 0
    assert box["width"] >= 10000          # بعرض اللقطة كله عند الطمس
    assert box["top"] == 0
    assert box["height"] >= 60            # أطول من سطر النص نفسه
    assert "Zorvane" in names and "Qwertyui" in names


def test_impersonating_reaches_find_name_boxes_and_scrubs_text():
    boxes, names = find_name_boxes(banner_words())
    assert any(b["width"] >= 10000 for b in boxes), boxes
    assert "Zorvane" in names


def test_impersonating_deep_in_page_is_not_banner():
    """كلمة في متن درس أسفل الصفحة ليست شريطًا علويًا."""
    words = [w("Dashboard", 60, 40, 120, 24, 1),
             w("Reports", 60, 300, 100, 24, 2),
             w("Impersonating", 60, 900, 150, 20, 3),
             w("Zorvane", 230, 900, 90, 20, 3)]
    boxes, _names = impersonation_banner_boxes(words)
    assert boxes == []


def make_image(path, banner=True, size=(1280, 800)):
    image = Image.new("RGB", size, (250, 250, 250))
    draw = ImageDraw.Draw(image)
    if banner:
        draw.rectangle([0, 0, size[0], 36], fill=(211, 32, 39))
        draw.text((60, 10), "Impersonating Zorvane Qwertyui",
                  fill=(255, 255, 255))
    draw.rectangle([60, 200, 500, 260], fill=(230, 230, 230))
    draw.text((80, 220), "Dashboard content stays", fill=(20, 20, 20))
    image.save(path)
    return path


def test_red_banner_covered_by_pixel_layer_without_ocr(tmp_path):
    """OCR لم يقرأ شيئًا من الشريط: طبقة البكسل تغطيه كله."""
    path = make_image(tmp_path / "banner.png")
    box = red_top_banner_box(path)
    assert box is not None
    assert box["left"] == 0 and box["width"] == 1280
    assert box["top"] <= 2 and box["height"] >= 36

    _text, _names = redact_keyframe(path, [], "", strict=True)
    with Image.open(path) as image:
        # لا بكسل أحمر مشبع باقيًا في الشريط، والمحتوى أسفله باقٍ.
        strip = [image.getpixel((x, 18)) for x in range(0, 1280, 40)]
        assert all(not (r >= 150 and r - g >= 80) for r, g, b in strip)
        assert image.getpixel((100, 230)) != (211, 32, 39)


def test_clean_tutorial_no_red_banner_untouched(tmp_path):
    path = make_image(tmp_path / "clean.png", banner=False)
    assert red_top_banner_box(path) is None
    before = path.read_bytes()
    words = [w("Dashboard", 60, 200, 120, 24, 1),
             w("Reports", 60, 260, 100, 24, 2)]
    redact_keyframe(path, words, "Dashboard Reports", strict=True)
    with Image.open(path) as image:
        assert image.getpixel((100, 230))[0] > 200   # المحتوى كما هو
    assert before  # الصورة موجودة ولم تُحجب


def test_banner_name_pixels_covered_even_if_ocr_partial(tmp_path):
    """image13: OCR قرأ الوسم وجزءًا من الاسم فقط — الشريط كله يُغطّى."""
    path = make_image(tmp_path / "partial.png")
    words = [w("Impersonating", 60, 8, 150, 20, 1),
             w("Zorv", 230, 8, 50, 20, 1)]
    redact_keyframe(path, words, "Impersonating Zorv", strict=True)
    with Image.open(path) as image:
        row = [image.getpixel((x, 18)) for x in range(0, 1280, 20)]
        assert all(not (r >= 150 and r - g >= 80) for r, g, b in row)
