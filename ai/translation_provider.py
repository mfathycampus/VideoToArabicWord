"""خدمة ترجمة ملفات الترجمة — مصدر واحد للحقيقة (D-273).

العيب الحي (T-66، v1.30.29): اختيار «الإنجليزية» مفعّل في الواجهة،
واكتملت المعالجة 100%، لكن صفر SRT/VTT مترجم ورسالة «خدمة المعالجة
المضبوطة غير متاحة» — بلا تحذير قبل البدء.

السبب الجذري: الترجمة كانت تعتمد مزوّد الحزمة التعليمية وحده
(افتراضيه نموذج محلي قد لا يكون مثبّتًا)، وبديلها الوحيد مزوّد إعادة
الصياغة **إن كانت الصياغة مفعّلة** — وهي معطّلة افتراضيًا. فعميل
باقته فيها رصيد معالجة مُدارة (مجانية/ذكاء اصطناعي/تعليمية) ولا
مفتاح عنده ولا نموذج محلي، يرى خيار ترجمة مفعّلًا لا يعمل أبدًا.

الحل الجذري: سلسلة واحدة معلنة تستعملها الترجمة وموافقة الخروج
والتحذير قبل البدء، فلا تختلف الوجهة المعلنة عن الوجهة الفعلية:

1. مزوّد الحزمة التعليمية إن كان متاحًا فعلًا (اختيار المستخدم).
2. مزوّد إعادة الصياغة إن كانت الصياغة مفعّلة في هذه المهمة
   (رضي المستخدم بإرسال النص إليه أصلًا).
3. «معين المُدار» برصيد دقائق الباقة إن كانت الباقة تسمح — وهو
   المسار الذي يملكه كل عميل بلا مفتاح.

وسياسة جهاز تمنع المعالجة السحابية تمنع المسار المُدار أيضًا، فلا
يُفتح باب خروج أغلقته الجهة. وإن لم يتاح أي مسار، يُقال السبب وخطوة
الإصلاح بالعربية **قبل** بدء المعالجة لا بعد اكتمالها.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: خطوة الإصلاح العربية حين لا خدمة ترجمة متاحة أصلًا.
UNAVAILABLE_FIX_AR = (
    "فعّل «إعادة صياغة التفريغ» واختر خدمة المعالجة بالذكاء الاصطناعي "
    "برصيد باقتك أو بمفتاحك من الإعدادات، أو ثبّت النموذج المحلي "
    "وشغّله، ثم أعد المحاولة.")


@dataclass
class TranslationService:
    """نتيجة حلّ خدمة الترجمة: مزوّد فعلي أو سبب غياب صريح."""

    provider: Any = None
    #: study | rewrite | managed | "" عند الغياب
    source: str = ""
    #: قسم الإعداد الذي جاء منه المزوّد (لبصمة/تسمية موافقة الخروج).
    settings: Any = None
    #: سبب الغياب بالعربية مع خطوة الإصلاح — فارغ عند الإتاحة.
    unavailable_reason_ar: str = ""

    @property
    def available(self) -> bool:
        return self.provider is not None


def _try_provider(settings) -> Any:
    if settings is None or not str(getattr(settings, "provider", "") or ""):
        return None
    try:
        from ai.providers import provider_from_settings

        provider = provider_from_settings(settings)
        return provider if provider.is_available() else None
    except Exception:
        return None


def _cloud_locked(config) -> bool:
    locked = getattr(config, "policy_locked", None) or {}
    return "allow_cloud_ai" in locked


def resolve_translation_service(config, *, managed_allowed=None,
                                managed_provider=None) -> TranslationService:
    """يحلّ خدمة الترجمة من الإعداد الفعلي — بلا إرسال أي نص.

    ``managed_allowed``/``managed_provider`` حقن للاختبار؛ الافتراضي
    يقرأ الترخيص الفعلي ويبني مزوّد «معين المُدار».
    """
    study = getattr(config, "study", None)
    provider = _try_provider(study)
    if provider is not None:
        return TranslationService(provider, "study", study)

    rewrite = getattr(config, "rewrite", None)
    if rewrite is not None and getattr(rewrite, "enabled", False):
        provider = _try_provider(rewrite)
        if provider is not None:
            return TranslationService(provider, "rewrite", rewrite)

    if not _cloud_locked(config):
        if managed_allowed is None:
            try:
                from licensing import app_gate

                managed_allowed = app_gate.managed_allowed()
            except Exception:
                managed_allowed = False
        if managed_allowed:
            if managed_provider is None:
                try:
                    from ai.providers import build_provider

                    managed_provider = build_provider("maeen_managed")
                except Exception:
                    managed_provider = None
            try:
                if managed_provider is not None and \
                        managed_provider.is_available():
                    return TranslationService(
                        managed_provider, "managed", _ManagedSettings())
            except Exception:
                pass

    return TranslationService(unavailable_reason_ar=(
        "خدمة ترجمة ملفات الترجمة غير مهيّأة على هذا الجهاز: لا نموذج "
        "محلي متاح، ولا خدمة معالجة مفعّلة برصيد الباقة أو بمفتاحك. "
        + UNAVAILABLE_FIX_AR))


class _ManagedSettings:
    """قسم إعداد صوري لوجهة «معين المُدار» في موافقة الخروج."""

    provider = "maeen_managed"
    base_url = ""


def translation_requested(config) -> bool:
    document = getattr(config, "document", None)
    targets = getattr(document, "translate_to", None) or []
    return any(str(t).strip() for t in targets)
