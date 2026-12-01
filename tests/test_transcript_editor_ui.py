"""نافذة تصحيح التفريغ — تُبنى فعليًّا بلا شاشة (offscreen)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from core import transcript_edit as te  # noqa: E402
from tests.test_transcript_edit import _job  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _editor(job, **kwargs):
    from ui.transcript_editor import TranscriptEditor

    return TranscriptEditor(job.job_dir, **kwargs)


def test_rows_show_time_text_and_the_edited_mark(app, tmp_path):
    job = _job(tmp_path)
    te.apply_edits(job.job_dir, {2: "نفتح PowerSchool"})
    editor = _editor(job)
    assert editor.table.rowCount() == 3
    assert editor.table.item(1, 0).text() == "0:04"
    assert editor.table.item(1, 1).text() == "نفتح PowerSchool"
    assert editor.table.item(1, 2).text() == "✎" and editor.table.item(0, 2).text() == ""
    assert editor.revert_button.isEnabled() and not editor.save_button.isEnabled()


def test_editing_a_cell_is_pending_until_saved(app, tmp_path):
    job = _job(tmp_path)
    editor = _editor(job)
    editor.table.item(0, 1).setText("السلام عليكم ورحمة الله")
    assert editor.pending_edits() == {1: "السلام عليكم ورحمة الله"}
    assert editor.save_button.isEnabled() and "لم تُحفظ: 1" in editor.status.text()
    assert editor.save() == 1
    assert editor.pending_edits() == {}
    assert te.load_segments(job.job_dir)[0].text == "السلام عليكم ورحمة الله"


def test_filter_hides_rows_without_the_text(app, tmp_path):
    editor = _editor(_job(tmp_path))
    editor.filter_edit.setText("باور")
    hidden = [editor.table.isRowHidden(i) for i in range(3)]
    assert hidden == [True, False, False]
    editor.filter_edit.setText("")
    assert not any(editor.table.isRowHidden(i) for i in range(3))


def test_replace_all_saves_pending_edits_first(app, tmp_path):
    job = _job(tmp_path)
    editor = _editor(job)
    editor.table.item(0, 1).setText("مرحبا")
    editor.find_edit.setText("باور سكول")
    editor.replace_edit.setText("PowerSchool")
    editor.replace_all()
    texts = [row.text for row in te.load_segments(job.job_dir)]
    assert texts == ["مرحبا", "نفتح PowerSchool ثم الدرجات", "PowerSchool مرة أخرى"]
    assert "استُبدل في 2" in editor.status.text()


def test_save_and_rebuild_calls_back_after_saving(app, tmp_path):
    job = _job(tmp_path)
    calls = []
    editor = _editor(job, on_rebuild=lambda: calls.append(
        te.load_segments(job.job_dir)[0].text))
    editor.table.item(0, 1).setText("نص محفوظ قبل البناء")
    editor.save_and_rebuild()
    assert calls == ["نص محفوظ قبل البناء"]


def test_missing_source_disables_listening_and_rebuilding(app, tmp_path):
    from pathlib import Path

    job = _job(tmp_path)
    Path(job.state.video_path).unlink()
    editor = _editor(job, on_rebuild=lambda: None)
    assert not editor.play_button.isEnabled()
    assert not editor.rebuild_button.isEnabled()
    assert "لم يعد في مكانه" in editor.status.text()


def test_clock_formats_hours_only_when_needed():
    from ui.transcript_editor import clock

    assert clock(65) == "1:05" and clock(3725) == "1:02:05" and clock(-3) == "0:00"


def test_jobs_dialog_offers_the_editor_for_jobs_with_a_transcript(app, tmp_path):
    from ui.jobs_dialog import JobsDialog

    out = tmp_path / "out"
    _job(out)                                        # ‏out/job فيها تفريغ
    dialog = JobsDialog(out)
    assert dialog.jobs and dialog.jobs[0].can_edit_transcript
    assert dialog.edit_button.isEnabled()
