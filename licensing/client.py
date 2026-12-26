"""الاتصال بخادم التفعيل — ``urllib`` وحدها، بلا تبعية جديدة.

الخادم هو مصدر **الوقت** و**الإلغاء**: عقدٌ صالح التوقيع لكنه مُلغى
لا يُجدَّد، وساعة الجهاز لا تُصدَّق في تحديد الانتهاء.
"""
from __future__ import annotations

import json
import math
import re
import urllib.error
import urllib.request

#: يُضبط عند النشر (``licensing/server_url.py`` أو متغيّر بيئة).
DEFAULT_TIMEOUT = 15

#: سقف سلامة لرقم رصيد وارد: أكبر باقة 1800 دقيقة والشحن الإداري الواحد
#: ≤100000، فما فوق هذا بمراحل ردٌّ فاسد لا رصيد حقيقي.
MAX_CREDIT_MINUTES = 10_000_000.0


def valid_credit_minutes(value) -> float | None:
    """دقائق رصيد صالحة للعرض/الحفظ، أو ``None`` لأي قيمة شاذة.

    يرفض السالب وNaN واللانهاية و``bool`` والنص غير الرقمي والقيم
    الفلكية. كان ``float(info.get(...) or 0)`` يحوّل الرد الفاسد إلى
    «نفد رصيدك» كذبًا، و``:g`` يعرض ``nan``/صيغة علمية كما هي.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    try:
        minutes = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(minutes) or minutes < 0 or minutes > MAX_CREDIT_MINUTES:
        return None
    return minutes


def format_credit_minutes(value) -> str:
    """نصّ دقائق صادق: تقريب **للأسفل** لمنزلتين، فلا يضخّم متبقيًا
    (29.999 لا تصير 30) ولا يخفي بقاء رصيد صغير (0.004 ليست صفرًا).
    القيمة الشاذة «غير معروف» لا صفر مختلق."""
    minutes = valid_credit_minutes(value)
    if minutes is None:
        return "غير معروف"
    if minutes == 0:
        return "0"
    floored = math.floor(minutes * 100) / 100
    if floored == 0:
        return "أقل من 0.01"
    return f"{floored:.2f}".rstrip("0").rstrip(".")


class ActivationError(RuntimeError):
    """رسالةٌ صالحةٌ للعرض على المستخدم كما هي."""

    def __init__(self, message: str, offline: bool = False) -> None:
        super().__init__(message)
        self.offline = offline


def _hint_path():
    import os
    from pathlib import Path

    base = os.environ.get("APPDATA") or os.path.join(
        os.path.expanduser("~"), ".config")
    return Path(base) / "VideoToArabicWord" / "server_hint.json"


_ALLOWED_SERVER_HOSTS = {"vtaw-license.mfathyy.workers.dev",
                         "license.getmaeen.com", "getmaeen.com"}


def _clean_url(value) -> str:
    """عنوان خادم معين فقط: تلميح مزوّر لا يحوّل الكود أو المحتوى المُدار."""
    from urllib.parse import urlsplit
    value = str(value or "").strip().rstrip("/")
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if parts.username or parts.password:
        return ""
    import sys
    if (host in ("localhost", "127.0.0.1", "::1")
            and not getattr(sys, "frozen", False)):
        return value          # خادم تطوير/اختبار محلي فقط
    if parts.scheme != "https":
        return ""
    if host in _ALLOWED_SERVER_HOSTS or host.endswith(".getmaeen.com"):
        return value
    return ""


def _cached_hints() -> list:
    try:
        data = json.loads(_hint_path().read_text(encoding="utf-8"))
        return [u for u in (_clean_url(x) for x in data.get("servers", [])) if u]
    except Exception:                                  # noqa: BLE001
        return []


def remember_servers(servers) -> None:
    """يحفظ عناوين يرسلها الخادم نفسه، فينتقل العميل إلى عنوان جديد بلا تحديث.

    العنوان لا يُعرض للمستخدم أبدًا؛ والعقد موقَّع فلا يمكن لعنوانٍ مزيَّف
    أن يمنح ترخيصًا.
    """
    try:
        urls = [u for u in (_clean_url(x) for x in (servers or [])) if u][:4]
        if not urls:
            return
        path = _hint_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"servers": urls}), encoding="utf-8")
    except Exception:                                  # noqa: BLE001
        pass


def server_urls() -> list:
    """كل العناوين بالترتيب: بيئة التطوير، فما أرسله الخادم، فالمضمَّن."""
    import os
    import sys

    from licensing import keys
    # تجاوز البيئة للتطوير من المصدر فقط، وكل عنوان https حصرًا:
    # الكود وبصمة الجهاز والإحصاءات لا تخرج بلا تشفير لأي وجهة.
    env_url = ("" if getattr(sys, "frozen", False)
               else os.environ.get("VTAW_LICENSE_SERVER"))
    ordered = [env_url, *_cached_hints(),
               keys.SERVER_URL, *getattr(keys, "FALLBACK_URLS", ())]
    result: list = []
    for item in ordered:
        url = _clean_url(item)
        if url and url not in result:
            result.append(url)
    return result


def server_url() -> str:
    urls = server_urls()
    return urls[0] if urls else ""


_URL_RE = re.compile(r"https?://\S+")


class _NoCrossHostRedirect(urllib.request.HTTPRedirectHandler):
    """تحويل لوجهة أخرى لا يحمل الكود/المفتاح معه — يُرفض صراحة."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        from urllib.parse import urlsplit
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        loopback = new.hostname in ("localhost", "127.0.0.1", "::1")
        if new.hostname != old.hostname or (
                new.scheme != "https" and not loopback):
            raise ActivationError(
                "رفض الخادم تحويل الطلب إلى وجهة أخرى.", offline=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _urlopen(request, timeout):
    opener = urllib.request.build_opener(_NoCrossHostRedirect())
    return opener.open(request, timeout=timeout)


def _scrub(text) -> str:
    """لا يظهر عنوان الخادم في أي رسالة تصل المستخدم."""
    return _URL_RE.sub("[الخادم]", str(text))


def _network_error(exc) -> str:
    return "تعذّر الاتصال بخادم التفعيل — تحقّق من الإنترنت ثم أعد المحاولة."


def _post(path: str, payload: dict, timeout: int = DEFAULT_TIMEOUT,
          expect: str = "lease") -> dict:
    bases = server_urls()
    if not bases:
        raise ActivationError(
            "لا خادم تفعيل مضبوط في هذه النسخة — استعمل التفعيل بلا إنترنت.")
    last: ActivationError = ActivationError("تعذّر الاتصال بخادم التفعيل.", offline=True)
    for base in bases:
        try:
            body = _post_one(base, path, payload, timeout, expect)
        except ActivationError as exc:
            if not exc.offline:
                raise                       # رفضٌ مفهوم من الخادم: لا فائدة من بديل
            last = exc
            continue
        remember_servers(body.get("servers"))
        return body
    raise last


def _post_one(base: str, path: str, payload: dict, timeout: int,
              expect: str = "lease") -> dict:
    request = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"content-type": "application/json",
                 # بلا هذا يُرسل urllib ترويسةً قد توقفها حماية الروبوتات
                 # فيعود 403 من الحافة لا من الخادم — رفضٌ بلا رسالة.
                 "user-agent": f"VideoToArabicWord/{payload.get('app_version') or '?'}",
                 "accept": "application/json"}, method="POST")
    try:
        with _urlopen(request, timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:              # ردّ الخادم برفضٍ مفهوم
        raw = b""
        try:
            raw = exc.read()
        except Exception:                              # noqa: BLE001
            pass
        detail = None
        try:
            detail = json.loads(raw.decode("utf-8")).get("error")
        except Exception:                              # noqa: BLE001
            # ليس ردّنا: صفحة حجبٍ من الحافة غالبًا. اعرض طرفًا منها
            # بدل «رفض الخادم» المجرّدة التي لا تُشخّص شيئًا.
            text = re.sub(r"<[^>]+>", " ", raw.decode("utf-8", "replace"))
            text = " ".join(text.split())[:160]
            if text:
                detail = f"رفض الخادم الطلب ({exc.code}): {text}"
        raise ActivationError(_scrub(detail or f"رفض الخادم الطلب ({exc.code}).")) from exc
    except Exception as exc:                           # noqa: BLE001 — شبكة
        raise ActivationError(_network_error(exc), offline=True) from exc
    if not body.get(expect):
        raise ActivationError(_scrub(body.get("error") or "ردٌّ غير مفهوم من الخادم."))
    return body


def _get(path: str, code: str, device: str, timeout: int) -> dict:
    bases = server_urls()
    if not bases:
        raise ActivationError("لا خادم مضبوط في هذه النسخة.")
    last = ActivationError("تعذّر الاتصال بالخادم.", offline=True)
    for base in bases:
        request = urllib.request.Request(
            f"{base}{path}",
            headers={"x-api-key": code.strip().upper(), "x-device": device,
                     "user-agent": "VideoToArabicWord/balance",
                     "accept": "application/json"}, method="GET")
        try:
            with _urlopen(request, timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            message = ""
            try:
                payload = json.loads(exc.read().decode("utf-8"))
                error = payload.get("error")
                message = error.get("message") if isinstance(error, dict) else str(error or "")
            except Exception:                          # noqa: BLE001
                pass
            raise ActivationError(
                _scrub(message or f"رفض الخادم الطلب ({exc.code}).")) from exc
        except Exception as exc:                       # noqa: BLE001
            last = ActivationError(_network_error(exc), offline=True)
    raise last


#: إعادة آلية موثقة (D-214): فشل شبكي عابر أول محاولة تفعيل/قراءة
#: رصيد كان يصل للمستخدم فورًا. 3 محاولات بانتظار قصير متصاعد،
#: والرفض المفهوم من الخادم (غير offline) لا يُعاد أبدًا.
RETRY_DELAYS = (0.5, 1.5)


def _with_retry(operation):
    """ينفّذ ``operation`` معيدًا الفشل الشبكي (offline) وحده."""
    import time

    last = None
    for _attempt, delay in enumerate((0.0, *RETRY_DELAYS)):
        if delay:
            time.sleep(delay)
        try:
            return operation()
        except ActivationError as exc:
            if not exc.offline:
                raise
            last = exc
    raise last


def managed_balance(code: str, device: str,
                    timeout: int = DEFAULT_TIMEOUT) -> dict:
    """رصيد كودٍ من باقة «مُدار» (دقائق) دون استهلاك. للعرض في الواجهة.

    ردٌّ بلا ``credit_minutes`` صالح (سالب/NaN/ناقص) فشل قراءة صريح،
    لا صفر: الصفر يعني «نفد» ويوقف المعالجة، فلا يُختلق من رد فاسد.
    الفشل الشبكي يُعاد آليًا (D-214) قبل إعلانه غير معروف.
    """
    def _read():
        info = _get("/managed/balance", code, device, timeout)
        minutes = valid_credit_minutes(
            info.get("credit_minutes") if isinstance(info, dict) else None)
        if minutes is None:
            raise ActivationError(
                "ردّ الخادم عن الرصيد غير مفهوم — أعد المحاولة.",
                offline=True)
        return {**info, "credit_minutes": minutes}

    return _with_retry(_read)


def managed_usage(code: str, device: str,
                  timeout: int = DEFAULT_TIMEOUT) -> dict:
    """سجل استهلاك الكود (آخر العمليات) — للعميل نفسه فقط."""
    info = _get("/managed/usage", code, device, timeout)
    if isinstance(info, dict) and "credit_minutes" in info:
        minutes = valid_credit_minutes(info.get("credit_minutes"))
        if minutes is None:
            raise ActivationError(
                "ردّ الخادم عن سجل الاستهلاك غير مفهوم — أعد المحاولة.",
                offline=True)
        info = {**info, "credit_minutes": minutes}
    return info


def _binding(code: str, device: str, app_version: str, previous: str) -> dict:
    payload = {"code": code.strip().upper(), "device": device,
               "app_version": app_version}
    if previous and previous != device:
        # 1.22.7: بصمة هذا الجهاز السابقة. الخادم يستبدلها بالحالية إن كانت
        # مربوطة بالكود — فلا يُعدّ الجهاز نفسه جهازًا ثانيًا.
        payload["previous"] = previous
    return payload


def activate(code: str, device: str, app_version: str = "",
             previous: str = "") -> str:
    """يُفعّل كودًا ويعيد نصّ العقد الموقَّع.

    إعادة آلية عند فشل شبكي عابر (D-214) بنفس بصمة الجهاز — إعادة
    تفعيل الجهاز نفسه لا تستهلك خانة جهاز جديدة. رفض الخادم
    المفهوم لا يُعاد.
    """
    return _with_retry(lambda: _post(
        "/activate", _binding(code, device, app_version, previous))["lease"])


def recheck(code: str, device: str, app_version: str = "",
            previous: str = "") -> str:
    """يجدّد عقدًا قائمًا — يفشل إن أُلغي الكود. فشل شبكي يُعاد آليًا."""
    return _with_retry(lambda: _post(
        "/recheck", _binding(code, device, app_version, previous))["lease"])


def report_usage(code: str, device: str, stats: dict, app_version: str = "",
                 timeout: int = 8) -> None:
    """يرسل أعداد الاستخدام المجمّعة (``core.stats.to_payload``) لمسؤول الترخيص."""
    _post("/stats", {"code": code.strip().upper(), "device": device,
                     "app_version": app_version, "stats": stats},
          timeout=timeout, expect="ok")
