"""«سجّلني»: ما فعله الشخص على شاشته، خطوةً مرقّمة بعد خطوة.

منقولٌ من خاصية *Follow me — My whole screen* في WebDoc، بالمدخلات والمخرجات
نفسها: كل نقرة في أي برنامج تصير خطوة مرقّمة لها صورتها، والزرّ يُسمّى باسمه
في البرنامج نفسه («حفظ باسم»، «اسم الملف»).

هنا العقود وحدها — لا شيء يعرف ويندوز:

* ``ScreenTarget`` / ``ScreenWindow`` / ``ScreenEvent``: ما رآه المصدر لحظة الحدث.
* ``ScreenEventSource``: الخطّ الفاصل بين شاشة الشخص وخدمة التسجيل. مصدر
  ويندوز الحقيقي في ``screenguide/windows_source.py``، ومصدرٌ مزيَّف في
  الاختبارات.
* ``RecordedStep`` / ``Recording``: الرحلة المحفوظة (``recording.json``)، ومنها
  يُكتب الدليل في أي وقت دون إعادة التسجيل.

ما لا يُسجَّل أبدًا: ما يُكتب. ضغطة المفتاح تقول إن حقلًا مُلئ أو أي اختصار
استُعمل — لا الحروف.
"""
from __future__ import annotations

import json
import math
import re
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional, Tuple

Box = Tuple[float, float, float, float]

#: أنواع الخطوة — بالأسماء نفسها في WebDoc (``ActionType``).
CLICK = "click"
TYPE = "type"
SUBMIT = "submit"
CHECK = "check"
UNCHECK = "uncheck"
ACTIONS = (CLICK, TYPE, SUBMIT, CHECK, UNCHECK)

#: أدوارٌ لا تسمّي شيئًا: الخطوة تسمّي النافذة، ورقمها على الصورة يدلّ على الموضع.
UNNAMED_ROLES = frozenset({"pane", "window", "client"})

RECORDING_SCHEMA = "1.0"


def capture_rect(monitor, work, point=None):
    """مستطيل الالتقاط: منطقة العمل لا الشاشة كلها (D-259/D-260).

    ``rcMonitor`` يشمل شريط المهام: أفاتار الدرج وأسماء تطبيقاته
    المقصوصة دخلت كل لقطة «سجّلني» فظهر وجه صغير وشريط مهام في
    المخرج وحُجبت لقطات حاسبة نظيفة «شبكة اجتماع» بدليل الشريط لا
    المحتوى (T-61/T-16 على v1.30.29). منطقة العمل ``rcWork`` تستبعد
    الشريط أينما كان. الاستثناء الوحيد: فعلٌ على الشريط نفسه (نقطة
    خارج منطقة العمل) يُلتقط بالشاشة كلها وإلا اختفى هدفه من صورته.
    المستطيلات ``(left, top, right, bottom)``.
    """
    if not work or work[2] <= work[0] or work[3] <= work[1]:
        return monitor
    if point is not None and not (work[0] <= point[0] < work[2]
                                  and work[1] <= point[1] < work[3]):
        return monitor
    return work


#: نوافذ نظام لا تُقنَّع: قوائم وتلميحات وشريط مهام وسطح مكتب.
_SHELL_CLASSES = frozenset({
    "#32768", "tooltips_class32", "shell_traywnd", "progman",
    "workerw", "shell_secondarytraywnd"})


