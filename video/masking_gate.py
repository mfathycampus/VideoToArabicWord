"""بوابة التمويه الصلبة: فحص OCR أخير على اللقطة النهائية قبل أي مخرج.

أمر محمد 2026-12-28 (معايير مكتوبة قبل الكود): التمويه كان يطمس مرة
واحدة ولا يعيد قراءة النتيجة، فتسرب «Instructor: Test Person» عند
00:25 و«ID: 1000000000» عند 00:53 في Q10 على v1.30.33، وبقي
«سات» في ``ocr_text`` بمجلد العميل (B1). البوابة هنا خط الدفاع
الأخير داخل البرنامج:

1. كل لقطة ستدخل مخرجًا تُعاد قراءتها بـOCR **بعد** التمويه، على
   بايتاتها النهائية كما سيراها العميل.
2. أي اسم/رقم هوية/بريد/هاتف حساس ما زال مقروءًا = إصلاح
   اللقطة نفسها بطمس سطر البيان وإعادة قراءتها؛ فإن تعذّر
   الإصلاح حُجبت اللقطة وحدها وبقي باقي المخرج (2027-01-01:
   منع المخرج كله خسارة للعميل بلا مكسب خصوصية).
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
    "secret": "قيمة سرية/بيانات ترخيص ما زالت ظاهرة بعد التمويه",
    "username": "اسم مستخدم ما زال ظاهرًا بعد التمويه",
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
    # المركّبة أولًا: «Instructor Name: Test Person» كان يفلت لأن
    # «instructor» وحدها التقطت «Name» قيمةً ثم رُفضت كغير اسم.
    "instructor name", "teacher name", "student name", "employee name",
    "presenter name", "lecturer name", "trainer name", "staff name",
    "instructor", "teacher", "student", "presenter", "lecturer",
    "speaker", "host", "participant", "author", "trainer", "tutor",
    "principal", "supervisor", "evaluator", "employee", "user name",
    "full name", "name", "owner", "reviewer", "approver", "observer",
    "submitted by", "signed by", "created by", "current user",
)
_EN_LABELLED_NAME = re.compile(
    r"\b(?:" + "|".join(
        re.escape(x) for x in sorted(_EN_NAME_LABELS, key=len,
                                     reverse=True)) + r")"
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
#: قيمة سرية/ترخيص موسومة في النص وحده (مسار الكلمات يلتقطها بـ
#: ``find_sensitive_boxes``، ومسار النص — تنقية ``ocr_text`` وفحص
#: نصوص سجّلني Q2 — كان يفلتها): كلمة مرور/مفتاح/كود تفعيل + قيمة.
#: «License: MIT» و«Password: Required» حقول/رخص مفتوحة لا أسرار.
_SECRET_LABELLED = re.compile(
    r"(?:\b(?:password|passcode|api[-_ ]?key|access[-_ ]?token|"
    r"secret(?:[-_ ]?key)?|license[-_ ]?key|activation[-_ ]?code|"
    r"verification[-_ ]?code|one[- ]?time[-_ ]?(?:code|password)|otp)\b"
    r"|كلمة\s*(?:المرور|السر)|كود\s*(?:التفعيل|التحقق|الدخول)|"
    r"مفتاح\s*(?:الترخيص|التفعيل|الوصول)|رمز\s*(?:التحقق|الدخول))"
    r"\s*[:：=]\s*(?P<value>[^\s]{4,})", re.I)
_NOT_SECRET_VALUE = {
    "required", "optional", "none", "unknown", "enter", "your",
    "here", "field", "mit", "apache", "gpl", "free", "trial",
    "then", "click", "press", "the", "this", "that", "sent",
    "مطلوب", "اختياري", "أدخل", "هنا", "الذي", "التي", "المرسل",
    "الخاص", "ثم", "واضغط", "اضغط",
}
#: كود ترخيص مجمّع عارٍ: ‏XXXX-XXXX-XXXX بحروف وأرقام معًا.
#: تاريخ/رقم مقرر لا يطابقه؛ ثلاث مجموعات رباعية شرط.
_GROUPED_CODE = re.compile(
    r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])"
    r"[A-Z0-9]{4}(?:-[A-Z0-9]{4}){2,}\b")
#: اسم مستخدم موسوم: قيمة واحدة ولو صغيرة الحروف/بها أرقام.
_USERNAME_LABELLED = re.compile(
    r"(?:\b(?:username|user[-_ ]?id|login[-_ ]?id)\b|اسم\s+المستخدم)"
    r"\s*[:：=]\s*(?P<value>[\w.@-]{3,})", re.I)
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


def _rows_by_geometry(words: List[dict]) -> List[dict]:
    """يعيد ترقيم أسطر الكلمات بمواضعها الرأسية قبل فحص المجموعات.

    ``find_sensitive_boxes`` يجمّع الأرقام المتتالية داخل «سطر» واحد:
    صفوف حاسبة منفصلة (789/456/123 في ثلاثة صفوف) بمعرّف سطر واحد
    خاطئ صارت «هوية مجمّعة» من 9 خانات فحُجبت لقطة نظيفة. الهوية
    المجمّعة تسكن سطرًا بصريًا واحدًا؛ فالتجميع بالهندسة (مركز رأسي
    متقارب) هو المعيار، ومعرّف OCR وحده لا يُصدَّق إن خالف المواضع.
    كلمات بلا مواضع رقمية تبقى كما هي.
    """
    try:
        items = sorted(
            words,
            key=lambda w: (float(w["top"]) + float(w["height"]) / 2,
                           float(w["left"])))
    except (KeyError, TypeError, ValueError):
        return words
    row_of: dict = {}
    centres: List[float] = []
    for word in items:
        centre = float(word["top"]) + float(word["height"]) / 2
        tolerance = max(8.0, 0.6 * float(word["height"]))
        if centres and abs(centre - centres[-1]) <= tolerance:
            row_of[id(word)] = len(centres) - 1
        else:
            centres.append(centre)
            row_of[id(word)] = len(centres) - 1
    # ترتيب OCR الأصلي داخل الصف يبقى (عربي RTL)؛ يتغيّر معرّف
    # السطر وحده ليوافق المواضع.
    return [{**word, "line": (0, 0, row_of[id(word)])} for word in words]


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
    for match in _SECRET_LABELLED.finditer(haystack):
        value = match.group("value").strip(".,:;()[]{}<>\"'")
        if value.lower() not in _NOT_SECRET_VALUE and not set(
                value) <= set("*•·xX"):
            add("secret")
            break
    if _GROUPED_CODE.search(haystack):
        add("secret")
    for match in _USERNAME_LABELLED.finditer(haystack):
        if match.group("value").lower() not in _NOT_SECRET_VALUE:
            add("username")
            break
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

            _boxes, counts, _tokens = find_sensitive_boxes(
                _rows_by_geometry(list(words)))
            for kind in counts:
                if kind in ("id_row", "grouped_id", "labelled_value",
                            "otp"):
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
    # سطر) اسمًا فحجب مخرجات نظيفة في CI ubuntu (10 أخطاء) —
    # البوابة تمنع المخرج كله فلا تحتمل هذا الاتساع.
    # looks_like_person_name يشترط اسمًا أول معروفًا أو سلسلة
    # عربية أو سطر اسم حقيقيًا (نقل إصلاح PR #139).
    try:
        from video.redact import looks_like_person_name

        lines = body.splitlines()
        if word_text:
            lines.append(word_text)
        if any(looks_like_person_name(line) for line in lines
               if line.strip()):
            add("person_name")
    except Exception:                           # noqa: BLE001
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


def _proven_scanned(frame) -> bool:
    """لقطة ثبت فحصها وتمويهها بخوارزمية اليوم ولم تُحجب لسبب آخر."""
    from config.schemas import REDACTION_ALGORITHM_VERSION

    return bool(
        (getattr(frame, "privacy_scanned", False)
         or getattr(frame, "redacted", False))
        and getattr(frame, "redaction_algorithm", "")
        == REDACTION_ALGORITHM_VERSION
        and not getattr(frame, "sensitive", None)
        and not getattr(frame, "redaction_failed", False)
        and not getattr(frame, "ocr_inconclusive", False))


class GateResult(int):
    """عدد المفحوصة + المحجوبة وحدها والمُصلحة بإعادة الطمس."""

    withheld: list
    repaired: list
    withheld_reasons: dict

    def __new__(cls, checked: int = 0, withheld=None, repaired=None,
                withheld_reasons=None):
        obj = super().__new__(cls, checked)
        obj.withheld = list(withheld or [])
        obj.repaired = list(repaired or [])
        obj.withheld_reasons = dict(withheld_reasons or {})
        return obj

    @property
    def checked(self) -> int:
        return int(self)


def _sensitive_row_boxes(words) -> list:
    """صناديق أسطر بصرية تحمل بيانًا حساسًا، لطمسها وإعادة القراءة."""
    if not words:
        return []
    rows: dict = {}
    for word in _rows_by_geometry(list(words)):
        try:
            left, top = float(word["left"]), float(word["top"])
            width, height = float(word["width"]), float(word["height"])
        except (KeyError, TypeError, ValueError):
            continue
        if width <= 0 or height <= 0:
            continue
        rows.setdefault(word.get("line"), []).append(
            (left, top, width, height, str(word.get("text", ""))))
    boxes = []
    for items in rows.values():
        row_text = " ".join(item[4] for item in items)
        # سطر بلا كشف نصي وحده قد يحمل هوية مجمّعة بمواضعها.
        row_words = [{"text": t, "left": lf, "top": tp, "width": w,
                      "height": h, "line": (0, 0, 0)}
                     for lf, tp, w, h, t in items]
        if not scan_final_text(row_text, row_words):
            continue
        left = min(i[0] for i in items); top = min(i[1] for i in items)
        right = max(i[0] + i[2] for i in items)
        bottom = max(i[1] + i[3] for i in items)
        boxes.append({"left": left, "top": top,
                      "width": right - left, "height": bottom - top})
    return boxes


def _repair_frame(path: Path, words, reader) -> bool:
    """يطمس سطر البيان الحساس ثم يعيد OCR؛ True فقط إن صارت نظيفة."""
    boxes = _sensitive_row_boxes(words)
    if not boxes:
        return False
    try:
        from video.redact import blur_boxes
        if not blur_boxes(path, boxes, pad=6):
            return False
        result = reader(path)
    except Exception:  # noqa: BLE001 - فشل الإصلاح يحجب اللقطة وحدها
        logger.warning("بوابة التمويه: تعذّر إصلاح لقطة %s.", path.name)
        return False
    if getattr(result, "failed", False):
        return False
    text, new_words = result
    return not scan_final_text(str(text), new_words)


def verify_final_frames(frames: Sequence, images_dir: Path, *,
                        ocr_fn: Optional[Callable] = None,
                        cancel_check: Optional[Callable[[], None]] = None,
                        strict_missing: bool = True,
                        known_readings: Optional[dict] = None,
                        proven_ok_without_ocr: bool = False,
                        on_unreadable: str = "withhold"
                        ) -> GateResult:
    """يعيد قراءة كل لقطة خارجة بعد تمويهها ويصلح التسريب موضعه.

    ``frames`` لقطات ستدخل مخرجًا فعلًا. لقطة بها بيان باقٍ تُطمس
    أسطرها الحساسة وتُعاد قراءتها؛ فإن بقيت مشتبهة حُجبت وحدها
    في ``GateResult.withheld`` مع سببها، ولا يسقط باقي المخرج.

    ``known_readings``: ``{filename: (digest, text, words)}`` ما بقي
    مقروءًا من قراءة OCR هذه الجولة بعد استبعاد الكلمات المغطاة
    كليًا بصناديق الطمس الإزالي، وبصمة البايتات النهائية؛ فحصه
    بالكاشف نفسه هو فحص اللقطة النهائية، وإعادة OCR على كل لقطة
    تضاعف العدّ والزمن بلا دليل جديد (CI ‏PR #140). تغيّر البصمة
    عن المسجلة يبطل القراءة فيُعاد OCR.

    ``proven_ok_without_ocr`` (باب بناء الخطة وحده): محرّك OCR غير
    مثبّت أصلًا ولقطة مثبتة الفحص والتمويه بخوارزمية اليوم لا
    تُحجب كلها لفشل قراءة مستحيلة؛ يُفحص ``ocr_text`` المحفوظ
    بالكاشف نفسه ولا تُختم ببصمة البوابة، فتُعاد قراءتها متى
    توفّر المحرّك. لقطة غير مثبتة تبقى fail-closed كما كانت.
    """
    from core.exceptions import MaskingGateError

    reader = ocr_fn
    engine_unavailable = False
    if reader is None:
        from video.ocr import extract_text_and_words, is_available

        reader = extract_text_and_words
        engine_unavailable = proven_ok_without_ocr and not is_available()
        if engine_unavailable:
            logger.warning(
                "بوابة التمويه: Tesseract غير مثبّت — اللقطات المثبتة "
                "الفحص والتمويه تُفحص بنصها المحفوظ ولا تُختم، وغير "
                "المثبتة تبقى ممنوعة.")
    checked = 0
    withheld: list = []
    repaired: list = []
    withheld_reasons: dict = {}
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
            logger.warning(
                "بوابة التمويه: اللقطة %s عند %s غير موجودة — "
                "حُجبت وحدها عن المخرج.", path.name, stamp_label)
            withheld.append(frame)
            withheld_reasons[id(frame)] = "missing"
            continue
        digest = _stamp(path)
        if getattr(frame, "gate_checksum", "") == digest:
            continue
        known = (known_readings or {}).get(path.name)
        stamp_gate = True
        if known is not None and known[0] == digest:
            # قراءة هذه الجولة على البايتات النهائية نفسها.
            text, words = known[1], known[2]
        elif engine_unavailable and _proven_scanned(frame):
            text, words = getattr(frame, "ocr_text", "") or "", []
            stamp_gate = False   # لا ختم بلا قراءة صورة فعلية
        else:
            result = reader(path)
            if getattr(result, "failed", False):
                if on_unreadable == "raise":
                    raise MaskingGateError(
                        f"بوابة التمويه: {KIND_AR['ocr_failed']} — "
                        f"اللقطة {path.name} عند {stamp_label}. مُنع "
                        "خروج المخرج حتى يُتحقق منها؛ أعد المعالجة "
                        "على الملف نفسه.")
                # تعذّر القراءة ليس تسريبًا مثبتًا: اللقطة وحدها
                # تُحجب fail-closed ولا يسقط المخرج كله (PR #139).
                logger.warning(
                    "بوابة التمويه: تعذّرت إعادة قراءة %s عند %s — "
                    "حُجبت وحدها عن المخرج.", path.name, stamp_label)
                withheld.append(frame)
                withheld_reasons[id(frame)] = "ocr_failed"
                continue
            text, words = result
        hits = scan_final_text(str(text), words)
        checked += 1
        if hits:
            kinds = ", ".join(hit.kind for hit in hits)
            # إصلاح اللقطة نفسها أولًا: طمس سطر البيان وإعادة OCR
            # على البايتات الجديدة. بلا كلمات بمواضع (نص محفوظ فقط)
            # لا موضع معروفًا للطمس، فتُحجب اللقطة وحدها.
            if words and not engine_unavailable and _repair_frame(
                    path, words, reader):
                digest = _stamp(path)
                repaired.append(frame)
                logger.info(
                    "بوابة التمويه: أُصلحت لقطة %s عند %s (%s) "
                    "بطمس سطر البيان وإعادة قراءتها نظيفة.",
                    path.name, stamp_label, kinds)
            else:
                logger.warning(
                    "بوابة التمويه: حُجبت لقطة %s عند %s وحدها "
                    "(%s) وبقي باقي المخرج.",
                    path.name, stamp_label, kinds)
                withheld.append(frame)
                withheld_reasons[id(frame)] = kinds
                continue
        if stamp_gate:
            frame.gate_checksum = digest
    return GateResult(checked, withheld, repaired, withheld_reasons)
