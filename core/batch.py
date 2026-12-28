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
import hashlib
import os
import subprocess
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

#: امتدادات معروفة يقينًا أنها ليست وسائط: مستندات وصور وأرشيفات
#: وتنفيذيات وترجمات. اختيارها من «كل الملفات» كان يُقبل كفيديو
#: ويُفعّل «ابدأ المعالجة» بلا رسالة (D-261: TXT قُبل حيًا).
#: الامتداد المجهول يبقى مقبولًا — ffmpeg يفكّ أكثر من قائمتنا،
#: والحكم النهائي عليه لفحص المحتوى لا للاسم.
NON_MEDIA_SUFFIXES = {
    ".txt", ".md", ".markdown", ".rtf", ".doc", ".docx", ".odt",
    ".pdf", ".xls", ".xlsx", ".csv", ".ppt", ".pptx", ".odp",
    ".srt", ".vtt", ".ass", ".sub", ".json", ".xml", ".html", ".htm",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico",
    ".zip", ".rar", ".7z", ".tar", ".gz", ".exe", ".msi", ".dll",
    ".bat", ".cmd", ".ps1", ".py", ".js", ".log", ".ini", ".cfg",
}


def source_rejection(path: Path, audio_only: bool) -> Optional[str]:
    """رسالة عربية إن كان الملف المختار مرفوضًا يقينًا، وإلا None.

    بوابة واحدة لاختيار الملف المفرد: كانت الواجهة تقبل أي ملف
    من «كل الملفات» وتفعّل البدء، فيكتشف العميل الخطأ بعد ضغط
    «ابدأ» أو لا يكتشفه. الرفض هنا قبل أي تفعيل، وبالحلّ.
    """
    suffix = Path(path).suffix.lower()
    if suffix in NON_MEDIA_SUFFIXES:
        kind = "ملفًا صوتيًّا" if audio_only else "فيديو"
        return (f"«{Path(path).name}» ليس {kind}: امتداده ({suffix}) "
                "مستند أو ملف غير وسائط. اختر ملف فيديو مثل MP4 "
                "أو ملفًا صوتيًّا مثل MP3.")
    if audio_only and suffix in VIDEO_SUFFIXES:
        return (f"«{Path(path).name}» ملف فيديو ({suffix})، لا ملف "
                "صوتي. اختره من زر «اختيار فيديو» ليُعالج بلقطاته، "
                "أو اختر ملفًا صوتيًّا هنا.")
    if not audio_only and suffix in AUDIO_SUFFIXES:
        return (f"«{Path(path).name}» ملف صوتي ({suffix})، لا فيديو. "
                "اختره من بطاقة «ملف صوتي» ليُعالج بلا لقطات، "
                "أو اختر ملف فيديو هنا.")
    return None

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
    #: مكرر مطابق بالمحتوى لملف سابق في الدفعة نفسها: تُخطي بلا
    #: معالجة ثانية وبلا خصم، وليس فشلًا ولا نجاحًا.
    skipped_duplicate: bool = False
    duplicate_of: Optional[Path] = None


def is_audio(path: Path) -> bool:
    return path.suffix.lower() in AUDIO_SUFFIXES


def source_selection_error(path: Path, audio_only: bool = False) -> Optional[str]:
    """سبب رفض ملف مصدر عند الاختيار، أو ``None`` إن كان مقبولًا (D-271).

    كان الاختيار يقبل أي امتداد ويوسمه «فيديو» ويفعّل البدء، فملف
    ‎.xyz‎ أسقط البرنامج كاملًا عند البدء بلا رسالة (T-51 حيًا على
    v1.30.29)، وملف صفر بايت لم يُرفض إلا عند البدء (T-36). الحكم
    هنا قبل أي فك ترميز: الامتداد يجب أن يكون من صيغ الزر الذي اختِير
    منه، والحجم صفر مرفوض فورًا. ملف غير موجود لا يُحكم عليه هنا
    بالحجم — وجوده يتحقق منه مسار البدء/الـpipeline برسائله.
    """
    supported = AUDIO_SUFFIXES if audio_only else VIDEO_SUFFIXES
    kind = "صوت" if audio_only else "فيديو"
    suffix = path.suffix.lower()
    if suffix not in supported:
        formats = "، ".join(sorted(supported))
        other = ("اختره بزر «ملف صوتي» إن كان ملف صوت"
                 if not audio_only and suffix in AUDIO_SUFFIXES else
                 "اختره بزر «اختيار فيديو» إن كان ملف فيديو"
                 if audio_only and suffix in VIDEO_SUFFIXES else
                 "حوّله إلى MP4 (H.264) إن كان فيديو، أو إلى MP3 إن كان صوتًا")
        return (f"لن يُعالج «{path.name}»: امتداده "
                f"({suffix or 'بلا امتداد'}) غير مدعوم لملفات ال{kind}. "
                f"الصيغ المدعومة: {formats}. {other}، ثم اختره من جديد.")
    try:
        if path.is_file() and path.stat().st_size == 0:
            return ("الملف فارغ (0 بايت) — لم يكتمل نسخه أو تصديره على "
                    "الأرجح؛ انسخه من جديد ثم اختره مجددًا.")
    except OSError:
        return None
    return None


