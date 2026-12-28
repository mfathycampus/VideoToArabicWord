"""تركيب C يعدّل اللقطة في مكانها: بيان البصمات يجب أن يتبع البايتات.

PR #141 (CI ubuntu Python 3.12 وحده يشغّل بوابات القبول): لقطة
«Water Cycle» أطلقت إشارة حساسة كاذبة (اسم شخص) فطمسها تركيب C
في مكانها وحدّث بصمة كائنها فقط، وبقي ``keyframes.json`` ببصمة
ما قبل الطمس. بوابة التصدير حجبتها لعدم تطابق البصمة وتطهير
D-258 حذف ملفها، بينما الخطة عدّتها شكلًا خارجًا:
``total_figures_out=5`` ولقطات docx أربع + الشعار، فسقطت
``has_embedded_images`` في كل مستند مصفوفة.
"""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from config.schemas import REDACTION_ALGORITHM_VERSION
from core.pipeline_outputs import persist_masked_frame_manifest
from document.privacy import figure_is_safe, load_keyframe_manifest


def _job(tmp_path, *, masked_bytes=b"masked-frame-bytes"):
    images = tmp_path / "keyframes"
    images.mkdir()
    frame = images / "0002_00-00-07-680.jpg"
    frame.write_bytes(masked_bytes)
    stale = hashlib.sha256(b"original-frame-bytes").hexdigest()[:16]
    entry = {
        "filename": frame.name,
        "checksum": stale,
        "privacy_scanned": True,
        "redacted": True,
        "redaction_algorithm": REDACTION_ALGORITHM_VERSION,
        "sensitive": [],
        "redaction_failed": False,
        "ocr_inconclusive": False,
        "redactions": {},
        "purged_unproven": True,
    }
    (tmp_path / "keyframes.json").write_text(
        json.dumps({"schema_version": "1.3", "keyframes": [entry]}),
        encoding="utf-8")
    kf = SimpleNamespace(
        filename=frame.name,
        checksum=hashlib.sha256(masked_bytes).hexdigest()[:16],
        redactions={"composite_c": 3},
        privacy_scanned=True,
        redacted=True,
        redaction_algorithm=REDACTION_ALGORITHM_VERSION,
        sensitive=[],
        redaction_failed=False,
        ocr_inconclusive=False,
    )
    return images, frame, kf


def test_masked_frame_is_withheld_until_manifest_follows_bytes(tmp_path):
    images, frame, kf = _job(tmp_path)
    manifest = load_keyframe_manifest(tmp_path)
    assert not figure_is_safe(
        manifest[frame.name], frame, anonymize=True, withhold=True)

    assert persist_masked_frame_manifest(images, [kf]) == 1

    manifest = load_keyframe_manifest(tmp_path)
    assert figure_is_safe(
        manifest[frame.name], frame, anonymize=True, withhold=True)
    assert manifest[frame.name]["checksum"] == kf.checksum
    assert manifest[frame.name]["redactions"] == {"composite_c": 3}
    assert manifest[frame.name]["purged_unproven"] is False


def test_sensitive_or_failed_frame_never_gets_manifest_proof(tmp_path):
    images, frame, kf = _job(tmp_path)
    kf.sensitive = ["masking_gate"]
    assert persist_masked_frame_manifest(images, [kf]) == 0
    manifest = load_keyframe_manifest(tmp_path)
    assert not figure_is_safe(
        manifest[frame.name], frame, anonymize=True, withhold=True)


def test_missing_manifest_invents_no_proof(tmp_path):
    images = tmp_path / "keyframes"
    images.mkdir()
    kf = SimpleNamespace(filename="x.jpg", checksum="0" * 16,
                         sensitive=[], redaction_failed=False)
    assert persist_masked_frame_manifest(images, [kf]) == 0
    assert not (tmp_path / "keyframes.json").exists()
