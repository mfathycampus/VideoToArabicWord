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
import unicodedata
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
    r"(?:\b(?:id|national[ \t]*id|student[ \t]*id|employee[ \t]*id|iqama|"
    r"phone|mobile|tel)\b|رقم[ \t]*(?:الهوية|الجوال|الهاتف|الطالب|الموظف)?|"
    r"الهوية|الجوال|الهاتف|الإقامة)"
    r"[ \t]*[:：#]?[ \t]*\+?[\d][\d\s\-]{4,}\d", re.I)
#: هاتف سعودي/دولي مفرّق بمسافات أو شرطات.
_PHONE = re.compile(
    r"(?<!\d)(?:\+966|00966|0)?5\d(?:[ \-]?\d){7}(?!\d)"
    r"|(?<!\d)\+\d{1,3}(?:[ \-]\d{2,4}){2,4}(?!\d)")
#: وسوم دور إنجليزية يليها اسم. النقطتان أو كلمتان بحرف كبير شرط.
_EN_NAME_LABELS = (
    # المركّبة أولًا: «Instructor Name: Test Person» كان يفلت لأن
    # «instructor» وحدها التقطت «Name» قيمةً ثم رُفضت كغير اسم.
    "teacher's guide", "teachers guide", "instructor guide",
    "teachers' guide", "instructor's guide", "guide",
    "student guide",
    "instructor name", "teacher name", "student name", "employee name",
    "presenter name", "lecturer name", "trainer name", "staff name",
    "instructor", "teacher", "student", "presenter", "lecturer",
    "speaker", "host", "participant", "author", "trainer", "tutor",
    "principal", "supervisor", "evaluator", "employee", "user name",
    "full name", "name", "owner", "reviewer", "approver", "observer",
    "submitted by", "signed by", "created by", "current user",
    "facilitator", "mentor", "prepared by", "presented by",
    "manager", "examiner", "proctor", "invigilator", "assigned to",
    "contact", "coordinator", "administrator", "advisor", "assessor",
    "delivered by", "taught by", "led by", "moderator", "coach",
    "head of department", "department head", "dean", "guardian",
    "written by", "edited by", "reviewed by", "approved by",
    "checked by", "verified by", "uploaded by", "posted by",
    "shared by", "assigned by", "graded by", "program director",
    "academic advisor", "homeroom teacher", "subject teacher",
    "instructors", "by", "lnstructor", "1nstructor", "instructer",
    "instructorr", "teaching assistant", "librarian",
    "registrar", "module leader", "department chair",
    "school counselor", "head teacher", "vice principal",
    "school counsellor", "faculty member", "research assistant",
    "lab technician", "course lead", "dean of students",
    "assistant principal", "guidance counselor", "homeroom",
    "form tutor", "year head", "head of school",
    "deputy head", "subject lead",
    "student's name", "teacher's name", "instructor(s)",
    "parent", "candidate", "examinee", "team lead", "supervisor name",
)
_EN_LABELLED_NAME = re.compile(
    r"[\(\[]?\b(?:" + "|".join(
        re.escape(x) for x in sorted(_EN_NAME_LABELS, key=len,
                                     reverse=True)) + r")(?![A-Za-z])"
    r"[ \t]*(?P<colon>(?:[^\w\s]|_)+(?:[ \t]*(?:[^\w\s]|_)+)*)?[ \t]*"
    r"(?P<value>(?:[A-Z][A-Za-z'\-]*|[\u0600-\u06ff]{2,})"
    r"(?:[ \t]+(?:[A-Z][A-Za-z'\-]{1,}|[\u0600-\u06ff]{2,})){0,4})", re.I)
#: كلمات ليست اسمًا ولو جاءت بعد وسم («Name: Required» حقل نموذج).
_NOT_NAME_VALUE = {
    "required", "optional", "mandatory", "none", "unknown", "not", "the", "this",
    "and", "or", "with", "for", "of", "to", "in", "on", "a", "an",
    "field", "here", "your", "enter", "type", "select", "search",
    "course", "lesson", "section", "grade", "class", "school",
    "file", "folder", "document", "image", "video", "audio",
    "student", "teacher", "instructor", "user", "name", "id",
    "guide", "workbook", "book", "manual", "edition", "notes",
    "resources", "materials", "handbook", "overview", "introduction",
    "dashboard", "portal", "login", "account", "settings", "profile",
    "home", "page", "list", "report", "reports", "grades", "attendance",
    "click", "press", "open", "write", "choose", "read", "listen",
    "watch", "answer", "correct", "next", "save", "submit", "start",
    "show", "teacher's", "teachers", "please", "carefully", "work", "review", "discuss",
    "partner", "answers", "chapter", "five", "unit", "three",
    "warning", "safety", "do",
}
#: وسوم دور عربية بنقطتين فقط — «المقدمة» وحدها عنوان درس شائع
#: (مقدمة) فلا تُحجب بلا نقطتين؛ شريط الدور يلتقطه كاشف الأسماء.
_AR_LABELLED_NAME = re.compile(
    r"\(?(?:وكيلة[ \t]+الشؤون[ \t]+التعليمية|وكيل[ \t]+الشؤون[ \t]+التعليمية|الموجه[ \t]+الطلابي|الموجهة[ \t]+الطلابية|مساعد[ \t]+إداري|مساعدة[ \t]+إدارية|أخصائي[ \t]+نفسي|أخصائية[ \t]+نفسية|رئيس[ \t]+اللجنة|رئيسة[ \t]+اللجنة|مشرف[ \t]+الجودة|مشرفة[ \t]+الجودة|منسق[ \t]+التدريب|منسقة[ \t]+التدريب|مدير[ \t]+الشؤون|مراقبة[ \t]+الدور|أمين[ \t]+المختبر|أمينة[ \t]+المختبر|رئيسة[ \t]+المادة|رئيس[ \t]+المادة|منسق[ \t]+النشاط|مدير[ \t]+النشاط|مشرفة[ \t]+النشاط|قائدة[ \t]+الصف|رائدة[ \t]+المادة|معلمي|معلمتي|أستاذي|المشرف[ \t]+التربوي|مشرف[ \t]+الصف|مديرة[ \t]+البرنامج|مشرفة[ \t]+تربوية|رائدة[ \t]+الفصل|رائد[ \t]+الصف|المرشد[ \t]+الطلابي|رائدة[ \t]+النشاط|رائد[ \t]+النشاط|أمين[ \t]+مصادر[ \t]+التعلم|محضر[ \t]+المختبر|وكيلة[ \t]+شؤون[ \t]+الطالبات|المعلّم|المعلم|المعلّمة|المعلمة|معلم|معلمة|الطالب|الطالبة|"
    r"المحاضر|المحاضرة|المتحدث|المتحدثة|المقدم|المشارك|المشاركة|"
    r"المشرف|المشرفة|الموظف|الموظفة|المستخدم|الاسم|الأستاذ|الأستاذة|"
    r"المدرس|المدرسة|المدرب|المدربة|المراقب|المراقبة|مراقب|المنسق|المنسقة|المسؤول|المسؤولة|المسئول|المسئولة|المرشد|المرشدة|المحاسب|المحاسبة|السكرتير|السكرتيرة|المترجم|المترجمة|الباحث|الباحثة|الخبير|الخبيرة|الضيف|الضيفة|المضيف|المضيفة|العميد|رئيس[ \t]+القسم|عميد[ \t]+الكلية|أمين[ \t]+المكتبة|الاستاذ|الاستاذة|إعداد|تقديم|إشراف|اعتماد|مراجعة|تحرير|بواسطة|أعدّه|أعده|قدمه|قدّمه|المعلم/ة|المنسق/ة|المسوول|الوكيل|الوكيلة|أمينة[ \t]+المكتبة|الأخصائي[ \t]+الاجتماعي|رئيس[ \t]+الجامعة|أستاذ[ \t]+المادة|مسؤول[ \t]+المادة|رئيسة[ \t]+القسم|عميدة[ \t]+الكلية|الأستاذه|مديرة[ \t]+المدرسة|المرشدة[ \t]+الطلابية|وكيل[ \t]+المدرسة|من[ \t]+إعداد|مشرف[ \t]+المادة|معلمة[ \t]+المادة|منسق[ \t]+المادة|مشرفة[ \t]+المادة|وكيل[ \t]+شؤون[ \t]+الطلاب|الأخصائية[ \t]+الاجتماعية|المنسقه|اسم[ \t]+الطالب|اسم[ \t]+المعلم|"
    r"اسم[ \t]+الطالبة|المدير|المديرة|المقدمة|رائدة[ \t]+الصف|مشرفة[ \t]+الصف|محضرة[ \t]+المختبر|مدير[ \t]+البرنامج|منسقة[ \t]+المادة|أمينة[ \t]+مصادر[ \t]+التعلم|رائد[ \t]+الفصل|قائد[ \t]+المدرسة|قائدة[ \t]+المدرسة|المرشد[ \t]+الطلابي|المشرف[ \t]+التربوي|المعلم[ \t]+المسؤول|مديرة[ \t]+الشؤون|ولي[ \t]+الأمر|المشرفة[ \t]+التربوية|رئيسة[ \t]+الجامعة|عضو[ \t]+هيئة[ \t]+التدريس|مساعد[ \t]+المدير|مشرف[ \t]+تربوي|معلمة[ \t]+المادة|نائب[ \t]+العميد|نائب[ \t]+المدير|وكيل[ \t]+الكلية|وكيلة[ \t]+المدرسة)(?![؀-ۿ])\)?[ \t]*(?:(?:[^\w\s]|_)+[ \t]*)*"
    r"(?P<value>(?:[دأ]\.|[؀-ۿ]{2,}|[A-Z][A-Za-z]{1,})(?:[ \t]+(?:[؀-ۿ]{2,}|[A-Z][A-Za-z]{1,})){0,3})")
