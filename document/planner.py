"""بناء خطة المستند من الخط الزمني — بلا ذكاء اصطناعي.

هذا هو المسار الافتراضي: بنية معقولة تُشتق من الزمن والصور وحدها. وحدة
إعادة الصياغة (اختيارية) تنتج خطة أغنى بنفس الشكل، فيصيّرهما المولّد
بالطريقة نفسها.

ضمانة أساسية محفوظة من ADR-010: كل ``AudioSegment`` يظهر **مرة واحدة
بالضبط**، وكل صورة كذلك. يُفحص في ``assert_lossless``.
"""
from __future__ import annotations

import re
from typing import List, Optional

from config.schemas import (
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    KeyframeMetadata,
    TranscriptionResult,
)
from document.titles import clean_title_candidate
from utils.timestamps import seconds_to_display

# نهايات جُمل عربية — لتجميع المقاطع في فقرات مقروءة
# نهاية جملة عربية أو لاتينية. النسخة السابقة كتبت ``\\s`` داخل سلسلة
# خام، أي شرطة مائلة حرفية متبوعة بحرف s — فكان أحد بديلَي التعبير ميتًا.
_SENTENCE_END = re.compile(r"[.!?؟…]\s*$")

_ORDINALS = ("الأول", "الثاني", "الثالث", "الرابع", "الخامس", "السادس",
             "السابع", "الثامن", "التاسع", "العاشر", "الحادي عشر",
             "الثاني عشر")


#: بديلٌ محايد حين لا يبقى اسمٌ صالح. «تفريغ تسجيل» يصف المستند بصدق،
#: بخلاف «مقطع زمني بدون محتوى» الذي يصف عجز المولّد ويُطبع على الغلاف.
DEFAULT_TITLE = "تفريغ تسجيل"


def _safe_title(title: str) -> str:
    cleaned = " ".join((title or "").split())
    if len(cleaned) < 3:
        return DEFAULT_TITLE
    from ai.rewriter import _is_degenerate_title
    from document.titles import is_garbage_title

    if _is_degenerate_title(cleaned) or is_garbage_title(cleaned):
        return DEFAULT_TITLE
    return cleaned


def _gaps_after(transcript: TranscriptionResult) -> dict:
    """‏{معرّف المقطع: طول السكتة التي تليه}. الأخير سكتته لا نهائية."""
    segments = transcript.segments
    gaps = {}
    for i, segment in enumerate(segments):
        if i + 1 < len(segments):
            gaps[segment.id] = max(0.0, segments[i + 1].start - segment.end)
        else:
            gaps[segment.id] = float("inf")
    return gaps


def _buffer_chars(buffer: List) -> int:
    return sum(len(s.text_clean or s.text_raw) for s in buffer)


def _is_break_point(segment, gap_after: dict) -> bool:
    """هل يصلح هذا المقطع نهايةً لفقرة؟ ترقيمٌ أو سكتة."""
    text = (segment.text_clean or segment.text_raw).strip()
    if _SENTENCE_END.search(text):
        return True
    return gap_after.get(segment.id, 0.0) >= PAUSE_BREAK_SECONDS


# ── تنظيف الخطوات: تعريف واحد للمسارات الثلاثة ─────────────────────────
#
# رُصد في إعادة فحص اليوم 2 أن العيوب نفسها تتكرّر في المحلي والمرئي
# والنصّي لأن كل مسار كان ينظّف وحده: تصحيح ذاتي يخرج خطوتين متناقضتين،
# ترقيم مدمج يضاعف ترقيم المستند، تحذير يخرج خطوة مرقّمة، خطوة واحدة
# بخمسة أفعال، وتكرار شبه حرفي يبقى. القواعد هنا واحدة ويستعملها
# ``ai/visual_author`` و``ai/rewriter`` والمخطّط المحلي، فلا تتباعد.

#: ترقيم مدمج في أول النص: «1.» «١.» «2-» «(2)» «الخطوة 1:»
#: «الخطوة الثانية:» «أولًا:» «•» — المستند يرقّم بنفسه، فبقاء أيٍّ منها
#: ترقيم مزدوج («1. الخطوة 1: راجع…»).
_ENUM_PREFIX = re.compile(
    r"^\s*(?:[•·▪◦*-]\s+)?(?:"
    r"\(\s*(?:\d+|[٠-٩]+)\s*\)\s*[:.\-]?\s*"
    r"|\[\s*(?:\d+|[٠-٩]+)\s*\]\s*[:.\-]?\s*"
    r"|(?:\d+|[٠-٩]+)\s*[.)\-–:]\s*"
    r"|(?:الخطوة|خطوة|step)\s+(?:\d+|[٠-٩]+|الأولى|الثانية|الثالثة|الرابعة|"
    r"الخامسة|السادسة|السابعة|الثامنة|التاسعة|العاشرة)\s*[:.\-]?\s*"
    r"|(?:أولًا|اولا|أولاً|ثانيًا|ثانيا|ثالثًا|ثالثا|رابعًا|رابعا|خامسًا|"
    r"خامسا|أخيرًا|أخيرا)\s*[:،,]\s*"
    r")",
    re.IGNORECASE)

#: أفعال أمرية بصيغها الفصيحة والعامّية الشائعة في الشرح المنطوق.
#: «دوس على» و«قم بإدخال» كانتا تفلتان من القائمة الضيّقة فتخرجان فقرة
#: لا خطوة — خطوة مهمة ساقطة من الترقيم.
IMPERATIVES = (
    "اضغط", "اضغطي", "انقر", "انقري", "دوس", "دوسي", "كبس", "اختر", "اختار",
    "افتح", "أغلق", "اغلق", "ادخل", "أدخل", "اكتب", "حدّد", "حدد", "فعّل",
    "عطّل", "انتقل", "ارجع", "احفظ", "أرسل", "ارسل", "حمّل", "ثبّت", "شغّل",
    "أوقف", "اوقف", "أضف", "اضف", "احذف", "عدّل", "تأكد", "تحقق", "راجع",
    "سجّل", "سجل", "ابحث", "صفِّ", "رتّب", "انسخ", "الصق", "اسحب", "مرّر",
    "حرّك", "حرك", "أعد", "اعد", "قم", "يرجى", "عليك", "لازم", "امسح",
    "غيّر", "بدّل", "أكّد", "اكد", "وافق", "ارفع", "نزّل", "صدّر", "اطبع",
    "شارك", "عيّن", "ضع", "أدخل", "املأ", "اختر", "حدّث", "جدّد", "فعّل",
    "ألغِ", "الغِ", "تجاهل", "انتظر", "تابع", "أكمل", "استعرض", "عاين",
)
_IMPERATIVE_SET = {w.strip("ّ") for w in IMPERATIVES}
# صيغ بلا شدّة كما يكتبها النموذج والتفريغ غالبًا.
_IMPERATIVE_SET |= {"اضغط", "انقر", "اختر", "افتح", "اكتب", "حدد", "فعل",
                    "عطل", "احفظ", "ارسل", "حمل", "ثبت", "شغل", "اضف",
                    "احذف", "عدل", "تاكد", "راجع", "سجل", "ابحث", "رتب",
                    "مرر", "حرك", "غير", "بدل", "اكد", "صدر", "عين", "حدث"}

