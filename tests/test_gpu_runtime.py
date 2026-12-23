"""1.30.0: كرت NVIDIA تسريعٌ اختياري — كل عطلٍ فيه يعود إلى المعالج بصمت."""
import hashlib
import io
import os
import re
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from audio.transcriber import TranscriptionEngine
from config.settings import TranscriptionConfig
from utils import gpu_runtime
from utils.gpu_manager import GPUManager

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("VIDEO_AI_DOC_GPU", str(tmp_path / "gpu"))


# ── التنزيل ──────────────────────────────────────────────────────────
def _package(name, libraries, payload=b"x" * 5000):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for lib in libraries:
            archive.writestr(f"nvidia/bin/{lib}", payload)
        archive.writestr(f"{name}.dist-info/License.txt", b"licence")
    data = buffer.getvalue()
    return gpu_runtime.RuntimePackage(
        name, f"https://files.pythonhosted.org/{name}.whl", len(data),
        hashlib.sha256(data).hexdigest(), tuple(libraries)), data


class _Response(io.BytesIO):
    status = 200


@pytest.fixture
def server(monkeypatch):
    built = [_package("a", ["one.dll", "two.dll"]), _package("b", ["three.dll"])]
    monkeypatch.setattr(gpu_runtime, "PACKAGES", tuple(p for p, _ in built))
    files = {p.url: data for p, data in built}
    requests = []

    def opener(request, timeout=0):
        requests.append(request)
        data = files[request.full_url]
        header = request.get_header("Range")
        if header:
            response = _Response(data[int(header[6:-1]):])
            response.status = 206
            return response
        return _Response(data)
    return SimpleNamespace(files=files, requests=requests, opener=opener)


def test_install_extracts_only_the_libraries_and_cleans_up(server):
    assert not gpu_runtime.is_installed()
    gpu_runtime.install(server.opener)
    assert gpu_runtime.is_installed()
    names = {p.name for p in gpu_runtime.runtime_dir().iterdir()}
    assert {"one.dll", "two.dll", "three.dll", "a-LICENSE.txt"} <= names
    assert not list(gpu_runtime.runtime_root().glob("*.part"))
    gpu_runtime.install(server.opener)                 # لا تنزيل ثانٍ
    assert len(server.requests) == 2


def test_an_interrupted_download_resumes(server):
    package = gpu_runtime.PACKAGES[0]
    gpu_runtime.runtime_root().mkdir(parents=True)
    gpu_runtime._partial(package).write_bytes(server.files[package.url][:100])
    assert gpu_runtime.downloaded_bytes() == 100
    gpu_runtime.install(server.opener)
    assert server.requests[0].get_header("Range") == "bytes=100-"
    assert gpu_runtime.is_installed()


def test_a_tampered_download_is_deleted_and_never_installed(server):
    package = gpu_runtime.PACKAGES[0]
    server.files[package.url] = b"z" * package.size
    with pytest.raises(gpu_runtime.GpuRuntimeError, match="البصمة"):
        gpu_runtime.install(server.opener)
    assert not gpu_runtime.is_installed()
    assert not gpu_runtime._partial(package).exists()


def test_a_dropped_connection_keeps_what_arrived(server):
    package = gpu_runtime.PACKAGES[0]
    full = server.files[package.url]
    server.files[package.url] = full[:200]
    with pytest.raises(gpu_runtime.GpuRuntimeError, match="انقطع"):
        gpu_runtime.install(server.opener)
    assert gpu_runtime._partial(package).stat().st_size == 200


def test_a_full_disk_is_refused_before_downloading(server, monkeypatch):
    monkeypatch.setattr(gpu_runtime.shutil, "disk_usage",
                        lambda _p: SimpleNamespace(free=1024))
    with pytest.raises(gpu_runtime.GpuRuntimeError, match="المساحة"):
        gpu_runtime.install(server.opener)
    assert not server.requests


