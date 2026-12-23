"""تنزيل نموذج التفريغ بتقدّم حقيقي وإلغاء يوقفه فعلًا.

التنزيل عملية منفصلة (``app.py --download-model``): الإلغاء إنهاؤها،
وما نزل يبقى على القرص فيستأنف منه التنزيل التالي. لوحةٌ واحدة يستعملها
معالج أول تشغيل وشريط الترقية بعد أول مستند.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional

from PyQt6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from audio.model_manager import ModelManager
from utils import gpu_runtime
from utils.bundle import is_frozen

APP_SCRIPT = Path(__file__).resolve().parents[1] / "app.py"


def app_command(*args: str) -> List[str]:
    """البرنامج نفسه بوضعٍ آخر: الحزمة المجمّدة أو ``app.py`` من المصدر."""
    if is_frozen():
        return [sys.executable, *args]
    return [sys.executable, str(APP_SCRIPT), *args]


def download_command(name: str) -> List[str]:
    return app_command("--download-model", name)


def progress_percent(have: int, expected_gb: float) -> int:
    """نسبة ما نزل. الحجم المتوقَّع تقريبي، فلا 100٪ قبل أن ينتهي التنزيل."""
    expected = max(1, int(expected_gb * (1024 ** 3)))
    return max(0, min(99, int(have * 100 / expected)))


class ModelDownloadPanel(QWidget):
    """شريط تقدّم + حالة + زرّ إلغاء. يُطلق ``done(ok, message)`` مرّة واحدة."""

    done = pyqtSignal(bool, str)

    SUBJECT = "نموذج التفريغ"
    FIRST_STATUS = ("يبدأ التنزيل… هذه المرّة الوحيدة التي يتصل فيها "
                    "البرنامج بالإنترنت.")
    DONE_MESSAGE = "اكتمل التنزيل. التفريغ يعمل الآن على جهازك."

    # ما يختلف بين تنزيل النموذج وتنزيل غيره
    def _command(self, name: str) -> List[str]:
        return download_command(name)

    def _expected_gb(self, name: str) -> float:
        return self.manager.spec(name).approx_size_gb

    def _have_bytes(self, name: str) -> int:
        return self.manager.model_bytes(name)

    def _is_complete(self, name: str) -> bool:
        return self.manager.is_available(name)

    def __init__(self, manager: ModelManager, parent: Optional[QWidget] = None,
                 poll_ms: int = 1000) -> None:
        super().__init__(parent)
        self.manager = manager
        self.model_name = ""
        self._process: Optional[QProcess] = None
        self._cancelled = False
        self._output = ""

        self.title = QLabel("")
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-weight: 600;")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.cancel_button = QPushButton("إلغاء التنزيل")
        self.cancel_button.clicked.connect(self.cancel)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.title)
        layout.addWidget(self.bar)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)

        self._timer = QTimer(self)
        self._timer.setInterval(poll_ms)
        self._timer.timeout.connect(self._poll)

    # ------------------------------------------------------------------
    def start(self, name: str) -> None:
        self.model_name = name
        self._cancelled = False
        self._output = ""
        # عنوانٌ عربيّ خالص: اسم النموذج اللاتيني وسط الجملة يقلب ترتيبها.
        self.title.setText(
            f"تنزيل {self.SUBJECT} — نحو {self._expected_gb(name):.1f} جيجابايت")
        self.status.setText(self.FIRST_STATUS)
        self.cancel_button.setEnabled(True)
        self._poll()

        command = self._command(name)
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        # رسالة الفشل تُعرض للمعلّم: بلا هذا تخرج على ويندوز بترميز النظام
        # فتصل حروفًا مكسورة.
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("PYTHONUTF8", "1")
        process.setProcessEnvironment(env)
        process.readyReadStandardOutput.connect(self._read_output)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        self._process = process
        process.start(command[0], command[1:])
        self._timer.start()

    def is_running(self) -> bool:
        return (self._process is not None
                and self._process.state() != QProcess.ProcessState.NotRunning)

    def cancel(self) -> None:
        if not self.is_running():
            return
        self._cancelled = True
        self.status.setText("يُوقَف التنزيل…")
        assert self._process is not None
        self._process.kill()

    # ------------------------------------------------------------------
    def _poll(self) -> None:
        if not self.model_name:
            return
        have = self._have_bytes(self.model_name)
        expected = self._expected_gb(self.model_name)
        self.bar.setValue(progress_percent(have, expected))
        if self.is_running():
            self.status.setText(
                f"نزل {have / (1024 ** 3):.2f} من نحو {expected:.1f} "
                "جيجابايت. يمكنك الإلغاء والإكمال لاحقًا من حيث توقّف.")

    def _read_output(self) -> None:
        if self._process is not None:
            data = bytes(self._process.readAllStandardOutput().data())
            self._output += data.decode("utf-8", errors="replace")

    def _on_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._finish(False, "تعذّر تشغيل التنزيل.")

    def _on_finished(self, code: int, _status) -> None:
        self._read_output()
        if self._cancelled:
            self._finish(False, "أُلغي التنزيل. ما نزل محفوظ، ويُستأنف منه "
                                "في المرّة القادمة.")
        elif code == 0 and self._is_complete(self.model_name):
            self.bar.setValue(100)
            self._finish(True, self.DONE_MESSAGE)
        else:
            detail = self._output.strip().splitlines()[-1:] or ["سبب غير معروف"]
            self._finish(False, f"لم يكتمل التنزيل: {detail[0]}\n"
                                "تحقّق من الاتصال وأعد المحاولة؛ يُستأنف من حيث توقّف.")

    def _finish(self, ok: bool, message: str) -> None:
        self._timer.stop()
        if self._process is None:
            return
        self._process = None
        self.cancel_button.setEnabled(False)
        self.status.setText(message)
        self.done.emit(ok, message)


class GpuDownloadPanel(ModelDownloadPanel):
    """اللوحة نفسها لمكتبات NVIDIA (``utils/gpu_runtime``)."""

    SUBJECT = "مكتبات كرت الشاشة من NVIDIA"
    FIRST_STATUS = "يبدأ التنزيل من PyPI…"
    DONE_MESSAGE = "اكتمل التنزيل."

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(ModelManager(), parent)

    def _command(self, name: str) -> List[str]:
        return app_command("--download-gpu")

    def _expected_gb(self, name: str) -> float:
        return gpu_runtime.download_bytes() / gpu_runtime.GIB

    def _have_bytes(self, name: str) -> int:
        return gpu_runtime.downloaded_bytes()

    def _is_complete(self, name: str) -> bool:
        return gpu_runtime.is_installed()


class ModelDownloadDialog(QDialog):
    """نافذة تنزيل مستقلّة — لشريط الترقية. تُغلق بنجاح عند اكتماله."""

    TITLE = "تنزيل النموذج"

    def _make_panel(self, manager: ModelManager) -> ModelDownloadPanel:
        return ModelDownloadPanel(manager, self)

    def __init__(self, manager: ModelManager, name: str,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.TITLE)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumWidth(460)
        self.succeeded = False
        self.panel = self._make_panel(manager)
        self.panel.done.connect(self._on_done)
        self.close_button = QPushButton("إغلاق")
        self.close_button.clicked.connect(self.reject)
        self.close_button.setVisible(False)

        layout = QVBoxLayout(self)
        layout.addWidget(self.panel)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.close_button)
        layout.addLayout(row)
        self.panel.start(name)

    def _on_done(self, ok: bool, _message: str) -> None:
        self.succeeded = ok
        if ok:
            self.accept()
        else:
            self.close_button.setVisible(True)

    def reject(self) -> None:          # الإغلاق أثناء التنزيل يوقفه لا يتركه يتيمًا
        self.panel.cancel()
        super().reject()


class GpuDownloadDialog(ModelDownloadDialog):
    TITLE = "تسريع كرت الشاشة"

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(ModelManager(), "gpu", parent)

    def _make_panel(self, manager: ModelManager) -> ModelDownloadPanel:
        return GpuDownloadPanel(self)
