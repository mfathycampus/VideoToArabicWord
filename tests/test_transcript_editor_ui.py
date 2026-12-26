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


def test_replace_all_is_a_draft_until_explicit_save(app, tmp_path):
    # D-266 حيًّا: الاستبدال كان يُحفظ تلقائيًا وزر «حفظ» معطّلًا.
    job = _job(tmp_path)
    editor = _editor(job)
    editor.table.item(0, 1).setText("مرحبا")
    editor.find_edit.setText("باور سكول")
    editor.replace_edit.setText("PowerSchool")
    editor.replace_all()
    assert "استُبدل في 2" in editor.status.text()
    assert "لم يُحفظ بعد" in editor.status.text()
    assert editor.save_button.isEnabled()
    # القرص لم يُمسّ قبل الحفظ الصريح.
    assert [row.text for row in te.load_segments(job.job_dir)][1] != \
        "نفتح PowerSchool ثم الدرجات"
    assert editor.save() == 3
    texts = [row.text for row in te.load_segments(job.job_dir)]
    assert texts == ["مرحبا", "نفتح PowerSchool ثم الدرجات", "PowerSchool مرة أخرى"]


def test_filter_status_shows_result_count(app, tmp_path):
    editor = _editor(_job(tmp_path))
    editor.filter_edit.setText("باور")
    assert "نتائج البحث: 2 من 3" in editor.status.text()


def test_revert_is_a_draft_until_explicit_save(app, tmp_path, monkeypatch):
    job = _job(tmp_path)
    te.apply_edits(job.job_dir, {2: "نفتح PowerSchool"})
    editor = _editor(job)
    monkeypatch.setattr("ui.transcript_editor.arabic_question",
                        lambda *a, **k: True)
    editor.revert()
    assert editor.table.item(1, 1).text() != "نفتح PowerSchool"
    assert editor.save_button.isEnabled()
    # المحفوظ لم يتغيّر قبل «حفظ».
    assert te.load_segments(job.job_dir)[1].text == "نفتح PowerSchool"
    editor.save()
    assert te.load_segments(job.job_dir)[1].text != "نفتح PowerSchool"
    assert not any(row.edited for row in te.load_segments(job.job_dir))


def test_arabic_dialog_buttons_have_no_english(app, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox

    from ui.dialogs import arabic_question

    seen = {}

    def fake_exec(box):
        seen["buttons"] = [b.text() for b in box.buttons()]
        next(b for b in box.buttons() if b.text() == "نعم، تراجع").click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    assert arabic_question(None, "تراجع", "متابعة؟",
                           yes="نعم، تراجع", no="لا") is True
    assert set(seen["buttons"]) == {"نعم، تراجع", "لا"}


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
