"""D-289: تجهيز Anki للعميل بضغطة واحدة وبموافقته الصريحة.

الفكرة (محمد 2026-12-26): العميل ما يثبّتش يدويًا ولا يتعطّل.
الطريق الصحيح (D-279): لا تضمين مثبّت Anki داخل «معين» — ترخيصه
AGPL-3.0-or-later وحجمه كبير (~155MiB تنزيل) واسمه علامة تجارية —
ولا تثبيت صامت بلا موافقة. بدلًا منه: نكشف غيابه، وبموافقة صريحة
ننزّل المثبّت الرسمي من مستودع ankitects/anki، نتحقق من بصمته
SHA-256 المنشورة مع الإصدار، نثبّته، ثم نستورد البطاقات ونفتحها.
الرفض أو الفشل لا يكسر شيئًا: ملف البطاقات يبقى كما هو.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Optional

RELEASE_API = "https://api.github.com/repos/ankitects/anki/releases/latest"
_USER_AGENT = "Maeen-Anki-Setup"


class AnkiSetupError(Exception):
    """خطأ برسالة عربية جاهزة للعميل."""


@dataclass
class AnkiRelease:
    version: str
    url: str
    sha256: str
    size: int


def find_anki(env: Optional[dict] = None) -> Optional[Path]:
    """مسار anki.exe إن كان مثبّتًا، وإلا None. بلا أي تعديل."""
    env_map: Mapping[str, str] = env if env is not None else os.environ
    found = shutil.which("anki", path=env_map.get("PATH"))
    if found:
        return Path(found)
    candidates = []
    for key in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        base = env_map.get(key)
        if base:
            candidates += [
                Path(base) / "Programs" / "Anki" / "anki.exe",
                Path(base) / "Anki" / "anki.exe",
            ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def pick_windows_msi(release_json: dict, machine: str = "") -> AnkiRelease:
    """يختار أصل MSI الرسمي لويندوز من JSON إصدار GitHub."""
    assets = release_json.get("assets") or []
    arm = "arm" in machine.lower()
    msis = [a for a in assets
            if str(a.get("name", "")).lower().endswith(".msi")]
    if not msis:
        raise AnkiSetupError(
            "لم نجد مثبّت Anki الرسمي لويندوز في أحدث إصدار. "
            "بطاقاتك محفوظة، وحاول لاحقًا.")
    def score(a):
        name = str(a.get("name", "")).lower()
        return (("arm" in name) == arm, "win" in name)
    asset = max(msis, key=score)
    digest = str(asset.get("digest") or "")
    sha = digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else ""
    if len(sha) != 64:
        raise AnkiSetupError(
            "إصدار Anki الرسمي بلا بصمة تحقق منشورة، فأوقفنا التثبيت "
            "حمايةً لجهازك. بطاقاتك محفوظة.")
    return AnkiRelease(
        version=str(release_json.get("tag_name") or ""),
        url=str(asset.get("browser_download_url") or ""),
        sha256=sha, size=int(asset.get("size") or 0))


def fetch_latest_release(opener=None, machine: str = "") -> AnkiRelease:
    opener = opener or urllib.request.urlopen
    req = urllib.request.Request(
        RELEASE_API, headers={"User-Agent": _USER_AGENT,
                              "Accept": "application/vnd.github+json"})
    try:
        with opener(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise AnkiSetupError(
            "تعذّر الوصول إلى مصدر Anki الرسمي. تحقق من الإنترنت "
            "ثم حاول مرة أخرى — بطاقاتك محفوظة.") from exc
    return pick_windows_msi(data, machine=machine)


def download_verified(release: AnkiRelease, dest_dir: Path,
                      opener=None,
                      progress: Optional[Callable[[int, int], None]] = None
                      ) -> Path:
    """ينزّل المثبّت ويتحقق من بصمته؛ ملف جزئي يُستأنف بإعادة المحاولة."""
    opener = opener or urllib.request.urlopen
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"anki-{release.version or 'latest'}.msi"
    if dest.is_file() and _sha256(dest) == release.sha256:
        return dest  # استئناف: تنزيل سابق مكتمل ومتحقق
    part = dest.with_suffix(".msi.part")
    req = urllib.request.Request(
        release.url, headers={"User-Agent": _USER_AGENT})
    try:
        with opener(req, timeout=60) as resp, open(part, "wb") as fh:
            done = 0
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, release.size)
    except Exception as exc:
        raise AnkiSetupError(
            "انقطع تنزيل Anki. اضغط الزر مرة أخرى للاستئناف — "
            "بطاقاتك محفوظة ولم يُثبَّت شيء.") from exc
    if _sha256(part) != release.sha256:
        part.unlink(missing_ok=True)
        raise AnkiSetupError(
            "بصمة ملف Anki المنزَّل لا تطابق البصمة الرسمية، فحذفناه "
            "ولم نثبّت شيئًا. حاول مرة أخرى.")
    part.replace(dest)
    return dest


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def install_msi(msi: Path, runner=None) -> None:
    """يثبّت بصمت بعد موافقة العميل؛ ويندوز قد يطلب تأكيد صلاحيات."""
    runner = runner or subprocess.run
    try:
        proc = runner(["msiexec", "/i", str(msi), "/quiet", "/norestart"],
                      capture_output=True, text=True, timeout=900)
    except Exception as exc:
        raise AnkiSetupError(
            "تعذّر تشغيل مثبّت Anki. بطاقاتك محفوظة، وحاول مرة أخرى."
        ) from exc
    if proc.returncode not in (0, 3010):  # 3010: نجح ويلزم إعادة تشغيل لاحقًا
        raise AnkiSetupError(
            "لم يكتمل تثبيت Anki (رمز "
            f"{proc.returncode}). إن طلب ويندوز صلاحيات ورفضتها فهذا "
            "حقك — بطاقاتك محفوظة وتقدر تثبّته لاحقًا بنفس الزر.")


def open_cards_in_anki(anki_exe: Path, cards_csv: Path, popen=None) -> None:
    """يفتح Anki على ملف البطاقات فيستورده مباشرة."""
    if not cards_csv.is_file():
        raise AnkiSetupError("ملف البطاقات غير موجود بجانب المستند.")
    popen = popen or subprocess.Popen
    popen([str(anki_exe), str(cards_csv)])


def ensure_anki_and_open(cards_csv: Path, cache_dir: Path,
                         progress=None, opener=None, runner=None,
                         popen=None, env=None, machine: str = "") -> Path:
    """المسار الكامل بعد موافقة العميل: كشف → تنزيل → تثبيت → استيراد."""
    exe = find_anki(env=env)
    if exe is None:
        release = fetch_latest_release(opener=opener, machine=machine)
        if progress:
            progress("download", release)
        msi = download_verified(release, cache_dir, opener=opener)
        if progress:
            progress("install", release)
        install_msi(msi, runner=runner)
        exe = find_anki(env=env)
        if exe is None:
            raise AnkiSetupError(
                "اكتمل التثبيت لكن لم نجد Anki بعد. أعد فتح «معين» "
                "واضغط الزر مرة أخرى — بطاقاتك محفوظة.")
    open_cards_in_anki(exe, cards_csv, popen=popen)
    return exe
