"""‏PDF عبر LibreOffice في وضع بلا واجهة — تحويل المستند لا إعادة بنائه.

**لماذا هذا الطريق وليس مُصيِّرًا مستقلًّا.** بناء PDF عربي من الصفر
يعني إعادة كتابة كل ما في ``document/template.py`` و``document/rtl_utils``
مرّة ثانية: تشكيل الحروف ووصلها، اتجاه الفقرة، سلوك الأرقام اللاتينية
داخل نصّ عربي، الفهرس، الرأس والتذييل. وهو عملٌ لن يخرج متطابقًا مع
مستند Word أبدًا، فيصير عند المستخدم **مخرجان بشكلين مختلفين لمحتوى
واحد**. التحويل يضمن التطابق بحكم التعريف.

**والثمن معروف ومحدود:** LibreOffice اعتماد خارجي **اختياري**. غيابه
لا يُفشل شيئًا — يُسجَّل سطر يقول ما ينقص وكيف يُثبَّت، وتُكمل بقية
المخرجات. ومن لا يريد تثبيته يطبع صفحة HTML إلى PDF من متصفّحه.

**عزل ملفّ التعريف إلزامي.** ‏LibreOffice يرفض الإقلاع بلا واجهة إن
كانت نسخة أخرى مفتوحة بملفّ التعريف نفسه — وهو الحال الطبيعي على جهاز
المعلّم: البرنامج مفتوح أمامه على مستند آخر. بلا
``-env:UserInstallation`` يفشل التحويل بصمت عند المستخدمين وحدهم
وينجح دائمًا على جهاز التطوير.

**والتحويل يقع في مجلد مؤقّت ثم يُنقل الناتج.** قياسٌ على تحويل حقيقي:
‏soffice يخلّف في مجلد الإخراج ملفَّ قفلٍ ``.~lock.<الاسم>#`` وملفًّا
مؤقّتًا بحجم الـ PDF كاملًا. توجيهه إلى مجلد المهمة مباشرةً يعني
مخلّفات بجوار مخرجات المستخدم في كل تحويل — وملفٌّ مخفيٌّ اسمه يبدأ
بنقطة لا يراه أحد على ويندوز، فيبقى إلى الأبد. المجلد المؤقّت يبتلع
ذلك كلّه ويُحذف، ولا يصل مجلد المهمة إلا ملفُّ PDF واحد.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import List, Optional

from document.exporters import ExportContext, register
from utils.logger import logger

#: التحويل يفتح المستند كاملًا ويصيّر كل صورةٍ فيه. محاضرة بمئة لقطة
#: تتجاوز الدقيقة على معالج متواضع، فالسقف كريم عمدًا — وانتهاؤه يعني
#: عطلًا حقيقيًّا لا بطئًا.
TIMEOUT_SECONDS = 300

INSTALL_HINT = ("‏لا Microsoft Word ولا LibreOffice — تحويل PDF يحتاج أحدهما. "
                "‏LibreOffice مجاني: https://www.libreoffice.org/download "
                "أو اطبع صفحة HTML إلى PDF من متصفّحك.")

_WINDOWS_CANDIDATES = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
)
_MAC_CANDIDATES = ("/Applications/LibreOffice.app/Contents/MacOS/soffice",)
_POSIX_CANDIDATES = ("/usr/bin/soffice", "/usr/local/bin/soffice",
                     "/snap/bin/libreoffice")


def find_soffice() -> Optional[Path]:
    """يعيد مسار ``soffice`` أو ``None``. يُستعمل في Doctor أيضًا."""
    override = os.environ.get("SOFFICE_PATH", "").strip()
    if override and Path(override).is_file():
        return Path(override)

    for name in ("soffice", "libreoffice", "soffice.exe"):
        found = shutil.which(name)
        if found:
            return Path(found)

    if sys.platform.startswith("win"):
        candidates: tuple = _WINDOWS_CANDIDATES
    elif sys.platform == "darwin":
        candidates = _MAC_CANDIDATES
    else:
        candidates = _POSIX_CANDIDATES
    for candidate in candidates:
        if Path(candidate).is_file():
            return Path(candidate)
    return None


def _no_window() -> int:
    return (getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if sys.platform.startswith("win") else 0)


def _kill_tree(process: "subprocess.Popen") -> None:
    """يُنهي العملية **وأبناءها**.

    ``subprocess.run(timeout=…)`` يقتل العملية المباشرة وحدها. و‏soffice
    على ويندوز مُطلِق (``soffice.exe``) يُشغّل ‏``soffice.bin`` ابنًا له:
    قتل الأول يترك الثاني حيًّا يقفل الملف ويأكل ذاكرة جهاز المعلّم إلى
    أن يُعاد تشغيله.
    """
    try:
        if sys.platform.startswith("win"):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                           capture_output=True, timeout=30,
                           creationflags=_no_window())
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except Exception:                                   # noqa: BLE001
        try:
            process.kill()
        except Exception:                               # noqa: BLE001
            pass


def _run(command: List[str], timeout: float,
         env: Optional[dict] = None) -> "subprocess.CompletedProcess":
    """مثل ``subprocess.run`` لكن المهلة تُنهي شجرة العمليات كلّها."""
    kwargs: dict = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
                    "text": True, "env": env}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = _no_window()
    else:
        kwargs["start_new_session"] = True      # مجموعة عمليات قابلة للقتل معًا
    process = subprocess.Popen(command, **kwargs)
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(process)
        try:
            process.communicate(timeout=10)
        except Exception:                               # noqa: BLE001
            pass
        raise
    return subprocess.CompletedProcess(command, process.returncode, out, err)


def _kill_recorded_word(pid_file: Path) -> None:
    """يقتل نسخة Word التي أطلقها هذا التحويل وحدها.

    Word يُشغَّل عبر COM فليس ابنًا لـPowerShell، فلا يطاله قتل الشجرة.
    والسكربت يسجّل معرّف النسخة **الجديدة** التي ظهرت بعد إنشائها؛
    ولا نقتل إلا ما سُجِّل — لا كل ``WINWORD`` على الجهاز، فقد يكون
    المعلّم يكتب في مستندٍ آخر.
    """
    try:
        pid = int(Path(pid_file).read_text(encoding="utf-8").strip())
    except Exception:                                   # noqa: BLE001
        return
    try:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                       capture_output=True, timeout=30,
                       creationflags=_no_window())
    except Exception as exc:                            # noqa: BLE001
        logger.debug(f"تعذّر إنهاء Word العالق ({pid}): {exc}")


#: ‏Word عبر COM من PowerShell — بلا أي حزمة Python إضافية (لا pywin32).
#: ‏wdExportFormatPDF = 17. المسارات تُمرَّر متغيّراتِ بيئة لا نصًّا داخل
#: السكربت: أسماء الملفّات العربية وعلامات الاقتباس فيها تكسر السكربت.
_WORD_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$before = @(Get-Process WINWORD -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
$word = New-Object -ComObject Word.Application
$mine = @(Get-Process WINWORD -ErrorAction SilentlyContinue |
          ForEach-Object { $_.Id } | Where-Object { $before -notcontains $_ })
if ($mine.Count -eq 1 -and $env:VTAD_PIDFILE) {
    Set-Content -Path $env:VTAD_PIDFILE -Value $mine[0]
}
$word.Visible = $false
$word.DisplayAlerts = 0
try {
    $doc = $word.Documents.Open($env:VTAD_DOCX, $false, $true)
    try { $doc.ExportAsFixedFormat($env:VTAD_PDF, 17) }
    finally { $doc.Close(0) }
} finally {
    $word.Quit()
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($word)
}
"""


