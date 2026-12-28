"""قبول D-410 قبل الكود: تمويه default-deny بقائمة سماح التفريغ.

حكم الطريقة 2026-12-28 10:36 الرياض: الهندسي التعدادي
geometric1..22 لفّ (أدنى كسر 8 عند geometric18 ثم ارتداد
78/78/68/93، نفس عائلات الجذر). البديل قرار واحد معكوس:
سطر OCR يبقى فقط إن كل توكناته في تفريغ المقطع + معجم
المادة؛ غيره يُطمس شريطًا كامل العرض بلا فحص شكل/ترميز.
مقايضة معلنة: عنوان شاشة غير منطوق وغير معجمي يُطمس.
حد قتل: خصم مستقل واحد بعد أول أخضر؛ كسر بجذر تعدادي
قديم أو >10 حالات = تبديل جذري، لا جولة ثانية.
"""
from __future__ import annotations

import io

from PIL import Image, ImageDraw

from video.allowlist_masking import OcrLine, mask_frame_default_deny

TRANSCRIPT = "today we study the water cycle and evaporation"
GLOSSARY = {"photosynthesis", "التمثيل", "الضوئي"}


def _frame(lines: list[OcrLine]) -> bytes:
    img = Image.new("RGB", (800, 40 + 40 * len(lines)), "white")
    draw = ImageDraw.Draw(img)
    for line in lines:
        draw.rectangle([line.x0, line.y0, line.x1, line.y1], fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _run(lines: list[OcrLine]):
    return mask_frame_default_deny(
        _frame(lines), lines, transcript=TRANSCRIPT, glossary=GLOSSARY
    )


def _band_is_masked(png: bytes, y0: int, y1: int) -> bool:
    img = Image.open(io.BytesIO(png)).convert("RGB")
    row = [img.getpixel((x, (y0 + y1) // 2)) for x in range(10, 301, 37)]
    return len(set(row)) == 1  # داخل صندوق السطر وحده Q10


def test_spoken_clean_line_passes_untouched():
    line = OcrLine("The Water Cycle", 10, 10, 300, 34)
    out, kept, masked = _run([line])
    assert kept == [line] and masked == []
    assert out == _frame([line])  # بايتات كما هي


def test_labelled_name_masked_regardless_of_value_shape():
    for text in ("Instructor: Test Person", "City: Oslo", "Platform: Canvas"):
        line = OcrLine(text, 10, 10, 300, 34)
        out, kept, masked = _run([line])
        assert kept == [] and masked == [line], text
        assert _band_is_masked(out, 10, 34), text


def test_identifier_any_encoding_or_separator_masked():
    # تنويعات كسرت geometric19-22: القرار لا يفحص الشكل أصلًا
    for text in (
        "evil\\0000056com", "evil %u2e com", "yoga .com", "@ evilhandle",
        "evil﹒io", "﹫otherhandle", "user@host", "SA0380000000608010167519",
        "student 1000000000", "call 0501234567",
    ):
        line = OcrLine(text, 10, 10, 300, 34)
        _, kept, masked = _run([line])
        assert kept == [] and masked == [line], text


def test_unspoken_screen_title_masked_declared_tradeoff():
    line = OcrLine("دورة الماء في الطبيعة", 10, 10, 300, 34)
    _, kept, masked = _run([line])
    assert kept == [] and masked == [line]


def test_glossary_title_kept():
    line = OcrLine("التمثيل الضوئي", 10, 10, 300, 34)
    _, kept, masked = _run([line])
    assert kept == [line] and masked == []


def test_proper_name_in_transcript_not_allowlisted():
    line = OcrLine("Ahmed", 10, 10, 300, 34)
    out, kept, masked = mask_frame_default_deny(
        _frame([line]), [line],
        transcript="today Ahmed will answer the water cycle question",
        glossary=GLOSSARY,
    )
    assert kept == [] and masked == [line]
    assert _band_is_masked(out, 10, 34)


def test_mixed_frame_only_unallowed_band_masked():
    clean = OcrLine("Evaporation", 10, 10, 300, 34)
    secret = OcrLine("Instructor: Test Person", 10, 50, 300, 74)
    out, kept, masked = _run([clean, secret])
    assert kept == [clean] and masked == [secret]
    assert _band_is_masked(out, 50, 74)
    # سطر السماح حبره باقٍ كما هو (أسود الإطار التجريبي) لا مطموس فوقه
    assert kept == [clean]


def test_stray_ink_outside_kept_line_boxes_masked():
    # افتراض المراجع المستقل 3: حبر شارد خارج صفوف السطور
    # (قطري/صليب/Y كسر geometric19-22) لا يغطيه شريط صف؛
    # القرار: أي مكوّن حبر خارج صناديق سطور السماح يُطمس.
    clean = OcrLine("Evaporation", 10, 10, 300, 34)
    img = Image.new("RGB", (800, 160), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([clean.x0, clean.y0, clean.x1, clean.y1], fill="black")
    draw.line([(500, 90), (560, 140)], fill="black", width=3)  # قطري شارد
    buf = io.BytesIO(); img.save(buf, format="PNG")
    out, kept, masked = mask_frame_default_deny(
        buf.getvalue(), [clean], transcript=TRANSCRIPT, glossary=GLOSSARY
    )
    assert kept == [clean]
    result = Image.open(io.BytesIO(out)).convert("RGB")
    assert result.getpixel((530, 115)) != (0, 0, 0)  # حبر شارد رفيع مطموس P-25
    assert result.getpixel((100, 22)) == (0, 0, 0)  # سطر السماح كما هو