_DIACRITICS_RE = re.compile(r"[ً-ٰٟـ]")


def _bare(word: str) -> str:
    """الكلمة بلا تشكيل ولا همزات، للمقارنة لا للعرض."""
    word = _DIACRITICS_RE.sub("", word or "")
    return (word.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
            .replace("ة", "ه").replace("ى", "ي").strip("«»\"'()[]،.:؛؟!"))


def strip_enumeration(text: str) -> str:
    """ينزع الترقيم المدمج من أول النص مرارًا («1. الخطوة 1: …»)."""
    out = " ".join((text or "").split())
    for _ in range(3):
        stripped = _ENUM_PREFIX.sub("", out).strip()
        if stripped == out:
            break
        out = stripped
    return out


def _head_word(text: str) -> str:
    words = strip_enumeration(text).split()
    return _bare(words[0]) if words else ""


def is_imperative(text: str) -> bool:
    """هل تبدأ الجملة بفعل أمر (فصيح أو عامّي أو «قم بـ»)؟"""
    cleaned = strip_enumeration(text)
    cleaned = re.sub(r"^(?:ثم|بعدها|بعد ذلك|وبعدها|الآن|الان)[،,]?\s*",
                     "", cleaned)
    if re.match(r"^(?:قم|قومي)\s+ب", cleaned):
        return True
    head = _head_word(cleaned)
    if head.startswith("و") and len(head) > 2:
        head = head[1:]
    return head in _IMPERATIVE_SET


#: تحذير لا يُنفَّذ بل يُنتبه له: يخرج ملاحظة مؤطرة لا خطوة مرقّمة.
#: «لا تضغط Publish قبل مراجعة السعر» خطوةٌ مرقّمة تدعو لفعل ما تنهى عنه.
_WARNING_PREFIX = re.compile(
    r"^\s*(?:⚠\s*)?(?:انتبه|انتبهي|تحذير|تنبيه|احذر|احذري|حذارِ?|"
    r"ملاحظة مهمة|ملحوظة مهمة|خطر)\b\s*[:،]?\s*")
_NEGATED_IMPERATIVE = re.compile(
    r"^\s*(?:لا|لأ|ما)\s+(?:تضغط|تنقر|تدوس|تحذف|تنشر|تفعّل|تفعل|تحفظ|"
    r"ترسل|تغلق|تفتح|تختار|تكتب|تعدّل|تعدل|تضيف|تغيّر|تغير|تمسح|تلغي)\b")


def is_warning(text: str) -> bool:
    cleaned = strip_enumeration(text)
    if _WARNING_PREFIX.match(cleaned):
        return True
    # نهيٌ صريح بلا بديل آمر بعده («لا تضغط X، اضغط Y» تصحيح لا تحذير).
    if _NEGATED_IMPERATIVE.match(cleaned):
        rest = re.split(r"[،,؛;]", cleaned, maxsplit=1)
        if len(rest) > 1 and is_imperative(rest[1]):
            return False
        return True
    return False


#: حركة تافهة لا خطوة: «حرّك الماوس» و«مرّر للأسفل قليلًا» حدٌّ واحد.
#: مرّر إلى موضع مسمّى («مرّر حتى قسم الأسعار») خطوة حقيقية تبقى.
_TRIVIAL = re.compile(
    r"^\s*(?:حرّك|حرك)\s+(?:الماوس|الفأرة|المؤشر)\b"
    r"|^\s*(?:مرّر|مرر)\s+(?:للأسفل|لأعلى|لأسفل|قليلًا|قليلا|شوية|"
    r"لتحت|لفوق)(?:\s+(?:قليلًا|قليلا|شوية))?\s*[.。]?\s*$"
    r"|^\s*انتظر\s+(?:قليلًا|قليلا|شوية|لحظة)\s*[.。]?\s*$")


def is_trivial_action(text: str) -> bool:
    return bool(_TRIVIAL.match(strip_enumeration(text)))


def classify_sentence(text: str) -> str:
    """نوع الجملة في المسار المحلي: step | note | paragraph."""
    cleaned = strip_enumeration(text)
    if not cleaned:
        return "paragraph"
    if is_warning(cleaned):
        return "note"
    if is_trivial_action(cleaned):
        return "paragraph"
    if is_imperative(cleaned):
        return "step"
    # «لا، اضغط Archive بدل Delete» تصحيح آمر لا فقرة.
    lead = _CORRECTION_LEAD.match(cleaned)
    if lead and is_imperative(_CORRECTION_LEAD.sub("", cleaned)):
        return "step"
    return "paragraph"


#: فواصل بين فعلين أمريين داخل جملة واحدة. الخطوة فعل واحد: «افتح
#: Settings ثم اختر Users ثم اضغط Add User» ثلاث خطوات لا واحدة بخمسة
#: أفعال. الفصل فقط حين تبدأ الشطرة التالية بفعل أمر، فلا تنكسر الشروط
#: («اضغط حفظ ثم أغلق النافذة إن ظهرت» تبقى كما هي إن لم يبدأ أمر).
_ACTION_SPLIT = re.compile(
    r"\s+(?:ثم|وبعدها|بعدها|بعد ذلك|ومن ثم)\s+"
    r"|\s*[،,]\s*(?:ثم\s+)?(?=و?(?:"
    + "|".join(sorted(_IMPERATIVE_SET, key=len, reverse=True)) + r")\b)"
    r"|\s+و(?=(?:"
    + "|".join(sorted(_IMPERATIVE_SET, key=len, reverse=True)) + r")\b)")


def split_actions(text: str) -> List[str]:
    """يقسّم خطوة متعدّدة الأفعال إلى خطوات بفعل واحد لكلٍّ منها."""
    cleaned = strip_enumeration(text).strip()
    if not cleaned:
        return []
    parts = [p.strip(" ،,") for p in _ACTION_SPLIT.split(cleaned)
             if p and p.strip(" ،,")]
    if len(parts) <= 1:
        return [cleaned]
    # «لا، اضغط Archive…» ليست فعلين: «لا» تصحيح يلتصق بما بعده.
    if len(parts) > 1 and _bare(parts[0]) in ("لا", "بل", "اقصد", "مش", "مو"):
        parts = [f"{parts[0]}، {parts[1]}"] + parts[2:]
    out: List[str] = []
    for part in parts:
        part = re.sub(r"^و(?=[\u0600-\u06FF])", "", part).strip()
        # شطرة لا تبدأ بأمر تلحق بسابقتها (شرط أو تعليل)، لا خطوة وحدها.
        if out and not is_imperative(part) and not is_warning(part):
            out[-1] = f"{out[-1].rstrip('.')}، {part}"
        else:
            out.append(part)
    # نقطة ختامية واحدة لكل خطوة إن كانت الأصلية منتهية بنقطة.
    if cleaned.endswith("."):
        out = [p if p.endswith(".") else p + "." for p in out]
    return out


