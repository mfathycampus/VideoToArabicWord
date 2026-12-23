"""مكتبات NVIDIA للتسريع: كشف الكرت، وتنزيلها لصاحبه وحده، وفحصها قبل الاعتماد.

المثبِّت لا يشحن هذه المكتبات: حجمها نحو 1.25 جيجابايت ولا تنفع إلا من عنده كرت
NVIDIA. وبلاها كان ``ctranslate2`` يرى الكرت (يكفيه برنامج التعريف) ثم يفشل
التفريغ عليه لغياب ``cublas64_12.dll``، فيعمل على المعالج رغم وجود الكرت.

القاعدة في كل ما هنا: **الكرت تسريعٌ اختياري، والمعالج هو الأصل.** لا دالة هنا
ترمي إلى خطّ المعالجة، وكل شكٍّ يعني «استعمل المعالج».

* لا تنزيل بلا ضغطة صريحة (ADR-014)، ومن عنده CUDA 12 مثبّتًا لا يُطلب منه شيء.
* الإصدارات مثبّتة بتجزئة SHA-256 من PyPI (الناشر NVIDIA)، والتنزيل يُستأنف.
* الفحص (``verify``) في **عملية منفصلة**: عطل برنامج التعريف أو مكتبة ناقصة قد
  يُنهي العملية كلها بلا استثناء يُمسك، فلا يُجرَّب داخل البرنامج نفسه.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional, Tuple

from utils.logger import logger

GIB = 1024 ** 3


@dataclass(frozen=True)
class RuntimePackage:
    name: str
    url: str
    size: int
    sha256: str
    libraries: Tuple[str, ...]


#: إصدار cuDNN **يطابق** ``cudnn64_9.dll`` المشحون داخل ``ctranslate2`` في ملف
#: القفل (9.10.2.21): الموزِّع ومكتباته الفرعية يجب أن يكونا من إصدار واحد.
#: ‏``tests/test_gpu_runtime.py`` يُذكّر بمراجعة الرقمين عند ترقية ctranslate2.
#: وcuBLAS 12.8 فأعلى شرطُ كروت RTX 50 (Blackwell).
MATCHED_CTRANSLATE2 = "4.9.0"
RUNTIME_ID = "cublas-12.9.1.4_cudnn-9.10.2.21"
PACKAGES: Tuple[RuntimePackage, ...] = (
    RuntimePackage(
        "nvidia-cublas-cu12",
        "https://files.pythonhosted.org/packages/45/a1/a17fade6567c57452cfc8f967a40"
        "d1035bb9301db52f27808167fbb2be2f/"
        "nvidia_cublas_cu12-12.9.1.4-py3-none-win_amd64.whl",
        553153899,
        "1e5fee10662e6e52bd71dec533fbbd4971bb70a5f24f3bc3793e5c2e9dc640bf",
        ("cublasLt64_12.dll", "cublas64_12.dll")),
    RuntimePackage(
        "nvidia-cudnn-cu12",
        "https://files.pythonhosted.org/packages/3d/90/0bd6e586701b3a890fd38aa71c38"
        "7dab4883d619d6e5ad912ccbd05bfd67/"
        "nvidia_cudnn_cu12-9.10.2.21-py3-none-win_amd64.whl",
        692992268,
        "c6288de7d63e6cf62988f0923f96dc339cea362decb1bf5b3141883392a7d65e",
        # ‏cudnn64_9.dll نفسه مشحون مع ctranslate2، فلا تُنسخ منه نسخة ثانية.
        ("cudnn_graph64_9.dll", "cudnn_ops64_9.dll",
         "cudnn_heuristic64_9.dll", "cudnn_adv64_9.dll",
         "cudnn_engines_precompiled64_9.dll",
         "cudnn_engines_runtime_compiled64_9.dll", "cudnn_cnn64_9.dll")),
)

#: ما يُحمَّل صراحةً قبل التفريغ (بالترتيب: Lt أولًا، تعتمد عليه cublas).
_PRELOAD = ("cublasLt64_12.dll", "cublas64_12.dll")
#: أصغر ذاكرة كرت يُعرض عليها التسريع: turbo يستهلك نحو 2.5GB بدقّة float16.
MIN_VRAM_MB = 3500
#: فشلُ الفحص يُنسى بعد هذا: ربما حُدِّث التعريف أو أُغلقت لعبة تشغل الكرت.
FAILURE_TTL_SECONDS = 24 * 3600
#: إقلاع عملية جديدة وتحميل النموذج من قرص بارد وقراءة مكتبات كبيرة أول مرة.
PROBE_TIMEOUT_SECONDS = 180
#: انقطاعان متتاليان أثناء العمل على الكرت (لا واحد: قد يغلق المستخدم البرنامج).
MAX_INTERRUPTIONS = 2


class GpuRuntimeError(RuntimeError):
    """تعذّر تجهيز مكتبات NVIDIA — رسالة عربية تصلح للعرض."""


@dataclass(frozen=True)
class GpuInfo:
    name: str
    memory_mb: int
    driver: int


# ── الكرت ───────────────────────────────────────────────────────────
@lru_cache(maxsize=1)
def gpu_info() -> Optional[GpuInfo]:
    """اسم أول كرت NVIDIA وذاكرته من برنامج التعريف نفسه، أو ``None``."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        cuda = ctypes.WinDLL("nvcuda.dll")
        if cuda.cuInit(0) != 0:
            return None
        driver, device = ctypes.c_int(0), ctypes.c_int(0)
        cuda.cuDriverGetVersion(ctypes.byref(driver))
        if cuda.cuDeviceGet(ctypes.byref(device), 0) != 0:
            return None
        name = ctypes.create_string_buffer(128)
        cuda.cuDeviceGetName(name, 128, device)
        total = ctypes.c_size_t(0)
        cuda.cuDeviceTotalMem_v2(ctypes.byref(total), device)
        return GpuInfo(name.value.decode("utf-8", "replace") or "NVIDIA",
                       int(total.value // (1024 ** 2)), int(driver.value))
    except Exception as exc:              # noqa: BLE001 — لا تعريف NVIDIA
        logger.debug(f"لا كرت NVIDIA قابلًا للاستعمال: {exc}")
        return None


# ── المكان والتوفّر ───────────────────────────────────────────────────
def runtime_root() -> Path:
    override = os.environ.get("VIDEO_AI_DOC_GPU", "").strip()
    return Path(override) if override else (
        Path.home() / ".cache" / "video_ai_doc" / "gpu")


def runtime_dir() -> Path:
    return runtime_root() / RUNTIME_ID


def _libraries() -> Tuple[str, ...]:
    return tuple(lib for package in PACKAGES for lib in package.libraries)


def is_installed() -> bool:
    """كل المكتبات في مكانها. المجلد يظهر باسمه بعد اكتماله فقط."""
    folder = runtime_dir()
    try:
        return all((folder / lib).is_file() for lib in _libraries())
    except OSError:
        return False


def _system_has_libraries() -> bool:
    """CUDA 12 وcuDNN 9 مثبّتان على النظام ومتاحان في PATH."""
    folders = [Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]

    def found(lib: str) -> bool:
        for folder in folders:
            try:
                if (folder / lib).is_file():
                    return True
            except OSError:
                continue
        return False
    return found("cublas64_12.dll") and found("cudnn_ops64_9.dll")


def ready() -> bool:
    """المكتبات متاحة. خارج ويندوز تُترك لمدير حزم النظام كما كانت."""
    if sys.platform != "win32":
        return True
    return is_installed() or _system_has_libraries()


def should_offer(device_count: int) -> bool:
    """هل يُعرض التنزيل؟ كرتٌ مناسب على ويندوز ومكتباتٌ غائبة."""
    if sys.platform != "win32" or device_count < 1 or ready():
        return False
    info = gpu_info()
    return info is not None and info.memory_mb >= MIN_VRAM_MB


_activated: Optional[str] = None


def activate() -> None:
    """يجعل المكتبات المنزَّلة مرئية لـ ``ctranslate2``. يُكرَّر بلا أثر."""
    global _activated
    if sys.platform != "win32" or not is_installed():
        return
    folder = str(runtime_dir())
    if _activated == folder:
        return
    import ctypes

    os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
    os.add_dll_directory(folder)
    # التحميل بالمسار الكامل: طلبُ المكتبة بعدها بالاسم وحده يجد المحمَّلة،
    # أيًّا كانت قواعد البحث داخل الحزمة المجمّدة.
    for lib in _PRELOAD:
        ctypes.WinDLL(str(runtime_dir() / lib))
    _activated = folder


# ── التنزيل ──────────────────────────────────────────────────────────
def download_bytes() -> int:
    return sum(package.size for package in PACKAGES)


def _partial(package: RuntimePackage) -> Path:
    return runtime_root() / (package.url.rsplit("/", 1)[1] + ".part")


def _staging() -> Path:
    return runtime_root() / (RUNTIME_ID + ".tmp")


def _extracted(package: RuntimePackage) -> bool:
    return (_staging() / (package.name + ".done")).is_file()


def downloaded_bytes() -> int:
    """ما نزل حتى الآن — لشريط التقدّم."""
    if is_installed():
        return download_bytes()
    total = 0
    for package in PACKAGES:
        if _extracted(package):
            total += package.size
            continue
        try:
            total += _partial(package).stat().st_size
        except OSError:
            continue
    return total


def _fetch(package: RuntimePackage, opener: Callable) -> Path:
    """ينزّل الحزمة مستأنفًا ما سبق، ويتحقّق من حجمها وتجزئتها."""
    target = _partial(package)
    have = target.stat().st_size if target.is_file() else 0
    if have > package.size:
        target.unlink()
        have = 0
    if have < package.size:
        headers = {"User-Agent": "VideoToArabicWord"}
        if have:
            headers["Range"] = f"bytes={have}-"
        request = urllib.request.Request(package.url, headers=headers)
        with opener(request, timeout=60) as response:
            resumed = have and getattr(response, "status", 200) == 206
            with target.open("ab" if resumed else "wb") as handle:
                shutil.copyfileobj(response, handle, 1024 * 1024)
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    size = target.stat().st_size
    if size < package.size:
        raise GpuRuntimeError("انقطع التنزيل قبل اكتماله.")
    if size != package.size or digest.hexdigest() != package.sha256:
        target.unlink()
        raise GpuRuntimeError("ملف التنزيل لا يطابق البصمة المنشورة، فحُذف.")
    return target


def install(opener: Optional[Callable] = None) -> None:
    """ينزّل المكتبات ويفكّها. يرمي ``GpuRuntimeError`` برسالة للمستخدم."""
    if is_installed():
        return
    root, staging = runtime_root(), _staging()
    try:
        root.mkdir(parents=True, exist_ok=True)
        # الملف المضغوط والمفكوك معًا، ثم يُحذف المضغوط.
        needed = 3.2 * GIB - downloaded_bytes()
        free = shutil.disk_usage(root).free
        if free < needed:
            raise GpuRuntimeError(
                f"المساحة الحرة غير كافية: {free / GIB:.1f}GB متاحة، "
                f"والمطلوب نحو {needed / GIB:.1f}GB.")
        staging.mkdir(exist_ok=True)
        for package in PACKAGES:
            if _extracted(package):
                continue
            wheel = _fetch(package, opener or urllib.request.urlopen)
            with zipfile.ZipFile(wheel) as archive:
                members = {n.rsplit("/", 1)[-1]: n for n in archive.namelist()}
                for wanted in package.libraries:
                    with archive.open(members[wanted]) as source, \
                            (staging / wanted).open("wb") as out:
                        shutil.copyfileobj(source, out, 1024 * 1024)
                licence = next((n for n in archive.namelist()
                                if n.lower().endswith("license.txt")), None)
                if licence:
                    (staging / (package.name + "-LICENSE.txt")).write_bytes(
                        archive.read(licence))
            (staging / (package.name + ".done")).touch()
            wheel.unlink()
        if runtime_dir().exists():        # بقايا ناقصة: لم تجتز is_installed
            shutil.rmtree(runtime_dir())
        staging.rename(runtime_dir())
    except GpuRuntimeError:
        raise
    except Exception as exc:              # noqa: BLE001 — شبكة أو قرص
        raise GpuRuntimeError(f"تعذّر تنزيل مكتبات كرت الشاشة: {exc}") from exc
    clear_failures()


# ── الفحص والذاكرة ────────────────────────────────────────────────────
def _state_path() -> Path:
    return runtime_root() / "state.json"


def _read_state() -> dict:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(state: dict) -> None:
    try:
        path = _state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:                # يُعاد الفحص المرّة القادمة، لا أكثر
        logger.debug(f"تعذّر حفظ حالة كرت الشاشة: {exc}")


def _key(model: str) -> str:
    """ما يُبطل نتيجةً سابقة متى تغيّر: الكرت والتعريف والمكتبات والنموذج."""
    import ctranslate2

    from version import APP_VERSION

    info = gpu_info()
    card = f"{info.name}/{info.driver}" if info else "?"
    return "|".join((APP_VERSION, ctranslate2.__version__, RUNTIME_ID, card,
                     Path(model).name if Path(model).is_dir() else model))


def _record(model: str, ok: bool, detail: str = "") -> None:
    state = _read_state()
    results = state.setdefault("results", {})
    results[_key(model)] = {"ok": ok, "at": time.time(), "detail": detail[-500:]}
    _write_state(state)


def record_failure(model: str, detail: str) -> None:
    _record(model, False, detail)


def clear_failures() -> None:
    _write_state({})


def _known(model: str) -> Optional[bool]:
    """``True`` نجح، ``False`` فشل حديثًا، ``None`` يحتاج فحصًا."""
    entry = _read_state().get("results", {}).get(_key(model))
    if not isinstance(entry, dict):
        return None
    if entry.get("ok"):
        return True
    age = time.time() - float(entry.get("at") or 0)
    return False if 0 <= age < FAILURE_TTL_SECONDS else None


def trusted(model: str) -> bool:
    """لا فشل حديثًا مسجَّلًا — للعرض (التقدير)، بلا تشغيل فحص."""
    return _known(model) is not False


def probe_command(model: str, compute_type: str) -> list[str]:
    from utils.bundle import is_frozen

    args = ["--gpu-check", model, compute_type]
    if is_frozen():
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve().parents[1] / "app.py"), *args]


