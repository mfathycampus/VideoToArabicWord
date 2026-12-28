"""الدفعات والمهامّ السابقة والدمج وإعادة البناء (``ui/jobs_panel.py``).

كل نافذة حوار تُستبدل بإجابة جاهزة، و``VideoToDocPipeline`` بدالٍّ
يسجّل ما طُلب منه. ما يُفحص: أي فرعٍ يُسلك لكل إجابة، وأن الأزرار
والسجل والنتيجة تبقى على حال صحيحة بعده — خاصةً بعد الفشل.
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from config.settings import AppConfig  # noqa: E402
from ui import jobs_panel  # noqa: E402

Yes, No = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def dialogs(monkeypatch):
    """يسجّل كل رسالة، ويجيب بما في ``answers``."""
    shown: list = []
    answers = SimpleNamespace(folder="", question=Yes, item=("", False))

    def note(kind):
        def show(parent, title, text, *a, **k):
            shown.append((kind, title, text))
            return answers.question if kind == "question" else None
        return show

    # حوارات D-266/D-267/D-313 العربية: التأكيد يجيب من answers.question،
    # ورسائل النجاح/الخطأ تُسجَّل كـinformation/warning.
    monkeypatch.setattr(
        jobs_panel, "arabic_question",
        lambda parent, title, text, **k: (
            shown.append(("question", title, text)),
            answers.question == Yes)[1])
    monkeypatch.setattr(
        jobs_panel, "arabic_information",
        lambda parent, title, text: shown.append(("information", title, text)))
    monkeypatch.setattr(
        jobs_panel, "arabic_warning",
        lambda parent, title, text: shown.append(("warning", title, text)))
    # D-321: اختيار المجلد يمر بـfile_dialogs.existing_directory،
    # ولم يعد في ui.jobs_panel اسم QFileDialog أصلًا.
    monkeypatch.setattr(jobs_panel.file_dialogs, "existing_directory",
                        lambda *a, **k: answers.folder)
    from PyQt6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: answers.item)
    answers.shown = shown
    return answers


class FakePipeline:
    """يحلّ محلّ ``VideoToDocPipeline``؛ ``outcome`` نتيجةٌ أو استثناء."""

    outcome: object = None
    calls: list = []

    def __init__(self, output_dir, config):
        self.output_dir = output_dir

    def _answer(self, *call):
        FakePipeline.calls.append(call)
        if isinstance(FakePipeline.outcome, BaseException):
            raise FakePipeline.outcome
        return FakePipeline.outcome

    def rebuild_document(self, job_dir):
        return self._answer("rebuild", job_dir)

    def merge_documents(self, job_dirs, target, title=""):
        return self._answer("merge", list(job_dirs), target)

    def job_dir_for(self, video_path, clip=None):
        return self.output_dir / f"job-{Path(video_path).stem}"


@pytest.fixture
def pipeline(monkeypatch):
    FakePipeline.outcome, FakePipeline.calls = None, []
    monkeypatch.setattr(jobs_panel, "VideoToDocPipeline", FakePipeline)
    import ui.worker
    monkeypatch.setattr(ui.worker, "VideoToDocPipeline", FakePipeline)
    return FakePipeline


@pytest.fixture
def window(app, tmp_path, dialogs):
    from ui.main_window import MainWindow

    config = AppConfig()
    config.application.output_dir = tmp_path / "out"
    config.application.output_dir.mkdir()
    config.recording.output_dir = tmp_path / "recordings"
    win = MainWindow(config, tmp_path / "config.json")
    win.dashboard.wait()
    app.processEvents()
    win.log_lines = []
    win.append_log = win.log_lines.append
    yield win
    win.dashboard.wait()
    win.close()


# ── اختيار مجلد ───────────────────────────────────────────────────────
@pytest.fixture
def batches(window, monkeypatch):
    started: list = []
    monkeypatch.setattr(window, "_start_batch", started.append)
    return started


def test_cancelled_folder_choice_does_nothing(window, dialogs, batches):
    dialogs.folder = ""
    window.choose_folder()
    assert batches == [] and dialogs.shown == []


def test_folder_without_media_says_so(window, dialogs, batches, tmp_path):
    (tmp_path / "empty").mkdir()
    (tmp_path / "empty" / "notes.txt").write_text("x")
    dialogs.folder = str(tmp_path / "empty")
    window.choose_folder()
    assert batches == []
    assert dialogs.shown[0][:2] == ("information", "لا توجد ملفات")


def _media_folder(tmp_path, count):
    folder = tmp_path / "media"
    folder.mkdir()
    for i in range(count):
        (folder / f"lecture{i:02d}.mp4").write_bytes(b"0")
    return folder


def test_folder_batch_lists_files_and_starts_on_yes(window, dialogs, batches, tmp_path):
    dialogs.folder = str(_media_folder(tmp_path, 10))
    window.choose_folder()
    kind, _, text = dialogs.shown[0]
    assert kind == "question"
    assert "سيُعالَج 10 ملفًا" in text
    assert "… و2 غيرها" in text           # ثمانية تُسمّى والباقي يُعدّ
    assert len(batches) == 1 and len(batches[0]) == 10


def test_folder_batch_declined(window, dialogs, batches, tmp_path):
    dialogs.folder = str(_media_folder(tmp_path, 2))
    dialogs.question = No
    window.choose_folder()
    assert batches == []
    assert "غيرها" not in dialogs.shown[0][2]


# ── بدء الدفعة ────────────────────────────────────────────────────────
def test_batch_needs_a_license(window, monkeypatch):
    monkeypatch.setattr(window, "_license_allows_processing", lambda: False)
    window._start_batch([Path("a.mp4")])
    assert window.log_lines == []


def test_batch_with_a_bad_range_warns(window, dialogs, monkeypatch):
    monkeypatch.setattr(window, "_license_allows_processing", lambda: True)

    def bad_clip():
        raise ValueError("النهاية قبل البداية")

    monkeypatch.setattr(window, "_current_clip", bad_clip)
    window._start_batch([Path("a.mp4")])
    assert dialogs.shown == [("warning", "نطاق غير صالح", "النهاية قبل البداية")]
    assert window.log_lines == []


def test_batch_file_and_completion_reports(window, dialogs):
    window.on_batch_file_done("a.mp4", True, "a.docx")
    window.on_batch_file_done("b.mp4", False, "تالف")
    assert window.log_lines == ["✓ a.mp4 — a.docx", "✗ b.mp4 — تالف"]
    window.on_batch_completed(1, 2)
    assert window.progress.value() == 100
    assert window.status_label.text() == "اكتملت الدفعة: 1 من 2."
    assert "نجح 1 من 2" in dialogs.shown[-1][2]


# ── المهامّ السابقة ──────────────────────────────────────────────────
def _wait_rebuild(app, window):
    import time

    deadline = time.time() + 10
    while time.time() < deadline:
        app.processEvents()
        thread = getattr(window, "_rebuild_thread", None)
        if thread is None or not thread.isRunning():
            app.processEvents()
            return
        time.sleep(0.01)
    raise AssertionError("إعادة البناء لم تنتهِ")


def test_rebuild_job_confirms_then_runs_in_background(
        app, window, dialogs, pipeline, tmp_path):
    pipeline.outcome = tmp_path / "out" / "x.docx"
    window._rebuild_job(SimpleNamespace(job_dir=tmp_path / "job"))
    # D-267: تأكيد عربي قبل أي تنفيذ.
    assert dialogs.shown[0][0] == "question"
    assert "إعادة بناء المستند" in dialogs.shown[0][1]
    _wait_rebuild(app, window)
    assert pipeline.calls == [("rebuild", tmp_path / "job")]
    assert dialogs.shown[-1][0] == "information"
    # اسم الملف وحده، لا مسار مستخدم الجهاز.
    assert str(tmp_path) not in dialogs.shown[-1][2]
    assert window.log_lines[-1].startswith("أُعيد بناء المستند")


def test_rebuild_job_declined_does_nothing(window, dialogs, pipeline, tmp_path):
    dialogs.question = No
    window._rebuild_job(SimpleNamespace(job_dir=tmp_path / "job"))
    assert pipeline.calls == []


def test_rebuild_job_failure_warns(app, window, dialogs, pipeline, tmp_path):
    pipeline.outcome = RuntimeError("لا خطة محفوظة")
    window._rebuild_job(SimpleNamespace(job_dir=tmp_path / "job"))
    _wait_rebuild(app, window)
    assert dialogs.shown[-1] == ("warning", "تعذّرت إعادة البناء", "لا خطة محفوظة")


def test_resume_job_with_a_missing_source(window, dialogs, tmp_path):
    window._resume_job(SimpleNamespace(source=tmp_path / "gone.mp4"))
    assert dialogs.shown[0][:2] == ("warning", "المصدر مفقود")
    window._resume_job(SimpleNamespace(source=None))
    assert len(dialogs.shown) == 2


def test_resume_job_selects_the_source_and_starts(window, monkeypatch, tmp_path):
    started: list = []
    monkeypatch.setattr(window, "start", lambda: started.append(True))
    source = tmp_path / "talk.mp3"
    source.write_bytes(b"0")
    # D-335: العرض بـstage_label العربي، لا مفتاح المرحلة الخام.
    window._resume_job(SimpleNamespace(source=source, name="talk",
                                       stage="transcription",
                                       stage_label="التفريغ الصوتي"))
    assert started == [True]
    assert window.video_path == source and window.audio_only is True
    assert "(صوت)" in window.file_label.text()
    assert window.start_button.isEnabled()
    assert window.log_lines[-1] == "استئناف: talk (من التفريغ الصوتي)"


# ── الدمج ─────────────────────────────────────────────────────────────
def _jobs(monkeypatch, tmp_path, count):
    import core.job_registry

    jobs = [SimpleNamespace(name=f"درس {i}", job_dir=tmp_path / f"j{i}",
                            can_rebuild=True) for i in range(count)]
    jobs.append(SimpleNamespace(name="لم يكتمل", job_dir=tmp_path / "x",
                                can_rebuild=False))
    monkeypatch.setattr(core.job_registry, "list_jobs", lambda folder: jobs)
    return jobs


def test_merge_needs_two_finished_jobs(window, dialogs, pipeline, monkeypatch, tmp_path):
    _jobs(monkeypatch, tmp_path, 1)
    window.merge_jobs()
    assert dialogs.shown[0][:2] == ("information", "لا يكفي")
    assert pipeline.calls == []


def _fake_merge_dialog(monkeypatch, *, accepted=True, chosen=None,
                       title="مستند"):
    """حوار اختيار/ترتيب Q7 بديل: اختيار صريح لا دمج الكل صامتًا."""
    from PyQt6.QtWidgets import QDialog

    class FakeDialog:
        def __init__(self, parent, jobs):
            self.jobs = jobs

        def exec(self):
            return (QDialog.DialogCode.Accepted if accepted
                    else QDialog.DialogCode.Rejected)

        def selected_jobs(self):
            return list(chosen if chosen is not None else self.jobs[:2])

        def title(self):
            return title

    monkeypatch.setattr(jobs_panel, "MergeSelectionDialog", FakeDialog)


def test_merge_cancelled(window, dialogs, pipeline, monkeypatch, tmp_path):
    _jobs(monkeypatch, tmp_path, 3)
    _fake_merge_dialog(monkeypatch, accepted=False)
    window.merge_jobs()
    assert pipeline.calls == []


def test_merge_writes_one_document_of_chosen_jobs_in_order(
        window, dialogs, pipeline, monkeypatch, tmp_path):
    jobs = _jobs(monkeypatch, tmp_path, 3)
    # اختيار مهمتين من ثلاث بترتيب معكوس مقصود: الثالثة لا تُدمج.
    _fake_merge_dialog(monkeypatch, chosen=[jobs[1], jobs[0]],
                       title="فصل 1/2")
    result = window.config.application.output_dir / "فصل 1-2.docx"
    result.write_bytes(b"0")
    pipeline.outcome = result
    window.merge_jobs()
    kind, dirs, target = pipeline.calls[0]
    assert dirs == [jobs[1].job_dir, jobs[0].job_dir]   # المختار بترتيبه
    assert target.name == "فصل 1-2.docx"                # «/» لا تصنع مجلدًا
    assert window.result_path == result and window.open_button.isEnabled()


def test_merge_failure_warns(window, dialogs, pipeline, monkeypatch, tmp_path):
    _jobs(monkeypatch, tmp_path, 2)
    _fake_merge_dialog(monkeypatch)
    pipeline.outcome = RuntimeError("خطة تالفة")
    window.open_button.setEnabled(False)
    window.merge_jobs()
    assert dialogs.shown[-1] == ("warning", "تعذّر الدمج", "خطة تالفة")
    assert not window.open_button.isEnabled()


# ── إعادة بناء المستند الحالي ─────────────────────────────────────────
def test_rebuild_without_a_video_does_nothing(window, pipeline):
    window.video_path = None
    window.rebuild_document()
    assert pipeline.calls == []


def test_rebuild_current_document(app, window, dialogs, pipeline, tmp_path):
    window.video_path = tmp_path / "talk.mp4"
    pipeline.outcome = tmp_path / "talk.docx"
    window.rebuild_document()
    _wait_rebuild(app, window)
    out = window.config.application.output_dir
    assert pipeline.calls == [("rebuild", out / "job-talk")]
    assert window.rebuild_button.isEnabled()
    assert window.result_path == out / "job-talk" / "talk.docx"


def test_rebuild_failure_reenables_the_button(app, window, dialogs, pipeline,
                                              monkeypatch, tmp_path):
    window.video_path = tmp_path / "talk.mp4"
    pipeline.outcome = RuntimeError("تالف")

    def bad_clip():
        raise ValueError("نطاق")

    monkeypatch.setattr(window, "_current_clip", bad_clip)
    window.rebuild_document()
    _wait_rebuild(app, window)
    assert window.rebuild_button.isEnabled()      # الفشل لا يترك الزرّ معطّلًا
    assert window.log_lines[-1] == "تعذّرت إعادة البناء: تالف"


def test_rebuild_button_follows_the_saved_plan(window, pipeline, tmp_path):
    window.video_path = None
    window._refresh_rebuild_button()
    assert not window.rebuild_button.isEnabled()

    window.video_path = tmp_path / "talk.mp4"
    window._refresh_rebuild_button()
    assert not window.rebuild_button.isEnabled()

    job = window.config.application.output_dir / "job-talk"
    job.mkdir()
    (job / "plan.json").write_text("{}")
    window._refresh_rebuild_button()
    assert window.rebuild_button.isEnabled()


# ── فتح النتيجة ───────────────────────────────────────────────────────
def test_open_result_uses_the_system_opener(window, monkeypatch, tmp_path):
    ran: list = []
    monkeypatch.setattr(jobs_panel.subprocess, "run", lambda args: ran.append(args))
    monkeypatch.setattr(jobs_panel.sys, "platform", "linux")

    window.result_path = None
    window.open_result()
    window.result_path = tmp_path / "missing.docx"
    window.open_result()
    assert ran == []

    result = tmp_path / "talk.docx"
    result.write_bytes(b"0")
    window.result_path = result
    window.open_result()
    monkeypatch.setattr(jobs_panel.sys, "platform", "darwin")
    window.open_result()
    assert ran == [["xdg-open", str(result)], ["open", str(result)]]
