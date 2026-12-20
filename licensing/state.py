"""حالة الترخيص على الجهاز — في ثلاثة مواضع مستقلة.

السبب: حذف ملفٍّ واحد أو تعديله يجب ألّا يعيد المدّة. تُقرأ المواضع
الثلاثة ويُؤخذ **الأحدث** منها، وتُكتب كلها معًا. فمن يمسح مجلد
الإعدادات يجد التاريخ في السجلّ، ومن ينظّف السجلّ يجده في المجلد الثالث.

وكل نسخة موقَّعة بـ HMAC بمفتاح مشتقّ من **بصمة الجهاز**: تحريرها بيد
يُفسد التوقيع، ونسخها إلى جهاز آخر لا تصلح فيه.

وما يُخزَّن ليس تاريخًا واحدًا بل: آخر وقتٍ رآه البرنامج (لكشف إرجاع
الساعة)، و**أيام الاستخدام الفعلية** (لأن المدّة تُستهلك بالأيام
المستعملة لا بفارق تاريخين يمكن العبث بطرفيه).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
from pathlib import Path
from typing import Iterable, Optional

#: مِلحٌ ثابت في الشيفرة. ليس سرًّا يحمي من مهاجم يملك الملف — يمنع
#: التحرير العابر بمحرّر نصوص، لا أكثر، وهذا كل ما يُدّعى له.
_SALT = b"VideoToArabicWord/license-state/v1"

_REGISTRY_PATH = r"Software\VideoToArabicWord"
_REGISTRY_VALUE = "State"


def _key(device: str) -> bytes:
    return hashlib.sha256(_SALT + device.encode("utf-8")).digest()


def _seal(data: dict, device: str) -> str:
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    tag = hmac.new(_key(device), raw, hashlib.sha256).hexdigest()[:32]
    return json.dumps({"d": data, "t": tag}, ensure_ascii=False)


def _open(text: str, device: str) -> Optional[dict]:
    try:
        envelope = json.loads(text)
        data, tag = envelope["d"], envelope["t"]
        raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except Exception:                                  # noqa: BLE001
        return None
    good = hmac.new(_key(device), raw, hashlib.sha256).hexdigest()[:32]
    return data if hmac.compare_digest(tag, good) else None


def config_state_path() -> Path:
    base = os.environ.get("APPDATA")
    if base:
        root = Path(base)
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path.home() / ".config"
    return root / "VideoToArabicWord" / "state.json"


def shadow_state_path() -> Path:
    """موضعٌ ثانٍ خارج مجلد الإعدادات — يبقى بعد «حذف كل شيء»."""
    base = (os.environ.get("PROGRAMDATA") or os.environ.get("LOCALAPPDATA"))
    if base:
        root = Path(base)
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path.home() / ".local" / "share"
    return root / "VideoToArabicWord" / ".runtime"


class StateStore:
    """قراءة/كتابة الحالة في كل المواضع المتاحة."""

    def __init__(self, device: str,
                 paths: Optional[Iterable[Path]] = None,
                 use_registry: Optional[bool] = None,
                 legacy_devices: Iterable[str] = ()) -> None:
        self.device = device
        #: 1.22.7 — بصمات سابقة لهذا الجهاز: تُقرأ بها حالةٌ خُتمت قبل تغيّر
        #: البصمة، ثم يعيد ``write`` ختمها بالحالية. الكتابة بالحالية وحدها.
        self.legacy_devices = [d for d in legacy_devices if d and d != device]
        self.paths = list(paths) if paths is not None else [
            config_state_path(), shadow_state_path()]
        self.use_registry = (sys.platform.startswith("win")
                             if use_registry is None else use_registry)

    # ------------------------------------------------------------------
    def _read_registry(self) -> Optional[dict]:
        if not self.use_registry:
            return None
        try:
            # خارج ويندوز كان ``import winreg`` يسقط إلى ``except`` نفسه؛ الشرط
            # يقول ذلك صراحةً فلا يفحص mypy ‏(بمنصّة linux) استدعاءات winreg.
            if sys.platform == "win32":
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REGISTRY_PATH) as key:
                    return self._open_any(str(winreg.QueryValueEx(key, _REGISTRY_VALUE)[0]))
        except Exception:                              # noqa: BLE001
            pass
        return None

    def _open_any(self, text: str) -> Optional[dict]:
        for device in (self.device, *self.legacy_devices):
            data = _open(text, device)
            if data is not None:
                return data
        return None

    def _write_registry(self, sealed: str) -> None:
        if not self.use_registry:
            return
        try:
            if sys.platform == "win32":                # انظر ``_read_registry``
                import winreg

                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _REGISTRY_PATH) as key:
                    winreg.SetValueEx(key, _REGISTRY_VALUE, 0, winreg.REG_SZ, sealed)
        except Exception:                              # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    def _states(self) -> list[dict]:
        found = [self._read_registry()]
        for path in self.paths:
            try:
                found.append(self._open_any(path.read_text(encoding="utf-8")))
            except Exception:                          # noqa: BLE001
                found.append(None)
        return [s for s in found if isinstance(s, dict)]

    @staticmethod
    def _order(state: dict) -> tuple[int, int]:
        return (int(state.get("seq") or 0), int(state.get("saved_at") or 0))

    def read(self) -> dict:
        """يدمج ما وجد: الأحدث برقم تسلسلي رتيب، وأيام عقدِه وحده."""
        states = self._states()
        if not states:
            return {}
        newest = max(states, key=self._order)
        days: set[str] = set()
        for state in states:
            if state.get("lease") == newest.get("lease"):
                days.update(state.get("days") or [])
        merged = dict(newest)
        merged["last_seen"] = max(int(s.get("last_seen") or 0) for s in states)
        merged["days"] = sorted(days)
        merged["screen_guide_trial_used"] = max(
            int(s.get("screen_guide_trial_used") or 0) for s in states)
        return merged

    def write(self, state: dict) -> None:
        state = dict(state)
        existing = [int(s.get("seq") or 0) for s in self._states()]
        state["seq"] = max([int(state.get("seq") or 0), *existing]) + 1
        sealed = _seal(state, self.device)
        for path in self.paths:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(sealed, encoding="utf-8")
            except Exception:                          # noqa: BLE001
                continue
        self._write_registry(sealed)
