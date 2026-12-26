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
    study: bool
    education: bool
    flashcards: bool
    priority_support: bool
    extra_hour_price_sar: int
    batch: bool
    translation: bool
    screen_guide: bool
    screen_guide_trial_uses: int
    watermark: bool
    devices: int
    managed_minutes: int


ALL_EXPORTS = ["docx", "pdf", "html", "pptx", "chapters", "srt", "vtt",
               "txt", "md", "scorm", "study", "flashcards", "infographic"]
BASIC_EXPORTS = [e for e in ALL_EXPORTS if e not in ("scorm", "study")]
# حسم محمد 2026-12-26 (D-202): باقة الذكاء الاصطناعي (99) كل شيء مفتوح
# عدا SCORM وحده — «سجّلني» ودليل المذاكرة والأسئلة مفتوحة، 600 دقيقة
# وجهازان. SCORM ودعم الأولوية للتعليمية والفرق (199) وحدها
# (حسم محمد 2026-12-26 10:24) مع 1800 دقيقة و5 أجهزة.
MANAGED_EXPORTS = [e for e in ALL_EXPORTS if e != "scorm"]

# solo=الأساسية، managed=الذكاء الاصطناعي، education=التعليمية والفرق.
# قرار محمد 2026-12-24: المجانية تجربة كاملة بلا علامة مائية وكل
# الخصائص والتصديرات مفتوحة، وسقفها 30 دقيقة معالجة AI شهريًا وجهاز
# واحد — عمليًا دليل 30 دقيقة أو دليلان أو ثلاثة أقصر. التصدير محلي
# ففتحه لا يرفع كلفة المعالجة، والسقف بالدقائق هو الحاجز وحده.
TIER_ENTITLEMENTS: dict[str, Entitlements] = {
    "free": {"exports": ALL_EXPORTS, "scorm": True, "study": True, "education": True,
             "flashcards": True, "priority_support": False,
             "extra_hour_price_sar": 0, "batch": True,
             "translation": True, "screen_guide": True,
             "screen_guide_trial_uses": 0, "watermark": False,
             "devices": 1, "managed_minutes": 30},
    "solo": {"exports": BASIC_EXPORTS, "scorm": False, "study": False, "education": False,
             "flashcards": True, "priority_support": False,
             "extra_hour_price_sar": 0, "batch": True, "translation": True,
             "screen_guide": False, "screen_guide_trial_uses": 0,
             "watermark": False, "devices": 2, "managed_minutes": 0},
    "managed": {"exports": MANAGED_EXPORTS, "scorm": False, "study": True, "education": True,
                "flashcards": True, "priority_support": False,
                "extra_hour_price_sar": 9, "batch": True,
                "translation": True, "screen_guide": True,
                "screen_guide_trial_uses": 0, "watermark": False,
                "devices": 2, "managed_minutes": 600},
    "education": {"exports": ALL_EXPORTS, "scorm": True, "study": True, "education": True,
                  "flashcards": True, "priority_support": True,
                  "extra_hour_price_sar": 9, "batch": True,
                  "translation": True, "screen_guide": True,
                  "screen_guide_trial_uses": 0, "watermark": False,
                  "devices": 5, "managed_minutes": 1800},
    "trial": {"exports": ALL_EXPORTS, "scorm": True, "study": True, "education": True,
              "flashcards": True, "priority_support": False,
              "extra_hour_price_sar": 0, "batch": True,
              "translation": True, "screen_guide": True,
              "screen_guide_trial_uses": 0, "watermark": False,
              "devices": 1, "managed_minutes": 0},
    "team": {"exports": ALL_EXPORTS, "scorm": True, "study": True, "education": True,
             "flashcards": True, "priority_support": True,
             "extra_hour_price_sar": 0, "batch": True,
             "translation": True, "screen_guide": True,
             "screen_guide_trial_uses": 0, "watermark": False,
             "devices": 5, "managed_minutes": 0},
}
_LEGACY: Entitlements = {"exports": ALL_EXPORTS, "scorm": True, "study": True,
                         "education": True, "flashcards": True,
                         "priority_support": False,
                         "extra_hour_price_sar": 0, "batch": True,
                         "translation": True, "screen_guide": True,
                         "screen_guide_trial_uses": 0, "watermark": False,
                         "devices": 0, "managed_minutes": 0}
# طبقة مستقبلية لا يعرفها هذا الإصدار: لا تفتح كل شيء ضمنيًا؛ ما وقّعه
# الخادم صراحة في entitlements وحده يُحترم.
_CLOSED: Entitlements = {"exports": ["pdf"], "scorm": False, "study": False,
                         "education": False, "flashcards": False,
                         "priority_support": False,
                         "extra_hour_price_sar": 0, "batch": False,
                         "translation": False, "screen_guide": False,
                         "screen_guide_trial_uses": 0, "watermark": False,
                         "devices": 1, "managed_minutes": 0}

