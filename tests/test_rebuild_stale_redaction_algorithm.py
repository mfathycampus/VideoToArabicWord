"""تسرب T-03/T-15 على v1.30.25 رغم PR #129 — السبب الجذري والانحدار.

حيًّا 2026-12-25 21:10: إعادة بناء Perform أخرجت 17 لقطة فيها وجهان
في شبكة مشاركين واسم كامل في شريط أحمر واسم جزئي. آلية الفلتة:
مسار إعادة البناء لا يمرّ بمرحلة اللقطات أصلًا، وبوابته
(``figure_is_safe``) صدّقت أعلام ``privacy_scanned``/``redacted``
وبصمة بايتات خُتمت بخوارزمية أقدم من إصلاح الشبكة/الشريط — فلم يُعاد
فحص اللقطات القائمة أبدًا. وبالعكس حُبست خطوة Seven في حاسبة T-15
«شبكة اجتماع» بعلامة قديمة/سياق ناقص، وبقي أفاتار وجه صغير ظاهرًا.

العقد هنا: إثبات الفحص يحمل نسخة خوارزميته؛ القديم/الغائب باطل
fail-closed فيُعاد فحصه وتمويهه فعليًا عند إعادة البناء (آمنًا كان
أم محجوبًا)، وإن تعذّر الفحص توقّفت إعادة البناء بلا لمس المخرجات.
العينات اصطناعية بالكامل — لا اسم ولا وجه حقيقي.
"""
from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from config.schemas import (
    REDACTION_ALGORITHM_VERSION,
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
)
from document.privacy import figure_is_safe
from screenguide.privacy import ShotRedactor
from video.faces import meeting_grid_evidence


def _entry(image: Path, **overrides) -> dict:
    entry = {
        "image_id": 1, "timestamp": 4.0, "filename": image.name,
        "scene_id": 1, "change_score": 1.0, "width": 800, "height": 450,
        "selection_reason": "x", "ocr_text": "",
        "checksum": (hashlib.sha256(image.read_bytes()).hexdigest()[:16]
                     if image.is_file() else ""),
        "redacted": True, "sensitive": [], "privacy_scanned": True,
        "redaction_failed": False, "ocr_inconclusive": False,
        "redaction_algorithm": REDACTION_ALGORITHM_VERSION,
    }
    entry.update(overrides)
    return entry


def _plan() -> DocumentPlan:
    return DocumentPlan(
        title="دليل", sections=[DocumentSection(
            title="قسم", summary="ملخص", start_timestamp=0.0,
            blocks=[DocumentBlock(kind="figure", image_id=1,
                                  image_filename="shot.jpg",
                                  caption="لقطة", timestamp=4.0)])],
        total_figures_in=1, total_figures_out=1)


def _job(tmp_path: Path, entry: dict) -> Path:
    job = tmp_path / "job"
    (job / "keyframes").mkdir(parents=True)
    image = job / "keyframes" / "shot.jpg"
    Image.new("RGB", (800, 450), (30, 90, 160)).save(image, quality=90)
    entry = dict(entry, filename="shot.jpg")
    entry["checksum"] = hashlib.sha256(
        image.read_bytes()).hexdigest()[:16]
    (job / "keyframes.json").write_text(json.dumps(
        {"schema_version": "1.3", "keyframes": [entry]},
        ensure_ascii=False), encoding="utf-8")
    return job


def _repair(job: Path, scan) -> int:
    from core.pipeline import VideoToDocPipeline

    pipe = object.__new__(VideoToDocPipeline)
    pipe._run_ocr = scan
    return pipe._repair_keyframe_manifest_for_rebuild(
        _plan(), job, anonymize=True, withhold=True)