def word_installed() -> bool:
    """هل Microsoft Word مسجَّلٌ لـCOM على هذا الجهاز؟ — بلا تشغيله.

    يقرأ ``HKEY_CLASSES_ROOT\\Word.Application`` كما يقرؤه ``New-Object
    -ComObject`` نفسه. كان فحص البيئة يسأل عن LibreOffice وحده، فقال «صيغة
    PDF ستبقى معطّلة» على جهازٍ يحوّل عبر Word بنجاح (1.19.1 المثبَّت).
    """
    if not sys.platform.startswith("win"):
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"):
            return True
    except OSError:
        return False


def convert_with_word(docx_path: Path, target: Path) -> Optional[Path]:
    """‏PDF عبر Microsoft Word المثبَّت — ويندوز وحده.

    البديل الطبيعي على جهاز معلّم: Word موجود غالبًا، وهو **نفسه** من
    يعرض المستند، فالـPDF يطابق ما يراه المستخدم حرفيًّا (بما فيه اتجاه
    الفقرات العربية الذي يقرؤه LibreOffice بطريقة مختلفة).
    """
    if not sys.platform.startswith("win"):
        return None
    shell = shutil.which("powershell") or shutil.which("pwsh")
    if shell is None:
        return None
    with tempfile.TemporaryDirectory(prefix="vtad_word_") as scratch:
        pid_file = Path(scratch) / "word.pid"
        staged = Path(scratch) / Path(target).name
        env = dict(os.environ, VTAD_DOCX=str(Path(docx_path).resolve()),
                   VTAD_PDF=str(staged.resolve()),
                   VTAD_PIDFILE=str(pid_file))
        try:
            result = _run(
                [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                 "Bypass", "-Command", _WORD_SCRIPT],
                TIMEOUT_SECONDS, env)
        except subprocess.TimeoutExpired:
            _kill_recorded_word(pid_file)
            logger.warning(f"تجاوز تحويل PDF عبر Word {TIMEOUT_SECONDS} ثانية.")
            return None
        except Exception as exc:                        # noqa: BLE001
            logger.debug(f"تعذّر تشغيل Word للتحويل: {exc}")
            return None
        if staged.is_file() and staged.stat().st_size > 0:
            from document.privacy import atomic_write_bytes

            atomic_write_bytes(Path(target), staged.read_bytes())
            return Path(target)
    detail = (result.stderr or "").strip().splitlines()
    logger.debug("لم يُنتج Word ملف PDF"
                 + (f" — {detail[0][:200]}" if detail else "."))
    return None


