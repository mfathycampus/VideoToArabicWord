"""مجلد وارد يُعالَج تلقائيًّا — الحلّ الوحيد المعقول لمشكلة الزمن.

**الرقم الذي يجعل هذا ضروريًّا:** ساعة فيديو تحتاج ساعة وخمسًا وأربعين
دقيقة على معالج، وثلاث عشرة دقيقة على كرت رسوميات. فنشرُ البرنامج على
جهاز كل معلّم يعني أن كلًّا منهم ينتظر ساعتين وحاسوبه محجوز — وهو ما
يجعل الأداة تُجرَّب مرّة ثم تُترك، مهما كانت جودة مخرجها.

**والترتيب الصحيح مقلوب:** جهازٌ واحد بكرت رسوميات يعمل ليلًا. يُسقط
المعلّم تسجيله في مجلد مشترك وينصرف، ويجد مخرجاته في الصباح. وتكلفة
الجهاز الواحد أقلّ من تعطيل عشرين حاسوبًا ساعتين.

**واستقرار الملفّ هو العطل الذي يقع حتمًا** ولا يظهر في أي اختبار على
جهاز واحد. الملفّ الذي يُنسخ عبر الشبكة يظهر في المجلد **فور بدء
النسخ**، فيلتقطه المراقب وهو نصف مكتوب، فيُفرّغ نصف محاضرة أو يسقط
بملفّ تالف. ولذلك لا يُقبَل ملفّ حتى يثبت حجمه ووقت تعديله عبر فحصين
متتاليين بينهما مهلة.

**والسجلّ يمنع إعادة المعالجة:** الملفّ يُعرَّف بالاسم والحجم ووقت
التعديل. فمن نسخ الملفّ مرّتين لا يدفع ثمن ساعتين مرّتين، ومن استبدله
بنسخة محرَّرة يُعاد تفريغها لأن بصمته تغيّرت.
"""
from __future__ import annotations

import json
import os
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from config.settings import AppConfig
from core.batch import MEDIA_SUFFIXES, is_audio
from utils.cancellation import CancellationToken
from utils.logger import logger

LEDGER_FILENAME = ".vtad_processed.json"
LOCK_FILENAME = ".vtad_watcher.lock"


class LedgerCorruptError(RuntimeError):
    """سجلّ وارد تالف: التوقف أرخص من إعادة معالجة مقرّر كامل صامتًا."""


class WatcherAlreadyRunning(RuntimeError):
    """مراقبان على مجلد واحد يعالجان الملفّ مرّتين ويفسدان السجلّ."""

#: فحصان متتاليان بينهما هذه المهلة يجب أن يعطيا الحجم ووقت التعديل
#: نفسيهما. حدٌّ معلن: نسخٌ شبكي يتوقّف أطول من المهلة قد يُلتقط
#: ناقصًا؛ من يعرف شبكته بطيئة يرفعها بـ``--stable-seconds``.
STABLE_SECONDS = 10.0
#: كل كم ثانية يُفحص المجلد حين يكون فارغًا.
POLL_SECONDS = 20.0


@dataclass
class WatchState:
    """سجلّ ما عولج — يُحفظ في مجلد الوارد نفسه.

    الحفظ بجوار الملفّات مقصود: نقل المجلد أو نسخه ينقل معه سجلَّه،
    فلا يُعاد تفريغ مقرّر كامل لأن المسؤول نقل المشاركة إلى خادم آخر.
    """
    path: Path
    entries: Dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, inbox: Path) -> "WatchState":
        path = Path(inbox) / LEDGER_FILENAME
        state = cls(path=path)
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or not all(
                        isinstance(v, dict) for v in data.values()):
                    raise ValueError("بنية السجلّ ليست قاموس إدخالات")
                state.entries = data
            except Exception as exc:
                # البدء من جديد صامتًا يعيد تفريغ مقرّر كامل ويخصم
                # رصيده من جديد. التوقف برسالة أرخص بكثير.
                raise LedgerCorruptError(
                    f"سجلّ الوارد تالف ({path}): {exc}. توقّفت المراقبة "
                    "حتى لا يُعاد معالجة كل الملفات وخصم رصيدها. "
                    "إن أردت البدء من جديد قصدًا، أعد تسمية ملف السجلّ "
                    f"«{LEDGER_FILENAME}» أو احذفه ثم شغّل المراقب.") from exc
        return state

    def save(self) -> None:
        # كتابة ذرّية: قتل البرنامج أثناء الحفظ لا يقطع السجلّ كله.
        tmp = self.path.with_name(
            f"{self.path.name}.{os.getpid()}.tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(
                    self.entries, ensure_ascii=False, indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except Exception as exc:
            logger.error(
                f"تعذّر حفظ سجلّ الوارد: {exc} — قد يُعاد معالجة "
                "ملفات هذه الدورة في الدورة التالية.")
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def mark(self, key: str, **fields) -> None:
        self.entries[key] = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), **fields}
        self.save()

    def seen(self, key: str) -> bool:
        return key in self.entries

    def clear_failed(self) -> int:
        """طريق إعادة محاولة الفاشل المعلن — بلا حذف ملف خفي يدويًا.

        يمسح إدخالات الفشل (لا النجاح ولا غير المدعوم) فيُعاد
        التقاطها في الدورة التالية بعد إصلاح سببها.
        """
        failed = [k for k, v in self.entries.items()
                  if not v.get("ok") and not v.get("ignored")]
        for key in failed:
            del self.entries[key]
        if failed:
            self.save()
        return len(failed)