def _scan_clearing(keyframes, images_dir, _token, _emit):
    """فحص ناجح بالخوارزمية الحالية: يختم النسخة وبصمة ما بعد الطمس."""
    for kf in keyframes:
        kf.privacy_scanned = True
        kf.redacted = True
        kf.redaction_failed = False
        kf.ocr_inconclusive = False
        kf.sensitive = []
        kf.redaction_algorithm = REDACTION_ALGORITHM_VERSION
        kf.checksum = hashlib.sha256(
            (Path(images_dir) / kf.filename).read_bytes()
        ).hexdigest()[:16]


# ------------------------------------------------------------ البوابة
def test_figure_is_safe_rejects_stale_or_unstamped_proof(tmp_path):
    image = tmp_path / "shot.jpg"
    Image.new("RGB", (80, 45)).save(image)
    current = _entry(image)
    assert figure_is_safe(current, image, anonymize=True, withhold=True)
    for stale in ("3.0.0", "2.1.0", "", None):
        entry = dict(current, redaction_algorithm=stale)
        assert not figure_is_safe(
            entry, image, anonymize=True, withhold=True), stale
    unstamped = dict(current)
    unstamped.pop("redaction_algorithm")
    assert not figure_is_safe(
        unstamped, image, anonymize=True, withhold=True)


def test_keyframes_stage_algorithm_is_redaction_version():
    from core.pipeline import KEYFRAMES_ALGORITHM

    # مصدر واحد: رفع نسخة التمويه يُبطل كاش المرحلة وإثبات البيان معًا.
    assert KEYFRAMES_ALGORITHM == REDACTION_ALGORITHM_VERSION
    assert int(REDACTION_ALGORITHM_VERSION.split(".")[0]) >= 4


# ------------------------------------------------- إعادة بناء: إعادة فحص
def test_rebuild_rescans_stale_safe_entry_instead_of_trusting_it(tmp_path):
    """قلب تسرب T-03: «آمنة» بخوارزمية أمس تُعاد قراءتها لا تُصدَّق."""
    job = _job(tmp_path, _entry(
        tmp_path / "x.jpg", redaction_algorithm="3.0.0"))
    calls = []

    def scan(keyframes, images_dir, token, emit):
        calls.append([kf.filename for kf in keyframes])
        _scan_clearing(keyframes, images_dir, token, emit)

    assert _repair(job, scan) == 0
    assert calls == [["shot.jpg"]]
    saved = json.loads((job / "keyframes.json").read_text(
        encoding="utf-8"))["keyframes"][0]
    assert saved["redaction_algorithm"] == REDACTION_ALGORITHM_VERSION


def test_rebuild_rescans_stale_withheld_entry_seven_case(tmp_path):
    """حجب قديم كاذب (Seven) لا يُحبس للأبد: يُعاد فحصه فيُبرَّأ."""
    job = _job(tmp_path, _entry(
        tmp_path / "x.jpg", redaction_algorithm="",
        sensitive=["meeting_grid"]))
    assert _repair(job, _scan_clearing) == 0
    saved = json.loads((job / "keyframes.json").read_text(
        encoding="utf-8"))["keyframes"][0]
    assert saved["sensitive"] == []
    assert saved["redaction_algorithm"] == REDACTION_ALGORITHM_VERSION


def test_rebuild_current_withheld_entry_not_rescanned(tmp_path):
    """حساسية مثبتة بالخوارزمية الحالية: حجب وحده بلا إعادة فحص/توقف."""
    job = _job(tmp_path, _entry(
        tmp_path / "x.jpg", sensitive=["meeting_grid"]))

    def scan(*_args):
        raise AssertionError("لا إعادة فحص لإثبات حالي")

    assert _repair(job, scan) == 0


def test_rebuild_stale_entry_unprovable_scan_fails_closed(tmp_path):
    """تعذّر إعادة الفحص: غير مُثبتة — تتوقف إعادة البناء لا تتسرب."""
    job = _job(tmp_path, _entry(
        tmp_path / "x.jpg", redaction_algorithm="3.0.0"))
    assert _repair(job, lambda *_args: None) == 1