#: تصحيح ذاتي: «لا، اضغط Archive بدل Delete» — الصورة النهائية وحدها
#: تبقى، والسابقة المتناقضة تُحذف لا ترافقها.
_CORRECTION_LEAD = re.compile(
    r"^\s*(?:لا|لأ|مش|مو|ليس|بل|أقصد|اقصد|تصحيح)\b\s*[،,:]?\s*")
_INSTEAD = re.compile(
    r"\s*(?:بدلًا?\s+من|بدل|عوضًا?\s+عن|عوض)\s+"
    r"(?:«([^»]+)»|\"([^\"]+)\"|(\S+))")


def _step_key(text: str) -> str:
    """مفتاح مقارنة الخطوة: بلا ترقيم ولا اقتباس ولا كلمات حشو إجرائية."""
    cleaned = strip_enumeration(text).lower()
    cleaned = re.sub(r"[«»\"'()\[\]،.:؛؟!⚠✓]", " ", cleaned)
    words = [_bare(w) for w in cleaned.split()]
    filler = {"زر", "الزر", "لحفظ", "قبل", "المتابعة", "الان", "الآن",
              "مرة", "اخرى", "أخرى", "ثانية"}
    return " ".join(w for w in words if w and w not in filler)


def steps_similar(a: str, b: str) -> bool:
    """تكرار حرفي أو شبه حرفي: «اضغط Save Draft» و«اضغط زر Save Draft
    لحفظ المسودة قبل المتابعة» خطوة واحدة لا خطوتان."""
    ka, kb = _step_key(a), _step_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    wa, wb = set(ka.split()), set(kb.split())
    if not wa or not wb:
        return False
    smaller, larger = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    # الأصغر محتوى في الأكبر كله تقريبًا، والفعل والهدف مشتركان.
    return len(smaller & larger) / len(smaller) >= 0.8 and \
        _head_word(a) == _head_word(b)


def clean_step_sequence(items: List[dict]) -> List[dict]:
    """ينظّف تسلسل كتل (dicts فيها kind/text) في موضعه ويعيد الباقي.

    يطبّق: نزع الترقيم المدمج من كل كتلة نصّية، تقسيم الخطوة متعدّدة
    الأفعال، التحذير ملاحظةً، التصحيح الذاتي بصورته النهائية وحده،
    وإزالة التكرار الحرفي وشبه الحرفي المتتالي (عبر حدود الأقسام إن
    مرّر المتصل التسلسل كاملًا). الكتل غير النصّية تمرّ كما هي.
    """
    expanded: List[dict] = []
    for item in items:
        kind = item.get("kind")
        if kind in ("step", "note", "paragraph", "quote"):
            text = strip_enumeration(item.get("text") or "")
            if kind == "step":
                # «لا تضغط X، اضغط Y» تصحيح بصورته النهائية Y وحدها.
                negated = re.match(
                    r"^\s*(?:لا|لأ)\s+\S+\s+(?:«([^»]+)»|(\S+))[^،,؛;]*"
                    r"[،,؛;]\s*(.+)$", text)
                if negated and is_imperative(negated.group(3)):
                    item = {**item, "_correction_target":
                            negated.group(1) or negated.group(2) or ""}
                    text = negated.group(3).strip()
            if kind == "step" and is_warning(text):
                kind = "note"
            if kind == "step" and is_trivial_action(text):
                kind = "paragraph"
            pieces = split_actions(text) if kind == "step" else [text]
            for piece in pieces:
                if not piece:
                    continue
                piece_kind = "note" if kind == "step" and is_warning(piece) \
                    else kind
                expanded.append({**item, "kind": piece_kind, "text": piece})
        elif kind == "bullets":
            expanded.append({**item, "items": [
                strip_enumeration(i) for i in item.get("items") or []
                if strip_enumeration(i)]})
        else:
            expanded.append(item)

    out: List[dict] = []
    for item in expanded:
        if item.get("kind") == "step":
            text = item["text"]
            instead = _INSTEAD.search(text)
            lead = _CORRECTION_LEAD.match(text)
            forced = item.pop("_correction_target", None)
            if instead or forced is not None or (lead and is_imperative(
                    _CORRECTION_LEAD.sub("", text))):
                # احذف الخطوة السابقة المتناقضة: المستهدفة بـ«بدل X»،
                # أو آخر خطوة بنفس الفعل إن كان التصحيح «لا، …» مجرّدًا.
                target = forced or ""
                if instead:
                    target = next((g for g in instead.groups() if g), "")
                for index in range(len(out) - 1, -1, -1):
                    prev = out[index]
                    if prev.get("kind") != "step":
                        continue
                    if target and _bare(target) not in _bare(prev["text"]) \
                            and target.lower() not in prev["text"].lower():
                        continue
                    if not target and _head_word(prev["text"]) != \
                            _head_word(_CORRECTION_LEAD.sub("", text)):
                        continue
                    del out[index]
                    break
                text = _CORRECTION_LEAD.sub("", text).strip()
                text = _INSTEAD.sub("", text)
                text = re.sub(r"\s{2,}", " ", text).strip(" ،,")
                if text and not text.endswith("."):
                    text += "."
                item = {**item, "text": text}
            # تكرار متتالٍ: لا خطوة أخرى بينهما (شكل أو ملاحظة لا يفصل).
            previous_step = next(
                (b for b in reversed(out) if b.get("kind") == "step"), None)
            between = out[out.index(previous_step) + 1:] \
                if previous_step is not None else []
            if previous_step is not None and not any(
                    b.get("kind") in ("paragraph", "bullets")
                    for b in between) and steps_similar(
                        previous_step["text"], item["text"]):
                continue
        out.append(item)
    return out


_STEP_COUNT_CLAIM = re.compile(r"(\d+|[٠-٩]+)(\s*)(خطوة|خطوات)")
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def correct_step_count(text: str, actual: int) -> str:
    """يصحّح عدد الخطوات المدّعى في الملخّص إلى الفعلي في المستند.

    «دليل من 12 خطوة» والفعلي 13 وعدٌ كاذب على الغلاف؛ الفحص التحذيري
    وحده لا يصلح ما يقرأه المستخدم.
    """
    def replace(match: re.Match) -> str:
        claimed = match.group(1).translate(_AR_DIGITS)
        if claimed.isdigit() and int(claimed) == actual:
            return match.group(0)
        word = "خطوة" if actual == 1 or actual > 10 else "خطوات"
        if actual == 2:
            return word
        return f"{actual}{match.group(2)}{word}"
    return _STEP_COUNT_CLAIM.sub(replace, text or "")


