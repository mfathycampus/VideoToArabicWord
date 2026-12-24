"""تدقيق اليوم 2 — الدليل المرقّم واللقطات والتمويه."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from video.redact import blur_boxes, find_name_boxes, looks_like_person_name
from video.sensitive import (classify_screen, find_sensitive_boxes,
                             scrub_sensitive_text)


def _w(texts):
    return [{"text": t, "left": float(i * 140), "top": 0.0, "width": 120.0,
             "height": 20.0, "line": (0, 0, 0)} for i, t in enumerate(texts)]


def test_arabic_names_are_blurred_and_ui_words_kept():
    boxes, names = find_name_boxes(_w(["محمد", "العنزي", "حاضر"]))
    assert [b["text"] for b in boxes] == ["محمد", "العنزي"]
    assert names == ["محمد العنزي"]
    boxes, _ = find_name_boxes(_w(["الاسم:", "سارة", "الحربي"]))
    assert [b["text"] for b in boxes] == ["سارة", "الحربي"]
    boxes, _ = find_name_boxes(_w(["الرئيسية", "الإعدادات", "التقارير"]))
    assert boxes == []
    assert looks_like_person_name("محمد العنزي")
    assert not looks_like_person_name("الرئيسية الإعدادات")


def test_grouped_phone_card_iban_secret_otp_split_email():
    cases = [
        (["+966", "55", "123", "4567"], "grouped_id"),
        (["4111", "1111", "1111", "1111"], "grouped_id"),
        (["SA44", "8000", "0000", "6080", "1016", "7519"], "grouped_id"),
        (["sk-proj-abcdefghijklmnopqrstuvwxyz012345"], "secret"),
        (["رمز", "التحقق", "483920"], "otp"),
        (["ahmed.ali@", "example.com"], "email"),
        (["INV-88412093"], "secret"),
    ]
    for texts, kind in cases:
        _boxes, counts, _scrub = find_sensitive_boxes(_w(texts))
        assert kind in counts, (texts, counts)
    _boxes, counts, _ = find_sensitive_boxes(_w(["السعر", "150", "ريال"]))
    assert counts == {}


def test_otp_screen_is_login_class():
    assert classify_screen("Enter the 6-digit code sent to you") == ["login"]


def test_scrub_sensitive_text_before_cloud():
    out = scrub_sensitive_text(
        "اتصل 0555 123 4567 أو a@b.com والسعر 150 والخطوة 3")
    assert "0555" not in out and "a@b.com" not in out
    assert "150" in out and "3" in out


def test_blur_is_solid_fill(tmp_path):
    from PIL import Image
    path = tmp_path / "shot.png"
    from PIL import ImageDraw
    canvas = Image.new("RGB", (200, 60), (255, 255, 255))
    ImageDraw.Draw(canvas).rectangle([60, 25, 120, 35], fill=(0, 0, 0))
    canvas.save(path)
    assert blur_boxes(path, [{"left": 50, "top": 20, "width": 80,
                              "height": 20}])
    with Image.open(path) as image:
        # التعبئة بلون الخلفية: المحتوى الأسود اختفى بلا كتلة سوداء.
        assert image.getpixel((90, 30)) == (255, 255, 255)
        assert image.getpixel((5, 5)) == (255, 255, 255)


def test_qr_is_detected_and_blurred(tmp_path):
    import cv2
    import numpy as np
    from video.sensitive import find_qr_boxes
    encoder = cv2.QRCodeEncoder.create()
    qr = encoder.encode("https://example.com/attend/secret-token")
    qr = cv2.resize(qr, (300, 300), interpolation=cv2.INTER_NEAREST)
    canvas = np.full((400, 600, 3), 255, np.uint8)
    canvas[50:350, 150:450] = cv2.cvtColor(qr, cv2.COLOR_GRAY2BGR)
    path = tmp_path / "qr.png"
    cv2.imwrite(str(path), canvas)
    boxes = find_qr_boxes(path)
    assert boxes
    assert blur_boxes(path, boxes)
    assert find_qr_boxes(path) == []


def test_visual_validate_strips_numbering_dedupes_and_places_figure():
    from ai.visual_author import VisualAuthor, _Chunk
    from config.schemas import AudioSegment, KeyframeMetadata
    author = VisualAuthor.__new__(VisualAuthor)
    sent = {1: KeyframeMetadata(
        image_id=1, timestamp=10.0, filename="a.jpg", scene_id=1,
        change_score=1.0, width=100, height=60, selection_reason="x")}
    chunk = _Chunk(list(sent.values()), [AudioSegment(
        id=1, start=0.0, end=5.0, text_raw="اضغط حفظ", text_clean="اضغط حفظ")],
        0.0, 20.0)
    data = {"sections": [{"title": "الحفظ", "blocks": [
        {"type": "figure", "id": 1, "caption": "زر الحفظ"},
        {"type": "step", "text": "1. اضغط «حفظ»", "src": {"s": [1], "img": [1]}},
        {"type": "step", "text": "اضغط «حفظ»", "src": {"s": [1]}},
    ]}]}
    authored = author._validate(data, sent, chunk)
    blocks = authored.sections[0]["blocks"]
    assert [b["kind"] for b in blocks] == ["step", "figure"]
    assert blocks[0]["text"] == "اضغط «حفظ»"


def test_local_planner_numbers_imperative_steps():
    from config.schemas import AudioSegment, TranscriptionResult
    from document.planner import TimelinePlanner
    transcript = TranscriptionResult(
        language="ar", full_text_raw="", full_text_clean="", segments=[
        AudioSegment(id=1, start=0.0, end=4.0,
                     text_raw="نبدأ الشرح الآن. اضغط زر الحفظ. ثم اختر القسم.",
                     text_clean="نبدأ الشرح الآن. اضغط زر الحفظ. ثم اختر القسم."),
    ])
    plan = TimelinePlanner().build(transcript, [], "دليل")
    steps = [b.text for s in plan.sections for b in s.blocks
             if b.kind == "step"]
    assert steps == ["اضغط زر الحفظ.", "اختر القسم."]


def test_empty_guide_fails_quality_gate():
    import pytest
    from config.schemas import DocumentPlan, DocumentSection
    from document.quality import assert_quality_gate, evaluate
    # دليل فارغ رغم وجود محتوى مصدر (تفريغ/لقطات) خلل بنيوي يوقف التسليم.
    plan = DocumentPlan(title="فارغ", sections=[DocumentSection(title="قسم")],
                        total_segments_in=3, total_figures_in=1)
    with pytest.raises(Exception):
        assert_quality_gate(evaluate(plan))
    # مصدر بلا أي محتوى (مسار صوتي صامت وحده) ليس خللًا: يخرج مستند
    # يشرح الصمت بدل أن يفشل ببوابة الجودة.
    silent = DocumentPlan(title="صامت",
                          sections=[DocumentSection(title="قسم")])
    assert_quality_gate(evaluate(silent))


def test_merge_collects_only_referenced_images(tmp_path):
    from config.schemas import DocumentBlock, DocumentPlan, DocumentSection
    from document.merge import MergePart, collect_images
    images = tmp_path / "keyframes"
    images.mkdir()
    from PIL import Image
    Image.new("RGB", (40, 30), (10, 20, 30)).save(images / "used.jpg")
    Image.new("RGB", (40, 30), (90, 20, 30)).save(images / "login.jpg")
    plan = DocumentPlan(title="t", sections=[DocumentSection(
        title="s", blocks=[DocumentBlock(
            kind="figure", image_id=1, image_filename="../used.jpg")])])
    target = tmp_path / "merged"
    copied = collect_images(
        [MergePart(plan=plan, title="t", images_dir=images, prefix="p")],
        target)
    assert copied == 1
    assert (target / "p_used.jpg").exists()
    assert not (target / "p_login.jpg").exists()


def test_ocr_line_drops_low_confidence_word():
    from video.ocr import _confident_lines
    header = "block_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext"
    rows = [header] + [
        f"1\t1\t1\t{i * 10}\t0\t10\t10\t95\tword{i}" for i in range(9)]
    rows.append("1\t1\t1\t90\t0\t10\t10\t0\tgarbled")
    text = _confident_lines("\n".join(rows))
    assert "garbled" not in text and "word0" in text