# ------------------------------------------------------------- T-15
def w(text, left, top, width=None, height=18):
    return {"text": text, "conf": 95.0, "line": (1, 1, int(top) // 40),
            "left": float(left), "top": float(top),
            "width": float(width or max(18, 11 * len(text))),
            "height": float(height)}


def test_calculator_seven_crop_without_memory_row_not_grid():
    """قصّ خطوة Seven: CE + شبكة أرقام بلا صف ذاكرة مقروء = حاسبة."""
    words = [w("CE", 260, 500, width=40, height=30), w("C", 820, 500)]
    for row, labels in enumerate((("7", "8", "9"), ("4", "5", "6"),
                                  ("1", "2", "3"), ("0", ".", "="))):
        for col, label in enumerate(labels):
            words.append(w(label, 260 + col * 560, 610 + row * 110,
                           width=40, height=30))
    evidence = meeting_grid_evidence(words)
    assert evidence["calculator_context"] is True, evidence
    assert evidence["grid"] is False, evidence
    assert evidence["initials"] == 0, evidence


def test_os_indicator_initials_are_not_participant_initials():
    words = [w("EN", 1700, 1030, width=30, height=18),
             w("PM", 1800, 1030, width=30, height=18),
             w("Report", 200, 200, width=90, height=22)]
    evidence = meeting_grid_evidence(words)
    assert evidence["initials"] == 0, evidence
    assert evidence["grid"] is False, evidence


def _png(size=(1920, 1080)) -> bytes:
    image = Image.new("RGB", size, (245, 245, 245))
    draw = ImageDraw.Draw(image)
    for x in range(100, 220, 10):  # خطوط: طمس لون صلب لا يغيّره
        draw.rectangle([x, 100, x + 5, 220], fill=(200, 30, 30))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _redactor(words, faces):
    text = " ".join(word["text"] for word in words)
    return ShotRedactor(
        ocr=lambda _path: (text, list(words)),
        face_detector=lambda _path: list(faces),
        qr_detector=lambda _path: [])


def test_small_avatar_face_with_ui_initials_blurred_not_withheld():
    """أفاتار صغير + أحرف واجهة صغيرة: يُطمسان وتبقى اللقطة (Seven)."""
    words = [w("CE", 130, 130, width=40, height=30),
             w("Report", 850, 980, width=90, height=20),
             w("Dashboard", 200, 400, width=130, height=22),
             w("Settings", 200, 500, width=110, height=22)]
    avatar = {"left": 1700, "top": 60, "width": 24, "height": 24}
    out, outcome = _redactor(words, [avatar]).redact_bytes(_png())
    assert outcome.ok, outcome
    assert out and outcome.faces == 1
    # منطقة الأحرف طُمست فعلًا لا بقيت حمراء كما في الأصل الاصطناعي.
    blurred = Image.open(io.BytesIO(out)).convert("RGB")
    assert blurred.getpixel((102, 145)) != (200, 30, 30)


def test_small_avatar_face_is_detected_at_upscale(tmp_path, monkeypatch):
    """وجه 20px على 1920: التكبير 2× يلتقطه وحدّ الحجم لا يسقطه."""
    import video.faces as faces_module

    image = tmp_path / "shot.png"
    Image.new("RGB", (1920, 1080), (240, 240, 240)).save(image)

    class FakeDetector:
        def setInputSize(self, size):  # noqa: N802 - واجهة OpenCV
            self.size = size

        def detect(self, view):
            # لا يرى الوجه إلا في عرض التكبير (3840): صندوق 40px هناك
            # = 20px في الأصل، دون حدّ 1.2٪ القديم (23px).
            if view.shape[1] == 3840:
                return None, [[3400.0, 120.0, 40.0, 40.0]]
            return None, None

    monkeypatch.setattr(faces_module, "_detector", lambda: FakeDetector())
    boxes = faces_module.detect_faces(image)
    assert boxes == [{"left": 1700, "top": 60, "width": 20, "height": 20}]