#: عنوان قسم عام لا يعكس مرحلة: «الجزء الأول» و«القسم 2» و«خطوات».
_GENERIC_TITLE = re.compile(
    r"^\s*(?:(?:الجزء|القسم|المرحلة|الباب|الفصل|الخطوة|الخطوات)"
    r"(?:\s+(?:الأول|الثاني|الثالث|الرابع|الخامس|السادس|السابع|الثامن|"
    r"التاسع|العاشر|الأولى|الثانية|الثالثة|\d+|[٠-٩]+))?"
    r"|(?:شرح|دليل)\s+(?:الأول|الثاني|الثالث|الرابع|الخامس|\d+|[٠-٩]+))"
    r"\s*$")


def is_generic_title(title: str) -> bool:
    return bool(_GENERIC_TITLE.match(" ".join((title or "").split())))


#: مصدر الفعل الأمرى لعنوان قسم مشتقّ من أول خطوة فيه.
_VERB_NOUN = {
    "افتح": "فتح", "اختر": "اختيار", "اختار": "اختيار", "اضغط": "الضغط على",
    "دوس": "الضغط على", "انقر": "النقر على", "اكتب": "كتابة",
    "ادخل": "إدخال", "أدخل": "إدخال", "راجع": "مراجعة", "احفظ": "حفظ",
    "اضف": "إضافة", "أضف": "إضافة", "احذف": "حذف", "عدل": "تعديل",
    "عدّل": "تعديل", "تاكد": "التأكد من", "تأكد": "التأكد من",
    "انتقل": "الانتقال إلى", "فعل": "تفعيل", "فعّل": "تفعيل",
    "عطل": "تعطيل", "حدد": "تحديد", "حدّد": "تحديد", "ابحث": "البحث عن",
    "ارسل": "إرسال", "أرسل": "إرسال", "حمل": "تحميل", "ثبت": "تثبيت",
    "شغل": "تشغيل", "اوقف": "إيقاف", "أوقف": "إيقاف", "صدر": "تصدير",
    "صدّر": "تصدير", "اطبع": "طباعة", "غير": "تغيير", "بدل": "تبديل",
    "سجل": "تسجيل", "انسخ": "نسخ", "الصق": "لصق", "اسحب": "سحب",
    "رتب": "ترتيب", "مرر": "التمرير إلى",
}


def derived_section_title(texts: List[str]) -> str:
    """عنوان من أول خطوة: «افتح «Settings»» ← «فتح Settings».

    عنوان مشتقّ من المحتوى أصدق من «الجزء الأول» ومن اسم شخص، ولا
    يخترع مرحلة لم تقع. فارغ إن لا خطوة صالحة.
    """
    for text in texts:
        cleaned = strip_enumeration(text or "")
        if not is_imperative(cleaned):
            continue
        cleaned = re.sub(r"^(?:قم|قومي)\s+ب", "", cleaned)
        words = cleaned.rstrip(".").split()
        if not words:
            continue
        head = _bare(words[0])
        noun = _VERB_NOUN.get(words[0]) or _VERB_NOUN.get(head)
        rest = " ".join(words[1:6]).strip(" ،,.").replace("«", "").replace("»", "")
        rest = re.sub(r"[✓⚠]", "", rest).strip()
        rest = re.sub(r"\s+(?:ثم|وبعدها|بعدها)\b.*$", "", rest)
        if noun and rest:
            return f"{noun} {rest}"[:70].strip()
        if rest:
            return re.sub(r"[«»✓⚠]", "", " ".join(words[:6])).strip(" ،,.")[:70]
    return ""


_GREETING = re.compile(
    r"أهلًا بالجميع|اهلا بالجميع|السلام عليكم|صباح الخير|مساء الخير|"
    r"شكرًا لكم|شكرا لكم|وبكذا خلصنا|بكذا خلصنا|انتهى الشرح|"
    r"حد عنده سؤال|أحد عنده سؤال|فيه أسئلة|في أسئلة")


def _is_greeting_or_closing(text: str) -> bool:
    """تحية أو ختام أو سؤال جانبي بلا محتوى إجرائي — لا يبقى في الدليل."""
    cleaned = " ".join((text or "").split())
    if not cleaned or not _GREETING.search(cleaned):
        return False
    # فيه اسم زرّ أو رقم أو أمر: محتوى، لا تحية.
    if re.search(r"[A-Za-z]{2,}|\d", cleaned) or is_imperative(cleaned):
        return False
    return len(cleaned) <= 160


def _ordinal_title(index: int, timestamp: float) -> str:
    """عنوان قسم مقروء بدل طابع زمني خام.

    «المقطع الزمني 00:00:00» ليس عنوانًا: لا يقول شيئًا عن المحتوى ويجعل
    الفهرس بلا فائدة. الترتيب مع نقطة البداية أوضح، وإعادة الصياغة
    بالذكاء الاصطناعي تستبدله بعنوان حقيقي من المضمون.
    """
    name = _ORDINALS[index - 1] if index <= len(_ORDINALS) else str(index)
    return f"القسم {name} — من {seconds_to_display(timestamp)}"


#: سكتةٌ بهذا الطول تُعدّ نهاية جملة ولو خلا النصّ من نقطة.
#:
#: **لماذا نحتاجها أصلًا:** نموذج التفريغ لا يكاد يضع ترقيمًا على
#: العربية. قياس على 8.5 دقائق حقيقية: 766 كلمة فيها **13 علامة نهاية
#: جملة فقط** — واحدة كل تسع وخمسين كلمة — و8 مقاطع من 97 تنتهي
#: بعلامة. والمُخطِّط يحتاج نحو عشرين نقطة قطع (فقرات + مواضع صور)،
#: فكان يقطع في منتصف الكلام لأن لا خيار له.
#:
#: **ولماذا السكتة صالحة بديلًا:** توزيع الفجوات في التسجيل نفسه
#: ثنائيّ القمّة — الوسيط صفر (المقاطع ملتصقة) ثم 29 فجوة تتجاوز
#: الثانية و22 تتجاوز الثانية والنصف. ليست ضوضاء قياس: هي سكتات
#: المتحدّث الفعلية بين الأفكار. القطع عندها يقرأ طبيعيًّا.
#:
#: القيمة **مقيسة على تسجيل واحد**؛ تسجيل بطيء الإلقاء قد يحتاج أكبر.
PAUSE_BREAK_SECONDS = 1.0

