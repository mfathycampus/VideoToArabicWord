"""شرائح من الخطة نفسها — عرضٌ للمعلّم لا نسخةٌ ثانية من المستند.

المستند للقراءة، والشرائح للعرض؛ وما يصلح لأحدهما يقتل الآخر. لذلك لا
تُنسخ الفقرات هنا: كل قسمٍ يصير شريحةً واحدة بعنوانه ونقاطه المكثّفة،
وكل لقطةٍ شاشة تصير شريحةً كاملة بتسميتها. النصّ الكامل يبقى حيث مكانه
الطبيعي — في ملاحظات المتحدّث أسفل الشريحة، يقرؤها هو ولا تُعرض.

**تصميمٌ لا قالبٌ افتراضي.** كل شريحة تُرسم بأشكالٍ محسوبة المقاسات
(غلاف داكن، فهرس، بطاقات نقاط، شرائح لقطات على خلفية داكنة تُبرز لقطة
الشاشة الفاتحة). عنوان كل شريحة يبقى **عنصرَ العنوان الحقيقيّ** في
القالب، فيعمل مخطّط الشرائح وقارئ الشاشة وتصدير PDF كما يتوقّعون.

**‏python-pptx اعتماد اختياري.** غيابها يتخطّى هذه الصيغة وحدها بسطر
في السجلّ ولا يمسّ شيئًا آخر — نفس عقد بقية المُصيِّرات.

**اتجاه النصّ يُضبط بـ XML مباشرةً.** ‏python-pptx لا تعرض خاصيّة
لاتجاه الفقرة إطلاقًا، والشريحة العربية بلا ``rtl="1"`` تخرج بعلامات
الترقيم في أوّل السطر بدل آخره. والخطّ العربي يُحدَّد في ``a:cs`` لا
``a:latin`` وحدها، وإلا رجع النصّ العربي إلى خطّ القالب.
"""
from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path
from typing import List, Optional, Tuple

from config.schemas import DocumentSection
from document.alt_text import describe
from document.exporters import ExportContext, register, sanitized_context
from document.exporters import _design as D
from utils.logger import logger
from utils.timestamps import seconds_to_display


def _install_hint() -> str:
    """الأمر بالمفسّر الذي يشغّل البرنامج فعلًا — لا ‏«pip» أيًّا كان.

    ‏«pip install» يثبّت في أول Python على PATH، وقد لا يكون الذي يشغّل
    الواجهة؛ فيقول المستخدم «مثبَّتة» ويبقى التحذير.
    """
    import sys

    from utils.bundle import user_hint
    return ("‏python-pptx غير متاحة — صيغة الشرائح تحتاجها. " + user_hint(
        f'ثبّتها عبر: "{sys.executable}" -m pip install python-pptx'))


INSTALL_HINT = _install_hint()

#: شريحة تتجاوز هذا العدد من النقاط تصير صفحةً تُقرأ لا شريحةً تُعرض.
MAX_BULLETS = 5
MAX_BULLET_CHARS = 85
MAX_FIGURES_PER_SECTION = 2
#: سقف العرض كله (Q-4): اجتماع 85 دقيقة خرج 40 شريحة — قسم ولقطتان
#: لكل قسم. العرض مختصر مرتب يختلف جوهريًا عن Word: فوق السقف
#: تُدمج الأقسام المتتالية وتُختار لقطات أقل، والنص الكامل في
#: ملاحظات المتحدث لا على الشرائح.
MAX_TOTAL_SLIDES = 20
#: سقف أخير لطول العنوان؛ دون هذا يُصغَّر الخط حتى يسع الصندوق
#: بدل القصّ الصامت (W3: عنوان طويل مقصوص بلا إشارة).
MAX_TITLE_CHARS = 140
#: أقصى عدد أقسام في شريحة فهرس واحدة (٣ أعمدة × ٨).
AGENDA_PER_SLIDE = 16
AGENDA_ROWS = 8

SLIDE_W, SLIDE_H = 13.333, 7.5
MARGIN = 0.65

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?؟…])\s+")


# ---------------------------------------------------------------------
# محتوى الشرائح (بلا اعتماد على python-pptx — قابل للاختبار وحده)
# ---------------------------------------------------------------------
def _fit(text: str, limit: int) -> str:
    return D.fit(text, limit)


_FILLER = re.compile(r"^(طيب|تمام|يعني|بص|شوف|زي ما قلنا|كما قلنا)[،,\s]+")
_CLAUSE = re.compile(r"[،؛:]\s+")
_FILLER_ANY = re.compile(
    r"(?:^|\s)(?:يعني|طبعًا|طبعا|ببساطة|في الحقيقة|زي ما قلنا|كما ذكرنا|"
    r"كما قلنا)(?=[\s،,.]|$)")
_PREFIX_DROP = re.compile(
    r"^(?:قم\s+ب|يجب\s+عليك\s+أن|عليك\s+أن|من\s+المهم\s+أن|"
    r"لا\s+بد\s+من|المطلوب\s+هو\s+أن)\s*")
_TRAILING = {"ثم", "و", "قبل", "بعد", "إلى", "في", "من", "على", "أن", "أو",
             "لكن", "حتى", "عند", "لدى", "بين"}
_STOP = _TRAILING | {"هو", "هي", "هذا", "هذه", "ذلك", "التي", "الذي", "ما",
                     "لا", "لم", "لن", "قد", "يتم", "كون", "ذو", "ذات", "رقم"}
_DIGITS = re.compile(r"[0-9٠-٩]+")
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_SEQ_SPLIT = re.compile(r"\s+(?:ثم|وبعدها|بعد ذلك|بعدها|قبل أن|ومن ثم)\s+")


def _clean(text: str) -> str:
    """تنظيف حشو منطوق دون تغيير المعنى أو اختلاق كلمات جديدة."""
    text = " ".join((text or "").split())
    text = _FILLER.sub("", text)
    text = _FILLER_ANY.sub(" ", text)
    text = _PREFIX_DROP.sub("", text)
    # قوس تفسيري طويل يصلح لملاحظات المتحدث لا لشريحة
    if len(text) > MAX_BULLET_CHARS:
        text = re.sub(r"\([^)]{15,}\)", "", text)
    return " ".join(text.split()).strip(" ،,؛")


def _trim_tail(text: str) -> str:
    words = text.strip(" ،,؛:").split()
    while words and words[-1].strip("،,.") in _TRAILING:
        words.pop()
    return " ".join(words)


#: بدايات شظية: عبارة تابعة لما قبلها لا تقف نقطةً وحدها (Q-4:
#: نقاط تبدأ «وهو ما…»، «التي تظهر…»، «ونحفظ…» من منتصف الجملة).
_FRAGMENT_STARTS = (
    "وهو", "وهي", "وهم", "وهن", "الذي", "التي", "الذين", "اللاتي",
    "كما", "حيث", "بينما", "لكن", "فإن", "لأن", "إذ", "ثم", "بعدها",
    "قبلها", "عندها", "لذلك كان", "ما يجعل", "ما يعني", "مما")
_FRAGMENT_ENDS = {"و", "ثم", "في", "من", "إلى", "على", "أن", "أو",
                  "لكن", "حتى", "عند", "بين", "the", "and", "to", "of",
                  "in", "on", "for", "with", "a", "an"}
#: كلمات واجهة إنجليزية خام (قوائم متصفح/نظام) ليست نقطة عربية.
_RAW_UI_WORDS = {w.lower() for w in """
    Edit View History Bookmarks Tools Help Window File Menu Settings
    Dashboard Home Search Print Save Close Delete Update Firefox Chrome
""".split()}


