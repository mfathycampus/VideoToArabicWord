"""جملة كل خطوة — محدَّدة تمامًا بما رُصد، بلا نموذج لغوي.

منقولة من WebDoc (``application/recording/document.py``). كل كلمة بين «»
هي اسمٌ ظهر فعلًا على الشاشة: لا يُخترع زرٌّ ولا نافذة.

البرنامج يُذكر حين تدخله الرحلة لا في كل سطر: «في Excel» على كل خطوة ضجيج.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from screenguide.model import (
    CHECK,
    SUBMIT,
    TYPE,
    UNCHECK,
    UNNAMED_ROLES,
    RecordedStep,
    Recording,
)


def q(text: str, language: str) -> str:
    return f"«{text}»" if language == "ar" else f"“{text}”"


def instruction(step: RecordedStep, language: str, *, app: Optional[str] = None) -> str:
    """جملة خطوةٍ واحدة. ``app`` يُمرَّر حين تغيّر البرنامج منذ الخطوة السابقة."""
    ar = language == "ar"
    if getattr(step, "label_redacted", False) \
            and step.role not in UNNAMED_ROLES and step.role is not None:
        # اسم العنصر كان اسم شخص فمُوّه في الصورة واستُبدل قبل الحفظ:
        # جملة عامة مفهومة، لا «اضغط على «العنصر المحدد»» ولا اسم باقٍ.
        if step.action == TYPE:
            return ("أدخل البيانات في الحقل المحدد في الصورة." if ar
                    else "Enter a value in the marked field in the picture.")
        if step.action == SUBMIT:
            return ("اضغط مفتاح Enter في الحقل المحدد في الصورة." if ar
                    else "Press Enter in the marked field in the picture.")
        if step.action == CHECK:
            return ("حدد الخيار المحدد في الصورة." if ar
                    else "Check the marked option in the picture.")
        if step.action == UNCHECK:
            return ("ألغِ تحديد الخيار المحدد في الصورة." if ar
                    else "Uncheck the marked option in the picture.")
        if step.gesture == "double":
            return ("انقر نقرًا مزدوجًا على العنصر المحدد في الصورة." if ar
                    else "Double-click the marked item in the picture.")
        if step.gesture == "right":
            return ("انقر بزر الفأرة الأيمن على العنصر المحدد في الصورة." if ar
                    else "Right-click the marked item in the picture.")
        if step.gesture == "drag":
            return ("اسحب العنصر المحدد في الصورة إلى موضعه الجديد." if ar
                    else "Drag the marked item in the picture to its new place.")
        return ("اضغط على العنصر المحدد في الصورة." if ar
                else "Click the marked item in the picture.")
    label = q(step.label, language)
    unnamed = step.role in UNNAMED_ROLES or step.role is None
    where = ""
    if app and app != step.label:
        where = f" في {q(app, language)}" if ar else f" in {q(app, language)}"
    kind = step.action

    if step.role == "shortcut":
        return (f"اضغط مفاتيح الاختصار {label}{where}." if ar
                else f"Press {label}{where}.")
    if kind == TYPE:
        if step.secret:
            if unnamed:
                return ("أدخل كلمة المرور في الحقل المحدد في الصورة." if ar
                        else "Enter the password in the marked field.")
            return (f"أدخل كلمة المرور في حقل {label}{where}." if ar
                    else f"Enter the password in {label}{where}.")
        if unnamed:
            return (f"أدخل البيانات المطلوبة في {label}." if ar
                    else f"Type the required entry in {label}.")
        return (f"أدخل البيانات في حقل {label}{where}." if ar
                else f"Enter a value in {label}{where}.")
    if kind == SUBMIT:
        if unnamed:
            return f"اضغط مفتاح Enter في {label}." if ar else f"Press Enter in {label}."
        return (f"اضغط مفتاح Enter في حقل {label}{where}." if ar
                else f"Press Enter in {label}{where}.")
    if kind == CHECK and not unnamed:
        return f"حدد الخيار {label}{where}." if ar else f"Check {label}{where}."
    if kind == UNCHECK and not unnamed:
        return (f"ألغِ تحديد الخيار {label}{where}." if ar
                else f"Uncheck {label}{where}.")

    if unnamed:
        # لا شيء مسمّى تحت المؤشر: تُسمّى النافذة، والرقم على الصورة يُظهر الموضع.
        spot_ar = f"الموضع المحدد في الصورة داخل {label}"
        spot_en = f"the marked spot in {label}"
        if step.gesture == "double":
            return f"انقر نقرًا مزدوجًا على {spot_ar}." if ar else f"Double-click {spot_en}."
        if step.gesture == "right":
            return (f"انقر بزر الفأرة الأيمن على {spot_ar}." if ar
                    else f"Right-click {spot_en}.")
        if step.gesture == "drag":
            return f"اسحب من {spot_ar}." if ar else f"Drag from {spot_en}."
        if step.gesture == "middle":
            return (f"انقر بزر الفأرة الأوسط على {spot_ar}." if ar
                    else f"Middle-click {spot_en}.")
        return f"اضغط على {spot_ar}." if ar else f"Click {spot_en}."

    if step.gesture == "double":
        return (f"انقر نقرًا مزدوجًا على {label}{where}." if ar
                else f"Double-click {label}{where}.")
    if step.gesture == "right":
        return (f"انقر بزر الفأرة الأيمن على {label}{where}." if ar
                else f"Right-click {label}{where}.")
    if step.gesture == "drag":
        return (f"اسحب {label}{where} إلى موضعه الجديد." if ar
                else f"Drag {label}{where} to its new place.")
    if step.gesture == "middle":
        return (f"انقر بزر الفأرة الأوسط على {label}{where}." if ar
                else f"Middle-click {label}{where}.")
    if step.role == "radio":
        return f"اختر {label}{where}." if ar else f"Select {label}{where}."
    if step.role == "combobox":
        return (f"افتح قائمة {label}{where}." if ar
                else f"Open the {label} list{where}.")
    if step.role in ("textbox", "searchbox"):
        return (f"اضغط على حقل {label}{where}." if ar
                else f"Click the {label} field{where}.")
    if step.role == "slider":
        return (f"حرّك منزلق {label}{where}." if ar
                else f"Move the {label} slider{where}.")
    if step.role == "tab":
        return f"افتح تبويب {label}{where}." if ar else f"Open the {label} tab{where}."
    if step.role in ("menuitem", "menu"):
        return (f"اختر {label} من القائمة{where}." if ar
                else f"Choose {label} from the menu{where}.")
    return f"اضغط على {label}{where}." if ar else f"Click {label}{where}."


def outcome(step: RecordedStep, language: str,
            systems: Optional[Dict[str, str]] = None) -> Optional[str]:
    """ما يراه القارئ بعد الخطوة، مما رُصد."""
    if not (step.moved and step.arrived_at):
        return None
    ar = language == "ar"
    arrived = (systems or {}).get(step.arrived_at) or step.arrived_at
    if arrived in ("النافذة", "the window"):
        return ("تظهر نافذة جديدة." if ar else "A new window opens.")
    where = q(arrived, language)
    if step.arrived_kind == "dialog":
        return f"تظهر نافذة {where}." if ar else f"The {where} dialog opens."
    return (f"تنتقل إلى نافذة {where}." if ar
            else f"The {where} window comes to the front.")


def instructions(recording: Recording,
                 systems: Optional[Dict[str, str]] = None) -> List[str]:
    """جمل الرحلة كلّها بالترتيب — البرنامج مذكورٌ عند دخوله فقط.

    اسم النظام المعدّل يحلّ محلّ اسم البرنامج في موضع ذكره فقط، لا في
    اسم عنصر يحمل الاسم نفسه.
    """
    out: List[str] = []
    previous_app: Optional[str] = None
    for step in recording.steps:
        app = step.app if step.app and step.app != previous_app else None
        previous_app = step.app or previous_app
        shown = (systems or {}).get(app) if app else None
        out.append(instruction(step, recording.language, app=shown or app))
    return out


def start_line(recording: Recording) -> Optional[str]:
    if not recording.steps:
        return None
    first = recording.steps[0].window
    if not first or first in ("النافذة", "the window"):
        return None
    ar = recording.language == "ar"
    return (f"ابدأ من نافذة {q(first, recording.language)}." if ar
            else f"Start in the {q(first, recording.language)} window.")


def result_lines(recording: Recording) -> List[str]:
    """النتيجة: الشاشة التي انتهت إليها الرحلة."""
    if not recording.steps:
        return []
    last = recording.steps[-1]
    if last.moved and last.arrived_at \
            and last.arrived_at not in ("النافذة", "the window"):
        ar = recording.language == "ar"
        return [f"تصل إلى {q(last.arrived_at, recording.language)}." if ar
                else f"You arrive at {q(last.arrived_at, recording.language)}."]
    return []


def description(recording: Recording, count: Optional[int] = None) -> str:
    n = len(recording.steps) if count is None else count
    if recording.language == "ar":
        return (f"سُجِّل هذا الإجراء من تنفيذ فعلي على الجهاز ويتكوّن من {steps_ar(n)}. "
                "الرقم الظاهر على كل صورة يطابق رقم الخطوة.")
    noun = "step" if n == 1 else "steps"
    return (f"Recorded from a real run on the computer: {n} {noun}. "
            "The number on each picture is the number of its step.")


def steps_ar(n: int) -> str:
    if n == 0:
        return "لا خطوات"
    if n == 1:
        return "خطوة واحدة"
    if n == 2:
        return "خطوتين"
    return f"{n} خطوات" if 3 <= n <= 10 else f"{n} خطوة"