def probe_source_content(path: Path, audio_only: bool = False):
    """يفحص محتوى المصدر عند الاختيار: ``(رسالة رفض أو None, المدة)``.

    الامتداد والحجم وحدهما لا يكفيان (D-333/D-334 حيًا على
    v1.30.30): ملف نصي باسم ‎.mp4‎ وصوت صفر ثانية قُبلا «جاهز»
    وفُعّل «ابدأ المعالجة» بلا تحذير، لأن فحص المحتوى كان يحدث
    داخل تقدير المدة ويُبتلع خطؤه. الحكم هنا قبل أي تفعيل:
    مسار وسائط حقيقي من نوع الزر ومدة موجبة، وإلا رفض عربي
    بالحلّ. المدة تُعاد مع القبول لتُخزَّن فلا يُفحص الملف مرتين.
    ملف غير موجود لا يُحكم عليه هنا (مسار البدء يبلّغ غيابه).
    """
    path = Path(path)
    if not path.is_file():
        return None, None
    kind = "صوتي" if audio_only else "فيديو"
    remedy = ("حوّله إلى MP3 أو M4A سليم ثم اختره من جديد."
              if audio_only else
              "حوّله إلى MP4 (H.264) سليم ثم اختره من جديد.")
    from core.exceptions import (
        FFmpegExecutionError,
        FFprobeNotFoundError,
        MediaValidationError,
    )
    from utils.media_probe import extract_video_facts, probe_raw

    try:
        facts = extract_video_facts(probe_raw(path),
                                    allow_audio_only=audio_only)
    except MediaValidationError as exc:
        reason = str(exc).replace(str(path), path.name)
        if "0 ثانية" in reason:
            return (f"لن يُعالج «{path.name}»: مدته صفر ثانية، فلا "
                    f"محتوى {kind} فيه يُفرَّغ. {remedy}"), None
        return (f"لن يُعالج «{path.name}»: {reason} {remedy}"), None
    except FFprobeNotFoundError:
        return (f"تعذّر فحص «{path.name}» لغياب أداة فحص الوسائط "
                "في التثبيت، فلن يُفعَّل البدء على ملف غير مفحوص. "
                "أعد تثبيت معين أو حدّثه ثم اختر الملف من جديد."), None
    except (FFmpegExecutionError, OSError, ValueError,
            subprocess.TimeoutExpired) as exc:
        # نصي باسم .mp4 أو تالف: ffprobe يرفضه أصلًا. لا تُعرض
        # رسالة الأداة الإنجليزية ولا مسار الملف على العميل.
        logger.warning(f"رفض مصدر عند الاختيار {path.name}: {exc}")
        return (f"لن يُعالج «{path.name}»: محتواه ليس ملف {kind} "
                "سليمًا (قد يكون تالفًا أو أُعيدت تسميته بامتداد "
                f"مضلل). {remedy}"), None
    duration = float(facts["duration_seconds"])
    if duration <= 0:  # دفاع ثانٍ إن تغيّر عقد extract_video_facts
        return (f"لن يُعالج «{path.name}»: مدته صفر ثانية، فلا "
                f"محتوى {kind} فيه يُفرَّغ. {remedy}"), None
    return None, duration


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


def _content_hash(path: Path) -> Optional[str]:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def find_duplicates(sources: Sequence[Path]) -> dict:
    """{مكرر: أول ملف مطابق له بالمحتوى} داخل الدفعة نفسها.

    كان الملف المطابق يُعالج مرتين كاملًا بلا كشف ولا تنبيه
    (bulk مختلط حيًا 2026-12-26) فيهدر الوقت وقد يخصم مرتين.
    التجميع بالحجم أولًا فلا يُهشَّم إلا ما له نظير بالحجم،
    والحكم النهائي بهاش المحتوى لا بالاسم: ملفان بالحجم نفسه
    ومحتوى مختلف يُعالجان معًا، ونسخة باسم آخر تُكشف.
    ملف تعذّرت قراءته لا يُحكم عليه مكررًا — مسار المعالجة
    يبلّغ خطأه كالمعتاد.
    """
    by_size: dict = {}
    for source in sources:
        try:
            size = Path(source).stat().st_size
        except OSError:
            continue
        by_size.setdefault(size, []).append(Path(source))
    duplicates: dict = {}
    for same_size in by_size.values():
        if len(same_size) < 2:
            continue
        first_by_hash: dict = {}
        for source in same_size:
            digest = _content_hash(source)
            if digest is None:
                continue
            first = first_by_hash.get(digest)
            if first is None:
                first_by_hash[digest] = source
            else:
                duplicates[source] = first
    return duplicates