def _acquire_lock(inbox: Path) -> Path:
    """قفل مراقب واحد لكل مجلد وارد (إنشاء حصري، بلا اعتماديات)."""
    lock = Path(inbox) / LOCK_FILENAME
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            owner = ""
            try:
                owner = lock.read_text(encoding="utf-8").strip()
            except OSError:
                pass
            # قفل يتيم من عملية ميتة على هذا الجهاز نفسه يُستردّ.
            parts = owner.split()
            if (os.name == "posix" and len(parts) == 2
                    and parts[1] == socket.gethostname()
                    and parts[0].isdigit()):
                try:
                    os.kill(int(parts[0]), 0)
                except ProcessLookupError:
                    lock.unlink(missing_ok=True)
                    continue
                except OSError:
                    pass
            raise WatcherAlreadyRunning(
                f"يوجد مراقب آخر على هذا المجلد ({owner or 'غير معروف'}). "
                "أوقفه أولًا؛ وإن تأكدت أنه لا يعمل، احذف ملف القفل "
                f"«{LOCK_FILENAME}» من مجلد الوارد ثم أعد التشغيل.") from None
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{os.getpid()} {socket.gethostname()}")
        return lock
    raise WatcherAlreadyRunning("تعذّر أخذ قفل المراقب.")


def fingerprint(path: Path) -> str:
    """هوية الملفّ: الاسم والحجم ووقت التعديل.

    لا مجموع تحقّق: قراءة ملفّ بأربعة جيجابايت لحساب SHA تكلّف دقائق
    لكل دورة فحص، وهو ثمنٌ لا يشتري شيئًا هنا — تغيّرُ المحتوى بلا
    تغيّر الحجم **ووقت التعديل** معًا حالةٌ لا تقع عمليًّا.
    """
    stat = path.stat()
    return f"{path.name}|{stat.st_size}|{int(stat.st_mtime)}"


def _stability(path: Path, wait: float = STABLE_SECONDS) -> str:
    """``stable`` جاهز، ``empty`` صفر بايت ثابت، ``copying`` ما زال يتغيّر.

    بوابة Q3 (2026-12-28): صفر البايت الثابت ملف فاسد يُبلَّغ فشلًا
    باسمه، لا «ما زال يُنسخ» مؤجلًا كل ليلة بلا نهاية. صفرٌ يتغيّر
    وقت تعديله نسخٌ بدأ للتوّ فيُؤجَّل بحق.
    """
    try:
        first = path.stat()
        time.sleep(wait)
        second = path.stat()
    except OSError:
        return "copying"
    if (first.st_size != second.st_size
            or int(first.st_mtime) != int(second.st_mtime)):
        return "copying"
    return "empty" if second.st_size == 0 else "stable"


def is_stable(path: Path, wait: float = STABLE_SECONDS) -> bool:
    """هل انتهى نسخ الملفّ؟ فحصان بينهما مهلة."""
    return _stability(path, wait) == "stable"


def pending_files(inbox: Path, state: WatchState) -> List[Path]:
    """ملفّات الوسائط الجاهزة التي لم تُعالَج بعد."""
    inbox = Path(inbox)
    if not inbox.is_dir():
        return []
    ready: List[Path] = []
    for path in sorted(inbox.iterdir(), key=lambda p: p.name):
        # رابط رمزي قد يشير خارج ما اختاره المستخدم واردًا (D-251):
        # لا تخرج المعالجة به إلى ملفات لم تُختر. يُبلَّغ عنه مرة
        # واحدة في process_once ويُتخطى.
        if path.is_symlink() or not path.is_file() \
                or path.name.startswith("."):
            continue
        if path.suffix.lower() not in MEDIA_SUFFIXES:
            continue
        try:
            if state.seen(fingerprint(path)):
                continue
        except OSError:
            continue
        ready.append(path)
    return ready