_AR_NOT_NAME_VALUE = {
    "مطلوب", "اختياري", "إلزامي", "لا", "يوجد", "غير", "معروف", "الحقل",
    "هنا", "أدخل", "اختر", "ابحث", "الدرس", "الفصل", "المادة",
}
#: مواد/موضوعات بعد حرف جر عنوانٌ لا اسم («المقدمة في الفيزياء»)؛
#: حرف الجر وحده لا يعفي: «المقدمة من العتيبي» اسم يُحجب (خصم
#: 2026-12-29). التخطي فقط إن كانت كل البقية مادة/كلمة توقف.
_AR_SUBJECT_VALUE = {
    "الفيزياء", "الكيمياء", "الرياضيات", "الأحياء", "الاحياء",
    "اللغة", "العربية", "الإنجليزية", "الانجليزية", "التاريخ",
    "الجغرافيا", "الحاسب", "العلوم", "التربية", "الإسلامية",
    "الاسلامية", "الاجتماعيات", "الفقه", "التوحيد", "النحو",
    "الأدب", "الادب", "البلاغة", "الهندسة", "الجبر", "الحساب",
    "الدرس", "الفصل", "المادة", "الوحدة", "الباب", "المقدمة",
    "الخاتمة", "التمهيد", "المراجعة", "التدريبات", "الأسئلة",
    "الاسئلة", "الإجابات", "الاجابات", "الحلول", "الشرح",
    # أفعال تعليمات شاشة بعد «ثم»: «اختر المدرسة ثم احفظ»
    "احفظ", "اضغط", "اختر", "أدخل", "ابحث", "احذف", "افتح",
    "أغلق", "تابع", "أكمل", "أرسل", "حمّل", "نزّل",
    # مواد مركّبة وجمل عامة (خصم 2026-12-29): علم النفس/الأحياء،
    # الدراسات الإسلامية، المشرف على الاختبارات/النشاط، المدرب
    # على الحاسب الآلي، المعلم يشرح الدرس
    "علم", "النفس", "الاجتماع", "الدراسات", "الاختبارات",
    "النشاط", "الطلابي", "الآلي", "يشرح", "تشرح", "يقرأ",
    "يفهم", "تفهم", "يتعلم", "تتعلم", "يستطيع", "يتمكن", "يعرف",
    "ثلاثة", "عشرون", "مشاركا", "قاعة", "سبع", "كاملة", "ظهر", "موعد", "صباح", "المقبل",
    "الأحد", "الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة",
    "السبت", "القادم", "القادمة", "صباحا", "مساء", "أعد", "قراءة", "فقرة", "الفقرة", "الثانية", "يميز", "يقارن", "يستمع", "يتحدث", "يشارك", "يطبق", "يستخدم",
    "تقرأ", "يكتب", "تكتب", "يحل", "تحل", "الاجتماعية", "التربوي",
    "الفنية", "الأسرية", "تقنية", "المعلومات", "لغتي", "الجميلة",
    "دليل", "الوطنية", "آدابها", "اكتب", "التالي", "افتحي", "اكتبي", "راجعي", "احفظي",
    "أجب", "اجب", "اشرح", "السؤال", "تنظيم", "الفعاليات",
    "اختاري", "الصحيحة", "اشرحي", "المثال", "المدرسية",
    "ضعي", "دائرة", "مقدمة", "الأول", "score", "اعداد", "صل", "لوني", "ناقش", "اسمك", "الفراغ", "حول",
    "العمود", "يناسبه", "الشكل", "إعداد", "توزيع", "المنهج",
    "مراجعة", "الخطط", "الدراسية", "فهرسة", "الجديدة", "التجربة",
    "والغياب", "الغياب",
    "الإجابة", "الاجابة", "متابعة", "الحضور", "تجهيز", "الأدوات",
    "جدول", "الحصص", "خطة", "الدراسي", "إعارة", "الكتب",
}
_AR_PREP_VALUE = {"في", "من", "إلى", "على", "عن", "مع", "بعد",
                  "قبل", "عند", "بين", "ثم", "أن", "إن", "كان"}
#: قيمة سرية/ترخيص موسومة في النص وحده (مسار الكلمات يلتقطها بـ
#: ``find_sensitive_boxes``، ومسار النص — تنقية ``ocr_text`` وفحص
#: نصوص سجّلني Q2 — كان يفلتها): كلمة مرور/مفتاح/كود تفعيل + قيمة.
#: «License: MIT» و«Password: Required» حقول/رخص مفتوحة لا أسرار.
_SECRET_LABELLED = re.compile(
    r"(?:\b(?:password|passcode|api[-_ ]?key|access[-_ ]?token|"
    r"secret(?:[-_ ]?key)?|license[-_ ]?key|activation[-_ ]?code|"
    r"verification[-_ ]?code|one[- ]?time[-_ ]?(?:code|password)|otp)\b"
    r"|كلمة[ \t]*(?:المرور|السر)|كود[ \t]*(?:التفعيل|التحقق|الدخول)|"
    r"مفتاح[ \t]*(?:الترخيص|التفعيل|الوصول)|رمز[ \t]*(?:التحقق|الدخول))"
    r"[ \t]*[:：=][ \t]*(?P<value>[^\s]{4,})", re.I)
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
    r"(?:\b(?:username|user[-_ ]?id|login[-_ ]?id)\b|اسم[ \t]+المستخدم)"
    r"[ \t]*[:：=][ \t]*(?P<value>[\w.@-]{3,})", re.I)
_BIDI = re.compile(r"[‎‏‪-‮⁦-⁩﻿]")


@dataclass(frozen=True)
class GateHit:
    """بيان حساس واحد ما زال مقروءًا — نوعه فقط، لا قيمته."""

    kind: str

    @property
    def reason_ar(self) -> str:
        return KIND_AR.get(self.kind, self.kind)


