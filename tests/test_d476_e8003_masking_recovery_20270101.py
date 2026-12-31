"""D-476 قبول E8003 — مكتوب قبل الإصلاح (أحمر أولًا).

حادثة محمد 2027-01-01 02:01: بوابة التمويه منعت المخرج كله
لـ«رقم موسوم» في لقطة 0004_00-03-15-640.jpg عند 00:03:15 من
فيديو شرح Canva. فُحصت اللقطة الفعلية من جهازه قراءةً فقط:
مسطرة Canva أفقية 0..500 ورأسية 0..1400 ووجه مموه، صفر رقم
هاتف/هوية ظاهر — إنذار كاذب، والمنع الكلي خسارة معالجة كاملة.

معايير القبول:
1. مسطرة/محور أرقام متدرجة بانتظام لا تُصنف هوية/هاتفًا.
2. هاتف/هوية حقيقيان في صف بصري واحد يبقيان محجوبين.
3. لقطة مسربة: إعادة تمويه أقوى تلقائيًا ثم إعادة قراءة وتحقق.
4. إن بقي التسريب: تُحجب اللقطة وحدها fail-closed ويمر الباقي
   بسبب مسمى بلا قيمة حساسة — لا منع للمخرج كله.
5. الصرامة القديمة متاحة صراحة on_hit="raise" لمن يطلبها.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image


def _word(text, left=10, top=100, width=40.0, height=16.0):
    return {"text": text, "left": float(left), "top": float(top),
            "width": float(width), "height": float(height),
            "line": (1, 1, 1), "conf": 90}


def _frame(tmp_path, name, timestamp=195.64):
    path = tmp_path / name
    Image.new("RGB", (640, 360), (245, 245, 245)).save(path)
    return SimpleNamespace(filename=name, timestamp=timestamp,
                           gate_checksum="", checksum="", sensitive=[],
                           redaction_failed=False, privacy_scanned=True,
                           ocr_inconclusive=False, ocr_text="")


# ------------------------------------------------- 1) إنذار المسطرة
def test_canva_ruler_row_is_not_grouped_identifier():
    from video.masking_gate import scan_final_text

    ruler = [_word(str(v), left=1050 + i * 62, top=28)
             for i, v in enumerate((0, 100, 200, 300, 400, 500))]
    text = " ".join(w["text"] for w in ruler)
    assert scan_final_text(text, ruler) == []


def test_canva_rulers_joined_text_is_not_phone():
    """ضم كلمات مناطق منفصلة في نص واحد لا يصنع هاتفًا وهميًا:
    مسطرة أفقية + رأسية كما في اللقطة الفعلية."""
    from video.masking_gate import scan_final_text

    words = [_word(str(v), left=1050 + i * 62, top=28)
             for i, v in enumerate((0, 100, 200, 300, 400, 500))]
    words += [_word(str(v), left=398, top=140 + i * 52)
              for i, v in enumerate(range(0, 1500, 100))]
    words += [_word("Discover", 120, 120), _word("Search", 110, 60),
              _word("Canva", 170, 60), _word("apps", 230, 60)]
    text = " ".join(w["text"] for w in words)
    assert scan_final_text(text, words) == []


def test_chart_axis_is_not_identifier():
    from video.masking_gate import scan_final_text

    axis = [_word(str(v), left=80 + i * 70, top=300)
            for i, v in enumerate((0, 20, 40, 60, 80, 100))]
    assert scan_final_text("0 20 40 60 80 100", axis) == []


def test_extended_horizontal_ruler_passes_gate_and_boxes():
    """مسطرة ممتدة 0..900: «500 600 700» داخل صفها ليست هاتفًا،
    وبقية التشغيل بعد قطع 9 خانات ليست هوية مجمّعة."""
    from video.masking_gate import scan_final_text
    from video.sensitive import find_sensitive_boxes

    ruler = [_word(str(v), left=100 + i * 62, top=28)
             for i, v in enumerate(range(0, 1000, 100))]
    text = " ".join(w["text"] for w in ruler)
    assert scan_final_text(text, ruler) == []
    assert scan_final_text(text) == []
    _boxes, counts, _tokens = find_sensitive_boxes(ruler)
    assert "grouped_id" not in counts
    # رقم حقيقي ملاصق للمسطرة لا يختبئ خلف استبعادها.
    assert "phone" in {h.kind for h in scan_final_text(
        text + " 0501234567", ruler)}
    # قيمة موسومة لا تُستبعد ولو انتظمت حسابيًا.
    assert "identifier" in {h.kind for h in scan_final_text(
        "ID: 100 200 300 400")}


# ------------------------------------------- 2) الحقيقي يبقى محجوبًا
def test_real_grouped_id_and_phone_still_blocked():
    from video.masking_gate import scan_final_text

    grouped = [_word("1000", 10), _word("0000", 90), _word("001", 170)]
    assert "identifier" in {
        h.kind for h in scan_final_text("1000 0000 001", grouped)}

    phone = [_word("050", 10), _word("123", 80), _word("4567", 150)]
    hits = {h.kind for h in scan_final_text("050 123 4567", phone)}
    assert hits & {"phone", "identifier"}

    labelled = [_word("ID:", 10), _word("1000000000", 70, width=110)]
    assert "identifier" in {
        h.kind for h in scan_final_text("ID: 1000000000", labelled)}


# -------------------------------------- 3) إعادة تمويه أقوى ثم تحقق
def test_gate_remasks_stronger_and_reverifies(tmp_path):
    from video.masking_gate import verify_final_frames

    frame = _frame(tmp_path, "0004_00-03-15-640.jpg")
    before = (tmp_path / frame.filename).read_bytes()
    calls = {"n": 0}

    def ocr(_path):
        calls["n"] += 1
        if calls["n"] == 1:
            return ("ID: 1000000000",
                    [_word("ID:", 40, 80), _word("1000000000", 90, 80,
                                                 width=130)])
        return ("Introduction to Canva", [_word("Introduction", 40, 80)])

    gate = verify_final_frames([frame], tmp_path, ocr_fn=ocr)
    assert gate.withheld == []
    assert gate.repaired == [frame]
    assert calls["n"] >= 2                      # أُعيدت القراءة فعلًا
    assert (tmp_path / frame.filename).read_bytes() != before
    assert frame.gate_checksum
    assert frame.checksum == frame.gate_checksum
    # صندوق الرقم صار معتمًا فعلًا لا ادعاء.
    with Image.open(tmp_path / frame.filename) as img:
        assert img.convert("RGB").getpixel((150, 88)) == (0, 0, 0)


# --------------------------------- 4) حجب اللقطة وحدها لا المخرج كله
def test_gate_withholds_only_leaking_frame_and_passes_rest(tmp_path):
    from video.masking_gate import verify_final_frames

    leaking = _frame(tmp_path, "leaking.jpg", timestamp=53.0)
    clean = _frame(tmp_path, "clean.jpg", timestamp=80.0)

    def ocr(path):
        if path.name == "leaking.jpg":
            return ("ID: 1000000000",
                    [_word("ID:", 40, 80),
                     _word("1000000000", 90, 80, width=130)])
        return ("Lesson overview", [_word("Lesson", 40, 80)])

    gate = verify_final_frames([leaking, clean], tmp_path, ocr_fn=ocr)
    assert gate.withheld == [leaking]
    assert clean.gate_checksum                  # الباقي مرّ وخُتم
    assert gate.blocked and gate.blocked[0][0] is leaking
    assert "identifier" in gate.blocked[0][1]
    assert "1000000000" not in repr(gate.blocked)   # بلا قيمة حساسة


def test_gate_missing_frame_withheld_not_whole_output(tmp_path):
    from video.masking_gate import verify_final_frames

    missing = _frame(tmp_path, "gone.jpg")
    (tmp_path / "gone.jpg").unlink()
    clean = _frame(tmp_path, "clean.jpg")
    gate = verify_final_frames(
        [missing, clean], tmp_path,
        ocr_fn=lambda _p: ("Lesson overview", [_word("Lesson", 40, 80)]))
    assert gate.withheld == [missing]
    assert clean.gate_checksum


# ------------------------------------------------- 5) صرامة صريحة
def test_gate_strict_raise_still_available(tmp_path):
    from core.exceptions import MaskingGateError
    from video.masking_gate import verify_final_frames

    frame = _frame(tmp_path, "leaking.jpg", timestamp=53.0)
    with pytest.raises(MaskingGateError) as caught:
        verify_final_frames(
            [frame], tmp_path, on_hit="raise",
            ocr_fn=lambda _p: ("ID: 1000000000",
                               [_word("ID:", 40, 80),
                                _word("1000000000", 90, 80, width=130)]))
    assert "leaking.jpg" in str(caught.value)
    assert "1000000000" not in str(caught.value)
