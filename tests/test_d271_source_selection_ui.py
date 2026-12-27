"""D-271 واجهة: رفض عند الاختيار يحفظ اختيارًا سابقًا (T-51/T-36)."""
# --- واجهة: الرفض عند الاختيار يحفظ اختيارًا سابقًا صالحًا ---
import os  # noqa: E402

import pytest  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")


def test_set_source_rejects_xyz_and_zero_preserving_previous(
        tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication

    import ui.main_window as main_window
    from config.settings import AppConfig
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    messages = []
    monkeypatch.setattr(
        main_window, "arabic_warning",
        lambda *a, **k: messages.append(a[2]))
    # فحص المحتوى D-333/D-334 له اختباراته؛ هنا الامتداد/الحجم فقط
    # فالملف «السليم» وهمي المحتوى.
    import core.batch
    monkeypatch.setattr(core.batch, "probe_source_content",
                        lambda *a, **k: (None, 60.0))
    window = MainWindow(AppConfig())
    try:
        good = tmp_path / "good.mp4"
        good.write_bytes(b"x" * 10)
        bad = tmp_path / "QA51-clean.xyz"
        bad.write_bytes(b"x" * 37)
        zero = tmp_path / "QA36-zero.mp4"
        zero.write_bytes(b"")

        window.status_label.setText("فشلت المعالجة.")
        assert window._set_source(good, audio_only=False) is True
        assert window.status_label.text() == "جاهز"
        assert window.start_button.isEnabled()

        assert window._set_source(bad, audio_only=False) is False
        assert window.video_path == good  # الاختيار السابق لم يضِع
        assert window.start_button.isEnabled()

        assert window._set_source(zero, audio_only=False) is False
        assert window.video_path == good

        assert len(messages) == 2
        assert ".xyz" in messages[0] and ".mp4" in messages[0]
        assert "فارغ (0 بايت)" in messages[1]
    finally:
        window.close()
        app.processEvents()


def test_set_source_rejects_misleading_content_preserving_previous(
        tmp_path, monkeypatch):
    """D-333: نصي باسم .mp4 يُرفض عند الاختيار ولا يضيع السابق."""
    from PyQt6.QtWidgets import QApplication

    import core.batch
    import ui.main_window as main_window
    from config.settings import AppConfig
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    messages = []
    monkeypatch.setattr(
        main_window, "arabic_warning",
        lambda *a, **k: messages.append(a[2]))
    monkeypatch.setattr(
        core.batch, "probe_source_content",
        lambda path, audio_only=False: (
            (None, 60.0) if path.name == "good.mp4" else
            (f"لن يُعالج «{path.name}»: محتواه ليس ملف فيديو سليمًا.",
             None)))
    window = MainWindow(AppConfig())
    try:
        good = tmp_path / "good.mp4"
        good.write_bytes(b"x" * 10)
        misleading = tmp_path / "text-not-video.mp4"
        misleading.write_bytes(b"plain text" * 10)
        assert window._set_source(good, audio_only=False) is True
        assert window._set_source(misleading, audio_only=False) is False
        assert window.video_path == good
        assert window.start_button.isEnabled()
        assert len(messages) == 1 and "ليس ملف فيديو سليمًا" in messages[0]
    finally:
        window.close()
        app.processEvents()
