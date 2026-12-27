"""بوابة الخصوصية والمتانة المركزية عند حدود التصدير/الدمج/إعادة البناء.

تدقيق اليوم 2 (هـ/و/ح) أظهر أن كل مسار كان يحرس نفسه وحده: إعادة
البناء بلا ``keyframes.json`` تُخرج الأصل (fail-open)، والدمج بلا بوابة
أصلًا، ونصّ الخطة يمرّ كما هو ولو حُجبت اللقطة، وEXIF يُضمَّن حرفيًّا،
والرابط الرمزي يُتبع، والكتابة المباشرة تترك جزئيًّا فوق كامل عند
ENOSPC. هذه الوحدة هي الحدّ الواحد الذي تمرّ به كل تلك المسارات:

* :func:`gate_plan_figures` — بيان لقطات + بصمة بايتات؛ الغياب/التلف/
  التكرار/عدم تطابق البصمة = حجب، لا سماح.
* :func:`scrub_plan`/:func:`scrub_transcript`/:func:`scrub_study_pack`
  — تنقية نصّ واحدة لكل مخرج (عنوان/ملخّص/خطوات/تسميات/OCR/ترجمات/حزمة).
* :func:`safe_image_path`/:func:`stripped_image_bytes` — basename فقط،
  لا رابط رمزي، وإعادة ترميز تجرّد EXIF عند كل تضمين/نسخ.
* :func:`atomic_write_text`/:func:`atomic_write_bytes`/
  :func:`atomic_write_with` — مؤقّت بجوار الهدف ثم ``os.replace``؛
  فشل القرص يترك السابق كاملًا ويرفع رسالة عربية بالحلّ.
"""
from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Callable, Iterable, Optional

from config.schemas import REDACTION_ALGORITHM_VERSION
from utils.logger import logger


# ---------------------------------------------------------------------
# كتابة ذرّية ورسائل قرص مفهومة
# ---------------------------------------------------------------------
class ExportWriteError(OSError):
    """فشل كتابة مخرج برسالة عربية تقول السبب والحلّ."""


def disk_error_message(exc: OSError, path: Optional[Path] = None) -> str:
    # لا مسار خام في رسالة تصل السجل/المستخدم: اسم المجلد الأخير منقّى فقط.
    where = ""
    if path is not None:
        from video.sensitive import scrub_sensitive_text
        folder = scrub_sensitive_text(Path(path).parent.name)
        if folder:
            where = f" في مجلد «{folder}»"
    if exc.errno == errno.ENOSPC:
        return (f"امتلأ القرص أثناء الكتابة{where} — حرّر مساحة ثم أعد "
                "التصدير؛ الملف السابق لم يُمسّ.")
    if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return (f"لا صلاحية كتابة{where} — اختر مجلد إخراج آخر أو أصلح "
                "صلاحيات المجلد ثم أعد التصدير؛ الملف السابق لم يُمسّ.")
    if exc.errno == errno.ENAMETOOLONG or (
            exc.errno == errno.ENOENT and path is not None
            and len(str(path)) > 240):
        # ويندوز يعيد ENOENT (Errno 2) عند تجاوز MAX_PATH لا
        # ENAMETOOLONG؛ الرسالة يجب أن تسمّي طول المسار لا «أعد المحاولة».
        return ("مسار المخرج طويل جدًّا على ويندوز — قصّر اسم المصدر أو "
                "انقل مجلد الإخراج لمسار أقصر ثم أعد التصدير؛ الملف "
                "السابق لم يُمسّ.")
    return (f"تعذّرت كتابة المخرج{where} — أعد المحاولة أو اختر مجلد "
            "إخراج آخر؛ الملف السابق لم يُمسّ.")