#: أدنى طول فقرة بالحروف. السكتة وحدها لا تكفي للقطع: المتحدّث يسكت
#: بين الجملة والجملة، فالقطع عند كل سكتة يفتّت المستند إلى شظايا.
#: قياس على التسجيل نفسه: القطع عند كل سكتة أعطى 13 فقرة **خمسٌ منها
#: دون هذا الحدّ**، فهبط ``paragraph_balance`` من 85.7٪ إلى 61.5٪.
#: يشترك فيه المُخطِّط والمقياس كي لا يُعاقَب أحدهما بحدٍّ لا يعرفه.
MIN_PARAGRAPH_CHARS = 180

#: كم يُسمح للقسم أن يتجاوز طوله المقرّر انتظارًا لنهاية جملة.
#: بلا سقف، يبتلع نصٌّ بلا علامة ترقيم — وهو وارد جدًّا من نموذج
#: التفريغ — المستندَ كلّه في قسم واحد.
_SECTION_OVERRUN = 1.25

#: كم كتلة نفحص قبل التسليم. القسم الأول قد يفتتحه المحاضر بتحية
#: وبسملة، فالاكتفاء بالكتلة الأولى يفقد العنوان. والتوغّل بعيدًا
#: يأتي بعنوان من وسط القسم لا من مطلعه.
_TITLE_SEARCH_BLOCKS = 3


def _title_from_screen(section: DocumentSection) -> str:
    """أول سطر شاشة يصلح عنوانًا — من أوائل صور القسم."""
    seen = 0
    for block in section.blocks:
        if block.kind != "figure" or not block.ocr_text.strip():
            continue
        seen += 1
        if seen > _TITLE_SEARCH_BLOCKS:
            break
        for line in block.ocr_text.splitlines():
            candidate = clean_title_candidate(line)
            if candidate and not _is_person_text(candidate):
                return candidate
    return ""


def _is_person_text(text: str) -> bool:
    """اسم شخص ليس عنوانًا ولا تعليقًا — ويكشف ما لم يُموَّه.

    رُصد على تسجيل Teams حقيقي: تعليق صورة «Mohame... Hesha — 00:47:26»
    و«My Staff Hanaa» — أسماء مشاركين من نصّ الشاشة صارت تعليقات.
    """
    from video.redact import looks_like_person_name

    return looks_like_person_name(text)


def _section_title(index: int, section: DocumentSection,
                   screen_text_titles: bool = True) -> str:
    """عنوان من نصّ الشاشة، وإلا فالترتيبي.

    كل مستند ينتجه البرنامج كانت عناوينه «القسم الأول — من 00:00:00»:
    تملأ خانة العنوان ولا تقول شيئًا، فالفهرس المبني عليها بلا وظيفة.

    **جرّبتُ مصدرين وأسقطتُ أحدهما، وهذا سبب الإسقاط.**

    *رواية المحاضر*: تبدو المصدر الطبيعي — هي تصف ما يُشرح. وعلى تسجيل
    حقيقي أعطت عناوين مثل «هنتعرف على كيف نخطط وكيف ننزل واجبات»، وهي
    وصفٌ صادق للمحاضرة. لكن العنوان حينئذٍ **منقولٌ حرفيًا من أول
    الفقرة التي تليه مباشرةً**: يقرأ المعلّم الجملة عنوانًا ثم يقرأها
    ثانيةً نصًّا. تلعثمٌ مرئي، ومضاعفةٌ لنصّ التفريغ في المستند —
    كشفها اختبار المصفوفة الذي يفرض ظهور كل جملة **مرّة واحدة**. عنوانٌ
    غير منقول يحتاج صياغةً لا اقتطاعًا، وذلك عمل وحدة إعادة الصياغة لا
    هذا المسار. فأُسقطت الرواية.

    *نصّ الشاشة*: لا يضاعف شيئًا — الـOCR ليس في متن المستند. وعلى
    الشرائح أعلى الشريحة عنوانها حرفيًا. لكنه على تسجيل شاشة يقرأ شريط
    تبويبات المتصفّح وأسماء الإضافات: «Bi Lessons | Chalk - Googke
    Chrome»، «Cy analte Reverso |Free tans». ولذلك يُطفَأ في ملفّ شرح
    البرنامج عبر ``screen_text_titles``.

    فيبقى الترتيبي حيث لا مصدر — وهو ما يقوله المقياس صراحةً الآن بدل
    أن يرفع 100٪ على عناوين مضلِّلة. عنوانٌ ضعيف خير من عنوان مضلِّل.
    """
    if screen_text_titles:
        candidate = _title_from_screen(section)
        if candidate:
            return candidate
    # قسم خطوات بلا عنوان شاشة: عنوان مشتقّ من أول خطوة («فتح
    # Settings») يعكس المرحلة، والترتيبي يبقى للمحاضرة بلا خطوات.
    derived = derived_section_title(
        [b.text for b in section.blocks if b.kind == "step"])
    from document.titles import is_garbage_title

    if derived and not _is_person_text(derived) \
            and not is_garbage_title(derived):
        return derived
    return _ordinal_title(index, section.start_timestamp or 0.0)


def _figure_caption(payload) -> str:
    """تعليق يصف الصورة، وإلا فطابعها الزمني.

    «لقطة عند 00:12:30» يشغل مكان التعليق ولا يقول عن الصورة شيئًا: على
    محاضرة بستين شريحة يعني ستين سطرًا تُحذف يدويًا. ونصّ الشاشة —
    حين يكون OCR مُفعَّلًا — موجود وقت بناء الخطة ولا يُستعمل.
    """
    stamp = seconds_to_display(payload.timestamp)
    for line in (payload.ocr_text or "").splitlines():
        # سطر الشاشة كاملًا لا مقصوص الذيل: قصّ الشظايا كان يبتر
        # «Done Archive Export CSV» إلى «Done Archive Export». الحكم
        # بعيوب العنوان يرفض شريط المتصفّح والمسار والقراءة الفاشلة،
        # والتوقيت لا يُلحق بالتعليق — المولّد يعرضه سطرًا مستقلًا،
        # فإلحاقه تكرار مرئي مرتين.
        from document.titles import strip_opening_noise, title_defects

        candidate = " ".join(strip_opening_noise(line).split()).strip(" ،؛-—:")
        if len(candidate) > 70:
            candidate = candidate[:70].rsplit(" ", 1)[0].strip(" ،؛-—:")
        if len(candidate) >= 12 and not title_defects(candidate, 12) \
                and not _is_person_text(candidate):
            return candidate
        candidate = clean_title_candidate(line)
        if candidate and not _is_person_text(candidate):
            return candidate
    return f"لقطة عند {stamp}"


