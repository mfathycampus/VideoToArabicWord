"""رفض صريح لكسور مراجع خصم Q10/P-25 (2026-12-28 23:24).

كل اختبار هنا كان أحمر على رأس PR #143 ‏47489631 قبل الإصلاح:
إعادة بناء بلا مراجعة، علم مراجعة عام للدفعات، حبر فاته OCR،
أشكال اسم موسوم بدور، وإضعاف اختبارات الحبر الشارد.
"""
from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from video.allowlist_masking import OcrLine, mask_frame_default_deny
from video.masking_gate import labelled_name_value_boxes


def _words(text):
    return [{"text": t, "left": i * 80, "top": 10, "width": 70,
             "height": 20, "line": (1, 1, 1)}
            for i, t in enumerate(text.split())]


def _values(text):
    return [b["text"] for b in labelled_name_value_boxes(_words(text))]


# --- أشكال اسم موسوم بدور: القيمة كلها تُموَّه لا جزءها ---
def test_labelled_name_three_word_value_fully_boxed():
    assert _values("Instructor: Ahmed Ali Hassan") == [
        "Ahmed", "Ali", "Hassan"]


def test_labelled_name_title_does_not_eat_value_limit():
    assert _values("Teacher: Mr. Ahmed Ali") == ["Mr.", "Ahmed", "Ali"]


def test_labelled_name_pipe_without_spaces_boxed():
    assert _values("Instructor|Ahmed Ali") == ["Instructor|Ahmed", "Ali"]


def test_labelled_name_arabic_pipe_without_spaces_boxed():
    assert _values("المعلم|أحمد علي") == ["المعلم|أحمد", "علي"]


# --- حبر فاته OCR: الشارد الرفيع يُمحى والرسم الصلب يبقى ---
def _png(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _pixel(png, x, y):
    return Image.open(io.BytesIO(png)).convert("RGB").getpixel((x, y))


def test_stray_thin_ink_missed_by_ocr_erased_drawing_kept():
    clean = OcrLine("evaporation", 10, 10, 300, 34)
    img = Image.new("RGB", (800, 240), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 300, 34], fill="black")      # سطر سماح
    draw.line([(500, 60), (560, 110)], fill="black", width=3)
    draw.line([(100, 150), (200, 150)], fill="black", width=3)
    draw.point((700, 220), fill="black")
    draw.rectangle([400, 150, 650, 230], fill=(30, 90, 160))  # رسم صلب
    out, kept, _ = mask_frame_default_deny(
        _png(img), [clean],
        transcript="today we study the water cycle and evaporation",
        glossary=set())
    assert kept == [clean]
    assert _pixel(out, 530, 85) == (255, 255, 255)   # حبر شارد مُحي
    assert _pixel(out, 150, 150) == (255, 255, 255)
    assert _pixel(out, 700, 220) == (255, 255, 255)
    assert _pixel(out, 520, 190) == (30, 90, 160)    # رسم محمي
    assert _pixel(out, 100, 22) == (0, 0, 0)         # سماح كما هو


# --- مراجعة مربوطة بمجموعة اللقطات لا علم عام للدفعات ---
def _mixin(tmp_path, callback):
    from core.pipeline_outputs import OutputsMixin

    obj = OutputsMixin.__new__(OutputsMixin)
    obj._plan_notes = []
    obj.masking_review_callback = callback
    obj.config = SimpleNamespace(
        document=SimpleNamespace(anonymize_names=True),
        rewrite=SimpleNamespace(send_unredacted_images=False))
    return obj


def _kf(name):
    return SimpleNamespace(filename=name, sensitive=[],
                           redaction_failed=False,
                           ocr_inconclusive=False,
                           redactions={"name": 1})


def test_review_flag_not_global_across_batches(tmp_path):
    (tmp_path / "a.png").write_bytes(b"a")
    (tmp_path / "b.png").write_bytes(b"b")
    calls = []
    obj = _mixin(tmp_path, lambda paths, summary: calls.append(
        [Path(p).name for p in paths]) or True)
    assert obj._require_masking_review([_kf("a.png")], tmp_path)
    # دفعة ثانية بلقطة مختلفة على نفس الكائن: مراجعة جديدة إلزامية
    assert obj._require_masking_review([_kf("b.png")], tmp_path)
    assert calls == [["a.png"], ["b.png"]]
    # نفس المجموعة بعينها لا تُراجع مرتين
    assert obj._require_masking_review([_kf("b.png")], tmp_path)
    assert calls == [["a.png"], ["b.png"]]


