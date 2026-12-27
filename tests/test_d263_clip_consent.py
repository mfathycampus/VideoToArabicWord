"""D-263 (شريحة): قص معكوس يعطّل البدء، وإقرار التسجيل يُصفَّر."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from config.settings import AppConfig  # noqa: E402


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


def test_reversed_clip_disables_start_and_warns_in_settings(
        app, tmp_path, monkeypatch):
    import core.batch
    from ui.main_window import MainWindow

    # محتوى العينة وهمي؛ فحص المحتوى D-333 له اختباراته الخاصة.
    monkeypatch.setattr(core.batch, "probe_source_content",
                        lambda *a, **k: (None, 60.0))

    window = MainWindow(AppConfig())
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    window._set_source(source, audio_only=False)
    assert window.start_button.isEnabled()

    window.clip_start_input.setText("00:15")
    window.clip_end_input.setText("00:05")
    assert not window.start_button.isEnabled()
    assert "نطاق غير صالح" in window.clip_hint.text()

    window.clip_start_input.clear()
    window.clip_end_input.clear()
    assert window.start_button.isEnabled()
    window.close()


def test_recording_consent_resets_after_start(app, tmp_path):
    from recording.session import MeetingRecorder
    from ui.recording_dialog import RecordingDialog

    config = AppConfig()
    recorder = MeetingRecorder(config, root=tmp_path / "install")
    dialog = RecordingDialog(config, recorder=recorder)
    dialog.consent_check.setChecked(True)
    dialog._on_started(None)
    assert not dialog.consent_check.isChecked()
    dialog._timer.stop()
    dialog.close()
