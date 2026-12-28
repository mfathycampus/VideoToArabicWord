"""خصوصية لقطات «سجّلني»: تسلسل تمويه الفيديو نفسه، محليًّا، fail-closed.

قرار محمد 2026-12-25: «سجّلني» يستفيد من كود تمويه الفيديوهات القائم.
لكل لقطة خطوة والإطار الأخير، بالترتيب نفسه في
``core/pipeline_media._run_ocr`` (فرع ``anonymize_names``):

1. OCR محلي Tesseract المدمج (``ara+eng``، تمريرتا psm 3 + psm 11)
   عبر ``video.ocr.extract_text_and_words`` — الصورة لا تخرج من الجهاز.
2. ``video.redact.redact_keyframe(strict=True)`` — أسماء وأفاتار ملاصق.
3. ``video.sensitive.find_sensitive_boxes`` + ``find_qr_boxes`` —
   هوية/جوال/بريد/IBAN/روابط/QR/قيمة سرّية ظاهرة.
4. وجوه ``video.faces`` بالحكم نفسه في مسار الفيديو: وجه/وجوه صغيرة
   داخل محتوى تُطمس موسّعة وتبقى اللقطة، ووجهان كبيران كبطاقات
   مشاركين أو وجه مع أحرف كنية/اسم بطاقة مقصوص أو شبكة اجتماع
   تُحجب الصورة كلها.
5. ``video.redact.student_table_guard`` — جدول أسماء تعذّر إثبات
   تغطيته يُحجب كله.

فجوتا مسار الفيديو لا تُورثان هنا (معايير قبول T-15): كاشف وجوه غير
متاح (``detect_faces`` يعيد ``None``) أو غياب حزمة ``ara`` أو OCR فاشل
أو فارغ تمامًا = **الصورة تُحجب** بتحذير معلن، والخطوة تبقى بنصها
ورقمها. لا صورة تُنشر بلا فحص حاسم.

الصورة الخام لا تستقر على القرص: ``redact_bytes`` يعمل على ملف مؤقت
يُحذف حتمًا في ``finally``، والمستدعي لا يكتب ``shots/*.png`` إلا
بالبايتات المموّهة. الأسماء المكتشفة تعيش في الذاكرة فقط لتنقية
النصوص المرافقة، ولا تُسجَّل ولا تُحفظ (السجل أعداد فقط).

حدود معلنة: كاشف YuNet يفوّت الوجوه الجانبية والصغيرة جدًّا (أصغر من
1.5٪ من عرض اللقطة تُستبعد في ``video.faces.detect_faces``)، وOCR قد
يفوّت اسمًا بخط/لون شاذ خارج سياق جدول/قائمة. لا ادعاء ضمان مطلق —
المراجعة البشرية قبل المشاركة تبقى.
"""
from __future__ import annotations

import logging
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

#: تسمية عامة تحل محل اسم شخص كان اسمَ العنصر المنقور.
GENERIC_LABEL_AR = "العنصر المحدد في الصورة"
GENERIC_LABEL_EN = "the marked item in the picture"
GENERIC_WINDOW_AR = "النافذة"
GENERIC_WINDOW_EN = "the window"

_PLACEHOLDER = re.compile(
    r"\[(?:اسم|بريد|رقم|سر|رابط)[^\]]*محذوف[^\]]*\]|\[اسم محذوف\]")


@dataclass
class ShotOutcome:
    """نتيجة فحص لقطة واحدة. ``ok=False`` = تُحجب الصورة كلها."""

    ok: bool
    #: سبب الحجب برمز ثابت (للسجل/الاختبار) — بلا أي اسم مكتشف.
    reason: str = ""
    #: الأسماء/الرموز المكتشفة لتنقية النصوص — ذاكرة فقط، لا تُحفظ.
    names: Tuple[str, ...] = ()
    faces: int = 0
    sensitive: int = 0

    @property
    def withheld(self) -> bool:
        return not self.ok