def duplicate_message(source: Path, first: Path) -> str:
    return (f"تُخطي لأنه مكرر مطابق بالمحتوى لـ«{first.name}» "
            "في الدفعة نفسها — لن يُعالج مرتين ولن يُخصم عنه.")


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


def batch_credit_minutes(sources: Sequence[Path]):
    """دقائق الدفعة القابلة للخصم فعلًا: ``(المطلوب, مجهول, مستبعَد)``.

    D-327 حيًا على v1.30.30: عينة (صالح+مكرر مطابق+تالف) برصيد
    1792.33 رُفضت «رصيد الدقائق لا يكفي» ووقفت كلها، لأن التالف
    جعل المدة «مجهولة» فصار المطلوب ``None`` وحارس D-214 يرفض
    المجهول، والمكرر حُسب مرتين. الحقيقة من ``process_folder``:
    المكرر يُتخطى بلا خصم والتالف/صفر-الثانية يفشل منفردًا قبل
    أي معالجة مُدارة فلا يُخصم عنه — فلا يدخلان المطلوب أصلًا.
    ما يبقى مجهولًا بحق (أداة فحص غائبة/مهلة/قراءة متعذرة لملف
    قد يكون سليمًا) يبقي المطلوب ``None`` فيمنع الحارس المُدارة
    fail-closed كما D-214. صفر ملف قابل للخصم يعيد ``0.0``:
    لا شيء يُخصم فلا حارس رصيد يوقف تقرير الفشل المنفرد.
    """
    from core.exceptions import (
        FFmpegExecutionError,
        FFprobeNotFoundError,
        MediaValidationError,
    )
    from utils.media_probe import extract_video_facts, probe_raw

    duplicates = find_duplicates(sources)
    total, unknown, excluded = 0.0, 0, 0
    for source in sources:
        path = Path(source)
        if path in duplicates:
            excluded += 1
            continue
        try:
            if path.is_file() and path.stat().st_size == 0:
                excluded += 1   # فارغ فاسد يقينًا: صفر خصم Q3/Q4
                continue
        except OSError:
            pass
        try:
            facts = extract_video_facts(
                probe_raw(path), allow_audio_only=is_audio(path))
            duration = float(facts["duration_seconds"])
        except (MediaValidationError, FFmpegExecutionError, ValueError):
            excluded += 1   # تالف/مضلل/صفر ثانية: يفشل منفردًا بلا خصم
            continue
        except (FFprobeNotFoundError, subprocess.TimeoutExpired, OSError):
            unknown += 1    # قد يكون سليمًا: fail-closed D-214
            continue
        if duration <= 0:
            excluded += 1
            continue
        total += duration / 60.0
    return (None if unknown else total), unknown, excluded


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
        skipped = sum(1 for r in results if r.skipped_duplicate)
        head = f"ملخص الدفعة: نجح {ok} من {len(results)}"
        if skipped:
            head += f"، وتُخطي {skipped} مكررًا مطابقًا"
        lines = [head, ""]
        for r in results:
            detail = (r.output.name if r.ok and r.output
                      else "نجح" if r.ok else (r.error or "فشل"))
            mark = "✓" if r.ok else "⏭" if r.skipped_duplicate else "✗"
            lines.append(f"{mark} {r.source.name} — {detail}")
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

    duplicates = find_duplicates(sources)
    stop_reason: Optional[str] = None
    for index, source in enumerate(sources, start=1):
        # بوابة Q3/Q4: المكرر والفارغ الفاسد يُبلَّغان باسمهما
        # حتى بعد إيقاف منهجي/إلغاء — لا «لم يُحاوَل» مؤجلًا
        # يخفي حقيقتهما، وصفر خصم عنهما في كل حال.
        first = duplicates.get(Path(source))
        if first is not None:
            message = duplicate_message(Path(source), first)
            logger.info(f"[{index}/{total}] {message}")
            result = BatchResult(
                source=source, ok=False, error=message,
                skipped_duplicate=True, duplicate_of=first)
            results.append(result)
            if on_file_done:
                on_file_done(result)
            continue
        try:
            is_empty = (Path(source).is_file()
                        and Path(source).stat().st_size == 0)
        except OSError:
            is_empty = False
        if is_empty:
            message = ("الملف فارغ (0 بايت) فاسد — لم يكتمل نسخه "
                       "أو تصديره؛ انسخه من جديد ثم أعد معالجته. "
                       "لن يُخصم عنه شيء.")
            logger.warning(f"[{index}/{total}] {source.name}: {message}")
            result = BatchResult(source=source, ok=False, error=message)
            results.append(result)
            if on_file_done:
                on_file_done(result)
            continue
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
