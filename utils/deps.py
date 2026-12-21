"""فحص البيئة قبل التشغيل — يمنع رسائل الخطأ المُضلِّلة.

أشهر عطل تثبيت في هذا المشروع لا علاقة له بالكود:

    ModuleNotFoundError: No module named 'exceptions'

يبدو غامضًا تمامًا، وسببه أن على الجهاز حزمة **``docx``** بدل
**``python-docx``**. الأولى مشروع مهجور من زمن Python 2، تثبّت ملفًا
باسم ``docx.py`` يحجب الحزمة الصحيحة ويحاول استيراد وحدة ``exceptions``
التي أُزيلت من Python 3. تثبيت ``python-docx`` فوقها **لا يحلّ المشكلة**
لأن ``docx.py`` يبقى ويفوز في ترتيب الاستيراد.

هذه الوحدة تكشف الحالة وتشرحها بالعربية مع أمر الإصلاح الدقيق.
"""
from __future__ import annotations

import importlib.util
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from utils.bundle import binary_name, bundled_dir, is_frozen

MIN_PYTHON = (3, 10)


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str
    fix: str = ""


@dataclass
class Diagnosis:
    results: List[CheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results)

    @property
    def failures(self) -> List[CheckResult]:
        return [r for r in self.results if not r.ok]


def _pip_command() -> str:
    """أمر pip المرتبط بمفسّر Python الجاري — لا ``pip`` المجرّد.

    كتابة ``pip install`` في PowerShell قد تصيب مفسّرًا آخر تمامًا،
    وهو سبب شائع لـ "ثبّتُّ الحزمة ولا تزال مفقودة".

    داخل حزمة مجمّدة ``sys.executable`` هو ``VideoToArabicWord.exe``،
    فيصير الأمر ``"VideoToArabicWord.exe" -m pip install …`` — سطر بلا
    معنى يُملى على معلّم غير تقني. الحزمة تحمل تبعياتها معها، فأي نقص
    فيها عطبُ بناء لا يصلحه المستخدم بـ pip إطلاقًا.
    """
    if is_frozen():
        return ""
    return f'"{sys.executable}" -m pip'


def _reinstall_hint() -> str:
    """نصيحة الإصلاح حين يكون المستخدم أمام حزمة لا أمام مستودع."""
    return "نسخة التطبيق ناقصة — أعد تنزيل المثبِّت وثبّته من جديد"


def check_python_version() -> CheckResult:
    current = sys.version_info[:3]
    ok = current >= MIN_PYTHON
    return CheckResult(
        "إصدار Python",
        ok,
        f"{'.'.join(map(str, current))} ({sys.executable})",
        "" if ok else f"الحد الأدنى {'.'.join(map(str, MIN_PYTHON))}",
    )


def check_docx_package() -> CheckResult:
    """يميّز بين ``python-docx`` الصحيحة و ``docx`` الخاطئة."""
    spec = importlib.util.find_spec("docx")
    if spec is None:
        return CheckResult(
            "python-docx", False, "غير مثبّتة",
            f"{_pip_command()} install python-docx")

    origin = Path(spec.origin) if spec.origin else None
    # الحزمة الصحيحة مجلد فيه __init__.py؛ الخاطئة ملف مفرد docx.py
    is_package = bool(spec.submodule_search_locations)
    if not is_package or (origin and origin.name != "__init__.py"):
        return CheckResult(
            "python-docx", False,
            f"مثبّتة الحزمة الخاطئة «docx» في {origin}",
            f"{_pip_command()} uninstall -y docx\n"
            f"        {_pip_command()} install --upgrade --force-reinstall python-docx")

    try:
        import docx
        if not hasattr(docx, "Document"):
            return CheckResult(
                "python-docx", False, "الوحدة موجودة بلا Document",
                f"{_pip_command()} uninstall -y docx && "
                f"{_pip_command()} install python-docx")
        version = getattr(docx, "__version__", "?")
        return CheckResult("python-docx", True, f"سليمة (إصدار {version})")
    except ImportError as exc:
        hint = ""
        if "exceptions" in str(exc):
            hint = " — هذه بصمة حزمة «docx» القديمة"
        return CheckResult(
            "python-docx", False, f"فشل الاستيراد: {exc}{hint}",
            f"{_pip_command()} uninstall -y docx\n"
            f"        {_pip_command()} install --upgrade --force-reinstall python-docx")


