"""قبول Q10 بعد v1.30.37: اسم موسوم بدور يُموَّه في اللقطة نفسها
فيخرج المخرج، لا E8003 حجب كلي؛ حماية حبر الجيران؛ ولا خروج
بلا مراجعة بشرية (دفعات ليلية)."""
from pathlib import Path

import pytest
from PIL import Image, ImageDraw


def _words():
    # Instructor: Test Person عند 00:00:25 + كلمة جارة نظيفة
    return [
        {"text": "Instructor:", "left": 10, "top": 10, "width": 90,
         "height": 20, "line": (0, 0, 0)},
        {"text": "Test", "left": 110, "top": 10, "width": 40,
         "height": 20, "line": (0, 0, 0)},
        {"text": "Person", "left": 160, "top": 10, "width": 60,
         "height": 20, "line": (0, 0, 0)},
        {"text": "Photosynthesis", "left": 10, "top": 60, "width": 140,
         "height": 20, "line": (0, 0, 1)},
    ]


def test_labelled_name_value_boxes_only():
    from video.masking_gate import labelled_name_value_boxes

    boxes = labelled_name_value_boxes(_words())
    texts = [b["text"] for b in boxes]
    assert texts == ["Test", "Person"]


def test_repair_masks_name_in_frame_and_gate_passes(tmp_path):
    from video.masking_gate import repair_labelled_names, scan_final_text

    path = tmp_path / "0001_00-00-25-760.jpg"
    img = Image.new("RGB", (320, 120), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([110, 10, 220, 30], fill="black")   # حبر الاسم
    draw.rectangle([10, 60, 150, 80], fill="black")    # حبر الجار
    draw.rectangle([260, 60, 310, 110], outline="blue", width=3)
    img.save(path)
    remaining = repair_labelled_names(path, _words())
    assert scan_final_text("", remaining) == []
    out = Image.open(path).convert("RGB")
    assert out.getpixel((130, 20)) == (255, 255, 255)  # حبر الاسم مُحي
    # حبر الجار والرسم باقيان: الطمس على صناديق القيمة وحدها
    assert out.getpixel((50, 70)) == (0, 0, 0)
    assert out.getpixel((285, 60)) != (255, 255, 255)


def test_no_review_no_output(tmp_path):
    from core.exceptions import MaskingGateError
    from core.pipeline_outputs import OutputsMixin

    class _Obj(OutputsMixin):
        def __init__(self):
            self._plan_notes = []
            self.masking_review_callback = None

    class _Kf:
        filename = "a.png"
        sensitive = []
        redaction_failed = False
        ocr_inconclusive = False
        redactions = {"name": 1}

    with pytest.raises(MaskingGateError):
        _Obj()._require_masking_review([_Kf()], tmp_path)


def test_adversary_shapes_and_roles():
    from video.masking_gate import labelled_name_value_boxes, scan_final_text

    def w(t, left, top=10):
        return {"text": t, "left": left, "top": top, "width": 80,
                "height": 20, "line": (0, 0, top)}

    cases = [
        [w("Facilitator:", 10), w("Zxq", 110), w("Wkv", 210)],
        [w("Instructor:Test", 10), w("Person", 110)],
        [w("Instructor", 10), w("-", 110), w("Test", 210),
         w("Person", 310)],
        [w("Instructor", 10), w(":", 110), w("Test", 210),
         w("Person", 310)],
        [w("Instructor:", 10), w("test", 110), w("person", 210)],
        [w("Instructor:", 10, 10), w("Test", 10, 60),
         w("Person", 110, 60)],
        # RTL: اسم الطالب مركب، القيمة يسارًا
        [w("وكف", 10), w("زخق", 110), w("الطالب", 210),
         w("اسم:", 310)],
        [w("محمد", 10), w("أحمد", 110), w("الأستاذ:", 210)],
    ]
    for words in cases:
        assert labelled_name_value_boxes(words), words
        text = " ".join(x["text"] for x in words)
        assert scan_final_text(text, words), text
    # حد القيمة أربع كلمات بعد نقطتين (اسم ثلاثي لا يتسرب ثالثه،
    # P-25) ولا يبتلع ما بعدها؛ طمس زائد محدود لا تسريب
    greedy = [w("Instructor:", 10), w("Test", 110), w("Person", 210),
              w("Photosynthesis", 310), w("Chapter", 410),
              w("Five", 510)]
    assert [b["text"] for b in labelled_name_value_boxes(greedy)] == [
        "Test", "Person", "Photosynthesis", "Chapter"]


def test_prep_before_name_does_not_exempt():
    """خصم 2026-12-29: حرف جر قبل لقب/اسم مجهول لا يعفيه،
    وحرف جر قبل مادة عنوان نظيف."""
    from video.masking_gate import labelled_name_value_boxes, scan_final_text

    assert not scan_final_text("المقدمة في الفيزياء")
    for text in ("المقدمة من العتيبي", "المعلم هو العتيبي",
                 "المقدمة من برهوم قسطنطين", "المقدمة من سات",
                 "المشرف على العتيبي", "المعلمة هي العتيبي",
                 "المدير: من العتيبي"):
        assert scan_final_text(text), text
        words = [{"text": w, "left": i * 60, "top": 0, "width": 50,
                  "height": 20, "line": (0, 0, 0)}
                 for i, w in enumerate(text.split())]
        assert labelled_name_value_boxes(words), text


def test_adversary2_saudi_labels_instructions_subjects():
    """خصم ثانٍ 2026-12-29: وسوم سعودية في النص، تعليمات ومواد
    مركّبة نظيفة، واسم صغير الحروف له صندوق إصلاح."""
    from video.masking_gate import (labelled_name_value_boxes,
                                   sanitize_ocr_text, scan_final_text)

    def boxes(text):
        words = [{"text": w, "left": i * 60, "top": 0, "width": 50,
                  "height": 20, "line": (0, 0, 0)}
                 for i, w in enumerate(text.split())]
        return [b["text"] for b in labelled_name_value_boxes(words)]

    for label in ("رائدة الصف", "مشرفة الصف", "محضرة المختبر",
                  "مدير البرنامج", "منسقة المادة",
                  "أمينة مصادر التعلم"):
        text = f"{label}: برهوم قسطنطين"
        assert scan_final_text(text), text
        assert sanitize_ocr_text(text) == "", text
        assert boxes(text) == ["برهوم", "قسطنطين"], text
    assert boxes("instructor zxq wkv") == ["zxq", "wkv"]
    for text in ("Student: Enter your answer",
                 "Instructor: Click Next", "Teacher: Press Save",
                 "المقدمة إلى علم النفس", "المقدمة في علم الأحياء",
                 "معلم الفيزياء", "المشرف على الاختبارات",
                 "المدرب على الحاسب الآلي", "المعلم يشرح الدرس",
                 "الطالب يقرأ الدرس"):
        assert not scan_final_text(text), text
        assert boxes(text) == [], text


def test_adversary3_rtl_and_adjacent_labels():
    """خصم ثالث: RTL بصري، صيغ مذكر/مؤنث مجاورة، Teacher's Guide."""
    from video.masking_gate import (labelled_name_value_boxes,
                                   sanitize_ocr_text, scan_final_text)

    def boxes(text):
        words = [{"text": w, "left": i * 60, "top": 0, "width": 50,
                  "height": 20, "line": (0, 0, 0)}
                 for i, w in enumerate(text.split())]
        return [b["text"] for b in labelled_name_value_boxes(words)]

    for text in ("رائدة النشاط: برهوم قسطنطين",
                 "أمين مصادر التعلم: برهوم قسطنطين",
                 "محضر المختبر: برهوم قسطنطين",
                 "المرشد الطلابي: برهوم قسطنطين",
                 "وكيلة شؤون الطالبات: برهوم قسطنطين",
                 "قسطنطين برهوم الصف رائدة:",
                 "أمينة مصادر التعلم = برهوم قسطنطين"):
        assert scan_final_text(text), text
        assert sanitize_ocr_text(text) == "", text
        assert boxes(text) == ["برهوم", "قسطنطين"], text
    for text in ("Teacher's Guide", "Teachers Guide", "دليل المعلم",
                 "المقدمة في الدراسات الاجتماعية", "معلمة لغتي الجميلة",
                 "Teacher: Show the example",
                 "Student: Submit your work"):
        assert not scan_final_text(text), text
        assert boxes(text) == [], text


def test_adversary4_gender_rtl_guide_subject_name():
    from video.masking_gate import (labelled_name_value_boxes,
                                   sanitize_ocr_text, scan_final_text)

    def boxes(text):
        words = [{"text": w, "left": i * 60, "top": 0, "width": 50,
                  "height": 20, "line": (0, 0, 0)}
                 for i, w in enumerate(text.split())]
        return [b["text"] for b in labelled_name_value_boxes(words)]

    for text in ("مشرف الصف: برهوم قسطنطين",
                 "مديرة البرنامج: برهوم قسطنطين",
                 "المشرف التربوي: برهوم قسطنطين",
                 "برهوم قسطنطين :رائدة الصف",
                 "معلم الحاسب الآلي: برهوم قسطنطين",
                 "Teacher's Guide: Zxqwv Blorp"):
        assert scan_final_text(text), text
        assert sanitize_ocr_text(text) == "", text
        assert boxes(text), text
    for text in ("Guide for Teachers", "Student: Enter your name",
                 "معلم العلوم والرياضيات", "رائدة الصف: متابعة الحضور",
                 "الطالب: اكتب الإجابة"):
        assert not scan_final_text(text), text
        assert boxes(text) == [], text


def test_adversary5_static_labels_guide_instructions():
    from video.masking_gate import (labelled_name_value_boxes,
                                   sanitize_ocr_text, scan_final_text)

    def boxes(text):
        words = [{"text": w, "left": i * 60, "top": 0, "width": 50,
                  "height": 20, "line": (0, 0, 0)}
                 for i, w in enumerate(text.split())]
        return [b["text"] for b in labelled_name_value_boxes(words)]

    for text in ("رئيسة المادة: برهوم قسطنطين",
                 "منسق النشاط: برهوم قسطنطين",
                 "معلمي: برهوم قسطنطين",
                 "مشرفة النشاط: برهوم قسطنطين",
                 "برهوم قسطنطين :المادة منسق",
                 "Teachers' Guide: Zxqwv Blorp",
                 "Guide: Zxqwv Blorp"):
        assert scan_final_text(text), text
        assert sanitize_ocr_text(text) == "", text
        assert boxes(text), text
    for text in ("Teacher Guide", "الطالبة: اكتبي الإجابة",
                 "الطالب: أجب عن السؤال"):
        assert not scan_final_text(text), text
        assert boxes(text) == [], text


def test_adversary6_saudi_roles_unified_scan():
    from video.masking_gate import (labelled_name_value_boxes,
                                   sanitize_ocr_text, scan_final_text)

    def boxes(text):
        words = [{"text": w, "left": i * 60, "top": 0, "width": 50,
                  "height": 20, "line": (0, 0, 0)}
                 for i, w in enumerate(text.split())]
        return [b["text"] for b in labelled_name_value_boxes(words)]

    for text in ("وكيلة الشؤون التعليمية: برهوم قسطنطين",
                 "الموجه الطلابي: برهوم قسطنطين",
                 "مساعدة إدارية: برهوم قسطنطين",
                 "أخصائي نفسي: برهوم قسطنطين",
                 "رئيسة اللجنة: برهوم قسطنطين",
                 "مشرف الجودة: برهوم قسطنطين",
                 "أمينة المختبر: برهوم قسطنطين",
                 "Student Guide: Zxqwv Blorp"):
        assert scan_final_text(text), text
        assert sanitize_ocr_text(text) == "", text
        assert boxes(text), text
    for text in ("الطالبة: اختاري الإجابة الصحيحة",
                 "رائدة النشاط: تنظيم الفعاليات المدرسية",
                 "Student Guide", "دليل الطالبة"):
        assert not scan_final_text(text), text
        assert boxes(text) == [], text


def test_adversary7_generic_colon_label():
    from video.masking_gate import (labelled_name_value_boxes,
                                   sanitize_ocr_text, scan_final_text)

    def boxes(text):
        words = [{"text": w, "left": i * 60, "top": 0, "width": 50,
                  "height": 20, "line": (0, 0, 0)}
                 for i, w in enumerate(text.split())]
        return [b["text"] for b in labelled_name_value_boxes(words)]

    for text in ("منسق الموهوبين: برهوم قسطنطين",
                 "مسجلة المعلومات: برهوم قسطنطين",
                 "مدير عام التعليم: برهوم قسطنطين",
                 "Student Workbook: Zxqwv Blorp",
                 "مشرف مادة الرياضيات: برهوم قسطنطين"):
        assert scan_final_text(text), text
        assert sanitize_ocr_text(text) == "", text
        assert boxes(text)[-2:] == text.split()[-2:], text
    for text in ("Teacher Guide: Chapter Five", "Teacher Guide",
                 "الطالب: اكتب الإجابة"):
        assert not scan_final_text(text), text
