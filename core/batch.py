"""معالجة مجلد كامل: مقرّر بأكمله في تشغيلة واحدة.

الطبقة السفلى كانت جاهزة لهذا منذ البداية — ``JobStatus.QUEUED`` معرّف في
``core/job_state`` ولم يستعمله أحد، وكل مهمة تملك مجلدها وحالتها
واستئنافها. الناقص كان الحلقة التي تمرّ على الملفات.

قاعدة جوهرية: **فشل ملف لا يوقف الدفعة.** من يشغّل عشرين محاضرة ليلًا
يجب أن يجد تسعة عشر مستندًا صباحًا وتقريرًا بالملف الذي فشل، لا صفرًا
ورسالة خطأ.
"""
from __future__ import annotations

import errno
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from config.settings import AppConfig, ClipRange
from core.exceptions import PipelineCancelledError
from utils.cancellation import CancellationToken
from utils.logger import logger

VIDEO_SUFFIXES = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv", ".flv",
                  ".ts", ".m4v", ".mpg", ".mpeg", ".3gp"}
AUDIO_SUFFIXES = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg", ".opus",
                  ".wma", ".aiff", ".aif", ".amr", ".mka", ".oga", ".3ga",
                  ".caf", ".ac3", ".dts", ".m4b", ".mp2", ".au", ".ra"}
MEDIA_SUFFIXES = VIDEO_SUFFIXES | AUDIO_SUFFIXES

ProgressFn = Callable[[int, int, str, float], None]


@dataclass
class BatchResult:
    source: Path
    ok: bool
    output: Optional[Path] = None
    error: Optional[str] = None
    job_dir: Optional[Path] = None
    #: خطأ منهجي/عابر (رصيد، قرص، إلغاء): المراقب لا يسمّمه في
    #: السجل فاشلًا نهائيًا، فيُعاد بعد إصلاح السبب.
    fatal: bool = False


def is_audio(path: Path) -> bool:
    return path.suffix.lower() in AUDIO_SUFFIXES


