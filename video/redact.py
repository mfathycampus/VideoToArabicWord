"""إخفاء أسماء الأشخاص من لقطات الشاشة ونصّها.

سبب وجوده: تسجيل «متابعة تحضير المعلمين» يعرض قائمة معلّمات بأسمائهن
الكاملة وحالة تحضير كلٍّ منهن («Not Met»، «0 / 5 Lessons»). المستند
يُوزَّع ويُرفع حزمة SCORM، فخرجت الأسماء في اللقطات، وفي نصّ الشاشة تحت
كل صورة، وفي مسرد الحزمة التعليمية («Alhanouf Alsubaie»).

**الكشف تقديري ومكتوب على هذه الحدود:**

* يلتقط أسماء بالحروف اللاتينية كما تعرضها أنظمة المدارس: سطرٌ من
  كلمتين إلى أربع، كلٌّ منها تبدأ بحرف كبير، وليس فيها كلمة واجهة معروفة
  (``_UI_WORDS``) — و«Abdullah Omran» يُموَّه و«Math Education» يبقى.
* والأسماء العربية: اسم أول معروف + كلمة عربية، أو بعد وسم «الاسم:»،
  والثلاثي عبر اسم الأب حتى اللقب، والمجهول الأول المنتهي بلقب
  معرّف في صفّ جدول، وعمود اسمٍ دلّت عليه ترويسة جدول يُغطّى كله
  في كل صف تحته ولو لم يُقرأ الاسم (T-03).
* وعناوين البريد الإلكتروني، والأفاتار الملاصق للاسم في القوائم.
* حدود معلنة: اسم عربي خارج القائمة وبلا وسم وبلا سياق جدول/عمود
  قد ينجو،
  والأسماء المنطوقة في الكلام تعالجها تعليمة الصياغة (``ai/rewriter.py``)
  وتنقية النص قبل الإرسال السحابي.

والخطأ في اتجاه التمويه أرخص: كلمة واجهة مموَّهة لا تضرّ قارئًا،
واسمٌ مكشوف لا يُستردّ بعد التوزيع.
"""
from __future__ import annotations

import re
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterable, List

from utils.logger import logger

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_NAME_WORD = re.compile(r"^[A-Z][A-Za-z'\-]{1,}$")
_LOWER_NAME_WORD = re.compile(r"^[a-z][a-z'\-]{2,}$")

#: كلمات واجهة وتعليم شائعة. أي سطر فيه واحدة منها ليس اسم شخص.
_UI_WORDS = {w.lower() for w in """
    Admin Account Activity All Arabic Art Assessment Assessments Attached Back
    Boys Biology Calendar Cancel Chemistry Class Classes Close Comment Comments
    Computer Criteria Curriculum Dashboard Day Days Delete Edit Education
    Elementary English Feedback File Filter French Friday Geography Girls Grade
    Group Groups Help High History Holy Home Instruction Islamic Kg Lesson
    Lessons Math Mathematics Menu Met Middle Monday Month Music New Next Not
    Physical Physics Plan Planned Planner Pending Primary Quran Reports Reset
    Resources Saturday School Schools Science Search Section Select Settings
    Share Shared Social Studies Subject Sunday Support Teacher Teachers This
    Thursday Timeline Today Tuesday Unit Units Upload View Wednesday Week Weekly
    Welcome With Your Assessments Activity Month Year Page Status Total Report
    January February March April May June July August September October
    November December Sep Oct Nov Dec Jan Feb Mar Apr Jun Jul Aug
    Summary Details Overview Profile Logout Login Sign Student Students Parent
    Parents Staff Principal Department Library Sports Health Technology
    Reviewers Reviewer Participants Participant Chat Meeting Meetings
    Present Absent Late Attendance Dashboard Reports
    Modify Course Courses Schedule Schedules Add Save Submit Update Create
    Remove Delete Edit View Open Close Back Next Previous Continue Confirm
""".split()}


#: أسماء أوّل شائعة بالحرف اللاتيني كما تكتبها أنظمة المدارس في الخليج
#: ومصر. **دليلٌ إيجابي** على أن السطر اسم شخص — لا يكفي أن يكون كلمتين
#: بحرفٍ كبير. قيس على تسجيلٍ حقيقي: شرط «حرف كبير وليس كلمة واجهة»
#: وحده موّه قائمة تطبيقات PowerSchool كلّها («Performance Matters»،
#: «Schoology Learning»، «McGraw Hill»، «Local Disk») — أي الخطوة التي
#: يشرحها الفيديو نفسها — فخرج الدليل بقائمة مموّهة.
_FIRST_NAMES = {w.lower() for w in """
    Abdullah Abdulaziz Abdulrahman Abdulrahim Abdulkarim Abdelrahman Abrar
    Adel Adwaa Afnan Ahad Ahmad Ahmed Aisha Aishah Alaa Ali Amal Amani Amira
    Amjad Amna Amr Anas Anwar Arwa Asma Asmaa Ayman Aziz Bader Badr Bandar
    Bashayr Bashair Basma Bayan Dalal Dalia Dana Deema Deemah Diana Dina Duaa
    Eman Emad Faisal Fahad Fahd Fatima Fatimah Fatma Ghada Hadeel Hala Hamad
    Hamza Hanan Hani Haya Hayat Hessa Hind Huda Hussain Hussein Hassan Ibrahim
    Iman Jana Joud Jawaher Jamila Khaled Khalid Khadija Lama Lamya Latifa Layla
    Leena Lina Maha Mahmoud Majed Manal Mansour Marwa Maryam Mariam Mashael
    Mohammed Mohamed Muhammad Mohammad Mona Muna Mustafa Nada Nasser Nawaf
    Nawal Njoud Noura Nora Norah Nouf Nour Noor Omar Osama Rakan Rana Rania
    Rawan Razan Reem Reema Rehab Saad Saeed Saleh Salem Salma Salman Samar
    Samir Sara Sarah Saud Shahad Shaima Sultan Taghreed Tariq Turki Waad Wafa
    Waleed Walid Yasser Yousef Yosef Yousif Youssef Zainab Zeinab Ziad Hanouf
    Johara Ghadeer Wejdan Abeer Asia Alia Aliyah Reham Ruba Shatha Somaya
    Mohamad Mohamd Mohammad Muhammed Hany Hanaa Hana Hesham Hisham Ashraf
    Magdy Magdi Maged Majid Asser Tamer Sherif Karim Kareem Mostafa Moustafa
    Hazem Wael Ehab Essam Gamal Hossam Hussam Ramy Rami Sameh Tarek Eid
    Deyaa Diaa Atef Adham Medhat Refaat Osman Othman Yasmin Yasmine Shaimaa
    Heba Doaa Nermeen Nesma Rasha Randa Walaa Wafaa Eslam Ismail Yehia Yahya
    Zakaria Abdallah Abdelaziz Sayed Fathy Fathi Mohsen Mohsin Hamdy Hamdi
    Ragab Ramadan Shaaban Sabry Sabri Sobhy Ashour Nabil Nabeel Maher
    Mamdouh Hatem Helmy Galal Bassem Basem Hussien Hosny Kamal Lotfy Mounir
    Nader Naser Raafat Reda Sameer Samy Sami Shady Shadi Tawfik Zaki Nasr
    Hamada Esraa Israa Nahla Noha Nagwa Naglaa Hend Hadeer Hager Omnia Radwa
    Salwa Sanaa Nashwa Enas Inas Manar Menna Rahma Shereen Sherine Mohanad
    Muhannad Moaz Muath Obada Amgad Ayman Marwan Hesha Asham Shoubak
    Priya Anjali Deepa Rahul Amit Rajesh Sunita Kavita Arjun Vikram Sneha
    Pooja Rohit Neha Zayden Jayden Aiden Kayden Brayden
""".split()}

#: أسماء أوّل تُطابق كلمة واجهة أو جغرافيا — لا تكفي وحدها دليلًا حين
#: تظهر كلمةً منفردة (``_single_name_tokens``).
_AMBIGUOUS_SINGLE = {"asia", "dana", "hala", "nada", "amal", "jana", "mona",
                     "hayat", "bayan", "noor", "nour", "reem", "lama", "haya"}

#: اسم عرضٍ مقصوص بنقاط كما تعرضه بطاقات المشاركين في Teams/Zoom:
#: «Hanaa...»، «Mohame…». رُصد على تسجيل اجتماع حقيقي: 128 لقطة فيها
#: لوحة مشاركين، والأسماء المقصوصة نجت من التمويه لأن الكاشف يشترط
#: كلمتين كاملتين — وظهرت في تعليقات الصور («Mohame... Hesha»).
_TRUNCATED_NAME = re.compile(
    r"^(?:[A-Z][A-Za-z'\-]{1,14}(?:\.{2,}|…)|(?:\.{2,}|…)[A-Za-z'\-]{1,14})$")

#: وسومٌ يليها اسم شخص في أنظمة المدارس والتقييم («Signed by Mohamad
#: Ahmad on …»، «Current User» ثم الاسم في السطر التالي). الاسم هنا
#: قد يكون خارج قائمة الأسماء الأولى، والوسم وحده دليلٌ كافٍ.
_INLINE_NAME_LABELS = re.compile(
    r"^(?:by|(?:user|employee|evaluator|supervisor|teacher|name|observer|"
    r"reviewer|approver|owner|signature|instructor|student|presenter|"
    r"lecturer|speaker|host|participant|author|trainer|tutor|principal):)$",
    re.I)
_LINE_NAME_LABELS = re.compile(
    r"^(?:current user|submitted by|signed by|created by|modified by|"
    r"approved by|assigned to|assigned by|evaluator|supervisor|observer|"
    r"employee|employee name|teacher|teacher name|staff name|full name|"
    r"user name|name|reviewer|approver|instructor|student|presenter|"
    r"lecturer|speaker|host|participant|author|trainer|tutor|principal|"
    r"instructor name|student name)\s*:?$", re.I)
#: بادئات الأنساب: Alsubaie، AlOtaibi، Elashry، Abunayyan، Bin، Abdel….
_SURNAME = re.compile(r"^(?:al|el|abu|bin|abd|ibn)[a-z]{3,}$", re.I)


#: كلمات إنجليزية تبدأ بالبادئات نفسها وليست أنسابًا.
_NOT_SURNAME = {w.lower() for w in """
    allow allowed allows also already almost alternate alternative although
    always altogether alert alerts algebra algorithm album alumni alphabet
    alphabetical alignment aligned else elsewhere element elements elective
    electives electric electronic eligible eligibility elapsed elementary
    binary binder binders ibnsina abduct
""".split()}


#: أسماء أولى عربية شائعة — تدقيق اليوم 2: الأسماء العربية على الشاشة
#: لم تكن تُكتشف أصلًا. الغامض منها (نور/أمل/حياة) لا يكفي منفردًا.
_AR_FIRST_NAMES = {w for w in """
    محمد أحمد محمود مصطفى إبراهيم خالد عبدالله عبد الله عبد علي عمر يوسف حسن
    حسين سعيد سعد فهد فيصل ناصر سلطان تركي بدر ماجد وليد طارق سامي رامي
    كريم هشام أيمن عمرو زياد بلال حمزة أنس أسامة مروان حاتم نادر وائل
    إيهاب عادل أشرف حسام جمال رضا محسن فادي رائد سامر عزيز نواف مشعل
    فاطمة مريم عائشة خديجة سارة نوره نورة هيا لمى ريم دانة هبة منى
    أسماء آلاء دعاء رنا رشا هالة سلمى ليلى هند عبير شيماء إيمان أمل
    حنان منال دلال غادة رزان لينا ياسمين ندى سحر وفاء ريماس جود ليان
    تالا جنى ملك فرح ريتال سيدرا لطيفة حصة الجوهرة العنود موضي شيخة
    حصة نوف رهف أريج بشاير لمياء تهاني أروى رغد شهد لميس وعد ريم
    عبدالعزيز عبدالرحمن عبدالرحيم عبدالكريم عبدالمجيد عبدالإله عبدالملك
    سديم وتين هدى ريتاج لمار جوري ديمه ديمة سيلين لارا ميرا تيا إيلين
    آدم يزن ليث غيث سيف فارس زياد كنان ريان إياد لؤي قصي تميم
""".split()}
_AR_AMBIGUOUS = {"عبد", "نور", "أمل", "حياة", "بيان", "جود", "وعد", "فرح", "ملك",
                 "شهد", "سحر", "هبة", "رنا", "ليان", "جنى"}
#: كلمات واجهة عربية لا تُعدّ جزءًا من اسم.
_AR_UI_WORDS = {w for w in """
    الرئيسية الإعدادات التقارير الطلاب المعلمين المعلمات الحضور الغياب
    الدرجات الجدول الفصل المدرسة الصفحة البحث القائمة الملفات الرسائل
    الإشعارات الحساب تسجيل الدخول الخروج الحفظ الإلغاء التعديل الحذف
    إضافة عرض الكل اليوم الأسبوع الشهر السنة التاريخ الوقت الحالة
    النشط غير مكتمل حاضر غائب متأخر الدرس الواجب الاختبار النتيجة
    المجموع المتوسط النسبة العدد الاسم الأسماء المستخدم الموظف الطالب
    المعلم المشرف المدير ولي الأمر الجهة العميل الشركة القسم الإدارة
    إعدادات المعروض الكامل صفحة تاريخ بتاريخ البريد الهاتف المعلمة
    المحادثة المشاركون المشاركين الحاضرون الغائبون المتأخرون لوحة
    بواسطة الحالية الحالي الخطة دقيقة شهر ريال السعر سعر الباقة
    حاضر غائب متأخر الحضور الغياب متابعة مراجعة تقرير أداء النهائي
    الرئيسية الأسبوعي الأسبوعية تسجيل دخول آخر من الرياض الفاتورة بيانات
    العميل العملاء المبلغ الإجمالي الكمية قيمة ضريبة خصم مجموع حفظ إلغاء
    تأكيد اختر اضغط التحضير الحاضرون الغائبون المتأخرون إضافة تعديل حذف
    جوال هاتف بريد إلكتروني مفتاح واجهة مسار ملف باقة كمية مبلغ إجمالي
    إصدار خطوة فاتورة قصير آخر رمز تحقق كود مرور مستخدم حساب إعدادات
    التوقيع توقيع الاسم اسم المعلم الطالب الموظف المشرف المراجع العميل
    الدرجة العلامة التقدير الشعبة المادة الحصة الفترة النسبة المئوية
    الهوية الملاحظات المستوى رقم
""".split()}
_AR_WORD = re.compile(r"^[\u0600-\u06FF]{2,}$")
_AR_LABELS = {"الاسم", "اسم", "المعلم", "المعلمة", "الطالب", "الطالبة",
              "المستخدم", "الموظف", "الموظفة", "المشرف", "المراجع",
              "المعتمد", "المالك", "التوقيع", "العميل",
              # وسوم دور في شريط اسم مشارك (D-234، T-60 على v1.30.29:
              # «المقدم أحمد التجريبي» بقي ظاهرًا كاملًا): ما بعد الوسم
              # اسمٌ ولو قرأ OCR الاسم الأول مشوّهًا خارج القائمة.
              "المقدم", "المقدمة", "المتحدث", "المتحدثة", "المشارك",
              "المشاركة", "المحاضر", "المضيف", "المضيفة", "الضيف",
              "الضيفة", "الحاضر", "الحاضرة"}
#: وسوم دور شريط الاسم وحدها تبرّر مسح ما قبلها بصريًا (D-302)؛ وسم
#: عام («الطالب») يسبقه فعل جملة عادةً فلا يُمسح ما قبله.
_AR_ROLE_LABELS = {"المقدم", "المقدمة", "المتحدث", "المتحدثة", "المشارك",
                   "المشاركة", "المحاضر", "المحاضرة", "المضيف", "المضيفة",
                   "الضيف", "الضيفة", "الحاضر", "الحاضرة"}

#: علامات اتجاه ثنائي يزرعها Tesseract حول النص المختلط («‏Noura Alharbi‏»).
#: بقاؤها ملتصقة بالكلمة كان يُسقط الاسم من كل قاعدة: لا يطابق
#: ``_NAME_WORD`` ولا قوائم الأسماء — تسربت بها أسماء جدول ومحادثة كاملة
#: في إعادة فحص اليوم 2 رغم أن OCR قرأها صحيحة.
_BIDI_MARKS = re.compile(r"[‎‏‪-‮⁦-⁩﻿]")
_TOKEN_STRIP = ".,:;()[]!|«»<>\"'‘’“”`،؛؟-–—"


def strip_bidi(text: str) -> str:
    return _BIDI_MARKS.sub("", text or "")


def _token(raw: str) -> str:
    """كلمة OCR منظّفة: بلا علامات اتجاه ولا ترقيم طرفي."""
    return strip_bidi(raw).strip().strip(_TOKEN_STRIP)


#: كلمات عربية وظيفية لا تكون جزءًا من اسم ولا تُكمل سلسلته.
_AR_STOPWORDS = {w for w in """
    من إلى على في عن أن إن ما لا لم لن هو هي كان كانت يتم تم ثم أو أم بل
    لكن حتى لدى نحو دون خلال أمام خلف فوق تحت بين غير كل أي هذا هذه ذلك
    تلك الذي التي الذين مع بعد قبل عند كما لقد قد سوف لن ليس ليست ذو ذات
    شكرا شكرًا جار جارٍ أهلا مرحبا صباح مساء اليوم غدا أمس
""".split()}
_AR_DIACRITICS = re.compile(r"[ً-ٰٟـ]")


def _ar_norm(token: str) -> str:
    """توحيد صور الحروف التي يبدّلها OCR: إ/أ/آ، ة/ه، ى/ي في الطويلة.

    «على» القصيرة تبقى كما هي كي لا تصير «علي» اسمًا، و«فتحى/تركى»
    تُقرأ «فتحي/تركي». التشكيل يُحذف («كلٌّ» ← «كل»).
    """
    token = _AR_DIACRITICS.sub("", token)
    token = token.replace("إ", "ا").replace("أ", "ا").replace("آ", "ا")
    token = token.replace("ة", "ه")
    if len(token) >= 4:
        token = token.replace("ى", "ي")
    return token


