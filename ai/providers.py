"""مزوّدو نماذج اللغة لإعادة الصياغة.

ADR-016: إعادة الصياغة **اختيارية ومعطّلة افتراضيًا**، ولا تُفعَّل إلا
بطلب صريح. هي الاستثناء المُعلَن الوحيد على ADR-002 (لا شبكة) عند اختيار
مزوّد سحابي، والمزوّد المحلي (Ollama) يبقي كل شيء على الجهاز.

ADR-005 محفوظ: النص الخام لا يُمسّ أبدًا. الصياغة طبقة موازية تُحفظ في
ملف مستقل، ويمكن دائمًا توليد المستند من الخام.
"""
from __future__ import annotations

import contextvars as _contextvars
import http.client
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from typing import List, Optional, Union

from core.exceptions import AppBaseException
from utils.logger import logger


class RewriteUnavailableError(AppBaseException):
    """المزوّد غير متاح أو غير مُهيّأ.

    ``retryable`` يفرّق بين خطأ عابر يستحق إعادة المحاولة (تحديد معدّل،
    عطل مؤقت في الخدمة، انقطاع شبكة) وخطأ نهائي لا تنفع معه (مفتاح
    خاطئ، نموذج غير متاح). بدون هذا التمييز كانت طبقة الصياغة تعامل
    ``429`` معاملة المفتاح الخاطئ فتُهدر كل الدفعات السابقة.
    """

    #: ردٌّ وصل لكنه ليس بالشكل المطلوب؛ يضعه المؤلّف المرئي ليقسم الجزء ويعيده.
    malformed: bool = False
    #: اتصالٌ مستحيل بهذا الإعداد (مصافحة TLS قاطعة): كل نداء تالٍ
    #: بنفس المزوّد سيفشل بالسبب نفسه، فلا تُجرَّب الصياغة النصية بعده.
    provider_unreachable: bool = False

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class FatalProviderError(RewriteUnavailableError):
    """رفضٌ **منهجي** من المزوّد: كل دفعة تالية ستُرفض بالسبب نفسه.

    (كود غير معروف، جهاز غير مرتبط، خدمة غير مهيّأة، رصيد نافد…) لا يُعزل
    عند حدود الدفعة كبقية الأخطاء: عزله كان يُخرج مستندًا خامًا كاملًا
    موسومًا ``ai:`` وكأن الصياغة نجحت، والمستخدم لا يعرف السبب.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)


class CreditExhaustedError(FatalProviderError):
    """نفد رصيد الباقة المُدارة (أو انتهى اشتراكها) أثناء المعالجة.

    سياسة الانقطاع: لا نُكمل بنص خام صامتًا ولا نهدر دفعات مدفوعة؛ تتوقّف
    المهمة فورًا برسالة واضحة، وما اكتمل من مراحل (التفريغ خصوصًا) يبقى
    محفوظًا، فتُستأنف بعد الشحن دون إعادة التفريغ.
    """

    error_code = "E5402"
    category = "NETWORK_ERROR"

    def __init__(self, detail: str = "") -> None:
        message = ("نفدت دقائق باقتك أثناء المعالجة. التفريغ محفوظ — "
                   "أعد المعالجة بعد تجدد الدقائق أو بالمعالجة المحلية "
                   "لتكمل من حيث توقّفت.")
        if detail:
            message += f"\n({detail})"
        super().__init__(message)


class ProviderBillingError(FatalProviderError):
    """رصيد حساب المزوّد (مفتاح الجهة أو المستخدم) نفد — 1.22.1.

    غير ``CreditExhaustedError`` (باقة معين المُدار): هنا الشحن عند المزوّد
    نفسه. الواجهة تعرض زر «مراجعة حساب المزوّد» إلى صفحة حسابه (‏``billing_url``).
    """

    error_code = "E5403"
    category = "NETWORK_ERROR"


#: صفحات حساب المزوّد — زر «مراجعة حساب المزوّد» في رسالة الفشل.
BILLING_URLS = {
    "anthropic": "https://console.anthropic.com/settings/billing",
    "openai": "https://platform.openai.com/settings/organization/billing",
    "gemini": "https://aistudio.google.com/",
    "mistral": "https://console.mistral.ai/",
    "groq": "https://console.groq.com/",
    "deepseek": "https://platform.deepseek.com/",
    "openrouter": "https://openrouter.ai/settings/credits",
    "azure_openai": "https://portal.azure.com/",
}


def billing_url(settings) -> str:
    """صفحة حساب المزوّد المختار في الإعداد، أو ``""``."""
    provider = getattr(settings, "provider", "")
    if provider == "openai_compatible":
        return BILLING_URLS.get(getattr(settings, "preset", "") or "openai", "")
    return BILLING_URLS.get(provider, "")


class ResponseTruncatedError(RewriteUnavailableError):
    """الردّ قُطع عند سقف الرموز (``max_tokens``) قبل أن يكتمل.

    رُصد على تشغيل حقيقي (1.14.0، «تدريب بيرفورم»، 81 دقيقة): ردّ
    المؤلّف المرئي «ليس JSON»، و14 من 16 دفعة نصّية «بلا فقرات» —
    والدفعات الساقطة هي بالضبط ذات اللقطات الكثيرة. ‏JSON مقطوع في
    منتصفه لا يُحلَّل، وكان يُعامَل كردٍّ فارغ فيخرج النص الخام بصمت.

    الآن يُرفع صراحةً ومعه النصّ الجزئي، فيعيد المستدعي المحاولة بسقف
    أعلى أو بجزء أصغر بدل أن يستسلم.
    """

    def __init__(self, message: str, partial: str = "") -> None:
        super().__init__(message, retryable=False)
        self.partial = partial


class DuplicateChargeError(RewriteUnavailableError):
    """الخادم المُدار: هذا المفتاح اكتمل وخُصم من قبل (409).

    لا خصم إضافي وقع الآن، لكن نتيجة النداء الأصلي لا تُحفظ على
    الخادم فلا يمكن إعادتها. يُميَّز عن بقية الأخطاء كي يوسم سجلّ
    الحفظ المحلي الدفعة «مفقودة النتيجة» ويسقط المستدعي لبديله
    المحلي لتلك الدفعة وحدها، بدل إعادة إرسالها في كل استئناف.
    """

    duplicate_charge = True

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)


# ---------------------------------------------------------------------
# حفظ الردود التي تعذّر استعمالها — للتشخيص بعد التشغيل
# ---------------------------------------------------------------------
# «ليس JSON بالشكل المطلوب» بلا الردّ نفسه لا يُشخَّص: هل قُطع؟ هل
# أحاطه النموذج بشرح؟ هل رفض؟ الـ pipeline يضبط مجلّد المهمة عند البدء،
# وكل ردّ لم يُستعمل يُحفظ فيه (على الجهاز فقط — لا يغادر شيء).

_DUMP: dict = {"dir": None, "count": 0}
MAX_DUMPS = 40


def set_response_dump_dir(path) -> None:
    """يُضبط من الـ pipeline لكل مهمّة؛ ``None`` يعطّل الحفظ."""
    from pathlib import Path as _Path

    _DUMP["dir"] = _Path(path) if path else None
    _DUMP["count"] = 0


def dump_failed_response(label: str, raw: str, reason: str = "") -> None:
    """يحفظ ردًّا لم يُستعمل في ``<مجلد المهمة>/ai_debug``. لا يرفع أبدًا."""
    directory = _DUMP.get("dir")
    if directory is None or _DUMP["count"] >= MAX_DUMPS:
        return
    try:
        import re as _re

        target = directory / "ai_debug"
        target.mkdir(parents=True, exist_ok=True)
        _DUMP["count"] += 1
        safe = _re.sub(r"[^\w\-]+", "_", label, flags=_re.UNICODE).strip("_")[:60]
        name = f"{_DUMP['count']:02d}_{safe or 'response'}.txt"
        from video.sensitive import scrub_sensitive_text

        clean_raw = scrub_sensitive_text(raw or "",
                                         _sensitive_names())
        clean_reason = scrub_sensitive_text(reason or "",
                                            _sensitive_names())
        (target / name).write_text(
            f"# السبب: {clean_reason}\n# الطول: {len(raw or '')} حرفًا\n\n"
            f"{clean_raw}",
            encoding="utf-8")
    except Exception as exc:                      # noqa: BLE001
        logger.debug(f"تعذّر حفظ الردّ للتشخيص: {exc}")


def _friendly_error(detail: str) -> str:
    """يستخرج رسالة الخطأ من رد JSON بدل عرض الرد الخام.

    عرض ``{"type":"error","error":{...}}`` كاملًا في نافذة للمستخدم
    يخفي الجملة المفيدة وسط تفاصيل تقنية.
    """
    try:
        payload = json.loads(detail)
        message = payload.get("error", {}).get("message")
        if message:
            return str(message)
    except Exception:
        pass
    return detail[:300]


# ---------------------------------------------------------------------
# سجلّ الخروج الفعلي — ما غادر الجهاز حقًّا، لا ما أذِن به الإعداد
# ---------------------------------------------------------------------
# ADR-020 · **الإعداد نيّة، والسجلّ شهادة.**
#
# كان ``audit.text_left_device`` يُحسب من الإعداد عند بدء المهمّة: مزوّد
# سحابيّ مُفعَّل ⇒ ``true``. ورُصد على مخرج حقيقي أن ذلك يكذب: الإعداد
# كان ``anthropic``، والمزوّد سقط قبل أن يُرسل شيئًا، وسطر التدقيق قال
# إن نصّ المحاضرة غادر الجهاز.
#
# وسجلٌّ يكذب لصالح التشدّد يفقد قيمته كدليل تمامًا كالذي يكذب لصالح
# التساهل — فمراجعُ الامتثال الذي يجد سطرًا واحدًا مخالفًا للواقع لا
# يثق بالملفّ كلّه.
#
# فالتسجيل الآن يقع **عند حدود الشبكة**: لحظة إرسال الطلب فعلًا، ومن
# داخل المزوّد نفسه. ولا سبيل إلى ``complete`` سحابيّ لا يمرّ بها.

_EGRESS: dict = {"sent": False, "providers": [], "attempts": [], "images": 0,
                 "requests": 0, "categories": {}, "content_sha256": ""}

# أسماء معروفة للمهمة الحالية وتوكن إلغائها — سياق لا حالة عامة مشتركة
# تخلط مهام متزامنة (تدقيق اليوم 2).
_SENSITIVE_NAMES: _contextvars.ContextVar = _contextvars.ContextVar(
    "maeen_sensitive_names", default=())
_CANCEL_TOKEN: _contextvars.ContextVar = _contextvars.ContextVar(
    "maeen_cancel_token", default=None)
#: فئات/بصمة الطلب المنقّى بانتظار تسجيل الإرسال الفعلي من المزوّد —
#: لا تُعدّ خروجًا قبل أن يغادر شيء فعلًا (ADR-020).
_PENDING_EGRESS: _contextvars.ContextVar = _contextvars.ContextVar(
    "maeen_pending_egress", default=None)
#: مفتاح منع تكرار النداء المنطقي الواحد: يضعه
#: ``complete_with_retry`` ويبقى ثابتًا عبر إعاداته، فيتعرف الخادم
#: المُدار على إعادةٍ بعد انقطاع فلا يخصم مرتين (بند 49). داخل مهمة
#: يُشتقّ حتميًا من هويتها وبصمة الطلب (``ai.checkpoint``) فيصمد
#: لقتل العملية وانقطاع الكهرباء؛ خارج مهمة (اختبار مزوّد) UUID.
_IDEMPOTENCY_KEY: _contextvars.ContextVar = _contextvars.ContextVar(
    "maeen_idempotency_key", default=None)
#: سجلّ حفظ نداءات المهمة الجارية — يضبطه الـ pipeline لكل مهمة.
#: ``None`` = نداء خارج مهمة: لا حفظ محلي ولا مفتاح حتمي.
_CHECKPOINT_STORE: _contextvars.ContextVar = _contextvars.ContextVar(
    "maeen_ai_checkpoint_store", default=None)
#: كود صاحب الطلب الجاري في هذا السياق (لا على كائن المزوّد، فقد
#: يُشارك بين خيوط) — به تُنسب ترويسة الرصيد لصاحبها.
_REQUEST_CODE: _contextvars.ContextVar = _contextvars.ContextVar(
    "maeen_request_code", default="")


def set_sensitive_names(names) -> None:
    """أسماء مكتشفة (OCR/تفريغ/عنوان) تُحذف عند حدود الشبكة."""
    current = set(_SENSITIVE_NAMES.get())
    current.update(str(n).strip() for n in (names or []) if str(n).strip())
    _SENSITIVE_NAMES.set(tuple(sorted(current, key=len, reverse=True)))


def clear_sensitive_names() -> None:
    _SENSITIVE_NAMES.set(())


def _sensitive_names() -> tuple:
    return _SENSITIVE_NAMES.get()


def set_cancel_token(token) -> None:
    _CANCEL_TOKEN.set(token)


def current_cancel_token():
    return _CANCEL_TOKEN.get()


def _check_cancel(token=None) -> None:
    token = token or _CANCEL_TOKEN.get()
    if token is not None:
        token.raise_if_cancelled()


def _wait_if_paused(token=None) -> None:
    """الإيقاف المؤقت يغطي مراحل الذكاء الاصطناعي أيضًا.

    كان ``wait_if_paused`` يُستدعى في التفريغ والمشاهد واللقطات فقط،
    فإيقافٌ أثناء الصياغة/الحزمة/الترجمة/المؤلّف المرئي لم يوقف
    شيئًا واستمرّ الخصم دفعةً بعد دفعة. النداء الجاري أصلًا على
    الشبكة لا يمكن سحبه — قد يُخصم مرة واحدة وتُحفظ نتيجته محليًا —
    لكن لا نداء جديدًا يغادر بعد الإيقاف حتى الاستئناف. الإلغاء
    أثناء الانتظار يحرّر الخيط ويرفع ``PipelineCancelledError``.
    """
    token = token or _CANCEL_TOKEN.get()
    wait = getattr(token, "wait_if_paused", None)
    if wait is not None:
        wait()
    _check_cancel(token)


def set_ai_checkpoint_store(store):
    """يضبط سجلّ حفظ المهمة الجارية؛ يعيد رمز الاستعادة السابق."""
    return _CHECKPOINT_STORE.set(store)


def reset_ai_checkpoint_store(token) -> None:
    _CHECKPOINT_STORE.reset(token)


def current_ai_checkpoint_store():
    return _CHECKPOINT_STORE.get()


def reset_egress() -> None:
    """يُصفّر السجلّ عند بدء مهمّة — يستدعيه الـ pipeline."""
    _EGRESS["sent"] = False
    _EGRESS["providers"] = []
    _EGRESS["attempts"] = []
    _EGRESS["images"] = 0
    _EGRESS["requests"] = 0
    _EGRESS["categories"] = {}
    _EGRESS["content_sha256"] = ""
    _PENDING_EGRESS.set(None)


#: فحصٌ يُستدعى قبل كل طلب سحابي (انظر ``utils/audit.record_job``). يرمي
#: ``FatalProviderError`` ليمنع الإرسال. ``None`` = لا قيد.
_EGRESS_GATE = None


def set_egress_gate(gate) -> None:
    global _EGRESS_GATE
    _EGRESS_GATE = gate


def check_egress_gate() -> None:
    if _EGRESS_GATE is not None:
        _EGRESS_GATE()


#: مضيفات الجهاز نفسه: HTTP إليها لا يعبر الشبكة (Ollama وخوادم التطوير).
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def is_loopback_url(url: str) -> bool:
    """هل العنوان على الجهاز نفسه؟ (‏``localhost``/‏``127.x``/‏``::1``)."""
    from urllib.parse import urlsplit

    try:
        host = (urlsplit((url or "").strip()).hostname or "").lower()
    except ValueError:
        return False
    return host in _LOOPBACK_HOSTS or host.startswith("127.")


def require_secure_endpoint(url: str) -> None:
    """يمنع إرسال المفتاح أو النص بلا تشفير قبل أيّ طلب سحابي (1.22.3).

    عنوان الخادم يُكتب من الواجهة منذ 1.21.0؛ ``http://`` إلى خادم خارجي
    كان يُرسل ترويسة ``Authorization`` ونصّ التفريغ مكشوفين على الشبكة.
    HTTPS مطلوب، إلا لمضيف الجهاز نفسه. ويُرفض اسم مستخدم/كلمة مرور
    داخل الرابط: يُرسل مع كل طلب ويظهر في السجلّات.
    """
    from urllib.parse import urlsplit

    try:
        parts = urlsplit((url or "").strip())
        host = (parts.hostname or "").lower()
    except ValueError as exc:
        raise FatalProviderError(
            "عنوان الخادم غير صالح — راجع حقل «عنوان الخادم».") from exc
    if not host or parts.scheme not in ("https", "http"):
        raise FatalProviderError(
            "عنوان الخادم غير صالح — يجب أن يبدأ بـ https:// (راجع حقل «عنوان الخادم»).")
    if parts.username or parts.password:
        raise FatalProviderError(
            "عنوان الخادم يحوي اسم مستخدم أو كلمة مرور — احذفهما وضع المفتاح "
            "في حقل «مفتاح الوصول».")
    if parts.scheme == "http" and not (host in _LOOPBACK_HOSTS
                                       or host.startswith("127.")):
        raise FatalProviderError(
            f"عنوان الخادم «{host}» بلا تشفير (http://) — لن يُرسل المفتاح ولا "
            "النص. استعمل https://، أو نموذجًا محليًا على هذا الجهاز.")


class _NoCrossHostRedirect(urllib.request.HTTPRedirectHandler):
    """تحويل لمضيف آخر لا يحمل المفتاح أو النص معه."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        from urllib.parse import urlsplit
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if new.hostname != old.hostname or (
                old.scheme == "https" and new.scheme != "https"):
            raise FatalProviderError(
                "رفضنا تحويل طلب المزوّد إلى وجهة أخرى حمايةً للمفتاح والنص.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _env_api_key(name: str) -> Optional[str]:
    """اسم متغير مفتاح فقط — ملف إعداد مُدسوس لا يسرّب HF_TOKEN كمفتاح."""
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*_API_KEY", str(name or "")):
        return None
    return os.environ.get(name)


def _safe_urlopen(request, timeout):
    return urllib.request.build_opener(
        _NoCrossHostRedirect()).open(request, timeout=timeout)


def record_egress(provider: str, sent: bool, detail: str = "",
                  images: int = 0, categories: Optional[dict] = None,
                  content_sha256: str = "") -> None:
    """يسجّل محاولة إرسال. ``sent`` = غادرت البيانات فعلًا.

    ``images`` عدد لقطات الشاشة في الطلب (الوضع المرئي). تُعدّ منفصلةً
    عن النصّ لأنها قد تحمل ما لا يحمله التفريغ: أسماءً وأرقامًا ظاهرة.
    """
    name = str(provider or "?").strip().lower()
    _EGRESS["attempts"].append(
        {"provider": name, "sent": bool(sent), "detail": detail[:160],
         "images": int(images)})
    if sent:
        pending = _PENDING_EGRESS.get() or {}
        if pending:
            pending_categories = pending.get("categories")
            categories = categories or (
                pending_categories if isinstance(pending_categories, dict)
                else None)
            content_sha256 = content_sha256 or pending.get(
                "content_sha256", "")
            _PENDING_EGRESS.set(None)
        _EGRESS["sent"] = True
        _EGRESS["images"] += int(images)
        _EGRESS["requests"] += 1
        for category, count in (categories or {}).items():
            _EGRESS["categories"][category] = \
                _EGRESS["categories"].get(category, 0) + int(count)
        if content_sha256:
            import hashlib as _hashlib

            _EGRESS["content_sha256"] = _hashlib.sha256(
                (_EGRESS["content_sha256"] + content_sha256)
                .encode("utf-8")).hexdigest()
        if name not in _EGRESS["providers"]:
            _EGRESS["providers"].append(name)


#: 1.22.4 — ما يرفعه ``urlopen`` **بعد** أن يُرسَل الطلب كاملًا. مهلة القراءة
#: ترفع ``TimeoutError`` خامًا لا ``URLError`` (الأخير يغلّف أخطاء الاتصال
#: والإرسال وحدها)، ومثلها انقطاع الخادم قبل الردّ. كانت تمرّ من المزوّدين
#: كلهم بلا التقاط: لا رسالة مفهومة، ولا إعادة محاولة، ولا سطر في سجلّ
#: الإرسال — مع أن النصّ غادر الجهاز فعلًا.
_NO_RESPONSE_ERRORS = (OSError, http.client.HTTPException)


#: أخطاء مصافحة TLS حتمية لهذا الإعداد: الطرف المقابل ردّ بغير TLS
#: (بروكسي/جدار/مضاد يعترض أو منفذ غير مشفّر) أو شهادة مرفوضة.
#: إعادتها بعد ثوانٍ لا تصلح شيئًا — رُصدت 2026-12-24 على جهاز محمد
#: ``WRONG_VERSION_NUMBER`` تُعاد في المرئي ثم في كل دفعة نصية.
_TLS_FATAL_MARKERS = ("WRONG_VERSION_NUMBER", "CERTIFICATE_VERIFY_FAILED")


def _tls_fatal_code(exc) -> str:
    """رمز خطأ TLS القاطع إن كان هذا هو، وإلا سلسلة فارغة."""
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "CERTIFICATE_VERIFY_FAILED"
    if isinstance(reason, ssl.SSLError):
        text = str(reason).upper()
        for marker in _TLS_FATAL_MARKERS:
            if marker in text:
                return marker
    return ""


def _tls_fatal_error(label: str, exc):
    """خطأ TLS قاطع برسالة عربية قابلة للتنفيذ، أو ``None``."""
    code = _tls_fatal_code(exc)
    if not code:
        return None
    error = RewriteUnavailableError(
        f"تعذّر إنشاء اتصال آمن بـ«{label}» ({code}): يبدو أن بروكسي "
        "أو جدار حماية أو مضاد فيروسات يعترض الاتصال، أو أن عنوان "
        "الخادم/المنفذ غير صحيح. جرّب شبكة أخرى (نقطة اتصال الهاتف) "
        "أو عطّل البروكسي ثم أعد المعالجة. لم يُرسل النص.",
        retryable=False)
    error.provider_unreachable = True
    return error


def _connection_error(label: str, exc, fallback: str):
    """خطأ اتصال: TLS القاطع نهائي، وغيره عابر يستحق الإعادة."""
    return _tls_fatal_error(label, exc) or RewriteUnavailableError(
        fallback, retryable=True)


def _no_response_error(label: str, timeout, exc) -> "RewriteUnavailableError":
    tls = _tls_fatal_error(label, exc)
    if tls is not None:
        return tls
    if isinstance(exc, TimeoutError):
        reason = f"لم يصل ردّ «{label}» خلال {int(timeout)} ثانية."
    else:
        reason = f"انقطع الاتصال بـ«{label}» قبل وصول الردّ."
    return RewriteUnavailableError(
        reason + " أُرسل الطلب فعلًا، فقد يُحتسب عند المزوّد.",
        retryable=True)


def _body_images(body: dict) -> int:
    """عدد الصور في جسم طلب Messages أو Chat Completions."""
    total = 0
    for message in body.get("messages", []) or []:
        content = message.get("content")
        if isinstance(content, list):
            total += sum(1 for part in content
                         if isinstance(part, dict)
                         and part.get("type") in ("image", "image_url"))
    return total


def egress_report() -> dict:
    """نسخة من السجلّ. ``sent=False`` مع محاولات = حاول ولم يُرسل."""
    return {
        "sent": _EGRESS["sent"],
        "providers": list(_EGRESS["providers"]),
        "attempts": list(_EGRESS["attempts"]),
        "images": int(_EGRESS["images"]),
        "requests": int(_EGRESS.get("requests", 0)),
        "categories": dict(_EGRESS.get("categories", {})),
        "content_sha256": _EGRESS.get("content_sha256", ""),
    }


#: إعادة المحاولة على الأخطاء العابرة وحدها (تحديد معدّل، عطل خدمة،
#: انقطاع شبكة). والتراجع أُسّي كي لا نُغرق خدمةً تشتكي أصلًا.
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 3.0


# ---------------------------------------------------------------------
# المحتوى متعدّد الوسائط — نصٌّ وصور في رسالة واحدة (محليًّا فقط)
# ---------------------------------------------------------------------
# قرار الخصوصية (2026-12-25): الصوت والفيديو والصور لا تخرج من الجهاز؛
# الذي قد يخرج للمعالجة بالذكاء الاصطناعي هو النص وحده (التفريغ ونص
# الشاشة المقروء محليًا بـOCR). لذلك أجزاء الصورة مسموحة لنموذج يعمل
# على الجهاز نفسه فقط، ويُرفض أي طلب يحمل صورة إلى مزوّد غير محلي
# عند حدود الشبكة (``reject_cloud_images``) مهما كان الإعداد المحفوظ.
# ``user_prompt`` في ``complete`` نصٌّ عادةً. المؤلّف المرئيّ المحلي
# (``ai/visual_author``) يمرّر بدلًا منه **قائمة أجزاء**:
#     {"type": "text", "text": "..."}
#     {"type": "image", "media_type": "image/jpeg", "data": "<base64>"}
# وكل مزوّد محلي يحوّلها إلى صيغة واجهته. مزوّدٌ لا يدعم الصور يرفض
# القائمة صراحةً (``supports_vision``) بدل أن يُسقط الصور بصمت فيكتب
# النموذج دليلًا عن شاشات لم يرها.

#: ما يُرسَل في دور المستخدم: نصّ، أو قائمة أجزاء ``text_part``/``image_part``
#: لمزوّد يقرأ الصور (المؤلّف المرئي). كل مزوّد يفرّق بـ ``_is_parts``.
UserPrompt = Union[str, List[dict]]


def text_part(text: str) -> dict:
    return {"type": "text", "text": text}


def image_part(data_b64: str, media_type: str = "image/jpeg") -> dict:
    return {"type": "image", "media_type": media_type, "data": data_b64}


def _is_parts(user_prompt) -> bool:
    return isinstance(user_prompt, list)


def _parts_text(parts: list) -> str:
    """النصّ وحده من قائمة أجزاء — لمزوّدٍ يستقبل الصور في حقل مستقل."""
    return "\n".join(p.get("text", "") for p in parts if p.get("type") == "text")


def _parts_images(parts: list) -> list:
    return [p["data"] for p in parts if p.get("type") == "image"]


def count_images(user_prompt) -> int:
    return len(_parts_images(user_prompt)) if _is_parts(user_prompt) else 0


def reject_cloud_images(info, user_prompt) -> None:
    """حارس حدود الشبكة: لا صورة تغادر الجهاز إلى مزوّد غير محلي.

    يُستدعى قبل بناء أي طلب شبكي، فلا يكفي إعدادٌ محفوظ قديم
    (``rewrite.send_images``) ولا استدعاءٌ مباشر لتجاوزه. الرفض
    ``RewriteUnavailableError`` غير قابل لإعادة المحاولة، فيسقط
    الـpipeline إلى الصياغة النصية (تفريغ + نص OCR) بدل إفشال المهمة.
    """
    if count_images(user_prompt) and not getattr(info, "is_local", False):
        raise RewriteUnavailableError(
            "الصور لا تُرسل إلى مزوّد سحابي — تُقرأ محليًا ويُرسل النص "
            "فقط. أُوقف هذا الطلب قبل الإرسال، وستُكتب الصياغة من نص "
            "التفريغ ونص الشاشة المقروء على جهازك.")


def settings_is_local(settings) -> bool:
    """هل قسم إعداد المزوّد محلي فعلًا (على الجهاز نفسه)؟

    مرآة تصنيف ``provider_from_settings`` دون بناء المزوّد: Ollama
    وخادم OpenAI-متوافق على loopback وحدهما محليان؛ Anthropic
    والمُدار وAzure سحابية دائمًا (حتى لو كُتب عنوان loopback
    لـAnthropic — تصنيفه في الموافقة والتنقية سحابي، فلا نكذب).
    """
    provider = str(getattr(settings, "provider", "") or "")
    base_url = str(getattr(settings, "base_url", "") or "")
    if provider == "ollama":
        return not base_url or is_loopback_url(base_url)
    if provider in ("openai", "openai_compatible"):
        return bool(base_url) and is_loopback_url(base_url)
    return False

#: نماذج Ollama التي تقرأ الصور. البقيّة نصّية، وإرسال صورٍ إليها يُهمَل
#: بصمت من جهة الخادم — أسوأ من الرفض الصريح.
_OLLAMA_VISION_HINTS = ("vl", "llava", "vision", "gemma3", "minicpm-v",
                        "moondream", "bakllava", "llama4", "mistral-small3")


def complete_with_retry(provider: "LLMProvider", system_prompt: str,
                        user_prompt: UserPrompt, max_tokens: int = 2048,
                        timeout: int = 180, names=None,
                        cancel_token=None) -> str:
    """نداء المزوّد مع إعادة محاولة للأخطاء العابرة وحدها.

    كان هذا المنطق حبيس ``TranscriptRewriter``، فلمّا احتاجته وحدةٌ
    ثانية (``ai/study_builder``) كان البديل نسخَه — أي منطقَ إعادة
    محاولة له نسختان تتباعدان عند أول تعديل. رُفع هنا ليُستعمل مرّة
    واحدة، والرِّوَيتر يستدعيه كما تستدعيه الحزمة التعليمية.
    """
    import hashlib
    import time
    import uuid

    # إيقاف مؤقت قائم = لا نداء جديد يغادر ولا خصم جديد حتى الاستئناف.
    _wait_if_paused(cancel_token)
    _check_cancel(cancel_token)
    # لا صورة لسحابة أبدًا — قبل التنقية وقبل أي محاولة شبكية.
    reject_cloud_images(getattr(provider, "info", None), user_prompt)
    # تنقية حتمية عند حدود الشبكة: أسماء/بريد/هاتف/هوية/أسرار لا تغادر
    # الجهاز ولو نطقها الشارح. تعليمة النموذج وحدها لا تمنع الخروج.
    # system أيضًا: القوالب ثابتة اليوم لكن المسرد قد يُحقن فيها غدًا.
    if not getattr(provider.info, "is_local", False):
        from video.sensitive import scrub_sensitive_text

        known = tuple(names or ()) + _sensitive_names()
        system_prompt = scrub_sensitive_text(system_prompt, known)
        if isinstance(user_prompt, str):
            user_prompt = scrub_sensitive_text(user_prompt, known)
        elif isinstance(user_prompt, list):
            cleaned = []
            for part in user_prompt:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    part = {**part,
                            "text": scrub_sensitive_text(part["text"], known)}
                cleaned.append(part)
            user_prompt = cleaned
        # تدقيق ما خرج: فئات وعدد طلبات وبصمة المحتوى المنقّى — لا المحتوى.
        blob = system_prompt + "\n" + (
            user_prompt if isinstance(user_prompt, str)
            else _parts_text(user_prompt))
        categories = {}
        for marker, category in (
                ("[اسم محذوف]", "names"), ("[بريد محذوف]", "emails"),
                ("[رقم محذوف]", "numbers"), ("[سر محذوف]", "secrets"),
                ("[مسار محذوف]", "paths"), ("[رمز محذوف]", "otp")):
            count = blob.count(marker)
            if count:
                categories[category] = count
        _PENDING_EGRESS.set({
            "categories": categories,
            "content_sha256": hashlib.sha256(
                blob.encode("utf-8")).hexdigest()})

    # نقطة الحفظ المحلية لكل دفعة: مفتاح حتمي من هوية المهمة وبصمة
    # الطلب المنقّى، ثابت عبر قتل العملية وانقطاع الكهرباء/الشبكة.
    # نتيجة محفوظة = لا إرسال ولا خصم؛ نيّة محفوظة بلا نتيجة = إعادة
    # بالمفتاح نفسه فيحسم الخادم بلا خصم ثانٍ. خارج مهمة (لا سجلّ)
    # يبقى المفتاح UUID لكل نداء كما كان.
    store = _CHECKPOINT_STORE.get()
    fingerprint = ""
    key = uuid.uuid4().hex
    if store is not None:
        from ai.checkpoint import request_fingerprint

        fingerprint = request_fingerprint(
            getattr(provider.info, "name", ""),
            getattr(provider, "model", "") or "",
            system_prompt, user_prompt, max_tokens)
        key = store.key_for(fingerprint)
        record = store.load(key)
        if record is not None:
            status = record.get("status")
            if status == "done":
                logger.info(
                    "دفعة ذكاء اصطناعي محفوظة محليًا — استئناف بلا إرسال "
                    "ولا خصم.")
                return str(record.get("result") or "")
            if status == "truncated":
                raise ResponseTruncatedError(
                    "ردٌّ مقطوع عند سقف الرموز (محفوظ محليًا من تشغيل "
                    "سابق — بلا إعادة إرسال ولا خصم).",
                    partial=str(record.get("result") or ""))
            if status == "lost":
                raise DuplicateChargeError(
                    str(record.get("reason") or
                        "هذا الطلب اكتمل وخُصم من قبل ونتيجته غير "
                        "محفوظة — لم يُخصم شيء إضافي."))
            if status == "pending":
                # ذاكرة منع التكرار على الخادم يوم واحد (وآخر 50
                # مفتاحًا): نيّة أقدم من ذلك قد يكون الخادم نسي
                # مفتاحها، وإعادة إرسالها قد تخصم ثانية إن كانت
                # خُصمت أصلًا. صفر خصم مضاعف أولى من نتيجة دفعة
                # واحدة: تُوسم مفقودة ويسقط المستدعي لبديله المحلي.
                age = time.time() - float(record.get("at") or 0)
                if age > 20 * 3600:
                    reason = (
                        "دفعة انقطعت قبل أكثر من 20 ساعة ونتيجتها "
                        "غير محفوظة محليًا، وذاكرة منع التكرار على "
                        "الخادم قد لا تعرف مفتاحها بعد — لم تُعد "
                        "إرسالها حتى لا تُخصم مرتين.")
                    store.mark_lost(key, fingerprint, reason)
                    raise DuplicateChargeError(reason)
        try:
            store.mark_pending(key, fingerprint)
        except OSError as exc:
            # إرسال بلا شاهد محلي = نافذة خصم مضاعف عند الانقطاع.
            # الوقوف قبل الخصم أرخص من دفعة تُدفع مرتين.
            raise RewriteUnavailableError(
                f"تعذّر حفظ نقطة استئناف الدفعة محليًا ({exc}) — "
                "لم يُرسل الطلب ولم يُخصم شيء. تحقق من مساحة القرص "
                "ثم أعد المعالجة.", retryable=False) from exc

    token = _IDEMPOTENCY_KEY.set(key)
    try:
        last: Optional[BaseException] = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            _wait_if_paused(cancel_token)
            try:
                result = provider.complete(
                    system_prompt, user_prompt,
                    max_tokens=max_tokens, timeout=timeout)
            except ResponseTruncatedError as exc:
                # ردٌّ مقطوع دُفع ثمنه: يُحفظ قبل أي شيء ليعيد
                # المستدعي بسقف أعلى دون إعادة دفع هذا النداء.
                if store is not None:
                    try:
                        store.mark_done(key, fingerprint, exc.partial,
                                        truncated=True)
                    except OSError as save_exc:
                        logger.warning(
                            f"تعذّر حفظ الرد المقطوع محليًا: {save_exc}")
                _check_cancel(cancel_token)
                raise
            except BaseException as exc:
                if getattr(exc, "duplicate_charge", False) \
                        and store is not None:
                    store.mark_lost(key, fingerprint, str(exc))
                # إلغاء وقع أثناء HTTP: لا إعادة محاولة ولا دفعة تالية
                # ولو كان الخطأ عابرًا — السجلّ pending والمفتاح نفسه
                # عند الاستئناف، فلا خصم مضاعف.
                _check_cancel(cancel_token)
                if not isinstance(exc, RewriteUnavailableError):
                    raise
                last = exc
                if not getattr(exc, "retryable", False):
                    raise
                if attempt == MAX_ATTEMPTS:
                    break
                delay = BACKOFF_SECONDS * (2 ** (attempt - 1))
                logger.warning(
                    f"خطأ عابر من المزوّد ({exc}) — "
                    f"إعادة المحاولة {attempt}/{MAX_ATTEMPTS - 1} "
                    f"بعد {delay:.0f} ثانية.")
                # نوم الإعادة يستجيب للإيقاف والإلغاء بدل حبسهما.
                deadline = time.monotonic() + delay
                while time.monotonic() < deadline:
                    _wait_if_paused(cancel_token)
                    time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))
            else:
                # عاد HTTP: النتيجة المدفوعة تُحفظ محليًا أولًا، ثم
                # فحص الإلغاء — إلغاء أثناء النداء لا يرمي ما دُفع
                # ثمنه ولا يفتح دفعة تالية.
                if store is not None:
                    try:
                        store.mark_done(key, fingerprint, result)
                    except OSError as save_exc:
                        logger.warning(
                            f"تعذّر حفظ نتيجة الدفعة محليًا: {save_exc} — "
                            "النتيجة تُستعمل الآن، وإعادة التشغيل بعد "
                            "انقطاع تحمل المفتاح نفسه فلا خصم ثانٍ.")
                _check_cancel(cancel_token)
                return result
        raise last  # type: ignore[misc]
    finally:
        _IDEMPOTENCY_KEY.reset(token)