def _walk(folder: Path, recursive: bool) -> List[Path]:
    """ملفات المجلد؛ لا تتبّع لمجلدات روابط رمزية في الجمع المتداخل.

    رابط رمزي داخل مجلد مقرّر قد يخرج بالجمع إلى موضع غير مقصود
    (مجلد نظام أو مشاركة أخرى) فيُعالج ما لم يضعه المستخدم هنا.
    """
    if not recursive:
        return list(folder.iterdir())
    found: List[Path] = []
    stack = [folder]
    while stack:
        current = stack.pop()
        try:
            children = list(current.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_dir() and not child.is_symlink():
                stack.append(child)
            elif child.is_file():
                found.append(child)
    return found


def ignored_files(folder: Path, recursive: bool = False) -> List[Path]:
    """ملفات ظاهرة في المجلد لن تدخل المعالجة لامتدادها.

    كانت تُتجاهل صامتًا: من أسقط فيديو بامتداد غير مدرج (ولو سليمًا)
    في مجلد دفعة/مراقبة انتظر مخرجًا لا يأتي بلا أي رسالة.
    """
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return sorted(
        (p for p in _walk(folder, recursive)
         if p.is_file() and not p.name.startswith(".")
         and p.suffix.lower() not in MEDIA_SUFFIXES),
        key=lambda p: p.name)


def unsupported_message(path: Path) -> str:
    """رسالة عربية واحدة بالحلّ لملف تجاهلته الدفعة/المراقب."""
    suffix = path.suffix.lower() or "بلا امتداد"
    return (f"لن يُعالج «{path.name}»: امتداده ({suffix}) غير مدعوم "
            "في الدفعات ومجلد المراقبة. أعد تسميته إلى .mp4 إن كان "
            "فيديو MP4، أو حوّله إلى MP4 (H.264)، ثم أعده إلى المجلد.")


def iter_media(folder: Path, recursive: bool = False) -> List[Path]:
    """يجمع ملفات الوسائط في مجلد، مرتّبة بالاسم لتكون النتيجة متوقّعة."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    media = sorted(
        (p for p in _walk(folder, recursive)
         if p.is_file() and not p.name.startswith(".")
         and p.suffix.lower() in MEDIA_SUFFIXES),
        key=lambda p: p.name)
    ignored = ignored_files(folder, recursive)
    if ignored:
        names = "، ".join(p.name for p in ignored[:5])
        more = f" وغيرها {len(ignored) - 5}" if len(ignored) > 5 else ""
        logger.warning(
            f"تُركت {len(ignored)} ملفات بلا معالجة لامتداد غير "
            f"مدعوم: {names}{more}. أعد تسمية الفيديو منها إلى .mp4 "
            "إن كان MP4 أو حوّله إلى MP4 (H.264).")
    return media


def batch_estimate(sources: Sequence[Path]) -> tuple:
    """(عدد الملفات، مجموع بايتاتها) — تقدير ما قبل البدء المتاح.

    مدة المعالجة واستهلاك الرصيد لا يُقدَّران بصدق قبل التفريغ،
    فيُعلن غياب التقدير بدل رقم مختلق.
    """
    total = 0
    for source in sources:
        try:
            total += Path(source).stat().st_size
        except OSError:
            pass
    return len(sources), total


def _is_fatal_for_batch(exc: Exception) -> Optional[str]:
    """خطأ يُصيب كل ملف تالٍ بالسبب نفسه: إكمال الدفعة هدر أو ضرر."""
    if type(exc).__name__ == "FatalProviderError" or any(
            base.__name__ == "FatalProviderError"
            for base in type(exc).__mro__):
        return "توقّفت الدفعة: سبب منهجي يصيب كل ملف تالٍ (رصيد/مفتاح/خدمة)"
    if isinstance(exc, OSError) and exc.errno in (
            errno.ENOSPC, errno.EDQUOT):
        return "توقّفت الدفعة: القرص ممتلئ"
    return None


def _arabic_error(exc: Exception) -> str:
    """سبب فشل ملف في ملخص الدفعة بالعربية — لا PermissionError خام."""
    if isinstance(exc, PermissionError):
        return ("ملف مخرج مقفول لأنه مفتوح في برنامج آخر (Word غالبًا) "
                "— أغلقه ثم أعد معالجة هذا الملف")
    text = str(exc).strip()
    if text and any("\u0600" <= ch <= "\u06ff" for ch in text):
        return text
    return f"تعذّرت معالجة الملف ({type(exc).__name__}) — راجع سجل البرنامج"


def _write_summary(output_dir: Path, results: List[BatchResult]) -> None:
    """ملخص يبقى بعد إغلاق النافذة: نجح/فشل/لم يُحاوَل وأسبابه."""
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        ok = sum(1 for r in results if r.ok)
        lines = [f"ملخص الدفعة: نجح {ok} من {len(results)}", ""]
        for r in results:
            detail = (r.output.name if r.ok and r.output
                      else (r.error or ""))
            lines.append(f"{'✓' if r.ok else '✗'} {r.source.name} — {detail}")
        target = output_dir / "ملخص-الدفعة.txt"
        tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    except Exception as exc:
        logger.warning(f"تعذّر كتابة ملخص الدفعة: {exc}")


def process_folder(
    sources: Sequence[Path],
    output_dir: Path,
    config: Optional[AppConfig] = None,
    *,
    allow_model_download: bool = False,
    transcript_only: bool = False,
    clip: Optional[ClipRange] = None,
    cancel_token: Optional[CancellationToken] = None,
    on_progress: Optional[ProgressFn] = None,
    on_file_done: Optional[Callable[[BatchResult], None]] = None,
) -> List[BatchResult]:
    """يعالج الملفات واحدًا تلو الآخر ويعيد نتيجة لكلٍّ منها.

    الإلغاء يوقف الدفعة كلها فورًا؛ أي خطأ آخر يُسجَّل ويُنتقل إلى التالي.
    """
    from core.pipeline import VideoToDocPipeline

    config = config or AppConfig()
    results: List[BatchResult] = []
    total = len(sources)

    # ‏pipeline واحد للدفعة كلها. كان يُبنى واحدٌ لكل ملف، ومعه محرّك
    # تفريغ جديد، فيُعاد تحميل 1.7GB من القرص مع كل ملف: 35 ثانية باردة
    # لكل واحد — دفعةٌ من عشرين ملفًا تهدر ثلاث إلى عشر دقائق في إعادة
    # قراءة الأوزان نفسها. مجلد المهمة يُشتقّ من المصدر لا من الـpipeline
    # (``job_dir_for``)، فلا حالة تتسرّب بين الملفات.
    pipeline = VideoToDocPipeline(output_dir, config)
    # يُبقي الأوزان في الذاكرة بين ملف وآخر — الغرض من مشاركة الـpipeline.
    # ‏getattr لأن المحرّكات تُحقَن (ADR-008): بديلٌ — أو بديل اختبار —
    # قد لا يعرض ``transcriber`` أصلًا، وذلك ليس خطأ يستحقّ إسقاط الدفعة.
    transcriber = getattr(pipeline, "transcriber", None)
    if transcriber is not None:
        transcriber.keep_model_loaded = True

    stop_reason: Optional[str] = None
    for index, source in enumerate(sources, start=1):
        if stop_reason is not None:
            result = BatchResult(
                source=source, ok=False, fatal=True,
                error=f"لم يُحاوَل — {stop_reason}")
            results.append(result)
            if on_file_done:
                on_file_done(result)
            continue
        if cancel_token and cancel_token.is_cancelled():
            logger.info("أُلغيت الدفعة بطلب المستخدم.")
            stop_reason = "أُلغيت الدفعة بطلب المستخدم"
            result = BatchResult(
                source=source, ok=False, fatal=True,
                error=f"لم يُحاوَل — {stop_reason}")
            results.append(result)
            if on_file_done:
                on_file_done(result)
            continue

        logger.info(f"[{index}/{total}] {source.name}")
        job_dir = None

        def progress(pct: float, _message: str, _name=source.name,
                     _index=index) -> None:
            if on_progress:
                on_progress(_index, total, _name, pct)

        try:
            # داخل try: بصمة المصدر تفتح الملف، وملف بلا صلاحية
            # واحد لا يسقط الدفعة كلها.
            job_dir = pipeline.job_dir_for(source, clip)
            output = pipeline.run(
                source,
                cancel_token=cancel_token,
                progress_callback=progress,
                allow_model_download=allow_model_download,
                allow_audio_only=is_audio(source),
                clip=clip,
                transcript_only=transcript_only)
            result = BatchResult(source=source, ok=True, output=output,
                                 job_dir=job_dir)
        except PipelineCancelledError:
            logger.info("أُلغيت الدفعة أثناء معالجة ملف.")
            result = BatchResult(source=source, ok=False,
                                 error="أُلغيت أثناء المعالجة",
                                 job_dir=job_dir, fatal=True)
            results.append(result)
            if on_file_done:
                on_file_done(result)
            stop_reason = "أُلغيت الدفعة بطلب المستخدم"
            continue
        except Exception as exc:
            # ملف تالف بين عشرين سليمًا يجب ألا يُضيّع الليلة كلها
            logger.warning(f"فشل {source.name}: {type(exc).__name__}: {exc}")
            result = BatchResult(source=source, ok=False,
                                 error=_arabic_error(exc),
                                 job_dir=job_dir)
            fatal = _is_fatal_for_batch(exc)
            result.fatal = bool(fatal)
            if fatal:
                # نفاد رصيد/قرص ممتلئ: كل ملف تالٍ سيفشل بالسبب
                # نفسه، ومحاولته قد تخصم أو تملأ أكثر. الباقي
                # يُبلَّغ «لم يُحاوَل» لا فشلًا لكل ملف.
                stop_reason = fatal
                logger.warning(fatal)

        results.append(result)
        if on_file_done:
            on_file_done(result)

    _write_summary(Path(output_dir), results)
    return results
