"""أسماء الصيغ العربية لرسائل العميل — لا أكواد داخلية (D-316).

حيًّا على v1.30.30 وصلت تنبيهات الاكتمال بأكواد CHAPTERS/TXT/MD/
STUDY/FLASHCARDS لأن مواضع التنبيه كانت تطبع ``name.upper()``.
الاسم هنا هو ما يراه العميل في مربّعات الصيغ نفسها، وموضعٌ واحد
يُحدَّث عند إضافة صيغة بدل بحث كل رسالة.
"""
from __future__ import annotations

FORMAT_LABELS_AR = {
    "docx": "مستند Word",
    "html": "صفحة ويب تفاعلية",
    "chapters": "فصول الفيديو",
    "txt": "التفريغ النصي",
    "md": "تفريغ Markdown",
    "pdf": "ملف PDF",
    "pptx": "شرائح العرض",
    "study": "دليل المذاكرة والأسئلة",
    "flashcards": "بطاقات المراجعة",
    "infographic": "الإنفوجرافيك",
    "scorm": "حزمة SCORM التعليمية",
    "srt": "ترجمة SRT",
    "vtt": "ترجمة VTT",
}


def format_label(code: str) -> str:
    """اسم الصيغة كما يعرفه العميل؛ المجهولة تُسمّى صيغة لا كودًا."""
    key = str(code or "").strip().lower().lstrip(".")
    if key in FORMAT_LABELS_AR:
        return FORMAT_LABELS_AR[key]
    # قيمة غريبة في الإعداد: تسميتها كما كتبها المستخدم تشخيصٌ لا كود
    # صيغة معلنة — بلا اسمها لا يعرف أين يصلح إعداده.
    return f"صيغة غير معروفة ({key})" if key else "صيغة غير معروفة"
