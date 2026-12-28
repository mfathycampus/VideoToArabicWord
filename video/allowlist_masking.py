"""تركيب C لتمويه «معين» (إعادة معايرة D-410، 2026-12-28 10:47).

الطريق الطبيعي المثبت في السوق (Presidio/DLP/Scribe/Tango):
allowlist default-deny طبقة أولى + كاشفات فئات المشروع القائمة
(``video.sensitive``: أسماء أشخاص/بريد/هاتف/IBAN/معرّفات) فيتو
على ما بقي + fail-closed في طبقة الاستدعاء + مراجعة بشرية قبل
التصدير. لا ادعاء 100% آلي ولا صفر تسريب مضمون؛ حد مقبول معلن
وحد قتل في ملف إعادة المعايرة.

قرار واحد معكوس عن التمويه التعدادي الموقوف عند geometric22
(حكم 2026-12-28 10:36 الرياض): البقاء استثناء يحتاج إثباتًا،
والطمس هو الأصل.

- سطر OCR يبقى ظاهرًا فقط إن كانت **كل** توكناته ضمن كلمات
  تفريغ المقطع الصوتي أو معجم مصطلحات المادة المعلن. أي سطر
  آخر يُطمس شريطًا أسود كامل العرض على صفّه.
- لا فحص لشكل القيمة أو ترميزها أو فواصلها إطلاقًا: المعرّف
  بأي شكل ليس في قائمة السماح أصلًا، فشكله لا يغيّر القرار.
  القرار عضوية قائمة سماح فقط، بلا تعداد أشكال وبلا عتبات.
- توكنات الأعلام في التفريغ لا تدخل السماح: التوكن المكتوب
  بحرف كبير في غير أول الجملة (أو بحروف كبيرة كلها أو مختلطة
  الحالة) علامة علم في الإملاء اللاتيني، فيُستبعد من السماح
  ولو ورد منطوقًا، ما لم يُعلن في معجم المادة صراحة.
- كاشفات الفئات القائمة فيتو في الاتجاهين (جذور خصم allowlist
  2026-12-28): توكن يصنّفه الكاشف اسمَ شخص أو قيمة حساسة في
  سياق التفريغ لا يدخل السماح ولو نُطق حرفيًا (علم عربي بلا
  حالة حروف، أول جملة، بعد لقب، ASR بحروف صغيرة، هاتف/بريد/
  IBAN منطوق)، وسطر شاشة يحمل توكنًا مصنّفًا يُطمس ولو كانت
  كل توكناته مسموحة. المعجم المعلن (قرار بشري) يعفي من فيتو
  اسم الشخص وحده، لا من فيتو القيمة الحساسة أبدًا.
- الحبر: الطمس داخل صندوق السطر المطموس نفسه وحده؛ حبر
  الجيران والرسم خارج صناديق الأسطر محمي لا يُمحى (خصم Q10:
  شريط بعرض الإطار ومحو الحبر الشارد دمّرا إطارًا صوريًا).
  وعند تعارض صندوق سماح مع صندوق طمس يفوز الطمس في التعارض.
- إن لم يتغير أي بكسل تُرجع بايتات الإطار كما هي حرفيًا.

مقايضات وحدود معلنة (اتجاه الخطأ آمن: طمس زائد لا تسريب):
- عنوان شاشة لم يُنطق ولم يدخل المعجم يُطمس، ورسم/صورة خارج
  صناديق السماح يُمحى حبره؛ الخصوصية أولًا.
- علم خارج معجم كاشف الأسماء القائم ولا علامة إملائية له قد
  يمر إن نُطق؛ حدّ الكاشف المعلن نفسه في السوق، وعلاجه مراجعة
  بشرية قبل التصدير لا تعداد أشكال جديد. وكلمة-اسم داخل
  المعجم المعلن مسموحة بإعلان صاحبها.
- همزات العربية حروف متمايزة لا تُدمج: «أمل» المنطوقة لا
  تسمح «امل» على الشاشة، وصورة همزة مختلفة لكلمة نظيفة
  تُطمس (طمس زائد آمن) ما لم تُعلن في المعجم.
- سطر سماح قرأه OCR خطأً (false-allow) حدّه إعادة OCR على
  البايتات النهائية ببوابة fail-closed في طبقة الاستدعاء،
  وهي خارج هذه الوحدة.
"""
from __future__ import annotations

