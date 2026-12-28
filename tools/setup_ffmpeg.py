"""تنزيل ffmpeg و ffprobe ووضعهما في مجلد bin/ داخل المشروع.

    python tools/setup_ffmpeg.py

لماذا وحدة مستقلة: ``ffprobe`` إلزامي لقراءة بيانات الفيديو (ADR-013)،
وحزمة ``imageio-ffmpeg`` لا تشحنه إطلاقًا. تثبيته يدويًا على ويندوز هو
أكثر خطوة يتعثّر فيها المستخدمون، فهذه الأداة تؤتمتها.

الاتصال الشبكي هنا خطوة إعداد صريحة يشغّلها المستخدم بنفسه، خارج
الـ pipeline الذي يبقى محليًا بالكامل (ADR-002).
"""
from __future__ import annotations

import argparse
import hashlib
import platform
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Iterable, Optional

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"

#: 1.22.5 — إصدار محدّد وتجزئة، لا «latest». ‏ffmpeg.exe و ffprobe.exe يُشحنان
#: داخل المثبِّت ويشغّلهما البرنامج على جهاز كل معلّم؛ وكانا يُنزَّلان عند كل
#: بناء من رابطٍ يتغيّر محتواه بلا إشعار وبلا أي تحقّق — عكس ``obs_installer``
#: الذي يتحقّق من SHA-256. المصدران يحملان الملف نفسه (التجزئة واحدة، وهي
#: المنشورة في ``…essentials_build.zip.sha256`` على gyan.dev)، فأيّهما أجاب
#: يُقبل، وما لا يطابق يُحذف ولا يُستعمل.
#:
#: للترقية: غيّر الرقم، ثم انسخ التجزئة من صفحة الإصدار في
#: github.com/GyanD/codexffmpeg/releases وطابقها بملف ‎.sha256 على gyan.dev.
FFMPEG_VERSION = "9.0.2"
FFMPEG_SHA256 = "60f467265b1e312373dbcd92200c2618a74850f98d3d078e94296bb3fa2047ba"
_FFMPEG_ARCHIVE = f"ffmpeg-{FFMPEG_VERSION}-essentials_build.zip"

WINDOWS_SOURCES = (
    ("GitHub · GyanD/codexffmpeg",
     "https://github.com/GyanD/codexffmpeg/releases/download/"
     f"{FFMPEG_VERSION}/{_FFMPEG_ARCHIVE}", FFMPEG_SHA256),
    ("gyan.dev (essentials)",
     f"https://www.gyan.dev/ffmpeg/builds/packages/{_FFMPEG_ARCHIVE}",
     FFMPEG_SHA256),
)


class ChecksumMismatchError(OSError):
    """الملف المنزَّل ليس الملف المتوقَّع — حُذف ولم يُستعمل."""

#: ماك: بناءان ساكنان (بلا dylib خارجية) — ``brew`` يثبّت ffmpeg
#: مرتبطًا بمكتبات Homebrew فلا يصلح نسخه داخل حزمة.
#: ⚠ غير مثبَّت بتجزئة: المصدر لا ينشر إلا رابط «latest». بناء ماك لا يُنشر
#: للمستخدمين بعد (انظر build.yml)؛ يُثبَّت قبل أول إصدار له.
#: المعمارية من الجهاز نفسه: عدّاء CI Intel (macos-26-intel، بعد أزمة
#: سعة arm64 في ديسمبر 2026) يحتاج amd64، وApple Silicon يحتاج arm64 —
#: حزمة بمعمارية خاطئة لا تعمل في فحص الإقلاع ولا عند المستخدم.
def macos_sources(machine: Optional[str] = None) -> tuple:
    arch = "amd64" if (machine or platform.machine()).lower() in (
        "x86_64", "amd64") else "arm64"
    base = f"https://ffmpeg.martin-riedl.de/redirect/latest/macos/{arch}/release"
    return (
        (f"martin-riedl.de ({arch} static)",
         {"ffmpeg": f"{base}/ffmpeg.zip", "ffprobe": f"{base}/ffprobe.zip"}),
    )


MACOS_SOURCES = macos_sources()

NEEDED = ("ffmpeg", "ffprobe")


def executable_name(stem: str) -> str:
    return f"{stem}.exe" if platform.system() == "Windows" else stem


def already_present() -> bool:
    return all((BIN / executable_name(name)).is_file() for name in NEEDED)


def found_on_path() -> dict[str, Optional[str]]:
    return {name: shutil.which(name) for name in NEEDED}


