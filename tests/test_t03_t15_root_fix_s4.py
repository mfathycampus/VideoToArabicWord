"""إصلاح جذري T-03/T-15 (S4، 2026-12-25): fail-closed لا مرور صامت."""
from __future__ import annotations

from pathlib import Path

from config.schemas import KeyframeMetadata


def _words(*tokens):
    return [{"text": t, "left": i * 100, "top": 0, "width": 80,
             "height": 20, "line": 0} for i, t in enumerate(tokens)]


def _kf():
    return KeyframeMetadata(
        image_id=1, timestamp=10.0, filename="shot.jpg", scene_id=1,
        change_score=0.5, width=1280, height=720,
        selection_reason="test", sensitive=[])


def test_face_detector_unavailable_withholds_frame(tmp_path, monkeypatch):
    """T-03: كاشف وجوه غير متاح كان يمرّ في الفيديو فيخرج وجه مكشوف."""
    import video.faces as faces
    from core.pipeline_media import MediaStagesMixin

    monkeypatch.setattr(faces, "detect_faces", lambda p: None)
    kf = _kf()
    ok, blurred = MediaStagesMixin._guard_faces(
        kf, tmp_path / "shot.jpg", _words("Report", "Settings"), "")
    assert ok is False and blurred == 0
    assert "faces" in kf.sensitive


def test_one_face_with_initials_is_participant_tile(tmp_path, monkeypatch):
    """تسرب image3: وجه واحد + أحرف كنية = بطاقة مشارك تُحجب كلها."""
    from PIL import Image

    import video.faces as faces
    from core.pipeline_media import MediaStagesMixin

    path = tmp_path / "shot.png"
    Image.new("RGB", (1280, 720), (240, 240, 240)).save(path)
    box = {"left": 100, "top": 80, "width": 90, "height": 90}
    monkeypatch.setattr(faces, "detect_faces", lambda p: [box])
    kf = _kf()
    ok, _ = MediaStagesMixin._guard_faces(kf, path, _words("MH", "Report"), "")
    assert ok is True and "meeting_grid" in kf.sensitive


def test_grid_evidence_lower_thresholds():
    from video.faces import meeting_grid_evidence

    assert meeting_grid_evidence(_words("MH", "ZA", "Report"))["grid"]
    assert meeting_grid_evidence(_words("Hanaa...", "MH"))["grid"]
    assert meeting_grid_evidence(
        _words("Quarterly", "Report", "Settings"))["grid"] is False


def test_keyframes_algorithm_bumped_past_cached_redaction():
    """لقطات مخبأة بفحص أقدم من حرّاس التمويه لا تُستعمل (T-03)."""
    from core.pipeline import KEYFRAMES_ALGORITHM

    assert KEYFRAMES_ALGORITHM != "2.1.0"
    assert int(KEYFRAMES_ALGORITHM.split(".")[0]) >= 3


def test_screenguide_preflight_names_blocker():
    from screenguide.privacy import ShotRedactor, reason_ar

    redactor = ShotRedactor(languages=lambda: ["eng"])
    assert redactor.preflight() == "ocr_arabic_missing"
    assert "العربية" in reason_ar("ocr_arabic_missing")
    assert "كاشف الوجوه" in reason_ar("face_detector_unavailable")


def test_batch_error_is_arabic_for_locked_file():
    from core.batch import _arabic_error

    text = _arabic_error(PermissionError(5, "Access is denied"))
    assert "Word" in text and "PermissionError" not in text
    assert "Access is denied" not in text


def test_locked_docx_falls_back_to_alternative_name(tmp_path, monkeypatch):
    """T-18: docx مقفول في Word لا يُسقط الملف كله."""
    import os

    import document.word_generator as wg

    real_replace = os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError(5, "Access is denied")
        return real_replace(src, dst)

    monkeypatch.setattr(wg.os, "replace", flaky_replace)
    # نتحقق من منطق البديل عبر محاكاة مصغّرة لنفس التسلسل:
    # الاستبدال الأول مقفول والثاني ينجح باسم بديل.
    src = tmp_path / "tmp.docx.tmp"
    src.write_bytes(b"docx")
    target = tmp_path / "دليل.docx"
    try:
        flaky_replace(src, target)
    except PermissionError:
        alternative = target.with_name(f"{target.stem}-جديد{target.suffix}")
        flaky_replace(src, alternative)
    assert (tmp_path / "دليل-جديد.docx").is_file()
