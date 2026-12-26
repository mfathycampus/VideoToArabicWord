"""الدفعات والمهامّ المحفوظة والدمج وإعادة البناء وفتح النتيجة — منقولة من ``ui/main_window.py``.

مزيج يرثه ``MainWindow``؛ لا تغيير في السلوك.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import (
    QFileDialog,
    QMessageBox,
)

from core.pipeline import VideoToDocPipeline
from utils.cancellation import CancellationToken


class JobsPanelMixin:
    # يملكها الصنف المضيف؛ تُعلَن هنا لفحص الأنواع (تعليقات أنواع بلا قيم، لا أثر لها وقت التشغيل).
    _confirm_egress: Any
    _current_clip: Any
    _license_allows_processing: Any
    _managed_selected: Any
    mark_job_credit_start: Any
    report_job_usage: Any
    _credit_minutes: Any
    _reset_buttons: Any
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

        folder = QFileDialog.getExistingDirectory(
            self, "اختر مجلد الوسائط", str(Path.home()))
        if not folder:
            return
        from core.batch import ignored_files

        sources = iter_media(Path(folder))
        ignored = ignored_files(Path(folder))
        if not sources:
            QMessageBox.information(
                self, "لا توجد ملفات",
                "لم يُعثر على ملفات فيديو أو صوت في هذا المجلد.")
            return

        from core.batch import batch_estimate

        _count, _size = batch_estimate(sources)
        media_minutes, unknown = self._batch_media_minutes(sources)
        credit_note = ""
        if media_minutes is not None:
            credit_note = (f"مجموع مدة الوسائط نحو {media_minutes:.0f} "
                           "دقيقة"
                           + (f" (و{unknown} ملفًا تعذّر قياس مدته)"
                              if unknown else "")
                           + "، وهو ما يُخصم تقريبًا من رصيد المعالجة "
                             "بالذكاء الاصطناعي إن اخترتها.\n")
        answer = QMessageBox.question(
            self, "معالجة دفعية",
            f"سيُعالَج {len(sources)} ملفًا ({_size / 1e9:.2f}GB) "
            f"واحدًا تلو الآخر. {credit_note}\n"
            + "\n".join(f"  • {p.name}" for p in sources[:8])
            + (f"\n  … و{len(sources) - 8} غيرها" if len(sources) > 8 else "")
            + ("\nلن يُعالج لامتداد غير مدعوم: "
               + "، ".join(p.name for p in ignored[:5]) if ignored else "")
            + "\nالمستوى الأول من المجلد فقط؛ المجلدات الفرعية لا تُعالج."
            + "\n\nفشل ملف لا يوقف البقية. هل نبدأ؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not self._confirm_egress():
            return
        self._start_batch(sources)

    @staticmethod
    def _batch_media_minutes(sources):
        """(مجموع دقائق الوسائط المقاسة, عدد ما تعذّر قياسه)."""
        from core.batch import is_audio
        from utils.media_probe import extract_video_facts, probe_raw

        total, unknown = 0.0, 0
        for path in sources:
            try:
                facts = extract_video_facts(
                    probe_raw(path), allow_audio_only=is_audio(path))
                total += float(facts["duration_seconds"]) / 60.0
            except Exception:                          # noqa: BLE001
                unknown += 1
        return (total if total > 0 else None), unknown

    def _start_batch(self, sources) -> None:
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
            needed, _unknown = self._batch_media_minutes(sources)
            if (app_gate.managed_credit_exhausted(known)
                    or app_gate.managed_credit_insufficient(known, needed)):
                detail = ""
                if known is not None and needed:
                    detail = (f" المتبقي {float(known):.0f} دقيقة ومجموع "
                              f"الملفات نحو {needed:.0f} دقيقة.")
                QMessageBox.warning(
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
            QMessageBox.warning(self, "نطاق غير صالح", str(exc))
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
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.finished.connect(self._reset_buttons)

        # بداية رصيد الدفعة تُعلَّم هنا كالمهمة الواحدة: بلا هذا
        # كان فشل الدفعة بعد خصم مُدار يُبلَّغ بعلم وبداية قديمين
        # من مهمة سابقة فيكذب سجلّ الدقائق (مراجعة D-198).
        self.mark_job_credit_start()
        self._set_running(True)
        self.append_log(f"بدأت معالجة {len(sources)} ملفًا…")
        self.thread.start()

    def on_batch_file_done(self, name: str, ok: bool, detail: str) -> None:
        self.append_log(f"{'✓' if ok else '✗'} {name} — {detail}")

    def on_batch_completed(self, succeeded: int, total: int) -> None:
        self.progress.setValue(100)
        self.report_job_usage()
        self.status_label.setText(f"اكتملت الدفعة: {succeeded} من {total}.")
        QMessageBox.information(
            self, "اكتملت الدفعة",
            f"نجح {succeeded} من {total}.\n"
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

    def _rebuild_job(self, job) -> None:
        pipeline = VideoToDocPipeline(
            self.config.application.output_dir, self.config)
        try:
            result = pipeline.rebuild_document(job.job_dir)
        except Exception as exc:
            QMessageBox.warning(self, "تعذّرت إعادة البناء", str(exc))
            return
        self.append_log(f"أُعيد بناء المستند: {result}")
        QMessageBox.information(self, "تم", f"أُعيد بناء المستند:\n{result}")

    def _resume_job(self, job) -> None:
        """يعيد اختيار مصدر المهمة ويبدأ — الاستئناف يتكفّل بالباقي."""
        if job.source is None or not job.source.exists():
            QMessageBox.warning(self, "المصدر مفقود",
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
        self.append_log(f"استئناف: {job.name} (من {job.stage or 'البداية'})")
        self.start()

    def merge_jobs(self) -> None:
        """يدمج مهامّ منتهية في مستند واحد."""
        from core.job_registry import list_jobs

        jobs = [j for j in list_jobs(self.config.application.output_dir)
                if j.can_rebuild]
        if len(jobs) < 2:
            QMessageBox.information(
                self, "لا يكفي",
                "الدمج يحتاج مهمّتين منتهيتين على الأقل في مجلد الحفظ.")
            return

        from PyQt6.QtWidgets import QInputDialog

        names = [j.name for j in jobs]
        chosen, ok = QInputDialog.getItem(
            self, "دمج مهام",
            "الدمج يشمل كل المهام المنتهية بترتيب آخر تحديث.\n"
            "اختر اسم المستند الناتج:",
            [f"مستند مدموج — {len(jobs)} أجزاء"] + names, 0, True)
        if not ok or not chosen:
            return

        from core.pipeline_media import fit_output_stem

        target = (self.config.application.output_dir
                  / f"{fit_output_stem(self.config.application.output_dir, chosen.replace('/', '-'))}.docx")
        pipeline = VideoToDocPipeline(
            self.config.application.output_dir, self.config)
        try:
            result = pipeline.merge_documents([j.job_dir for j in jobs], target)
        except Exception as exc:
            QMessageBox.warning(self, "تعذّر الدمج", str(exc))
            return
        self.result_path = result
        self.open_button.setEnabled(True)
        self.append_log(f"مستند مدموج: {result}")
        QMessageBox.information(self, "تم", f"أُنشئ المستند المدموج:\n{result}")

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
        self.rebuild_button.setEnabled(False)
        try:
            result = pipeline.rebuild_document(job_dir)
        except Exception as exc:
            QMessageBox.warning(self, "تعذّرت إعادة البناء", str(exc))
            self.append_log(f"تعذّرت إعادة البناء: {exc}")
            return
        finally:
            self.rebuild_button.setEnabled(True)
        self.result_path = result
        self.open_button.setEnabled(True)
        self.append_log(f"أُعيد بناء المستند: {result}")
        QMessageBox.information(self, "تم", f"أُعيد بناء المستند:\n{result}")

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
            return
        if sys.platform == "win32":
            os.startfile(str(self.result_path))
        elif sys.platform == "darwin":
            subprocess.run(["open", str(self.result_path)])
        else:
            subprocess.run(["xdg-open", str(self.result_path)])