def foreign_window_masks(windows, target_id, target_rect, frame_rect):
    """صناديق قناع لنوافذ غريبة تحجب نافذة الهدف في لقطة خطوة.

    D-373 حيًّا على v1.30.31: حوار Application Error في لقطات
    الخطوات 1 و3 و5 وإشعار Muse فوق الحاسبة في الخطوة 4 — الالتقاط
    كامل الشاشة فيدخل كل ما فوق الهدف. ``windows`` بترتيب Z من
    الأعلى: كل نافذة مرئية قبل الهدف (فوقه) تتقاطع معه وليست منه
    ولا مملوكة له ولا من عملية الهدف نفسها ولا نافذة نظام تُقنَّع؛
    ما تحت الهدف لا يحجبه فلا يُمسّ، وحوار البرنامج نفسه (حفظ باسم)
    مملوك/من عمليته فيبقى لأنه جزء من الإجراء.
    كل نافذة: dict بمفاتيح id/pid/owner_id/rect/class/visible/iconic.
    المستطيلات (left, top, right, bottom) بإحداثيات سطح المكتب،
    والعائد صناديق (x, y, w, h) بإحداثيات إطار الالتقاط.
    """
    target_pid = None
    for win in windows:
        if win.get("id") == target_id:
            target_pid = win.get("pid")
            break
    masks = []
    for win in windows:
        if win.get("id") == target_id:
            break                    # ما تحت الهدف لا يحجبه
        if not win.get("visible") or win.get("iconic"):
            continue
        if str(win.get("class") or "").casefold() in _SHELL_CLASSES:
            continue
        if win.get("owner_id") == target_id:
            continue                 # حوار الهدف نفسه
        if target_pid is not None and win.get("pid") == target_pid:
            continue                 # نافذة/حوار برنامج الهدف
        rect = win.get("rect")
        if not rect:
            continue
        left = max(rect[0], target_rect[0], frame_rect[0])
        top = max(rect[1], target_rect[1], frame_rect[1])
        right = min(rect[2], target_rect[2], frame_rect[2])
        bottom = min(rect[3], target_rect[3], frame_rect[3])
        if right - left < 8 or bottom - top < 8:
            continue
        masks.append((float(left - frame_rect[0]),
                      float(top - frame_rect[1]),
                      float(right - left), float(bottom - top)))
    return tuple(masks)


# --------------------------------------------------------------------- المصدر
@dataclass(frozen=True)
class ScreenTarget:
    """ما قاله البرنامج عمّا تحت المؤشر (أو عمّا معه لوحة المفاتيح)."""

    name: str = ""
    #: مفردات الأدوار: button, link, menuitem, tab, textbox, ...
    role: Optional[str] = None
    #: ‏x, y, width, height بإحداثيات صورة الخطوة.
    box: Optional[Box] = None
    #: حالة مربّع الاختيار **قبل** الضغط (None: ليس مربّعًا أو غير معروف).
    checked: Optional[bool] = None
    #: حقل كلمة مرور: الخطوة تقول ذلك، ومستطيله يُطلى في الصورة.
    secret: bool = False
    editable: bool = False


@dataclass(frozen=True)
class ScreenWindow:
    """النافذة التي وقعت فيها الخطوة."""

    #: البرنامج باسمه الذي يسمّي به نفسه («Microsoft Excel»).
    app: str = ""
    title: str = ""
    #: ملف البرنامج بلا امتداد وبحروف صغيرة («excel»).
    process: str = ""
    #: حوار: نافذة تتبع أخرى وتطلب شيئًا.
    dialog: bool = False
    #: برنامج يعمل بصلاحيات مدير: لا يُقرأ ما تحت المؤشر فيه، فتُسمّى النافذة.
    protected: bool = False

    @property
    def label(self) -> str:
        """ما يسمّي به القارئ هذه النافذة.

        الحوار بعنوانه («حفظ باسم»): ثابتٌ وهو ما يراه القارئ. والنافذة
        الرئيسية ببرنامجها: عنوانها اسم مستند اليوم («ميزانية.xlsx - Excel»)
        أو بريد شخص — ليس جزءًا من الإجراء.
        """
        if self.dialog and self.title.strip():
            return self.title.strip()[:120]
        return (self.app or self.process or "").strip()[:120]


@dataclass
class ScreenEvent:
    """شيءٌ واحد فعله الشخص كما رآه المصدر.

    ``kind`` واحد من: click, up, type, enter, shortcut, undo, finish, closed.
    """

    kind: str
    #: ساعة النظام بالمللي ثانية لحظة الحدث (لتوقيت النقر المزدوج).
    at_ms: int = 0
    button: str = "left"
    #: الموضع بإحداثيات صورة الخطوة.
    point: Optional[Tuple[float, float]] = None
    #: الموضع على سطح المكتب كلّه — لمقارنة الضغط بالإفلات.
    screen_point: Optional[Tuple[float, float]] = None
    #: الاختصار كما يكتبه القارئ: «Ctrl+S».
    keys: str = ""
    #: الصورة لحظة الحدث: بايتات PNG أو كائن صورة له ``save(fp, format=...)``.
    frame: Any = None
    target: ScreenTarget = field(default_factory=ScreenTarget)
    window: ScreenWindow = field(default_factory=ScreenWindow)
    #: صناديق شريط المسجِّل والنوافذ الغريبة تُطلى في ``frame`` قبل
    #: الحفظ؛ لا تحجب هدف النقر ولا تفرّغ صورة النتيجة (يفرضه المسجِّل).
    mask_boxes: Tuple[Box, ...] = ()
    #: أحداث أُسقطت لامتلاء الطوابير — تُعلن في الرحلة لا تُبتلع.
    dropped: int = 0