# ── العرض ───────────────────────────────────────────────────────────
def test_offer_only_to_a_suitable_card_without_libraries(monkeypatch):
    monkeypatch.setattr(gpu_runtime.sys, "platform", "win32")
    monkeypatch.setattr(gpu_runtime, "ready", lambda: False)
    monkeypatch.setattr(gpu_runtime, "gpu_info",
                        lambda: gpu_runtime.GpuInfo("RTX 5060", 8151, 12080))
    assert gpu_runtime.should_offer(1)
    assert not gpu_runtime.should_offer(0)                       # لا كرت
    monkeypatch.setattr(gpu_runtime, "gpu_info",
                        lambda: gpu_runtime.GpuInfo("MX150", 2048, 12080))
    assert not gpu_runtime.should_offer(1)                       # ذاكرة قليلة
    monkeypatch.setattr(gpu_runtime, "ready", lambda: True)
    assert not gpu_runtime.should_offer(1)                       # موجودة


def test_a_card_without_libraries_is_not_available(monkeypatch):
    monkeypatch.setattr("utils.gpu_manager.cuda_device_count", lambda: 1)
    monkeypatch.setattr(gpu_runtime, "ready", lambda: False)
    assert not GPUManager.is_cuda_available()
    assert GPUManager.resolve_device_config("auto")[0] == "cpu"


# ── الفحص ───────────────────────────────────────────────────────────
def _runner(code, calls):
    def run(command, **_kwargs):
        calls.append(command)
        if code == "timeout":
            raise subprocess.TimeoutExpired(command, 1)
        return SimpleNamespace(returncode=code)
    return run


def test_probe_result_is_remembered():
    calls = []
    assert gpu_runtime.verify("m", "float16", _runner(0, calls))
    assert gpu_runtime.verify("m", "float16", _runner(1, calls))
    assert len(calls) == 1


@pytest.mark.parametrize("code", [1, -1073740791, "timeout"])
def test_failed_probe_means_cpu_then_expires(code, monkeypatch):
    calls = []
    assert not gpu_runtime.verify("m", "float16", _runner(code, calls))
    assert not gpu_runtime.trusted("m")
    assert not gpu_runtime.verify("m", "float16", _runner(0, calls))
    assert len(calls) == 1
    later = gpu_runtime.time.time() + gpu_runtime.FAILURE_TTL_SECONDS + 1
    monkeypatch.setattr(gpu_runtime.time, "time", lambda: later)
    assert gpu_runtime.verify("m", "float16", _runner(0, calls))


def test_two_interruptions_in_a_row_disable_the_card():
    for _ in range(2):
        gpu_runtime.running_on_gpu("m").__enter__()    # البرنامج انتهى فجأة
    assert gpu_runtime.repeatedly_interrupted("m")
    assert not gpu_runtime.trusted("m")


def test_a_clean_run_resets_the_interruption_counter():
    gpu_runtime.running_on_gpu("m").__enter__()
    with gpu_runtime.running_on_gpu("m"):
        pass
    assert not gpu_runtime.repeatedly_interrupted("m")


# ── التفريغ ──────────────────────────────────────────────────────────
@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr("utils.gpu_manager.cuda_device_count", lambda: 1)
    monkeypatch.setattr(gpu_runtime, "ready", lambda: True)
    item = TranscriptionEngine(TranscriptionConfig(model_size="m"))
    item.devices = []
    item.gpu_error = None

    def run(_audio, device, _compute, _cancel, _progress, fallback, *_rest):
        item.devices.append(device)
        if device == "cuda" and item.gpu_error:
            raise item.gpu_error
        return SimpleNamespace(device=device, fallback=fallback)
    monkeypatch.setattr(item, "_run", run)
    return item


def test_a_working_card_is_used(engine, monkeypatch):
    monkeypatch.setattr(gpu_runtime, "verify", lambda *_a: True)
    assert engine.transcribe(Path("a.wav")).device == "cuda"
    assert engine.devices == ["cuda"]


def test_a_card_that_fails_its_probe_is_never_touched(engine, monkeypatch):
    monkeypatch.setattr(gpu_runtime, "verify", lambda *_a: False)
    assert engine.transcribe(Path("a.wav")).device == "cpu"
    assert engine.devices == ["cpu"]