import io
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

import numpy as np
from PIL import Image

#: منهيات الجملة: بعدها الحرف الكبير بداية جملة لا علامة علم.
_SENTENCE_END = frozenset(".!?؟…")


@dataclass(frozen=True)
class OcrLine:
    """سطر OCR بصندوقه على الإطار (إحداثيات شاملة الطرفين)."""

    text: str
    x0: int
    y0: int
    x1: int
    y1: int


def _normalize(token: str) -> str:
    """صورة مقارنة واحدة للتوكن: توحيد يونيكود لا فحص شكل.

    NFKC يوحّد الصور العرضية/الصغيرة للحرف نفسه، وتُنزع علامات
    التشكيل والاتجاه والتطويل، وتُوحّد الأرقام العشرية بأي
    نظام كتابة إلى قيمتها، ثم casefold. لا تُدمج حروف عربية
    متمايزة (ى/ي، ة/ه، أ/إ/آ/ا) حتى لا تُسمح كلمة بسماح أخرى:
    علامات الهمزة والمدة المركّبة (U+0653..U+0655, U+0674)
    ليست تشكيلًا يُنزع، فحذفها كان يدمج «أمل» بـ«امل».
    """
    text = unicodedata.normalize("NFKC", token)
    text = unicodedata.normalize("NFD", text)
    chars = []
    for ch in text:
        category = unicodedata.category(ch)
        if ch in "\u0653\u0654\u0655\u0674":
            chars.append(ch)
        elif category in ("Mn", "Me", "Cf") or ch == "ـ":
            continue
        if category == "Nd":
            chars.append(str(unicodedata.digit(ch)))
        else:
            chars.append(ch)
    text = unicodedata.normalize("NFC", "".join(chars))
    return text.casefold()


def _strip_edge_punctuation(token: str) -> str:
    """نزع ترقيم الحواف فقط؛ الترقيم الداخلي جزء من التوكن.

    «(الماء)،» توكنه «الماء»، أما توكن بفاصل داخلي فلا يساوي
    أيًّا من جزأيه، فيبقى خارج السماح ما لم يرد كما هو منطوقًا
    أو معلنًا في المعجم.
    """
    start, end = 0, len(token)
    while start < end and unicodedata.category(token[start]).startswith("P"):
        start += 1
    while end > start and unicodedata.category(token[end - 1]).startswith("P"):
        end -= 1
    return token[start:end]


def _tokens(text: str) -> list[str]:
    """توكنات نص بصورة المقارنة، فارغ الترقيم وحده يسقط."""
    out = []
    for raw in (text or "").split():
        token = _normalize(_strip_edge_punctuation(
            unicodedata.normalize("NFKC", raw)))
        if token:
            out.append(token)
    return out


def _is_proper_marked(raw_token: str, sentence_initial: bool) -> bool:
    """هل يحمل التوكن علامة علم إملائية في التفريغ؟

    حرف كبير في غير أول الجملة، أو حروف كبيرة كلها، أو حالة
    مختلطة. النص بلا حالة حروف (عربية/أرقام) لا علامة فيه.
    """
    stripped = _strip_edge_punctuation(
        unicodedata.normalize("NFKC", raw_token))
    cased = [ch for ch in stripped if ch.islower() or ch.isupper()]
    if not cased or all(ch.islower() for ch in cased):
        return False
    capitalized = cased[0].isupper() and all(
        ch.islower() for ch in cased[1:])
    if capitalized:
        return not sentence_initial
    return True


