"""نبض تشخيصي محلي وتقرير أعطال بموافقة صريحة.

التصميم مقصودًا ضيق: خطوات من قائمة مغلقة وحقول تقنية فقط. لا نص
حر، لا أسماء/مسارات ملفات، لا محتوى عميل، لا stack في التقرير المرسل.
السجل المحلي يعمل دائمًا لمساعدة الدعم على الجهاز؛ الإرسال لا يحدث
إلا بموافقة صريحة وبمرسل/نقطة استقبال مضبوطة، ويمكن إيقافه دائمًا
من الإعدادات. فشل النبض لا يعطل التطبيق أبدًا.
"""
from __future__ import annotations

import json
import os
import platform
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

ALLOWED_STEPS = frozenset({
    "startup", "ui", "validation", "metadata", "audio_extraction",
    "transcription", "speakers", "scene_detection", "keyframes",
    "matching", "document", "export", "license", "update",
    "recording", "batch", "merge", "rebuild", "ocr", "masking",
    "translation",
})
MAX_ROWS = 500


def diagnostics_enabled(config) -> bool:
    if os.environ.get("VTAD_DISABLE_DIAGNOSTICS"):
        return False
    app = getattr(config, "application", None)
    return bool(getattr(app, "share_diagnostics", False)
                and getattr(app, "diagnostics_asked", False))


def default_heartbeat_dir() -> Path:
    return Path.home() / ".maeen" / "logs"


def _duration_bucket(seconds: float) -> str:
    if seconds < 10:
        return "<10s"
    if seconds < 60:
        return "10-60s"
    if seconds < 600:
        return "1-10m"
    return ">10m"


