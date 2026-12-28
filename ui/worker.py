"""العامل الخلفي بنمط Worker Object + moveToThread (ADR-001).

لا معالجة داخل خيط الواجهة إطلاقًا، ولا ``terminate()`` — الإلغاء تعاوني
عبر ``CancellationToken``.
"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot

from core.exceptions import PipelineCancelledError
from core.pipeline import VideoToDocPipeline
from utils.cancellation import CancellationToken
from utils.error_reporting import format_error_for_user
from utils.logger import logger


class BatchWorker(QObject):
    """يعالج مجلدًا كاملًا على خيط خلفي.

    فشل ملف لا يوقف الدفعة: من يشغّل مقرّرًا ليلًا يجب أن يجد صباحًا كل
    ما نجح، وتقريرًا بما فشل.
    """

    progress = pyqtSignal(float, str)
    file_done = pyqtSignal(str, bool, str, bool)  # الاسم، نجح؟، التفصيل، تُخطي مكررًا؟
    completed = pyqtSignal(int, int, int)      # نجح، الإجمالي، تُخطي مكررًا
    failed = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, sources, output_dir, config, cancel_token,
                 allow_model_download: bool = False,
                 transcript_only: bool = False, clip=None) -> None:
        super().__init__()
        self.sources = list(sources)
        self.output_dir = output_dir
        self.config = config
        self.cancel_token = cancel_token
        self.allow_model_download = allow_model_download
        self.transcript_only = transcript_only
        self.clip = clip

    @pyqtSlot()
    def run(self) -> None:
        try:
            from core.batch import process_folder

            def on_progress(index, total, name, pct):
                overall = ((index - 1) + pct / 100.0) / max(1, total) * 100.0
                self.progress.emit(
                    overall, f"[{index}/{total}] {name} — {pct:.0f}%")

            def on_done(result):
                self.file_done.emit(
                    result.source.name, result.ok,
                    result.output.name if result.ok else (result.error or ""),
                    bool(getattr(result, "skipped_duplicate", False)))

            results = process_folder(
                self.sources, self.output_dir, self.config,
                allow_model_download=self.allow_model_download,
                transcript_only=self.transcript_only,
                clip=self.clip,
                cancel_token=self.cancel_token,
                on_progress=on_progress,
                on_file_done=on_done)
            self.completed.emit(
                sum(1 for r in results if r.ok), len(results),
                sum(1 for r in results
                    if getattr(r, "skipped_duplicate", False)))
        except Exception as exc:
            logger.exception("فشلت المعالجة الدفعية")
            self.failed.emit(format_error_for_user(exc))
        finally:
            self.finished.emit()


class NightBatchWorker(QObject):
    """تشغيل دفعة ليلية واحد على خيط خلفي (D-251).

    الإلغاء تعاوني عبر ``CancellationToken`` نفسه: غير المنجز لا
    يُعلَّم منجزًا في سجل الوارد فيُعاد لاحقًا، والمكتمل يبقى.
    """

    # لا تُسمَّ event: QObject.event() افتراضية تستدعيها Qt عند
    # moveToThread، وإشارة بنفس الاسم تجعلها غير قابلة للاستدعاء فينهار
    # البرنامج (abort على PyQt6.12/Python3.12، تعليق/مرور صامت قبلها).
    log_event = pyqtSignal(str)
    completed = pyqtSignal(object)     # core.night_batch.NightRunSummary
    failed = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, inbox, output_dir, config, cancel_token,
                 retry_failed: bool = False) -> None:
        super().__init__()
        self.inbox = inbox
        self.output_dir = output_dir
        self.config = config
        self.cancel_token = cancel_token
        self.retry_failed = retry_failed

    @pyqtSlot()
    def run(self) -> None:
        try:
            from core.night_batch import run_night_batch

            summary = run_night_batch(
                self.inbox, self.output_dir, self.config,
                cancel_token=self.cancel_token,
                on_event=self.log_event.emit,
                retry_failed=self.retry_failed)
            self.completed.emit(summary)
        except Exception as exc:
            logger.exception("فشلت الدفعة الليلية")
            self.failed.emit(format_error_for_user(exc))
        finally:
            self.finished.emit()


class ProviderTestWorker(QObject):
    """اختبار مفتاح المزوّد خارج خيط الواجهة.

    كان الاختبار يُنفَّذ داخل معالج الزر بمهلة 30 ثانية مع
    ``processEvents()`` لإخفاء الأثر — أي تجميد فعلي للواجهة يخالف
    ADR-001 والمواصفة §15، وهو الموضع الوحيد الذي يخرقهما في المشروع.
    """

    succeeded = pyqtSignal(str)
    failed = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, provider) -> None:
        super().__init__()
        self.provider = provider

    @pyqtSlot()
    def run(self) -> None:
        from ai.providers import ResponseTruncatedError

        try:
            reply = self.provider.complete(
                "أجب بكلمة واحدة فقط.", "قل: جاهز",
                max_tokens=64, timeout=30)
            self.succeeded.emit((reply or "").strip()[:40])
        except ResponseTruncatedError as exc:
            # ردٌّ وصل ثم قُطع عند السقف = المفتاح والاتصال سليمان. كشف
            # القطع (1.14.1) صُمّم لمستند يُكتب، لا لاختبار اتصال: هنا
            # كانت «قُطع ردّ Claude عند سقف 16 رمزًا» تُرفض على مفتاحٍ صحيح.
            self.succeeded.emit((exc.partial or "").strip()[:40])
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


class BalanceWorker(QObject):
    """يقرأ الرصيد المتبقي (باقة «مُدار») خارج خيط الواجهة. لا يستهلك شيئًا.

    النتيجة تحمل هوية الكود الذي قُرئ رصيده: قراءة بدأت قبل تبديل
    الكود ووصلت بعده لا تُعرض على الكود الجديد (بند 45).
    """

    succeeded = pyqtSignal(float, str)   # (الدقائق, الكود صاحبها)
    failed = pyqtSignal(str, str)        # (الخطأ, الكود)
    finished = pyqtSignal()

    @pyqtSlot()
    def run(self) -> None:
        code = ""
        try:
            from licensing import app_gate, client

            code = app_gate.current_code() or ""
            if not code:
                raise client.ActivationError(
                    "لا كود مُدار مفعّل — فعّل الكود من نافذة التفعيل.")
            info = client.managed_balance(code, app_gate.device_id())
            minutes = client.valid_credit_minutes(info.get("credit_minutes"))
            if minutes is None:
                raise client.ActivationError(
                    "ردّ الخادم عن الرصيد غير مفهوم — أعد المحاولة.")
            self.succeeded.emit(minutes, code.strip().upper())
        except Exception as exc:                       # noqa: BLE001
            self.failed.emit(str(exc), code.strip().upper())
        finally:
            self.finished.emit()


def _run_with_timeout(fn, seconds: float):
    """ينفّذ ``fn`` في خيط جانبي ويعيد ``(ok, value_or_error)`` أو ``(None, "timeout")``.

    ``urlopen(timeout=…)`` لا يغطي حلّ الأسماء (DNS) ولا خادمًا وسيطًا يقطّر
    البيانات؛ فالفحص الذي يعلّق دقائق بلا تقرير هو بالضبط ما يُراد كشفه.
    """
    import threading

    box: dict = {}

    def target() -> None:
        try:
            box["value"] = fn()
            box["ok"] = True
        except Exception as exc:                           # noqa: BLE001
            box["value"] = f"{type(exc).__name__}: {exc}"
            box["ok"] = False

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        return None, "timeout"
    return box.get("ok"), box.get("value")


class ManagedCheckWorker(QObject):
    """يفحص الباقة المُدارة خطوةً خطوة ويُظهر كل خطوة فور انتهائها.

    الغرض: جهازٌ يعمل عليه كل شيء وآخر يخرج منه مستندٌ خام بلا تفسير. لكل
    خطوة مهلة صارمة، فلا يعلّق الفحص بلا تقرير، وتُكتب النتائج في السجل
    أيضًا. لا يطبع عنوان الخادم.
    """

    line = pyqtSignal(str)            # يصل فور انتهاء كل خطوة
    report = pyqtSignal(str)
    finished = pyqtSignal()

    def _emit(self, lines: list, text: str) -> None:
        import re
        import time as _time

        text = re.sub(r"https?://\S+", "[الخادم]", text)
        lines.append(text)
        logger.info(f"فحص الباقة المُدارة: {text}")
        self.line.emit(text)
        _time.sleep(0)

    @pyqtSlot()
    def run(self) -> None:
        import socket
        import time as _time
        from urllib.parse import urlparse

        lines: list = []
        try:
            from ai.providers import MaeenManagedProvider
            from licensing import app_gate, client

            def timed(label, fn, seconds):
                start = _time.time()
                ok, value = _run_with_timeout(fn, seconds)
                took = _time.time() - start
                if ok is None:
                    self._emit(lines, f"✗ {label}: لا ردّ خلال {seconds:.0f} ثانية "
                                      "(انقطاع/حجب في الشبكة على هذا الجهاز؟)")
                    return None, False
                if not ok:
                    self._emit(lines, f"✗ {label}: {value}")
                    return None, False
                return (value, took), True

            res, ok = timed("بصمة الجهاز", app_gate.device_id, 20)
            if not ok:
                return
            device = res[0]
            self._emit(lines, f"✓ بصمة الجهاز {device[:8]}… ({res[1]:.1f} ث)")

            code = app_gate.current_code()
            if not code:
                self._emit(lines, "✗ لا كود مفعّل على هذا الجهاز — فعّل الكود من نافذة التفعيل.")
                return
            self._emit(lines, f"✓ الكود {code[:9]}…")

            host = urlparse(client.server_url()).hostname or ""
            res, ok = timed("حلّ اسم الخادم (DNS)",
                            lambda: socket.getaddrinfo(host, 443), 12)
            if not ok:
                return
            self._emit(lines, f"✓ DNS يعمل ({res[1]:.1f} ث)")

            res, ok = timed("الاتصال بالخادم/ارتباط الجهاز",
                            lambda: client.managed_balance(code, device), 25)
            if not ok:
                return
            info = res[0]
            self._emit(lines, f"✓ الخادم يردّ والجهاز مرتبط — الرصيد "
                              f"{client.format_credit_minutes(info.get('credit_minutes'))} دقيقة "
                              f"({res[1]:.1f} ث)")

            res, ok = timed(
                "نداء المعالجة بالذكاء الاصطناعي",
                lambda: MaeenManagedProvider().complete(
                    "أجب بكلمة واحدة فقط.", "قل: جاهز", max_tokens=16, timeout=40), 60)
            if ok:
                self._emit(lines, f"✓ نداء المعالجة بالذكاء الاصطناعي يعمل — ردّ: {str(res[0]).strip()[:30]} "
                                  f"({res[1]:.1f} ث)")
        except Exception as exc:                           # noqa: BLE001
            self._emit(lines, f"✗ خطأ غير متوقّع: {type(exc).__name__}: {exc}")
        finally:
            self.report.emit("\n".join(lines))
            self.finished.emit()


class UsageWorker(QObject):
    """يقرأ سجل استهلاك الكود المُدار (آخر العمليات) خارج خيط الواجهة."""

    succeeded = pyqtSignal(dict)
    failed = pyqtSignal(str)
    finished = pyqtSignal()

    @pyqtSlot()
    def run(self) -> None:
        try:
            from licensing import app_gate, client

            code = app_gate.current_code()
            if not code:
                raise client.ActivationError("لا كود مُدار مفعّل.")
            self.succeeded.emit(client.managed_usage(code, app_gate.device_id()))
        except Exception as exc:                       # noqa: BLE001
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


class AutoUpdateWorker(QObject):
    """تحديث تلقائي عند الفتح: فحص ثم تنزيل المثبِّت، بلا تعطيل الواجهة.

    الفشل صامت (سجلّ فقط): جهاز بلا إنترنت يفتح البرنامج كالمعتاد.
    """

    found = pyqtSignal(object)        # utils.updater.UpdateCheck
    checked = pyqtSignal(object)      # فحص يدوي: النتيجة مهما كانت
    progress = pyqtSignal(int)
    ready = pyqtSignal(object, object)  # (UpdateCheck, Path)
    failed = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, state_path, download_dir, manual: bool = False,
                 download_check=None) -> None:
        super().__init__()
        self._state_path = state_path
        self._download_dir = download_dir
        # فحص يدوي (Q22): النتيجة تعود للواجهة لتسأل المستخدم
        # (تثبيت/لاحقًا/لا تذكّرني) قبل أي تنزيل.
        self._manual = manual
        self._download_check = download_check

    @pyqtSlot()
    def run(self) -> None:
        from utils.updater import (
            check_for_update,
            download_installer,
            should_attempt,
            update_suppressed,
        )

        try:
            if self._download_check is not None:
                # إعادة تحقق: نتيجة فحص قديمة قد سُحبت أو تجاوزها أحدث.
                fresh = check_for_update()
                chosen = (fresh if fresh.available and fresh.installer_url
                          else self._download_check)
                self.found.emit(chosen)
                installer = download_installer(
                    chosen, self._download_dir,
                    progress=self.progress.emit)
                self.ready.emit(chosen, installer)
                return
            result = check_for_update()
            if self._manual:
                self.checked.emit(result)
                return
            if result.error or not result.available:
                if result.error:
                    logger.info("التحديث التلقائي: %s", result.error)
                return
            if not result.installer_url:
                # تحديث موجود ولا يمكن تثبيته: يُقال للمستخدم لا يُبتلع.
                self.failed.emit(
                    f"صدر الإصدار {result.latest} بلا مثبِّت بالاسم الثابت")
                return
            if update_suppressed(self._state_path, result.latest):
                # كتم/تأجيل بقرار المستخدم ليس فشلًا يُروى كل إقلاع.
                logger.info("التحديث %s مكتوم/مؤجل بقرار المستخدم.",
                            result.latest)
                return
            if not should_attempt(self._state_path, result.latest):
                self.failed.emit(
                    f"صدر الإصدار {result.latest} وفشلت محاولة تثبيته "
                    "سابقًا — تُعاد المحاولة بعد يوم")
                return
            self.found.emit(result)
            installer = download_installer(
                result, self._download_dir, progress=self.progress.emit)
            self.ready.emit(result, installer)
        except Exception as exc:            # لا يعطّل الفتح أبدًا
            logger.info("التحديث التلقائي تعذّر: %s", exc)
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()



class PipelineWorker(QObject):
    progress = pyqtSignal(float, str)
    warned = pyqtSignal(list)            # تنبيهات لا تُفشل المهمة (الصياغة سقطت…)
    completed = pyqtSignal(str)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()
    finished = pyqtSignal()
    # مراجعة بشرية قبل التصدير (D-404): مسارات اللقطات وملخصها
    # وحامل قرار تملؤه الواجهة ثم تضع حدثه؛ العامل ينتظر القرار.
    masking_review_requested = pyqtSignal(list, dict, object)

    def __init__(self, pipeline: VideoToDocPipeline, video_path: Path,
                 cancel_token: CancellationToken,
                 allow_model_download: bool = False,
                 allow_audio_only: bool = False,
                 clip=None, transcript_only: bool = False) -> None:
        super().__init__()
        self.pipeline = pipeline
        self.video_path = video_path
        self.cancel_token = cancel_token
        self.allow_model_download = allow_model_download
        self.allow_audio_only = allow_audio_only
        self.clip = clip
        self.transcript_only = transcript_only

    def _install_masking_review(self) -> None:
        """يربط بوابة المراجعة البشرية (D-404) بحوار خيط الواجهة.

        بلا مستمع للإشارة أو عند الإلغاء: رفض لا تعليق ولا
        تصدير صامت (fail-closed).
        """
        import threading

        def _request(paths, summary):
            if self.receivers(self.masking_review_requested) == 0:
                return False
            holder = {"approved": False, "event": threading.Event()}
            self.masking_review_requested.emit(
                list(paths), dict(summary or {}), holder)
            while not holder["event"].wait(0.2):
                if self.cancel_token.is_cancelled():
                    return False
            return bool(holder["approved"])

        self.pipeline.masking_review_callback = _request

    @pyqtSlot()
    def run(self) -> None:
        try:
            self._install_masking_review()
            result = self.pipeline.run(
                self.video_path,
                cancel_token=self.cancel_token,
                progress_callback=lambda pct, msg: self.progress.emit(pct, msg),
                allow_model_download=self.allow_model_download,
                allow_audio_only=self.allow_audio_only,
                clip=self.clip,
                transcript_only=self.transcript_only)
            notes = list(getattr(self.pipeline, "last_notes", []) or [])
            if notes:
                self.warned.emit(notes)
            self.completed.emit(str(result))
        except PipelineCancelledError:
            self.cancelled.emit()
        except Exception as exc:
            logger.exception("فشل المعالجة في العامل الخلفي")
            self.failed.emit(format_error_for_user(exc))
        finally:
            self.finished.emit()


class ScreenTermsWorker(QObject):
    """مسح إطارات الفيديو لاقتراح مصطلحات — خارج خيط الواجهة.

    المسح يستغرق نحو دقيقة (‏14 إطارًا × OCR)، وتنفيذه في خيط الواجهة
    تجميدٌ يخالف ADR-001. والسبب نفسه الذي أخرج ``ProviderTestWorker``.
    """

    progressed = pyqtSignal(int, int)
    succeeded = pyqtSignal(list)
    failed = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, video_path, duration_seconds: float) -> None:
        super().__init__()
        self.video_path = video_path
        self.duration_seconds = duration_seconds

    @pyqtSlot()
    def run(self) -> None:
        try:
            from utils.ffmpeg_service import FFmpegService
            from video.screen_terms import scan_video

            terms = scan_video(
                self.video_path, FFmpegService(), self.duration_seconds,
                progress=lambda done, total: self.progressed.emit(done, total))
            self.succeeded.emit(terms)
        except Exception as exc:                            # noqa: BLE001
            logger.exception("فشل مسح مصطلحات الشاشة")
            self.failed.emit(format_error_for_user(exc))
        finally:
            self.finished.emit()


class RebuildWorker(QObject):
    """إعادة بناء مستند مهمّة سابقة خارج خيط الواجهة (D-267).

    كانت إعادة البناء تعمل داخل معالج الزر فتتجمّد الواجهة نحو دقيقتين
    بلا تقدّم مقروء (حيًّا على v1.30.29). هنا خيط خلفي وإشارة انتهاء،
    والواجهة تعرض «جارٍ إعادة البناء…» وتبقى مستجيبة.
    """

    succeeded = pyqtSignal(str)     # اسم الملف الناتج وحده، بلا مسار
    failed = pyqtSignal(str)        # رسالة عربية نظيفة للعميل
    finished = pyqtSignal()

    def __init__(self, output_dir, config, job_dir) -> None:
        super().__init__()
        self.output_dir = output_dir
        self.config = config
        self.job_dir = job_dir

    @pyqtSlot()
    def run(self) -> None:
        try:
            pipeline = VideoToDocPipeline(self.output_dir, self.config)
            result = pipeline.rebuild_document(self.job_dir)
            self.succeeded.emit(Path(result).name)
        except Exception as exc:                      # noqa: BLE001
            logger.exception("تعذّرت إعادة بناء المستند")
            self.failed.emit(format_error_for_user(exc))
        finally:
            self.finished.emit()
