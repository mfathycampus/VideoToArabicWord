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
                       timeout: float = 120.0) -> Path:
    """ينزّل المثبِّت الثابت ويتحقق من النطاق والحجم والبصمة والتوقيع."""
    if not check.available or not check.installer_url:
        raise UpdateError("لا مثبِّت صالحًا في أحدث إصدار.")
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / INSTALLER_NAME
    partial = dest_dir / (INSTALLER_NAME + ".part")
    fetch = opener or urllib.request.urlopen
    request = urllib.request.Request(
        check.installer_url,
        headers={"User-Agent": f"VideoToArabicWord/{check.current}"})
    digest = hashlib.sha256()
    written = 0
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
                        f"رُفض تحويل التنزيل إلى نطاق غير رسمي: {parsed.hostname}")
            with partial.open("wb") as handle:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    handle.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
                    if progress and check.installer_size:
                        progress(min(100, int(written * 100
                                              / check.installer_size)))
    except UpdateError:
        partial.unlink(missing_ok=True)
        raise
    except Exception as exc:  # شبكة/مهلة/قرص — لا يعطّل الفتح
        partial.unlink(missing_ok=True)
        raise UpdateError(f"تعذّر تنزيل التحديث: {exc}") from exc
    if check.installer_size and written != check.installer_size:
        partial.unlink(missing_ok=True)
        raise UpdateError("حجم المثبِّت المنزَّل لا يطابق المنشور على GitHub.")
    if check.installer_digest and (
            "sha256:" + digest.hexdigest() != check.installer_digest):
        partial.unlink(missing_ok=True)
        raise UpdateError("بصمة SHA-256 للمثبِّت لا تطابق المنشورة على GitHub.")
    with partial.open("rb") as handle:
        magic = handle.read(2)
    if magic != b"MZ" or written < 1024 * 1024:
        partial.unlink(missing_ok=True)
        raise UpdateError("الملف المنزَّل ليس مثبِّت Windows صالحًا.")
    os.replace(partial, target)
    return target


#: محاولة تثبيت فشلت لا تُعاد فورًا (منع حلقة تحديث)، لكنها لا تُمنع
#: للأبد أيضًا: المنع الدائم كان يترك المستخدم على نسخة قديمة بصمت إن
#: فشل التثبيت مرة واحدة (2026-12-21). بعد يوم تُعاد المحاولة.
RETRY_AFTER_SECONDS = 24 * 60 * 60


def should_attempt(state_path: Path, latest: str,
                   now: float | None = None) -> bool:
    """منع حلقة التحديث دون حبس المستخدم على نسخة قديمة للأبد."""
    try:
        state = json.loads(Path(state_path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — لا حالة = لم نحاول
        return True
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


def record_attempt(state_path: Path, latest: str) -> None:
    try:
        Path(state_path).parent.mkdir(parents=True, exist_ok=True)
        Path(state_path).write_text(json.dumps(
            {"attempted_version": latest, "at": int(time.time())}),
            encoding="utf-8")
    except OSError as exc:
        logger.info("تعذّر تسجيل محاولة التحديث: %s", exc)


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
