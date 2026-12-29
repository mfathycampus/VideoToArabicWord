"""قبول إصلاح جذر PR #143 (خصم ثامن 2026-12-29): وسم غير مدرج
بأي فاصل وترتيب — قيمة الاسم/المعرّف تُصندق كلها بلا سقف،
والتعليمة/العنوان النظيف لا يُحجب. معايير مكتوبة قبل الإصلاح:
حساسة PASS فقط إن غطّت الصناديق كل كلمات القيمة وبقيت خارج
sanitize؛ نظيفة PASS فقط إن لم تُصندق قيمتها وبقي سطرها."""
from video.masking_gate import (labelled_name_value_boxes,
                                sanitize_ocr_text, scan_final_text)

# (النص، كلمات القيمة الحساسة الواجب تغطيتها كلها)
SENSITIVE = [
    ("حارس البوابة: سطام العنزي", ["سطام", "العنزي"]),
    ("Gatekeeper: Zorvan Kelmit", ["Zorvan", "Kelmit"]),
    ("مفتش السلامة - نوف الشمري", ["نوف", "الشمري"]),
    ("Lifeguard = Bramwell Quist", ["Bramwell", "Quist"]),
    ("طباخ المطعم (فهد القحطاني)", ["فهد", "القحطاني"]),
    ("Cashier [Mirela Vondrak]", ["Mirela", "Vondrak"]),
    ("سائق الحافلة: العنزي", ["العنزي"]),
    ("Janitor: Kelmit", ["Kelmit"]),
    ("قارئ العداد: علم الدين الشمري", ["علم", "الدين", "الشمري"]),
    ("Referee: Chapter Kelmit", ["Chapter", "Kelmit"]),
    ("مصور الفعالية: سطام بن فهد بن ناصر العنزي",
     ["سطام", "بن", "فهد", "ناصر", "العنزي"]),
    ("Tailor: Zorvan Bramwell Mirela Vondrak Kelmit",
     ["Zorvan", "Bramwell", "Mirela", "Vondrak", "Kelmit"]),
    ("خطاط اللوحات:سطام العنزي", ["سطام", "العنزي"]),
    ("Barber:Zorvan Kelmit", ["Zorvan", "Kelmit"]),
    ("بائع التذاكر: سطام العنزي ونوف الشمري",
     ["سطام", "العنزي", "ونوف", "الشمري"]),
    ("Baker: Zorvan Kelmit, Mirela Vondrak",
     ["Zorvan", "Kelmit", "Mirela", "Vondrak"]),
    ("كهربائي الحي: 1048573926", ["1048573926"]),
    ("مزارع الحقل: 0551234567", ["0551234567"]),
    ("صياد السمك: zorvan.kelmit@examplemail.sa",
     ["zorvan.kelmit@examplemail.sa"]),
    ("خياط الحي — سطام العنزي", ["سطام", "العنزي"]),
    ("حلاق الشارع | Zorvan Kelmit", ["Zorvan", "Kelmit"]),
    ("جزار السوق: سطام العنزي / نوف الشمري",
     ["سطام", "العنزي", "نوف", "الشمري"]),
    ("سطام العنزي حارس البوابة:", ["سطام", "العنزي"]),
    ("Zorvan Kelmit : Gatekeeper", ["Zorvan", "Kelmit"]),
    ("أمين الصندوق: راكان الحربي", ["راكان", "الحربي"]),
    ("Usher: Bramwell", ["Bramwell"]),
    ("حارس: سطام", ["سطام"]),
    ("Guard Zorvan Kelmit", ["Zorvan", "Kelmit"]),
    ("حارس البوابة سطام العنزي", ["سطام", "العنزي"]),
    ("سطام العنزي حارس البوابة", ["سطام", "العنزي"]),
    ("نوف الشمري - مشرفة الرحلة", ["نوف", "الشمري"]),
    ("Zorvan Kelmit - Usher", ["Zorvan", "Kelmit"]),
    ("بواب العمارة سالم", ["سالم"]),
    ("هند القاسم مصممة الأزياء", ["هند", "القاسم"]),
    ("حارس المنارة جابر", ["جابر"]),
    ("جابر منسق المخازن", ["جابر"]),
    ("Orin Lighthouse Keeper", ["Orin"]),
    ("Petra Quinn Locksmith", ["Petra", "Quinn"]),
    ("Orin Vale - Lighthouse Keeper", ["Orin", "Vale"]),
    ("Greta Holmberg Set Designer", ["Greta", "Holmberg"]),
    ("أيهم السقاف مصمم القبة", ["أيهم", "السقاف"]),
]

