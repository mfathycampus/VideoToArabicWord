"""T-03 حيًّا على v1.30.26 (إعادة بناء Perform، 2026-12-25 22:54):

- اسم كامل أبيض على قطعة عنابية داكنة (r≈96) وسط شريط أزرق، واسم
  جزئي في لقطة أخرى: طبقة البكسل اشترطت أحمر فاتحًا r>=150 بعرض
  62٪ من الصف فلم ترَ القطعة (23٪ من العرض) أبدًا، وOCR فوّت الوسم.
- أحرف أولى في قرص أفاتار شبكة مشاركين: الوجوه والأسماء طُمست في
  مرور سابق فانهار دليل الشبكة السياقي، وطمس الأحرف كان مشروطًا
  بوجه مكتشف في المرور نفسه.
- أحرف أولى شارة حساب في طرف الشريط الأزرق: لا قاعدة تعرف موضعها.

العينات اصطناعية بالكامل بهندسة/ألوان اللقطة الحقيقية — لا اسم ولا
وجه حقيقي. الحاسبة وشرح نظيف واختصار شريحة يجب ألا يُمسّوا.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from config.schemas import REDACTION_ALGORITHM_VERSION
from video.redact import (
    avatar_initials_boxes,
    impersonation_banner_boxes,
    redact_keyframe,
    red_top_banner_box,
)


def w(text, left, top, width=None, height=18, line=1):
    return {"text": text, "conf": 95.0, "line": (1, 1, line),
            "left": float(left), "top": float(top),
            "width": float(width or max(18, 11 * len(text))),
            "height": float(height)}


def perform_like(path, segment=(96, 36, 70), segment_text=True):
    """شريط أزرق + قطعة عنابية وسطه باسم أبيض + شارة حساب يمينًا."""
    image = Image.new("RGB", (1366, 641), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 1366, 36], fill=(2, 110, 211))
    draw.rectangle([527, 0, 840, 28], fill=segment)
    if segment_text:
        # لون النص الحقيقي بعد الضغط: أبيض بنفسجي خافت لا نقي.
        draw.text((545, 8), "Impersonating Zorvane Qwertyui",
                  fill=(202, 177, 209))
    draw.ellipse([1295, 2, 1331, 38], fill=(30, 90, 160),
                 outline=(255, 255, 255), width=2)
    draw.text((1304, 13), "ZQ", fill=(255, 255, 255))
    draw.rectangle([60, 200, 500, 260], fill=(230, 230, 230))
    draw.text((80, 220), "Dashboard content stays", fill=(20, 20, 20))
    image.save(path)
    return path


def test_algorithm_version_bumped_for_reredact():
    """ختم 4.0.0 باطل: إعادة البناء تعيد فحص اللقطات القديمة."""
    assert int(REDACTION_ALGORITHM_VERSION.split(".")[0]) >= 6


def test_maroon_segment_in_blue_bar_covered_without_ocr(tmp_path):
    path = perform_like(tmp_path / "perform.png")
    box = red_top_banner_box(path)
    assert box is not None
    assert box["left"] <= 527 and box["left"] + box["width"] >= 840
    assert box["top"] == 0 and box["height"] >= 28

    redact_keyframe(path, [], "", strict=True)
    with Image.open(path) as image:
        # القطعة وشارة الحساب غُطّيتا، والشريط الأزرق والمحتوى باقيان.
        assert image.getpixel((600, 4)) != (96, 36, 70)
        assert image.getpixel((683, 14)) != (96, 36, 70)
        assert image.getpixel((1313, 20)) != (30, 90, 160)
        assert image.getpixel((300, 18)) == (2, 110, 211)
        assert image.getpixel((100, 230)) != (96, 36, 70)


def test_partial_name_and_hyphenated_tag_still_covered(tmp_path):
    """OCR قرأ الوسم ملتصقًا بشرطة وجزءًا من الاسم فقط."""
    path = perform_like(tmp_path / "partial.png")
    words = [w("Impersonating-", 545, 8, 120, 14, 1),
             w("Zorv", 680, 8, 40, 14, 1),
             w("Dashboard", 60, 200, 120, 24, 2)]
    boxes, _names = impersonation_banner_boxes(words)
    assert boxes, "وسم بشرطة ملتصقة يجب أن يُرصد"
    redact_keyframe(path, words, "Impersonating- Zorv", strict=True)
    with Image.open(path) as image:
        assert image.getpixel((600, 4)) != (96, 36, 70)
        assert image.getpixel((800, 14)) != (96, 36, 70)


def test_maroon_decoration_without_text_not_banner(tmp_path):
    path = perform_like(tmp_path / "decor.png", segment_text=False)
    assert red_top_banner_box(path) is None


def test_orange_title_segment_not_banner(tmp_path):
    path = perform_like(tmp_path / "orange.png", segment=(205, 105, 25))
    assert red_top_banner_box(path) is None


def test_grid_disc_initials_alone_covered(tmp_path):
    """قرص أفاتار وحده بعد طمس الوجوه/الأسماء سابقًا — بلا سياق شبكة."""
    path = tmp_path / "grid.png"
    image = Image.new("RGB", (1366, 641), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse([80, 300, 230, 450], fill=(242, 205, 214))
    draw.text((118, 355), "ZQ", fill=(120, 40, 60))
    draw.rectangle([500, 300, 900, 450], fill=(40, 40, 40))
    image.save(path)
    words = [w("ZQ", 118, 355, 34, 40, 1)]
    assert avatar_initials_boxes(path, words)
    redact_keyframe(path, words, "ZQ", strict=True)
    with Image.open(path) as out:
        assert out.getpixel((155, 375)) != (242, 205, 214)
        assert out.getpixel((700, 375)) == (40, 40, 40)   # الجار باقٍ


def test_top_bar_initials_covered_both_ends(tmp_path):
    path = tmp_path / "topbar.png"
    image = Image.new("RGB", (1366, 641), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 1366, 36], fill=(2, 110, 211))
    draw.ellipse([1295, 2, 1331, 38], fill=(30, 90, 160),
                 outline=(255, 255, 255), width=2)
    draw.text((1304, 13), "ZQ", fill=(255, 255, 255))
    draw.text((20, 12), "EN", fill=(255, 255, 255))
    image.save(path)
    words = [w("ZQ", 1304, 12, 20, 14, 1), w("EN", 20, 12, 20, 14, 1)]
    redact_keyframe(path, words, "EN ZQ", strict=True)
    with Image.open(path) as out:
        assert out.getpixel((1313, 20)) != (30, 90, 160)
        # الطرفان يُغطّيان دائمًا (شارة RTL يسارًا بلا قطعة انتحال —
        # ثغرة مراجعة 2026-12-25): مؤشر لغة في منطقة الحساب يُغطّى
        # معها fail-closed، ووسط الشريط والمحتوى أسفله باقيان.
        assert out.getpixel((30, 18)) == (2, 110, 211)
        assert out.getpixel((300, 18)) == (2, 110, 211)


def test_slide_acronym_on_white_untouched(tmp_path):
    path = tmp_path / "slide.png"
    image = Image.new("RGB", (1280, 800), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.text((300, 250), "AI", fill=(20, 20, 20))
    draw.text((300, 400), "Dashboard Reports", fill=(20, 20, 20))
    image.save(path)
    before = path.read_bytes()
    words = [w("AI", 300, 250, 60, 48, 1),
             w("Dashboard", 300, 400, 140, 28, 2),
             w("Reports", 460, 400, 110, 28, 2)]
    assert avatar_initials_boxes(path, words) == []
    redact_keyframe(path, words, "AI Dashboard Reports", strict=True)
    assert path.read_bytes() == before


def test_calculator_clean_untouched(tmp_path):
    path = tmp_path / "calc.png"
    image = Image.new("RGB", (1280, 800), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    for x in range(120, 1160, 260):
        draw.rounded_rectangle([x, 360, x + 220, 450], radius=12,
                               fill=(225, 225, 225))
    image.save(path)
    before = path.read_bytes()
    words = [w("Standard", 90, 90, 130, 30, 1),
             w("MC", 180, 390, 34, 18, 2), w("MR", 420, 390, 34, 18, 2),
             w("M+", 660, 390, 34, 18, 2), w("M-", 900, 390, 34, 18, 2),
             w("MS", 1100, 390, 34, 18, 2),
             w("CE", 300, 500, 40, 30, 3), w("7", 600, 500, 40, 30, 3),
             w("8", 900, 500, 40, 30, 3), w("=", 600, 620, 40, 30, 4)]
    redact_keyframe(path, words, "Standard MC MR CE", strict=True)
    assert path.read_bytes() == before


def test_clean_tutorial_white_header_untouched(tmp_path):
    path = tmp_path / "clean.png"
    image = Image.new("RGB", (1280, 800), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    draw.rectangle([60, 200, 500, 260], fill=(230, 230, 230))
    draw.text((80, 220), "Dashboard content stays", fill=(20, 20, 20))
    image.save(path)
    before = path.read_bytes()
    words = [w("Dashboard", 80, 220, 120, 24, 1),
             w("Reports", 80, 300, 100, 24, 2)]
    redact_keyframe(path, words, "Dashboard Reports", strict=True)
    assert path.read_bytes() == before
