"""ما يتجاوز أسماء الأشخاص: شاشات الدخول، وأرقام الهوية، والروابط، والمسارات.

``video/redact.py`` يموّه **الأسماء**. رُصد على تشغيل حقيقي (1.15.1، تسجيل
49 دقيقة عن Schoology وChalk وTeams) أن ذلك لا يكفي:

* **صفحة تصحيح اختبار** أظهرت صفوف الطلاب بأرقامهم الأكاديمية كاملة
  (``13111819712``) وأسمائهم العربية، وأسماءً لاتينية قرأها OCR مشوّهة
  («knalid aigahtani») فلم تطابق قائمة الأسماء. الرقم الطويل يُقرأ بثبات
  أكبر من الاسم، فهو هنا **مرساة الصفّ**: يُطمس ما حوله في السطر نفسه.
* **أربع شاشات دخول** (Microsoft: «Sign in»، «Stay signed in?»، مفتاح المرور)
  أُرسلت إلى نموذج الرؤية ووُضعت في المستند. شاشة الدخول لا تضيف إلى الدليل
  ما لا تقوله الخطوة («سجّل الدخول بحساب معارف»)، وفيها اقتراحات مدير كلمات
  المرور وحسابات المستخدم — فتُحجب افتراضيًّا (``document.withhold_sensitive_screens``).
* **شريط العنوان** يحمل معرّفات مقرّرات وتقييمات ورموز OAuth
  (``client_id=…&redirect_uri=…``). يبقى اسم النطاق (‏«maarif.schoology.com»
  خطوةٌ تعليمية) ويُطمس ما بعده.
* **مسارات الملفات** (‏``C:\\Users\\<اسم>\\…``) تكشف اسم حساب الجهاز وبنية
  مجلدات المؤسسة.

والاتجاه نفسه كما في ``redact``: الخطأ نحو الطمس أرخص من كشفٍ لا يُستردّ.
"""
from __future__ import annotations

import re
from collections import OrderedDict
from typing import Iterable, Optional

#: رقم هوية/أكاديمي/جوال: تسعة أرقام فأكثر في كلمة أغلبها أرقام. التواريخ
#: (‏26/10/18) والأوقات وأرقام الشعب (‏6046704) أقصر من ذلك.
_MIN_ID_DIGITS = 9
#: نصف عرض الشريط المطموس حول الرقم في سطره (بكسل الصورة الأصلية). جدول
#: Schoology: الاسم يبدأ بعد الرقم بنحو 80–150 بكسل، والدرجة قبله بنحو 140.
ID_ROW_HALF_WIDTH_PX = 260
#: رقمٌ مقطوع في عمود أرقام الهوية: أقلّ عدد أرقام، وأقصى انحراف عن العمود.
_MIN_PARTIAL_DIGITS = 5
ID_COLUMN_TOLERANCE_PX = 45

_URL = re.compile(
    # المخطّط، وOCR يُسقط النقطتين كثيرًا: «https//maarif.schoology.com/…»
    r"^(?:[a-z][a-z0-9+.-]*:?/{1,2}|www\.)?"
    r"(?P<host>(?:[a-z0-9-]+\.)+[a-z]{2,})"            # النطاق
    r"(?P<rest>[/?#].*)$", re.I)
_PATH = re.compile(r"(?:^[A-Za-z]:[\\/]|^\\\\|[\\/](?:Users|home|Documents|Desktop)[\\/])",
                   re.I)

#: علامات شاشة الدخول. القويّ منها يكفي وحده؛ «Sign in» وحدها لا تكفي —
#: تظهر زرًّا في رأس كل صفحة تقريبًا.
_LOGIN_STRONG = re.compile(
    r"\bpass(?:word|key|code)\b|stay signed in|forgot (?:your )?password|"
    r"enter (?:your )?password|can'?t access your account|sign-?in options|"
    r"verify your identity|two-?step verification|authenticator app|"
    r"verification code|one-?time (?:code|password)|\b\d[ -]?digit code\b|"
    r"enter (?:the |your )?(?:verification )?code|"
    r"كلمة (?:ال)?مرور|كلمة السر|رمز التحقق|كود التحقق|نسيت كلمة",
    re.I)
_LOGIN_WEAK = re.compile(r"\bsign ?in\b|\blog ?in\b|تسجيل الدخول", re.I)
_LOGIN_CONTEXT = re.compile(
    r"\b(?:account|e-?mail|username|user name|phone|skype|microsoft|google|"
    r"no account|create one)\b|البريد|اسم المستخدم|الحساب",
    re.I)

LOGIN = "login"

#: علامات اتجاه يزرعها Tesseract حول النص المختلط — تُنزع قبل أي مطابقة.
_BIDI_MARKS = re.compile(r"[‎‏‪-‮⁦-⁩﻿]")


def _clean(token: str) -> str:
    return _BIDI_MARKS.sub("", token or "").strip()


def classify_screen(text: str) -> list[str]:
    """أنواع المحتوى الحساس في اللقطة كلّها — ``["login"]`` أو ``[]``."""
    text = text or ""
    if _LOGIN_STRONG.search(text):
        return [LOGIN]
    if _LOGIN_WEAK.search(text) and _LOGIN_CONTEXT.search(text):
        # «Sign in» زرًّا في رأس صفحة عادية لا يصحبه «account/email».
        return [LOGIN]
    return []


def _digits(token: str) -> int:
    return sum(ch.isdigit() for ch in token)


_DATE_LIKE = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}$|"
                        r"^\d{1,2}[-/]\d{1,2}[-/]\d{4}$")
_INVOICE_LIKE = re.compile(r"^[A-Za-z]{2,5}-\d{4}-\d{1,6}$")


def is_identifier(token: str) -> bool:
    token = _clean(token).strip("()[]{}.,:;|-—")
    # «INV-2026-045» قُرئت أرقامًا مشوَّهة فصارت مرساة صفٍّ ومُحيت مع
    # وسمها، والتاريخ «2026-12-20» كذلك في تشغيل المنطق المثالي.
    # رقم هوية/جوال لا يحمل سنة بأربعة أرقام بين شرطتين.
    if _DATE_LIKE.match(token) or _INVOICE_LIKE.match(token):
        return False
    segments = re.split(r"[-/]", token)
    if len(segments) >= 3 and any(
            len(seg) == 4 and seg[:2] in ("19", "20") and seg.isdigit()
            for seg in segments):
        return False
    digits = _digits(token)
    return digits >= _MIN_ID_DIGITS and digits >= 0.75 * max(1, len(token))


#: نطاقٌ وحده بلا مسار — يُعرف به رابطٌ قسمه OCR كلمتين.
_HOST = re.compile(
    r"^(?:[a-z][a-z0-9+.-]*:?/{1,2}|www\.)?(?:[a-z0-9-]+\.)+[a-z]{2,}$", re.I)
#: ما يدلّ على أن الكلمة بقية رابط أو مسار لا كلامٌ بعده.
_CONTINUATION_MARKS = frozenset("/\\?=&#")


def _continues(previous: str, token: str) -> bool:
    """هل ``token`` بقية رابط/مسار قسمه OCR؟ (1.24.0)

    Tesseract يقسم المسار عند الشرطة المائلة: ``C:\\Users\\`` · ``Leen\\`` ·
    ``Documents\\``. كانت كل كلمة تُحكم وحدها، فيُطمس ``C:\\Users\\`` ويبقى
    **اسم الحساب** — الجزء الحساس نفسه. رصده ``tools/eval_redaction.py``.
    البقية: ما يلي فاصلًا، أو ما فيه علامة رابط/مسار.
    """
    return previous.rstrip().endswith(("/", "\\")) or any(
        mark in token for mark in _CONTINUATION_MARKS)


def _url_tail_box(word: dict) -> dict | None:
    """مستطيل الجزء بعد النطاق — أو ``None`` إن لم يكن الرابط ذا مسار.

    الإحداثيات لكلمةٍ كاملة؛ الجزء يُقدَّر بنسبة الحروف، مع هامش نحو اليسار
    كي لا ينجو أول حرفٍ من المسار.
    """
    text = word["text"].strip("()[]<>\"'")
    match = _URL.match(text)
    if not match or len(match.group("rest")) < 2:
        return None
    start = text.find(match.group("rest"))
    ratio = max(0.0, (start - 1) / max(1, len(text)))
    left = word["left"] + word["width"] * ratio
    return {"left": left, "top": word["top"],
            "width": word["left"] + word["width"] - left, "height": word["height"]}


#: أسرار ظاهرة كنصّ: مفاتيح API ورموز وصول. تدقيق اليوم 2: كانت تمرّ كلها.
_SECRET = re.compile(
    r"^(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"AIza[A-Za-z0-9_-]{20,}|[A-Za-z]{2,5}[-_]\d{6,})$")
_SECRET_LABEL = re.compile(
    r"^(?:api[-_ ]?key|access[-_ ]?token|secret|password|passwd|token|"
    r"مفتاح.*|السر|كلمة)$", re.I)