_AR_FIRST_NORM = {_ar_norm(w) for w in _AR_FIRST_NAMES}
_AR_UI_NORM = {_ar_norm(w) for w in _AR_UI_WORDS}
_AR_STOP_NORM = {_ar_norm(w) for w in _AR_STOPWORDS}
_AR_AMBIG_NORM = {_ar_norm(w) for w in _AR_AMBIGUOUS}


def _ar_is_ui(token: str) -> bool:
    norm = _ar_norm(token)
    if norm in _AR_UI_NORM or norm in _AR_STOP_NORM:
        return True
    # «للطالب/بالحضور/والفاتورة»: حرف جرّ أو عطف ملتصق بكلمة واجهة.
    for prefix in ("وال", "بال", "لل", "ال", "و", "ب", "ل"):
        if norm.startswith(prefix) and len(norm) > len(prefix) + 2:
            rest = norm[len(prefix):]
            if rest in _AR_UI_NORM or ("ال" + rest) in _AR_UI_NORM:
                return True
    return False


def _ar_first_name(token: str) -> bool:
    """اسم أول معروف، ولو التصقت به واو العطف («ونورة الحربي»)."""
    if _ar_norm(token) in _AR_FIRST_NORM:
        return True
    return (len(token) > 2 and token.startswith("و")
            and _ar_norm(token[1:]) in _AR_FIRST_NORM)


def _ar_ambiguous(token: str) -> bool:
    base = token[1:] if token.startswith("و") and len(token) > 2 else token
    return _ar_norm(base) in _AR_AMBIG_NORM


def _arabic_name_run(tokens: List[str], start: int) -> int:
    """طول اسم عربي يبدأ باسم أول معروف عند ``start`` (0 إن لم يوجد).

    الواو الملتصقة («وخالد المنصور ونورة الحربي») لا تُخرج الاسم من
    القائمة — كانت تسربًا مؤكدًا حتى بمدخلات OCR مثالية.

    الاسم الثلاثي في جداول الطلاب («سارة محمد الحربي»): اسم الأب اسمٌ
    أول معروف أيضًا، وكان كسرُ السلسلة عنده يترك اللقب ظاهرًا بجانب
    الجزء المموَّه (T-03، 2026-12-24: أسماء جزئية في 7 من 11 لقطة).
    السلسلة تمتد عبر أسماء أولى متتالية و«بن/ابن/آل» حتى اللقب
    المعرّف، وتقف عند واو العطف الملتصقة باسمٍ تالٍ (شخصٌ آخر في
    قائمة) وعند كلمات الواجهة.
    """
    if start >= len(tokens) or not _ar_first_name(tokens[start]):
        return 0
    length = 1
    for token in tokens[start + 1:start + 6]:
        if not _AR_WORD.match(token) or _ar_is_ui(token):
            break
        if len(token) > 2 and token.startswith("و") \
                and _ar_norm(token[1:]) in _AR_FIRST_NORM \
                and _ar_norm(token) not in _AR_FIRST_NORM:
            break
        length += 1
        if token.startswith("ال") and len(token) > 3 \
                and tokens[start] != "عبد":
            break
    return length


def _ar_surname_token(token: str) -> bool:
    """لقب عربي معرّف («الحربي») ليس كلمة واجهة."""
    return bool(_AR_WORD.match(token) and token.startswith("ال")
                and len(token) > 3 and not _ar_is_ui(token))


def _unknown_arabic_name_run(tokens: List[str], start: int) -> int:
    """اسم عربي أوله خارج القائمة وينتهي بلقب معرّف، في سياق جدول.

    «تولين الحربي» و«جوانا محمد القحطاني» في صف فيه رقم/حالة: اللقب
    المعرّف مع سياق الصف دليلٌ كافٍ، واشتراط اسم أول مدرج كان يترك
    أسماء الطلاب الجدد كاملةً ظاهرة (T-03). بلا سياق جدول لا يُستخدم:
    «كتاب المدرسة» عنوانٌ مشروع خارج الجدول.
    """
    token = tokens[start]
    if not _AR_WORD.match(token) or _ar_is_ui(token) \
            or _ar_surname_token(token):
        return 0
    length = 1
    for nxt in tokens[start + 1:start + 4]:
        if not _AR_WORD.match(nxt) or _ar_is_ui(nxt):
            return 0
        length += 1
        if _ar_surname_token(nxt):
            return length
    return 0


def looks_like_person_name(text: str) -> bool:
    """هل النصّ (عنوانٌ أو تعليقٌ مرشّح) اسمُ شخص أو يحمل اسمًا مقصوصًا؟"""
    tokens = [_token(t) for t in strip_bidi(text or "").split()]
    raw = strip_bidi(text or "").split()
    if any(_TRUNCATED_NAME.match(t) for t in raw):
        return True
    if any(_NAME_WORD.match(t) and t.lower() in _FIRST_NAMES
           and t.lower() not in _AMBIGUOUS_SINGLE for t in tokens):
        return True
    if any(_arabic_name_run(tokens, i) >= 2 for i in range(len(tokens))):
        return True
    if any(_ar_first_name(t) and not _ar_ambiguous(t) for t in tokens):
        return True
    for size in (4, 3, 2):
        for index in range(0, max(0, len(tokens) - size + 1)):
            if _is_name_line(tokens[index:index + size]):
                return True
    return False


def _name_run(tokens: List[str], start: int) -> int:
    """طول سلسلة كلمات تشبه اسمًا تبدأ عند ``start`` (0 إن لم توجد)."""
    length = 0
    for token in tokens[start:start + 4]:
        if not (_NAME_WORD.match(token) and len(token) >= 2
                and token.lower() not in _UI_WORDS):
            break
        length += 1
    return length


_EN_STOPWORDS = {"and", "or", "the", "of", "by", "for", "with", "in", "on",
                 "at", "to", "a", "an", "is", "are", "was", "were", "from",
                 "this", "that", "then", "open", "view", "account"}


def _name_like(token: str) -> bool:
    """كلمةٌ لاتينية يمكن أن تكون جزءًا من اسمٍ ملاصقٍ لاسمٍ مكشوف.

    كلمات الوظيفة («and» بين اسمين في سطر المراجعين) توقف الامتداد،
    وإلا ابتلع الاسمُ السطرَ كلّه وفشل حذفُه من النص لاختلاف الترقيم.
    """
    return bool((_NAME_WORD.match(token) or _LOWER_NAME_WORD.match(token))
                and len(token) >= 3 and token.lower() not in _UI_WORDS
                and token.lower() not in _EN_STOPWORDS)


def _is_person(words: List[str]) -> bool:
    return any(w.lower() in _FIRST_NAMES
               or (_SURNAME.match(w) and w.lower() not in _NOT_SURNAME)
               for w in words)


def _is_name_line(words: List[str]) -> bool:
    if not 2 <= len(words) <= 4:
        return False
    if any(w.lower() in _UI_WORDS for w in words):
        return False
    if not _is_person(words):
        return False
    # بحرفٍ كبير كما تكتبه أنظمة المعلّمين، أو صغيرٍ كلّه كما تعرض
    # PowerSchool SIS أسماء الطلاب («rashad abdelmohaymen abu alsaimi»)
    # — نجت هذه من الإخفاء لأن الشرط كان الحرف الكبير وحده.
    return all((_NAME_WORD.match(w) or _LOWER_NAME_WORD.match(w)) and len(w) >= 3
               for w in words)


#: شريط انتحال/تمثيل مستخدم (PowerSchool: شريط أحمر علوي
#: «Impersonating <اسم كامل>»). T-03 حيًّا على v1.30.22: الاسم كاملًا
#: ظاهر في image11/12 وجزئيًا مقروء رغم صندوق في image13 — لا قاعدة
#: كانت تعرف الشريط، والاسم خارج قوائم الأسماء الأولى فلا صندوق،
#: وإن كُشف جزءٌ منه بقي بقيته. الشريط يُغطّى كله بعرض اللقطة دائمًا:
#: الاسم قد لا يقرأه OCR أصلًا (أبيض على أحمر) فلا يُربط التغطية
#: بموضع كلمات مقروءة.
_IMPERSONATION = re.compile(
    r"^(?:impersonat\w*|impersonation|انتحال|ينتحل|تمثيل\s+المستخدم)$",
    re.I)


def impersonation_banner_boxes(words: Iterable[dict]) -> tuple[list[dict], list[str]]:
    """منطقة شريط علوي كاملة العرض عند رصد وسم انتحال في أعلى اللقطة.

    العرض قيمة حارسة كبيرة تُقصّ على عرض الصورة في ``blur_boxes`` —
    ``find_name_boxes`` لا يعرف أبعاد الصورة، والاسم قد يمتد بعد آخر
    كلمة قرأها OCR أو لا يُقرأ أصلًا.
    """
    words = [w for w in words if _token(w.get("text", ""))]
    if not words:
        return [], []
    max_bottom = max(w["top"] + w["height"] for w in words)
    boxes: list[dict] = []
    names: list[str] = []
    for word in words:
        if not _IMPERSONATION.match(_token(word["text"])):
            continue
        # شريط علوي: في الربع الأعلى من المحتوى المقروء أو قرب القمة.
        if word["top"] > max(160.0, 0.25 * max_bottom):
            continue
        height = max(14.0, float(word["height"]))
        top = max(0.0, word["top"] - 1.1 * height)
        boxes.append({
            "text": "", "line": ("impersonation-banner", round(top)),
            "left": 0.0, "top": top, "width": 100000.0,
            "height": 3.4 * height})
        centre = word["top"] + word["height"] / 2
        for other in words:
            if other is word:
                continue
            other_centre = other["top"] + other["height"] / 2
            token = _token(other["text"])
            if abs(other_centre - centre) <= height and _alpha_like(token):
                names.append(token)
    return boxes, names


def _load_rgb(image_path: Path):
    try:
        from PIL import Image

        with Image.open(image_path) as source:
            return source.convert("RGB")
    except Exception:                                   # noqa: BLE001
        return None


def _maroonish(pixel) -> bool:
    """أحمر/عنابي شريط هوية: من الأحمر المشبع إلى العنابي الداكن.

    T-03 حيًّا على v1.30.26: الشريط الحقيقي قطعة عنابية داكنة
    (‏r≈96,g≈36,b≈70) في وسط شريط أزرق، لا شريطًا أحمر فاتحًا بعرض
    اللقطة كما افترضت العينة الاصطناعية الأولى — فشرطا ``r>=150``
    و62٪ من الصف لم يتحققا أبدًا وبقي الاسم الأبيض ظاهرًا كاملًا.
    شرط ``b>=g-10`` يفصل العنابي/الأحمر عن البرتقالي والبني.
    """
    r, g, b = pixel
    return (r >= 65 and r - g >= 28 and r - b >= 12
            and g <= 135 and b >= g - 10)


