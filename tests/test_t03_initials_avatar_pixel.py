"""T-03 حيًّا على v1.30.27 (إعادة بناء Perform، 2026-12-26 00:03):

الشريط العلوي والوجوه غُطّيت، لكن أفاتار أحرف أولى دائريًا فاتحًا أسفل
يسار شبكة المشاركين بقي مكشوفًا في DOCX/HTML/SCORM/PDF (15 لقطة لكلٍّ).
الهندسة/الألوان مقاسة برمجيًا من اللقطة الحقيقية دون عرضها أو كتابة
أحرفها: لقطة 1366×641، قرص قطره 162 عند (78,312)-(239,473)، حشوته
(243,213,215) على بلاطة سوداء، وكتلتا حروف داكنتان (108,52,58)
بصندوق 87×46 متمركز في القرص.

سبب النجاة: ``_avatar_initials_boxes`` في PR #132 كان مشروطًا بكلمة OCR
بشكل ``[A-Z]{2,3}`` بهندسة حلقة مضبوطة؛ بلا كلمة، أو بأحرف صغيرة/
مختلطة/مقسومة/مشوّهة برقم، أو بصندوق OCR مزاح/أقصر، لا صندوق أصلًا —
فطبقة «البكسل» لم تكن بكسليّة. الإصلاح كاشف قرص بكسلي مستقل عن OCR
في المسار المشترك ``redact_keyframe``، والحاسبة وشرح نظيف واختصار
شريحة وأيقونة صغيرة يجب ألا يُمسّوا.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw, ImageFont

from config.schemas import REDACTION_ALGORITHM_VERSION
from video.redact import avatar_initials_boxes, redact_keyframe

DISC = (243, 213, 215)
GLYPH = (108, 52, 58)


def w(text, left, top, width, height, line=1):
    return {"text": text, "conf": 90.0, "line": (1, 1, line),
            "left": float(left), "top": float(top),
            "width": float(width), "height": float(height)}


def font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                       # Pillow قديم بلا حجم
        return ImageFont.load_default()


def perform_grid(path, disc=DISC, glyph=GLYPH, tile=(0, 0, 0),
                 box=(78, 312, 239, 473), letters="ZQ"):
    """شبكة مشاركين بهندسة/ألوان اللقطة الحقيقية، أحرف وهمية."""
    image = Image.new("RGB", (1366, 641), tile)
    draw = ImageDraw.Draw(image)
    # بلاطات جارة مغطاة/داكنة كما بعد طمس الوجوه.
    draw.rectangle([420, 60, 860, 300], fill=(38, 38, 42))
    draw.rectangle([900, 330, 1340, 600], fill=(30, 30, 34))
    draw.ellipse(box, fill=disc)
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    size = int((box[3] - box[1]) * 0.34)
    draw.text((cx, cy), letters, fill=glyph, font=font(size),
              anchor="mm")
    image.save(path)
    return path


def disc_pixels_left(path, box=(78, 312, 239, 473), disc=DISC):
    with Image.open(path) as image:
        px = image.load()
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        r = (box[2] - box[0]) / 2 - 4
        left = total = 0
        for y in range(box[1], box[3] + 1, 2):
            for x in range(box[0], box[2] + 1, 2):
                if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                    total += 1
                    p = px[x, y]
                    if sum((p[i] - disc[i]) ** 2 for i in range(3)) ** .5 < 40:
                        left += 1
        return left / total


def test_algorithm_version_bumped_above_5():
    """ختم 5.0.0 باطل: إعادة البناء تعيد فحص اللقطات القديمة."""
    assert int(REDACTION_ALGORITHM_VERSION.split(".")[0]) >= 6


def test_grid_disc_covered_without_any_ocr_words(tmp_path):
    path = perform_grid(tmp_path / "grid.png")
    assert avatar_initials_boxes(path, [])
    redact_keyframe(path, [], "", strict=True)
    assert disc_pixels_left(path) < 0.02
    with Image.open(path) as out:
        assert out.getpixel((640, 180)) == (38, 38, 42)   # الجار باقٍ
        assert out.getpixel((30, 600)) == (0, 0, 0)       # البلاطة باقية


def test_grid_disc_covered_when_ocr_misreads_initials(tmp_path):
    """صغيرة/مختلطة/مقسومة/مشوّهة/مزاحة — كلها كانت تسربًا في 5.0.0."""
    cases = [
        [w("zq", 117, 370, 87, 46)],
        [w("Zq", 117, 370, 87, 46)],
        [w("Z", 117, 370, 37, 46), w("Q", 163, 370, 40, 46)],
        [w("z", 117, 370, 37, 46), w("q", 163, 370, 40, 46)],
        [w("Z0", 117, 370, 87, 46)],
        [w("ZQ", 100, 340, 87, 46)],
        [w("ZQ", 117, 383, 87, 20)],
    ]
    for i, words in enumerate(cases):
        path = perform_grid(tmp_path / f"grid{i}.png")
        redact_keyframe(path, words, "", strict=True)
        assert disc_pixels_left(path) < 0.02, f"case {i} leaked"


def test_grid_disc_covered_after_jpeg_compression(tmp_path):
    """اللقطة الحقيقية JPEG: تفتت التكميم اللوني لا يُسقط القرص."""
    path = perform_grid(tmp_path / "grid.jpg")
    redact_keyframe(path, [], "", strict=True)
    assert disc_pixels_left(path) < 0.02


def test_grid_disc_covered_without_opencv(tmp_path, monkeypatch):
    """غياب cv2 لا يُسقط الحارس: بديل BFS يعطي الصندوق نفسه."""
    monkeypatch.setitem(sys.modules, "cv2", None)
    path = perform_grid(tmp_path / "grid.png")
    boxes = avatar_initials_boxes(path, [])
    assert boxes
    redact_keyframe(path, [], "", strict=True)
    assert disc_pixels_left(path) < 0.02


def test_dark_and_blue_discs_on_light_tiles_covered(tmp_path):
    for i, (disc, glyph) in enumerate([
            ((70, 60, 150), (255, 255, 255)),
            ((20, 110, 190), (255, 255, 255)),
            ((240, 240, 240), (30, 30, 30))]):
        box = (500, 200, 661, 361)
        path = perform_grid(tmp_path / f"dark{i}.png", disc=disc,
                            glyph=glyph, tile=(24, 24, 28), box=box)
        redact_keyframe(path, [], "", strict=True)
        assert disc_pixels_left(path, box=box, disc=disc) < 0.02


def test_smaller_grid_disc_covered(tmp_path):
    box = (200, 400, 283, 483)              # قطر 84
    path = perform_grid(tmp_path / "small.png", box=box)
    redact_keyframe(path, [], "", strict=True)
    assert disc_pixels_left(path, box=box) < 0.02


def test_calculator_circular_buttons_untouched(tmp_path):
    """أزرار حاسبة دائرية بأرقام + سياق حاسبة OCR — لا تُمسّ."""
    path = tmp_path / "calc.png"
    image = Image.new("RGB", (1280, 800), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    labels = ["7", "8", "9", "4", "5", "6", "1", "2", "3", "0", ".", "="]
    for i, label in enumerate(labels):
        x, y = 200 + (i % 3) * 220, 180 + (i // 3) * 150
        draw.ellipse([x, y, x + 110, y + 110], fill=(225, 225, 225))
        draw.text((x + 55, y + 55), label, fill=(20, 20, 20),
                  font=font(44), anchor="mm")
    image.save(path)
    before = path.read_bytes()
    words = [w("Standard", 90, 60, 130, 30), w("MC", 200, 120, 34, 18),
             w("MR", 420, 120, 34, 18), w("MS", 640, 120, 34, 18),
             w("CE", 860, 120, 34, 18)]
    # OCR الحقيقي يقرأ أرقام الأزرار نفسها داخل أقراصها.
    for i, label in enumerate(labels):
        x, y = 200 + (i % 3) * 220, 180 + (i // 3) * 150
        words.append(w(label, x + 40, y + 35, 30, 40))
    redact_keyframe(path, words, "Standard MC MR MS CE", strict=True)
    assert path.read_bytes() == before


def test_grid_disc_covered_beside_calculator_context(tmp_path):
    """مراجعة PR #133: سياق حاسبة بجانب شبكة لا يعطّل طبقة القرص.

    أرقام وعلامة عملية (أو كلمات ذاكرة حاسبة) في الشاشة نفسها مع
    فوات OCR للأحرف كانت تعيد [] فيبقى الأفاتار مكشوفًا.
    """
    cases = [
        [w("MS", 900, 80, 34, 18), w("CE", 980, 80, 34, 18),
         w("789", 900, 140, 80, 24), w("456", 900, 200, 80, 24),
         w("=", 900, 260, 20, 24)],
        [w("123456789012", 900, 80, 220, 30), w("+", 900, 140, 20, 24)],
    ]
    for i, words in enumerate(cases):
        path = perform_grid(tmp_path / f"grid-calc{i}.png")
        assert avatar_initials_boxes(path, words), f"case {i} leaked"
        redact_keyframe(path, words, "", strict=True)
        assert disc_pixels_left(path) < 0.02, f"case {i} leaked"


def test_calculator_keypad_array_without_ocr_untouched(tmp_path):
    """مصفوفة مفاتيح بأرقام مقروءة داخل أقراصها — ليست شبكة مشاركين.

    مراجعة PR #133 الثانية: الهندسة وحدها (أقراص صغيرة منتظمة)
    لا تستبعد؛ شبكة مشاركين صغيرة الأقراص تشبهها. الاستبعاد بدليل
    رقم OCR داخل أغلب الأقراص، وبلا دليل تُطمس fail-closed.
    """
    path = tmp_path / "keypad.png"
    image = Image.new("RGB", (1280, 800), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    words = []
    for i in range(12):
        x, y = 300 + (i % 3) * 180, 120 + (i // 3) * 160
        draw.ellipse([x, y, x + 100, y + 100], fill=(205, 212, 225))
        draw.text((x + 50, y + 50), str(i % 10), fill=(20, 20, 20),
                  font=font(40), anchor="mm")
        words.append(w(str(i % 10), x + 38, y + 32, 24, 36))
    image.save(path)
    before = path.read_bytes()
    redact_keyframe(path, words, "", strict=True)
    assert path.read_bytes() == before


def test_small_avatar_grid_beside_calculator_context_covered(tmp_path):
    """مراجعة PR #133 الثانية: ستة أقراص أفاتار صغيرة منتظمة في
    شبكة + كلمات حاسبة بجانبها + فوات OCR للأحرف — كانت تُستبعد
    كمصفوفة مفاتيح فيتسرب الكل؛ الآن تُغطى الستة."""
    path = tmp_path / "grid6.png"
    image = Image.new("RGB", (1600, 900), (24, 24, 28))
    draw = ImageDraw.Draw(image)
    colors = [(243, 213, 215), (190, 220, 245), (200, 240, 210),
              (245, 230, 190), (220, 205, 245), (245, 205, 205)]
    for i, color in enumerate(colors):
        x, y = 80 + (i % 3) * 360, 80 + (i // 3) * 360
        draw.rectangle([x - 40, y - 40, x + 240, y + 240],
                       fill=(38, 38, 42))
        draw.ellipse([x, y, x + 100, y + 100], fill=color)
        draw.text((x + 50, y + 50), "ZQ", fill=(40, 40, 40),
                  font=font(34), anchor="mm")
    image.save(path)
    words = [w("MS", 1300, 80, 34, 18), w("CE", 1380, 80, 34, 18),
             w("123456789012", 1250, 140, 220, 30),
             w("+", 1250, 200, 20, 24)]
    assert len(avatar_initials_boxes(path, words)) >= 6


def test_mixed_keypad_and_avatar_grid_only_keyed_excluded(tmp_path):
    """مراجعة PR #133 الثالثة: شاشة مختلطة — مفاتيح حاسبة حقيقية
    بأرقام مقروءة بجانب شبكة 6 مشاركين صغيرة الأقراص وفوات OCR
    لأحرفهم. الاستبعاد لكل قرص بدليل رقمه؛ الأفاتارات تُغطى كلها
    ولا تُحذف مع الأزرار بعتبة جماعية."""
    path = tmp_path / "mixed.png"
    image = Image.new("RGB", (1920, 1000), (24, 24, 28))
    draw = ImageDraw.Draw(image)
    colors = [(243, 213, 215), (190, 220, 245), (200, 240, 210),
              (245, 230, 190), (220, 205, 245), (245, 205, 205)]
    for i, color in enumerate(colors):
        x, y = 60 + (i % 3) * 340, 60 + (i // 3) * 340
        draw.rectangle([x - 40, y - 40, x + 240, y + 240],
                       fill=(38, 38, 42))
        draw.ellipse([x, y, x + 100, y + 100], fill=color)
        draw.text((x + 50, y + 50), "ZQ", fill=(40, 40, 40),
                  font=font(34), anchor="mm")
    draw.rectangle([1150, 40, 1880, 960], fill=(245, 245, 245))
    words = [w("MS", 1200, 70, 34, 18), w("CE", 1300, 70, 34, 18)]
    for i in range(12):
        x, y = 1250 + (i % 3) * 180, 150 + (i // 3) * 190
        draw.ellipse([x, y, x + 100, y + 100], fill=(205, 212, 225))
        draw.text((x + 50, y + 50), str(i % 10), fill=(20, 20, 20),
                  font=font(40), anchor="mm")
        words.append(w(str(i % 10), x + 38, y + 32, 24, 36))
    image.save(path)
    boxes = avatar_initials_boxes(path, words)
    covered = sum(
        1 for i in range(6)
        if any(b["left"] <= 110 + (i % 3) * 340
               <= b["left"] + b["width"]
               and b["top"] <= 110 + (i // 3) * 340
               <= b["top"] + b["height"] for b in boxes))
    assert covered == 6, f"avatar coverage {covered}/6"
    keyed_covered = sum(
        1 for i in range(12)
        if any(b["left"] <= 1300 + (i % 3) * 180
               <= b["left"] + b["width"]
               and b["top"] <= 200 + (i // 3) * 190
               <= b["top"] + b["height"] for b in boxes))
    assert keyed_covered == 0, f"keypad masked {keyed_covered}/12"


def test_clean_explanation_charts_and_acronym_untouched(tmp_path):
    path = tmp_path / "clean.png"
    image = Image.new("RGB", (1280, 800), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    # اختصار شريحة كبير بلا قرص.
    draw.text((120, 90), "AI", fill=(20, 20, 20), font=font(64))
    draw.text((120, 190), "Dashboard Reports", fill=(20, 20, 20),
              font=font(32))
    # مخطط دائري متعدد الألوان.
    draw.pieslice([420, 120, 700, 400], 0, 140, fill=(70, 130, 200))
    draw.pieslice([420, 120, 700, 400], 140, 250, fill=(240, 160, 60))
    draw.pieslice([420, 120, 700, 400], 250, 360, fill=(90, 180, 110))
    # دونات بنسبة في مركزها.
    draw.ellipse([820, 120, 1120, 420], fill=(70, 130, 200))
    draw.ellipse([880, 180, 1060, 360], fill=(255, 255, 255))
    draw.text((970, 270), "45%", fill=(20, 20, 20), font=font(44),
              anchor="mm")
    # أعمدة.
    for i, h in enumerate((180, 260, 140, 300)):
        draw.rectangle([160 + i * 130, 720 - h, 240 + i * 130, 720],
                       fill=(90, 150, 210))
    image.save(path)
    before = path.read_bytes()
    words = [w("AI", 120, 90, 80, 64), w("Dashboard", 120, 190, 170, 32),
             w("Reports", 310, 190, 120, 32)]
    redact_keyframe(path, words, "AI Dashboard Reports", strict=True)
    assert path.read_bytes() == before


def test_small_shortcut_icon_untouched(tmp_path):
    """أيقونة اختصار صغيرة بحرف — تحت حد قرص الشبكة، لا تُمسّ."""
    path = tmp_path / "icon.png"
    image = Image.new("RGB", (1280, 800), (240, 244, 248))
    draw = ImageDraw.Draw(image)
    draw.ellipse([120, 120, 163, 163], fill=(30, 110, 200))
    draw.text((141, 141), "Z", fill=(255, 255, 255), font=font(26),
              anchor="mm")
    draw.text((105, 175), "Shortcut", fill=(20, 20, 20), font=font(20))
    image.save(path)
    before = path.read_bytes()
    redact_keyframe(path, [], "", strict=True)
    assert path.read_bytes() == before
