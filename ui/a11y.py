"""إمكانية وصول: اسم منطوق لكل عنصر تفاعلي، في كل نافذة وحوار.

خطة التصميم 2026-12-23 (ui/DESIGN_SYSTEM.md): قارئ الشاشة لا يقرأ
تسميةً مجاورة لحقل، فكل عنصر تفاعلي بلا اسم يُنطق «زر» أو «قائمة»
فقط. هذا المساعد يشتقّ الاسم من نصّ العنصر الظاهر أو تلميحه، ويُركَّب
مرشّح أحداث على التطبيق فيُطبَّق على كل نافذة تظهر — الحوارات
المستقلّة أيضًا — دون تعديل كل حوار على حدة. الاسم المضبوط صراحة
في الكود لا يُمسّ.
"""
from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QTextEdit,
    QWidget,
)

_INTERACTIVE = (QAbstractButton, QComboBox, QLineEdit, QTextEdit,
                QPlainTextEdit, QSpinBox)


def _derived_name(widget: QWidget) -> str:
    text = ""
    if isinstance(widget, QAbstractButton):
        text = widget.text()
    elif isinstance(widget, QLineEdit):
        text = widget.placeholderText()
    if not text:
        text = widget.toolTip().split("\n")[0]
    return text.replace("&", "").strip(" …")


def apply_accessible_names(root: QWidget) -> int:
    """يسمّي كل عنصر تفاعلي بلا اسم تحت ``root``؛ يعيد عدد المسمّاة."""
    named = 0
    for widget in root.findChildren(QWidget):
        if isinstance(widget, QScrollArea) and not widget.accessibleName():
            # محطة Tab حقيقية (تمرير بلوحة المفاتيح) كانت بلا اسم.
            widget.setAccessibleName("محتوى الصفحة القابل للتمرير")
            named += 1
            continue
        if not isinstance(widget, _INTERACTIVE):
            continue
        if widget.accessibleName() or widget.objectName().startswith("qt_"):
            continue  # محرّرات داخلية (داخل SpinBox) يسمّيها أبوها
        name = _derived_name(widget)
        if name:
            widget.setAccessibleName(name)
            named += 1
    return named


class _ShowFilter(QObject):
    def eventFilter(self, obj, event):  # noqa: N802 - واجهة Qt
        if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) \
                and obj.isWindow():
            apply_accessible_names(obj)
        if event.type() == QEvent.Type.KeyPress \
                and isinstance(obj, QAbstractButton) and obj.isEnabled() \
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # D-321: Qt يفعّل الزر بـSpace فقط خارج الحوارات، فكان Enter
            # على تبويب «الإعدادات» لا يفعل شيئًا. Enter كـSpace لكل زر.
            obj.click()
            return True
        return False


def install(app) -> _ShowFilter:
    """يركّب المرشّح على التطبيق؛ يُبقى المرجع حيًّا عند المستدعي."""
    show_filter = _ShowFilter(app)
    app.installEventFilter(show_filter)
    return show_filter
