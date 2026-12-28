"""الدفعات الليلية (D-251): منطق نقي فوق مراقب الوارد الموجود.

لا محرك معالجة جديد: التشغيل الواحد يمرّ بـ``core.watcher.process_once``
تحت قفل المراقب نفسه، فتتطابق الصيغ والمخرجات وسجل منع التكرار
وبوابات الرصيد/الباقة مع «مجلد كامل» اليدوي.

صدق النطاق: يعمل ومعين مفتوح فقط. إن كان مغلقًا عند الوقت بدأ
المستحق عند أول فتح بعده في اليوم نفسه — لا خدمة خلفية تُدّعى.
"""
from __future__ import annotations

from utils.heartbeat import heartbeat_action

import os
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable, List, Optional

from config.settings import AppConfig, NightBatchConfig
from core.watcher import (
    LEDGER_FILENAME,
    LedgerCorruptError,
    WatcherAlreadyRunning,
    WatchState,
    _acquire_lock,
    process_once,
)
from utils.cancellation import CancellationToken
from utils.logger import logger


def parse_run_time(value: str) -> Optional[time]:
    """``HH:MM`` صارمة (00:00–23:59) أو ``None``."""
    parts = str(value or "").strip().split(":")
    if len(parts) != 2 or not all(p.isdigit() and len(p) == 2
                                  for p in parts):
        return None
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return time(hour, minute)


def _parse_date(value: str) -> Optional[date]:
    try:
        return date.fromisoformat(str(value or "").strip())
    except ValueError:
        return None


def first_eligible_date(run_time: str, now: datetime) -> date:
    """أول تاريخ يستحق التشغيل عند تفعيل/تغيير وقت في ``now``.

    التفعيل بعد مرور وقت اليوم لا يشغّل فورًا على غير توقع: يبدأ
    من موعد الغد. والتفعيل قبله يستحق اليوم عند وقته.
    """
    parsed = parse_run_time(run_time) or time(2, 0)
    if now.time() >= parsed:
        return now.date() + timedelta(days=1)
    return now.date()


def is_due(config: NightBatchConfig, now: datetime) -> bool:
    """هل التشغيل التلقائي مستحق الآن؟

    مستحق = مفعّلة + مجلد مختار + بلغ وقت اليوم + لم يعمل اليوم +
    بلغ أول تاريخ مؤهل. فتح البرنامج بعد الوقت في يوم لم يعمل فيه
    يجعله مستحقًا تعويضًا في اليوم نفسه بهذه القاعدة نفسها.
    """
    if not config.enabled or not str(config.inbox_dir or "").strip():
        return False
    parsed = parse_run_time(config.run_time)
    if parsed is None or now.time() < parsed:
        return False
    if _parse_date(config.last_run_date) == now.date():
        return False
    not_before = _parse_date(config.not_before_date)
    return not_before is None or now.date() >= not_before


def next_run(config: NightBatchConfig,
             now: datetime) -> Optional[datetime]:
    """موعد التشغيل التلقائي التالي، أو ``None`` إن كانت موقوفة."""
    if not config.enabled or not str(config.inbox_dir or "").strip():
        return None
    parsed = parse_run_time(config.run_time) or time(2, 0)
    candidate = datetime.combine(now.date(), parsed)
    not_before = _parse_date(config.not_before_date)
    if not_before is not None and candidate.date() < not_before:
        candidate = datetime.combine(not_before, parsed)
    if _parse_date(config.last_run_date) == candidate.date():
        candidate += timedelta(days=1)
    if candidate <= now and not is_due(config, now):
        candidate += timedelta(days=1)
    return candidate