#: قيمة سرّية الشكل ولو قصّرها OCR: مقاطع بشرطات تبدأ بحروف
#: («sk-proj-abcdefghij») — لا تشبه رقم فاتورة مقاطعُه أرقام.
_SECRET_SHAPE = re.compile(r"^[A-Za-z]{2,}-[A-Za-z]{2,}-[A-Za-z0-9_-]{6,}$")
_OTP_CONTEXT = re.compile(
    r"رمز التحقق|كود التحقق|verification code|one-?time|\botp\b|"
    r"\d[ -]?digit code", re.I)
_DIGIT_GROUP = re.compile(r"^\+?[\d٠-٩][\d٠-٩-]*$")
_IBAN_START = re.compile(r"^[A-Z]{2}\d{2}$")


def _looks_secret(token: str) -> bool:
    token = token.strip("()[]{}<>\"',:;")
    if _SECRET.match(token):
        return True
    if _SECRET_SHAPE.match(token):
        return True
    # رمز طويل مختلط بلا فواصل كلمات: حروف وأرقام وتنوّع عالٍ.
    return (len(token) >= 28 and any(c.isdigit() for c in token)
            and any(c.isalpha() for c in token)
            and len(set(token)) >= 12 and "." not in token
            and "/" not in token and "\\" not in token)


#: وسوم قيمةٍ حساسة في السطر نفسه. OCR يشوّه الأرقام («7 123 055» مكان
#: هاتف، «1 1045» مكان هوية) فلا تطابق قواعد التجميع، لكن الوسم
#: («رقم الجوال») يُقرأ سليمًا غالبًا — هو الدليل، والقيمة بجانبه تُخفى
#: ولو ناقصة. وسوم مشروعة قريبة الشكل (سعر/كمية/تاريخ/فاتورة) ليست هنا.
_VALUE_LABELS = re.compile(
    r"رقم الجوال|الجوال|جوال|الهاتف|هاتف|رقم الهوية|الهوية الوطنية|الآيبان|الايبان|"
    r"\biban\b|بطاقة|مفتاح|رمز التحقق|كود التحقق|كلمة المرور|كلمة السر|"
    r"اسم المستخدم|\bpassword\b|\busername\b|\bphone\b|\bmobile\b|"
    r"national id|api[-_ ]?key|access[-_ ]?token|\bsecret\b", re.I)
_ARABIC_ONLY = re.compile(r"^[\u0600-\u06FF]+$")


def _value_like(text: str) -> bool:
    """كلمة يمكن أن تكون قيمةً بجانب وسم حساس (لا كلمة عربية واجهة)."""
    if text.isdigit():
        return True                     # شظية رقم مشوَّه بجانب وسمه
    if re.fullmatch(r"[•·●*و]{4,}[ةه]{0,2}", text):
        return True                     # حقل كلمة مرور منقّط مقروء واوات
    if len(text) < 2 or _ARABIC_ONLY.match(text.strip(":：")):
        return False
    if any(ch.isdigit() for ch in text):
        return True
    # اسم مستخدم منقّط، بريد، كلمة مرور ظاهرة مختلطة الرموز.
    return bool(re.match(r"^[A-Za-z0-9._%+\-]{3,}$", text)
                and ("." in text or "_" in text or len(text) >= 8)
                or re.search(r"[A-Za-z].*[@!#$%^&*]", text))

def _same_visual_row(first: dict, second: dict) -> bool:
    """كلمتان في صف بصري واحد فعلًا (تداخل رأسي)، لا رقم سطر OCR وحده.

    صفوف أزرار حاسبة «789/456/123» قد تحمل رقم السطر نفسه في قراءة
    متناثرة (psm 11) وهي ثلاثة صفوف منفصلة؛ تجميعها «هوية مقسومة»
    حجب لقطة نظيفة في بوابة التمويه (CI ‏PR #140). مجموعة الهوية/
    الهاتف الحقيقية على صف واحد متداخل رأسيًا. غياب الإحداثيات
    يُبقي الحكم القديم (صف واحد) فلا يفلت رقم بلا موضع.
    """
    try:
        top_a, height_a = float(first["top"]), float(first["height"])
        top_b, height_b = float(second["top"]), float(second["height"])
    except (KeyError, TypeError, ValueError):
        return True
    if height_a <= 0 or height_b <= 0:
        return True
    overlap = min(top_a + height_a, top_b + height_b) - max(top_a, top_b)
    return overlap > 0 or abs(
        (top_a + height_a / 2) - (top_b + height_b / 2)
    ) <= 0.6 * max(height_a, height_b)


def _is_ruler_sequence(group: list[dict], texts: list[str]) -> bool:
    """مسطرة/محور أرقام متدرجة بانتظام — ليست هوية مجمّعة (D-476).

    لقطة Canva الفعلية 2027-01-01: مسطرة أفقية «0 100 200 300
    400 500» في صف بصري واحد جُمعت 16 خانة فصارت «رقمًا موسومًا»
    ومنعت المخرج كله E8003 وهي نظيفة. المسطرة تُعرف باجتماع:
    أربع مجموعات فأكثر، قيم قصيرة (≤4 خانات) تتدرج بخطوة ثابتة
    ≥10 صعودًا أو هبوطًا، ومراكز متباعدة بانتظام على الصف نفسه.
    هوية/هاتف/بطاقة مجمّعة لا تتدرج حسابيًا بانتظام مكاني معًا؛
    وبلا إحداثيات لا إعفاء (fail-closed كما كان).
    """
    if len(group) < 4 or any(not t.isdigit() or len(t) > 4
                             for t in texts):
        return False
    values = [int(t) for t in texts]
    steps = [b - a for a, b in zip(values, values[1:])]
    if not steps or len(set(steps)) != 1 or abs(steps[0]) < 10:
        return False
    try:
        centres = [float(w["left"]) + float(w["width"]) / 2
                   for w in group]
    except (KeyError, TypeError, ValueError):
        return False
    gaps = [abs(b - a) for a, b in zip(centres, centres[1:])]
    if not gaps or min(gaps) <= 0:
        return False
    # المراكز رتيبة الاتجاه (مسطرة RTL تُقرأ عكس اتجاهها المكاني)
    # والتباعد منتظم تقريبًا كما في المساطر والمحاور.
    deltas = [b - a for a, b in zip(centres, centres[1:])]
    if not (all(d > 0 for d in deltas) or all(d < 0 for d in deltas)):
        return False
    return max(gaps) <= 1.6 * min(gaps)


