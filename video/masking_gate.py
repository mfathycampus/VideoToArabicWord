"""بوابة التمويه الصلبة: فحص OCR أخير على اللقطة النهائية قبل أي مخرج.

أمر محمد 2026-12-28 (معايير مكتوبة قبل الكود): التمويه كان يطمس مرة
واحدة ولا يعيد قراءة النتيجة، فتسرب «Instructor: Test Person» عند
00:25 و«ID: 1000000000» عند 00:53 في Q10 على v1.30.33، وبقي
«سات» في ``ocr_text`` بمجلد العميل (B1). البوابة هنا خط الدفاع
الأخير داخل البرنامج:

1. كل لقطة ستدخل مخرجًا تُعاد قراءتها بـOCR **بعد** التمويه، على
   بايتاتها النهائية كما سيراها العميل.
2. أي اسم/رقم هوية/بريد/هاتف حساس ما زال مقروءًا: تُعاد
   تمويه اللقطة أقوى تلقائيًا ثم تُعاد قراءتها ويُتحقق منها
   (D-476، بعد إنذار مسطرة Canva الكاذب ومنع المخرج كله
   E8003)؛ إن بقي التسريب حُجبت اللقطة وحدها fail-closed ومرّ
   باقي المخرج — لا تسريب أبدًا ولا خسارة معالجة كاملة.
   الصرامة القديمة (منع الكل) متاحة ``on_hit="raise"`` صراحة.
3. سبب الحجب يسمي اللقطة (توقيت وملف) ونوع البيان، دون إعادة
   نشر القيمة الحساسة كاملة في الرسالة أو السجل.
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
    "missing_frame": "ملف اللقطة غير موجود للتحقق من تمويهها",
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


#: تشغيل رقمي متصل بمسافات داخل مقطع بصري واحد.
_NUMERIC_RUN = re.compile(r"(?<!\d)\d+(?:[ \t]+\d+){3,}(?!\d)")
#: وسم هوية/هاتف قبل التشغيل يلغي استبعاد المسطرة.
_RULER_LABEL_GUARD = re.compile(
    r"(?:\b(?:id|phone|mobile|tel)\b|رقم|الهوية|الجوال|الهاتف|الإقامة)"
    r"[^\d]{0,12}$", re.I)


def _strip_ruler_runs(segment: str) -> str:
    """يحذف تشغيل مسطرة/محور من مقطع الفحص وحده (D-476).

    مسطرة أفقية ممتدة «0 100 ... 900» في صفها البصري نفسه تطابق
    ``_PHONE`` عند «500 600 700» رغم نظافتها؛ أربع وسوم قصيرة
    فأكثر بخطوة ثابتة ≥10 وبلا صفر بادئ ليست هاتفًا/هوية، وما
    حولها في المقطع يبقى خاضعًا لكل الكواشف فلا يختبئ رقم
    حقيقي ملاصق خلف الاستبعاد. قيمة موسومة لا تُستبعد أبدًا.
    """

    def replace(match: "re.Match") -> str:
        if _RULER_LABEL_GUARD.search(
                segment[max(0, match.start() - 32):match.start()]):
            return match.group(0)
        tokens = match.group(0).split()
        removed = [False] * len(tokens)
        index = 0
        while index < len(tokens):
            run = tokens[index:]
            if len(run) < 4 or any(
                    len(token) > 4
                    or (len(token) > 1 and token.startswith("0"))
                    for token in run[:4]):
                index += 1
                continue
            # أول رمز غير صالح يقطع التشغيل؛ ما قبله وحده يُحكم.
            length = 0
            for token in run:
                if len(token) > 4 or (len(token) > 1
                                       and token.startswith("0")):
                    break
                length += 1
            values = [int(token) for token in run[:length]]
            if length < 4:
                index += 1
                continue
            step = values[1] - values[0]
            ap_len = 1
            while ap_len < length and abs(step) >= 10 and \
                    values[ap_len] - values[ap_len - 1] == step:
                ap_len += 1
            if ap_len >= 4 and abs(step) >= 10:
                for offset in range(ap_len):
                    removed[index + offset] = True
                index += ap_len
            else:
                index += 1
        if not any(removed):
            return match.group(0)
        return " ".join(" " if gone else token
                        for token, gone in zip(tokens, removed))

    return _NUMERIC_RUN.sub(replace, segment)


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
    word_list = list(words) if words else []
    # مقاطع بصرية: سطور النص وصفوف الكلمات بهندستها. الأنماط
    # الممتدة (هاتف/رقم موسوم/اسم موسوم) تُفحص داخل المقطع الواحد
    # فقط — ضم كلمات مناطق منفصلة في نص واحد صنع هاتفًا وهميًا من
    # مسطرتَي Canva الأفقية والرأسية ومنع المخرج كله (D-476).
    # الهاتف/الوسم الحقيقي يسكن صفًا بصريًا واحدًا.
    body_lines = [line for line in body.splitlines() if line.strip()]
    row_segments: list = []
    if word_list:
        rows: dict = {}
        for word in _rows_by_geometry(word_list):
            rows.setdefault(word.get("line"), []).append(
                _clean(str(word.get("text", ""))))
        row_segments = [" ".join(row) for row in rows.values() if row]
    # صفوف الكلمات وسطور النص معًا بعد تجريد المسطرة: هاتف في
    # نص OCR وحده بلا كلمة مقابلة لا يفلت، ومسطرة مضغوطة سطرًا
    # واحدًا لا تصنع هاتفًا وهميًا (D-476).
    segments = list(dict.fromkeys(
        _strip_ruler_runs(segment)
        for segment in row_segments + body_lines))
    haystack = "\n".join(body_lines + row_segments)

    if _EMAIL.search(haystack):
        add("email")
    # رقم موسوم قبل العام: «ID: 123456» أقصر من حد التسع خانات.
    for segment in segments:
        labelled = [m for m in _LABELLED_ID.finditer(segment)
                    if sum(ch.isdigit() for ch in m.group(0)) >= 6]
        if labelled:
            add("identifier")
            break
    if any(_PHONE.search(segment) for segment in segments):
        add("phone")
    if any(re.search(r"\b[A-Z]{2}\d{2}(?:[ ]?\d{4}){3,}\b", segment)
           for segment in segments):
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
    for match in (m for seg in segments
                  for m in _EN_LABELLED_NAME.finditer(seg)):
        value = match.group("value").split()
        value = [v for v in value
                 if v.lower().strip(".,:;") not in _NOT_NAME_VALUE]
        # بلا نقطتين نشترط كلمتين: «Teacher Guide» عنوان لا اسم،
        # و«Instructor Test Person» اسم موسوم ولو بلا نقطتين.
        if value and (match.group("colon") or len(value) >= 2):
            add("labelled_name")
            break
    for match in (m for seg in segments
                  for m in _AR_LABELLED_NAME.finditer(seg)):
        value = [v for v in match.group("value").split()
                 if v not in _AR_NOT_NAME_VALUE]
        if value:
            add("labelled_name")
            break
    # أرقام هوية/مجموعات رقمية/أسرار بقواعد الحساس القائمة على
    # الكلمات بمواضعها — الروابط والمسارات خارج نطاق البوابة
    # (نطاق/مسار درس تعليمي لا بيان شخص)، فلا تُحجب بها مخرجات.
    if word_list:
        try:
            from video.sensitive import find_sensitive_boxes

            _boxes, counts, _tokens = find_sensitive_boxes(
                _rows_by_geometry(word_list))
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

        lines = body_lines + row_segments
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
    """عدد المفحوصة (int للمنادين القائمين) + مصير كل لقطة مشكلة.

    ``withheld`` لقطات حُجبت وحدها fail-closed (تعذّر قراءة/تسريب
    باقٍ/ملف غائب)، ``blocked`` أسبابها أنواعًا بلا قيم، و
    ``repaired`` لقطات أُعيد تمويهها أقوى وأُعيد التحقق منها فنظفت.
    ``withheld_reasons`` (PR #158) خريطة ``id(frame)`` إلى أسباب
    الحجب نصًا واحدًا، مشتقة من ``blocked`` إن لم تُمرَّر صراحة.
    """

    withheld: list
    repaired: list
    blocked: list
    withheld_reasons: dict

    def __new__(cls, checked: int = 0, withheld=None, repaired=None,
                blocked=None, withheld_reasons=None):
        obj = super().__new__(cls, checked)
        obj.withheld = list(withheld or [])
        obj.repaired = list(repaired or [])
        obj.blocked = list(blocked or [])
        if withheld_reasons is None:
            withheld_reasons = {
                id(frame): ", ".join(
                    "missing" if kind == "missing_frame" else kind
                    for kind in kinds)
                for frame, kinds in obj.blocked}
        obj.withheld_reasons = dict(withheld_reasons)
        return obj

    @property
    def checked(self) -> int:
        return int(self)


def _hit_rects(words) -> list:
    """مستطيلات الكلمات الحساسة المقروءة — مواضع فقط، بلا قيم."""
    rects: list = []
    seen: set = set()

    def add(box) -> None:
        try:
            rect = (float(box["left"]), float(box["top"]),
                    float(box["width"]), float(box["height"]))
        except (KeyError, TypeError, ValueError):
            return
        if rect[2] > 0 and rect[3] > 0 and rect not in seen:
            seen.add(rect)
            rects.append(rect)

    word_list = [w for w in (words or []) if isinstance(w, dict)]
    if not word_list:
        return rects
    try:
        from video.sensitive import find_sensitive_boxes

        boxes, _counts, _tokens = find_sensitive_boxes(
            _rows_by_geometry(word_list))
        for box in boxes:
            add(box)
    except Exception:                               # noqa: BLE001
        logger.warning("بوابة التمويه: تعذّر تحديد صناديق الإصلاح.")
    try:
        from video.redact import find_name_boxes

        name_boxes, _names = find_name_boxes(word_list)
        for box in name_boxes:
            add(box)
    except Exception:                               # noqa: BLE001
        logger.warning("بوابة التمويه: تعذّر تحديد صناديق الأسماء.")
    from video.sensitive import is_identifier

    for word in word_list:
        token = _clean(str(word.get("text", ""))).strip(".,:;()[]")
        if (is_identifier(token) or _EMAIL.search(token)
                or _PHONE.search(token) or _GROUPED_CODE.search(token)):
            add(word)
    return rects


def _paint_opaque(path: Path, rects: list, margin_scale: float) -> bool:
    """طمس معتم موسّع فوق المستطيلات — أقوى من التمويه الأول.

    يُكتب عبر بايتات كاملة فلا يبقى ملف نصف مكتوب عند فشل.
    """
    try:
        import io

        from PIL import Image, ImageDraw

        with Image.open(path) as opened:
            image = opened.convert("RGB")
        draw = ImageDraw.Draw(image)
        for left, top, width, height in rects:
            margin_x = max(14.0, height * margin_scale)
            margin_y = max(10.0, height * margin_scale * 0.7)
            draw.rectangle(
                [max(0.0, left - margin_x), max(0.0, top - margin_y),
                 min(float(image.width), left + width + margin_x),
                 min(float(image.height), top + height + margin_y)],
                fill=(0, 0, 0))
        buffer = io.BytesIO()
        if path.suffix.lower() in (".jpg", ".jpeg"):
            image.save(buffer, format="JPEG", quality=92)
        else:
            image.save(buffer, format="PNG")
        path.write_bytes(buffer.getvalue())
        return True
    except Exception:                               # noqa: BLE001
        logger.warning("بوابة التمويه: تعذّر الطمس المعتم على %s.",
                       path.name)
        return False


def _sensitive_row_boxes(words) -> list:
    """صناديق أسطر بصرية تحمل بيانًا حساسًا، لطمسها وإعادة القراءة.

    من PR #158: إصلاح احتياطي حين لا تحدد صناديق الكلمات الحساسة
    موضعًا (اسم موسوم مثلًا) — السطر البصري الحامل للبيان يُطمس
    كله. فحص السطر بالكاشف نفسه بعد إصلاح مسطرة Canva (D-476)
    فلا تُطمس مسطرة نظيفة.
    """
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
        left = min(i[0] for i in items)
        top = min(i[1] for i in items)
        right = max(i[0] + i[2] for i in items)
        bottom = max(i[1] + i[3] for i in items)
        boxes.append({"left": left, "top": top,
                      "width": right - left, "height": bottom - top})
    return boxes


def _repair_frame(path: Path, words, reader):
    """يطمس سطر البيان الحساس ثم يعيد OCR (PR #158).

    يعيد ``(نظيفة, النص, الكلمات)``؛ النظافة فقط بعد إعادة قراءة
    البايتات المطموسة نفسها وفحصها بالكاشف نفسه — أي فشل يعني
    حجب اللقطة وحدها fail-closed عند المنادي.
    """
    boxes = _sensitive_row_boxes(words)
    if not boxes:
        return False, "", []
    try:
        from video.redact import blur_boxes

        if not blur_boxes(path, boxes, pad=6):
            return False, "", []
        result = reader(path)
    except Exception:  # noqa: BLE001 - فشل الإصلاح يحجب اللقطة وحدها
        logger.warning("بوابة التمويه: تعذّر إصلاح لقطة %s.", path.name)
        return False, "", []
    if getattr(result, "failed", False):
        return False, "", []
    text, new_words = result
    return not scan_final_text(str(text), new_words), str(text), new_words


def verify_final_frames(frames: Sequence, images_dir: Path, *,
                        ocr_fn: Optional[Callable] = None,
                        cancel_check: Optional[Callable[[], None]] = None,
                        strict_missing: bool = True,
                        known_readings: Optional[dict] = None,
                        proven_ok_without_ocr: bool = False,
                        on_unreadable: str = "withhold",
                        on_hit: str = "repair"
                        ) -> GateResult:
    """يعيد قراءة كل لقطة خارجة بعد تمويهها ويسترد المشكلة وحدها.

    D-476 (أمر محمد 2027-01-01 بعد E8003 على مسطرة Canva): لقطة
    ما زال فيها بيان حساس مقروء لا تُسقط المخرج كله ولا تخرج
    أبدًا — تُعاد تمويهها أقوى (طمس معتم موسّع فوق مواضع الكلمات
    الحساسة) ثم تُعاد قراءتها OCR ويُتحقق منها، جولتين كحد أقصى،
    وبعدهما احتياطي PR #158: طمس سطر البيان الحساس كله وإعادة
    قراءته؛ إن بقي التسريب أو تعذّر الإصلاح حُجبت اللقطة وحدها
    fail-closed ومرّ باقي المخرج بسبب مسمى في ``blocked`` بلا
    قيمة حساسة. ``on_hit="raise"`` يعيد صرامة منع المخرج كله
    لمن يطلبها صراحة، و``on_hit="withhold"`` يحجب بلا إصلاح.

    ``known_readings``: ``{filename: (digest, text, words)}`` ما بقي
    مقروءًا من قراءة OCR هذه الجولة بعد استبعاد الكلمات المغطاة
    كليًا بصناديق الطمس الإزالي، وبصمة البايتات النهائية؛ فحصه
    بالكاشف نفسه هو فحص اللقطة النهائية، وإعادة OCR على كل لقطة
    تضاعف العدّ والزمن بلا دليل جديد (CI ‏PR #140). تغيّر البصمة
    عن المسجلة يبطل القراءة فيُعاد OCR. عند إصلاح لقطة تُعاد
    قراءتها فعليًا على بايتاتها الجديدة قبل أي ختم.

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
    blocked: list = []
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
            if on_hit == "raise":
                raise MaskingGateError(
                    f"بوابة التمويه: اللقطة {path.name} عند "
                    f"{stamp_label} غير موجودة للتحقق من تمويهها — "
                    "مُنع خروج المخرج. أعد المعالجة على الملف نفسه.")
            # ملف غائب لا يسرّب شيئًا: تُحجب لقطته وحدها ويمر
            # باقي المخرج (D-476) بدل خسارة المعالجة كلها.
            logger.warning(
                "بوابة التمويه: اللقطة %s عند %s غير موجودة — "
                "حُجبت وحدها عن المخرج.", path.name, stamp_label)
            withheld.append(frame)
            blocked.append((frame, ("missing_frame",)))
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
                blocked.append((frame, ("ocr_failed",)))
                continue
            text, words = result
        hits = scan_final_text(str(text), words)
        checked += 1
        if hits and on_hit == "raise":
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
        if hits and on_hit == "repair" and stamp_gate:
            # استرداد تلقائي: طمس معتم أقوى ثم إعادة OCR وتحقق،
            # جولتين كحد أقصى (حد قتل D-476) ثم حجب اللقطة وحدها.
            for attempt, scale in enumerate((0.8, 1.8), start=1):
                if cancel_check is not None:
                    cancel_check()
                rects = _hit_rects(words)
                if not rects or not _paint_opaque(path, rects, scale):
                    break
                result = reader(path)
                if getattr(result, "failed", False):
                    hits = [GateHit("ocr_failed")]
                    break
                text, words = result
                hits = scan_final_text(str(text), words)
                if not hits:
                    digest = _stamp(path)
                    frame.gate_checksum = digest
                    if hasattr(frame, "checksum"):
                        frame.checksum = digest
                    if hasattr(frame, "ocr_text"):
                        frame.ocr_text = sanitize_ocr_text(str(text))
                    repaired.append(frame)
                    logger.warning(
                        "بوابة التمويه: أُعيد تمويه %s عند %s أقوى "
                        "(جولة %d) وأُعيد التحقق منها فنظفت.",
                        path.name, stamp_label, attempt)
                    break
            if hits and words and all(
                    hit.kind != "ocr_failed" for hit in hits):
                # احتياطي PR #158: طمس سطر البيان الحساس كله حين
                # لا تكفي صناديق الكلمات، ثم إعادة قراءة وتحقق —
                # لا ختم إلا على بايتات نظيفة مقروءة فعليًا.
                clean, text, words = _repair_frame(path, words, reader)
                if clean:
                    hits = []
                    digest = _stamp(path)
                    frame.gate_checksum = digest
                    if hasattr(frame, "checksum"):
                        frame.checksum = digest
                    if hasattr(frame, "ocr_text"):
                        frame.ocr_text = sanitize_ocr_text(text)
                    repaired.append(frame)
                    logger.warning(
                        "بوابة التمويه: أُصلحت %s عند %s بطمس سطر "
                        "البيان وإعادة قراءتها نظيفة.",
                        path.name, stamp_label)
        if hits:
            # بقي التسريب بعد الإصلاح أو تعذّر: اللقطة وحدها
            # تُحجب fail-closed ولا تخرج أبدًا، وباقي المخرج يمر
            # بسبب مسمى بلا قيمة (D-476).
            kinds = tuple(hit.kind for hit in hits)
            logger.warning(
                "بوابة التمويه: حُجبت اللقطة %s عند %s وحدها (%s) "
                "ومرّ باقي المخرج.", path.name, stamp_label,
                ", ".join(kinds))
            withheld.append(frame)
            blocked.append((frame, kinds))
            continue
        if stamp_gate and all(frame is not r for r in repaired):
            frame.gate_checksum = digest
    return GateResult(checked, withheld, repaired, blocked)