def process_once(inbox: Path, output_dir: Path,
                 config: Optional[AppConfig] = None, *,
                 allow_model_download: bool = False,
                 cancel_token: Optional[CancellationToken] = None,
                 on_event: Optional[Callable[[str], None]] = None,
                 state: Optional[WatchState] = None,
                 stable_seconds: float = STABLE_SECONDS) -> List[Path]:
    """دورة واحدة: يلتقط المستقرّ ويعالجه ويعيد ما عولج فعلًا."""
    from core.batch import process_folder

    config = config or AppConfig()
    state = state or WatchState.load(inbox)

    # ملف بامتداد غير مدعوم كان يُتجاهل صامتًا كل دورة: صاحبه ينتظر
    # مخرجًا لا يأتي. يُبلَّغ عنه مرة واحدة بالحلّ ويُسجَّل في السجلّ
    # حتى لا يتكرر الإبلاغ كل دورة فحص.
    from core.batch import ignored_files, unsupported_message

    # روابط رمزية (وسائط أو غيرها): تُتخطى وتُبلَّغ مرة واحدة بالحلّ
    # وتُسجَّل، فلا تخرج المعالجة خارج الوارد ولا يتكرر الإبلاغ كل دورة.
    if Path(inbox).is_dir():
        for path in sorted(Path(inbox).iterdir(), key=lambda p: p.name):
            if not path.is_symlink() or path.name.startswith("."):
                continue
            try:
                key = fingerprint(path)
            except OSError:
                # رابط مكسور: هوية من الرابط نفسه حتى يُبلَّغ مرة واحدة.
                try:
                    stat = path.lstat()
                except OSError:
                    continue
                key = f"{path.name}|link|{int(stat.st_mtime)}"
            if state.seen(key):
                continue
            message = (f"تُخطي «{path.name}» لأنه رابط رمزي قد يشير "
                       "خارج مجلد الوارد — انسخ الملف نفسه إلى المجلد "
                       "إن أردت معالجته.")
            state.mark(key, ok=False, name=path.name, output="",
                       error=message, ignored=True)
            _say(on_event, "⏭ " + message)

    for path in ignored_files(inbox):
        if path.is_symlink():
            continue
        try:
            key = fingerprint(path)
        except OSError:
            continue
        if state.seen(key):
            continue
        message = unsupported_message(path)
        state.mark(key, ok=False, name=path.name, output="",
                   error=message, ignored=True)
        _say(on_event, "✗ " + message)

    candidates = pending_files(inbox, state)
    if not candidates:
        return []

    ready: List[Path] = []
    for path in candidates:
        stability = _stability(path, wait=stable_seconds)
        if stability == "stable":
            ready.append(path)
        elif stability == "empty":
            # فاسد ثابت: فشل مسمّى يُسجَّل (لا ignored، فطريق
            # retry_failed يعيد فتحه بعد استبداله) وصفر خصم —
            # لا يدخل المعالجة أصلًا. التأجيل الأبدي ممنوع Q3.
            message = ("الملف فارغ (0 بايت) فاسد — لم يكتمل نسخه "
                       "أو تصديره؛ انسخه من جديد ثم أعد محاولة "
                       "الفاشلة. لن يُخصم عنه شيء.")
            try:
                key = fingerprint(path)
            except OSError:
                continue
            state.mark(key, ok=False, name=path.name, output="",
                       error=message, ignored=False)
            _say(on_event, f"✗ {path.name} — {message}")
        else:
            _say(on_event, f"ما زال يُنسخ، يُؤجَّل: {path.name}")
    if not ready:
        return []

    # بصمة قبل المعالجة: ملف استُبدل أثناء الانتظار/المعالجة لا
    # تُسجَّل بصمته الجديدة منجزة بمخرج النسخة القديمة.
    before = {}
    for path in ready:
        try:
            before[path] = fingerprint(path)
        except OSError:
            pass
    _say(on_event, f"بدء معالجة {len(ready)} ملفًّا…")
    results = process_folder(
        ready, output_dir, config,
        allow_model_download=allow_model_download,
        cancel_token=cancel_token)

    done: List[Path] = []
    for result in results:
        if result.fatal:
            # رصيد/قرص/إلغاء/لم يُحاوَل: لا تسميم في السجل،
            # يُعاد في دورة لاحقة بعد إصلاح السبب.
            _say(on_event, f"⏸ {result.source.name} — {result.error}")
            continue
        try:
            key = fingerprint(result.source)
        except OSError:
            continue
        if before.get(result.source) not in (None, key):
            _say(on_event,
                 f"تغيّر أثناء المعالجة، تُعاد نسخته الجديدة: "
                 f"{result.source.name}")
            continue
        # يُسجَّل الفاشل أيضًا، ومعه سببه. بلا ذلك يُعاد تفريغ ملفّ تالف
        # كل دورة إلى الأبد — وهو بالضبط ما يحرق ليلة المعالجة كلّها.
        # السجلّ في مجلد مشترك: اسم المخرج وحده، لا مسار مطلق يكشف
        # بنية جهاز المعالجة لزملاء المشاركة، والخطأ مقصوص ومجرّد
        # من المسارات المطلقة.
        error = (result.error or "")[:300]
        for root in (str(output_dir), str(inbox)):
            error = error.replace(root, "…")
        skipped = bool(getattr(result, "skipped_duplicate", False))
        state.mark(key, ok=result.ok, name=result.source.name,
                   output=result.output.name if result.output else "",
                   error=error, ignored=skipped)
        _say(on_event,
             ("✓ " if result.ok else "⏭ " if skipped else "✗ ")
             + result.source.name
             + (f" — {result.output.name}"
                if result.ok and result.output
                else "" if result.ok else f" — {result.error}"))
        if result.ok:
            done.append(result.source)
    return done