_REQUIRED = [
    ("PyQt6", "PyQt6", "الواجهة الرسومية"),
    ("cv2", "opencv-python", "معالجة الفيديو"),
    ("numpy", "numpy", "الحسابات العددية"),
    ("PIL", "Pillow", "حفظ الصور"),
    ("lxml", "lxml", "توليد OOXML"),
    ("pydantic", "pydantic", "عقود البيانات"),
    ("yaml", "PyYAML", "ملف الإعداد"),
    ("faster_whisper", "faster-whisper", "التفريغ الصوتي"),
    ("ctranslate2", "ctranslate2", "محرك التفريغ"),
]


def check_imports() -> List[CheckResult]:
    results: List[CheckResult] = []
    for module, package, purpose in _REQUIRED:
        if importlib.util.find_spec(module) is not None:
            results.append(CheckResult(package, True, purpose))
        else:
            fix = (_reinstall_hint() if is_frozen()
                   else f"{_pip_command()} install {package}")
            results.append(CheckResult(
                package, False, f"مفقودة — {purpose}", fix))
    return results


def check_binaries() -> List[CheckResult]:
    """يبحث عن ffmpeg وffprobe: المشحون مع التطبيق أولًا، ثم ``PATH``.

    الترتيب مقصود ومطابق لما يفعله ``utils/media_probe.py`` وقت التشغيل:
    الثنائي المشحون هو ما سيُستعمل فعلًا، فهو ما يجب أن يُفحَص.

    كان الفحص يبني المسار من موقع هذا الملف، فيصير داخل الحزمة
    ``_internal/bin`` — مجلد لا وجود له، لأن ``build.spec`` يضع
    الثنائيات في جذر ``_internal``. فيفشل على كل جهاز بلا ffmpeg في
    ``PATH``، ويمنع الإقلاع كليًا وبصمت. انظر ``utils/bundle.py``.
    """
    results: List[CheckResult] = []
    bundled = bundled_dir()
    for name in ("ffmpeg", "ffprobe"):
        candidate = bundled / binary_name(name)
        found = (str(candidate) if candidate.is_file()
                 else shutil.which(name) or shutil.which(f"{name}.exe"))
        fix = ""
        if not found:
            fix = (_reinstall_hint() if is_frozen()
                   else f'"{sys.executable}" tools/setup_ffmpeg.py')
        results.append(CheckResult(
            name, bool(found), found or "غير موجود", fix))
    return results


def check_ocr_binary() -> CheckResult:
    """Tesseract اختياري (ميزة OCR — video/ocr.py). غيابه لا يمنع تشغيل
    البرنامج، لذا ``ok=True`` دائمًا هنا (تحذير لا فشل — نفس نمط
    ``check_environment_isolation`` أدناه).

    يبحث كما يبحث البرنامج نفسه (``video.ocr.tesseract_executable``): المشحون
    مع الحزمة أولًا، ثم PATH ومواضع التثبيت والسجلّ. رُصد في 1.19.1 المثبَّت:
    «غير مثبَّت» وTesseract في ``_internal\tesseract`` يعمل — لأن الفحص كان
    يقرأ PATH وحده، فيُخبر المستخدم أن فحص الخصوصية معطّل وهو ليس كذلك.
    """
    try:
        from video.ocr import tesseract_executable

        found = tesseract_executable()
    except Exception:                                  # noqa: BLE001
        found = shutil.which("tesseract") or shutil.which("tesseract.exe")
    if found:
        return CheckResult("tesseract (OCR)", True, found)
    hint = ("sudo apt install tesseract-ocr tesseract-ocr-ara"
            if sys.platform not in ("win32", "darwin") else
            "brew install tesseract tesseract-lang" if sys.platform == "darwin"
            else "https://github.com/UB-Mannheim/tesseract/wiki (حزمة اللغة العربية)")
    return CheckResult(
        "tesseract (OCR)", True,      # تحذير لا فشل — OCR ميزة اختيارية
        "غير مثبَّت — ميزة OCR (نص الشاشة) ستبقى معطّلة", hint)


