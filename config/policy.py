"""سياسة الجهاز — إعدادات يفرضها المسؤول ولا يغيّرها المستخدم.

**المشكلة التي يحلّها هذا الملفّ ليست تقنية.** قسم تقنية المعلومات في
مدرسة أو شركة لا يعترض على أن البرنامج **يستطيع** إرسال نصّ التفريغ إلى
مزوّد سحابي؛ يعترض على أن كل معلّم يستطيع تشغيل ذلك بمربّع اختيار.
والفرق بين «الإعداد الافتراضي آمن» و«الإعداد **مقفل** آمن» هو الفرق بين
رفض التثبيت وقبوله.

**ملفّ على مستوى الجهاز لا على مستوى المستخدم.** يوضع في مكان لا يملك
المستخدم العادي الكتابة فيه، ويُنشر بأداة النشر نفسها التي تنشر
البرنامج (‏GPO أو Intune أو نسخٌ يدوي):

    ويندوز:  %ProgramData%\\VideoToArabicWord\\policy.yaml
    غيره:    /etc/videotoarabicword/policy.yaml

**والسياسة تُطبَّق بعد تحميل إعداد المستخدم فتغلب عليه**، وتُعلَن في
الواجهة: الحقل المقفل يظهر **معطَّلًا مع سبب** لا مخفيًّا. إخفاؤه يجعل
المستخدم يظنّ الميزة معطوبة فيفتح بلاغًا، وإظهاره معطَّلًا يجعله يعرف
أن جهة عمله قرّرت ذلك.

**ولا تُشدَّد السياسة إلا نحو التقييد.** ملفٌّ يقول ``allow_cloud_ai:
true`` لا يُفعِّل شيئًا — يكتفي بعدم المنع. سياسةٌ تستطيع **تشغيل**
إرسال البيانات تصير طريق هجوم: ملفٌّ واحد يُدَسّ في مجلد مشترك يحوّل
أداةً محلّية إلى قناة تسريب.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from utils.logger import logger

POLICY_FILENAME = "policy.yaml"


def policy_path() -> Optional[Path]:
    """مسار ملفّ السياسة إن وُجد. ``VTAD_POLICY`` يتجاوزه للاختبار والنشر."""
    # التجاوز للاختبار من المصدر فقط: في النسخة المبنية يستطيع المستخدم
    # العادي إلغاء سياسة جهازه بمتغير بيئة يشير لملف غير موجود.
    override = ("" if getattr(sys, "frozen", False)
                else os.environ.get("VTAD_POLICY", "").strip())
    if override:
        path = Path(override)
        return path if path.is_file() else None

    if sys.platform.startswith("win"):
        base = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
        candidate = base / "VideoToArabicWord" / POLICY_FILENAME
    elif sys.platform == "darwin":
        candidate = (Path("/Library/Application Support/VideoToArabicWord")
                     / POLICY_FILENAME)
    else:
        candidate = Path("/etc/videotoarabicword") / POLICY_FILENAME
    return candidate if candidate.is_file() else None


@dataclass
class Policy:
    """ما قرّره المسؤول. ``None`` في أي حقل = لا رأي، يبقى اختيار المستخدم."""
    #: ``False`` يمنع كل مزوّد يُخرج النصّ من الجهاز، ويُسقط الاختيار
    #: إلى المحلّي. لا يوجد ``True`` مُفعِّل — انظر مقدّمة الوحدة.
    allow_cloud_ai: Optional[bool] = None
    #: ``False`` يمنع إرسال لقطات الشاشة إلى مزوّد سحابي (الوضع المرئي)
    #: ويُبقي إرسال النصّ إن سمح به ``allow_cloud_ai``. اللقطة قد تحمل ما
    #: لا يحمله التفريغ: أسماء طلاب وأرقامًا ظاهرة على الشاشة.
    allow_cloud_images: Optional[bool] = None
    #: يفرض مجلد الحفظ (مجلد مشترك مؤرشَف مثلًا).
    force_output_dir: Optional[str] = None
    #: يُلزم كتابة سجلّ التدقيق ويمنع تعطيله.
    require_audit_log: Optional[bool] = None
    #: يثبّت صيغ الإخراج فلا يبدّلها المستخدم.
    lock_export_formats: Optional[List[str]] = None
    #: يمنع تنزيل النموذج من الأجهزة (تُنشر النماذج مركزيًّا).
    allow_model_download: Optional[bool] = None
    #: ``False`` يمنع تسجيل الشاشة من البرنامج كلّه (زر «تسجيل الشاشة»).
    allow_meeting_recording: Optional[bool] = None
    #: ``False`` يمنع تنزيل أداة التسجيل (OBS) من الإنترنت؛ تبقى النسخة
    #: المثبَّتة مركزيًّا (``recording.obs_path``) صالحة للاستعمال.
    allow_obs_download: Optional[bool] = None
    #: ``False`` يمنع «سجّلني — دليل خطوة بخطوة»: صوره تُظهر كل ما على الشاشة.
    allow_screen_guide: Optional[bool] = None
    #: ``False`` يمنع إرسال إحصاءات الاستخدام المجمّعة لمسؤول الترخيص.
    allow_usage_stats: Optional[bool] = None
    #: نصّ يظهر في الواجهة يقول لمن يسأل: من فرض هذا ولماذا.
    notice: str = ""

    #: أسماء الحقول المقفلة فعلًا — تقرؤها الواجهة لتعطيلها.
    locked: Dict[str, str] = field(default_factory=dict)
    source: str = ""

    @property
    def active(self) -> bool:
        return bool(self.locked)


_EMPTY = Policy()


#: رسالة القفل حين يتعذّر فهم ملفّ السياسة.
BROKEN_NOTICE = ("ملفّ سياسة الجهاز غير مقروء — المزوّدات السحابية ممنوعة "
                 "حتى يُصلحه مسؤول تقنية المعلومات")
_TRUE = {"true", "yes", "on", "1"}
_FALSE = {"false", "no", "off", "0"}


def _parse_bool(key: str, value) -> bool:
    """قيمة منطقية صريحة؛ وما لا يُفهم يُقرأ **بالأشدّ تقييدًا**.

    1.20.0: ``bool(data[key])`` قلب ``allow_cloud_ai: 'false'`` (نصٌّ مقتبس)
    إلى ``True`` — فسياسة المنع لم تمنع شيئًا والمسؤول يظنّها مطبّقة.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    text = str(value).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    strict = not key.startswith("allow_")      # allow_* ⇒ False، require_* ⇒ True
    logger.warning(f"سياسة الجهاز: قيمة غير مفهومة لـ{key} ({value!r}) — "
                   f"طُبّق الأشدّ تقييدًا ({strict}).")
    return strict


