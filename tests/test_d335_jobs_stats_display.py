"""D-335: عرض المهام/الإحصاءات — مرحلة وخطأ عربيان، تحديث يحفظ الاختيار
ويُعلن وقته، وأعمدة لا تقصّ «آخر تحديث»."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def app():
    pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)
    from PyQt6.QtWidgets import QApplication
    yield QApplication.instance() or QApplication([])


def _job(root, name, stage="transcription", updated="2026-12-27T00:54:00+03:00",
         error="MediaValidationError: الملف غير صالح"):
    d = root / name
    d.mkdir(parents=True)
    (d / "job_state.json").write_text(json.dumps({
        "status": "failed", "stage": stage, "progress": 20,
        "video_path": str(root / "src.mp4"), "updated_at": updated,
        "last_error": error,
    }, ensure_ascii=False), encoding="utf-8")
    return d


def test_stage_and_error_labels_are_arabic(tmp_path):
    from core.job_registry import read_job
    job = read_job(_job(tmp_path, "مهمة-أ"))
    assert job.stage_label == "التفريغ الصوتي"
    assert job.last_error_label == "الملف غير صالح"
    job2 = read_job(_job(tmp_path, "مهمة-ب", stage="validation",
                         error="ValueError: قيمة خاطئة"))
    assert job2.stage_label == "فحص الملف"
    assert job2.last_error_label == "قيمة خاطئة"


def test_refresh_preserves_selection_and_announces(app, tmp_path):
    from PyQt6.QtWidgets import QHeaderView

    from ui.jobs_dialog import JobsDialog
    _job(tmp_path, "أحدث", updated="2026-12-27T01:00:00+03:00")
    _job(tmp_path, "أقدم", updated="2026-12-27T00:00:00+03:00")
    dlg = JobsDialog(tmp_path)
    assert dlg.table.item(0, 2).text() == "التفريغ الصوتي"
    assert "MediaValidationError" not in dlg.detail.text()
    dlg.table.setCurrentCell(1, 0)
    chosen = dlg.selected().job_dir
    dlg.refresh()
    assert dlg.selected().job_dir == chosen
    assert "حُدّثت" in dlg.refresh_label.text()
    header = dlg.table.horizontalHeader()
    assert header.sectionResizeMode(4) == QHeaderView.ResizeMode.ResizeToContents
    dlg.close()


def test_dashboard_refresh_shows_update_time(app):
    from core.stats import UsageStats
    from ui.dashboard import StatsDashboard
    board = StatsDashboard(lambda: UsageStats())
    board.refresh()
    board.wait()
    app.processEvents()
    assert "آخر تحديث" in board.subtitle.text()
    board.close()
