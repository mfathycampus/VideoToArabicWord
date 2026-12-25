"""حارس الوجوه fail-closed: كاشف غير متاح (None) != لا وجوه.

ثغرة fail-open وجدها فريق الجودة 2026-12-25: ``detect_faces`` يعيد
``None`` عند غياب نموذج YuNet/تعذّر الفحص، وكان ``_guard_faces``
يمرّر اللقطة كأنها صفر وجه فتصل كل المخرجات بلا فحص وجوه.
"""
from types import SimpleNamespace
from unittest.mock import patch

from core.pipeline_media import MediaStagesMixin


def _kf():
    return SimpleNamespace(sensitive=[])


def test_detector_unavailable_withholds(tmp_path):
    kf = _kf()
    with patch("video.faces.detect_faces", return_value=None), \
         patch("video.faces.meeting_grid_evidence",
               return_value={"grid": False}):
        ok, count = MediaStagesMixin._guard_faces(
            kf, tmp_path / "f.png", [], "")
    assert ok is False and count == 0 and kf.sensitive


def test_detector_unavailable_withholds_even_with_grid_evidence(tmp_path):
    kf = _kf()
    with patch("video.faces.detect_faces", return_value=None), \
         patch("video.faces.meeting_grid_evidence",
               return_value={"grid": True}):
        ok, count = MediaStagesMixin._guard_faces(
            kf, tmp_path / "f.png", [], "")
    assert ok is False and count == 0 and kf.sensitive


def test_no_faces_passes(tmp_path):
    kf = _kf()
    with patch("video.faces.detect_faces", return_value=[]), \
         patch("video.faces.meeting_grid_evidence",
               return_value={"grid": False}):
        ok, count = MediaStagesMixin._guard_faces(
            kf, tmp_path / "f.png", [], "")
    assert ok is True and count == 0 and not kf.sensitive
