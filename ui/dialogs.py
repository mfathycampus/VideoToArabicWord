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
