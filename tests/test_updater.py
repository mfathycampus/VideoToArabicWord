"""التحديث التلقائي عند الفتح: أن يعمل بأمان، وألّا يعطّل الفتح.

بقرار محمد: فحص GitHub عند الإقلاع، وتنزيل المثبِّت بالاسم الثابت
وتثبيته تلقائيًا مع إشعار، بلا زر يدوي. الحارس هنا على الأمان: رابط
GitHub الرسمي وحده، بصمة وحجم، ولا حلقة تحديث، وفشل الشبكة صامت.
"""
from __future__ import annotations

import io
import json
import re
import urllib.error
from pathlib import Path

import pytest

from utils.updater import (INSTALLER_NAME, RELEASES_PAGE, UpdateCheck,
                           UpdateError, check_for_update,
                           download_installer, is_newer, parse_version,
                           record_attempt, should_attempt)

ROOT = Path(__file__).resolve().parents[1]


def _response(payload: dict):
    """مُقلِّدٌ لِما يعيده ``urlopen`` — كائن سياق يُقرأ منه بايتات."""

    class _Fake(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()
            return False

    def opener(request, timeout=None):
        return _Fake(json.dumps(payload).encode("utf-8"))

    return opener


# ── المقارنة ──────────────────────────────────────────────────────────

def test_a_tag_with_or_without_v_is_the_same_number():
    assert parse_version("v1.5.0") == parse_version("1.5.0") == (1, 5, 0)


def test_ten_is_newer_than_nine():
    """المقارنة النصّية كانت ستقول العكس — بعد عشرة إصدارات ثانوية."""
    assert is_newer("1.10.0", "1.9.0")
    assert not is_newer("1.9.0", "1.10.0")


def test_the_same_version_is_not_an_update():
    assert not is_newer("1.5.0", "1.5.0")


def test_a_shorter_number_is_padded_not_truncated():
    assert not is_newer("1.5", "1.5.0")
    assert is_newer("1.5.1", "1.5")


# ── الفحص ─────────────────────────────────────────────────────────────

def test_a_newer_release_is_reported_with_its_page():
    result = check_for_update(
        current="1.5.0",
        opener=_response({"tag_name": "v1.6.0",
                          "html_url": "https://example.invalid/r/1.6.0"}))
    assert result.available
    assert result.latest == "1.6.0"
    assert result.page_url == RELEASES_PAGE  # نطاق غير رسمي يُرفض


def test_the_current_version_reports_no_update():
    result = check_for_update(
        current="1.5.0", opener=_response({"tag_name": "v1.5.0"}))
    assert not result.available
    assert "أحدث إصدار" in result.message


def test_no_internet_is_a_calm_sentence_not_a_crash():
    """الحال الطبيعي المقصود لهذا البرنامج: جهازٌ بلا إنترنت."""

    def offline(request, timeout=None):
        raise OSError("لا اتصال")

    result = check_for_update(current="1.5.0", opener=offline)
    assert not result.available
    assert result.error
    # ولا يُفهَم منها أن البرنامج تعطّل
    assert "لا يؤثّر على عمل البرنامج" in result.message


def test_a_repository_without_releases_is_not_an_error():
    """‏404 هنا يعني «لم يُنشر إصدارٌ بعد» لا «حدث عطل»."""

    def not_found(request, timeout=None):
        raise urllib.error.HTTPError(
            RELEASES_PAGE, 404, "Not Found", {}, None)

    result = check_for_update(current="1.5.0", opener=not_found)
    assert not result.error
    assert not result.available


def test_a_rate_limited_network_says_so_instead_of_crying_failure():
    """مدرسةٌ كاملة خلف عنوان IP واحد تتقاسم ستّين طلبًا في الساعة.

    ورسالة «تعذّر سؤال GitHub» هنا تدفع المعلّم إلى ظنّ أن البرنامج
    معطوب، بينما الصواب أن ينتظر أو يفتح الصفحة بنفسه.
    """

    def limited(request, timeout=None):
        raise urllib.error.HTTPError(
            RELEASES_PAGE, 403, "rate limit exceeded",
            {"x-ratelimit-remaining": "0"}, None)

    result = check_for_update(current="1.5.0", opener=limited)
    assert "يحدّ من عدد الطلبات" in result.error
    assert "المتصفّح" in result.error


def test_a_plain_403_is_not_mistaken_for_a_rate_limit():
    def forbidden(request, timeout=None):
        raise urllib.error.HTTPError(
            RELEASES_PAGE, 403, "Forbidden",
            {"x-ratelimit-remaining": "57"}, None)

    result = check_for_update(current="1.5.0", opener=forbidden)
    assert "يحدّ من عدد الطلبات" not in result.error
    assert "403" in result.error


def test_corrupt_json_does_not_escape_as_an_exception():
    class _Fake(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    result = check_for_update(
        current="1.5.0",
        opener=lambda request, timeout=None: _Fake(b"<html>not json</html>"))
    assert result.error


def test_the_request_carries_nothing_about_the_user():
    """طلبٌ مجهول: لا معرّف جهاز ولا اسم مستخدم ولا مسار."""
    seen = {}

    def capture(request, timeout=None):
        seen["url"] = request.full_url
        seen["headers"] = dict(request.header_items())
        raise OSError("يكفي — التقطنا الطلب")

    check_for_update(current="1.5.0", opener=capture)
    assert "?" not in seen["url"], "لا معاملات في العنوان"
    blob = json.dumps(seen, ensure_ascii=False)
    assert str(Path.home()) not in blob


# ── الحدّ: تلقائي عند الفتح، بلا زر يدوي ─────────────────────────────
def test_the_module_does_nothing_when_imported(monkeypatch):
    import importlib

    import urllib.request

    def forbidden(*args, **kwargs):
        raise AssertionError("الاستيراد وحده فتح اتصالًا")

    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    importlib.reload(importlib.import_module("utils.updater"))


def test_auto_update_starts_on_open_without_a_manual_button():
    window = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "AutoUpdateWorker(" in window
    assert "singleShot(1500, self._auto_update_check)" in window
    assert "تحقّق من التحديثات" not in window
    assert "update_button" not in window


def test_the_fetch_itself_lives_in_one_place_only():
    callers = set()
    for path in ROOT.rglob("*.py"):
        parts = path.relative_to(ROOT).parts
        if parts[0] in {"tests", ".venv", "build", "dist"}:
            continue
        if "__pycache__" in parts:
            continue
        if "check_for_update(" in path.read_text(encoding="utf-8"):
            callers.add("/".join(parts))
    assert callers == {"utils/updater.py", "ui/worker.py"}, callers


# ── المثبِّت الثابت: رابط رسمي وبصمة وحجم ────────────────────────────
def _release_payload(url, size=2_000_000, digest=""):
    return {"tag_name": "v1.6.0",
            "html_url": "https://github.com/mfathycampus/VideoToArabicWord"
                        "/releases/tag/v1.6.0",
            "assets": [{"name": INSTALLER_NAME,
                        "browser_download_url": url,
                        "size": size, "digest": digest}]}


_GOOD_URL = ("https://github.com/mfathycampus/VideoToArabicWord/releases/"
             "download/v1.6.0/" + INSTALLER_NAME)


def test_installer_asset_only_from_official_github_url():
    good = check_for_update(current="1.5.0",
                            opener=_response(_release_payload(_GOOD_URL)))
    assert good.installer_url == _GOOD_URL
    for bad in ("https://example.invalid/" + INSTALLER_NAME,
                "http://github.com/mfathycampus/VideoToArabicWord/releases/"
                "download/v1.6.0/" + INSTALLER_NAME,
                "https://github.com/other/repo/releases/download/v1.6.0/"
                + INSTALLER_NAME):
        result = check_for_update(
            current="1.5.0", opener=_response(_release_payload(bad)))
        assert result.available and not result.installer_url, bad


def _download_opener(data: bytes, final_url=_GOOD_URL):
    class _Fake(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()
            return False

        def geturl(self):
            return final_url

    return lambda request, timeout=None: _Fake(data)


def test_download_verifies_size_digest_and_magic(tmp_path):
    import hashlib

    import utils.updater as updater_module  # بعد إعادة تحميل محتملة أعلاه

    data = b"MZ" + b"\0" * (1024 * 1024)
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    check = UpdateCheck(current="1.5.0", latest="1.6.0",
                        installer_url=_GOOD_URL, installer_size=len(data),
                        installer_digest=digest)
    path = download_installer(check, tmp_path, opener=_download_opener(data))
    assert path.name == INSTALLER_NAME and path.read_bytes() == data

    bad_digest = UpdateCheck(current="1.5.0", latest="1.6.0",
                             installer_url=_GOOD_URL,
                             installer_size=len(data),
                             installer_digest="sha256:" + "0" * 64)
    with pytest.raises(updater_module.UpdateError):
        download_installer(bad_digest, tmp_path,
                           opener=_download_opener(data))
    with pytest.raises(updater_module.UpdateError):  # تحويل لنطاق غير رسمي
        download_installer(check, tmp_path, opener=_download_opener(
            data, final_url="https://example.invalid/x.exe"))


def test_attempted_version_is_not_retried_automatically(tmp_path):
    state = tmp_path / "update_state.json"
    assert should_attempt(state, "1.6.0")
    record_attempt(state, "1.6.0")
    assert not should_attempt(state, "1.6.0")   # لا حلقة تحديث
    assert should_attempt(state, "1.6.1")


def test_failed_attempt_is_retried_after_a_day_not_never(tmp_path):
    # المنع الدائم كان يحبس المستخدم على نسخة قديمة بصمت إن فشل
    # التثبيت مرة واحدة (ملاحظة محمد 2026-12-21).
    import time

    state = tmp_path / "update_state.json"
    record_attempt(state, "1.6.0")
    now = time.time()
    assert not should_attempt(state, "1.6.0", now=now + 3600)
    assert should_attempt(state, "1.6.0", now=now + 25 * 3600)


def test_update_notification_does_not_block_on_a_dialog():
    window = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    found = window.split("def _on_auto_update_found")[1].split("def ")[0]
    ready = window.split("def _on_auto_update_ready")[1].split("def ")[0]
    assert "QMessageBox" not in found
    assert "QMessageBox" not in ready
    # فشل التحديث ظاهر في الشريط لا ممسوح بصمت، وإعادة فحص دورية
    # لبرنامج يبقى مفتوحًا.
    failed = window.split("def _on_auto_update_failed")[1].split("def ")[0]
    assert 'setText("")' not in failed
    assert "_update_timer" in window


def test_download_resumes_after_interruption_instead_of_restarting(tmp_path):
    """مثبِّت ~250MB: انقطاع عابر لا يمسح ما نُزِّل (2026-12-24)."""
    import hashlib

    data = b"MZ" + b"x" * (1024 * 1024)
    check = UpdateCheck(
        current="1.30.2", latest="1.30.3", installer_url=_GOOD_URL,
        installer_size=len(data),
        installer_digest="sha256:" + hashlib.sha256(data).hexdigest())
    calls = []

    class _Fake(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()
            return False

        def geturl(self):
            return _GOOD_URL

    def flaky(request, timeout=None):
        calls.append(dict(request.header_items()))
        if len(calls) == 1:
            return _Fake(data[:400_000])  # انقطع في المنتصف
        fake = _Fake(data[400_000:])
        fake.status = 206
        return fake

    path = download_installer(check, tmp_path, opener=flaky,
                              _sleep=lambda _s: None)
    assert path.read_bytes() == data
    assert calls[1].get("Range") == "bytes=400000-"


def test_failed_download_keeps_partial_for_next_open(tmp_path):
    data = b"MZ" + b"x" * (1024 * 1024)
    check = UpdateCheck(current="1.30.2", latest="1.30.3",
                        installer_url=_GOOD_URL,
                        installer_size=len(data))

    def offline(request, timeout=None):
        raise OSError("لا اتصال")

    import utils.updater as updater_module

    partial = tmp_path / (INSTALLER_NAME + ".part")
    # جزئي مربوط بهذا الإصدار: تنزيل انقطع فعلًا، لا ملف مزروع بلا ربط.
    with pytest.raises(updater_module.UpdateError):
        download_installer(check, tmp_path,
                           opener=_download_opener(data[:1000]),
                           attempts=1, _sleep=lambda _s: None)
    assert partial.read_bytes() == data[:1000]
    with pytest.raises(updater_module.UpdateError):
        download_installer(check, tmp_path, opener=offline, attempts=2,
                           _sleep=lambda _s: None)
    assert partial.read_bytes() == data[:1000]  # يُستأنف لا يُحذف


def test_update_failure_status_shows_the_reason():
    window = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    failed = window.split("def _on_auto_update_failed")[1].split("def ")[0]
    assert "reason" in failed


def test_stale_same_size_partial_from_other_version_is_not_installed(tmp_path):
    """جزئي إصدار سابق بحجم الجديد تمامًا وبلا بصمة: لا يُثبَّت (P1)."""
    old = b"MZ" + b"o" * (1024 * 1024)
    new = b"MZ" + b"n" * (1024 * 1024)
    assert len(old) == len(new)
    (tmp_path / (INSTALLER_NAME + ".part")).write_bytes(old)
    check = UpdateCheck(current="1.30.9", latest="1.30.10",
                        installer_url=_GOOD_URL,
                        installer_size=len(new))  # بلا بصمة من GitHub
    seen = []

    def opener(request, timeout=None):
        seen.append(dict(request.header_items()))
        return _download_opener(new)(request, timeout=timeout)

    path = download_installer(check, tmp_path, opener=opener)
    assert path.read_bytes() == new  # الجديد، لا القديم المساوي حجمًا
    assert "Range" not in seen[0]  # نُزِّل من جديد لا استُؤنف


def test_partial_bound_to_other_digest_is_discarded(tmp_path):
    """نفس الإصدار والحجم لكن الربط لبصمة أخرى: يُحذف ويُنزَّل من جديد."""
    import hashlib

    old = b"MZ" + b"o" * (1024 * 1024)
    new = b"MZ" + b"n" * (1024 * 1024)
    check = UpdateCheck(
        current="1.30.9", latest="1.30.10", installer_url=_GOOD_URL,
        installer_size=len(new),
        installer_digest="sha256:" + hashlib.sha256(new).hexdigest())
    (tmp_path / (INSTALLER_NAME + ".part")).write_bytes(old)
    (tmp_path / (INSTALLER_NAME + ".part.json")).write_text(json.dumps({
        "version": "1.30.10", "size": len(old),
        "digest": "sha256:" + hashlib.sha256(old).hexdigest(),
        "url": _GOOD_URL}), encoding="utf-8")
    seen = []

    def opener(request, timeout=None):
        seen.append(dict(request.header_items()))
        return _download_opener(new)(request, timeout=timeout)

    path = download_installer(check, tmp_path, opener=opener)
    assert path.read_bytes() == new
    assert "Range" not in seen[0]
    assert not (tmp_path / (INSTALLER_NAME + ".part.json")).exists()


def test_bound_partial_resumes_across_opens(tmp_path):
    """الاستئناف الصحيح يبقى: جزئي مربوط بهذا الإصدار يُكمل بـRange."""
    import hashlib

    data = b"MZ" + b"x" * (1024 * 1024)
    check = UpdateCheck(
        current="1.30.9", latest="1.30.10", installer_url=_GOOD_URL,
        installer_size=len(data),
        installer_digest="sha256:" + hashlib.sha256(data).hexdigest())
    import utils.updater as updater_module  # بعد إعادة تحميل محتملة أعلاه

    with pytest.raises(updater_module.UpdateError):  # فتحة أولى انقطعت
        download_installer(check, tmp_path,
                           opener=_download_opener(data[:400_000]),
                           attempts=1, _sleep=lambda _s: None)
    seen = []

    class _Fake(io.BytesIO):
        status = 206

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()
            return False

        def geturl(self):
            return _GOOD_URL

    def opener(request, timeout=None):
        seen.append(dict(request.header_items()))
        return _Fake(data[400_000:])

    path = download_installer(check, tmp_path, opener=opener)
    assert path.read_bytes() == data
    assert seen[0].get("Range") == "bytes=400000-"