#: سبب الحجب ← ما يراه المستخدم وعلاجه. T-15 على v1.30.21: خمس
#: خطوات بصفر صورة وتحذير عام واحد لا يسمّي السبب، فلا يعرف أحد
#: هل العطل OCR أم كاشف الوجوه أم الشاشة نفسها.
REASON_AR = {
    "ocr_arabic_missing": "حزمة لغة OCR العربية/الإنجليزية غير متاحة في الحزمة",
    "ocr_failed": "تعذّرت قراءة الصورة بـOCR المحلي",
    "ocr_empty": "لم يقرأ OCR أي نص في الصورة فلا دليل على نظافتها",
    "face_detector_unavailable": "كاشف الوجوه غير متاح في الحزمة",
    "meeting_grid": "الصورة شبكة اجتماع/وجوه متعددة",
    "student_table_unproven": "جدول أسماء تعذّر إثبات تغطية تمويهه",
    "name_blur_failed": "تعذّر طمس اسم مكتشف",
    "sensitive_blur_failed": "تعذّر طمس معلومة حساسة مكتشفة",
    "face_blur_failed": "تعذّر طمس وجه مكتشف",
    "redact_failed": "تعذّر فحص الخصوصية محليًا",
    "masking_gate": ("بوابة التمويه: بيان حساس ما زال مقروءًا "
                     "في اللقطة بعد التمويه فحُجبت صورتها"),
}


def reason_ar(reason: str) -> str:
    return REASON_AR.get(reason or "", REASON_AR["redact_failed"])


