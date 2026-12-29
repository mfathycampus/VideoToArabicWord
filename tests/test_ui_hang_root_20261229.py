"""جذر تهنيج جهاز معين 2026-12-29: stack حي في ui-hang.log.

المثبّت يُشغَّل بـsubprocess.Popen على خيط الواجهة فيحجب حلقة
الأحداث >10 ثوانٍ (فحص مضاد فيروسات لمثبّت 254MB)، والدفعة
الليلية المحجوبة تُعاد كل 30 ثانية بلا backoff (191 تشغيلًا في
heartbeat.jsonl على جهاز معين).
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_launch_installer_async_does_not_block_ui_thread(monkeypatch):
    from utils import updater

    started = threading.Event()
    release = threading.Event()

    def slow_popen(*args, **kwargs):
        started.set()
        release.wait(5)
        return object()

    monkeypatch.setattr(updater.subprocess, "Popen", slow_popen)
    monkeypatch.setattr(updater.sys, "platform", "win32")
    t0 = time.monotonic()
    thread = updater.launch_installer_async(Path("setup.exe"))
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0, f"حجب خيط الواجهة {elapsed:.1f}s"
    assert started.wait(2)
    release.set()
    thread.join(2)
    assert not thread.is_alive()


def test_main_window_launches_installer_off_ui_thread():
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "launch_installer_async" in src
    assert "launch_installer(installer)" not in src


def test_blocked_night_batch_backs_off_instead_of_30s_loop():
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    completed = src.split("def _on_night_completed", 1)[1].split(
        "def _on_night_failed", 1)[0]
    assert "_night_blocked_at" in completed, (
        "دفعة محجوبة بلا backoff = إعادة كل 30 ثانية للأبد")