def _atomic_replace(path: Path, write: Callable[[Path], None]) -> Path:
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # مؤقّت قصير ثابت لا يحمل اسم الملف: البادئة القديمة
        # «.{path.name}.» كرّرت اسمًا عربيًا طويلًا (حتى 180 بايت
        # للجذع + لاحقة الصيغة) فوق مجلد staging فتجاوز المسار حدّ
        # ويندوز MAX_PATH وفشلت إعادة البناء بـErrno 2 (T-17 حيًّا
        # 2026-12-25). الاسم القصير يحفظ الذرّية (نفس المجلد/القرص)
        # ولا يسرّب اسم المستند في ملف مؤقّت.
        fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                                   prefix=".m-", suffix=".part")
        os.close(fd)
    except OSError as exc:
        raise ExportWriteError(exc.errno, disk_error_message(exc, path)) \
            from exc
    tmp_path = Path(tmp)
    try:
        write(tmp_path)
        with open(tmp_path, "rb+") as handle:
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException as exc:
        tmp_path.unlink(missing_ok=True)
        if isinstance(exc, OSError) and not isinstance(exc, ExportWriteError):
            raise ExportWriteError(
                exc.errno, disk_error_message(exc, path)) from exc
        raise
    return path


def atomic_write_bytes(path: Path, data: bytes) -> Path:
    def _write(tmp: Path) -> None:
        tmp.write_bytes(data)

    return _atomic_replace(Path(path), _write)


def atomic_write_text(path: Path, content: str,
                      encoding: str = "utf-8") -> Path:
    return atomic_write_bytes(Path(path), content.encode(encoding))


def atomic_write_with(path: Path, write: Callable[[Path], None]) -> Path:
    """كتابة عبر دالّة (‏pptx/csv/zip) إلى مؤقّت ثم استبدال ذرّي."""
    return _atomic_replace(Path(path), write)


def check_cancel(cancel_token) -> None:
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()


# ---------------------------------------------------------------------
# صور آمنة: مسار داخل المجلد، لا رابط رمزي، بلا EXIF
# ---------------------------------------------------------------------
def safe_image_path(images_dir: Path, filename: Optional[str]
                    ) -> Optional[Path]:
    """مسار الصورة المرجعية داخل ``images_dir`` أو ``None``.

    الاسم يُقصر على ``basename`` (لا عبور ``../``)، والرابط الرمزي —
    للملف نفسه أو لمجلد الصور — مرفوض: كان يُتبع فيضمّن أصلًا خارجيًا
    بـEXIFه في كل مصدّر.
    """
    if not filename:
        return None
    images_dir = Path(images_dir)
    candidate = images_dir / Path(str(filename)).name
    try:
        if candidate.is_symlink() or images_dir.is_symlink():
            logger.warning(f"حُجبت صورة عبر رابط رمزي: {candidate.name}")
            return None
        if not candidate.is_file():
            return None
        if candidate.resolve().parent != images_dir.resolve():
            logger.warning(f"حُجبت صورة خارج مجلد اللقطات: {candidate.name}")
            return None
    except OSError:
        return None
    return candidate


def stripped_image_bytes(path: Path, *, max_width: Optional[int] = None,
                         quality: int = 90) -> Optional[bytes]:
    """بايتات الصورة معاد ترميزها بلا EXIF/بيانات وصفية، أو ``None``.

    الفشل يعيد ``None`` (fail-closed): صورة لا تُقرأ لا تُضمَّن خامًا.
    PNG يحفظ الشفافية، وغيره JPEG.
    """
    try:
        from PIL import Image

        with Image.open(path) as source:
            source.load()
            has_alpha = source.mode in ("RGBA", "LA") or (
                source.mode == "P" and "transparency" in source.info)
            image = source.convert("RGBA" if has_alpha else "RGB")
        if max_width and image.width > max_width:
            ratio = max_width / image.width
            image = image.resize(
                (max_width, max(1, int(image.height * ratio))))
        buffer = io.BytesIO()
        if has_alpha:
            image.save(buffer, "PNG", optimize=True)
        else:
            image.save(buffer, "JPEG", quality=quality, optimize=True)
        return buffer.getvalue()
    except Exception as exc:                            # noqa: BLE001
        logger.warning(f"تعذّر تجريد بيانات الصورة {Path(path).name}: {exc}")
        return None


