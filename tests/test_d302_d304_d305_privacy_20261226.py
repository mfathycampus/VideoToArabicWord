"""D-302/D-304/D-305 على v1.30.30 (قائمة ب، جهاز البيت 2026-12-26).

- D-302 تمويه: حافة أفاتار برتقالية بحرف «ت» باقية أسفل يسار،
  و``keyframes.json`` ocr_text فيه «المقدمة سات».
- D-304 سجّلني: أفاتار وجه صغير في لقطة الخطوة 1 وصورة النتيجة،
  وبقايا شريط التسجيل أعلى يمين صورة النتيجة.
- D-305 خصوصية: CSV تدقيق يسرّب تاريخًا قديمًا (مسارات/مستخدم/
  جهاز/أسماء ملفات)، ومفتاح إظهار نص الشاشة بلا أثر عند حجب اللقطة.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont

from config.schemas import REDACTION_ALGORITHM_VERSION


def _font(size: int):
    for candidate in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf"):
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return None


# ------------------------------------------------------------------ D-302
def test_d302_role_label_unknown_name_scrubbed_from_text():
    from video.redact import scrub_text
    from video.sensitive import detect_person_names, scrub_sensitive_text

    assert detect_person_names("المقدمة سات") == ["سات"]
    assert "سات" not in scrub_sensitive_text("المقدمة سات")
    assert "سات" not in scrub_text("المقدمة سات", [])
    # «المقدمة» تمهيدٌ لا مقدِّمة: الفعل/المعرّف بعدها يبقى.
    assert scrub_sensitive_text("المقدمة تشرح الدرس") == "المقدمة تشرح الدرس"
    assert scrub_sensitive_text("مقدمة الكتاب") == "مقدمة الكتاب"


def test_d302_role_label_rtl_geometry_name_hidden():
    from video.redact import find_name_boxes

    # ترتيب OCR بصري: الاسم يسار الوسم في شريط عربي.
    words = [
        {"text": "سات", "line": (1, 1), "left": 100, "top": 600,
         "width": 40, "height": 20},
        {"text": "المقدمة", "line": (1, 1), "left": 150, "top": 600,
         "width": 70, "height": 20},
    ]
    boxes, names = find_name_boxes(words)
    # D-389/B1: الشريط كله (الوسم + صندوق اتحاد موسّع) لا الاسم وحده.
    assert names == ["سات", "المقدمة سات"]
    assert [b["text"] for b in boxes] == ["المقدمة", "سات", ""]


def _avatar_image(path: Path, diameter: int = 48) -> tuple:
    image = Image.new("RGB", (1280, 720), (240, 240, 240))
    draw = ImageDraw.Draw(image)
    x, y = 30, 640
    draw.ellipse([x, y, x + diameter, y + diameter], fill=(240, 120, 20))
    draw.text((x + diameter / 2, y + diameter / 2), "T",
              fill=(255, 255, 255), font=_font(int(diameter * 0.45)),
              anchor="mm")
    image.save(path)
    return x, y, diameter


def _covers(box: dict, x: float, y: float, size: float) -> bool:
    return (box["left"] <= x and box["top"] <= y
            and box["left"] + box["width"] >= x + size
            and box["top"] + box["height"] >= y + size)


def test_d302_small_avatar_disc_covered_without_ocr(tmp_path):
    from video.redact import avatar_initials_boxes

    path = tmp_path / "avatar.png"
    x, y, size = _avatar_image(path, 48)
    boxes = avatar_initials_boxes(path, [])
    assert any(_covers(b, x, y, size) for b in boxes), boxes


def test_d302_arabic_letter_avatar_covered_by_word_path(tmp_path):
    from video.redact import avatar_initials_boxes

    path = tmp_path / "avatar.png"
    x, y, size = _avatar_image(path, 56)
    words = [{"text": "ت", "line": (1, 1), "left": x + 23, "top": y + 18,
              "width": 10, "height": 14}]
    boxes = avatar_initials_boxes(path, words)
    assert any(_covers(b, x, y, size) for b in boxes), boxes


# ------------------------------------------------------------------ D-304
def test_d304_face_views_include_3x_upscale():
    import numpy as np

    from video.faces import _views

    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    backs = [back for _view, _x, _y, back in _views(image)]
    assert 0.5 in backs
    assert any(abs(back - 1.0 / 3.0) < 1e-9 for back in backs)


def test_d304_bar_mask_painted_in_step_and_final_shots():
    from screenguide.model import ScreenEvent, ScreenTarget, ScreenWindow
    from screenguide.recorder import _mask_boxes, _png

    bar = (360.0, 8.0, 560.0, 46.0)
    event = ScreenEvent(kind="click", mask_boxes=(bar,),
                        target=ScreenTarget(), window=ScreenWindow())
    assert _mask_boxes(event) == [bar]

    image = Image.new("RGB", (1280, 720), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    draw.rectangle([360, 8, 920, 54], fill=(30, 30, 120))
    draw.text((400, 20), "REC", fill=(255, 255, 255), font=_font(20))
    out = Image.open(__import__("io").BytesIO(_png(image, mask=[bar])))
    # لا بكسل من لون الشريط/نصه داخل منطقة القناع.
    region = out.crop((360, 8, 920, 54))
    assert all(px != (30, 30, 120) for px in region.getdata())


# ------------------------------------------------------------------ D-305
def test_d305_audit_csv_sanitizes_historical_rows(tmp_path, monkeypatch):
    from utils import audit

    monkeypatch.setattr(audit, "_current_user", lambda: "Admin")
    monkeypatch.setattr(audit, "_hostname", lambda: "LAPTOP-J9600CKH")
    row = {
        "user": "Admin", "host": "LAPTOP-J9600CKH",
        "job_dir": r"C:\Users\Admin\Documents\سارة التجريبية",
        "source_name": "سارة التجريبية.mp4",
        "outputs": [r"C:\Users\Admin\out.docx"],
        "error": "failed for Admin on LAPTOP-J9600CKH",
        "status": "completed", "text_left_device": False,
    }
    (tmp_path / "audit.jsonl").write_text(
        json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    out = audit.export_csv(tmp_path)
    text = out.read_text(encoding="utf-8-sig")
    for leaked in ("Admin", "LAPTOP-J9600CKH", "سارة", "التجريبية",
                   r"C:\Users"):
        assert leaked not in text, text
    assert "sha256:" in text
    assert "completed" in text


def _plan_with_figure(ocr_text: str):
    from config.schemas import DocumentBlock, DocumentPlan, DocumentSection

    return DocumentPlan(
        title="درس", sections=[DocumentSection(
            title="قسم", start_timestamp=0.0,
            blocks=[DocumentBlock(
                kind="figure", timestamp=65.0, image_id=1,
                image_filename="0001.jpg", ocr_text=ocr_text)])],
        total_figures_in=1, total_figures_out=1)


def _manifest(job_dir: Path, sensitive):
    (job_dir / "keyframes").mkdir(parents=True, exist_ok=True)
    (job_dir / "keyframes.json").write_text(json.dumps({"keyframes": [{
        "filename": "0001.jpg", "privacy_scanned": True,
        "redacted": False, "sensitive": sensitive,
        "redaction_algorithm": REDACTION_ALGORITHM_VERSION,
        "checksum": "0" * 16,
    }]}), encoding="utf-8")


def test_d305_show_screen_text_survives_figure_withhold(tmp_path):
    from document.privacy import gate_plan_figures

    _manifest(tmp_path, ["faces"])
    plan, dropped = gate_plan_figures(
        _plan_with_figure("قاعدة 50-30-20 للادخار"), tmp_path,
        tmp_path / "keyframes", anonymize=True, withhold=True,
        show_screen_text=True)
    assert dropped == 1
    blocks = plan.sections[0].blocks
    assert len(blocks) == 1 and blocks[0].kind == "note"
    assert "قاعدة 50-30-20" in blocks[0].text
    assert blocks[0].image_filename is None

    # المفتاح مطفأ: لا نص شاشة أصلًا.
    plan, dropped = gate_plan_figures(
        _plan_with_figure("قاعدة 50-30-20 للادخار"), tmp_path,
        tmp_path / "keyframes", anonymize=True, withhold=True,
        show_screen_text=False)
    assert dropped == 1 and plan.sections[0].blocks == []

    # شاشة دخول: نصّها هو التسريب، لا يخرج ولو فُعّل المفتاح.
    _manifest(tmp_path, ["login"])
    plan, dropped = gate_plan_figures(
        _plan_with_figure("Sign in demo.tester"), tmp_path,
        tmp_path / "keyframes", anonymize=True, withhold=True,
        show_screen_text=True)
    assert dropped == 1 and plan.sections[0].blocks == []


def test_d305_withheld_safe_text_attached_in_main_path():
    from core.pipeline_outputs import OutputsMixin

    host = object.__new__(OutputsMixin)
    host.config = SimpleNamespace(document=SimpleNamespace(
        show_screen_text=True, anonymize_names=True,
        withhold_sensitive_screens=True))
    host._plan_notes = []
    frame = SimpleNamespace(
        timestamp=65.0, sensitive=["faces"], privacy_scanned=True,
        redacted=True, redaction_failed=False, ocr_inconclusive=False,
        redaction_algorithm=REDACTION_ALGORITHM_VERSION,
        ocr_text="صندوق الطوارئ")
    kept = host._withhold_sensitive([frame])
    assert kept == []
    plan = _plan_with_figure("")
    plan.sections[0].blocks = []
    plan = host._attach_withheld_screen_text(plan)
    assert len(plan.sections[0].blocks) == 1
    assert "صندوق الطوارئ" in plan.sections[0].blocks[0].text