@dataclass
class ShotRedactor:
    """يموّه لقطة واحدة بالتسلسل الكامل. القابلات للحقن للاختبارات.

    الافتراضي هو مسار الإنتاج المحلي كله؛ حقن ``ocr`` وحده في اختبار
    يعني أن فحص اللغات مسؤولية الاختبار (يُحقن ``languages`` معه إن
    أراد اختبار غياب العربية).
    """

    ocr: Optional[Callable[[Path], Tuple[str, List[dict]]]] = None
    #: قراءة بوابة التمويه الأخيرة بعد الطمس؛ افتراضيًا OCR نفسه
    #: على البايتات النهائية. منفصلة للحقن لأنها قراءة ثانية
    #: لبايتات تغيّرت، لا تكرار للقراءة الأولى.
    final_ocr: Optional[Callable[[Path], Tuple[str, List[dict]]]] = None
    face_detector: Optional[Callable[[Path], Optional[List[dict]]]] = None
    qr_detector: Optional[Callable[[Path], List[dict]]] = None
    languages: Optional[Callable[[], Sequence[str]]] = None
    _languages_ok: Optional[bool] = field(default=None, repr=False)
    _cache: dict = field(default_factory=dict, repr=False)

    # ------------------------------------------------------------ واجهة
    def preflight(self) -> str:
        """سبب تعذّر فحص أي لقطة قبل بدء التسجيل، أو ``""`` إن كان جاهزًا.

        T-15: الحجب كان يُكتشف بعد خمس خطوات بصفر صورة. الفحص هنا
        قبل أول نقرة: لغة OCR وكاشف الوجوه، فيُعلن العطل وعلاجه
        (إعادة تثبيت الحزمة) بدل دليل بلا صور.
        """
        try:
            if not self._arabic_available():
                return "ocr_arabic_missing"
            if self.face_detector is None:
                from video.faces import detector_available

                if not detector_available():
                    return "face_detector_unavailable"
        except Exception:                       # noqa: BLE001 - fail-closed
            return "redact_failed"
        return ""

    def redact_bytes(self, png: bytes) -> Tuple[Optional[bytes], ShotOutcome]:
        """بايتات PNG خام ← (بايتات مموّهة أو None عند الحجب، النتيجة).

        الخام يعيش في ملف مؤقت يُحذف حتمًا؛ لا يُكتب في مجلد الرحلة.
        إطار مكرر حرفيًّا (خطوات متتالية على الشاشة نفسها) يعيد نتيجة
        فحصه الأول — التمويه حتمي على البايتات نفسها.
        """
        import hashlib

        key = hashlib.sha256(png).hexdigest()
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        handle = tempfile.NamedTemporaryFile(
            prefix="maeen-shot-", suffix=".png", delete=False)
        tmp = Path(handle.name)
        try:
            with handle:
                handle.write(png)
            outcome = self.redact_file(tmp)
            result = (tmp.read_bytes() if outcome.ok else None, outcome)
        except Exception:                       # noqa: BLE001 - fail-closed
            logger.warning("تعذّر فحص لقطة سجّلني — حُجبت صورتها.")
            result = (None, ShotOutcome(ok=False, reason="redact_failed"))
        finally:
            tmp.unlink(missing_ok=True)
        if len(self._cache) < 64:
            self._cache[key] = result
        return result

    def redact_file(self, path: Path) -> ShotOutcome:
        """يموّه ملف صورة في مكانه، أو يعيد حجبًا فلا يُستعمل الملف.

        الملف ملك المستدعي (مؤقت أو نسخة تصدير)؛ عند الحجب عليه حذفه
        أو عدم نشره — لا يُعاد ملف «مموّه جزئيًّا» كأنه آمن.
        """
        names: List[str] = []
        try:
            if not self._arabic_available():
                return ShotOutcome(ok=False, reason="ocr_arabic_missing")
            text, words = self._run_ocr(path)
            if not words and not str(text).strip():
                # نجاح لم يُقرأ فيه شيء ليس دليل نظافة (ocr_inconclusive).
                return ShotOutcome(ok=False, reason="ocr_empty")
            outcome = self._sequence(path, text, words, names)
            outcome.names = tuple(dict.fromkeys(
                n for n in names if n and n.strip()))
            return outcome
        except _Withhold as hold:
            return ShotOutcome(
                ok=False, reason=hold.reason,
                names=tuple(dict.fromkeys(
                    n for n in names if n and n.strip())))
        except Exception:                       # noqa: BLE001 - fail-closed
            logger.warning("تعذّر تمويه لقطة سجّلني — حُجبت صورتها.")
            return ShotOutcome(
                ok=False, reason="redact_failed",
                names=tuple(dict.fromkeys(
                    n for n in names if n and n.strip())))

    # ------------------------------------------------------------ التسلسل
    def _sequence(self, path: Path, text: str, words: List[dict],
                  names: List[str]) -> ShotOutcome:
        import hashlib

        try:
            read_digest = hashlib.sha256(
                path.read_bytes()).hexdigest()
        except OSError:
            read_digest = ""
        from video.faces import (
            expand_face_boxes,
            expand_initials_boxes,
            is_meeting_grid_faces,
            meeting_grid_evidence,
        )
        from video.redact import blur_boxes, redact_keyframe, student_table_guard
        from video.sensitive import find_qr_boxes, find_sensitive_boxes

        # 2) الأسماء والأفاتار — strict: فشل الطمس حجب لا ابتلاع.
        try:
            _clean, found = redact_keyframe(path, words, text, strict=True)
        except Exception as exc:                # noqa: BLE001
            raise _Withhold("name_blur_failed") from exc
        names.extend(found)

        # 3) الحساس وQR.
        boxes, counts, tokens = find_sensitive_boxes(words)
        qr_boxes = (self.qr_detector(path) if self.qr_detector is not None
                    else find_qr_boxes(path))
        if qr_boxes:
            boxes = boxes + qr_boxes
            counts = dict(counts, qr=len(qr_boxes))
        sensitive = sum(counts.values())
        if boxes:
            try:
                blurred = blur_boxes(path, boxes)
            except Exception as exc:            # noqa: BLE001
                raise _Withhold("sensitive_blur_failed") from exc
            if not blurred:
                raise _Withhold("sensitive_blur_failed")
            names.extend(tokens)

        # 4) الوجوه وشبكة الاجتماع — الحكم نفسه في
        # core/pipeline_media._guard_faces حتى لا يختلف المساران:
        # T-15 على v1.30.22 حجب أي وجهين مهما صغرا، ومرّر وجهًا مع
        # أحرف كنية بعد طمس الوجه وحده فبقيت الأحرف تعرّف بصاحبها.
        evidence = meeting_grid_evidence(words, str(text))
        faces = self._detect_faces(path)
        if faces is None:
            # غير معروف ≠ لا وجوه. في سجّلني: حجب، لا مرور صامت.
            raise _Withhold("face_detector_unavailable")
        image_width = 0
        try:
            from PIL import Image

            with Image.open(path) as image:
                image_width = image.width
        except Exception:                       # noqa: BLE001
            image_width = 0
        # الحكم نفسه في _guard_faces: اسم مقصوص مع وجه = بطاقة تُحجب؛
        # أحرف منفردة بصناديق (CE/EN حاسبة Seven) تُطمس مع الوجه
        # وتبقى اللقطة؛ أحرف بلا صندوق لا تُطمس فتُحجب fail-closed.
        initials_boxes = evidence.get("initials_boxes") or []
        large_face = bool(faces) and (
            not image_width
            or any(f["width"] >= 0.04 * image_width for f in faces))
        unlocatable_initials = bool(faces) and (
            evidence.get("truncated", 0) >= 1
            or evidence.get("large_tile_initials", 0) >= 1
            or (large_face and evidence.get("tile_initials", 0) >= 1)
            or (evidence.get("tile_initials", 0) >= 1
                and not initials_boxes))
        if (evidence.get("grid") or unlocatable_initials
                or is_meeting_grid_faces(faces, image_width)):
            # أعداد فقط في السجل — لا نص مكتشف — حتى يُشخَّص الحجب
            # التالي من سببه لا من تخمين (حاسبة أم اجتماع أم كاشف).
            logger.info(
                "سجّلني: حُجبت لقطة شبكة اجتماع "
                f"(دليل {evidence}، وجوه {len(faces)}).")
            raise _Withhold("meeting_grid")
        face_count = 0
        if faces:
            try:
                blurred = blur_boxes(
                    path, expand_face_boxes(faces)
                    + expand_initials_boxes(initials_boxes))
            except Exception as exc:            # noqa: BLE001
                raise _Withhold("face_blur_failed") from exc
            if not blurred:
                raise _Withhold("face_blur_failed")
            face_count = len(faces)

        # 5) حارس جدول الطلاب/الشهادة.
        guard = student_table_guard(words)
        names.extend(guard.get("name_tokens") or [])
        if guard.get("withhold"):
            raise _Withhold("student_table_unproven")

        # 6) بوابة التمويه الصلبة (2026-12-28): إعادة قراءة اللقطة
        # النهائية بعد كل طمس؛ اسم/رقم/بريد/هاتف ما زال مقروءًا =
        # حجب الصورة كلها بسبب مسمى، لا نشرها كما هي.
        from video.masking_gate import scan_final_text

        if self.final_ocr is not None:
            result = self.final_ocr(path)
            if getattr(result, "failed", False):
                raise _Withhold("ocr_failed")
            final_text, final_words = str(result[0]), list(result[1] or [])
        elif read_digest and hashlib.sha256(
                path.read_bytes()).hexdigest() == read_digest:
            # لا طمس غيّر البايتات: قراءة OCR الأولى هي قراءة اللقطة
            # النهائية نفسها؛ فحصها بالكاشف لا يحتاج OCR ثانيًا على
            # البايتات عينها (حاسبة نظيفة حُجبت في CI ‏PR #140).
            final_text, final_words = str(text), list(words)
        else:
            final_text, final_words = self._run_ocr(path)
        hits = scan_final_text(final_text, final_words)
        if hits:
            logger.warning(
                "سجّلني: بوابة التمويه حجبت لقطة (%s).",
                ", ".join(hit.kind for hit in hits))
            raise _Withhold("masking_gate")

        if names or sensitive or face_count:
            logger.info(
                f"سجّلني: مُوّهت لقطة (أسماء {len(set(names))}، "
                f"حساس {sensitive}، وجوه {face_count}).")
        return ShotOutcome(ok=True, faces=face_count, sensitive=sensitive)

    def _run_ocr(self, path: Path) -> Tuple[str, List[dict]]:
        if self.ocr is not None:
            result = self.ocr(path)
        else:
            from video.ocr import extract_text_and_words

            result = extract_text_and_words(path)
        if getattr(result, "failed", False):
            raise _Withhold("ocr_failed")
        text, words = result
        return str(text), list(words or [])

    def _detect_faces(self, path: Path) -> Optional[List[dict]]:
        if self.face_detector is not None:
            return self.face_detector(path)
        from video.faces import detect_faces

        return detect_faces(path)

    def _arabic_available(self) -> bool:
        """``ara+eng`` معًا شرط فحص؛ غياب العربية حجب لا إنجليزية فقط."""
        if self._languages_ok is not None:
            return self._languages_ok
        if self.languages is not None:
            installed = list(self.languages())
        elif self.ocr is not None:
            # OCR محقون في اختبار: اللغات مسؤوليته ما لم يحقنها.
            self._languages_ok = True
            return True
        else:
            from video.ocr import languages

            installed = languages()
        self._languages_ok = "ara" in installed and "eng" in installed
        if not self._languages_ok:
            logger.warning(
                "حزمة لغة OCR العربية/الإنجليزية ناقصة — "
                "تُحجب صور سجّلني بدل نشرها بلا فحص كامل.")
        return self._languages_ok


