"""حوارات اختيار ملف/مجلد عربية دائمًا (D-321).

حوار الملف الأصلي في Windows يتبع لغة نظام التشغيل، فظهر Open/Cancel
بالإنجليزية على جهاز العميل رغم أن التطبيق عربي RTL بالكامل. الحوار
غير الأصلي من Qt نفسه يتيح تسمية كل زر بالعربية بصرف النظر عن لغة
النظام، فلا يعتمد تعريب الواجهة على إعدادات جهاز العميل.
"""
from __future__ import annotations

from PyQt6.QtWidgets import QFileDialog


def _arabic_dialog(parent, title: str, start: str) -> QFileDialog:
    dialog = QFileDialog(parent, title, start)
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    dialog.setLabelText(QFileDialog.DialogLabel.Reject, "إلغاء")
    dialog.setLabelText(QFileDialog.DialogLabel.LookIn, "ابحث في:")
    dialog.setLabelText(QFileDialog.DialogLabel.FileName, "اسم الملف:")
    dialog.setLabelText(QFileDialog.DialogLabel.FileType, "نوع الملفات:")
    return dialog


def open_file(parent, title: str, start: str, file_filter: str) -> str:
    """يختار ملفًا واحدًا؛ يعيد مساره أو "" عند الإلغاء."""
    dialog = _arabic_dialog(parent, title, start)
    dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
    dialog.setNameFilter(file_filter)
    dialog.setLabelText(QFileDialog.DialogLabel.Accept, "فتح")
    if dialog.exec() and dialog.selectedFiles():
        return dialog.selectedFiles()[0]
    return ""


def existing_directory(parent, title: str, start: str) -> str:
    """يختار مجلدًا موجودًا؛ يعيد مساره أو "" عند الإلغاء."""
    dialog = _arabic_dialog(parent, title, start)
    dialog.setFileMode(QFileDialog.FileMode.Directory)
    dialog.setOption(QFileDialog.Option.ShowDirsOnly, True)
    dialog.setLabelText(QFileDialog.DialogLabel.Accept, "اختيار")
    if dialog.exec() and dialog.selectedFiles():
        return dialog.selectedFiles()[0]
    return ""