def _is_raw_fragment(text: str) -> bool:
    """شظية لا تصلح نقطة/عنوانًا: تبدأ منتصف جملة أو خام إنجليزي."""
    cleaned = " ".join((text or "").split()).strip(" ،,؛:.")
    if not cleaned:
        return True
    words = cleaned.split()
    if words[0] in _FRAGMENT_STARTS:
        return True
    # «ونحفظ/ونتابع»: واو عطف ملتصقة بفعل — تتمة جملة سابقة.
    if len(words[0]) >= 4 and words[0][0] == "و" \
            and words[0][1] in "ينت" and not words[0].startswith("ال"):
        return True
    if words[-1].lower().strip(".,") in _FRAGMENT_ENDS:
        return True
    latin = [w for w in words if re.search(r"[A-Za-z]", w)]
    arabic = [w for w in words if re.search(r"[؀-ۿ]", w)]
    if latin and not arabic and len(words) >= 3:
        return True
    if latin and sum(1 for w in latin
                     if w.lower().strip(".,") in _RAW_UI_WORDS) >= 2:
        return True
    return False


def _is_garbage_title(text: str) -> bool:
    """عنوان قمامة OCR/شظية خام — لا يخرج على شريحة (Q-4)."""
    cleaned = " ".join((text or "").split())
    if not cleaned or cleaned in ("قسم", "القسم", "مقدمة عامة"):
        return True
    if re.search(r"[@=|\\<>#*_~^]", cleaned):
        return True
    if _is_raw_fragment(cleaned):
        return True
    words = cleaned.split()
    # عنوان إنجليزي طويل بلا عربية في عرض عربي: شظية تفريغ غالبًا؛
    # القصير («PowerSchool SIS») اسم نظام مشروع يبقى.
    if len(words) >= 4 and not re.search(r"[؀-ۿ]", cleaned):
        return True
    if words and words[0][:1].islower() and re.match(r"[a-z]", words[0]):
        return True
    return False


def _shorten(text: str, limit: int = MAX_BULLET_CHARS) -> str:
    """نقطة عرض قصيرة تبدأ من أول الجملة دائمًا.

    Q-4: اختيار «أفضل عبارة» من منتصف الجملة أنتج نقاطًا تبدأ
    «وهو ما يمنع…» و«ونحفظ التغييرات…». الآن تُجمَع العبارات من
    البداية حتى الحد، فالنقطة كاملة المعنى ولو حذفت ذيل الشرح.
    """
    text = _clean(text)
    if len(text) <= limit:
        return _trim_tail(text)
    clauses = [c.strip() for c in _CLAUSE.split(text) if c.strip()]
    out = ""
    for clause in clauses:
        candidate = f"{out}، {clause}" if out else clause
        if len(candidate) > limit:
            break
        out = candidate
    if len(out) >= 20:
        return _trim_tail(out)
    words, out = text.split(), ""
    for word in words:
        if len(out) + len(word) + 1 > limit:
            break
        out = f"{out} {word}".strip()
    return _trim_tail(out) or _fit(text, limit)


def _tokens(text: str) -> set:
    text = _DIGITS.sub(" ", _PUNCT.sub(" ", (text or "").lower()))
    return {w for w in text.split() if w not in _STOP and len(w) > 1}


