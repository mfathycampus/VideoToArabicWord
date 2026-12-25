"""T-15 حيًّا 2026-12-25 17:17 على v1.30.22: حاسبة مكبّرة كاملة
الشاشة، 5 خطوات صحيحة و0/5 صورة — كل لقطة حُجبت «شبكة اجتماع/
وجوه متعددة». أزرار ذاكرة الحاسبة MC/MR/MS وCE أحرف كبيرة منفردة،
فعدّتها عتبة أحرف الكنية (≥2 منذ إصلاح T-03) بطاقات مشاركين.

العينات اصطناعية بهندسة OCR واقعية: حاسبة ويندوز مكبّرة مقابل شبكة
اجتماع حقيقية الشكل (أحرف كنية كبيرة في بطاقات + أسماء مقصوصة +
واجهة اجتماع). لا اسم ولا وجه حقيقي هنا.
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from screenguide.privacy import ShotRedactor
from video.faces import meeting_grid_evidence


def w(text, left, top, width=None, height=18):
    return {"text": text, "conf": 95.0, "line": (1, 1, int(top) // 40),
            "left": float(left), "top": float(top),
            "width": float(width or max(18, 11 * len(text))),
            "height": float(height)}


def calculator_words():
    """حاسبة قياسية مكبّرة 1920×1080 كما يقرأها OCR: صف ذاكرة + أرقام."""
    words = [w("Standard", 90, 90, width=130, height=30),
             w("History", 1450, 90, width=110, height=26),
             w("0", 1750, 210, width=60, height=92)]
    for i, label in enumerate(("MC", "MR", "M+", "M-", "MS")):
        words.append(w(label, 180 + i * 330, 390, width=34, height=18))
    rows = (("%", "CE", "C"), ("7", "8", "9"), ("4", "5", "6"),
            ("1", "2", "3"), ("0", ".", "="))
    for r, row in enumerate(rows):
        for c, label in enumerate(row):
            words.append(w(label, 260 + c * 560, 500 + r * 110,
                           width=40, height=30))
    return words


def meeting_words():
    """شبكة اجتماع: أحرف كنية كبيرة وسط بطاقات وأسماء مقصوصة أسفلها."""
    words = []
    for i, initials in enumerate(("MH", "ZA", "KA", "SR")):
        x = 260 + (i % 2) * 900
        y = 220 + (i // 2) * 420
        words.append(w(initials, x, y, width=110, height=76))
        words.append(w(("Hanaa...", "Shoub...", "Khal...", "Sara...")[i],
                       x - 40, y + 150, width=120, height=20))
    words += [w("Mute", 760, 1010, height=20),
              w("Leave", 980, 1010, height=20),
              w("Participants", 1180, 1010, width=150, height=20)]
    return words


def png_bytes(size=(1920, 1080)):
    image = Image.new("RGB", size, (245, 245, 245))
    draw = ImageDraw.Draw(image)
    for x in range(120, size[0] - 120, 330):
        draw.rounded_rectangle([x, 360, x + 280, 450], radius=12,
                               fill=(225, 225, 225))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def redactor(words, faces=()):
    text = " ".join(word["text"] for word in words)
    return ShotRedactor(
        ocr=lambda _path: (text, list(words)),
        face_detector=lambda _path: list(faces),
        qr_detector=lambda _path: [])


# ------------------------------------------------------------ الدليل النصّي
def test_calculator_memory_buttons_are_not_participant_initials():
    evidence = meeting_grid_evidence(calculator_words())
    assert evidence["grid"] is False, evidence
    assert evidence["initials"] == 0, evidence


def test_calculator_without_memory_operators_still_not_grid():
    """OCR فاته M+/M- وStandard: MC/MR/MS/CE مع شبكة أرقام = حاسبة."""
    words = [word for word in calculator_words()
             if word["text"] not in ("M+", "M-", "Standard", "History")]
    evidence = meeting_grid_evidence(words)
    assert evidence["grid"] is False, evidence


def test_meeting_grid_initials_and_truncated_names_still_grid():
    evidence = meeting_grid_evidence(meeting_words())
    assert evidence["grid"] is True, evidence
    assert evidence["initials"] >= 2, evidence


def test_large_tile_initials_alone_still_grid():
    words = [w("MH", 300, 250, width=110, height=76),
             w("ZA", 1200, 250, width=110, height=76),
             w("Report", 850, 980, width=90, height=20)]
    assert meeting_grid_evidence(words)["grid"] is True


# ------------------------------------------------------------ سجّلني كاملًا
def test_calculator_shot_is_kept_not_withheld():
    out, outcome = redactor(calculator_words()).redact_bytes(png_bytes())
    assert outcome.ok, outcome
    assert out and len(out) > 1000


def test_meeting_grid_shot_still_withheld():
    out, outcome = redactor(meeting_words()).redact_bytes(png_bytes())
    assert out is None
    assert outcome.reason == "meeting_grid"


def test_one_face_with_tile_initials_still_withheld():
    """وجه + أحرف كنية = بطاقة مشارك: طمس الوجه يترك الأحرف تعرّف."""
    words = [w("MH", 300, 250, width=110, height=76),
             w("Report", 850, 980, width=90, height=20)]
    face = {"left": 900, "top": 200, "width": 180, "height": 180}
    out, outcome = redactor(words, faces=[face]).redact_bytes(png_bytes())
    assert out is None
    assert outcome.reason == "meeting_grid"


def test_two_small_faces_blurred_not_whole_shot_withheld():
    """وجوه صغيرة داخل محتوى شرح تُطمس فرادى كما في مسار الفيديو؛
    وجهان كبيران كبطاقات مشاركين وحدهما يحجبان اللقطة كلها."""
    small = {"left": 300, "top": 300, "width": 50, "height": 50}
    out, outcome = redactor(
        calculator_words(),
        faces=[small, dict(small, left=900)]).redact_bytes(png_bytes())
    assert outcome.ok, outcome
    assert out and outcome.faces == 2

    large = {"left": 300, "top": 300, "width": 220, "height": 220}
    out, outcome = redactor(
        calculator_words(),
        faces=[large, dict(large, left=1100)]).redact_bytes(png_bytes())
    assert out is None
    assert outcome.reason == "meeting_grid"