def test_rebuild_images_without_manifest_still_require_review(tmp_path):
    # إعادة بناء من مجلد لقطات بلا keyframes.json: لا خروج صامت
    Image.new("RGB", (60, 40), "white").save(tmp_path / "x.png")
    obj = _mixin(tmp_path, None)
    from core.exceptions import MaskingGateError

    with pytest.raises(MaskingGateError):
        obj._require_review_for_images(tmp_path)


def test_frames_without_redactions_still_require_review(tmp_path):
    # لقطة بلا تمويه مسجل قد تحمل حبرًا فاته OCR: المراجعة إلزامية
    (tmp_path / "a.png").write_bytes(b"a")
    kf = _kf("a.png")
    kf.redactions = {}
    obj = _mixin(tmp_path, None)
    from core.exceptions import MaskingGateError

    with pytest.raises(MaskingGateError):
        obj._require_masking_review([kf], tmp_path)


def test_labelled_name_equals_and_emdash_separators():
    assert _values("Instructor = Ahmed Ali") == ["Ahmed", "Ali"]
    assert _values("Instructor — Ahmed Ali") == ["Ahmed", "Ali"]
    assert _values("Instructor=Ahmed Ali") == ["Instructor=Ahmed", "Ali"]


def test_labelled_name_manager_examiner_arabic_observer():
    assert _values("Manager: Ahmed Ali") == ["Ahmed", "Ali"]
    assert _values("Examiner: Ahmed Ali") == ["Ahmed", "Ali"]
    assert _values("المراقب: أحمد علي") == ["أحمد", "علي"]


def test_labelled_name_arabic_attached_colon():
    assert _values("المعلم:أحمد علي") == ["المعلم:أحمد", "علي"]


def test_labelled_name_next_line_single_and_triple():
    def rows(*lines):
        out = []
        for r, line in enumerate(lines):
            out += [{"text": t, "left": i * 80, "top": r * 40,
                     "width": 70, "height": 20, "line": (1, 1, r)}
                    for i, t in enumerate(line.split())]
        return [b["text"] for b in labelled_name_value_boxes(out)]
    assert rows("Instructor:", "Ahmed") == ["Ahmed"]
    assert rows("Instructor:", "Ahmed Ali Hassan") == [
        "Ahmed", "Ali", "Hassan"]


def test_text_detector_unified_separators_and_labels():
    from video.masking_gate import sanitize_ocr_text, scan_final_text
    for text in ("Instructor = Zxqwv Blorp", "Instructor—Zxqwv Blorp",
                 "Manager = Zxqwv Blorp", "Examiner — Zxqwv Blorp",
                 "المراقب: Zxqwv Blorp", "Instructor:\nZxqwv",
                 "Manager:\nZxqwv Blorp Qwert",
                 "المراقب:\nZxqwv Blorp",
                 "Instructor:\nZxqwv Blorp Qwert"):
        assert scan_final_text(text), text
        assert "Zxqwv" not in sanitize_ocr_text(text), text


def test_rtl_value_left_of_label_separate_separator():
    words = [{"text": t, "left": i * 80, "top": 10, "width": 70,
              "height": 20, "line": (1, 1, 1)}
             for i, t in enumerate(["أحمد", "علي", "=", "المراقب"])]
    assert [b["text"] for b in labelled_name_value_boxes(words)] == [
        "علي", "أحمد"]


def test_review_images_all_extensions(tmp_path):
    from core.exceptions import MaskingGateError
    for name in ("a.jpeg", "b.webp", "c.JPG", "d.png"):
        Image.new("RGB", (60, 40), "white").save(
            tmp_path / name, format="PNG")
    seen = []
    obj = _mixin(tmp_path, lambda paths, s: seen.extend(
        Path(p).name for p in paths) or True)
    assert obj._require_review_for_images(tmp_path)
    assert sorted(seen) == ["a.jpeg", "b.webp", "c.JPG", "d.png"]


def test_solid_multi_segment_drawing_kept():
    clean = OcrLine("evaporation", 10, 10, 300, 34)
    img = Image.new("RGB", (800, 300), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 300, 34], fill="black")
    for x in (400, 500, 600):  # ثلاثة مستطيلات صلبة بنفس الصفوف
        draw.rectangle([x, 100, x + 40, 170], fill=(30, 90, 160))
    out, kept, _ = mask_frame_default_deny(
        _png(img), [clean],
        transcript="today we study the water cycle and evaporation",
        glossary=set())
    for x in (420, 520, 620):
        assert _pixel(out, x, 135) == (30, 90, 160), x