class TimelinePlanner:
    """يبني خطة مستند من التفريغ والصور.

    ``section_minutes``: طول القسم الزمني. الافتراضي 5 دقائق يعطي مستندًا
    قابلًا للتصفّح بفهرس مفيد بدل جدار نصّي واحد.
    """

    # عدد الأقسام المستهدف: فهرس مفيد بلا تفتيت
    TARGET_SECTIONS = 6
    MIN_SECTION_SECONDS = 40.0
    MAX_SECTION_SECONDS = 600.0

    def __init__(self, section_minutes: float = 5.0,
                 paragraph_max_chars: int = 700,
                 adaptive_sections: bool = True,
                 screen_text_titles: bool = True) -> None:
        # نصّ الشاشة عنوانٌ ممتاز على شريحة، وزينةُ متصفّح على تسجيل
        # شاشة. يضبطه ملفّ المحتوى — انظر ``_section_title``.
        self.screen_text_titles = screen_text_titles
        self.configured_section_seconds = max(30.0, section_minutes * 60.0)
        self.paragraph_max_chars = paragraph_max_chars
        self.adaptive_sections = adaptive_sections

    def _section_seconds(self, duration: float) -> float:
        """طول القسم مشتقّ من طول الفيديو.

        قيمة ثابتة (5 دقائق) تعطي قسمًا واحدًا لفيديو 90 ثانية — أي بلا
        بنية ولا فهرس — وعشرات الأقسام لمحاضرة ثلاث ساعات. الاشتقاق من
        المدة يبقي عدد الأقسام في نطاق مفيد دائمًا.
        """
        if not self.adaptive_sections or duration <= 0:
            return self.configured_section_seconds
        target = duration / self.TARGET_SECTIONS
        return max(self.MIN_SECTION_SECONDS,
                   min(self.MAX_SECTION_SECONDS, target))

    # ------------------------------------------------------------------
    def build(
        self,
        transcript: TranscriptionResult,
        keyframes: List[KeyframeMetadata],
        title: str,
        subtitle: str = "",
    ) -> DocumentPlan:
        from audio.diarization import turn_starts

        #: 1.28.0: دور متحدّث جديد يبدأ فقرة جديدة — سؤال الطالب لا يذوب
        #: في شرح المعلّم. فارغة بلا تمييز متحدّثين، فلا يتغيّر شيء.
        self._turn_starts = turn_starts(transcript.segments)
        events = self._merge_timeline(transcript, keyframes)
        duration = max((e[0] for e in events), default=0.0)
        sections = self._split_into_sections(
            events, self._section_seconds(duration),
            _gaps_after(transcript))

        if not sections and not transcript.segments and not keyframes:
            # صامت/بلا كلام وبلا صور: مستند فارغ بلا تصريح يوهم بنجاح.
            # قسم واحد صريح هو السلوك المعلن، في كل صيغة تصدير.
            sections = [DocumentSection(
                title="لا كلام في المصدر",
                summary="لم يُرصد كلام مسموع في هذا التسجيل.",
                blocks=[DocumentBlock(
                    kind="note",
                    text=("لم يُرصد كلام مسموع في المصدر، فلا محتوى "
                          "يُفرَّغ. إن كان التسجيل يحمل كلامًا فعلًا، "
                          "راجع مستوى الصوت أو أعد التسجيل ثم حاول "
                          "مجددًا."))])]
        step_count = sum(1 for s in sections for b in s.blocks
                         if b.kind == "step")
        # إعلان المحلي داخل المستند نفسه لا في تحذير pipeline وحده:
        # القارئ يعرف أن لا إعادة صياغة بالذكاء الاصطناعي، وأن الخطوات
        # كما قيلت، وأن ترقيمها يبدأ من 1 في كل قسم. مصدر بلا لقطات
        # (صوت فقط) لا يُنسب إليه محتوى مرئي لم يحدث.
        if keyframes:
            abstract = ("أُعدّ هذا المستند محليًا من التفريغ واللقطات دون "
                        "إعادة صياغة بالذكاء الاصطناعي؛ الخطوات كما قيلت "
                        "في التسجيل.")
        elif transcript.segments:
            abstract = ("أُعدّ هذا المستند محليًا من تفريغ التسجيل الصوتي "
                        "دون إعادة صياغة بالذكاء الاصطناعي؛ النص كما قيل "
                        "في التسجيل.")
        else:
            abstract = ("أُعدّ هذا المستند محليًا، ولم يُرصد كلام مسموع "
                        "في المصدر.")
        if step_count and len(sections) > 1:
            abstract += " ترقيم الخطوات يبدأ من 1 في كل قسم."
        plan = DocumentPlan(
            # حارسٌ أخير قبل الغلاف: اسمٌ خالٍ أو يصف الفراغ لا يُطبع.
            # المسار الطبيعي يمرّ بـ``humanize_title`` فيعطي اسم الملفّ،
            # لكن مسار الدمج ومسار إعادة البناء يمرّان من هنا أيضًا.
            title=_safe_title(title),
            subtitle=subtitle,
            abstract=abstract,
            sections=sections,
            generated_by="timeline",
            total_segments_in=len(transcript.segments),
            total_figures_in=len(keyframes),
        )
        self._count_outputs(plan)
        return plan

    # ------------------------------------------------------------------
    def _merge_timeline(self, transcript, keyframes) -> List[tuple]:
        """يدمج النص والصور في تسلسل زمني واحد.

        عند تساوي الزمن تُقدَّم الصورة على النص: المتحدث يعرض الشاشة ثم
        يشرحها.
        """
        events: List[tuple] = []
        for kf in keyframes:
            events.append((kf.timestamp, 0, "figure", kf))
        for segment in transcript.segments:
            events.append((segment.start, 1, "text", segment))
        events.sort(key=lambda e: (e[0], e[1]))
        return events

    def _flush_paragraph(self, buffer: List, blocks: List[DocumentBlock]) -> None:
        """يحوّل مقاطع متراكمة إلى فقرات وخطوات وملاحظات كما قيلت.

        كل جملة تُصنَّف من مقطعها هي: زمن الخطوة زمن مقطعها لا بداية
        الدفعة كلها، ومعرّف المقطع على أول كتلة خرجت منه. الجملة
        الأمرية — فصيحة أو عامّية («دوس على») أو «قم بإدخال» أو مرقّمة
        منطوقًا («١. اضغط») — خطوة، والتحذير ملاحظة، والحركة التافهة
        فقرة. التصحيح والتكرار يُحسمان في التنظيف الشامل بعد التجميع.
        """
        if not buffer:
            return
        paragraph: List[str] = []
        paragraph_meta: dict = {}

        def flush_text() -> None:
            if paragraph:
                blocks.append(DocumentBlock(
                    kind="paragraph", text=" ".join(paragraph),
                    timestamp=paragraph_meta.get("timestamp"),
                    source_start=paragraph_meta.get("source_start"),
                    source_end=paragraph_meta.get("source_end"),
                    segment_ids=list(paragraph_meta.get("segment_ids") or [])))
                paragraph.clear()
                paragraph_meta.clear()

        for segment in buffer:
            text = (segment.text_clean or segment.text_raw or "").strip()
            if not text:
                # مقطع بلا نص لا يضيع حسابه: معرّفه على فقرة فارغة النص
                # تُحذف لاحقًا بنقل المعرّف، أو يبقى وحده إن لا غيره.
                flush_text()
                blocks.append(DocumentBlock(
                    kind="paragraph", text="", timestamp=segment.start,
                    source_start=segment.start, source_end=segment.end,
                    segment_ids=[segment.id]))
                continue
            sentences = [part.strip() for part in
                         re.split(r"(?<=[.؟!])\s+", text) if part.strip()]
            # «١. اضغط…» تنقسم عند النقطة فتترك فقرة يتيمة «١.» — تُلحق
            # شظية الترقيم وحدها بالجملة التالية قبل التصنيف.
            merged: List[str] = []
            for sentence in sentences:
                if merged and not strip_enumeration(merged[-1]):
                    merged[-1] = f"{merged[-1]} {sentence}"
                else:
                    merged.append(sentence)
            assigned = False
            for sentence in merged:
                kind = classify_sentence(sentence)
                cleaned = strip_enumeration(sentence)
                cleaned = re.sub(
                    r"^(?:ثم|بعدها|بعد ذلك|وبعدها)[،,]?\s*", "", cleaned)
                if not cleaned:
                    continue
                ids = [] if assigned else [segment.id]
                assigned = True
                if kind == "paragraph":
                    if not paragraph:
                        paragraph_meta.update(
                            timestamp=segment.start,
                            source_start=segment.start,
                            source_end=segment.end, segment_ids=[])
                    paragraph.append(cleaned)
                    paragraph_meta["source_end"] = segment.end
                    paragraph_meta["segment_ids"] += ids
                    continue
                flush_text()
                pieces = split_actions(cleaned) if kind == "step" else [cleaned]
                for piece in pieces:
                    blocks.append(DocumentBlock(
                        kind="note" if kind == "step" and is_warning(piece)
                        else kind,
                        text=piece, timestamp=segment.start,
                        source_start=segment.start, source_end=segment.end,
                        segment_ids=ids))
                    ids = []
            if not assigned:
                # نصّ كله ترقيم أو حشو منزوع: المعرّف يبقى محسوبًا.
                if not paragraph:
                    paragraph_meta.update(
                        timestamp=segment.start, source_start=segment.start,
                        source_end=segment.end, segment_ids=[])
                paragraph_meta["segment_ids"].append(segment.id)
        flush_text()
        buffer.clear()

    def _split_into_sections(self, events: List[tuple],
                             section_seconds: float,
                             gap_after: Optional[dict] = None,
                             ) -> List[DocumentSection]:
        sections: List[DocumentSection] = []
        current: Optional[DocumentSection] = None
        buffer: List = []
        pending_figures: List = []
        section_start = 0.0
        gap_after = gap_after or {}

        for timestamp, _, kind, payload in events:
            # حدّ القسم ينتظر نهاية الجملة كما تنتظرها الصورة.
            #
            # كان الحدّ يقع على الساعة بالضبط، فيُغلق القسم والجملة في
            # منتصفها: على تسجيل حقيقي كانت **6 فقرات من 8** مقطوعة،
            # وأغلبها عند حدود الأقسام لا عند الصور. القسم ليس وحدة
            # زمنية مقدّسة — طوله تقدير، ونهاية الجملة حقيقة في النصّ.
            due = timestamp - section_start >= section_seconds
            overrun = timestamp - section_start >= (section_seconds
                                                    * _SECTION_OVERRUN)
            if current is None or (
                    due and (self._buffer_ends_a_sentence(buffer, gap_after)
                             or overrun)):
                if current is not None:
                    self._flush_paragraph(buffer, current.blocks)
                    self._flush_figures(pending_figures, current.blocks)
                section_start = timestamp
                current = DocumentSection(
                    title=_ordinal_title(len(sections) + 1, timestamp),
                    level=1, start_timestamp=timestamp, blocks=[])
                sections.append(current)

            if kind == "figure":
                # الصورة تنتظر نهاية الجملة بدل أن تقطعها.
                #
                # كان كل شكل يُفرغ الفقرة بلا شرط، فيقطع الجملة الجارية
                # أيًّا كان موضعه منها. قياس على تسجيل حقيقي: **30 فقرة
                # من 31 مقطوعة في منتصف الجملة**. والصورة لا تخسر شيئًا
                # بالانتظار: طابعها الزمني محفوظ في الكتلة وفي التعليق،
                # وكل ما يتغيّر موضعها في التدفّق بمقدار جملة واحدة.
                # ولا تخرج قبل أن تكتمل فقرة: السكتة تأتي بين الجملة
                # والجملة، فالإفراغ عند أول سكتة يترك شظايا من ثلاثة
                # أسطر بين كل صورتين. قياس: القطع بلا هذا الشرط أعطى 13
                # فقرة **خمسٌ منها دون 180 حرفًا**.
                pending_figures.append(payload)
                # خطوة مكتملة في المتراكم تكفي لإفراغ اللقطة بجوارها:
                # انتظار فقرة من 180 حرفًا كان يؤخّر الشكل أقسامًا عن
                # خطوته في الدليل المحلي.
                has_step = any(
                    classify_sentence(part) in ("step", "note")
                    for segment in buffer
                    for part in re.split(
                        r"(?<=[.؟!])\s+",
                        segment.text_clean or segment.text_raw or ""))
                ready = (not buffer or has_step
                         or _buffer_chars(buffer) >= MIN_PARAGRAPH_CHARS)
                if ready and self._buffer_ends_a_sentence(buffer, gap_after):
                    self._flush_paragraph(buffer, current.blocks)
                    self._flush_figures(pending_figures, current.blocks)
            else:
                if buffer and payload.id in getattr(self, "_turn_starts", ()):
                    self._flush_paragraph(buffer, current.blocks)
                buffer.append(payload)
                joined = sum(len(s.text_clean or s.text_raw) for s in buffer)
                ends_sentence = _is_break_point(payload, gap_after)
                substantial = joined >= MIN_PARAGRAPH_CHARS

                if pending_figures and \
                        timestamp - pending_figures[0].timestamp > 90:
                    # حدّ انتظار اللقطة: لا تتجمع آخر القسم بعيدًا عن شرحها.
                    self._flush_paragraph(buffer, current.blocks)
                    self._flush_figures(pending_figures, current.blocks)
                elif pending_figures and ends_sentence and substantial:
                    # صورة منتظرة تخرج فور اكتمال الجملة
                    self._flush_paragraph(buffer, current.blocks)
                    self._flush_figures(pending_figures, current.blocks)
                elif joined >= self.paragraph_max_chars and ends_sentence:
                    self._flush_paragraph(buffer, current.blocks)
                elif joined >= self.paragraph_max_chars * 2:
                    # صمّام أمان: نصّ بلا علامة ترقيم إطلاقًا — وهو وارد
                    # جدًا من نموذج التفريغ — كان يُنتج فقرة واحدة طولها
                    # آلاف الحروف. الانتظار له حدّ.
                    self._flush_paragraph(buffer, current.blocks)
                    self._flush_figures(pending_figures, current.blocks)

        if current is not None:
            self._flush_paragraph(buffer, current.blocks)
            self._flush_figures(pending_figures, current.blocks)

        sections = [s for s in sections if s.blocks]
        sections = self._clean_sections(sections)
        # أقسام فارغة تمامًا لا قيمة لها في الفهرس
        sections = [s for s in sections if s.blocks]
        for index, section in enumerate(sections, start=1):
            section.title = _section_title(
                index, section, self.screen_text_titles)
        return sections

    @staticmethod
    def _clean_sections(sections: List[DocumentSection]
                        ) -> List[DocumentSection]:
        """تنظيف الخطوات عبر الأقسام كلها: تصحيح وتكرار يعبران الحدود.

        معرّفات مقاطع الكتل المحذوفة (خطوة متناقضة أو مكرّرة أو تحية)
        تنتقل إلى أول كتلة باقية، فيبقى حساب عدم الضياع صادقًا.
        """
        has_steps = any(b.kind == "step" for s in sections for b in s.blocks)
        items: List[dict] = []
        order = 0
        for section_index, section in enumerate(sections):
            for block in section.blocks:
                order += 1
                if has_steps and block.kind == "paragraph" and \
                        _is_greeting_or_closing(block.text):
                    items.append({"kind": "_drop", "text": block.text,
                                  "_block": block, "_section": section_index,
                                  "_order": order})
                    continue
                items.append({"kind": block.kind, "text": block.text,
                              "items": list(block.bullets),
                              "_block": block, "_section": section_index,
                              "_order": order})
        cleaned = clean_step_sequence(
            [i for i in items if i["kind"] != "_drop"])
        kept_ids: set = set()
        rebuilt: List[List[DocumentBlock]] = [[] for _ in sections]
        seen_blocks: set = set()
        kept_by_order: List[tuple] = []
        for item in cleaned:
            block = item["_block"]
            first = id(block) not in seen_blocks
            seen_blocks.add(id(block))
            new_block = block.model_copy(update={
                "kind": item["kind"],
                "text": item.get("text", block.text),
                "bullets": item.get("items", block.bullets),
                # تقسيم خطوة ينسخ الكتلة: المعرّفات على أول قطعة فقط.
                "segment_ids": list(block.segment_ids) if first else [],
            })
            kept_ids.update(new_block.segment_ids)
            kept_by_order.append((item.get("_order", 0), new_block))
            rebuilt[item["_section"]].append(new_block)
        all_ids = [i for s in sections for b in s.blocks
                   for i in b.segment_ids]
        missing = [i for i in dict.fromkeys(all_ids) if i not in kept_ids]
        if missing:
            # كل معرّف محذوف إلى أول كتلة باقية بعده في الترتيب الأصلي
            # (التصحيح يحمل معرّف ما صحّحه)، وإلا آخر كتلة باقية.
            kept_orders = {o for o, _ in kept_by_order}
            for item in items:
                ids = [i for i in item["_block"].segment_ids
                       if i in missing]
                if not ids or item.get("_order") in kept_orders:
                    continue
                target = next(
                    (b for o, b in kept_by_order
                     if o > item.get("_order", 0) and b.image_id is None),
                    None) or next(
                    (b for _, b in reversed(kept_by_order)
                     if b.image_id is None), None)
                if target is not None:
                    target.segment_ids = list(dict.fromkeys(
                        target.segment_ids + ids))
                    missing = [i for i in missing if i not in ids]
            if missing and kept_by_order:
                kept_by_order[0][1].segment_ids = list(dict.fromkeys(
                    kept_by_order[0][1].segment_ids + missing))
        for section, blocks in zip(sections, rebuilt):
            # فقرة فارغة النص بقيت لحمل معرّف: تُحذف إن حمل غيرها المعرّف.
            section.blocks = [b for b in blocks
                              if b.kind == "figure" or b.text.strip()
                              or b.bullets or b.segment_ids]
        return sections

    @staticmethod
    def _buffer_ends_a_sentence(buffer: List,
                                gap_after: Optional[dict] = None) -> bool:
        """هل يقف النصّ المتراكم عند نهاية جملة؟ (والفارغ يقف دائمًا)."""
        if not buffer:
            return True
        return _is_break_point(buffer[-1], gap_after or {})

    @staticmethod
    def _flush_figures(pending: List, blocks: List[DocumentBlock]) -> None:
        for payload in pending:
            blocks.append(DocumentBlock(
                kind="figure",
                timestamp=payload.timestamp,
                image_id=payload.image_id,
                image_filename=payload.filename,
                caption=_figure_caption(payload),
                ocr_text=payload.ocr_text,
                source_start=payload.timestamp,
                source_end=payload.timestamp))
        pending.clear()

    # ------------------------------------------------------------------
    @staticmethod
    def _count_outputs(plan: DocumentPlan) -> None:
        segments = set()
        figures = set()
        for section in plan.sections:
            for block in section.blocks:
                segments.update(block.segment_ids)
                if block.image_id is not None:
                    figures.add(block.image_id)
        plan.total_segments_out = len(segments)
        plan.total_figures_out = len(figures)