@dataclass
class ProviderInfo:
    name: str
    label_ar: str
    is_local: bool
    privacy_note: str


class LLMProvider(ABC):
    info: ProviderInfo
    #: هل يقرأ المزوّد صورًا ضمن الرسالة؟ انظر ``image_part``.
    supports_vision: bool = False

    @abstractmethod
    def is_available(self) -> bool:
        """فحص جاهزية بلا استهلاك — لا يُرسل النص."""

    @abstractmethod
    def complete(self, system_prompt: str, user_prompt: UserPrompt,
                 max_tokens: int = 2048, timeout: int = 180) -> str:
        ...


# ---------------------------------------------------------------------
class OllamaProvider(LLMProvider):
    """نموذج محلي عبر Ollama — لا يغادر النص الجهاز إطلاقًا."""

    info = ProviderInfo(
        name="ollama", label_ar="نموذج محلي على جهازك", is_local=True,
        privacy_note="النص لا يغادر جهازك إطلاقًا.")

    def __init__(self, model: str = "qwen2.5:7b-instruct",
                 host: str = "http://127.0.0.1:11434") -> None:
        self.model = model
        self.host = host.rstrip("/")
        #: 1.23.0: العنوان يُكتب من الواجهة، و«محلي» كانت ثابتة للصنف — فخادم
        #: Ollama على جهاز آخر يتلقّى نصّ المحاضرة عبر الشبكة دون موافقة السحابة
        #: ولا سطر في سجلّ الخروج، وبـ HTTP مكشوفًا. الخادم البعيد خروجٌ.
        self.remote = not is_loopback_url(self.host)
        if self.remote:
            self.info = ProviderInfo(
                name="ollama", label_ar="نموذج محلي على جهاز آخر",
                is_local=False,
                privacy_note="⚠ يُرسل نص التفريغ إلى خادم النموذج المحلي على جهاز آخر.")

    @property
    def supports_vision(self) -> bool:  # type: ignore[override]
        name = (self.model or "").lower()
        return any(hint in name for hint in _OLLAMA_VISION_HINTS)

    def is_available(self) -> bool:
        if self.remote:
            # لا ping تلقائي لخادم بعيد عند فتح الواجهة؛ الفشل الحقيقي
            # يظهر عند الإرسال بعد الموافقة، وhttp البعيد مرفوض هناك.
            return self.host.startswith("https://")
        try:
            with urllib.request.urlopen(f"{self.host}/api/tags", timeout=4) as r:
                data = json.loads(r.read())
            names = {m.get("name", "") for m in data.get("models", [])}
            base = self.model.split(":")[0]
            return any(n == self.model or n.startswith(base) for n in names)
        except Exception:
            return False

    def complete(self, system_prompt: str, user_prompt: UserPrompt,
                 max_tokens: int = 2048, timeout: int = 180) -> str:
        reject_cloud_images(self.info, user_prompt)
        payload = json.dumps({
            "model": self.model,
            "stream": False,
            "options": {"temperature": 0.2, "num_predict": max_tokens},
            "messages": [
                {"role": "system", "content": system_prompt},
                self._user_message(user_prompt),
            ],
        }).encode("utf-8")
        request = urllib.request.Request(
            f"{self.host}/api/chat", data=payload,
            headers={"Content-Type": "application/json"})
        images = count_images(user_prompt)
        if self.remote:
            require_secure_endpoint(self.host)
            check_egress_gate()
        recorded = False
        try:
            with _safe_urlopen(request, timeout) as response:
                if self.remote:
                    record_egress(self.info.name, True, images=images)
                    recorded = True
                data = json.loads(response.read())
            text = data.get("message", {}).get("content", "")
            if data.get("done_reason") == "length":
                raise ResponseTruncatedError(
                    f"قُطع ردّ النموذج المحلي عند سقف {max_tokens} رمزًا.", partial=text)
            return text
        except urllib.error.HTTPError as exc:
            if self.remote:
                record_egress(self.info.name, True, f"HTTP {exc.code}", images=images)
            raise RewriteUnavailableError(
                f"رفض النموذج المحلي الطلب ({exc.code}).",
                retryable=exc.code == 429 or exc.code >= 500) from exc
        except urllib.error.URLError as exc:
            if self.remote:
                record_egress(self.info.name, False, str(exc))
            raise _connection_error(
                "النموذج المحلي", exc, f"تعذر الوصول إلى النموذج المحلي: {exc}") from exc
        except _NO_RESPONSE_ERRORS as exc:
            # على الجهاز نفسه: لا شيء يُسجَّل في الإرسال. نموذج كبير على معالج
            # بطيء يتجاوز المهلة — يُقال ذلك بدل ``TimeoutError`` خام.
            if self.remote and not recorded and not _tls_fatal_code(exc):
                record_egress(self.info.name, True,
                              f"بلا ردّ: {type(exc).__name__}", images=images)
            raise _no_response_error("النموذج المحلي", timeout, exc) from exc

    def _user_message(self, user_prompt) -> dict:
        if not _is_parts(user_prompt):
            return {"role": "user", "content": user_prompt}
        images = _parts_images(user_prompt)
        if images and not self.supports_vision:
            raise RewriteUnavailableError(
                "النموذج المحلي المختار لا يقرأ الصور. اختر نموذجًا مرئيًّا "
                "محليًّا أو عطّل «كتابة المستند من لقطات "
                "الشاشة محليًّا».")
        message: dict = {"role": "user", "content": _parts_text(user_prompt)}
        if images:
            message["images"] = images
        return message