def _clean(text: str) -> str:
    text = text or ""
    for _ch in "\u00a0\u2009\u202f\u2007\u3000\u200b\u2060\u200e\u200f":
        text = text.replace(_ch, " ")
    text = text.replace("\u0640", "").replace(chr(34), " ").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text
                   if not ("\u064b" <= c <= "\u0652" or c == "\u0670"))
    return _BIDI.sub("", unicodedata.normalize("NFC", text))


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
        # كلمات كل صف بصري سطر وحده: جمع الكل بمسافة كان يخترع
        # «Instructor: Photosynthesis» من وسم صف وقيمة صف تالٍ
        # بعد تمويه الاسم نفسه (Q10).
        rows: dict = {}
        for word in _rows_by_geometry(list(words)):
            rows.setdefault(word.get("line"), []).append(word)
        word_text = "\n".join(
            " ".join(_clean(str(w.get("text", ""))) for w in row)
            for row in rows.values())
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
        raw_en = match.group("value").split()
        # تعليمات بعد وسم («Instructor: Click Next») ليست اسمًا
        if raw_en and raw_en[0].lower().strip(".,:;") in _NOT_NAME_VALUE:
            continue
        if match.group(0).lower().startswith("guide") and \
                not match.group("colon"):
            continue
        if any(v.lower().strip(".,:;") in ("guide", "workbook",
                                           "manual", "handbook")
               for v in raw_en) and not match.group("colon"):
            continue
        value = [v for v in raw_en
                 if v.lower().strip(".,:;") not in _NOT_NAME_VALUE
                 and len(v.strip(".,:;")) > 1]
        # بلا نقطتين نشترط كلمتين: «Teacher Guide» عنوان لا اسم،
        # و«Instructor Test Person» اسم موسوم ولو بلا نقطتين.
        if value:
            add("labelled_name")
            break
    for match in _AR_LABELLED_NAME.finditer(haystack):
        raw = match.group("value").split()
        if raw and raw[0] in _AR_NOT_NAME_VALUE:
            continue  # «الاسم: مطلوب…» حقل نموذج لا قيمة اسم
        # «المقدمة في الفيزياء» عنوان: حرف جر وكل البقية مادة.
        # حرف الجر وحده لا يعفي اسمًا بعده («من العتيبي» يُحجب)،
        # و«هو/هي» فاصل إثبات لا إعفاء («المعلم هو العتيبي»).
        if raw and raw[0] in _AR_PREP_VALUE and all(
                v.lstrip("و") in _AR_SUBJECT_VALUE
                or v in _AR_NOT_NAME_VALUE
                or v in _AR_PREP_VALUE for v in raw[1:]):
            continue
        # «معلم الفيزياء»/«المعلم يشرح الدرس»: كل القيمة مادة/فعل
        if raw and all(v.lstrip("و") in _AR_SUBJECT_VALUE
                       or v in _AR_NOT_NAME_VALUE
                       or v in _AR_PREP_VALUE for v in raw):
            continue
        if raw and raw[0] in {"هو", "هي"}:
            raw = raw[1:]
        value = [v for v in raw if v not in _AR_NOT_NAME_VALUE
                 and v not in _AR_PREP_VALUE]
        if value:
            add("labelled_name")
            break
    if not re.fullmatch(r"دليل[ \t]+(?:المعلم|المعلمة|المدرس|المدرسة|الطالب|الطالبة)(?:[ \t]+والمعلمة|[ \t]+والمعلم)?",
                        haystack.strip()) and not re.search(
            r"(?:يفهم|تفهم|يتعلم|تتعلم|يشرح|تشرح|يقرأ|تقرأ|يكتب|"
            r"تكتب|يحل|تحل|يستطيع|يتمكن|يعرف|يميز|يقارن|يستمع|"
            r"يتحدث|يشارك|يطبق|يستخدم)[ \t]+(?:الطالب|الطالبة|"
            r"المعلم|المعلمة)\b", haystack) and re.search(
            r"[؀-ۿ]{2,}(?:[ \t]+[؀-ۿ]{2,}){0,3}[ \t]*"
                 r"[:：|\-=—–/>»•;,()\[\]]*[ \t]*\(?(?:المعلم|المعلمة|الطالب|"
                 r"الطالبة|المحاضر|المشرف|المدير|المراقب|المنسق|"
                 r"المسؤول|المسؤولة|المسئول|المسئولة|المرشد|المرشدة|المنسقة|المدرس|المدرب|الأستاذ|المقدمة)\)?\b",
                 haystack):
        add("labelled_name")
    if not re.search(r"(?i)enter your|guide for teachers|teacher guide$|guide$",
                     haystack):
        for _m in re.finditer(
                r"([A-Z][A-Za-z]{1,}(?:[ \t]+[A-Z][A-Za-z]{1,}){0,3})"
                r"[ \t]*[:：|\-=—–/>»•;,()\[\]]*[ \t]*\(?(?:"
                + "|".join(re.escape(x) for x in _EN_NAME_LABELS)
                + r")\)?[ \t]*$", haystack, re.I | re.M):
            # «File name» اسم حقل واجهة لا قيمة اسم قبل وسم
            if all(v.lower() in _NOT_NAME_VALUE
                   for v in _m.group(1).split()):
                continue
            add("labelled_name")
            break
    if re.search(r"[؀-ۿ]{2,}(?:[ \t]+[؀-ۿ]{2,}){0,3}[ \t]+"
                 r"(?:الصف[ \t]+رائدة|الصف[ \t]+مشرفة|"
                 r"المختبر[ \t]+محضرة|البرنامج[ \t]+مدير|"
                 r"المادة[ \t]+منسقة|التعلم[ \t]+مصادر[ \t]+أمينة|"
                 r"النشاط[ \t]+رائدة|الطلابي[ \t]+المرشد)[:：]?",
                 haystack):
        add("labelled_name")
    # RTL نصي: قيمة ثم نقطتان ثم وسم، ووسم+مادة/Guide ثم اسم
    if re.search(r"[؀-ۿ]{2,}(?:[ \t]+[؀-ۿ]{2,}){0,3}[ \t]*[:：][ \t]*"
                 r"(?:المادة|الصف|المختبر|البرنامج|النشاط|التعلم|رائدة|رائد|مشرفة|مشرف|محضرة|محضر|مدير|مديرة|منسقة|منسق|أمينة|أمين|المرشد|"
                 r"المشرف|قائدة|وكيلة)\b", haystack):
        add("labelled_name")
    if re.search(r"(?:معلم|معلمة|المشرف|المشرفة|أستاذ|أستاذة)[ \t]+[؀-ۿ]{2,}"
                 r"(?:[ \t]+[؀-ۿ]{2,}){0,3}[ \t]*[:：][ \t]*"
                 r"[؀-ۿ]{2,}", haystack):
        add("labelled_name")
    if re.search(r"(?i)\bguide\b[ \t]*[:：][ \t]*(?!Chapter\b|Unit\b)[A-Z][A-Za-z]+"
                 r"|\bguide[ \t]+by[ \t]+[A-Z][A-Za-z]+"
                 r"|\bإعداد[ \t]+[؀-ۿ]{2,}", haystack):
        add("labelled_name")
    if words and labelled_name_value_boxes(list(words)):
        add("labelled_name")
    # توحيد مسار النص مع الصناديق: ما يُطمس في الصورة يُحذف من النص
    for _ln, _line in enumerate(haystack.splitlines()):
        _synth = [{"text": t, "left": i * 60, "top": _ln * 30,
                   "width": 50, "height": 20, "line": (0, _ln, 0)}
                  for i, t in enumerate(_line.split())]
        if _synth and labelled_name_value_boxes(_synth):
            add("labelled_name")
            break
    # وسم دور وحده بسطر وقيمته كلمتان بالسطر التالي
    _labels_alt = "|".join(re.escape(x) for x in sorted(
        _EN_NAME_LABELS, key=len, reverse=True))
    if re.search(r"(?im)(?:^|[.!؟][ \t]*)(?:[^\n]{0,40}[ \t]+)?(?:"
                 + _labels_alt
                 + r"|المعلم|المعلمة|الأستاذ|الأستاذة|المدرس|المدرسة|"
                 r"المدرب|المدربة|المراقب|المراقبة|المحاضر|المحاضرة|"
                 r"المشرف|المشرفة|المدير|المديرة|الطالب|الطالبة|"
                 r"الموظف|الموظفة|المشارك|المشاركة|المتحدث|المتحدثة|"
                 r"المقدم|المستخدم|الاسم|المنسق|المنسقة|المسؤول|المسؤولة|المسئول|المسئولة|المرشد|المرشدة|معلم|معلمة|مراقب|المقدمة|الاستاذ|الاستاذة|المسئول|إعداد|تقديم|إشراف|اعتماد|مراجعة|تحرير|بواسطة|أعدّه|أعده|قدمه|قدّمه|المعلم/ة|المنسق/ة|المسوول|الوكيل|الوكيلة|أمينة[ \t]+المكتبة|الأخصائي[ \t]+الاجتماعي|رئيس[ \t]+الجامعة|أستاذ[ \t]+المادة|مسؤول[ \t]+المادة|رئيسة[ \t]+القسم|عميدة[ \t]+الكلية|الأستاذه|مديرة[ \t]+المدرسة|المرشدة[ \t]+الطلابية|وكيل[ \t]+المدرسة|من[ \t]+إعداد|مشرف[ \t]+المادة|معلمة[ \t]+المادة|منسق[ \t]+المادة|مشرفة[ \t]+المادة|الأخصائية[ \t]+الاجتماعية|وكيل[ \t]+شؤون[ \t]+الطلاب|عضو[ \t]+هيئة[ \t]+التدريس|نائب[ \t]+العميد|نائب[ \t]+المدير|وكيل[ \t]+الكلية|مشرف[ \t]+تربوي|معلمة[ \t]+المادة|رئيسة[ \t]+الجامعة|المعلم/ة|المنسق/ة|"
                 r"اسم[ \t]+الطالب|اسم[ \t]+المعلم|اسم[ \t]+الطالبة|"
                 r"رائدة[ \t]+الصف|مشرفة[ \t]+الصف|محضرة[ \t]+المختبر|"
                 r"مدير[ \t]+البرنامج|منسقة[ \t]+المادة|"
                 r"أمينة[ \t]+مصادر[ \t]+التعلم|رائد[ \t]+الفصل|"
                 r"قائد[ \t]+المدرسة|قائدة[ \t]+المدرسة|"
                 r"المرشد[ \t]+الطلابي|المشرف[ \t]+التربوي|"
                 r"ولي[ \t]+الأمر)"
                 r"[ \t]*[:：|=—–/>»•;,]?[ \t]*(?:\n[ \t]*){1,}"
                 r"[ \t]*\S+", haystack):
        add("labelled_name")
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
            lines.extend(word_text.splitlines())
        if any(looks_like_person_name(line) for line in lines
               if line.strip() and not re.search(
                   r"(?i)enter your|guide for teachers", line)
               and not (len(line.split()) >= 8 and re.search(
                   r"(?i)summary|title|topic|overview|ملخص|عنوان|موضوع",
                   line))
               and not re.search(
                   r"(?:مجموع|عدد|درجة|نتيجة|total|count|score)"
                   r"[^:：]*[:：=]",
                   line, re.I)):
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
            # «المقدمة في الفيزياء» عنوان: حرف جر ثم مادة فقط؛
            # حرف جر ثم اسم («من العتيبي») لا يعفي.
            if (index + 2 < len(tokens)
                    and tokens[index + 1] in ar_stop
                    and tokens[index + 2] in _AR_SUBJECT_VALUE):
                continue
            neighbours = [tokens[j] for j in (index - 1, index + 1)
                          if 0 <= j < len(tokens)]
            if any(len(n) >= 3 and n not in ar_stop
                   and n not in role_labels for n in neighbours):
                add("labelled_name")
    return hits


