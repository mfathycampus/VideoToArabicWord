"""الدفعات والمهامّ المحفوظة والدمج وإعادة البناء وفتح النتيجة — منقولة من ``ui/main_window.py``.

مزيج يرثه ``MainWindow``؛ لا تغيير في السلوك.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt, QThread

from core.pipeline import VideoToDocPipeline
from ui import file_dialogs
from ui.dialogs import (
    MergeSelectionDialog,
    arabic_information,
    arabic_question,
    arabic_warning,
)
from utils.cancellation import CancellationToken


class JobsPanelMixin:
    _rebuild_thread: QThread | None
    _rebuild_worker: Any

    def _pipeline_thread_finished(self, thread, worker) -> None:  # noqa: D102
        raise NotImplementedError
    # يملكها الصنف المضيف؛ تُعلَن هنا لفحص الأنواع (تعليقات أنواع بلا قيم، لا أثر لها وقت التشغيل).
    _confirm_egress: Any
    _current_clip: Any
    _license_allows_processing: Any
    _managed_selected: Any
    _night_running: Any
    mark_job_credit_start: Any
    report_job_usage: Any
    _credit_minutes: Any
    _reset_buttons: Any
    _refresh_open_button: Any
    _save_config: Any
    _set_running: Any
    append_log: Any
    clip_end_input: Any
    clip_start_input: Any
    config: Any
    file_label: Any
    on_failed: Any
    on_progress: Any
    open_button: Any
    progress: Any
    rebuild_button: Any
    start: Any
    _show_upgrade: Any
    start_button: Any
    status_label: Any
    transcript_only_check: Any
    worker: Any
    cancel_token: Any
    result_path: Any

    # ------------------------------------------------------------------
    def choose_folder(self) -> None:
        """يعالج كل ملفات الوسائط في مجلد، واحدًا تلو الآخر."""
        from licensing import app_gate
        if not app_gate.feature_allowed("batch"):
            self._show_upgrade("batch")
            return
        from core.batch import iter_media

        folder = file_dialogs.existing_directory(
            self, "اختر مجلد الوسائط", str(Path.home()))
        if not folder:
            return
        from core.batch import ignored_files

        sources = iter_media(Path(folder))
        ignored = ignored_files(Path(folder))
        if not sources:
            arabic_information(
                self, "لا توجد ملفات",
                "لم يُعثر على ملفات فيديو أو صوت في هذا المجلد.")
            return

        from core.batch import batch_estimate, find_duplicates

        _count, _size = batch_estimate(sources)
        duplicates = find_duplicates(sources)
        media_minutes, unknown, excluded = self._batch_media_minutes(sources)
        credit_note = ""
        if media_minutes is not None:
            from licensing.client import format_credit_minutes

            credit_note = (
                f"مجموع مدة الملفات القابلة للمعالجة نحو "
                f"{format_credit_minutes(media_minutes)} دقيقة"
                + (f" (و{excluded} ملفًا مكررًا أو تالفًا لن يُخصم عنه)"
                   if excluded else "")
                + "، وهو ما يُخصم تقريبًا من رصيد المعالجة "
                  "بالذكاء الاصطناعي إن اخترتها.\n")
        elif unknown:
            credit_note = (f"تعذّر قياس مدة {unknown} ملفًا قد يكون "
                           "سليمًا، فقد تمنع المعالجة المُدارة البدء "
                           "حتى يُقاس.\n")
        answer = arabic_question(
            self, "معالجة دفعية",
            f"سيُعالَج {len(sources)} ملفًا ({_size / 1e9:.2f}GB) "
            f"واحدًا تلو الآخر. {credit_note}\n"
            + "\n".join(f"  • {p.name}" for p in sources[:8])
            + (f"\n  … و{len(sources) - 8} غيرها" if len(sources) > 8 else "")
            + (f"\nتنبيه: {len(duplicates)} ملفًا مكرر مطابق بالمحتوى "
               "لملف آخر في الدفعة، سيُتخطى ولن يُعالج مرتين: "
               + "، ".join(p.name for p in list(duplicates)[:5])
               if duplicates else "")
            + ("\nلن يُعالج لامتداد غير مدعوم: "
               + "، ".join(p.name for p in ignored[:5]) if ignored else "")
            + "\nالمستوى الأول من المجلد فقط؛ المجلدات الفرعية لا تُعالج."
            + "\n\nفشل ملف لا يوقف البقية. هل نبدأ؟", default_yes=True)
        if not answer:
            return
        if not self._confirm_egress():
            return
        self._start_batch(sources)

    @staticmethod
    def _batch_media_minutes(sources):
        """(المطلوب القابل للخصم أو None, مجهول بحق, مستبعَد بلا خصم).

        D-327: المكرر والتالف لا يدخلان المطلوب ولا يجعلانه مجهولًا
        (انظر ``core.batch.batch_credit_minutes``)."""
        from core.batch import batch_credit_minutes

        return batch_credit_minutes(sources)

    def _start_batch(self, sources) -> None:
        if getattr(self, "_night_running", lambda: False)():
            # D-251: لا دفعة يدوية فوق دفعة ليلية جارية.
            arabic_warning(
                self, "الدفعات الليلية تعمل",
                "الدفعة الليلية جارية الآن، فلا تبدأ دفعة يدوية "
                "فوقها. انتظر انتهاءها أو ألغها ثم أعد المحاولة.")
            return
        from licensing import app_gate
        if not app_gate.feature_allowed("batch"):
            self._show_upgrade("batch")
            return
        if not self._license_allows_processing():
            return
        # الدفعة كانت تبدأ بلا حارس رصيد أصلًا (T-24/T-63): رصيد
        # معروف صفر أو أقل من مجموع مدد الملفات يوقفها قبل البدء.
        if self._managed_selected():
            known = getattr(self, "_credit_minutes", None)
            stale = bool(getattr(self, "_credit_stale", False))
            needed, _unknown, _excluded = self._batch_media_minutes(sources)
            # D-327: صفر قابل للخصم (كلها مكرر/تالف) لا يوقفه حارس
            # رصيد — تبدأ الدفعة وتبلّغ كل ملف منفردًا بلا خصم.
            # مجهول بحق يبقي needed=None فيمنع D-214 كما هو.
            if needed != 0 and (
                    app_gate.managed_credit_exhausted(known, stale)
                    or app_gate.managed_credit_insufficient(
                        known, needed, stale)):
                # D-214 fail-closed كالمهمة الواحدة: غير المعروف/القديم
                # يمنع الدفعة صفر خصم وتُطلب قراءة حديثة فورًا.
                if app_gate.managed_credit_unknown(known, stale):
                    fetch = getattr(self, "_fetch_credit", None)
                    if fetch is not None:
                        fetch()
                    arabic_warning(
                        self, "تعذّرت قراءة رصيد الدقائق",
                        "تعذّرت قراءة حديثة لرصيد دقائق المعالجة "
                        "بالذكاء الاصطناعي، فلن تبدأ الدفعة المُدارة "
                        "حتى تنجح القراءة — بلا أي خصم. تحقّق من "
                        "الإنترنت وأعد المحاولة بعد لحظات، أو اختر "
                        "المعالجة المحلية/بمفتاحك إن كانت باقتك تسمح.")
                    return
                detail = ""
                if known is not None and needed:
                    from licensing.client import format_credit_minutes

                    detail = (
                        f" المتبقي {format_credit_minutes(known)} دقيقة "
                        f"والمطلوب للملفات القابلة للمعالجة نحو "
                        f"{format_credit_minutes(needed)} دقيقة.")
                arabic_warning(
                    self, "رصيد الدقائق لا يكفي",
                    "رصيد دقائق المعالجة بالذكاء الاصطناعي لا يكفي "
                    f"هذه الدفعة، فلن تبدأ ثم تنقطع في المنتصف.{detail} "
                    "اشحن أو قلّل الملفات أو اختر المعالجة "
                    "المحلية/بمفتاحك إن كانت باقتك تسمح.")
                return
        from ui.worker import BatchWorker

        try:
            clip = self._current_clip()
        except ValueError as exc:
            arabic_warning(self, "نطاق غير صالح", str(exc))
            return

        self.cancel_token = CancellationToken()
        self.thread = QThread(self)
        self.worker = BatchWorker(
            sources, self.config.application.output_dir, self.config,
            self.cancel_token,
            allow_model_download=False,
            transcript_only=self.transcript_only_check.isChecked(),
            clip=clip)
        self.worker.moveToThread(self.thread)

        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.on_progress)
        self.worker.file_done.connect(self.on_batch_file_done)
        self.worker.completed.connect(self.on_batch_completed)
        self.worker.failed.connect(self.on_failed)
        self.worker.finished.connect(self.thread.quit)
        # نفس تنظيف المهمة الواحدة (D-243): المراجع تُمسح بعد انتهاء
        # الخيط فعلًا، فلا تحجب بدءًا تاليًا ولا تُكتب فوق عامل حي.
        batch_thread, batch_worker = self.thread, self.worker
        self.thread.finished.connect(
            lambda t=batch_thread, w=batch_worker:
            self._pipeline_thread_finished(t, w))

        # بداية رصيد الدفعة تُعلَّم هنا كالمهمة الواحدة: بلا هذا
        # كان فشل الدفعة بعد خصم مُدار يُبلَّغ بعلم وبداية قديمين
        # من مهمة سابقة فيكذب سجلّ الدقائق (مراجعة D-198).
        self.mark_job_credit_start()
        self._set_running(True)
        self.append_log(f"بدأت معالجة {len(sources)} ملفًا…")
        self.thread.start()

    def on_batch_file_done(self, name: str, ok: bool, detail: str,
                           skipped_duplicate: bool = False) -> None:
        mark = "✓" if ok else "⏭" if skipped_duplicate else "✗"
        self.append_log(f"{mark} {name} — {detail}")

    def on_batch_completed(self, succeeded: int, total: int,
                           skipped_duplicate: int = 0) -> None:
        self.progress.setValue(100)
        self.report_job_usage()
        skipped_note = (f"، وتُخطي {skipped_duplicate} مكررًا مطابقًا"
                        if skipped_duplicate else "")
        self.status_label.setText(
            f"اكتملت الدفعة: {succeeded} من {total}{skipped_note}.")
        arabic_information(
            self, "اكتملت الدفعة",
            f"نجح {succeeded} من {total}{skipped_note}.\n"
            f"المخرجات في:\n{self.config.application.output_dir}")

    # ------------------------------------------------------------------
    def show_jobs(self) -> None:
        from ui.jobs_dialog import JobsDialog

        dialog = JobsDialog(self.config.application.output_dir, self,
                            on_resume=self._resume_job,
                            on_rebuild=self._rebuild_job,
                            on_open_guide=self._open_guide_job)
        dialog.exec()

    def _open_guide_job(self, job) -> None:
        """دليل «سجّلني» من المهام السابقة: نافذته على صفحة المراجعة."""
        from ui.screenguide_dialog import ScreenGuideDialog

        dialog = ScreenGuideDialog(self.config, self, save_config=self._save_config)
        dialog.log_event.connect(self.append_log)
        dialog.open_guide(job.guide_title)
        dialog.exec()

    def _confirm_rebuild(self) -> bool:
        """تأكيد عربي قبل إعادة البناء — لا تنفيذ فوري بنقرة (D-267)."""
        return arabic_question(
            self, "إعادة بناء المستند",
            "ستُعاد توليد مخرجات هذه المهمّة من الخطة والتفريغ المحفوظين "
            "بالإعدادات الحالية، وتُستبدل النسخ القائمة بالجديدة. "
            "لن تُخصم دقائق معالجة بالذكاء الاصطناعي.\n\n"
            "إن كان أحد المخرجات مفتوحًا في Word فأغلقه أولًا حتى لا "
            "يتعذّر الاستبدال.\n\nهل نبدأ إعادة البناء؟",
            yes="نعم، أعد البناء", no="إلغاء")

    def _start_rebuild(self, job_dir, on_done=None) -> None:
        """إعادة بناء في خيط خلفي بتقدّم عربي — الواجهة لا تتجمّد."""
        from ui.worker import RebuildWorker

        self._rebuild_thread = QThread(self)
        self._rebuild_worker = RebuildWorker(
            self.config.application.output_dir, self.config, job_dir)
        self._rebuild_worker.moveToThread(self._rebuild_thread)
        self._rebuild_thread.started.connect(self._rebuild_worker.run)

        def _succeeded(name: str) -> None:
            self.append_log(f"أُعيد بناء المستند: {name}")
            if on_done is not None:
                on_done(name)
            arabic_information(
                self, "تم", f"أُعيد بناء المستند: {name}")

        def _failed(message: str) -> None:
            self.append_log(f"تعذّرت إعادة البناء: {message}")
            arabic_warning(self, "تعذّرت إعادة البناء", message)

        def _finished() -> None:
            self.status_label.setText("جاهز")
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.rebuild_button.setEnabled(True)

        rebuild_thread = self._rebuild_thread
        rebuild_worker = self._rebuild_worker

        def _thread_finished() -> None:
            if self._rebuild_thread is rebuild_thread:
                self._rebuild_thread = None
            if self._rebuild_worker is rebuild_worker:
                self._rebuild_worker = None
            rebuild_worker.deleteLater()
            rebuild_thread.deleteLater()

        self._rebuild_worker.succeeded.connect(_succeeded, Qt.ConnectionType.QueuedConnection)
        self._rebuild_worker.failed.connect(_failed, Qt.ConnectionType.QueuedConnection)
        self._rebuild_worker.finished.connect(self._rebuild_thread.quit)
        self._rebuild_worker.finished.connect(_finished, Qt.ConnectionType.QueuedConnection)
        self._rebuild_thread.finished.connect(_thread_finished, Qt.ConnectionType.QueuedConnection)
        self.rebuild_button.setEnabled(False)
        self.status_label.setText("جارٍ إعادة بناء المستند…")
        self.progress.setRange(0, 0)      # تقدّم غير محدد أثناء العمل
        self._rebuild_thread.start()

    def _rebuild_job(self, job) -> None:
        if not self._confirm_rebuild():
            return
        self._start_rebuild(job.job_dir)

    def _resume_job(self, job) -> None:
        """يعيد اختيار مصدر المهمة ويبدأ — الاستئناف يتكفّل بالباقي."""
        if job.source is None or not job.source.exists():
            arabic_warning(self, "المصدر مفقود",
                                "لم يعد ملف المصدر في مكانه.")
            return
        # استعادة نطاق المقطع من اسم مجلد المهمة [clip-30-90] (مراجعة
        # Q22): بلا هذا يستأنف الاسترداد الملف كاملًا من الصفر في
        # مجلد مختلف وبلا نقاط حفظ، ويخصم دقائق الملف كله.
        import re

        from core.batch import is_audio

        job_dir = getattr(job, "job_dir", None)
        match = re.search(r"\[clip-(\d+)-(\d+|end)\]",
                          job_dir.name if job_dir is not None else "")
        if match:
            start_s, end_s = int(match.group(1)), match.group(2)
            self.clip_start_input.setText(
                f"{start_s // 60:02d}:{start_s % 60:02d}" if start_s else "")
            self.clip_end_input.setText(
                "" if end_s == "end" else
                f"{int(end_s) // 60:02d}:{int(end_s) % 60:02d}")
        else:
            self.clip_start_input.setText("")
            self.clip_end_input.setText("")
        self.video_path = job.source
        self.audio_only = is_audio(job.source)
        self.file_label.setText(
            f"{job.source.name}   ({'صوت' if self.audio_only else 'فيديو'})")
        self.start_button.setEnabled(True)
        self.append_log(
            f"استئناف: {job.name} (من {job.stage_label if job.stage else 'البداية'})")
        self.start()

    def merge_jobs(self) -> None:
        """يدمج مهامًّا منتهية مختارة صراحةً وبترتيب مقصود (Q7).

        قبل 2026-12-28 كان الدمج يشمل كل المهام المنتهية بترتيب
        آخر تحديث صامتًا؛ الآن اختيار وترتيب من المستخدم وحدهما،
        وبوابة ``validate_merge_selection`` في خط الأنابيب تمنع
        التكرار/النقص قبل أي كتابة. الدمج بلا خصم دقائق.
        """
        from core.job_registry import list_jobs

        jobs = [j for j in list_jobs(self.config.application.output_dir)
                if j.can_rebuild]
        if len(jobs) < 2:
            arabic_information(
                self, "لا يكفي",
                "الدمج يحتاج مهمّتين منتهيتين على الأقل في مجلد الحفظ.")
            return

        dialog = MergeSelectionDialog(self, jobs)
        from PyQt6.QtWidgets import QDialog

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = dialog.selected_jobs()
        chosen_title = dialog.title()
        if len(chosen) < 2 or not chosen_title:
            arabic_warning(
                self, "اختيار ناقص",
                "اختر مهمتين على الأقل واسمًا للمستند الناتج قبل "
                "الدمج — لم يُدمج شيء.")
            return

        from core.pipeline_media import fit_output_stem

        target = (self.config.application.output_dir
                  / f"{fit_output_stem(self.config.application.output_dir, chosen_title.replace('/', '-'))}.docx")
        pipeline = VideoToDocPipeline(
            self.config.application.output_dir, self.config)
        try:
            result = pipeline.merge_documents(
                [j.job_dir for j in chosen], target, title=chosen_title)
        except Exception as exc:
            arabic_warning(self, "تعذّر الدمج", str(exc))
            return
        self.result_path = result
        self._refresh_open_button()
        self.append_log(f"مستند مدموج: {result}")
        arabic_information(self, "تم", f"أُنشئ المستند المدموج:\n{result}")

    def rebuild_document(self) -> None:
        """يعيد توليد المستند من الخطة المحفوظة بالإعدادات الحالية."""
        if self.video_path is None:
            return
        pipeline = VideoToDocPipeline(
            self.config.application.output_dir, self.config)
        try:
            job_dir = pipeline.job_dir_for(self.video_path,
                                           self._current_clip())
        except ValueError:
            job_dir = pipeline.job_dir_for(self.video_path)
        if not self._confirm_rebuild():
            return

        def _done(name: str) -> None:
            self.result_path = job_dir / name
            self._refresh_open_button()

        self._start_rebuild(job_dir, on_done=_done)

    def _refresh_rebuild_button(self) -> None:
        """يُفعَّل الزر فقط إن وُجدت خطة محفوظة لهذا الفيديو."""
        enabled = False
        if self.video_path is not None:
            pipeline = VideoToDocPipeline(
                self.config.application.output_dir, self.config)
            try:
                job_dir = pipeline.job_dir_for(self.video_path,
                                               self._current_clip())
            except ValueError:
                job_dir = pipeline.job_dir_for(self.video_path)
            enabled = (job_dir / "plan.json").exists()
        self.rebuild_button.setEnabled(enabled)
        self.rebuild_button.setVisible(enabled)

    def open_result(self) -> None:
        if self.result_path is None or not self.result_path.exists():
            # H20: حُذف بين التحديث والضغط — لا صمت؛ التحديث يعرض
            # البديل الأقدم أو سبب التعطيل ظاهرًا بجانب الزر.
            self._refresh_open_button()
            return
        if sys.platform == "win32":
            os.startfile(str(self.result_path))
        elif sys.platform == "darwin":
            subprocess.run(["open", str(self.result_path)])
        else:
            subprocess.run(["xdg-open", str(self.result_path)])