def _compat_privacy_note(base: str, *, vision: bool, is_local: bool) -> str:
    """رسالة حدود D-336: تذكر اللقطات صراحة إن فُعّلت قراءة الصور.

    التفعيل لا يلغي قرار النص-فقط للسحابة: لقطات الشاشة لا تُرسل إلى
    خادم سحابي أبدًا (``reject_cloud_images``)؛ القراءة المرئية تعمل
    لخادم الجهة المحلي على الجهاز نفسه وحده.
    """
    if vision and is_local:
        return ("⚠ يُرسل نص التفريغ ولقطات الشاشة إلى خادم الجهة المحلي "
                "على جهازك لأنك فعّلت «النموذج يقرأ الصور» صراحة.")
    if vision:
        return (base + " «النموذج يقرأ الصور» مفعّل بقرارك الصريح، لكن "
                "لقطات الشاشة لا تُرسل إلى خادم سحابي؛ يُرسل النص فقط "
                "وتُقرأ الصور محليًا.")
    return base + " الصور لا تُرسل؛ النص فقط."


class OpenAICompatibleProvider(LLMProvider):
    """أي خدمة تتبع واجهة OpenAI (OpenAI، Groq، Together، خادم محلي…).

    ⚠ سحابي: النص **يُرسل إلى خادم خارجي**. يتطلب موافقة صريحة.
    """

    info = ProviderInfo(
        name="openai_compatible", label_ar="خدمة سحابية بمفتاح الجهة",
        is_local=False,
        privacy_note="⚠ يُرسل نص التفريغ إلى خادم خارجي.")

    #: نماذج الواجهة الحديثة تقرأ الصور (‏gpt-4o وما بعده). خادمٌ متوافق
    #: لا يدعمها يردّ بخطأ صريح يصل إلى المستخدم.
    supports_vision = True

    def __init__(self, model: str = "gpt-4o-mini",
                 base_url: str = "https://api.openai.com/v1",
                 api_key_env: str = "OPENAI_API_KEY",
                 api_key: str = "", vision: bool = False) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self._explicit_key = api_key.strip()
        #: 1.21.0: من الواجهة («النموذج يقرأ الصور»). D-336: افتراضيًا
        #: معطّل، ولا يصل مفعّلًا إلا بتأكيد صريح (provider_from_settings).
        self.supports_vision = bool(vision)
        is_local = is_loopback_url(self.base_url)
        # خادم متوافق على الجهاز نفسه لا يغادر الجهاز؛ تصنيفه سحابيًا
        # يجعل السجل يكذب تشدّدًا. ورسالة الحدود تذكر اللقطات إن فُعّلت.
        self.info = replace(
            type(self).info, is_local=is_local,
            privacy_note=_compat_privacy_note(
                type(self).info.privacy_note,
                vision=self.supports_vision, is_local=is_local))
        #: بعض النماذج الأحدث ترفض ``max_tokens`` وتطلب ``max_completion_tokens``
        #: (ولا تقبل ``temperature``). يُكتشف من أوّل رفض ويُتذكَّر.
        self._new_token_param = False

    @property
    def api_key(self) -> Optional[str]:
        return self._explicit_key or _env_api_key(self.api_key_env)

    def is_available(self) -> bool:
        return bool(self.api_key) and bool(self.base_url) and bool(self.model)

    # -- نقاط التخصيص (Azure) -------------------------------------------
    def _endpoint(self) -> str:
        return f"{self.base_url}/chat/completions"

    def _auth_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    def _body(self, system_prompt: str, user_prompt, max_tokens: int) -> dict:
        body: dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": self._user_content(user_prompt)},
            ],
        }
        if self._new_token_param:
            body["max_completion_tokens"] = max_tokens
        else:
            body["temperature"] = 0.2
            body["max_tokens"] = max_tokens
        return body

    def complete(self, system_prompt: str, user_prompt: UserPrompt,
                 max_tokens: int = 2048, timeout: int = 180) -> str:
        reject_cloud_images(self.info, user_prompt)
        if not self.api_key:
            raise RewriteUnavailableError(
                "مفتاح الوصول غير مضبوط — ألصقه في حقل «مفتاح الوصول».")
        if not self.model:
            raise RewriteUnavailableError("اسم النموذج فارغ — اكتبه في حقل «النموذج».")
        try:
            return self._send(system_prompt, user_prompt, max_tokens, timeout)
        except _TokenParamRejected:
            self._new_token_param = True
            return self._send(system_prompt, user_prompt, max_tokens, timeout)

    def _send(self, system_prompt, user_prompt, max_tokens, timeout) -> str:
        payload = json.dumps(self._body(system_prompt, user_prompt, max_tokens)
                             ).encode("utf-8")
        images = count_images(user_prompt)
        request = urllib.request.Request(
            self._endpoint(), data=payload,
            headers={"Content-Type": "application/json", **self._auth_headers()})
        require_secure_endpoint(self._endpoint())
        check_egress_gate()
        recorded = False
        try:
            with _safe_urlopen(request, timeout) as response:
                # الاتصال قام والردّ وصل ⇒ النصّ غادر الجهاز يقينًا.
                record_egress(self.info.name, True, images=images)
                recorded = True
                data = json.loads(response.read())
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
            if choice.get("finish_reason") == "length":
                raise ResponseTruncatedError(
                    f"قُطع الردّ عند سقف {max_tokens} رمزًا.", partial=text)
            return text
        except urllib.error.HTTPError as exc:
            # ردٌّ بخطأ يعني أن الطلب **وصل** — أي أن النصّ غادر.
            record_egress(self.info.name, True, f"HTTP {exc.code}", images=images)
            detail = exc.read().decode("utf-8", "replace")[:300]
            if (exc.code == 400 and not self._new_token_param
                    and "max_completion_tokens" in detail):
                raise _TokenParamRejected() from exc
            low = detail.lower()
            if (exc.code == 402 or "insufficient_quota" in low
                    or "credit balance" in low or "billing" in low):
                raise ProviderBillingError(
                    f"نفد رصيد حساب «{self.info.label_ar}» ({exc.code}): "
                    f"{detail[:200]}\n\nراجع حساب المزوّد ثم اضغط «ابدأ المعالجة» على "
                    "الملف نفسه: يُستأنف من الصياغة.") from exc
            if exc.code == 401:
                # مفتاح مرفوض: كل دفعة تالية ستُرفض كذلك.
                raise FatalProviderError(
                    f"رفض «{self.info.label_ar}» المفتاح (401): {detail[:200]}\n\n"
                    "صحّح المفتاح ثم اضغط «ابدأ المعالجة» على الملف نفسه.") from exc
            raise RewriteUnavailableError(
                f"رفضت الخدمة الطلب ({exc.code}): {detail}",
                retryable=exc.code == 429 or exc.code >= 500) from exc
        except urllib.error.URLError as exc:
            # لم يُفتح اتصال: لم يغادر شيء.
            record_egress(self.info.name, False, str(exc))
            raise _connection_error(
                self.info.label_ar, exc,
                f"تعذر الاتصال بالخدمة: {exc}") from exc
        except _NO_RESPONSE_ERRORS as exc:
            # 1.22.4: الطلب أُرسل كاملًا ثم انتهت المهلة أو انقطع الردّ ⇒ النصّ
            # غادر. ``recorded`` يمنع عدّ اللقطات مرّتين إن انقطع أثناء القراءة.
            if not recorded and not _tls_fatal_code(exc):
                record_egress(self.info.name, True,
                              f"بلا ردّ: {type(exc).__name__}", images=images)
            raise _no_response_error(self.info.label_ar, timeout, exc) from exc

    @staticmethod
    def _user_content(user_prompt):
        if not _is_parts(user_prompt):
            return user_prompt
        content = []
        for part in user_prompt:
            if part.get("type") == "image":
                content.append({"type": "image_url", "image_url": {
                    "url": f"data:{part.get('media_type', 'image/jpeg')};"
                           f"base64,{part['data']}"}})
            else:
                content.append({"type": "text", "text": part.get("text", "")})
        return content


