"""D-01: أسماء جداول الطلاب في اللقطات (v1.30.8، 2026-12-24).

رُصد حيًا: أسماء ظاهرة كاملة/جزئية في 7 من 11 لقطة رغم صناديق
التمويه، وبعض الصناديق على واجهة لا أسماء. كل الأسماء هنا مخترعة
اصطناعيًا — لا بيانات طلاب حقيقية في أي عيّنة.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from video.redact import find_name_boxes


def _w(text, left, line, top, width=None, height=16):
    return {"text": text, "conf": 92.0, "line": (1, 1, line),
            "left": float(left), "top": float(top),
            "width": float(width or 9 * len(text)),
            "height": float(height)}


def _hidden(words):
    boxes, _names = find_name_boxes(words)
    return {b["text"] for b in boxes}


def _arabic_table(rows, header=True, jitter=None, extra_columns=False):
    words = []
    if header:
        words += [_w("الاسم", 1150, 1, 60), _w("الحالة", 800, 1, 60),
                  _w("الدرجة", 600, 1, 60)]
    for i, (first, last) in enumerate(rows):
        top = 100 + 40 * i
        x = 1120 + (jitter[i] if jitter else 0)
        words += [_w(first, x, 10 + i, top), _w(last, x - 110, 10 + i, top)]
        if extra_columns:
            words += [_w("الرياضيات", 850, 10 + i, top),
                      _w("الثالث", 450, 10 + i, top)]
        words += [_w("حاضر", 800, 10 + i, top),
                  _w(str(80 + i), 610, 10 + i, top, width=30)]
    return words


_UNKNOWN = [("براء", "النجار"), ("وسيم", "الحداد"),
            ("رغيد", "الشامي"), ("ليثان", "القاضي")]


def test_centered_name_column_jitter_is_hidden():
    """عمود متمركز تتذبذب حوافّه >16px كان يفتّت استنتاج العمود."""
    rows = [("محمد", "النجار"), ("سارة", "الحربي")] + _UNKNOWN
    words = _arabic_table(rows, jitter=[0, -20, -35, 15, -50, 25])
    hidden = _hidden(words)
    assert {t for row in rows for t in row} <= hidden
    assert "حاضر" not in hidden and "الدرجة" not in hidden


def test_merged_table_row_with_extra_columns_is_hidden():
    """سطر OCR مدموج (اسم+مادة+حالة+درجة) كان يُرفض كله."""
    rows = [("محمد", "النجار"), ("سارة", "الحربي")] + _UNKNOWN[:3]
    words = _arabic_table(rows, extra_columns=True)
    hidden = _hidden(words)
    assert {t for row in rows for t in row} <= hidden
    assert not ({"الرياضيات", "الثالث", "حاضر"} & hidden)


def test_single_confirmed_anchor_covers_unknown_table_names():
    """اسم مؤكد واحد + ترويسة + عمود حالة يكفي؛ الباقي خارج القوائم."""
    rows = [("محمد", "النجار")] + _UNKNOWN
    hidden = _hidden(_arabic_table(rows))
    assert {t for row in rows for t in row} <= hidden


def test_name_header_alone_anchors_the_column():
    """لا اسم معروف أصلًا: ترويسة «الاسم» وحدها مرساة العمود."""
    rows = _UNKNOWN + [("نزار", "البكري")]
    hidden = _hidden(_arabic_table(rows))
    assert {t for row in rows for t in row} <= hidden
    assert not ({"الاسم", "الحالة", "الدرجة", "حاضر"} & hidden)


def test_garbled_half_of_anchor_row_is_not_left_visible():
    """لقب مكشوف واسم مشوَّه بجانبه («برا5») كان يبقى جزئيًا ظاهرًا."""
    rows = [("محمد", "النجار"), ("سارة", "الحربي"),
            ("برا5", "النجار"), ("وسيم", "الحداد"), ("رغيد", "الشامي")]
    hidden = _hidden(_arabic_table(rows, header=False))
    assert {t for row in rows for t in row} <= hidden


def test_lowercase_unknown_latin_table_names_are_hidden():
    rows = [("sara", "alotaibi"), ("khalid", "mansour"),
            ("kellan", "morvane"), ("sorin", "vexley"),
            ("talia", "renwick")]
    words = []
    for i, (first, last) in enumerate(rows):
        top = 100 + 40 * i
        words += [_w(first, 100, 10 + i, top), _w(last, 190, 10 + i, top),
                  _w("Present", 550, 10 + i, top),
                  _w(str(80 + i), 700, 10 + i, top, width=30)]
    hidden = _hidden(words)
    assert {t for row in rows for t in row} <= hidden
    assert "Present" not in hidden


def test_app_menu_under_single_name_still_survives():
    """حارس التمويه الزائد: قائمة تطبيقات بلا دليل جدول لا تُمسّ."""
    words = [_w("Mohammed", 48, 1, 10), _w("Yosef", 130, 1, 10),
             _w("Performance", 48, 2, 60), _w("Matters", 140, 2, 60),
             _w("Schoology", 48, 3, 90), _w("Learning", 130, 3, 90),
             _w("McGraw", 48, 4, 120), _w("Hill", 110, 4, 120)]
    assert _hidden(words) == {"Mohammed", "Yosef"}


def test_subject_column_without_name_anchor_survives():
    words = [_w("المادة", 1000, 1, 60), _w("الدرجة", 700, 1, 60)]
    for i, subject in enumerate(["الرياضيات", "العلوم", "الفيزياء",
                                 "الكيمياء"]):
        words += [_w(subject, 1000, 10 + i, 100 + 40 * i),
                  _w(str(80 + i), 700, 10 + i, 100 + 40 * i, width=30)]
    assert _hidden(words) == set()