def check_export_extras() -> List[CheckResult]:
    """اعتمادات الصيغ الإضافية — تحذير لا فشل، كحال Tesseract تمامًا.

    الاثنان اختياريان بالكامل: غيابهما يتخطّى صيغته وحدها. لكن ظهورهما
    هنا مقصود — المستخدم الذي فعّل «ملف PDF» في الواجهة ثم لم يجده في
    مجلد المخرجات يحتاج مكانًا واحدًا يقول له لماذا.
    """
    from document.exporters.pdf_export import INSTALL_HINT as PDF_HINT
    from document.exporters.pdf_export import find_soffice, word_installed

    results: List[CheckResult] = []

    # التحويل يستعمل LibreOffice إن وُجد وإلا Word (``pdf_export.convert``)،
    # فالفحص يسأل عنهما بالترتيب نفسه.
    soffice = find_soffice()
    if soffice:
        detail = f"LibreOffice ({soffice})"
    elif word_installed():
        detail = "Microsoft Word"
    else:
        detail = "لا Word ولا LibreOffice — صيغة PDF ستبقى معطّلة"
    results.append(CheckResult(
        "تحويل PDF", True, detail,
        "" if (soffice or word_installed()) else PDF_HINT))

    try:
        import pptx  # noqa: F401
        detail, fix = f"مثبَّتة ({pptx.__version__})", ""
    except Exception:
        detail = "غير مثبَّتة — صيغة الشرائح ستبقى معطّلة"
        fix = f"{_pip_command()} install python-pptx"
    results.append(CheckResult("python-pptx (الشرائح)", True, detail, fix))

    # وجودها وحده: تحميلها هنا يُدخل onnxruntime.dll الخاصّ بها في عملية
    # الواجهة — وهو ما يمنعه تشغيلها في عملية منفصلة (``audio/diarization``).
    from audio.diarization import engine_installed, models_present
    if not engine_installed():
        detail = "غير مثبَّتة — تمييز المتحدّثين سيبقى معطّلًا"
        fix = f"{_pip_command()} install sherpa-onnx"
    else:
        detail = ("مثبَّتة، والنموذج موجود" if models_present()
                  else "مثبَّتة، والنموذج (47MB) يُنزَّل عند أول استعمال")
        fix = ""
    results.append(CheckResult("sherpa-onnx (تمييز المتحدّثين)", True, detail, fix))
    return results


def check_environment_isolation() -> CheckResult:
    """يحذّر من التثبيت خارج بيئة افتراضية."""
    in_venv = (hasattr(sys, "real_prefix")
               or sys.prefix != getattr(sys, "base_prefix", sys.prefix))
    if in_venv:
        return CheckResult("بيئة معزولة", True, f"مفعّلة ({sys.prefix})")
    return CheckResult(
        "بيئة معزولة", True,          # تحذير لا فشل
        "غير مفعّلة — التثبيت في site-packages العام",
        "يُنصح بشدة: python -m venv .venv ثم تفعيلها قبل التثبيت")



#: أقلّ مساحة يُفتح معها البرنامج أصلًا: السجلّ والإعداد وملفات Qt المؤقتة.
#: ما فوقها وتحت ``minimum_gb`` تحذيرٌ لا منع — المعالجة نفسها تفحص المساحة
#: قبل كل مهمّة (``core/pipeline_media._MIN_FREE_BYTES``) وتمنعها برسالة.
MIN_STARTUP_GB = 0.25


