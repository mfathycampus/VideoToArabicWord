"""نصّ الموافقة قبل التشغيل — مبنيٌّ من الإعداد الفعلي لا مكتوبٌ ثابتًا.

قرار الخصوصية (2026-12-25): الصوت والفيديو والصور لا تخرج من الجهاز؛
الذي قد يخرج للمعالجة بالذكاء الاصطناعي هو النص وحده — نص التفريغ
ونص الشاشة المقروء محليًا بـOCR. كان الوضع المرئي يرسل اللقطات
افتراضيًا، فأُلغي إرسالها سحابيًا في الكود (حارس حدود شبكة في
``ai.providers.reject_cloud_images`` وخادم المُدار يرفض كتل الصور)،
وهذه الرسالة تقول ذلك صراحةً وتُختبر.
"""
from __future__ import annotations

from typing import Optional


def describe_egress(config, rewrite_label: Optional[str] = None,
                    study_label: Optional[str] = None,
                    translation_label: Optional[str] = None) -> str:
    """ما سيغادر الجهاز في هذه المهمّة، وما لن يغادره — بالعربية.

    كل مسار سحابي مذكور بوجهته: الصياغة والحزمة التعليمية والترجمة.
    ``None`` يعني أن المسار محلي أو معطّل، فلا يُذكر كخروج.
    """
    rewrite = config.rewrite
    document = config.document
    anonymize = bool(getattr(document, "anonymize_names", False))
    withhold = bool(getattr(document, "withhold_sensitive_screens", True))

    lines = []
    if rewrite_label:
        lines += [f"سيُرسل إلى «{rewrite_label}»:",
                  "• نصّ التفريغ كاملًا، لإعادة صياغته.",
                  "• نصّ الشاشة المقروء محليًا من اللقطات (OCR)، "
                  "ليفهم النموذج ما ظهر على الشاشة."]
        if withhold:
            lines.append("  شاشات تسجيل الدخول والحساسة محجوبة: لا يدخل "
                         "نصّها ولا صورتها المستند ولا الإرسال.")
        if getattr(rewrite, "send_unredacted_images", False):
            lines.append("  ⚠ إعداد جهتك (send_unredacted_images) مفعّل: "
                         "لقطات لم تُفحص أو لم تُطمس قد تبقى في المستند "
                         "المحلي — لكن الصور لا تُرسل في أي حال.")
    if study_label:
        lines.append(f"• نصّ التفريغ ونصّ الشاشة المقروء محليًا إلى "
                     f"«{study_label}» لبناء الحزمة التعليمية.")
    if translation_label:
        lines.append(
            f"• بطاقات الترجمة النصية إلى «{translation_label}» لترجمتها.")
    lines.append(
        "تُنقّى الأسرار من النص قبل الإرسال دائمًا"
        + ("، وتُحذف الأسماء المعروفة عند تفعيل إخفاء الأسماء. "
           "التنقية تقديرية وقد يفوتها شيء."
           if anonymize else "؛ وإخفاء الأسماء معطّل حاليًا."))
    lines.append("")
    lines.append("لا يُرسل الفيديو ولا الصوت ولا صور الشاشة — الصور "
                 "تُقرأ على جهازك ويُرسل نصّها فقط.")
    override = bool(getattr(rewrite, "send_unredacted_images", False))
    if anonymize and not override:
        tail = "، والصور في المستند هي النسخ المطموسة نفسها."
    elif anonymize:
        tail = ("، وقد يضمّ المستند لقطاتٍ لم تُفحص أو لم تُطمس بإعداد جهتك — "
                "راجعها قبل التوزيع.")
    else:
        tail = "."
    lines.append("النص الخام واللقطات تبقى على جهازك" + tail)
    lines.append("")
    lines.append("هل توافق؟")
    return "\n".join(lines)


