"""خصم W3: يكسر إصلاح اتجاه/قصّ عنوان PPTX بحالات واقعية.

عناوين طويلة، مختلطة عربي/لاتيني/أرقام ملتصقة، بدايات رقمية،
ترقيم ختامي، كلمة واحدة بلا فراغات، وتذييل متطرف الطول.
العقد: اتجاه من أول حرف قوي، لا قصّ صامت، ولا فيض عن الصندوق
بتقدير الالتفاف المحافظ نفسه المستعمل في اختبار القبول.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from test_w3_pptx_title_direction_20261228 import (
    _deck,
    _est_lines,
    _footer_shape,
    _paragraph,
    _rtl,
)

pytest.importorskip("pptx", reason="python-pptx اختيارية")


def _assert_fits(shape, spacing=1.05):
    size = _paragraph(shape).runs[0].font.size.pt
    width_in = shape.width / 914400
    height_in = shape.height / 914400
    lines = _est_lines(shape.text, width_in, size)
    assert lines * size * spacing / 72 <= height_in + 0.01, (
        f"{shape.text!r}: {lines} أسطر بخط {size} في صندوق "
        f"{width_in:.2f}x{height_in:.2f}")


@pytest.mark.parametrize("title,rtl", [
    ("maeen work w1", "0"),                      # حالة W3 نفسها
    ("Report 2026!", "0"),
    ("2026 Annual Report Part 2", "0"),          # بداية رقمية ثم لاتيني
    ("(Part 2) Network Basics", "0"),
    ("PowerSchool2 شرح التسجيل", "1".replace("1", "0")),
    ("شرح نظام PowerSchool2 كاملًا", "1"),
    ("الإصدار ٢٠٢٦ من الدليل", "1"),            # أرقام عربية مشرقية
    ("2026 شرح الشبكات من الصفر", "1"),          # بداية رقمية ثم عربي
    ("maeen-work-w1-final", "0"),
    ("دليل: التسجيل في PowerSchool SIS (2026)", "1"),
])
def test_adversary_direction_cases(tmp_path, title, rtl):
    deck = _deck(tmp_path, title)
    shape = deck.slides[0].shapes.title
    assert shape.text == title
    assert _rtl(shape) == rtl
    _assert_fits(shape)


@pytest.mark.parametrize("title", [
    "عنوان عربي طويل جدًا يشرح كل خطوات التسجيل وإدارة الفصول "
    "والدرجات والتقارير في نظام إدارة التعلم من البداية حتى النهاية",
    "A Very Long English Course Title Covering Registration Grades "
    "Reports And Every Administrative Workflow In Full Detail",
    "Supercalifragilisticexpialidocious" * 2,    # كلمة واحدة 68 حرفًا
    "الشبكات" * 12,                              # كلمة عربية واحدة طويلة
    "شرح التسجيل والفصول والدرجات والتقارير والحضور والغياب "
    "والجداول والمناهج والاختبارات والنتائج والشهادات والأرشيف "
    "والصلاحيات والمستخدمين والأدوار والإعدادات والنسخ الاحتياطي "
    "والاستيراد والتصدير والمتابعة اليومية لكل قسم في المؤسسة",
    "Registration Classes Grades Reports Attendance Schedules "
    "Curricula Exams Results Certificates Archives Permissions "
    "Users Roles Settings Backups Imports Exports And Daily "
    "Follow Up For Every Department In The Whole Institution",
])
def test_adversary_long_titles_never_silently_clip(tmp_path, title):
    deck = _deck(tmp_path, title.strip())
    shape = deck.slides[0].shapes.title
    _assert_fits(shape)
    if len(title.strip()) > 140:
        assert shape.text.endswith("…"), "القصّ يجب أن يكون معلنًا بعلامة"
    else:
        assert shape.text == title.strip()


@pytest.mark.parametrize("title", [
    "Advanced Network Administration and Security Fundamentals "
    "Course Part 12 With Labs And Final Assessment Included",
    "دليل إدارة الشبكات والأمن المتقدم مع المعامل والتقييم النهائي "
    "وشرح كل خطوة بالتفصيل للمبتدئين والمحترفين على حد سواء تمامًا",
    "X" * 200,
    "شرح" * 70,
])
def test_adversary_extreme_footer_fits_one_line(tmp_path, title):
    deck = _deck(tmp_path, title)
    footer = _footer_shape(deck, title[:12])
    size = _paragraph(footer).runs[0].font.size.pt
    width_in = footer.width / 914400
    assert _est_lines(footer.text, width_in, size) == 1, (
        f"تذييل {footer.text!r} يلتفّ فيُقصّ")


def test_adversary_section_and_bullet_direction(tmp_path):
    deck = _deck(tmp_path, "maeen work w1")
    # شريحة القسم (الثالثة): عنوانها العربي RTL، والتذييل لاتيني LTR
    section = deck.slides[2]
    assert _rtl(section.shapes.title) == "1"
    footer = _footer_shape(deck, "maeen work w1")
    assert _rtl(footer) == "0"