def labelled_name_value_boxes(words) -> list:
    """صناديق كلمات قيمة اسم موسوم بدور، بلا ابتلاع حبر الجيران.

    إصلاح Q10: القيمة تُموَّه في اللقطة نفسها بدل حجب المخرج.
    حد القيمة كلمتان EN وثلاث AR؛ أشكال الفاصل : - | وبلا مسافة
    وقيمة بسطر تالٍ وRTL مركب («اسم الطالب») كلها ملتقطة،
    وموحّدة مع كاشف البوابة حتى لا يحجب ما لا يُصلح.
    """
    import unicodedata

    def norm(token):
        text = unicodedata.normalize("NFD", str(token).replace("\u0640", ""))
        text = "".join(ch for ch in text
                       if unicodedata.category(ch) != "Mn")
        text = unicodedata.normalize("NFC", text).strip(
            ".,:;()[]|=-—–/>»•،؛·~*#@…：«“”\"'").casefold()
        return text.replace("(s", "").replace("/ة", "")

    split_words = []
    for _w in list(words or []):
        _t = str(_w.get("text", ""))
        for _ch in "\u00a0\u2009\u202f\u2007\u3000\u200b\u2060\u200e\u200f":
            _t = _t.replace(_ch, " ")
        parts = _t.split()
        if len(parts) <= 1:
            split_words.append(_w)
        else:
            for _part in parts:
                _copy = dict(_w); _copy["text"] = _part
                split_words.append(_copy)
    rows_map: dict = {}
    for word in _rows_by_geometry(split_words):
        rows_map.setdefault(word.get("line"), []).append(word)
    rows = [sorted(row, key=lambda w: float(w.get("left", 0)))
            for row in rows_map.values()]
    rows.sort(key=lambda r: min(float(w.get("top", 0)) for w in r))
    en_labels = sorted((tuple(x.split()) for x in _EN_NAME_LABELS),
                       key=len, reverse=True)
    ar_single = {
        "المعلم", "المعلمة", "معلم", "معلمة", "الطالب", "الطالبة",
        "المحاضر", "المحاضرة", "المتحدث", "المتحدثة", "المقدم",
        "المقدمة",
        "المشارك", "المشاركة", "المشرف", "المشرفة", "الموظف",
        "الموظفة", "المستخدم", "الاسم", "المدير", "المديرة",
        "الأستاذ", "الأستاذة", "المدرس", "المدرسة", "المدرب",
        "المدربة", "المراقب", "المراقبة", "مراقب", "المنسق",
        "المنسقة", "المسؤول", "المسؤولة", "المسئول", "المسئولة", "المرشد", "المرشدة",
        "المحاسب", "المحاسبة", "السكرتير", "السكرتيرة", "المترجم",
        "المترجمة", "الباحث", "الباحثة", "الخبير", "الخبيرة",
        "الضيف", "الضيفة", "المضيف", "المضيفة", "العميد",
        "المعلم/ة", "المنسق/ة", "إعداد", "تقديم", "إشراف", "اعتماد", "مراجعة", "تحرير",
        "وكيل", "الوكيل", "الوكيلة", "الأستاذه", "أعدّه", "أعده", "قدمه", "قدّمه", "المسوول",
        "بواسطة", "المنسقه", "المعلمه", "معلمي", "معلمتي",
        "أستاذي", "استاذي", "أستاذ", "أستاذة", "والمعلمة",
        "والمعلم", "والطالب", "والطالبة", "أمينة", "أمين", "رائدة",
        "رائد", "مشرفة", "محضرة", "محضر", "منسقة", "قائدة", "قائد",
    }
    # مركّب عربي بترتيب بصري RTL: «اسم الطالب:» يظهر الطالب ثم اسم
    ar_compound = [(norm(a), norm(b)) for a, b in
                   [("الطالب", "اسم"), ("الطالبة", "اسم"),
                    ("المعلم", "اسم"), ("الأمر", "ولي"),
                    ("الأمر", "ولي"), ("القسم", "رئيس"),
                    ("الكلية", "عميد"), ("المكتبة", "أمين"),
                    ("ولي", "الأمر"), ("اسم", "الطالب"),
                    ("اسم", "الطالبة"), ("اسم", "المعلم"),
                    ("رئيس", "القسم"), ("عميد", "الكلية"), ("مشرف", "المادة"),
                    ("المادة", "مشرف"), ("منسق", "المادة"),
                    ("المادة", "منسق"), ("مشرفة", "المادة"),
                    ("مدير", "المدرسة"), ("مديرة", "المدرسة"),
                    ("المرشدة", "الطلابية"), ("أمينة", "المكتبة"),
                    ("الأخصائي", "الاجتماعي"), ("رئيس", "الجامعة"),
                    ("أستاذ", "المادة"), ("مسؤول", "المادة"),
                    ("رئيسة", "القسم"), ("عميدة", "الكلية"),
                    ("وكيل", "المدرسة"), ("وكيلة", "المدرسة"),
                    ("المشرفة", "التربوية"), ("رئيسة", "الجامعة"),
                    ("عضو", "هيئة"), ("مساعد", "المدير"),
                    ("مشرف", "تربوي"), ("معلمة", "المادة"),
                    ("نائب", "العميد"), ("نائب", "المدير"),
                    ("وكيل", "الكلية"), ("رائدة", "الصف"),
                    ("مشرفة", "الصف"), ("أمينة", "مصادر"),
                    ("محضرة", "المختبر"), ("مدير", "البرنامج"),
                    ("منسقة", "المادة"), ("مديرة", "الشؤون"), ("رائد", "الفصل"),
                    ("المعلم", "المسؤول"), ("الأخصائية", "الاجتماعية"), ("قائد", "المدرسة"),
                    ("قائدة", "المدرسة"), ("المشرف", "التربوي"),
                    ("المرشد", "الطلابي"), ("من", "إعداد"),
                    ("أمين", "المكتبة"), ("رائدة", "النشاط"),
                    ("رائد", "النشاط"), ("أمين", "مصادر"),
                    ("محضر", "المختبر"), ("وكيلة", "شؤون"),
                    ("الصف", "رائدة"), ("الصف", "مشرفة"),
                    ("المختبر", "محضرة"), ("البرنامج", "مدير"),
                    ("المادة", "منسقة"), ("التعلم", "مصادر"),
                    ("النشاط", "رائدة"), ("الطلابي", "المرشد"),
                    ("مشرف", "الصف"), ("مديرة", "البرنامج"),
                    ("مشرفة", "تربوية"), ("رائدة", "الفصل"),
                    ("رائد", "الصف"), ("المشرف", "التربوي"),
                    ("قائدة", "المدرسة"), ("المدرسة", "قائدة"),
                    ("الطالبات", "شؤون"), ("أمينة", "مصادر"),
                    ("التعلم", "مصادر"), ("رئيسة", "المادة"),
                    ("رئيس", "المادة"), ("منسق", "النشاط"),
                    ("مدير", "النشاط"), ("مشرفة", "النشاط"),
                    ("قائدة", "الصف"), ("رائدة", "المادة"), ('وكيلة', 'الشؤون'), ('وكيل', 'الشؤون'), ('الموجه', 'الطلابي'), ('الموجهة', 'الطلابية'), ('مساعد', 'إداري'), ('مساعدة', 'إدارية'), ('أخصائي', 'نفسي'), ('أخصائية', 'نفسية'), ('رئيس', 'اللجنة'), ('رئيسة', 'اللجنة'), ('مشرف', 'الجودة'), ('مشرفة', 'الجودة'), ('منسق', 'التدريب'), ('منسقة', 'التدريب'), ('مدير', 'الشؤون'), ('مراقبة', 'الدور'), ('أمين', 'المختبر'), ('أمينة', 'المختبر'), ('التعليمية', 'الشؤون'), ('الشؤون', 'وكيلة')]]
    ar_single = {norm(x) for x in ar_single}
    hard_stop = {"required", "optional", "mandatory", "الزامي", "none", "unknown", "enter",
                 "select", "search", "click", "press", "open",
                 "write", "choose", "read", "listen", "watch", "show", "submit",
                 "مطلوب", "اختياري", "أدخل", "اختر", "ابحث"}
    boxes: list = []

    titles = {"dr", "mr", "mrs", "ms", "miss", "prof", "professor",
              "eng", "sheikh", "ustadh"}

    def take_value(pairs, limit, colon):
        value = []
        counted = 0
        pairs = list(pairs)
        for pos, (word, token) in enumerate(pairs):
            if counted >= limit:
                break
            clean = norm(token)
            # تعليمة بعد وسم («Student Warning - Do not…»)
            if not value and clean in (
                    "do", "bring", "open", "read", "write", "click",
                    "press", "choose", "select", "enter", "أعد",
                    "جهز", "افتح", "اقرأ", "اكتب", "اضغط", "اختر"):
                break
            if not value and clean in {norm(x) for x in
                                       _AR_PREP_VALUE | {"هو", "هي"}}:
                # حرف جر ثم مادة = عنوان بلا قيمة؛ ثم اسم = تخطَّ
                # الحرف وخذ الاسم («المقدمة من العتيبي» يُطمس).
                nxt = (norm(pairs[pos + 1][1])
                       if pos + 1 < len(pairs) else "")
                if not nxt or nxt in {norm(x)
                                      for x in _AR_SUBJECT_VALUE}:
                    break
                continue
            if not any(c.isalnum() for c in clean):
                continue
            if not clean or clean in hard_stop or clean in ar_single:
                break
            if not value and clean.lstrip("و") in {norm(x)
                                       for x in _AR_SUBJECT_VALUE}:
                # فعل مضارع نظيف («يفهم الطالب») جملة لا اسم
                if clean[:1] in ("ي", "ت") and clean in {
                        norm(x) for x in (
                            "يفهم تفهم يتعلم تتعلم يستطيع يتمكن يعرف "
                            "يميز يقارن يستمع يتحدث يشارك يطبق يستخدم "
                            "يشرح تشرح يقرأ تقرأ يكتب تكتب يحل تحل"
                        ).split()}:
                    break
                if any(":" in t or "：" in t
                       for _, t in pairs[pos:]):
                    continue
                break
            if clean in ("التعلم", "مصادر", "الطالبات", "شؤون",
                         "التعليمية", "الإدارية"):
                continue
            if clean in ("شؤون", "الطلاب", "المادة", "المدرسة",
                         "الكلية", "المكتبة", "التربوي", "الطلابي",
                         "الاجتماعية", "الفصل", "القسم", "التدريس", "هيئة"):
                continue
            if not any(c.isalnum() for c in clean):
                continue
            if clean in {x for lab in en_labels for x in lab} and value:
                break
            if clean in _NOT_NAME_VALUE or clean in _AR_NOT_NAME_VALUE:
                # «Guide Ahmed»: تخطَّ اللقب وخذ الاسم؛ «Test Guide»
                # كلمتان بعد نقطتين تُطمس كلتاهما (Guide قد يكون لقبًا)
                if not value and not colon:
                    break
                if not value:
                    continue
                value.append(word)
                break
            if clean[0].isascii() and not colon and \
                    not str(token).strip(
                        ".,:;()[]|=-—–/>»•")[:1].isupper() and \
                    not ((not value and pos + 1 < len(pairs)
                          and norm(pairs[pos + 1][1])
                          not in _NOT_NAME_VALUE | hard_stop)
                         or (value and counted < 3)
                         or (not value and len(pairs) == 1)):
                # اسم صغير الحروف كلمتان بلا نقطتين يُطمس لا يُحجب
                # المخرج كله («instructor zxq wkv»)
                break
            value.append(word)
            # اللقب لا يأكل حد القيمة: «Mr. Ahmed Ali» ثلاثتها تُطمس
            if clean not in titles:
                counted += 1
        return value

    for row_index, row in enumerate(rows):
        tokens = [str(w.get("text", "")) for w in row]
        norms = [norm(t) for t in tokens]
        index = 0
        while index < len(row):
            label_len = 0
            is_ar = False
            raw = tokens[index]
            colon = any(c in raw for c in ":：|-=—–/>»•;,،؛·~*#@\"'")
            # «Instructor:Test»/«Instructor|Ahmed»/«المعلم|أحمد» توكن
            # واحد بفاصل ملتصق: الصندوق كله + بقية القيمة يُطمس
            sep = next((c for c in ":：|-=—–/>»•;,()[]،؛·~*#@…" if c in raw), None)
            if sep and not raw.rstrip(":：|-=—–/>»•;,()[]،؛·~*#@…"):
                sep = None
            if sep:
                head, tail = raw.split(sep, 1)
                head_n = norm(head)
                is_label = any(
                    " ".join(label) == head_n for label in en_labels
                ) or head_n in ar_single
                if is_label and len(tail.strip()) >= 2:
                    boxes.append(row[index])
                    rest = take_value(
                        list(zip(row[index + 1:], tokens[index + 1:])),
                        3, True)
                    boxes.extend(rest)
                    index += 1 + len(rest)
                    continue
            for label in en_labels:
                if tuple(norms[index:index + len(label)]) == label:
                    label_len = len(label)
                    break
            if not label_len:
                for compound in ar_compound:
                    if tuple(norms[index:index + 2]) == compound:
                        label_len, is_ar = 2, True
                        break
            if not label_len and norms[index] in ar_single:
                label_len, is_ar = 1, True
            if not label_len:
                index += 1
                continue
            colon = colon or any(
                any(c in tokens[j] for c in ":：")
                for j in range(index, index + label_len))
            start = index + label_len
            while start < len(row) and tokens[start].strip() and all(
                    c in ":：|-=—–/>»•;,()[]،؛·~*#@…"
                    for c in tokens[start].strip()):
                colon = True
                start += 1
            if start < len(row) and norms[start] in ("is", "are", "was"):
                colon = True
                start += 1
            limit = 4 if colon else 3
            value = take_value(
                list(zip(row[start:], tokens[start:])), limit, colon)
            if not value and is_ar and not (
                    start < len(row) and norms[start] in hard_stop):
                # RTL: القيمة يسار الوسم بصريًا، بفاصل منفصل أو ملتصق
                before = [(w, t) for w, t in
                          zip(row[:index], tokens[:index])
                          if not (t.strip() and all(
                              c in ":：|-=—–/>»•;,()[]،؛·~*#@…"
                              for c in t.strip()))]
                sep_evidence = colon or len(before) < index or (
                    index + label_len == len(row) and 1 <= len(before) <= 4
                ) or any(
                    any(c in t for c in ":：|-=—–/>»•;,()[]،؛·~*#@…")
                    for t in tokens[:index + label_len + 1])
                if sep_evidence:
                    colon = True
                    value = take_value(
                        list(reversed(before)), limit, colon)
            if (not value and not is_ar and index > 0
                    and start >= len(row)):
                before = [(w, t) for w, t in
                          zip(row[:index], tokens[:index])
                          if not (t.strip() and all(
                              c in ":：|-=—–/>»•;,()[]،؛·~*#@…"
                              for c in t.strip()))]
                if (2 <= len(before) <= 4 or (
                        len(before) == 1 and colon)) and not any(
                        t.rstrip().endswith((".", "!", "?", "؟"))
                        for _w, t in before):
                    value = take_value(
                        list(reversed(before)), limit, True)
                    value = list(reversed(value))
            if not value and row_index + 1 < len(rows):
                # القيمة في السطر التالي تحت الوسم
                nxt = rows[row_index + 1]
                value = take_value(
                    [(w, str(w.get("text", ""))) for w in nxt],
                    limit, colon)
            if value:
                boxes.extend(value)
            index = start + max(len(value), 1)
    # ── إصلاح جذر خصم ثامن: وسم غير مدرج بأي فاصل وترتيب ──
    # لا مطاردة وسوم فرادى ولا سقف صناديق: تُصنَّف القيمة نفسها —
    # معرّف (بريد/هاتف/رقم) أو اسم (لقب عائلة/بن/اسم أول/كلمة
    # إنجليزية مجهولة بحرف كبير) مقابل تعليمة (فعل أمر) أو عنوان/
    # موضوع/تاريخ/عدد نظيف. الغامض fail-closed يُصندق للمراجعة
    # البشرية الإلزامية، فلا تسريب مُسلَّم ولا حجب مخرج كله.
    _ar_verbs = {norm(x) for x in (
        "راجع راجعي احفظ احفظي اضغط اضغطي اقرأ اقرئي أجب أجيبي اكتب "
        "اكتبي اختر اختاري افتح افتحي أغلق تابع أكمل أرسل حمّل نزّل "
        "اشرح اشرحي ناقش لون لوني ضع ضعي صل حدد قارن رتب صنف عرف "
        "اذكر عدد احسب حلل فسر علل برهن استنتج لخص طبق نفذ جرب لاحظ "
        "استمع شاهد انظر تأمل فكر شارك تعاون ساعد قدم اعرض ناقشوا "
        "املأ املئي عبئ عبئي سجل سجلي دون دوني ارفع ارفعي "
        "وقع وقعي وقعوا احجز احجزي أكد أكدي ادفع ادفعي اجمع اجمعي اجمعوا "
        "احفر احفري ازرع ازرعي اسق اسقي "
        "اكتبوا اقرؤوا راجعوا احفظوا اضغطوا اختاروا افتحوا أجيبوا جهز "
        "ضعوا صلوا حددوا قارنوا اشرحوا اذكروا احسبوا لخصوا").split()}
    _en_verbs = {norm(x) for x in (
        "press review understand click open write choose read listen dig "
        "watch answer save submit start show discuss complete fill "
        "select enter type check compare match circle underline "
        "describe explain solve calculate find identify list draw "
        "color colour label sort arrange copy trace repeat practice "
        "think look observe try use make take give put set add bring "
        "subtract multiply divide count measure estimate predict").split()}
    _ar_common = {norm(x) for x in (
        "فهم النص تطبيقه عمليا جيدا التاريخ يوم الأحد الاثنين الثلاثاء "
        "الأربعاء الخميس الجمعة السبت القادم القادمة خمسة أسئلة فقط "
        "دورة الماء الطبيعة العلاقة الحرارة الضغط الطاقة الحركة النبات "
        "الحيوان الأرض الشمس القمر النجوم البحر الجبل النهر الصحراء "
        "المناخ الطقس الغذاء الصحة الجسم القلب الدماغ العظام العضلات "
        "الخلية الذرة العنصر المركب المحلول الحمض القاعدة الكهرباء "
        "المغناطيس الضوء الصوت السرعة الكتلة الحجم الطول العرض الارتفاع "
        "المساحة المحيط الزاوية المثلث الدائرة المربع المستطيل الجمع "
        "الطرح الضرب القسمة الكسر العدد الرقم الناتج المجموع الفرق "
        "الحل الطريقة الخطوة الملاحظة التنبيه الهدف العنوان الموعد "
        "التسليم البداية النهاية الوقت الساعة الدقيقة الشهر السنة "
        "الأسبوع اليوم الغد أمس صباحا مساء مهمة مهم الأولى الأول "
        "الثانية الثاني الثالثة الثالث الرابعة الرابع واحد اثنان "
        "ثلاثة أربعة ستة سبعة ثمانية تسعة عشرة أحد عشر اثنا عشر "
        "عشرون ثلاثون أربعون خمسون ستون سبعون ثمانون تسعون مئة ألف "
        "سؤال إجابة مثال تدريب نشاط واجب مشروع تقرير ملخص مقدمة "
        "خاتمة مراجعة اختبار امتحان درجة نتيجة مجموع متوسط نسبة "
        "الدرس الوحدة الفصل الباب المادة الموضوع الفكرة المفهوم "
        "القاعدة القانون النظرية التجربة الملاحظة الاستنتاج التطبيق "
        "الممارسة التدريبات الأسئلة الإجابات الحلول الشرح التمهيد "
        "الطبيعي العلمي الدراسي المدرسي التعليمي الأساسي الرئيسي "
        "العام الخاص الجديد القديم الكبير الصغير الطويل القصير "
        "العالي المنخفض السريع البطيء القوي الضعيف الحار البارد "
        "الرياض جدة مكة المدينة السعودية العربية الإنجليزية بوابة "
        "صندوق رحلة حصص حصة أسبوعيا أسبوعي خمس يفهم تفهم يشرح تشرح "
        "يتعلم تتعلم يستطيع يتمكن يعرف يدرك يميز يقارن يحل يكتب "
        "يقرأ يستمع يتحدث يشارك يتعاون يطبق يستخدم يوظف ينتج يصمم "
        "طالب طالبة طلاب طالبات معلم معلمة مدرسة فصل صف شعبة مقرر "
        "منهج كتاب دفتر قلم سبورة شاشة عرض صورة فيديو صوت نص فقرة "
        "جملة كلمة حرف صوت مقطع قصة قصيدة مقال رسالة حوار مناقشة "
        "إجرائي مصور مسجل تنفيذ فعلي لقطة خطوة خطوات صورة صور رقم "
        "الظاهر يطابق يتكون إجراء الجهاز الحاسبة دليل مكتمل نتيجة "
        "مصورة نظيفة حفظها تسجيل حجبت تعذر خصوصية حساس تمويه باقية "
        "بنصها ورقمها بصورتها بنتيجته محليا لبقاء بيان فحص أنهار جبال حولنا نباتات حيوانات حدائق محور موضوع وحدة ثلاثة عشرون مشاركا قاعة سبع كاملة ظهر تقدير ممتاز جدا أداء صباح المقبل مدن أثر نقاش قراءة فقرة أعد سحابة قطرات سماء مطرا عشرة بيئة طاقة أثرها").split()}
    _en_common = {norm(x) for x in (
        "fractions decimals date carefully next sunday monday tuesday "
        "wednesday thursday friday saturday morning afternoon evening "
        "goal note important deadline lesson step one two three four "
        "five six seven eight nine ten chapter unit section page "
        "question answer example exercise activity homework project "
        "report summary introduction conclusion overview practice test "
        "quiz exam grade score result total average percent water "
        "cycle evaporation photosynthesis energy motion force heat "
        "light sound electricity magnet gravity planet earth sun moon "
        "star ocean mountain river desert climate weather food health "
        "body heart brain bone muscle cell atom element compound "
        "solution acid base speed mass volume length width height "
        "area perimeter angle triangle circle square rectangle "
        "addition subtraction multiplication division fraction number "
        "sum difference product quotient out riyadh jeddah saudi arabia "
        "english arabic science math mathematics history geography "
        "biology chemistry physics reading writing listening speaking "
        "first second third fourth fifth final last new old big small "
        "long short high low fast slow strong weak hot cold forty eighty twenty thirty fifty sixty seventy ninety hundred thousand participants participant today tomorrow points point notebook theme climate farming effects effect attendance assessment discussion topic reminder bring fifteen sixteen seventeen eighteen nineteen daily life rivers river mountains mountain around us plants plant animals animal gardens garden heading spring safety warning do not touch equipment during experiment keep workspace clean times calculator "
        "microsoft excel word powerpoint outlook teams zoom chrome edge "
        "firefox windows google drive gmail youtube whatsapp telegram "
        "photoshop illustrator autocad matlab spss moodle blackboard "
        "canvas schoology notepad paint settings explorer file files "
        "ocr pdf html scorm standard history "
        "folder desktop download downloads documents pictures music "
        "videos home search menu help about version update install "
        "uninstall login logout sign account profile dashboard portal").split()}
    _clean_all = ({norm(x) for x in _AR_SUBJECT_VALUE
                   | _AR_NOT_NAME_VALUE | _NOT_NAME_VALUE}
                  | _ar_verbs | _en_verbs | _ar_common | _en_common)
    _ar_first = {norm(x) for x in (
        "محمد أحمد خالد عبدالله عبد الله فهد سعود سلمان فيصل تركي "
        "نايف بندر سلطان ماجد راكان زياد يزيد مشعل طلال هاني سامي "
        "رامي كريم عمر يوسف إبراهيم إسماعيل حسن حسين علي وليد طارق "
        "عماد نبيل سمير فادي هيثم باسل أيمن أنس بلال حمزة زيد سيف "
        "نوف سارة نورة هيا ريم لمى دانة جود لين تالا مريم فاطمة "
        "خديجة عائشة حصة منيرة الجوهرة العنود لطيفة شيخة موضي هيفاء "
        "سطام ناصر راشد حمد سعد مساعد مقرن متعب نواف فايز غازي "
        "برهوم قسطنطين جورج ميشال أنطوان إلياس بطرس يوسف حنا سالم هند رامي ليان رائد عمار وليد ماجد عمر يوسف طارق زياد جابر حاتم لمياء كريم سلام نور").split()}

    def _bare(token):
        text = norm(token)
        for prefix in ("وال", "ال", "و"):
            if text.startswith(prefix) and len(text) > len(prefix) + 1:
                return text[len(prefix):]
        return text

    def _is_common(token):
        text = norm(token)
        return (text in _clean_all or _bare(token) in _clean_all
                or ("ال" + text) in _clean_all
                or ("ال" + _bare(token)) in _clean_all
                or text.lstrip("و") in _clean_all
                or text.rstrip("s") in _clean_all)

    def _is_surname(token):
        text = norm(token)
        return (text.startswith("ال") and text.endswith("ي")
                and len(text) >= 5 and not _is_common(token))

    def _value_sensitive(tokens, label_tokens=()):
        toks = [t for t in tokens if any(c.isalnum() for c in t)]
        if not toks:
            return False
        norms = [norm(t) for t in toks]
        if all(n in _NOT_SECRET_VALUE for n in norms):
            return False
        # معرّف وحيد: بريد/هاتف/رقم طويل/كود مجمّع
        for t in toks:
            if _EMAIL.search(t) or _PHONE.search(t):
                return True
            digits = sum(c.isdigit() for c in t)
            if digits >= 6 and digits >= len(norm(t)) - 2:
                return True
            if _GROUPED_CODE.search(t.upper()):
                return True
        if all(re.fullmatch(r"[A-Za-z]{1,4}-?\d{2,4}", t.strip(".,:;()[]"))
               for t in toks):
            return False  # رمز مقرر/شعبة قصير لا معرّف شخص
        # فعل أمر أول بلا علامة اسم بعده = تعليمة نظيفة
        if norms[0] in _ar_verbs or norms[0] in _en_verbs:
            if not any(_is_surname(t) or norm(t) in _ar_first
                       for t in toks[1:]):
                return False
        # دلالة وسم غير دور: رخصة وصفية/حقل مطلوب/رمز مقرر مقسوم/
        # اقتباس طويل — قيمة وصفية لا اسم، ما لم تحمل علامة اسم صريحة
        _ln = {norm(t) for t in label_tokens}
        if _ln & {"license", "licence", "رخصة", "الترخيص", "ترخيص"} and \
                norms[0] in ("valid", "expired", "active", "سارية",
                             "منتهية", "فعالة", "mit", "apache", "gpl"):
            return False
        if _ln & {"field", "حقل"} and norms[0] in (
                "required", "optional", "مطلوب", "اختياري"):
            return False
        if len(toks) >= 2 and re.fullmatch(
                r"[A-Za-z]{2,4}", toks[0].strip(".,:;()[]")) and \
                re.fullmatch(r"\d{2,4}", toks[1].strip(".,:;()[]")) and \
                not any(_is_surname(t) or norm(t) in _ar_first
                        for t in toks[2:]):
            return False
        if _ln & {"quote", "اقتباس", "حكمة", "مقولة"} and \
                len(toks) >= 5 and not any(
                    _is_surname(t) or norm(t) in _ar_first for t in toks):
            return False
        # وسم غير دور (رخصة/حاسبة/حقل/خطوة) + قيمة وصفية طويلة
        # بلا علامة اسم صريحة ولا نمط اسم إنجليزي كلمتين كبيرتين
        if _ln & {"license", "licence", "رخصة", "الترخيص", "ترخيص",
                  "calculator", "حاسبة", "field", "حقل",
                  "step", "خطوة"} and len(toks) >= 3 and not any(
                _is_surname(t) or norm(t) in _ar_first
                or norm(t) in ("بن", "ابن", "بنت") for t in toks):
            _cap = [t for t in toks
                    if str(t).strip(".,:;()[]«»")[:1].isupper()
                    and norm(t) and norm(t)[0].isascii()
                    and not _is_common(t)]
            if len(_cap) <= 1:
                return False
        # دلالة الوسم: وسم موضوع/عنوان قيمته عنوان لا اسم،
        # ووسم عدد قيمته عدد مكتوب — قاعدة لا قائمة مفردات.
        label_norms = {norm(t) for t in label_tokens}
        topic_label = bool(label_norms & {
            "عنوان", "محور", "موضوع", "فكرة", "ملخص", "شرح", "ندوة",
            "الندوة", "ورشة", "محاضرة", "جلسة", "نقاش", "title",
            "topic", "theme", "focus", "heading", "summary",
            "discussion", "seminar", "workshop", "lecture",
            "session", "overview", "introduction", "forum",
            "conference", "symposium", "منتدى", "ملتقى", "مؤتمر"})
        if topic_label and not any(
                norm(t) in _ar_first for t in toks) and not (
                len(toks) <= 3 and _is_surname(toks[-1])):
            cap_unknown = [
                t for t in toks
                if str(t).strip(".,:;()[]«»")[:1].isupper()
                and norm(t) and norm(t)[0].isascii()
                and not _is_common(t)]
            if len(cap_unknown) <= 1:
                return False
        if label_norms & {"خطوة", "step"} and norms[-1] in (
                "اولا", "first"):
            return False
        if label_norms & {"مجموع", "عدد", "total", "count"} and (
                (len(norms) >= 2 and norms[1] in ("عشرة", "عشر")) or
                norms[0] in ("ست", "خمس", "ثلاث", "أربع", "سبع", "ثماني", "احدى", "احد",
                             "ثمان", "تسع", "عشر", "عشرة", "عشرون",
                             "one", "two", "three", "four", "five",
                             "six", "seven", "eight", "nine", "ten",
                             "eleven", "twelve", "thirteen",
                             "fourteen", "fifteen", "sixteen",
                             "seventeen", "eighteen", "nineteen",
                             "twenty", "thirty", "forty", "fifty")
                or norms[0].isdigit()):
            return False
        # علامات اسم صريحة
        if any(_is_surname(t) for t in toks):
            return True
        if any(n in ("بن", "ابن", "بنت", "آل") for n in norms):
            return True
        # كل الكلمات معروفة نظيفة ولو إحداها اسم أول شائع
        # («خمس عشرة حصة في الفصل» حصة كلمة لا اسم هنا).
        if all(_is_common(t) or norm(t) in
               {norm(x) for x in _AR_PREP_VALUE} for t in toks):
            return False
        if norms[0] in _ar_first:
            return True
        if len(toks) >= 2 and any(n in _ar_first for n in norms):
            return True
        # كلمة إنجليزية مجهولة (بحرف كبير أو كل القيمة مجهولة)
        en_toks = [t for t in toks
                   if norm(t) and norm(t)[0].isascii()
                   and norm(t)[0].isalpha()]
        # جملة شرح طويلة (≥8 كلمات) بكلمات معروفة وبلا علامة
        # اسم صريحة نظيفة؛ الاسم الطويل كله مجهول/بن/لقب.
        if len(toks) >= 8 and sum(
                1 for t in toks if _is_common(t)) >= 2:
            return False
        cap_unknown_en = [
            t for t in en_toks
            if str(t).strip(".,:;()[]«»")[:1].isupper()
            and not _is_common(t)]
        if cap_unknown_en:
            # عنوان إنجليزي: كلمة كبيرة واحدة وبقية صغيرة معروفة
            # («Climate effects on farming») نظيف لا اسم.
            rest = [t for t in toks if t not in cap_unknown_en]
            if len(cap_unknown_en) == 1 and rest and all(
                    (_is_common(t) or norm(t) in
                     {norm(x) for x in _AR_PREP_VALUE})
                    and not str(t).strip(
                        ".,:;()[]«»")[:1].isupper()
                    for t in rest):
                return False
            return True
        # نظيف صريح: كل الكلمات معروفة/موضوع/تاريخ/عدد، أو
        # حرف جر مع كلمات معروفة، أو أغلبية معروفة بلا علامة اسم
        if all(_is_common(t) or norm(t) in
               {norm(x) for x in _AR_PREP_VALUE} for t in toks):
            return False
        # درجة/عدد/تاريخ قصير مع كلمات معروفة («Score: 95%»/
        # «Section 3») نظيف؛ الرقم الطويل عولج معرّفًا أعلاه.
        def _numeric_clean(t):
            text = norm(t)
            return bool(text) and all(
                c.isdigit() or c in "-/:%.," for c in text)
        if all(_is_common(t) or _numeric_clean(t) or norm(t) in
               {norm(x) for x in _AR_PREP_VALUE} for t in toks):
            return False
        known = sum(1 for t in toks if _is_common(t))
        if known and known >= len(toks) - 1 and len(toks) >= 3:
            return False
        if any(norm(t) in {norm(x) for x in _AR_PREP_VALUE}
               or norm(t) in ("in", "on", "of", "and", "for",
                               "with", "to", "from", "by", "at",
                               "around", "during", "before", "after")
               for t in toks) and known >= 2:
            return False
        # جملة طويلة بكلمات معروفة وحرف جر/فعل وبلا علامة اسم
        # (تحذير/شرح) ليست قيمة اسم، ولو فيها مجهولات شائعة.
        if len(toks) >= 5 and known >= 2 and any(
                norm(t) in {norm(x) for x in _AR_PREP_VALUE}
                or norm(t) in _ar_verbs or norm(t) in _en_verbs
                for t in toks):
            return False
        # غامض: fail-closed للمراجعة البشرية
        return True

    _seps = ":：|=—–-/>»•;,،؛"
    for row_index, row in enumerate(rows):
        tokens = [str(w.get("text", "")) for w in row]
        if not tokens:
            continue
        # قيمة داخل أقواس: «وسم (قيمة)» / «وسم [قيمة]»
        bracket_at = next(
            (i for i, t in enumerate(tokens)
             if ("(" in t or "[" in t) and i > 0), None)
        if bracket_at is not None:
            inside = []
            for j in range(bracket_at, len(tokens)):
                inside.append(tokens[j])
                if ")" in tokens[j] or "]" in tokens[j]:
                    break
            if _value_sensitive(inside, tokens[:bracket_at]):
                boxes.extend(row[bracket_at:bracket_at + len(inside)])
            continue
        # أول فاصل: مستقل أو ملتصق بنهاية/داخل توكن
        split = None          # (left_end, right_start, attached_end)
        split_done = False
        for i, t in enumerate(tokens):
            stripped = t.strip()
            if stripped and all(c in _seps + "()[]" for c in stripped):
                split = (i, i + 1, False)
                break
            sep_at = next((k for k, c in enumerate(t) if c in _seps),
                          None)
            if sep_at is None or sep_at == 0:
                continue
            head, tail = t[:sep_at], t[sep_at + 1:]
            if not any(c.isalnum() for c in head):
                continue
            if t[sep_at] in "»«" and not tail.strip(".,:;()[]»«"):
                continue  # علامة اقتباس ختامية لا فاصل وسم
            # زر حاسبة «M-» عامل لا فاصل وسم
            if t[sep_at] in "-=" and len(head) < 2:
                continue
            # وقت «00:03» فاصل رقمي لا وسم
            if head.strip().isdigit() and tail.strip().isdigit():
                continue
            if tail.strip(".,:;()[]»«"):
                # «Barber:Zorvan» قيمة تبدأ داخل التوكن نفسه
                if _value_sensitive([tail] + tokens[i + 1:], tokens[:i] + [head]):
                    boxes.extend(row[i:])
                elif _value_sensitive(tokens[:i] + [head]):
                    boxes.extend(row[:i + 1])
                split_done = True
                break
            split = (i + 1, i + 1, True)
            break
        if split_done:
            continue
        if split is None:
            # بلا فاصل: لاحقة اسم بلقب عائلة أو كلمات إنجليزية
            # مجهولة بحرف كبير بعد وسم، أو بادئة اسم قبل وسم معرّف
            surname_at = next(
                (i for i, t in enumerate(tokens)
                 if i > 0 and _is_surname(t)), None)
            if surname_at is not None:
                if surname_at < len(tokens) - 1:
                    # «سطام العنزي حارس البوابة» القيمة بادئة
                    start = surname_at
                    while start > 0 and (
                            norm(tokens[start - 1]) in _ar_first
                            or norm(tokens[start - 1])
                            in ("بن", "ابن")
                            or not _is_common(tokens[start - 1])):
                        start -= 1
                    boxes.extend(row[start:surname_at + 1])
                    continue
                start = surname_at
                while start > 1 and (
                        norm(tokens[start - 1]) in _ar_first
                        or norm(tokens[start - 1]) in ("بن", "ابن")
                        or not _is_common(tokens[start - 1])):
                    start -= 1
                if _value_sensitive(tokens[start:]):
                    boxes.extend(row[start:])
                continue
            # قيمة عربية بلا فاصل: اسم أول أخيرًا بعد وسم معرّف
            # («بواب العمارة سالم») أو أولًا قبل وسم معرّف
            # («هند القاسم مصممة الأزياء»).
            if len(tokens) >= 3 and norm(tokens[-1]) in _ar_first \
                    and any(norm(t).startswith("ال")
                            for t in tokens[:-1]):
                boxes.extend(row[-1:])
                continue
            if len(tokens) == 3 and not _is_common(tokens[-1]) \
                    and not norm(tokens[-1]).startswith("ال") \
                    and norm(tokens[1]).startswith("ال"):
                boxes.extend(row[-1:])
                continue
            if len(tokens) == 3 and not _is_common(tokens[0]) \
                    and not norm(tokens[0]).startswith("ال") \
                    and norm(tokens[2]).startswith("ال"):
                boxes.extend(row[:1])
                continue
            if len(tokens) >= 4 and norm(tokens[0]) in _ar_first \
                    and norm(tokens[1]).startswith("ال") \
                    and not _is_common(tokens[1]) \
                    and any(norm(t).startswith("ال")
                            for t in tokens[2:]):
                boxes.extend(row[:2])
                continue
            if len(tokens) >= 3 and not _is_common(tokens[0]) \
                    and not norm(tokens[0]).startswith("ال") \
                    and norm(tokens[0]) not in _ar_verbs \
                    and norm(tokens[1]).startswith("ال") \
                    and not _is_common(tokens[1]) \
                    and any(norm(t).startswith("ال")
                            for t in tokens[2:]):
                # «أيهم السقاف مصمم القبة» اسم بادئ + وسم
                boxes.extend(row[:2])
                continue
            cap_unknown = [
                i for i, t in enumerate(tokens)
                if str(t).strip(".,:;()[]«»")[:1].isupper()
                and len(norm(t)) >= 3
                and norm(t) and norm(t)[0].isascii()
                and not _is_common(t)]
            if len(tokens) >= 3 and cap_unknown and \
                    cap_unknown[-1] == len(tokens) - 1 and \
                    norm(tokens[0]) not in _ar_verbs and \
                    norm(tokens[0]) not in _en_verbs and \
                    norm(tokens[0]) not in (
                        "انقر", "اضغط", "افتح", "اختر", "اكتب"):
                # «Guard Zorvan Kelmit» آخر كلمتين قيمة؛ وسم
                # معروف الكلمات يترك كل المجهول بعده قيمة.
                # صف كله كلمات مجهولة بحرف كبير: الاتجاه غامض
                # فتُصندق كلها fail-closed.
                if len(cap_unknown) == len(tokens) and \
                        len(tokens) <= 4:
                    boxes.extend(row)
                    continue
                start = cap_unknown[0]
                if start == 0 and len(cap_unknown) >= 2 and \
                        cap_unknown[1] == 1 and len(tokens) >= 3:
                    # «Greta Holmberg Set Designer» القيمة بادئة
                    boxes.extend(row[:2])
                    continue
                if start == 0:
                    start = max(1, len(tokens) - 2)
                boxes.extend(row[start:])
            continue
        left_end, right_start, attached_end = split
        left, right = tokens[:left_end], tokens[right_start:]
        if (not attached_end and right and all(
                all(c in "+-*/=().%0123456789" for c in t.strip())
                for t in right)
                and any(any(c.isdigit() for c in t) for t in left)):
            continue  # معادلة حاسبة لا وسم وقيمة
        if not right:
            # «قيمة وسم:» قيمة قبل الوسم، أو وسم وحده وقيمته
            # في السطر التالي
            name_prefix = 0
            for i, t in enumerate(left):
                if _is_surname(t):
                    name_prefix = i + 1
                    break
                if norm(t) in _ar_first or (
                        i > 0 and name_prefix == i
                        and not _is_common(t)
                        and not norm(t).startswith("ال")):
                    name_prefix = i + 1
                else:
                    break
            if 0 < name_prefix < len(left) and \
                    _value_sensitive(left[:name_prefix]):
                boxes.extend(row[:name_prefix])
            elif row_index + 1 < len(rows):
                nxt = rows[row_index + 1]
                nxt_tokens = [str(w.get("text", "")) for w in nxt]
                if _value_sensitive(nxt_tokens, left) and not any(
                        norm(t) in _ar_verbs or norm(t) in _en_verbs
                        for t in nxt_tokens[:1]):
                    boxes.extend(nxt)
            continue
        if not left:
            continue
        right_sensitive = _value_sensitive(right, left)
        left_sensitive = _value_sensitive(left, right)
        # حماية حبر الجيران: ذيل كلمات نظيفة معروفة بعد الاسم
        # («Test Person Photosynthesis Chapter Five») لا يُبتلع،
        # بلا سقف على كلمات الاسم المجهولة نفسها.
        right_end = len(row)
        while right_end - right_start > 1 and _is_common(
                tokens[right_end - 1]) and _value_sensitive(
                tokens[right_start:right_end - 1]):
            right_end -= 1
        # فاصل ملتصق بنهاية الوسم («Gatekeeper: قيمة») يثبّت
        # الاتجاه؛ فاصل مستقل مع قيمة يسارًا ووسم مفرد يمينًا
        # («Zorvan Kelmit : Gatekeeper») يعكسه.
        if attached_end:
            if right_sensitive:
                boxes.extend(row[right_start:right_end])
            continue
        def _marker_score(segment):
            return sum(
                3 if _is_surname(t) else
                2 if norm(t) in _ar_first else
                2 if any(c.isdigit() for c in t) else
                1 if (str(t).strip(".,:;()[]")[:1].isupper()
                      and norm(t) and norm(t)[0].isascii()
                      and not _is_common(t)) else 0
                for t in segment)
        # جهة علامة الاسم الأقوى هي القيمة («نوف الشمري -
        # مشرفة الرحلة»)، وعند التعادل القيمة يمين الفاصل.
        if left_sensitive and _marker_score(left) >= 2 and \
                _marker_score(left) > _marker_score(right) and (
                right_sensitive or any(
                    _is_surname(t) or norm(t) in _ar_first
                    for t in left)):
            boxes.extend(row[:left_end])
        elif right_sensitive and left_sensitive and \
                _marker_score(left) == _marker_score(right):
            # جهتان متعادلتا العلامة: fail-closed للجهتين
            boxes.extend(row[:left_end])
            boxes.extend(row[right_start:right_end])
        elif right_sensitive and not (
                len(right) == 1 and len(left) >= 2 and left_sensitive
                and not any(c.isdigit() for c in right[0])):
            boxes.extend(row[right_start:right_end])
        elif left_sensitive and _marker_score(left) >= 2 and not (
                {norm(t) for t in left} & {
                    "seminar", "focus", "topic", "title", "theme",
                    "heading", "summary", "discussion", "workshop",
                    "lecture", "session", "عنوان", "محور", "موضوع",
                    "ندوة", "الندوة", "ورشة", "محاضرة"}):
            boxes.extend(row[:left_end])
    # إزالة تكرار بصندوق الموقع
    seen, unique = set(), []
    for box in boxes:
        key = (str(box.get("text", "")), float(box.get("left", 0)),
               float(box.get("top", 0)))
        if key not in seen:
            seen.add(key)
            unique.append(box)
    return unique