def assert_lossless(plan: DocumentPlan) -> None:
    """بوابة جودة: لا مقطع ضاع ولا تكرّر، ولا صورة كذلك (ADR-010)."""
    if plan.total_segments_in != plan.total_segments_out:
        raise AssertionError(
            f"ضياع/تكرار نص: دخل {plan.total_segments_in} مقطعًا "
            f"وخرج {plan.total_segments_out}")
    omitted = len(set(getattr(plan, "figures_omitted", []) or []))
    if plan.total_figures_in != plan.total_figures_out + omitted:
        raise AssertionError(
            f"ضياع/تكرار صور: دخل {plan.total_figures_in} "
            f"وخرج {plan.total_figures_out}")

    seen_segments: List[int] = []
    seen_figures: List[int] = []
    for section in plan.sections:
        for block in section.blocks:
            seen_segments.extend(block.segment_ids)
            if block.image_id is not None:
                seen_figures.append(block.image_id)
    if len(seen_segments) != len(set(seen_segments)):
        raise AssertionError("تكرار segment_id داخل الخطة.")
    if len(seen_figures) != len(set(seen_figures)):
        raise AssertionError("تكرار image_id داخل الخطة.")
    overlap = set(seen_figures) & set(getattr(plan, "figures_omitted", []) or [])
    if overlap:
        raise AssertionError(
            f"صورة معلَّمة مستبعدة وهي في المستند: {sorted(overlap)}")
