"""D-289: زر «افتح البطاقات في Anki» — موافقة صريحة ثم تجهيز تلقائي."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import QMessageBox

from core.anki_setup import AnkiSetupError, ensure_anki_and_open, find_anki
from ui.dialogs import arabic_warning


class _AnkiWorker(QThread):
    done = pyqtSignal(str)
    failed = pyqtSignal(str)
    stage = pyqtSignal(str)

    def __init__(self, cards_csv: Path, cache_dir: Path, parent=None):
        super().__init__(parent)
        self._cards = cards_csv
        self._cache = cache_dir

    def run(self):
        def progress(kind, _release):
            self.stage.emit(
                "جارٍ تنزيل Anki من مصدره الرسمي…"
                if kind == "download" else "جارٍ تثبيت Anki…")
        try:
            ensure_anki_and_open(self._cards, self._cache, progress=progress)
        except AnkiSetupError as exc:
            self.failed.emit(str(exc))
        except Exception:
            self.failed.emit(
                "حدث خطأ غير متوقع أثناء تجهيز Anki. بطاقاتك محفوظة، "
                "وحاول مرة أخرى.")
        else:
            self.done.emit("فُتحت بطاقاتك في Anki — بالتوفيق في المذاكرة.")


def offer_anki(parent, cards_csv: Path, cache_dir: Path, status) -> None:
    """يفتح البطاقات في Anki؛ إن غاب يعرض التثبيت بضغطة واحدة وموافقة."""
    if find_anki() is not None:
        _start(parent, cards_csv, cache_dir, status)
        return
    box = QMessageBox(parent)
    box.setWindowTitle("تجهيز Anki")
    box.setText("برنامج Anki غير مثبّت على جهازك.")
    box.setInformativeText(
        "نقدر نجهّزه لك الآن: ننزّله من مصدره الرسمي، نتحقق من "
        "بصمته، نثبّته، ثم نفتح بطاقاتك فيه — كل ده بضغطة واحدة. "
        "قد يطلب ويندوز تأكيد صلاحيات أثناء التثبيت. "
        "إن رفضت، بطاقاتك محفوظة كما هي ولا يتأثر شيء.")
    install = box.addButton("ثبّت Anki وافتح البطاقات",
                            QMessageBox.ButtonRole.AcceptRole)
    box.addButton("ليس الآن", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(install)
    box.exec()
    if box.clickedButton() is install:
        _start(parent, cards_csv, cache_dir, status)


def _start(parent, cards_csv, cache_dir, status):
    worker = _AnkiWorker(cards_csv, cache_dir, parent)
    parent._anki_worker = worker  # مرجع قوي حتى الانتهاء
    worker.stage.connect(status)
    worker.done.connect(status)
    worker.failed.connect(
        lambda msg: arabic_warning(parent, "تجهيز Anki", msg))
    worker.start()
