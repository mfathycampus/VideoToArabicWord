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
    watermark: bool
    devices: int
    managed_minutes: int


ALL_EXPORTS = ["docx", "pdf", "html", "pptx", "chapters", "srt", "vtt",
               "txt", "md", "scorm", "study", "flashcards"]
BASIC_EXPORTS = [e for e in ALL_EXPORTS
                 if e not in ("scorm", "study", "flashcards")]

# solo=الأساسية، managed=الذكاء الاصطناعي، education=التعليمية والفرق.
# trial/team طبقتان قديمتان: تبقيان كما كانتا (مفتوحتان، والتجربة بعلامة).
TIER_ENTITLEMENTS: dict[str, Entitlements] = {
    "free": {"exports": ["docx"], "scorm": False, "education": False,
             "batch": False, "translation": False, "watermark": True,
             "devices": 1, "managed_minutes": 30},
    "solo": {"exports": BASIC_EXPORTS, "scorm": False, "education": False,
             "batch": True, "translation": True, "watermark": False,
             "devices": 2, "managed_minutes": 0},
    "managed": {"exports": BASIC_EXPORTS, "scorm": False, "education": False,
                "batch": True, "translation": True, "watermark": False,
                "devices": 1, "managed_minutes": 600},
    "education": {"exports": ALL_EXPORTS, "scorm": True, "education": True,
                  "batch": True, "translation": True, "watermark": False,
                  "devices": 5, "managed_minutes": 1800},
    "trial": {"exports": ALL_EXPORTS, "scorm": True, "education": True,
              "batch": True, "translation": True, "watermark": True,
              "devices": 1, "managed_minutes": 0},
    "team": {"exports": ALL_EXPORTS, "scorm": True, "education": True,
             "batch": True, "translation": True, "watermark": False,
             "devices": 5, "managed_minutes": 0},
}
_LEGACY: Entitlements = {"exports": ALL_EXPORTS, "scorm": True,
                         "education": True, "batch": True,
                         "translation": True, "watermark": False,
                         "devices": 0, "managed_minutes": 0}

_FEATURE_AR = {"scorm": "حزم SCORM", "education": "الحزمة التعليمية",
               "batch": "المعالجة الجماعية", "translation": "الترجمة"}
_BOOL_KEYS = ("scorm", "education", "batch", "translation", "watermark")
_INT_KEYS = ("devices", "managed_minutes")


def resolve(tier: str, extra: dict | None = None) -> Entitlements:
    """صلاحيات طبقة، مع تقدّم ما وقّعه الخادم في العقد على الافتراضي."""
    src = TIER_ENTITLEMENTS.get(tier or "", _LEGACY)
    base: Entitlements = {**src, "exports": list(src["exports"])}
    signed = (extra or {}).get("entitlements")
    if isinstance(signed, dict):
        exports = signed.get("exports")
        if isinstance(exports, list):
            base["exports"] = [str(e) for e in exports]
        for key in _BOOL_KEYS:
            if isinstance(signed.get(key), bool):
                base[key] = signed[key]  # type: ignore[literal-required]
        for key in _INT_KEYS:
            value = signed.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                base[key] = value  # type: ignore[literal-required]
    if (extra or {}).get("watermark") is not None:
        base["watermark"] = bool((extra or {})["watermark"]) or base["watermark"]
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
        return (f"{_FEATURE_AR[feature]} متاحة في باقة «التعليمية والفرق». "
                "رقِّ باقتك من getmaeen.com لتفعيلها.")
    return (f"تصدير «{feature}» غير متاح في باقتك الحالية؛ الباقة المجانية "
            "تصدّر Word فقط. رقِّ إلى «الأساسية» من getmaeen.com "
            "لفتح كل التصديرات بلا علامة مائية.")
