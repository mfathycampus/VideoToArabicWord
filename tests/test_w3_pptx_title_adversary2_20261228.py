"""خصم مستقل ثانٍ لـW3 (غير منفذ الإصلاح): يكسر نموذج تقدير العرض.

المنفذ قدّر كل حرف لاتيني 0.547em، لكن Arial (الخط الافتراضي)
حروفه الكبيرة ≈0.72em وCJK/الإيموجي ≈1em، وارتفاع سطره ≈1.22em
لا 1.0em. عنوان كابيتال واقعي فاض غلافه 5 أسطر بدل 4 وتداخل مع
بطاقات الحقائق، وتذييله التفّ سطرين — بتصيير LibreOffice فعلي.
هنا أوراكل عرض مستقل بمقاسات Arial التقريبية لا نموذج المنفذ.
إضافة: تذييل عربي يسع سطرًا فلا يُقصّ عند 90، عنوان فراغات لا
يخرج غلافًا فارغًا، ولغة عبري/ملاحظات لاتينية صحيحة في XML.
"""
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from test_w3_pptx_title_direction_20261228 import _deck, _paragraph, _rtl

pytest.importorskip("pptx", reason="python-pptx اختيارية")


def _em(char: str) -> float:
    """عرض Arial التقريبي بوحدة em — أوراكل مستقل عن نموذج المنفذ."""
    if unicodedata.combining(char) or char in "‎‏⁠​‌‍﻿":
        return 0.0
    if char == " ":
        return 0.278
    if ord(char) >= 0x1F000 or unicodedata.east_asian_width(char) in "WF":
        return 1.0
    if char in "WM":
        return 0.944
    if char.isascii() and char.isupper():
        return 0.72
    if char.isascii() and char.islower():
        return 0.52
    if char.isdigit():
        return 0.556
    if "؀" <= char <= "ۿ":
        return 0.48
    return 0.40


def _real_lines(text: str, width_in: float, size_pt: float,
                bold: bool = False) -> int:
    scale = 1.03 if bold else 1.0

    def word_w(word: str) -> float:
        return sum(_em(c) for c in word) * size_pt / 72 * scale

    lines, current = 1, 0.0
    for word in text.replace("‎", "").split():
        add = word_w(word) if current == 0 else current + word_w(" ") + word_w(word)
        if add > width_in and current > 0:
            lines += 1
            current = word_w(word)
        else:
            current = add
        while current > width_in:
            lines += 1
            current -= width_in
    return max(1, lines)


def _lang(shape) -> str:
    return _paragraph(shape).runs[0]._r.get_or_add_rPr().get("lang")


def _footer(deck):
    # تذييل شريحة الملخص: أوسع شكل نصي في النصف السفلي عدا رقم الشريحة
    candidates = [s for s in deck.slides[1].shapes
                  if s.has_text_frame and s.text.strip()
                  and s.top / 914400 > 6.5 and s.width / 914400 > 3]
    assert candidates, "لا تذييل على شريحة الملخص"
    return candidates[0]


def _assert_cover_fits_real(shape):
    size = _paragraph(shape).runs[0].font.size.pt
    width_in, height_in = shape.width / 914400, shape.height / 914400
    lines = _real_lines(shape.text, width_in, size, bold=True)
    # ارتفاع سطر Arial الحقيقي ≈1.22em مضروبًا في تباعد الفقرة 1.05
    assert lines * size * 1.05 * 1.22 / 72 <= height_in + 0.02, (
        f"{shape.text!r}: {lines} أسطر حقيقية بخط {size} تفيض "
        f"صندوقًا ارتفاعه {height_in}")


def _assert_footer_one_real_line(deck):
    footer = _footer(deck)
    size = _paragraph(footer).runs[0].font.size.pt
    assert _real_lines(footer.text, footer.width / 914400, size) == 1, (
        f"تذييل {footer.text!r} بخط {size} يلتفّ فعليًا فيُقصّ/يتداخل")
    return footer


