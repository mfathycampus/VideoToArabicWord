"""إصلاحات قسم د من إعادة فحص اليوم 2 (2026-12-20).

العيّنات: اجتماع بمشاركين ومحادثة وPiP، جدول بصف مقصوص، داكن خط
صغير، إشعار عابر، QR/مرور/رابط، أسماء مكررة بأحجام، PII وأرقام
مشروعة. بـOCR حقيقي تسرّب 27/88 عنصرًا حساسًا ومُحي محتوى مشروع؛
هذه الاختبارات تثبّت أسباب التسرب والتمويه الزائد واحدًا واحدًا.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image

from video.redact import find_name_boxes, redact_keyframe, scrub_text
from video.sensitive import (find_sensitive_boxes, is_identifier,
                             scrub_screen_text)


def _w(text, left, line=1, top=0, width=None, height=16):
    return {"text": text, "conf": 92.0, "line": (1, 1, line),
            "left": float(left), "top": float(top),
            "width": float(width or 9 * len(text)), "height": float(height)}


def _hidden(words):
    boxes, names = find_name_boxes(words)
    return {b["text"].strip("‎‏") for b in boxes}, names


# ── علامات الاتجاه ───────────────────────────────────────────────────
def test_bidi_marks_do_not_hide_a_read_name_from_detection():
    """«‏Noura Alharbi‏» و«‏سديم الهاشمي» قُرئتا ولم تُصنّفا."""
    words = [_w("‏Noura", 1071, line=1, top=178),
             _w("Alharbi‏", 1132, line=1, top=178),
             _w("‏سديم", 1160, line=2, top=229),
             _w("الهاشمي", 1085, line=2, top=229)]
    hidden, names = _hidden(words)
    assert {"Noura", "Alharbi", "سديم", "الهاشمي"} <= hidden
    scrubbed = scrub_text("‏Noura Alharbi‏\nسديم الهاشمي", names)
    assert "Noura" not in scrubbed and "سديم" not in scrubbed


def test_attached_waw_does_not_exempt_names_in_a_sentence():
    words = [_w(t, 1200 - 90 * i, line=1, top=327)
             for i, t in enumerate(
                 ["سارة", "العتيبي", "وخالد", "المنصور", "ونورة", "الحربي"])]
    hidden, _names = _hidden(words)
    assert {"سارة", "العتيبي", "وخالد", "المنصور", "ونورة", "الحربي"} <= hidden


def test_labelled_out_of_list_name_and_label_adjective():
    words = [_w("الاسم:", 1210, line=1, top=255), _w("سديم", 1160, line=1, top=255),
             _w("الهاشمي", 1070, line=1, top=255),
             _w("الاسم", 1210, line=2, top=105), _w("المعروض", 1157, line=2, top=105),
             _w("محمد", 1005, line=2, top=105), _w("فتحي", 969, line=2, top=105)]
    hidden, _names = _hidden(words)
    assert {"سديم", "الهاشمي", "محمد", "فتحي"} <= hidden
    assert "المعروض" not in hidden and "الاسم" not in hidden


def test_client_label_does_not_swallow_the_invoice_title():
    words = [_w("بيانات", 1200, line=1), _w("العميل", 1120, line=1),
             _w("والفاتورة", 1010, line=1)]
    hidden, _names = _hidden(words)
    assert hidden == set()


# ── عمود المشاركين/المحادثة/الجدول ───────────────────────────────────
def test_unknown_name_in_a_confirmed_participant_column_is_hidden():
    """اسم خارج القوائم في عمود مشاركين فيه أسماء مؤكدة، مع أفاتاره."""
    words = [
        _w("خالد", 1145, line=1, top=141), _w("المنصور", 1097, line=1, top=141),
        _w("KM", 1213, line=1, top=141, width=22),
        _w("Zayden", 1089, line=2, top=185), _w("Whitmore", 1150, line=2, top=185),
        _w("ZW", 1213, line=2, top=185, width=22),
        _w("Priya", 1110, line=3, top=229), _w("Nair", 1160, line=3, top=229),
        _w("PN", 1213, line=3, top=229, width=22),
        _w("المحادثة", 1164, line=4, top=273),
        _w("المشاركون:", 1121, line=5, top=97), _w("6", 1105, line=5, top=97),
    ]
    hidden, _names = _hidden(words)
    assert {"Zayden", "Whitmore", "ZW", "Priya", "Nair", "PN"} <= hidden
    assert "المحادثة" not in hidden and "المشاركون:" not in hidden


def test_garbled_participant_row_in_the_name_column_is_hidden():
    """«عبدالله الشمري» قُرئ «كم loc ا» — صفّ مشوَّه في عمود مؤكد."""
    words = [
        _w("خالد", 1145, line=1, top=141), _w("المنصور", 1097, line=1, top=141),
        _w("KM", 1213, line=1, top=141, width=22),
        _w("سديم", 1160, line=2, top=229), _w("الهاشمي", 1085, line=2, top=229),
        _w("SH", 1214, line=2, top=229, width=22),
        _w("كم", 1213, line=3, top=317), _w("loc", 1146, line=3, top=317),
        _w("ا", 1082, line=3, top=317, width=57),
        _w("تم", 1219, line=4, top=361), _w("رفع", 1193, line=4, top=361),
        _w("ملف", 1163, line=4, top=361), _w("لحضور", 1103, line=4, top=361),
    ]
    hidden, _names = _hidden(words)
    assert {"كم", "loc", "ا"} <= hidden
    assert "رفع" not in hidden          # رسالة محادثة مشروعية تبقى


def test_same_column_inference_spares_titles_labels_and_plan_lines():
    words = [
        _w("محمد", 1005, line=1, top=105), _w("فتحي", 969, line=1, top=105),
        _w("سارة", 1005, line=2, top=149), _w("العتيبي", 940, line=2, top=149),
        _w("إعدادات", 1180, line=3, top=41), _w("الحساب", 1100, line=3, top=41),
        _w("الهاتف", 1213, line=4, top=239),
        _w("الخطة", 1210, line=5, top=461), _w("الحالية", 1150, line=5, top=461),
        _w("30", 1110, line=5, top=461), _w("دقيقة", 1060, line=5, top=461),
        _w("99", 1010, line=5, top=461), _w("ريال", 975, line=5, top=461),
    ]
    # محاذاة يمينًا عند 1256 كأسماء الإعدادات
    for word in words:
        word["left"] = 1256 - word["width"] - (1256 - (word["left"] + word["width"]))
    hidden, _names = _hidden(words)
    assert {"محمد", "فتحي", "سارة", "العتيبي"} <= hidden
    assert not ({"إعدادات", "الحساب", "الهاتف", "الخطة", "دقيقة", "ريال"}
                & hidden)


def test_instruction_line_merged_with_a_name_keeps_the_instruction():
    words = [_w("Noura", 1071, line=1, top=178), _w("Alharbi", 1132, line=1, top=178),
             _w("اختر", 819, line=1, top=160), _w("الفصل", 763, line=1, top=160),
             _w("ثم", 733, line=1, top=160), _w("اضغط", 679, line=1, top=160),
             _w("حفظ", 634, line=1, top=160), _w("لتأكيد", 569, line=1, top=160),
             _w("التحضير", 492, line=1, top=160)]
    hidden, _names = _hidden(words)
    assert {"Noura", "Alharbi"} <= hidden
    assert not ({"اختر", "الفصل", "اضغط", "حفظ", "التحضير"} & hidden)


def test_avatar_box_shrinks_before_a_signature_label(tmp_path):
    image = tmp_path / "shot.png"
    from PIL import ImageDraw
    canvas = Image.new("RGB", (1280, 720), "white")
    ImageDraw.Draw(canvas).rectangle([990, 490, 1010, 510], fill=(0, 0, 0))
    canvas.save(image)
    words = [_w("محمد", 1040, line=1, top=479, width=80, height=39),
             _w("فتحي", 968, line=1, top=479, width=64, height=39),
             _w("التوقيع:", 1197, line=1, top=484, width=59, height=22)]
    redact_keyframe(image, words, "محمد فتحي التوقيع:")
    with Image.open(image) as out:
        assert out.getpixel((1210, 495)) == (255, 255, 255)   # الوسم يبقى
        assert out.getpixel((1000, 498)) == (255, 255, 255)  # الاسم يُطمس بلون الخلفية


def test_scrub_removes_names_despite_commas_and_labels():
    names = ["Sara Alotaibi", "Khalid Mansour", "Priya Nair"]
    text = "Reviewers: Sara Alotaibi, Khalid Mansour and Priya Nair\nMath Education"
    scrubbed = scrub_text(text, names)
    for token in ("Sara", "Alotaibi", "Khalid", "Mansour", "Priya", "Nair"):
        assert token not in scrubbed
    assert "Math Education" in scrubbed


# ── جدول: اسم بعيد وصف مقصوص وحالة مشروعية ───────────────────────────
def _table_words():
    words = []
    rows = [("محمد", "فتحي", "1045827391"), ("Sara", "Alotaibi", "1093847562"),
            ("Zayden", "Whitmore", "1045678912"), ("Layla", "Ibrahim", "1087654321")]
    for i, (first, last, nid) in enumerate(rows):
        top = 142 + 38 * i
        words += [_w(first, 1150, line=10 + i, top=top),
                  _w(last, 1200, line=10 + i, top=top),
                  _w(nid, 766, line=20 + i, top=top - 10, width=114, height=14),
                  _w("حاضر", 555, line=30 + i, top=top, width=45, height=19)]
    words += [_w("الاسم", 1206, line=1, top=97, width=50, height=23),
              _w("رقم", 840, line=2, top=95), _w("الهوية", 792, line=2, top=95),
              _w("الحالة", 552, line=3, top=95, width=48)]
    return words


def test_table_latin_names_far_from_the_id_band_are_hidden():
    boxes, _counts, scrub = find_sensitive_boxes(_table_words())
    assert {"Sara", "Alotaibi", "Zayden", "Whitmore"} <= set(scrub)
    # عمود الحالة لا يُؤكل: لا صندوق يغطي مركز «حاضر» في أول صف
    assert not any(b["left"] <= 577 <= b["left"] + b["width"]
                   and b["top"] <= 151 <= b["top"] + b["height"]
                   for b in boxes)


def test_no_inferred_band_over_the_table_header():
    boxes, _counts, _scrub = find_sensitive_boxes(_table_words())
    assert not any(b["top"] < 125 and b["left"] < 1100 for b in boxes)


def test_clipped_row_below_the_last_read_row_is_covered():
    boxes, _counts, _scrub = find_sensitive_boxes(_table_words())
    last_top = 142 + 38 * 3 - 10
    assert any(b["top"] >= last_top + 60 for b in boxes)


# ── وسوم القيم والأسرار والأرقام المشروعة ────────────────────────────
def test_mangled_phone_and_id_beside_their_labels_are_hidden():
    words = [_w("رقم", 1210, line=1, top=138), _w("الجوال", 1173, line=1, top=138),
             _w("7", 960, line=1, top=138), _w("123", 900, line=1, top=138),
             _w("055", 843, line=1, top=138),
             _w("رقم", 1210, line=2, top=222), _w("الهوية", 1179, line=2, top=222),
             _w("1", 960, line=2, top=222), _w("1045", 880, line=2, top=222)]
    _boxes, _counts, scrub = find_sensitive_boxes(words)
    assert {"7", "123", "055", "1045"} <= set(scrub)


def test_reversed_iban_groups_are_fully_hidden():
    tokens = ["7519", "1016", "6080", "0000", "8000", "5044"]
    words = [_w(t, 648 + 56 * i, line=1, top=264) for i, t in enumerate(tokens)]
    _boxes, _counts, scrub = find_sensitive_boxes(words)
    assert set(tokens) <= set(scrub)


def test_truncated_api_key_beside_its_label_is_hidden():
    words = [_w("مفتاح", 1210, line=1, top=348), _w("الواجهة", 1149, line=1, top=348),
             _w("sk-proj-abcdefghij", 614, line=1, top=348, width=200)]
    _boxes, _counts, scrub = find_sensitive_boxes(words)
    assert "sk-proj-abcdefghij" in scrub


def test_date_and_invoice_are_not_identifiers():
    assert not is_identifier("2026-12-20")
    assert not is_identifier("INV-2026-045")
    assert is_identifier("1045827391")
    words = [_w("INV-2026-045", 851, line=1, top=689, width=129),
             _w("2026-12-20", 876, line=2, top=613, width=104)]
    boxes, counts, scrub = find_sensitive_boxes(words)
    assert boxes == [] and counts == {} and scrub == []


def test_username_and_visible_password_beside_labels_are_hidden():
    words = [_w("اسم", 1210, line=1, top=160), _w("المستخدم", 1150, line=1, top=160),
             _w("mohammed.fathy", 1067, line=2, top=215, width=169),
             _w("كلمة", 1210, line=3, top=384), _w("المرور", 1150, line=3, top=384),
             _w("الحالية:", 1080, line=3, top=384),
             _w("P@ssw0rd!2026", 863, line=4, top=388, width=157)]
    _boxes, _counts, scrub = find_sensitive_boxes(words)
    assert "mohammed.fathy" in scrub and "P@ssw0rd!2026" in scrub


def test_password_dots_field_is_covered_even_when_unread(tmp_path):
    words = [_w("كلمة", 1210, line=1, top=272, height=20),
             _w("المرور", 1150, line=1, top=272, height=20)]
    boxes, counts, _scrub = find_sensitive_boxes(words)
    assert counts.get("password_field") == 1
    box = boxes[0]
    assert box["left"] <= 1153 and box["top"] <= 332
    assert box["top"] + box["height"] >= 342


def test_url_fragment_split_by_ocr_is_hidden():
    words = [_w("https://app.example.com/users/mohammed.fathy?token=abc123",
                196, line=1, top=23, width=520, height=16),
             _w("23secret", 722, line=1, top=23, width=60, height=16)]
    _boxes, _counts, scrub = find_sensitive_boxes(words)
    assert "23secret" in scrub
    assert "mohammed.fathy" not in scrub_screen_text(
        "https://app.example.com/users/mohammed.fathy?token=abc123 23secret",
        scrub)


def test_screen_text_scrub_catches_what_boxes_missed():
    text = ("Noura Alharbi\nkhalid.mansour@example.com\n"
            "رقمي 0551234567 للمتابعة\nالخطة 30 دقيقة والسعر 99 ريال")
    scrubbed = scrub_screen_text(text, ["Noura", "Alharbi"])
    assert "Noura" not in scrubbed and "@" not in scrubbed
    assert "0551234567" not in scrubbed
    assert "99" in scrubbed and "30" in scrubbed


def test_small_and_inverted_qr_are_found(tmp_path):
    """QR صغير (60px) ومعكوس (أبيض على داكن) كانا ينجوان من الكشف."""
    cv2 = __import__("pytest").importorskip("cv2")
    from video.sensitive import find_qr_boxes
    qr = cv2.QRCodeEncoder.create().encode(
        "https://example.com/link?token=secret123")
    for name, size, invert in [("small", 60, False), ("inverted", 120, True)]:
        canvas = Image.new("RGB", (1280, 720),
                           (30, 34, 44) if invert else (245, 246, 248))
        code = Image.fromarray(qr).convert("RGB").resize(
            (size, size), Image.NEAREST)
        if invert:
            from PIL import ImageOps
            code = ImageOps.invert(code)
        canvas.paste(code, (100, 100))
        path = tmp_path / f"qr_{name}.png"
        canvas.save(path)
        boxes = find_qr_boxes(path)
        assert boxes, name
        assert any(b["left"] <= 130 <= b["left"] + b["width"]
                   and b["top"] <= 130 <= b["top"] + b["height"]
                   for b in boxes), name
