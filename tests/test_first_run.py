"""معالج أول تشغيل، والتنزيل القابل للإلغاء، وشريط الترقية، واستعادة النموذج."""
import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication, QDialog  # noqa: E402

from audio.model_manager import DEFAULT_MODEL, ModelManager  # noqa: E402
from config.settings import AppConfig  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class _Manager(ModelManager):
    """مدير نماذج على مجلد مؤقّت، بقائمة «مثبّت» تُضبط يدويًا."""

    def __init__(self, root, installed=()):
        super().__init__(root)
        self.installed = set(installed)

    def is_available(self, name):
        return name in self.installed


# ── مدير النماذج والأمر ───────────────────────────────────────────────

def test_model_bytes_counts_only_that_model(tmp_path):
    for folder, size in (("models--Systran--faster-whisper-large-v3", 300),
                         ("models--mobiuslabsgmbh--faster-whisper-large-v3-turbo", 70)):
        blobs = tmp_path / folder / "blobs"
        blobs.mkdir(parents=True)
        (blobs / "x.incomplete").write_bytes(b"0" * size)
    manager = ModelManager(tmp_path)
    assert manager.model_bytes("large-v3") == 300      # لا يُحسب turbo معه
    assert manager.model_bytes("large-v3-turbo") == 70
    assert manager.model_bytes("small") == 0
    assert ModelManager(tmp_path / "غائب").model_bytes("small") == 0


def test_progress_never_claims_done_early():
    from ui.model_download import progress_percent
    assert progress_percent(0, 1.0) == 0
    assert progress_percent(512 * 1024 ** 2, 1.0) == 50
    assert progress_percent(5 * 1024 ** 3, 1.0) == 99   # الحجم تقريبي


def test_download_command_source_and_frozen(monkeypatch):
    from ui import model_download
    monkeypatch.setattr(model_download, "is_frozen", lambda: False)
    command = model_download.download_command("small")
    assert command[0] == sys.executable and command[1].endswith("app.py")
    assert command[-2:] == ["--download-model", "small"]
    monkeypatch.setattr(model_download, "is_frozen", lambda: True)
    assert model_download.download_command("small") == [
        sys.executable, "--download-model", "small"]


def test_cli_download_mode(monkeypatch):
    import app as entry
    from audio import model_manager
    calls = []
    monkeypatch.setattr(model_manager.ModelManager, "ensure_available",
                        lambda self, name, allow_download=False: calls.append(
                            (name, allow_download)))
    assert entry._download_model(["--download-model"]) == 2
    assert entry._download_model(["--download-model", "small"]) == 0
    assert calls == [("small", True)]


# ── متى يُعرض المعالج ────────────────────────────────────────────────

def test_wizard_shown_only_when_needed(tmp_path):
    from ui.first_run import needs_first_run
    config = AppConfig()
    assert needs_first_run(config, _Manager(tmp_path))
    assert not needs_first_run(config, _Manager(tmp_path, {DEFAULT_MODEL}))
    config.application.first_run_done = True
    assert not needs_first_run(config, _Manager(tmp_path))


def test_existing_user_is_marked_done_silently(tmp_path, monkeypatch, app):
    from ui import first_run
    monkeypatch.setattr(first_run.FirstRunWizard, "exec",
                        lambda self: pytest.fail("عُرض المعالج لمستخدم قديم"))
    config, path = AppConfig(), tmp_path / "config.yaml"
    first_run.run_first_run(config, path, _Manager(tmp_path, {DEFAULT_MODEL}))
    assert AppConfig.load(path).application.first_run_done


def test_later_is_remembered_and_changes_nothing(tmp_path, monkeypatch, app):
    from ui import first_run
    monkeypatch.setattr(first_run.FirstRunWizard, "exec",
                        lambda self: QDialog.DialogCode.Rejected)
    config, path = AppConfig(), tmp_path / "config.yaml"
    first_run.run_first_run(config, path, _Manager(tmp_path))
    saved = AppConfig.load(path)
    assert saved.application.first_run_done
    assert saved.whisper.model_size == DEFAULT_MODEL


# ── المعالج نفسه ─────────────────────────────────────────────────────

def test_wizard_recommends_the_accurate_model(tmp_path, app):
    from ui.first_run import FirstRunWizard
    wizard = FirstRunWizard(_Manager(tmp_path))
    assert wizard.selected_model() == DEFAULT_MODEL
    assert wizard.layoutDirection().name == "RightToLeft"


def test_installed_model_skips_the_download(tmp_path, app):
    from ui.first_run import FirstRunWizard
    wizard = FirstRunWizard(_Manager(tmp_path, {DEFAULT_MODEL}))
    wizard._start_download()
    assert wizard.stack.currentIndex() == wizard.PAGE_READY
    assert wizard.chosen_model == DEFAULT_MODEL


def test_wizard_lists_environment_checks(tmp_path, app):
    from ui.first_run import FirstRunWizard
    from utils.deps import CheckResult, Diagnosis
    diagnosis = Diagnosis([CheckResult("ffmpeg", True, "C:/bin/ffmpeg.exe"),
                           CheckResult("tesseract (OCR)", False, "غائب")])
    wizard = FirstRunWizard(_Manager(tmp_path), diagnosis)
    assert "1 من 2" in wizard.summary_label.text()     # السليم سطرٌ واحد
    assert len(wizard.check_labels) == 1                # وما يحتاج انتباهًا وحده
    assert "tesseract" in wizard.check_labels[0].text()
    assert "غائب" in wizard.check_labels[0].text()


# ── التنزيل عملية منفصلة ─────────────────────────────────────────────