def _similar(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _dedupe(items: List[str], threshold: float = 0.75) -> List[str]:
    """حذف شبه المكرر (يختلف برقم أو كلمة) مع إبقاء أول صياغة."""
    kept: List[str] = []
    for item in items:
        if item and not any(_similar(item, k) >= threshold for k in kept):
            kept.append(item)
    return kept


def _action_head(text: str, limit: int = 38) -> str:
    """رأس الفعل من خطوة: ما يُفعل، دون ذيل الانتظار والشرح."""
    head = _SEQ_SPLIT.split(_clean(text))[0]
    head = _CLAUSE.split(head)[0].strip()
    if len(head) > limit:
        head = _shorten(head, limit)
    return _trim_tail(head)


def _collapse_heads(texts: List[str]) -> List[str]:
    """رؤوس أفعال بلا تكرار؛ المتطابق إلا في الرقم يُجمع بأرقامه."""
    out: List[str] = []
    seen: dict = {}
    for text in texts:
        head = _action_head(text)
        if not head:
            continue
        key = _DIGITS.sub("#", head)
        nums = _DIGITS.findall(head)
        if key in seen:
            idx, collected = seen[key]
            collected.extend(n for n in nums if n not in collected)
            base = _DIGITS.sub("", head).strip()
            base = " ".join(base.split())
            if collected:
                out[idx] = f"{base} ({'، '.join(collected)})"
            continue
        seen[key] = (len(out), list(nums))
        out.append(head)
    return out


def _phase_bullet(texts: List[str], start: int, limit: int) -> str:
    """مرحلة واحدة: تسلسل أفعالها بسهم، لا أول خطوة وحدها."""
    label = (f"الخطوات {start}–{start + len(texts) - 1}: "
             if len(texts) > 1 else f"{start}. ")
    heads = _collapse_heads(texts)
    if not heads:
        return _shorten(label + (texts[0] if texts else ""), limit)
    if len(heads) == 1 and len(texts) > 1 and "(" not in heads[0]:
        body = f"{heads[0]} (يتكرر {len(texts)} مرات)"
    else:
        body = " ← ".join(heads)
    if len(label + body) <= limit:
        return label + body
    # أبقِ أول فعل وآخره: بداية المرحلة ونتيجتها أهم من وسطها
    if len(heads) > 2:
        body = f"{heads[0]} ← {heads[-1]}"
    return _shorten(label + body, limit) if len(label + body) > limit \
        else label + body


def section_bullets(section: DocumentSection, max_chars: int = MAX_BULLET_CHARS,
                    max_items: int = MAX_BULLETS,
                    condense: bool = True) -> List[str]:
    """نقاط الشريحة: ما كتبته إعادة الصياغة إن وُجد، وإلا يُشتقّ من النصّ.

    ترتيب الأفضلية مقصود. خطةُ الذكاء الاصطناعي تحمل ``bullets`` مكتوبة
    للعرض أصلًا، فهي أولى. وفي المسار الافتراضي (بلا نموذج لغوي) لا
    يوجد إلا كلامٌ منطوق متّصل، فتُؤخذ أوائل الجُمل — وهي في المحاضرة
    عادةً موضع طرح الفكرة قبل شرحها.

    ``condense=False`` لصفحة قراءة (خريطة المراجعة) لا لشريحة: لا دمج
    للمتشابه ولا رؤوس أفعال، فكل خطوة تبقى بنصها.
    """
    # ملاحظة/قرار في كتلة note لا يسقط من الشريحة إلى ملاحظات
    # المتحدث وحده — هو غالبًا أهم ما في القسم.
    notes = [_shorten("ملاحظة: " + (b.text or "").strip(), max_chars)
             for b in section.blocks
             if b.kind in ("note", "quote") and (b.text or "").strip()
             and not _is_raw_fragment((b.text or "").strip())]
    explicit: List[str] = []
    for block in section.blocks:
        if block.kind == "bullets":
            explicit.extend(b for b in block.bullets if (b or "").strip())
    explicit = [b for b in explicit if not _is_raw_fragment(b)]
    if explicit:
        items = notes + [_shorten(b, max_chars) for b in explicit]
        items = [i for i in items if i and not _is_raw_fragment(i)]
        return (_dedupe(items) if condense else items)[:max_items]

    step_texts = [(b.text or "").strip() for b in section.blocks
                  if b.kind == "step" and (b.text or "").strip()
                  and not _is_raw_fragment((b.text or "").strip())]
    if step_texts:
        if not condense:
            return [_shorten(f"{n}. {t}", max_chars)
                    for n, t in enumerate(step_texts, start=1)][:max_items]
        if len(step_texts) <= max_items:
            # خطوات متتالية شبه متطابقة (تختلف برقم) تصير نقطة واحدة بنطاقها
            groups: List[List[str]] = []
            for text in step_texts:
                if groups and _similar(text, groups[-1][0]) >= 0.85:
                    groups[-1].append(text)
                else:
                    groups.append([text])
            out, start = [], 1
            for group in groups:
                if len(group) == 1:
                    out.append(_shorten(f"{start}. {group[0]}", max_chars))
                else:
                    out.append(_phase_bullet(group, start, max_chars))
                start += len(group)
            return out
        # خطوات كثيرة تُجمَّع مراحل بتسلسل أفعالها، لا تُقتطع أول خمس
        phases: List[List] = []  # [أول خطوة, آخر خطوة, نص]
        per = -(-len(step_texts) // max_items)
        for start in range(0, len(step_texts), per):
            chunk = step_texts[start:start + per]
            text = _phase_bullet(chunk, start + 1, max_chars)
            body = text.split(": ", 1)[-1]
            if phases and _similar(body, phases[-1][2].split(": ", 1)[-1]) >= 0.9:
                # مرحلة مكررة بنفس الأفعال: يُمدّ النطاق بدل حذف خطواتها
                phases[-1][1] = start + len(chunk)
                # أرقام آخر مرحلة وحدها مضللة بعد الدمج؛ النطاق يكفي
                clean = re.sub(r"\s*رقم\s*[0-9٠-٩]+", "", body)
                clean = _DIGITS.sub("", clean)
                clean = " ".join(clean.split()).strip(" ←")
                phases[-1][2] = (f"الخطوات {phases[-1][0]}–{phases[-1][1]}: "
                                  + clean)
            else:
                phases.append([start + 1, start + len(chunk), text])
        return [text for _, _, text in phases]

    sentences: List[str] = list(notes)
    for block in section.blocks:
        if block.kind != "paragraph":
            continue
        for sentence in _SENTENCE_SPLIT.split(block.text or ""):
            sentence = sentence.strip()
            # الجملة الأقصر من ثلاثين حرفًا في كلامٍ منطوق شبه دائمًا
            # حشوٌ («طيب»، «تمام يا شباب») لا فكرة. والشظية التي تبدأ
            # منتصف جملة أو الخام الإنجليزي لا نقطة عرض (Q-4).
            if len(sentence) >= 30 and not _is_raw_fragment(sentence):
                shortened = _shorten(sentence, max_chars)
                if shortened and not _is_raw_fragment(shortened):
                    sentences.append(shortened)
    if not sentences and (section.summary or "").strip() \
            and not _is_raw_fragment(section.summary):
        sentences.append(_shorten(section.summary, max_chars))
    return (_dedupe(sentences) if condense else sentences)[:max_items]


def display_titles(sections) -> List[str]:
    """عناوين شرائح مميزة: المكرر يُرقَّم جزأه، والعام يُستبدل بملخصه."""
    raw = [(s.title or "").strip() for s in sections]
    counts: dict = {}
    for title in raw:
        counts[title] = counts.get(title, 0) + 1
    seen: dict = {}
    titles = []
    for number, (section, title) in enumerate(zip(sections, raw), start=1):
        if _is_garbage_title(title):
            summary = _clean(section.summary or "")
            if summary and not _is_raw_fragment(summary):
                title = _shorten(summary, 55)
            else:
                title = f"القسم {number}"
        if counts.get((section.title or "").strip(), 0) > 1:
            key = (section.title or "").strip()
            seen[key] = seen.get(key, 0) + 1
            title = f"{title} — الجزء {seen[key]} من {counts[key]}"
        titles.append(title)
    return titles


def slide_summary(section: DocumentSection, title: str,
                  bullets: List[str]) -> str:
    """ملخص الشريحة إن أضاف شيئًا؛ تكرار العنوان أو نقطة يُحذف."""
    summary = _clean(section.summary or "")
    if not summary or _similar(summary, title) >= 0.55:
        return ""
    if any(_similar(summary, b) >= 0.65 for b in bullets):
        return ""
    return summary


def deck_groups(section_count: int, figure_counts: List[int],
                overhead: int = 4) -> List[Tuple[Tuple[int, ...], int]]:
    """مجموعات شرائح المحتوى: (فهارس أقسام، عدد شرائح لقطات مسموح).

    Q-4: شريحة لكل قسم ولقطتان لكل قسم = 40 شريحة لاجتماع واحد.
    إن تجاوز المجموع ``MAX_TOTAL_SLIDES`` تُدمج أقسام متتالية في
    شريحة واحدة وتُختار لقطة واحدة للمجموعة غالبًا؛ النص الكامل
    يبقى في ملاحظات المتحدث وفي Word. العرض الصغير لا يتغير.
    """
    counts = [min(MAX_FIGURES_PER_SECTION, max(0, c))
              for c in figure_counts[:section_count]]
    counts += [0] * (section_count - len(counts))
    if overhead + section_count + sum(counts) <= MAX_TOTAL_SLIDES:
        return [((i,), counts[i]) for i in range(section_count)]
    budget = max(1, MAX_TOTAL_SLIDES - overhead)
    group_count = max(1, min(section_count, -(-budget * 7 // 10)))
    groups: List[Tuple[int, ...]] = []
    per, extra = divmod(section_count, group_count)
    start = 0
    for g in range(group_count):
        size = per + (1 if g < extra else 0)
        groups.append(tuple(range(start, start + size)))
        start += size
    figure_budget = max(0, budget - group_count)
    allowances = [0] * group_count
    # لقطة لكل مجموعة أولًا بالتناوب، ثم ثانية إن بقيت ميزانية.
    for round_no in range(MAX_FIGURES_PER_SECTION):
        for g, indices in enumerate(groups):
            if figure_budget <= 0:
                break
            available = sum(counts[i] for i in indices)
            if allowances[g] < min(MAX_FIGURES_PER_SECTION, available) \
                    and allowances[g] == round_no:
                allowances[g] += 1
                figure_budget -= 1
    return list(zip(groups, allowances))


def group_bullets(sections: List[DocumentSection]) -> List[str]:
    """نقاط شريحة مجموعة أقسام: أول نقطة من كل قسم ثم الباقي، بلا شظايا."""
    per_section = [section_bullets(section) for section in sections]
    out: List[str] = []
    for round_no in range(MAX_BULLETS):
        for bullets in per_section:
            if round_no < len(bullets):
                candidate = bullets[round_no]
                if candidate and not _is_raw_fragment(candidate) \
                        and not any(_similar(candidate, kept) >= 0.75
                                    for kept in out):
                    out.append(candidate)
            if len(out) >= MAX_BULLETS:
                return out
    return out


def _speaker_notes(section: DocumentSection) -> str:
    parts = []
    if (section.summary or "").strip():
        parts.append("ملخص القسم: " + section.summary.strip())
    step_no = 0
    for block in section.blocks:
        if block.kind == "step" and (block.text or "").strip():
            step_no += 1
            parts.append(f"{step_no}. {block.text.strip()}")
        elif block.kind in ("paragraph", "note", "quote") and (block.text or "").strip():
            parts.append(block.text.strip())
        elif block.kind == "bullets":
            parts.extend(b.strip() for b in block.bullets if (b or "").strip())
        elif block.kind == "figure" and (block.caption or "").strip():
            stamp = (f" ({seconds_to_display(block.timestamp)})"
                     if block.timestamp is not None else "")
            parts.append(f"صورة: {block.caption.strip()}{stamp}")
    return "\n\n".join(parts)


def agenda_pages(titles: List[str]) -> List[List[Tuple[int, str]]]:
    """يقسّم عناوين الأقسام على شرائح فهرس بترقيمها الأصلي."""
    numbered = list(enumerate(titles, start=1))
    return [numbered[i:i + AGENDA_PER_SLIDE]
            for i in range(0, len(numbered), AGENDA_PER_SLIDE)]


def _lines_needed(text: str, width_in: float, size_pt: float) -> int:
    """تقدير عدد الأسطر. العربية ≈ 0.0066 بوصة لكل حرف لكل نقطة خطّ."""
    per_line = max(8, int(width_in / (size_pt * 0.0066)))
    return max(1, math.ceil(len(text) / per_line))


def _is_rtl_text(text: str) -> bool:
    """اتجاه الفقرة من أول حرف قوي (قاعدة Unicode P2/P3، ‏dir=auto).

    فرض ``rtl="1"`` على عنوان لاتيني منتهٍ برقم ملتصق بحرف
    («maeen work w1») قلب الرقم إلى المقدمة في PowerPoint على جهاز
    الشغل (W3، v1.30.35): «1maeen work w». النص بلا حرف قوي
    (أرقام/توقيت وحده) يبقى RTL كما كان؛ نطاقاته الرقمية معزولة
    أصلًا بـ LRM في ``bidi_safe``.
    """
    for char in text or "":
        bidi_class = unicodedata.bidirectional(char)
        if bidi_class in ("R", "AL"):
            return True
        if bidi_class == "L":
            return False
    return True


def _text_lang(text: str) -> str:
    """لغة التشغيل من كتلة أول حرف قوي؛ بلا حرف قوي تبقى ar-SA.

    الاتجاه وحده لا يكفي: عبري RTL لغته he-IL لا ar-SA، وملاحظات
    لاتينية لغتها en-US لا الموروثة من تنسيق عربي.
    """
    for char in text or "":
        if unicodedata.bidirectional(char) not in ("R", "AL", "L"):
            continue
        code = ord(char)
        if 0x0590 <= code <= 0x05FF:
            return "he-IL"
        if (0x0600 <= code <= 0x06FF or 0x0750 <= code <= 0x077F
                or 0x08A0 <= code <= 0x08FF or 0xFB50 <= code <= 0xFDFF
                or 0xFE70 <= code <= 0xFEFF):
            return "ar-SA"
        if 0x0400 <= code <= 0x04FF:
            return "ru-RU"
        if 0x0370 <= code <= 0x03FF:
            return "el-GR"
        if 0x3040 <= code <= 0x30FF:
            return "ja-JP"
        if 0xAC00 <= code <= 0xD7AF:
            return "ko-KR"
        if 0x4E00 <= code <= 0x9FFF:
            return "zh-CN"
        return "en-US"
    return "ar-SA"


def _char_em(char: str) -> float:
    """عرض الحرف بوحدة em بمقاسات Arial (الخط الافتراضي) محافظًا.

    تقدير موحّد 0.547em لكل لاتيني كسره خصم مستقل: الكابيتال في
    Arial ≈0.72em وW/M/@/% ≈0.94em وCJK/الإيموجي ≈1em، ففاض غلاف
    كابيتال 5 أسطر بدل 4 متداخلًا مع بطاقات الحقائق والتفّ تذييله
    سطرين (تصيير LibreOffice). علامات التشكيل والتحكم عرضها صفر.
    """
    if unicodedata.combining(char) or char in "​‌‍‎‏⁠﻿️":
        return 0.0
    if char == " ":
        return 0.30
    code = ord(char)
    if code >= 0x1F000 or unicodedata.east_asian_width(char) in "WF":
        return 1.05
    if char in "WM@%mw":
        return 0.96
    if char.isdigit():
        return 0.58
    if char.isupper():  # لاتيني/سيريلي/يوناني: Arial حتى 0.778em (O/Q/G)
        return 0.76
    if char.isascii() and char.islower():
        return 0.56
    if (0x0600 <= code <= 0x06FF or 0x0750 <= code <= 0x077F
            or 0x08A0 <= code <= 0x08FF or 0xFB50 <= code <= 0xFDFF
            or 0xFE70 <= code <= 0xFEFF):
        return 0.50
    if 0x0590 <= code <= 0x05FF:
        return 0.58
    if char in ".,:;!'|()[]{}«»\"-–—/\\":
        return 0.38
    return 0.58


#: ارتفاع السطر الواحد في Arial ≈1.22em لا 1.0em؛ تباعد الفقرة
#: (spcPct) مضاعف لهذا الارتفاع لا لحجم الخط وحده.
_LINE_HEIGHT_EM = 1.25


def _est_lines(text: str, width_in: float, size_pt: float,
               bold: bool = False) -> int:
    """التفاف كلمات محافظ بعروض حروف حقيقية — حتى لا يفيض النص
    صندوقه فيُقصّ أو يتداخل مع ما تحته."""
    if width_in <= 0 or size_pt <= 0:
        return 1

    scale = 1.1 if bold else 1.0

    def char_w(char: str) -> float:
        return _char_em(char) * size_pt / 72 * scale

    lines, current = 1, 0.0
    for word in (text or "").split():
        word_w = sum(char_w(c) for c in word)
        add = word_w if current == 0 else current + char_w(" ") + word_w
        if add > width_in and current > 0:
            lines += 1
            current = word_w
        else:
            current = add
        while current > width_in:  # كلمة واحدة أطول من السطر تنكسر
            lines += 1
            current -= width_in
    return max(1, lines)


def _fit_font_size(text: str, width_in: float, height_in: float,
                   size_pt: float, spacing: float = 1.15,
                   bold: bool = False) -> float:
    """أكبر خطّ ≤ المطلوب يسع النصُّ به صندوقَه؛ الأرضية 55% أو 9 نقاط."""
    floor = max(9.0, size_pt * 0.55)
    size = float(size_pt)
    while size > floor:
        lines = _est_lines(text, width_in, size, bold=bold)
        if lines * size * spacing * _LINE_HEIGHT_EM / 72 <= height_in + 0.01:
            return size
        size -= 1.0
    return max(floor, size)


def _fits_box(text: str, width_in: float, height_in: float,
              size_pt: float, spacing: float = 1.15,
              bold: bool = False) -> bool:
    lines = _est_lines(text, width_in, size_pt, bold=bold)
    return (lines * size_pt * spacing * _LINE_HEIGHT_EM / 72
            <= height_in + 0.01)


# ---------------------------------------------------------------------
# الرسم
# ---------------------------------------------------------------------
class _Deck:
    """يحمل العرض وأدوات الرسم المشتركة بين كل أنواع الشرائح."""

    def __init__(self, presentation, font: str, course_title: str):
        from pptx.util import Inches
        self.prs = presentation
        self.font = font
        self.course_title = course_title
        self.count = 0
        self.inches = Inches
        # «Title Only» — يبقى للشريحة عنوانٌ حقيقيّ في المخطّط
        self.layout = presentation.slide_layouts[5]

    # -- أدوات أولية --------------------------------------------------
    @staticmethod
    def _set_alt(shape, alt: str):
        """نص بديل في ``p:cNvPr/@descr`` — موضعه الذي يقرؤه المدقّق."""
        try:
            shape._element._nvXxPr.cNvPr.set("descr", alt)
            shape._element._nvXxPr.cNvPr.set("title", alt[:120])
        except Exception:
            pass

    @staticmethod
    def _mark_decorative(shape, decorative: bool = True):
        """وسم شكل زخرفي حتى لا يطالبه مدقّق الوصول بنص بديل (D-310).

        شريط الحالة كان «Accessibility: Investigate» على عرض سليم
        العناوين: الزخارف (دوائر/أشرطة/بطاقات خلفية) بلا وسم تُقرأ
        عناصر محتوى مجهولة. الوسم امتداد Office الرسمي
        ``adec:decorative``؛ وشكل يُملأ نصًّا بعدها يُلغى وسمه.
        """
        try:
            c_nv_pr = shape._element._nvXxPr.cNvPr
        except Exception:
            return
        uri = "{96DAC541-7B7A-43D3-8B79-37D633B846F1}"
        ext_lst = None
        for child in c_nv_pr:
            if child.tag.endswith("}extLst"):
                ext_lst = child
                break
        if ext_lst is not None:
            for ext in list(ext_lst):
                if ext.get("uri") == uri:
                    ext_lst.remove(ext)
            if not len(ext_lst):
                c_nv_pr.remove(ext_lst)
                ext_lst = None
        if not decorative:
            return
        if ext_lst is None:
            ext_lst = c_nv_pr.makeelement(
                "{http://schemas.openxmlformats.org/presentationml/"
                "2006/main}extLst", {})
            c_nv_pr.append(ext_lst)
        ext = ext_lst.makeelement(
            "{http://schemas.openxmlformats.org/presentationml/"
            "2006/main}ext", {"uri": uri})
        ext.append(ext.makeelement(
            "{http://schemas.microsoft.com/office/drawing/2017/"
            "decorative}decorative", {"val": "1"}))
        ext_lst.append(ext)

    def _rgb(self, hex_color: str):
        from pptx.dml.color import RGBColor
        return RGBColor.from_string(hex_color)

    def new_slide(self, background: str):
        slide = self.prs.slides.add_slide(self.layout)
        self.count += 1
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = self._rgb(background)
        return slide

    def box(self, slide, x, y, w, h, fill: Optional[str] = None,
            line: Optional[str] = None, line_w: float = 1.0,
            radius: Optional[float] = None, oval: bool = False):
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.util import Pt
        kind = (MSO_SHAPE.OVAL if oval else
                MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE)
        shape = slide.shapes.add_shape(
            kind, self.inches(x), self.inches(y), self.inches(w), self.inches(h))
        if radius and not oval:
            shape.adjustments[0] = min(0.5, radius / max(0.01, min(w, h)))
        if fill:
            shape.fill.solid()
            shape.fill.fore_color.rgb = self._rgb(fill)
        else:
            shape.fill.background()
        if line:
            shape.line.color.rgb = self._rgb(line)
            shape.line.width = Pt(line_w)
        else:
            shape.line.fill.background()
        shape.shadow.inherit = False
        self._mark_decorative(shape)
        return shape

    def _style_run(self, run, size: float, color: str, bold: bool = False):
        from pptx.oxml.ns import qn
        from pptx.util import Pt
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = self._rgb(color)
        run.font.name = self.font
        r_pr = run._r.get_or_add_rPr()
        r_pr.set("lang", "ar-SA")
        if r_pr.find(qn("a:cs")) is None:
            cs = r_pr.makeelement(qn("a:cs"), {"typeface": self.font})
            latin = r_pr.find(qn("a:latin"))
            if latin is not None:
                latin.addnext(cs)
            else:
                r_pr.append(cs)

    def fill_text(self, shape, text: str, size: float, color: str,
                  bold: bool = False, align: str = "r", anchor: str = "t",
                  spacing: float = 1.15, margins=(0, 0, 0, 0)):
        """يكتب نصًّا في شكل أو مربّع نصّ باتجاه لغته، ويُصغّر الخط
        عند الحاجة حتى يسع الصندوق بدل الفيض/القصّ (W3)."""
        if (text or "").strip():
            # شكل صار محتوى لا زخرفة (بطاقة/شريحة مرقّمة).
            self._mark_decorative(shape, decorative=False)
        from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
        frame = shape.text_frame
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.NONE
        frame.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE,
                                 "b": MSO_ANCHOR.BOTTOM}[anchor]
        left, top, right, bottom = margins
        frame.margin_left, frame.margin_top = self.inches(left), self.inches(top)
        frame.margin_right, frame.margin_bottom = self.inches(right), self.inches(bottom)
        paragraph = frame.paragraphs[0]
        for extra in list(frame.paragraphs)[1:]:
            extra._p.getparent().remove(extra._p)
        for run in list(paragraph.runs):
            run._r.getparent().remove(run._r)
        rtl = _is_rtl_text(text)
        p_pr = paragraph._p.get_or_add_pPr()
        p_pr.set("rtl", "1" if rtl else "0")
        p_pr.set("algn", {"r": "r", "l": "l", "c": "ctr"}[align])
        paragraph.line_spacing = spacing
        run = paragraph.add_run()
        run.text = D.bidi_safe(text)
        width_in = shape.width / 914400 - left - right
        height_in = shape.height / 914400 - top - bottom
        fitted = _fit_font_size(text, width_in, height_in, size, spacing,
                                bold=bold)
        self._style_run(run, fitted, color, bold)
        run._r.get_or_add_rPr().set("lang", _text_lang(text))

    def text(self, slide, x, y, w, h, text: str, size: float, color: str,
             **kwargs):
        shape = slide.shapes.add_textbox(
            self.inches(x), self.inches(y), self.inches(w), self.inches(h))
        self.fill_text(shape, text, size, color, **kwargs)
        return shape

    def title(self, slide, text: str, x, y, w, h, size: float, color: str,
              anchor: str = "m", max_chars: int = 70):
        """عنوان الشريحة في عنصر العنوان الحقيقيّ للقالب."""
        shape = slide.shapes.title
        shape.left, shape.top = self.inches(x), self.inches(y)
        shape.width, shape.height = self.inches(w), self.inches(h)
        text = _fit(text, max_chars)
        # القصّ آخر حلّ وبعلامة ظاهرة: إن فاض العنوان حتى عند أرضية
        # تصغير الخط يُختصر كلمةً كلمة مع «…» بدل قصّ صامت عند الحافة.
        floor = max(9.0, size * 0.55)
        while text and not _fits_box(text, w, h, floor, spacing=1.05,
                                     bold=True):
            words = text.rstrip("…").split()
            if len(words) <= 1:
                text = _fit(text, max(8, len(text) - 8))
                break
            text = " ".join(words[:-1]) + "…"
        self.fill_text(shape, text, size, color,
                       bold=True, anchor=anchor, spacing=1.05)
        # عنصر العنوان يولد أول الشجرة فيقع تحت كل ما يُرسم بعده؛ ننقله إلى
        # القمّة كي لا تغطّيه الزخارف.
        element = shape._element
        element.getparent().append(element)
        return shape

    def slide_number(self, slide, x, y, w, h, color: str, size: float = 11,
                     align: str = "l"):
        """رقم الشريحة **حقلًا** (``slidenum``) لا نصًّا ثابتًا.

        النصّ الثابت يبقى «7» بعد أن يسحب المعلّم الشريحة إلى الموضع 3؛
        والحقل يُعيد PowerPoint حسابه. والقيمة المخزَّنة داخله (الرقم وقت
        التوليد) هي ما يعرضه أي عارضٍ لا يحسب الحقول.
        """
        from pptx.oxml.ns import qn

        shape = self.text(slide, x, y, w, h, str(self.count), size, color,
                          align=align, anchor="m")
        paragraph = shape.text_frame.paragraphs[0]
        run = paragraph.runs[0]._r
        field = run.makeelement(qn("a:fld"), {
            "id": "{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}", "type": "slidenum"})
        for child in list(run):
            run.remove(child)
            field.append(child)
        run.getparent().replace(run, field)
        return shape

    def footer(self, slide, dark: bool = False):
        muted = "9A9DC8" if dark else D.MUTED
        line = "2E3070" if dark else D.LINE
        self.box(slide, MARGIN, SLIDE_H - 0.52, SLIDE_W - 2 * MARGIN, 0.012,
                 fill=line)
        # سقف أمان بعيد فقط: قصّ 90 المسبق كان يختصر تذييلًا عربيًا
        # يسع سطرًا واحدًا عند أرضية الخط؛ الاختصار عند الفيض وحده.
        footer_text = _fit(self.course_title, 240)
        # التذييل سطر واحد في صندوق 0.3 بوصة: إن فاض حتى عند أرضية
        # تصغير الخط يُختصر بعلامة ظاهرة بدل الالتفاف والقصّ.
        while footer_text and _est_lines(
                footer_text, SLIDE_W / 2 - MARGIN, 9.0) > 1:
            words = footer_text.rstrip("…").split()
            if len(words) <= 1:
                footer_text = _fit(footer_text, max(8, len(footer_text) - 8))
            else:
                footer_text = " ".join(words[:-1]) + "…"
        self.text(slide, SLIDE_W / 2, SLIDE_H - 0.44, SLIDE_W / 2 - MARGIN, 0.3,
                  footer_text, 11, muted, anchor="m")
        self.slide_number(slide, MARGIN, SLIDE_H - 0.44, 1.2, 0.3, muted)

    def picture(self, slide, image_path: Path, x, y, w, h, alt: str = "",
                frame: Optional[str] = None, radius: float = 0.12):
        """صورة محتواة بنسبتها الأصلية داخل الصندوق (x, y, w, h) ومتوسّطة فيه."""
        from PIL import Image
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.util import Pt
        with Image.open(image_path) as handle:
            width_px, height_px = handle.size
        scale = min(w / width_px, h / height_px)
        draw_w, draw_h = width_px * scale, height_px * scale
        left, top = x + (w - draw_w) / 2, y + (h - draw_h) / 2
        picture = slide.shapes.add_picture(
            str(image_path), self.inches(left), self.inches(top),
            width=self.inches(draw_w), height=self.inches(draw_h))
        picture.auto_shape_type = MSO_SHAPE.ROUNDED_RECTANGLE
        # ‏Picture لا تعرض ``adjustments`` — نصف القطر يُكتب في XML مباشرةً
        from pptx.oxml.ns import qn
        geometry = picture._element.spPr.find(qn("a:prstGeom"))
        av_list = geometry.find(qn("a:avLst"))
        if av_list is None:
            av_list = geometry.makeelement(qn("a:avLst"), {})
            geometry.append(av_list)
        ratio = min(0.5, radius / max(0.01, min(draw_w, draw_h)))
        av_list.append(av_list.makeelement(
            qn("a:gd"), {"name": "adj", "fmla": f"val {int(ratio * 100000)}"}))
        if frame:
            picture.line.color.rgb = self._rgb(frame)
            picture.line.width = Pt(2.25)
        # D-310: صورة بلا نص بديل أبدًا — الوصف العام خير من فراغ
        # يرفعه مدقّق الوصول «Investigate» على العرض كله.
        self._set_alt(picture, alt or "لقطة شاشة من التسجيل")
        return picture, (left, top, draw_w, draw_h)

    def chip(self, slide, x, y, w, h, text: str, fill: str, color: str,
             size: float = 12, bold: bool = True):
        shape = self.box(slide, x, y, w, h, fill=fill, radius=h / 2)
        self.fill_text(shape, text, size, color, bold=bold, align="c", anchor="m")
        return shape

    def notes(self, slide, text: str):
        if not text:
            return
        frame = slide.notes_slide.notes_text_frame
        frame.text = text
        for paragraph in frame.paragraphs:
            p_pr = paragraph._p.get_or_add_pPr()
            p_pr.set("rtl", "1" if _is_rtl_text(paragraph.text) else "0")
            p_pr.set("algn", "r")
            for run in paragraph.runs:
                self._style_run(run, 14, D.INK)
                run._r.get_or_add_rPr().set("lang", _text_lang(paragraph.text))

    # -- أنواع الشرائح ------------------------------------------------
    def cover(self, title: str, subtitle: str, facts: List[str],
              image: Optional[Path], logo: Optional[Path] = None):
        slide = self.new_slide(D.NAVY)
        # زخرفة: دائرتان تخرج أجزاؤهما من حدود الشريحة
        self.box(slide, -2.2, 3.6, 6.4, 6.4, fill="23256B", oval=True)
        self.box(slide, 10.6, -2.6, 5.2, 5.2, fill="23256B", oval=True)
        right = SLIDE_W - MARGIN
        text_w = 7.0 if image else SLIDE_W - 2 * MARGIN
        text_x = right - text_w
        self.box(slide, right - 0.9, 1.35, 0.9, 0.09, fill=D.ACCENT)
        subtitle = _fit(subtitle, 60)
        if subtitle:
            self.text(slide, text_x, 1.6, text_w, 0.5, subtitle, 18,
                      "C9CBF0", anchor="m")
        self.title(slide, title, text_x, 2.15, text_w, 2.5, 40, D.WHITE,
                   anchor="t", max_chars=MAX_TITLE_CHARS)
        x = right
        for fact in facts:
            width = max(1.4, 0.15 * len(fact) + 0.55)
            x -= width
            self.chip(slide, x, 5.35, width, 0.46, fact, "2E3090", D.WHITE, 13,
                      bold=False)
            x -= 0.16
        if image is not None:
            try:
                self.picture(slide, image, MARGIN, 1.6, 4.6, 3.45,
                             alt="لقطة من التسجيل", frame="3B3DA8", radius=0.18)
            except Exception as exc:
                logger.warning(f"تعذّرت صورة الغلاف {image.name}: {exc}")
        if logo is not None:
            # الشعار نفسه الذي في مستند Word — على بطاقةٍ بيضاء صغيرة أعلى
            # اليمين، فيُقرأ شعار الجهة الملوّن على الغلاف الداكن.
            try:
                from PIL import Image

                with Image.open(logo) as source:
                    ratio = source.width / max(1, source.height)
                height = 0.62
                width = min(2.6, height * ratio)
                height = width / ratio if ratio else height
                card_w, card_h = width + 0.3, height + 0.24
                self.box(slide, SLIDE_W - MARGIN - card_w, 0.38, card_w, card_h,
                         fill=D.WHITE, radius=0.12)
                inch = self.inches
                logo_picture = slide.shapes.add_picture(
                    str(logo), inch(SLIDE_W - MARGIN - card_w + 0.15),
                    inch(0.5), inch(width), inch(height))
                self._set_alt(logo_picture, "شعار معين")
            except Exception as exc:                  # noqa: BLE001
                logger.warning(f"تعذّر شعار الغلاف: {exc}")
        return slide

    def agenda(self, page: List[Tuple[int, str]], part: int, parts: int):
        slide = self.new_slide(D.PAPER)
        label = "محتويات العرض" + (f" ({part}/{parts})" if parts > 1 else "")
        self.box(slide, SLIDE_W - MARGIN - 0.12, 0.62, 0.12, 0.72, fill=D.ACCENT)
        self.title(slide, label, 1.6, 0.55, SLIDE_W - 1.6 - MARGIN - 0.35, 0.86,
                   32, D.NAVY)
        cols = 1 if len(page) <= AGENDA_ROWS else 2 if len(page) <= 2 * AGENDA_ROWS else 3
        size = {1: 20, 2: 18, 3: 18}[cols]
        gap = 0.3
        col_w = (SLIDE_W - 2 * MARGIN - gap * (cols - 1)) / cols
        top, row_h = 1.85, 0.57
        for index, (number, title) in enumerate(page):
            col, row = divmod(index, AGENDA_ROWS)
            x = SLIDE_W - MARGIN - (col + 1) * col_w - col * gap
            y = top + row * row_h
            self.box(slide, x, y, col_w, row_h - 0.1, fill=D.WHITE, line=D.LINE,
                     radius=0.1)
            self.chip(slide, x + col_w - 0.5, y + 0.07, 0.38, 0.38, str(number),
                      D.NAVY, D.WHITE, 11)
            self.text(slide, x + 0.12, y, col_w - 0.75, row_h - 0.1,
                      _fit(title, 48 if cols == 3 else 70), size, D.INK,
                      anchor="m", spacing=1.0)
        self.footer(slide)
        return slide

    def summary(self, abstract: str, points: List[str]):
        slide = self.new_slide(D.PAPER)
        self.box(slide, SLIDE_W - MARGIN - 0.12, 0.62, 0.12, 0.72, fill=D.ACCENT)
        self.title(slide, "الملخّص", 1.6, 0.55, SLIDE_W - 1.6 - MARGIN - 0.35, 0.86,
                   32, D.NAVY)
        y = 1.8
        if abstract:
            text = _fit(abstract, 160)
            lines = _lines_needed(text, SLIDE_W - 2 * MARGIN - 0.8, 18)
            height = min(1.9, lines * 0.36 + 0.4)
            self.box(slide, MARGIN, y, SLIDE_W - 2 * MARGIN, height, fill=D.NAVY,
                     radius=0.14)
            self.text(slide, MARGIN + 0.35, y, SLIDE_W - 2 * MARGIN - 0.7, height,
                      text, 18, D.WHITE, anchor="m", spacing=1.2)
            y += height + 0.3
        if points:
            cols, gap = 2, 0.25
            col_w = (SLIDE_W - 2 * MARGIN - gap) / cols
            avail = SLIDE_H - 0.75 - y
            rows = math.ceil(len(points) / cols)
            card_h = min(1.1, (avail - 0.18 * (rows - 1)) / rows)
            for index, point in enumerate(points):
                row, col = divmod(index, cols)
                x = SLIDE_W - MARGIN - (col + 1) * col_w - col * gap
                cy = y + row * (card_h + 0.18)
                self.box(slide, x, cy, col_w, card_h, fill=D.WHITE, line=D.LINE,
                         radius=0.12)
                self.box(slide, x + col_w - 0.08, cy + 0.14, 0.08, card_h - 0.28,
                         fill=D.ACCENT)
                self.text(slide, x + 0.2, cy, col_w - 0.55, card_h,
                          _shorten(point, 85), 18, D.INK, anchor="m", spacing=1.1)
        self.footer(slide)
        self.notes(slide, abstract)
        return slide

    def section(self, number: int, total: int, title: str, summary: str,
                bullets: List[str], notes: str,
                image: Optional[Path] = None, image_alt: str = ""):
        slide = self.new_slide(D.PAPER)
        self.box(slide, SLIDE_W - MARGIN - 0.12, 0.62, 0.12, 0.98, fill=D.ACCENT)
        self.title(slide, title, 2.2, 0.5, SLIDE_W - 2.2 - MARGIN - 0.35, 1.2,
                   30, D.NAVY)
        self.chip(slide, MARGIN, 0.82, 1.35, 0.42, f"{number}/{total}",
                  D.BRAND_LIGHT, D.BRAND, 13)
        y = 1.95
        # D-310: شريحة القسم نفسها تحمل لقطته، لا شريحة لقطة منفصلة
        # بعدها وحدها — شريحة قسم نصية فشلت صارمًا على v1.30.30.
        # اللقطة يسارًا والنقاط يمينًا (بداية العربية)، وبقية لقطات
        # القسم شرائح كاملة كما كانت.
        text_x, text_w = MARGIN, SLIDE_W - 2 * MARGIN
        if image is not None:
            try:
                self.picture(slide, image, MARGIN, y, 4.35,
                             SLIDE_H - 0.75 - y,
                             alt=image_alt or "لقطة شاشة من التسجيل",
                             frame=D.LINE)
                text_x = MARGIN + 4.65
                text_w = SLIDE_W - MARGIN - text_x
            except Exception as exc:
                logger.warning(f"تعذّرت لقطة شريحة القسم {image.name}: {exc}")
        if summary:
            self.text(slide, text_x, y, text_w - 0.35, 0.6,
                      _shorten(summary, 100), 18, D.MUTED, anchor="t", spacing=1.1)
            y += 0.75
        self._bullet_cards(slide, bullets, y, SLIDE_H - 0.75,
                           x=text_x, width=text_w)
        self.footer(slide)
        self.notes(slide, notes)
        return slide

    def _bullet_cards(self, slide, bullets: List[str], top: float, bottom: float,
                      x: float = MARGIN, width: Optional[float] = None):
        if not bullets:
            return
        full_w = width if width is not None else SLIDE_W - 2 * MARGIN
        parsed = [D.split_step(b) for b in bullets]
        numbered = all(num for num, _ in parsed)
        text_w = full_w - (1.35 if numbered else 0.9)
        gap = 0.14
        for size in ((24, 22, 20, 18) if len(bullets) <= 3 else (22, 20, 18)):
            heights = [max(0.66, _lines_needed(t, text_w, size) * size * 1.4 / 72 + 0.32)
                       for _, t in parsed]
            if sum(heights) + gap * (len(heights) - 1) <= bottom - top:
                break
        y = top
        for (num, body), height in zip(parsed, heights):
            if y + height > bottom + 0.01:
                break  # الباقي في ملاحظات المتحدّث لا على الشريحة
            self.box(slide, x, y, full_w, height, fill=D.WHITE, line=D.LINE,
                     radius=0.12)
            if numbered:
                self.chip(slide, x + full_w - 0.78, y + (height - 0.5) / 2,
                          0.5, 0.5, num, D.NAVY, D.WHITE, 16)
            else:
                self.box(slide, x + full_w - 0.09, y + 0.14, 0.09,
                         height - 0.28, fill=D.ACCENT)
            self.text(slide, x + 0.25, y, text_w, height, body, size,
                      D.INK, anchor="m", spacing=1.1)
            y += height + gap

    def figure(self, image_path: Path, section_title: str, caption: str,
               timestamp: Optional[float], index: int, total: int, alt: str):
        slide = self.new_slide(D.STAGE)
        caption = D.clean_caption(caption)
        label_parts = [section_title]
        if total > 1:
            label_parts.append(f"{index}/{total}")
        if caption:
            self.text(slide, MARGIN, 0.36, SLIDE_W - 2 * MARGIN, 0.34,
                      _fit(" · ".join(label_parts), 90), 13, "9A9DC8", anchor="m")
            headline = caption
        else:
            headline = section_title
        self.title(slide, _fit(headline, 120), MARGIN, 0.7 if caption else 0.5,
                   SLIDE_W - 2 * MARGIN, 0.95, 22, D.WHITE)
        top = 1.8
        bottom = SLIDE_H - 0.68
        _, box = self.picture(slide, image_path, MARGIN, top, SLIDE_W - 2 * MARGIN,
                              bottom - top, alt=alt, frame="FFFFFF")
        if timestamp is not None:
            self.chip(slide, MARGIN, SLIDE_H - 0.5, 1.15, 0.34,
                      seconds_to_display(timestamp), "2E3070", "C9CBF0", 11,
                      bold=False)
        self.slide_number(slide, SLIDE_W - MARGIN - 1.2, SLIDE_H - 0.5, 1.2, 0.34,
                          "9A9DC8")
        return slide

    def closing(self, title: str, facts: List[str],
                logo: Optional[Path] = None):
        slide = self.new_slide(D.NAVY)
        self.box(slide, 4.6, 2.2, 8.4, 8.4, fill="23256B", oval=True)
        right = SLIDE_W - MARGIN
        # D-310: شريحة النهاية بلا شعار فشلت صارمًا؛ الشعار نفسه على
        # بطاقة بيضاء كالغلاف، بنص بديل.
        if logo is not None:
            try:
                from PIL import Image

                with Image.open(logo) as source:
                    ratio = source.width / max(1, source.height)
                height = 0.72
                width = min(3.0, height * ratio)
                height = width / ratio if ratio else height
                card_w, card_h = width + 0.3, height + 0.24
                self.box(slide, right - card_w, 0.55, card_w, card_h,
                         fill=D.WHITE, radius=0.12)
                inch = self.inches
                logo_picture = slide.shapes.add_picture(
                    str(logo), inch(right - card_w + 0.15), inch(0.67),
                    inch(width), inch(height))
                self._set_alt(logo_picture, "شعار معين")
            except Exception as exc:                  # noqa: BLE001
                logger.warning(f"تعذّر شعار شريحة النهاية: {exc}")
        self.box(slide, right - 0.9, 2.35, 0.9, 0.09, fill=D.ACCENT)
        self.title(slide, "نهاية العرض", MARGIN + 3.0, 2.6, right - MARGIN - 3.0, 1.2,
                   44, D.WHITE)
        self.text(slide, MARGIN + 3.0, 3.85, right - MARGIN - 3.0, 1.2,
                  _fit(title, 100), 20, "C9CBF0", spacing=1.2)
        if facts:
            self.text(slide, MARGIN + 3.0, 5.2, right - MARGIN - 3.0, 0.4,
                      "  ·  ".join(facts), 14, "9A9DC8")
        return slide


# ---------------------------------------------------------------------
def export(ctx: ExportContext) -> Optional[Path]:
    try:
        from pptx import Presentation
        from pptx.util import Inches
    except ModuleNotFoundError:
        logger.info(INSTALL_HINT)
        return None

    from document.privacy import (
        atomic_write_with,
        check_cancel,
        safe_image_path,
        stripped_image_bytes,
    )

    check_cancel(ctx.cancel_token)
    ctx = sanitized_context(ctx)
    plan = ctx.plan
    if not plan.sections:
        logger.warning("خطة بلا أقسام — تُخطّى الشرائح.")
        return None

    font = getattr(ctx.document_config, "font_family", None) or "Arial"
    from document.privacy import scrub_value as _scrub_title
    # عنوان فراغات/علامات تحكم وحده ليس عنوانًا: كان يخرج غلافًا
    # وتذييلًا فارغين صامتًا لأن "   " قيمة صادقة في بايثون.
    _blank = " \t\r\n​‎‏⁠﻿"
    title = ((plan.title or "").strip(_blank)
             or (_scrub_title(ctx.base_path.stem) or "").strip(_blank)
             or "عرض معين")

    presentation = Presentation()
    presentation.slide_width = Inches(SLIDE_W)   # ‏16:9
    presentation.slide_height = Inches(SLIDE_H)
    deck = _Deck(presentation, font, title)

    import tempfile

    with tempfile.TemporaryDirectory(prefix="vtad_pptx_") as workspace:
        staging = Path(workspace)
        stripped: dict = {}

        def staged(source: Path) -> Optional[Path]:
            """نسخة مجرّدة EXIF مؤقتة — الأصل لا يدخل الحزمة حرفيًّا."""
            if source not in stripped:
                data = stripped_image_bytes(source)
                if data is None:
                    stripped[source] = None
                else:
                    suffix = ".png" if data.startswith(b"\x89PNG") else ".jpg"
                    target = staging / f"img{len(stripped) + 1:03d}{suffix}"
                    target.write_bytes(data)
                    stripped[source] = target
            return stripped[source]

        def figures_of(section):
            found = []
            for block in section.blocks:
                if block.kind != "figure" or not block.image_filename:
                    continue
                source = safe_image_path(ctx.images_dir, block.image_filename)
                if source is not None:
                    image = staged(source)
                    if image is not None:
                        found.append((block, image))
            return found

        per_section = []
        for section in plan.sections:
            seen_caps, chosen = set(), []
            for block, image in figures_of(section):
                key = " ".join((block.caption or "").split()).lower()
                if key and key in seen_caps:
                    continue
                seen_caps.add(key)
                chosen.append((block, image))
                if len(chosen) >= MAX_FIGURES_PER_SECTION:
                    break
            per_section.append(chosen)
        cover_figure = next((f[0] for f in per_section if f), None)
        first_image = cover_figure[1] if cover_figure else None
        if first_image is not None:
            for figures in per_section:
                if figures and figures[0][1] is first_image:
                    figures.pop(0)
                    break

        points = _dedupe([_shorten(p) for p in (plan.key_points or [])
                          if (p or "").strip()
                          and not _is_raw_fragment(p)
                          and _similar(p, plan.abstract or "") < 0.65]
                         )[:MAX_BULLETS]
        points = [pt for pt in points if pt and not _is_raw_fragment(pt)]
        has_summary = bool(plan.abstract or points)
        overhead = 2 + (1 if len(plan.sections) >= 5 else 0) \
            + (1 if has_summary else 0)
        groups = deck_groups(len(plan.sections),
                             [len(f) for f in per_section],
                             overhead=overhead)
        section_titles = display_titles(plan.sections)
        group_titles = []
        group_figures = []
        for indices, allowance in groups:
            if len(indices) == 1:
                group_titles.append(section_titles[indices[0]])
            else:
                group_titles.append(_fit(
                    "، ".join(section_titles[i] for i in indices), 70))
            chosen = [item for i in indices for item in per_section[i]]
            group_figures.append(chosen[:allowance])
        # D-310: مجموعة بلا لقطة (قسمها بلا لقطة أو سرق الغلاف
        # وحيدتها) تستعير أقرب لقطة من الخطة نفسها لشريحة قسمها —
        # شريحة قسم نصية وحدها فشلت صارمًا. الاستعارة لشريحة القسم
        # فقط ولا تضيف شريحة لقطة مكررة بعدها.
        pool = [item for figures in per_section for item in figures]
        if cover_figure is not None:
            pool.append(cover_figure)
        for group_index, figures in enumerate(group_figures):
            if figures or not pool:
                continue
            nearest = min(
                range(len(group_figures)),
                key=lambda j: (abs(j - group_index)
                               if group_figures[j] else len(group_figures)))
            borrowed = (group_figures[nearest][0]
                        if group_figures[nearest] else pool[0])
            group_figures[group_index] = [borrowed]
        total_figures = len({
            id(image) for figures in group_figures for _block, image in figures
        } | ({id(first_image)} if first_image is not None else set()))
        _processed = float(getattr(plan, "processed_duration_seconds", 0.0)
                           or 0.0)
        _full = ctx.metadata.duration_seconds
        _duration = (_processed if _processed and _full
                     and _processed < _full - 1 else _full)
        facts = [f"المدة {seconds_to_display(_duration)}",
                 D.ar_count(len(plan.sections), "section")]
        if total_figures:
            facts.append(D.ar_count(total_figures, "figure"))
        from document.branding import resolve_logo

        _logo_config = ctx.document_config
        if _logo_config is None:
            from config.settings import DocumentConfig

            _logo_config = DocumentConfig()
        logo = resolve_logo(_logo_config)
        if logo is not None and Path(logo).is_file() \
                and not Path(logo).is_symlink():
            logo = staged(Path(logo))
        else:
            logo = None
        deck.cover(title, plan.subtitle, facts, first_image, logo=logo)

        if len(group_titles) >= 5:
            pages = agenda_pages(group_titles)
            for part, page in enumerate(pages, start=1):
                check_cancel(ctx.cancel_token)
                deck.agenda(page, part, len(pages))

        if has_summary:
            deck.summary((plan.abstract or "").strip() if points else "",
                         points or [_shorten(plan.abstract, 160)])

        total = len(groups)
        for number, ((indices, _allowance), figures) in enumerate(
                zip(groups, group_figures), start=1):
            check_cancel(ctx.cancel_token)
            group_sections = [plan.sections[i] for i in indices]
            bullets = group_bullets(group_sections)
            summary = (slide_summary(group_sections[0],
                                     group_titles[number - 1], bullets)
                       if len(indices) == 1 else "")
            notes = "\n\n".join(
                f"{section_titles[i]}\n{_speaker_notes(plan.sections[i])}"
                for i in indices)
            # أول لقطة داخل شريحة القسم نفسها (D-310)، وبقيتها شرائح
            # كاملة — لا تكرار اللقطة نفسها على شريحتين متتاليتين.
            section_image = figures[0] if figures else None
            deck.section(
                number, total, group_titles[number - 1],
                summary, bullets, notes,
                image=section_image[1] if section_image else None,
                image_alt=(describe(section_image[0],
                                    section_image[0].image_id)
                           if section_image else ""))
            for index, (block, image_path) in enumerate(
                    figures[1:], start=2):
                check_cancel(ctx.cancel_token)
                try:
                    deck.figure(image_path, group_titles[number - 1],
                                block.caption, block.timestamp, index,
                                len(figures),
                                alt=describe(block, block.image_id))
                    deck.notes(deck.prs.slides[-1],
                               (block.caption or "").strip())
                except Exception as exc:
                    if type(exc).__name__ == "PipelineCancelledError":
                        raise
                    logger.warning(
                        f"تعذّرت إضافة الشريحة {block.image_filename}: {exc}")

        deck.closing(title, [D.ar_count(len(plan.sections), "section")]
                     + ([D.ar_count(total_figures, "figure")]
                        if total_figures else []), logo=logo)

        props = presentation.core_properties
        props.title = title
        props.subject = plan.subtitle or ""
        props.language = "ar-SA"
        # قالب python-pptx يحمل lastModifiedBy غريبًا — يُستبدل لا يُورَّث.
        props.author = "معين"
        props.last_modified_by = "معين"
        props.comments = ""
        props.keywords = ""
        props.category = ""
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        props.created = now
        props.modified = now
        props.revision = 1
        props.version = "1"

        path = ctx.sibling(".pptx")
        check_cancel(ctx.cancel_token)
        atomic_write_with(path, lambda tmp: presentation.save(str(tmp)))
        return path


def _unavailable_reason() -> str:
    """``""`` إن كانت python-pptx مثبّتة — بلا استيرادها (بطيء عند الإقلاع)."""
    import importlib.util

    return "" if importlib.util.find_spec("pptx") is not None else INSTALL_HINT


export.unavailable_reason = _unavailable_reason  # type: ignore[attr-defined]
register("pptx", export)
