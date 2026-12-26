"""محرّر التفريغ: تصحيح النصّ بجوار صوته، ثم إعادة بناء المخرجات.

المرحلة 3 من خطة 18 نوفمبر (البند 1). المنطق كلّه في ``core/transcript_edit``؛
هذه النافذة تعرضه:

* جدولٌ من اليمين لليسار: الوقت، والنصّ قابلًا للتحرير، وعلامةٌ لما يختلف
  عمّا كتبه النموذج.
* **اسمع المقطع** (‏F5): يُشغَّل من الملف المصدر نفسه من بداية المقطع إلى
  نهايته. الصوت المستخرج يُحذف بعد النجاح، والمصدر هو ما يملكه المعلّم.
* **استبدال في كل المقاطع**: اسمٌ أخطأه النموذج في المحاضرة كلّها يُصحَّح مرّة.
* **حفظ وإعادة البناء**: يحفظ ثم يتابع المعالجة، فتُعاد الخطة والمستند
  والترجمات من النصّ المصحَّح بلا تفريغ ولا استخراج صور.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core import transcript_edit as te
from ui import theme
from ui.dialogs import arabic_question, arabic_save_prompt, arabic_warning

COLUMNS = ("الوقت", "النصّ", "")
EDITED_MARK = "✎"
#: لون صفّ المقطع المصحَّح — فاتح ليُقرأ النصّ فوقه في السمتين.
EDITED_COLOR = QColor(255, 244, 214)


def clock(seconds: float) -> str:
    seconds = int(max(0.0, seconds))
    hours, rest = divmod(seconds, 3600)
    return (f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours
            else f"{rest // 60}:{rest % 60:02d}")


class TranscriptEditor(QDialog):
    def __init__(self, job_dir: Path, parent=None,
                 on_rebuild: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent)
        self.job_dir = Path(job_dir)
        self.on_rebuild = on_rebuild
        self.rows: List[te.SegmentRow] = []
        self._loading = False
        self._player: Any = None
        self._stop_at: Optional[int] = None

        self.setWindowTitle("تصحيح التفريغ")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumSize(900, 560)
        self._build()
        self.reload()

    # ------------------------------------------------------------------
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        intro = QLabel(
            "صحّح النصّ في عمود «النصّ» مباشرة. كل تعديل — كتابةً أو استبدالًا "
            "أو تراجعًا — مسودة لا تُحفظ ولا تمسّ ملفات المهمّة حتى تضغط "
            "«حفظ»؛ وإغلاق النافذة قبلها يسألك. بعد الحفظ تُعاد صياغة "
            "المستند والترجمات من النصّ المصحَّح — بلا إعادة تفريغ.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        tools = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("ابحث في النصّ…")
        self.filter_edit.textChanged.connect(self._apply_filter)
        tools.addWidget(self.filter_edit, 2)
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("استبدل…")
        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText("بـ…")
        self.whole_word = QCheckBox("كلمة كاملة")
        self.whole_word.setChecked(True)
        self.replace_button = QPushButton("استبدل في كل المقاطع")
        self.replace_button.clicked.connect(self.replace_all)
        for widget in (self.find_edit, self.replace_edit):
            tools.addWidget(widget, 1)
        tools.addWidget(self.whole_word)
        tools.addWidget(self.replace_button)
        layout.addLayout(tools)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.table.setWordWrap(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.table, 1)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        layout.addWidget(self.status)

        buttons = QHBoxLayout()
        self.play_button = QPushButton("▶ اسمع المقطع (F5)")
        self.play_button.clicked.connect(self.play_selected)
        self.save_button = QPushButton("حفظ")
        self.save_button.clicked.connect(self.save)
        self.rebuild_button = QPushButton("حفظ وإعادة بناء المستند")
        self.rebuild_button.clicked.connect(self.save_and_rebuild)
        self.rebuild_button.setEnabled(self.on_rebuild is not None)
        self.revert_button = QPushButton("تراجع عن كل التصحيحات")
        self.revert_button.clicked.connect(self.revert)
        self.glossary_button = QPushButton("اقتراحات للقاموس…")
        self.glossary_button.setToolTip(
            "ما صحّحته وما قُرئ على الشاشة — اختر منه ما يُحفظ في قاموس المادة.")
        self.glossary_button.clicked.connect(self.open_glossary)
        close = QPushButton("إغلاق")
        close.clicked.connect(self.close)
        for button in (self.play_button, self.save_button, self.rebuild_button,
                       self.revert_button, self.glossary_button, close):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        QShortcut(QKeySequence("F5"), self, activated=self.play_selected)
        QShortcut(QKeySequence.StandardKey.Save, self, activated=self.save)

        self.source = te.source_media(self.job_dir)
        if self.source is None:
            self.play_button.setEnabled(False)
            self.play_button.setToolTip("الملف المصدر لم يعد في مكانه.")

    # ------------------------------------------------------------------
    def reload(self) -> None:
        self.rows = te.load_segments(self.job_dir)
        self._loading = True
        try:
            self.table.setRowCount(len(self.rows))
            for index, row in enumerate(self.rows):
                time_item = QTableWidgetItem(clock(row.start))
                time_item.setFlags(time_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                time_item.setData(Qt.ItemDataRole.UserRole, row.id)
                time_item.setToolTip(f"{clock(row.start)} – {clock(row.end)}")
                text_item = QTableWidgetItem(row.text)
                mark = QTableWidgetItem(EDITED_MARK if row.edited else "")
                mark.setFlags(mark.flags() & ~Qt.ItemFlag.ItemIsEditable)
                mark.setToolTip("يختلف عمّا كتبه النموذج" if row.edited else "")
                for column, item in enumerate((time_item, text_item, mark)):
                    if row.edited:
                        item.setBackground(EDITED_COLOR)
                    self.table.setItem(index, column, item)
            self.table.resizeRowsToContents()
        finally:
            self._loading = False
        self._apply_filter(self.filter_edit.text())
        self._update_status()

    def pending_edits(self) -> Dict[int, str]:
        """ما غيّره المستخدم في الجدول ولم يُحفظ بعد."""
        edits = {}
        for index, row in enumerate(self.rows):
            item = self.table.item(index, 1)
            if item is not None and item.text() != row.text:
                edits[row.id] = item.text()
        return edits

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if not self._loading and item.column() == 1:
            self._update_status()

    def _update_status(self) -> None:
        pending = len(self.pending_edits())
        edited = sum(row.edited for row in self.rows)
        parts = [f"{len(self.rows)} مقطعًا", f"مصحَّح: {edited}"]
        needle = self.filter_edit.text().strip()
        if needle:
            visible = sum(not self.table.isRowHidden(i)
                          for i in range(len(self.rows)))
            parts.append(f"نتائج البحث: {visible} من {len(self.rows)}")
        if not self.rows:
            parts.append("لا مقاطع كلام في هذه المهمّة — لا شيء يُصحَّح")
        if pending:
            parts.append(f"تعديلات لم تُحفظ: {pending}")
        if self.source is None:
            parts.append("⚠ الملف المصدر لم يعد في مكانه — الاستماع وإعادة البناء متعذّران")
        self.status.setText("   ·   ".join(parts))
        self.save_button.setEnabled(bool(pending))
        self.revert_button.setEnabled(bool(edited or pending))
        self.rebuild_button.setEnabled(self.on_rebuild is not None and self.source is not None)

    def _apply_filter(self, text: str) -> None:
        needle = (text or "").strip()
        for index, row in enumerate(self.rows):
            item = self.table.item(index, 1)
            shown = item.text() if item is not None else row.text
            self.table.setRowHidden(index, bool(needle) and needle not in shown)
        if not self._loading:
            self._update_status()

    # ------------------------------------------------------------------
    def save(self) -> int:
        edits = self.pending_edits()
        if not edits:
            return 0
        try:
            changed = te.apply_edits(self.job_dir, edits)
        except te.TranscriptEditError as exc:
            arabic_warning(self, "تعذّر الحفظ", str(exc))
            return 0
        self.reload()
        return changed

    def save_and_rebuild(self) -> None:
        self.save()
        if self.on_rebuild is None:
            return
        self._stop_playback()
        self.accept()
        self.on_rebuild()

    def replace_all(self) -> None:
        # مسودة فقط (D-266): الاستبدال يغيّر الجدول ولا يكتب على القرص؛
        # «حفظ» وحده يحفظ، والإغلاق قبلها يطالب بالحفظ أو التجاهل.
        texts = {}
        for index, row in enumerate(self.rows):
            item = self.table.item(index, 1)
            texts[row.id] = item.text() if item is not None else row.text
        try:
            edits = te.replace_in_texts(
                texts, self.find_edit.text(), self.replace_edit.text(),
                whole_word=self.whole_word.isChecked())
        except te.TranscriptEditError as exc:
            arabic_warning(self, "تعذّر الاستبدال", str(exc))
            return
        self._loading = True
        try:
            for index, row in enumerate(self.rows):
                if row.id in edits:
                    self.table.item(index, 1).setText(edits[row.id])
        finally:
            self._loading = False
        self._apply_filter(self.filter_edit.text())
        self._update_status()
        self.status.setText(
            f"استُبدل في {len(edits)} مقطعًا — لم يُحفظ بعد.   ·   "
            + self.status.text())

    def revert(self) -> None:
        if not arabic_question(
                self, "تراجع عن كل التصحيحات",
                "يعود النصّ في الجدول كما كتبه النموذج. هذا تراجع كمسودة: "
                "لا يُحفظ ولا يمسّ ملفات المهمّة حتى تضغط «حفظ»، وسجلّ "
                "التصحيحات يبقى بعد الحفظ. متابعة؟",
                yes="نعم، تراجع", no="لا"):
            return
        originals = te.original_texts(self.job_dir)
        self._loading = True
        try:
            for index, row in enumerate(self.rows):
                if row.id in originals:
                    self.table.item(index, 1).setText(originals[row.id])
        finally:
            self._loading = False
        self._apply_filter(self.filter_edit.text())
        self._update_status()

    def open_glossary(self) -> None:
        """قاموس المادة مع اقتراحات هذه المهمّة (التصحيحات المحفوظة والشاشة)."""
        if self.pending_edits():
            if not arabic_question(
                    self, "تعديلات لم تُحفظ",
                    "اقتراحات القاموس تُبنى على التصحيحات المحفوظة. "
                    "احفظ تعديلاتك الآن ثم افتح القاموس؟",
                    yes="نعم، احفظ وافتح", no="لا"):
                return
            self.save()
        from core.glossary_store import GlossaryError
        from ui.glossary_dialog import GlossaryDialog

        try:
            GlossaryDialog(None, self, job_dir=self.job_dir).exec()
        except GlossaryError as exc:
            arabic_warning(self, "قواميس المواد", str(exc))

    # ------------------------------------------------------------------
    def selected_row(self) -> Optional[te.SegmentRow]:
        index = self.table.currentRow()
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def play_selected(self) -> None:
        row = self.selected_row()
        if row is None or self.source is None:
            return
        if self._player is None:
            from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer

            self._player = QMediaPlayer(self)
            self._audio = QAudioOutput(self)
            self._player.setAudioOutput(self._audio)
            self._player.setSource(QUrl.fromLocalFile(str(self.source)))
            self._player.positionChanged.connect(self._on_position)
        self._stop_at = int(row.end * 1000)
        self._player.setPosition(int(row.start * 1000))
        self._player.play()

    def _on_position(self, position: int) -> None:
        if self._stop_at is not None and position >= self._stop_at:
            self._stop_playback()

    def _stop_playback(self) -> None:
        self._stop_at = None
        if self._player is not None:
            QTimer.singleShot(0, self._player.pause)

    def closeEvent(self, event) -> None:          # noqa: N802 - Qt
        if self.pending_edits():
            answer = arabic_save_prompt(
                self, "تعديلات لم تُحفظ",
                "في الجدول تعديلات لم تُحفظ بعد. احفظها قبل الإغلاق، "
                "أو تجاهلها فيبقى النصّ المحفوظ كما هو؟")
            if answer == "cancel":
                event.ignore()
                return
            if answer == "save":
                self.save()
        self._stop_playback()
        super().closeEvent(event)