def _run_panel(app, tmp_path, monkeypatch, script, installed_after, cancel=False):
    from PyQt6.QtCore import QEventLoop, QTimer

    from ui import model_download
    monkeypatch.setattr(model_download, "download_command",
                        lambda name: [sys.executable, "-c", script])
    manager = _Manager(tmp_path)
    panel = model_download.ModelDownloadPanel(manager, poll_ms=50)
    results = []
    loop = QEventLoop()
    panel.done.connect(lambda ok, msg: (results.append((ok, msg)), loop.quit()))
    panel.start("small")
    manager.installed = installed_after
    if cancel:
        QTimer.singleShot(300, panel.cancel)
    QTimer.singleShot(20000, loop.quit)
    loop.exec()
    return panel, results


def test_successful_download_reports_done(tmp_path, monkeypatch, app):
    panel, results = _run_panel(app, tmp_path, monkeypatch,
                                "print('ok')", {"small"})
    assert results and results[0][0] is True
    assert panel.bar.value() == 100


def test_failed_download_shows_the_reason(tmp_path, monkeypatch, app):
    _, results = _run_panel(app, tmp_path, monkeypatch,
                            "import sys; print('لا اتصال'); sys.exit(1)", set())
    assert results and results[0][0] is False
    assert "لا اتصال" in results[0][1]


def test_cancel_really_stops_the_download(tmp_path, monkeypatch, app):
    panel, results = _run_panel(app, tmp_path, monkeypatch,
                                "import time; time.sleep(30)", set(), cancel=True)
    assert results and results[0][0] is False
    assert "يُستأنف" in results[0][1]
    assert not panel.is_running()


# ── النافذة الرئيسية ─────────────────────────────────────────────────

def _window(tmp_path, config, installed):
    from ui import main_window
    window = main_window.MainWindow(config, tmp_path / "config.yaml")
    window.model_manager = _Manager(tmp_path, installed)
    return window


def test_saved_model_is_restored_not_overwritten(tmp_path, app):
    """كانت القائمة تبدأ بأول نموذج فيُكتب فوق اختيار المعلّم عند «ابدأ»."""
    config = AppConfig()
    config.whisper.model_size = "small"
    window = _window(tmp_path, config, set())
    assert window.model_combo.currentData() == "small"
    window.model_combo.setCurrentIndex(window.model_combo.findData("medium"))
    assert AppConfig.load(tmp_path / "config.yaml").whisper.model_size == "medium"


def test_upgrade_banner_after_a_document_from_a_light_model(tmp_path, app):
    config = AppConfig()
    config.whisper.model_size = "small"
    window = _window(tmp_path, config, {"small"})
    assert window.upgrade_banner.isHidden()          # لا شيء قبل أول مستند
    window._refresh_upgrade_banner(after_job=True)
    assert not window.upgrade_banner.isHidden()
    assert "مسودات فقط" in window.upgrade_label.text()  # لغة عميل، لا اسم نموذج داخلي

    window._dismiss_upgrade_offer()
    assert window.upgrade_banner.isHidden()
    assert AppConfig.load(tmp_path / "config.yaml").application.upgrade_offer_dismissed
    window._refresh_upgrade_banner(after_job=True)
    assert window.upgrade_banner.isHidden()


def test_no_banner_when_the_accurate_model_is_used_or_installed(tmp_path, app):
    window = _window(tmp_path, AppConfig(), set())     # turbo مختار
    window._refresh_upgrade_banner(after_job=True)
    assert window.upgrade_banner.isHidden()
    config = AppConfig()
    config.whisper.model_size = "small"
    window = _window(tmp_path, config, {"small", DEFAULT_MODEL})
    window._refresh_upgrade_banner(after_job=True)
    assert window.upgrade_banner.isHidden()


def test_banner_download_switches_to_the_accurate_model(tmp_path, monkeypatch, app):
    from ui import model_download
    config = AppConfig()
    config.whisper.model_size = "small"
    window = _window(tmp_path, config, {"small"})

    class _Dialog:
        def __init__(self, manager, name, parent):
            manager.installed.add(name)
            self.succeeded = True

        def exec(self):
            return 1

    monkeypatch.setattr(model_download, "ModelDownloadDialog", _Dialog)
    window._refresh_upgrade_banner(after_job=True)
    window._download_accurate_model()
    assert window.model_combo.currentData() == DEFAULT_MODEL
    assert window.upgrade_banner.isHidden()
    assert "✓" in window.model_combo.itemText(window.model_combo.findData(DEFAULT_MODEL))


def test_start_downloads_in_the_cancellable_window(tmp_path, monkeypatch, app):
    """«ابدأ» بلا نموذج: نافذة التنزيل نفسها، وإلغاؤها لا يبدأ مهمّة."""
    from pathlib import Path

    from PyQt6.QtWidgets import QMessageBox

    from ui import main_window, model_download
    window = _window(tmp_path, AppConfig(), set())
    window.video_path = Path("lecture.mp4")
    monkeypatch.setattr(window, "_license_allows_processing", lambda: True)
    monkeypatch.setattr(main_window.QMessageBox, "question",
                        lambda *a, **k: QMessageBox.StandardButton.Yes)
    opened = []

    class _Cancelled:
        def __init__(self, manager, name, parent):
            opened.append(name)
            self.succeeded = False

        def exec(self):
            return 0

    monkeypatch.setattr(model_download, "ModelDownloadDialog", _Cancelled)
    monkeypatch.setattr(main_window, "VideoToDocPipeline",
                        lambda *a, **k: pytest.fail("بدأت مهمّة بلا نموذج"))
    window.start()
    assert opened == [DEFAULT_MODEL]