@pytest.mark.parametrize("title", [
    "MAXIMUM WORKFLOW MANAGEMENT AND ADMINISTRATION FUNDAMENTALS COURSE",
    "ADVANCED NETWORK ADMINISTRATION AND SECURITY MANAGEMENT WORKSHOP",
    "网络管理与安全基础课程完整讲解从入门到精通实战演练项目管理与维护课程",
    "شرح الشبكات 🎓🎓🎓🎓🎓🎓🎓🎓 والأمن وإدارة الفصول والدرجات والتقارير",
])
def test_adversary2_cover_fits_real_arial_metrics(tmp_path, title):
    deck = _deck(tmp_path, title)
    _assert_cover_fits_real(deck.slides[0].shapes.title)
    _assert_footer_one_real_line(deck)


def test_adversary2_cjk_footer_one_real_line(tmp_path):
    title = "网络管理与安全基础课程完整讲解从入门到精通实战演练项目管理与维护课程体系建设与运营管理"
    deck = _deck(tmp_path, title)
    footer = _assert_footer_one_real_line(deck)
    if footer.text != title:
        assert footer.text.endswith("…"), "قصّ التذييل يجب أن يكون معلنًا"


def test_adversary2_arabic_footer_that_fits_is_not_truncated(tmp_path):
    # 97 حرفًا عربيًا تسع سطرًا واحدًا عند أرضية الخط؛ قصّها عند 90
    # يناقض «التذييل يُختصر إن فاض» فقط.
    title = ("شرح الشبكات والأمن وإدارة الفصول والدرجات والتقارير والحضور "
             "والغياب والجداول والمناهج والاختبارات")
    assert len(title) > 90
    deck = _deck(tmp_path, title)
    footer = _assert_footer_one_real_line(deck)
    assert footer.text == title


def test_adversary2_whitespace_title_never_empty_cover(tmp_path):
    deck = _deck(tmp_path, "   ")
    assert deck.slides[0].shapes.title.text.strip(), "غلاف فارغ صامت"
    assert _footer(deck).text.strip(), "تذييل فارغ صامت"


@pytest.mark.parametrize("title,rtl,lang", [
    ("٢٠٢٦ Annual Report Part 2", "0", "en-US"),   # مشرقية ثم لاتيني
    ("«PowerSchool» شرح التسجيل الكامل", "0", "en-US"),
    ("@maeen شرح التسجيل الكامل", "0", "en-US"),
    ("50% Discount شرح الشبكات", "0", "en-US"),
    ("خصم 50% على شرح الشبكات", "1", "ar-SA"),
    ("ـشرح الشبكات من الصفر", "1", "ar-SA"),        # تطويل أولًا
    ("שלום עולם קורס רשתות מלא", "1", "he-IL"),     # عبري RTL لا عربي
    ("Version 2.0.1 شرح PowerSchool الكامل", "0", "en-US"),
    ("الإصدار 2.0.1 من شرح PowerSchool الكامل", "1", "ar-SA"),
])
def test_adversary2_direction_and_language(tmp_path, title, rtl, lang):
    deck = _deck(tmp_path, title)
    shape = deck.slides[0].shapes.title
    assert _rtl(shape) == rtl
    assert _lang(shape) == lang
    assert _rtl(_footer(deck)) == rtl
    assert _lang(_footer(deck)) == lang


def test_adversary2_latin_notes_language():
    # ملاحظات لاتينية/عبرية: لغتها تتبعها لا ar-SA الموروثة من _style_run.
    from pptx import Presentation

    from document.exporters.pptx_export import _Deck

    deck = _Deck(Presentation(), "Arial", "Network Course")
    slide = deck.new_slide("FFFFFF")
    deck.notes(slide, "Speaker notes in English only.\n\n"
                      "ملاحظات عربية للمتحدث.\n\n"
                      "הערות בעברית למרצה.")
    got = [(p._p.get_or_add_pPr().get("rtl"),
            p.runs[0]._r.get_or_add_rPr().get("lang"))
           for p in slide.notes_slide.notes_text_frame.paragraphs
           if p.text.strip() and p.runs]
    assert got == [("0", "en-US"), ("1", "ar-SA"), ("1", "he-IL")]
