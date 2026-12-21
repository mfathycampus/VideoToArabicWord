"""استخراج النص الظاهر على الشاشة من لقطة مختارة (OCR) عبر Tesseract.

القرار: Tesseract لا EasyOCR ولا PaddleOCR — كلاهما يجرّ PyTorch معه،
فيخرق ADR-012 (بلا PyTorch) ويعيد بالضبط مشكلة تضارب OpenMP التي
أُصلحت في 1.3.2 (انظر CHANGELOG). ولا خدمة سحابية (Google Vision،
Azure) — تخرق ADR-002 (لا API خارجي ضمن الـpipeline الأساسي).

Tesseract ثنائي خارجي منفصل بالضبط مثل ffmpeg (ADR-013): يُستدعى عبر
``subprocess`` كما تفعل ``utils/ffmpeg_service.py``، بلا أي تبعية pip
جديدة (لا ``pytesseract``) — سطر أوامر واحد يكفي، ولا حاجة لوسيط.

اختياري بالكامل على مستويين: تفعيل صريح في الإعداد
(``KeyframeConfig.enable_ocr``)، ثم توفّر الثنائي فعليًا على الجهاز.
غياب أي منهما لا يوقف المعالجة ولا حتى يمنع إنتاج المستند — فقط يترك
``ocr_text`` فارغًا لكل لقطة (انظر ``core/pipeline.py::_run_ocr``).
"""
from __future__ import annotations

import csv
import os
import shutil
import subprocess
import sys
import tempfile
from collections import OrderedDict
from pathlib import Path
from typing import Optional

from utils.logger import logger

#: 1.21.2: بلا هذا تفتح ويندوز نافذة طرفية سوداء لكل لقطة يقرؤها Tesseract —
#: عشرات النوافذ تومض فوق البرنامج أثناء «استخراج نص الشاشة». صفرٌ على غير ويندوز.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# عربي + إنجليزي: شرائح كثيرة تخلط مصطلحات إنجليزية أو كودًا برمجيًا
# وسط نص عربي (نفس ملاحظة قاموس المصطلحات في TranscriptionConfig).
LANGUAGES = "ara+eng"

#: أدنى ثقة (0–100) يقبلها سطرٌ مقروء. Tesseract يعطي ثقة لكل كلمة،
#: ومتوسّطها على السطر يفصل القراءة الناجحة عن الفاشلة فصلًا حادًّا.
#:
#: **مقيسة على الخمس عشرة لقطة المستخرَجة من تسجيل حقيقي**، وهي أوّل
#: رقم في هذا الملف ليس تقديرًا:
#:
#:   91  Enter password                     ← صحيح
#:   93  Import Classes                     ← صحيح
#:   93  Social Studies - Section 3         ← صحيح
#:   90  How many days are in your rotation?← صحيح
#:   80  Maarif- Grade 7 - Computer Studios ← صحيح
#:   ───────────────────────── الحدّ ─────────────────────────
#:   72  This Week ) € > f} Week of August  ← مشوّش
#:   63  Bi Lessons | Chalk - Googke Chrome ← شريط متصفّح
#:   51  CAD Loder days with numbers CB     ← فاشل
#:   33  ston. © Freee (ease text ner Al    ← فاشل
#:
#: قبل هذا الفحص كان كل ما سبق يُكتب تعليقًا تحت الصور بلا تمييز،
#: وينال من بوابة الجودة 100٪ لأن شرطها كان «هل قرأ Tesseract شيئًا؟».
MIN_LINE_CONFIDENCE = 75.0

#: علامات اتجاه يزرعها Tesseract حول النص المختلط («‏Noura Alharbi‏»).
#: بقاؤها في الكلمة أسقط أسماء مقروءة صحيحة من كل قواعد التمويه
#: (إعادة فحص اليوم 2) — تُنزع عند المصدر، والقواعد تنزعها أيضًا
#: دفاعًا عن كلمات من مصادر أخرى.
_BIDI_MARKS = None