def _extra_sensitive(items: list[dict]) -> list[tuple[str, list[dict]]]:
    """هاتف/بطاقة/IBAN مفرّقة، أسرار، OTP بسياق، بريد قسّمه OCR."""
    found: list[tuple[str, list[dict]]] = []
    texts = [_clean(w["text"]).strip("()[]{}<>\"',:;") for w in items]
    line_text = " ".join(texts)
    for index, (word, text) in enumerate(zip(items, texts)):
        if _looks_secret(text):
            found.append(("secret", [word]))
        elif _SECRET_LABEL.match(text) and index + 1 < len(items):
            nxt = texts[index + 1]
            if len(nxt) >= 8 and _value_like(nxt):
                found.append(("secret", [items[index + 1]]))
        # بريد مقسوم: «ahmed.ali@» + «example.com» أو «ahmed» «@» «example.com»
        if text.endswith("@") and index + 1 < len(items) \
                and "." in texts[index + 1]:
            found.append(("email", [word, items[index + 1]]))
        elif text == "@" and 0 < index < len(items) - 1:
            found.append(("email", items[index - 1:index + 2]))
        # قيمة بجانب وسم حساس في السطر نفسه، ولو شوّهها OCR.
        if _VALUE_LABELS.search(line_text) and _value_like(text) \
                and not _DATE_LIKE.match(text) \
                and not _INVOICE_LIKE.match(text):
            found.append(("labelled_value", [word]))
        # OTP: رقم قصير في سطرٍ يسمّيه رمز تحقق.
        if _OTP_CONTEXT.search(line_text) and 4 <= _digits(text) <= 8 \
                and _digits(text) >= 0.8 * max(1, len(text)):
            found.append(("otp", [word]))
    # مجموعات رقمية متتالية: هاتف ‎+966 55 123 4567‎، بطاقة 4×4، IBAN.
    index = 0
    while index < len(items):
        iban = bool(_IBAN_START.match(texts[index]))
        if _DATE_LIKE.match(texts[index]) or _INVOICE_LIKE.match(texts[index]):
            index += 1
            continue
        if not (iban or _DIGIT_GROUP.match(texts[index])):
            index += 1
            continue
        # مسطرة ممتدة (0..900) تُقطع عند اكتمال 9 خانات فتبقى
        # مجموعة ثانية قصيرة (400 500 600) تُصنف هوية خطأً؛
        # التشغيل الحسابي الكامل يُفحص ويُتخطى وحده قبل التجميع،
        # وما بعده في الصف يبقى خاضعًا للفحص (D-476).
        if not iban:
            run = index
            while run < len(items) \
                    and _DIGIT_GROUP.match(texts[run]) \
                    and not _DATE_LIKE.match(texts[run]) \
                    and (run == index or _same_visual_row(
                        items[run - 1], items[run])):
                run += 1
            run_texts = texts[index:run]
            if len(run_texts) >= 4 and all(
                    text.isdigit() and len(text) <= 4
                    and not (len(text) > 1 and text.startswith("0"))
                    for text in run_texts):
                values = [int(text) for text in run_texts]
                step = values[1] - values[0]
                ap_len = 1
                while ap_len < len(values) and step != 0 and \
                        values[ap_len] - values[ap_len - 1] == step:
                    ap_len += 1
                if _is_ruler_sequence(items[index:index + ap_len],
                                      run_texts[:ap_len]):
                    index += ap_len
                    continue
        stop = index
        digits = 0
        while stop < len(items) and (stop == index and iban
                                     or (_DIGIT_GROUP.match(texts[stop])
                                         and not _DATE_LIKE.match(texts[stop])
                                         and (stop == index
                                              or _same_visual_row(
                                                  items[stop - 1],
                                                  items[stop])))):
            if stop > index and digits >= 9 and _digits(texts[stop]) <= 3:
                # هوية اكتملت (≥9 أرقام) ثم خلية قصيرة بعدها في سطر
                # OCR نفسه: درجة/حالة مجاورة لا ذيل هوية (T-15 حالة 4:
                # عمود الدرجات يبقى). هاتف مقسوم يصل 9+ بمجموعات
                # أطول أو قبل اكتماله، فلا ينقطع هنا.
                break
            if _digits(texts[stop]) < 2 and stop > index:
                # رقم منفرد داخل مجموعة مقسومة («100 1 22 157» هوية
                # مقصوصة) لا يقطعها إن تلاه رقم آخر.
                following = texts[stop + 1] if stop + 1 < len(items) else ""
                if not (_DIGIT_GROUP.match(following)
                        and _digits(following) >= 2):
                    break
            digits += _digits(texts[stop])
            stop += 1
        group = items[index:stop]
        # IBAN مقروء بترتيب معكوس وبلا SA («7519 1016 … 5044»): خمس
        # مجموعات رباعية فأكثر ليست هاتفًا ولا بطاقة، فحدّها حدّ IBAN.
        # الحدّ القديم 19 قطع المجموعة عند أربع وترك الذيل ظاهرًا.
        four_digit_groups = sum(1 for t in texts[index:stop]
                                if _digits(t) == 4)
        limit = 34 if iban or four_digit_groups >= 5 else 19
        if len(group) >= 2 and 9 <= digits <= limit:
            if _is_ruler_sequence(group, texts[index:stop]):
                # مسطرة/محور متدرج بانتظام (D-476): أرقام واجهة
                # نظيفة لا هوية مجمّعة، فلا طمس ولا منع مخرج.
                index = stop
                continue
            found.append(("grouped_id", group))
            index = stop
        else:
            index += 1
    return found


def find_qr_boxes(image_path) -> list[dict]:
    """صناديق QR/باركود في اللقطة — تُطمس فلا تُمسح من الدليل.

    OpenCV متاح أصلًا لاستخراج اللقطات. غيابه/فشله يعيد قائمة فارغة
    ويُسجَّل عند المستدعي؛ لا ادّعاء فحصٍ لم يحدث.
    """
    try:
        import cv2
    except Exception:                                   # noqa: BLE001
        return []
    image = cv2.imread(str(image_path))
    if image is None:
        return []
    boxes: list[dict] = []

    def collect(points, scale: float) -> None:
        if points is None:
            return
        for quad in points:
            xs, ys = quad[:, 0] / scale, quad[:, 1] / scale
            box = {"left": float(xs.min()), "top": float(ys.min()),
                   "width": float(xs.max() - xs.min()),
                   "height": float(ys.max() - ys.min())}
            if box["width"] < 12 or box["height"] < 12:
                continue
            cx = box["left"] + box["width"] / 2
            cy = box["top"] + box["height"] / 2
            if not any(b["left"] <= cx <= b["left"] + b["width"]
                       and b["top"] <= cy <= b["top"] + b["height"]
                       for b in boxes):
                boxes.append(box)

    # كاشف OpenCV حساس لمقياس الرمز: نفس QR يُكتشف عند 240px ويضيع
    # عند 300px، والصغير (‏<100px) يضيع بلا تكبير، والمعكوس (أبيض
    # على داكن في وضع ليلي) لا يُكتشف أصلًا. مقاييس وقلب وكاشفان.
    detectors = [cv2.QRCodeDetector()]
    aruco = getattr(cv2, "QRCodeDetectorAruco", None)
    if aruco is not None:
        try:
            detectors.append(aruco())
        except Exception:                               # noqa: BLE001
            pass
    for variant in (image, cv2.bitwise_not(image)):
        for scale in (1.0, 0.5, 0.75, 1.5, 2.0, 2.5, 3.0, 4.0):
            if scale >= 4 and max(image.shape[:2]) > 2000:
                continue  # 4K مكبّرة أربعًا عبء بلا فائدة: الرمز كبير أصلًا
            try:
                probe = variant if scale == 1.0 else cv2.resize(
                    variant, None, fx=scale, fy=scale,
                    interpolation=(cv2.INTER_AREA if scale < 1
                                   else cv2.INTER_NEAREST
                                   if scale >= 4 else cv2.INTER_LINEAR
                                   if scale == 2.5 else cv2.INTER_CUBIC))
            except Exception:                           # noqa: BLE001
                continue
            for detector in detectors:
                try:
                    ok, points = detector.detectMulti(probe)
                    if ok:
                        collect(points, scale)
                except Exception:                       # noqa: BLE001
                    continue
    barcode = getattr(cv2, "barcode", None)
    if barcode is not None:
        try:
            for variant in (image, cv2.bitwise_not(image)):
                ok, _decoded, _types, points = \
                    barcode.BarcodeDetector().detectAndDecodeMulti(variant)
                if ok:
                    collect(points, 1.0)
        except Exception:                               # noqa: BLE001
            pass
    return boxes


#: كلمات حالة/واجهة في صف جدول لا تُعدّ اسمًا ولا يبتلعها شريط الصف.
_ROW_KEEP_WORDS = {"حاضر", "غائب", "متأخر", "حاضرة", "غائبة", "متأخرة",
                   "present", "absent", "late", "الاسم", "الحالة",
                   "الدرجة", "النسبة", "رقم", "الهوية",
                   "متاخر", "غايب", "سعر", "الكمية", "المبلغ", "الإجمالي",
                   "تاريخ", "الإصدار", "الخطوة", "الفاتورة", "مجموع",
                   "search", "home", "dashboard", "reports", "settings",
                   "students", "student", "teachers", "grade", "status", "name",
                   "attendance", "الرئيسية", "الإعدادات", "التقارير",
                   "الطلاب", "الطالب", "الطالبة", "المعلمين", "الحضور", "الدرجات", "الجدول",
                   "الفصل", "المدرسة", "البحث", "القائمة", "الملفات",
                   "الرسائل", "الإشعارات", "الحساب", "الدروس", "الواجبات"}
_ARABIC_WORD = re.compile(r"^[\u0600-\u06FF]{2,}$")
_LATIN_NAME_WORD = re.compile(r"^[A-Z][A-Za-z'\-]{2,}$")


def _row_name_like(word: dict) -> bool:
    """كلمة في صف هوية تشبه اسمًا: عربية ليست حالة/واجهة، أو لاتينية
    بحرف كبير. عمود الاسم في الجدول العربي بعيد عن عمود الهوية
    (‏±260px لا تصله)، فالمحاذاة الرأسية مع المرساة هي الدليل."""
    token = _clean(word["text"]).strip(".,:;()[]!|،؛")
    if not token or token.lower() in _ROW_KEEP_WORDS:
        return False
    if any(ch.isdigit() for ch in token):
        return False
    if _ARABIC_WORD.match(token):
        try:
            from video.redact import _ar_is_ui
            if _ar_is_ui(token):
                return False
        except Exception:                               # noqa: BLE001
            pass
        return True
    return bool(_LATIN_NAME_WORD.match(token))


def _vertically_aligned(word: dict, anchor: dict) -> bool:
    # مراكز لا تقاطع: خط الأساس في الجدول العربي يزيح الاسم والحالة
    # عن رقم الهوية بنحو نصف ارتفاعهما، فالتقاطع الصارم يفوّتهما.
    centre_word = word["top"] + word["height"] / 2
    centre_anchor = anchor["top"] + anchor["height"] / 2
    return abs(centre_word - centre_anchor) <= max(
        10.0, 0.85 * max(word["height"], anchor["height"]))


