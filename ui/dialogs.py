"""حوارات عربية الأزرار — لا Yes/No/OK إنجليزية أمام العميل (D-266/D-267).

‏QMessageBox الجاهزة تعرض أزرار النظام بلغة نظام التشغيل، فعلى ويندوز
إنجليزي يرى العميل Yes/No/OK وسط واجهة عربية كاملة (حيًّا على v1.30.29
في تأكيد التراجع عن التصحيحات وحوار إعادة البناء). هنا تُبنى الحوارات
بأزرار عربية صريحة واتجاه من اليمين لليسار.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox


def _box(parent, title: str, text: str,
         icon: QMessageBox.Icon) -> QMessageBox:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon(icon)
    box.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    return box


def arabic_question(parent, title: str, text: str,
                    yes: str = "نعم", no: str = "لا",
                    default_yes: bool = False) -> bool:
    """سؤال تأكيد بزرّين عربيّين؛ الافتراضي «لا» فلا تنفيذ بنقرة عابرة.

    ``default_yes`` للمواضع التي كان افتراضيها «نعم» أصلًا (تنزيل
    نموذج طلبه المستخدم بنفسه) — التعريب لا يغيّر السلوك (D-313).
    """
    box = _box(parent, title, text, QMessageBox.Icon.Question)
    yes_button = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
    no_button = box.addButton(no, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(yes_button if default_yes else no_button)
    box.exec()
    return box.clickedButton() is yes_button


def arabic_information(parent, title: str, text: str) -> None:
    box = _box(parent, title, text, QMessageBox.Icon.Information)
    box.addButton("حسنًا", QMessageBox.ButtonRole.AcceptRole)
    box.exec()


def arabic_warning(parent, title: str, text: str) -> None:
    box = _box(parent, title, text, QMessageBox.Icon.Warning)
    box.addButton("حسنًا", QMessageBox.ButtonRole.AcceptRole)
    box.exec()


def arabic_critical(parent, title: str, text: str) -> None:
    box = _box(parent, title, text, QMessageBox.Icon.Critical)
    box.addButton("حسنًا", QMessageBox.ButtonRole.AcceptRole)
    box.exec()


def arabic_save_prompt(parent, title: str, text: str) -> str:
    """مطالبة إغلاق بمسودة غير محفوظة: «save» أو «discard» أو «cancel»."""
    box = _box(parent, title, text, QMessageBox.Icon.Question)
    save = box.addButton("حفظ", QMessageBox.ButtonRole.AcceptRole)
    discard = box.addButton("تجاهل التعديلات",
                            QMessageBox.ButtonRole.DestructiveRole)
    cancel = box.addButton("إلغاء", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    if clicked is save:
        return "save"
    if clicked is discard:
        return "discard"
    return "cancel"


class MergeSelectionDialog:
    """اختيار مهام الدمج وترتيبها صراحةً — بوابة Q7 (2026-12-28).

    لا شيء مختار افتراضيًا، وزر الدمج معطّل حتى اختيار مهمتين على
    الأقل؛ الترتيب هو ترتيب القائمة كما رتبه المستخدم بأزرار
    أعلى/أسفل. صفر دمج «الكل» صامتًا بترتيب آخر تحديث.
    """

    def __init__(self, parent, jobs) -> None:
        from PyQt6.QtWidgets import (
            QDialog,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QListWidget,
            QListWidgetItem,
            QPushButton,
            QVBoxLayout,
        )

        self._jobs = list(jobs)
        self.dialog = QDialog(parent)
        self.dialog.setWindowTitle("دمج مهام — اختيار وترتيب")
        self.dialog.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        layout = QVBoxLayout(self.dialog)
        layout.addWidget(QLabel(
            "اختر مهمتين منتهيتين على الأقل، ورتّبهما بأزرار "
            "أعلى/أسفل — الدمج بالترتيب الظاهر وحده، ولا يُدمج "
            "غير المختار."))
        self.list = QListWidget()
        for index, job in enumerate(self._jobs):
            item = QListWidgetItem(str(job.name))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, index)
            self.list.addItem(item)
        layout.addWidget(self.list)
        order_row = QHBoxLayout()
        self.up_button = QPushButton("أعلى")
        self.down_button = QPushButton("أسفل")
        self.up_button.clicked.connect(lambda: self._move(-1))
        self.down_button.clicked.connect(lambda: self._move(1))
        order_row.addWidget(self.up_button)
        order_row.addWidget(self.down_button)
        layout.addLayout(order_row)
        layout.addWidget(QLabel("اسم المستند الناتج:"))
        self.title_edit = QLineEdit("مستند مدموج")
        layout.addWidget(self.title_edit)
        buttons = QHBoxLayout()
        self.merge_button = QPushButton("ادمج المختار بالترتيب الظاهر")
        self.merge_button.setEnabled(False)
        self.merge_button.clicked.connect(self.dialog.accept)
        cancel = QPushButton("إلغاء")
        cancel.clicked.connect(self.dialog.reject)
        buttons.addWidget(self.merge_button)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        self.list.itemChanged.connect(self._refresh)

    def _refresh(self, *_args) -> None:
        self.merge_button.setEnabled(len(self.selected_jobs()) >= 2)

    def _move(self, delta: int) -> None:
        row = self.list.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)

    def exec(self) -> int:
        return int(self.dialog.exec())

    def selected_jobs(self) -> list:
        """المختارة بترتيب القائمة الحالي — ترتيب الدمج نفسه."""
        chosen = []
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                chosen.append(self._jobs[int(
                    item.data(Qt.ItemDataRole.UserRole))])
        return chosen

    def title(self) -> str:
        return self.title_edit.text().strip()