def _broken(path: Path, exc: Exception) -> Policy:
    """ملفّ سياسة موجود ولا يُفهم: يمنع السحابة، ويترك العمل المحلّي.

    كان يعيد سياسة فارغة — فخطأ تنسيقٍ واحد يُطلق كل ما قصد المسؤول منعه.
    والتوازن القديم باقٍ: المعلّم لا يُوقَف عن عمله، المعالجة المحلّية
    كلّها تعمل؛ ما يُمنع هو خروج البيانات وحده إلى أن يُصلَح الملفّ.
    """
    logger.error(f"تعذّرت قراءة سياسة الجهاز {path}: {exc} — مُنعت المزوّدات "
                 "السحابية احتياطًا حتى يُصلَح الملفّ.")
    policy = Policy(source=str(path), notice=BROKEN_NOTICE,
                    allow_cloud_ai=False, allow_cloud_images=False,
                    allow_screen_guide=False, allow_usage_stats=False,
                    allow_model_download=False, allow_obs_download=False,
                    allow_meeting_recording=False,
                    require_audit_log=True)
    policy.locked = {key: BROKEN_NOTICE for key in (
        "allow_cloud_ai", "allow_cloud_images", "allow_screen_guide",
        "allow_usage_stats", "allow_model_download", "allow_obs_download",
        "allow_meeting_recording", "require_audit_log")}
    return policy