class _TokenParamRejected(Exception):
    """داخلي: الخادم يطلب ``max_completion_tokens`` بدل ``max_tokens``."""


class AzureOpenAIProvider(OpenAICompatibleProvider):
    """Azure OpenAI باشتراك الجهة: عنوان المورد + اسم النشر + إصدار الواجهة.

    يختلف عن واجهة OpenAI في موضعين فقط: المسار يحمل اسم النشر والإصدار،
    والمفتاح في ترويسة ``api-key`` لا ``Authorization``.
    """

    info = ProviderInfo(
        name="azure_openai", label_ar="اشتراك الجهة السحابي",
        is_local=False,
        privacy_note="⚠ يُرسل نص التفريغ إلى مورد الجهة السحابي.")

    DEFAULT_API_VERSION = "2024-10-21"

    def __init__(self, endpoint: str = "", deployment: str = "",
                 api_version: str = "", api_key: str = "",
                 api_key_env: str = "AZURE_OPENAI_API_KEY", vision: bool = False) -> None:
        super().__init__(model=deployment, base_url=endpoint,
                         api_key_env=api_key_env, api_key=api_key, vision=vision)
        # Azure سحابي دائمًا: عنوان loopback نظري لا يجعله محليًّا،
        # والأب كان يستبدل info بنسخة محلية عند loopback.
        self.info = replace(
            type(self).info,
            privacy_note=_compat_privacy_note(
                type(self).info.privacy_note,
                vision=self.supports_vision, is_local=False))
        self.api_version = api_version.strip() or self.DEFAULT_API_VERSION

    def _endpoint(self) -> str:
        base = self.base_url
        for suffix in ("/openai", "/openai/v1"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
        return (f"{base}/openai/deployments/{self.model}/chat/completions"
                f"?api-version={self.api_version}")

    def _auth_headers(self) -> dict:
        return {"api-key": self.api_key or ""}

    def _body(self, system_prompt, user_prompt, max_tokens) -> dict:
        body = super()._body(system_prompt, user_prompt, max_tokens)
        body.pop("model", None)          # النشر في المسار
        return body


@dataclass(frozen=True)
class CompatPreset:
    """مزوّدٌ شائع بواجهة OpenAI: يملأ العنوان من الواجهة بدل ملف الإعداد."""
    key: str
    label: str
    base_url: str
    model_hint: str          # مثالٌ يظهر في الحقل الفارغ — الأسماء تتغيّر، فلا تُفرض
    vision: bool = False  # T-56 fail-closed: لا صورة لمزوّد سحابي افتراضيًا
    key_hint: str = ""


#: 1.21.0. العنوان يُملأ تلقائيًّا، واسم النموذج من حساب الجهة.
COMPAT_PRESETS = (
    CompatPreset("openai", "مزوّد متوافق — خيار 1", "https://api.openai.com/v1",
                 "", False, ""),
    CompatPreset("gemini", "مزوّد متوافق — خيار 2",
                 "https://generativelanguage.googleapis.com/v1beta/openai",
                 "", False, ""),
    CompatPreset("mistral", "مزوّد متوافق — خيار 3", "https://api.mistral.ai/v1",
                 "", False),
    CompatPreset("groq", "مزوّد متوافق — خيار 4", "https://api.groq.com/openai/v1",
                 "", False, ""),
    CompatPreset("deepseek", "مزوّد متوافق — خيار 5", "https://api.deepseek.com",
                 "", False, ""),
    CompatPreset("openrouter", "مزوّد متوافق — خيار 6", "https://openrouter.ai/api/v1",
                 "", False, ""),
    CompatPreset("custom", "خادم آخر (عنوان مخصّص)", "", "", False),
)


def compat_preset(key: str) -> Optional[CompatPreset]:
    return next((p for p in COMPAT_PRESETS if p.key == key), None)


def guess_preset(base_url: str) -> str:
    """الإعداد الجاهز المطابق لعنوانٍ محفوظ — لإعدادات ما قبل 1.21.0."""
    url = (base_url or "").rstrip("/")
    if not url:
        return "openai"
    for preset in COMPAT_PRESETS:
        if preset.base_url and preset.base_url.rstrip("/") == url:
            return preset.key
    return "custom"


#: مزوّدون تُعرض لهم حقول العنوان/النموذج في الواجهة.
CONFIGURABLE_PROVIDERS = ("openai_compatible", "azure_openai")

#: نص حقل مفتاح الوصول خارج مسارَي الجهة — عام بلا اسم أو بادئة (T-56).
GENERIC_API_KEY_PLACEHOLDER = "ألصق مفتاح الوصول  (يُحفظ على جهازك)"


def api_key_placeholder(provider_name: str, key_hint: str = "") -> str:
    """نص حقل المفتاح للمزوّد الحالي وحده — مصدر واحد لكل المسارات.

    الواجهة تضبطه بلا شرط عند كل مزامنة، فلا يبقى نص مسارٍ سابق
    (بادئة مفتاح جهة مثلًا) ظاهرًا بعد التبديل لمسار المفتاح المباشر.
    """
    if provider_name == "azure_openai":
        return "مفتاح مورد الجهة السحابي  (يُحفظ مشفّرًا على جهازك)"
    if provider_name == "openai_compatible":
        return f"{key_hint}  (مفتاح الجهة — يُحفظ مشفّرًا على جهازك)".strip()
    return GENERIC_API_KEY_PLACEHOLDER


#: نموذج Haiku الحالي على Claude API المباشر (تحقق 2026-12-24).
#: خيار اختبار على جهاز المالك فقط؛ الافتراضي يبقى Sonnet، و«معين
#: المُدار» لا يقرأ هذا الاختيار أصلًا (النموذج قرار خادم).
ANTHROPIC_HAIKU_TEST_MODEL = "claude-haiku-5-5"

#: خيارات «نموذج المعالجة» لمزوّد Anthropic المباشر: (قيمة rewrite.model، التسمية).
#: الفارغ = الافتراضي Sonnet بلا أي تغيير سلوك.
ANTHROPIC_MODEL_CHOICES = (
    ("", "الافتراضي (الحالي)"),
    (ANTHROPIC_HAIKU_TEST_MODEL, "الأخف — اختبار فقط على هذا الجهاز"),
)

# المزوّدون المتاحون بالترتيب المعروض في الواجهة
PROVIDER_CHOICES = (
    ("maeen_managed", "معين المُدار — بلا مفتاح (رصيد دقائق)"),
    ("anthropic", "معالجة بالذكاء الاصطناعي بمفتاحك — أدق صياغة عربية"),
    ("ollama", "نموذج محلي على جهازك — النص لا يغادر جهازك"),
    ("openai_compatible", "مزوّد آخر بمفتاح الجهة"),
    ("azure_openai", "اشتراك الجهة السحابي"),
)


def provider_choices(managed_allowed: bool) -> tuple:
    """خيارات القائمة الظاهرة: «معين المُدار» لا يظهر إلا لكودٍ مُدار."""
    if managed_allowed:
        return PROVIDER_CHOICES
    return tuple(c for c in PROVIDER_CHOICES if c[0] != "maeen_managed")


def build_provider(name: str, model: str = "", base_url: str = "",
                   api_key_env: str = "", api_key: str = "",
                   workspace_id: str = "", *, api_version: str = "",
                   vision: bool = False) -> LLMProvider:
    if name == "anthropic":
        return AnthropicProvider(model=model, base_url=base_url,
                                 api_key_env=api_key_env or "ANTHROPIC_API_KEY",
                                 api_key=api_key, workspace_id=workspace_id)
    if name == "maeen_managed":
        return MaeenManagedProvider()
    if name == "ollama":
        return OllamaProvider(model=model or "qwen2.5:7b-instruct",
                              host=base_url or "http://127.0.0.1:11434")
    if name in ("openai", "openai_compatible"):
        # الافتراضي gpt-4o-mini لخادم OpenAI وحده: إرساله إلى Gemini أو غيره
        # يعطي «نموذج غير موجود» بدل «اكتب اسم النموذج».
        openai_host = not base_url or "api.openai.com" in base_url
        return OpenAICompatibleProvider(
            model=model or ("gpt-4o-mini" if openai_host else ""),
            base_url=base_url or "https://api.openai.com/v1",
            api_key_env=api_key_env or "OPENAI_API_KEY",
            api_key=api_key, vision=vision)
    if name == "azure_openai":
        return AzureOpenAIProvider(
            endpoint=base_url, deployment=model, api_version=api_version,
            api_key=api_key, api_key_env=api_key_env or "AZURE_OPENAI_API_KEY",
            vision=vision)
    raise RewriteUnavailableError(f"مزوّد غير معروف: {name}")


class AnthropicProvider(LLMProvider):
    """واجهة Claude الرسمية (Messages API).

    شكل الطلب يختلف عن OpenAI: الترويسة ``x-api-key`` لا ``Authorization``،
    و ``system`` حقل مستقل لا رسالة في القائمة، والرد في ``content[0].text``.
    لذلك لا يصلح استخدام المزوّد المتوافق مع OpenAI معه.

    ⚠ سحابي: نص التفريغ ونص الشاشة المقروء محليًا يُرسلان إلى خوادم
    Anthropic. الصور والصوت والفيديو لا تُرسل إطلاقًا — طلبٌ يحمل
    صورة يُرفض قبل الإرسال (``reject_cloud_images``).
    """

    API_VERSION = "2023-06-01"
    DEFAULT_MODEL = "claude-sonnet-5"
    supports_vision = True

    info = ProviderInfo(
        name="anthropic", label_ar="معالجة بالذكاء الاصطناعي بمفتاحك", is_local=False,
        privacy_note="⚠ يُرسل نص التفريغ ونص الشاشة المقروء محليًا إلى "
                     "خدمة المعالجة بالذكاء الاصطناعي. الصور والصوت والفيديو لا تُرسل.")

    WORKSPACE_ENV = "ANTHROPIC_WORKSPACE_ID"

    # وسائط اختيارية قد ترفضها نماذج أحدث. تُرسَل فقط عند الطلب، وتُسقَط
    # تلقائيًا وتُعاد المحاولة إن رفضتها الخدمة.
    OPTIONAL_PARAMS = ("temperature", "top_p", "top_k")

    def __init__(self, model: str = "", base_url: str = "",
                 api_key_env: str = "ANTHROPIC_API_KEY",
                 api_key: str = "", workspace_id: str = "",
                 temperature: Optional[float] = None) -> None:
        self.model = model or self.DEFAULT_MODEL
        self.base_url = (base_url or "https://api.anthropic.com").rstrip("/")
        self.api_key_env = api_key_env or "ANTHROPIC_API_KEY"
        self._explicit_key = api_key.strip()
        self._workspace_id = workspace_id.strip()
        # الافتراضي: لا نرسل temperature إطلاقًا.
        # النماذج الأحدث (claude-sonnet-5 وما بعده) ترفضها بـ 400
        # «`temperature` is deprecated for this model». وقيمتها
        # الافتراضية لدى الخدمة مناسبة لمهمة التحرير أصلًا.
        self.temperature = temperature

    @property
    def workspace_id(self) -> str:
        """معرّف مساحة العمل — إلزامي للمفاتيح المرتبطة بهوية.

        مفاتيح Anthropic نوعان: مفتاح مساحة عمل يعمل مباشرةً، ومفتاح
        مرتبط بهوية (identity-linked) يرفض الطلب بـ 400 ما لم تُرسل معه
        ترويسة ``anthropic-workspace-id``.
        """
        return self._workspace_id or os.environ.get(self.WORKSPACE_ENV, "")

    @property
    def api_key(self) -> Optional[str]:
        """المفتاح من الإعداد أولًا ثم من متغيّر البيئة.

        تقديم الإعداد يجنّب أشهر التباس: ``setx`` لا يؤثر على البرامج
        المفتوحة، فيضبط المستخدم المفتاح ويظل يرى «غير مهيّأ».
        """
        return self._explicit_key or _env_api_key(self.api_key_env)

    def is_available(self) -> bool:
        """وجود المفتاح فقط — لا يُستهلك رصيد ولا يُرسل نص."""
        return bool(self.api_key)

    def complete(self, system_prompt: str, user_prompt: UserPrompt,
                 max_tokens: int = 2048, timeout: int = 180) -> str:
        reject_cloud_images(self.info, user_prompt)
        if not self.api_key:
            raise RewriteUnavailableError(self._missing_key_message())

        body: dict = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system_prompt,          # حقل مستقل، لا رسالة
            "messages": [{"role": "user",
                          "content": self._user_content(user_prompt)}],
        }
        if self.temperature is not None:
            body["temperature"] = self.temperature

        headers = {
            "content-type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": self.API_VERSION,
        }
        if self.workspace_id:
            headers["anthropic-workspace-id"] = self.workspace_id
        headers.update(self._extra_headers(headers))

        try:
            data = self._post(body, headers, timeout)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:400]
            custom = self._translate_http_error(exc.code, detail)
            if custom is not None:
                raise custom from exc

            # وسيط مهمَل: أسقطه وأعد المحاولة مرة واحدة بدل الفشل.
            # يجعل المحرّك يعمل مع النماذج الحالية والقديمة معًا دون
            # أن يضطر المستخدم لتعديل إعداد.
            dropped = [p for p in self.OPTIONAL_PARAMS
                       if p in body and f"`{p}`" in detail]
            if exc.code == 400 and dropped and "deprecated" in detail.lower():
                for name in dropped:
                    body.pop(name, None)
                logger.info(
                    f"أسقطنا وسائط مهمَلة ({', '.join(dropped)}) وأعدنا المحاولة.")
                try:
                    data = self._post(body, headers, timeout)
                    return self._extract_text(data)
                except urllib.error.HTTPError as retry_exc:
                    detail = retry_exc.read().decode("utf-8", "replace")[:400]
                    exc = retry_exc

            if exc.code == 400 and "credit balance" in detail.lower():
                # 1.22.1: كل دفعة تالية تُرفض بالسبب نفسه. كان يُعزل عند
                # حدود الدفعة فخرج مستندٌ خام بلا عناوين ولا ملخّصات
                # والمستخدم لا يعرف لماذا. الآن تتوقّف المهمّة برسالة،
                # والتفريغ واللقطات محفوظة للاستئناف بعد الشحن.
                raise ProviderBillingError(
                    "نفد رصيد حساب المعالجة بالذكاء الاصطناعي.\n\n"
                    "راجع حسابك لدى مزوّد المعالجة، ثم "
                    "اضغط «ابدأ المعالجة» على الملف نفسه: يُستأنف من الصياغة "
                    "ويُستعمل التفريغ واللقطات المحفوظة.") from exc
            if exc.code == 401:
                # مفاتيح Anthropic لها تاريخ انتهاء اختياري، ومفتاح
                # منتهٍ يرفض بنفس الرمز — فنذكر الاحتمالين. وكل دفعة تالية
                # تُرفض بالمفتاح نفسه، فتتوقّف المهمّة (1.22.1).
                raise FatalProviderError(
                    "رُفض مفتاح المعالجة (401).\n\n"
                    "الأسباب المحتملة:\n"
                    "  • المفتاح غير صحيح أو نُسخ ناقصًا\n"
                    "  • انتهت صلاحيته (تحقق من عمود Expires في Console)\n"
                    "  • أُلغي المفتاح\n\n"
                    "أنشئ مفتاحًا جديدًا وألصقه في حقل «مفتاح الوصول».") from exc
            if exc.code == 429:
                raise RewriteUnavailableError(
                    "تجاوزت حد الاستخدام للمعالجة بالذكاء الاصطناعي (429). "
                    "انتظر قليلًا أو استخدم النموذج المحلي.",
                    retryable=True) from exc
            if exc.code >= 500:
                raise RewriteUnavailableError(
                    f"عطل مؤقت في المعالجة بالذكاء الاصطناعي ({exc.code}).",
                    retryable=True) from exc
            if exc.code == 404:
                raise RewriteUnavailableError(
                    "النموذج المختار غير متاح لحسابك (404). "
                    "غيّر النموذج من الإعدادات.") from exc
            if exc.code == 400 and "workspace" in detail.lower():
                # مفتاح مرتبط بهوية: يحتاج معرّف مساحة العمل صراحةً
                raise RewriteUnavailableError(
                    "مفتاحك مرتبط بهوية (identity-linked)، ويحتاج معرّف "
                    "مساحة العمل.\n\n"
                    "افتح لوحة حسابك لدى مزوّد المعالجة ← Settings ← Workspaces، وانسخ "
                    "معرّف مساحة العمل، وألصقه في حقل "
                    "«معرّف مساحة العمل».\n\n"
                    "أو أنشئ مفتاحًا تابعًا لمساحة عمل محددة بدل مفتاح "
                    "الهوية، فلا يحتاج المعرّف.") from exc
            raise RewriteUnavailableError(
                f"رُفض طلب المعالجة ({exc.code}).\n\n"
                f"{_friendly_error(detail)}") from exc
        except urllib.error.URLError as exc:
            raise _connection_error(
                self.info.label_ar, exc,
                "تعذر الاتصال بخدمة المعالجة بالذكاء الاصطناعي: "
                + re.sub(r"https?://\S+", "[الخادم]", str(exc))) from exc
        except _NO_RESPONSE_ERRORS as exc:
            raise _no_response_error(self.info.label_ar, timeout, exc) from exc

        return self._extract_text(data)

    # ------------------------------------------------------------------
    # خطّافات للمزوّد المُدار (``MaeenManagedProvider``): الأصل لا يغيّر سلوكه.
    def _missing_key_message(self) -> str:
        return ("مفتاح المعالجة غير مضبوط. ألصقه في حقل «مفتاح الوصول» "
                "في الإعدادات ثم اضغط «اختبار وحفظ».")

    def _extra_headers(self, headers: dict | None = None) -> dict:
        return {}

    def _on_response_headers(self, headers) -> None:
        return None

    def _translate_http_error(self, code: int, detail: str):
        return None

    # ------------------------------------------------------------------
    def _post(self, body: dict, headers: dict, timeout: int) -> dict:
        # بلا ترويسة User-Agent يرسل urllib «Python-urllib/3.x»، وحمايةُ Cloudflare
        # على الخادم تردّ حينها بـ«error code: 1010» (توقيع متصفّح محظور) على
        # بعض الشبكات وحدها — رُصد على جهاز مدرسة يعمل عليه التفعيل ولا تعمل الصياغة.
        if not any(k.lower() == "user-agent" for k in headers):
            from version import APP_VERSION

            headers = {**headers, "user-agent": f"VideoToArabicWord/{APP_VERSION}"}
        request = urllib.request.Request(
            f"{self.base_url}/v1/messages",
            data=json.dumps(body).encode("utf-8"), headers=headers)
        require_secure_endpoint(self.base_url)
        check_egress_gate()
        recorded = False
        try:
            with _safe_urlopen(request, timeout) as response:
                record_egress(self.info.name, True, images=_body_images(body))
                recorded = True
                self._on_response_headers(getattr(response, "headers", None) or {})
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            # ردٌّ بخطأ يعني أن الطلب وصل — النصّ غادر ولو رُفض.
            record_egress(self.info.name, True, f"HTTP {exc.code}",
                          images=_body_images(body))
            raise
        except urllib.error.URLError as exc:
            record_egress(self.info.name, False, str(exc))
            raise
        except _NO_RESPONSE_ERRORS as exc:
            # 1.22.4: مهلة القراءة ليست ``URLError``. الطلب أُرسل كاملًا ⇒ النصّ
            # غادر الجهاز، ويُسجَّل كذلك ولو لم يصل ردّ.
            if _tls_fatal_code(exc) and not recorded:
                # المصافحة فشلت قبل أي إرسال — لا يُسجَّل «أُرسل».
                record_egress(self.info.name, False, str(exc))
            elif not recorded:
                record_egress(self.info.name, True,
                              f"بلا ردّ: {type(exc).__name__}",
                              images=_body_images(body))
            raise

    @staticmethod
    def _user_content(user_prompt):
        if not _is_parts(user_prompt):
            return user_prompt
        content = []
        for part in user_prompt:
            if part.get("type") == "image":
                content.append({"type": "image", "source": {
                    "type": "base64",
                    "media_type": part.get("media_type", "image/jpeg"),
                    "data": part["data"]}})
            else:
                content.append({"type": "text", "text": part.get("text", "")})
        return content

    @staticmethod
    def _extract_text(data: dict) -> str:
        text = "".join(block.get("text", "") for block in data.get("content", [])
                       if block.get("type") == "text")
        if data.get("stop_reason") == "max_tokens":
            # JSON مقطوع في منتصفه لا يُحلَّل — انظر ``ResponseTruncatedError``.
            limit = (data.get("usage") or {}).get("output_tokens", "?")
            raise ResponseTruncatedError(
                f"قُطع ردّ المعالجة عند سقف الرموز ({limit} رمزًا).", partial=text)
        return text