def repair_labelled_names(path, words) -> list:
    """يموّه قيمة الاسم الموسوم بدور في اللقطة نفسها ويرجع الباقي.

    الطمس على صناديق كلمات القيمة وحدها بهامش blur_boxes المحدود،
    فحبر الجيران والرسم خارجها باقٍ. بلا قيمة موسومة لا لمس للملف.
    """
    words = list(words or [])
    boxes = labelled_name_value_boxes(words)
    if not boxes:
        return words
    from video.redact import blur_boxes

    blur_boxes(Path(path), [dict(box) for box in boxes])
    boxed = {(str(box.get("text", "")), float(box.get("left", 0)),
              float(box.get("top", 0))) for box in boxes}
    label_tokens = set(_EN_NAME_LABELS) | {
        "المعلم", "المعلمة", "الطالب", "الطالبة", "المحاضر",
        "المحاضرة", "المتحدث", "المتحدثة", "المقدم", "المشارك",
        "المشاركة", "المشرف", "المشرفة", "الموظف", "الموظفة",
        "المستخدم", "الاسم", "المدير", "المديرة", "الأستاذ",
        "الأستاذة", "المدرس", "المدرسة", "المدرب", "المدربة",
        "المراقب", "المراقبة"}
    def _is_label(word):
        text = str(word.get("text", "")).strip(".,:;()[]|=-—–/>»•،؛·~*#@…：").casefold()
        return text in label_tokens
    return [word for word in words
            if (str(word.get("text", "")), float(word.get("left", 0)),
                float(word.get("top", 0))) not in boxed
            and not _is_label(word)]


