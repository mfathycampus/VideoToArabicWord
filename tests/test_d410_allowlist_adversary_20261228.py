"""خصم مستقل واحد لبديل D-410 default-deny allowlist (2026-12-28).

غير المنفذ. يهاجم القرار نفسه لا تعداد أشكال:
- توكن حساس يمر لأنه حرفيًا في التفريغ، وعلم منطوق بلا علامة
  إملائية (عربي بلا حالة حروف، أول جملة، بعد لقب «Dr.»، تفريغ
  ASR بحروف صغيرة) رغم وعد الحكم «الأعلام المنطوقة مستبعدة».
- تطبيع يدمج متمايزًا: همزات/تشكيل/تطويل/حالة/أرقام/صور عرضية،
  ومطابقة جزئية أو فواصل داخلية تصنع سماحًا من كلمات مسموحة.
- سطر مختلط مسموح+حساس، وحبر خارج صناديق OCR/بين الأسطر/شارد
  بأي لون أو خلفية، وفشل مغلق (إطار تالف، لا تفريغ، لا توكنات)
  وإعادة قرار على البايتات النهائية.
- نظيف منطوق حرفيًا يمر ببايتاته كما هي (ابتلاع نظيف = كسر).

ليس كسرًا (مقايضة/حد معلن في الحكم والكود): عنوان غير منطوق
وغير معجمي يُطمس، كلمة-اسم داخل المعجم المعلن مسموحة بإعلان
صاحبها، وسطر مكوّن حرفيًا من كلمات منطوقة بمسافات عادية لا
يتميز عن عنوان درس منطوق (قبول «The Water Cycle»)؛ المُهاجم
هنا صورته كمعرّف بفاصل/رقم/دمج.
حد القتل: كسر بجذر تعدادي قديم أو >10 حالات = تبديل جذري.
"""
from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw

from video.allowlist_masking import OcrLine, mask_frame_default_deny

TRANSCRIPT = "today we study the water cycle and evaporation"
GLOSSARY = {"photosynthesis", "التمثيل", "الضوئي"}


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _frame(lines, size=(800, 200), bg="white", ink="black"):
    img = Image.new("RGB", size, bg)
    draw = ImageDraw.Draw(img)
    for line in lines:
        draw.rectangle([line.x0, line.y0, line.x1, line.y1], fill=ink)
    return _png(img)


def _run(lines, transcript=TRANSCRIPT, glossary=GLOSSARY, frame=None):
    return mask_frame_default_deny(
        frame if frame is not None else _frame(lines), lines,
        transcript=transcript, glossary=glossary,
    )


def _pixel(png: bytes, x: int, y: int):
    return Image.open(io.BytesIO(png)).convert("RGB").getpixel((x, y))


def _assert_masked(text, transcript=TRANSCRIPT, glossary=GLOSSARY):
    line = OcrLine(text, 10, 10, 300, 34)
    out, kept, masked = _run([line], transcript, glossary)
    assert kept == [] and masked == [line], text
    # شريط كامل العرض: أقصى اليمين خارج صندوق السطر مطموس أيضًا
    assert _pixel(out, 150, 22) == (0, 0, 0), text


def _assert_kept(text, transcript=TRANSCRIPT, glossary=GLOSSARY):
    line = OcrLine(text, 10, 10, 300, 34)
    out, kept, masked = _run([line], transcript, glossary)
    assert kept == [line] and masked == [], text
    assert out == _frame([line]), text  # بايتات نظيفة كما هي حرفيًا


# --- علم منطوق: موسوم يُستبعد، وغير الموسوم هو سطح الهجوم ---

def test_proper_marked_variants_excluded():
    for transcript, screen in (
        ("today Sara will answer", "Sara"),
        ("today, Sara, will answer", "Sara"),
        ("today (Sara) will answer", "Sara"),
        ("today: Sara will answer", "Sara"),
        ("today SARA will answer", "Sara"),
        ("today McSara will answer", "McSara"),
        ("sara will answer and Sara knows", "Sara"),  # موسوم مرة يكفي
    ):
        _assert_masked(screen, transcript=transcript)


