"""معالج أول تشغيل: فحص الجهاز، واختيار النموذج بأرقام مقيسة، وتنزيله.

كان أول ما يراه المعلّم نافذةً كاملة، ثم سؤالًا عن تنزيل 1.7 جيجابايت
**بعد** أن يختار فيديو ويضغط «ابدأ». المعالج يقدّم هذا القرار لحظة
التثبيت، بأرقامه الحقيقية، ويترك التنزيل قابلًا للإلغاء والاستئناف.

لا ينزّل شيئًا بلا ضغطة صريحة (ADR-014)، و«لاحقًا» تُبقي البرنامج يعمل
كما كان: يسأل عند أول معالجة.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from audio.model_manager import DEFAULT_MODEL, ModelManager
from identity import APP_SLOGAN, APP_SLOGAN_SUB
from ui import theme
from ui.model_download import ModelDownloadPanel
from utils.deps import Diagnosis


@dataclass(frozen=True)
class ModelOption:
    name: str
    headline: str
    detail: str


# الأرقام مقيسة على FLEURS العربية (مصرية)، 8 مقاطع / 86 ثانية، CPU،
# int8، الجهاز نفسه للنموذجين — docs/ASR_COMPARISON.md. لا تُغيَّر بلا قياس.
ACCURATE = ModelOption(
    DEFAULT_MODEL,
    "الدقيق (موصى به)",
    "دقة الكلمات 92.5٪ على العربية. التنزيل نحو 1.7 جيجابايت مرّة واحدة.")

#: نموذج التجربة السريعة، أو ``None`` إن لم تكن دقّته مقبولة لمستند يُسلَّم.
#: ‏small قِيس (3 ديسمبر 2026): 78.4٪ — كلمة خاطئة من كل خمس، فلا يُعرض.
#: يُعاد النظر إن ظهر نموذج خفيف يقارب 90٪ على المقاطع نفسها.
QUICK_TRIAL: Optional[ModelOption] = None


def model_options() -> List[ModelOption]:
    return [ACCURATE] + ([QUICK_TRIAL] if QUICK_TRIAL is not None else [])


def needs_first_run(config, manager: ModelManager) -> bool:
    """يُعرض المعالج مرّة، ولا يُعرض لمن عنده نموذجه المضبوط مثبّتًا."""
    if config.application.first_run_done:
        return False
    return not manager.is_available(config.whisper.model_size)


class FirstRunWizard(QDialog):
    PAGE_WELCOME, PAGE_MODEL, PAGE_DOWNLOAD, PAGE_READY = range(4)

    def __init__(self, manager: ModelManager, diagnosis: Optional[Diagnosis] = None,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self.chosen_model: Optional[str] = None
        self.setWindowTitle("مرحبًا بك في معين")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumWidth(520)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._welcome_page(diagnosis))
        self.stack.addWidget(self._model_page())
        self.stack.addWidget(self._download_page())
        self.stack.addWidget(self._ready_page())

        layout = QVBoxLayout(self)
        layout.addWidget(self.stack)

    # ---- الصفحات --------------------------------------------------------
    @staticmethod
    def _page(title: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QLabel(title)
        heading.setStyleSheet("font-size: 22px; font-weight: 600;")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        return page, layout

    @staticmethod
    def _buttons(layout: QVBoxLayout, *buttons: QPushButton) -> None:
        layout.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        for button in buttons:
            row.addWidget(button)
        layout.addLayout(row)

    def _welcome_page(self, diagnosis: Optional[Diagnosis]) -> QWidget:
        page, layout = self._page("مرحبًا بك في معين")
        intro = QLabel(f"{APP_SLOGAN}\n{APP_SLOGAN_SUB}.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        # سطرٌ واحد لما سلم، وسطرٌ لكلّ ما يحتاج انتباهًا: عشرون فحصًا
        # سليمًا قائمةٌ لا يقرؤها معلّم، وتُخفي التنبيه الوحيد المهمّ بينها.
        results = diagnosis.results if diagnosis else []
        passed = sum(1 for r in results if r.ok)
        self.summary_label = QLabel(
            f"<span style='color:{theme.SUCCESS}'>✓</span> "
            f"فحصنا جهازك: {passed} من {len(results)} جاهزة."
            if results else "")
        self.summary_label.setToolTip(
            "\n".join(f"{'✓' if r.ok else '⚠'} {r.name}: {r.detail}" for r in results))
        layout.addWidget(self.summary_label)
        self.check_labels: List[QLabel] = []
        for result in results:
            if result.ok:
                continue
            label = QLabel(f"<span style='color:{theme.WARNING}'>⚠</span> "
                           f"{result.name} — {result.detail}")
            label.setWordWrap(True)
            label.setToolTip(result.fix or result.detail)
            self.check_labels.append(label)
            layout.addWidget(label)
        self.next_button = QPushButton("التالي")
        self.next_button.setDefault(True)
        self.next_button.clicked.connect(
            lambda: self.stack.setCurrentIndex(self.PAGE_MODEL))
        self._buttons(layout, self.next_button)
        return page

    def _model_page(self) -> QWidget:
        page, layout = self._page("نموذج التفريغ")
        note = QLabel("التفريغ يعمل على جهازك، ويحتاج نموذجًا يُنزَّل مرّة "
                      "واحدة من HuggingFace. اتصالات أخرى (ترخيص وتحديث "
                      "ومعالجة سحابية اختيارية) مذكورة في سياسة الخصوصية.")
        note.setWordWrap(True)
        layout.addWidget(note)

        self.option_group = QButtonGroup(self)
        self.option_buttons: dict[str, QRadioButton] = {}
        options = model_options()
        for option in options:
            installed = self.manager.is_available(option.name)
            radio = QRadioButton(option.headline + ("  — ✓ مثبّت" if installed else ""))
            radio.setChecked(option.name == DEFAULT_MODEL)
            radio.setStyleSheet("font-weight: 600;")
            if len(options) == 1:      # خيارٌ واحد: دائرة اختيار بلا بديل تُربك
                radio.setStyleSheet(
                    "QRadioButton { font-weight: 600; }"
                    " QRadioButton::indicator { width: 0px; height: 0px; }")
            detail = QLabel(option.detail)
            detail.setWordWrap(True)
            detail.setStyleSheet(f"color: {theme.MUTED}; margin-right: 24px;")
            self.option_group.addButton(radio)
            self.option_buttons[option.name] = radio
            layout.addWidget(radio)
            layout.addWidget(detail)

        try:
            free = f"المساحة الحرّة: {self.manager.free_space_gb():.1f} جيجابايت."
        except OSError:
            free = ""
        self.free_label = QLabel(free)
        self.free_label.setStyleSheet(f"color: {theme.MUTED};")
        layout.addWidget(self.free_label)

        self.later_button = QPushButton("لاحقًا")
        self.later_button.setToolTip("يسألك البرنامج عند أول معالجة.")
        self.later_button.clicked.connect(self.reject)
        self.download_button = QPushButton("تنزيل الآن")
        self.download_button.setDefault(True)
        self.download_button.clicked.connect(self._start_download)
        self._buttons(layout, self.later_button, self.download_button)
        return page

    def _download_page(self) -> QWidget:
        page, layout = self._page("تنزيل النموذج")
        self.panel = ModelDownloadPanel(self.manager, page)
        self.panel.done.connect(self._on_download_done)
        layout.addWidget(self.panel)
        self.retry_button = QPushButton("إعادة المحاولة")
        self.retry_button.clicked.connect(self._start_download)
        self.skip_button = QPushButton("لاحقًا")
        self.skip_button.clicked.connect(self.reject)
        for button in (self.retry_button, self.skip_button):
            button.setVisible(False)
        self._buttons(layout, self.skip_button, self.retry_button)
        return page

    def _ready_page(self) -> QWidget:
        page, layout = self._page("كل شيء جاهز")
        text = QLabel("اختر تسجيلًا واضغط «ابدأ المعالجة». التفريغ يعمل "
                      "على جهازك.")
        text.setWordWrap(True)
        layout.addWidget(text)
        self.finish_button = QPushButton("ابدأ")
        self.finish_button.setDefault(True)
        self.finish_button.clicked.connect(self.accept)
        self._buttons(layout, self.finish_button)
        return page

    # ---- السلوك ---------------------------------------------------------
    def selected_model(self) -> str:
        for name, radio in self.option_buttons.items():
            if radio.isChecked():
                return name
        return DEFAULT_MODEL

    def _start_download(self) -> None:
        name = self.selected_model()
        self.chosen_model = name
        if self.manager.is_available(name):
            self.stack.setCurrentIndex(self.PAGE_READY)
            return
        self.retry_button.setVisible(False)
        self.skip_button.setVisible(False)
        self.stack.setCurrentIndex(self.PAGE_DOWNLOAD)
        self.panel.start(name)

    def _on_download_done(self, ok: bool, _message: str) -> None:
        if ok:
            self.stack.setCurrentIndex(self.PAGE_READY)
            return
        self.retry_button.setVisible(True)
        self.skip_button.setVisible(True)

    def reject(self) -> None:          # إغلاق النافذة أثناء التنزيل يوقفه
        self.panel.cancel()
        super().reject()


def run_first_run(config, config_path, manager: Optional[ModelManager] = None,
                  diagnosis: Optional[Diagnosis] = None,
                  parent: Optional[QWidget] = None) -> None:
    """يعرض المعالج إن لزم، ويحفظ اختياره. لا يرمي: الإقلاع أهمّ منه."""
    manager = manager or ModelManager()
    if not needs_first_run(config, manager):
        if not config.application.first_run_done:
            config.application.first_run_done = True
            _save(config, config_path)
        return
    wizard = FirstRunWizard(manager, diagnosis, parent)
    accepted = wizard.exec() == QDialog.DialogCode.Accepted
    if accepted and wizard.chosen_model:
        config.whisper.model_size = wizard.chosen_model
    # «لاحقًا» قرارٌ أيضًا: لا نعيد المعالج كل إقلاع، والمعالجة تسأل.
    config.application.first_run_done = True
    _save(config, config_path)


def _save(config, config_path) -> None:
    try:
        config.save(config_path)
    except Exception:                  # noqa: BLE001 — يُعاد المعالج مرّة، لا أكثر
        pass