class ScreenEventSource(ABC):
    """الخطّ بين شاشة الشخص كاملةً وخدمة التسجيل. متزامن: يُقرأ من خيط عامل."""

    @abstractmethod
    def next_event(self, timeout: Optional[float] = None) -> Optional[ScreenEvent]:
        """الحدث التالي، أو None عند انتهاء المهلة."""

    @abstractmethod
    def show_steps(self, steps: int) -> None:
        """أخبر الشخص بعدد الخطوات المسجّلة (الشريط العائم)."""

    @abstractmethod
    def request_finish(self) -> None:
        """إنهاء من خارج الشريط (زرّ البرنامج نفسه)."""

    @abstractmethod
    def close(self) -> None: ...

    @property
    def double_click_ms(self) -> int:
        return 500


# ------------------------------------------------------------------- الرحلة
@dataclass
class RecordedStep:
    #: يبدأ من 1، كما يراه القارئ في النص وعلى الصورة.
    index: int
    action: str
    #: الزر أو الحقل باسمه («حفظ باسم»، «اسم الملف»).
    label: str
    role: Optional[str] = None
    #: حقل كلمة مرور مُلئ.
    secret: bool = False
    #: صورة الخطوة (لحظة قبلها) بالنسبة لمجلد الرحلة: ``shots/003.png``.
    shot: Optional[str] = None
    #: موضع العنصر على تلك الصورة.
    box: Optional[Box] = None
    #: هويّة النافذة: ``<برنامج>/<نافذة>`` — بها يُعرف أن الخطوة نقلت إلى غيرها.
    screen_before: str = ""
    screen_after: str = ""
    #: اسم النافذة التي أدّت إليها الخطوة حين انتقلت إلى جديدة.
    arrived_at: Optional[str] = None
    #: ‏"dialog" أو "window".
    arrived_kind: Optional[str] = None
    #: ‏"double" أو "right" أو "drag" حين لم تكن نقرةً عادية.
    gesture: Optional[str] = None
    #: البرنامج الذي وقعت فيه الخطوة.
    app: Optional[str] = None
    #: اسم النافذة التي بدأت فيها الخطوة (للسطر «ابدأ من نافذة…»).
    window: str = ""
    #: الثواني منذ بدء التسجيل.
    at_seconds: float = 0.0
    #: صورة الخطوة مرّت بفحص الخصوصية الكامل (OCR+تمويه) قبل حفظها.
    #: رحلة قديمة بلا العلامة تُفحص عند إعادة البناء أو تُحجب صورتها.
    redacted: bool = False
    #: اسم العنصر كان اسم شخص/حساسًا فاستُبدل بتسمية عامة قبل الحفظ.
    label_redacted: bool = False

    @property
    def moved(self) -> bool:
        return bool(self.screen_after) and self.screen_after != self.screen_before

    def to_dict(self) -> dict:
        return {
            "index": self.index, "action": self.action, "label": self.label,
            "role": self.role, "secret": self.secret, "shot": self.shot,
            "box": list(self.box) if self.box else None,
            "screen_before": self.screen_before, "screen_after": self.screen_after,
            "arrived_at": self.arrived_at, "arrived_kind": self.arrived_kind,
            "gesture": self.gesture, "app": self.app, "window": self.window,
            "at_seconds": round(float(self.at_seconds), 3),
            "redacted": self.redacted, "label_redacted": self.label_redacted,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "RecordedStep":
        if not isinstance(raw, dict):
            raise ValueError("خطوة تالفة في ملف الرحلة")
        action = str(raw.get("action") or CLICK)
        index = raw.get("index")
        if not isinstance(index, int) or isinstance(index, bool) or index < 1:
            raise ValueError("رقم خطوة تالف في ملف الرحلة")
        shot = raw.get("shot")
        if shot is not None and not (
                isinstance(shot, str)
                and re.fullmatch(r"shots/[A-Za-z0-9_.-]+\.png", shot)
                and ".." not in shot):
            raise ValueError("مسار صورة غير آمن في ملف الرحلة")
        box = raw.get("box")
        if box is not None:
            if not (isinstance(box, (list, tuple)) and len(box) == 4
                    and all(isinstance(v, (int, float))
                            and not isinstance(v, bool) and math.isfinite(v)
                            for v in box)):
                raise ValueError("موضع عنصر تالف في ملف الرحلة")
            box = tuple(float(v) for v in box)
        role = raw.get("role")
        gesture = raw.get("gesture")
        arrived_kind = raw.get("arrived_kind")
        at_seconds = raw.get("at_seconds") or 0.0
        if not isinstance(at_seconds, (int, float)) or isinstance(at_seconds, bool):
            raise ValueError("توقيت خطوة تالف في ملف الرحلة")
        return cls(
            index=index,
            action=action if action in ACTIONS else CLICK,
            label=str(raw.get("label") or "")[:300],
            role=role if isinstance(role, str) else None,
            secret=bool(raw.get("secret")),
            shot=shot,
            box=box,
            screen_before=str(raw.get("screen_before") or "")[:200],
            screen_after=str(raw.get("screen_after") or "")[:200],
            arrived_at=(str(raw["arrived_at"])[:200]
                        if raw.get("arrived_at") else None),
            arrived_kind=arrived_kind if arrived_kind in ("dialog", "window") else None,
            gesture=gesture if gesture in ("double", "right", "drag", "middle") else None,
            app=str(raw["app"])[:200] if raw.get("app") else None,
            window=str(raw.get("window") or "")[:200],
            at_seconds=float(at_seconds),
            redacted=bool(raw.get("redacted")),
            label_redacted=bool(raw.get("label_redacted")),
        )


@dataclass
class Recording:
    #: ما تحقّقه الرحلة بكلمات الشخص: «إضافة مستخدم جديد».
    title: str
    language: str = "ar"
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    steps: List[RecordedStep] = field(default_factory=list)
    #: صورة الشاشة عند «إنهاء»: النتيجة التي يتوقّعها القارئ.
    final_shot: Optional[str] = None
    final_window: str = ""
    #: صورة النتيجة مرّت بفحص الخصوصية الكامل قبل حفظها.
    final_redacted: bool = False
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    duration_seconds: float = 0.0
    #: تحذيرات معلنة: سقف خطوات، أحداث مسقطة، صور تعذّر حفظها.
    warnings: List[str] = field(default_factory=list)

    def renumber(self) -> None:
        for index, step in enumerate(self.steps, start=1):
            step.index = index

    def to_dict(self) -> dict:
        return {
            "schema_version": RECORDING_SCHEMA,
            "id": self.id, "title": self.title, "language": self.language,
            "created_at": self.created_at,
            "duration_seconds": round(float(self.duration_seconds), 3),
            "final_shot": self.final_shot, "final_window": self.final_window,
            "final_redacted": self.final_redacted,
            "warnings": list(self.warnings),
            "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "Recording":
        if not isinstance(raw, dict):
            raise ValueError("ملف رحلة تالف")
        schema = str(raw.get("schema_version") or RECORDING_SCHEMA)
        if schema.split(".")[0] != RECORDING_SCHEMA.split(".")[0]:
            raise ValueError(f"إصدار ملف رحلة غير مدعوم: {schema}")
        steps_raw = raw.get("steps") or []
        if not isinstance(steps_raw, list):
            raise ValueError("خطوات رحلة تالفة")
        duration = raw.get("duration_seconds") or 0.0
        if not isinstance(duration, (int, float)) or isinstance(duration, bool):
            raise ValueError("مدة رحلة تالفة")
        rid = str(raw.get("id") or uuid.uuid4().hex)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", rid):
            raise ValueError("معرف رحلة غير آمن")
        final_shot = raw.get("final_shot")
        if final_shot is not None and not (
                isinstance(final_shot, str)
                and re.fullmatch(r"shots/[A-Za-z0-9_.-]+\.png", final_shot)
                and ".." not in final_shot):
            raise ValueError("مسار صورة نتيجة غير آمن")
        warnings = raw.get("warnings") or []
        steps = [RecordedStep.from_dict(s) for s in steps_raw]
        if len({s.index for s in steps}) != len(steps):
            raise ValueError("أرقام خطوات مكررة في ملف الرحلة")
        return cls(
            title=str(raw.get("title") or "")[:300],
            language="en" if str(raw.get("language") or "ar").startswith("en") else "ar",
            id=rid,
            steps=steps,
            final_shot=final_shot,
            final_window=str(raw.get("final_window") or "")[:200],
            final_redacted=bool(raw.get("final_redacted")),
            created_at=str(raw.get("created_at") or ""),
            duration_seconds=float(duration),
            warnings=[str(w)[:300] for w in warnings if isinstance(w, str)][:20]
            if isinstance(warnings, list) else [],
        )

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "recording.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(path)
        return path

    @classmethod
    def load(cls, folder: Path) -> "Recording":
        raw = json.loads((folder / "recording.json").read_text(encoding="utf-8"))
        return cls.from_dict(raw)