def sanitize_ocr_text(text: str) -> str:
    """ينقّي ``ocr_text`` قبل حفظه بمجلد العميل (B1: «سات»).

    سطر يحمل بيانًا حساسًا بمعيار البوابة يسقط كله — نص الشاشة
    إثراء، وسطرٌ مشتبه أرخص من اسم مسرب في ملف العميل. ما عدا
    ذلك يبقى كما هو حرفيًا.
    """
    if not text:
        return text or ""
    lines = str(text).splitlines()
    kept = []
    skip = 0
    for i, line in enumerate(lines):
        if skip:
            skip -= 1
            continue
        nxt = i + 1
        while nxt < len(lines) and not lines[nxt].strip():
            nxt += 1
        # إسقاط الزوج فقط إن ظهر الحساس من اجتماع السطرين (وسم
        # بسطر وقيمته بالتالي)؛ إن كان التالي حساسًا وحده سقط
        # وحده وبقي سطر نظيف قبله («SCREEN…» قبل «المقدمة سات»).
        if (line.strip() and len(line.split()) <= 8
                and nxt < len(lines)
                and not scan_final_text(lines[nxt])
                and (not scan_final_text(line)
                     or line.strip().endswith((":", "：", "=", "|")))
                and scan_final_text(line + "\n" + lines[nxt])):
            skip = nxt - i
            continue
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
    """عدد المفحوصة (int للمنادين القائمين) + المحجوبة لتعذّر قراءتها."""

    withheld: list

    def __new__(cls, checked: int = 0, withheld=None):
        obj = super().__new__(cls, checked)
        obj.withheld = list(withheld or [])
        return obj

    @property
    def checked(self) -> int:
        return int(self)