def _strip_bidi(text: str) -> str:
    global _BIDI_MARKS
    if _BIDI_MARKS is None:
        import re
        _BIDI_MARKS = re.compile(r"[‎‏‪-‮⁦-⁩﻿]")
    return _BIDI_MARKS.sub("", text or "")


_cached_exe: Optional[str] = ""   # "" = لم يُفحص بعد، None = غير موجود
_cached_langs: Optional[str] = None   # None = لم تُحسب بعد


def _windows_install_dirs() -> list[Path]:
    """مواضع تثبيت Tesseract المعتادة على ويندوز، بترتيب الأرجحية.

    مثبِّت UB-Mannheim **لا يضيف Tesseract إلى PATH افتراضيًّا**: الخيار
    موجود لكنه غير مؤشَّر، ومن يثبّت بالضغط على «التالي» — أي كل معلّم —
    ينتهي بـTesseract مثبَّتًا وغير مرئيّ لـ``shutil.which``.

    وقع هذا فعلًا: ثبّته المستخدم كما طُلب منه، ثم فتح البرنامج فوجد
    التحذير كما هو. أن نطلب من معلّم تحرير متغيّرات البيئة ليعمل
    البرنامج هو تحميلٌ لعطبنا عليه.
    """
    candidates: list[Path] = []
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            candidates.append(Path(base) / "Tesseract-OCR")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "Programs" / "Tesseract-OCR")
    return candidates


