"""تمييز المتحدّثين: من تكلّم ومتى — محليًّا، بلا PyTorch وبلا إرسال شيء.

**ما يفعله:** يقسم الصوت إلى أدوار كلام (‏pyannote segmentation-3.0)،
ويستخرج بصمة صوت لكل دور (‏3D-Speaker ERes2Net)، ثم يجمع الأدوار
المتشابهة في متحدّثين. كل ذلك عبر ``sherpa-onnx``.

**لماذا في عملية منفصلة** (‏``app.py --diarize``): ``sherpa-onnx`` يشحن
``onnxruntime.dll`` خاصًّا به (1.28)، وfaster-whisper يحمّل
``onnxruntime`` 1.31 لمرشّح الصوت (VAD). على ويندوز تُحلّ مكتبةٌ تحمل
الاسم نفسه إلى ما حُمّل أولًا، فالمهمّة الثانية في الجلسة نفسها كانت
ستجد النسخة الخاطئة. في عملية مستقلّة لكلٍّ نسخته، والإلغاء إنهاؤها.

**التسمية:** المتحدّث الأطول كلامًا «المعلّم»، والبقية «طالب 1»، «طالب 2»…
بترتيب أول ظهور. وإن لم يأخذ الأطول كلامًا أغلب الوقت (اجتماع، مناظرة) فالكلّ
«متحدّث 1»، «متحدّث 2»… الأسماء قابلة للتغيير في الإعداد (‏``speakers``).

**النماذج:** 47MB تُنزّل مرّة من إصدارات sherpa-onnx على GitHub بتجزئة
SHA-256 ثابتة، وبإذن المستخدم نفسه الذي يأذن بتنزيل نموذج التفريغ.
لا تنزيل بلا إذن (ADR-014).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from config.schemas import AudioSegment, TranscriptionResult

_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"


@dataclass(frozen=True)
class ModelFile:
    name: str                 # اسم الملف في مجلد النماذج
    url: str
    sha256: str               # تجزئة ما يُنزَّل (الأرشيف إن كان أرشيفًا)
    megabytes: float
    member: str = ""          # الملف داخل الأرشيف، إن كان أرشيفًا


SEGMENTATION = ModelFile(
    name="pyannote-segmentation-3.0.onnx",
    url=f"{_RELEASES}/speaker-segmentation-models/"
        "sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
    sha256="24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
    megabytes=7.0,
    member="sherpa-onnx-pyannote-segmentation-3-0/model.onnx",
)
#: بصمة الصوت. اختيرت بالقياس على تسجيل بأربعة متحدّثين مرجعيّ من sherpa-onnx:
#: طابقت الأدوار العشرة كلّها بعتبة 0.5، و``wespeaker_en_voxceleb_resnet34``
#: جمع الأربعة في متحدّث واحد بالعتبة نفسها.
EMBEDDING = ModelFile(
    name="3dspeaker-eres2net-base-16k.onnx",
    url=f"{_RELEASES}/speaker-recongition-models/"
        "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
    sha256="f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498",
    megabytes=39.6,
)
MODELS = (SEGMENTATION, EMBEDDING)
#: ملفٌّ مرجعيّ من sherpa-onnx (أربعة متحدّثين، 57 ثانية) — للاختبار وحده.
REFERENCE_WAV = ModelFile(
    name="four-speakers-zh.wav",
    url=f"{_RELEASES}/speaker-segmentation-models/0-four-speakers-zh.wav",
    sha256="bedf036caed208386c67b4ef4b11f83d74dd0d420b102163a1c33cd09cde7010",
    megabytes=1.8,
)

DEFAULT_THRESHOLD = 0.5
SAMPLE_RATE = 16000


class DiarizationUnavailable(RuntimeError):
    """النماذج غير مثبّتة ولا إذن بتنزيلها، أو sherpa-onnx غير مثبّتة."""


class DiarizationFailed(RuntimeError):
    """فشل التشغيل نفسه (ملفّ صوت تالف، عملية انتهت بخطأ…)."""


@dataclass(frozen=True)
class Turn:
    start: float
    end: float
    speaker: int


# ── النماذج ──────────────────────────────────────────────────────────
def models_dir() -> Path:
    env = os.environ.get("VIDEO_AI_DOC_DIARIZATION")
    if env:
        return Path(env)
    return Path.home() / ".cache" / "video_ai_doc" / "diarization"


def model_path(model: ModelFile, root: Optional[Path] = None) -> Path:
    return (root or models_dir()) / model.name


def engine_installed() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("sherpa_onnx") is not None
    except (ImportError, ValueError):
        return False


def models_present(root: Optional[Path] = None) -> bool:
    return all(model_path(m, root).is_file() and model_path(m, root).stat().st_size > 0
               for m in MODELS)


def download_megabytes(root: Optional[Path] = None) -> float:
    return sum(m.megabytes for m in MODELS if not model_path(m, root).is_file())


def _fetch(url: str, destination: Path, sha256: str,
           opener: Callable = urllib.request.urlopen) -> None:
    """ينزّل إلى ملفّ مؤقّت ويتحقّق من التجزئة قبل أن يضعه في مكانه."""
    from version import APP_VERSION

    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    digest = hashlib.sha256()
    request = urllib.request.Request(url, headers={"User-Agent": f"Maeen/{APP_VERSION}"})
    with opener(request, timeout=120) as response, open(partial, "wb") as handle:
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            handle.write(chunk)
            digest.update(chunk)
    if digest.hexdigest() != sha256:
        partial.unlink(missing_ok=True)
        raise DiarizationFailed(
            f"تجزئة نموذج تمييز المتحدّثين لا تطابق المتوقَّع — حُذف الملفّ ولم "
            f"يُستعمل ({destination.name}).")
    partial.replace(destination)


def ensure_models(allow_download: bool, root: Optional[Path] = None,
                  progress: Optional[Callable[[str], None]] = None,
                  opener: Callable = urllib.request.urlopen,
                  extra: Sequence[ModelFile] = ()) -> Path:
    """يعيد مجلد النماذج بعد التأكّد من وجودها، وينزّل الناقص إن أُذن."""
    root = root or models_dir()
    root.mkdir(parents=True, exist_ok=True)
    # ملف صفر بايت «موجود» بلا محتوى: كان يمنع إعادة التنزيل للأبد.
    missing = [m for m in (*MODELS, *extra)
               if not model_path(m, root).is_file()
               or model_path(m, root).stat().st_size == 0]
    if not missing:
        return root
    if not allow_download:
        size = sum(m.megabytes for m in missing)
        raise DiarizationUnavailable(
            f"نموذج تمييز المتحدّثين غير مثبّت ({size:.0f}MB). ابدأ المعالجة من "
            "النافذة الرئيسية وأجب «نعم» على سؤال التنزيل، أو أوقف تمييز المتحدّثين.")
    for model in missing:
        if progress:
            progress(f"تنزيل نموذج تمييز المتحدّثين ({model.megabytes:.0f}MB)…")
        target = model_path(model, root)
        if not model.member:
            _fetch(model.url, target, model.sha256, opener)
            continue
        with tempfile.TemporaryDirectory() as scratch:
            archive = Path(scratch) / "model.tar.bz2"
            _fetch(model.url, archive, model.sha256, opener)
            with tarfile.open(archive, "r:bz2") as bundle:
                try:
                    source = bundle.extractfile(model.member)
                except KeyError:
                    source = None
                if source is None:
                    raise DiarizationFailed(f"{model.member} غير موجود في الأرشيف.")
                partial = target.with_name(target.name + ".part")
                partial.write_bytes(source.read())
                partial.replace(target)
    return root


# ── التشغيل ──────────────────────────────────────────────────────────
def _read_wav(path: Path):
    import wave

    import numpy as np

    with wave.open(str(path), "rb") as handle:
        if handle.getframerate() != SAMPLE_RATE or handle.getnchannels() != 1 \
                or handle.getsampwidth() != 2:
            raise DiarizationFailed(
                "تمييز المتحدّثين يحتاج WAV أحادي 16kHz بعمق 16 بت "
                f"(وُجد {handle.getframerate()}Hz، {handle.getnchannels()} قناة).")
        frames = handle.readframes(handle.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def run_diarization(wav_path: Path, num_speakers: int = 0,
                    threshold: float = DEFAULT_THRESHOLD,
                    root: Optional[Path] = None,
                    threads: Optional[int] = None) -> List[Turn]:
    """يشغّل sherpa-onnx في هذه العملية. الواجهة تستدعيه عبر ``diarize``."""
    if not engine_installed():
        raise DiarizationUnavailable(
            "مكتبة تمييز المتحدّثين (sherpa-onnx) غير مثبّتة.")
    if not models_present(root):
        raise DiarizationUnavailable("نموذج تمييز المتحدّثين غير مثبّت.")
    import sherpa_onnx

    threads = threads or max(1, min(4, (os.cpu_count() or 2) - 1))
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(model_path(SEGMENTATION, root))),
            num_threads=threads),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(model_path(EMBEDDING, root)), num_threads=threads),
        clustering=sherpa_onnx.FastClusteringConfig(
            num_clusters=num_speakers if num_speakers > 0 else -1,
            threshold=threshold),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    if not config.validate():
        raise DiarizationFailed("إعداد تمييز المتحدّثين غير صالح.")
    engine = sherpa_onnx.OfflineSpeakerDiarization(config)
    samples = _read_wav(Path(wav_path))
    if len(samples) < SAMPLE_RATE:          # أقلّ من ثانية: لا أدوار
        return []
    result = engine.process(samples).sort_by_start_time()
    return [Turn(float(r.start), float(r.end), int(r.speaker)) for r in result]


# ── كشف سريع: هل الصوت كلّه لمتحدّث واحد؟ ───────────────────────────
#: التمييز الكامل يعالج كل ثانية تقطيعًا وبصمات (قيس 2026-12-25: 57 ثانية
#: صوت أخذت 40.7 ثانية على آلة ضعيفة)، ومحاضرةٌ بصوت واحد تدفع الثمن كلّه
#: لتخرج بلا أسماء أصلًا. الكشف يأخذ بصمات عيّنات قصيرة موزّعة على الكلام
#: (6 ثوانٍ × 28 عيّنة كحدّ أقصى، قيس 0.52 ثانية للعيّنة) فكلفته ثابتة مهما
#: طال التسجيل. إن تشابهت العيّنات كلّها فصوتٌ واحد ويُتخطّى التمييز؛ وأيّ
#: عيّنة غريبة — متحدّث ثانٍ أو ضجيج أو موسيقى — تُعيدنا للتمييز الكامل،
#: فالخطأ الممكن في اتجاه الوقت لا في اتجاه الجودة. على الملف المرجعي
#: بأربعة متحدّثين: تشابه الصوت نفسه ≥0.646 وبين الأصوات ≤0.196، فعتبة
#: 0.40 في منتصف فجوة واسعة.
PROBE_MAX_SAMPLES = 28
PROBE_WINDOW_SECONDS = 6.0
PROBE_MIN_SPEECH_SECONDS = 180.0
PROBE_SAME_SPEAKER_COSINE = 0.40


def probe_windows(speech: Sequence[Tuple[float, float]],
                  max_samples: int = PROBE_MAX_SAMPLES,
                  window: float = PROBE_WINDOW_SECONDS
                  ) -> List[Tuple[float, float]]:
    """نوافذ عيّنات موزّعة بانتظام على زمن الكلام لا على زمن الملف.

    ``speech`` مقاطع الكلام من التفريغ (بداية، نهاية) بزمن الصوت نفسه.
    فارغة إن كان الكلام أقصر من أن يستحقّ الكشف — التمييز الكامل عندها رخيص.
    """
    spans = [(float(a), float(b)) for a, b in speech if b - a >= 1.0]
    total = sum(b - a for a, b in spans)
    if total < PROBE_MIN_SPEECH_SECONDS or max_samples < 2:
        return []
    count = min(max_samples, int(total // window))
    if count < 2:
        return []
    windows: List[Tuple[float, float]] = []
    for i in range(count):
        # مركز العيّنة عند (i+0.5)/count من زمن الكلام المتراكم.
        target = (i + 0.5) * total / count
        walked = 0.0
        for start, end in spans:
            if walked + (end - start) >= target:
                centre = start + (target - walked)
                lo = max(0.0, centre - window / 2)
                windows.append((lo, lo + window))
                break
            walked += end - start
    return windows


def probe_verdict(embeddings: Sequence[Sequence[float]]) -> Tuple[bool, float]:
    """``(صوت واحد؟، أدنى تشابه مع العيّنة الوسطى)`` من بصمات العيّنات."""
    import math

    vectors = []
    for emb in embeddings:
        norm = math.sqrt(sum(float(x) * float(x) for x in emb))
        if norm > 0:
            vectors.append([float(x) / norm for x in emb])
    if len(vectors) < 2:
        return False, 0.0

    def cosine(a, b):
        return sum(x * y for x, y in zip(a, b))

    # الوسطى: أعلى متوسّط تشابه مع البقية — لا تتأثّر بعيّنة شاذّة واحدة.
    medoid = max(vectors, key=lambda v: sum(cosine(v, u) for u in vectors))
    worst = min(cosine(medoid, v) for v in vectors)
    return worst >= PROBE_SAME_SPEAKER_COSINE, worst


def run_probe(wav_path: Path, windows: Sequence[Tuple[float, float]],
              root: Optional[Path] = None,
              threads: Optional[int] = None) -> Tuple[bool, float]:
    """بصمات العيّنات وحكمها، في هذه العملية (تُستدعى عبر العملية المنفصلة)."""
    if not engine_installed():
        raise DiarizationUnavailable(
            "مكتبة تمييز المتحدّثين (sherpa-onnx) غير مثبّتة.")
    if not model_path(EMBEDDING, root).is_file():
        raise DiarizationUnavailable("نموذج بصمة الصوت غير مثبّت.")
    import sherpa_onnx

    threads = threads or max(1, min(4, (os.cpu_count() or 2) - 1))
    extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(model_path(EMBEDDING, root)), num_threads=threads))
    samples = _read_wav(Path(wav_path))
    embeddings = []
    for start, end in windows:
        chunk = samples[int(start * SAMPLE_RATE):int(end * SAMPLE_RATE)]
        if len(chunk) < SAMPLE_RATE:        # أقلّ من ثانية: لا بصمة يعوَّل عليها
            continue
        stream = extractor.create_stream()
        stream.accept_waveform(SAMPLE_RATE, chunk)
        stream.input_finished()
        embeddings.append(list(extractor.compute(stream)))
    return probe_verdict(embeddings)


def diarize_command(wav_path: Path, out_path: Path, num_speakers: int,
                    threshold: float) -> List[str]:
    """البرنامج نفسه بوضع التمييز: الحزمة المجمّدة أو ``app.py`` من المصدر."""
    from utils.bundle import is_frozen

    args = ["--diarize", str(wav_path), str(out_path),
            "--speakers", str(int(num_speakers)), "--threshold", str(threshold)]
    if is_frozen():
        return [sys.executable, *args]
    app_script = Path(__file__).resolve().parents[1] / "app.py"
    return [sys.executable, str(app_script), *args]


def _wav_duration(path: Path) -> float:
    import wave

    try:
        with wave.open(str(path), "rb") as handle:
            return handle.getnframes() / float(handle.getframerate() or SAMPLE_RATE)
    except (OSError, wave.Error):
        return 0.0


def _probe_subprocess(wav_path, windows, cancel_check) -> bool:
    """الكشف في عملية منفصلة كالتمييز. أيّ فشل = «ليس صوتًا واحدًا» أمانًا."""
    import time

    scratch = None
    try:
        fd, name = tempfile.mkstemp(prefix=".probe-", suffix=".json",
                                    dir=str(Path(wav_path).parent))
        os.close(fd)
        out = Path(name)
    except OSError:
        scratch = tempfile.TemporaryDirectory()
        out = Path(scratch.name) / "probe.json"
    try:
        from utils.bundle import is_frozen

        args = ["--diarize-probe", str(wav_path), str(out),
                "--windows", json.dumps([[round(a, 3), round(b, 3)]
                                          for a, b in windows])]
        if is_frozen():
            command = [sys.executable, *args]
        else:
            app_script = Path(__file__).resolve().parents[1] / "app.py"
            command = [sys.executable, str(app_script), *args]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        process = subprocess.Popen(command, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, creationflags=flags,
                                   env=env)
        while process.poll() is None:
            if cancel_check is not None and cancel_check():
                process.kill()
                process.wait()
                raise InterruptedError("أُلغي تمييز المتحدّثين.")
            time.sleep(0.2)
        if process.returncode != 0 or not out.exists() or out.stat().st_size == 0:
            return False
        return bool(json.loads(out.read_text(encoding="utf-8")).get("single"))
    except InterruptedError:
        raise
    except Exception:                                   # noqa: BLE001
        return False
    finally:
        out.unlink(missing_ok=True)
        if scratch is not None:
            scratch.cleanup()


def diarize(wav_path: Path, num_speakers: int = 0,
            threshold: float = DEFAULT_THRESHOLD,
            cancel_check: Optional[Callable[[], bool]] = None,
            runner: Optional[Callable[..., List[Turn]]] = None,
            timeout_seconds: float = 6 * 3600,
            probe: Optional[Sequence[Tuple[float, float]]] = None) -> List[Turn]:
    """يشغّل التمييز في عملية منفصلة ويعيد الأدوار.

    ``runner`` للاختبارات: يُنادى بدل العملية المنفصلة. ``probe`` نوافذ
    الكشف السريع (انظر ``probe_windows``): في التقدير التلقائي وحده، فإن
    حكم الكشف بصوت واحد أُعيد دورٌ واحد بلا تمييز كامل.
    """
    if runner is not None:
        return runner(wav_path, num_speakers=num_speakers, threshold=threshold)
    import time

    if probe and num_speakers == 0:
        single = _probe_subprocess(wav_path, probe, cancel_check)
        if single:
            duration = _wav_duration(Path(wav_path))
            return [Turn(0.0, duration, 0)] if duration > 0 else []

    # ملف الأدوار بجانب الصوت في مجلد المهمة الثابت، لا في مجلد نظام مؤقت:
    # التمييز الطويل قد ينتهي بعد أن يمسح منظّف النظام %TEMP% فتضيع النتيجة
    # كلها عند الكتابة (رُصد عند محمد 2026-12-24). اسم فريد وحذف بعد القراءة،
    # ورجوع للمجلد المؤقت إن تعذّرت الكتابة بجانب الصوت.
    scratch = None
    try:
        fd, name = tempfile.mkstemp(prefix=".turns-", suffix=".json",
                                    dir=str(Path(wav_path).parent))
        os.close(fd)
        out = Path(name)
    except OSError:
        scratch = tempfile.TemporaryDirectory()
        out = Path(scratch.name) / "turns.json"
    try:
        command = diarize_command(wav_path, out, num_speakers, threshold)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # ما تطبعه العملية يُقرأ UTF-8: كونسول ويندوز cp1252 يُسقط أول رسالة
        # عربية فتصل «UnicodeEncodeError» بدل السبب (رُصد في CI على ويندوز).
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        process = subprocess.Popen(command, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, creationflags=flags,
                                   env=env)
        deadline = time.monotonic() + timeout_seconds
        while process.poll() is None:
            if cancel_check is not None and cancel_check():
                process.kill()
                process.wait()
                raise InterruptedError("أُلغي تمييز المتحدّثين.")
            if time.monotonic() > deadline:
                process.kill()
                process.wait()
                raise DiarizationFailed("تجاوز تمييز المتحدّثين المهلة.")
            time.sleep(0.2)
        output = (process.stdout.read() if process.stdout else b"").decode(
            "utf-8", "replace").strip()
        if process.returncode != 0 or not out.exists() or out.stat().st_size == 0:
            raise DiarizationFailed(
                output.splitlines()[-1] if output else
                f"انتهت عملية تمييز المتحدّثين بالرمز {process.returncode}.")
        return turns_from_json(out.read_text(encoding="utf-8"))
    finally:
        out.unlink(missing_ok=True)
        if scratch is not None:
            scratch.cleanup()


def turns_to_json(turns: Iterable[Turn]) -> str:
    return json.dumps([[round(t.start, 3), round(t.end, 3), t.speaker] for t in turns])


def turns_from_json(text: str) -> List[Turn]:
    return [Turn(float(a), float(b), int(c)) for a, b, c in json.loads(text)]


# ── من الأدوار إلى المقاطع ────────────────────────────────────────────
def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


#: في التقدير التلقائي، أكثر من هذا العدد من المتحدّثين علامةُ تشظٍّ لا حقيقة:
#: رُصد (1.28.0، مناظرة عبر مكالمة فيديو، 10 دقائق، أربعة ظاهرون): 17 متحدّثًا،
#: عشرةٌ منهم أقلّ من 15 ثانية لكلٍّ. الصراخ والكلام المتداخل وضغط صوت
#: المكالمة يقسم الصوت الواحد بصماتٍ متباعدة.
MAX_PLAUSIBLE_SPEAKERS = 8
#: عند التشظّي: متحدّثٌ مجموع كلامه أقلّ من هذه النسبة من الكلام كلّه (ولا أقلّ
#: من ``MIN_FOLD_SECONDS``) يُعاد كل دورٍ له إلى أقرب دورٍ زمنًا لمتحدّث رئيس.
#: لا يُمسّ صفٌّ بستّة طلاب يسأل كلٌّ منهم سؤالًا: التشظّي شرطٌ قبل الدمج.
MINOR_SPEAKER_SHARE = 0.03
MIN_FOLD_SECONDS = 5.0
#: نصيب الأطول كلامًا تحته لا «معلّم» في التسجيل: اجتماعٌ أو مناظرة. في
#: الحصّة يأخذ المعلّم أغلب الوقت؛ في المناظرة المذكورة أعلاه أخذ أطولهم 49٪.
TEACHER_MIN_SHARE = 0.60


def _talk_time(turns: Sequence[Turn]) -> Dict[int, float]:
    talk: Dict[int, float] = {}
    for turn in turns:
        talk[turn.speaker] = talk.get(turn.speaker, 0.0) + (turn.end - turn.start)
    return talk


def fold_minor_speakers(turns: Sequence[Turn]) -> List[Turn]:
    """يدمج المتحدّثين الضئيلين في الرئيسيّين حين يدلّ عددهم على تشظٍّ.

    يُستعمل في التقدير التلقائي وحده: من حدّد عدد المتحدّثين حدّده sherpa.
    كل دورٍ لضئيل يأخذ متحدّث أقرب دورٍ رئيسيّ إليه زمنًا — الكلام المتداخل
    يقع عادةً بين دورين لمن يتجادلان.
    """
    talk = _talk_time(turns)
    if len(talk) <= MAX_PLAUSIBLE_SPEAKERS:
        return list(turns)
    total = sum(talk.values())
    floor = max(MIN_FOLD_SECONDS, MINOR_SPEAKER_SHARE * total)
    major = {s for s, t in talk.items() if t >= floor}
    if len(major) < 2:
        # كلّهم ضئيلون إلا واحدًا: لا دليل على من هو من. يُترك كما هو.
        return list(turns)
    anchors = [t for t in turns if t.speaker in major]

    def gap(a: Turn, b: Turn) -> float:
        return max(0.0, max(a.start, b.start) - min(a.end, b.end))

    folded: List[Turn] = []
    for turn in turns:
        if turn.speaker in major:
            folded.append(turn)
            continue
        nearest = min(anchors, key=lambda a: (gap(turn, a), abs(a.start - turn.start)))
        folded.append(Turn(turn.start, turn.end, nearest.speaker))
    return folded


def speaker_labels(turns: Sequence[Turn], main_label: str = "المعلّم",
                   other_label: str = "طالب",
                   neutral_label: Optional[str] = None) -> Dict[int, str]:
    """الأطول كلامًا ``main_label``، والبقية مرقّمون بترتيب أول ظهور.

    متحدّث واحد: لا تسمية لأحد — «المعلّم:» أمام كل فقرة ضجيج لا معلومة.

    ``neutral_label``: إن لم يبلغ نصيب الأطول كلامًا ``TEACHER_MIN_SHARE`` فليس
    في التسجيل معلّمٌ وطلاب — الكلّ «متحدّث 1»، «متحدّث 2» بترتيب الظهور.
    """
    talk: Dict[int, float] = {}
    first: Dict[int, float] = {}
    for turn in turns:
        talk[turn.speaker] = talk.get(turn.speaker, 0.0) + (turn.end - turn.start)
        first.setdefault(turn.speaker, turn.start)
    if len(talk) < 2:
        return {}
    total = sum(talk.values())
    if neutral_label and total > 0 and max(talk.values()) / total < TEACHER_MIN_SHARE:
        ordered = sorted(talk, key=lambda s: first[s])
        return {s: f"{neutral_label} {i}" for i, s in enumerate(ordered, start=1)}
    main = max(talk, key=lambda s: (talk[s], -first[s]))
    others = sorted((s for s in talk if s != main), key=lambda s: first[s])
    labels = {main: main_label}
    if len(others) == 1:
        labels[others[0]] = other_label
    else:
        labels.update({s: f"{other_label} {i}" for i, s in enumerate(others, start=1)})
    return labels


def assign_speakers(transcript: TranscriptionResult, turns: Sequence[Turn],
                    main_label: str = "المعلّم",
                    other_label: str = "طالب",
                    neutral_label: Optional[str] = None) -> TranscriptionResult:
    """نسخةٌ من التفريغ، لكل مقطع متحدّثه: صاحب أطول تداخل زمني معه.

    مقطعٌ لا يتداخل مع أي دور (صمتٌ عند VAD التمييز) يأخذ متحدّث أقرب دور.
    لا يُغيَّر النصّ ولا التوقيت.
    """
    labels = speaker_labels(turns, main_label, other_label, neutral_label)
    if not labels:
        return transcript.model_copy(update={"segments": [
            s.model_copy(update={"speaker": None}) for s in transcript.segments]})
    ordered = sorted(turns, key=lambda t: t.start)
    segments: List[AudioSegment] = []
    for segment in transcript.segments:
        if segment.words:
            # تداخلٌ بالكلمات أدقّ: مقطع Whisper قد يعبر حدّ الدورين.
            scores: Dict[int, float] = {}
            for word in segment.words:
                for turn in ordered:
                    scores[turn.speaker] = scores.get(turn.speaker, 0.0) + _overlap(
                        word.start, word.end, turn.start, turn.end)
        else:
            scores = {}
            for turn in ordered:
                scores[turn.speaker] = scores.get(turn.speaker, 0.0) + _overlap(
                    segment.start, segment.end, turn.start, turn.end)
        if scores and max(scores.values()) > 0:
            speaker = max(scores, key=lambda s: scores[s])
        else:
            middle = (segment.start + segment.end) / 2
            speaker = min(ordered, key=lambda t: min(abs(t.start - middle),
                                                     abs(t.end - middle))).speaker
        segments.append(segment.model_copy(update={"speaker": labels.get(speaker)}))
    engine = dict(transcript.engine or {})
    engine["speakers"] = sorted(set(labels.values()))
    return transcript.model_copy(update={"segments": segments, "engine": engine})


def turn_starts(segments: Sequence[AudioSegment]) -> set:
    """معرّفات المقاطع التي يبدأ عندها دور متحدّث جديد.

    فارغة إن لم يكن في التفريغ متحدّثان على الأقل — فلا تتغيّر المخرجات
    لمن لم يفعّل التمييز أو لتسجيل بصوت واحد.
    """
    speakers = {s.speaker for s in segments if s.speaker}
    if len(speakers) < 2:
        return set()
    starts, previous = set(), None
    for segment in segments:
        if not segment.speaker or not (segment.text_clean or segment.text_raw).strip():
            continue
        if segment.speaker != previous:
            starts.add(segment.id)
            previous = segment.speaker
    return starts


def with_speaker_prefixes(transcript: TranscriptionResult) -> TranscriptionResult:
    """نسخة يبدأ فيها نصّ كل دور جديد باسم متحدّثه: «طالب: …».

    هذه النسخة ما يراه بناء المستند (المخطّط والصياغة والمؤلّف المرئي)،
    فيعرف النموذج أن السطر سؤال طالب لا كلام المعلّم. الترجمات وملفّات
    التفريغ تقرأ الحقل ``speaker`` نفسه ولا تحتاجها.
    """
    starts = turn_starts(transcript.segments)
    if not starts:
        return transcript
    segments = []
    for segment in transcript.segments:
        if segment.id in starts:
            update = {"text_clean": f"{segment.speaker}: {segment.text_clean.strip()}"}
            if segment.text_raw.strip():
                update["text_raw"] = f"{segment.speaker}: {segment.text_raw.strip()}"
            segment = segment.model_copy(update=update)
        segments.append(segment)
    return transcript.model_copy(update={"segments": segments})


def engine_check() -> int:
    """``app.py --diarize-check``: هل تُحمَّل المكتبة الأصلية في هذه الحزمة؟

    يُشغَّل في كل بناء (``tools/build_smoke.py``) لأن الحزمة المجمّدة قد
    تشحن الوحدة بلا مكتبتها الأصلية فلا يظهر العطل إلا عند المعلّم.
    """
    try:
        import sherpa_onnx
    except Exception as exc:                          # noqa: BLE001
        print(f"sherpa-onnx لا تُحمَّل: {type(exc).__name__}: {exc}")
        return 1
    print(f"sherpa-onnx {getattr(sherpa_onnx, '__version__', '?')} تعمل")
    return 0


def cli(argv: List[str]) -> int:
    """``app.py --diarize WAV OUT.json [--speakers N] [--threshold T]``.

    و``--diarize-probe WAV OUT.json --windows '[[a,b],…]'`` للكشف السريع.
    """
    if "--diarize-probe" in argv:
        index = argv.index("--diarize-probe")
        try:
            wav, out = Path(argv[index + 1]), Path(argv[index + 2])
            windows = [(float(a), float(b)) for a, b in
                       json.loads(argv[argv.index("--windows") + 1])]
        except (IndexError, ValueError, TypeError) as exc:
            print(f"استخدام الكشف السريع غير صالح: {exc}")
            return 2
        try:
            single, worst = run_probe(wav, windows)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"single": single, "worst": round(worst, 4)}),
                           encoding="utf-8")
        except Exception as exc:                      # noqa: BLE001
            print(f"تعذّر الكشف السريع: {exc}")
            return 1
        return 0
    index = argv.index("--diarize")
    try:
        wav, out = Path(argv[index + 1]), Path(argv[index + 2])
    except IndexError:
        print("الاستخدام: --diarize <ملف WAV> <ملف الناتج> [--speakers N]")
        return 2

    def option(name: str, default: str) -> str:
        return argv[argv.index(name) + 1] if name in argv else default

    try:
        turns = run_diarization(wav, int(option("--speakers", "0")),
                                float(option("--threshold", str(DEFAULT_THRESHOLD))))
    except Exception as exc:                          # noqa: BLE001
        print(f"تعذّر تمييز المتحدّثين: {exc}")
        return 1
    # المجلد قد يختفي أثناء تمييز طويل (منظّف نظام/ضغط قرص): يُعاد إنشاؤه
    # قبل الكتابة، وأي فشل كتابة يرجع رسالة عربية ورمز 1 — لا نافذة انهيار
    # «Unhandled exception» تُفقد نتيجة التمييز كلها (رُصد عند محمد 2026-12-24).
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(turns_to_json(turns), encoding="utf-8")
    except OSError as exc:
        print(f"تعذّرت كتابة نتيجة تمييز المتحدّثين: {exc}")
        return 1
    return 0