def _category_flagged(text: str) -> tuple[set[str], set[str]]:
    """توكنات يصنّفها كاشفا الفئات القائمان: (أسماء أشخاص، قيم حساسة).

    ``video.sensitive.detect_person_names`` بسياق النص كله، ولكل
    توكن وحده بصورة مبدوءة بحرف كبير أيضًا حتى لا يفلت علم ASR
    بحروف صغيرة من كاشف يعتمد حالة الحروف؛ والقيم الحساسة
    بـ``scrub_sensitive_text(detect_names=False)`` و``is_identifier``
    القائمين. لا قائمة أسماء أو أشكال جديدة هنا.
    """
    from video.sensitive import (
        detect_person_names,
        is_identifier,
        scrub_sensitive_text,
    )

    person: set[str] = set()
    sensitive: set[str] = set()
    for name in detect_person_names(text or ""):
        person.update(_tokens(name))
    for raw in (text or "").split():
        stripped = _strip_edge_punctuation(
            unicodedata.normalize("NFKC", raw))
        token = _normalize(stripped)
        if not token:
            continue
        if detect_person_names(stripped) or (
                stripped[:1].islower()
                and detect_person_names(stripped[:1].upper()
                                        + stripped[1:])):
            person.add(token)
        if is_identifier(stripped) or scrub_sensitive_text(
                stripped, (), detect_names=False) != stripped:
            sensitive.add(token)
    # قيمة حساسة موزعة على توكنات (هاتف بمسافات): ما حذفه
    # التنقية من النص كله لا يدخل السماح بأجزائه.
    scrubbed = scrub_sensitive_text(text or "", (), detect_names=False)
    if scrubbed != (text or ""):
        remaining = _tokens(scrubbed)
        for token in _tokens(text or ""):
            if token in remaining:
                remaining.remove(token)
            else:
                sensitive.add(token)
    return person, sensitive


def _allowlist(transcript: str, glossary: Iterable[str]) -> set[str]:
    """قائمة السماح: كلمات التفريغ غير الأعلام + المعجم المعلن.

    ورود التوكن مرة واحدة بعلامة علم يستبعده من سماح التفريغ
    كله (فشل مغلق)؛ والمعجم المعلن وحده يعيده، لأنه إعلان
    صاحب المادة لا استنتاج شكل.
    """
    allowed: set[str] = set()
    proper: set[str] = set()
    sentence_initial = True
    for raw in (transcript or "").split():
        token = _normalize(_strip_edge_punctuation(
            unicodedata.normalize("NFKC", raw)))
        if token:
            if _is_proper_marked(raw, sentence_initial):
                proper.add(token)
            else:
                allowed.add(token)
        tail = raw.rstrip()
        while tail and unicodedata.category(tail[-1]).startswith(("P", "S")):
            if tail[-1] in _SENTENCE_END:
                break
            tail = tail[:-1]
        sentence_initial = bool(tail) and tail[-1] in _SENTENCE_END
    allowed -= proper
    # فيتو كاشفات الفئات على التفريغ: المنطوق المصنّف اسمًا أو
    # قيمة حساسة لا يصنع سماحًا لظهوره على الشاشة.
    person, sensitive = _category_flagged(transcript or "")
    allowed -= person | sensitive
    for entry in glossary or ():
        allowed.update(_tokens(entry))
    return allowed


def _rect_mask(shape: tuple[int, int], line: OcrLine) -> np.ndarray:
    """قناع صندوق السطر مقصوصًا على حدود الإطار."""
    height, width = shape
    mask = np.zeros((height, width), dtype=bool)
    x0, x1 = sorted((int(line.x0), int(line.x1)))
    y0, y1 = sorted((int(line.y0), int(line.y1)))
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, width - 1), min(y1, height - 1)
    if x0 <= x1 and y0 <= y1:
        mask[y0:y1 + 1, x0:x1 + 1] = True
    return mask