def watch(inbox: Path, output_dir: Path,
          config: Optional[AppConfig] = None, *,
          allow_model_download: bool = False,
          poll_seconds: float = POLL_SECONDS,
          max_cycles: Optional[int] = None,
          cancel_token: Optional[CancellationToken] = None,
          on_event: Optional[Callable[[str], None]] = None,
          stable_seconds: float = STABLE_SECONDS,
          retry_failed: bool = False) -> int:
    """حلقة المراقبة. ``max_cycles`` للاختبار ولتشغيلة ليلية محدودة."""
    inbox, output_dir = Path(inbox), Path(output_dir)
    inbox.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    if inbox.resolve() == output_dir.resolve():
        raise ValueError(
            "مجلد الوارد هو مجلد المخرجات نفسه: المخرجات ستُبلَّغ "
            "كملفات غير مدعومة وتختلط بالوارد. اختر مجلدين مختلفين.")
    lock = _acquire_lock(inbox)
    try:
        return _watch_locked(
            inbox, output_dir, config,
            allow_model_download=allow_model_download,
            poll_seconds=poll_seconds, max_cycles=max_cycles,
            cancel_token=cancel_token, on_event=on_event,
            stable_seconds=stable_seconds, retry_failed=retry_failed)
    finally:
        lock.unlink(missing_ok=True)


def _watch_locked(inbox: Path, output_dir: Path,
                  config: Optional[AppConfig], *,
                  allow_model_download: bool, poll_seconds: float,
                  max_cycles: Optional[int],
                  cancel_token: Optional[CancellationToken],
                  on_event: Optional[Callable[[str], None]],
                  stable_seconds: float, retry_failed: bool) -> int:
    state = WatchState.load(inbox)
    if retry_failed:
        cleared = state.clear_failed()
        _say(on_event, f"أُعيد فتح {cleared} ملفًا فاشلًا للمحاولة من جديد.")

    _say(on_event, f"مراقبة {inbox} ← {output_dir}")
    processed = 0
    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        cycles += 1
        if cancel_token and cancel_token.is_cancelled():
            _say(on_event, "أُوقفت المراقبة.")
            break
        try:
            processed += len(process_once(
                inbox, output_dir, config,
                allow_model_download=allow_model_download,
                cancel_token=cancel_token, on_event=on_event, state=state,
                stable_seconds=stable_seconds))
        except Exception as exc:
            # خدمةٌ تعمل ليلًا يجب ألا تموت على ملفّ واحد. تُسجَّل
            # وتُكمل، وإلا وجد المسؤول الطابور كلّه واقفًا في الصباح
            # بسبب ملفّ تالف في أوّله.
            logger.exception("عطل في دورة المراقبة")
            _say(on_event, f"عطل في الدورة، تُكمل المراقبة: {exc}")

        if max_cycles is not None and cycles >= max_cycles:
            break
        _sleep_interruptible(poll_seconds, cancel_token)
    return processed


def _sleep_interruptible(seconds: float,
                         cancel_token: Optional[CancellationToken]) -> None:
    """نومٌ يستيقظ للإلغاء. ``sleep`` واحدة طويلة تجعل الإيقاف يبدو معلّقًا."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if cancel_token and cancel_token.is_cancelled():
            return
        time.sleep(min(0.5, deadline - time.monotonic()))


def _say(on_event: Optional[Callable[[str], None]], message: str) -> None:
    logger.info(message)
    if on_event:
        on_event(message)


def summarize(state: WatchState) -> Sequence[dict]:
    return [{"key": key, **value} for key, value in state.entries.items()]


__all__ = ["WatchState", "fingerprint", "is_stable", "pending_files",
           "process_once", "watch", "is_audio", "LEDGER_FILENAME",
           "LOCK_FILENAME", "LedgerCorruptError", "WatcherAlreadyRunning"]
