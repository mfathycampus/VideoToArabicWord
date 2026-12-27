"""واجهة D-243/D-254 — تُشغَّل في CI حيث توجد مكتبات Qt النظامية."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from config.settings import AppConfig  # noqa: E402


class _FakeThread:
    def __init__(self, running=True, stops=True):
        self._running = running
        self._stops = stops
        self.deleted = False

    def isRunning(self):
        return self._running

    def quit(self):
        pass

    def wait(self, _ms):
        if self._stops:
            self._running = False
        return self._stops

    def deleteLater(self):
        self.deleted = True


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class _Event:
    def __init__(self):
        self.accepted = None

    def accept(self):
        self.accepted = True

    def ignore(self):
        self.accepted = False


def _window(app):
    from ui.main_window import MainWindow
    return MainWindow(AppConfig())


def test_a_second_start_waits_for_the_first_thread_cleanup(app):
    window = _window(app)
    try:
        window.video_path = Path("lecture.mp4")
        window.thread = _FakeThread(running=True)
        window.start()
        # لم تُكتب فوق المرجع ولم يضع اختيار الملف.
        assert window.video_path == Path("lecture.mp4")
        assert "المهمة السابقة" in window.status_label.text()
    finally:
        window.thread = None
        window.close()


def test_pipeline_refs_are_cleared_only_when_the_thread_finished(app):
    window = _window(app)
    try:
        thread, worker = _FakeThread(running=False), _FakeThread()
        window.thread, window.worker = thread, worker
        window._pipeline_thread_finished(thread, worker)
        assert window.thread is None
        assert window.worker is None
        assert thread.deleted and worker.deleted
    finally:
        window.close()


def test_close_is_refused_while_a_background_thread_is_still_alive(
        app, monkeypatch):
    # D-313: تأكيد الإغلاق بزرّين عربيّين لا Yes/No.
    monkeypatch.setattr("ui.main_window.arabic_question",
                        lambda *args, **kw: True)
    window = _window(app)
    try:
        # حالة الإغلاق معرّفة قبل أي start() — لا AttributeError.
        assert window._shutdown_complete is False
        window._terms_thread = _FakeThread(stops=False)
        event = _Event()
        window.closeEvent(event)
        # Q22/D-254 مدمجان: الإغلاق يُرفض فورًا ويُنتظر الخيط
        # بمؤقّت بلا تجميد؛ وبعد سقف الانتظار لا إغلاق قسري فوق
        # خيط حي، بل تعود النافذة ويُقال للمستخدم أن يعيد المحاولة.
        assert event.accepted is False
        window._shutdown_ticks = 100
        window._poll_shutdown()
        assert window._shutdown_complete is False
        assert "لم يُغلق" in window.status_label.text()
    finally:
        window._terms_thread = None
        window.close()