#: آخر رصيد معلوم (دقائق) وزمن التقاطه **وكود صاحبه** — تقرؤه الواجهة
#: دون اتصال إضافي. بلا هوية الكود كان رصيد كودٍ سابق يُعرض على كود
#: جديد بعد التبديل حتى تصل قراءته (بند 45).
_managed_credit: dict = {}


def managed_credit_state(code: str | None = None) -> dict:
    """``{"minutes": float, "at": epoch, "code": str}`` أو ``{}``.

    بتمرير ``code`` لا تُعاد إلا قراءة ذلك الكود بعينه؛ قراءة كود آخر
    كأنها غير موجودة، فلا تُطبَّق على الكود الحالي.
    """
    state = dict(_managed_credit)
    if code is not None and state.get("code") != str(code).strip().upper():
        return {}
    return state


class MaeenManagedProvider(AnthropicProvider):
    """«معين المُدار»: Claude بلا مفتاح — الدفع برصيد دقائق عند المزوّد.

    التفريغ واللقطات تجري على الجهاز كما هي. ما يتغيّر أن نداء Claude يمرّ
    عبر خادم التفعيل نفسه ويحمل **كود التفعيل** بدل المفتاح ومعه معرّف
    الجهاز. الخادم يتحقق من الكود والجهاز والرصيد، ويفرض النموذج، ثم
    يمرّر الطلب بمفتاحه ويخصم الاستهلاك الفعلي. لا يحفظ المحتوى.

    ``model`` و``api_key`` و``workspace_id`` من الإعداد تُتجاهل عمدًا: لا
    مفتاح عند العميل، والنموذج يقرّره الخادم.
    """

    info = ProviderInfo(
        name="maeen_managed", label_ar="معين المُدار (بلا مفتاح)",
        is_local=False,
        privacy_note="⚠ يُرسل نص التفريغ ونص الشاشة المقروء محليًا إلى "
                     "خادم معين ثم إلى مزوّد المعالجة. الصور والصوت "
                     "والفيديو لا تُرسل.")

    #: 1.22.4 — الخادم يمنح النداء ميزانية 280 ثانية (``MANAGED_BUDGET_MS`` في
    #: ``server/worker.js``). مهلة العميل يجب أن تتجاوزها: كانت 180 ثانية
    #: والخادم ينتظر 290، فكان العميل يقطع أولًا — وانقطاعه يُلغي الطلب عند
    #: الخادم قبل التسوية، فيبقى المحجوز من الرصيد مخصومًا بلا ناتج.
    MIN_TIMEOUT_SECONDS = 320

    def complete(self, system_prompt: str, user_prompt: UserPrompt,
                 max_tokens: int = 2048, timeout: int = 180) -> str:
        return super().complete(
            system_prompt, user_prompt, max_tokens=max_tokens,
            timeout=max(int(timeout or 0), self.MIN_TIMEOUT_SECONDS))

    def __init__(self, *args, **kwargs) -> None:
        from licensing.client import server_url

        super().__init__(base_url="https://invalid.local")
        # الأصل يستبدل العنوان الفارغ بعنوان Anthropic — وهذا هنا تسريبٌ
        # للكود. فنضبطه بعد الإنشاء، وبلا خادم مضبوط لا مفتاح ولا إرسال.
        self.base_url = server_url()
        self.model = ""                    # يقرّره الخادم

    @property
    def workspace_id(self) -> str:         # لا معنى له عند الخادم المُدار
        return ""

    @property
    def api_key(self) -> Optional[str]:
        from licensing import app_gate

        if not self.base_url:
            return None
        return app_gate.current_code()

    def _missing_key_message(self) -> str:
        return ("لا يوجد كود فعّال من باقة «مُدار». فعّل الكود من نافذة "
                "التفعيل، أو اختر المعالجة بمفتاحك.")

    def _extra_headers(self, headers: dict | None = None) -> dict:
        import uuid

        from licensing import app_gate

        # هوية صاحب هذا الطلب هي الكود المُرسَل فعلًا في الترويسات،
        # تُثبَّت عند الإرسال لا عند وصول الرد: تبديل الكود أثناء
        # نداء طويل لا ينسب رصيد القديم للجديد.
        sent = (headers or {}).get("x-api-key") or self.api_key or ""
        _REQUEST_CODE.set(str(sent).strip().upper())
        return {"x-device": app_gate.device_id(),
                "x-maeen-idempotency-key":
                    _IDEMPOTENCY_KEY.get() or uuid.uuid4().hex}

    def _on_response_headers(self, headers) -> None:
        """يلتقط الرصيد المتبقي الذي يرسله الخادم مع كل ردّ.

        قيمة شاذة (سالبة/NaN/فلكية) تُتجاهل ويبقى آخر رصيد معروف
        كما هو، لا يُستبدل برقم يكذب.
        """
        from licensing.client import format_credit_minutes, valid_credit_minutes

        minutes = valid_credit_minutes(
            headers.get("x-maeen-credit-minutes") if headers else None)
        code = _REQUEST_CODE.get()
        if minutes is None or not code:
            return
        _managed_credit.update(minutes=minutes, at=time.time(), code=code)
        logger.info(f"الرصيد المتبقي: {format_credit_minutes(minutes)} دقيقة")

    def _translate_http_error(self, code: int, detail: str):
        # رسائل الخادم عربية ومفهومة (نفد الرصيد، الجهاز، الإلغاء…).
        # 400 يبقى للمعالجة العامة. الرصيد (402) لا يُعاد بلا شحن.
        if code == 400:
            return None
        if code == 409:
            # مفتاح منع تكرار اكتمل وخُصم (أو انقطع بعد حجز تقديره):
            # لا خصم إضافي الآن، والنتيجة لا تُحفظ على الخادم.
            return DuplicateChargeError(_friendly_error(detail))
        if code == 402:
            # الخطة المجانية: النفاد لا يوقف المهمة عند الواجهة؛ الرسالة
            # تدعو للمتابعة بالمعالجة المحلية حتى تاريخ التجديد.
            return CreditExhaustedError(_friendly_error(detail))
        blocked = re.search(r"error code:\s*(1\d{3})", detail or "")
        if blocked:
            return FatalProviderError(
                f"حجبت حمايةُ الشبكة الطلب (رمز {blocked.group(1)}) قبل أن يصل إلى "
                "خدمة معين. جرّب شبكة أخرى (مثل هاتفك كنقطة اتصال)، وإن تكرّر "
                "فأخبر المزوّد.\n(لم يُستهلك شيء من رصيدك.)")
        if code in (401, 403, 404) or "غير مهيّأة" in detail:
            return FatalProviderError(
                _friendly_error(detail) + "\n(لم يُستهلك شيء من رصيدك.)")
        if code >= 400:
            return RewriteUnavailableError(
                _friendly_error(detail),
                retryable=code == 429 or code >= 500)
        return None


def provider_from_settings(settings) -> "LLMProvider":
    """المزوّد من قسم إعداد (rewrite أو study) — نقطة واحدة بدل ثلاث نسخ.

    كانت ``core/pipeline`` تبني المزوّد من الحقول الستّة نفسها في ثلاثة
    مواضع؛ حقلٌ يُضاف لأحدها (``workspace_id`` مثلًا) يُنسى في الآخرَين.
    """
    return build_provider(
        settings.provider, model=settings.model,
        base_url=settings.base_url, api_key_env=settings.api_key_env,
        api_key=settings.api_key, workspace_id=getattr(settings, "workspace_id", ""),
        api_version=getattr(settings, "api_version", ""),
        # D-336 fail-closed عند حدود البناء أيضًا: حالة مفعّلة في الذاكرة
        # أو ملف قديم بلا تأكيد صريح لا تفتح قراءة الصور.
        vision=bool(getattr(settings, "model_supports_images", False)
                    and getattr(settings,
                                "model_supports_images_confirmed", False)))