def find_sensitive_boxes(words: Iterable[dict]
                         ) -> tuple[list[dict], dict[str, int], list[str]]:
    """‏(مستطيلات تُطمس، عدّ حسب النوع، نصوص تُحذف من نصّ الشاشة)."""
    lines: "OrderedDict[tuple, list[dict]]" = OrderedDict()
    for word in words:
        lines.setdefault(word["line"], []).append(word)

    boxes: list[dict] = []
    counts: dict[str, int] = {}
    scrub: list[str] = []

    def add(kind: str, box: dict) -> None:
        boxes.append(box)
        counts[kind] = counts.get(kind, 0) + 1

    # عمود الأرقام: رقمٌ قرأه OCR مقطوعًا («(1311182:» — سبعة أرقام) يُعدّ
    # رقم هوية إن وقع في عمود رقمين كاملين فأكثر. رُصد في صفحة التصحيح:
    # خمسة صفوف من ستة طُمست، ونجا السادس لأن رقمه قُرئ ناقصًا.
    full_words = [w for items in lines.values() for w in items
                  if is_identifier(w["text"])]
    full = [w["left"] + w["width"] / 2 for w in full_words]
    full_widths = sorted(w["width"] for w in full_words)

    def in_id_column(word: dict) -> bool:
        token = _clean(word["text"])
        # تاريخ/فاتورة في عمود الأرقام نفسه ليسا رقم هوية مقطوعًا:
        # صارا مرساة فمُحيا مع وسميهما في تشغيل المنطق المثالي.
        if _DATE_LIKE.match(token) or _INVOICE_LIKE.match(token) \
                or any(mark in token for mark in "-/."):
            return False
        if len(full) < 2:
            return False
        # «1045» بعرض رقم الهوية الكامل نفسه: أرقام مدمجة قرأها OCR
        # أربعة، وعرضها يشهد أنها الرقم كله لا جزء منه.
        median_width = full_widths[len(full_widths) // 2]
        if _digits(word["text"]) < _MIN_PARTIAL_DIGITS and not (
                _digits(word["text"]) >= 4
                and word["width"] >= 0.75 * median_width):
            return False
        centre = word["left"] + word["width"] / 2
        return sum(1 for c in full if abs(c - centre) <= ID_COLUMN_TOLERANCE_PX) >= 2

    all_words = [w for items in lines.values() for w in items]
    row_bands: list[dict] = []
    anchor_rows: list[tuple[dict, list[dict]]] = []
    for items in lines.values():
        anchors = [w for w in items
                   if is_identifier(w["text"]) or in_id_column(w)]
        for anchor in anchors:
            centre = anchor["left"] + anchor["width"] / 2
            row = [w for w in items
                   if abs((w["left"] + w["width"] / 2) - centre) <= ID_ROW_HALF_WIDTH_PX]
            left = min(w["left"] for w in row)
            right = max(w["left"] + w["width"] for w in row)
            top = min(w["top"] for w in row)
            bottom = max(w["top"] + w["height"] for w in row)
            # الشريط يمتدّ إلى حدّه حتى لو لم يقرأ OCR ما فيه: الاسم المجاور
            # قد لا يُقرأ أصلًا، والرقم وحده يكفي دليلًا على صفّ شخص.
            left = min(left, centre - ID_ROW_HALF_WIDTH_PX)
            right = max(right, centre + ID_ROW_HALF_WIDTH_PX)
            # قصّ حافة الشريط عند كلمة حالة/درجة تقطعه («حاضر» في عمود
            # الحالة كان يُؤكل نصفه في كل صف): الشريط للاسم والهوية،
            # لا لعمود مشروع مجاور عُرف موضعه من كلمته المقروءة.
            for word in all_words:
                if not _vertically_aligned(word, anchor) \
                        or _row_name_like(word):
                    continue
                token = _clean(word["text"]).strip(".,:;()[]!|%")
                if token.lower() not in _ROW_KEEP_WORDS \
                        and not (token.isdigit() and len(token) <= 3):
                    continue
                if word["left"] < left < word["left"] + word["width"]:
                    left = word["left"] + word["width"] + 2
                elif word["left"] < right < word["left"] + word["width"]:
                    right = word["left"] - 2
            band = {"left": max(0.0, left), "top": top,
                    "width": right - max(0.0, left), "height": bottom - top}
            add("id_row", band)
            row_bands.append(band)
            scrub.extend(w["text"] for w in row)
            # كلمات الاسم المحاذاة رأسيًا مع المرساة ولو في عمود بعيد
            # وسطر OCR آخر: أسماء الجدول اللاتينية بقيت مقروءة على حافة
            # الشريط رغم قراءتها كاملة، لأنها لم تُصنّف في سياق صفّها.
            aligned = [w for w in all_words
                       if w is not anchor and _row_name_like(w)
                       and _vertically_aligned(w, anchor)
                       and abs((w["left"] + w["width"] / 2) - centre) <= 700]
            for word in aligned:
                add("id_row", word)
                scrub.append(word["text"])
            anchor_rows.append((anchor, aligned))
        for kind, group in _extra_sensitive(items):
            for word in group:
                if word not in anchors:
                    add(kind, word)
                    scrub.append(word["text"])
        #: نوع السلسلة الجارية (‏``url``/``path``) — انظر ``_continues``.
        chain: Optional[str] = None
        for index, word in enumerate(items):
            text = _clean(word["text"])
            if word in anchors:
                chain = None
                continue
            if chain and _continues(_clean(items[index - 1]["text"]), text):
                add(chain, word)
                scrub.append(text)
                continue
            # ذيل رابط قسمه OCR بلا علامة («…token=abc» ثم «23secret»):
            # شظية ملاصقة هندسيًا فيها رقم، أو صغيرة بعد رقم/علامة.
            if chain == "url" and index > 0:
                previous = items[index - 1]
                gap = word["left"] - (previous["left"] + previous["width"])
                fragment = re.fullmatch(r"[A-Za-z0-9._~%+\-]{3,}", text)
                prev_text = _clean(previous["text"])
                if fragment and gap <= 0.7 * max(1.0, word["height"]) and (
                        any(ch.isdigit() for ch in text)
                        or (text.islower() and prev_text
                            and prev_text[-1] in "0123456789=&?")):
                    add(chain, word)
                    scrub.append(text)
                    continue
            chain = None
            # الرابط قبل المسار: «maarif.schoology.com/home/recent-activity»
            # فيه «/home/» وهو رابط يبقى نطاقه ظاهرًا.
            tail = _url_tail_box(word)
            if tail is not None:
                add("url", tail)
                scrub.append(text)
                chain = "url"
            elif _PATH.search(text):
                add("path", word)
                scrub.append(text)
                chain = "path"
            elif (_HOST.match(text.strip("()[]<>\"'"))
                  and index + 1 < len(items)
                  and "/" in _clean(items[index + 1]["text"])):
                # «Ims.school.exam» ثم «ple/course/5824/…»: النطاق كلمةٌ وحده
                # فيبقى ظاهرًا، وما يليه ذيله.
                chain = "url"
    # عمود اسمٍ عُرف من صفوف مقروءة: صفٌّ لم يُقرأ اسمه يُغطّى موضع
    # العمود فيه، لا يُترك لأن OCR أسقط الاسم وحده.
    name_spans = [(min(w["left"] for w in aligned),
                   max(w["left"] + w["width"] for w in aligned))
                  for _anchor, aligned in anchor_rows if aligned]
    if len(name_spans) >= 2:
        col_left = sorted(span[0] for span in name_spans)[len(name_spans) // 2]
        col_right = sorted(span[1] for span in name_spans)[len(name_spans) // 2]
        for anchor, _aligned in anchor_rows:
            # عمود الاسم المعروف يُغطّى في كل صف هوية، لا الصف الذي
            # لم يُقرأ اسمه وحده: اسم جزئي/بحرف صغير بقي ظاهرًا في
            # لقطات PowerSchool رغم وجود كلمة محاذاة مقروءة في صفه
            # (2026-12-24).
            add("id_row", {"left": col_left,
                           "top": anchor["top"] - anchor["height"] * 0.3,
                           "width": col_right - col_left,
                           "height": anchor["height"] * 1.6})
    # وسمٌ قائم بذاته وقيمته في السطر التالي («اسم المستخدم» ثم
    # «mohammed.fathy»): الوسم دليل والقيمة تحته تُخفى. وحقل كلمة
    # مرور منقّط لا يقرأه OCR أصلًا: صندوق هندسي تحت الوسم إن لم
    # تشغله كلمات مقروءة (شاشة الدخول تُحجب افتراضيًا، وهذا لما
    # عطّل المستخدم الحجب).
    ordered_lines = sorted(lines.values(),
                           key=lambda items: min(w["top"] for w in items))
    for items in ordered_lines:
        label_text = " ".join(_clean(w["text"]) for w in items)
        if not _VALUE_LABELS.search(label_text):
            continue
        if any(_value_like(_clean(w["text"]).strip("()[]{}<>\"',:;"))
               for w in items):
            continue
        label_bottom = max(w["top"] + w["height"] for w in items)
        label_height = max(w["height"] for w in items)
        label_centre = (min(w["top"] for w in items) + label_bottom) / 2
        following = [other for other in ordered_lines
                     if other is not items
                     and (label_bottom < min(w["top"] for w in other)
                          <= label_bottom + 3 * label_height
                          or abs((min(w["top"] for w in other)
                                  + max(w["top"] + w["height"]
                                        for w in other)) / 2
                                 - label_centre) <= label_height)]
        # أول سطر تالٍ قد يكون شظية OCR بلا قيمة؛ القيمة في الذي بعده.
        # تُؤخذ أسطر القيمة القريبة من أولها (نقاط كلمة المرور ثم
        # كلمة المرور الظاهرة تحتها) لا كل ما تحت الوسم.
        taken = False
        first_value_top = None
        for other in sorted(following,
                            key=lambda o: min(w["top"] for w in o)):
            top = min(w["top"] for w in other)
            if first_value_top is not None \
                    and top > first_value_top + 2 * label_height:
                break
            label_centre_x = (min(w["left"] for w in items)
                              + max(w["left"] + w["width"]
                                    for w in items)) / 2
            values = [word for word in other
                      if _value_like(_clean(word["text"])
                                     .strip("()[]{}<>\"',:;"))
                      and not _DATE_LIKE.match(_clean(word["text"]))
                      # قيمة في عمود بعيد أفقيًا (درجة/نسبة في جدول
                      # تحت ترويسة الهوية) ليست قيمة هذا الوسم.
                      and abs(word["left"] + word["width"] / 2
                              - label_centre_x) <= 320]
            if not values:
                continue
            if first_value_top is None:
                first_value_top = top
            for word in values:
                add("labelled_value", word)
                scrub.append(word["text"])
                taken = True
        if not taken and re.search(r"كلمة المرور|كلمة السر|password",
                                   label_text, re.I):
            label_right = max(w["left"] + w["width"] for w in items)
            label_left = min(w["left"] for w in items)
            width = max(180.0, (label_right - label_left) * 2.2)
            field = {"left": max(0.0, label_right - width),
                     "top": label_bottom + label_height * 0.4,
                     "width": width, "height": label_height * 2.1}
            overlaps_word = any(
                w["left"] < field["left"] + field["width"]
                and w["left"] + w["width"] > field["left"]
                and w["top"] < field["top"] + field["height"]
                and w["top"] + w["height"] > field["top"]
                for w in all_words if w not in items)
            if not overlaps_word:
                add("password_field", field)
    name_span = None
    if len(name_spans) >= 2:
        name_span = (sorted(span[0] for span in name_spans)[len(name_spans) // 2],
                     sorted(span[1] for span in name_spans)[len(name_spans) // 2])
    for band in _unread_rows(row_bands, all_words, name_span):
        add("id_row", band)
    return boxes, counts, list(dict.fromkeys(scrub))


def _unread_rows(bands: list[dict], words=(), name_span=None) -> list[dict]:
    """صفوفٌ في الجدول نفسه لم يقرأ OCR رقمها — تُستنتج من انتظام الصفوف.

    رُصد في صفحة التصحيح: صفّ طالبٍ نجا لأن OCR لم يقرأ رقمه أصلًا، وآخر
    أعلى الجدول تغطّي القائمةُ المنسدلة رقمَه. جدولٌ بثلاثة صفوف مقروءة
    فأكثر في عمودٍ واحد وبمسافات منتظمة يُكمَل: الفجوة بين صفّين بضعف
    المسافة صفٌّ ناقص، ويُضاف صفٌّ قبل الأول وصفّان بعد الأخير (صفٌّ
    مقصوص أسفل اللقطة بقيت هويته واسمه ظاهرين في إعادة فحص اليوم 2).
    شريطٌ مستنتج يقع على كلمات مقروءة مشروعية (ترويسة الجدول فوق أول
    صفّ) لا يُضاف: الاستنتاج لما لم يُقرأ، لا لمحو ما قُرئ وسمًا.
    """
    if len(bands) < 3:
        return []
    bands = sorted(bands, key=lambda b: b["top"])
    centres = [b["left"] + b["width"] / 2 for b in bands]
    if max(centres) - min(centres) > 2 * ID_COLUMN_TOLERANCE_PX:
        return []
    steps = [b["top"] - a["top"] for a, b in zip(bands, bands[1:])]
    step = sorted(steps)[len(steps) // 2]
    if step <= 0:
        return []
    template = bands[0]

    def band_at(top: float) -> dict:
        left = template["left"]
        right = left + template["width"]
        if name_span:
            # الصف المقصوص اسمه في عمود الاسم البعيد عن شريط الهوية.
            left = min(left, name_span[0])
            right = max(right, name_span[1])
        return {"left": left, "top": max(0.0, top),
                "width": right - left, "height": template["height"]}

    edge = [band_at(bands[0]["top"] - step),
            band_at(bands[-1]["top"] + step),
            band_at(bands[-1]["top"] + 2 * step)]
    extra: list[dict] = []
    for a, b in zip(bands, bands[1:]):
        gap = b["top"] - a["top"]
        missing = round(gap / step) - 1
        if 1 <= missing <= 3 and abs(gap - (missing + 1) * step) <= 0.25 * step:
            extra.extend(band_at(a["top"] + step * k) for k in range(1, missing + 1))

    def occupied(band: dict) -> bool:
        """كلمات مقروءة ليست اسمًا في موضع الشريط: ترويسة/حالة/درجة."""
        for word in words:
            overlap = (min(word["top"] + word["height"],
                           band["top"] + band["height"])
                       - max(word["top"], band["top"]))
            if overlap < 0.25 * min(word["height"], band["height"]):
                # ترويسة مقروءة يلامسها الشريط المستنتج جزئيًا (صف
                # فوق أول صف هوية) لا تُبتلع: الاستنتاج لما لم يُقرأ.
                continue
            if word["left"] + word["width"] < band["left"] \
                    or word["left"] > band["left"] + band["width"]:
                continue
            token = _clean(word["text"]).strip(".,:;()[]!|%")
            if token.lower() in _ROW_KEEP_WORDS:
                return True
        return False

    # فجوة بين صفّين مقروءين صفُّ شخصٍ يقينًا ولو قُرئت حالته؛
    # الحارس لأشرطة الطرفين وحدها حيث تقع الترويسة أو ما بعد الجدول.
    return [band for band in edge if not occupied(band)] + extra



# ---------------------------------------------------------------------
# تنقية النصّ قبل مغادرة الجهاز (سحابة/سجلّات/مخرجات موسومة بالإخفاء)
# ---------------------------------------------------------------------
# الأرقام العربية المشرقية والمغربية تُعدّ أرقامًا كاللاتينية تمامًا؛
# ``\d`` في بايثون يشملها أصلًا، لكن الفواصل بين المجموعات (مسافة/شرطة/
# قوس/نقطة) هي ما كان يُهرّب الهاتف والبطاقة من النمط القديم.
_DIGIT = r"[0-9٠-٩۰-۹]"
_TEXT_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
#: بريد مفرّق بمسافات حول النقطة و@ يمرّ من النمط العادي كاملًا.
_TEXT_EMAIL_SPACED = re.compile(
    r"\b[\w+-]+(?:\s*\.\s*[\w+-]+)*\s*@\s*[\w-]+(?:\s*\.\s*[\w-]+)+")
#: بريد منطوق كما يُفرَّغ صوتيًّا: «sara at example dot com».
_TEXT_EMAIL_SPOKEN = re.compile(
    r"\b[\w.+-]+\s+(?:at|آت|ات)\s+[\w-]+\s+(?:dot|دوت|نقطة)\s+"
    r"(?:com|net|org|edu|gov|sa|io|co)\b", re.I)
_TEXT_SECRET = re.compile(
    r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|"
    r"gho_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|"
    r"AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{8,}|"
    r"AIza[A-Za-z0-9_-]{16,}|hf_[A-Za-z0-9]{16,}|"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,})\b")
_TEXT_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{6,}")
#: وسم سرّ يليه قيمته: «كلمة المرور: x» · «password is x» · «api_key=x».
_TEXT_LABELLED_SECRET = re.compile(
    r"(?i)(كلمة\s*(?:ال)?مرور|كلمة\s*السر|الرقم\s*السري|"
    r"password|passwd|passcode|api[-_ ]?key|access[-_ ]?token|"
    r"secret|token|مفتاح\s*الوصول)"
    r"(\s*(?:[:=]|هو|هي|is)?\s*)(\S+)")
#: رابط: يُبقى النطاق التعليمي ويُحذف المستخدم والمسار والاستعلام.
_TEXT_URL = re.compile(
    r"\b(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>()\"']+", re.I)
#: مسار ويندوز/يونكس يحمل اسم حساب الجهاز غالبًا.
_TEXT_PATH = re.compile(
    r"(?:[A-Za-z]:\\[^\s\"']+|\\\\[^\s\"']+|"
    r"/(?:home|Users|users|root|var|etc|tmp)/[^\s\"']+)")
#: IBAN مضغوط أو مفرّق.
_TEXT_IBAN = re.compile(
    r"\b[A-Z]{2}[0-9]{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,3})?\b")
#: معرّف موسوم: فاتورة/رقم وظيفي/طالب… القصير منه لا يُحذف بلا وسمه
#: (سعر/خطوة/سنة أرقام قصيرة مشروعة)، ومع الوسم يُحذف مهما قصر.
_TEXT_LABELLED_ID = re.compile(
    r"(الفاتورة|رقم\s*الفاتورة|الرقم\s*الوظيفي|رقم\s*الموظف|"
    r"رقم\s*الطالب|الرقم\s*الأكاديمي|رقم\s*الهوية|الهوية|"
    r"invoice|employee\s*(?:id|number|no)|student\s*(?:id|number|no))"
    r"(\s*(?:[:#=]|هو|هي|is)?\s*)([A-Za-z]{0,4}[-_]?" + _DIGIT + r"{4,})", re.I)
_TEXT_INVOICE_CODE = re.compile(r"\b[A-Za-z]{2,5}[-_][0-9]{6,}\b")
#: OTP بسياقه وحده: رقم قصير بلا سياق سعرٌ أو خطوة.
_TEXT_OTP = re.compile(
    r"(رمز\s*التحقق|كود\s*التحقق|رمز\s*الدخول|verification\s*code|"
    r"one[- ]?time\s*(?:code|password)|\botp\b)"
    r"([^\d٠-٩۰-۹]{0,24})(" + _DIGIT + r"{4,8})\b", re.I)
#: مجموعات رقمية بفواصل: ‎+966 55 123 4567‎ · ‎(0555) 123 4567‎ ·
#: ‎4111-1111-1111-1111‎ · أرقام عربية مفرّقة. يُحكم بعدد الأرقام الكلي.
_TEXT_GROUPED = re.compile(
    r"\+?" + _DIGIT + r"(?:[ ()./-]*" + _DIGIT + r"){6,}")
#: تاريخ/وقت مشروع لا يُبتلع في المجموعة الرقمية.
_TEXT_DATE = re.compile(
    r"\b(?:19|20)[0-9]{2}[-/][0-9]{1,2}[-/][0-9]{1,2}\b|"
    r"\b[0-9]{1,2}[-/][0-9]{1,2}[-/](?:19|20)[0-9]{2}\b")

#: كلمات منتجات/واجهة/أعمال بحرف كبير ليست أسماء أشخاص في النصّ الحرّ.
_PRODUCT_WORDS = {w.lower() for w in """
    Microsoft Google Apple Amazon Schoology PowerSchool Teams Zoom Moodle
    Blackboard Canvas Word Excel PowerPoint Outlook OneDrive SharePoint
    Windows Android Iphone Youtube Facebook Twitter Instagram Whatsapp
    Telegram Snapchat Tiktok Linkedin Github Gitlab Python Java Script
    Learning Management System Portal Platform Application Software
    English Arabic Mathematics Science History Geography Computer
    Physical Education Social Studies Islamic Quran Reading Writing
    Listening Speaking Grammar Vocabulary Lesson Lessons Unit Units
    Bearer Authorization Ask Tell Call Contact Send Open Click Press Select
    Choose Note The This That Then First Second Next Finally Please
    Chapter Chapters Section Sections Page Pages File Files Folder
    Quality Assurance Customer Success Human Resources Information
    Technology Saudi Arabia Riyadh Jeddah University College Ministry
    Final Weekly Monthly Annual Project Business Development Training
    Service Services Center Centre National General Director Manager Team
    Firefox Chrome Safari Edge Opera Bookmarks History Edit View Tools
    Help Window Menu Settings Dashboard Reports Profile Account Login
    Logout Home Search Print Save Close Open Delete Update Create Add
""".split()}

#: أسماء أولى عربية تطابق كلمة عادية (صفة/مصدر/اسم معنى). منفردةً بلا
#: سياق شخصي لا تُحذف — «كان سعيد جدًا»، «نور الشمس»، «جمال التصميم».
#: مع لقب («سعيد الحربي») أو سياق («قال سعيد»، «مع سعيد») تُحذف.
_AR_COMMON_NAMES = {w for w in """
    سعيد حسن سعد بدر عزيز رائد سامر فادي علي عمر كريم عادل أشرف جمال
    رضا محسن نادر أنس زياد ماجد وليد طارق سامي رامي أيمن عمرو حاتم
    هشام وائل حسام بلال حمزة نواف مشعل هيا لمى ريم دانة هبة منى آلاء
    دعاء رنا رشا هالة سلمى ليلى هند عبير شيماء إيمان أمل حنان منال
    دلال غادة رزان لينا ياسمين ندى سحر وفاء جود ليان تالا جنى ملك
    فرح ريتال سيدرا لطيفة حصة الجوهرة العنود موضي شيخة نوف رهف أريج
    بشاير لمياء تهاني أروى رغد شهد لميس وعد سديم وتين هدى ريتاج لمار
    جوري ديمة سيلين لارا ميرا تيا آدم يزن ليث غيث سيف فارس كنان ريان
    إياد لؤي قصي تميم نور حياة بيان
""".split()}
#: أفعال كلام/حضور/عمل: قبل الاسم أو بعده سياقٌ شخصي، وبعد الاسم
#: لا تُبتلع في سلسلته أبدًا («محمد قال»، «سارة تقدم»).
_AR_PERSON_VERBS = {w for w in """
    قال قالت يقول تقول حضر حضرت يحضر تحضر أعلن أعلنت يعلن تعلن شرح
    يشرح تشرح قدم يقدم تقدم أكد أكدت يؤكد تؤكد ذكر ذكرت يذكر تذكر
    أضاف أضافت يضيف تضيف طلب طلبت يطلب تطلب راجع يراجع تراجع كتب
    يكتب تكتب وافق وافقت يوافق توافق اقترح اقترحت يقترح تقترح رد
    ردت يرد ترد أجاب أجابت يجيب تجيب تحدث تحدثت يتحدث تتحدث عرض
    يعرض تعرض ناقش يناقش تناقش وقع يوقع توقع أرسل يرسل ترسل استلم
    يستلم تستلم تابع يتابع تتابع بدأ يبدأ تبدأ أنهى ينهي تنهي غادر
    يغادر تغادر وصل يصل تصل شارك يشارك تشارك تولى يتولى تتولى عين
    يعين تعين اختار يختار تختار فاز يفوز تفوز نجح ينجح تنجح اعتمد
    يعتمد تعتمد قرر يقرر تقرر وضح يوضح توضح بين يبين تبين أشار يشير
    تشير لفت يلفت تلفت نبه ينبه تنبه حذر يحذر تحذر رحب يرحب ترحب
""".split()}
#: ألقاب/أدوار قبلها اسمٌ ولو خارج القوائم («الأستاذ عساف»)، لكن ما
#: بعدها فعلٌ لا يُحذف («المعلم يشرح» — الدور وحده ليس وسم اسم).
_AR_HONORIFICS = {w for w in """
    الأستاذ الأستاذة الدكتور الدكتورة السيد السيدة الأخ الأخت الشيخ
    المهندس المهندسة أستاذ دكتور سيد سيدة أخ أخت مهندس
""".split()}
_AR_ROLE_WORDS = {w for w in """
    مدير مديرة مشرف مشرفة معلم معلمة طالب طالبة مسؤول مسؤولة رئيس
    رئيسة عضو عضوة زميل زميلة موظف موظفة عميل عميلة صاحب صاحبة قائد
    قائدة منسق منسقة أمين أمينة وكيل وكيلة عميد عميدة نائب نائبة
""".split()}
#: وسوم دور في شريط اسم مشارك/لوحة تقديم: ما بعدها اسمٌ ولو شوّه OCR
#: الاسم الأول خارج كل قائمة (D-302 حيًّا على v1.30.30: «المقدمة سات»
#: بقيت في keyframes.json لأن «سات» ليست اسمًا معروفًا ولا لقبًا).
#: «المقدمة» وحدها قد تعني التمهيد، فالحارس على ما بعدها: فعل/واجهة/
#: معرّف عادي («المقدمة تشرح»، «مقدمة الكتاب») لا يُحذف.
_AR_ROLE_LABELS = {w for w in """
    المقدم المقدمة المتحدث المتحدثة المحاضر المحاضرة المضيف المضيفة
    الضيف الضيفة المشارك المشاركة الحاضر الحاضرة
""".split()}
#: أسماء معرّفة عادية لا تكون لقبًا بعد اسم («محمد الاجتماع» لا تُبتلع).
_AR_COMMON_DEFINITE = {w for w in """
    الاجتماع الفريق العمل النظام التقرير الخطة المشروع العرض الشاشة
    الصفحة القائمة الدرس الواجب الاختبار النتيجة الحضور الغياب
    المدرسة الفصل الجدول البحث الحساب الملف الرسالة الإشعار الوقت
    التاريخ اليوم الأسبوع الشهر السنة الحالة العدد المجموع المتوسط
    النسبة السعر الباقة الفاتورة العميل الشركة القسم الإدارة الموظف
    الطالب المعلم المشرف المدير المستخدم الاسم العنوان الموضوع
    القرار المهمة المتابعة المراجعة الأداء الجودة التسويق المبيعات
    المحتوى التصميم التطوير البرنامج التطبيق الموقع الرابط الزر
    النافذة الحقل الخيار الإعدادات البيانات المعلومات التفاصيل
""".split()}
#: لاتيني غامض منفردًا (كلمة عادية/جغرافيا): يحتاج سياقًا شخصيًا.
_EN_COMMON_NAMES = {"asia", "dana", "hala", "nada", "amal", "jana",
                    "mona", "hayat", "bayan", "noor", "nour", "reem",
                    "lama", "haya", "eid", "nasr", "hana", "alia"}
_EN_PERSON_CONTEXT = {w for w in """
    ask tell call contact send email mr mrs ms dr with to from by
    said says asked reviewed presented approved confirmed noted added
    explained attended joined signed wrote replied announced
""".split()}


def _ar_surname_like(word: str, _r) -> bool:
    """كلمة تصلح شطرًا ثانيًا/لقبًا بعد اسم أول، لا فعلًا ولا كلمة عادية."""
    if not _r._AR_WORD.match(word):
        return False
    if word in _AR_PERSON_VERBS or word in _AR_ROLE_WORDS:
        return False
    # ظرف/حال («سعيد جدًا») أو جارّ ملتصق («سعيد بالنتيجة») ليس لقبًا.
    if word in ("جدا", "جدًا", "أيضا", "أيضًا", "كذلك", "اليوم", "غدا",
                "غدًا", "أمس", "الآن", "هنا", "هناك", "كثيرا", "قليلا",
                "تماما", "فعلا", "حقا", "دائما", "أبدا", "غالبا",
                "أحيانا", "أولا", "ثانيا", "أخيرا", "معا"):
        return False
    if word.startswith(("بال", "كال", "لل", "وال", "فال")):
        return False
    if word.endswith("ا") and not _r._ar_first_name(word):
        return False
    if _r._ar_is_ui(word) or word in _AR_COMMON_DEFINITE:
        return False
    if word.startswith("ال") and len(word) > 3:
        return word not in _AR_COMMON_DEFINITE
    if _r._ar_first_name(word):
        return True
    # فعل مضارع ملتصق الضمير («يشرح/تقدم/نراجع») ليس لقبًا؛ والاسم
    # النكرة المجرد بعد اسم أول لقبٌ غالبًا («محمد فتحي»).
    if len(word) >= 4 and word[0] in "يتنا" and word not in _AR_COMMON_NAMES:
        return False
    return word not in _AR_COMMON_NAMES or word in _r._AR_FIRST_NAMES


def _person_name_spans(text: str) -> list[tuple[int, int]]:
    """مواضع أسماء أشخاص مكتشفة تقديريًّا في نصّ حرّ.

    Q-3 (2026-12-24): القاعدة القديمة حذفت «[اسم محذوف]» 60 مرة في
    مخرج واحد، منها أفعال بعد وسم دور («المعلم يشرح» ← حُذف «يشرح»)
    وصفات («كان سعيد جدًا») وشطر ثانٍ ابتلع فعل الجملة («محمد قال»).
    النصّ الحرّ ليس قائمة أسماء على شاشة: هنا لا حذف إلا بدليل اسم
    حقيقي — لقب، أو اسم معروف غير عادي، أو سياق شخصي صريح (لقب/
    وسم بنقطتين/فعل كلام) — والسلسلة تقف عند الفعل والكلمة العادية
    فتبقى الجملة سليمة بعد الاستبدال. تمويه اللقطات (``video/redact``)
    يبقى أشدّ؛ حدوده هناك صورة لا جملة.
    """
    try:
        from video import redact as _r
    except Exception:                                   # noqa: BLE001
        return []
    spans: list[tuple[int, int]] = []
    tokens = [(m.group(0), m.start(), m.end())
              for m in re.finditer(r"[^\s،,;:؛()\[\]{}<>\"'«»|/\\]+", text)]
    words = [re.sub(r"\.[A-Za-z0-9]{2,5}$", "",
                    t[0].strip(".!?؟")) for t in tokens]

    def colon_after(i: int) -> bool:
        if i + 1 >= len(tokens):
            return ":" in text[tokens[i][2]:tokens[i][2] + 2]
        return ":" in text[tokens[i][2]:tokens[i + 1][1]] \
            or "：" in text[tokens[i][2]:tokens[i + 1][1]]

    def ar_name_end(start: int) -> int:
        """نهاية سلسلة اسم عربي عند ``start`` (حصريًا)، تقف عند الفعل."""
        stop = start + 1
        while stop < len(words) and stop <= start + 3:
            nxt = words[stop]
            if nxt in ("بن", "ابن", "آل") and stop + 1 < len(words) \
                    and _ar_surname_like(words[stop + 1], _r):
                stop += 2
                continue
            if not _ar_surname_like(nxt, _r):
                break
            stop += 1
            # «عبد الله العنزي»: الشطر الثاني المعرّف ليس اللقب بعد.
            if nxt.startswith("ال") and len(nxt) > 3 \
                    and words[start] != "عبد":
                break
        return stop

    index = 0
    while index < len(words):
        word = words[index]
        if word in ("اسم", "محذوف", "بريد", "رقم", "سر", "مسار", "رابط") \
                and not colon_after(index):
            # «اسم البرنامج» كلمة عادية؛ «الاسم: فلان» وسمٌ أدناه.
            if word != "اسم":
                index += 1
                continue
        # وسم اسم صريح بنقطتين، أو «الاسم» يليه اسم معروف.
        if word in ("الاسم", "اسم") and index + 1 < len(words) and (
                colon_after(index)
                or _r._ar_first_name(words[index + 1].lstrip("وبلف"))):
            begin = index + 1
            if _r._AR_WORD.match(words[begin]) \
                    and words[begin] not in _AR_PERSON_VERBS \
                    and not _r._ar_is_ui(words[begin]):
                stop = ar_name_end(begin) \
                    if _r._ar_first_name(words[begin]) else min(
                        begin + 2, len(words))
                while stop > begin and (
                        words[stop - 1] in _AR_PERSON_VERBS
                        or _r._ar_is_ui(words[stop - 1])):
                    stop -= 1
                if stop > begin:
                    spans.append((tokens[begin][1], tokens[stop - 1][2]))
                    index = stop
                    continue
            index += 1
            continue
        # وسم دور في شريط اسم («المقدمة سات» D-302): ما بعده اسمٌ ولو
        # خارج القوائم، ما لم يكن فعلًا/واجهة/معرّفًا عاديًا يدل على
        # أن «المقدمة» تمهيدٌ لا مقدِّمة («المقدمة تشرح الدرس»).
        if word in _AR_ROLE_LABELS and index + 1 < len(words):
            begin = index + 1
            nxt = words[begin]
            if (_r._AR_WORD.match(nxt)
                    and nxt not in _AR_PERSON_VERBS
                    and nxt not in _AR_ROLE_WORDS
                    and nxt not in _AR_ROLE_LABELS
                    and not _r._ar_is_ui(nxt)
                    and nxt not in _AR_COMMON_DEFINITE
                    and not (nxt.startswith("ال") and len(nxt) > 3
                             and not _r._ar_first_name(nxt))):
                if _r._ar_first_name(nxt):
                    stop = ar_name_end(begin)
                else:
                    stop = begin + 1
                    while stop < len(words) and stop <= begin + 2:
                        tail = words[stop]
                        if (not _r._AR_WORD.match(tail)
                                or tail in _AR_PERSON_VERBS
                                or _r._ar_is_ui(tail)
                                or tail in _AR_COMMON_DEFINITE):
                            break
                        stop += 1
                        if tail.startswith("ال") and len(tail) > 3:
                            break
                spans.append((tokens[begin][1], tokens[stop - 1][2]))
                index = stop
                continue
            index += 1
            continue
        # لقب قبل اسم ولو مجهولًا؛ الفعل بعده لا يُحذف.
        if word in _AR_HONORIFICS and index + 1 < len(words):
            begin = index + 1
            nxt = words[begin]
            if _r._AR_WORD.match(nxt) and nxt not in _AR_PERSON_VERBS \
                    and nxt not in _AR_ROLE_WORDS \
                    and not _r._ar_is_ui(nxt) \
                    and nxt not in _AR_COMMON_DEFINITE:
                stop = ar_name_end(begin)
                spans.append((tokens[begin][1], tokens[stop - 1][2]))
                index = stop
                continue
            index += 1
            continue
        # اسم عربي معروف. بادئة ملتصقة («بمحمد العنزي») تبقى خارج الحذف.
        bare = word.replace("\u0640", "")
        prefix = 0
        if len(bare) > 2 and bare[0] in "بلوف" \
                and _r._ar_first_name(bare[1:]):
            prefix = 1
            bare = bare[1:]
        if _r._ar_first_name(bare):
            stop = ar_name_end(index)
            has_surname = stop > index + 1
            prev = words[index - 1] if index else ""
            following = words[stop] if stop < len(words) else ""
            context = (
                prev in _AR_PERSON_VERBS or prev in _AR_HONORIFICS
                or prev in ("مع", "إلى", "لدى", "عند", "يا")
                or following in _AR_PERSON_VERBS
                or prefix == 1 and bare not in _AR_COMMON_NAMES)
            if has_surname or bare not in _AR_COMMON_NAMES or context:
                spans.append((tokens[index][1] + prefix,
                              tokens[stop - 1][2]))
                index = stop
                continue
            index += 1
            continue
        # لاتيني: اسم معروف، أو زوج بحرف كبير بسياق شخصي/نسب. زوج
        # واجهة/أعمال («Quality Assurance») بلا سياق ليس شخصًا.
        if _r._NAME_WORD.match(word) and word.lower() not in _r._UI_WORDS \
                and word.lower() not in _PRODUCT_WORDS:
            stop = index
            while stop < len(words) and stop < index + 4:
                nxt = words[stop]
                if not (_r._NAME_WORD.match(nxt)
                        and nxt.lower() not in _r._UI_WORDS
                        and nxt.lower() not in _PRODUCT_WORDS):
                    break
                stop += 1
            known = word.lower() in _r._FIRST_NAMES
            surname = any(_r._SURNAME.match(w)
                          and w.lower() not in _r._NOT_SURNAME
                          for w in words[index:stop])
            prev = words[index - 1].lower() if index else ""
            following = words[stop].lower() if stop < len(words) else ""
            context = prev in _EN_PERSON_CONTEXT \
                or following in _EN_PERSON_CONTEXT
            if stop - index >= 2 and (known or surname or context):
                spans.append((tokens[index][1], tokens[stop - 1][2]))
                index = stop
                continue
            if known and (word.lower() not in _EN_COMMON_NAMES
                          and word.lower() not in _r._AMBIGUOUS_SINGLE
                          or context):
                spans.append((tokens[index][1], tokens[index][2]))
                index += 1
                continue
        index += 1
    return spans


def detect_person_names(text: str) -> list[str]:
    """أسماء الأشخاص المكتشفة في نصّ — لتغذية تنقية السحابة/الخطة."""
    text = text or ""
    return list(dict.fromkeys(
        text[start:end] for start, end in _person_name_spans(text)))


def _scrub_url(match) -> str:
    whole = match.group(0) if hasattr(match, "group") else str(match)
    raw = whole.rstrip(".,;:!?؟")
    suffix = whole[len(raw):]
    body = re.sub(r"^[a-z][a-z0-9+.-]*://", "", raw, flags=re.I)
    body = body[4:] if body.lower().startswith("www.") else body
    if "@" in body.split("/")[0]:          # مستخدم:كلمة@نطاق
        body = body.split("@", 1)[1]
    host = re.split(r"[/?#]", body, maxsplit=1)[0]
    labels = host.split(".")
    # نطاق فرعي باسم مستخدم: «sara-ali.school.example.com» — يُحذف
    # الجزء الشخصي ويبقى النطاق التعليمي.
    while len(labels) > 2:
        first = labels[0].lower()
        parts = re.split(r"[-_]", first)
        try:
            from video.redact import _FIRST_NAMES
            person = any(p in _FIRST_NAMES for p in parts) or len(parts) >= 2
        except Exception:                   # noqa: BLE001
            person = len(parts) >= 2
        if not person:
            break
        labels = labels[1:]
    return ".".join(labels) + suffix


def scrub_sensitive_text(text: str, names: Iterable[str] = (),
                         *, detect_names: bool = True) -> str:
    """تنقية حتمية قبل أي إرسال سحابي: بريد/أسرار/أرقام/أسماء.

    تعليمة النموذج وحدها لا تمنع خروج الاسم من الجهاز؛ هذه تمنعه.
    الأرقام القصيرة المشروعة (أسعار/خطوات/تواريخ) تبقى، والمعرّف
    القصير يُحذف بوسمه (فاتورة/رقم وظيفي) لا وحده.
    """
    text = _BIDI_MARKS.sub("", text or "")
    # التواريخ تُحمى مؤقتًا من ابتلاع المجموعات الرقمية لها.
    dates: list[str] = []

    def _keep_date(match: re.Match) -> str:
        dates.append(match.group(0))
        return f"\x00{len(dates) - 1}\x00"

    text = _TEXT_DATE.sub(_keep_date, text)
    text = _TEXT_URL.sub(_scrub_url, text)
    # نطاق عارٍ بمسار: «maarif.schoology.com/home/…» يبقى نطاقه فقط.
    text = re.sub(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s<>()\"']*)",
                  _scrub_url, text, flags=re.I)
    text = _TEXT_PATH.sub("[مسار محذوف]", text)
    text = _TEXT_EMAIL_SPOKEN.sub("[بريد محذوف]", text)
    text = _TEXT_EMAIL_SPACED.sub("[بريد محذوف]", text)
    text = _TEXT_EMAIL.sub("[بريد محذوف]", text)
    text = _TEXT_BEARER.sub("[سر محذوف]", text)
    text = _TEXT_SECRET.sub("[سر محذوف]", text)
    text = _TEXT_LABELLED_SECRET.sub(
        lambda m: f"{m.group(1)}{m.group(2)}[سر محذوف]", text)
    text = _TEXT_IBAN.sub("[رقم محذوف]", text)
    text = _TEXT_LABELLED_ID.sub(
        lambda m: f"{m.group(1)}{m.group(2)}[رقم محذوف]", text)
    text = _TEXT_INVOICE_CODE.sub("[رقم محذوف]", text)
    text = _TEXT_OTP.sub(
        lambda m: f"{m.group(1)}{m.group(2)}[رمز محذوف]", text)

    def _group(match: re.Match) -> str:
        return "[رقم محذوف]" if _digits(match.group(0)) >= 9 \
            else match.group(0)

    text = _TEXT_GROUPED.sub(_group, text)
    for name in sorted({n.strip() for n in names if n and n.strip()},
                       key=len, reverse=True):
        # اسم صريح من كلمة عادية مفردة («سعيد» من OCR) لا يحذف كل
        # صفة في النص؛ الاسم الكامل متعدد الكلمات يُحذف دائمًا.
        if len(name.split()) == 1 and (
                name in _AR_COMMON_NAMES
                or name.lower() in _EN_COMMON_NAMES
                or name.lower() in _PRODUCT_WORDS):
            continue
        text = re.sub(rf"(?<![\w])([بلوف]\u0640?)?{re.escape(name)}(?![\w])",
                      r"\1[اسم محذوف]", text)
    if detect_names:
        for start, end in reversed(_person_name_spans(text)):
            text = text[:start] + "[اسم محذوف]" + text[end:]
    # بديلان متجاوران لاسم واحد («محمد» + «يوسف» من مسارين) بديلٌ واحد:
    # التكرار كان يضخّم العدّ ويكسر الجملة («أعلن [اسم] [اسم] أن…»).
    text = re.sub(r"(\[اسم محذوف\])(?:\s+\[اسم محذوف\])+", r"\1", text)
    text = re.sub(r"\s+([،؛.؟!])", r"\1", text)
    for index, date in enumerate(dates):
        text = text.replace(f"\x00{index}\x00", date)
    return text


def scrub_screen_text(text: str, tokens: Iterable[str]) -> str:
    """يحذف ما طُمس من نصّ الشاشة، ويقصر كل رابطٍ على نطاقه."""
    text = _BIDI_MARKS.sub("", text or "")
    for token in sorted(set(tokens), key=len, reverse=True):
        if not token.strip():
            continue
        cleaned = _clean(token).strip("()[]<>\"'")
        match = _URL.match(cleaned)
        replacement = match.group("host") if match else ""
        text = text.replace(token, replacement)
        if cleaned and cleaned != token:
            text = re.sub(rf"(?<![\w]){re.escape(cleaned)}(?![\w])",
                          replacement, text)
    # ما لم تلتقطه الصناديق (هاتف مفرّق/اسم عمود/سرّ) لا يبقى نصًّا.
    text = scrub_sensitive_text(text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if len(line) >= 2)