class _Withhold(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ------------------------------------------------------------ تنقية النصوص
def scrub_label(text: str, names: Iterable[str] = (), *,
                generic: str = GENERIC_LABEL_AR) -> Tuple[str, bool]:
    """اسم عنصر/نافذة ← (نص آمن للحفظ، هل استُبدل بعام؟).

    تسمية واجهة نظيفة («Save As»، «حفظ باسم»، «تقارير الطلاب») تبقى
    حرفيًّا. اسم شخص مكتشف في اللقطة أو معروف الشكل أو بريد/رقم/سرّ
    يُستبدل كله بعام مفهوم — لا «اضغط على «»» مكسورة ولا بقايا اسم.
    """
    raw = " ".join(str(text or "").split())
    if not raw:
        return raw, False
    from video.redact import looks_like_person_name, scrub_names_from_text
    from video.sensitive import scrub_sensitive_text

    known = [n for n in names if n and n.strip()]
    clean = scrub_names_from_text(raw, known) if known else raw
    clean = scrub_sensitive_text(clean, known, detect_names=True)
    clean = " ".join(clean.split()).strip(" -–—|·:،,")
    if (not clean or clean != raw or _PLACEHOLDER.search(clean)
            or looks_like_person_name(raw)
            or looks_like_person_name(clean)):
        return generic, True
    return raw, False


def scrub_title(text: str, names: Iterable[str] = (), *,
                fallback: str = "إجراء مسجَّل") -> str:
    """عنوان رحلة كتبه المستخدم: يُنقّى منه اسم مكتشف/معروف الشكل فقط.

    العنوان النظيف يبقى حرفيًّا (به تُطابَق الرحلة عند إعادة التسجيل).
    D-259: تخمين الأسماء هنا أكل «أيمن واختصار» من عنوان كتبه صاحبه
    («نقر مزدوج وأيمن واختصار نظيف» صار «نقر») — «أيمن» اسمٌ وكلمة
    وصف معًا. العنوان نصّ صاحبه لا نصّ شاشة: يُنقّى منه المكتشف في
    اللقطات والحساس الشكل (بريد/رقم/سر) وحدهما، لا المخمَّن.
    """
    raw = " ".join(str(text or "").split())
    if not raw:
        return fallback
    from video.redact import scrub_names_from_text
    from video.sensitive import scrub_sensitive_text

    known = [n for n in names if n and n.strip()]
    clean = scrub_names_from_text(raw, known) if known else raw
    clean = scrub_sensitive_text(clean, known, detect_names=False)
    clean = _PLACEHOLDER.sub("…", clean)
    clean = " ".join(clean.split()).strip(" -–—|·:،,")
    if clean == raw:
        # لم يُحذف شيء: العنوان كما كتبه صاحبه حرفيًّا (مسافاته أيضًا).
        return str(text).strip()
    return clean or fallback


def scrub_slug(slug: str, names: Iterable[str]) -> str:
    """هوية نافذة (slug) بلا رمز اسم مكتشف — الاستبدال يحفظ التمييز."""
    out = slug
    for name in names:
        for token in str(name).split():
            token = token.strip("،,;:|()[]{}").casefold()
            if len(token) >= 3 and token in out.casefold():
                out = re.sub(re.escape(token), "x", out, flags=re.IGNORECASE)
    return out
