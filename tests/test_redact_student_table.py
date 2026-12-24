"""تمويه أسماء الطلاب في الجداول (T-03، 2026-12-24).

مخرج اجتماع 85 دقيقة: أسماء ظاهرة كاملة/جزئية في 7 من 11 لقطة رغم
صناديق التمويه، وبعض الصناديق على عناصر واجهة. الأسباب المثبتة هنا
ببيانات وهمية، وصفّ الجدول سطر OCR واحد (اسم+رقم+درجة+حالة) كما
يقرأه Tesseract فعلًا — لا خلية في كل سطر كما في أداة القياس:

1. الاسم الثلاثي: اسم الأب اسم أول معروف فكانت السلسلة تقف عنده
   ويبقى اللقب ظاهرًا.
2. الاسم الأول خارج القائمة ينجو كله ولو انتهى بلقب معرّف.
3. حرّاس استنتاج العمود (لا أرقام، أربع كلمات) تُسقط صفّ الجدول كله.
4. لا طبقة ترويسة: عمود «اسم الطالب» لا يُغطّى إن فشل تصنيف الاسم.
5. مربع أفاتار أعمى على جانبي كل اسم يغطي خلايا الجدول المجاورة.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from video.redact import find_name_boxes, redact_keyframe


def _row(line, top, cells, height=16):
    return [{"text": text, "conf": 92.0, "line": (1, 1, line),
             "left": float(left), "top": float(top),
             "width": float(width), "height": float(height)}
            for text, left, width in cells]


def _hidden(words):
    boxes, names = find_name_boxes(words)
    return {b["text"] for b in boxes if b.get("text")}, boxes, names


def test_arabic_triple_names_in_table_rows_are_fully_hidden():
    words = []
    rows = [("سارة", "محمد", "الحربي"), ("خالد", "عبدالله", "القحطاني"),
            ("ليان", "فهد", "الشهري"), ("عبد", "الله", "العتيبي")]
    for i, (first, father, surname) in enumerate(rows):
        words += _row(i, 100 + 40 * i, [
            (first, 1060, 50), (father, 980, 70), (surname, 900, 70),
            ("12345", 700, 60), ("85", 500, 30), ("حاضر", 300, 50)])
    hidden, _boxes, _names = _hidden(words)
    for row in rows:
        assert set(row) <= hidden, row
    assert "حاضر" not in hidden


def test_unknown_arabic_first_name_with_surname_in_table_row():
    words = []
    for i, (first, father, surname) in enumerate(
            [("تولين", "سعد", "العتيبي"), ("جوانا", "محمد", "الزهراني")]):
        words += _row(i, 100 + 40 * i, [
            (first, 1060, 50), (father, 980, 70), (surname, 900, 70),
            ("12345", 700, 60), ("غائب", 300, 50)])
    hidden, _boxes, _names = _hidden(words)
    assert {"تولين", "سعد", "العتيبي", "جوانا", "محمد", "الزهراني"} <= hidden


def test_unknown_arabic_name_outside_table_context_is_not_a_heading():
    # بلا سياق جدول لا يُبتلع عنوان عربي ينتهي بكلمة معرّفة.
    words = _row(0, 60, [("كتاب", 1000, 50), ("المدرسة", 920, 70)])
    hidden, _boxes, _names = _hidden(words)
    assert hidden == set()


def test_garbled_row_in_confirmed_name_column_despite_digits():
    words = []
    for i, (first, surname) in enumerate(
            [("سارة", "الحربي"), ("خالد", "القحطاني")]):
        words += _row(i, 100 + 40 * i, [
            (first, 1060, 50), (surname, 980, 70),
            ("123", 700, 40), ("85", 500, 30), ("حاضر", 300, 50)])
    words += _row(2, 180, [("زقزقة", 1060, 50), ("بلبلة", 970, 70),
                           ("999", 700, 40), ("60", 500, 30),
                           ("غائب", 300, 50)])
    hidden, _boxes, _names = _hidden(words)
    assert {"زقزقة", "بلبلة"} <= hidden
    assert "حاضر" not in hidden and "غائب" not in hidden


def _header_table_words():
    words = _row(0, 60, [("اسم", 1120, 40), ("الطالب", 1060, 55),
                         ("رقم", 800, 40), ("الهوية", 740, 55),
                         ("الحالة", 500, 50), ("الدرجة", 300, 50)])
    rows = [
        [("تولين", 1080, 50), ("الحربي", 1000, 70), ("111", 760, 50),
         ("حاضر", 500, 45), ("85", 310, 30)],
        # اسم مشوَّه كليًا لا تصنيف له — صندوق العمود وحده يغطيه.
        [("Xqzw", 1080, 50), ("Plm", 1000, 50), ("222", 760, 50),
         ("غائب", 500, 45), ("70", 310, 30)],
        # صف لم يُقرأ اسمه أصلًا وبقي رقمه وحالته.
        [("333", 760, 50), ("حاضر", 500, 45), ("90", 310, 30)],
    ]
    for i, cells in enumerate(rows):
        words += _row(i + 1, 110 + 40 * i, cells)
    return words


def test_name_column_header_covers_every_row_below_it():
    hidden, boxes, _names = _hidden(_header_table_words())
    assert {"تولين", "الحربي", "Xqzw", "Plm"} <= hidden
    assert not ({"اسم", "الطالب", "رقم", "الهوية", "الحالة", "الدرجة",
                 "حاضر", "غائب"} & hidden)
    synthetic = [b for b in boxes if not b.get("text")]
    # صناديق كل صفّ + منطقة عمود واحدة متصلة (P0) فوقها.
    assert len(synthetic) == 4
    assert any(b["height"] > 100 for b in synthetic)
    for box in synthetic:
        # يغطي خلية الاسم ولا يصل عمود الرقم أو الحالة.
        assert box["left"] <= 1000
        assert box["left"] + box["width"] >= 1130
        assert box["left"] > 820


def test_latin_student_name_header_covers_rows():
    words = _row(0, 60, [("Student", 100, 60), ("Name", 170, 45),
                         ("ID", 400, 25), ("Grade", 600, 45),
                         ("Status", 750, 50)])
    for i, cells in enumerate([
            [("Leen", 100, 45), ("Alharbi", 155, 65), ("111", 400, 40),
             ("85", 610, 25), ("Present", 750, 60)],
            [("Xqzw", 100, 45), ("Plm", 155, 40), ("222", 400, 40),
             ("70", 610, 25), ("Absent", 750, 55)]]):
        words += _row(i + 1, 110 + 40 * i, cells)
    hidden, boxes, _names = _hidden(words)
    assert {"Leen", "Alharbi", "Xqzw", "Plm"} <= hidden
    assert "Present" not in hidden and "Absent" not in hidden
    synthetic = [b for b in boxes if not b.get("text")]
    # صناديق كل صفّ + منطقة عمود واحدة متصلة (P0) فوقها.
    assert len(synthetic) == 3
    assert any(b["height"] > 60 for b in synthetic)
    assert all(b["left"] + b["width"] < 400 for b in synthetic)


def test_name_label_alone_does_not_make_a_table():
    # وسم نموذج بلا أعمدة مرافقة: ما تحته لا يُغطّى كعمود جدول.
    words = _row(0, 60, [("الاسم", 1120, 50)])
    words += _row(1, 110, [("شرح", 1080, 40), ("الدرس", 1010, 50)])
    _hidden_words, boxes, _names = _hidden(words)
    assert not [b for b in boxes if not b.get("text")]


def test_table_row_gets_no_blind_avatar_box_over_neighbour_cells(tmp_path):
    image = tmp_path / "table.png"
    canvas = Image.new("RGB", (1280, 720), "white")
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([1060, 100, 1110, 116], fill=(0, 0, 0))   # الاسم
    draw.rectangle([1140, 92, 1170, 124], fill=(200, 30, 30))  # خلية مجاورة
    canvas.save(image)
    words = _row(0, 100, [("سارة", 1060, 50), ("الحربي", 980, 70),
                          ("12345", 700, 60), ("حاضر", 300, 50)])
    redact_keyframe(image, words, "سارة الحربي 12345 حاضر")
    with Image.open(image) as out:
        assert out.getpixel((1085, 108)) == (255, 255, 255)  # الاسم طُمس
        assert out.getpixel((1155, 108)) == (200, 30, 30)    # المجاورة سليمة
