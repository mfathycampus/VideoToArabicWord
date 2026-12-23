"""نافذة قواميس المواد — اختيار القاموس وتحريره ومراجعة اقتراحات مهمّة.

المنطق في ``core/glossary_store``. هنا ما يراه المعلّم:

* القاموس المختار للمعالجة (أو «بلا قاموس»)، وإنشاء قاموس وحذفه.
* مصطلحاته بمصدر كلٍّ منها، وإضافة وحذف وتراجع.
* **اقتراحات من مهمّة** (حين تُفتح من محرّر التفريغ): ما قُرئ على الشاشة وما
  صحّحه. لا يُضاف شيء إلا بتأشيره. ما يبدو اسم شخص يظهر معطّلًا بسببه.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core import glossary_store as gs
from ui import theme

NONE_LABEL = "— بلا قاموس مادة —"


class GlossaryDialog(QDialog):
    def __init__(self, config=None, parent=None, job_dir: Optional[Path] = None,
                 store: Optional[gs.GlossaryStore] = None,
                 on_change: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent)
        self.config = config
        self.job_dir = Path(job_dir) if job_dir else None
        self.store = store or gs.GlossaryStore()
        self.on_change = on_change
        self.setWindowTitle("قواميس المواد")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumSize(720, 560)
        self._build()
        self._fill_names(self._active_name())

    # ------------------------------------------------------------------
    def _active_name(self) -> str:
        if self.config is None:
            return ""
        return getattr(self.config.whisper, "subject_glossary", "") or ""

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        intro = QLabel(
            "قاموسٌ لكل مادة: أسماء البرامج والقوائم والمصطلحات التي تتكرّر في "
            "محاضراتها. يُدمج مع «مصطلحات المادة» عند المعالجة فيتعرّف عليها "
            "النموذج. لا تُحفظ فيه أسماء أشخاص.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        top = QHBoxLayout()
        top.addWidget(QLabel("القاموس:"))
        self.names = QComboBox()
        self.names.currentIndexChanged.connect(self._on_name_changed)
        top.addWidget(self.names, 1)
        self.new_button = QPushButton("جديد…")
        self.new_button.clicked.connect(self.create)
        self.delete_button = QPushButton("حذف القاموس")
        self.delete_button.clicked.connect(self.delete)
        top.addWidget(self.new_button)
        top.addWidget(self.delete_button)
        layout.addLayout(top)
        self.active_hint = QLabel("")
        self.active_hint.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        layout.addWidget(self.active_hint)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(("المصطلح", "المصدر"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.add_edit = QLineEdit()
        self.add_edit.setPlaceholderText("أضف مصطلحات مفصولة بفواصل…")
        self.add_edit.returnPressed.connect(self.add_typed)
        self.add_button = QPushButton("أضف")
        self.add_button.clicked.connect(self.add_typed)
        self.remove_button = QPushButton("احذف المحدّد")
        self.remove_button.clicked.connect(self.remove_selected)
        self.undo_button = QPushButton("تراجع")
        self.undo_button.clicked.connect(self.undo)
        row.addWidget(self.add_edit, 1)
        for button in (self.add_button, self.remove_button, self.undo_button):
            row.addWidget(button)
        layout.addLayout(row)

        self.suggestions_box = QGroupBox("اقتراحات من هذه المهمّة")
        box = QVBoxLayout(self.suggestions_box)
        self.suggestions = QListWidget()
        box.addWidget(self.suggestions)
        self.accept_button = QPushButton("أضف المؤشَّر عليه إلى القاموس")
        self.accept_button.clicked.connect(self.add_checked)
        box.addWidget(self.accept_button)
        self.suggestions_box.setVisible(self.job_dir is not None)
        layout.addWidget(self.suggestions_box, 1)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        layout.addWidget(self.status)
        close = QPushButton("إغلاق")
        close.clicked.connect(self.accept)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignLeft)

    # ------------------------------------------------------------------
    def current(self) -> str:
        return self.names.currentData() or ""

    def _fill_names(self, select: str = "") -> None:
        if not select and self.config is None and self.store.names():
            # من محرّر التفريغ: لا قاموس «مختار»، فالأول جاهزٌ لتلقّي الاقتراحات.
            select = self.store.names()[0]
        self.names.blockSignals(True)
        self.names.clear()
        self.names.addItem(NONE_LABEL, "")
        for name in self.store.names():
            self.names.addItem(name, name)
        index = max(0, self.names.findData(select)) if select else 0
        self.names.setCurrentIndex(index)
        self.names.blockSignals(False)
        self._on_name_changed()

    def _on_name_changed(self, *_args) -> None:
        name = self.current()
        if self.config is not None and name != self._active_name():
            self.config.whisper.subject_glossary = name
            if self.on_change:
                self.on_change()
        if self.config is not None:
            self.active_hint.setText(
                f"يُستعمل «{name}» في المعالجة القادمة." if name
                else "لا قاموس مادة في المعالجة القادمة.")
        has = bool(name)
        for widget in (self.delete_button, self.add_edit, self.add_button,
                       self.remove_button, self.undo_button, self.accept_button):
            widget.setEnabled(has)
        self.refresh()

    def refresh(self) -> None:
        name = self.current()
        terms = self.store.terms(name) if name else []
        self.table.setRowCount(len(terms))
        for index, term in enumerate(terms):
            self.table.setItem(index, 0, QTableWidgetItem(term.text))
            self.table.setItem(index, 1, QTableWidgetItem(
                gs.SOURCE_LABELS.get(term.source, term.source)))
        self._fill_suggestions([t.text for t in terms])

    def _fill_suggestions(self, existing) -> None:
        self.suggestions.clear()
        if self.job_dir is None:
            return
        candidates = gs.candidates_for_job(self.job_dir, existing)
        for candidate in candidates:
            label = f"{candidate.text}   ·   {gs.SOURCE_LABELS[candidate.source]}"
            if candidate.count > 1:
                label += f" ({candidate.count})"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, (candidate.text, candidate.source))
            if candidate.blocked:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                item.setToolTip(candidate.blocked)
                item.setText(f"{label}   ·   ✕ {candidate.blocked.split(' — ')[0]}")
            else:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                # التصحيح مؤشَّر افتراضيًّا (المعلّم كتبه)، والشاشة لا (قد لا يُنطق).
                item.setCheckState(Qt.CheckState.Checked if candidate.source == "correction"
                                   else Qt.CheckState.Unchecked)
            self.suggestions.addItem(item)
        if not candidates:
            self.suggestions.addItem(QListWidgetItem("لا اقتراحات جديدة من هذه المهمّة."))

    def _report(self, result: gs.AddResult) -> None:
        parts = []
        if result.added:
            parts.append(f"أُضيف {len(result.added)}")
        if result.rejected:
            parts.append("رُفض: " + "، ".join(f"{t} ({why})" for t, why in result.rejected[:4]))
        self.status.setText("   ·   ".join(parts))

    # ------------------------------------------------------------------
    def create(self) -> None:
        name, ok = QInputDialog.getText(self, "قاموس جديد", "اسم المادة:")
        if not ok:
            return
        try:
            self.store.create(name)
        except gs.GlossaryError as exc:
            QMessageBox.warning(self, "تعذّر الإنشاء", str(exc))
            return
        self._fill_names(gs.normalize(name))

    def delete(self) -> None:
        name = self.current()
        if not name:
            return
        answer = QMessageBox.question(
            self, "حذف القاموس",
            f"يُحذف قاموس «{name}» بكل مصطلحاته نهائيًّا. متابعة؟")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.store.delete(name)
        self._fill_names("")

    def add_typed(self) -> None:
        name = self.current()
        if not name or not self.add_edit.text().strip():
            return
        self._report(self.store.add(name, [self.add_edit.text()], source="user"))
        self.add_edit.clear()
        self.refresh()

    def add_checked(self) -> None:
        name = self.current()
        if not name:
            return
        picked: dict[str, list[str]] = {"screen": [], "correction": []}
        for index in range(self.suggestions.count()):
            item = self.suggestions.item(index)
            data = item.data(Qt.ItemDataRole.UserRole)
            if data and item.checkState() == Qt.CheckState.Checked:
                picked[data[1]].append(data[0])
        job = self.job_dir.name if self.job_dir else ""
        total = gs.AddResult()
        for source, texts in picked.items():
            if texts:
                result = self.store.add(name, texts, source=source, job=job)
                total.added += result.added
                total.rejected += result.rejected
        self._report(total)
        self.refresh()

    def remove_selected(self) -> None:
        name = self.current()
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        texts = [self.table.item(r, 0).text() for r in rows]
        if name and texts:
            self.store.remove(name, texts)
            self.status.setText(f"حُذف {len(texts)}.")
            self.refresh()

    def undo(self) -> None:
        name = self.current()
        if not name:
            return
        self.status.setText(self.store.undo(name) or "لا شيء للتراجع عنه.")
        self.refresh()