def mask_frame_default_deny(
    frame: bytes,
    lines: Sequence[OcrLine],
    *,
    transcript: str = "",
    glossary: Optional[Iterable[str]] = None,
) -> tuple[bytes, list[OcrLine], list[OcrLine]]:
    """اطمس كل ما لم يثبت سماحه من إطار واحد.

    يرجع (بايتات الإطار بعد الطمس، سطور السماح، سطور الطمس)
    بترتيب الإدخال. سطر بلا توكنات لا إثبات له فيُطمس.
    إطار تالف يرفع خطأ فك الترميز كما هو؛ إغلاق البوابة على
    الخطأ مسؤولية المستدعي (fail-closed).
    """
    lines = list(lines)
    glossary_tokens: set[str] = set()
    for entry in glossary or ():
        glossary_tokens.update(_tokens(entry))
    allowed = _allowlist(transcript, glossary or ())
    kept: list[OcrLine] = []
    masked: list[OcrLine] = []
    for line in lines:
        tokens = _tokens(line.text)
        # فيتو كاشفات الفئات على سطر الشاشة نفسه: سماح التفريغ
        # لا يلغي تصنيفًا قائمًا؛ المعجم المعلن يعفي اسم الشخص
        # وحده (قرار بشري)، والقيمة الحساسة تُطمس دائمًا.
        person, sensitive = _category_flagged(line.text)
        vetoed = bool(sensitive) or bool(person - glossary_tokens)
        if tokens and not vetoed and all(
                token in allowed for token in tokens):
            kept.append(line)
        else:
            masked.append(line)

    opened = Image.open(io.BytesIO(frame))
    opened.load()
    image: Image.Image = opened
    if image.mode in ("RGBA", "LA") or (
            image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, rgba).convert("RGB")
    else:
        image = image.convert("RGB")
    pixels = np.asarray(image).copy()
    height, width = pixels.shape[:2]

    protected = np.zeros((height, width), dtype=bool)
    for line in kept:
        protected |= _rect_mask((height, width), line)
    for line in masked:
        protected &= ~_rect_mask((height, width), line)

    out = pixels.copy()
    # الطمس داخل صندوق السطر المطموس نفسه وحده، لا شريطًا بعرض
    # الإطار يدمر رسم الجيران في نفس الصف (Q10).
    masked_region = np.zeros((height, width), dtype=bool)
    for line in masked:
        region = _rect_mask((height, width), line) & ~protected
        masked_region |= region
        out[region] = (0, 0, 0)
    # حبر فاته OCR (كسور خصم Q10/P-25): مكوّنات حبر شاردة رفيعة/
    # قليلة الامتلاء خارج صناديق السماح والطمس تُمحى للخلفية —
    # ضربات حروف لم يقرأها OCR — بينما كتلة رسم/صورة صلبة كبيرة
    # محمية. والمراجعة البشرية لكل لقطة هي البوابة الأخيرة.
    colors, counts = np.unique(
        pixels.reshape(-1, 3), axis=0, return_counts=True)
    bg = colors[int(np.argmax(counts))]
    stray = (np.any(pixels != bg, axis=2)
             & ~protected & ~masked_region)
    if stray.any():
        out[_thin_stray_components(stray) & ~masked_region] = bg

    if np.array_equal(out, pixels):
        return frame, kept, masked
    buf = io.BytesIO()
    Image.fromarray(out).save(buf, format="PNG")
    return buf.getvalue(), kept, masked


