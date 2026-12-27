"""ركائز الإطلاق على v1.30.31 (قائمة ب، جهاز البيت 2026-12-27).

- D-372 تمويه+Word: حافة أفاتار برتقالية بحرف أسفل يسار في
  keyframe وWord، وWord 3 صفحات أولها وأخيرها شبه فارغتين ونص
  إنجليزي بترقيم RTL مكسور.
- D-373 سجّلني: حوار Application Error في لقطات 1/3/5 وإشعار
  غريب فوق الحاسبة في 4، وغلاف شبه فارغ، وتراجع بلا اختصار معلن.
- D-374 بوابة خصوصية: audit يحتفظ بسطور تاريخ خام بمسارات/أسماء.
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def _font(size: int):
    for candidate in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf"):
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return None


def _covers(box: dict, x: float, y: float, size: float) -> bool:
    return (box["left"] <= x and box["top"] <= y
            and box["left"] + box["width"] >= x + size
            and box["top"] + box["height"] >= y + size)


# ------------------------------------------------------------------ D-372
def test_d372_avatar_smaller_than_40_covered(tmp_path):
    from video.redact import avatar_initials_boxes

    for diameter in (36, 32, 28):
        image = Image.new("RGB", (1280, 720), (240, 240, 240))
        draw = ImageDraw.Draw(image)
        draw.rectangle([20, 620, 520, 700], fill=(25, 25, 30))
        x, y = 35, 660 - diameter // 2
        draw.ellipse([x, y, x + diameter, y + diameter],
                     fill=(240, 120, 20))
        draw.text((x + diameter / 2, 660), "T", fill=(255, 255, 255),
                  font=_font(int(diameter * 0.45)), anchor="mm")
        path = tmp_path / f"avatar{diameter}.png"
        image.save(path)
        boxes = avatar_initials_boxes(path, [])
        assert any(_covers(b, x, y, diameter) for b in boxes), \
            (diameter, boxes)


def test_d372_avatar_clipped_at_frame_edge_covered(tmp_path):
    from video.redact import avatar_initials_boxes

    image = Image.new("RGB", (1280, 720), (240, 240, 240))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 620, 520, 720], fill=(25, 25, 30))
    draw.ellipse([-10, 650, 38, 698], fill=(240, 120, 20))
    draw.text((14, 674), "T", fill=(255, 255, 255),
              font=_font(21), anchor="mm")
    path = tmp_path / "clipped.png"
    image.save(path)
    boxes = avatar_initials_boxes(path, [])
    # كل ما ظهر من القرص داخل الإطار مغطّى: لا حافة ولا حرف.
    assert any(_covers(b, 0, 650, 38) for b in boxes), boxes


def test_d372_redaction_algorithm_bumped():
    from config.schemas import REDACTION_ALGORITHM_VERSION

    assert REDACTION_ALGORITHM_VERSION == "15.0.0"  # بوابة التمويه 2026-12-28 رفعتها من 14


def _short_plan():
    from config.schemas import DocumentBlock, DocumentPlan, DocumentSection

    return DocumentPlan(
        title="Open the calculator",
        sections=[
            DocumentSection(
                title="Step one", start_timestamp=0.0,
                summary="Press Eight then Plus.",
                blocks=[DocumentBlock(
                    kind="step", text="Click Eight on the keypad.")]),
            DocumentSection(
                title="Step two", start_timestamp=10.0,
                blocks=[DocumentBlock(
                    kind="step", text="Click Five then Equals.")]),
        ], total_figures_in=0, total_figures_out=0)


def _metadata():
    from config.schemas import VideoMetadata

    return VideoMetadata(
        filename="sample.mp4", path=Path("sample.mp4"),
        duration_seconds=36.0, width=1280, height=720, fps=30.0,
        codec="h264", has_audio=True)


def test_d372_short_word_no_cover_page_break_english_ltr(tmp_path):
    from docx import Document

    from config.settings import DocumentConfig
    from document.word_generator import DocumentGenerator

    out = tmp_path / "guide.docx"
    DocumentGenerator(DocumentConfig()).generate(
        _short_plan(), _metadata(), tmp_path, out)
    document = Document(str(out))
    breaks = [run._r.xml for p in document.paragraphs for run in p.runs
              if "lastRenderedPageBreak" in run._r.xml
              or 'w:type="page"' in run._r.xml]
    assert breaks == [], "غلاف مضغوط: لا كسر صفحة لمستند قصير"
    step_paras = [p for p in document.paragraphs
                  if "Click Eight" in p.text]
    assert step_paras and step_paras[0].text.startswith("1.")
    # فقرة إنجليزية ليست RTL قسرًا فينكسر ترقيمها بصريًا.
    assert '<w:bidi w:val="0"/>' in step_paras[0]._p.xml


# ------------------------------------------------------------------ D-373
def test_d373_foreign_windows_above_target_masked():
    from screenguide.model import foreign_window_masks

    windows = [
        # حوار خطأ غريب فوق الحاسبة.
        {"id": 10, "pid": 999, "owner_id": 0, "class": "#32770",
         "rect": (300, 200, 700, 420), "visible": True, "iconic": False},
        # إشعار غريب فوقها أيضًا.
        {"id": 11, "pid": 888, "owner_id": 0, "class": "Toast",
         "rect": (800, 600, 1200, 700), "visible": True, "iconic": False},
        # حوار الحاسبة نفسه مملوك لها: جزء من الإجراء يبقى.
        {"id": 12, "pid": 555, "owner_id": 20, "class": "#32770",
         "rect": (350, 250, 650, 450), "visible": True, "iconic": False},
        # الهدف.
        {"id": 20, "pid": 555, "owner_id": 0, "class": "Calc",
         "rect": (200, 100, 900, 650), "visible": True, "iconic": False},
        # نافذة غريبة تحت الهدف لا تحجبه.
        {"id": 13, "pid": 777, "owner_id": 0, "class": "Other",
         "rect": (200, 100, 900, 650), "visible": True, "iconic": False},
    ]
    masks = foreign_window_masks(
        windows, 20, (200, 100, 900, 650), (0, 0, 1280, 720))
    assert masks == ((300.0, 200.0, 400.0, 220.0),
                     (800.0, 600.0, 100.0, 50.0))


def test_d373_undo_hotkey_announced():
    dialog = (Path(__file__).parent.parent
              / "ui" / "screenguide_dialog.py").read_text(encoding="utf-8")
    assert "Ctrl+Shift+F8" in dialog and "للتراجع" in dialog
    source = (Path(__file__).parent.parent
              / "screenguide" / "windows_source.py").read_text(
                  encoding="utf-8")
    assert "HOTKEY_UNDO = VK_F8" in source
    assert '_queue_raw(("undo",), control=True)' in source


# ------------------------------------------------------------------ D-374
def test_d374_audit_raw_line_and_history_have_no_paths(tmp_path, monkeypatch):
    from utils import audit

    monkeypatch.setattr(audit, "_current_user", lambda: "Admin")
    monkeypatch.setattr(audit, "_hostname", lambda: "LAPTOP-J9600CKH")
    old = {
        "user": "Admin", "host": "LAPTOP-J9600CKH",
        "job_dir": r"C:\Users\Admin\Documents\سارة التجريبية",
        "source_name": "سارة التجريبية.mp4",
        "outputs": [r"C:\Users\Admin\out.docx"],
        "error": "failed for Admin", "status": "completed",
        "app_version": "1.30.30",
    }
    (tmp_path / "audit.jsonl").write_text(
        json.dumps(old, ensure_ascii=False) + "\n", encoding="utf-8")
    record = audit.AuditRecord(
        source_name="سارة التجريبية.mp4",
        job_dir=r"C:\Users\Admin\Documents\job",
        outputs=[r"C:\Users\Admin\out.docx"], status="completed")
    audit._append_line(tmp_path, record.as_line())
    text = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    for leaked in ("Admin", "LAPTOP-J9600CKH", "سارة", r"C:\Users"):
        assert leaked not in text, text
    rows = [json.loads(line) for line in text.splitlines()]
    assert len(rows) == 2
    assert rows[1]["prev_hash"] == rows[0]["line_hash"]