def write_stripped_image(source: Path, destination: Path, *,
                         max_width: Optional[int] = None,
                         quality: int = 90) -> bool:
    """ينسخ صورة مجرّدة ذرّيًّا مستبدلًا أي وجهة قديمة. ``False`` عند الفشل."""
    data = stripped_image_bytes(source, max_width=max_width, quality=quality)
    if data is None:
        return False
    atomic_write_bytes(Path(destination), data)
    return True


def image_checksum(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _checksum_matches(path: Path, stored: object) -> bool:
    stored = str(stored or "").strip().lower()
    if len(stored) < 16:
        return False
    try:
        return image_checksum(path).startswith(stored)
    except OSError:
        return False


# ---------------------------------------------------------------------
# بوابة اللقطات: بيان + أعلام + بصمة بايتات
# ---------------------------------------------------------------------
def load_keyframe_manifest(job_dir: Path) -> Optional[dict]:
    """بيان اللقطات ``{filename: entry}`` أو ``None`` عند الغياب/التلف/التكرار."""
    path = Path(job_dir) / "keyframes.json"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        entries = stored.get("keyframes", [])
        if not isinstance(entries, list):
            return None
    except Exception:                                   # noqa: BLE001
        return None
    manifest: dict = {}
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("filename"):
            return None
        name = Path(str(entry["filename"])).name
        if name in manifest:
            # مكرّر: الأخير كان يفوز فيُدخل الأصل بأعلام مزوّرة آمنة.
            logger.warning(f"بيان لقطات مكرّر الاسم «{name}» — يُرفض كلّه.")
            return None
        manifest[name] = entry
    return manifest


def figure_is_safe(entry: Optional[dict], image_path: Optional[Path], *,
                   anonymize: bool, withhold: bool) -> bool:
    """هل يجوز خروج هذه اللقطة في مستند/تصدير؟ غياب الدليل = لا."""
    if image_path is None:
        return False
    if not (anonymize or withhold):
        return True
    if entry is None:
        return False
    if entry.get("sensitive") or entry.get("redaction_failed"):
        return False
    if not entry.get("privacy_scanned"):
        return False
    # إثبات خوارزمية أقدم باطل ولو صدقت أعلامه وبصمته: البايتات نفسها
    # التي «مُوّهت» أمس قد تحمل وجهًا/اسمًا فوّته حارس الأمس ويلتقطه
    # حارس اليوم (T-03 على v1.30.25). الغياب = قديم قبل الختم = باطل.
    if str(entry.get("redaction_algorithm") or "") \
            != REDACTION_ALGORITHM_VERSION:
        return False
    if anonymize and not entry.get("redacted"):
        return False
    if anonymize and entry.get("ocr_inconclusive"):
        return False
    # الأعلام وحدها لا تكفي: بايتات اليوم يجب أن تطابق ما فُحص ومُوِّه.
    # تبديل الملف بالأصل بعد الفحص (أو أعلام مزوّرة بلا بصمة) يُحجب.
    if not _checksum_matches(image_path, entry.get("checksum")):
        return False
    return True


DERIVED_FILENAME = "derived_images.json"


def register_derived_image(images_dir: Path, filename: str,
                           parent_filename: str) -> None:
    """يسجّل صورة مشتقّة (قصّ تركيز) ببصمتها وأمّها — بوابة إعادة البناء
    كانت تحجب القصّ المشروع لأنه غير مسجّل، أو تقبله بلا تحقق."""
    images_dir = Path(images_dir)
    path = safe_image_path(images_dir, filename)
    if path is None:
        return
    registry_path = images_dir.parent / DERIVED_FILENAME
    registry: dict = {}
    if registry_path.is_file() and not registry_path.is_symlink():
        try:
            registry = json.loads(registry_path.read_text(encoding="utf-8"))
            if not isinstance(registry, dict):
                registry = {}
        except Exception:                               # noqa: BLE001
            registry = {}
    registry[Path(filename).name] = {
        "parent": Path(parent_filename).name,
        "checksum": image_checksum(path),
    }
    try:
        atomic_write_text(registry_path,
                          json.dumps(registry, ensure_ascii=False, indent=2))
    except OSError as exc:
        logger.warning(f"تعذّر تسجيل الصورة المشتقّة: {exc}")


def _derived_is_safe(images_dir: Path, filename: str, manifest: dict, *,
                     anonymize: bool, withhold: bool) -> bool:
    registry_path = Path(images_dir).parent / DERIVED_FILENAME
    if registry_path.is_symlink() or not registry_path.is_file():
        return False
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        record = registry.get(Path(filename).name) or {}
    except Exception:                                   # noqa: BLE001
        return False
    path = safe_image_path(images_dir, filename)
    parent_name = str(record.get("parent") or "")
    parent_path = safe_image_path(images_dir, parent_name)
    return bool(
        path is not None and parent_path is not None
        and _checksum_matches(path, record.get("checksum"))
        and figure_is_safe(manifest.get(parent_name), parent_path,
                           anonymize=anonymize, withhold=withhold))


def _withheld_screen_text_note(block, entry, *, anonymize: bool):
    """كتلة ملاحظة بنص شاشة لقطة محجوبة، أو ``None`` إن لم يثبت أمانه.

    النص وحده لا الصورة: يشترط بيانًا يثبت فحص اللقطة، وحساسية ليست
    شاشة دخول/أسماء طلاب (نصّهما هو التسريب نفسه)، ونصًّا باقيًا بعد
    تنقية اليوم. وجه/شبكة اجتماع في الصورة لا يمنعان نصًّا منقّى.
    """
    if entry is None or not entry.get("privacy_scanned"):
        return None
    sensitive = {str(s) for s in (entry.get("sensitive") or [])}
    if sensitive & {"login", "student_names"}:
        return None
    text = scrub_value(getattr(block, "ocr_text", "") or "",
                       detect_names=anonymize).strip()
    if not text:
        return None
    stamp = block.timestamp
    when = (f" عند {int(stamp) // 60:02d}:{int(stamp) % 60:02d}"
            if stamp is not None else "")
    return block.model_copy(update={
        "kind": "note",
        "text": f"نص الشاشة{when} (حُجبت اللقطة): {text}",
        "image_filename": None, "image_id": None,
        "caption": "", "ocr_text": ""})


def gate_plan_figures(plan, job_dir: Path, images_dir: Path, *,
                      anonymize: bool, withhold: bool,
                      manifest_required: bool = True,
                      show_screen_text: bool = False):
    """نسخة خطة بلا لقطات غير آمنة. يعيد ``(plan, dropped)``.

    ``manifest_required`` (إعادة بناء/دمج/مهمة كاملة): غياب البيان أو
    تلفه يحجب كل اللقطات متى فُعّلت الحماية — إغلاق fail-open. بدونه
    (مصدّر مباشر بلا مهمة، كدليل «سجّلني») يُفرض البيان إن وُجد فقط،
    وتبقى حراسة المسار/الرابط/EXIF في المصدّرات نفسها.

    ``show_screen_text`` (D-305): مفتاح إظهار نص الشاشة كان بلا أثر
    متى حُجبت اللقطة، لأن النص يعيش داخل كتلة الشكل المحذوفة. لقطة
    محجوبة نصّها مفحوص ومنقّى (بيان يثبت الفحص، وليست شاشة دخول/
    أسماء طلاب) تتحول كتلة ملاحظة بنص الشاشة وحده — الصورة محجوبة
    والمفتاح له أثر متسق في كل صيغة تمرّ بهذه البوابة.
    """
    if plan is None:
        return None, 0
    guarded = bool(anonymize or withhold)
    manifest = load_keyframe_manifest(job_dir) if guarded else None
    if guarded and manifest is None and not manifest_required:
        # لا بيان أصلًا في هذا السياق: لا حجب جماعي، لكن صورة برابط
        # رمزي/خارج المجلد تُحجب في كل حال.
        manifest = {}
        require_entry = False
    else:
        require_entry = guarded
    clean = plan.model_copy(deep=True)
    dropped = 0
    dropped_ids: list = []
    for section in clean.sections:
        kept = []
        for block in section.blocks:
            if block.kind == "figure" and block.image_filename:
                path = safe_image_path(images_dir, block.image_filename)
                entry = (manifest or {}).get(
                    Path(block.image_filename).name)
                safe = path is not None and (
                    not require_entry or figure_is_safe(
                        entry, path, anonymize=anonymize, withhold=withhold)
                    or _derived_is_safe(
                        images_dir, block.image_filename, manifest or {},
                        anonymize=anonymize, withhold=withhold))
                if not safe:
                    dropped += 1
                    if block.image_id is not None:
                        dropped_ids.append(block.image_id)
                    note = _withheld_screen_text_note(
                        block, entry, anonymize=anonymize) \
                        if show_screen_text else None
                    if note is not None:
                        kept.append(note)
                    continue
                block.image_filename = Path(block.image_filename).name
            kept.append(block)
        section.blocks = kept
    if dropped:
        # حساب ADR-010 يبقى صادقًا: المحجوبة مسجّلة لا ضائعة صامتًا.
        omitted = list(getattr(clean, "figures_omitted", []) or [])
        for image_id in dropped_ids:
            if image_id not in omitted:
                omitted.append(image_id)
        clean.figures_omitted = omitted
        clean.total_figures_out = len({
            block.image_id for section in clean.sections
            for block in section.blocks
            if block.kind == "figure" and block.image_id is not None})
        logger.warning(
            f"بوابة الخصوصية: حُجبت {dropped} لقطة غير مفحوصة/حساسة/"
            "غير مطابقة البصمة عن المخرجات.")
    return clean, dropped


# ---------------------------------------------------------------------
# تنقية نصّ الخطة/التفريغ/الحزمة
# ---------------------------------------------------------------------
def scrub_value(text: object, names: Iterable[str] = (),
                *, detect_names: bool = True) -> str:
    from video.sensitive import scrub_sensitive_text

    return scrub_sensitive_text(str(text or ""), names,
                                detect_names=detect_names)


def scrub_plan(plan, *, anonymize: bool = True,
               names: Iterable[str] = ()):
    """نسخة خطة منقّاة النصّ كلّه. بلا إخفاء أسماء تبقى الأسرار محذوفة."""
    if plan is None:
        return None
    clean = plan.model_copy(deep=True)
    if not anonymize:
        # الأسرار/البريد/الهاتف لا تخرج ولو عطّل المستخدم إخفاء الأسماء.
        names = ()
    clean.title = scrub_value(clean.title, names, detect_names=anonymize)
    clean.subtitle = scrub_value(clean.subtitle, names, detect_names=anonymize)
    clean.abstract = scrub_value(clean.abstract, names, detect_names=anonymize)
    clean.key_points = [scrub_value(p, names, detect_names=anonymize) for p in clean.key_points]
    clean.quality_warnings = [scrub_value(w, names, detect_names=anonymize)
                              for w in clean.quality_warnings]
    for section in clean.sections:
        section.title = scrub_value(section.title, names, detect_names=anonymize)
        section.summary = scrub_value(section.summary, names, detect_names=anonymize)
        for block in section.blocks:
            block.text = scrub_value(block.text, names, detect_names=anonymize)
            block.bullets = [scrub_value(b, names, detect_names=anonymize) for b in block.bullets]
            block.caption = scrub_value(block.caption, names, detect_names=anonymize)
            block.ocr_text = scrub_value(block.ocr_text, names, detect_names=anonymize)
    _gate_garbage_text(clean)
    return clean


#: بديل فقرة خام أُسقطت عند بوابة التصدير — صريح لا صامت.
RAW_LATIN_PLACEHOLDER = (
    "[حُذف مقطع غير مُعاد صياغته بالعربية من هذا الموضع — "
    "راجع التسجيل عند هذا التوقيت.]")


def _gate_garbage_text(plan) -> None:
    """حارس أخير Q-2 عند كل مصدّر: صفر عنوان قمامة وصفر فقرة خام.

    الإصلاح الأصلي عند المنبع (المخطّط/الصياغة)، لكن خطة محفوظة قديمة
    تُعاد بناؤها بـ``--rebuild`` تحمل قمامة أمس: «@ = Firefox Edit View
    History Bookmarks» عنوانًا وشظية إنجليزية فقرةً. هذه البوابة تمرّ
    بها كل صيغة (Word/PDF/إنفوجرافيك/شرائح/HTML/SCORM) فلا تنساها
    صيغة. الفقرة اللاتينية تُستبدل فقط في مستند عربي الغالبية —
    مستند إنجليزي مقصود لا يُفرَّغ.
    """
    from document.titles import is_garbage_title, looks_like_raw_latin

    if is_garbage_title(plan.title):
        plan.title = "تفريغ تسجيل"
    body = " ".join(
        [plan.abstract or ""]
        + [f"{s.title} {s.summary}" for s in plan.sections]
        + [b.text for s in plan.sections for b in s.blocks])
    arabic = sum(1 for ch in body if "؀" <= ch <= "ۿ")
    latin = sum(1 for ch in body if ch.isascii() and ch.isalpha())
    # مستند عربي فيه قسم خام إنجليزي طويل قد تتجاوز لاتينيّته عربيّته؛
    # العتبة ثلث الحروف عربية على الأقل، ومستند إنجليزي مقصود
    # (ملخّصه العربي وحده) دونها بكثير.
    arabic_doc = arabic >= 80 and arabic * 2 >= latin
    ordinals = ("الأول", "الثاني", "الثالث", "الرابع", "الخامس", "السادس",
                "السابع", "الثامن", "التاسع", "العاشر", "الحادي عشر",
                "الثاني عشر")
    for index, section in enumerate(plan.sections, start=1):
        if is_garbage_title(section.title):
            name = ordinals[index - 1] if index <= len(ordinals) else str(index)
            stamp = section.start_timestamp or 0.0
            section.title = (f"القسم {name} — من "
                             f"{int(stamp) // 3600:02d}:"
                             f"{int(stamp) % 3600 // 60:02d}:"
                             f"{int(stamp) % 60:02d}")
            logger.warning(
                f"عنوان قسم قمامة استُبدل بترتيبي عند التصدير: {section.title}")
        if arabic_doc and looks_like_raw_latin(section.summary):
            section.summary = ""
        for block in section.blocks:
            if block.caption and is_garbage_title(block.caption):
                stamp = block.timestamp or section.start_timestamp or 0.0
                block.caption = (f"لقطة عند {int(stamp) // 3600:02d}:"
                                 f"{int(stamp) % 3600 // 60:02d}:"
                                 f"{int(stamp) % 60:02d}")
            if not arabic_doc:
                continue
            if block.kind in ("paragraph", "step", "note") \
                    and looks_like_raw_latin(block.text):
                block.text = RAW_LATIN_PLACEHOLDER
            block.bullets = [b for b in block.bullets
                             if not looks_like_raw_latin(b)]


def scrub_metadata(metadata, *, anonymize: bool = True,
                   names: Iterable[str] = ()):
    """ميتاداتا بلا اسم شخص في اسم المصدر/مساره (غلاف وبيانات وصفية)."""
    if metadata is None:
        return None
    clean = metadata.model_copy(deep=True)
    if anonymize:
        filename = scrub_value(clean.filename, names, detect_names=anonymize)
        clean.filename = filename
        clean.path = Path(filename)
    return clean


def scrub_transcript(transcript, *, anonymize: bool = True,
                     names: Iterable[str] = ()):
    """نسخة تفريغ منقّاة للترجمات/النصّ المصدَّر (الأصل المحفوظ لا يُمسّ)."""
    clean = transcript.model_copy(deep=True)
    clean.full_text_raw = scrub_value(clean.full_text_raw, names, detect_names=anonymize)
    clean.full_text_clean = scrub_value(clean.full_text_clean, names, detect_names=anonymize)
    for segment in clean.segments:
        segment.text_raw = scrub_value(segment.text_raw, names, detect_names=anonymize)
        segment.text_clean = scrub_value(segment.text_clean, names, detect_names=anonymize)
        if anonymize and getattr(segment, "speaker", None):
            segment.speaker = scrub_value(segment.speaker, names, detect_names=anonymize)
        for word in segment.words or []:
            word.word = scrub_value(word.word, names, detect_names=anonymize)
    for word in clean.words or []:
        word.word = scrub_value(word.word, names, detect_names=anonymize)
    return clean


def scrub_study_pack(pack, *, anonymize: bool = True,
                     names: Iterable[str] = ()):
    if pack is None:
        return None
    clean = pack.model_copy(deep=True)
    clean.title = scrub_value(clean.title, names, detect_names=anonymize)
    clean.dropped = [scrub_value(d, names, detect_names=anonymize) for d in clean.dropped]
    clean.failures = [scrub_value(f, names, detect_names=anonymize) for f in clean.failures]
    for objective in clean.objectives:
        objective.text = scrub_value(objective.text, names, detect_names=anonymize)
    for term in clean.glossary:
        term.term = scrub_value(term.term, names, detect_names=anonymize)
        term.definition = scrub_value(term.definition, names, detect_names=anonymize)
    for question in clean.questions:
        question.question = scrub_value(question.question, names, detect_names=anonymize)
        question.options = [scrub_value(o, names, detect_names=anonymize) for o in question.options]
        question.answer = scrub_value(question.answer, names, detect_names=anonymize)
        question.explanation = scrub_value(question.explanation, names, detect_names=anonymize)
    for card in clean.flashcards:
        card.front = scrub_value(card.front, names, detect_names=anonymize)
        card.back = scrub_value(card.back, names, detect_names=anonymize)
    return clean


def sanitized_output_stem(stem: str, *, anonymize: bool = True) -> str:
    """اسم مخرج بلا اسم شخص/سرّ حين يُفعَّل الإخفاء."""
    if not anonymize:
        return stem
    cleaned = scrub_value(stem)
    # D-328: علامة الحجب نفسها لا تخرج في اسم ملف العميل (انتهى اسم
    # SCORM حيًا «-محذوف.scorm.zip»). تُحذف العلامة وفواصلها المعلّقة
    # كليًا بدل استبدالها بكلمة «محذوف».
    cleaned = re.sub(r"[\s\-_]*\[[^\]]*محذوف[^\]]*\][\s\-_]*", " ", cleaned)
    cleaned = " ".join(cleaned.split()).strip(" .-_")
    return cleaned or "دليل"


def strip_referenced_images_in_place(plan, images_dir) -> int:
    """يجرّد EXIF اللقطات المرجعية في مكانها قبل مولّد يضمّن الخام.

    مولّد Word خارج هذه البوابة ويضمّن الملف كما هو؛ تجريد الأصل في
    مجلد المهمة يمنع خروج EXIF في DOCX، ويُحدَّث بيان البصمات حتى لا
    تُحجب اللقطة في تصدير لاحق. الفشل يبقي الملف كما هو (ستحجبه
    البوابة إن لم يطابق البيان).
    """
    images_dir = Path(images_dir)
    stripped: dict[str, str] = {}
    for section in plan.sections:
        for block in section.blocks:
            if block.kind != "figure" or not block.image_filename:
                continue
            name = Path(block.image_filename).name
            if name in stripped:
                continue
            path = safe_image_path(images_dir, block.image_filename)
            if path is None:
                continue
            data = stripped_image_bytes(path)
            if data is None:
                continue
            if data != path.read_bytes():
                atomic_write_bytes(path, data)
            stripped[name] = hashlib.sha256(
                path.read_bytes()).hexdigest()[:16]
    if stripped:
        manifest_path = images_dir.parent / "keyframes.json"
        if manifest_path.is_file() and not manifest_path.is_symlink():
            try:
                payload = json.loads(
                    manifest_path.read_text(encoding="utf-8"))
                changed = False
                for entry in payload.get("keyframes", []):
                    name = Path(str(entry.get("filename", ""))).name
                    if name in stripped and entry.get("checksum") != stripped[name]:
                        entry["checksum"] = stripped[name]
                        changed = True
                if changed:
                    atomic_write_text(manifest_path, json.dumps(
                        payload, ensure_ascii=False, indent=2))
            except Exception as exc:
                logger.warning("تعذّر تحديث بصمات البيان بعد التجريد: %s", exc)
    return len(stripped)


_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}


