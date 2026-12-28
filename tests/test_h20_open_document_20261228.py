"""H20 (2026-12-28، جهاز البيت v1.30.35): «فتح المستند» في الرئيسية
معطّل بلا تفسير رغم اكتمالات قديمة — FAIL exit2 بمراجعة مستقلة.

السبب الجذري قبل الإصلاح: الزر يُفعَّل فقط داخل الجلسة عند اكتمال
مهمة (``on_completed``/الدفعات الليلية/الدمج/إعادة البناء) ويبدأ
معطّلًا عند كل فتح، ولا أحد يستعيده من المهام السابقة ولا يفسّر
تعطيله. معيار القبول: عند الفتح يُفعَّل لآخر مستند مكتمل فعليًا
موجود في مجلد الحفظ (ويُسمّى ظاهرًا)، أو يبقى معطّلًا مع تفسير
ظاهر صريح بجانبه وتلميح — لا تعطيل صامت أبدًا.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from config.settings import AppConfig  # noqa: E402


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


def _job(output_dir: Path, name: str, *, status: str = "completed",
         updated_at: str = "2026-12-28T05:40:00+03:00",
         document: str | None = "doc.docx", doc_bytes: bytes = b"PK\x03\x04x",
         artifacts_document: str | None = None) -> Path:
    job_dir = output_dir / name
    job_dir.mkdir(parents=True)
    state = {"status": status, "stage": "document", "progress": 100.0,
             "video_path": str(output_dir / f"{name}.mp4"),
             "updated_at": updated_at}
    if artifacts_document is not None:
        state["artifacts"] = {"document": {"filename": artifacts_document}}
    (job_dir / "job_state.json").write_text(
        json.dumps(state), encoding="utf-8")
    if document is not None:
        (job_dir / document).write_bytes(doc_bytes)
    return job_dir


def _window(app, tmp_path, output_dir: Path):
    from ui.main_window import MainWindow

    config = AppConfig()
    config.application.output_dir = output_dir
    config.recording.output_dir = tmp_path / "recordings"
    win = MainWindow(config, tmp_path / "config.json")
    win.dashboard.wait()
    app.processEvents()
    return win


@pytest.fixture
def make_window(app, tmp_path):
    windows = []

    def make(output_dir: Path):
        win = _window(app, tmp_path, output_dir)
        windows.append(win)
        return win

    yield make
    for win in windows:
        win.dashboard.wait()
        win.close()


# ── قبول H20 ──────────────────────────────────────────────────────────
def test_restart_enables_open_for_latest_completed_document(
        make_window, tmp_path):
    """إعادة فتح البرنامج بعد اكتمالات قديمة: الزر مفعّل لآخرها."""
    out = tmp_path / "out"
    _job(out, "old", updated_at="2026-12-27T10:00:00+03:00",
         document="old.docx")
    _job(out, "new", updated_at="2026-12-28T05:40:00+03:00",
         document="new.docx")
    win = make_window(out)
    assert win.open_button.isEnabled()
    assert win.result_path == out / "new" / "new.docx"
    # المستند المقصود مسمّى ظاهرًا لا مفاجأة عند الضغط.
    assert "new.docx" in win.open_hint_label.text()
    assert "new.docx" in win.open_button.toolTip()


def test_no_completed_document_disables_with_visible_reason(
        make_window, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    win = make_window(out)
    assert not win.open_button.isEnabled()
    assert win.open_hint_label.isVisibleTo(win) or win.open_hint_label.text()
    assert "لا مستند مكتمل" in win.open_hint_label.text()
    assert "لا مستند مكتمل" in win.open_button.toolTip()


# ── خصم مستقل ─────────────────────────────────────────────────────────
def test_deleted_latest_falls_back_to_older_completed(
        make_window, tmp_path):
    out = tmp_path / "out"
    _job(out, "old", updated_at="2026-12-27T10:00:00+03:00",
         document="old.docx")
    _job(out, "new", updated_at="2026-12-28T05:40:00+03:00",
         document=None)  # مستنده حُذف/نُقل
    win = make_window(out)
    assert win.open_button.isEnabled()
    assert win.result_path == out / "old" / "old.docx"


def test_all_documents_deleted_disables_with_reason(make_window, tmp_path):
    out = tmp_path / "out"
    _job(out, "gone", document=None)
    win = make_window(out)
    assert not win.open_button.isEnabled()
    assert "لا مستند مكتمل" in win.open_hint_label.text()


def test_very_old_completed_document_still_opens(make_window, tmp_path):
    out = tmp_path / "out"
    _job(out, "ancient", updated_at="2020-01-01T00:00:00+03:00",
         document="ancient.docx")
    win = make_window(out)
    assert win.open_button.isEnabled()
    assert win.result_path == out / "ancient" / "ancient.docx"


def test_newer_failed_or_cancelled_partial_is_not_the_document(
        make_window, tmp_path):
    """docx جزئي لمهمة فاشلة/ملغاة أحدث لا يحجب آخر مكتمل حقيقي."""
    out = tmp_path / "out"
    _job(out, "done", updated_at="2026-12-27T10:00:00+03:00",
         document="done.docx")
    _job(out, "failed", status="failed",
         updated_at="2026-12-28T06:00:00+03:00", document="partial.docx")
    _job(out, "cancelled", status="cancelled",
         updated_at="2026-12-28T06:30:00+03:00", document="partial2.docx")
    win = make_window(out)
    assert win.open_button.isEnabled()
    assert win.result_path == out / "done" / "done.docx"


def test_zero_byte_latest_document_falls_back(make_window, tmp_path):
    out = tmp_path / "out"
    _job(out, "old", updated_at="2026-12-27T10:00:00+03:00",
         document="old.docx")
    _job(out, "new", updated_at="2026-12-28T05:40:00+03:00",
         document="empty.docx", doc_bytes=b"")
    win = make_window(out)
    assert win.result_path == out / "old" / "old.docx"


def test_corrupt_newest_state_falls_back(make_window, tmp_path):
    out = tmp_path / "out"
    _job(out, "old", updated_at="2026-12-27T10:00:00+03:00",
         document="old.docx")
    bad = out / "bad"
    bad.mkdir()
    (bad / "job_state.json").write_text("{تالف", encoding="utf-8")
    (bad / "bad.docx").write_bytes(b"PKx")
    win = make_window(out)
    assert win.result_path == out / "old" / "old.docx"


def test_artifact_path_escaping_job_dir_is_not_opened(
        make_window, tmp_path):
    """filename في الحالة يشير خارج مجلد المهمة: لا يُفتح."""
    out = tmp_path / "out"
    (tmp_path / "outside.docx").write_bytes(b"PKx")
    _job(out, "evil", document=None,
         artifacts_document="../../outside.docx")
    win = make_window(out)
    assert not win.open_button.isEnabled()
    assert win.result_path is None
    assert "لا مستند مكتمل" in win.open_hint_label.text()


def test_missing_output_dir_disables_with_reason_no_crash(
        make_window, tmp_path):
    win = make_window(tmp_path / "does-not-exist")
    assert not win.open_button.isEnabled()
    assert "لا مستند مكتمل" in win.open_hint_label.text()


def test_switching_output_dir_refreshes_button(
        make_window, tmp_path, monkeypatch):
    """تبديل مجلد الحفظ: لا يبقى مستند المجلد القديم ولا تعطيل صامت."""
    out_a = tmp_path / "a"
    _job(out_a, "job-a", document="a.docx")
    out_b = tmp_path / "b"
    out_b.mkdir()
    win = make_window(out_a)
    assert win.result_path == out_a / "job-a" / "a.docx"

    from ui import main_window
    monkeypatch.setattr(main_window.file_dialogs, "existing_directory",
                        lambda *a, **k: str(out_b))
    win.choose_output_dir()
    assert not win.open_button.isEnabled()
    assert win.result_path is None
    assert "لا مستند مكتمل" in win.open_hint_label.text()

    _job(out_b, "job-b", document="b.docx")
    monkeypatch.setattr(main_window.file_dialogs, "existing_directory",
                        lambda *a, **k: str(out_a))
    win.choose_output_dir()
    assert win.open_button.isEnabled()
    assert win.result_path == out_a / "job-a" / "a.docx"


def test_running_disables_with_reason_then_reset_restores(
        make_window, tmp_path):
    """بدء مهمة جديدة ثم فشلها/إلغاؤها لا يضيّع مستند الاكتمال السابق."""
    out = tmp_path / "out"
    _job(out, "done", document="done.docx")
    win = make_window(out)
    assert win.open_button.isEnabled()
    win._set_running(True)
    assert not win.open_button.isEnabled()
    assert "جارية" in win.open_hint_label.text()
    win._reset_buttons()
    assert win.open_button.isEnabled()
    assert win.result_path == out / "done" / "done.docx"


def test_result_deleted_mid_session_falls_back_or_explains(
        make_window, tmp_path):
    out = tmp_path / "out"
    _job(out, "old", updated_at="2026-12-27T10:00:00+03:00",
         document="old.docx")
    _job(out, "new", updated_at="2026-12-28T05:40:00+03:00",
         document="new.docx")
    win = make_window(out)
    assert win.result_path == out / "new" / "new.docx"
    (out / "new" / "new.docx").unlink()
    win._refresh_open_button()
    assert win.open_button.isEnabled()
    assert win.result_path == out / "old" / "old.docx"
    (out / "old" / "old.docx").unlink()
    win._refresh_open_button()
    assert not win.open_button.isEnabled()
    assert "لم يعد موجودًا" in win.open_hint_label.text()


def test_latest_completed_guide_document_opens(make_window, tmp_path):
    """دليل «سجّلني» المكتمل الأحدث مستند مكتمل فعليًا أيضًا."""
    from screenguide.guide import GUIDES_FOLDER

    out = tmp_path / "out"
    _job(out, "done", updated_at="2026-12-27T10:00:00+03:00",
         document="done.docx")
    guide = out / GUIDES_FOLDER / "guide1"
    guide.mkdir(parents=True)
    (guide / "guide.json").write_text(
        json.dumps({"title": "دليل", "journeys": [{}]}), encoding="utf-8")
    (guide / "guide.docx").write_bytes(b"PKx")
    win = make_window(out)
    assert win.open_button.isEnabled()
    assert win.result_path == guide / "guide.docx"


def test_jobs_dialog_explains_disabled_open(app, tmp_path):
    """حوار المهام السابقة: مهمة بلا مستند سبب تعطيلها ظاهر."""
    from ui.jobs_dialog import JobsDialog

    out = tmp_path / "out"
    _job(out, "failed", status="failed", document=None)
    dialog = JobsDialog(out)
    try:
        assert not dialog.open_button.isEnabled()
        assert "لا مستند" in dialog.detail.text()
        assert "لا مستند" in dialog.open_button.toolTip()
    finally:
        dialog.close()


def test_missing_latest_returning_reclaims_button(make_window, tmp_path):
    """سقط لبديل أقدم عند الحذف؛ عودة الأحدث لمكانه تعيده مقصودًا."""
    out = tmp_path / "out"
    _job(out, "old", updated_at="2026-12-27T10:00:00+03:00",
         document="old.docx")
    _job(out, "new", updated_at="2026-12-28T05:40:00+03:00",
         document="new.docx")
    win = make_window(out)
    (out / "new" / "new.docx").unlink()
    win._refresh_open_button()
    assert win.result_path == out / "old" / "old.docx"
    (out / "new" / "new.docx").write_bytes(b"PKx")
    win._refresh_open_button()
    assert win.result_path == out / "new" / "new.docx"
    assert "new.docx" in win.open_hint_label.text()