def check_disk_space(path: Path | None = None, minimum_gb: float = 2.0) -> CheckResult:
    """يتحقق من المساحة الحرة دون افتراض مسار ثابت للتثبيت.

    رُصد (1.19.1، قرص فيه 1.4 GB): «1 problem blocking startup» — لا يُفتح
    البرنامج إطلاقًا، فلا يصل المستخدم حتى إلى مستنداته السابقة. ومنع البدء
    لا يحمي شيئًا: المعالجة تُمنع وحدها قبل أن تبدأ.
    """
    target = Path(path or Path.home()).resolve()
    try:
        usage = shutil.disk_usage(target)
    except OSError as exc:
        return CheckResult("مساحة القرص", False, f"تعذر الفحص: {exc}")
    free_gb = usage.free / (1024 ** 3)
    if free_gb >= minimum_gb:
        return CheckResult("مساحة القرص", True, f"{free_gb:.1f} GB متاحة")
    if free_gb >= MIN_STARTUP_GB:
        return CheckResult(
            "مساحة القرص", True,
            f"{free_gb:.1f} GB متاحة — يُفتح البرنامج، والمعالجة تحتاج "
            f"{minimum_gb:.1f} GB",
            f"وفّر {minimum_gb:.1f} GB على الأقل قبل بدء المعالجة")
    return CheckResult(
        "مساحة القرص", False, f"{free_gb:.2f} GB متاحة",
        f"وفّر {minimum_gb:.1f} GB على الأقل — القرص ممتلئ تقريبًا")


def default_output_dir() -> Path:
    """مجلد الإخراج الفعلي كما يراه التطبيق.

    الاستيراد كسول ومحاط بـ ``try``: فحص البيئة يسبق عمدًا التحقق من
    ‏pydantic و PyYAML، فلا يجوز أن يعتمد على نجاح استيراد ``config``.
    """
    try:
        from config.settings import AppConfig
        return Path(AppConfig.load().application.output_dir)
    except Exception:
        return Path.home() / "VideoToDocOutput"


def check_write_access(path: Path | None = None) -> CheckResult:
    """يتحقق من إمكانية إنشاء ملف في مجلد الإخراج.

    ترتيب العمليات هنا ليس تفصيلًا أسلوبيًا: ``mkstemp`` تُعيد **واصفًا
    مفتوحًا**، وويندوز يرفض حذف ملف ما زال مفتوحًا
    (‏``PermissionError: [WinError 32]``). حذفُ الملف قبل ``os.close``
    كان يجعل هذا الفحص يفشل على **كل** جهاز ويندوز — أي أن
    ``require_ready`` يمنع إقلاع التطبيق كليًا — بينما ينجح على لينكس
    وmacOS حيث حذف ملف مفتوح مسموح. لذلك: الإغلاق أولًا ثم الحذف.

    وبقاء ملف الفحص لسبب خارجي (مضاد فيروسات، مزامنة سحابية) ليس فشل
    صلاحية كتابة: الكتابة نجحت بالفعل، فلا نُسقط الإقلاع من أجله.
    """
    import os
    import tempfile

    target = Path(path) if path is not None else default_output_dir()
    try:
        target.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=str(target), prefix=".doctor-")
    except OSError as exc:
        return CheckResult("صلاحية الكتابة", False, f"{target} — {exc}",
                           f"اختر مجلد إخراج قابلًا للكتابة بدلًا من {target}")
    try:
        os.close(fd)
    except OSError:
        pass
    try:
        Path(name).unlink()
    except OSError:
        pass
    return CheckResult("صلاحية الكتابة", True, str(target))


#: اسم ملفّ نموذج VAD كما يفتحه ``faster_whisper.vad.get_vad_model``.
#: مثبَّت هنا لأن الفحص لا بدّ أن يعرف الاسم ليتحقّق منه — ويحرسه
#: ``tests/test_vad_asset.py`` بقراءة مصدر المكتبة نفسها، فيسقط يوم
#: تُعيد ترقيةٌ تسميةَ الملف بدل أن يمرّ الفحص على غياب.
VAD_MODEL_NAME = "silero_vad_v6.onnx"


