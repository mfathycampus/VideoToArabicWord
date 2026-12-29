"""التحديث التلقائي عند فتح البرنامج — بقرار محمد (2026-12-20).

عند الإقلاع يُسأل GitHub عن أحدث إصدار منشور؛ إن كان أحدث من الحالي
نُزِّل المثبِّت بالاسم الثابت وثُبِّت تلقائيًا مع إشعار المستخدم، بلا
زر تحقق يدوي. هذا يستبدل سياسة «بطلب المستخدم وحده» السابقة.

الأمان والحدود:

* لا يُقبل إلا أصلٌ اسمه الثابت ``VideoToArabicWord-setup.exe`` ورابطه
  على ``github.com`` داخل مستودعنا ووسم الإصدار نفسه؛ والتحويلات أثناء
  التنزيل لا تخرج عن نطاقات GitHub الرسمية.
* الحجم وبصمة SHA-256 (إن نشرها GitHub في ``digest``) يُتحقق منهما،
  والملف يجب أن يبدأ بتوقيع MZ التنفيذي.
* التنزيل الجزئي (``.part``) مربوط بملف جانبي فيه الإصدار والحجم
  والبصمة والرابط؛ جزئيٌّ من إصدار آخر — ولو تساوى حجمه تمامًا
  وغابت البصمة — لا يُستأنف ولا يُثبَّت، بل يُحذف ويُنزَّل من جديد.
* مقارنة النسخ رقمية صارمة: لا تثبيت إلا لأحدث فعلًا، ومحاولة تثبيت
  النسخة نفسها لا تتكرر تلقائيًا (منع حلقة تحديث إن فشل التثبيت).
* فشل الشبكة أو التنزيل لا يعطّل الفتح ولا يرفع استثناءً للواجهة.
* الطلب مجهول: لا معرّف جهاز ولا بيانات مستخدم.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from utils.heartbeat import heartbeat_action
from utils.logger import logger
from version import APP_VERSION

REPO = "mfathycampus/VideoToArabicWord"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
INSTALLER_NAME = "VideoToArabicWord-setup.exe"
_ALLOWED_DOWNLOAD_HOSTS = {
    "github.com", "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}

#: ثوانٍ. قصيرٌ عمدًا: المستخدم ضغط زرًّا وينتظر، وجهازٌ بلا إنترنت
#: يجب أن يقول ذلك سريعًا لا أن يجمّد الواجهة.
DEFAULT_TIMEOUT = 6.0

_NUMBER = re.compile(r"\d+")


def parse_version(text: str) -> tuple[int, ...]:
    """‏``v1.5.0`` و ``1.5.0`` و ``1.5.0-beta`` كلها ← ``(1, 5, 0)``.

    المقارنة النصّية المباشرة كانت ستقول إن ``1.10.0`` أقدم من
    ``1.9.0`` — وهو عطلٌ لا يظهر إلا بعد عشرة إصدارات ثانوية، أي حين
    لا يعود أحد يذكر هذا السطر.
    """
    parts = tuple(int(n) for n in _NUMBER.findall(text or ""))
    return parts or (0,)


def is_newer(latest: str, current: str) -> bool:
    """هل ``latest`` أحدث فعلًا من ``current``؟"""
    a, b = parse_version(latest), parse_version(current)
    width = max(len(a), len(b))
    a += (0,) * (width - len(a))
    b += (0,) * (width - len(b))
    return a > b


@dataclass(frozen=True)
class UpdateCheck:
    """نتيجة فحصٍ واحد. الفشل قيمةٌ لا استثناء."""

    current: str
    latest: str = ""
    page_url: str = RELEASES_PAGE
    error: str = ""
    installer_url: str = ""
    installer_size: int = 0
    installer_digest: str = ""

    @property
    def available(self) -> bool:
        return bool(self.latest) and is_newer(self.latest, self.current)

    @property
    def message(self) -> str:
        """نصٌّ جاهز للعرض — الواجهة لا تصوغ الرسائل بنفسها."""
        if self.error:
            return self.error
        if not self.latest:
            return "لم يُعثر على أي إصدار منشور بعد."
        if self.available:
            return (f"صدر الإصدار {self.latest} — وأنت على {self.current}.\n\n"
                    "التحديث تثبيتٌ فوق القديم: إعداداتك والنماذج "
                    "المنزَّلة تبقى كما هي.")
        return f"أنت على أحدث إصدار ({self.current})."


@heartbeat_action('update')
def check_for_update(current: str = APP_VERSION,
                     timeout: float = DEFAULT_TIMEOUT,
                     opener=None) -> UpdateCheck:
    """يسأل GitHub عن أحدث إصدار منشور. لا يرفع استثناءً أبدًا.

    ``opener`` موجود للاختبار وحده — حقنُه أرخص من تشغيل خادم، ويمنع
    اختبارًا يعتمد على الشبكة فيخضرّ أو يحمرّ بحسب حالها لا بحسب
    الشيفرة.
    """
    fetch = opener or urllib.request.urlopen
    request = urllib.request.Request(
        RELEASES_API,
        headers={
            "Accept": "application/vnd.github+json",
            # GitHub يردّ 403 على طلبٍ بلا هوية عميل. والاسم هنا اسم
            # البرنامج لا اسم المستخدم — لا شيء يخصّ الجهاز.
            "User-Agent": f"VideoToArabicWord/{current}",
        },
    )
    try:
        with fetch(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # مستودعٌ بلا إصدارات منشورة بعد — ليس عطلًا.
            return UpdateCheck(current=current)
        logger.info("فحص التحديث: ردّ %s من GitHub", exc.code)
        # ‏403 مع رصيدٍ منتهٍ يعني حدّ المعدّل لا عطلًا: طلبٌ بلا مفتاح
        # له ستّون طلبًا في الساعة **لكل عنوان IP**. ومدرسةٌ كاملة خلف
        # بوّابة واحدة تشترك في العنوان نفسه — فقد يستهلكه زميلٌ آخر.
        # ورسالة «تعذّر سؤال GitHub» هنا كانت ستدفع المعلّم إلى ظنّ أن
        # البرنامج معطوب.
        remaining = (exc.headers or {}).get("x-ratelimit-remaining")
        if exc.code == 403 and remaining == "0":
            return UpdateCheck(
                current=current,
                error="‏GitHub يحدّ من عدد الطلبات من شبكتك مؤقّتًا.\n\n"
                      "جرّب بعد ساعة، أو افتح صفحة الإصدارات في "
                      "المتصفّح مباشرة.")
        return UpdateCheck(
            current=current,
            error=f"تعذّر سؤال GitHub (ردّ {exc.code}). جرّب لاحقًا، "
                  "أو افتح صفحة الإصدارات في المتصفّح مباشرة.")
    except Exception as exc:  # شبكة، مهلة، JSON تالف — كلها سواء هنا
        logger.info("فحص التحديث تعذّر: %s", exc)
        return UpdateCheck(
            current=current,
            error="تعذّر الاتصال بالإنترنت للتحقّق من التحديثات.\n\n"
                  "هذا لا يؤثّر على عمل البرنامج إطلاقًا — "
                  "المعالجة كلها تجري على جهازك.")

    tag = str(payload.get("tag_name") or "").strip()
    page = _valid_page_url(str(payload.get("html_url") or "").strip())
    if not tag:
        return UpdateCheck(current=current, page_url=page)
    latest = tag.lstrip("vV")
    asset = _installer_asset(payload.get("assets"), tag)
    return UpdateCheck(
        current=current, latest=latest, page_url=page,
        installer_url=asset.get("url", ""),
        installer_size=asset.get("size", 0),
        installer_digest=asset.get("digest", ""))


def _valid_page_url(url: str) -> str:
    """صفحة الإصدار لا تُقبل إلا على github.com داخل مستودعنا."""
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return RELEASES_PAGE
    if (parsed.scheme == "https" and parsed.hostname == "github.com"
            and parsed.path.startswith(f"/{REPO}/releases/")):
        return url
    return RELEASES_PAGE


def _installer_asset(assets, tag: str) -> dict:
    """أصل المثبِّت بالاسم الثابت ورابط GitHub الرسمي لهذا الوسم وحده."""
    expected_path = f"/{REPO}/releases/download/{tag}/{INSTALLER_NAME}"
    for asset in assets or []:
        if not isinstance(asset, dict) or asset.get("name") != INSTALLER_NAME:
            continue
        url = str(asset.get("browser_download_url") or "").strip()
        parsed = urllib.parse.urlparse(url)
        if (parsed.scheme != "https" or parsed.hostname != "github.com"
                or urllib.parse.unquote(parsed.path) != expected_path):
            logger.info("رُفض رابط مثبِّت خارج GitHub الرسمي: %s", url[:120])
            return {}
        try:
            size = int(asset.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        digest = str(asset.get("digest") or "").strip().lower()
        if digest and not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            digest = ""
        return {"url": url, "size": size, "digest": digest}
    return {}


class UpdateError(RuntimeError):
    """تعذّر تنزيل المثبِّت أو التحقق منه — يُسجَّل ولا يعطّل البرنامج."""


def download_installer(check: UpdateCheck, dest_dir: Path,
                       opener=None, progress=None,
                       timeout: float = 120.0, attempts: int = 3,
                       _sleep=time.sleep) -> Path:
    """ينزّل المثبِّت الثابت ويتحقق من النطاق والحجم والبصمة والتوقيع.

    المثبِّت نحو 250MB: أي انقطاع شبكة عابر كان يحذف كل ما نُزِّل
    ويبدأ من الصفر في المحاولة التالية، فلا يكتمل التحديث أبدًا على
    اتصال متذبذب (حالة محمد 2026-12-24: «تعذّر التحديث التلقائي»
    وبقي على 1.30.2 رغم سلامة الإصدار على GitHub). الآن يُستأنف من
    حيث وقف (Range) داخل المحاولة وبين الفتحات، ولا يُحذف الجزئي
    إلا إن ثبت فساده بالحجم/البصمة/التوقيع.
    """
    if not check.available or not check.installer_url:
        raise UpdateError("لا مثبِّت صالحًا في أحدث إصدار.")
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / INSTALLER_NAME
    partial = dest_dir / (INSTALLER_NAME + ".part")
    meta = dest_dir / (INSTALLER_NAME + ".part.json")
    fetch = opener or urllib.request.urlopen

    def discard_partial() -> None:
        partial.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)

    # ربط الجزئي بهذا الإصدار بعينه: الاسم ثابت عبر الإصدارات، فجزئي
    # قديم بحجم يساوي الجديد تمامًا كان يمرّ للتحقق مباشرة، وإن غابت
    # بصمة GitHub اكتُفي بـMZ+حجم فيُثبَّت مثبِّت قديم/خاطئ. لا يُوثق
    # بالجزئي إلا بملف جانبي مطابق للإصدار والحجم والبصمة والرابط؛
    # ما عداه (ومنها جزئي ما قبل هذا الربط) يُحذف ويُنزَّل من جديد.
    binding = {"version": check.latest, "size": check.installer_size,
               "digest": check.installer_digest,
               "url": check.installer_url}
    if partial.exists():
        try:
            bound = json.loads(meta.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — لا ربط = لا ثقة بالجزئي
            bound = None
        if bound != binding or (check.installer_size
                                 and partial.stat().st_size
                                 > check.installer_size):
            discard_partial()
    try:
        meta.write_text(json.dumps(binding), encoding="utf-8")
    except OSError as exc:
        raise UpdateError(
            f"تعذّر ربط تنزيل التحديث بإصداره: {exc}") from exc
    last_error: Exception | None = None
    for attempt in range(max(1, attempts)):
        resume_from = partial.stat().st_size if partial.exists() else 0
        if check.installer_size and resume_from == check.installer_size:
            break  # اكتمل التنزيل في محاولة سابقة؛ للتحقق مباشرة
        headers = {"User-Agent": f"VideoToArabicWord/{check.current}"}
        if resume_from:
            headers["Range"] = f"bytes={resume_from}-"
        request = urllib.request.Request(check.installer_url,
                                         headers=headers)
        try:
            with fetch(request, timeout=timeout) as response:
                final_url = ""
                geturl = getattr(response, "geturl", None)
                if callable(geturl):
                    final_url = str(geturl() or "")
                if final_url:
                    parsed = urllib.parse.urlparse(final_url)
                    if (parsed.scheme != "https"
                            or parsed.hostname not in _ALLOWED_DOWNLOAD_HOSTS):
                        raise UpdateError(
                            "رُفض تحويل التنزيل إلى نطاق غير رسمي: "
                            f"{parsed.hostname}")
                status = int(getattr(response, "status", 200) or 200)
                append = bool(resume_from) and status == 206
                written = resume_from if append else 0
                with partial.open("ab" if append else "wb") as handle:
                    while True:
                        chunk = response.read(1024 * 256)
                        if not chunk:
                            break
                        handle.write(chunk)
                        written += len(chunk)
                        if progress and check.installer_size:
                            progress(min(100, int(
                                written * 100 / check.installer_size)))
            if check.installer_size and written < check.installer_size:
                raise ConnectionError(
                    f"انقطع التنزيل عند {written} من "
                    f"{check.installer_size} بايت")
            if check.installer_size and written > check.installer_size:
                discard_partial()
                raise UpdateError(
                    "حجم المثبِّت المنزَّل لا يطابق المنشور على GitHub.")
            break
        except UpdateError:
            raise
        except Exception as exc:  # شبكة/مهلة/قرص — يُستأنف لا يُحذف
            if getattr(exc, "code", None) == 416:
                discard_partial()  # نطاق لم يعد صالحًا
            last_error = exc
            logger.info("تنزيل التحديث انقطع (محاولة %s): %s",
                        attempt + 1, exc)
            if attempt + 1 < max(1, attempts):
                _sleep(2 * (attempt + 1))
    else:
        raise UpdateError(
            f"تعذّر تنزيل التحديث {check.latest}: {last_error} "
            "— سيُستأنف من حيث وقف عند الفتح التالي.")
    written = partial.stat().st_size if partial.exists() else 0
    if check.installer_size and written != check.installer_size:
        raise UpdateError(
            f"تعذّر تنزيل التحديث {check.latest}: اكتمل {written} من "
            f"{check.installer_size} بايت — سيُستأنف عند الفتح التالي.")
    digest = hashlib.sha256()
    with partial.open("rb") as reader:
        magic = reader.read(2)
        digest.update(magic)
        while True:
            chunk = reader.read(1024 * 256)
            if not chunk:
                break
            digest.update(chunk)
    if check.installer_digest and (
            "sha256:" + digest.hexdigest() != check.installer_digest):
        discard_partial()
        raise UpdateError("بصمة SHA-256 للمثبِّت لا تطابق المنشورة على GitHub.")
    if magic != b"MZ" or written < 1024 * 1024:
        discard_partial()
        raise UpdateError("الملف المنزَّل ليس مثبِّت Windows صالحًا.")
    os.replace(partial, target)
    meta.unlink(missing_ok=True)
    return target


#: محاولة تثبيت فشلت لا تُعاد فورًا (منع حلقة تحديث)، لكنها لا تُمنع
#: للأبد أيضًا: المنع الدائم كان يترك المستخدم على نسخة قديمة بصمت إن
#: فشل التثبيت مرة واحدة (2026-12-21). بعد يوم تُعاد المحاولة.
RETRY_AFTER_SECONDS = 24 * 60 * 60


def should_attempt(state_path: Path, latest: str,
                   now: float | None = None) -> bool:
    """منع حلقة التحديث دون حبس المستخدم على نسخة قديمة للأبد."""
    if update_suppressed(state_path, latest, now=now):
        return False
    state = _read_state(state_path)
    if str(state.get("attempted_version") or "") != latest:
        return True
    try:
        attempted_at = float(state.get("at") or 0)
    except (TypeError, ValueError):
        return True
    if attempted_at <= 0:
        return True
    return (time.time() if now is None else now) - attempted_at \
        >= RETRY_AFTER_SECONDS


def _read_state(state_path: Path) -> dict:
    try:
        state = json.loads(Path(state_path).read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except Exception:  # noqa: BLE001 — لا حالة = لم نحاول
        return {}


def _write_state(state_path: Path, **updates) -> None:
    """يحدّث حالة التحديث دون محو مفاتيحها الأخرى (محاولة/تأجيل/كتم)."""
    try:
        Path(state_path).parent.mkdir(parents=True, exist_ok=True)
        state = _read_state(state_path)
        state.update(updates)
        # كتابة ذرية: قراءة ممزقة أثناء الكتابة كانت تمحو الكتم.
        target = Path(state_path)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        logger.info("تعذّر تسجيل حالة التحديث: %s", exc)


def record_attempt(state_path: Path, latest: str) -> None:
    _write_state(state_path, attempted_version=latest, at=int(time.time()))


def dismiss_version(state_path: Path, latest: str) -> None:
    """«لا تذكّرني بهذا الإصدار» (Q22): يُكتم هذا الإصدار وحده،
    وإصدار أحدث منه يعود للظهور."""
    _write_state(state_path, dismissed_version=latest)


def remind_later(state_path: Path, latest: str,
                 hours: float = 24.0) -> None:
    """«لاحقًا» (Q22): تأجيل التذكير بهذا الإصدار مدة محددة."""
    _write_state(state_path, remind_version=latest,
                 remind_after=int(time.time() + hours * 3600))


def update_suppressed(state_path: Path, latest: str,
                      now: float | None = None) -> bool:
    """هل كتم المستخدم هذا الإصدار أو أجّله ولم يحن وقته؟"""
    state = _read_state(state_path)
    if str(state.get("dismissed_version") or "") == latest:
        return True
    if str(state.get("remind_version") or "") == latest:
        try:
            return (time.time() if now is None else now) < float(
                state.get("remind_after") or 0)
        except (TypeError, ValueError):
            return False
    return False


def launch_installer(installer: Path) -> None:
    """يشغّل مثبِّت Inno صامتًا؛ يغلق البرنامج الحالي ويعيد فتحه.

    ``/CLOSEAPPLICATIONS`` و``/RESTARTAPPLICATIONS`` عبر Restart Manager:
    المثبِّت لا يستطيع استبدال ملفات برنامج يعمل، وإعادة الفتح بلا تدخل.
    """
    if not sys.platform.startswith("win"):
        raise UpdateError("المثبِّت التلقائي لنسخة Windows وحدها.")
    subprocess.Popen(
        [str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
         "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
        close_fds=True,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def launch_installer_async(installer: Path, on_error=None):
    """يشغّل المثبّت خارج خيط الواجهة ويعيد الخيط فورًا.

    ``Popen`` لمثبّت 254MB على Windows قد يحجب المستدعي >10 ثوانٍ
    (فحص مضاد الفيروسات عند إنشاء العملية) — stack حي في
    ui-hang.log على جهاز معين 2026-12-28 و29: الواجهة كلها
    «لا تستجيب» أثناء التثبيت. التشغيل في خيط جانبي يبقي حلقة
    الأحداث حية؛ الخطأ يصل عبر ``on_error`` إن أُعطي.
    """
    import threading

    def _run() -> None:
        try:
            launch_installer(installer)
        except Exception as exc:                    # noqa: BLE001
            if on_error is not None:
                on_error(exc)

    thread = threading.Thread(
        target=_run, daemon=True, name="launch-installer")
    thread.start()
    return thread