def next_run_label(config: NightBatchConfig, now: datetime) -> str:
    """وصف عربي للتشغيل التالي كما يراه العميل."""
    if not config.enabled:
        return "موقوفة — لن تعمل تلقائيًا حتى تفعّلها."
    if is_due(config, now):
        return "مستحقة الآن — تبدأ ما لم تكن مهمة أخرى جارية."
    upcoming = next_run(config, now)
    if upcoming is None:
        return "اختر مجلد الوارد أولًا."
    day = ("اليوم" if upcoming.date() == now.date()
           else "غدًا" if upcoming.date() == now.date() + timedelta(days=1)
           else upcoming.strftime("%Y-%m-%d"))
    return f"التشغيل التالي: {day} الساعة {upcoming:%H:%M} ومعين مفتوح."


def validate_inbox(inbox: str | Path, output_dir: str | Path) -> Optional[str]:
    """سبب رفض عربي بالحلّ، أو ``None`` إن كان المجلد صالحًا واردًا."""
    text = str(inbox or "").strip()
    if not text:
        return "اختر مجلد الوارد أولًا — المجلد الذي ستضع فيه الملفات الجديدة."
    path = Path(text)
    if not path.exists():
        return ("مجلد الوارد غير موجود. اختر مجلدًا موجودًا، أو أنشئه "
                "ثم اختره من جديد.")
    if not path.is_dir():
        return "المختار ملف لا مجلد. اختر مجلد الوارد نفسه."
    if not os.access(path, os.W_OK):
        return ("لا صلاحية كتابة في مجلد الوارد، وسجلّ المعالجة يُحفظ "
                "فيه. اختر مجلدًا تملك الكتابة فيه أو صحّح صلاحياته.")
    try:
        resolved = path.resolve()
        output = Path(output_dir).resolve()
    except OSError:
        return "تعذّر التحقق من مسار مجلد الوارد. اختره من جديد."
    if resolved == output:
        return ("مجلد الوارد هو مجلد الحفظ نفسه، فتختلط المخرجات "
                "بالوارد. اختر مجلد وارد مختلفًا عن مجلد الحفظ.")
    if output in resolved.parents:
        return ("مجلد الوارد داخل مجلد الحفظ، فتختلط المخرجات "
                "بالوارد. اختر مجلد وارد خارج مجلد الحفظ.")
    if resolved in output.parents:
        return ("مجلد الحفظ داخل مجلد الوارد، فتدخل المخرجات "
                "الوارد. اختر مجلد وارد لا يحتوي مجلد الحفظ.")
    return None


@dataclass
class NightRunSummary:
    """نتيجة تشغيل واحد بأعدادها — لا «تم» عامة."""
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0          # مكرر مطابق/رابط رمزي تُخطي قصدًا
    unsupported: int = 0
    deferred: int = 0         # ما زال يُنسخ أو خطأ منهجي يُعاد لاحقًا
    retried: int = 0          # فاشلة أُعيد فتحها بطلب صريح
    blocked: str = ""         # منع قبل البدء (قفل/سجل تالف/مجلد)
    cancelled: bool = False
    #: تقرير كل ملف باسمه (بوابة Q3): سطر نهائي لكل صالح/فاسد/
    #: مكرر/غير مدعوم/مؤجل، يبقى في الملخص المحفوظ لا في السجل
    #: العابر وحده.
    lines: List[str] = field(default_factory=list)

    @property
    def total_seen(self) -> int:
        return (self.succeeded + self.failed + self.skipped
                + self.unsupported + self.deferred)

    def message(self) -> str:
        if self.blocked:
            return self.blocked
        if self.cancelled and self.total_seen == 0:
            return "أُلغيت الدفعة الليلية قبل معالجة أي ملف."
        if self.total_seen == 0:
            base = "لا ملفات جديدة في مجلد الوارد — لا معالجة ولا خصم."
        else:
            base = (f"نجح {self.succeeded}، فشل {self.failed}، "
                    f"تُخطي {self.skipped}، غير مدعوم {self.unsupported}، "
                    f"أُجّل {self.deferred}.")
        if self.retried:
            base += f" أُعيد فتح {self.retried} ملفًا فاشلًا للمحاولة."
        if self.cancelled:
            base += " وأُلغي الباقي بطلبك؛ غير المنجز يُعاد لاحقًا."
        if self.lines:
            base += "\n" + "\n".join(self.lines)
        return base


