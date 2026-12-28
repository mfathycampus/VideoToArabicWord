"""قبول D-404: مراجعة بشرية قبل التصدير (تركيب C، 2026-12-28).

الطريق الطبيعي Scribe/Tango: تمويه متعدد الطبقات ثم مراجعة
بشرية للقطات المموّهة بتأكيد صريح قبل أي مخرج؛ الرفض أو
تعذر المراجعة في المسار التفاعلي = لا تصدير (fail-closed).
التشغيل غير التفاعلي (دفعات/ليلي) لا يدّعي مراجعة: ملاحظة
خطة صريحة. حد قتل: تسريب بعد المراجعة >0.
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def _frame(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    Image.new("RGB", (320, 180), "white").save(path)
    return path


def _kf(filename, **kw):
    base = dict(filename=filename, sensitive=[], redaction_failed=False,
                ocr_inconclusive=False, redactions={"name": 1})
    base.update(kw)
    return SimpleNamespace(**base)


# --- حوار المراجعة: تأكيد صريح لا زر جاهز ---

def test_dialog_confirm_disabled_until_explicit_checkbox(qapp, tmp_path):
    from ui.masking_review_dialog import MaskingReviewDialog

    frames = [_frame(tmp_path, "a.png"), _frame(tmp_path, "b.png")]
    dialog = MaskingReviewDialog(frames, {"masked_lines": 3, "withheld": 1})
    assert dialog.frame_count == 2
    assert not dialog.confirm_button.isEnabled()
    dialog.reviewed_checkbox.setChecked(True)
    assert dialog.confirm_button.isEnabled()
    dialog.reviewed_checkbox.setChecked(False)
    assert not dialog.confirm_button.isEnabled()


def test_dialog_reject_is_default_and_no_frames_no_confirm(qapp):
    from ui.masking_review_dialog import MaskingReviewDialog

    dialog = MaskingReviewDialog([], {"masked_lines": 0, "withheld": 0})
    assert dialog.frame_count == 0
    dialog.reviewed_checkbox.setChecked(True)
    assert not dialog.confirm_button.isEnabled()


# --- بوابة النواة: رفض/تعذر = لا مخرج، والمحجوب لا يُعرض ---

def _mixin(callback):
    from core.pipeline_outputs import OutputsMixin

    obj = OutputsMixin.__new__(OutputsMixin)
    obj.masking_review_callback = callback
    obj._plan_notes = []
    return obj


def test_review_rejection_blocks_export(tmp_path):
    from core.exceptions import MaskingGateError

    _frame(tmp_path, "a.png")
    obj = _mixin(lambda paths, summary: False)
    with pytest.raises(MaskingGateError):
        obj._require_masking_review([_kf("a.png")], tmp_path)


def test_review_callback_error_blocks_export(tmp_path):
    from core.exceptions import MaskingGateError

    _frame(tmp_path, "a.png")

    def boom(paths, summary):
        raise RuntimeError("dialog failed")

    with pytest.raises(MaskingGateError):
        _mixin(boom)._require_masking_review([_kf("a.png")], tmp_path)


def test_review_receives_only_exportable_frames(tmp_path):
    _frame(tmp_path, "a.png")
    _frame(tmp_path, "b.png")
    seen = {}

    def approve(paths, summary):
        seen["paths"] = [Path(p).name for p in paths]
        seen["summary"] = summary
        return True

    obj = _mixin(approve)
    frames = [
        _kf("a.png", redactions={"composite_c": 2}),
        _kf("b.png", sensitive=["masking_gate"]),
        _kf("c.png", redaction_failed=True),
    ]
    assert obj._require_masking_review(frames, tmp_path) is True
    assert seen["paths"] == ["a.png"]
    assert seen["summary"]["masked_lines"] == 2
    assert seen["summary"]["withheld"] == 2


def test_no_callback_declares_unreviewed_not_silent(tmp_path):
    # default-deny Q10: بلا مراجعة بشرية لا يخرج مخرج أصلًا
    _frame(tmp_path, "a.png")
    obj = _mixin(None)
    from core.exceptions import MaskingGateError

    with pytest.raises(MaskingGateError):
        obj._require_masking_review([_kf("a.png")], tmp_path)


def test_no_exportable_frames_needs_no_review(tmp_path):
    obj = _mixin(lambda paths, summary: False)
    assert obj._require_masking_review(
        [_kf("b.png", sensitive=["masking_gate"])], tmp_path) is True


# --- العامل: طلب مراجعة عبر إشارة وانتظار قرار الواجهة ---

def test_worker_review_roundtrip(qapp, tmp_path):
    from ui.worker import PipelineWorker
    from utils.cancellation import CancellationToken

    frame = _frame(tmp_path, "a.png")
    pipeline = SimpleNamespace()
    worker = PipelineWorker(pipeline, Path("v.mp4"), CancellationToken())
    worker._install_masking_review()
    seen = []

    def decide(paths, summary, holder):
        seen.append(([str(p) for p in paths], summary))
        holder["approved"] = True
        holder["event"].set()

    worker.masking_review_requested.connect(decide)
    assert pipeline.masking_review_callback(
        [frame], {"masked_lines": 1, "withheld": 0}) is True
    assert seen and seen[0][0] == [str(frame)]


def test_worker_review_cancelled_returns_false(qapp, tmp_path):
    from ui.worker import PipelineWorker
    from utils.cancellation import CancellationToken

    token = CancellationToken()
    token.cancel()
    pipeline = SimpleNamespace()
    worker = PipelineWorker(pipeline, Path("v.mp4"), token)
    worker._install_masking_review()
    # لا متصل بالإشارة: الإلغاء وحده يفك الانتظار رفضًا لا تعليقًا
    assert pipeline.masking_review_callback(
        [_frame(tmp_path, "a.png")], {}) is False
