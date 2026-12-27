"""خدمة «سجّلني»: الأحداث الخام من الشاشة ← خطوات مرقّمة بصورها.

منقولةٌ من WebDoc (``application/recording/screen.py``) بالقواعد نفسها:

* **الصورة تُلتقط لحظة نزول الزر.** خارج المتصفح لا يمكن حبس النقرة ثم
  إعادتها — ابتلاع نقرة في برنامج غيرك لإعادتها لاحقًا هو كيف يُعطِب المسجِّلُ
  البرنامجَ الذي يراقبه. والبرنامج يتصرّف حين يرتفع الزر، فالشاشة في تلك
  الصورة ما زالت ما سيراه القارئ.
* **نقرتان قريبتان زمنًا ومكانًا نقرةٌ مزدوجة**، وضغطٌ وإفلاتٌ متباعدان سحب،
  والنقر في حقلٍ ثم الكتابة فيه خطوةٌ واحدة («أدخل البيانات في حقل الاسم»).
* **النافذة تقوم مقام الصفحة**: الانتقال إلى نافذة أخرى (حوار يُفتح، برنامج
  يتقدّم) هو نتيجة الخطوة السابقة.
* **ما يُكتب لا يُسجَّل**، وحقل كلمة المرور يُطلى في الصورة قبل حفظها.
* **الخصوصية قبل القرص** (قرار محمد 2026-12-25): كل لقطة تمرّ بتسلسل
  تمويه الفيديو المحلي كاملًا (``screenguide/privacy.py``) قبل كتابة
  ``shots/*.png``؛ تعذّر الفحص يحجب الصورة وتبقى الخطوة بنصها ورقمها.
  الصورة الخام لا تستقر في مجلد الرحلة، وأسماء العناصر/النوافذ
  الشخصية تُستبدل بتسمية عامة قبل الحفظ لا عند العرض.

لا شيء هنا يعرف ويندوز؛ المصدر (``windows_source``) يعرفه.
"""
from __future__ import annotations

import io
import logging
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple

from screenguide import privacy
from screenguide.model import (
    CHECK,
    CLICK,
    SUBMIT,
    TYPE,
    UNCHECK,
    UNNAMED_ROLES,
    Box,
    RecordedStep,
    Recording,
    ScreenEvent,
    ScreenEventSource,
    ScreenWindow,
)

logger = logging.getLogger(__name__)

#: نقرتان بهذا القرب زمنًا ومكانًا نقرةٌ مزدوجة. افتراض ويندوز نفسه؛
#: المصدر يمرّر إعداد الشخص حين يعرفه.
DOUBLE_CLICK_MS = 500
DOUBLE_CLICK_PX = 6.0
#: ضغطٌ وإفلاتٌ أبعد من هذا سحبٌ لا نقرة.
DRAG_PX = 24.0
#: العلامة المرسومة مكان المؤشر حين لا يكون تحته شيءٌ مسمّى.
SPOT = 36.0
#: «عنصر» يغطّي أكثر من هذا من الصورة هو المستند أو الجدول، لا ما ضُغط.
MAX_TARGET_SHARE = 0.25
#: سقف الخطوات في رحلة واحدة.
MAX_STEPS = 200
#: قناع نوافذ غريبة يغطّي أكثر من هذا من صورة النتيجة قناعٌ مخطئ
#: التحديد (النافذة الغريبة لا تكون الشاشة كلّها ونافذة النتيجة في
#: المقدّمة): يُتجاهل ويُعلن بدل أن يفرّغ النتيجة. السرّي مستثنى.
MAX_FOREIGN_MASK_SHARE = 0.85
#: مفاتيح تحكّم المسجِّل نفسه: تراجع/إيقاف/إنهاء. لا تصير خطوات
#: أبدًا، بصيغتها الكاملة أو مجرّدة (F10 وحدها لوّثت دليل B2).
CONTROL_KEYS = frozenset({"f8", "f9", "f10"})


class RecordingCancelled(Exception):
    """أُلغي التسجيل من خارج الشريط (إغلاق البرنامج مثلًا)."""


@dataclass
class Progress:
    steps: int
    label: str
    action: str


StepHook = Callable[[Progress], None]


