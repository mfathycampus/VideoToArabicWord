"""P0: منطقة عمود واحدة لأسماء الطلاب أو حجب اللقطة كلّها.

إعادة T-02/T-03 حيًّا على v1.30.10 (2026-12-25): أسماء ظاهرة في
7 من 11 لقطة رغم #101/#103. آليات الفلتة المعاد إنتاجها هنا
بأسماء مخترعة اصطناعيًا — لا بيانات طلاب حقيقية:

1. «STUDENT (22)»: العدد عمودٌ مجاور يقصّ صندوق العمود، وترويسات
   الواجبات تواريخ لا كلمة مرافقة فيُرفض الصندوق.
2. اسم مشوَّه برقم وكل خلية خطُّ OCR مستقل: لا مرساة ولا صفّ.
3. اسم الطالب المحدد في اللوحة الجانبية خارج كل القوائم.
4. اسم شهادة عربي أوله خارج القائمة: بقي جزء منه ظاهرًا.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from video.redact import find_name_boxes, redact_keyframe, student_table_guard


def _w(text, left, line, top, width=None, height=15):
    return {"text": text, "conf": 90.0, "line": (1, 1, line),
            "left": float(left), "top": float(top),
            "width": float(width or 8 * len(text)),
            "height": float(height)}


def _covers(region, word):
    return (region["left"] <= word["left"]
            and region["left"] + region["width"]
            >= word["left"] + word["width"]
            and region["top"] <= word["top"]
            and region["top"] + region["height"]
            >= word["top"] + word["height"])


def _powerteacher_words(panel=True):
    """جدول PowerTeacher: ترويسة بعدد، تواريخ واجبات، أسماء مشوَّهة،
    وكل خلية خطُّ OCR مستقل كما يقرأها Tesseract فعلًا."""
    words = [_w("STUDENT", 60, 1, 200), _w("(22)", 140, 1, 200),
             _w("09/01", 460, 1, 200), _w("09/03", 540, 1, 200)]
    garbled = ["Z0rvane,", "M0rvane,", "Vex1ey,", "Renw1ck,",
               "Kestre1,", "Ha11oway,", "Dunm0re,", "Fenn1ck,"]
    firsts = ["Kellan", "Sorin", "Talia", "Ondine",
              "Miran", "Petra", "Alric", "Sable"]
    line = 10
    for i, (surname, first) in enumerate(zip(garbled, firsts)):
        top = 240 + 36 * i
        for text, left in [(str(i + 1), 30), (surname, 60),
                           (first, 180), ("95", 465)]:
            words.append(_w(text, left, line, top))
            line += 1
    if panel:
        words += [_w("Vexley,", 1250, 50, 120), _w("Talia", 1350, 50, 120),
                  _w("Grade", 1250, 51, 160), _w("KG3", 1320, 51, 160)]
    return words


def test_student_count_header_masks_whole_column_as_one_region():
    words = _powerteacher_words(panel=False)
    guard = student_table_guard(words)
    assert not guard["withhold"]
    tables = [r for r in guard["regions"] if r["line"][1] == "table"]
    assert len(tables) == 1
    region = tables[0]
    name_words = [w for w in words
                  if w["text"][0].isalpha() and w["top"] > 220]
    assert name_words and all(_covers(region, w) for w in name_words)
    # الترويسة تبقى ظاهرة وعمود الدرجات لا يُبتلع.
    assert region["top"] >= 213
    assert region["left"] + region["width"] < 465
    # منطقة متصلة: الفراغ بين صفّين مغطّى أيضًا، فصفٌّ لم يُقرأ
    # اسمه أصلًا لا ينجو بين صندوقين.
    assert region["top"] < 258 < region["top"] + region["height"]


def test_selected_student_in_side_panel_is_masked():
    words = _powerteacher_words(panel=True)
    guard = student_table_guard(words)
    assert not guard["withhold"]
    panel_words = [w for w in words if w["left"] >= 1250 and w["top"] < 140]
    assert panel_words and all(
        any(_covers(r, w) for r in guard["regions"]) for w in panel_words)


def test_numbered_student_rows_without_header_are_masked():
    words = []
    rows = [("Zorvane,", "Kellan"), ("Morvane,", "Sorin"),
            ("Vexley,", "Talia"), ("Renwick,", "Ondine"),
            ("Kestrel,", "Miran"), ("Halloway,", "Petra")]
    for i, (surname, first) in enumerate(rows):
        top = 240 + 36 * i
        words += [_w(str(i + 1), 30, 10 + i, top),
                  _w(surname, 60, 10 + i, top),
                  _w(first, 180, 10 + i, top),
                  _w("95", 465, 10 + i, top)]
    guard = student_table_guard(words)
    assert not guard["withhold"]
    assert len(guard["regions"]) == 1
    region = guard["regions"][0]
    name_words = [w for w in words if w["text"][0].isalpha()]
    assert all(_covers(region, w) for w in name_words)
    assert region["left"] + region["width"] < 465


def test_student_header_without_readable_rows_withholds_frame():
    words = [_w("STUDENT", 60, 1, 200), _w("(22)", 140, 1, 200),
             _w("09/01", 460, 1, 200), _w("Save", 60, 2, 260)]
    guard = student_table_guard(words)
    assert guard["withhold"]
    assert guard["reason"]


def _certificate_words(name=True):
    words = [_w("شهادة", 700, 1, 100, width=120, height=40),
             _w("تقدير", 560, 1, 100, width=100, height=40),
             _w("KG3", 720, 2, 180)]
    if name:
        words += [_w("الطالبة", 900, 3, 300, width=90, height=30),
                  _w("تولين", 760, 3, 300, width=80, height=30),
                  _w("رغيد", 660, 3, 300, width=70, height=30),
                  _w("النجار", 540, 3, 300, width=90, height=30)]
    else:
        words += [_w("اسم", 900, 3, 300, width=50, height=30),
                  _w("الطالبة", 810, 3, 300, width=80, height=30),
                  _w("12345", 600, 4, 360, width=80, height=30)]
    return words


def test_certificate_arabic_name_band_covers_whole_line():
    words = _certificate_words(name=True)
    guard = student_table_guard(words)
    assert not guard["withhold"]
    name_words = [w for w in words if w["top"] == 300]
    assert name_words and all(
        any(_covers(r, w) for r in guard["regions"]) for w in name_words)


def test_certificate_without_readable_name_withholds_frame():
    guard = student_table_guard(_certificate_words(name=False))
    assert guard["withhold"]
    assert guard["reason"]


def test_normal_lesson_screenshot_is_not_masked_or_withheld():
    words = [_w("Lesson", 60, 1, 60), _w("Plan", 140, 1, 60)]
    steps = ["Open the book and read the first paragraph carefully",
             "Write the answer in your notebook now",
             "Check your work with your partner today",
             "Share the result with the whole class",
             "Close the book and sit down quietly"]
    for i, step in enumerate(steps):
        x = 60
        words.append(_w(str(i + 1), 30, 10 + i, 120 + 40 * i))
        for token in step.split():
            words.append(_w(token, x, 10 + i, 120 + 40 * i))
            x += 8 * len(token) + 14
    guard = student_table_guard(words)
    assert not guard["withhold"]
    assert guard["regions"] == []


def test_blank_certificate_template_is_not_withheld():
    words = [_w("شهادة", 700, 1, 100, width=120, height=40),
             _w("تقدير", 560, 1, 100, width=100, height=40)]
    guard = student_table_guard(words)
    assert not guard["withhold"]
    assert guard["regions"] == []


def test_region_reaches_image_and_scrubs_screen_text(tmp_path):
    image = tmp_path / "table.png"
    canvas = Image.new("RGB", (900, 600), "white")
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([60, 240, 260, 255], fill=(0, 0, 0))    # اسم صفّ
    draw.rectangle([60, 262, 260, 270], fill=(0, 0, 0))    # بين الصفوف
    draw.rectangle([465, 240, 490, 255], fill=(200, 30, 30))  # درجة
    canvas.save(image)
    words = _powerteacher_words(panel=False)
    text, names = redact_keyframe(
        image, words, "STUDENT (22) Z0rvane Kellan 95")
    with Image.open(image) as out:
        assert out.getpixel((100, 247)) == (255, 255, 255)
        assert out.getpixel((100, 266)) == (255, 255, 255)
        assert out.getpixel((475, 247)) == (200, 30, 30)
    assert "Z0rvane" not in text and "Kellan" not in text
    boxes, _names = find_name_boxes(words)
    assert any(not b.get("text") and b["height"] > 200 for b in boxes)
