"""حارس نسخة واحدة (Q22/T-45).

فتح «معين» ثانية أثناء الأولى كان يفتح نسخة كاملة مستقلة بلا منع
ولا تحذير: نسختان بنفس الترخيص والدقائق، ومعالجة متوازية قد
تتعارض ملفاتها وخصمها. الحارس مقبس محلي باسم ثابت لكل مستخدم:
النسخة الثانية ترسل «show» للأولى وتخرج، والأولى ترفع نافذتها.
لا شبكة ولا منفذ: ``QLocalServer`` على ويندوز أنبوب مسمّى محلي.
"""
from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket


def _default_name() -> str:
    """اسم لكل مستخدم: نسخة مستخدم ويندوز آخر لا تمنع هذا المستخدم."""
    import getpass
    import hashlib

    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = ""
    digest = hashlib.sha1(user.encode("utf-8")).hexdigest()[:8]
    return f"maeen-single-instance-v1-{digest}"


SERVER_NAME = _default_name()


class SingleInstanceGuard(QObject):
    """يمسك المقبس المحلي طوال عمر العملية؛ إشارة عند محاولة ثانية."""

    second_instance = pyqtSignal()

    def __init__(self, name: str = SERVER_NAME, parent=None) -> None:
        super().__init__(parent)
        self._name = name
        self._server: QLocalServer | None = None

    def acquire(self) -> bool:
        """True إن كنا النسخة الأولى؛ False إن وُجدت أولى وأُعلمت."""
        probe = QLocalSocket()
        probe.connectToServer(self._name)
        if probe.waitForConnected(300):
            probe.write(b"show")
            probe.flush()
            probe.waitForBytesWritten(300)
            probe.disconnectFromServer()
            return False
        # مقبس يتيم من عملية ماتت فجأة يمنع الاستماع للأبد إن لم يُزل.
        QLocalServer.removeServer(self._name)
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_connection)
        return bool(self._server.listen(self._name))

    def _on_connection(self) -> None:
        socket = self._server.nextPendingConnection() if self._server else None
        if socket is not None:
            socket.disconnectFromServer()
        self.second_instance.emit()