def _is_valid_docx(path: Path) -> bool:
    """حزمة OOXML سليمة فعلًا: ZIP بلا تلف CRC وفيه مستند Word.

    ‏LibreOffice يشمّ المحتوى لا الامتداد: ملفّ نصّي باسم ``.docx``
    يفتحه كمستند نصّي ويصدّره PDF قمامةً يحلّ محلّ PDF صالح سابق —
    الاستبدال الذرّي يحمي من نصف ملف، لا من ناتج فاسد. التحقق قبل
    التحويل هو البوّابة.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            if not {"[Content_Types].xml", "word/document.xml"} <= names:
                return False
            return archive.testzip() is None
    except Exception:                                   # noqa: BLE001
        return False


def _docx_has_text(path: Path) -> bool:
    """في المستند نصٌّ يُقرأ فعلًا، لا صورٌ وفراغ فقط.

    PDF ‏v1.30.32 خرج غلافًا ولقطتين بتعليق «لقطة عند» وصفر تفريغ
    وصفر خطوات، ومرّ لأنه PDF سليم البنية. البنية لا تكفي: مستند
    بلا نصّ (‏w:t) لا يُحوَّل ولا يحلّ محلّ PDF سابق — مولّد Word
    يكتب إعلان غياب التفريغ نصًّا، فغياب النصّ كله عطلٌ لا محتوى.
    """
    import re

    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml").decode(
                "utf-8", "ignore")
    except Exception:                                   # noqa: BLE001
        return False
    text = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))
    return len("".join(text.split())) >= 10


def _is_valid_pdf(path: Path) -> bool:
    """ترويسة ``%PDF-`` وخاتمة ``%%EOF`` — لا يكفي وجود ملف غير فارغ."""
    try:
        size = Path(path).stat().st_size
        if size < 8:
            return False
        with open(path, "rb") as handle:
            if handle.read(5) != b"%PDF-":
                return False
            handle.seek(max(0, size - 1024))
            return b"%%EOF" in handle.read()
    except OSError:
        return False


def _replace_with_valid_pdf(produced: Path, target: Path) -> Optional[Path]:
    """يستبدل الهدف بالناتج ذرّيًا **بعد** التحقق من سلامته.

    ناتج فاسد أو ناقص يترك PDF السابق كما هو ويعيد ``None``.
    """
    if not _is_valid_pdf(produced):
        logger.warning(
            "ناتج تحويل PDF غير سليم (لا ترويسة/خاتمة PDF) — "
            "لم يُستبدل أي ملف سابق.")
        return None
    # نسخٌ إلى جوار الهدف ثم ``os.replace``: الناتج قد يقع على قرصٍ
    # آخر (فلا يصحّ replace مباشرةً)، والاستبدال الأخير ذرّي — مجلد
    # المهمة قد يحمل PDF من تشغيل سابق، وانقطاعٌ في المنتصف لا يجوز
    # أن يترك نصف ملف مكانه.
    partial = target.with_name(target.name + ".part")
    try:
        shutil.copyfile(produced, partial)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def convert(docx_path: Path, output_dir: Path,
            soffice: Optional[Path] = None) -> Optional[Path]:
    """يحوّل ملفًّا واحدًا ويعيد مسار الـ PDF، أو ``None`` عند التعذّر.

    الترتيب: LibreOffice إن وُجد، وإلا Microsoft Word (ويندوز).
    مدخل تالف أو ناتج فاسد لا يمسّ PDF سابقًا صالحًا أبدًا.
    """
    docx_path = Path(docx_path)
    output_dir = Path(output_dir)
    if not _is_valid_docx(docx_path):
        logger.warning(
            f"تعذّر تحويل PDF: {docx_path.name} ليس مستند Word سليمًا "
            "(حزمة DOCX تالفة أو ملف آخر بامتداد .docx) — "
            "لم يُستبدل أي ملف سابق.")
        return None
    if not _docx_has_text(docx_path):
        logger.warning(
            f"تعذّر تحويل PDF: {docx_path.name} بلا نصّ يُقرأ "
            "(صور وفراغ فقط) — لم يُستبدل أي ملف سابق.")
        return None
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"{docx_path.stem}.pdf"

    soffice = soffice or find_soffice()
    if soffice is None:
        # Word يكتب إلى ملف مؤقّت لا إلى الهدف مباشرة: فشله أو ناتجه
        # الفاسد لا يجوز أن يطمس PDF سابقًا، ووجود الهدف السابق وحده
        # كان يُقرأ نجاحًا.
        fd, tmp_name = tempfile.mkstemp(
            dir=str(output_dir), prefix=".vtad_word_", suffix=".pdf")
        os.close(fd)
        tmp_target = Path(tmp_name)
        tmp_target.unlink(missing_ok=True)
        try:
            produced = convert_with_word(docx_path, tmp_target)
            if produced is None:
                logger.info(INSTALL_HINT)
                return None
            replaced = _replace_with_valid_pdf(tmp_target, target)
            if replaced is not None:
                logger.info("‏PDF عبر Microsoft Word.")
            return replaced
        finally:
            tmp_target.unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(prefix="vtad_soffice_") as workspace:
        work = Path(workspace)
        profile_uri = (work / "profile").resolve().as_uri()
        staging = work / "out"
        staging.mkdir()

        command: List[str] = [
            str(soffice),
            f"-env:UserInstallation={profile_uri}",
            "--headless", "--norestore", "--nolockcheck", "--nodefault",
            "--convert-to", "pdf:writer_pdf_Export",
            "--outdir", str(staging),
            str(docx_path),
        ]
        try:
            # ‏_run يُخفي نافذة وحدة التحكّم على ويندوز (بلا هذا يومض إطار
            # أسود أمام المستخدم)، ويُنهي شجرة العمليات عند المهلة.
            result = _run(command, TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            logger.warning(
                f"تجاوز تحويل PDF {TIMEOUT_SECONDS} ثانية — أُلغي.")
            return None
        except Exception as exc:
            logger.warning(f"تعذّر تشغيل LibreOffice: {exc}")
            return None

        produced = staging / f"{docx_path.stem}.pdf"
        if produced.is_file() and produced.stat().st_size > 0:
            return _replace_with_valid_pdf(produced, target)

        # ‏soffice يعيد رمز خروج صفر حتى حين يفشل التحويل. وجود الملف هو
        # المحك الوحيد الموثوق؛ رمز الخروج وحده كان سيُبلّغ نجاحًا كاذبًا.
        detail = (result.stderr or result.stdout or "").strip()[:300]
        logger.warning("لم يُنتج LibreOffice ملف PDF"
                       + (f" — {detail}" if detail else "."))
        return None


def export(ctx: ExportContext) -> Optional[Path]:
    from document.privacy import check_cancel

    check_cancel(ctx.cancel_token)
    docx = ctx.docx_path
    if docx is None or not Path(docx).is_file():
        logger.info("لا مستند Word لتحويله — تُخطّى صيغة PDF.")
        return None
    return convert(Path(docx), ctx.base_path.parent)


def _unavailable_reason() -> str:
    """"" إن وُجد ما يحوّل (LibreOffice أو Word)، وإلا سبب الغياب وعلاجه."""
    return "" if (find_soffice() or word_installed()) else INSTALL_HINT


export.unavailable_reason = _unavailable_reason  # type: ignore[attr-defined]
register("pdf", export)


class PdfOnlyError(RuntimeError):
    """تعذّر إنتاج PDF وحده — بلا بديل Word قابل للتحرير."""


def generate_pdf_only(plan, metadata, images_dir: Path, target_docx: Path,
                      document_config, generator=None) -> Path:
    """مخرج الخطة المجانية: PDF موسوم فقط، ولا DOCX في مجلد المخرجات.

    يُبنى Word الموسوم بالعلامة المائية في مجلد مؤقت خارج مجلد المخرجات،
    يُحوَّل إلى PDF، ثم يُحذف المؤقت. غياب LibreOffice/Word أو فشل التحويل
    خطأٌ واضح يوقف التسليم — لا يُسلَّم Word بديلًا لأنه يسهل إزالة العلامة
    منه. أي DOCX سابق بنفس الاسم في مجلد المخرجات يُزال أيضًا.
    """
    target_docx = Path(target_docx)
    target_pdf = target_docx.with_suffix(".pdf")
    reason = _unavailable_reason()
    if reason:
        target_docx.unlink(missing_ok=True)
        raise PdfOnlyError(
            "باقتك مخرجها PDF فقط، وتحويل PDF يحتاج "
            "LibreOffice (مجاني: https://www.libreoffice.org/download) أو "
            "Microsoft Word على هذا الجهاز — ولم يُوجد أيٌّ منهما، فلن "
            "يُسلَّم مستند Word بديلًا. ثبّت Microsoft Word أو LibreOffice "
            "ثم أعد المعالجة، "
            "أو رقِّ باقتك من https://getmaeen.com.")
    if generator is None:
        from document.word_generator import DocumentGenerator

        generator = DocumentGenerator(document_config)
    from document.privacy import gate_plan_figures, scrub_metadata, scrub_plan

    anonymize = bool(getattr(document_config, "anonymize_names", True))
    withhold = bool(getattr(document_config,
                            "withhold_sensitive_screens", True))
    plan = scrub_plan(plan, anonymize=anonymize)
    plan, _dropped = gate_plan_figures(
        plan, Path(images_dir).parent, Path(images_dir),
        anonymize=anonymize, withhold=withhold, manifest_required=False)
    metadata = scrub_metadata(metadata, anonymize=anonymize)
    target_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="vtad_pdf_only_") as scratch:
        temp_docx = Path(scratch) / target_docx.name
        generator.generate(plan, metadata, images_dir, temp_docx)
        produced = convert(temp_docx, target_pdf.parent)
    target_docx.unlink(missing_ok=True)
    if produced is None or not Path(produced).is_file():
        raise PdfOnlyError(
            "تعذّر تحويل المستند إلى PDF (LibreOffice/Word لم يُنتج ملفًا)، "
            "فلن يُسلَّم مستند Word بديلًا لأن باقتك مخرجها PDF فقط. "
            "تحقّق من تثبيت Microsoft Word أو LibreOffice ثم أعد المعالجة، "
            "أو رقِّ باقتك من https://getmaeen.com.")
    logger.info(f"مخرج PDF فقط: {produced}")
    return Path(produced)