def faster_whisper_package_dir() -> Path | None:
    """مجلّد المكتبة — **بلا استيرادها**.

    ``import faster_whisper`` يجرّ ctranslate2 وav وtokenizers معه، وهي
    ثقيلة وتُحمّل بيئة OpenMP في العملية. والمشروع يؤجّل هذا الاستيراد
    عمدًا إلى لحظة بناء المفرِّغ (``VideoToDocPipeline._build_transcriber``)
    لا إلى الإقلاع — فحصٌ يستوردها في ``diagnose`` كان سيُبطئ فتح
    البرنامج ويُبطل ذلك التأجيل كلّه.

    ‏``find_spec`` يسأل المُحمِّلات عن الموضع ولا ينفّذ الوحدة — وهو ما
    يفعله ``check_imports`` أصلًا للسبب نفسه.

    و``submodule_search_locations`` أولًا لأنه ما يضبطه مُحمِّل
    PyInstaller للحزم المجمّدة ضبطًا صحيحًا؛ و``origin`` بديلٌ عند
    غيابه. والاختبار يتحقّق من أن هذا الاشتقاق يطابق ما تقوله المكتبة
    عن نفسها (``get_assets_path``) — فالحيلة التي لا تُقاس حيلةٌ تكذب.
    """
    try:
        spec = importlib.util.find_spec("faster_whisper")
    except Exception:
        return None
    if spec is None:
        return None

    locations = list(getattr(spec, "submodule_search_locations", None) or [])
    if locations:
        return Path(locations[0])
    if spec.origin:
        return Path(spec.origin).parent
    return None


def check_vad_asset() -> CheckResult:
    """نموذج VAD المشحون مع faster-whisper — موجودٌ حيث تفتحه المكتبة؟

    سبب وجود هذا الفحص عطلٌ في الحزمة المغلَّفة رآه المستخدم ولم يره أي
    مقياس عندنا:

        [ONNXRuntimeError] : 3 : NO_SUCHFILE : ...
        faster_whisper\\assets\\silero_vad_v6.onnx failed. File doesn't exist

    ``build.spec`` كان يجمع **وحدات** faster-whisper ولا يجمع ملفّات
    بياناتها، فخرجت الحزمة بالمكتبة كاملةً بلا نموذجها. و``vad_filter``
    مفعّل افتراضيًّا، فكان كل تفريغ في الحزمة يسقط — بعد أن ينتظر
    المعلّم استخراج الصوت.

    ولماذا لم يمسكه شيء: ``check_imports`` يسأل ``find_spec`` فيجد
    الوحدة ويقول «موجودة». وهو الدرس نفسه الذي كتبناه عن الملفّ
    التنفيذي في ``tools/build_smoke.py`` — **الوجود لا يعني العمل** —
    ولم نطبّقه على المكتبات.

    وموضعه هنا لا في مكانٍ آخر لأن ``diagnose`` يُستدعى من موضعين:
    إقلاع التطبيق (فيعرف المعلّم في الثانية الأولى لا بعد عشرين دقيقة)،
    و``--selftest`` الذي يشغّله ``build_smoke`` على كل بناء (فيسقط
    البناء يوم يقع العطل لا يوم يبلّغ عنه مستخدم).
    """
    package = faster_whisper_package_dir()
    if package is None:
        # غياب المكتبة نفسها يبلّغ عنه ``check_imports`` — لا نكرّره
        return CheckResult("نموذج VAD", True, "المكتبة غير مثبّتة")

    asset = package / "assets" / VAD_MODEL_NAME
    if asset.is_file():
        return CheckResult("نموذج VAD", True, str(asset))

    return CheckResult(
        "نموذج VAD", False,
        f"مفقود: {asset} — التفريغ الصوتي لن يعمل إطلاقًا",
        _reinstall_hint() if is_frozen()
        else f"{_pip_command()} install --force-reinstall faster-whisper")


