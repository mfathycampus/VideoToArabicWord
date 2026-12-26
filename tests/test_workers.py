"""العمّال الخلفيون في ``ui/worker.py``: ما يُرسل كل عامل في كل حال.

العامل هو الحدّ بين المعالجة والواجهة. إشارةٌ لا تُرسل تعني نافذة تنتظر
للأبد، و``finished`` التي لا تُرسل تعني خيطًا لا يُنظَّف. لذلك يُفحص كل
عامل بنجاحه وفشله، و``finished`` في الحالين.

``run`` يُنادى مباشرة: الإشارات في الخيط نفسه تصل فورًا بلا حلقة أحداث.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from core.exceptions import PipelineCancelledError  # noqa: E402
from ui import worker as w  # noqa: E402


def _record(worker, *names):
    """يجمع ما تُرسله الإشارات المسمّاة، بترتيب وصوله."""
    got: list = []
    for name in names:
        getattr(worker, name).connect(
            lambda *args, _n=name: got.append((_n, args)))
    return got


def _kinds(got):
    return [name for name, _ in got]


# ── BatchWorker ──────────────────────────────────────────────────────
def test_batch_reports_each_file_and_the_total(monkeypatch, tmp_path):
    seen = {}

    def fake_process_folder(sources, output_dir, config, **kw):
        seen.update(kw)
        ok = SimpleNamespace(source=Path("a.mp4"), ok=True,
                             output=Path("a.docx"), error=None)
        bad = SimpleNamespace(source=Path("b.mp4"), ok=False,
                              output=None, error="تالف")
        kw["on_progress"](2, 2, "b.mp4", 50.0)
        kw["on_file_done"](ok)
        kw["on_file_done"](bad)
        return [ok, bad]

    import core.batch
    monkeypatch.setattr(core.batch, "process_folder", fake_process_folder)
    worker = w.BatchWorker([tmp_path / "a.mp4", tmp_path / "b.mp4"], tmp_path,
                           config=object(), cancel_token=None,
                           allow_model_download=True, transcript_only=True,
                           clip=(1, 2))
    got = _record(worker, "progress", "file_done", "completed", "failed", "finished")
    worker.run()

    assert got[0] == ("progress", (75.0, "[2/2] b.mp4 — 50%"))
    assert ("file_done", ("a.mp4", True, "a.docx", False)) in got
    assert ("file_done", ("b.mp4", False, "تالف", False)) in got
    assert ("completed", (1, 2, 0)) in got
    assert _kinds(got)[-1] == "finished"
    assert seen["allow_model_download"] is True
    assert seen["transcript_only"] is True and seen["clip"] == (1, 2)


def test_batch_failure_is_reported_and_still_finishes(monkeypatch, tmp_path):
    import core.batch

    def boom(*a, **k):
        raise RuntimeError("انقطع القرص")

    monkeypatch.setattr(core.batch, "process_folder", boom)
    worker = w.BatchWorker([], tmp_path, object(), None)
    got = _record(worker, "completed", "failed", "finished")
    worker.run()
    assert _kinds(got) == ["failed", "finished"]
    assert "انقطع القرص" in got[0][1][0]


# ── ProviderTestWorker (الباقي في test_provider_test_worker.py) ───────
def test_provider_test_failure_finishes():
    class Bad:
        def complete(self, *a, **k):
            raise ConnectionError("لا شبكة")

    worker = w.ProviderTestWorker(Bad())
    got = _record(worker, "succeeded", "failed", "finished")
    worker.run()
    assert got == [("failed", ("لا شبكة",)), ("finished", ())]


# ── BalanceWorker / UsageWorker ──────────────────────────────────────
@pytest.fixture
def gate(monkeypatch):
    from licensing import app_gate, client

    state = SimpleNamespace(code="MAEEN-ABCD-1234", calls=[])
    monkeypatch.setattr(app_gate, "current_code", lambda: state.code)
    monkeypatch.setattr(app_gate, "device_id", lambda: "dev-0123456789")

    def balance(code, device, **k):
        state.calls.append(("balance", code, device))
        return {"credit_minutes": 42.5}

    def usage(code, device, **k):
        state.calls.append(("usage", code, device))
        return {"items": [1, 2]}

    monkeypatch.setattr(client, "managed_balance", balance)
    monkeypatch.setattr(client, "managed_usage", usage)
    monkeypatch.setattr(client, "server_url",
                        lambda: "https://maeen.example.workers.dev")
    return state


def test_balance_reads_minutes(gate):
    worker = w.BalanceWorker()
    got = _record(worker, "succeeded", "failed", "finished")
    worker.run()
    # النتيجة تحمل هوية الكود صاحب الرصيد (بند 45 من اليوم العاشر)
    assert got == [("succeeded", (42.5, "MAEEN-ABCD-1234")), ("finished", ())]
    assert gate.calls == [("balance", "MAEEN-ABCD-1234", "dev-0123456789")]


def test_balance_without_a_code_asks_for_activation(gate):
    gate.code = None
    worker = w.BalanceWorker()
    got = _record(worker, "succeeded", "failed", "finished")
    worker.run()
    assert _kinds(got) == ["failed", "finished"]
    assert "فعّل" in got[0][1][0]
    assert gate.calls == []                 # لا نداء للخادم بلا كود


def test_usage_passes_the_server_reply_through(gate):
    worker = w.UsageWorker()
    got = _record(worker, "succeeded", "failed", "finished")
    worker.run()
    assert got == [("succeeded", ({"items": [1, 2]},)), ("finished", ())]


def test_usage_without_a_code_fails(gate):
    gate.code = ""
    worker = w.UsageWorker()
    got = _record(worker, "succeeded", "failed", "finished")
    worker.run()
    assert _kinds(got) == ["failed", "finished"]


# ── _run_with_timeout ────────────────────────────────────────────────
def test_run_with_timeout_returns_the_value():
    assert w._run_with_timeout(lambda: 7, 2) == (True, 7)


def test_run_with_timeout_names_the_exception():
    def boom():
        raise ValueError("سيئ")

    assert w._run_with_timeout(boom, 2) == (False, "ValueError: سيئ")


def test_run_with_timeout_does_not_wait_for_a_hung_call():
    start = time.monotonic()
    assert w._run_with_timeout(lambda: time.sleep(5), 0.2) == (None, "timeout")
    assert time.monotonic() - start < 2


# ── ManagedCheckWorker ───────────────────────────────────────────────
@pytest.fixture
def managed(gate, monkeypatch):
    import socket

    import ai.providers

    class FakeProvider:
        def complete(self, *a, **k):
            return "جاهز"

    monkeypatch.setattr(ai.providers, "MaeenManagedProvider", FakeProvider)
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port: [("ok",)])
    return gate


def _check():
    worker = w.ManagedCheckWorker()
    got = _record(worker, "line", "report", "finished")
    worker.run()
    lines = [args[0] for name, args in got if name == "line"]
    report = [args[0] for name, args in got if name == "report"]
    return lines, report, _kinds(got)


def test_managed_check_walks_every_step(managed):
    lines, report, kinds = _check()
    assert [line[0] for line in lines] == ["✓"] * 5
    assert "42.5 دقيقة" in lines[3]
    assert "جاهز" in lines[4]
    assert report == ["\n".join(lines)]
    assert kinds[-2:] == ["report", "finished"]


def test_managed_check_stops_at_the_first_failure(managed, monkeypatch):
    from licensing import client

    def refused(*a, **k):
        raise client.ActivationError(
            "رفض https://maeen.example.workers.dev/managed/balance")

    monkeypatch.setattr(client, "managed_balance", refused)
    lines, report, _ = _check()
    assert lines[-1].startswith("✗ الاتصال بالخادم")
    assert not any("Claude" in line for line in lines)
    # عنوان الخادم لا يظهر للمستخدم ولا في التقرير الذي قد يُنسخ للدعم.
    assert "workers.dev" not in report[0]
    assert "[الخادم]" in report[0]


def test_managed_check_without_a_code(managed):
    managed.code = None
    lines, _, kinds = _check()
    assert lines[-1].startswith("✗ لا كود مفعّل")
    assert kinds[-1] == "finished"


def test_managed_check_reports_a_hung_step(managed, monkeypatch):
    monkeypatch.setattr(w, "_run_with_timeout",
                        lambda fn, seconds: (None, "timeout"))
    lines, _, _ = _check()
    assert len(lines) == 1
    assert "لا ردّ خلال 20 ثانية" in lines[0]


# ── AutoUpdateWorker ─────────────────────────────────────────────────
def test_auto_update_network_failure_is_silent(monkeypatch, tmp_path):
    import utils.updater
    from utils.updater import UpdateCheck

    monkeypatch.setattr(utils.updater, "check_for_update",
                        lambda: UpdateCheck(current="1.0.0", error="بلا إنترنت"))
    worker = w.AutoUpdateWorker(tmp_path / "s.json", tmp_path)
    got = _record(worker, "found", "ready", "failed", "finished")
    worker.run()  # فشل الشبكة لا يعطّل الفتح ولا يزعج
    assert _kinds(got) == ["finished"]


def test_auto_update_downloads_newer_installer(monkeypatch, tmp_path):
    import utils.updater
    from utils.updater import UpdateCheck

    check = UpdateCheck(current="1.0.0", latest="1.1.0",
                        installer_url="https://github.com/x/y.exe")
    monkeypatch.setattr(utils.updater, "check_for_update", lambda: check)
    monkeypatch.setattr(utils.updater, "download_installer",
                        lambda c, d, progress=None: tmp_path / "setup.exe")
    worker = w.AutoUpdateWorker(tmp_path / "s.json", tmp_path)
    got = _record(worker, "found", "ready", "failed", "finished")
    worker.run()
    assert _kinds(got) == ["found", "ready", "finished"]


def test_auto_update_skips_attempted_version(monkeypatch, tmp_path):
    import utils.updater
    from utils.updater import UpdateCheck, record_attempt

    state = tmp_path / "s.json"
    record_attempt(state, "1.1.0")
    check = UpdateCheck(current="1.0.0", latest="1.1.0",
                        installer_url="https://github.com/x/y.exe")
    monkeypatch.setattr(utils.updater, "check_for_update", lambda: check)
    monkeypatch.setattr(utils.updater, "download_installer",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("لا تنزيل لنسخة حُوولت")))
    worker = w.AutoUpdateWorker(state, tmp_path)
    got = _record(worker, "found", "ready", "finished")
    worker.run()
    assert _kinds(got) == ["finished"]


# ── PipelineWorker ───────────────────────────────────────────────────
class _Pipeline:
    def __init__(self, outcome, notes=None):
        self.outcome, self.last_notes, self.kwargs = outcome, notes, None

    def run(self, video_path, **kwargs):
        self.kwargs = kwargs
        kwargs["progress_callback"](10.0, "استخراج الصوت")
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def _pipeline_run(pipeline, **kw):
    worker = w.PipelineWorker(pipeline, Path("v.mp4"), cancel_token="tok", **kw)
    got = _record(worker, "progress", "warned", "completed", "failed",
                  "cancelled", "finished")
    worker.run()
    return got


def test_pipeline_completes_and_forwards_notes():
    pipeline = _Pipeline(Path("out/v.docx"), notes=["الصياغة سقطت"])
    got = _pipeline_run(pipeline, allow_model_download=True,
                        allow_audio_only=True, clip=(0, 60), transcript_only=True)
    assert _kinds(got) == ["progress", "warned", "completed", "finished"]
    assert got[0][1] == (10.0, "استخراج الصوت")
    assert got[1][1] == (["الصياغة سقطت"],)
    assert got[2][1] == (str(Path("out/v.docx")),)
    assert pipeline.kwargs["cancel_token"] == "tok"
    assert pipeline.kwargs["allow_model_download"] is True
    assert pipeline.kwargs["allow_audio_only"] is True
    assert pipeline.kwargs["clip"] == (0, 60)
    assert pipeline.kwargs["transcript_only"] is True


def test_pipeline_without_notes_sends_no_warning():
    got = _pipeline_run(_Pipeline(Path("v.docx"), notes=None))
    assert "warned" not in _kinds(got)


def test_pipeline_cancel_is_not_a_failure():
    got = _pipeline_run(_Pipeline(PipelineCancelledError()))
    assert _kinds(got) == ["progress", "cancelled", "finished"]


def test_pipeline_failure_is_reported_for_the_user():
    got = _pipeline_run(_Pipeline(RuntimeError("ffmpeg مفقود")))
    assert _kinds(got) == ["progress", "failed", "finished"]
    assert "ffmpeg مفقود" in got[1][1][0]


# ── ScreenTermsWorker ────────────────────────────────────────────────
def test_screen_terms_reports_progress_and_terms(monkeypatch):
    import video.screen_terms

    def fake_scan(path, ffmpeg, duration, progress):
        progress(1, 2)
        progress(2, 2)
        return ["PowerSchool", "Teams"]

    monkeypatch.setattr(video.screen_terms, "scan_video", fake_scan)
    import utils.ffmpeg_service
    monkeypatch.setattr(utils.ffmpeg_service, "FFmpegService", lambda: object())
    worker = w.ScreenTermsWorker(Path("v.mp4"), 120.0)
    got = _record(worker, "progressed", "succeeded", "failed", "finished")
    worker.run()
    assert got == [("progressed", (1, 2)), ("progressed", (2, 2)),
                   ("succeeded", (["PowerSchool", "Teams"],)), ("finished", ())]


def test_screen_terms_failure_finishes(monkeypatch):
    import video.screen_terms

    def boom(*a, **k):
        raise RuntimeError("Tesseract غير موجود")

    monkeypatch.setattr(video.screen_terms, "scan_video", boom)
    import utils.ffmpeg_service
    monkeypatch.setattr(utils.ffmpeg_service, "FFmpegService", lambda: object())
    worker = w.ScreenTermsWorker(Path("v.mp4"), 120.0)
    got = _record(worker, "succeeded", "failed", "finished")
    worker.run()
    assert _kinds(got) == ["failed", "finished"]
    assert "Tesseract" in got[0][1][0]