def _settings_label(settings) -> Optional[str]:
    """وصف الوجهة إن كانت سحابية، وإلا None للمحلي — بلا اسم مزوّد.

    قاعدة محمد: لا يُذكر اسم مزوّد المعالجة في كلام «معين»؛ حوار
    الموافقة كان يعرض المعرّف الخام (``anthropic``/``openai_compatible``)
    واسم برنامج الخادم البعيد. الوصف عام، والتمييز الفعلي بين الوجهات
    في بصمة الموافقة (``_destination_id``) لا في النص المعروض. مضيف
    الخادم البعيد الذي ضبطه المستخدم نفسه يبقى مذكورًا: هو وجهته هو،
    وحذفه يجعل الموافقة غير مستنيرة.
    """
    from ai.providers import settings_is_local

    if settings_is_local(settings):
        return None
    provider = str(getattr(settings, "provider", "") or "")
    if provider == "maeen_managed":
        return "معين المُدار"
    if provider == "ollama":
        from urllib.parse import urlsplit
        host = (urlsplit(str(getattr(settings, "base_url", "") or ""))
                .hostname or "").lower()
        return (f"خادم نموذج محلي بعيد ({host})" if host
                else "خادم نموذج محلي بعيد")
    return "خدمة معالجة بالذكاء الاصطناعي بمفتاحك"


def _destination_id(settings) -> str:
    """معرّف وجهة داخلي لبصمة الموافقة — لا يُعرض على العميل."""
    if settings is None:
        return ""
    from urllib.parse import urlsplit
    host = (urlsplit(str(getattr(settings, "base_url", "") or ""))
            .hostname or "").lower()
    return f"{getattr(settings, 'provider', '')}@{host}"


def _translation_destination_id(config) -> str:
    document = getattr(config, "document", None)
    if not (getattr(document, "translate_to", None) or []):
        return ""
    try:
        from ai.translation_provider import resolve_translation_service

        service = resolve_translation_service(config)
        return _destination_id(service.settings) if service.available else ""
    except Exception:
        return ""


def cloud_egress_labels(config) -> dict:
    """كل مسار سيغادر الجهاز في هذه المهمة: صياغة/دراسة/ترجمة.

    الترجمة تُحسب من خدمتها الفعلية (D-273: حزمة تعليمية ← صياغة
    مفعّلة ← «معين المُدار») لا من إعداد الدراسة وحده؛ وإلا أُعلنت
    وجهة محلية بينما يخرج النص سحابيًا، أو العكس.
    """
    labels: dict[str, Optional[str]] = {
        "rewrite": None, "study": None, "translation": None}
    rewrite = getattr(config, "rewrite", None)
    if rewrite is not None and getattr(rewrite, "enabled", False):
        labels["rewrite"] = _settings_label(rewrite)
    study = getattr(config, "study", None)
    if study is not None and getattr(study, "enabled", False):
        labels["study"] = _settings_label(study)
    document = getattr(config, "document", None)
    targets = getattr(document, "translate_to", []) or []
    if targets:
        try:
            from ai.translation_provider import resolve_translation_service

            service = resolve_translation_service(config)
            if service.available:
                labels["translation"] = _settings_label(service.settings)
            elif study is not None:
                # لا خدمة متاحة: التحذير قبل البدء يوقف/يلغي الترجمة،
                # لكن الموافقة لا تُخفي الوجهة المقصودة إن توفرت.
                labels["translation"] = _settings_label(study)
        except Exception:
            labels["translation"] = (
                _settings_label(study) if study is not None else None)
    return labels


def egress_fingerprint(config, labels: dict) -> str:
    """بصمة نطاق الموافقة: تتغير بتغير وجهة أو نوع بيانات فيُعاد السؤال.

    ``images`` صارت ``False`` دائمًا للسحابة بعد قرار النص-فقط، فمن
    وافق قديمًا على إرسال لقطات يُسأل من جديد على النطاق الأضيق.
    """
    import hashlib
    import json
    rewrite = config.rewrite
    payload = {
        "labels": labels,
        # الوصف المعروض صار عامًا بلا اسم مزوّد، فالتمييز بين وجهتين
        # بمفتاح المستخدم يكون بالمعرّف الداخلي لا بالتسمية.
        "destinations": {
            "rewrite": _destination_id(getattr(config, "rewrite", None)),
            "study": _destination_id(getattr(config, "study", None)),
            # وجهة الترجمة الفعلية قد تختلف عن الدراسة (D-273)؛
            # تغيّرها يعيد سؤال الموافقة.
            "translation": _translation_destination_id(config),
        },
        "images": False,
        "screen_text": True,
        "unredacted": bool(getattr(rewrite, "send_unredacted_images", False)),
        "anonymize": bool(getattr(config.document, "anonymize_names", False)),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode()).hexdigest()
