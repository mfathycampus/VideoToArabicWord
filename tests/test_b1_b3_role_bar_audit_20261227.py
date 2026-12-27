"""B1/B3 على v1.30.32: شريط «المقدمة» أسفل يسار + audit.

العينة فيها المشكلة كما رآها المراجع المستقل: حافة أفاتار برتقالية
وحرف «ت» و«المقدمة» ظاهرة رغم صندوق التمويه، وocr_text فيه
«المقدمة سات»، وaudit فيه engine/model داخليان. شريط الاسم على
لوحة فاتحة وقرصه صغير (32) — لا لوحة داكنة كما افترض اختبار
PR #137 الاصطناعي.
"""
from __future__ import annotations

import json

from PIL import Image, ImageDraw, ImageFont


def _font(size: int):
    for candidate in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf"):
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return None


def _word(text, left, top=658, width=70, height=20):
    return {"text": text, "left": float(left), "top": float(top),
            "width": float(width), "height": float(height),
            "line": (1, 1, 1), "conf": 85}


def _bar_words():
    # ترتيب OCR بصري (يسار→يمين): حرف الأفاتار، الاسم، وسم الدور.
    return [_word("ت", 40, width=14), _word("سات", 86, width=60),
            _word("المقدمة", 166, width=84)]


def test_b1_role_bar_hides_label_letter_and_name():
    from video.redact import find_name_boxes

    boxes, names = find_name_boxes(_bar_words())
    hidden = {b.get("text") for b in boxes}
    assert {"ت", "سات", "المقدمة"} <= hidden, boxes
    assert any("سات" in n for n in names), names


def test_b1_role_bar_union_box_covers_orange_disc_edge(tmp_path):
    from video.redact import redact_keyframe

    image = Image.new("RGB", (1280, 720), (205, 214, 224))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 620, 560, 720], fill=(250, 250, 250))  # لوحة فاتحة
    draw.ellipse([30, 654, 62, 686], fill=(240, 120, 20))     # قرص 32
    draw.text((46, 670), "T", fill=(255, 255, 255),
              font=_font(15), anchor="mm")
    for left, width in ((86, 60), (166, 84)):                  # حبر الاسم/الوسم
        draw.rectangle([left, 662, left + width, 676], fill=(30, 30, 30))
    path = tmp_path / "keyframe.jpg"
    image.save(path, quality=82)

    ocr_text, _names = redact_keyframe(
        path, _bar_words(), "SCREEN PRIVACY STEP ONE\nسات المقدمة",
        strict=True)
    with Image.open(path) as out:
        pixels = out.convert("RGB")
        # لا بكسل برتقالي باقٍ من حافة القرص في منطقة الشريط.
        orange = sum(
            1 for x in range(0, 280) for y in range(630, 715)
            if (lambda p: p[0] > 180 and 70 < p[1] < 180 and p[2] < 90)(
                pixels.getpixel((x, y))))
    assert orange == 0
    assert "سات" not in ocr_text and "المقدمة" not in ocr_text, ocr_text
    assert "SCREEN" in ocr_text


def test_b1_scrub_text_both_orders():
    from video.redact import scrub_text

    for text in ("المقدمة سات", "سات المقدمة", "ت سات المقدمة"):
        cleaned = scrub_text(text, [])
        assert "سات" not in cleaned and "المقدمة" not in cleaned, (
            text, cleaned)


def test_b3_audit_line_hides_engine_and_model(tmp_path):
    from utils import audit

    record = audit.AuditRecord(
        source_name="sample.mp4", job_dir=str(tmp_path),
        engine="faster-whisper", model="large-v3-turbo",
        status="completed")
    line = record.as_line()
    dumped = json.dumps(line, ensure_ascii=False)
    assert "faster-whisper" not in dumped, dumped
    assert "large-v3" not in dumped, dumped
    # الحضور يبقى معلومًا بوصف عام، لا حذفًا يخفي أن تفريغًا محليًا جرى.
    assert line["engine"] and line["model"]