def test_negative_text_bar_erased():
    clean = OcrLine("evaporation", 10, 10, 300, 34)
    img = Image.new("RGB", (800, 300), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 300, 34], fill="black")
    draw.rectangle([100, 100, 500, 140], fill="black")  # شريط داكن
    for x in range(120, 480, 40):  # حروف بيضاء داخله
        draw.rectangle([x, 110, x + 18, 130], fill="white")
    out, kept, _ = mask_frame_default_deny(
        _png(img), [clean],
        transcript="today we study the water cycle and evaporation",
        glossary=set())
    assert _pixel(out, 300, 120) == (255, 255, 255)
    assert _pixel(out, 110, 105) == (255, 255, 255)


def test_text_more_separators_and_labels():
    from video.masking_gate import sanitize_ocr_text, scan_final_text
    for text in ("Instructor / Zxqwv Blorp", "Instructor > Zxqwv Blorp",
                 "Instructor » Zxqwv Blorp", "Instructor • Zxqwv Blorp",
                 "Instructor; Zxqwv Blorp", "Instructor, Zxqwv Blorp",
                 "Instructor (Zxqwv Blorp)", "Instructor [Zxqwv Blorp]",
                 "Instructor:: Zxqwv Blorp", "Assigned to: Zxqwv Blorp",
                 "Contact: Zxqwv Blorp", "Coordinator: Zxqwv Blorp",
                 "Administrator: Zxqwv Blorp", "Advisor: Zxqwv Blorp",
                 "Assessor: Zxqwv Blorp", "المنسق: زكسق وبلورب",
                 "المسؤول: زكسق وبلورب", "المرشد: زكسق وبلورب",
                 "المعلم / زكسق وبلورب"):
        assert scan_final_text(text), text
        assert "Zxqwv" not in sanitize_ocr_text(text), text
        assert "زكسق" not in sanitize_ocr_text(text), text


def test_text_next_line_all_labels():
    from video.masking_gate import sanitize_ocr_text, scan_final_text
    for text in ("Name:\nZxqwv", "Full name:\nZxqwv Blorp",
                 "Instructor name:\nZxqwv", "الاسم:\nزكسق وبلورب",
                 "اسم الطالب:\nزكسق", "ولي الأمر:\nزكسق وبلورب",
                 "الموظف:\nزكسق وبلورب", "المشارك:\nزكسق وبلورب",
                 "Instructor:\n\nZxqwv Blorp",
                 "Instructor\nZxqwv Blorp"):
        assert scan_final_text(text), text
        assert "Zxqwv" not in sanitize_ocr_text(text), text
        assert "زكسق" not in sanitize_ocr_text(text), text


def test_review_images_any_extension_and_subdir(tmp_path):
    (tmp_path / "sub").mkdir()
    for name in ("a.jfif", "b.avif", "c.svg", "d.heic", "noext",
                 "sub/e.png"):
        (tmp_path / name).write_bytes(b"x")
    seen = []
    obj = _mixin(tmp_path, lambda paths, s: seen.extend(
        Path(p).name for p in paths) or True)
    assert obj._require_review_for_images(tmp_path)
    assert sorted(seen) == ["a.jfif", "b.avif", "c.svg", "d.heic",
                            "e.png", "noext"]


def test_nbsp_and_rtl_attached_and_single():
    from video.masking_gate import sanitize_ocr_text, scan_final_text
    for text in ("Instructor:\u00a0Zxqwv Blorp",
                 "Instructor\u00a0Zxqwv Blorp",
                 "المنسق:\u00a0زكسق وبلورب", "Contact Zxqwv",
                 "المقدمة:\nزكسق وبلورب", "Instructor\n\n\nZxqwv Blorp",
                 "المنسق زكسق وبلورب", "المنسقة:\nزكسق وبلورب",
                 "زكسق وبلورب = المنسق",
                 "Instructor: (Zxqwv Blorp)",
                 "(Instructor) Zxqwv Blorp"):
        assert scan_final_text(text), repr(text)
        assert "Zxqwv" not in sanitize_ocr_text(text), repr(text)
        assert "زكسق" not in sanitize_ocr_text(text), repr(text)
    def boxes(texts):
        words = [{"text": t, "left": i * 80, "top": 10, "width": 70,
                  "height": 20, "line": (1, 1, 1)}
                 for i, t in enumerate(texts)]
        return [b["text"] for b in labelled_name_value_boxes(words)]
    assert boxes(["Instructor\u00a0Zxqwv", "Blorp"])
    assert boxes(["زكسق", "وبلورب", "=المنسق"])
    assert boxes(["Instructor", "/Zxqwv", "Blorp"])
    assert boxes(["Instructor", "//", ">>", "Zxqwv", "Blorp"])