class HeartbeatRecorder:
    def __init__(self, directory: Path | None = None,
                 app_version: str = "") -> None:
        self.directory = Path(directory) if directory else default_heartbeat_dir()
        self.app_version = str(app_version)[:32]
        self._lock = threading.Lock()
        self._last_step = ""
        self._last_event = ""
        self._active: dict[int, list[tuple[str, float, str]]] = {}

    @property
    def path(self) -> Path:
        return self.directory / "heartbeat.jsonl"

    def _append(self, row: dict) -> bool:
        if row.get("step") in ALLOWED_STEPS and \
                row.get("event") in ("step_started", "step_completed",
                                     "step_failed", "step_cancelled"):
            self._last_step = row["step"]
            self._last_event = row["event"]
            tid = threading.get_ident()
            stack = self._active.setdefault(tid, [])
            if row["event"] == "step_started":
                stack.append((row["step"], time.monotonic(),
                              threading.current_thread().name))
            else:
                for i in range(len(stack) - 1, -1, -1):
                    if stack[i][0] == row["step"]:
                        del stack[i]
                        break
        if os.environ.get("VTAD_DISABLE_DIAGNOSTICS"):
            return False
        try:
            with self._lock:
                self.directory.mkdir(parents=True, exist_ok=True)
                rows = []
                if self.path.exists():
                    rows = self.path.read_text(encoding="utf-8").splitlines()
                rows.append(json.dumps(row, ensure_ascii=False, sort_keys=True))
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text("\n".join(rows[-MAX_ROWS:]) + "\n",
                               encoding="utf-8")
                tmp.replace(self.path)
            return True
        except Exception:  # noqa: BLE001 — التشخيص لا يعطل البرنامج
            return False

    def _row(self, event: str, step: str) -> dict:
        return {
            "schema": 1,
            "event": event,
            "step": step,
            "app_version": self.app_version,
            "platform": platform.system().lower()[:32],
            "python": platform.python_version(),
            "at": datetime.now(timezone.utc).isoformat(),
        }

    def step_started(self, step: str) -> bool:
        if step not in ALLOWED_STEPS:
            return False
        return self._append(self._row("step_started", step))

    def step_completed(self, step: str, duration_seconds: float = 0.0) -> bool:
        if step not in ALLOWED_STEPS:
            return False
        row = self._row("step_completed", step)
        row["duration_bucket"] = _duration_bucket(max(0.0, duration_seconds))
        return self._append(row)

    def step_failed(self, step: str, exc: BaseException,
                    duration_seconds: float = 0.0) -> bool:
        if step not in ALLOWED_STEPS:
            return False
        row = self._row("step_failed", step)
        # نوع الاستثناء ورمزه المصنف فقط؛ رسالته قد تحمل اسم ملف/عميل.
        row["error_type"] = type(exc).__name__[:64]
        code = getattr(exc, "error_code", "")
        if isinstance(code, str) and code.isalnum() and len(code) <= 16:
            row["error_code"] = code
        row["duration_bucket"] = _duration_bucket(max(0.0, duration_seconds))
        return self._append(row)

    def action(self, step: str):
        """نبض بداية/نهاية/فشل إجراء أساسي واحد بقائمة مغلقة."""
        if step not in ALLOWED_STEPS:
            raise ValueError(f"unknown heartbeat step: {step!r}")
        recorder = self

        class _Action:
            def __enter__(self):
                self.started = time.monotonic()
                recorder.step_started(step)
                return self

            def __exit__(self, exc_type, exc, tb):
                duration = time.monotonic() - self.started
                if exc is None:
                    recorder.step_completed(step, duration)
                elif "cancel" in type(exc).__name__.lower():
                    recorder._append({**recorder._row("step_cancelled", step),
                                      "duration_bucket": _duration_bucket(duration)})
                else:
                    recorder.step_failed(step, exc, duration)
                return False

        return _Action()

    def ui_hang(self, stall_seconds: float) -> bool:
        row = self._row("ui_hang", "ui")
        row["duration_bucket"] = _duration_bucket(max(0.0, stall_seconds))
        active = [entry for stack in self._active.values()
                  for entry in stack]
        if active:
            main = [e for e in active if e[2] == "MainThread"]
            chosen = main[-1] if main else min(active, key=lambda e: e[1])
            row["last_step"] = chosen[0]
            row["last_event"] = "step_started"
        elif self._last_step in ALLOWED_STEPS:
            row["last_step"] = self._last_step
            row["last_event"] = self._last_event
        return self._append(row)

    @staticmethod
    def _sanitize(row: dict) -> dict | None:
        if row.get("event") not in ("step_failed", "ui_hang"):
            return None
        if row.get("step") not in ALLOWED_STEPS:
            return None
        clean = {"event": row["event"], "step": row["step"]}
        if row.get("schema") == 1:
            clean["schema"] = 1
        patterns = {
            "app_version": r"[0-9][0-9A-Za-z.\-+]{0,31}",
            "platform": r"windows|linux|darwin",
            "python": r"[0-9]+\.[0-9]+\.[0-9]+",
            "at": r"[0-9T:.,+\-]{10,40}",
            "duration_bucket": r"<10s|10-60s|1-10m|>10m",
        }
        for key, pattern in patterns.items():
            value = row.get(key)
            if isinstance(value, str) and re.fullmatch(pattern, value):
                clean[key] = value
        if isinstance(row.get("error_type"), str) and \
                row["error_type"].isidentifier():
            clean["error_type"] = row["error_type"][:64]
        code = row.get("error_code")
        if isinstance(code, str) and code[:1] == "E" and code[1:].isdigit():
            clean["error_code"] = code[:16]
        if row.get("last_step") in ALLOWED_STEPS:
            clean["last_step"] = row["last_step"]
        if row.get("last_event") in ("step_started", "step_completed",
                                     "step_failed", "step_cancelled"):
            clean["last_event"] = row["last_event"]
        return clean

    def _read_rows(self) -> list[dict]:
        rows: list[dict] = []
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except Exception:  # noqa: BLE001
            return rows
        for line in lines:
            try:
                row = json.loads(line)
            except Exception:  # noqa: BLE001 — سطر تالف لا يشل الباقي
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    def pending_failures(self) -> list[dict]:
        return [c for r in self._read_rows()
                if not r.get("reported") and (c := self._sanitize(r))]

    def flush(self, *, consent: bool,
              sender: Optional[Callable[[dict], None]]) -> int:
        """يرسل الأعطال المعلقة فقط بموافقة ومرسل؛ صفر إرسال افتراضيًا."""
        if not consent or sender is None or \
                os.environ.get("VTAD_DISABLE_DIAGNOSTICS"):
            return 0
        sent = 0
        try:
            with self._lock:
                if not self.path.exists():
                    return 0
                rows = self._read_rows()
                pending = [(row, clean) for row in rows
                           if not row.get("reported")
                           and (clean := self._sanitize(row))]
            for row, clean in pending:
                sender(clean)
                row["reported"] = True
                row["reported_at"] = datetime.now(timezone.utc).isoformat()
                sent += 1
            if sent:
                with self._lock:
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text(
                        "\n".join(json.dumps(r, ensure_ascii=False,
                                             sort_keys=True)
                                  for r in rows[-MAX_ROWS:]) + "\n",
                        encoding="utf-8")
                    tmp.replace(self.path)
        except Exception:  # noqa: BLE001 — فشل تقرير لا يعطل التطبيق
            return sent
        return sent


_recorder: HeartbeatRecorder | None = None


def recorder(app_version: str = "") -> HeartbeatRecorder:
    global _recorder
    if _recorder is None:
        _recorder = HeartbeatRecorder(app_version=app_version)
    return _recorder


def heartbeat_action(step: str):
    """يلف إجراءً أساسيًا بنبض بداية/نهاية/فشل بلا محتوى عميل."""
    if step not in ALLOWED_STEPS:
        raise ValueError(f"unknown heartbeat step: {step!r}")

    def decorate(fn):
        from functools import wraps

        @wraps(fn)
        def wrapped(*args, **kwargs):
            try:
                action = recorder().action(step)
            except Exception:  # noqa: BLE001 — النبض لا يعطل الإجراء
                return fn(*args, **kwargs)
            with action:
                return fn(*args, **kwargs)

        return wrapped

    return decorate