CLEAN = [
    "الخطوة الأولى: اضغط حفظ",
    "ملاحظة مهمة: راجع التاريخ جيدا",
    "تنبيه للطلاب: احفظ الملف قبل الإغلاق",
    "الهدف من الدرس: فهم النص وتطبيقه عمليا",
    "Step One: Press Save",
    "Important Note: Review the date carefully",
    "Lesson Goal: Understand fractions and decimals",
    "طريقة الحل: اقرأ السؤال ثم أجب",
    "موعد التسليم: يوم الأحد القادم",
    "Deadline Date: Next Sunday morning",
    "عدد الأسئلة: خمسة أسئلة فقط",
    "عنوان الدرس: دورة الماء في الطبيعة",
    "ملخص الوحدة: العلاقة بين الحرارة والضغط",
    "ناتج الجمع: سبعة وثلاثون",
    "Summary: The water cycle and evaporation",
    "Homework: Complete the exercises carefully",
    "موعد الاختبار: يوم الخميس القادم",
    "عدد الحصص: خمس حصص أسبوعيا",
    "الهدف: أن يفهم الطالب الدرس",
    "Goal: Students understand fractions",
    "درجة الاختبار: 95 من 100",
    "Score: 95 out of 100",
    "الصفحة: 42",
    "Page: 42",
    "Discussion Topic: Climate effects on farming",
    "Total Attendance: Forty participants today",
    "Assessment Result: Eighty eight points",
    "خطوة التحضير - جهز الأدوات أولا",
    "Unit Theme = Water and energy",
    "تاريخ الانطلاق | أول الشهر القادم",
    "Class Size (Twenty four students)",
    "Reminder: Bring your notebook tomorrow",
    "Workshop Title: Water and energy in daily life",
    "عدد المشاركين: ثلاثة وعشرون مشاركا في القاعة",
    "درجة الواجب: سبع وثمانون درجة كاملة",
    "Unit Topic = Rivers and mountains around us",
    "Lesson Theme | Plants and animals in gardens",
    "موضوع الوحدة = الأنهار والجبال حولنا",
    "محور الدرس | النباتات والحيوانات في الحدائق",
    "Safety Warning - Do not touch the equipment during the experiment",
    "Chapter Heading: The life of plants in spring",
    "موعد المحاضرة: بعد ظهر الأربعاء القادم",
    "موعد الرحلة: صباح يوم الخميس المقبل",
    "موضوع النقاش = المناخ وأثره على المدن",
    "خطوة المراجعة - أعد قراءة الفقرة الثانية",
    "Student Warning - Do not open the book during the test",
    "شرح الدرس: تتكون السحابة من قطرات ماء صغيرة تتجمع في السماء ثم تسقط مطرا",
    "Lesson Summary: Clouds form from tiny water drops that gather in the sky and fall as rain",
    "مجموع الحصص: خمس عشرة حصة في الفصل",
    "Lesson Count: Fifteen lessons in the term",
    "محور النقاش = الطاقة وأثرها على البيئة",
    "عنوان الندوة: المدن الذكية ومستقبل النقل",
    "Seminar Title: Smart cities and future transport",
    "مجموع الجلسات: ست عشرة جلسة في المؤتمر",
    "محور الندوة = النقل وأثره على المدن",
    "Seminar Focus = Transport and its effect on cities",
    "Seminar Topic | Cities and transport around us",
    "عنوان الملتقى: التعليم الرقمي ومهارات الغد",
    "خطوة التسجيل - املأ النموذج أولا",
    "Forum Summary: Solar panels convert sunlight into clean electricity stored in large batteries for later use",
    "مجموع الفحوص: ثماني عشرة عينة في المختبر",
    "خطوة الحجز - وقع الاستمارة أولا",
    "مجموع الشتلات: إحدى عشرة شتلة في المشتل",
    "خطوة الزراعة - احفر الحفرة أولا",
    "Planting Step - Dig the hole first",
    "Observation Count: Eleven observations in the garden",
    "مجموع الأسماك: اثنتا عشرة سمكة في الحوض",
    "خطوة الطباعة - اطبع الصفحة أولا",
]