def check_transcription_model() -> CheckResult:
    """أوزان نموذج التفريغ على القرص — كاملةٌ أم ناقصة؟

    الدرسُ نفسه المكتوب فوق في ``check_vad_asset``: **الوجود لا يعني
    العمل.** وقع هنا بصورةٍ ثالثة (18 نوفمبر 2026): لقطةُ المخبأ موجودة
    وفيها ``model.bin``، وتنقصها ``config.json`` وغيرها. فمرّ كل فحصٍ
    عندنا، ثم سقط التفريغ بعد استخراج الصوت برسالةٍ إنجليزية من مكتبةٍ
    بعيدة:

        [E4001] The cached snapshot … is incomplete: 5 file(s) are missing

    الفحص هنا لأن ``diagnose`` يُنادى من إقلاع التطبيق — فيعرف المعلّم
    في الثانية الأولى — ومن ``--selftest`` على كل بناء.

    ولا يتّصل بشبكة ولا ينزّل شيئًا: قراءةُ قرصٍ وحدها.

    والنقص **تحذير لا فشل مانع**، كالغياب التامّ تمامًا: رُصد عند
    المالك (21 ديسمبر 2026) أن كل تثبيت جديد يفتح تلقائيًا على نافذة
    «1 problem blocking startup» لأن لقطة المخبأ ناقصة، فلا يصل إلى
    البرنامج أصلًا — مع أن إكمال النموذج يحدث داخل البرنامج نفسه:
    أول معالجة تسأل إذن التنزيل (``ui/main_window.start``) وتُكمل ما
    نقص، و``ensure_available`` تفرّق بين «ناقص» و«غير مثبّت». منع
    الإقلاع هنا يمنع الوصول إلى الإصلاح نفسه، ويحجب مستندات سابقة
    و«سجّلني» لا علاقة لها بالنموذج. فالفشل الحقيقي يبقى حيث يُحتاج
    النموذج فعلًا: عند المعالجة، برسالة عربية وطلب إذن.
    """
    from audio.model_manager import DEFAULT_MODEL, ModelManager

    manager = ModelManager()
    folder = manager.local_path(DEFAULT_MODEL)
    if folder is not None:
        return CheckResult("نموذج التفريغ", True, str(folder))

    damaged = manager.incomplete_path(DEFAULT_MODEL)
    if damaged is not None:
        return CheckResult(
            "نموذج التفريغ", True,      # تحذير لا فشل — يُكمَل بإذن عند المعالجة
            f"ملفّاته ناقصة في {damaged} — الناقص: "
            f"{'، '.join(manager.missing_files(damaged))}؛ "
            "سيُفتح البرنامج، وتُكمَل الملفّات عند أول معالجة بعد إذنك",
            "شغّل المعالجة ووافق على تنزيل النموذج ليُكمَل ما نقص، "
            f"أو احذف المجلد: {damaged}")

    # الغياب التامّ ليس عطلًا: أوّل تشغيلٍ ينزّله بإذن المستخدم.
    return CheckResult("نموذج التفريغ", True,
                       f"غير منزَّل بعد ({manager.cache_root})")


#: متّجه RFC 8032 الأوّل (رسالة فارغة) — فحصٌ حقيقي لمسار التحقّق.
_RFC8032_PUBLIC = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
_RFC8032_SIGNATURE = (
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555f"
    "b8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")


def check_license_verifier() -> CheckResult:
    """هل يستطيع البرنامج التحقّق من كود التفعيل **فعلًا**؟

    رُصد على جهاز نظيف: حزمةٌ رفضت كل كود تفعيل وطلبت من المعلّم
    «pip install cryptography». ‏``find_spec`` كان سيقول «موجودة» —
    الوجود لا يعني العمل. فالفحص هنا تحقّقٌ فعلي من متّجه RFC 8032،
    يمرّ بـ cryptography إن تحمّلت وبالتنفيذ الخالص إن لم تتحمّل.
    """
    try:
        from licensing import signing

        ok = signing._verify_signature(bytes.fromhex(_RFC8032_PUBLIC),
                                       bytes.fromhex(_RFC8032_SIGNATURE), b"")
    except Exception as exc:                          # noqa: BLE001
        return CheckResult("التحقّق من الترخيص", False, f"تعذّر: {exc}",
                           _reinstall_hint() if is_frozen() else "")
    backend = getattr(signing, "last_backend", "") or "?"
    label = {"cryptography": "cryptography",
             "pure": "تنفيذ بايثون خالص (cryptography لم تتحمّل)"}.get(backend, backend)
    return CheckResult("التحقّق من الترخيص", ok,
                       label if ok else "متّجه الاختبار رُفض",
                       "" if ok else (_reinstall_hint() if is_frozen() else ""))


