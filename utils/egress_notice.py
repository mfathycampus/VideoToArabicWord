"""نصّ الموافقة قبل التشغيل — مبنيٌّ من الإعداد الفعلي لا مكتوبٌ ثابتًا.

رُصد (1.16.3): رسالة «تأكيد الإرسال إلى خدمة خارجية» تقول «الفيديو والصوت
والصور لا تُرسل إطلاقًا»، والوضع المرئي مفعّل افتراضيًّا يرسل اللقطات. في
تسجيلٍ حقيقي وافق المستخدم على تلك الرسالة ثم أُرسلت 87 لقطة شاشة.
الرسالة كُتبت قبل الوضع المرئي ولم تُحدَّث معه — فصارت هنا دالّةً تُختبر.
"""
from __future__ import annotations

from typing import Optional

from config.settings import send_images_opted_in


def describe_egress(config, rewrite_label: Optional[str] = None,
                    study_label: Optional[str] = None,
                    translation_label: Optional[str] = None) -> str:
    """ما سيغادر الجهاز في هذه المهمّة، وما لن يغادره — بالعربية.

    كل مسار سحابي مذكور بوجهته: الصياغة والحزمة التعليمية والترجمة.
    ``None`` يعني أن المسار محلي أو معطّل، فلا يُذكر كخروج.
    """
    rewrite = config.rewrite
    document = config.document
    images = send_images_opted_in(rewrite)
    anonymize = bool(getattr(document, "anonymize_names", False))
    withhold = bool(getattr(document, "withhold_sensitive_screens", True))

    lines = []
    if rewrite_label:
        lines += [f"سيُرسل إلى «{rewrite_label}»:",
                  "• نصّ التفريغ كاملًا ونص الشاشة المقروء محليًا، لإعادة صياغته."]
    if images and rewrite_label:
        lines.append("• لقطات الشاشة المختارة (الوضع المرئي) مع النص.")
        if anonymize:
            lines.append("  تُطمس فيها قبل الإرسال: أسماء الأشخاص والبريد، وصفوف "
                         "أرقام الهوية، ومسارات الملفات، وما بعد اسم الموقع في "
                         "الروابط. والطمس تقديري وقد يفوته شيء.")
        else:
            lines.append("  دون طمس — «إخفاء الأسماء» معطّل.")
        if withhold:
            lines.append("  شاشات تسجيل الدخول لا تُرسل ولا تدخل المستند.")
        if getattr(rewrite, "send_unredacted_images", False):
            # 1.22.3: الاستثناء كان يُذكر في موافقة «معين المُدار» وحدها.
            lines.append("  ⚠ إعداد جهتك (send_unredacted_images) مفعّل: اللقطات التي "
                         "لم تُفحص أو لم تُطمس تُرسل كما هي وتبقى في المستند.")
    if study_label:
        lines.append(f"• نصّ التفريغ إلى «{study_label}» لبناء الحزمة التعليمية.")
    if translation_label:
        lines.append(
            f"• بطاقات الترجمة النصية إلى «{translation_label}» لترجمتها.")
    lines.append(
        "تُنقّى الأسرار من النص قبل الإرسال دائمًا"
        + ("، وتُحذف الأسماء المعروفة عند تفعيل إخفاء الأسماء."
           if anonymize else "؛ وإخفاء الأسماء معطّل حاليًا."))
    lines.append("")
    lines.append("لا يُرسل الفيديو ولا الصوت" + ("." if images else " ولا لقطات الشاشة."))
    override = bool(getattr(rewrite, "send_unredacted_images", False))
    # 1.23.0: الجملة كانت تَعِد بأن صور المستند مطموسة كلّها ولو فُعّل الاستثناء
    # الذي حذّرت منه قبل سطرين — وعدٌ يناقض التحذير.
    if rewrite_label and images and anonymize and not override:
        tail = "، والصور في المستند هي النسخ المطموسة نفسها."
    elif rewrite_label and images and anonymize:
        tail = ("، وقد يضمّ المستند لقطاتٍ لم تُفحص أو لم تُطمس بإعداد جهتك — "
                "راجعها قبل التوزيع.")
    else:
        tail = "."
    lines.append("النص الخام يبقى على جهازك" + tail)
    if rewrite_label and images:
        lines.append("لإرسال النص وحده: ألغِ «كتابة المستند من لقطات الشاشة».")
    lines.append("")
    lines.append("هل توافق؟")
    return "\n".join(lines)


def _settings_label(settings) -> Optional[str]:
    """اسم الوجهة إن كانت سحابية (Ollama البعيد سحابي)، وإلا None."""
    provider = str(getattr(settings, "provider", "") or "")
    if provider == "maeen_managed":
        return "معين المُدار"
    if provider == "ollama":
        from urllib.parse import urlsplit
        host = (urlsplit(str(getattr(settings, "base_url", "") or ""))
                .hostname or "").lower()
        if host in ("", "localhost", "127.0.0.1", "::1"):
            return None
        return f"Ollama بعيد ({host})"
    return provider or None


def cloud_egress_labels(config) -> dict:
    """كل مسار سيغادر الجهاز في هذه المهمة: صياغة/دراسة/ترجمة.

    الترجمة تستعمل مزوّد الحزمة التعليمية حتى لو الحزمة معطّلة،
    فتُحسب من إعداد الدراسة متى طُلبت لغات ترجمة.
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
    if targets and study is not None:
        labels["translation"] = _settings_label(study)
    return labels


def egress_fingerprint(config, labels: dict) -> str:
    """بصمة نطاق الموافقة: تتغير بتغير وجهة أو نوع بيانات فيُعاد السؤال."""
    import hashlib
    import json
    rewrite = config.rewrite
    payload = {
        "labels": labels,
        "images": send_images_opted_in(rewrite),
        "unredacted": bool(getattr(rewrite, "send_unredacted_images", False)),
        "anonymize": bool(getattr(config.document, "anonymize_names", False)),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode()).hexdigest()
