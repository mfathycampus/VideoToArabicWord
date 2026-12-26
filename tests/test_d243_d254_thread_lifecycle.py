"""D-243 انهيار المهمة الثانية وD-254 انهيار الإغلاق العادي.

الانهيار أصلي (Windows Problem Reporting) لا استثناء بايثون: سباق
حذف QThread/Worker عند نهاية المهمة الأولى، وقبول إغلاق النافذة فوق
خيط حي، وتفريغ نموذج CTranslate2 وإعادة تحميله بين مهمتين.
"""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ui.thread_lifecycle import stop_threads  # noqa: E402


class _FakeThread:
    def __init__(self, running=True, stops=True):
        self._running = running
        self._stops = stops
        self.quit_calls = 0
        self.deleted = False

    def isRunning(self):
        return self._running

    def quit(self):
        self.quit_calls += 1

    def wait(self, _ms):
        if self._stops:
            self._running = False
        return self._stops

    def deleteLater(self):
        self.deleted = True


def test_stop_threads_reports_a_thread_that_did_not_stop():
    stuck = _FakeThread(stops=False)
    stopped = _FakeThread(stops=True)
    idle = _FakeThread(running=False)
    assert stop_threads([(stuck, 10), (stopped, 10), (idle, 10),
                         (None, 10), (stuck, 10)]) == [stuck]
    assert stuck.quit_calls == 1          # مكررًا لا يُنتظر مرتين
    assert idle.quit_calls == 0


def test_stop_threads_treats_a_deleted_qt_thread_as_stopped():
    class _Deleted:
        def isRunning(self):
            raise RuntimeError("wrapped C/C++ object has been deleted")

    assert stop_threads([(_Deleted(), 10)]) == []


def test_the_whisper_model_is_loaded_once_across_two_jobs(
        tmp_path, monkeypatch):
    """مهمتان متتاليتان في الجلسة نفسها: تحميل واحد لا تفريغ وإعادة."""
    pytest.importorskip("faster_whisper")
    from audio import transcriber as module
    from config.settings import TranscriptionConfig

    loads = []

    class FakeModel:
        def __init__(self, reference, **kwargs):
            loads.append(reference)

    monkeypatch.setattr(module, "WhisperModel", FakeModel)
    module.TranscriptionEngine.release_shared_model()
    try:
        config = TranscriptionConfig(model_size="large-v3-turbo",
                                     download_root=tmp_path)
        first = module.TranscriptionEngine(config)._load_model("cpu", "int8")
        second = module.TranscriptionEngine(config)._load_model("cpu", "int8")
        assert first is second
        assert len(loads) == 1
        module.TranscriptionEngine.release_shared_model()
        third = module.TranscriptionEngine(config)._load_model("cpu", "int8")
        assert third is not first
        assert len(loads) == 2
    finally:
        module.TranscriptionEngine.release_shared_model()
