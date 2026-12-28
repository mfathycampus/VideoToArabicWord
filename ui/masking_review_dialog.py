"""مراجعة بشرية للقطات المموّهة قبل التصدير (تركيب C، D-404).

الطريق الطبيعي المثبت في السوق (Scribe/Tango): التمويه الآلي
متعدد الطبقات مساعدة، والإنسان يراجع اللقطات كما ستخرج فعلًا
ويؤكد صراحة قبل أي مخرج. لا ادعاء 100% آلي: التأكيد هنا جزء
من حدّ المنتج المعلن، والرفض يعني لا تصدير.
"""
from __future__ import annotations

from pathlib import Path
from typing import Mapping, Optional, Sequence

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class MaskingReviewDialog(QDialog):
    """يعرض اللقطات بعد التمويه؛ التأكيد مقفل حتى إقرار صريح."""

    def __init__(self, frame_paths: Sequence[Path],
                 summary: Optional[Mapping] = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("مراجعة اللقطات المموّهة قبل التصدير")
        self.frame_paths = [Path(p) for p in frame_paths]
        self.frame_count = len(self.frame_paths)
        summary = summary or {}

        layout = QVBoxLayout(self)
        masked = int(summary.get("masked_lines") or 0)
        withheld = int(summary.get("withheld") or 0)
        layout.addWidget(QLabel(
            f"راجع اللقطات كما ستظهر في المخرج ({self.frame_count} لقطة، "
            f"{masked} سطرًا مموّهًا، {withheld} لقطة محجوبة). "
            "التمويه الآلي مساعدة لا ضمان كامل؛ إن رأيت بيانًا "
            "حساسًا مقروءًا فألغِ ولا تُصدّر."))

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        holder = QWidget()
        holder_layout = QVBoxLayout(holder)
        for path in self.frame_paths:
            pixmap = QPixmap(str(path))
            label = QLabel(holder)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if pixmap.isNull():
                label.setText(f"تعذّر عرض اللقطة: {path.name}")
            else:
                label.setPixmap(pixmap.scaledToWidth(
                    640, Qt.TransformationMode.SmoothTransformation))
            holder_layout.addWidget(label)
            holder_layout.addWidget(QLabel(path.name, holder))
        scroll.setWidget(holder)
        layout.addWidget(scroll)

        self.reviewed_checkbox = QCheckBox(
            "راجعت اللقطات المعروضة، ولا بيان حساس مقروء فيها")
        self.reviewed_checkbox.toggled.connect(self._refresh_confirm)
        layout.addWidget(self.reviewed_checkbox)

        buttons = QHBoxLayout()
        self.confirm_button = QPushButton("تأكيد وتصدير")
        self.confirm_button.setEnabled(False)
        self.confirm_button.clicked.connect(self.accept)
        self.cancel_button = QPushButton("إلغاء — لا تصدير")
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.confirm_button)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)
        self.resize(720, 640)

    def _refresh_confirm(self, _checked: bool = False) -> None:
        self.confirm_button.setEnabled(
            self.frame_count > 0 and self.reviewed_checkbox.isChecked())


def confirm_masked_frames(parent, frame_paths: Sequence[Path],
                          summary: Optional[Mapping] = None) -> bool:
    """True فقط بتأكيد صريح بعد المراجعة؛ أي إغلاق آخر رفض."""
    dialog = MaskingReviewDialog(frame_paths, summary, parent)
    return dialog.exec() == QDialog.DialogCode.Accepted
