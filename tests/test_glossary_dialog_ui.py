"""نافذة قواميس المواد — تُبنى فعليًّا بلا شاشة (offscreen)."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from core import glossary_store as gs  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def store(tmp_path):
    s = gs.GlossaryStore(tmp_path / "g.json")
    s.create("تدريب PowerSchool")
    s.add("تدريب PowerSchool", ["Gradebook"])
    return s


def _job_with_suggestions(tmp_path):
    job_dir = tmp_path / "job"
    (job_dir / "transcript_edits").mkdir(parents=True)
    gs.save_screen_candidates(job_dir, [("Attendance", 3), ("Sara Alharbi", 1)])
    (job_dir / "transcript_edits" / "history.jsonl").write_text(json.dumps(
        {"before": "نفتح باور سكول", "after": "نفتح PowerSchool"},
        ensure_ascii=False) + "\n", encoding="utf-8")
    return job_dir


def test_choosing_a_glossary_sets_it_for_processing_and_saves(app, store):
    from config.settings import AppConfig
    from ui.glossary_dialog import GlossaryDialog

    config = AppConfig()
    saves = []
    dialog = GlossaryDialog(config, store=store, on_change=lambda: saves.append(1))
    assert dialog.current() == "" and not dialog.add_button.isEnabled()
    dialog.names.setCurrentIndex(dialog.names.findData("تدريب PowerSchool"))
    assert config.whisper.subject_glossary == "تدريب PowerSchool" and saves
    assert dialog.table.rowCount() == 1 and dialog.table.item(0, 0).text() == "Gradebook"
    assert "تدريب PowerSchool" in dialog.active_hint.text()
    assert not dialog.suggestions_box.isVisibleTo(dialog)


def test_typed_terms_are_added_and_refusals_explained(app, store):
    from ui.glossary_dialog import GlossaryDialog

    dialog = GlossaryDialog(None, store=store)
    assert dialog.current() == "تدريب PowerSchool"        # بلا إعداد: الأول جاهز
    dialog.add_edit.setText("Schoology، Khalid Alotaibi")
    dialog.add_typed()
    assert [t.text for t in store.terms("تدريب PowerSchool")] == ["Gradebook", "Schoology"]
    assert "اسم شخص" in dialog.status.text()
    dialog.undo()
    assert [t.text for t in store.terms("تدريب PowerSchool")] == ["Gradebook"]


def test_suggestions_need_approval_and_names_are_blocked(app, store, tmp_path):
    from ui.glossary_dialog import GlossaryDialog

    dialog = GlossaryDialog(None, store=store, job_dir=_job_with_suggestions(tmp_path))
    items = {dialog.suggestions.item(i).data(Qt.ItemDataRole.UserRole):
             dialog.suggestions.item(i) for i in range(dialog.suggestions.count())}
    correction = items[("PowerSchool", "correction")]
    screen = items[("Attendance", "screen")]
    # اسم الشخص لا يُحفظ أصلًا في مرشّحات الشاشة (تنقية الخصوصية عند
    # الحفظ) — فلا يظهر معطّلًا في الاقتراحات كما كان قبل تدقيق اليوم 2.
    assert ("Sara Alharbi", "screen") not in items
    assert correction.checkState() == Qt.CheckState.Checked     # كتبه المعلّم
    assert screen.checkState() == Qt.CheckState.Unchecked       # قد لا يُنطق

    dialog.add_checked()
    terms = {t.text: t for t in store.terms("تدريب PowerSchool")}
    assert set(terms) == {"Gradebook", "PowerSchool"}
    assert terms["PowerSchool"].source == "correction" and terms["PowerSchool"].job == "job"
    # المضاف يختفي من الاقتراحات.
    remaining = [dialog.suggestions.item(i).data(Qt.ItemDataRole.UserRole)
                 for i in range(dialog.suggestions.count())]
    assert ("PowerSchool", "correction") not in remaining


def test_removing_selected_terms(app, store):
    from ui.glossary_dialog import GlossaryDialog

    dialog = GlossaryDialog(None, store=store)
    # ‏setCurrentCell لا selectRow: الثانية لا تحدّد في جدولٍ رأسُه العمودي مخفي
    # (الملاحظة نفسها في ``ui/jobs_dialog``).
    dialog.table.setCurrentCell(0, 0)
    dialog.remove_selected()
    assert store.terms("تدريب PowerSchool") == []