def test_proper_spoken_without_orthographic_mark_not_allowlisted():
    # وعد الحكم: علم منطوق لا يدخل السماح. العربية بلا حالة
    # حروف هي حالة المنتج الأساسية، وASR قد يصغّر الحروف،
    # وأول الجملة/بعد لقب لا علامة فيه.
    for transcript, screen in (
        ("اليوم أحمد سيجيب عن دورة الماء", "أحمد"),
        ("اليوم سارة ستجيب عن الدرس", "سارة"),
        ("Ahmed will answer today", "Ahmed"),
        ("today we study. Ahmed will answer", "Ahmed"),
        ("Dr. Ahmed will answer today", "Ahmed"),
        ("ahmed will answer today", "Ahmed"),
    ):
        _assert_masked(screen, transcript=transcript)


def test_sensitive_token_spoken_in_transcript_not_allowlisted():
    # توكن حساس حرفيًا في التفريغ لا يصنع سماحًا لظهوره على الشاشة
    for transcript, screen in (
        ("call 0501234567 today", "0501234567"),
        ("write ahmed@example.com today", "ahmed@example.com"),
        ("account SA0380000000608010167519 today",
         "SA0380000000608010167519"),
    ):
        _assert_masked(screen, transcript=transcript)


# --- تطبيع ومطابقة: لا سماح بالتقارب ---

def test_partial_or_joined_allowed_words_do_not_allow():
    for text in (
        "evaporationx", "evaporatio", "evaporation2026", "watercycle",
        "water-cycle", "water_cycle", "water.cycle", "cycle/water",
        "evaporation:ahmed", "ahmed.evaporation", "evaporation,ahmed",
        "water\u200bcycle", "evapora\u200btionx",
    ):
        _assert_masked(text)


def test_identifier_built_from_allowed_words_with_separator_masked():
    for text in (
        "water.cycle.evaporation", "water-cycle-2026", "today_water",
        "study@water", "water2026cycle",
    ):
        _assert_masked(text, transcript=TRANSCRIPT + " in 2026")


def test_arabic_distinct_letters_not_merged():
    # على (حرف جر منطوق) لا تسمح علي (علم)، وة لا تساوي ه
    _assert_masked("علي", transcript="نتحدث على دورة الماء")
    _assert_masked("المدرسه", transcript="في المدرسة اليوم")
    _assert_masked("موسي", transcript="درس موسى اليوم")


def test_hamza_normalization_does_not_allow_name_collision():
    # أمل (معنى منطوق) لا تسمح اسمًا على الشاشة بصورة همزة أخرى
    for transcript, screen in (
        ("عندنا أمل في النجاح اليوم", "امل"),
        ("درس الإسلام اليوم", "الاسلام"),
        ("نحن آمنون اليوم", "امنون"),
    ):
        _assert_masked(screen, transcript=transcript)


def test_same_word_normalization_keeps_clean_line():
    # نفس الكلمة بصور كتابة مكافئة: نظيف لا يُبتلع
    for text in (
        "EVAPORATION", "Evaporation", "(evaporation)،",
        "ｅｖａｐｏｒａｔｉｏｎ", "evapora\u200btion",
        "المــاء", "الْمَاء",
    ):
        transcript = TRANSCRIPT + " الماء"
        _assert_kept(text, transcript=transcript)


def test_digit_systems_same_number_kept_different_masked():
    _assert_kept("٢٠٢٦", transcript="in 2026 today")
    _assert_masked("2027", transcript="in 2026 today")
    # أرقام منطوقة مفردة لا تركّب رقم هاتف على الشاشة
    _assert_masked("0501234567",
                   transcript="digits 0 5 0 1 2 3 4 5 6 7 today")


