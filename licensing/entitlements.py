"""صلاحيات الباقات (entitlements) — مصدر واحد لما تفتحه كل باقة.

الخادم يوقّع الصلاحيات داخل العقد (حقل ``entitlements``)، والبرنامج
يقرؤها من العقد الموقَّع لا من إعداد محلي، فلا تُرفع باقة بتعديل ملف.
العقود القديمة بلا الحقل تُستنتج صلاحياتها من ``tier``، وما لا طبقة له
(عقد قديم/نسخة تطوير) يبقى مفتوحًا كما كان — توافقٌ خلفي مقصود.
"""
from __future__ import annotations

from typing import TypedDict, cast


class Entitlements(TypedDict):
    exports: list[str]
    scorm: bool
    education: bool
    batch: bool
    translation: bool
    screen_guide: bool
    screen_guide_trial_uses: int
    watermark: bool
    devices: int
    managed_minutes: int


ALL_EXPORTS = ["docx", "pdf", "html", "pptx", "chapters", "srt", "vtt",
               "txt", "md", "scorm", "study", "flashcards", "infographic"]
BASIC_EXPORTS = [e for e in ALL_EXPORTS
                 if e not in ("scorm", "study", "flashcards")]

# solo=الأساسية، managed=الذكاء الاصطناعي، education=التعليمية والفرق.
# trial/team طبقتان قديمتان: تبقيان كما كانتا (مفتوحتان، والتجربة بعلامة).
TIER_ENTITLEMENTS: dict[str, Entitlements] = {
    "free": {"exports": ["pdf"], "scorm": False, "education": False,
             "batch": False, "translation": False, "screen_guide": False,
             "screen_guide_trial_uses": 0, "watermark": True,
             "devices": 1, "managed_minutes": 30},
    "solo": {"exports": BASIC_EXPORTS, "scorm": False, "education": False,
             "batch": True, "translation": True, "screen_guide": False,
             "screen_guide_trial_uses": 0, "watermark": False, "devices": 2, "managed_minutes": 0},
    "managed": {"exports": BASIC_EXPORTS, "scorm": False, "education": False,
                "batch": True, "translation": True, "screen_guide": False,
                "screen_guide_trial_uses": 0, "watermark": False, "devices": 1, "managed_minutes": 600},
    "education": {"exports": ALL_EXPORTS, "scorm": True, "education": True,
                  "batch": True, "translation": True, "screen_guide": True,
                  "screen_guide_trial_uses": 0, "watermark": False, "devices": 5, "managed_minutes": 1800},
    "trial": {"exports": ALL_EXPORTS, "scorm": True, "education": True,
              "batch": True, "translation": True, "screen_guide": True,
              "screen_guide_trial_uses": 0, "watermark": True,
              "devices": 1, "managed_minutes": 0},
    "team": {"exports": ALL_EXPORTS, "scorm": True, "education": True,
             "batch": True, "translation": True, "screen_guide": True,
             "screen_guide_trial_uses": 0, "watermark": False, "devices": 5, "managed_minutes": 0},
}
_LEGACY: Entitlements = {"exports": ALL_EXPORTS, "scorm": True,
                         "education": True, "batch": True,
                         "translation": True, "screen_guide": True,
                         "screen_guide_trial_uses": 0, "watermark": False,
                         "devices": 0, "managed_minutes": 0}
# طبقة مستقبلية لا يعرفها هذا الإصدار: لا تفتح كل شيء ضمنيًا؛ ما وقّعه
# الخادم صراحة في entitlements وحده يُحترم.
_CLOSED: Entitlements = {"exports": ["pdf"], "scorm": False,
                         "education": False, "batch": False,
                         "translation": False, "screen_guide": False,
                         "screen_guide_trial_uses": 0, "watermark": True,
                         "devices": 1, "managed_minutes": 0}

_FEATURE_AR = {"scorm": "حزم SCORM", "study": "دليل المذاكرة", "flashcards": "بطاقات Anki", "education": "الحزمة التعليمية",
               "batch": "المعالجة الجماعية", "translation": "الترجمة",
               "screen_guide": "«سجّلني»"}
_BOOL_KEYS = ("scorm", "education", "batch", "translation",
              "screen_guide", "watermark")
_INT_KEYS = ("devices", "managed_minutes", "screen_guide_trial_uses")


def resolve(tier: str, extra: dict | None = None) -> Entitlements:
    """صلاحيات طبقة، مع تقدّم ما وقّعه الخادم في العقد على الافتراضي."""
    tier = (tier or "").strip().lower()
    src = TIER_ENTITLEMENTS.get(tier, _LEGACY if not tier else _CLOSED)
    base: Entitlements = {**src, "exports": list(src["exports"])}
    signed = (extra or {}).get("entitlements")
    if isinstance(signed, dict):
        exports = signed.get("exports")
        if isinstance(exports, list):
            base["exports"] = [
                "docx" if str(e).strip().lower().lstrip(".") in ("word", "docx")
                else str(e).strip().lower().lstrip(".")
                for e in exports if str(e).strip()]
        target = cast("dict[str, object]", cast(object, base))
        for key in _BOOL_KEYS:
            if isinstance(signed.get(key), bool):
                target[key] = signed[key]
        for key in _INT_KEYS:
            value = signed.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                target[key] = value
    if (extra or {}).get("watermark") is not None:
        base["watermark"] = bool((extra or {})["watermark"]) or base["watermark"]
    if tier in ("free", "solo", "managed"):
        # «سجّلني» والتعليم للتعليمية والفرق فقط، حتى لو وقّع عقد أوسع.
        base["screen_guide"] = False
        base["screen_guide_trial_uses"] = 0
        base["education"] = False
        base["scorm"] = False
        base["exports"] = [e for e in base["exports"]
                           if e not in ("scorm", "study", "flashcards")]
    if tier == "free":
        # سقفٌ صارم للمجانية: عقدٌ قديم/موقّع بصلاحيات أوسع لا يفتح ما
        # خارج الاتفاق (PDF فقط بعلامة، جهاز واحد، بلا «سجّلني» إطلاقًا).
        free = TIER_ENTITLEMENTS["free"]
        base = {**free, "exports": ["pdf"]}
    return base


def can_export(ent: Entitlements, fmt: str) -> bool:
    name = (fmt or "").strip().lower().lstrip(".")
    if name in ("word", "docx"):
        name = "docx"
    return name in (ent.get("exports") or [])


def feature_allowed(ent: Entitlements, feature: str) -> bool:
    return bool(cast(dict, ent).get(feature))


def upgrade_message(feature: str) -> str:
    """رسالة ترقية واضحة لما هو خارج الباقة الحالية."""
    if feature in _FEATURE_AR:
        plan = ("الأساسية" if feature in ("batch", "translation")
                else "التعليمية والفرق")
        return (f"{_FEATURE_AR[feature]} متاحة في باقة «{plan}». "
                "رقِّ باقتك من https://getmaeen.com لتفعيلها.")
    if feature in ("docx", "word"):
        return ("مستند Word القابل للتحرير غير متاح في الباقة المجانية؛ "
                "مخرجها PDF فقط بعلامة مائية. رقِّ إلى «الأساسية» من "
                "https://getmaeen.com لفتح Word وكل التصديرات بلا علامة.")
    return (f"تصدير «{feature}» غير متاح في باقتك الحالية؛ يفتحه "
            "الاشتراك في «الأساسية» فأعلى من https://getmaeen.com "
            "(المجانية PDF فقط بعلامة مائية).")
