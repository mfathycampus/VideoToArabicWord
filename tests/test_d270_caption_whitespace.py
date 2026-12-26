"""D-270: «الخطوة dll» في تعليق لقطة ونصها البديل + فراغ صفحات DOCX.

العيب حيًا على الجهاز الثالث v1.30.29 (2026-12-26 18:30): تعليق
لقطة صفحة 3 «شكل 2: الخطوة dll اضغط زر الحفظ» ونصها البديل كذلك
بدل «الثالثة»، وفراغ كبير أسفل صفحتي 2 و3. السبب: OCR قرأ
«الثالثة» رمز امتداد لاتينيًا ومرّ من بوابة العنوان، والخطة
المحفوظة حملته لإعادة البناء، وشكلان بسقف ارتفاع كامل دفعا
الثاني وحده لصفحة تالية.
"""
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from config.schemas import DocumentBlock, DocumentPlan, DocumentSection
from config.settings import DocumentConfig
from document.alt_text import describe
from document.planner import _figure_caption
from document.privacy import scrub_plan
from document.titles import is_garbage_title, title_defects
from document.word_generator import DocumentGenerator

GARBAGE = "الخطوة dll اضغط زر الحفظ"
CLEAN = "الخطوة الثالثة اضغط زر الحفظ"


def test_extension_token_in_arabic_sentence_is_failed_reading():
    assert "قراءة فاشلة" in title_defects(GARBAGE, 12)
    assert is_garbage_title(GARBAGE)
    assert not title_defects(CLEAN, 12)


def test_legitimate_latin_terms_stay_acceptable():
    # مصطلحات مشروعة وامتداد بنقطة لا تُرفض بذريعة D-270.
    assert not title_defects("افتح الملف بصيغة PDF ثم احفظه", 12)
    assert not title_defects("راجع ملف الإعدادات بصيغة .dll بحذر", 12)
    assert not title_defects("افتح مستند Word واضغط زر الحفظ", 12)


def test_figure_caption_skips_garbage_ocr_line():
    payload = SimpleNamespace(
        timestamp=34.0, ocr_text=f"{GARBAGE}\nحفظ التغييرات على النظام")
    caption = _figure_caption(payload)
    assert "dll" not in caption
    assert caption == "حفظ التغييرات على النظام"


def test_figure_caption_falls_back_to_timestamp():
    payload = SimpleNamespace(timestamp=34.0, ocr_text=GARBAGE)
    assert _figure_caption(payload) == "لقطة عند 00:00:34"


def test_stored_plan_caption_replaced_at_export_gate():
    # إعادة بناء خطة محفوظة تحمل التشوه: البوابة تستبدله بطابع زمني.
    plan = DocumentPlan(title="دليل", sections=[DocumentSection(
        title="القسم", blocks=[DocumentBlock(
            kind="figure", timestamp=34.0, caption=GARBAGE,
            ocr_text=GARBAGE)])])
    clean = scrub_plan(plan)
    caption = clean.sections[0].blocks[0].caption
    assert "dll" not in caption
    assert caption == "لقطة عند 00:00:34"


def test_alt_text_never_carries_garbage_caption_or_screen():
    block = SimpleNamespace(caption=GARBAGE, ocr_text=GARBAGE,
                            timestamp=34.0)
    alt = describe(block, 2)
    assert "dll" not in alt
    assert "الشكل 2" in alt


def test_alt_text_keeps_clean_caption():
    block = SimpleNamespace(caption=CLEAN, ocr_text="", timestamp=34.0)
    assert describe(block, 2) == CLEAN


def test_multi_figure_cap_shrinks_image_height(tmp_path):
    path = tmp_path / "shot.png"
    Image.new("RGB", (1600, 900), (200, 210, 220)).save(path)
    generator = DocumentGenerator(DocumentConfig())
    _, full_height = generator._fit(path)
    width, capped_height = generator._fit(path, max_height=2.75)
    assert full_height > 2.75
    assert capped_height <= 2.75
    # النسبة محفوظة: التصغير لا يمدّ الصورة.
    assert abs(width / capped_height - 1600 / 900) < 0.01
    assert Path(path).exists()