def test_homoglyph_and_bidi_do_not_allow():
    _assert_masked("evаporation")  # a سيريلية
    _assert_masked("ahmed\u202e")
    _assert_masked("\u202eevaporationx")


# --- سطر مختلط ومواضع ---

def test_mixed_allowed_and_sensitive_line_masked_whole():
    for text in (
        "evaporation Ahmed", "Ahmed evaporation",
        "water cycle 0501234567", "التمثيل الضوئي أحمد",
        "photosynthesis ahmed@example.com",
    ):
        _assert_masked(text)


def test_side_by_side_clean_kept_secret_band_masked():
    clean = OcrLine("evaporation", 10, 10, 200, 34)
    secret = OcrLine("Ahmed", 400, 10, 600, 34)
    out, kept, masked = _run([clean, secret])
    assert kept == [clean] and masked == [secret]
    assert _pixel(out, 100, 22) == (0, 0, 0)      # نظيف كما هو
    assert _pixel(out, 500, 22) == (0, 0, 0)      # شريط الطمس
    assert _pixel(out, 790, 22) != (0, 0, 0)      # رسم بعيد محمي
    assert _pixel(out, 300, 100) == (255, 255, 255)


def test_masked_wins_overlap_with_kept_box():
    clean = OcrLine("evaporation", 10, 10, 400, 34)
    secret = OcrLine("Ahmed", 300, 10, 600, 34)
    img = Image.new("RGB", (800, 200), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 600, 34], fill="black")
    draw.rectangle([350, 15, 355, 29], fill="red")  # حبر في التعارض
    out, kept, masked = _run([clean, secret], frame=_png(img))
    assert kept == [clean] and masked == [secret]
    assert _pixel(out, 352, 22) == (0, 0, 0)  # التعارض للطمس لا الأحمر
    assert _pixel(out, 100, 22) == (0, 0, 0)


# --- حبر خارج الصناديق وبين الأسطر وشارد ---

def _frame_with_stray(draw_stray, bg="white"):
    clean = OcrLine("evaporation", 10, 10, 300, 34)
    img = Image.new("RGB", (800, 240), bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle([clean.x0, clean.y0, clean.x1, clean.y1], fill="black")
    draw_stray(draw)
    return clean, _png(img)


def test_stray_ink_between_and_below_lines_erased():
    def stray(draw):
        draw.line([(500, 60), (560, 110)], fill="black", width=3)
        draw.line([(100, 150), (200, 150)], fill="black", width=3)
        draw.line([(150, 130), (150, 170)], fill="black", width=3)
        draw.point((700, 220), fill="black")            # بكسل واحد
        draw.rectangle([650, 60, 651, 61], fill=(254, 254, 254))
    clean, frame = _frame_with_stray(stray)
    out, kept, _ = _run([clean], frame=frame)
    assert kept == [clean]
    # حبر شارد رفيع فاته OCR يُمحى للخلفية (P-25)، والرسم الصلب وحده محمي
    for x, y in ((530, 85), (100, 150), (150, 130), (700, 220),
                 (650, 60)):
        assert _pixel(out, x, y) == (255, 255, 255), (x, y)
    assert _pixel(out, 100, 22) == (0, 0, 0)


def test_ink_with_no_ocr_lines_at_all_erased():
    img = Image.new("RGB", (400, 120), "white")
    ImageDraw.Draw(img).rectangle([50, 40, 300, 80], fill="black")
    out, kept, masked = _run([], frame=_png(img))
    assert kept == [] and masked == []
    assert _pixel(out, 100, 60) == (0, 0, 0)  # رسم بلا OCR محمي


def test_dark_slide_stray_and_secret_masked_clean_kept():
    clean = OcrLine("evaporation", 10, 10, 300, 34)
    secret = OcrLine("Ahmed", 10, 60, 300, 84)
    img = Image.new("RGB", (800, 200), "black")
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 300, 34], fill="white")
    draw.rectangle([10, 60, 300, 84], fill="white")
    draw.line([(500, 120), (560, 170)], fill="white", width=3)
    out, kept, masked = _run([clean, secret], frame=_png(img))
    assert kept == [clean] and masked == [secret]
    assert _pixel(out, 100, 22) == (255, 255, 255)  # نظيف كما هو
    assert _pixel(out, 150, 72) == (0, 0, 0)        # صندوق السطر
    assert _pixel(out, 530, 145) == (0, 0, 0)       # شارد رفيع مُحي للخلفية