def _download(url: str, destination: Path, sha256: Optional[str] = None) -> None:
    """ينزّل الملف، ويتحقّق من تجزئته إن أُعطيت — وما لا يطابق يُحذف."""
    request = urllib.request.Request(url, headers={"User-Agent": "video-ai-doc-setup"})
    digest = hashlib.sha256()
    with urllib.request.urlopen(request, timeout=120) as response:
        total = int(response.headers.get("content-length") or 0)
        downloaded = 0
        with open(destination, "wb") as handle:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                handle.write(chunk)
                digest.update(chunk)
                downloaded += len(chunk)
                if total:
                    percent = downloaded / total * 100
                    print(f"\r    تنزيل… {percent:5.1f}%  "
                          f"({downloaded / 1e6:.0f}/{total / 1e6:.0f} MB)",
                          end="", flush=True)
    print()
    if sha256 and digest.hexdigest() != sha256.lower():
        destination.unlink(missing_ok=True)
        raise ChecksumMismatchError(
            f"تجزئة SHA-256 لا تطابق المتوقَّع — حُذف الملف ولم يُستعمل "
            f"(وُجد {digest.hexdigest()}).")
    if sha256:
        print("    ✓ طابقت التجزئة SHA-256")


def _extract(archive: Path, targets: Iterable[str]) -> list[str]:
    """يستخرج الملفات المطلوبة أينما كانت داخل الأرشيف."""
    wanted = {executable_name(name).lower() for name in targets}
    extracted: list[str] = []
    BIN.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        for member in zf.namelist():
            leaf = member.rsplit("/", 1)[-1].lower()
            if leaf in wanted:
                with zf.open(member) as source, open(BIN / leaf, "wb") as target:
                    shutil.copyfileobj(source, target)
                (BIN / leaf).chmod(0o755)
                extracted.append(leaf)
    return extracted


def verify() -> bool:
    ok = True
    for name in NEEDED:
        path = BIN / executable_name(name)
        if not path.is_file():
            print(f"  ✗ {name}: غير موجود بعد التنزيل")
            ok = False
            continue
        try:
            result = subprocess.run([str(path), "-version"],
                                    capture_output=True, text=True, timeout=30)
            first = (result.stdout or result.stderr).splitlines()[0][:60]
            print(f"  ✓ {name}: {first}")
        except Exception as exc:
            print(f"  ✗ {name}: لا يعمل ({exc})")
            ok = False
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(
        description="تنزيل ffmpeg و ffprobe إلى bin/")
    parser.add_argument("--force", action="store_true",
                        help="أعد التنزيل حتى لو كانا موجودين")
    args = parser.parse_args()

    print(f"مجلد الوجهة: {BIN}")

    if already_present() and not args.force:
        print("الملفان موجودان في bin/ — لا حاجة للتنزيل.")
        return 0 if verify() else 1

    on_path = found_on_path()
    if all(on_path.values()) and not args.force:
        print("موجودان في PATH:")
        for name, location in on_path.items():
            print(f"  ✓ {name}: {location}")
        print("لا حاجة للتنزيل. (استخدم --force لنسخهما إلى bin/ رغم ذلك.)")
        return 0

    if platform.system() == "Darwin":
        for label, urls in MACOS_SOURCES:
            print(f"\nالمصدر: {label}")
            print("    ⚠ بلا تحقّق من التجزئة (المصدر ينشر «latest» فقط).")
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    for name, url in urls.items():
                        archive = Path(tmp) / f"{name}.zip"
                        _download(url, archive)
                        _extract(archive, (name,))
                if all((BIN / n).is_file() for n in NEEDED):
                    return 0 if verify() else 1
            except (urllib.error.URLError, zipfile.BadZipFile, OSError) as exc:
                print(f"    فشل: {exc}")
        print("تعذر التنزيل التلقائي على macOS.")
        return 1

    if platform.system() != "Windows":
        print("\nالتنزيل التلقائي مُهيّأ لويندوز فقط.")
        print("على Linux:  sudo apt install ffmpeg")
        print("على macOS:  brew install ffmpeg")
        print("كلاهما يثبّت ffprobe مع ffmpeg.")
        return 1

    last_error: Optional[Exception] = None
    for label, url, sha256 in WINDOWS_SOURCES:
        print(f"\nالمصدر: {label} — ffmpeg {FFMPEG_VERSION}")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                archive = Path(tmp) / "ffmpeg.zip"
                _download(url, archive, sha256)
                extracted = _extract(archive, NEEDED)
            if len(extracted) >= len(NEEDED):
                print(f"\nاستُخرج: {', '.join(sorted(extracted))}")
                return 0 if verify() else 1
            print(f"    الأرشيف لا يحتوي كل المطلوب (وجد: {extracted})")
        except (urllib.error.URLError, zipfile.BadZipFile, OSError) as exc:
            last_error = exc
            print(f"    فشل: {exc}")

    print("\nتعذر التنزيل التلقائي.")
    if last_error:
        print(f"آخر خطأ: {last_error}")
    print("\nبدائل:")
    print("  1) winget install -e --id Gyan.FFmpeg")
    print("     ثم أعد فتح PowerShell ليُحدَّث PATH")
    print("  2) نزّل يدويًا من https://www.gyan.dev/ffmpeg/builds/")
    print(f"     وضع ffmpeg.exe و ffprobe.exe في: {BIN}")
    return 1


if __name__ == "__main__":
    import sys as _sys
    from pathlib import Path as _Path
    _sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))
    from utils.console import enable_utf8_console
    enable_utf8_console()
    raise SystemExit(main())
