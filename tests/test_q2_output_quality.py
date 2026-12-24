"""S1-Q2 (Q-3/Q-4): تمويه نصي لا يكسر الجملة، وPowerPoint مختصر كامل النقاط.

دليل أمس: «[اسم محذوف]» 60 مرة بعضها حذف كلمات عادية، و40 شريحة
بنقاط تبدأ منتصف الجملة وعناوين قمامة OCR.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PIL import Image

from config.schemas import (DocumentBlock, DocumentPlan, DocumentSection,
                            VideoMetadata)
from config.settings import DocumentConfig
from document.exporters import ExportContext
from document.exporters.pptx_export import (deck_groups, display_titles,
                                           section_bullets)
from video.sensitive import scrub_sensitive_text


# ---------------------------------------------------------------- Q-3
@pytest.mark.parametrize("text", [
    # وسم دور يليه فعل: الفعل ليس اسمًا
    "قال المعلم يشرح الدرس الجديد للطلاب في الفصل",
    "الطالب يكتب الواجب ثم يراجع الإجابة",
    "العميل يطلب تعديل الفاتورة قبل نهاية الشهر",
    "راجع المشرف التقرير النهائي ووافق عليه",
    "المستخدم يضغط زر الحفظ ثم يغلق النافذة",
    # اسم أول يطابق صفة/كلمة عادية في سياق عادي
    "كان سعيد جدا بالنتيجة وحسن الأداء واضحا",
    "كان الفريق سعيد بالنتيجة النهائية",
    "هذا حسن جدا ويستحق التقدير",
    "نور الشمس قوي اليوم وأمل الفريق كبير",
    "جمال التصميم واضح وعادل في التوزيع",
    # اسم حقيقي يليه فعل: الفعل يبقى والجملة سليمة
    "محمد قال إن الاجتماع تأجل إلى الغد",
    "سارة تقدم العرض أمام الفريق اليوم",
    # مصطلحات/منتجات إنجليزية بحرف كبير ليست أشخاصًا
    "Quality Assurance Team reviewed the Customer Success plan",
    "فتح Firefox من القائمة الرئيسية في المتصفح",
    "اسم البرنامج الجديد معين واسم المدرسة كبير",
])
def test_ordinary_words_are_not_redacted(text):
    out = scrub_sensitive_text(text)
    for kept in ("يشرح", "يكتب", "يطلب", "التقرير", "يضغط", "سعيد",
                 "حسن", "نور", "أمل", "جمال", "قال", "تقدم", "Quality",
                 "Customer", "Firefox", "البرنامج"):
        if kept in text:
            assert kept in out, (text, out)


@pytest.mark.parametrize("text,leak", [
    ("أعلن محمد يوسف أن الاجتماع سيبدأ غدا", "محمد"),
    ("أعلن محمد يوسف أن الاجتماع سيبدأ غدا", "يوسف"),
    ("حضر خالد المنصور ونورة الحربي الاجتماع", "المنصور"),
    ("حضر خالد المنصور ونورة الحربي الاجتماع", "الحربي"),
    ("تواصل مع Sara Alotaibi عبر البريد", "Sara"),
    ("تواصل مع Sara Alotaibi عبر البريد", "Alotaibi"),
    ("الاسم: فلان الفلاني حضر الاجتماع", "فلان"),
    ("قال الأستاذ عساف إن الموعد تغير", "عساف"),
    ("قال محمد العنزي اضغط حفظ", "العنزي"),
    ("Ask Sara Alharbi to save the file", "Alharbi"),
    ("Ask Zxqvian Blorptastic to save", "Zxqvian"),
    ("اتصل بسعيد الحربي اليوم", "الحربي"),
    ("عبد الله العنزي حضر الاجتماع", "العنزي"),
    ("راسل sara@example.com اليوم", "sara@example.com"),
])
def test_real_names_are_redacted(text, leak):
    assert leak not in scrub_sensitive_text(text)


def test_full_name_is_one_placeholder_and_sentence_stays_readable():
    out = scrub_sensitive_text("أعلن محمد يوسف العنزي أن الاجتماع سيبدأ غدا")
    assert out.count("[اسم محذوف]") == 1, out
    assert "أن الاجتماع سيبدأ غدا" in out
    out = scrub_sensitive_text("حضر خالد المنصور ونورة الحربي الاجتماع")
    assert "[اسم محذوف] [اسم محذوف]" not in out, out
    assert out.count("[اسم محذوف]") == 2, out


# ---------------------------------------------------------------- Q-4
def _fragment_section():
    return DocumentSection(
        title="@ = Firefox Edit View History Bookmarks",
        summary="شرح فتح المتصفح وإعداد الحساب خطوة بخطوة",
        blocks=[
            DocumentBlock(kind="paragraph", text=(
                "نفتح المتصفح أولا من سطح المكتب، ثم نختار الحساب الصحيح "
                "من القائمة، وهو ما يمنع الدخول بحساب خاطئ ويوفر وقت "
                "الفريق كله في كل مرة. بعد ذلك نراجع الإعدادات الأساسية، "
                "التي تظهر في أعلى الصفحة، ونحفظ التغييرات قبل إغلاق "
                "النافذة نهائيا.")),
            DocumentBlock(kind="paragraph", text=(
                "Edit View History Bookmarks Tools Help Window. "
                "ونتابع بعدها بقية الإجراءات المطلوبة من الفريق خلال "
                "الأسبوع الحالي بالكامل دون تأخير.")),
        ])


def test_bullets_do_not_start_mid_sentence_or_raw_english():
    bullets = section_bullets(_fragment_section())
    assert bullets, "لا نقاط إطلاقًا"
    for bullet in bullets:
        assert not bullet.startswith(
            ("وهو", "وهي", "التي", "الذي", "ونحفظ", "ونتابع", "Edit")), bullet
        assert "Bookmarks" not in bullet
        assert len(bullet) <= 85


def test_explicit_fragment_bullets_are_dropped():
    section = DocumentSection(title="قسم", blocks=[DocumentBlock(
        kind="bullets", bullets=[
            "وهو ما يجعل العملية أسرع بكثير من السابق",
            "مراجعة التقرير الأسبوعي قبل الاجتماع القادم مع الفريق",
            "Edit View History Bookmarks",
            "التي تظهر في أعلى الصفحة عند الفتح",
            "اعتماد الخطة النهائية وتوزيع المهام على الفريق",
        ])])
    bullets = section_bullets(section)
    assert bullets == [
        "مراجعة التقرير الأسبوعي قبل الاجتماع القادم مع الفريق",
        "اعتماد الخطة النهائية وتوزيع المهام على الفريق"]


def test_garbage_titles_are_replaced():
    titles = display_titles([
        _fragment_section(),
        DocumentSection(title="the system and then we click on the button to",
                        summary="إعدادات النظام الأساسية", blocks=[]),
        DocumentSection(title="إعداد الحساب", summary="ملخص", blocks=[]),
    ])
    assert "Firefox" not in titles[0] and "@" not in titles[0]
    assert "المتصفح" in titles[0]
    assert "button" not in titles[1]
    assert titles[2] == "إعداد الحساب"


def test_deck_groups_cap_total_slides():
    # مخرج أمس تقريبًا: 13 قسمًا ولقطتان لكل قسم كان 40 شريحة
    groups = deck_groups(13, [2] * 13, overhead=4)
    content = len(groups) + sum(allow for _idx, allow in groups)
    assert content + 4 <= 20, groups
    covered = [i for idx, _allow in groups for i in idx]
    assert covered == list(range(13))
    # عرض صغير لا يُدمج: قسم لكل شريحة كما كان
    small = deck_groups(3, [1, 0, 0], overhead=3)
    assert [idx for idx, _a in small] == [(0,), (1,), (2,)]


def test_long_deck_is_condensed_and_clean(tmp_path):
    pptx = pytest.importorskip("pptx")
    images = tmp_path / "keyframes"
    images.mkdir()
    for i in range(1, 27):
        Image.new("RGB", (640, 360), (i * 8 % 255, 60, 120)).save(
            images / f"f{i}.jpg")
    sections = []
    for n in range(1, 14):
        sections.append(DocumentSection(
            title=("@ = Firefox Edit View History Bookmarks" if n == 7
                   else f"موضوع الاجتماع رقم {n}"),
            summary=f"ملخص موضوع الاجتماع رقم {n} وأهم قراراته",
            blocks=[
                DocumentBlock(kind="paragraph", text=(
                    f"ناقش الفريق موضوع الاجتماع رقم {n} بالتفصيل، "
                    "وهو ما ساعد على حسم القرارات المعلقة وتوزيع المهام "
                    "على المسؤولين قبل نهاية الأسبوع الحالي.")),
                DocumentBlock(kind="figure", image_id=2 * n - 1,
                              image_filename=f"f{2 * n - 1}.jpg",
                              timestamp=float(n), caption=f"لقطة {n} أ"),
                DocumentBlock(kind="figure", image_id=2 * n,
                              image_filename=f"f{2 * n}.jpg",
                              timestamp=float(n), caption=f"لقطة {n} ب"),
            ]))
    plan = DocumentPlan(title="اجتماع طويل", abstract="ملخص الاجتماع",
                        key_points=["نقطة أولى كاملة المعنى"],
                        sections=sections)
    ctx = ExportContext(
        plan=plan,
        metadata=VideoMetadata(filename="a.mp4", path=tmp_path / "a.mp4",
                               duration_seconds=5100.0, width=1, height=1,
                               fps=1.0, codec="h264", has_audio=True,
                               has_video=True),
        images_dir=images, base_path=tmp_path / "a.docx",
        document_config=DocumentConfig())
    from document.exporters.pptx_export import export
    deck = pptx.Presentation(str(export(ctx)))
    slides = list(deck.slides)
    assert len(slides) <= 20, len(slides)
    text = "\n".join(shape.text for slide in slides
                     for shape in slide.shapes if shape.has_text_frame)
    assert "Firefox" not in text and "Bookmarks" not in text
    assert "وهو ما ساعد" not in text