def diagnose() -> Diagnosis:
    diagnosis = Diagnosis()
    diagnosis.results.append(check_python_version())
    diagnosis.results.append(check_environment_isolation())
    diagnosis.results.append(check_docx_package())
    diagnosis.results.extend(r for r in check_imports() if r.name != "python-docx")
    diagnosis.results.append(check_vad_asset())
    diagnosis.results.append(check_transcription_model())
    diagnosis.results.append(check_license_verifier())
    diagnosis.results.extend(check_binaries())
    diagnosis.results.append(check_ocr_binary())
    diagnosis.results.extend(check_export_extras())
    diagnosis.results.append(check_disk_space())
    diagnosis.results.append(check_write_access())
    return diagnosis


def _is_shell_command(line: str) -> bool:
    """هل هذا السطر أمرٌ يُنفَّذ، أم نصيحة عربية تُقرأ؟

    القائمة السابقة كانت تستثني بادئات عربية بعينها («يُنصح»، «ضع»،
    «الحد») فتسرّبت كل نصيحة تبدأ بغيرها — «اختر مجلد إخراج…» و«وفّر
    2.0 GB…» ظهرتا داخل كتلة «COPY AND RUN THESE COMMANDS» كأنهما أمران.

    الفحص هنا على أول حرف لا على السطر كله عمدًا: اشتراط ASCII كاملًا
    يحذف أمرًا صحيحًا على جهاز اسم مستخدمه عربي
    (‏``C:/Users/محمد/.../python.exe``)، فيبقى المستخدم بلا أي أمر
    يُنفّذه — وهو أسوأ من أمر يحتوي مسارًا عربيًا.
    """
    if not line:
        return False
    return (not ("\u0600" <= line[0] <= "\u06ff")
            and not line.lower().startswith(("http://", "https://")))


def fix_commands(diagnosis: Diagnosis) -> List[str]:
    """أوامر الإصلاح وحدها، بلا نص عربي — جاهزة للنسخ واللصق.

    طرفية ويندوز لا تشكّل العربية ولا تعيد ترتيبها، فتظهر الحروف مقلوبة
    ومتقطعة. الأوامر لاتينية بالكامل فتبقى مقروءة مهما كانت الطرفية.
    """
    commands: List[str] = []
    for result in diagnosis.failures:
        for line in result.fix.splitlines():
            command = line.strip()
            if command and _is_shell_command(command):
                commands.append(command)
    return commands


def format_report(diagnosis: Diagnosis) -> str:
    lines = ["", "فحص البيئة  /  Environment check", "=" * 62]
    for result in diagnosis.results:
        mark = "OK  " if result.ok else "FAIL"
        lines.append(f" [{mark}] {result.name:<18s} {result.detail}")
        if result.fix:
            for fix_line in result.fix.splitlines():
                lines.append(f"          -> {fix_line.strip()}")
    lines.append("=" * 62)

    if diagnosis.ok:
        lines.append("البيئة جاهزة  /  Environment ready — run:  python app.py")
        return "\n".join(lines)

    lines.append(f"{len(diagnosis.failures)} مشكلة  /  "
                 f"{len(diagnosis.failures)} problem(s) blocking startup.")
    commands = fix_commands(diagnosis)
    if commands:
        # كتلة أوامر نظيفة: أهم جزء في التقرير، ويجب أن يبقى مقروءًا
        # حتى في طرفية لا تدعم العربية إطلاقًا.
        lines += ["", "-" * 62, "COPY AND RUN THESE COMMANDS:", "-" * 62]
        seen = set()
        for command in commands:
            if command not in seen:
                seen.add(command)
                lines.append(f"  {command}")
        lines.append("-" * 62)
        lines.append("  then re-run:  python tools/doctor.py")
    return "\n".join(lines)


def require_ready() -> None:
    """يوقف التشغيل برسالة مفهومة بدل انهيار استيراد غامض."""
    diagnosis = diagnose()
    if diagnosis.ok:
        return
    raise SystemExit(format_report(diagnosis))
