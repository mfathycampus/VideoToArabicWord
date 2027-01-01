"""بوابة التمويه الصلبة — معايير محمد المكتوبة قبل الكود 2026-12-28.

Q10 على v1.30.33: «Instructor: Test Person» عند 00:25 و
«ID: 1000000000» عند 00:53 خرجا ظاهرين، وB1: «سات» في ocr_text
بمجلد العميل. البوابة: فحص OCR أخير على اللقطة النهائية بعد
التمويه، ونظيف يمر، وocr_text منقّى. منع المخرج كله كان
الافتراضي حتى D-476 (2027-01-01): صار الاسترداد إعادة تمويه
أقوى وتحقق ثم حجب اللقطة وحدها، والصرامة on_hit="raise"
صريحة — اختباراتها هنا وفي test_d476.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image


def _word(text, left=10, top=100):
    return {"text": text, "left": float(left), "top": float(top),
            "width": 80.0, "height": 20.0, "line": (1, 1, 1),
            "conf": 90}


def _frame(tmp_path, name="keyframe_0007.jpg", timestamp=25.0):
    path = tmp_path / name
    Image.new("RGB", (320, 180), (240, 240, 240)).save(path)
    return SimpleNamespace(filename=name, timestamp=timestamp,
                           gate_checksum="", sensitive=[],
                           redaction_failed=False,
                           privacy_scanned=True, ocr_inconclusive=False,
                           ocr_text="")


def _ocr_returning(text, words=None):
    return lambda _path: (text, list(words or []))


# ---------------------------------------------------------------- كاشف
def test_gate_scan_catches_q10_name_and_id_leaks():
    from video.masking_gate import scan_final_text

    name_hits = scan_final_text(
        "Instructor: Test Person",
        [_word("Instructor:"), _word("Test", 120), _word("Person", 220)])
    assert "labelled_name" in {h.kind for h in name_hits}

    id_hits = scan_final_text(
        "ID: 1000000000", [_word("ID:"), _word("1000000000", 80)])
    assert "identifier" in {h.kind for h in id_hits}


def test_gate_scan_calculator_rows_are_not_grouped_id():
    """صفوف حاسبة منفصلة (789/456/123) ليست هوية مجمّعة من 9 خانات
    ولو حملت معرّف سطر OCR واحدًا؛ الهوية المجمّعة في سطر بصري
    واحد تبقى محجوبة."""
    from video.masking_gate import scan_final_text

    rows = [_word("789", 90, 420), _word("456", 90, 480),
            _word("123", 90, 540), _word("0", 90, 600)]
    assert scan_final_text("789 456 123 0", rows) == []

    same_row = [_word("1000", 10, 100), _word("0000", 120, 100),
                _word("001", 230, 100)]
    hits = scan_final_text("1000 0000 001", same_row)
    assert "identifier" in {h.kind for h in hits}


def test_gate_scan_catches_email_phone_arabic_label():
    from video.masking_gate import scan_final_text

    assert "email" in {h.kind for h in scan_final_text(
        "Contact ahmed.ali@example.com for help")}
    assert "phone" in {h.kind for h in scan_final_text(
        "الجوال 0501234567")}
    assert "labelled_name" in {h.kind for h in scan_final_text(
        "المعلم: أحمد محمد")}


def test_gate_scan_clean_slide_passes():
    from video.masking_gate import scan_final_text

    clean = ("Introduction to Photosynthesis\n"
             "Grade 7 Science - Section 3\n"
             "Lesson date 2026-12-28 - Score: 95%\n"
             "Teacher Guide and Student Workbook\n"
             "شرح الدرس الأول: مقدمة في الفيزياء")
    assert scan_final_text(clean) == []
    # عنوان + بداية سطر بحروف كبيرة ليست اسم شخص (CI ubuntu).
    assert scan_final_text(
        "Water Cycle\nEvaporation from oceans\n"
        "Condensation in clouds\nRain and snow") == []
    # «المقدمة» عنوان درس لا شريط دور.
    assert scan_final_text("المقدمة في الفيزياء") == []
    # شريط الدور القصير بشطر اسم يبقى محجوبًا (B1).
    assert "labelled_name" in {h.kind for h in scan_final_text(
        "المقدمة سات")}


# ------------------------------------- منع الكل بصرامة صريحة D-476
def test_gate_blocks_whole_output_naming_frame_and_reason(tmp_path):
    from core.exceptions import MaskingGateError
    from video.masking_gate import verify_final_frames

    frame = _frame(tmp_path, timestamp=25.0)
    with pytest.raises(MaskingGateError) as caught:
        verify_final_frames(
            [frame], tmp_path, on_hit="raise",
            ocr_fn=_ocr_returning("Instructor: Test Person"))
    message = str(caught.value)
    assert "keyframe_0007.jpg" in message      # اللقطة مسماة
    assert "00:00:25" in message               # التوقيت مسمى
    assert "اسم" in message                    # السبب/النوع مسمى
    assert "Test Person" not in message        # القيمة لا تُعاد نشرها


def test_gate_blocks_id_leak_without_republishing_value(tmp_path):
    from core.exceptions import MaskingGateError
    from video.masking_gate import verify_final_frames

    frame = _frame(tmp_path, name="keyframe_0019.jpg", timestamp=53.0)
    with pytest.raises(MaskingGateError) as caught:
        verify_final_frames(
            [frame], tmp_path, on_hit="raise",
            ocr_fn=_ocr_returning("ID: 1000000000"))
    message = str(caught.value)
    assert "keyframe_0019.jpg" in message
    assert "00:00:53" in message
    assert "1000000000" not in message


# ------------------------------------------- إصلاح لقطة لا منع المخرج
# من PR #158 (دمج مع D-476): الافتراضي يصلح اللقطة أو يحجبها
# وحدها مع سببها في withheld_reasons، وباقي المخرج يمر.
def test_gate_repairs_phone_frame_at_0315_and_keeps_output(tmp_path):
    """عينة محمد 2027-01-01: هاتف/هوية عند 00:03:15 في لقطة
    640-15-03-00_0004.jpg كانت تمنع المخرج كله E8003."""
    from video.masking_gate import verify_final_frames

    bad = _frame(tmp_path, name="640-15-03-00_0004.jpg", timestamp=195.0)
    clean = _frame(tmp_path, name="clean.jpg", timestamp=200.0)
    calls = {"bad": 0}

    def ocr(path):
        if path.name == bad.filename:
            calls["bad"] += 1
            if calls["bad"] == 1:
                return ("Phone 0501234567 ID: 1000000000",
                        [_word("Phone", 10), _word("0501234567", 100),
                         _word("ID:", 220), _word("1000000000", 260)])
            return ("Canva lesson", [_word("Canva"), _word("lesson", 120)])
        return ("Canva lesson", [_word("Canva"), _word("lesson", 120)])

    before = (tmp_path / bad.filename).read_bytes()
    gate = verify_final_frames([bad, clean], tmp_path, ocr_fn=ocr)
    assert gate.checked == 2
    assert gate.repaired == [bad] and gate.withheld == []
    assert (tmp_path / bad.filename).read_bytes() != before
    assert bad.gate_checksum and clean.gate_checksum


def test_gate_withholds_only_unrepairable_frame(tmp_path):
    from video.masking_gate import verify_final_frames

    bad = _frame(tmp_path, timestamp=25.0)
    clean = _frame(tmp_path, name="clean.jpg", timestamp=30.0)
    gate = verify_final_frames(
        [bad, clean], tmp_path,
        ocr_fn=lambda path: (
            ("Instructor: Test Person", [])
            if path.name == bad.filename
            else ("Introduction", [])))
    assert gate.checked == 2
    assert gate.withheld == [bad] and gate.repaired == []
    assert "labelled_name" in gate.withheld_reasons[id(bad)]
    assert clean.gate_checksum


def test_gate_clean_frame_passes_and_stamps_checksum(tmp_path):
    from video.masking_gate import verify_final_frames

    frame = _frame(tmp_path)
    checked = verify_final_frames(
        [frame], tmp_path,
        ocr_fn=_ocr_returning("Introduction to Photosynthesis"))
    assert checked == 1
    assert frame.gate_checksum
    # ختم مطابق = لا إعادة قراءة في الجولة التالية.
    assert verify_final_frames(
        [frame], tmp_path,
        ocr_fn=_ocr_returning("Instructor: Test Person")) == 0
    # تغيّر البايتات يبطل الختم فيُعاد الفحص ويُمنع التسريب
    # بصرامة صريحة (الافتراضي D-476 حجب اللقطة وحدها).
    Image.new("RGB", (320, 180), (10, 10, 10)).save(
        tmp_path / frame.filename)
    from core.exceptions import MaskingGateError

    with pytest.raises(MaskingGateError):
        verify_final_frames(
            [frame], tmp_path, on_hit="raise",
            ocr_fn=_ocr_returning("Instructor: Test Person"))
    # والافتراضي (PR #158): التسريب الجديد يحجب اللقطة وحدها.
    gate = verify_final_frames(
        [frame], tmp_path,
        ocr_fn=_ocr_returning("Instructor: Test Person"))
    assert gate.withheld == [frame]
    assert "labelled_name" in gate.withheld_reasons[id(frame)]


def test_gate_ocr_failure_withholds_frame_fail_closed(tmp_path):
    """تعذّر إعادة القراءة ليس تسريبًا مثبتًا: اللقطة وحدها تُحجب
    (لقطة طُمس كل نصها تُقرأ فارغة)، والصرامة ترفع عند طلبها."""
    from core.exceptions import MaskingGateError
    from video.masking_gate import verify_final_frames

    frame = _frame(tmp_path)
    failed = SimpleNamespace(failed=True)
    gate = verify_final_frames([frame], tmp_path,
                               ocr_fn=lambda _p: failed)
    assert gate.checked == 0 and gate.withheld == [frame]
    with pytest.raises(MaskingGateError):
        verify_final_frames([frame], tmp_path,
                            ocr_fn=lambda _p: failed,
                            on_unreadable="raise")


# ------------------------------------------------------------- ocr_text
def test_sanitize_ocr_text_drops_b1_fragment_line():
    from video.masking_gate import sanitize_ocr_text

    cleaned = sanitize_ocr_text(
        "SCREEN PRIVACY STEP ONE\nالمقدمة سات\nInstructor: Test Person\n"
        "ID: 1000000000\nشرح الدرس الأول")
    assert "سات" not in cleaned
    assert "Test Person" not in cleaned
    assert "1000000000" not in cleaned
    assert "SCREEN PRIVACY STEP ONE" in cleaned
    assert "شرح الدرس الأول" in cleaned


# ------------------------------------------------- التمويه الأول نفسه
def test_instructor_label_blurred_by_first_line_redaction():
    from video.redact import find_name_boxes

    boxes, names = find_name_boxes(
        [_word("Instructor:"), _word("Test", 120), _word("Person", 220)])
    hidden = {b.get("text") for b in boxes}
    assert {"Test", "Person"} <= hidden, boxes
    assert any("Test" in n for n in names), names


def test_screenguide_gate_withholds_leaking_shot(tmp_path):
    from screenguide.privacy import ShotRedactor

    path = tmp_path / "shot.png"
    Image.new("RGB", (640, 360), (240, 240, 240)).save(path)
    # القراءة الأولى قبل التمويه نظيفة ظاهريًا للمسار الأول،
    # وإعادة قراءة البوابة تلتقط الاسم الموسوم الباقي.
    redactor = ShotRedactor(
        ocr=lambda _p: ("File Save Open",
                        [_word("File"), _word("Save", 120)]),
        final_ocr=lambda _p: ("Instructor: Test Person",
                              [_word("Instructor:"), _word("Test", 120),
                               _word("Person", 220)]),
        face_detector=lambda _p: [], qr_detector=lambda _p: [])
    outcome = redactor.redact_file(path)
    assert outcome.withheld
    assert outcome.reason == "masking_gate"