def verify_final_frames(frames: Sequence, images_dir: Path, *,
                        ocr_fn: Optional[Callable] = None,
                        cancel_check: Optional[Callable[[], None]] = None,
                        strict_missing: bool = True,
                        known_readings: Optional[dict] = None,
                        proven_ok_without_ocr: bool = False,
                        on_unreadable: str = "withhold"
                        ) -> GateResult:
    """يعيد قراءة كل لقطة خارجة بعد تمويهها؛ تسريب واحد يوقف الكل.

    ``frames`` لقطات ستدخل مخرجًا فعلًا (المحجوبة أصلًا لا تخرج
    فلا تُفحص هنا). يعيد عدد اللقطات المفحوصة فعليًا في هذه
    الجولة (المختومة ببصمة مطابقة تُتخطى). يرفع
    ``MaskingGateError`` مسميًا اللقطة والتوقيت والنوع دون القيمة.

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
    for frame in frames:
        if cancel_check is not None:
            cancel_check()
        _rel = str(getattr(frame, "filename", ""))
        path = Path(images_dir) / _rel
        if Path(_rel).is_absolute() or ".." in Path(_rel).parts:
            raise MaskingGateError(
                "بوابة التمويه: مسار لقطة خارج مجلد الصور — "
                "مُنع خروج المخرج.")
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
        known = (known_readings or {}).get(_rel) or (known_readings or {}).get(path.name)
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
                continue
            text, words = result
        hits = scan_final_text(str(text), words)
        # Q10: الاسم الموسوم بدور يُموَّه في اللقطة نفسها ثم تُعاد
        # قراءتها OCR، بدل حجب المخرج كله E8003؛ بقي مقروءًا بعد
        # المحاولات = حجب fail-closed. أي نوع حساس آخر كما كان.
        for _attempt in range(3):
            if not (hits and words and {hit.kind for hit in hits} <= {
                    "labelled_name", "person_name"} and
                    labelled_name_value_boxes(list(words))):
                break
            remaining = repair_labelled_names(path, list(words))
            if len(remaining) == len(list(words)):
                break
            digest = _stamp(path)
            frame.checksum = digest
            if known is not None and known[0] != digest and \
                    ocr_fn is None and engine_unavailable:
                hits = scan_final_text("", remaining)
                break
            result = reader(path)
            if getattr(result, "failed", False):
                # تعذّر التحقق بعد لمس الصورة: حجب اللقطة وحدها
                # fail-closed، لا ختم نجاح على remaining المصنوع
                logger.warning(
                    "بوابة التمويه: تعذّرت إعادة قراءة %s بعد "
                    "إصلاح اسم موسوم — حُجبت وحدها.", path.name)
                withheld.append(frame)
                hits = []
                stamp_gate = False
                break
            text, words = result
            hits = scan_final_text(str(text), words)
        checked += 1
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
        if stamp_gate:
            frame.gate_checksum = digest
    return GateResult(checked, withheld)


#: اسم قائم في main لصناديق قيمة الاسم الموسوم بدور
labelled_name_boxes = labelled_name_value_boxes