@dataclass
class _Pending:
    """خطوةٌ لا تُعرف نتيجتها حتى تُلتقط التالية."""

    step: RecordedStep
    window: ScreenWindow
    at_ms: int
    button: str
    screen_point: Optional[Tuple[float, float]]
    #: اسم العنصر الخام لمطابقة النقر المزدوج/الكتابة في الذاكرة فقط —
    #: المحفوظ في الخطوة منقّى، والمطابقة بالمنقّى تكسر الدمج.
    raw_label: str = ""
    #: تحذيرات هذه الخطوة وحدها — التراجع عنها يسحب تحذيرها معها.
    warnings: Tuple[str, ...] = ()
    #: نتيجتها حُسمت (انتقال يدوي/إيقاف) فلا تُنسب إليها الشاشة التالية.
    settled: bool = False


class ScreenGuideRecorder:
    def __init__(self, *, max_steps: int = MAX_STEPS,
                 double_click_ms: int = DOUBLE_CLICK_MS,
                 anonymize: bool = True,
                 redactor: Optional[privacy.ShotRedactor] = None) -> None:
        self._max_steps = max_steps
        self._double_ms = double_click_ms
        #: افتراضيًا مفعّل (``document.anonymize_names``). إطفاؤه صراحة
        #: من المستخدم وحده، وبتحذير قبل التسجيل في الواجهة + هنا.
        self._anonymize = anonymize
        self._redactor = redactor or privacy.ShotRedactor()
        #: أسماء مكتشفة في لقطات الرحلة — ذاكرة فقط لتنقية النصوص.
        self._names: List[str] = []

    def record(
        self,
        source: ScreenEventSource,
        *,
        title: str,
        folder: Path,
        language: str = "ar",
        on_step: Optional[StepHook] = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> Recording:
        """يسجّل حتى «إنهاء وحفظ»، ويحفظ الرحلة وصورها في ``folder``."""
        ar = language.startswith("ar")
        recording = Recording(
            title=title.strip() or ("إجراء مسجَّل" if ar else "Recorded procedure"),
            language="ar" if ar else "en",
        )
        shots = folder / "shots"
        shots.mkdir(parents=True, exist_ok=True)
        if self._anonymize:
            blocked = self._redactor.preflight()
            if blocked:
                recording.warnings.append(
                    "فحص خصوصية صور «سجّلني» غير جاهز قبل البدء: "
                    f"{privacy.reason_ar(blocked)} — ستُحجب صور الخطوات "
                    "حتى يُصلح (أعد تثبيت البرنامج)، والخطوات تبقى بنصها.")
        if not self._anonymize:
            recording.warnings.append(
                "تمويه الأسماء والوجوه مطفأ بإعداداتك؛ "
                "صور هذا التسجيل قد تُظهر أسماء ووجوهًا كما هي.")
        pending: List[_Pending] = []
        final: Optional[ScreenEvent] = None
        started = time.monotonic()
        counter = 0
        paused_total = 0.0
        paused_since: Optional[float] = None
        cap_warned = False
        last_repeat: Tuple[str, str, int] = ("", "", -10 ** 9)

        while True:
            if should_stop is not None and should_stop():
                raise RecordingCancelled
            event = source.next_event(timeout=0.5)
            if event is None:
                continue
            kind = event.kind
            if kind in ("finish", "closed"):
                final = event
                if event.dropped:
                    recording.warnings.append(
                        f"أُسقط {event.dropped} حدثًا لازدحام الالتقاط؛ "
                        "راجع الخطوات قبل النشر.")
                break
            if kind in ("pause", "resume", "switch"):
                # انتقال يدوي أو إيقاف: الشاشة التالية ليست نتيجة الخطوة
                # السابقة، ومدة الإيقاف لا تدخل مدة الإجراء.
                if pending:
                    pending[-1].settled = True
                if kind == "pause" and paused_since is None:
                    paused_since = time.monotonic()
                elif kind == "resume" and paused_since is not None:
                    paused_total += time.monotonic() - paused_since
                    paused_since = None
                continue
            if kind == "undo":
                if recording.steps:
                    recording.steps.pop()
                    gone = pending.pop()
                    for warning in gone.warnings:
                        if warning in recording.warnings:
                            recording.warnings.remove(warning)
                    if gone.step.shot:
                        (folder / gone.step.shot).unlink(missing_ok=True)
                    if pending:
                        # نتيجة الخطوة الباقية لم تعد معروفة بعد التراجع.
                        prev = pending[-1].step
                        prev.screen_after = prev.screen_before
                        prev.arrived_at = None
                        prev.arrived_kind = None
                        pending[-1].settled = True
                source.show_steps(len(recording.steps))
                _notify(on_step, recording, "undo")
                continue
            if kind == "up":
                self._released(event, pending)
                continue
            if kind == "click" and self._second_press(event, pending):
                _notify(on_step, recording, "click", recording.steps[-1])
                continue
            if kind == "type" and self._typing_into_clicked_field(event, pending):
                _notify(on_step, recording, "type", recording.steps[-1])
                continue
            if kind == "shortcut" and _is_control_shortcut(event.keys):
                continue        # مفتاح المسجِّل نفسه ليس خطوة إجراء
            if kind == "shortcut" and event.keys == "Ctrl+V" \
                    and self._typing_into_clicked_field(event, pending):
                _notify(on_step, recording, "type", recording.steps[-1])
                continue
            if kind not in ("click", "type", "enter", "shortcut"):
                continue
            # تكرار مفتاح مضغوط طويلًا (اختصار/Enter) ليس خطوات جديدة.
            repeat_key = (kind, event.keys or event.target.name)
            if kind in ("enter", "shortcut") and repeat_key == last_repeat[:2] \
                    and 0 <= event.at_ms - last_repeat[2] < 600:
                continue
            last_repeat = (*repeat_key, event.at_ms)
            if len(recording.steps) >= self._max_steps:
                if not cap_warned:
                    cap_warned = True
                    recording.warnings.append(
                        f"بلغ التسجيل سقف {self._max_steps} خطوة؛ "
                        "الخطوات اللاحقة لم تُسجَّل.")
                    _notify(on_step, recording, "cap")
                continue
            if self._anonymize:
                # مؤشر تقدم: فحص اللقطة محليًّا قد يأخذ ثواني، فلا يبدو
                # العدّاد مجمّدًا بلا سبب (معايير T-15 §1د).
                _notify(on_step, recording, "redact")
            try:
                counter += 1
                item = self._step(event, recording, pending[-1] if pending else None,
                                  folder=folder, shot_name=f"shots/{counter:04d}.png",
                                  language=recording.language,
                                  at_seconds=max(0.0, time.monotonic() - started
                                                 - paused_total))
            except Exception:
                # خطوةٌ واحدة تعذّر حفظها لا تُضيع الرحلة كلّها — لكنها
                # تُعلن، فلا يبدو الدليل الناقص كاملًا.
                logger.exception("screen guide: a step could not be captured")
                recording.warnings.append(
                    "تعذّر حفظ خطوة واحدة (قرص ممتلئ أو صورة تالفة)؛ "
                    "راجع الدليل قبل النشر.")
                _notify(on_step, recording, "error")
                continue
            recording.steps.append(item.step)
            pending.append(item)
            source.show_steps(len(recording.steps))
            _notify(on_step, recording, kind, item.step)

        recording.renumber()
        if paused_since is not None:
            paused_total += time.monotonic() - paused_since
        recording.duration_seconds = max(
            1.0, time.monotonic() - started - paused_total)
        self._finish(recording, pending, final, folder=folder)
        if self._anonymize:
            self._scrub_recording_texts(recording)
        recording.save(folder)
        return recording

    # ------------------------------------------------------------ دمج الإيماءات
    def _second_press(self, event: ScreenEvent, pending: List[_Pending]) -> bool:
        """الضغطة الثانية من نقرٍ مزدوج: تغيّر الخطوة التي تنتمي إليها."""
        if not pending or event.button != "left":
            return False
        last = pending[-1]
        if last.button != "left" or last.step.gesture is not None:
            return False
        # مربع الاختيار بنقرتين يعود لحالته: خطوتان صادقتان لا «مزدوجة».
        if last.step.action != CLICK:
            return False
        if event.window.label != last.window.label \
                or event.target.name.strip() != last.raw_label:
            return False
        if not (0 <= event.at_ms - last.at_ms <= self._double_ms):
            return False
        if _distance(event.screen_point, last.screen_point) > DOUBLE_CLICK_PX:
            return False
        last.step.gesture = "double"
        last.step.action = CLICK
        return True

    @staticmethod
    def _released(event: ScreenEvent, pending: List[_Pending]) -> None:
        """إفلاتٌ بعيد عن ضغطه: الخطوة سحب."""
        if not pending:
            return
        last = pending[-1]
        if last.button != event.button or last.step.action != CLICK:
            return
        if last.step.gesture in (None, "right", "double") and _distance(
                event.screen_point, last.screen_point) > DRAG_PX:
            last.step.gesture = "drag"

    @staticmethod
    def _typing_into_clicked_field(event: ScreenEvent, pending: List[_Pending]) -> bool:
        """نقرٌ في حقل ثم كتابة: خطوةٌ واحدة لا اثنتان.

        صورة النقرة تبقى — تُظهر الحقل فارغًا ورقمه عليه، وهو ما يراه القارئ
        قبل أن يكتب.
        """
        if not pending:
            return False
        step = pending[-1].step
        if step.action != CLICK or step.gesture is not None:
            return False
        if step.role not in ("textbox", "searchbox", "combobox", "cell"):
            return False
        if event.window.label != pending[-1].window.label:
            return False
        named = event.target.name.strip()
        inside = False
        if event.point is not None and step.box:
            bx, by, bw, bh = step.box
            inside = bx <= event.point[0] <= bx + bw and by <= event.point[1] <= by + bh
        # اسم مختلف أو مجهول خارج الحقل المنقور = حقل آخر (Tab مثلًا).
        if named != pending[-1].raw_label and not inside:
            return False
        step.action = TYPE
        step.secret = step.secret or event.target.secret
        return True

    # ------------------------------------------------------------------ الخطوات
    def _guard_shot(self, shot: Optional[bytes], recording: Recording,
                    *, final: bool = False) -> Tuple[Optional[bytes], bool]:
        """لقطة في الذاكرة ← (بايتات تُكتب أو None محجوبة، هل فُحصت؟).

        التمويه قبل أي كتابة على القرص؛ الحجب تحذير واحد معلن لكل
        صورة محجوبة، والخطوة نفسها لا تُحذف ولا يتغيّر رقمها/صندوقها.
        """
        if shot is None or not self._anonymize:
            return shot, False
        redacted, outcome = self._redactor.redact_bytes(shot)
        self._names.extend(outcome.names)
        if redacted is None:
            recording.warnings.append(
                f"حُجبت صورة النتيجة: {privacy.reason_ar(outcome.reason)}؛ "
                "الدليل باقٍ بخطواته."
                if final else
                f"حُجبت صورة خطوة: {privacy.reason_ar(outcome.reason)}؛ "
                "الخطوة باقية بنصها ورقمها.")
            return None, False
        return redacted, True

    def _step(self, event: ScreenEvent, recording: Recording, previous: Optional[_Pending],
              *, folder: Path, shot_name: str, language: str,
              at_seconds: float) -> _Pending:
        warnings_before = len(recording.warnings)
        window = event.window
        raw_window_label = window.label or ("الشاشة" if language == "ar" else "Screen")
        size = _size(event.frame)
        mask = _mask_boxes(event)
        secret_mask = ([event.target.box]
                       if event.target.secret and event.target.box else [])
        if event.target.secret and not secret_mask:
            # سرّي بلا صندوق معروف: لا صورة أصلًا (fail-closed).
            shot = None
            recording.warnings.append(
                "حُذفت صورة خطوة سرّية لتعذّر تحديد موضع الحقل لطليه.")
            shot_redacted = False
        else:
            shot, shot_redacted = self._guard_shot(
                _png(event.frame, mask=mask, secret_mask=secret_mask),
                recording)
        if shot:
            (folder / shot_name).write_bytes(shot)

        # النصوص بعد فحص اللقطة: أسماؤها المكتشفة تنقّي التسميات،
        # والتسمية الشخصية تُستبدل عامة قبل الحفظ لا عند العرض.
        generic_label = (privacy.GENERIC_LABEL_AR if language == "ar"
                         else privacy.GENERIC_LABEL_EN)
        generic_window = (privacy.GENERIC_WINDOW_AR if language == "ar"
                          else privacy.GENERIC_WINDOW_EN)
        if self._anonymize:
            window_label, _ = privacy.scrub_label(
                raw_window_label, self._names, generic=generic_window)
        else:
            window_label = raw_window_label
        action, role, label = _describe(event, window_label)
        raw_label = label
        label_redacted = False
        if self._anonymize and role != "shortcut":
            label, label_redacted = privacy.scrub_label(
                label, self._names, generic=generic_label)
            if label_redacted and role in UNNAMED_ROLES:
                # التسمية كانت النافذة نفسها؛ العام هنا نافذة لا عنصر.
                label = generic_window
        app = window.app or None
        if self._anonymize and app:
            app, app_redacted = privacy.scrub_label(
                app, self._names, generic=generic_window)
            if app_redacted:
                app = None
        box = _target_box(event, size)
        screen = screen_id(window, window_label)
        if previous is not None and not previous.settled:
            _settle(previous, screen, window, window_label)

        step = RecordedStep(
            index=len(recording.steps) + 1,
            action=action,
            label=label,
            role=role,
            secret=event.target.secret,
            shot=shot_name if shot else None,
            box=box,
            screen_before=screen,
            screen_after=screen,
            gesture=(event.button if event.kind == "click"
                     and event.button in ("right", "middle") else None),
            app=app,
            window=window_label,
            at_seconds=at_seconds,
            redacted=bool(shot and shot_redacted),
            label_redacted=label_redacted,
        )
        return _Pending(step=step, window=window, at_ms=event.at_ms,
                        button=event.button, screen_point=event.screen_point,
                        raw_label=raw_label,
                        warnings=tuple(recording.warnings[warnings_before:]))

    def _finish(self, recording: Recording, pending: List[_Pending],
                final: Optional[ScreenEvent], *, folder: Path) -> None:
        """أين انتهت الرحلة: الشاشة أمام الشخص لحظة «إنهاء».

        الإطار الأخير يمرّ بالتسلسل الكامل نفسه (لا صناديق سرّي
        الخطوات فقط)؛ تعذّر فحصه يحذفه وحده ويبقى الدليل بتحذير.
        """
        if not pending or final is None:
            return
        language = recording.language
        raw_label = final.window.label or ("الشاشة" if language == "ar" else "Screen")
        try:
            size = _size(final.frame)
            # قناع الشريط/النوافذ الغريبة: لا يحجب موضع آخر خطوة
            # (نافذة النتيجة نفسها)، ولا يفرّغ الصورة إن غطّاها كلّها
            # تقريبًا — عندها مخطئ التحديد فيُتجاهل ويُعلن (B2).
            last = pending[-1].step
            protected = None if last.secret else _expand(last.box, 10.0)
            mask = _foreign_mask(final.mask_boxes, size=size,
                                 protected=protected)
            if final.mask_boxes and not mask:
                recording.warnings.append(
                    "تجاهل قناع نوافذ غريبة غطّى صورة النتيجة كلّها "
                    "تقريبًا؛ راجع الصورة قبل النشر.")
            secret_mask: List[Box] = []
            secret_steps = [s for s in recording.steps if s.secret]
            if secret_steps:
                # صناديق الحقول السرّية تُطلى دائمًا ولو وُجد قناع
                # غريب؛ وإن تعذّر تحديد أيٍّ منها تُحذف صورة النتيجة
                # بدل تسريب كلمة المرور (fail-closed).
                boxes = [s.box for s in secret_steps if s.box]
                if len(boxes) == len(secret_steps) and size and all(
                        b[0] + b[2] <= size[0] and b[1] + b[3] <= size[1]
                        for b in boxes):
                    secret_mask = boxes
                else:
                    recording.warnings.append(
                        "حُذفت صورة النتيجة لأن فيها حقلًا سرّيًا تعذّر طليه.")
                    final = ScreenEvent(kind="finish", window=final.window)
            shot = (_png(final.frame, mask=mask, secret_mask=secret_mask)
                    if final.frame is not None else None)
            shot, shot_redacted = self._guard_shot(shot, recording, final=True)
            if shot:
                (folder / "shots" / "final.png").write_bytes(shot)
                recording.final_shot = "shots/final.png"
                recording.final_redacted = shot_redacted
            if self._anonymize:
                label, _ = privacy.scrub_label(
                    raw_label, self._names,
                    generic=(privacy.GENERIC_WINDOW_AR if language == "ar"
                             else privacy.GENERIC_WINDOW_EN))
            else:
                label = raw_label
            recording.final_window = label
            if not pending[-1].settled:
                _settle(pending[-1], screen_id(final.window, label),
                        final.window, label)
        except Exception:
            logger.debug("screen guide: final capture skipped", exc_info=True)
            recording.warnings.append("تعذّر حفظ صورة النتيجة.")

    def _scrub_recording_texts(self, recording: Recording) -> None:
        """تنقية أخيرة بكل أسماء الرحلة قبل الحفظ.

        اسم ظهر في لقطة لاحقة قد يكون في تسمية خطوة سابقة أو عنوان
        نافذتها أو slug هويتها؛ ``recording.json`` يخرج صفر اسم مكتشف.
        """
        ar = recording.language == "ar"
        generic_label = (privacy.GENERIC_LABEL_AR if ar
                         else privacy.GENERIC_LABEL_EN)
        generic_window = (privacy.GENERIC_WINDOW_AR if ar
                          else privacy.GENERIC_WINDOW_EN)
        recording.title = privacy.scrub_title(
            recording.title, self._names,
            fallback="إجراء مسجَّل" if ar else "Recorded procedure")
        if recording.final_window:
            recording.final_window, _ = privacy.scrub_label(
                recording.final_window, self._names, generic=generic_window)
        for step in recording.steps:
            if step.role != "shortcut":
                label, redacted = privacy.scrub_label(
                    step.label, self._names, generic=generic_label)
                if redacted:
                    step.label = (generic_window
                                  if step.role in UNNAMED_ROLES else label)
                    step.label_redacted = True
            if step.window:
                step.window, _ = privacy.scrub_label(
                    step.window, self._names, generic=generic_window)
            if step.arrived_at:
                step.arrived_at, _ = privacy.scrub_label(
                    step.arrived_at, self._names, generic=generic_window)
            if step.app:
                app, app_redacted = privacy.scrub_label(
                    step.app, self._names, generic=generic_window)
                step.app = None if app_redacted else app
            step.screen_before = privacy.scrub_slug(
                step.screen_before, self._names)
            step.screen_after = privacy.scrub_slug(
                step.screen_after, self._names)


# -------------------------------------------------------------------- مساعدات
_ACTIONS = {"click": CLICK, "type": TYPE, "enter": SUBMIT, "shortcut": SUBMIT}


#: أدوار حقل إدخال حقيقي: الكتابة/Enter فيها باسم الحقل.
_FIELD_ROLES = ("textbox", "searchbox", "combobox", "cell")


def _describe(event: ScreenEvent, window_label: str) -> Tuple[str, str, str]:
    """فعل الخطوة، ودور العنصر، والكلمات التي تسمّيه."""
    target = event.target
    name = " ".join(target.name.split())[:200]
    role = target.role or "pane"
    if role in ("text", "cell") and (len(name) > 40 or any(c.isdigit() for c in name)):
        name = ""  # محتوى مستند/خلية ليس اسم عنصر
    if name and re.fullmatch(r"[0-9+\-*/=.,%()\s]+", name) \
            and any(c.isdigit() for c in name):
        # تعبير عرض/تاريخ حاسبة («77+3=80») محتوى لا اسم عنصر:
        # سحب عبر منطقة العرض سُمّي به على الجهاز (T-61 v1.30.27)
        # فصار «اسحب 77+3=80». الموضع المحدد في الصورة هو الصدق.
        name = ""
    if event.kind == "shortcut":
        if event.keys == "Ctrl+V" and role in _FIELD_ROLES and name:
            return TYPE, role, name
        return SUBMIT, "shortcut", event.keys[:60] or "?"
    if event.kind == "type":
        # T-61 v1.30.27: كتابة «+3» بعد نقر مزدوج Seven وكتابة «9»
        # في حاسبة بلا حقل نصي حُوّلت نقرةً على العنصر المركّز
        # («اضغط على Seven» زائدة و«اضغط على 77+3=80») فاختفت
        # الكتابة نفسها. الكتابة في برنامج بلا حقل إدخال بيانات في
        # نافذته، لا نقرة على ما صادف تركيزه. الاستثناءان الحقيقيان:
        # مسافة تفعّل زرًا/خيارًا (المصدر يسمّيها Space بلا محتوى)،
        # وكتابة بحث في قائمة تختار بندها.
        if role in _FIELD_ROLES and name:
            return TYPE, role, name
        if event.keys == "Space" and role in (
                "button", "checkbox", "radio", "switch", "tab",
                "menuitem") and name:
            return CLICK, role, name
        if role in ("option", "treeitem") and name:
            return CLICK, role, name
        return TYPE, "pane", window_label
    if event.kind == "enter":
        # Enter والتركيز على زر Seven ليس «في حقل Seven» (T-61).
        if role in _FIELD_ROLES and name:
            return SUBMIT, role, name
        return SUBMIT, "pane", window_label
    action = _ACTIONS.get(event.kind, CLICK)
    if event.window.protected or not name or role in UNNAMED_ROLES:
        # لا شيء مقروء تحت المؤشر — برنامجٌ بصلاحيات مدير، أو لا يصف نفسه.
        # تُسمّى النافذة، ورقم الخطوة على الصورة يُظهر الموضع.
        return action, "pane", window_label
    if (event.kind == "click" and event.button == "left"
            and role in ("checkbox", "switch") and target.checked is not None):
        action = UNCHECK if target.checked else CHECK
    return action, role, name


def _target_box(event: ScreenEvent, size: Optional[Tuple[int, int]]) -> Optional[Box]:
    box = event.target.box if event.target.name.strip() else None
    if box and box[2] > 0 and box[3] > 0 and size:
        share = (box[2] * box[3]) / max(1.0, float(size[0] * size[1]))
        if share <= MAX_TARGET_SHARE:
            return _clip(box, size)
    if event.point is not None:
        x, y = event.point
        clipped = _clip((x - SPOT / 2, y - SPOT / 2, SPOT, SPOT), size)
        return clipped if clipped[2] > 0 else None
    if box:
        clipped = _clip(box, size)
        return clipped if clipped[2] > 0 else None
    return None


def _clip(box: Box, size: Optional[Tuple[int, int]]) -> Box:
    if not size:
        return box
    x, y, w, h = box
    left, top = max(0.0, x), max(0.0, y)
    right, bottom = min(float(size[0]), x + w), min(float(size[1]), y + h)
    if right <= left or bottom <= top:
        return (0.0, 0.0, 0.0, 0.0)
    return (left, top, right - left, bottom - top)


def _is_control_shortcut(keys: str) -> bool:
    """مفتاح تحكّم المسجِّل (F8/F9/F10) لا خطوة، كاملًا أو مجرّدًا.

    غير ذلك (Shift+F10 مثلًا) اختصار البرنامج نفسه ويبقى خطوة.
    """
    parts = [p.strip().casefold() for p in (keys or "").split("+")
             if p.strip()]
    if not parts or parts[-1] not in CONTROL_KEYS:
        return False
    return set(parts[:-1]) in (set(), {"ctrl", "shift"})


def _expand(box: Optional[Box], pad: float) -> Optional[Box]:
    if not box or box[2] <= 0 or box[3] <= 0:
        return None
    return (box[0] - pad, box[1] - pad, box[2] + 2 * pad, box[3] + 2 * pad)


def _subtract(box: Box, protected: Box) -> List[Box]:
    """``box`` ناقص ``protected``: حتى أربعة مستطيلات حول المحمي."""
    x, y, w, h = box
    px, py, pw, ph = protected
    left, top, right, bottom = x, y, x + w, y + h
    p_left, p_top = max(left, px), max(top, py)
    p_right, p_bottom = min(right, px + pw), min(bottom, py + ph)
    if p_right <= p_left or p_bottom <= p_top:
        return [box]
    out = []
    if p_top > top:
        out.append((left, top, w, p_top - top))
    if p_bottom < bottom:
        out.append((left, p_bottom, w, bottom - p_bottom))
    if p_left > left:
        out.append((left, p_top, p_left - left, p_bottom - p_top))
    if p_right < right:
        out.append((p_right, p_top, right - p_right, p_bottom - p_top))
    return [b for b in out if b[2] > 0 and b[3] > 0]


def _foreign_mask(boxes, *, size: Optional[Tuple[int, int]],
                  protected: Optional[Box],
                  cap: bool = True) -> List[Box]:
    """قناع الشريط/الغريب بعد حفره حول المحمي ورفض ما يفرّغ الصورة."""
    carved: List[Box] = []
    for box in boxes or ():
        if not box or len(box) != 4 or box[2] <= 0 or box[3] <= 0:
            continue
        box4: Box = (float(box[0]), float(box[1]),
                     float(box[2]), float(box[3]))
        pieces = _subtract(box4, protected) if protected else [box4]
        carved.extend(pieces)
    if cap and size and carved:
        frame_area = float(size[0] * size[1])
        masked = sum(min(b[2] * b[3], frame_area) for b in carved)
        if frame_area > 0 and masked / frame_area > MAX_FOREIGN_MASK_SHARE:
            return []
    return carved


def _mask_boxes(event: ScreenEvent) -> List[Box]:
    """صناديق قناع الشريط/النوافذ الغريبة تُطلى قبل حفظ صورة الخطوة.

    الشريط يُقنّع هندسيًّا في كل إطار (D-304). والقناع يُحفر حول
    هدف النقر (صندوقه أو موضعه) فلا يحجبه كاذبًا كما حجب زر
    Eight في B2. حقل كلمة المرور منفصل (``secret_mask``) داكن.
    """
    protected = None
    if not event.target.secret:
        protected = _expand(event.target.box, 10.0)
        if protected is None and event.point is not None:
            x, y = event.point
            protected = (x - SPOT / 2 - 10.0, y - SPOT / 2 - 10.0,
                         SPOT + 20.0, SPOT + 20.0)
    return _foreign_mask(event.mask_boxes, size=_size(event.frame),
                         protected=protected, cap=False)


def _slug(text: str) -> str:
    slug = re.sub(r"[\s/\\?#%]+", "-", text.strip().casefold()).strip("-")
    return slug[:80] or "window"


def screen_id(window: ScreenWindow, label: str) -> str:
    """هويّة النافذة: ``<برنامج>/<نافذة>``."""
    process = _slug(window.process or window.app or "program")
    return f"{process}/{_slug(label)}"


def _settle(previous: _Pending, after: str, window: ScreenWindow, label: str) -> None:
    """سجّل أين قادت خطوةٌ، حين تُعرف الشاشة التالية."""
    step = previous.step
    step.screen_after = after
    if after == step.screen_before:
        step.arrived_at = None
        step.arrived_kind = None
        return
    step.arrived_at = label[:120] or None
    step.arrived_kind = "dialog" if window.dialog else "window"


def _distance(a: Optional[Tuple[float, float]], b: Optional[Tuple[float, float]]) -> float:
    if a is None or b is None:
        return math.inf
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _size(frame: Any) -> Optional[Tuple[int, int]]:
    if frame is None:
        return None
    size = getattr(frame, "size", None)
    if isinstance(size, tuple) and len(size) == 2:
        return int(size[0]), int(size[1])
    if isinstance(frame, (bytes, bytearray)):
        try:
            from PIL import Image

            with Image.open(io.BytesIO(frame)) as image:
                return int(image.size[0]), int(image.size[1])
        except Exception:
            return None
    return None


def _png(frame: Any, *, mask: Optional[List[Box]] = None,
         secret_mask: Optional[List[Box]] = None) -> Optional[bytes]:
    if frame is None:
        return None
    from PIL import Image, ImageDraw

    # إعادة ترميز دائمًا: لا EXIF/تعليقات من الإطار الخام، ولا JPEG باسم PNG.
    image = (Image.open(io.BytesIO(bytes(frame))).convert("RGB")
             if isinstance(frame, (bytes, bytearray)) else frame.convert("RGB"))
    if mask or secret_mask:
        image = image.copy()
        drawing = ImageDraw.Draw(image)
        for x, y, w, h in list(mask or []) + list(secret_mask or []):
            # توسعة محدودة: قناع محفور حول هدف النقر لا يزحف فوقه.
            pad = min(8.0, max(4.0, min(w, h) * 0.25))
            left, top = max(0, int(x - pad)), max(0, int(y - pad))
            right = min(image.width, int(x + w + pad))
            bottom = min(image.height, int(y + h + pad))
            # تعبئة صلبة بلون وسيط ما حول الصندوق (شريط عنوان/خلفية)
            # لا كتلة سوداء: القناع يخفي المحتوى كاملًا ويندمج بصريًا.
            ring = []
            for px in range(max(0, left - 2), min(image.width, right + 2), 4):
                if top >= 2:
                    ring.append(image.getpixel((px, top - 2)))
                if bottom + 1 < image.height:
                    ring.append(image.getpixel((px, bottom + 1)))
            for py in range(max(0, top - 2), min(image.height, bottom + 2), 4):
                if left >= 2:
                    ring.append(image.getpixel((left - 2, py)))
                if right + 1 < image.width:
                    ring.append(image.getpixel((right + 1, py)))
            fill = (tuple(sorted(int(px[ch]) if isinstance(px, tuple) else int(px or 0)
                                 for px in ring)[len(ring) // 2]
                          for ch in range(3)) if ring else (32, 32, 32))
            if (x, y, w, h) in [tuple(b) for b in (secret_mask or [])]:
                # حقل سرّي يُطلى داكنًا صريحًا لا بلون خلفيته.
                fill = (32, 32, 32)
            drawing.rectangle([left, top, right - 1, bottom - 1], fill=fill)
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=False, compress_level=6)
    return out.getvalue()


def _notify(hook: Optional[StepHook], recording: Recording, action: str,
            step: Optional[RecordedStep] = None) -> None:
    if hook is None:
        return
    try:
        hook(Progress(steps=len(recording.steps),
                      label=step.label if step else "", action=action))
    except Exception:
        logger.debug("screen guide: progress hook failed", exc_info=True)