def _from_windows_registry() -> Optional[str]:
    """مجلد التثبيت كما سجّله المثبِّت — الأدقّ حين يُختار مسار غير معتاد."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:                                     # ليس ويندوز
        return None

    for root in (getattr(winreg, "HKEY_LOCAL_MACHINE", None),
                 getattr(winreg, "HKEY_CURRENT_USER", None)):
        if root is None:
            continue
        try:
            with winreg.OpenKey(root, r"SOFTWARE\Tesseract-OCR") as key:
                install_dir, _ = winreg.QueryValueEx(key, "InstallDir")
        except OSError:
            continue
        candidate = Path(str(install_dir)) / "tesseract.exe"
        if candidate.exists():
            return str(candidate)
    return None


def _bundled_tesseract() -> Optional[str]:
    """Tesseract المشحون مع البرنامج (‏``bin/tesseract`` → ``tesseract/``).

    يُقدَّم على كل مصدرٍ آخر: المعلّم لا يثبّت شيئًا، فتمويه الأسماء
    وقصّ شريط المتصفّح يعملان من أول تشغيل. ويُضبط ``TESSDATA_PREFIX``
    على حزم اللغات المشحونة معه، لا على تثبيتٍ آخر قد يكون على الجهاز.
    """
    from utils.bundle import bundled_dir

    folder = bundled_dir() / "tesseract"
    exe = folder / ("tesseract.exe" if sys.platform == "win32" else "tesseract")
    if exe.is_file():
        if (folder / "tessdata").is_dir():
            os.environ["TESSDATA_PREFIX"] = str(folder / "tessdata")
        return str(exe)
    return None


def tesseract_executable() -> Optional[str]:
    """مسار ثنائي Tesseract، أو ``None`` إن لم يكن مثبَّتًا.

    ثلاثة مصادر بالترتيب: ‏PATH، ثم مواضع التثبيت المعتادة، ثم سجلّ
    ويندوز. الاعتماد على PATH وحده كان يجعل تثبيتًا صحيحًا يبدو غيابًا.

    يُخزَّن الفحص مؤقتًا (‏``shutil.which`` يمسح PATH في كل استدعاء)،
    ولذلك ``refresh=True``: من يثبّت Tesseract والبرنامج مفتوح يستحقّ
    أن يراه بلا إعادة تشغيل.
    """
    global _cached_exe
    if _cached_exe != "":
        return _cached_exe

    found = _bundled_tesseract()
    if found is None:
        found = shutil.which("tesseract") or shutil.which("tesseract.exe")

    if found is None and sys.platform == "win32":
        for directory in _windows_install_dirs():
            candidate = directory / "tesseract.exe"
            if candidate.exists():
                found = str(candidate)
                break
        if found is None:
            found = _from_windows_registry()
        if found:
            logger.info(f"عُثر على Tesseract خارج PATH: {found}")

    _cached_exe = found
    return _cached_exe


def refresh() -> Optional[str]:
    """يُبطل الفحص المخزَّن ويعيده — بعد تثبيتٍ والبرنامج مفتوح."""
    global _cached_exe, _cached_langs
    _cached_exe = ""
    _cached_langs = None
    return tesseract_executable()


def is_available() -> bool:
    return tesseract_executable() is not None


def languages() -> list[str]:
    """اللغات المثبَّتة فعلًا، أو قائمة فارغة إن تعذّر السؤال.

    وجود ``tesseract.exe`` لا يعني وجود العربية: حزم اللغات اختيارية في
    المثبِّت، ومن يتخطّاها يحصل على OCR يقرأ الإنجليزية وحدها ويُخرج
    من الشرائح العربية حروفًا مبعثرة.
    """
    exe = tesseract_executable()
    if exe is None:
        return []
    try:
        result = subprocess.run([exe, "--list-langs"], capture_output=True,
                                text=True, encoding="utf-8", errors="replace",
                                timeout=15.0, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    # أول سطر عنوان («List of available languages…») ثم لغة في كل سطر
    return [line.strip() for line in result.stdout.splitlines()[1:]
            if line.strip()]


def ocr_languages() -> str:
    """وسيط ``-l`` من اللغات المثبَّتة **فعلًا**.

    ‏``ara+eng`` الثابتة تُفشل Tesseract كلّه إن غابت حزمة العربية (يطبع
    «Failed loading language 'ara'» ويخرج برمز غير صفري)، فكانت كل لقطة
    تُسجَّل فشلًا وتُعاد نصًّا فارغًا — مع أن الإنجليزية مثبَّتة وتقرأ نصف
    الشاشة (القوائم والأزرار). الآن: ما وُجد من ``ara`` و``eng``، وإن تعذّر
    السؤال ظلّ الافتراضي ليقول Tesseract نفسه ما ينقص.

    يُحسب مرّة (السؤال عملية فرعية)، ويُبطله ``refresh()``.
    """
    global _cached_langs
    if _cached_langs is not None:
        return _cached_langs
    installed = languages()
    usable = [lang for lang in ("ara", "eng") if lang in installed]
    if installed and usable and usable != ["ara", "eng"]:
        logger.warning(
            "حزمة لغة OCR ناقصة — تُقرأ اللقطات بـ"
            + "+".join(usable) + " فقط. " + install_hint())
    _cached_langs = "+".join(usable) if usable else LANGUAGES
    return _cached_langs


def has_arabic() -> bool:
    installed = languages()
    return not installed or "ara" in installed


def install_hint() -> str:
    if sys.platform == "win32":
        return ("ثبّت Tesseract OCR من "
                "https://github.com/UB-Mannheim/tesseract/wiki — واختر حزمة "
                "اللغة العربية (Arabic) ضمن خيارات التثبيت.")
    if sys.platform == "darwin":
        return "brew install tesseract tesseract-lang"
    return "sudo apt install tesseract-ocr tesseract-ocr-ara"


def install_hint_html() -> str:
    """نفس نصّ ``install_hint()``، وأي رابط فيه يصير ``<a>`` قابلاً للضغط.

    تحويلٌ آليّ عن ``install_hint()`` لا نصّ مكرَّر بجانبه: لو كُتب
    الرابط هنا ثانيةً لاحتاج أي تعديل عليه تذكّر موضعين — وأخطر من ذلك:
    لو اختلفت الدالتان لَعطبَ اختبارٌ يستبدل ``install_hint`` (محاكاةً
    لمنصّة أخرى) دون أن يلمس هذه، فتخرج النافذة برابط حقيقي فوق رسالة
    اختبارية. هنا لا فرصة للاختلاف: لا رابط في النصّ (ماك ولينكس، أمر
    تثبيتٍ يُنسَخ لا رابطٌ يُفتَح) يعني ألّا تغيير سوى تفادي أحرف HTML.
    """
    import html
    import re

    text = html.escape(install_hint())
    return re.sub(r"(https?://\S+)", r'<a href="\1">\1</a>', text)


def _ocr_tsv(image_path: Path, timeout_seconds: float,
             psm: str = "3",
             max_upscale: Optional[float] = None) -> Optional[tuple[str, float]]:
    """يشغّل Tesseract ويعيد (نص TSV، معامل التكبير) أو ``None``.

    المعامل يُرجع إحداثيات الكلمات إلى أبعاد الصورة الأصلية — يحتاجه
    تمويه الأسماء (``video/redact.py``).
    """
    exe = tesseract_executable()
    if exe is None or not Path(image_path).exists():
        return None

    with tempfile.TemporaryDirectory(prefix="ocr_") as tmp:
        out_base = Path(tmp) / "out"
        source = _prepare_for_ocr(Path(image_path), Path(tmp),
                                  max_upscale=max_upscale)
        scale = 1.0
        if source != Path(image_path):
            try:
                from PIL import Image
                with Image.open(image_path) as original, Image.open(source) as big:
                    scale = big.width / float(original.width)
            except Exception:                   # noqa: BLE001
                scale = 1.0
        # ``tsv`` بدل النصّ الخام: يعطي إحداثيات كل كلمة **وثقتها**،
        # وهي ما يفصل السطر المقروء عن الضوضاء. الأمر نفسه والزمن نفسه.
        try:
            # 1.21.2: ``-c tessedit_create_tsv=1`` لا ملفّ الإعداد ``tsv``. ذاك
            # يُقرأ من ``tessdata/configs``، والمثبِّت لا يشحن هذا المجلد —
            # فكان Tesseract يطبع «read_params_file: Can't open tsv» ويخرج
            # ناجحًا بملفّ ``out.txt`` وحده، فتُعدّ كل لقطة غير مقروءة.
            result = subprocess.run(
                [exe, str(source), str(out_base),
                 "-l", ocr_languages(), "--psm", psm,
                 "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=0"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=timeout_seconds,
                creationflags=_NO_WINDOW)
        except subprocess.TimeoutExpired:
            logger.warning(f"تجاوز OCR المهلة على {Path(image_path).name}")
            return None
        except OSError as exc:
            logger.warning(f"تعذّر تشغيل tesseract: {exc}")
            return None

        if result.returncode != 0:
            logger.warning(
                f"فشل OCR على {Path(image_path).name}: "
                f"{result.stderr.strip()[:300]}")
            return None

        out_file = out_base.with_suffix(".tsv")
        if not out_file.exists():
            # لا صمت هنا: هذا الفرع أخفى عطلًا جعل 150 لقطة «غير مفحوصة».
            logger.warning(
                f"OCR لم يُخرج TSV على {Path(image_path).name}: "
                f"{(result.stderr or '').strip()[:300]}")
            return None
        try:
            return out_file.read_text(encoding="utf-8", errors="replace"), scale
        except OSError:
            return None


class OcrText(str):
    """نصّ OCR يحمل ``failed``: فشل القراءة غير «لا نصّ في الصورة».

    1.20.0: كلاهما كان سلسلةً فارغة، ففحص الخصوصية عدّ اللقطة التي تجاوزت
    مهلة Tesseract «مفحوصةً ونظيفة» وأرسلها. ``str`` فرعيّ ليبقى كل مستدعٍ
    قديم يعمل كما كان.
    """
    failed = False


class OcrResult(tuple):
    """``(النصّ، الكلمات)`` مع ``failed`` — انظر ``OcrText``."""
    failed = False


def _failed_text() -> OcrText:
    text = OcrText("")
    text.failed = True
    return text


def extract_text(image_path: Path, timeout_seconds: float = 20.0) -> str:
    """يستخرج النص من صورة لقطة. سلسلة فارغة عند أي فشل أو غياب —
    OCR إثراء اختياري لمحتوى المستند، وليس مرحلة حرجة في الـpipeline،
    فلا يجوز أن يُسقط استخراج لقطة واحدة معالجة الفيديو كلها. فحص الخصوصية
    يميّز الفشل بـ``failed`` (‏``OcrText``).
    """
    result = extract_text_and_words(image_path, timeout_seconds)
    if getattr(result, "failed", False):
        return _failed_text()
    return OcrText(result[0])


def _merge_words(main: list[dict], extra: list[dict]) -> list[dict]:
    """يدمج كلمات التمريرة الثانية بلا تكرار ما قرأته الأولى."""
    merged = list(main)
    for word in extra:
        cx = word["left"] + word["width"] / 2
        cy = word["top"] + word["height"] / 2
        duplicate = False
        for other in merged:
            ox = other["left"] + other["width"] / 2
            oy = other["top"] + other["height"] / 2
            if abs(cx - ox) <= max(word["width"], other["width"]) / 2 \
                    and abs(cy - oy) <= max(word["height"],
                                            other["height"]) * 0.75:
                duplicate = True
                break
        if not duplicate:
            merged.append(word)
    return merged


def _looks_sideways(words: list[dict]) -> bool:
    """أغلب الكلمات أطول منها أعرض بكثير: النصّ مدوّر 90 درجة.

    تسجيل شاشة بهاتف مدوّر يخرج لقطات نصّها جانبيّ: OCR يقرأ شظايا
    مشوّشة، وقواعد الطمس تبني عليها «صفوفًا» رأسية تمحو نصف اللقطة
    (رُصد في rotated_90: نصف الصورة أسود). القراءة بالاتجاه الصحيح
    هي الإصلاح، لا تخفيف الطمس.
    """
    sized = [w for w in words if w["width"] > 0 and w["height"] > 0]
    if len(sized) < 4:
        return False
    tall = sum(1 for w in sized if w["height"] > 1.5 * w["width"])
    return tall >= 0.6 * len(sized)


def _ocr_sideways(image_path: Path, timeout_seconds: float
                  ) -> Optional[tuple[str, list[dict]]]:
    """يجرّب تدوير الصورة 90° في الاتجاهين ويعيد الأفضل قراءةً.

    الإحداثيات تُعاد إلى الصورة الأصلية فتبقى صناديق الطمس صحيحة
    الموضع. ``None`` إن لم تتفوّق أيّ قراءة مدوّرة بوضوح.
    """
    try:
        from PIL import Image
    except Exception:                       # noqa: BLE001
        return None
    best: Optional[tuple[float, str, list[dict]]] = None
    try:
        with Image.open(image_path) as image:
            width, height = image.size
            variants = (
                # PIL: ‏ROTATE_90 عكس عقارب الساعة، ROTATE_270 معها.
                (Image.Transpose.ROTATE_90, "ccw"),
                (Image.Transpose.ROTATE_270, "cw"),
            )
            with tempfile.TemporaryDirectory(prefix="ocr_rot_") as tmp:
                for transpose, direction in variants:
                    rotated = Path(tmp) / f"{direction}.png"
                    image.transpose(transpose).save(rotated)
                    ran = _ocr_tsv(rotated, timeout_seconds)
                    if ran is None:
                        continue
                    raw, scale = ran
                    text = _clean(_confident_lines(raw))
                    words = _words(raw, scale)
                    for word in words:
                        left, top = word["left"], word["top"]
                        w, h = word["width"], word["height"]
                        if direction == "ccw":
                            word.update(left=width - (top + h), top=left,
                                        width=h, height=w)
                        else:
                            word.update(left=top,
                                        top=height - (left + w),
                                        width=h, height=w)
                        block, par, line = word["line"]
                        word["line"] = (f"rot-{block}", par, line)
                    score = sum(w["conf"] for w in words
                                if len(w["text"]) >= 2 and w["conf"] >= 40)
                    if best is None or score > best[0]:
                        best = (score, text, words)
    except Exception as exc:                # noqa: BLE001
        logger.debug(f"تعذّرت قراءة OCR المدوّرة ({exc})")
        return None
    if best is None or not best[1]:
        return None
    return best[1], best[2]


def extract_text_and_words(image_path: Path, timeout_seconds: float = 20.0
                           ) -> tuple[str, list[dict]]:
    """النصّ الموثوق + كل كلمة بإحداثياتها في الصورة الأصلية.

    تمريرتان: psm 3 (تخطيط صفحة) ثم psm 11 (نص متناثر) وتُدمج
    كلماتهما. إعادة فحص اليوم 2: psm 3 وحده أسقط أسماء مشاركين
    ومحادثة وعنوانًا كبيرًا وأحرف أفاتار، وpsm 11 قرأها؛ وبريد
    إشعار عابر واسم ملف في شريط عنوان بقيا خارج التمريرتين (حدّ
    موثّق). التمريرة الثانية بمهلة إضافية حتى 75٪ من مهلة الأولى،
    وتُتخطّى إن استهلكت الأولى أكثر من 80٪ من مهلتها حمايةً لزمن
    الأجهزة البطيئة؛ فشل الأولى يبقى ``failed`` كما كان (fail-closed).
    """
    import time

    started = time.monotonic()
    ran = _ocr_tsv(Path(image_path), timeout_seconds)
    if ran is None:
        failed = OcrResult(("", []))
        failed.failed = True
        return failed
    raw, scale = ran
    text = _clean(_confident_lines(raw))
    words = _words(raw, scale)
    elapsed = time.monotonic() - started
    if elapsed <= timeout_seconds * 0.8:
        # تكبير أكبر في التمريرة الثانية: بريد إشعار صغير واسم مشارك
        # في لوحة داكنة قُرئا عند ×3 ولم يُقرآ عند ×2 (قياس اليوم 2).
        second = _ocr_tsv(Path(image_path),
                          max(5.0, timeout_seconds * 0.75), psm="11",
                          max_upscale=3.0)
        if second is not None:
            raw2, scale2 = second
            extra_words = _words(raw2, scale2)
            for word in extra_words:
                block, par, line = word["line"]
                word["line"] = (f"11-{block}", par, line)
            words = _merge_words(words, extra_words)
            known = {" ".join(line.split()) for line in text.splitlines()}
            additions = [line for line in
                         _clean(_confident_lines(raw2)).splitlines()
                         if " ".join(line.split()) not in known]
            if additions:
                text = "\n".join([text, *additions]) if text else \
                    "\n".join(additions)
    if _looks_sideways(words):
        sideways = _ocr_sideways(Path(image_path),
                                 max(5.0, timeout_seconds * 0.75))
        if sideways is not None:
            return OcrResult(sideways)
    return OcrResult((text, words))


def _words(tsv_text: str, scale: float) -> list[dict]:
    reader = csv.DictReader(tsv_text.splitlines(), delimiter="\t",
                            quoting=csv.QUOTE_NONE)
    words: list[dict] = []
    for row in reader:
        text = _strip_bidi(row.get("text") or "").strip()
        try:
            conf = float(row.get("conf") or -1)
            box = [int(row[k]) / scale for k in ("left", "top", "width", "height")]
        except (TypeError, ValueError, KeyError):
            continue
        if not text or conf < 0:
            continue
        words.append({"text": text, "conf": conf,
                      "line": (row.get("block_num"), row.get("par_num"),
                               row.get("line_num")),
                      "left": box[0], "top": box[1],
                      "width": box[2], "height": box[3]})
    return words


#: عرض الصورة المستهدف قبل OCR. نصّ واجهات الويب ~11px في لقطة عرضها
#: 1366 — دون ما يقرأه Tesseract جيدًا (~20px لارتفاع الحرف).
#:
#: **مقيس** على لقطة حقيقية من «متابعة تحضير المعلمين» (67 كلمة مرجعية
#: ظاهرة بوضوح، ثقة ≥ 75): الأصل JPEG ‏15/67 · رمادي ‏19/67 ·
#: رمادي ×2 ‏53/67 · رمادي ×3 ‏59/67. والزمن +25٪ لكل لقطة.
OCR_TARGET_WIDTH = 2732
OCR_MAX_UPSCALE = 2.0


def _prepare_for_ocr(image_path: Path, workdir: Path,
                     max_upscale: Optional[float] = None) -> Path:
    """تدرّج رمادي وتكبير إلى ``OCR_TARGET_WIDTH`` وحفظ PNG بلا فقد.

    أي فشل يُرجع الصورة الأصلية: المعالجة تحسينٌ لا شرط.
    """
    try:
        from PIL import Image, ImageOps

        with Image.open(image_path) as image:
            gray = ImageOps.grayscale(image)
            # وضع داكن: Tesseract يقرأ الأسود على الأبيض؛ القلب يرفع
            # قراءة شاشات الكود/الوضع الليلي بدل صفر كلمات.
            histogram = gray.histogram()
            mean = sum(i * n for i, n in enumerate(histogram)) / max(
                1, sum(histogram))
            if mean < 90:
                gray = ImageOps.invert(gray)
            cap = OCR_MAX_UPSCALE if max_upscale is None else max_upscale
            scale = max(1.0, min(cap, OCR_TARGET_WIDTH * cap
                                 / OCR_MAX_UPSCALE / float(gray.width)))
            if scale > 1.0:
                gray = gray.resize(
                    (int(gray.width * scale), int(gray.height * scale)),
                    Image.Resampling.LANCZOS)
            prepared = workdir / "ocr_input.png"
            gray.save(prepared)
            return prepared
    except Exception as exc:                    # noqa: BLE001 — تحسين اختياري
        logger.debug(f"تعذّر تجهيز الصورة لـOCR ({exc}) — تُقرأ كما هي.")
        return image_path


def _confident_lines(tsv_text: str) -> str:
    """يجمع كلمات كل سطر ويُسقط ما متوسّط ثقته دون الحدّ.

    الترتيب يبقى ترتيب الشاشة لا ترتيب الثقة: هذا النصّ يُطبع تحت
    الصورة في المستند، فترتيبه بالثقة يجعله غير مقروء.
    """
    reader = csv.DictReader(tsv_text.splitlines(), delimiter="\t",
                            quoting=csv.QUOTE_NONE)
    lines: "OrderedDict[tuple, list]" = OrderedDict()
    for row in reader:
        word = _strip_bidi(row.get("text") or "").strip()
        if not word:
            continue
        try:
            confidence = float(row.get("conf") or -1)
        except ValueError:
            continue
        if confidence < 0:                      # ‏-1 = ليس كلمة
            continue
        key = (row.get("block_num"), row.get("par_num"), row.get("line_num"))
        lines.setdefault(key, []).append((word, confidence))

    kept = []
    for words in lines.values():
        # كلمة مشوّشة بثقة صفر لا تمرّ بمتوسط سطرها العالي.
        words = [(w, c) for w, c in words if c >= 40]
        if not words:
            continue
        mean = sum(c for _, c in words) / len(words)
        if mean >= MIN_LINE_CONFIDENCE:
            kept.append(" ".join(w for w, _ in words))
    return "\n".join(kept)


def _clean(text: str) -> str:
    """يزيل الأسطر الفارغة وضوضاء OCR الشائعة (أسطر بحرف واحد أو رموز
    فقط) بلا أي محاولة تصحيح إملائي — هذا نص خام للعرض لا للتحليل."""
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if len(stripped) < 2:
            continue
        lines.append(stripped)
    return "\n".join(lines).strip()
