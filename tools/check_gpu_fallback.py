"""تجربة فعلية على جهاز **بلا كرت NVIDIA**: لا فرق في المخرج ولا خطأ.

    python tools/check_gpu_fallback.py <ملف wav فيه كلام>

يفرّغ الملف نفسه بنموذج صغير في أربع حالات ويطلب نصًّا واحدًا منها كلها:

1. جهاز بلا كرت، كما هو.
2. بعد تنزيل مكتبات NVIDIA الحقيقية (وتُحمَّل كلها للتأكّد من سلامتها).
3. كرتٌ يبلّغ عنه النظام ولا يعمل: يكتشفه الفحص المسبق.
4. كرتٌ ينجح فحصه ثم يفشل أثناء العمل: يُعاد على المعالج.
"""
from __future__ import annotations

import ctypes
import sys
import tempfile
from pathlib import Path

import ctranslate2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audio.transcriber import TranscriptionEngine  # noqa: E402
from config.settings import TranscriptionConfig  # noqa: E402
from utils import gpu_manager, gpu_runtime  # noqa: E402
from utils.console import enable_utf8_console  # noqa: E402

MODEL = "tiny"
#: لغة الملف المرجعي (audio/diarization.REFERENCE_WAV).
LANGUAGE = "zh"


def main() -> int:
    enable_utf8_console()
    audio = Path(sys.argv[1])
    models = Path(tempfile.mkdtemp())

    def run(label: str):
        engine = TranscriptionEngine(
            TranscriptionConfig(model_size=MODEL, download_root=models,
                                language=LANGUAGE))
        # حين تضعف ثقة النموذج يجرّب whisper عيّنات عشوائية: بذرة واحدة تجعل
        # المقارنة بين الحالات مقارنةً للمسار لا للحظّ.
        ctranslate2.set_random_seed(0)
        engine.allow_download = True
        messages: list[str] = []
        result = engine.transcribe(
            audio, progress_callback=lambda _f, text: messages.append(text))
        print(f"{label}: {result.engine['device']}/{result.engine['compute_type']} "
              f"fallback={result.engine['fallback_used']} "
              f"segments={len(result.segments)}")
        assert result.engine["device"] == "cpu", label
        return result, messages

    assert gpu_manager.cuda_device_count() == 0, "هذا الجهاز فيه كرت NVIDIA"
    assert not gpu_runtime.should_offer(gpu_manager.cuda_device_count())
    baseline, messages = run("1 بلا كرت")
    assert baseline.full_text_clean, "التفريغ المرجعي فارغ"
    assert baseline.engine["fallback_used"] is False
    assert not any("كرت" in m for m in messages)

    # حارس على التجربة نفسها: بلا ثبات هنا لا معنى للمقارنات التالية.
    again, _ = run("1 بلا كرت (إعادة)")
    assert again.full_text_clean == baseline.full_text_clean, "القياس غير ثابت"

    if sys.platform == "win32":
        gpu_runtime.install()
        assert gpu_runtime.is_installed()
        gpu_runtime.activate()
        for name in gpu_runtime._libraries():
            ctypes.WinDLL(str(gpu_runtime.runtime_dir() / name))
            print(f"  حُمّلت {name}")
    after, _ = run("2 بعد تنزيل المكتبات")
    assert after.full_text_clean == baseline.full_text_clean

    gpu_manager.cuda_device_count = lambda: 1        # type: ignore[assignment]
    broken, _ = run("3 كرت لا يعمل")
    assert broken.engine["fallback_used"] is True
    assert broken.full_text_clean == baseline.full_text_clean
    assert not gpu_runtime.trusted(
        TranscriptionEngine(TranscriptionConfig(
            model_size=MODEL, download_root=models))._model_reference())

    gpu_runtime.clear_failures()
    gpu_runtime.verify = lambda *_a, **_k: True      # type: ignore[assignment]
    late, _ = run("4 كرت يفشل أثناء العمل")
    assert late.engine["fallback_used"] is True
    assert late.full_text_clean == baseline.full_text_clean
    print("نجحت الحالات الأربع: المخرج نفسه على المعالج بلا خطأ.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