_FEATURE_AR = {"scorm": "حزم SCORM", "study": "دليل المذاكرة والأسئلة", "flashcards": "بطاقات المراجعة", "education": "الحزمة التعليمية",
               "priority_support": "دعم الأولوية",
               "batch": "المعالجة الجماعية", "translation": "الترجمة",
               "screen_guide": "«سجّلني»"}
_BOOL_KEYS = ("scorm", "study", "education", "flashcards", "priority_support",
              "batch", "translation", "screen_guide", "watermark")
_INT_KEYS = ("devices", "managed_minutes", "screen_guide_trial_uses",
             "extra_hour_price_sar")


def resolve(tier: str, extra: dict | None = None) -> Entitlements:
    """صلاحيات طبقة، مع تقدّم ما وقّعه الخادم في العقد على الافتراضي."""
    tier = (tier or "").strip().lower()
    src = TIER_ENTITLEMENTS.get(tier, _LEGACY if not tier else _CLOSED)
    base: Entitlements = {**src, "exports": list(src["exports"])}
    if tier in TIER_ENTITLEMENTS:
        # مصفوفة الباقة المعلنة قانونية ومستقلة: عقد قديم/موقّع أوسع أو
        # أضيق لا يفتح خاصية ولا يوسّع جهازًا/دقيقة ولا يقفل وعدًا.
        # الرصيد الفعلي والشحن الإضافي في محفظة الخادم، لا هنا.
        return base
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
    base["watermark"] = False
    return base


def can_export(ent: Entitlements, fmt: str) -> bool:
    name = (fmt or "").strip().lower().lstrip(".")
    if name in ("word", "docx"):
        name = "docx"
    return name in (ent.get("exports") or [])


def feature_allowed(ent: Entitlements, feature: str) -> bool:
    if feature == "study" and "study" not in ent:
        # عقد/قاموس أقدم من حقل study: تصديره هو الحسم، لا False دائمًا
        # يقفل وعد المجانية/التعليمية.
        return can_export(ent, "study")
    return bool(cast(dict, ent).get(feature))


def upgrade_message(feature: str) -> str:
    """رسالة ترقية صادقة لما هو خارج الباقة الحالية.

    سلم محمد 2026-12-26 (D-202): SCORM ودعم الأولوية للتعليمية
    والفرق (199) وحدها (دعم الأولوية حسم 10:24)؛ «سجّلني» ودليل
    المذاكرة والأسئلة والحزمة التعليمية تفتح من الذكاء الاصطناعي
    (99) فأعلى، لا من الأساسية (70).
    المجانية كاملة الخصائص بسقفها، فتُذكر بصياغة D-201 المقيدة
    «30 دقيقة معالجة بالذكاء الاصطناعي كل شهر» حتى لا تُقرأ الرسالة
    قفلًا لها ولا وعدًا بمعالجة محلية بلا سقف.
    """
    name = (feature or "").strip().lower().lstrip(".")
    free_note = ("(والمجانية كاملة الخصائص بسقف 30 دقيقة معالجة "
                 "بالذكاء الاصطناعي كل شهر وجهاز واحد)")
    if name == "priority_support":
        return ("دعم الأولوية متاح في باقة «التعليمية والفرق» وحدها. "
                "رقِّ باقتك من https://getmaeen.com لتفعيله.")
    if name == "scorm":
        return (f"{_FEATURE_AR[name]} متاحة في باقة «التعليمية والفرق» "
                f"{free_note}. رقِّ باقتك من "
                "https://getmaeen.com لتفعيلها.")
    if name in ("study", "screen_guide", "education"):
        label = _FEATURE_AR.get(name, name)
        return (f"{label} متاحة في باقة «الذكاء الاصطناعي» فأعلى "
                f"{free_note}. رقِّ باقتك من "
                "https://getmaeen.com لتفعيلها.")
    if name in _FEATURE_AR:
        return (f"{_FEATURE_AR[name]} متاحة في باقة «الأساسية» فأعلى. "
                "رقِّ باقتك من https://getmaeen.com لتفعيلها.")
    return (f"تصدير «{feature}» غير متاح في باقتك الحالية؛ يفتحه "
            "الاشتراك في «الأساسية» فأعلى من https://getmaeen.com. "
            "المجانية كاملة الخصائص بلا علامة مائية بسقف 30 دقيقة "
            "معالجة بالذكاء الاصطناعي كل شهر وجهاز واحد، والترقية "
            "ترفع الدقائق والأجهزة.")