def _red_banner_box_in(image) -> dict | None:
    width, height = image.width, image.height
    if width < 200 or height < 200:
        return None
    scan = min(height, max(48, int(height * 0.14)))
    step = max(1, width // 640)
    pixels = image.load()
    gap = max(10, int(width * 0.012))       # ضربات حروف بيضاء تقطع القطعة
    # عناقيد قطع أفقية عبر الصفوف: [left, right, top, bottom, rows]
    clusters: list[list[int]] = []
    for y in range(scan):
        runs: list[list[int]] = []
        x = 0
        while x < width:
            if not _maroonish(pixels[x, y]):
                x += step
                continue
            start = last = x
            x += step
            while x < width and x - last <= gap:
                if _maroonish(pixels[x, y]):
                    last = x
                x += step
            runs.append([start, last])
        for left, right in runs:
            if right - left < width * 0.13:
                continue                    # شارة إشعار حمراء صغيرة مثلًا
            for cluster in clusters:
                # صفوف النص الأبيض نفسه تقطع القطعة أفقيًا فتختفي
                # الصفوف الوسطى من العنقود (T-03 v1.30.26: بقي شريطان
                # فوق النص وتحته بلا أبيض فيهما) — فجوة صفوف بقدر
                # ارتفاع سطر لا تفصل عنقودًا واحدًا.
                if (y - cluster[3] <= max(10, int(height * 0.02))
                        and left <= cluster[1] + gap
                        and right >= cluster[0] - gap):
                    cluster[0] = min(cluster[0], left)
                    cluster[1] = max(cluster[1], right)
                    cluster[3] = y
                    cluster[4] += 1
                    break
            else:
                clusters.append([left, right, y, y, 1])
    best = None
    for left, right, top, bottom, rows in clusters:
        band = bottom - top + 1
        if rows < 10 or not 10 <= band <= max(52, int(height * 0.10)):
            continue
        if top > max(10, int(height * 0.08)):
            continue                        # قطعة في متن الصفحة لا شريط
        seg_width = right - left + 1
        if seg_width < width * 0.62:
            # قطعة جزئية: لا تُغطّى إلا بدليل نص فاتح داخلها (اسم أبيض
            # على عنابي) — قطعة لون زخرفية بلا نص ليست هوية.
            # النص «الأبيض» الحقيقي على العنابي خافت بنفسجي بعد ضغط
            # JPEG وتصغير اللقطة (أقصى قناة دنيا 177 في T-03
            # v1.30.26) — عتبة أبيض نقي 175 أسقطته كله.
            white = total = 0
            for yy in range(top, bottom + 1, 2):
                for xx in range(left, right + 1, step):
                    total += 1
                    r, g, b = pixels[xx, yy]
                    if (min(r, g, b) >= 105
                            and 0.299 * r + 0.587 * g + 0.114 * b >= 135):
                        white += 1
            if not total or white / total < 0.006:
                continue
        score = seg_width * rows
        if best is None or score > best[0]:
            best = (score, left, right, top, bottom)
    if best is None:
        return None
    _score, left, right, top, bottom = best
    if right - left + 1 >= width * 0.9:
        box_left, box_width = 0.0, float(width)
    else:
        pad = max(8, int(width * 0.012))
        box_left = float(max(0, left - pad))
        box_width = float(min(width, right + pad) - box_left)
    # تعبئة بلون الشريط المجاور للقطعة لا لونها: رقعة عنابية فارغة
    # تبقى «شريطًا» بصريًا وتُبقي بكسلات عنابية تُقرأ تسربًا عند
    # إعادة الفحص البكسلي.
    neighbour = pixels[max(0, left - 40), (top + bottom) // 2]
    fill = neighbour if not _maroonish(neighbour) else (38, 42, 52)
    return {"text": "", "line": ("red-top-banner", top),
            "left": box_left, "top": float(max(0, top - 2)),
            "width": box_width, "height": float(bottom - top + 5),
            "fill": fill}


def red_top_banner_box(image_path: Path) -> dict | None:
    """شريط/قطعة أحمر-عنابي في أعلى اللقطة — تُغطّى كلها.

    طبقة بكسل مستقلة عن OCR: نص أبيض على عنابي قد لا يقرأه Tesseract
    أصلًا فلا يصل وسم «Impersonating» إلى أي قاعدة نصية (T-03
    v1.30.22 ثم v1.30.26 بقطعة عنابية جزئية وسط شريط أزرق). شريط
    عنوان أحمر في شرح نظيف يُغطّى شريطه فقط وتبقى اللقطة بمحتواها —
    لا حجب للقطة كلها.
    """
    image = _load_rgb(image_path)
    return _red_banner_box_in(image) if image is not None else None


def _top_bar_account_boxes(image, banner: dict | None) -> list[dict]:
    """منطقة شارة الحساب في طرف الشريط العلوي الداكن — تُغطّى دائمًا.

    T-03 v1.30.26: أحرف أولى بيضاء داخل دائرة حساب في أقصى يمين
    الشريط الأزرق بقيت ظاهرة؛ OCR يفوتها (صغيرة بيضاء على أزرق) ولا
    قاعدة كانت تعرف موضعها. طرف شريط تطبيق علوي داكن/مشبع هو موضع
    حساب/إشعارات لا محتوى تعليمي، فتغطيته fail-closed أرخص من تسرب
    هوية — والمحتوى أسفل الشريط لا يُمسّ. يُغطّى الطرفان دائمًا:
    شارة الحساب يمينًا في LTR ويسارًا في RTL، واشتراط قطعة انتحال
    لتغطية اليسار (ثغرة مراجعة 2026-12-25 23:13) كان يترك شارة
    RTL بلا قطعة لاعتماد OCR وحده — وهو ما فوّتها أصلًا.
    """
    width, height = image.width, image.height
    if width < 200 or height < 200:
        return []
    step = max(1, width // 480)
    pixels = image.load()
    bar_bottom = 0
    for y in range(min(height, max(40, int(height * 0.10)))):
        dark = total = 0
        for x in range(0, width, step):
            r, g, b = pixels[x, y]
            total += 1
            if 0.299 * r + 0.587 * g + 0.114 * b <= 178:
                dark += 1
        if total and dark / total >= 0.80:
            bar_bottom = y + 1
        elif bar_bottom:
            break
    if banner is not None:
        bar_bottom = max(bar_bottom,
                         int(banner["top"] + banner["height"]))
    if bar_bottom < 16:
        return []
    zone = max(52, int(width * 0.055))
    fill = pixels[width // 4, max(0, bar_bottom // 2)]
    if _maroonish(fill):
        fill = (38, 42, 52)
    # إزاحة داخلية بقدر هامش الطمس حتى لا تتجاوز الرقعة الشريط.
    inset = 6
    return [
        {"text": "", "line": ("top-bar-account", 0),
         "left": float(width - zone), "top": float(inset),
         "width": float(zone - inset),
         "height": float(max(10, bar_bottom - inset)),
         "fill": fill},
        {"text": "", "line": ("top-bar-account-left", 0),
         "left": float(inset), "top": float(inset),
         "width": float(zone - inset),
         "height": float(max(10, bar_bottom - inset)),
         "fill": fill},
    ]


def _lower_third_nameplate_boxes(image) -> list[dict]:
    """لوحة اسم سفلية داكنة بنص فاتح — تُغطّى كلها بلا اعتماد على OCR.

    D-244 حيًّا على الجهاز الثالث v1.30.29 (2026-12-26): شريط سفلي
    أسود «المقدم أحمد التجريبي» (x≈40..520، y≈600..680 في لقطة
    1280×720) خرج في DOCX غير مموه رغم أن قاعدة الاسم العربي تلتقط
    «أحمد التجريبي» لو قرأها OCR — الفشل في قراءة أبيض على أسود أو
    في وصول الكلمات، لا في قاعدة الاسم. لوحة الاسم السفلية سطح هوية
    معروف في الاجتماعات والعروض، فتغطيتها fail-closed أرخص من تسرب
    اسم، كما في شريط الانتحال العلوي. الحدود ضد ابتلاع المحتوى:
    أسفل 62٪ من اللقطة، عرض 14–72٪ (لا تذييل كامل العرض)، ارتفاع
    3.5–18٪، جسم داكن متماسك (≥55٪ من الصندوق) وفيه علامات فاتحة
    بشكل حروف (0.4–30٪) — مستطيل داكن زخرفي بلا نص لا يُمسّ، وزر
    صغير وشريط علوي/أوسط لا يُمسان.
    """
    width, height = image.width, image.height
    if width < 200 or height < 200:
        return []
    pixels = image.load()
    step = max(1, width // 640)
    gap = max(12, int(width * 0.02))       # ضربات حروف فاتحة تقطع الشريط
    # صفوف الحروف الفاتحة تقطع الجسم الداكن أفقيًا بعرض سطر كامل؛
    # فجوة صفوف بقدر سطر لا تفصل لوحة واحدة (كما شريط الانتحال).
    row_gap = max(16, int(height * 0.045))

    def dark(x: int, y: int) -> bool:
        r, g, b = pixels[x, y]
        return 0.299 * r + 0.587 * g + 0.114 * b <= 80

    # عناقيد قطع أفقية عبر الصفوف: [left, right, top, bottom, rows]
    clusters: list[list[int]] = []
    for y in range(int(height * 0.62), height):
        runs: list[list[int]] = []
        x = 0
        while x < width:
            if not dark(x, y):
                x += step
                continue
            start = last = x
            x += step
            while x < width and x - last <= gap:
                if dark(x, y):
                    last = x
                x += step
            runs.append([start, last])
        for left, right in runs:
            if not width * 0.14 <= right - left + 1 <= width * 0.72:
                continue
            for cluster in clusters:
                if (y - cluster[3] <= row_gap
                        and left <= cluster[1] + gap
                        and right >= cluster[0] - gap):
                    cluster[0] = min(cluster[0], left)
                    cluster[1] = max(cluster[1], right)
                    cluster[3] = y
                    cluster[4] += 1
                    break
            else:
                clusters.append([left, right, y, y, 1])
    boxes: list[dict] = []
    for left, right, top, bottom, rows in clusters:
        band = bottom - top + 1
        seg_width = right - left + 1
        if rows < max(12, int(height * 0.03)):
            continue
        if not height * 0.035 <= band <= height * 0.18:
            continue
        if not width * 0.14 <= seg_width <= width * 0.72:
            continue
        if left <= width * 0.01 and right >= width * 0.99:
            continue                        # تذييل كامل العرض لا لوحة اسم
        dark_px = light_px = total = 0
        for yy in range(top, bottom + 1, 2):
            for xx in range(left, right + 1, step):
                total += 1
                r, g, b = pixels[xx, yy]
                lum = 0.299 * r + 0.587 * g + 0.114 * b
                if lum <= 80:
                    dark_px += 1
                elif lum >= 170:
                    light_px += 1
        if not total or dark_px / total < 0.55:
            continue
        if not 0.004 <= light_px / total <= 0.30:
            continue                        # بلا حروف فاتحة: زخرفة لا هوية
        pad = max(4, int(width * 0.004))
        box_left = float(max(0, left - pad))
        box_top = float(max(0, top - 2))
        # تعبئة بلون ما فوق اللوحة (خلفية الشريحة غالبًا) لا بلونها،
        # فلا تبقى رقعة داكنة تُقرأ لوحةً عند إعادة الفحص البكسلي.
        fill = pixels[min(width - 1, left + seg_width // 2),
                      max(0, top - max(6, int(height * 0.015)))]
        if 0.299 * fill[0] + 0.587 * fill[1] + 0.114 * fill[2] <= 80:
            fill = (38, 42, 52)
        boxes.append({
            "text": "", "line": ("lower-third-nameplate", top),
            "left": box_left, "top": box_top,
            "width": float(min(width, right + pad) - box_left),
            "height": float(min(height, bottom + 3) - box_top),
            "fill": fill})
    return boxes


#: مؤشرات نظام/حاسبة بشكل أحرف كنية — ليست هوية شخص.
_NOT_AVATAR_INITIALS = {"EN", "AR", "AM", "PM", "MC", "MR", "MS", "CE"}


def _disc_components(mask):
    """مكوّنات متصلة لقناع ثنائي: (x, y, w, h, area, row_counts, crop).

    OpenCV تبعية معلنة ويستعملها حارس الوجوه في المسار نفسه؛ غيابها
    لا يُسقط الحارس — بديل BFS على بكسلات القناع وحدها.
    """
    import numpy as np

    try:
        import cv2

        count, labels, stats, _ = cv2.connectedComponentsWithStats(
            mask.astype(np.uint8), connectivity=8)
        for i in range(1, count):
            x, y, w, h, area = (int(v) for v in stats[i])
            crop = labels[y:y + h, x:x + w] == i
            yield x, y, w, h, area, crop.sum(axis=1), crop
        return
    except Exception:                                   # noqa: BLE001
        pass
    points = {tuple(p) for p in np.argwhere(mask).tolist()}
    while points:
        seed = points.pop()
        stack, comp = [seed], [seed]
        while stack:
            y, x = stack.pop()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    nxt = (y + dy, x + dx)
                    if nxt in points:
                        points.remove(nxt)
                        stack.append(nxt)
                        comp.append(nxt)
        ys = [p[0] for p in comp]
        xs = [p[1] for p in comp]
        y0, x0 = min(ys), min(xs)
        h, w = max(ys) - y0 + 1, max(xs) - x0 + 1
        crop = np.zeros((h, w), dtype=bool)
        for y, x in comp:
            crop[y - y0, x - x0] = True
        yield x0, y0, w, h, len(comp), crop.sum(axis=1), crop


def _avatar_disc_boxes(image, calculator: bool,
                       words: Iterable[dict] = ()) -> list[dict]:
    """أقراص أفاتار بأحرف أولى من البكسل وحده — بلا أي كلمة OCR.

    T-03 v1.30.27: قرص فاتح قطره 162 في شبكة مشاركين نجا لأن كشف
    PR #132 كان مشروطًا بكلمة OCR بشكل ``[A-Z]{2,3}`` بهندسة حلقة
    مضبوطة؛ قراءة فائتة/صغيرة/مقسومة/مشوّهة تعني لا صندوق. هنا
    الدليل هندسي كامل: مكوّن لون واحد شبه مربع بملء قرص وتضيّق
    علوي/سفلي (لا زر مستطيل مدوّر)، محيط متباين يمتد حوله (لا حلقة
    دونات)، وعلامات حروف متباينة متمركزة داخله لا تلمس حافته.
    اختصار شريحة بلا قرص، ومخطط دائري متعدد الألوان، وأيقونة
    اختصار صغيرة (<60) لا تُمسّ؛ ومصفوفة مفاتيح الحاسبة المنتظمة
    مستثناة وحدها. سياق الحاسبة لا يعطّل الطبقة كلها (مراجعة
    مستقلة PR #133): أرقام/عملية بجانب شبكة مشاركين كانت تترك
    قرص الأفاتار مكشوفًا عند فوات OCR للأحرف.
    """
    try:
        import numpy as np
    except Exception:                                   # noqa: BLE001
        return []
    width, height = image.width, image.height
    if min(width, height) < 200:
        return []
    # خطوة 2 كانت تُسقط أقراصًا صغيرة بحسب زوجية موضعها (32 يفشل
    # و36/28 ينجحان)؛ الدقة الكاملة حتى 900px، والتنصيف للكبير فقط.
    step = 2 if min(width, height) >= 900 else 1
    arr = np.asarray(image)[::step, ::step].astype(np.int16)
    grid_h, grid_w = arr.shape[:2]
    # D-302/D-304 حيًّا على v1.30.30 ثم D-372 على v1.30.31: حافة
    # أفاتار برتقالية بحرف باقية أسفل يسار رغم حدّ 40 — القرص
    # الفعلي أصغر من 40 أو مقصوص بحافة الإطار فلا يكتمل شكله.
    # 28 حدٌّ يلتقطه؛ مفاتيح الحاسبة بهذا الحجم يحميها دليل الرقم
    # داخلها، وطمس أيقونة صغيرة بحرف أهون من كشف هوية (fail-closed).
    d_min, d_max = 28.0, min(360.0, 0.52 * min(width, height))
    area_lo = 0.42 * 3.14159 / 4 * d_min ** 2 / step ** 2
    area_hi = 1.25 * 3.14159 / 4 * d_max ** 2 / step ** 2

    def patch_median(cx: float, cy: float):
        x, y = int(round(cx)), int(round(cy))
        if not (0 <= x < grid_w and 0 <= y < grid_h):
            return None
        patch = arr[max(0, y - 1):y + 2, max(0, x - 1):x + 2]
        return np.median(patch.reshape(-1, 3), axis=0)

    def dist(a, b) -> float:
        return float(np.sqrt(((a - b) ** 2).sum()))

    found: list[dict] = []
    for offset in (0, 16):
        # تكميم لوني بإزاحتين: لون قرص قرب حدّ كمّ يتفتت في إزاحة
        # ويتماسك في الأخرى (ضغط JPEG).
        q = np.minimum((arr + offset) // 32, 8)
        code = q[:, :, 0] * 81 + q[:, :, 1] * 9 + q[:, :, 2]
        counts = np.bincount(code.ravel(), minlength=729)
        candidates = [c for c in range(729)
                      if area_lo <= counts[c] <= area_hi]
        candidates.sort(key=lambda c: -counts[c])
        for cand in candidates[:40]:
            for x, y, w, h, area, rows, crop in _disc_components(
                    code == cand):
                d_s = (w + h) / 2
                d = d_s * step
                # قرص مقصوص بحافة الإطار (D-372 أسفل يسار): شكله
                # ناقص بطبيعته فتُرخى هندسة الاكتمال وحدها، ويبقى
                # دليل الحرف المتمركز والمحيط المتباين شرطًا.
                clipped = (x <= 1 or y <= 1 or x + w >= grid_w - 1
                           or y + h >= grid_h - 1)
                if not d_min <= d <= d_max:
                    continue
                if not (0.55 if clipped else 0.82) <= w / h <= \
                        (1.8 if clipped else 1.22):
                    continue
                if not (0.45 if clipped else 0.56) <= area / (w * h) \
                        <= 0.92:
                    continue                    # قرص لا مستطيل/شريط
                def row_frac(rel: float, rows=rows, h=h, w=w) -> float:
                    return rows[min(h - 1, int(rel * h))] / w
                if not clipped and (row_frac(0.08) > 0.78
                                    or row_frac(0.92) > 0.78):
                    continue                    # لا تضيّق: زر مدوّر
                if not clipped and (row_frac(0.22) < 0.70
                                    or row_frac(0.78) < 0.70):
                    continue                    # لا جسم قرص متماسك
                disc_color = np.median(arr[y:y + h, x:x + w][crop],
                                       axis=0)
                cx, cy = x + w / 2, y + h / 2
                inner, outer = [], []
                for dx, dy in ((-1, -1), (0, -1), (1, -1), (-1, 0),
                               (1, 0), (-1, 1), (0, 1), (1, 1)):
                    inner.append(patch_median(
                        cx + dx * (w / 2 + 0.10 * d_s),
                        cy + dy * (h / 2 + 0.10 * d_s)))
                    outer.append(patch_median(
                        cx + dx * (w / 2 + 0.26 * d_s),
                        cy + dy * (h / 2 + 0.26 * d_s)))
                inner = [p for p in inner if p is not None]
                if len(inner) < (3 if clipped else 5) or sum(
                        dist(p, disc_color) > 42 for p in inner) < \
                        (3 if clipped else 6):
                    continue                    # لا محيط متباين
                surround = np.median(np.array(inner), axis=0)
                # قرص صغير (<40) على خلفية فاتحة بلا قصّ: أيقونة
                # اختصار سطح مكتب بحرف، لا أفاتار لوحة اسم/بلاطة
                # مشارك داكنة (D-372 أسفل يسار على لوحة). الكبير
                # وال مقصوص والداكن المحيط تُطمس كما هي.
                if d < 40 and not clipped and float(
                        0.299 * surround[0] + 0.587 * surround[1]
                        + 0.114 * surround[2]) > 110:
                    continue
                outer_in = [p for p in outer if p is not None]
                # بلاطة المشارك تمتد حول القرص؛ حلقة الدونات تنتهي
                # فيختلف ما وراءها عن محيط القرص المزعوم.
                if not clipped and outer_in and sum(
                        dist(p, surround) <= 55
                        for p in outer_in) < min(5, len(outer_in)):
                    continue
                # علامات الحروف: متباينة، متمركزة، لا تلمس الحافة.
                sub = arr[y:y + h, x:x + w].astype(np.int16)
                yy, xx = np.mgrid[0:h, 0:w]
                rr = np.sqrt((xx - w / 2) ** 2 + (yy - h / 2) ** 2)
                glyph = ((np.sqrt(((sub - disc_color) ** 2).sum(axis=2))
                          > 72) & (rr <= 0.46 * d_s))
                circle = max(1, int((rr <= 0.46 * d_s).sum()))
                frac = glyph.sum() / circle
                if not 0.02 <= frac <= (0.45 if clipped else 0.32):
                    continue
                if glyph.sum() and (
                        glyph & (rr > 0.40 * d_s)).sum() / glyph.sum() \
                        > (0.45 if clipped else 0.25):
                    continue                    # صورة تملأ القرص
                gys, gxs = np.nonzero(glyph)
                gw, gh = gxs.max() - gxs.min() + 1, \
                    gys.max() - gys.min() + 1
                # مقصوص: دائرة فحص الحرف تمتد داخل اللوحة المجاورة
                # فيُحسب لونها حرفًا ويكبر صندوقه (D-372).
                gw_max, gh_max = (0.95, 0.95) if clipped else (0.80, 0.60)
                if not (0.16 * d_s <= gw <= gw_max * d_s
                        and 0.14 * d_s <= gh <= gh_max * d_s):
                    continue
                centre_tol = 0.30 if clipped else 0.17
                if (abs(gxs.mean() - w / 2) > centre_tol * d_s
                        or abs(gys.mean() - h / 2) > centre_tol * d_s):
                    continue
                cols = glyph.sum(axis=0) >= 2
                clusters, gap = 0, 99
                for on in cols:
                    if on and gap >= 2:
                        clusters += 1
                    gap = 0 if on else gap + 1
                if clusters > 4:
                    continue                    # نص/نقش لا أحرف أولى
                # هامش 14٪ وبحدّ أدنى 6px: مكوّن التكميم يقصّ حافة
                # القرص المضادة للتعرّج فتبقى هلالية ملوّنة بحرفها
                # (D-302 ثم D-372 على v1.30.31 رغم هامش 8٪).
                pad = max(6.0, 0.14 * d)
                box = {
                    "text": "", "line": ("avatar-disc", round(cy * step)),
                    "left": max(0.0, x * step - pad),
                    "top": max(0.0, y * step - pad),
                    "width": min(float(width), (x + w) * step + pad)
                    - max(0.0, x * step - pad),
                    "height": min(float(height), (y + h) * step + pad)
                    - max(0.0, y * step - pad),
                    "fill": tuple(int(c) for c in surround),
                    "_d": d, "_cx": cx * step, "_cy": cy * step}
                if any(abs(box["_cx"] - b["_cx"]) < 0.4 * d
                       and abs(box["_cy"] - b["_cy"]) < 0.4 * d
                       for b in found):
                    continue                    # إزاحة التكميم الثانية
                found.append(box)
    # مصفوفة مفاتيح حاسبة: أقراص صغيرة كثيرة منتظمة الصفوف والقطر
    # تحمل أرقامًا/رموز عملية مقروءة OCR داخلها — أزرار لا أفاتارات.
    # مراجعة PR #133 الثانية: الهندسة وحدها لا تكفي؛ شبكة مشاركين
    # بستة أقراص صغيرة منتظمة + كلمات حاسبة بجانبها وفوات OCR
    # للأحرف كانت تُستبعد كلها فيتسرب الأفاتار. الاستبعاد مشروط
    # بدليل رقم داخل أغلب الأقراص نفسها؛ بلا دليل تُطمس (fail-closed:
    # طمس زر حاسبة أهون من كشف أحرف مشارك).
    small = [b for b in found if b["_d"] <= 125]
    min_keys, min_rows = (6, 2) if calculator else (10, 3)
    digit_tokens = []
    for word in words:
        token = str(word.get("text", "")).strip()
        if token and all(ch in "0123456789٠١٢٣٤٥٦٧٨٩.=%+-×x÷⌫"
                         for ch in token) and any(
                ch.isdigit() or ch == "=" for ch in token):
            digit_tokens.append((
                word["left"] + word["width"] / 2,
                word["top"] + word["height"] / 2))
    # مراجعة PR #133 الثالثة: الاستبعاد لكل قرص بدليل رقمه وحده لا
    # حذف الجملة؛ شاشة مختلطة (مفاتيح حاسبة حقيقية بجانب شبكة
    # مشاركين) كانت تحذف أفاتارات الشبكة مع الأزرار عند بلوغ عتبة
    # جماعية. القرص بلا دليل رقم يُطمس fail-closed دائمًا.
    keyed = [b for b in small if any(
        abs(tx - b["_cx"]) <= 0.6 * b["_d"]
        and abs(ty - b["_cy"]) <= 0.6 * b["_d"]
        for tx, ty in digit_tokens)]
    if len(keyed) >= min_keys:
        rows_y: list[float] = []
        for b in sorted(keyed, key=lambda b: b["_cy"]):
            if not rows_y or b["_cy"] - rows_y[-1] > 0.5 * b["_d"]:
                rows_y.append(b["_cy"])
        diameters = [b["_d"] for b in keyed]
        if len(rows_y) >= min_rows and \
                max(diameters) <= 1.15 * min(diameters):
            found = [b for b in found if b not in keyed]
    for box in found:
        for key in ("_d", "_cx", "_cy"):
            box.pop(key, None)
    return found


def _avatar_initials_boxes(image, words: Iterable[dict]) -> list[dict]:
    """أحرف أولى داخل قرص أفاتار (شبكة مشاركين/شارة حساب) تُطمس.

    T-03 v1.30.26: قرص وردي بأحرف كبيرة في شبكة مشاركين بقي ظاهرًا
    بعد إعادة البناء — الوجوه والأسماء أسفل الأقراص طُمست في مرور
    سابق فانهار دليل «شبكة» السياقي، وطمس الأحرف كان مشروطًا بوجود
    وجه مكتشف في المرور نفسه. الدليل هنا هندسي/بكسلي لا سياقي:
    حلقة منتظمة اللون حول الأحرف (حشوة القرص) وزوايا خارج القرص
    بلون مختلف بوضوح. اختصار عنوان شريحة على خلفية واحدة لا قرص
    حوله فلا يُمسّ، وأزرار حاسبة مستثناة بسياقها.

    T-03 v1.30.27: قرص فاتح صغير أسفل يسار شبكة المشاركين على بلاطة
    فاتحة بقيت أحرفه ظاهرة في DOCX/HTML/SCORM/PDF — تباين حافة القرص
    مع البلاطة أضعف من عتبة الزوايا (>52) و/أو قرأ OCR الأحرف مختلطة
    الحالة أو حرفًا واحدًا صغيرًا فلم يطابق [A-Z]{2,3}. الآن: رمز
    1–3 أحرف بأي حالة، وحافة قرص تُرصد شعاعيًا (تغيّر لون مستدام عن
    حشوة الحلقة في نصف الاتجاهات على الأقل بنصف قطر متقارب) ولو كان
    التباين خفيفًا. اختصار على خلفية واحدة لا حافة حوله فيبقى.
    T-03 v1.30.27: مسار الكلمات وحده لا يكفي — قراءة OCR فائتة أو
    صغيرة/مقسومة/مشوّهة أسقطت القرص كله. ``_avatar_disc_boxes``
    بكسلي مستقل عن OCR للأقراص الكبيرة، ومسار الكلمات يبقى
    للأفاتارات الصغيرة وشارة الشريط.
    """
    import math

    width, height = image.width, image.height
    words = list(words or [])
    tokens = [_token(w.get("text", "")) for w in words]
    try:
        from video.faces import _calculator_context

        calculator = _calculator_context(tokens)
    except Exception:                                   # noqa: BLE001
        calculator = False
    pixels = image.load()

    def sample(x: float, y: float):
        if 0 <= x < width and 0 <= y < height:
            return pixels[int(x), int(y)]
        return None

    def distance(a, b) -> float:
        return sum((int(a[i]) - int(b[i])) ** 2 for i in range(3)) ** 0.5

    def disc_at(cx: float, cy: float, h: float):
        """(قرص؟، لون تعبئة، نصف قطر الحافة) حول مركز مرشح."""
        ring_radius = 1.45 * h if h >= 28 else 1.15 * h
        ring = [sample(cx + ring_radius * math.cos(a),
                       cy + ring_radius * math.sin(a))
                for a in (i * math.pi / 12 for i in range(24))]
        ring = [px for px in ring if px is not None]
        if len(ring) < 16:
            return False, None, 0.0
        median = tuple(sorted(px[ch] for px in ring)[len(ring) // 2]
                       for ch in range(3))
        uniform = sum(1 for px in ring
                      if distance(px, median) <= 48) / len(ring)
        corner_at = 2.3 * h if h >= 28 else 1.9 * h
        corners = [sample(cx + dx * corner_at, cy + dy * corner_at)
                   for dx in (-1, 1) for dy in (-1, 1)]
        corners = [px for px in corners if px is not None]
        outside = sum(1 for px in corners if distance(px, median) > 52)
        fill = None
        if corners:
            # تعبئة بلون ما حول القرص (خلفية شبكة/شريط) لا حشوته.
            fill = tuple(sorted(px[ch] for px in corners)
                         [len(corners) // 2] for ch in range(3))
        # حافة قرص فاتح على بلاطة فاتحة: تباينها أضعف من عتبة
        # الزوايا، لكنها حافة حقيقية — لون يتغيّر عن حشوة الحلقة
        # ويستدام حتى آخر الشعاع، في نصف الاتجاهات على الأقل
        # وبنصف قطر متقارب (دائرة لا محتوى مجاور عشوائي). خلفية
        # واحدة (اختصار شريحة) لا تغيّر فيها أصلًا. عتبة 8 لا 14
        # (مراجعة مستقلة 2026-12-26): قرص أزرق فاتح (230,234,244)
        # على بلاطة (238,238,240) مسافة لونه ~9.8 فكان يسرّب.
        edge_radii = []
        for i in range(24):
            angle = i * math.pi / 12
            radius = ring_radius
            edge_at = None
            while radius <= max(4.5 * h, ring_radius + 2.5 * h):
                px = sample(cx + radius * math.cos(angle),
                            cy + radius * math.sin(angle))
                if px is None:
                    break
                if distance(px, median) > 8:
                    edge_at = radius
                    break
                radius += max(2.0, 0.15 * h)
            if edge_at is None:
                continue
            far = sample(cx + (edge_at + 0.8 * h) * math.cos(angle),
                         cy + (edge_at + 0.8 * h) * math.sin(angle))
            if far is not None and distance(far, median) > 8:
                edge_radii.append(edge_at)
        disc_edge = False
        disc_radius = 0.0
        if len(edge_radii) >= 4:
            # تقدير نصف القطر ولو جزئيًا (قرص ملاصق لوحة اسم داكنة
            # تنكسر حوافه في جهة): حجم الصندوق به لا بارتفاع الحرف،
            # وإلا بقيت حافة القرص بحرفها خارج الصندوق (D-302).
            disc_radius = float(
                sorted(edge_radii)[len(edge_radii) // 2])
        if len(edge_radii) >= 12:
            middle = sorted(edge_radii)[len(edge_radii) // 2]
            near = sum(1 for r in edge_radii
                       if abs(r - middle) <= 0.40 * middle)
            disc_edge = near >= 12
        if fill is None or distance(fill, median) <= 8:
            # الزوايا داخل قرص كبير بالنسبة لحروف صغيرة: تعبئة
            # بلون القرص نفسه طمسٌ شكلي يترك القرص ظاهرًا (حالة
            # ZQ بارتفاع 20 في اختبار البكسل). اللون من ما بعد
            # الحافة المرصودة، وإن تعذّر فلا تعبئة (وسيط المحيط).
            beyond = disc_radius + 0.8 * h if disc_radius else corner_at
            outer = [sample(cx + beyond * math.cos(i * math.pi / 12),
                            cy + beyond * math.sin(i * math.pi / 12))
                     for i in range(24)]
            outer = [px for px in outer if px is not None
                     and distance(px, median) > 8]
            fill = (tuple(sorted(px[ch] for px in outer)[len(outer) // 2]
                          for ch in range(3)) if outer else None)
        return (uniform >= 0.70 and (outside >= min(3, len(corners))
                or disc_edge)), fill, disc_radius

    boxes: list[dict] = []
    for word, token in zip(words, tokens):
        if token.upper() in _NOT_AVATAR_INITIALS and (
                calculator or token.upper() in {"EN", "AR", "AM", "PM"}):
            continue
        # أحرف أفاتار كما يقرأها OCR فعلًا: حرف واحد صغير في قرص
        # بلاطة، أو مختلطة الحالة («Zq») — الهندسة/الموضع هما الدليل
        # لا حالة الأحرف (T-03 v1.30.27). والحرف العربي أيضًا
        # (D-302: «ت» في قرص برتقالي بقيت لأن المسار لاتيني فقط).
        if not re.fullmatch(r"[A-Za-z]{1,3}|[\u0600-\u06FF]{1,2}", token):
            continue
        # «M-»/«M+» زرّا ذاكرة حاسبة: _token يجرّدهما إلى «M»
        # فينتحلان أفاتارًا من مركز مزاح (تكامل 05:13). رمز فيه
        # علامة عملية ليس أحرفًا أولى مهما جرّده التنظيف.
        if any(c in str(word.get("text", "")) for c in "+-−–×÷=/*%"):
            continue
        h = float(word.get("height") or 0)
        w = float(word.get("width") or 0)
        # مراجعة مستقلة 2026-12-26: أحرف شبكة كثيفة المشاركين قد
        # يقرأها OCR بارتفاع 8–11px؛ اشتراط 12 كان يسرّبها كلها رغم
        # قرص واضح حولها. الهندسة الشعاعية هي الدليل لا الحجم وحده،
        # واختصار مسطّح صغير بلا حافة يبقى بلا مساس.
        if h < 8 or w <= 0:
            continue
        cx = float(word["left"]) + w / 2
        cy = float(word["top"]) + h / 2
        # شارة حساب في الشريط العلوي: موضعها وحده دليل كافٍ ولو فشل
        # فحص القرص (حشوة زرقاء قريبة من لون الشريط).
        in_top_bar = cy <= max(44.0, height * 0.075) and (
            cx <= width * 0.18 or cx >= width * 0.82)
        # حرف منفرد من قراءة مقسومة مركزه ليس مركز القرص: جرّب
        # مراكز مزاحة أفقيًا قبل الحكم (T-03 v1.30.27)؛ وكل محاولة
        # تحمل الحافة الشعاعية بعتبة 8 من فرع القرص الفاتح.
        disc, fill, box_cx, disc_radius = False, None, cx, 0.0
        # الإزاحات لحرف منفرد من قراءة مقسومة فقط: تعميمها على
        # رمز 2–3 أحرف جعل مفتاح حاسبة مستطيلًا يبدو قرصًا من
        # مركز مزاح (تكامل 05:13، test_calculator_clean_untouched).
        offsets = ((0.0, -0.55 * h, 0.55 * h, -1.1 * h, 1.1 * h)
                   if len(token) == 1 else (0.0,))
        for dx in offsets:
            disc, fill, disc_radius = disc_at(cx + dx, cy, h)
            if disc:
                box_cx = cx + dx
                break
        if not disc and not in_top_bar:
            continue
        # الصندوق يغطي القرص كله بنصف قطره المرصود لا الأحرف وحدها:
        # مركز كلمة OCR قد ينزاح عن مركز القرص فتبقى حافة/حرف.
        # حرف منفرد صغير في قرص أكبر منه بكثير (D-302): بلا نصف قطر
        # مرصود يُقدَّر القرص بـ2.6× ارتفاع الحرف لا 2×.
        half = max(2.0 * h, w * 0.95, disc_radius * 1.12,
                   2.6 * h if len(token) == 1 else 0.0)
        box = {
            "text": "", "line": ("avatar-initials", round(cy)),
            "left": max(0.0, box_cx - half), "top": max(0.0, cy - half),
            "width": min(float(width), box_cx + half)
            - max(0.0, box_cx - half),
            "height": min(float(height), cy + half) - max(0.0, cy - half)}
        if fill is not None:
            box["fill"] = fill
        boxes.append(box)
    # طبقة القرص البكسلية: لا تعتمد على قراءة OCR أصلًا.
    for disc_box in _avatar_disc_boxes(image, calculator, words):
        dcx = disc_box["left"] + disc_box["width"] / 2
        dcy = disc_box["top"] + disc_box["height"] / 2
        if any(b["left"] <= dcx <= b["left"] + b["width"]
               and b["top"] <= dcy <= b["top"] + b["height"]
               for b in boxes):
            continue                    # مسار الكلمات غطّاه أصلًا
        boxes.append(disc_box)
    return boxes


def _avatar_adjacent_text_boxes(image, avatar_boxes: list[dict]) -> list[dict]:
    """شريط اسم نصي ملاصق لأفاتار صغير — بالبكسل لا بقراءة OCR.

    D-234 (T-60 على v1.30.29): شريط «المقدم أحمد التجريبي» بجانب
    أفاتار أحرف أولى بقي ظاهرًا كاملًا في كل صيغة بينما طُمست
    الأحرف — كشف الاسم كان معتمدًا على قراءة OCR للاسم نفسه،
    فحين فاتته القراءة (نص أبيض صغير على شريط داكن) لم يكن أي
    صندوق، و``redactions={}`` رغم ``redacted=true``. الأفاتار
    الصغير المكتشف بكسليًا دليل هوية؛ الحبر الملاصق له في صفّه
    نفسه هو شريط الاسم عادةً (مشارك/حساب)، فيُغطّى بحدود حبره
    الفعلية ولو لم يقرأ OCR حرفًا منه. أقراص الشبكة الكبيرة
    مستثناة: اسمها أسفلها لا بجانبها، وجارها بلاطة مشارك آخر.
    """
    width, height = image.width, image.height
    pixels = image.load()
    boxes: list[dict] = []
    for disc in avatar_boxes:
        dh = float(disc.get("height") or 0)
        dw = float(disc.get("width") or 0)
        if dh < 16 or dh > 80 or dh > height * 0.12 or dw <= 0:
            continue
        cx = float(disc["left"]) + dw / 2
        cy = float(disc["top"]) + dh / 2
        band_top = max(0, int(cy - dh * 0.38))
        band_bottom = min(height, int(cy + dh * 0.38))
        if band_bottom - band_top < 8:
            continue
        for direction in (-1, 1):
            edge = cx + direction * dw / 2
            reach = int(dh * 9)
            xs = [int(edge + direction * i) for i in range(2, reach)]
            xs = [x for x in xs if 0 <= x < width]
            if len(xs) < 12:
                continue
            # خلفية الشريط: وسيط ألوان النطاق — الحبر ما بَعُد عنها.
            samples = [pixels[x, y] for x in xs[::4]
                       for y in range(band_top, band_bottom, 3)]
            if not samples:
                continue
            bg = tuple(sorted(px[ch] for px in samples)[len(samples) // 2]
                       for ch in range(3))
            ink_cols = []
            for x in xs:
                ink = sum(1 for y in range(band_top, band_bottom)
                          if sum((int(pixels[x, y][ch]) - bg[ch]) ** 2
                                 for ch in range(3)) ** 0.5 > 60)
                ink_cols.append(ink >= 2)
            # الاسم يبدأ ملاصقًا: أول حبر خلال 1.2× ارتفاع القرص،
            # ويمتد ما دامت الفجوات أصغر من 0.6× (بين الكلمات).
            first = next((i for i, v in enumerate(ink_cols)
                          if v and i <= dh * 1.2), None)
            if first is None:
                continue
            last = first
            gap = 0
            for i in range(first, len(ink_cols)):
                if ink_cols[i]:
                    last, gap = i, 0
                else:
                    gap += 1
                    if gap > dh * 0.6:
                        break
            if xs[last] == xs[first]:
                continue
            left, right = sorted((xs[first], xs[last]))
            boxes.append({
                "text": "", "line": ("avatar-name-bar", round(cy)),
                "left": float(max(0, left - 3)),
                "top": float(max(0, cy - dh * 0.48)),
                "width": float(min(width, right + 4) - max(0, left - 3)),
                "height": float(min(height, cy + dh * 0.48)
                                - max(0, cy - dh * 0.48)),
                "fill": bg})
    return boxes


def avatar_initials_boxes(image_path: Path,
                          words: Iterable[dict]) -> list[dict]:
    """صناديق أقراص أفاتار بأحرف أولى — انظر ``_avatar_initials_boxes``."""
    image = _load_rgb(image_path)
    return _avatar_initials_boxes(image, words) if image is not None else []


def find_name_boxes(words: Iterable[dict]) -> tuple[list[dict], list[str]]:
    """‏(كلمات تُموَّه، الأسماء النصّية) من كلمات OCR بإحداثياتها."""
    words = list(words)
    lines: "OrderedDict[tuple, list[dict]]" = OrderedDict()
    for word in words:
        lines.setdefault(word["line"], []).append(word)

    hide: list[dict] = []
    names: list[str] = []
    for items in lines.values():
        # ‏«AlOtaib!»: الحرف الأخير قراءةٌ خاطئة لـ i/l — لا جزءٌ من الاسم
        tokens = [_token(w["text"]) for w in items]
        for w, token in zip(items, tokens):
            if _EMAIL.fullmatch(token):
                hide.append(w)
                names.append(token)
        # نافذة منزلقة: «AA Alhanouf Alsubaie View Account» سطرٌ واحد
        index = 0
        while index < len(tokens):
            for size in (4, 3, 2):
                window = tokens[index:index + size]
                if len(window) == size and _is_name_line(window):
                    # الاسم الرباعي يُكشف بنافذة من أربع كلمات، فبقيت الكلمة
                    # الخامسة — اللقب — ظاهرةً بجانب الجزء المموَّه. رُصد في
                    # دليلٍ حقيقي: صفّ نتائج طالبٍ مموَّهٌ إلا «aljamal».
                    stop = index + size
                    while stop < len(tokens) and _name_like(tokens[stop]):
                        stop += 1
                    begin = index
                    while begin > 0 and _name_like(tokens[begin - 1]) and \
                            id(items[begin - 1]) not in {id(w) for w in hide}:
                        begin -= 1
                    hide.extend(items[begin:stop])
                    names.append(" ".join(tokens[begin:stop]))
                    index = stop
                    break
            else:
                index += 1
        # أسماء عربية: اسم أول معروف + ما يليه، أو بعد وسم عربي، أو منفرد.
        # سياق صفّ جدول: رقم أو كلمة حالة/واجهة في السطر نفسه — به
        # يُكشف الاسم الذي أوله خارج القائمة وآخره لقب معرّف.
        table_row = any(any(ch.isdigit() for ch in t) for t in tokens) \
            or any(_ar_is_ui(t) or t.lower() in _UI_WORDS for t in tokens)
        index = 0
        while index < len(tokens):
            token = tokens[index].strip(":：")
            run = _arabic_name_run(tokens, index)
            if run < 2 and table_row:
                run = max(run, _unknown_arabic_name_run(tokens, index))
            if run >= 2 or (run == 1 and not _ar_ambiguous(token)):
                hide.extend(items[index:index + run])
                names.append(" ".join(tokens[index:index + run]))
                index += run
                continue
            if token in _AR_ROLE_LABELS and len(tokens) <= 6:
                # شريط اسم قصير (B1 v1.30.32): الاسم قد يقع قبل الوسم
                # بصريًا («ت | سات | المقدمة») وحرف الأفاتار ملاصق.
                # إخفاء الاسم وحده (D-302) ترك حافة القرص الصغير على
                # اللوحة الفاتحة وحرفه والوسم ظاهرين — الشريط كله
                # يُخفى بصندوق اتحاد موسّع يغطي القرص الملاصق حتمًا
                # ولو لم يكشفه كاشف البكسل (قرص <40 على محيط فاتح
                # مستبعَد عمدًا كأيقونة اختصار، D-372).
                bar = [items[index]]
                bar_names: list[str] = []
                for step in (-1, 1):
                    pos = index + step
                    taken = 0
                    while 0 <= pos < len(tokens) and taken < 4:
                        near = tokens[pos].strip(":：")
                        if len(near) == 1 and re.match(
                                r"[A-Za-z\u0600-\u06FF]", near):
                            bar.append(items[pos])   # حرف الأفاتار
                            break
                        if not _AR_WORD.match(near) or _ar_is_ui(near) \
                                or near.startswith("وال") \
                                or near in _AR_ROLE_LABELS:
                            break
                        bar.append(items[pos])
                        bar_names.append(near)
                        taken += 1
                        if near.startswith("ال") and len(near) > 3:
                            break
                        pos += step
                if bar_names:
                    height = max(float(b["height"]) for b in bar)
                    centre = (min(float(b["top"]) for b in bar)
                              + max(float(b["top"]) + float(b["height"])
                                    for b in bar)) / 2
                    left = min(float(b["left"]) for b in bar) - 1.6 * height
                    right = max(float(b["left"]) + float(b["width"])
                                for b in bar) + 1.6 * height
                    bar.append({
                        "text": "", "line": items[index]["line"],
                        "left": max(0.0, left),
                        "top": max(0.0, centre - 1.3 * height),
                        "width": right - max(0.0, left),
                        "height": 2.6 * height})
                    hide.extend(bar)
                    names.append(" ".join(bar_names))
                    names.append(f"{token} {' '.join(bar_names)}")
                    index += 1
                    continue
            if _ar_norm(token) in {_ar_norm(w) for w in _AR_LABELS}:
                # «الاسم المعروض محمد فتحي»: الصفة بعد الوسم ليست الاسم،
                # و«بيانات العميل والفاتورة»: ما بعد الوسم معطوفٌ لا اسم.
                begin = index + 1
                skipped = 0
                while begin < len(tokens) and skipped < 2 \
                        and _ar_is_ui(tokens[begin]) \
                        and not _ar_first_name(tokens[begin]):
                    begin += 1
                    skipped += 1
                stop = begin
                while stop < len(tokens) and stop <= begin + 4 \
                        and _AR_WORD.match(tokens[stop]) \
                        and not _ar_is_ui(tokens[stop]) \
                        and not tokens[stop].startswith("وال"):
                    stop += 1
                    if tokens[stop - 1].startswith("ال") \
                            and len(tokens[stop - 1]) > 3:
                        break
                if stop > begin:
                    hide.extend(items[begin:stop])
                    names.append(" ".join(tokens[begin:stop]))
                    index = stop
                    continue
                # ترتيب OCR بصري لا قرائي: في شريط اسم عربي يقع الاسم
                # يسار الوسم («سات | المقدمة» D-302) فلا شيء «بعد»
                # الوسم في قائمة الكلمات وبقي الاسم ظاهرًا. عند غياب
                # اسم أمامي في سطر قصير (شريط/بطاقة لا جملة شرح)
                # يُمسح ما قبل الوسم بالشروط نفسها.
                if token in _AR_ROLE_LABELS \
                        and len(tokens) <= 6 and index > 0:
                    begin = index
                    while begin > 0 and index - begin < 4 \
                            and _AR_WORD.match(tokens[begin - 1]) \
                            and not _ar_is_ui(tokens[begin - 1]) \
                            and not tokens[begin - 1].startswith("وال"):
                        begin -= 1
                        if tokens[begin].startswith("ال") \
                                and len(tokens[begin]) > 3:
                            break
                    if begin < index:
                        hide.extend(items[begin:index])
                        names.append(" ".join(tokens[begin:index]))
                        index += 1
                        continue
            index += 1
    # عمود الأسماء يُستنتج من الأسماء الكاملة وحدها (السلوك المُعايَر)،
    # ثم تُضاف الأدلّة الأضعف: اسمٌ مقصوص، ووسمٌ يليه اسم، واسمٌ منفرد.
    hide.extend(_name_column_rows(lines, hide, names))
    hide.extend(_same_column_rows(lines, hide))
    # دليلان متكاملان لعمود اسم الجدول (PR #101 وPR #102): اتحاد
    # الإخفاء — الخصوصية تُغلق على الأمان، وحرّاس التمويه الزائد في
    # كلٍّ منهما مختبَرة في حزمتيهما.
    hide.extend(_table_name_column_rows(lines, hide, names))
    hide.extend(_table_name_column_boxes(lines, hide, names))
    # الطبقة الحتمية الأخيرة (P0، إعادة T-02/T-03 على v1.30.10):
    # جدول طلاب/شهادة يُغطّى بمنطقة واحدة متصلة لا صناديق لكل اسم،
    # وتعذُّر التأكد من حدود المنطقة يحجب اللقطة كلّها عبر
    # ``student_table_guard`` في خطّ المعالجة.
    guard = student_table_guard(list(words))
    hide.extend(guard["regions"])
    names.extend(guard["name_tokens"])
    hide.extend(_soft_name_words(lines, hide, names))
    hide.extend(_labelled_next_lines(lines, hide, names))
    banner_boxes, banner_names = impersonation_banner_boxes(words)
    hide.extend(banner_boxes)
    names.extend(banner_names)
    unique: dict[int, dict] = {}
    for word in hide:
        unique.setdefault(id(word), word)
    return list(unique.values()), list(dict.fromkeys(names))


_INITIALS = re.compile(r"^[A-Z]{2,3}$")


def _shape_content(items: list[dict]):
    """محتوى سطرٍ يشبه اسمًا: (كلمات المحتوى، مؤكَّد؟) أو ``None``.

    سطر مشارك/محادثة/جدول: كلمتان أو ثلاث اسمًا (لاتيني بحرف كبير أو
    عربي)، وقد يرافقه وسم واجهة أو أحرف أفاتار أولى. الاسم خارج كل
    القوائم («Priya Nair» قبل إضافتها، أي اسم أجنبي في جدول) لا دليل
    عليه وحده — الدليل عمودُه: أسطر بالشكل نفسه محاذاةً، فيها اسمان
    مؤكدان فأكثر. قائمة تطبيقات تحت اسم المستخدم فيها مؤكد واحد فقط
    فلا تُمسّ (حالة PowerSchool المقيسة).
    """
    content: list[tuple[dict, str]] = []
    ui_count = 0
    for word in items:
        token = _token(word["text"])
        if not token or _INITIALS.match(token) \
                or not re.search(r"[A-Za-z؀-ۿ]", token):
            continue
        if _TRUNCATED_NAME.match(strip_bidi(word["text"]).strip()):
            content.append((word, token))
        elif _NAME_WORD.match(token) and token.lower() not in _UI_WORDS \
                and token.lower() not in _EN_STOPWORDS:
            content.append((word, token))
        elif _AR_WORD.match(token) and not _ar_is_ui(token):
            content.append((word, token))
        elif token.lower() in _UI_WORDS or _ar_is_ui(token) \
                or token.lower() in _EN_STOPWORDS:
            ui_count += 1
        else:
            return None
    if ui_count > 2 or not (2 <= len(content) <= 3 or (
            len(content) == 1 and _TRUNCATED_NAME.match(
                strip_bidi(content[0][0]["text"]).strip()))):
        return None
    tokens = [t for _w, t in content]
    arabic = [bool(_AR_WORD.match(t)) for t in tokens]
    if any(arabic) and not all(arabic):
        return None
    confirmed = (
        _is_name_line(tokens)
        or _arabic_name_run(tokens, 0) >= 2
        or any(_TRUNCATED_NAME.match(strip_bidi(w["text"]).strip())
               for w, _t in content))
    return content, confirmed


def _name_column_rows(lines, hidden: list[dict],
                      names: list[str]) -> list[dict]:
    """أسطر اسمٍ بالشكل في عمود مشاركين/محادثة/جدول فيه أسماء مؤكدة."""
    hidden_ids = {id(w) for w in hidden}
    shaped = []
    for items in lines.values():
        shape = _shape_content(items)
        if shape is None:
            continue
        content, confirmed = shape
        if all(id(w) in hidden_ids for w, _t in content):
            confirmed = True
        left = min(w["left"] for w, _t in content)
        right = max(w["left"] + w["width"] for w, _t in content)
        height = sorted(w["height"] for w, _t in content)[len(content) // 2]
        shaped.append({"content": content, "confirmed": confirmed,
                       "left": left, "right": right, "height": height,
                       "top": min(w["top"] for w, _t in content)})
    extra: list[dict] = []
    for edge in ("left", "right"):
        groups: dict[int, list[dict]] = {}
        for row in shaped:
            groups.setdefault(round(row[edge] / 16), []).append(row)
        for group in groups.values():
            if len(group) < 3 or sum(r["confirmed"] for r in group) < 2:
                continue
            heights = sorted(r["height"] for r in group)
            median_h = heights[len(heights) // 2]
            # صندوق الكلمة العربية أطول بتشكيلها من اللاتينية في العمود
            # نفسه؛ حدّ ضيق كان يُسقط سطرًا مؤكدًا فينهار الاستنتاج.
            group = [r for r in group
                     if 0.5 <= r["height"] / max(1.0, median_h) <= 2.3]
            if len(group) < 3 or sum(r["confirmed"] for r in group) < 2:
                continue
            for row in group:
                taken = [w for w, _t in row["content"]
                         if id(w) not in hidden_ids]
                if taken:
                    extra.extend(taken)
                    hidden_ids.update(id(w) for w in taken)
                    names.append(" ".join(t for _w, t in row["content"]))
    return extra


#: ترويسات عمود الاسم في جداول الطلاب/الموظفين.
_TABLE_NAME_HEADER_WORDS = {"الاسم", "اسم", "الطالب", "الطالبة", "name", "student"}


def _table_candidate(token: str) -> bool:
    """كلمة يمكن أن تكون جزءًا من اسم في عمود جدول مؤكد السياق.

    أوسع من قواعد السطر المنفرد عمدًا: اسم خارج القوائم بحروف صغيرة،
    أو شوّهه OCR برقم ملتصق («برا5») — السياق (عمود + صفوف + عمود
    حالة/درجة) هو الدليل هنا لا شكل الكلمة وحده. كلمات الواجهة
    والأرقام الصرفة ليست مرشّحة فلا يُؤكل عمود الحالة/الدرجة.
    """
    if len(token) < 2 or not re.search(r"[A-Za-z؀-ۿ]", token):
        return False
    if token.lower() in _UI_WORDS or token.lower() in _EN_STOPWORDS \
            or _ar_is_ui(token) or _INITIALS.match(token):
        return False
    return bool(_AR_WORD.match(token)
                or _NAME_WORD.match(token)
                or _LOWER_NAME_WORD.match(token)
                or re.search(r"[؀-ۿ]{2,}", token)
                or re.search(r"[A-Za-z]{3,}", token))


def _table_name_column_rows(lines, hidden: list[dict],
                            names: list[str]) -> list[dict]:
    """صفوف جدول طلاب/موظفين نجت من كل قاعدة سطرٍ وعمودٍ سابقة.

    رُصد على v1.30.8 (2026-12-24): أسماء ظاهرة كاملة/جزئية في 7 من 11
    لقطة رغم صناديق التمويه. إعادة الإنتاج بعينات اصطناعية أظهرت
    أربعة أسباب: (1) عمود اسم متمركز تتذبذب حوافّه بأكثر من سماحية
    12–16px فتتفتت مجموعات ``_name_column_rows``؛ (2) سطر OCR المدموج
    (اسم + مادة + حالة + درجة) يرفضه ``_shape_content`` وحرّاس
    ``_same_column_rows`` (رقم في السطر، أكثر من 4 كلمات)؛ (3) اسم
    مؤكد واحد فقط في الجدول والباقي خارج القوائم — الشرط كان اسمين؛
    (4) لا اسم مؤكد أصلًا وترويسة «الاسم» لا تُستخدم مرساة عمود.

    هنا الدليل مركّب: مرساة (اسم مؤكد واحد أو ترويسة عمود) + ثلاثة
    صفوف مرشّحة فأكثر في نطاق العمود + دليل جدول (عمود حالة/درجة/
    واجهة متكرر خارج النطاق في صفين فأكثر، أو ترويسة بأعمدة أخرى).
    تُخفى كلمات العمود وحدها لا السطر، فلا يُؤكل عمود مجاور؛ وكلمة
    تتكرر في أغلب الصفوف خارج قلب العمود (مادة/قيمة عمود) تُستبعد
    وتقصّ النطاق عند منتصف الطريق إليها.
    """
    hidden_ids = {id(w) for w in hidden}
    ordered = [sorted(items, key=lambda w: w["left"])
               for items in lines.values() if items]
    if len(ordered) < 3:
        return []

    # مراسي مؤكدة: أسطر فيها كلمات مخفية أصلًا بقواعد الاسم.
    anchors = []
    for items in ordered:
        here = [w for w in items if id(w) in hidden_ids
                and _table_candidate(_token(w["text"]))]
        if here:
            anchors.append((items, min(w["left"] for w in here),
                            max(w["left"] + w["width"] for w in here)))
    # ترويسة عمود اسم: كلمة الترويسة في سطر فيه كلمة عمود أخرى.
    headers = []
    for items in ordered:
        for word in items:
            token = _token(word["text"]).strip(":：")
            if token.lower() in _TABLE_NAME_HEADER_WORDS \
                    or _ar_norm(token) in {_ar_norm(h)
                                           for h in _TABLE_NAME_HEADER_WORDS}:
                others = [w for w in items if w is not word
                          and _token(w["text"])]
                if others:
                    headers.append((items, word))
                break
    if not anchors and not headers:
        return []

    def median(values):
        values = sorted(values)
        return values[len(values) // 2]

    if anchors:
        core_left = median([a[1] for a in anchors])
        core_right = median([a[2] for a in anchors])
        expand = max(60.0, 0.55 * (core_right - core_left))
        header_top = (headers[0][1]["top"] + headers[0][1]["height"]
                      if headers else None)
    else:
        _items, word = headers[0]
        core_left, core_right = word["left"], word["left"] + word["width"]
        # عمود الاسم أعرض من ترويسته بكثير، والاسم العربي يمتدّ يسارها.
        expand = 240.0
        header_top = word["top"] + word["height"]
    left_bound, right_bound = core_left - expand, core_right + expand

    # صفوف مرشّحة: كلمات مرشّحة مركزها داخل النطاق، في أسطر متميزة.
    rows = []
    for items in ordered:
        top = min(w["top"] for w in items)
        if header_top is not None and top < header_top:
            continue
        if anchors and any(items is a[0] for a in anchors):
            continue
        if headers and any(items is h[0] for h in headers):
            continue
        inside = [w for w in items
                  if left_bound <= w["left"] + w["width"] / 2 <= right_bound
                  and _table_candidate(_token(w["text"]))]
        if not 1 <= len(inside) <= 4:
            continue
        if not any(_AR_WORD.match(_token(w["text"]))
                   or _NAME_WORD.match(_token(w["text"]))
                   or _LOWER_NAME_WORD.match(_token(w["text"]))
                   for w in inside):
            continue
        outside = [w for w in items if w not in inside]
        rows.append({"items": items, "inside": inside, "top": top,
                     "outside": outside})
    # صفوف متميزة رأسيًا (سطرا OCR لصف واحد لا يُحسبان صفين).
    rows.sort(key=lambda r: r["top"])
    distinct: list[dict] = []
    for row in rows:
        height = max(w["height"] for w in row["inside"])
        if distinct and row["top"] - distinct[-1]["top"] < 0.6 * height:
            continue
        distinct.append(row)
    rows = distinct
    if len(rows) + len(anchors) < 3 or (len(rows) < 2 and len(anchors) < 2):
        return []

    # دليل جدول: عمود آخر متكرر (حالة/درجة/واجهة) خارج النطاق،
    # أو ترويسة متعددة الأعمدة فوق الصفوف مباشرة.
    def other_column_evidence() -> bool:
        centres = []
        evidence_rows = rows + [{"outside": items}
                                for items, _l, _r in anchors]
        for row in evidence_rows:
            for word in row["outside"]:
                token = _token(word["text"])
                centre = word["left"] + word["width"] / 2
                if left_bound <= centre <= right_bound:
                    continue
                if any(ch.isdigit() for ch in token) \
                        or token.lower() in _UI_WORDS or _ar_is_ui(token):
                    centres.append(centre)
        return any(sum(1 for c in centres if abs(c - centre) <= 60) >= 2
                   for centre in centres)

    header_evidence = False
    if headers and rows:
        _items, word = headers[0]
        first_top = min(r["top"] for r in rows)
        header_evidence = (word["top"] + word["height"] <= first_top
                           <= word["top"] + 5 * max(1.0, word["height"]))
    if not other_column_evidence() and not header_evidence:
        return []

    # كلمة تتكرر في أغلب الصفوف ومركزها خارج قلب العمود قيمةُ عمود
    # مجاور (مادة مثلًا) لا اسم: تُستبعد، ولا يُقصّ النطاق عن اسم
    # لمجرد تشابه اللقب داخل القلب.
    from collections import Counter
    counts = Counter(_token(w["text"]) for r in rows for w in r["inside"])
    repeated_outside = {
        token for token, count in counts.items()
        if count >= 3 and count >= 0.6 * len(rows)
        and any(_token(w["text"]) == token
                and not core_left <= w["left"] + w["width"] / 2 <= core_right
                for r in rows for w in r["inside"])}

    extra: list[dict] = []
    # صف المرساة نفسه قد يكون نصف مخفي: لقبه كُشف واسمُه المشوَّه
    # («برا5 النجار») بقي ظاهرًا بجانب الصندوق — جزئيًا كما رُصد حيًا.
    anchor_rows = [{"inside": [w for w in items
                               if left_bound <= w["left"] + w["width"] / 2
                               <= right_bound
                               and _table_candidate(_token(w["text"]))]}
                   for items, _l, _r in anchors]
    for row in rows + anchor_rows:
        taken = [w for w in row["inside"]
                 if _token(w["text"]) not in repeated_outside
                 and id(w) not in hidden_ids]
        if taken:
            extra.extend(taken)
            names.append(" ".join(_token(w["text"]) for w in taken))
    return extra


def _soft_name_words(lines, hidden: list[dict], names: list[str]) -> list[dict]:
    """أدلّة أضعف من السطر الكامل — انظر ``_TRUNCATED_NAME`` و``_INLINE_NAME_LABELS``."""
    hide: list[dict] = []
    hidden_here = {id(w) for w in hidden}
    for items in lines.values():
        tokens = [_token(w["text"]) for w in items]

        def take(position: int, items: list[dict] = items) -> bool:
            if 0 <= position < len(items) and id(items[position]) not in hidden_here:
                hide.append(items[position])
                hidden_here.add(id(items[position]))
                return True
            return False

        # أحرف الأفاتار الأولى ملاصقةً لاسم مكشوف في السطر نفسه
        # («PN» بجانب Priya Nair) تعرّف بصاحبها كالاسم تمامًا.
        if any(id(w) in hidden_here for w in items):
            for position, token in enumerate(tokens):
                if _INITIALS.match(token):
                    take(position)
        for position, (w, token) in enumerate(zip(items, tokens)):
            raw_token = strip_bidi(w["text"]).strip()
            # اسم عرضٍ مقصوص («Hanaa...»): هو وجاره الملاصق إن كان كلمة
            # بحرفٍ كبير (الشطر الثاني من الاسم: «Mohame... Hesha»).
            if _TRUNCATED_NAME.match(raw_token):
                if take(position):
                    names.append(raw_token)
                for neighbour in (position - 1, position + 1):
                    if 0 <= neighbour < len(tokens):
                        other = tokens[neighbour]
                        if (_NAME_WORD.match(other) or len(other) <= 2) and \
                                other.lower() not in _UI_WORDS:
                            if take(neighbour) and len(other) >= 3:
                                names.append(other)
            # وسمٌ يليه اسم: «Signed by Mohamad Ahmad on …».
            elif _INLINE_NAME_LABELS.match(raw_token) and position + 1 < len(tokens):
                run = _name_run(tokens, position + 1)
                if run >= 2 or (run == 1 and token.lower().rstrip(":") != "by"):
                    taken = [take(k) for k in range(position + 1, position + 1 + run)]
                    if any(taken):
                        names.append(" ".join(tokens[position + 1:position + 1 + run]))
            # اسم أوّل معروف منفردًا («Signature: Maged»، «My Staff Hanaa»).
            elif (_NAME_WORD.match(token) and token.lower() in _FIRST_NAMES
                  and token.lower() not in _AMBIGUOUS_SINGLE):
                if take(position):
                    names.append(token)
    return hide


def _labelled_next_lines(lines, hidden: list[dict], names: list[str]) -> list[dict]:
    """السطر الذي يلي وسمًا قائمًا بذاته («Current User») اسمُ شخص."""
    hidden_ids = {id(w) for w in hidden}
    ordered = list(lines.values())
    extra: list[dict] = []
    for current, following in zip(ordered, ordered[1:]):
        label = " ".join(strip_bidi(w["text"]).strip() for w in current)
        if not _LINE_NAME_LABELS.match(label):
            continue
        tokens = [_token(w["text"]) for w in following]
        run = _name_run(tokens, 0)
        if run == 0:
            continue
        for w in following[:run]:
            if id(w) not in hidden_ids:
                extra.append(w)
                hidden_ids.add(id(w))
        names.append(" ".join(tokens[:run]))
    return extra


#: فرق يسار الكلمة الأولى المقبول ليُعدّ السطر في عمود الأسماء نفسه.
COLUMN_TOLERANCE_PX = 12


def _same_column_rows(lines, hidden: list[dict]) -> list[dict]:
    """أسطرٌ في عمود قائمة الأسماء نفسه، قرأها OCR مشوَّهة.

    قائمة معلّمات حقيقية: «Abdullah Omran» و«Afnan Alharbi» كُشفا، و
    «Adwaa Alwaqdani» قُرئ «مديهة Alwaqdont» فنجا. السطر الذي يبدأ عند
    يسار اسمٍ مكشوف وارتفاعه مثله اسمٌ في القائمة نفسها غالبًا.
    """
    if not hidden:
        return []
    # العمود عمودُ أسماء إن بدأ فيه اسمان مكشوفان فأكثر. اسمٌ واحد
    # (المستخدم نفسه في الترويسة) لا يجعل ما تحته قائمة أشخاص — رُصد
    # تمويه نصوص منشورات المنصّة العربية تحت اسم المستخدم.
    # وسطرٌ فيه كلمة تشبه نسبًا («Alwaqdont») يكفيه اسمٌ واحد في عموده.
    lefts = [w["left"] for w in hidden]
    every = [(w["left"], w["height"]) for w in hidden]
    listed = [(w["left"], w["height"]) for w in hidden
              if sum(1 for x in lefts if abs(x - w["left"]) <= COLUMN_TOLERANCE_PX) >= 2]
    # الواجهة العربية تحاذي الأسماء **يمينًا**: «aljamal» و«meshal, Alawaad»
    # في جدول نتائج PowerSchool يبدآن من موضعين مختلفين وينتهيان عند
    # الحافة نفسها. المحاذاة باليسار وحدها تركت الصفّ الثاني ظاهرًا.
    line_right: dict = {}
    for items in lines.values():
        if any(id(w) in {id(h) for h in hidden} for w in items):
            edge = max(w["left"] + w["width"] for w in items)
            line_right[id(items[0])] = (edge, items[-1]["height"])
    rights = [edge for edge, _ in line_right.values()]
    every_right = list(line_right.values())
    listed_right = [(edge, height) for edge, height in every_right
                    if sum(1 for x in rights if abs(x - edge) <= COLUMN_TOLERANCE_PX) >= 2]
    hidden_ids = {id(w) for w in hidden}
    hidden_spans = []
    for items in lines.values():
        here = [w for w in items if id(w) in hidden_ids]
        if here:
            hidden_spans.append(max(w["left"] + w["width"] for w in here)
                                - min(w["left"] for w in here))
    hidden_spans.sort()
    # فترات عمود الأسماء المكشوفة أفقيًا: صفّ الجدول سطر OCR واحد فيه
    # الاسم ورقمه ودرجته وحالته، وحرّاس «لا أرقام/أربع كلمات» على
    # السطر كله كانت تُسقط الصفّ كله فينجو الاسم المشوَّه/المجهول
    # (T-03). المقطع الواقع في فترة العمود وحده هو ما يُقيَّم ويُخفى،
    # وبقية الأعمدة لا تُمسّ.
    hidden_intervals = []
    for items in lines.values():
        here = [w for w in items if id(w) in hidden_ids]
        if here:
            hidden_intervals.append(
                (min(w["left"] for w in here),
                 max(w["left"] + w["width"] for w in here),
                 max(w["height"] for w in here)))
    listed_intervals = [
        iv for iv in hidden_intervals
        if sum(1 for other in hidden_intervals
               if other[0] <= iv[1] + COLUMN_TOLERANCE_PX
               and iv[0] - COLUMN_TOLERANCE_PX <= other[1]) >= 2]
    extra: list[dict] = []
    for items in lines.values():
        if any(id(w) in hidden_ids for w in items):
            continue
        texts = [w for w in items if strip_bidi(w["text"]).strip("©®@|_-—")]
        if not texts:
            continue
        first = texts[0]
        cleaned = [_token(w["text"]) for w in texts]
        person = _is_person(cleaned)
        segment = []
        intervals = hidden_intervals if person else listed_intervals
        for w in texts:
            centre = w["left"] + w["width"] / 2
            if any(iv[0] - 0.4 * (iv[1] - iv[0]) - COLUMN_TOLERANCE_PX
                   <= centre
                   <= iv[1] + 0.4 * (iv[1] - iv[0]) + COLUMN_TOLERANCE_PX
                   and 0.6 <= w["height"] / max(1.0, iv[2]) <= 1.6
                   for iv in intervals):
                segment.append(w)
        table_segment = bool(segment) and (
            any(any(ch.isdigit() for ch in t) for t in cleaned)
            or len(cleaned) > 4)
        if table_segment:
            texts = segment
            cleaned = [_token(w["text"]) for w in texts]
            first = texts[0]
            person = _is_person(cleaned)
        anchors = every if person else listed
        in_column = any(abs(first["left"] - left) <= COLUMN_TOLERANCE_PX
                        and 0.6 <= first["height"] / max(1.0, height) <= 1.6
                        for left, height in anchors)
        if not in_column:
            edge = max(w["left"] + w["width"] for w in texts)
            right_anchors = every_right if person else listed_right
            in_column = any(abs(edge - right) <= COLUMN_TOLERANCE_PX
                            and 0.6 <= texts[-1]["height"] / max(1.0, height) <= 1.6
                            for right, height in right_anchors)
        if not in_column and not table_segment:
            continue
        # حرّاس التمويه الزائد (إعادة فحص اليوم 2): الاستنتاج بالعمود
        # وحده ابتلع عنوان الجدول وسطرًا تعليميًا ووسوم حقول وسطر خطة
        # مشروعًا. سطر الاسم قصير، بلا أرقام، وأغلب كلماته ليست واجهة،
        # وعرضه قريب من عرض الأسماء المكشوفة في العمود نفسه.
        letter_tokens = [t for t in cleaned
                         if re.search(r"[A-Za-z؀-ۿ]", t)]
        if not 1 <= len(letter_tokens) <= 4:
            continue
        if any(any(ch.isdigit() for ch in t) for t in cleaned):
            continue
        ui_like = sum(1 for t in letter_tokens
                      if t.lower() in _UI_WORDS or _ar_is_ui(t)
                      or t.lower() in _EN_STOPWORDS)
        # مقطع عمودٍ مؤكد في صف جدول: كلمة قرأها OCR كلمةَ واجهة لا
        # تُسقط الاسم كله؛ المقطع الواجهةُ كلُّه (ترويسة) يُترك.
        if ui_like * 2 >= len(letter_tokens) and not (
                table_segment and ui_like < len(letter_tokens)):
            continue
        span = (max(w["left"] + w["width"] for w in texts)
                - min(w["left"] for w in texts))
        if hidden_spans and span > 1.9 * hidden_spans[len(hidden_spans) // 2]:
            continue
        # سطرٌ بلا كلمةٍ تشبه اسمًا (أزمنة، أرقام، كلمات واجهة) ليس اسمًا:
        # «12:15 PM - 12:45 PM» في بطاقةٍ يوافق يسارُها يسارَ اسم مصادفةً.
        # لكن صفّ مشاركٍ قرأه OCR مشوَّهًا كلّه («كم loc ا» مكان
        # «عبدالله الشمري» وأفاتاره) في عمودٍ مؤكد بأسطر عدة يُخفى:
        # لا كلمة واجهة فيه وعرضه عرض اسم.
        looks_named = any(
            (_NAME_WORD.match(t) and len(t) >= 3 and t.lower() not in _UI_WORDS)
            or re.search(r"[؀-ۿ]{3,}", t)
            # لقبٌ منفرد بحرفٍ صغير كما تعرضه PowerSchool («aljamal»)
            or (person and _LOWER_NAME_WORD.match(t))
            for t in cleaned)
        if not looks_named and not (len(letter_tokens) >= 2 and ui_like == 0):
            continue
        for w, t in zip(texts, cleaned):
            if t.lower() not in _UI_WORDS and not _ar_is_ui(t):
                extra.append(w)
    return extra


#: ترويسات عمود اسم في جدول طلاب/معلمين، وكلمات أعمدة ترافقها.
_TABLE_NAME_HEADERS = (
    ("اسم", "الطالب"), ("اسم", "الطالبة"), ("اسم", "الطلاب"),
    ("اسم", "الطالبات"), ("اسم", "المعلم"), ("اسم", "المعلمة"),
    ("اسم", "المستخدم"), ("اسم", "الموظف"), ("الاسم", "الكامل"),
    ("student", "name"), ("teacher", "name"), ("full", "name"),
    ("الاسم",), ("name",), ("الطالب",), ("student",),
)
_TABLE_COMPANION_WORDS = {w.lower() for w in """
    الحالة الدرجة الدرجات الحضور الغياب رقم الهوية المجموع النسبة الفصل
    الصف الشعبة التقييم المستوى المادة التاريخ الوقت الملاحظات
    grade grades status attendance id score total class section
    subject date time remarks level points
""".split()}


def _table_name_column_boxes(lines, hidden: list[dict],
                             names: list[str]) -> list[dict]:
    """عمود اسمٍ دلّت عليه ترويسة جدول: يُغطّى في كل صفٍّ تحتها.

    أقوى أدلّة الجدول وأقلّها اعتمادًا على قراءة الاسم نفسه: اسمٌ
    مشوَّه أو مجهول أو لم يقرأه OCR أصلًا يبقى تحت صندوق العمود
    (fail-closed)، بدل اشتراط تصنيف كل اسم على حدة — وهو ما فشل في
    T-03. حدود العمود من منتصفات المسافة لترويسات الأعمدة المجاورة،
    والجهة الطرفية تمتد بعرض خلية اسمٍ معتاد. لا تُقبل ترويسة
    «الاسم/name» وحدها بلا كلمة عمود مرافقة أو عبارة صريحة، كي لا
    يصير كل وسم نموذجٍ جدولًا.
    """
    all_words = [w for items in lines.values() for w in items]
    hidden_ids = {id(w) for w in hidden}
    extra: list[dict] = []
    for items in lines.values():
        tokens = [_token(w["text"]).strip(":：").lower() for w in items]
        header_at = None
        for phrase in _TABLE_NAME_HEADERS:
            size = len(phrase)
            for start in range(len(tokens) - size + 1):
                if tuple(tokens[start:start + size]) == phrase:
                    header_at = (start, size)
                    break
            if header_at:
                break
        if header_at is None:
            continue
        start, size = header_at
        explicit = size == 2
        others = [w for i, w in enumerate(items)
                  if not start <= i < start + size]
        companion = any(_token(w["text"]).strip(":：").lower()
                        in _TABLE_COMPANION_WORDS for w in others)
        if not explicit and not companion:
            continue
        if explicit and not others and not companion:
            continue
        header = items[start:start + size]
        head_left = min(w["left"] for w in header)
        head_right = max(w["left"] + w["width"] for w in header)
        head_centre = (head_left + head_right) / 2
        head_bottom = max(w["top"] + w["height"] for w in header)
        head_height = max(w["height"] for w in header)
        centres = sorted(w["left"] + w["width"] / 2 for w in others)
        left_neighbours = [c for c in centres if c < head_centre - 4]
        right_neighbours = [c for c in centres if c > head_centre + 4]
        min_half = max(70.0, (head_right - head_left) * 0.9)
        col_left = ((left_neighbours[-1] + head_centre) / 2
                    if left_neighbours else head_centre - min_half)
        col_right = ((right_neighbours[0] + head_centre) / 2
                     if right_neighbours else head_centre + min_half)
        # صفوف تحت الترويسة مجمّعة بمركزها الرأسي، حتى فجوة كبيرة
        # تنهي الجدول. صفٌّ بلا كلمة في العمود ولا رقم ليس صفّ جدول.
        rows: list[list[dict]] = []
        for word in sorted(all_words,
                           key=lambda w: w["top"] + w["height"] / 2):
            centre_y = word["top"] + word["height"] / 2
            if centre_y <= head_bottom + 2:
                continue
            if rows and abs(centre_y - (rows[-1][0]["top"]
                                        + rows[-1][0]["height"] / 2)) \
                    <= max(8.0, 0.7 * max(word["height"],
                                          rows[-1][0]["height"])):
                rows[-1].append(word)
            else:
                rows.append([word])
        previous_bottom = head_bottom
        for row in rows:
            row_top = min(w["top"] for w in row)
            if row_top - previous_bottom > 4.5 * max(1.0, head_height):
                break
            previous_bottom = max(w["top"] + w["height"] for w in row)
            in_column = [w for w in row
                         if col_left - 6 <= w["left"] + w["width"] / 2
                         <= col_right + 6]
            has_digit = any(any(ch.isdigit() for ch in w["text"])
                            for w in row)
            if not in_column and not has_digit:
                continue
            row_height = max(w["height"] for w in row)
            extra.append({
                "text": "", "line": ("table-name-column", round(row_top)),
                "left": max(0.0, col_left), "top": row_top - 2,
                "width": col_right - max(0.0, col_left),
                "height": row_height + 4})
            for word in in_column:
                if id(word) not in hidden_ids:
                    extra.append(word)
                    hidden_ids.add(id(word))
                    token = _token(word["text"])
                    if token and not _ar_is_ui(token) \
                            and token.lower() not in _UI_WORDS:
                        names.append(token)
    return extra


#: نوع حساسية لقطةٍ فيها أسماء طلاب تعذّر التأكد من تغطيتها كاملة —
#: تُحجب كلّها (fail-closed) ببوابات ``sensitive`` القائمة.
STUDENT_NAMES = "student_names"

_STUDENT_HEADER_PHRASES = (
    ("student", "name"), ("اسم", "الطالب"), ("اسم", "الطالبة"),
    ("الطالب", "اسم"), ("الطالبة", "اسم"),
    ("student",), ("students",), ("الطالب",), ("الطالبة",),
    ("الطلاب",), ("الطالبات",),
)
_CERT_WORDS = {"شهادة", "شهاده", "certificate", "تقدير", "إتمام", "اتمام",
               "completion", "achievement"}
_GRADE_TOKEN = re.compile(r"^(?:kg\s?\d|grade\s?\d+|الصف)$", re.I)


def _guard_token(word: dict) -> str:
    return _token(word["text"]).strip(":：").lower()


def _alpha_like(token: str) -> bool:
    """كلمة يمكن أن تكون جزء اسمٍ ولو شوّهها OCR برقم ملتصق.

    «Z0rvane» و«برا5» كانتا تُرفضان من كل قاعدة شكلٍ فتنجو الصفوف
    كاملة (إعادة إنتاج P0). داخل منطقةٍ حتمية لا نحتاج تصنيف الكلمة:
    يكفي أنها ليست واجهةً ولا رقمًا صرفًا.
    """
    letters = sum(ch.isalpha() for ch in token)
    if letters < 2:
        return False
    if token.lower() in _UI_WORDS or token.lower() in _EN_STOPWORDS:
        return False
    if _ar_is_ui(token):
        return False
    return True


def _y_rows(words: list[dict]) -> list[list[dict]]:
    """كلمات مجمّعة بصفوف بصرية (مركز رأسي متقارب) لا بخطوط OCR.

    تقسيم Tesseract كلَّ خليةٍ خطًّا مستقلًّا كان يُسقط نصف الاسم:
    خطّ اللقب وخطّ الاسم الأول على الارتفاع نفسه فيُحسبان صفًّا واحدًا
    مكرّرًا ويُترك الثاني (إعادة إنتاج P0).
    """
    rows: list[list[dict]] = []
    for word in sorted(words,
                       key=lambda w: w["top"] + w["height"] / 2):
        centre = word["top"] + word["height"] / 2
        if rows:
            ref = rows[-1][0]
            ref_centre = ref["top"] + ref["height"] / 2
            if abs(centre - ref_centre) <= max(
                    8.0, 0.7 * max(word["height"], ref["height"])):
                rows[-1].append(word)
                continue
        rows.append([word])
    for row in rows:
        row.sort(key=lambda w: w["left"])
    return rows


def _region(left: float, top: float, right: float, bottom: float,
            kind: str) -> dict:
    left = max(0.0, left)
    top = max(0.0, top)
    return {"text": "", "line": ("student-region", kind, round(top)),
            "left": left, "top": top,
            "width": max(2.0, right - left),
            "height": max(2.0, bottom - top)}


def _tokens_in_regions(words: list[dict],
                       regions: list[dict]) -> list[str]:
    tokens = []
    for word in words:
        token = _token(word["text"])
        if not _alpha_like(token):
            continue
        cx = word["left"] + word["width"] / 2
        cy = word["top"] + word["height"] / 2
        if any(r["left"] <= cx <= r["left"] + r["width"]
               and r["top"] <= cy <= r["top"] + r["height"]
               for r in regions):
            tokens.append(token)
    return tokens


def student_table_guard(words: Iterable[dict]) -> dict:
    """حماية حتمية لأسماء الطلاب: منطقة واحدة أو حجب اللقطة كلّها.

    لماذا طبقة جديدة فوق #101/#103 — إعادة T-02/T-03 حيًّا على
    v1.30.10 أبقت أسماء ظاهرة في 7 من 11 لقطة، وإعادة الإنتاج
    بعينات اصطناعية أظهرت آليات الفلتة:

    1. ترويسة «STUDENT (22)» في PowerTeacher Pro: العدد «(22)»
       يُحسب عمودًا مجاورًا فيُقصّ صندوق العمود عند منتصف المسافة
       إليه، فيغطي أول الاسم ويترك بقيته. وبقية الترويسات تواريخ
       واجبات لا كلمة مرافقة (grade/status) فيُرفض الصندوق أصلًا.
    2. اسمٌ شوّهه OCR برقم («Z0rvane») لا يطابق أي قاعدة شكل،
       وصفُّه يُرفض كله فلا مرساة ولا صفّ مرشّح.
    3. كل خلية خطُّ OCR مستقل: نصف الاسم يُحسب صفًّا مكرّرًا.
    4. اسم الطالب المحدد في اللوحة الجانبية واسم شهادة عربي خارج
       القوائم: لا سياق جدول يغطيهما.

    القاعدة هنا لا تصنّف اسمًا اسمًا: رصدُ جدول طلاب (ترويسة
    STUDENT/اسم الطالب أو صفوف مرقّمة متسلسلة بأسماء ودرجات)
    يُموّه عمود الأسماء **منطقةً واحدة متصلة** من أسفل الترويسة
    لأسفل آخر صفّ، بعرضٍ يصل لحدّ العمود التالي — فالصفّ الذي لم
    يقرأه OCR أصلًا مغطّى أيضًا. واسم اللوحة الجانبية واسم
    الشهادة/التقرير شريطٌ كامل بعرض سطره. وإن تعذّر تثبيت حدود
    المنطقة (ترويسة بعدد طلاب وبلا صفوف مقروءة تُحدّد أسفل
    الجدول، أو شهادة بوسم طالب وبلا سطر اسم يُحدّد موضعه)
    فاللقطة تُحجب كلّها: ``withhold`` — كشفٌ لا يُستردّ، وحجبُ
    لقطةٍ يُعاد تصويرها.

    يعيد ``{"regions": [...], "withhold": bool, "reason": str,
    "name_tokens": [...]}`` — المناطق صناديق اصطناعية بلا نصّ
    تصلح لـ``blur_boxes``، والرموز لحذف الأسماء من نصّ الشاشة.
    """
    words = [w for w in words if _token(w["text"])]
    result = {"regions": [], "withhold": False, "reason": "",
              "name_tokens": []}
    if not words:
        return result
    lines: "OrderedDict[tuple, list[dict]]" = OrderedDict()
    for word in words:
        lines.setdefault(word["line"], []).append(word)
    rows = _y_rows(words)
    max_right = max(w["left"] + w["width"] for w in words)
    max_bottom = max(w["top"] + w["height"] for w in words)
    regions: list[dict] = []
    reasons: list[str] = []
    table_right: float | None = None
    header_lines: set[int] = set()

    # -- 1) جدول طلاب بترويسة -------------------------------------
    for items in lines.values():
        tokens = [_guard_token(w) for w in items]
        header_at = None
        for phrase in _STUDENT_HEADER_PHRASES:
            size = len(phrase)
            for start in range(len(tokens) - size + 1):
                if tuple(tokens[start:start + size]) == phrase:
                    header_at = (start, size)
                    break
            if header_at:
                break
        if header_at is None:
            continue
        start, size = header_at
        # الترويسة عند طرف سطرها؛ «Current Student Selection» وسمٌ
        # في وسط جملة لا عمود جدول.
        if start not in (0, len(tokens) - size):
            continue
        header = items[start:start + size]
        head_left = min(w["left"] for w in header)
        head_right = max(w["left"] + w["width"] for w in header)
        head_bottom = max(w["top"] + w["height"] for w in header)
        head_height = max(w["height"] for w in header)
        rtl = any(re.search(r"[؀-ۿ]", t) for t in tokens[start:start + size])
        # عدد الطلاب ملاصقٌ للترويسة («STUDENT (22)») — دليل جدول
        # قوي، وليس عمودًا مجاورًا يُقصّ عنده العرض.
        count = None
        count_word = None
        for index in (start + size, start - 1):
            if 0 <= index < len(items) and tokens[index].isdigit() \
                    and 1 <= int(tokens[index]) <= 500:
                count = int(tokens[index])
                count_word = items[index]
                break
        others = [w for w in items
                  if w not in header and w is not count_word]
        below = [row for row in rows
                 if min(w["top"] for w in row) >= head_bottom - 2]
        numbered = []
        for row in below:
            first = row[-1] if rtl else row[0]
            token = _guard_token(first)
            if token.isdigit() and 1 <= int(token) <= 99:
                numbered.append(row)
        # ترويسة جدول أخواتها ترويسات أعمدة (واجهة/تواريخ/أرقام)؛
        # «الطالبة تولين رغيد النجار» في شهادة أخواتها اسمٌ لا أعمدة،
        # فليست جدولًا — تعالجها قاعدتا الوسم والشهادة أدناه.
        column_like = bool(others) and all(
            not _alpha_like(_token(w["text"]))
            or _guard_token(w) in _TABLE_COMPANION_WORDS
            or len(_guard_token(w)) <= 2 for w in others)
        if count is None and not column_like and len(numbered) < 3:
            continue            # وسم منفرد — تعالجه قاعدة الوسم أدناه
        header_lines.add(id(items))
        # حدّ العمود التالي من ترويسات السطر نفسه، لا منتصف مسافة.
        if rtl:
            neighbours = [w["left"] + w["width"] for w in others
                          if w["left"] + w["width"] < head_left - 20]
            next_edge = max(neighbours) if neighbours else None
        else:
            neighbours = [w["left"] for w in others
                          if w["left"] > head_right + 20]
            next_edge = min(neighbours) if neighbours else None
        # صفوف الجدول: متصلة من أسفل الترويسة حتى فجوة كبيرة.
        table_rows: list[list[dict]] = []
        previous_bottom = head_bottom
        pitch = None
        for row in below:
            row_top = min(w["top"] for w in row)
            if table_rows and pitch and \
                    row_top - previous_bottom > 2.5 * pitch:
                break
            if table_rows:
                pitch = row_top - min(w["top"] for w in table_rows[-1])
            table_rows.append(row)
            previous_bottom = max(w["top"] + w["height"] for w in row)
        name_words: list[dict] = []
        for row in table_rows:
            ordered = sorted(row, key=lambda w: w["left"],
                             reverse=rtl)
            cluster: list[dict] = []
            for word in ordered:
                token = _token(word["text"])
                if not cluster:
                    near = (word["left"] + word["width"]
                            >= head_left - 60) if rtl else \
                        (word["left"] <= head_right + 60
                         and word["left"] >= head_left - 60)
                    if near and _alpha_like(token):
                        cluster.append(word)
                    continue
                if not _alpha_like(token):
                    break
                gap = (cluster[-1]["left"]
                       - (word["left"] + word["width"])) if rtl else \
                    (word["left"]
                     - (cluster[-1]["left"] + cluster[-1]["width"]))
                if gap > 80:
                    break
                cluster.append(word)
            name_words.extend(cluster)
        if count is not None and count >= 3 and len(table_rows) < 3:
            result["withhold"] = True
            reasons.append(
                "ترويسة جدول طلاب بعدد وبلا صفوف مقروءة تُحدّد "
                "أسفل الجدول")
            continue
        if not table_rows or not name_words:
            if count is not None and count >= 3:
                result["withhold"] = True
                reasons.append("جدول طلاب بلا أسماء مقروءة تُحدّد "
                               "عرض العمود")
            continue
        left = min([head_left] + [w["left"] for w in name_words]
                   + [w["left"] for row in numbered for w in row[:1]])
        right = max([head_right]
                    + [w["left"] + w["width"] for w in name_words])
        if next_edge is not None:
            # لحدّ العمود التالي — اسمٌ أطول من كل المقروء يبقى
            # داخل عموده؛ وإن تجاوز مقروءٌ الحدَّ نتبعه لا نقصّه.
            if rtl:
                left = min(left, next_edge + 10)
            else:
                right = max(right + 12, next_edge - 10)
        else:
            pad = max(48.0, 3 * head_height)
            if rtl:
                left -= pad
            else:
                right += pad
        bottom = max(w["top"] + w["height"] for w in table_rows[-1])
        if pitch:
            bottom += 0.6 * pitch
        if count is not None and count > len(table_rows) \
                and bottom >= max_bottom - (pitch or head_height):
            bottom = max_bottom + (pitch or head_height)
        region = _region(left - 6, head_bottom - 2, right + 6,
                         bottom, "table")
        regions.append(region)
        table_right = region["left"] + region["width"]

    # -- 2) صفوف مرقّمة متسلسلة بلا ترويسة مقروءة ------------------
    if not regions:
        numbered_rows: list[tuple[int, list[dict], list[dict]]] = []
        for row in rows:
            first = row[0]
            token = _guard_token(first)
            if not token.isdigit() or not 1 <= int(token) <= 99:
                continue
            name_cluster: list[dict] = []
            for word in row[1:]:
                if not _alpha_like(_token(word["text"])):
                    break
                if name_cluster and word["left"] - (
                        name_cluster[-1]["left"]
                        + name_cluster[-1]["width"]) > 80:
                    break
                name_cluster.append(word)
            if name_cluster and name_cluster[0]["left"] - (
                    first["left"] + first["width"]) <= 80:
                numbered_rows.append((int(token), row, name_cluster))
        # أطول تتابع متصل
        best: list = []
        run: list = []
        for entry in numbered_rows:
            if run and entry[0] != run[-1][0] + 1:
                run = []
            run.append(entry)
            if len(run) > len(best):
                best = list(run)
        if len(best) >= 5:
            xs = [entry[1][0]["left"] for entry in best]
            same_column = max(xs) - min(xs) <= 24
            short_names = all(1 <= len(entry[2]) <= 4 for entry in best)
            trailing = sum(
                1 for _n, row, cluster in best
                if any(w not in cluster and (
                    any(ch.isdigit() for ch in w["text"])
                    or _guard_token(w) in _UI_WORDS)
                    for w in row))
            width = max(w["left"] + w["width"]
                        for _n, _r, c in best for w in c) - min(xs)
            # خطوات مرقّمة جُملٌ طويلة بلا درجات/حالات بعدها — ليست
            # جدول طلاب. الدرجة/الحالة بعد الاسم هي الفارق.
            if same_column and short_names and trailing >= 3 \
                    and width <= 0.65 * max_right:
                left = min(xs) - 6
                right = max(w["left"] + w["width"]
                            for _n, _r, c in best for w in c) + 48
                top = min(w["top"] for _n, r, _c in best for w in r) - 4
                bottom = max(w["top"] + w["height"]
                             for _n, r, _c in best for w in r) + 8
                region = _region(left, top, right, bottom, "numbered")
                regions.append(region)
                table_right = region["left"] + region["width"]

    # -- 3) اسم الطالب المحدد في لوحة جانبية -----------------------
    if table_right is not None:
        panel = [w for w in words
                 if w["left"] > table_right + 60
                 and w["left"] > 0.5 * max_right]
        if panel:
            panel_left = min(w["left"] for w in panel)
            panel_right = max(w["left"] + w["width"] for w in panel)
            for row in _y_rows(panel):
                row_top = min(w["top"] for w in row)
                if row_top > 0.55 * max_bottom:
                    break
                tokens = [_token(w["text"]) for w in row]
                alpha = [t for t in tokens if _alpha_like(t)]
                if not alpha or len(alpha) > 5:
                    continue
                height = max(w["height"] for w in row)
                regions.append(_region(
                    panel_left - 6, row_top - 0.4 * height,
                    panel_right + 6, row_top + 1.5 * height, "panel"))
                break

    # -- 4) وسم اسم طالب وقيمته (لوحة/تقرير/شهادة) ----------------
    label_value_found = False
    for items in lines.values():
        if id(items) in header_lines:
            continue
        tokens = [_guard_token(w) for w in items]
        label_at = None
        for phrase in (("اسم", "الطالب"), ("اسم", "الطالبة"),
                       ("الطالب", "اسم"), ("الطالبة", "اسم"),
                       ("student", "name"), ("الطالب",), ("الطالبة",),
                       ("student",)):
            size = len(phrase)
            for start in range(len(tokens) - size + 1):
                if tuple(tokens[start:start + size]) == phrase:
                    label_at = (start, size)
                    break
            if label_at:
                break
        if label_at is None or len(items) > 8:
            continue
        start, size = label_at
        if size == 1 and len(items) > 4 \
                and start not in (0, len(items) - 1):
            continue        # «الطالب» وسط جملة درس لا وسم قيمة
        value = [w for i, w in enumerate(items)
                 if not start <= i < start + size
                 and _alpha_like(_token(w["text"]))]
        label = items[start:start + size]
        height = max(w["height"] for w in items)
        if value:
            label_value_found = True
            left = min(w["left"] for w in label + value)
            right = max(w["left"] + w["width"] for w in label + value)
            top = min(w["top"] for w in items)
            regions.append(_region(left - 10, top - 0.5 * height,
                                   right + 10, top + 1.6 * height,
                                   "label"))
        else:
            label_bottom = max(w["top"] + w["height"] for w in label)
            for row in rows:
                row_top = min(w["top"] for w in row)
                if row_top < label_bottom - 2:
                    continue
                if row_top - label_bottom > 3.5 * height:
                    break
                alpha_words = [w for w in row
                               if _alpha_like(_token(w["text"]))]
                if not alpha_words:
                    continue
                label_value_found = True
                row_height = max(w["height"] for w in row)
                regions.append(_region(
                    min(w["left"] for w in row) - 10,
                    row_top - 0.5 * row_height,
                    max(w["left"] + w["width"] for w in row) + 10,
                    row_top + 1.6 * row_height, "label"))
                break

    # -- 5) شهادة/تقرير باسم طالب ----------------------------------
    all_tokens = [_guard_token(w) for w in words]
    # KG3 وحدها في لوحة جانبية ليست شهادة؛ كلمة الشهادة نفسها هي
    # الدليل، والصفّ يشدّد الحجب عند غياب سطر الاسم.
    certificate = any(t in _CERT_WORDS for t in all_tokens)
    if certificate:
        name_rows = []
        for row in rows:
            tokens = [_token(w["text"]) for w in row]
            arabic_run = any(_arabic_name_run(tokens, i) >= 2
                             for i in range(len(tokens)))
            # اسم عربي أوله خارج القائمة في شهادة: لقب معرّف في سطر
            # قصير يكفي — اشتراط اسم أول معروف ترك جزءًا ظاهرًا حيًّا.
            arabic_alpha = [t for t in tokens
                            if _AR_WORD.match(t) and _alpha_like(t)]
            if len(tokens) <= 6 and len(arabic_alpha) >= 2 and any(
                    _ar_surname_token(t) for t in arabic_alpha):
                arabic_run = True
            latin_name = any(
                _is_name_line(tokens[i:i + size])
                for size in (3, 2)
                for i in range(len(tokens) - size + 1))
            if arabic_run or latin_name:
                name_rows.append(row)
        if name_rows:
            for row in name_rows:
                height = max(w["height"] for w in row)
                left = min(w["left"] for w in row)
                right = max(w["left"] + w["width"] for w in row)
                span = right - left
                top = min(w["top"] for w in row)
                # شريط كامل بعرض السطر وارتفاعه مضاعفًا: جزء الاسم
                # الذي لم يقرأه OCR أو انفصل سطرًا مجاورًا داخل
                # الشريط، لا صندوق لكل كلمة مقروءة.
                regions.append(_region(
                    left - 0.08 * span - 10, top - 0.7 * height,
                    right + 0.08 * span + 10, top + 1.9 * height,
                    "certificate"))
        elif not label_value_found and (
                any(t in ("الطالب", "الطالبة", "student", "اسم")
                    for t in all_tokens)
                or any(_GRADE_TOKEN.match(t) for t in all_tokens)):
            result["withhold"] = True
            reasons.append(
                "شهادة/تقرير بوسم طالب وبلا سطر اسم مقروء يُحدّد "
                "موضع التمويه")

    result["regions"] = regions
    result["reason"] = "؛ ".join(reasons)
    result["name_tokens"] = _tokens_in_regions(words, regions)
    return result


def blur_boxes(image_path: Path, boxes: list[dict], pad: int = 3) -> bool:
    """يطمس المستطيلات بتعبئة صلبة ويحفظ الصورة مكانها.

    تدقيق اليوم 2: البكسلة ÷8 تحتفظ بنمط لوني قد يُقرأ عند التكبير
    للأسماء الكبيرة؛ التعبئة الصلبة لا رجعة فيها بصريًا. الهامش نسبي
    لارتفاع النص فلا ينجو حرف أول/أخير في الخطوط الكبيرة.
    """
    if not boxes:
        return False
    from PIL import Image, ImageDraw

    with Image.open(image_path) as source:
        image = source.convert("RGB")
    original = image.copy()
    draw = ImageDraw.Draw(image)
    for box in boxes:
        # سقف للهامش: صندوق QR ارتفاعه مئات البكسلات، وهامش ربع ارتفاعه
        # كان يبتلع شرحًا مشروعًا تحته («امسح الرمز للربط»). والصندوق
        # الطويل أصلًا (منطقة عمود طلاب/وجه موسّع/QR) هامشه pad فقط:
        # هامش 12 لأعلى كان يبتلع ترويسة الجدول فوق منطقة الأسماء.
        margin = (pad if int(box["height"]) >= 80
                  else max(pad, min(12, int(box["height"]) // 4)))
        left = max(0, int(box["left"]) - margin)
        top = max(0, int(box["top"]) - margin)
        right = min(image.width, int(box["left"] + box["width"]) + margin)
        bottom = min(image.height, int(box["top"] + box["height"]) + margin)
        if right - left < 2 or bottom - top < 2:
            continue
        # التعبئة بلون خلفية الصندوق نفسه (وسيط محيطه في الأصل) لا
        # كتلة سوداء قبيحة على واجهة بيضاء (مخرج 2026-12-24).
        # التغطية كاملة كما هي — المستطيل كله يُملأ، والإطار المدوَّر
        # زينة فوقه لا بديل عنه، فلا ينجو بكسل من الأصل.
        ring: list[Any] = []
        for x in range(max(0, left - 2), min(image.width, right + 2), 4):
            if top >= 2:
                ring.append(original.getpixel((x, top - 2)))
            if bottom + 1 < image.height:
                ring.append(original.getpixel((x, bottom + 1)))
        for y in range(max(0, top - 2), min(image.height, bottom + 2), 4):
            if left >= 2:
                ring.append(original.getpixel((left - 2, y)))
            if right + 1 < image.width:
                ring.append(original.getpixel((right + 1, y)))
        if box.get("fill"):
            # لون خلفية معروف من الكاشف (شريط أزرق/قطعة عنابية): وسيط
            # المحيط هنا يخلط أبيض المحتوى أسفل الشريط فيخرج رقعة
            # بيضاء قبيحة فوق شريط داكن (T-03 v1.30.26).
            raw_fill = box["fill"]
            channels: tuple = tuple(raw_fill) if isinstance(raw_fill, tuple) else ()
            fill = (tuple(int(c) for c in channels[:3])
                    if channels else (38, 42, 52))
        elif ring:
            fill = tuple(sorted(px[ch] for px in ring)[len(ring) // 2]
                         for ch in range(3))
        else:
            fill = (38, 42, 52)
        draw.rectangle([left, top, right - 1, bottom - 1], fill=fill)
        edge = tuple(max(0, min(255, int(c * 0.82))) for c in fill)
        radius = max(2, min(8, (bottom - top) // 3))
        draw.rounded_rectangle([left, top, right - 1, bottom - 1],
                               radius=radius, outline=edge, width=1)
    suffix = image_path.suffix.lower()
    if suffix in (".jpg", ".jpeg"):
        image.save(image_path, quality=88)
    else:
        image.save(image_path)
    return True


def scrub_person_terms(glossary: str) -> str:
    """يحذف من قائمة مصطلحات مفصولة بفواصل ما يبدو اسم شخص أو بريدًا.

    مصطلحات الشاشة المستخرجة آليًّا (``video/screen_terms``) تحمل أسماء
    المعلّمات كما تظهر في القوائم («Alhanouf Alsubaie»). تنفع التفريغ
    محلّيًّا، لكنها لا تُرسل إلى مزوّد سحابي حين يُطلب إخفاء الأسماء.
    """
    kept = []
    for term in re.split(r"[،,]", glossary or ""):
        term = " ".join(term.split())
        if not term or _EMAIL.search(term):
            continue
        if looks_like_person_name(term):
            continue
        # مصطلح من كلمتين بحرف كبير ليستا واجهة: اسم مجهول محتمل.
        words_all = term.split()
        if len(words_all) >= 2 and all(
                _NAME_WORD.match(w) and w.lower() not in _UI_WORDS
                for w in words_all[:2]):
            continue
        from video.sensitive import scrub_sensitive_text
        if scrub_sensitive_text(term) != term:
            continue
        words = term.split()
        if len(words) == 1 and words[0].lower() in _FIRST_NAMES:
            continue
        kept.append(term)
    return "، ".join(kept)


def scrub_names_from_text(text: str, names: Iterable[str]) -> str:
    """يحذف الأسماء من نصّ بمرونة ترقيم واتجاه.

    النص المنقّى كان يسرّب أسماء مكشوفة حرفيًا لأن النص يحمل علامات
    اتجاه وفواصل («Sara Alotaibi, Khalid…») بينما الاسم المكتشف
    كلمات مفصولة بمسافات. يُحذف الاسم كاملًا بفواصل مرنة، ثم كل كلمة
    مميزة منه وحدها (ليست واجهة ولا وظيفية) أينما ظهرت في النص.
    """
    text = strip_bidi(text or "")
    tokens: set[str] = set()
    for name in sorted({strip_bidi(n).strip() for n in names if n.strip()},
                       key=len, reverse=True):
        parts = [re.escape(_token(part)) for part in name.split()
                 if _token(part)]
        if not parts:
            continue
        pattern = r"[\s,،:;.\-]*".join(parts)
        text = re.sub(rf"(?<![\w]){pattern}(?![\w])", "", text)
        for part in name.split():
            token = _token(part)
            if len(token) >= 4 and token.lower() not in _UI_WORDS \
                    and token.lower() not in _EN_STOPWORDS \
                    and not _ar_is_ui(token):
                tokens.add(token)
    for token in sorted(tokens, key=len, reverse=True):
        text = re.sub(rf"(?<![\w]){re.escape(token)}(?![\w])", "", text)
    return text


def _scrub_role_bar_line(line: str) -> str:
    """يحذف شريط «وسم دور + اسم» من سطر OCR بأي ترتيب (B1 v1.30.32).

    الترتيب البصري («سات المقدمة») بقي كاملًا في ``keyframes.json``
    وحذف الاسم وحده ترك الوسم. سطر قصير (≤5 كلمات) فيه وسم دور
    وكلمة عربية مجاورة ليست واجهة: يُحذفان مع حرف أفاتار مفرد
    ملاصق. جملة شرح طويلة عن «المقدمة» لا تُمسّ.
    """
    tokens = line.split()
    if len(tokens) > 5:
        return line
    cleaned = [_token(t).strip(":：") for t in tokens]
    drop: set[int] = set()
    for index, token in enumerate(cleaned):
        if token not in _AR_ROLE_LABELS:
            continue
        for step in (-1, 1):
            pos = index + step
            taken = 0
            while 0 <= pos < len(tokens) and taken < 3:
                near = cleaned[pos]
                if len(near) == 1 and re.match(
                        r"[A-Za-z\u0600-\u06FF]", near):
                    drop.add(pos)
                    break
                if not _AR_WORD.match(near) or _ar_is_ui(near) \
                        or near.startswith("وال"):
                    break
                drop.add(pos)
                taken += 1
                if near.startswith("ال") and len(near) > 3:
                    break
                pos += step
        if drop:
            drop.add(index)
    return " ".join(t for i, t in enumerate(tokens) if i not in drop)


def scrub_text(text: str, names: Iterable[str]) -> str:
    """يحذف الأسماء المكتشفة وعناوين البريد من نصّ الشاشة.

    الأسماء المكتشفة من هندسة الكلمات وحدها لا تكفي: وسم الدور واسم
    صاحبه قد يقعان في سطرَي OCR مختلفين أو بترتيب بصري معكوس، فيبقى
    «المقدمة سات» في ``keyframes.json`` رغم طمس الصورة (D-302 حيًّا
    على v1.30.30). كشف النص الحرّ (وسم دور + ما بعده) يُحذف هنا أيضًا.
    """
    from video.sensitive import detect_person_names

    # الكشف سطرًا سطرًا: مدى اسم يعبر الأسطر يبتلع ما بعد الاسم في
    # سطر تالٍ («ZIP» بعد اسم مشارك) وهو ليس جزءًا منه.
    text = "\n".join(_scrub_role_bar_line(line)
                     for line in (text or "").splitlines())
    detected = [name for line in (text or "").splitlines()
                for name in detect_person_names(line)]
    text = scrub_names_from_text(text, list(names) + detected)
    text = _EMAIL.sub("", text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if len(line) >= 2)


def redact_keyframe(image_path: Path, words: list[dict], text: str, *,
                    strict: bool = False,
                    boxes_out: list | None = None) -> tuple[str, list[str]]:
    """يموّه الأسماء في اللقطة ويعيد (النصّ منقّى، الأسماء).

    ``strict``: فشل التمويه يُرمى بدل أن يُسجَّل ويُبتلع — فحص الخصوصية
    (‏``core/pipeline_media``) لا يجوز أن يَسِم صورةً «مموّهة» لم تُموَّه.
    ``boxes_out`` إن مُرّرت تُملأ بصناديق الطمس الفعلية (أسماء وطبقة
    بكسل) لتعرف بوابة التمويه أي كلمات غُطّيت فلا تعيد OCR اللقطة.
    """
    boxes, names = find_name_boxes(words)
    # طبقة البكسل: قطعة عنابية علوية تُغطّى ولو لم يقرأ OCR أي كلمة
    # منها، ومعها شارة حساب طرف الشريط وأقراص أفاتار بأحرف أولى —
    # هوية لا تعتمد على قراءة OCR ولا على سياق انهار بطمس سابق
    # (T-03 v1.30.26: اسم الشريط وأحرف الشبكة والحساب معًا).
    image = _load_rgb(image_path)
    if image is None:
        # ثغرة مراجعة 2026-12-25 23:13: صورة لا تُفتح كانت تتخطى
        # طبقات البكسل الثلاث صامتة حتى مع strict، فتخرج بلا تغطية
        # شريط/شارة/أفاتار وبلا إشارة فشل — ليس fail-closed. الصارم
        # يرمي فيُحجب/يُعاد فحصها، وغير الصارم يسجّل بصوت عالٍ.
        message = (f"تعذّر فتح الصورة لفحص التمويه البكسلي: "
                   f"{image_path.name}")
        if strict:
            raise OSError(message)
        logger.warning(message)
    else:
        banner = _red_banner_box_in(image)
        if banner is not None:
            boxes = boxes + [banner]
        boxes = boxes + _top_bar_account_boxes(image, banner)
        avatar_boxes = _avatar_initials_boxes(image, words)
        boxes = boxes + avatar_boxes
        # شريط الاسم الملاصق للأفاتار بالبكسل (D-234): لا يُترك
        # لقراءة OCR وحدها — فاتتها فخرج الاسم كاملًا حيًّا.
        boxes = boxes + _avatar_adjacent_text_boxes(image, avatar_boxes)
        # لوحة الاسم السفلية الداكنة (D-244) بلا اعتماد على OCR.
        boxes = boxes + _lower_third_nameplate_boxes(image)
    if boxes:
        # الأفاتار ملاصق للاسم (يسارًا في LTR ويمينًا في RTL) يعرّف
        # بصاحبه ولو طُمس الاسم. المربع متمركز على سطر الاسم وينكمش
        # عند أول كلمة مشروعية في طريقه (وسم حقل في RTL، توقيع، عنوان):
        # المربع القديم (2.6× الارتفاع مزاحًا لأعلى) محا وسوم إعدادات
        # وعنوانها وسطر الخطة في إعادة فحص اليوم 2.
        hidden_ids = {id(b) for b in boxes}
        lines: dict = {}
        for box in boxes:
            lines.setdefault(box.get("line"), []).append(box)
        avatars = []
        for group in lines.values():
            # صندوق عمود جدول اصطناعي ليس اسمًا له أفاتار، وصفّ جدول
            # (رقم/حالة في سطره) لا أفاتار ملاصقًا له: المربع الأعمى
            # على جانبي كل اسم كان يغطي خلايا وعناصر واجهة مجاورة في
            # لقطات الجداول (T-03). الأفاتار لقوائم المشاركين/المحادثة.
            if not any(b.get("text") for b in group):
                continue
            line_words = [w for w in words
                          if w.get("line") == group[0].get("line")]
            if any(any(ch.isdigit() for ch in w["text"])
                   for w in line_words) or len(line_words) > 5:
                continue
            height = max(b["height"] for b in group)
            side = height * 2.4
            centre = (min(b["top"] for b in group)
                      + max(b["top"] + b["height"] for b in group)) / 2
            top = centre - side / 2
            left_edge = min(b["left"] for b in group)
            right_edge = max(b["left"] + b["width"] for b in group)
            for direction in (-1, 1):
                start = right_edge + 2 if direction > 0 else left_edge - 2
                reach = side
                for word in words:
                    if id(word) in hidden_ids:
                        continue
                    token = _token(word["text"])
                    if _INITIALS.match(token):
                        continue        # أحرف الأفاتار نفسه — تُطمس
                    # رمز قصير داخل منطقة الأفاتار («6» قراءة PN) محتوى
                    # الأفاتار نفسه لا نص مشروع يوقف المربع.
                    offset = (word["left"] - start if direction > 0
                              else start - (word["left"] + word["width"]))
                    if len(token) <= 3 and offset <= side * 0.5 \
                            and word["width"] <= side:
                        continue
                    # مركز الكلمة داخل المربع لا مجرد ملامسة حافته:
                    # سطر رسالة أسفل اسم الإشعار كان يلغي صندوق أفاتاره.
                    w_centre = word["top"] + word["height"] / 2
                    if not top <= w_centre <= top + side:
                        continue
                    if direction > 0 and start <= word["left"] < start + reach:
                        reach = min(reach, word["left"] - start - 2)
                    elif direction < 0 and start - reach < \
                            word["left"] + word["width"] <= start:
                        reach = min(reach,
                                    start - (word["left"] + word["width"]) - 2)
                if reach >= height * 0.7:
                    avatars.append({
                        "left": start if direction > 0 else start - reach,
                        "top": top, "width": reach, "height": side})
        boxes = boxes + avatars
        if boxes_out is not None:
            boxes_out.extend(boxes)
        try:
            blur_boxes(image_path, boxes)
        except Exception as exc:                     # noqa: BLE001
            logger.warning(f"تعذّر تمويه الأسماء في {image_path.name}: {exc}")
            if strict:
                raise
    return scrub_text(text, names), names