def _thin_stray_components(stray) -> "np.ndarray":
    """قناع مكوّنات الحبر الشارد الرفيعة (ضربات حروف فاتها OCR).

    مكوّن يُمحى إن كان قليل الامتلاء داخل صندوقه المحيط أو رفيعًا
    أو صغيرًا؛ كتلة صلبة كبيرة (رسم/صورة/لوحة) تبقى. التسمية
    بمقاطع صفوف واتحادها، بلا تبعية إضافية.
    """
    height, width = stray.shape
    parent: list[int] = []
    runs: list[tuple[int, int, int]] = []  # (y, x0, x1) شامل الطرفين

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    # مقاطع كل صف دفعة واحدة بـnumpy: بداية/نهاية كل تتابع حبر
    padded = np.zeros((height, width + 2), dtype=bool)
    padded[:, 1:-1] = stray
    edges = np.diff(padded.astype(np.int8), axis=1)
    starts_y, starts_x = np.nonzero(edges == 1)
    _, ends_x = np.nonzero(edges == -1)
    prev: list[int] = []
    cur: list[int] = []
    prev_y = -2
    for y, x0, x1 in zip(starts_y.tolist(), starts_x.tolist(),
                          (ends_x - 1).tolist()):
        if y != prev_y:
            prev = cur if y == prev_y + 1 else []
            cur = []
        idx = len(runs)
        runs.append((y, x0, x1))
        parent.append(idx)
        cur.append(idx)
        for other in prev:
            _, ox0, ox1 = runs[other]
            if ox0 <= x1 + 1 and x0 <= ox1 + 1:
                ra, rb = find(idx), find(other)
                if ra != rb:
                    parent[ra] = rb
        prev_y = y
    stats: dict[int, list[int]] = {}
    for idx, (y, x0, x1) in enumerate(runs):
        root = find(idx)
        st = stats.setdefault(root, [0, y, y, x0, x1])
        st[0] += x1 - x0 + 1
        st[1] = min(st[1], y)
        st[2] = max(st[2], y)
        st[3] = min(st[3], x0)
        st[4] = max(st[4], x1)
    erase_roots = set()
    for root, (area, y0, y1, x0, x1) in stats.items():
        box_h, box_w = y1 - y0 + 1, x1 - x0 + 1
        fill = area / float(box_h * box_w)
        if fill < 0.35 or min(box_h, box_w) <= 3 or area < 400:
            erase_roots.add(root)
        elif fill < 0.97 and box_h <= 170 and box_w >= 40:
            # شريط نص سالب: كتلة صلبة بارتفاع سطر تحوي ثقوب
            # حروف بلون الخلفية — صندوقها كله يُمحى (P-25)
            erase_roots.add(root)
            stats[root] = [area, y0, y1, x0, x1]
    mask = np.zeros((height, width), dtype=bool)
    for root in erase_roots:
        _a, y0, y1, x0, x1 = stats[root]
        if _a / float((y1 - y0 + 1) * (x1 - x0 + 1)) >= 0.35:
            mask[y0:y1 + 1, x0:x1 + 1] = True
    for idx, (y, x0, x1) in enumerate(runs):
        if find(idx) in erase_roots:
            mask[y, x0:x1 + 1] = True
    return mask


def lines_from_ocr_words(words: Sequence[dict]) -> list[OcrLine]:
    """كلمات OCR الإنتاج (``video.ocr``) ← سطور بصناديقها.

    التجميع بمفتاح سطر Tesseract إن وجد، وإلا بتقاطع الصف
    العمودي؛ ترتيب الكلمات داخل السطر كما قرأها OCR.
    """
    groups: dict = {}
    order: list = []
    for word in words or ():
        text = str(word.get("text") or "").strip()
        if not text:
            continue
        try:
            left = float(word["left"]); top = float(word["top"])
            width = float(word["width"]); height = float(word["height"])
        except (KeyError, TypeError, ValueError):
            continue
        key = word.get("line")
        if key is None or all(part is None for part in key):
            key = ("row", round(top / max(height, 1.0)))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append((left, top, left + width, top + height, text))
    lines = []
    for key in order:
        parts = sorted(groups[key], key=lambda part: part[0])
        lines.append(OcrLine(
            " ".join(part[4] for part in parts),
            int(min(part[0] for part in parts)),
            int(min(part[1] for part in parts)),
            int(max(part[2] for part in parts)),
            int(max(part[3] for part in parts)),
        ))
    return lines


def apply_composite_c_to_file(path, words: Sequence[dict], *,
                              transcript: str = "",
                              glossary: Optional[Iterable[str]] = None,
                              ) -> tuple[int, int]:
    """تركيب C على ملف لقطة إنتاجي في مكانه: (سطور باقية، مطموسة).

    يُكتب الملف فقط إن تغيّرت بايتاته؛ أي فشل يرفع كما هو
    ليغلق المستدعي البوابة (fail-closed) لا ليمرّر الأصل.
    """
    from pathlib import Path

    target = Path(path)
    original = target.read_bytes()
    out, kept, masked = mask_frame_default_deny(
        original, lines_from_ocr_words(words),
        transcript=transcript, glossary=glossary)
    if out != original:
        target.write_bytes(out)
    return len(kept), len(masked)
