"""مراقب نبض خيط الواجهة وتسجيل stack عند التهنيجة.

تهنيجات متكررة موثقة (W44 بعد حوار الاكتمال، جهاز معين 05:18 و09:41
و14:07) بلا أي stack مسجل، فكل مرة إعادة تشغيل وتخمين. هذا المراقب
يقيس نبض حلقة أحداث Qt من خيط خلفي، وعند تجاوز الحد يكتب stack كل
الخيوط مرة واحدة لكل تعليق في ملف سجل، فيُعرف السطر العالق بدليل.
"""
from __future__ import annotations

import faulthandler
import threading
import time
from pathlib import Path
from typing import Callable, Optional


class UiHangWatchdog:
    """يكشف توقف نبض الواجهة فوق حد معلوم، مرة واحدة لكل تعليق."""

    def __init__(self, stall_seconds: float = 10.0,
                 dump: Optional[Callable[[str], None]] = None) -> None:
        self.stall_seconds = float(stall_seconds)
        self._dump = dump or self._default_dump
        self._last_beat: Optional[float] = None
        self._reported_for: Optional[float] = None
        self._lock = threading.Lock()

    def beat(self, now: Optional[float] = None) -> None:
        with self._lock:
            self._last_beat = time.monotonic() if now is None else float(now)

    def check(self, now: Optional[float] = None) -> bool:
        current = time.monotonic() if now is None else float(now)
        with self._lock:
            if self._last_beat is None:
                return False
            stall = current - self._last_beat
            if stall <= self.stall_seconds:
                return False
            if self._reported_for == self._last_beat:
                return False
            self._reported_for = self._last_beat
        try:
            from utils.heartbeat import recorder
            recorder().ui_hang(stall)
        except Exception:  # noqa: BLE001
            pass
        self._dump(
            f"UI hang: no heartbeat for {stall:.1f}s "
            f"(limit {self.stall_seconds:.1f}s)")
        return True

    @staticmethod
    def _default_dump(reason: str) -> None:
        try:
            log_dir = Path.home() / ".maeen" / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            with (log_dir / "ui-hang.log").open(
                    "a", encoding="utf-8") as handle:
                handle.write(f"\n=== {reason} ===\n")
                faulthandler.dump_traceback(file=handle, all_threads=True)
        except Exception:  # noqa: BLE001 — التشخيص لا يعطل البرنامج
            pass


def install_ui_watchdog(app, stall_seconds: float = 10.0) -> UiHangWatchdog:
    """يربط نبض QTimer على خيط الواجهة بفحص خلفي كل ثانية."""
    from PyQt6.QtCore import QTimer

    watchdog = UiHangWatchdog(stall_seconds=stall_seconds)
    watchdog.beat()
    timer = QTimer(app)
    timer.setInterval(1000)
    timer.timeout.connect(watchdog.beat)
    timer.start()

    def _loop() -> None:
        while True:
            time.sleep(1.0)
            watchdog.check()

    thread = threading.Thread(
        target=_loop, daemon=True, name="ui-hang-watchdog")
    thread.start()
    app._ui_hang_watchdog = watchdog
    app._ui_hang_timer = timer
    return watchdog