def _mark_purged_in_manifest(job_dir: Path, names) -> None:
    """يسجّل الحذف المقصود في ``keyframes.json`` (D-258).

    بلا هذا الختم يرى الاستئناف اللقطات المحذوفة «صورًا مفقودة»
    فيعيد استخراجها وبناء الخطة في كل تشغيل، ثم يحذفها من جديد —
    حلقة لا تنتهي. الختم يجعل الغياب حالة مقصودة موثّقة.
    """
    path = Path(job_dir) / "keyframes.json"
    if path.is_symlink() or not path.is_file():
        return
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        entries = stored.get("keyframes", [])
        if not isinstance(entries, list):
            return
        wanted = set(names)
        changed = False
        for entry in entries:
            if (isinstance(entry, dict)
                    and Path(str(entry.get("filename", ""))).name in wanted
                    and not entry.get("purged_unproven")):
                entry["purged_unproven"] = True
                changed = True
        if changed:
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(stored, ensure_ascii=False,
                                      indent=2), encoding="utf-8")
            tmp.replace(path)
    except Exception:                                   # noqa: BLE001
        logger.warning("تعذّر ختم حذف اللقطات في بيانها — الاستئناف "
                       "قد يعيد استخراجها.", exc_info=True)


def purge_unproven_keyframe_files(job_dir: Path, images_dir: Path, *,
                                  anonymize: bool, withhold: bool) -> int:
    """يحذف كل ملف صورة خام غير مثبت الأمان من مجلد اللقطات (D-258).

    حيًّا على v1.30.29 (2026-12-26): إعادة بناء Perform فحصت/أعادت
    كتابة 16 لقطة مرجعية في الخطة وبقيت 25 لقطة خام قديمة لم تُمسّ
    في مجلد مخرجات العميل — البوابة تحكم ما يدخل المستند، لا ما
    يبقى ملفًّا خامًا بجوار المخرجات. العقد fail-closed: متى فُعّلت
    الحماية (تمويه/حجب) لا يبقى في ``keyframes/`` إلا ملف مثبت
    ببيان وبصمة بايتات وختم خوارزمية حالي (أو مشتقّ مثبت من أمّ
    آمنة)؛ كل ما عداه — غير مسجّل، بصمة غير مطابقة، حساس محجوب،
    فحص فاشل/غير حاسم، رابط رمزي — يُحذف. بلا حماية مفعّلة لا حذف.
    يعيد عدد المحذوفات؛ فشل حذف ملف يُرفع لا يُبتلع صامتًا.
    """
    if not (anonymize or withhold):
        return 0
    images_dir = Path(images_dir)
    if images_dir.is_symlink() or not images_dir.is_dir():
        return 0
    manifest = load_keyframe_manifest(Path(job_dir)) or {}
    purged = 0
    purged_names: list = []
    for path in sorted(images_dir.iterdir()):
        if path.suffix.lower() not in _IMAGE_SUFFIXES:
            continue
        if path.is_symlink():
            path.unlink()
            purged += 1
            purged_names.append(path.name)
            continue
        if not path.is_file():
            continue
        if figure_is_safe(manifest.get(path.name), path,
                          anonymize=anonymize, withhold=withhold):
            continue
        if _derived_is_safe(images_dir, path.name, manifest,
                            anonymize=anonymize, withhold=withhold):
            continue
        path.unlink()
        purged += 1
        purged_names.append(path.name)
    if purged_names:
        _mark_purged_in_manifest(Path(job_dir), purged_names)
    if purged:
        logger.warning(
            f"حُذفت {purged} لقطة خام غير مثبتة الأمان من مجلد "
            "اللقطات (D-258 fail-closed).")
    return purged
