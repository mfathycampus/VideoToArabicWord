"""حوار «المساعدة والدعم وحول معين» — مدخل ظاهر داخل التطبيق.

كان التطبيق بلا أي مساعدة/دعم/«حول» (عيب UX موثق 2026-12-28):
العميل لا يعرف إصداره ولا أين يطلب الدعم. الحوار يعرض الإصدار
والعناوين الرسمية فقط؛ لا يُرسل أي شيء — النسخ وفتح الموقع
بضغطة صريحة من المستخدم وحده.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from identity import APP_SLOGAN, APP_SLOGAN_SUB
from ui import theme
from version import APP_VERSION

SUPPORT_EMAIL = "support@getmaeen.com"
HELLO_EMAIL = "hello@getmaeen.com"
SITE_URL = "https://getmaeen.com"


def _line(text: str, *, bold: bool = False) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    # الاسم المقروء لقارئ الشاشة/UIA هو النص نفسه لا عنوان عام يحجبه.
    label.setAccessibleName(text)
    if bold:
        label.setStyleSheet("font-weight: 700; font-size: 15px;")
    return label


class HelpDialog(QDialog):
    """مساعدة ودعم وحول: إصدار وعناوين رسمية، بلا إرسال أي شيء."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("المساعدة والدعم وحول معين")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        self.title_label = _line("معين", bold=True)
        layout.addWidget(self.title_label)
        layout.addWidget(_line(f"{APP_SLOGAN} — {APP_SLOGAN_SUB}"))
        self.version_label = _line(f"الإصدار: {APP_VERSION}")
        layout.addWidget(self.version_label)

        layout.addWidget(_line("الدعم والمساعدة:", bold=True))
        self.support_label = _line(
            f"البريد للدعم الفني: {SUPPORT_EMAIL}")
        layout.addWidget(self.support_label)
        self.hello_label = _line(
            f"البريد للاستفسارات العامة: {HELLO_EMAIL}")
        layout.addWidget(self.hello_label)
        self.site_label = _line(f"الموقع: {SITE_URL}")
        layout.addWidget(self.site_label)
        note = _line("عند مراسلة الدعم اذكر إصدار معين أعلاه ووصف "
                     "المشكلة كما ظهرت لك.")
        note.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        layout.addWidget(note)

        buttons = QHBoxLayout()
        self.copy_support_button = QPushButton("نسخ بريد الدعم")
        self.copy_support_button.setAccessibleName(
            f"نسخ بريد الدعم {SUPPORT_EMAIL}")
        self.copy_support_button.clicked.connect(
            lambda: self._copy(SUPPORT_EMAIL, self.copy_support_button))
        buttons.addWidget(self.copy_support_button)
        self.open_site_button = QPushButton("فتح موقع معين")
        self.open_site_button.setAccessibleName(
            f"فتح موقع معين {SITE_URL}")
        self.open_site_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(SITE_URL)))
        buttons.addWidget(self.open_site_button)
        buttons.addStretch(1)
        self.close_button = QPushButton("إغلاق")
        self.close_button.clicked.connect(self.accept)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    @staticmethod
    def _copy(text: str, button: QPushButton) -> None:
        QApplication.clipboard().setText(text)
        button.setText("نُسخ ✓")
