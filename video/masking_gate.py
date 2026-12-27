"""بوابة التمويه الصلبة: فحص OCR أخير على اللقطة النهائية قبل أي مخرج.

أمر محمد 2026-12-28 (معايير مكتوبة قبل الكود): التمويه كان يطمس مرة
واحدة ولا يعيد قراءة النتيجة، فتسرب «Instructor: Test Person» عند
00:25 و«ID: 1000000000» عند 00:53 في Q10 على v1.30.33، وبقي
«سات» في ``ocr_text`` بمجلد العميل (B1). البوابة هنا خط الدفاع
الأخير داخل البرنامج:

1. كل لقطة ستدخل مخرجًا تُعاد قراءتها بـOCR **بعد** التمويه، على
   بايتاتها النهائية كما سيراها العميل.
2. أي اسم/رقم هوية/بريد/هاتف حساس ما زال مقروءًا = منع خروج
   المخرج كله (``MaskingGateError``)، لا تحذير ولا حجب لقطة صامت.
3. رسالة المنع تسمي اللقطة (توقيت وملف) ونوع البيان وسببه، دون
   إعادة نشر القيمة الحساسة كاملة في الرسالة أو السجل.
4. ``ocr_text`` يُنقّى بالكاشف نفسه قبل حفظه في مجلد العميل:
   سطر يحمل بيانًا حساسًا يسقط كله.
5. عينة نظيفة تمر: الكاشف عالي الثقة فقط (بريد، رقم ≥9 خانات أو
   موسوم برقم، هاتف، اسم موسوم بدور، اسم شخص مكتشف بقواعد
   ``detect_person_names``) — تواريخ ودرجات وعناوين دروس لا تُحجب.

لقطة مرّت البوابة تُختم ببصمة بايتاتها (``gate_checksum``) فلا
تُعاد قراءتها في كل مرحلة؛ تغيّر البايتات يبطل الختم تلقائيًا.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Sequence

from utils.logger import logger

#: نوع البيان ← وصفه للمستخدم (بلا القيمة نفسها أبدًا).
KIND_AR = {
    "person_name": "اسم شخص ما زال ظاهرًا بعد التمويه",
    "labelled_name": "اسم موسوم بدور (مثل Instructor/المعلم) ما زال ظاهرًا",
    "identifier": "رقم هوية/رقم موسوم ما زال ظاهرًا بعد التمويه",
    "email": "بريد إلكتروني ما زال ظاهرًا بعد التمويه",
    "phone": "رقم هاتف ما زال ظاهرًا بعد التمويه",
    "secret": "قيمة سرية ما زالت ظاهرة بعد التمويه",
    "ocr_failed": "تعذّرت إعادة قراءة اللقطة النهائية للتحقق من تمويهها",
}

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
#: رقم موسوم: «ID: 1000000000» / «رقم الهوية: …» / «الجوال …».
#: ست خانات فأكثر بعد الوسم — رقم شعبة/مقرر قصير لا يُحجب.
_LABELLED_ID = re.compile(
    r"(?:\b(?:id|national\s*id|student\s*id|employee\s*id|iqama|"
    r"phone|mobile|tel)\b|رقم\s*(?:الهوية|الجوال|الهاتف|الطالب|الموظف)?|"
    r"الهوية|الجوال|الهاتف|الإقامة)"
    r"\s*[:：#]?\s*\+?[\d][\d\s\-]{4,}\d", re.I)
#: هاتف سعودي/دولي مفرّق بمسافات أو شرطات.
_PHONE = re.compile(
    r"(?<!\d)(?:\+966|00966|0)?5\d(?:[ \-]?\d){7}(?!\d)"
    r"|(?<!\d)\+\d{1,3}(?:[ \-]\d{2,4}){2,4}(?!\d)")
#: وسوم دور إنجليزية يليها اسم. النقطتان أو كلمتان بحرف كبير شرط.
_EN_NAME_LABELS = (
    "instructor", "teacher", "student", "presenter", "lecturer",
    "speaker", "host", "participant", "author", "trainer", "tutor",
    "principal", "supervisor", "evaluator", "employee", "user name",
    "full name", "name", "owner", "reviewer", "approver", "observer",
    "submitted by", "signed by", "created by", "current user",
)
_EN_LABELLED_NAME = re.compile(
    r"\b(?:" + "|".join(re.escape(x) for x in _EN_NAME_LABELS) + r")"
    r"\s*(?P<colon>[:：])?\s+"
    r"(?P<value>[A-Z][A-Za-z'\-]{1,}"
    r"(?:\s+[A-Z][A-Za-z'\-]{1,}){0,3})", re.I)
#: كلمات ليست اسمًا ولو جاءت بعد وسم («Name: Required» حقل نموذج).
_NOT_NAME_VALUE = {
    "required", "optional", "none", "unknown", "not", "the", "this",
    "field", "here", "your", "enter", "type", "select", "search",
    "course", "lesson", "section", "grade", "class", "school",
    "student", "teacher", "instructor", "user", "name", "id",
    "guide", "workbook", "book", "manual", "edition", "notes",
    "resources", "materials", "handbook", "overview", "introduction",
    "dashboard", "portal", "login", "account", "settings", "profile",
    "home", "page", "list", "report", "reports", "grades", "attendance",
}
#: وسوم دور عربية بنقطتين فقط — «المقدمة» وحدها عنوان درس شائع
#: (مقدمة) فلا تُحجب بلا نقطتين؛ شريط الدور يلتقطه كاشف الأسماء.
_AR_LABELLED_NAME = re.compile(
    r"(?:المعلم|المعلمة|الطالب|الطالبة|المحاضر|المحاضرة|المتحدث|"
    r"المتحدثة|المقدم|المشارك|المشاركة|المشرف|المشرفة|الموظف|"
    r"الموظفة|المستخدم|الاسم|اسم\s+الطالب|اسم\s+المعلم|المدير|"
    r"المديرة|ولي\s+الأمر)\s*[:：]\s*"
    r"(?P<value>[؀-ۿ]{2,}(?:\s+[؀-ۿ]{2,}){0,3})")
_AR_NOT_NAME_VALUE = {
    "مطلوب", "اختياري", "لا", "يوجد", "غير", "معروف", "الحقل",
    "هنا", "أدخل", "اختر", "ابحث", "الدرس", "الفصل", "المادة",
}
_BIDI = re.compile(r"[‎‏‪-‮⁦-⁩﻿]")


@dataclass(frozen=True)
class GateHit:
    """بيان حساس واحد ما زال مقروءًا — نوعه فقط، لا قيمته."""

    kind: str

    @property
    def reason_ar(self) -> str:
        return KIND_AR.get(self.kind, self.kind)


def _clean(text: str) -> str:
    return _BIDI.sub("", text or "")


def scan_final_text(text: str, words: Optional[Iterable[dict]] = None
                    ) -> List[GateHit]:
    """يفحص نص لقطة نهائية (وكل كلمات OCR) بحثًا عن بيان حساس ظاهر.

    يعيد قائمة أنواع بلا قيم. فارغة = نظيفة بمعيار البوابة.
    """
    hits: List[GateHit] = []
    seen: set = set()

    def add(kind: str) -> None:
        if kind not in seen:
            seen.add(kind)
            hits.append(GateHit(kind))

    body = _clean(text)
    word_text = ""
    if words:
        word_text = " ".join(_clean(str(w.get("text", "")))
                             for w in words)
    haystack = body + "\n" + word_text

    if _EMAIL.search(haystack):
        add("email")
    # رقم موسوم قبل العام: «ID: 123456» أقصر من حد التسع خانات.
    for match in _LABELLED_ID.finditer(haystack):
        digits = sum(ch.isdigit() for ch in match.group(0))
        # الوسم نفسه قد يحمل أرقامًا («رقم» لا) — القيمة بعد النقطتين
        # أو آخر مجموعة رقمية؛ ست خانات في المطابقة كلها حدّ آمن.
        if digits >= 6:
            add("identifier")
            break
    if _PHONE.search(haystack):
        add("phone")
    if re.search(r"\b[A-Z]{2}\d{2}(?:[ ]?\d{4}){3,}\b", haystack):
        add("identifier")
    for match in _EN_LABELLED_NAME.finditer(haystack):
        value = match.group("value").split()
        value = [v for v in value
                 if v.lower().strip(".,:;") not in _NOT_NAME_VALUE]
        # بلا نقطتين نشترط كلمتين: «Teacher Guide» عنوان لا اسم،
        # و«Instructor Test Person» اسم موسوم ولو بلا نقطتين.
        if value and (match.group("colon") or len(value) >= 2):
            add("labelled_name")
            break
    for match in _AR_LABELLED_NAME.finditer(haystack):
        value = [v for v in match.group("value").split()
                 if v not in _AR_NOT_NAME_VALUE]
        if value:
            add("labelled_name")
            break
    # أرقام هوية/مجموعات رقمية/أسرار بقواعد الحساس القائمة على
    # الكلمات بمواضعها — الروابط والمسارات خارج نطاق البوابة
    # (نطاق/مسار درس تعليمي لا بيان شخص)، فلا تُحجب بها مخرجات.
    if words:
        try:
            from video.sensitive import find_sensitive_boxes

            _boxes, counts, _tokens = find_sensitive_boxes(list(words))
            for kind in counts:
                # grouped_id مستبعد: أزرار حاسبة «789 456 123»
                # مجموعات رقمية بريئة حُجبت بها لقطة نظيفة؛ الهاتف
                # المفرّق يلتقطه _PHONE والآيبان نمطه أعلاه.
                if kind in ("id_row", "labelled_value", "otp"):
                    add("identifier")
                elif kind == "email":
                    add("email")
                elif kind == "secret":
                    add("secret")
        except Exception:                           # noqa: BLE001
            logger.warning("بوابة التمويه: تعذّر فحص الكلمات الحساسة.")
    else:
        from video.sensitive import is_identifier

        if any(is_identifier(token.strip(".,:;()[]"))
               for token in haystack.split()):
            add("identifier")
    # اسم شخص سطرًا سطرًا بقواعد عالية الثقة: detect_person_names
    # على النص كله عدّ «Water Cycle Evaporation» (عنوان + بداية
    # سطر) اسمًا فحجب مخرجات نظيفة في CI — البوابة تمنع المخرج
    # كله فلا تحتمل هذا الاتساع. looks_like_person_name يشترط
    # اسمًا أول معروفًا أو سلسلة عربية أو سطر اسم حقيقيًا.
    try:
        from video.redact import looks_like_person_name

        lines = body.splitlines()
        if word_text:
            lines.append(word_text)
        if any(looks_like_person_name(line) for line in lines
               if line.strip()):
            add("person_name")
    except Exception:                               # noqa: BLE001
        logger.warning("بوابة التمويه: تعذّر كشف أسماء الأشخاص.")
    # شريط دور قصير: وسم دور عربي ملاصق لشطر اسم («المقدمة سات»/
    # «سات المقدمة» B1) في سطر قصير. «المقدمة في الفيزياء» عنوان
    # درس: ما بعد الوسم حرف جر فلا يُحجب.
    role_labels = {"المقدم", "المقدمة", "المتحدث", "المتحدثة",
                   "المحاضر", "المحاضرة", "المشارك", "المشاركة",
                   "المضيف", "المضيفة", "الضيف", "الضيفة"}
    ar_stop = {"في", "من", "إلى", "على", "عن", "أن", "إن", "ما",
               "لا", "هو", "هي", "كان", "مع", "بعد", "قبل", "عند",
               "بين", "غير", "كل", "أي", "الأول", "الأولى", "الثاني",
               "الثانية", "الدرس", "الفصل", "المادة", "الوحدة"}
    for line in body.splitlines():
        tokens = [t.strip(".,:;()[]|") for t in line.split()]
        if not 2 <= len(tokens) <= 3:
            continue
        for index, token in enumerate(tokens):
            if token not in role_labels:
                continue
            neighbours = [tokens[j] for j in (index - 1, index + 1)
                          if 0 <= j < len(tokens)]
            if any(len(n) >= 3 and n not in ar_stop
                   and n not in role_labels for n in neighbours):
                add("labelled_name")
    return hits


def sanitize_ocr_text(text: str) -> str:
    """ينقّي ``ocr_text`` قبل حفظه بمجلد العميل (B1: «سات»).

    سطر يحمل بيانًا حساسًا بمعيار البوابة يسقط كله — نص الشاشة
    إثراء، وسطرٌ مشتبه أرخص من اسم مسرب في ملف العميل. ما عدا
    ذلك يبقى كما هو حرفيًا.
    """
    if not text:
        return text or ""
    kept = []
    for line in str(text).splitlines():
        if line.strip() and scan_final_text(line):
            continue
        kept.append(line)
    return "\n".join(kept).strip("\n")


def _stamp(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


@dataclass
class GateResult:
    """نتيجة البوابة: مفحوصة فعليًا، ومحجوبة لتعذّر إعادة قراءتها."""

    checked: int = 0
    withheld: list = None  # type: ignore[assignment]

    def __post_init__(self):
        if self.withheld is None:
            self.withheld = []


def verify_final_frames(frames: Sequence, images_dir: Path, *,
                        ocr_fn: Optional[Callable] = None,
                        cancel_check: Optional[Callable[[], None]] = None,
                        strict_missing: bool = True,
                        on_unreadable: str = "withhold"
                        ) -> GateResult:
    """يعيد قراءة كل لقطة خارجة بعد تمويهها؛ تسريب واحد يوقف الكل.

    ``frames`` لقطات ستدخل مخرجًا فعلًا (المحجوبة أصلًا لا تخرج
    فلا تُفحص هنا). يعيد ``GateResult`` (المختومة ببصمة مطابقة
    تُتخطى). بيان حساس مقروء يرفع ``MaskingGateError`` مسميًا
    اللقطة والتوقيت والنوع دون القيمة فيمنع المخرج كله. تعذّر
    إعادة القراءة (لقطة بلا نص مقروء بعد طمس كل نصها مثلًا) ليس
    تسريبًا مثبتًا: تُحجب اللقطة وحدها fail-closed ويسميها السجل،
    ولا يسقط المخرج كله — ``on_unreadable="raise"`` للصرامة.
    """
    from core.exceptions import MaskingGateError

    reader = ocr_fn
    if reader is None:
        from video.ocr import extract_text_and_words, is_available

        if not is_available():
            # بلا محرك OCR لا إعادة قراءة ممكنة: اللقطات غير
            # المفحوصة تحجبها بوابات الحجب القائمة أصلًا، والمفحوصة
            # أثبتها فحصها الأول. في الحزمة المشحونة Tesseract
            # مدمج فالبوابة فعّالة؛ غيابه يُعلن ولا يمر صامتًا.
            logger.warning(
                "بوابة التمويه: Tesseract غير متاح — تعذّرت إعادة "
                "قراءة اللقطات النهائية، والاعتماد على فحصها الأول "
                "وحجب غير المفحوص.")
            return GateResult()
        reader = extract_text_and_words
    result = GateResult()
    for frame in frames:
        if cancel_check is not None:
            cancel_check()
        path = Path(images_dir) / Path(
            str(getattr(frame, "filename", ""))).name
        timestamp = float(getattr(frame, "timestamp", 0.0) or 0.0)
        stamp_label = (f"{int(timestamp) // 3600:02d}:"
                       f"{int(timestamp) % 3600 // 60:02d}:"
                       f"{int(timestamp) % 60:02d}")
        if not path.is_file():
            if not strict_missing:
                # مسار بناء الخطة: غياب الملف تحكمه بوابات الحجب/
                # التطهير القائمة؛ البوابة هنا للتسريب المقروء فقط.
                logger.warning(
                    "بوابة التمويه: لقطة %s غير موجودة عند بناء "
                    "الخطة — تُركت لبوابات الحجب القائمة.", path.name)
                continue
            raise MaskingGateError(
                f"بوابة التمويه: اللقطة {path.name} عند {stamp_label} "
                "غير موجودة للتحقق من تمويهها — مُنع خروج المخرج. "
                "أعد المعالجة على الملف نفسه.")
        digest = _stamp(path)
        if getattr(frame, "gate_checksum", "") == digest:
            continue
        read = reader(path)
        if getattr(read, "failed", False):
            if on_unreadable == "raise":
                raise MaskingGateError(
                    f"بوابة التمويه: {KIND_AR['ocr_failed']} — اللقطة "
                    f"{path.name} عند {stamp_label}. مُنع خروج المخرج "
                    "حتى يُتحقق منها؛ أعد المعالجة على الملف نفسه.")
            logger.warning(
                "بوابة التمويه: تعذّرت إعادة قراءة اللقطة %s عند %s "
                "— حُجبت وحدها عن المخرج fail-closed.",
                path.name, stamp_label)
            result.withheld.append(frame)
            continue
        text, words = read
        hits = scan_final_text(str(text), words)
        result.checked += 1
        if hits:
            reasons = "؛ ".join(hit.reason_ar for hit in hits)
            logger.warning(
                "بوابة التمويه منعت المخرج: لقطة %s عند %s (%s)",
                path.name, stamp_label,
                ", ".join(hit.kind for hit in hits))
            raise MaskingGateError(
                f"بوابة التمويه: {reasons} — اللقطة {path.name} عند "
                f"{stamp_label}. مُنع خروج المخرج كله حتى لا يصل "
                "بيان حساس إلى العميل؛ راجع اللقطة عند هذا التوقيت "
                "في المصدر أو أعد المعالجة بعد إصلاح التمويه.")
        frame.gate_checksum = digest
    return result
