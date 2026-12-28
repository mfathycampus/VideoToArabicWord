"""لوحة المهام السابقة.

الاستئناف مبنيّ منذ الإصدار 1.2 ومختبَر، لكنه كان غير مرئي: لا شيء يقول
للمستخدم ما عالجه، ولا ما توقّف عند 60%، ولا أين ذهب المستند. هذه النافذة
تجعل تلك القدرة قابلة للاستعمال.

القراءة فقط، إلا زرًّا واحدًا يكتب: «أعد بناء المستند» — وهو يكتب المستند
لا حالة المهمة.
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core.job_registry import JobSummary, list_jobs
from ui import theme
from ui.dialogs import arabic_information, arabic_warning

COLUMNS = ("المهمة", "الحالة", "المرحلة", "التقدّم", "آخر تحديث")


def open_path(path: Path) -> None:
    """يفتح ملفًا أو مجلدًا بمستعرض النظام."""
    if sys.platform == "win32":
        os.startfile(str(path))          # noqa: S606
    elif sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


class JobsDialog(QDialog):
    def __init__(self, output_dir: Path, parent=None,
                 on_resume: Optional[Callable[[JobSummary], None]] = None,
                 on_rebuild: Optional[Callable[[JobSummary], None]] = None,
                 on_open_guide: Optional[Callable[[JobSummary], None]] = None
                 ) -> None:
        super().__init__(parent)
        self.output_dir = Path(output_dir)
        self.on_resume = on_resume
        self.on_rebuild = on_rebuild
        self.on_open_guide = on_open_guide
        self.jobs: List[JobSummary] = []

        self.setWindowTitle("المهام السابقة")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumSize(820, 460)
        self._build()
        self.refresh()

    # ------------------------------------------------------------------
    def _build(self) -> None:
        layout = QVBoxLayout(self)

        self.path_label = QLabel(str(self.output_dir))
        self.path_label.setWordWrap(True)
        self.path_label.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        layout.addWidget(self.path_label)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        # D-335: بقية الأعمدة على قدر محتواها — «آخر تحديث» كان يُقصّ
        # خلف «…» فيختفي الوقت الذي العمود موجود لأجله.
        for column in range(1, len(COLUMNS)):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda *_: self.open_document())
        layout.addWidget(self.table, 1)

        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        layout.addWidget(self.detail)

        # D-335: «تحديث» بلا أي أثر مرئي كان يبدو معطّلًا.
        self.refresh_label = QLabel("")
        self.refresh_label.setStyleSheet(
            f"color: {theme.MUTED}; font-size: 12px;")
        layout.addWidget(self.refresh_label)

        buttons = QHBoxLayout()
        self.open_button = QPushButton("فتح المستند")
        self.open_button.clicked.connect(self.open_document)
        self.folder_button = QPushButton("فتح المجلد")
        self.folder_button.clicked.connect(self.open_folder)
        self.rebuild_button = QPushButton("أعد بناء المستند")
        self.rebuild_button.setToolTip(
            "يعيد التوليد من الخطة المحفوظة بالإعدادات الحالية — ثوانٍ.")
        self.rebuild_button.clicked.connect(self.rebuild)
        self.resume_button = QPushButton("أكمل المعالجة")
        self.resume_button.setToolTip(
            "يتابع من أول مرحلة غير مكتملة — لا يعيد ما أُنجز.")
        self.resume_button.clicked.connect(self.resume)
        self.edit_button = QPushButton("تصحيح التفريغ…")
        self.edit_button.setToolTip(
            "صحّح النصّ بجوار صوته، ثم أعد بناء المستند والترجمات منه — بلا "
            "إعادة تفريغ.")
        self.edit_button.clicked.connect(self.edit_transcript)
        refresh = QPushButton("تحديث")
        refresh.clicked.connect(self.refresh)
        close = QPushButton("إغلاق")
        close.clicked.connect(self.accept)

        for button in (self.open_button, self.folder_button,
                       self.rebuild_button, self.edit_button, self.resume_button,
                       refresh, close):
            buttons.addWidget(button)
        layout.addLayout(buttons)

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        # D-335: التحديث كان يعيد الاختيار والتمرير للأولى دائمًا؛
        # يُحفظ المختار بمجلده ويُستعاد إن بقي في القائمة.
        chosen = self.selected()
        chosen_dir = chosen.job_dir if chosen else None
        self.jobs = list_jobs(self.output_dir, include_guides=True)
        self.table.setRowCount(len(self.jobs))
        for row, job in enumerate(self.jobs):
            moment = job.updated_at
            if moment is not None and moment.tzinfo is not None:
                moment = moment.astimezone()   # D-252: لا عرض UTC خامًا
            updated = moment.strftime("%Y-%m-%d %H:%M") if moment else "—"
            values = (job.name, job.status_label, job.stage_label,
                      f"{job.progress:.0f}%", updated)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, column, item)
        if self.jobs:
            # ‏setCurrentCell لا selectRow: الثانية لم تحدّد الصفّ في هذا الجدول
            # (رأسٌ عمودي مخفي) فبقيت الأزرار معطّلة حتى ينقر المستخدم.
            row = next((i for i, job in enumerate(self.jobs)
                        if job.job_dir == chosen_dir), 0)
            self.table.setCurrentCell(row, 0)
            self.table.scrollToItem(self.table.item(row, 0))
        self.refresh_label.setText(
            f"حُدّثت القائمة {datetime.now():%H:%M:%S} — "
            f"{len(self.jobs)} مهمة")
        self._update_buttons()

    def selected(self) -> Optional[JobSummary]:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        index = rows[0].row()
        return self.jobs[index] if 0 <= index < len(self.jobs) else None

    def _update_buttons(self) -> None:
        job = self.selected()
        has_document = bool(job and job.document
                            and job.document.exists())
        self.open_button.setEnabled(has_document)
        # H20: تعطيل مفسَّر دائمًا لا صامت.
        self.open_button.setToolTip(
            f"يفتح: {job.document}" if has_document and job else
            "لا مستند مكتمل لهذه المهمة بعد — أكمل معالجتها أو "
            "أعد بناء مستندها إن أمكن.")
        self.folder_button.setEnabled(job is not None)
        self.rebuild_button.setEnabled(bool(job and job.can_rebuild))
        guide = bool(job and job.is_guide)
        self.rebuild_button.setText("مراجعة الدليل وتعديله…" if guide
                                    else "أعد بناء المستند")
        self.rebuild_button.setToolTip(
            "يفتح الدليل: تعديل الخطوات وتسجيل إجراء آخر وإعادة الإخراج." if guide
            else "يعيد التوليد من الخطة المحفوظة بالإعدادات الحالية — ثوانٍ.")
        self.resume_button.setEnabled(
            bool(job and job.can_resume and self.on_resume))
        self.edit_button.setEnabled(bool(job and job.can_edit_transcript))

        if job is None:
            self.detail.setText(
                "لا توجد مهام في مجلد الحفظ بعد." if not self.jobs else "")
            return
        if job.is_guide:
            parts = ["المصدر: سجّلني — دليل خطوة بخطوة"]
            if job.document:
                parts.append(f"المخرج: {job.document.name}")
            else:
                parts.append("لا مستند مكتمل لهذا الدليل بعد — "
                             "«فتح المستند» معطّل لهذا السبب.")
            self.detail.setText("   ·   ".join(parts))
            return
        parts = [f"المصدر: {job.source.name if job.source else '—'}"]
        if job.document:
            parts.append(f"المخرج: {job.document.name}")
        else:
            parts.append("لا مستند مكتمل لهذه المهمة بعد — "
                         "«فتح المستند» معطّل لهذا السبب.")
        if job.last_error_label:
            parts.append(f"آخر خطأ: {job.last_error_label}")
        if job.source and not job.source.exists():
            parts.append("⚠ الملف المصدر لم يعد في مكانه — المتابعة متعذّرة.")
        # كل جزء في سطر: السطر الواحد كان يقصّ المصدر/المخرج (D-335).
        self.detail.setText("\n".join(parts))

    # ------------------------------------------------------------------
    def open_document(self) -> None:
        job = self.selected()
        if job and job.document and job.document.exists():
            open_path(job.document)
        elif job is not None:
            # حُذف/نُقل بعد عرض القائمة: تفسير وتحديث لا صمت (H20).
            arabic_warning(
                self, "المستند غير موجود",
                "لا مستند مكتمل لهذه المهمة في مكانه الآن — "
                "ربما حُذف أو نُقل. حُدّثت القائمة.")
            self.refresh()

    def open_folder(self) -> None:
        job = self.selected()
        if job and job.job_dir.exists():
            open_path(job.job_dir)

    def edit_transcript(self) -> None:
        """يفتح محرّر التفريغ. «حفظ وإعادة البناء» يتابع المعالجة كالاستئناف.

        المتابعة لا إعادة البناء من الخطة: الخطة نفسها بُنيت من النصّ القديم،
        فتصحيحه يُبطلها (‏``core/transcript_edit``) ويُعاد بناؤها ثم المستند.
        """
        job = self.selected()
        if job is None or not job.can_edit_transcript:
            return
        from core.transcript_edit import TranscriptEditError
        from ui.transcript_editor import TranscriptEditor

        rebuild = None
        if self.on_resume and job.source is not None and job.source.exists():
            def rebuild(job=job):
                self.accept()
                self.on_resume(job)
        try:
            editor = TranscriptEditor(job.job_dir, self, on_rebuild=rebuild)
        except TranscriptEditError as exc:
            arabic_warning(self, "تعذّر فتح التفريغ", str(exc))
            return
        editor.exec()
        self.refresh()

    def rebuild(self) -> None:
        job = self.selected()
        if job and job.is_guide:
            if self.on_open_guide:
                self.accept()
                self.on_open_guide(job)
            else:
                self.open_folder()
            return
        if job and self.on_rebuild:
            self.on_rebuild(job)
            self.refresh()
        elif job:
            arabic_information(self, "غير متاح",
                                    "إعادة البناء غير متاحة من هنا.")

    def resume(self) -> None:
        job = self.selected()
        if job and self.on_resume:
            self.on_resume(job)
            self.accept()