def _words(text):
    return [{"text": t, "left": i * 60, "top": 0, "width": 50,
             "height": 20, "line": (0, 0, 0)}
            for i, t in enumerate(text.split())]


def _covered(text, value_words):
    boxed = [str(b["text"]) for b in
             labelled_name_value_boxes(_words(text))]
    joined = " ".join(boxed)
    return all(w in joined for w in value_words)


def test_unknown_label_sensitive_value_fully_boxed():
    for text, value in SENSITIVE:
        assert _covered(text, value), text
        assert scan_final_text(text), text
        kept = sanitize_ocr_text(text)
        for word in value:
            assert word not in kept, (text, kept)


def test_unknown_label_clean_value_not_masked():
    for text in CLEAN:
        assert labelled_name_value_boxes(_words(text)) == [], text
        assert scan_final_text(text) == [], text
        assert sanitize_ocr_text(text) == text, text


def test_ci_clean_ui_and_arithmetic_not_masked():
    # فشل CI ‏2026-12-29: رخصة مفتوحة وحاسبة وحقل واجهة وOCR
    for text in ("License: MIT",
                 "Standard History 12 MS CE 789 456 123 0 = +",
                 "أدخل البيانات في حقل File name",
                 "نص وهمي من OCR"):
        assert labelled_name_value_boxes(_words(text)) == [], text
        assert scan_final_text(text) == [], text
    # ولا إضعاف: قيمة مجهولة بعد وسم مجهول تبقى محجوبة
    assert scan_final_text("Gatekeeper: Zorvan")
    assert _covered("Gatekeeper: Zorvan", ["Zorvan"])
    for text in ("Course Code: CS-101",
                 "اضغط على «Save». تنتقل إلى نافذة «إكسل»."):
        assert labelled_name_value_boxes(_words(text)) == [], text
        assert scan_final_text(text) == [], text
    for text in ("رخصة المشتل: سارية حتى نهاية العام",
                 "Nursery License: Valid until end of year",
                 "حاسبة الفخار: اجمع الطين والماء أولا",
                 "حقل الاسم: مطلوب قبل الحفظ",
                 "Name Field: Required before saving",
                 "رمز المقرر: POT 201 للمبتدئين",
                 "Course Code: POT 201 for beginners",
                 "اقتباس المشتل: النبات الصغير يكبر بالصبر والعناية اليومية"):
        assert labelled_name_value_boxes(_words(text)) == [], text
        assert scan_final_text(text) == [], text
    for text in ("رخصة المخبز: صالحة حتى نهاية الموسم",
                 "حاسبة المعجنات: اخلط الدقيق والخميرة أولا",
                 "Pastry Calculator: Mix flour and yeast first",
                 "حقل الاسم: إلزامي قبل الإرسال",
                 "Name Field: Mandatory before sending",
                 "خطوة الخبز - سخن التنور صباحا"):
        assert labelled_name_value_boxes(_words(text)) == [], text
        assert scan_final_text(text) == [], text