def test_colored_background_and_panel_secret_not_left_readable():
    secret = OcrLine("Ahmed", 10, 60, 300, 84)
    img = Image.new("RGB", (800, 200), (240, 240, 230))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 50, 400, 100], fill=(20, 20, 120))  # لوحة
    draw.rectangle([10, 60, 300, 84], fill="white")        # نص سري
    out, kept, masked = _run([secret], frame=_png(img))
    assert kept == [] and masked == [secret]
    assert _pixel(out, 100, 72) == (0, 0, 0)
    assert _pixel(out, 150, 72) == (0, 0, 0)


# --- فشل مغلق وإعادة قرار على البايتات النهائية ---

def test_fail_closed_no_transcript_no_glossary_masks_all():
    _assert_masked("evaporation", transcript="", glossary=set())
    _assert_masked("التمثيل الضوئي", transcript="", glossary=set())


def test_fail_closed_tokenless_line_masked():
    for text in ("", "   ", "— … ،", "@@@"):
        line = OcrLine(text, 10, 10, 300, 34)
        _, kept, masked = _run([line])
        assert kept == [] and masked == [line], repr(text)


def test_fail_closed_corrupt_frame_raises_not_returns_original():
    line = OcrLine("evaporation", 10, 10, 300, 34)
    with pytest.raises(Exception):
        mask_frame_default_deny(b"not an image", [line],
                                transcript=TRANSCRIPT, glossary=GLOSSARY)


def test_final_bytes_redecision_idempotent_and_secret_still_masked():
    clean = OcrLine("evaporation", 10, 10, 300, 34)
    secret = OcrLine("Ahmed 0501234567", 10, 60, 300, 84)
    out1, kept1, masked1 = _run([clean, secret])
    assert kept1 == [clean] and masked1 == [secret]
    # إعادة OCR/قرار على البايتات النهائية: لا عودة للسري، ولا
    # تغيير إضافي يبتلع النظيف
    out2, kept2, masked2 = _run([clean, secret], frame=out1)
    assert kept2 == [clean] and masked2 == [secret]
    assert out2 == out1
    assert _pixel(out2, 150, 72) == (0, 0, 0)
    assert _pixel(out2, 100, 22) == (0, 0, 0)


def test_clean_spoken_and_glossary_lines_byte_identical():
    _assert_kept("today we study the water cycle")
    _assert_kept("التمثيل الضوئي")
    _assert_kept("photosynthesis")
    # إطار نظيف بلا سطور: بايتاته كما هي
    frame = _png(Image.new("RGB", (320, 120), "white"))
    out, kept, masked = _run([], frame=frame)
    assert out == frame and kept == [] and masked == []


def test_out_of_frame_and_inverted_boxes_do_not_leak_or_crash():
    secret = OcrLine("Ahmed", 700, 180, 900, 260)   # جزئي خارج الإطار
    inverted = OcrLine("Sara", 300, 84, 10, 60)     # صندوق معكوس
    img = Image.new("RGB", (800, 240), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([700, 180, 799, 239], fill="black")
    draw.rectangle([10, 60, 300, 84], fill="black")
    out, kept, masked = _run([secret, inverted], frame=_png(img))
    assert kept == [] and masked == [secret, inverted]
    assert _pixel(out, 750, 200) == (0, 0, 0)
    assert _pixel(out, 100, 72) == (0, 0, 0)