def load(path: Optional[Path] = None) -> Policy:
    """يقرأ السياسة. لا يمنع التشغيل أبدًا.

    ملفٌّ تالف لا يوقف معلّمًا عن عمله، لكنه لا يُطلق ما قصد المسؤول منعه:
    تُمنع المزوّدات السحابية حتى يُصلَح (``_broken``).
    """
    path = path or policy_path()
    if path is None:
        return _EMPTY

    try:
        import yaml

        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise ValueError("جذر الملفّ ليس قاموسًا")
    except Exception as exc:
        return _broken(Path(path), exc)

    policy = Policy(source=str(path), notice=str(data.get("notice") or ""))
    known = {
        "allow_cloud_ai": bool,
        "allow_cloud_images": bool,
        "force_output_dir": str,
        "require_audit_log": bool,
        "allow_model_download": bool,
        "allow_meeting_recording": bool,
        "allow_obs_download": bool,
        "allow_screen_guide": bool,
        "allow_usage_stats": bool,
    }
    for key, caster in known.items():
        if key in data and data[key] is not None:
            value = (_parse_bool(key, data[key]) if caster is bool
                     else str(data[key]))
            setattr(policy, key, value)
    formats = data.get("lock_export_formats")
    if formats is not None and not isinstance(formats, list):
        return _broken(Path(path), ValueError("lock_export_formats ليست قائمة"))
    if isinstance(formats, list):
        policy.lock_export_formats = [str(f).strip().lower() for f in formats]
    unknown = set(data) - set(known) - {"lock_export_formats", "notice"}
    if unknown:
        # مفتاح مكتوب خطأ (allow_cloud_aii) كان يُتجاهل صامتًا فيظن
        # المسؤول أن المنع مطبّق وهو ليس كذلك.
        return _broken(Path(path),
                       ValueError(f"مفاتيح سياسة غير معروفة: {sorted(unknown)}"))

    for key in list(known) + ["lock_export_formats"]:
        value = getattr(policy, key)
        if value is None:
            continue
        # locked يعني مقيّدًا فعلًا لا موجودًا: allow_*: true لا يقفل
        # شيئًا، وrequire_*: false لا يلزم شيئًا.
        restrictive = (value is False if key.startswith("allow_")
                       else value is True if key.startswith("require_")
                       # قائمة صيغ فارغة قفلٌ صريح «لا صيغ إضافية».
                       else True if key == "lock_export_formats"
                       else bool(value))
        if restrictive:
            policy.locked[key] = policy.notice or "مفروض بسياسة الجهاز"
    if policy.locked:
        logger.info(f"سياسة جهاز مفعّلة ({path}): "
                    + "، ".join(sorted(policy.locked)))
    return policy


def apply(config, policy: Optional[Policy] = None) -> Policy:
    """يطبّق السياسة على الإعداد المحمَّل ويعيدها.

    تُستدعى **بعد** ``AppConfig.load`` مباشرةً وفي كل مدخل: الواجهة
    وسطر الأوامر ووضع الدفعات. مدخلٌ واحد ينسى الاستدعاء يصير الثغرة
    التي تُبطل السياسة كلّها.
    """
    policy = policy if policy is not None else load()
    if not policy.active:
        return policy

    if policy.allow_cloud_ai is False:
        for section in ("rewrite", "study"):
            settings = getattr(config, section, None)
            if settings is None:
                continue
            if _is_cloud_settings(settings):
                logger.info(
                    f"سياسة الجهاز تمنع المزوّدات السحابية — "
                    f"أُسقط «{settings.provider}» في {section} إلى ollama محلي.")
                settings.provider = "ollama"
                # Ollama بعيد خروجٌ أيضًا: إسقاط الاسم وحده يبقي العنوان
                # البعيد فيُرسل النص إليه رغم منع السحابة.
                settings.base_url = "http://127.0.0.1:11434"
                # المفتاح يُمسح من الإعداد الفعّال أيضًا: إبقاؤه يعني
                # أن تعطيل السياسة يومًا يُعيد الإرسال بلا قرار جديد.
                settings.api_key = ""

    if policy.allow_cloud_images is False:
        rewrite = getattr(config, "rewrite", None)
        if rewrite is not None and _is_cloud_settings(rewrite):
            if getattr(rewrite, "send_images", False):
                logger.info("سياسة الجهاز تمنع إرسال لقطات الشاشة — الصياغة نصّية فقط.")
            rewrite.send_images = False

    recording = getattr(config, "recording", None)
    if recording is not None:
        if policy.allow_meeting_recording is False:
            recording.enabled = False
        if policy.allow_obs_download is False:
            recording.allow_download = False

    guide = getattr(config, "screen_guide", None)
    if guide is not None and policy.allow_screen_guide is False:
        guide.enabled = False

    if policy.allow_usage_stats is False:
        config.application.share_usage_stats = False

    if policy.require_audit_log is True:
        config.application.audit_log = True

    if policy.force_output_dir:
        config.application.output_dir = Path(policy.force_output_dir)

    if policy.lock_export_formats is not None:
        config.document.export_formats = list(policy.lock_export_formats)

    return policy


def _is_cloud(provider: str) -> bool:
    from utils.audit import CLOUD_PROVIDERS

    return str(provider).strip().lower() in CLOUD_PROVIDERS


def _is_cloud_settings(settings) -> bool:
    """سحابي بالاسم، أو Ollama على جهاز آخر بالعنوان."""
    provider = str(getattr(settings, "provider", "")).strip().lower()
    if _is_cloud(provider):
        return True
    if provider == "ollama":
        from ai.providers import is_loopback_url
        base = str(getattr(settings, "base_url", "") or "")
        return bool(base) and not is_loopback_url(base)
    return False