@pytest.mark.parametrize("error", [
    RuntimeError("Library cublas64_12.dll is not found or cannot be loaded"),
    RuntimeError("CUDA failed with error out of memory"),
    OSError("[WinError 126] The specified module could not be found"),
    MemoryError(),
])
def test_any_failure_on_the_card_finishes_on_the_cpu(engine, monkeypatch, error):
    monkeypatch.setattr(gpu_runtime, "verify", lambda *_a: True)
    engine.gpu_error = error
    assert engine.transcribe(Path("a.wav")).device == "cpu"
    assert engine.devices == ["cuda", "cpu"]
    # ذاكرةٌ مشغولة عارضة؛ مكتبةٌ لا تُحمَّل ليست كذلك.
    assert gpu_runtime.trusted("m") == ("cublas" not in str(error))


def test_cancelling_on_the_card_does_not_restart_on_the_cpu(engine, monkeypatch):
    from core.exceptions import PipelineCancelledError
    monkeypatch.setattr(gpu_runtime, "verify", lambda *_a: True)
    engine.gpu_error = PipelineCancelledError("أُلغي")
    with pytest.raises(PipelineCancelledError):
        engine.transcribe(Path("a.wav"))
    assert engine.devices == ["cuda"]


def test_without_a_card_nothing_is_probed(engine, monkeypatch):
    monkeypatch.setattr("utils.gpu_manager.cuda_device_count", lambda: 0)
    monkeypatch.setattr(gpu_runtime, "verify",
                        lambda *_a: pytest.fail("لا فحص بلا كرت"))
    messages = []
    result = engine.transcribe(Path("a.wav"),
                               progress_callback=lambda _f, m: messages.append(m))
    assert result.device == "cpu" and result.fallback is False and not messages


# ── الواجهة ──────────────────────────────────────────────────────────
def test_the_offer_follows_the_card_and_the_dismissal(monkeypatch, tmp_path):
    pytest.importorskip("PyQt6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    from config.settings import AppConfig
    from ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    assert app is not None
    window = MainWindow(AppConfig(), tmp_path / "config.yaml")
    window._refresh_gpu_offer()
    assert window.gpu_banner.isHidden() and window.gpu_button.isHidden()

    monkeypatch.setattr(gpu_runtime, "should_offer", lambda _count: True)
    monkeypatch.setattr(gpu_runtime, "gpu_info",
                        lambda: gpu_runtime.GpuInfo("RTX 5060", 8151, 12080))
    window._refresh_gpu_offer()
    assert not window.gpu_banner.isHidden() and "RTX 5060" in window.gpu_label.text()
    window._dismiss_gpu_offer()
    window._refresh_gpu_offer()
    assert window.gpu_banner.isHidden() and not window.gpu_button.isHidden()

    window.config.policy_locked = {"allow_model_download": "ممنوع"}
    window._refresh_gpu_offer()
    assert window.gpu_button.isHidden()


def test_cpu_history_does_not_estimate_a_gpu_job():
    from core.stats import JobFact, measured_processing_ratio
    facts = [JobFact(key="k", at="2026-11-01T10:00:00", status="completed",
                     duration_seconds=3600, elapsed_seconds=7200, engine="e",
                     model="m")]
    assert measured_processing_ratio(facts, engine="e", model="m").ratio == 2
    assert measured_processing_ratio(facts, engine="e", model="m", on_gpu=True) is None


# ── حارس الإصدارات ────────────────────────────────────────────────────
def test_library_versions_are_reviewed_with_ctranslate2():
    """ترقية ctranslate2 قد تغيّر cudnn64_9.dll المشحون معه: راجع PACKAGES."""
    lock = (ROOT / "requirements.lock.txt").read_text(encoding="utf-8")
    shipped = re.search(r"^ctranslate2==(\S+)", lock, re.M).group(1)
    assert shipped == gpu_runtime.MATCHED_CTRANSLATE2