@heartbeat_action('batch')
def run_night_batch(
        inbox: str | Path, output_dir: str | Path,
        config: Optional[AppConfig] = None, *,
        cancel_token: Optional[CancellationToken] = None,
        on_event: Optional[Callable[[str], None]] = None,
        retry_failed: bool = False,
        stable_seconds: float = 10.0,
        process_once_fn: Optional[Callable] = None) -> NightRunSummary:
    """تشغيل واحد تحت قفل المراقب، بملخص عربي بأعداد حقيقية.

    فشل ملف لا يوقف البقية (مسار المراقب نفسه)، والفاشل يُسجَّل فلا
    يُعاد كل ليلة، وطريق إعادته ``retry_failed`` الصريح.
    """
    summary = NightRunSummary()
    inbox_path, output_path = Path(inbox), Path(output_dir)
    error = validate_inbox(inbox_path, output_path)
    if error:
        summary.blocked = error
        return summary
    try:
        output_path.mkdir(parents=True, exist_ok=True)
    except OSError:
        summary.blocked = ("تعذّر تجهيز مجلد الحفظ. تحقّق من وجوده "
                           "وصلاحية الكتابة فيه ثم أعد المحاولة.")
        return summary
    try:
        lock = _acquire_lock(inbox_path)
    except WatcherAlreadyRunning:
        summary.blocked = ("يوجد مراقب آخر يعمل على مجلد الوارد نفسه، "
                           "فلن تبدأ دفعة ثانية فوقه. أوقفه أولًا، أو "
                           "انتظر انتهاءه ثم أعد المحاولة.")
        return summary
    except OSError:
        summary.blocked = ("تعذّر قفل مجلد الوارد للتشغيل. تحقّق من "
                           "صلاحية الكتابة فيه ثم أعد المحاولة.")
        return summary
    try:
        try:
            state = WatchState.load(inbox_path)
        except LedgerCorruptError:
            summary.blocked = (
                "سجلّ وارد الدفعات الليلية تالف، فتوقّف التشغيل حتى "
                "لا يُعاد معالجة كل الملفات وخصم رصيدها. إن أردت "
                "البدء من جديد قصدًا، أعد تسمية ملف السجلّ "
                f"«{LEDGER_FILENAME}» في مجلد الوارد أو احذفه ثم "
                "شغّل من جديد.")
            return summary
        if retry_failed:
            summary.retried = state.clear_failed()

        def collect(message: str) -> None:
            if message.startswith("✓ "):
                summary.succeeded += 1
                summary.lines.append(message)
            elif message.startswith("⏭ "):
                summary.skipped += 1
                summary.lines.append(message)
            elif message.startswith("⏸ "):
                summary.deferred += 1
                summary.lines.append(message)
            elif message.startswith("✗ "):
                if "غير مدعوم" in message:
                    summary.unsupported += 1
                else:
                    summary.failed += 1
                summary.lines.append(message)
            elif "ما زال يُنسخ" in message:
                summary.deferred += 1
                summary.lines.append(f"⏸ {message}")
            elif "تغيّر أثناء المعالجة" in message:
                # نسخة جديدة تُعاد لاحقًا: مؤجل مسمّى لا صامت.
                summary.deferred += 1
                summary.lines.append(f"⏸ {message}")
            if on_event:
                on_event(message)

        runner = process_once_fn or process_once
        runner(inbox_path, output_path, config or AppConfig(),
               cancel_token=cancel_token, on_event=collect, state=state,
               stable_seconds=stable_seconds)
        summary.cancelled = bool(
            cancel_token and cancel_token.is_cancelled())
        return summary
    finally:
        lock.unlink(missing_ok=True)
        logger.info("الدفعات الليلية: %s", summary.message())
