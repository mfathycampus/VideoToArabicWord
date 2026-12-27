"""D-234 — عيوب T-60 وظيفيًا على v1.30.29 (2026-12-26 15:10–15:28):

1. شريط اسم نصي «المقدم أحمد التجريبي» بجانب أفاتار أحرف أولى بقي
   ظاهرًا كاملًا في كل صيغة رغم تمويه الأفاتار (redactions={}).
2. مفتاح OCR مطفأً بلا أثر: ocr_text كامل في HTML/keyframes/plan.
3. نص الشاشة في HTML دائمًا رغم إطفاء show_screen_text (Word يحترمه).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from video.redact import _avatar_adjacent_text_boxes, find_name_boxes


def _words(tokens):
    return [{"text": t, "left": i * 100, "top": 10, "width": 80,
             "height": 30, "line": (1, 1, 1), "conf": 90}
            for i, t in enumerate(tokens)]


def test_role_label_hides_name_even_if_first_name_misread():
    # OCR شوّه الاسم الأول خارج القائمة — وسم الدور وحده يكفي.
    hide, names = find_name_boxes(_words(["المقدم", "احمدو", "التجريبي"]))
    # D-389/B1: الشريط كله بالوسم وصندوق الاتحاد الموسّع.
    assert [h["text"] for h in hide] == ["المقدم", "احمدو", "التجريبي", ""]
    assert names == ["احمدو التجريبي", "المقدم احمدو التجريبي"]


def _bar_image(with_ink=True):
    """شريط داكن: أفاتار يسارًا وحبر اسم أبيض ملاصق يمينًا (بلا OCR)."""
    img = Image.new("RGB", (800, 450), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 800, 90], fill=(30, 34, 44))
    draw.ellipse([20, 25, 64, 69], fill=(214, 90, 120))  # قرص الأفاتار
    if with_ink:
        for x in range(78, 260, 14):  # ضربات حروف الاسم
            draw.rectangle([x, 38, x + 7, 58], fill=(255, 255, 255))
    return img


def test_avatar_adjacent_name_ink_covered_without_ocr():
    img = _bar_image()
    disc = {"left": 20, "top": 25, "width": 44, "height": 44}
    boxes = _avatar_adjacent_text_boxes(img, [disc])
    assert len(boxes) == 1
    box = boxes[0]
    assert box["left"] <= 78 and box["left"] + box["width"] >= 253
    assert box["top"] <= 38 and box["top"] + box["height"] >= 58


def test_avatar_without_adjacent_ink_covers_nothing():
    img = _bar_image(with_ink=False)
    disc = {"left": 20, "top": 25, "width": 44, "height": 44}
    assert _avatar_adjacent_text_boxes(img, [disc]) == []


def test_large_grid_disc_gets_no_side_strip():
    img = _bar_image()
    disc = {"left": 20, "top": 5, "width": 120, "height": 120}
    assert _avatar_adjacent_text_boxes(img, [disc]) == []


def _html_ctx(tmp_path, show):
    from config.schemas import (DocumentBlock, DocumentPlan,
                                DocumentSection, VideoMetadata)
    from config.settings import DocumentConfig
    from document.exporters import ExportContext

    images = tmp_path / "keyframes"
    images.mkdir()
    Image.new("RGB", (640, 360), (40, 60, 120)).save(images / "f1.jpg")
    plan = DocumentPlan(
        title="عنوان", sections=[DocumentSection(
            title="قسم", start_timestamp=0.0, blocks=[
                DocumentBlock(kind="figure", image_id=1,
                              image_filename="f1.jpg", timestamp=1.0,
                              caption="شكل 1",
                              ocr_text="SCREEN TEXT STEP 1 علامة")])])
    return ExportContext(
        plan=plan,
        metadata=VideoMetadata(
            filename="v.mp4", path=tmp_path / "v.mp4", duration_seconds=60.0,
            width=640, height=360, fps=30.0, codec="h264",
            has_audio=True, has_video=True),
        images_dir=images, base_path=tmp_path / "l.docx",
        document_config=DocumentConfig(show_screen_text=show))


def test_html_screen_text_absent_when_show_off(tmp_path):
    from document.exporters.html_export import render_html

    text = render_html(_html_ctx(tmp_path, show=False))
    assert "SCREEN TEXT STEP 1" not in text
    assert "نصّ الشاشة" not in text


def test_html_screen_text_present_when_show_on(tmp_path):
    from document.exporters.html_export import render_html

    text = render_html(_html_ctx(tmp_path, show=True))
    assert "SCREEN TEXT STEP 1" in text
    assert "نصّ الشاشة" in text


def test_ocr_off_clears_persisted_ocr_text_but_privacy_scan_runs(
        tmp_path, monkeypatch):
    """OCR مطفأ + حماية مفعّلة (الافتراضي): الفحص يجري والحجب يعمل،
    لكن ocr_text المحفوظ صفر — المفتاح له أثر أخيرًا."""
    import json

    import video.ocr as ocr_module
    from tests.test_ocr_pipeline_integration import VIDEO, make

    login = "Microsoft\nSign in\nSCREEN TEXT STEP 1"
    monkeypatch.setattr(ocr_module, "is_available", lambda: True)
    monkeypatch.setattr(ocr_module, "extract_text",
                        lambda p, timeout_seconds=20.0: login)
    monkeypatch.setattr(ocr_module, "extract_text_and_words",
                        lambda p, timeout_seconds=20.0: (login, []))
    pipeline = make(tmp_path / "out", enable_ocr=False)
    pipeline.run(VIDEO)
    job_dir = pipeline.job_dir_for(VIDEO)
    saved = json.loads((job_dir / "keyframes.json").read_text("utf-8"))
    assert saved["keyframes"]
    assert all(k["ocr_text"] == "" for k in saved["keyframes"])
    assert all(k["privacy_scanned"] and k["sensitive"] == ["login"]
               for k in saved["keyframes"])
    plan = (job_dir / "plan.json").read_text("utf-8")
    assert "SCREEN TEXT STEP 1" not in plan