def verify(model: str, compute_type: str,
           runner: Optional[Callable[..., subprocess.CompletedProcess]] = None) -> bool:
    """تفريغٌ قصير فعلي على الكرت في عملية منفصلة. النتيجة تُحفظ. لا يرمي."""
    try:
        known = _known(model)
        if known is not None:
            return known
        with tempfile.TemporaryFile() as output:
            try:
                result = (runner or subprocess.run)(
                    probe_command(model, compute_type), stdin=subprocess.DEVNULL,
                    stdout=output, stderr=subprocess.STDOUT,
                    timeout=PROBE_TIMEOUT_SECONDS,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"})
                code: object = result.returncode
            except subprocess.TimeoutExpired:
                code = "timeout"
            output.seek(0)
            detail = output.read().decode("utf-8", "replace").strip()
        ok = code == 0
        _record(model, ok, detail)
        if ok:
            logger.info("فحص كرت الشاشة نجح — التفريغ عليه.")
        else:
            logger.warning(f"فحص كرت الشاشة لم ينجح ({code}): {detail[-300:]}")
        return ok
    except Exception as exc:              # noqa: BLE001 — الشكّ يعني المعالج
        logger.warning(f"تعذّر فحص كرت الشاشة: {exc}")
        return False


def check(model: str, compute_type: str) -> int:
    """جسم ``--gpu-check``: يحمّل النموذج على الكرت ويفرّغ ثانيتين."""
    try:
        import numpy as np
        from faster_whisper import WhisperModel

        activate()
        engine = WhisperModel(model, device="cuda", compute_type=compute_type,
                              local_files_only=True)
        noise = np.random.default_rng(0).normal(0, 0.01, 32000).astype(np.float32)
        segments, _info = engine.transcribe(noise, language="ar", beam_size=5,
                                            word_timestamps=True)
        list(segments)
    except Exception as exc:              # noqa: BLE001 — يُقرأ في العملية الأم
        print(f"{type(exc).__name__}: {exc}")
        return 1
    print("GPU_OK")
    return 0


# ── حارس الانقطاع ─────────────────────────────────────────────────────
class running_on_gpu:
    """يعلّم أن التفريغ جارٍ على الكرت.

    لو أنهى عطلٌ في التعريف البرنامجَ كلَّه بقيت العلامة. مرّتان متتاليتان
    تعنيان أن الكرت هو السبب، فتعود المهمّة التالية إلى المعالج.
    """

    def __init__(self, model: str) -> None:
        self.model = model

    def __enter__(self) -> "running_on_gpu":
        state = _read_state()
        state["interrupted"] = int(state.get("interrupted") or 0) + 1
        _write_state(state)
        return self

    def __exit__(self, *_exc) -> None:
        state = _read_state()
        state.pop("interrupted", None)
        _write_state(state)


def repeatedly_interrupted(model: str) -> bool:
    state = _read_state()
    if int(state.get("interrupted") or 0) < MAX_INTERRUPTIONS:
        return False
    state.pop("interrupted", None)
    _write_state(state)
    record_failure(model, "توقّف البرنامج مرّتين أثناء العمل على الكرت")
    return True
