"""وجوه وشبكات مشاركين في اللقطات — مانع التسليم Q-1 (2026-12-24).

سبب وجوده: مخرج اجتماع حقيقي (85 دقيقة، 2026-12-23) خرجت فيه لقطات
شبكة اجتماع بوجوه المشاركين وأحرف أسمائهم ظاهرة في Word/PDF
والإنفوجرافيك. ``video/redact.py`` يموّه **الأسماء النصّية** وحدها؛
الوجه نفسه وأحرف الكنية على بطاقة الفيديو لا يمسّهما شيء.

السياسة — خطأ نحو الحجب أرخص من كشف لا يُستردّ، كما في ``redact``:

* **شبكة اجتماع** (بطاقات مشاركين متعدّدة) تُحجب اللقطة كلّها عن
  المستند والسحابة (``sensitive`` يحمل ``meeting_grid``، فتسري عليها
  بوابات ``_withhold_sensitive`` و``figure_is_safe`` القائمة): تمويه
  كل وجه واسم على حدة في شبكة يفوّت واحدًا حتمًا، واللقطة نفسها
  نادرًا ما تشرح خطوة — الشاشة المشتركة هي المحتوى.
* **وجه واحد** (مقدّم في زاوية/شاشة كاملة) يُطمس صندوقه بتعبئة صلبة
  موسّعة وتبقى اللقطة بمحتواها؛ إن فشل الطمس تُحجب اللقطة.

الكشف طبقتان مستقلّتان، لأن كلًّا وحدها تفوّت:

1. **دليل نصّي من OCR** (``meeting_grid_evidence``): أسماء مقصوصة
   بنقاط على البطاقات («Hanaa...»، «Shoub...»)، وأحرف كنية منفردة
   متعدّدة، وأسماء أشخاص مع كلمات واجهة اجتماع. يعمل ولو كانت
   الوجوه صغيرة/جانبية لا يراها كاشف الوجوه.
2. **كاشف وجوه YuNet** (``detect_faces``): نموذج ONNX صغير مرفق في
   ``assets/`` (OpenCV Zoo، MIT) يعمل بـOpenCV المعلن أصلًا — OpenCV 5
   حذف Haar فلا بديل بلا نموذج. غيابه يعيد ``None`` (غير معروف) لا
   قائمة فارغة تدّعي النظافة.

**حدود معلنة:** YuNet يفوّت الوجوه الجانبية تمامًا والصغيرة جدًّا
والمحجوبة جزئيًّا؛ والدليل النصّي يفوّت شبكة بلا أسماء مقروءة. لا يُدَّعى
ضمان 100٪ — المراجعة البشرية قبل التسليم تبقى كما في خطة الجودة.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

from utils.logger import logger

#: نوع الحساسية الذي تحمله اللقطة المحجوبة — يمرّ ببوابات الحجب
#: القائمة (أي ``sensitive`` غير فارغ يُحجب) ويُسمّي السبب للمراجع.
MEETING_GRID = "meeting_grid"
FACES = "faces"

#: اسم بطاقة مقصوص بنقاط كما تعرضه Teams/Zoom: «Hanaa...» «Mohame…».
_TRUNCATED_TILE = re.compile(r"^[A-Za-z؀-ۿ]{2,14}(?:\.{2,}|…)$")
#: أحرف كنية على بطاقة بلا صورة: حرفان كبيران منفردان («MH»، «ZA»).
#: الحرف الواحد وحده ضوضاء OCR شائعة فلا يُحسب إلا مع دليل آخر.
_INITIALS = re.compile(r"^[A-Z]{2}$")
#: كلمات واجهة اجتماع لا تظهر مجتمعة إلا في شاشة اجتماع.
_MEETING_UI = {
    "participants", "participant", "mute", "unmute", "leave", "chat",
    "share", "sharing", "presenting", "reactions", "raise", "hand",
    "المشاركون", "المشاركين", "كتم", "مغادرة", "مشاركة", "الدردشة",
}


def _entries(words: list[dict], text: str) -> List[dict]:
    """كلمات OCR مع هندستها إن وُجدت — الحجم جزء من الدليل لا زخرفة."""
    entries = []
    for word in words or []:
        token = str(word.get("text", "")).strip("،,;:|()[]{}")
        if token:
            entries.append({
                "text": token,
                "height": float(word.get("height") or 0),
                "left": float(word.get("left") or 0),
                "top": float(word.get("top") or 0),
                "width": float(word.get("width") or 0)})
    if not entries and text:
        entries = [{"text": token.strip("،,;:|()[]{}"), "height": 0.0,
                    "left": 0.0, "top": 0.0, "width": 0.0}
                   for token in text.split()]
        entries = [entry for entry in entries if entry["text"]]
    return entries


#: أزرار ذاكرة/مسح الحاسبة: حرفان كبيران كأحرف الكنية شكلًا، لكنها
#: واجهة لا أشخاص. T-15 حيًّا 2026-12-25 على v1.30.22: حاسبة مكبّرة
#: حُجبت لقطاتها الخمس كلها «شبكة اجتماع» لأن MC/MR/MS/CE بلغت عتبة
#: الأحرف (≥2) وحدها. الاستبعاد سياقي لا قائمة بيضاء عمياء: لا تُستبعد
#: إلا حين يجتمع ما لا يجتمع في بطاقات مشاركين — أزرار ذاكرة متعددة
#: مع M+/M- أو شبكة أرقام/عمليات أو عنوان الحاسبة نفسه. مشارك أحرفه
#: «MC» وحده في اجتماع يبقى دليلًا كما كان.
_CALCULATOR_MEMORY = {"MC", "MR", "MS"}
_CALCULATOR_BUTTONS = _CALCULATOR_MEMORY | {"CE"}
_CALCULATOR_TITLES = {"calculator", "الحاسبة"}
#: مؤشرات نظام لا أشخاص: لغة الإدخال وفترة الساعة في شريط المهام.
_OS_INDICATOR_INITIALS = {"EN", "AR", "AM", "PM"}


def _calculator_context(tokens: List[str]) -> bool:
    upper = [token.upper().replace("−", "-").replace("–", "-")
             for token in tokens]
    memory = _CALCULATOR_MEMORY & set(upper)
    operators = {"M+", "M-"} & set(upper)
    digits = [token for token in upper
              if token.isdigit() or token in {"+", "-", "=", "%", ".", "÷", "×"}]
    titled = bool(_CALCULATOR_TITLES & {token.lower() for token in tokens})
    # T-15/T-16/T-61 على v1.30.27: حاسبة 760×900 نظيفة حُجبت كل
    # صورها «شبكة اجتماع». أزرار الذاكرة الرمادية (MC/MR بلا ذاكرة)
    # يفوتها OCR فلا يبقى إلا MS وCE أحرفَ كنية، وصفوف الأرقام
    # تُقرأ مدمجة («789») فلا تبلغ عدّ الرموز المنفردة عتباته. العدّ
    # هنا بأحرف الأرقام لا برموزها، وتعبير العرض/التاريخ («77+3=80»)
    # توقيع حاسبة لا بطاقة مشارك. الاستبعاد يمسّ أزرار الحاسبة
    # وحدها؛ أي أحرف/أسماء شبكة أخرى تبقى دليلًا كما هي.
    digit_chars = 0
    has_operator = bool(operators) or bool(
        {"+", "-", "=", "%", "÷", "×", "*"} & set(upper))
    for token in upper:
        if token.isdigit():
            digit_chars += len(token)
        elif re.fullmatch(r"[0-9+\-*/=.,%()]+", token) \
                and any(char.isdigit() for char in token):
            digit_chars += sum(char.isdigit() for char in token)
            has_operator = True
    return bool(
        (len(memory) >= 2 and operators)
        or len(memory) >= 3
        or (len(memory) >= 2 and "CE" in upper and len(digits) >= 4)
        or (len(memory) >= 1 and "CE" in upper and len(digits) >= 8)
        or (titled and memory)
        # قصّ خطوة «Seven» في T-15 (v1.30.25): صف الذاكرة خارج القصّ
        # أو غير مقروء فبقي CE وحده أحرفَ كنية وحُجبت الخطوة شبكةَ
        # اجتماع. شبكة أرقام/عمليات كثيفة مع CE لا تكون بطاقات
        # مشاركين أبدًا — الأرقام المنفردة بهذا العدد توقيع حاسبة.
        or ("CE" in upper and len(digits) >= 8)
        or (len(digits) >= 12 and ("=" in upper or "%" in upper))
        # حاسبة صغيرة بأزرار رمادية فائتة وصفوف مدمجة (v1.30.27).
        or (len(memory) >= 1 and "CE" in upper and digit_chars >= 6)
        or (len(memory) >= 2 and digit_chars >= 6)
        or ("CE" in upper and digit_chars >= 9 and has_operator)
        or (digit_chars >= 12 and has_operator)
    )


def meeting_grid_evidence(words: list[dict], text: str = "") -> dict:
    """دليل شبكة مشاركين من كلمات OCR — ``{"grid": bool, ...}``.

    العتبات: اسمان مقصوصان فأكثر، أو أحرفا كنية كبطاقة فأكثر، أو
    (اسم مقصوص + أحرف كنية)، أو اسما شخص معروفان مع كلمتي واجهة
    اجتماع. اسم مقصوص واحد قد يكون قائمة أسماء عادية يموّهها
    ``redact``؛ التعدّد هو علامة الشبكة.

    «كبطاقة» شرط هندسي: أحرف الكنية على بطاقة بلا صورة أكبر بوضوح من
    نص الواجهة حولها، بينما اختصار زر صغير (أصغر من وسيط كلمات
    الواجهة) ليس بطاقة. بلا هندسة/مرجع يبقى الحكم محافظًا كما كان.
    """
    entries = _entries(words, text)
    tokens = [entry["text"] for entry in entries]
    truncated = [t for t in tokens if _TRUNCATED_TILE.match(t)]
    calculator = _calculator_context(tokens)
    initials = [entry for entry in entries
                if _INITIALS.match(entry["text"])
                # مؤشرات نظام التشغيل (لغة لوحة المفاتيح/الساعة) أحرف
                # كبيرة منفردة في كل لقطة ويندوز تقريبًا؛ عدّها أحرف
                # كنية مع وجه أفاتار صغير حجب خطوة حاسبة نظيفة
                # «شبكة اجتماع» (T-15). مشارك أحرفه EN/AM وحده لا
                # يُثبت شبكة أصلًا، وبقية الأدلة قائمة إن كانت شبكة.
                and entry["text"] not in _OS_INDICATOR_INITIALS
                and not (calculator
                         and entry["text"] in _CALCULATOR_BUTTONS)]
    # مرجع حجم الواجهة: وسيط ارتفاع الكلمات الحرفية الطويلة (عناوين
    # وأسماء بطاقات وأزرار اجتماع) — أحرف البطاقة تتجاوزه بكثير.
    reference_heights = sorted(
        entry["height"] for entry in entries
        if entry["height"] > 0 and len(entry["text"]) >= 3
        and any(char.isalpha() for char in entry["text"]))
    reference = (reference_heights[len(reference_heights) // 2]
                 if reference_heights else 0.0)
    tile_initials = [
        entry for entry in initials
        if not (reference and entry["height"]
                and entry["height"] <= 0.85 * reference
                and entry["height"] < 32)]
    # أحرف بطاقة كبيرة فعلًا: أضعاف نص الواجهة. T-03 حيًّا على
    # v1.30.22 (image3): بطاقة «HA» واحدة مقروءة ووجهان واضحان لم
    # يلتقطهما YuNet على الدقة الكاملة، فمرّت الشبكة لأن العتبات
    # اشترطت بطاقتين أو اسمين. بطاقة كبيرة واحدة مع أي واجهة اجتماع
    # أو اسم بطاقة هي شبكة مشاركين fail-closed؛ حرفا عنوان شرح
    # صغيران/بلا سياق اجتماع لا يحجبان لقطة نظيفة.
    large_tile_initials = [
        entry for entry in tile_initials
        if entry["height"] >= 40
        and (not reference or entry["height"] >= 2.0 * reference)]
    ui = {t.lower() for t in tokens} & _MEETING_UI
    from video.redact import looks_like_person_name

    names = [t for t in tokens if looks_like_person_name(t)]
    # T-03 على v1.30.21: شبكة تسرّب منها وجه وأحرف كنية واحدة مقروءة؛
    # العتبات القديمة (3 أحرف) اشترطت دليلًا أكمل مما يقرأه OCR فعلًا.
    # D-259/D-260: حاسبة مكبّرة نظيفة حُجبت «شبكة اجتماع» على
    # v1.30.29 رغم سياق الحاسبة المثبت وصفر واجهة اجتماع — الباقي
    # أحرف/أسماء مقصوصة من شريط المهام وجوار النافذة لا بطاقات
    # مشاركين. بسياق حاسبة وصفر واجهة اجتماع لا تُثبت الأحرف
    # والأسماء المقصوصة وحدها شبكة؛ وجهان كبيران يبقيان حجبًا في
    # ``is_meeting_grid_faces``، وأي واجهة اجتماع تعيد الحكم كاملًا.
    chrome_only = calculator and not ui
    grid = (
        (not chrome_only and len(truncated) >= 2)
        or (not chrome_only and len(tile_initials) >= 2)
        or (not chrome_only and len(truncated) >= 1 and len(initials) >= 1)
        or (len(names) >= 2 and len(ui) >= 2)
        or (len(truncated) >= 1 and len(ui) >= 2)
        or (len(large_tile_initials) >= 1
            and (len(ui) >= 1 or len(names) >= 1))
    )
    return {"grid": grid, "truncated": len(truncated),
            "initials": len(initials),
            "tile_initials": len(tile_initials),
            "large_tile_initials": len(large_tile_initials),
            "calculator_context": calculator,
            "meeting_ui": len(ui), "names": len(names),
            # صناديق الأحرف بهندسة OCR: وجه + أحرف بلا دليل شبكة
            # يُطمسان معًا وتبقى اللقطة، بدل حجبها كلها (T-15 Seven)
            # أو تمرير الأحرف تعرّف بصاحبها بعد طمس الوجه وحده.
            "initials_boxes": [
                {"left": int(entry["left"]), "top": int(entry["top"]),
                 "width": int(entry["width"]),
                 "height": int(entry["height"])}
                for entry in tile_initials
                if entry["width"] > 0 and entry["height"] > 0]}


#: نموذج YuNet المرفق (OpenCV Zoo، رخصة MIT، 232KB). OpenCV 5 حذف
#: Haar/CascadeClassifier وشلالاته، فلا كاشف وجوه بلا نموذج مرفق.
#: يُشحن في الحزمة عبر ``build.spec`` (datas) كما الشعارات.
_MODEL_NAME = "face_detection_yunet_2023mar.onnx"
#: النموذج مشحون base64 نصيًا (232KB): دفع الملفات عبر موصّل GitHub
#: نصّي UTF-8 فقط، والثنائي لا يمرّ. يُفكّ عند أول استعمال بتحقق
#: بصمة، فلا يعمل نموذج مبدَّل أو تالف بصمت.
_MODEL_SHA256 = ("8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804"
                 "ed2552fa4")
_DETECTOR = None
_DETECTOR_FAILED = False


def _asset_dirs() -> list:
    import sys

    dirs = [Path(__file__).resolve().parent.parent / "assets"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(Path(meipass) / "assets")
    return dirs


def _model_path() -> Optional[Path]:
    for directory in _asset_dirs():
        candidate = directory / _MODEL_NAME
        if candidate.is_file():
            return candidate
    for directory in _asset_dirs():
        encoded = directory / (_MODEL_NAME + ".b64")
        if encoded.is_file():
            return _materialize_model(encoded)
    return None


def _materialize_model(encoded: Path) -> Optional[Path]:
    """يفكّ النموذج المشحون base64 إلى مجلد مؤقت بتحقق بصمة."""
    import base64
    import hashlib
    import tempfile

    try:
        data = base64.b64decode(encoded.read_bytes())
    except Exception:                                   # noqa: BLE001
        return None
    if hashlib.sha256(data).hexdigest() != _MODEL_SHA256:
        logger.warning("بصمة نموذج كشف الوجوه لا تطابق — لن يُستعمل.")
        return None
    target = Path(tempfile.gettempdir()) / "maeen-face-model" / _MODEL_NAME
    try:
        if not (target.is_file()
                and hashlib.sha256(target.read_bytes()).hexdigest()
                == _MODEL_SHA256):
            target.parent.mkdir(parents=True, exist_ok=True)
            staging = target.with_suffix(".part")
            staging.write_bytes(data)
            staging.replace(target)
    except OSError:
        return None
    return target


def _detector():
    """كاشف YuNet — يُحمَّل مرّة واحدة؛ ``None`` إن غاب النموذج/OpenCV."""
    global _DETECTOR, _DETECTOR_FAILED
    if _DETECTOR is not None or _DETECTOR_FAILED:
        return _DETECTOR
    try:
        import cv2

        model = _model_path()
        if model is None or not hasattr(cv2, "FaceDetectorYN_create"):
            _DETECTOR_FAILED = True
            return None
        # عتبة 0.6: وجه بطاقة اجتماع صغير/مضاء ضعيفًا يُلتقط،
        # وإيجابية كاذبة على أيقونة تُطمس أو تحجب لقطة — أرخص من وجه مكشوف.
        _DETECTOR = cv2.FaceDetectorYN_create(
            str(model), "", (320, 320), score_threshold=0.6,
            nms_threshold=0.3, top_k=50)
    except Exception as exc:                            # noqa: BLE001
        logger.debug(f"تعذّر تحميل كاشف الوجوه: {exc}")
        _DETECTOR_FAILED = True
        return None
    return _DETECTOR


def detector_available() -> bool:
    """هل كاشف الوجوه قابل للتحميل فعلًا (نموذج + OpenCV)؟

    فحص ما قبل التسجيل/المعالجة: غيابه يجب أن يُعلن قبل العمل لا أن
    يظهر صفرَ صور بعد «سجّلني» أو وجهًا مكشوفًا في مخرج فيديو.
    """
    return _detector() is not None


def _detect_in_view(detector, view) -> list:
    """صناديق وجوه خام في صورة/مقياس واحد بإحداثيات ذلك العرض."""
    height, width = view.shape[:2]
    detector.setInputSize((width, height))
    _, faces = detector.detect(view)
    return [face for face in faces] if faces is not None else []


def _views(image):
    """عروض كشف متعددة المقاييس: (صورة، إزاحة_x، إزاحة_y، معامل_إرجاع).

    T-03 حيًّا على v1.30.22: وجهان واضحان في شبكة مشاركين على لقطة
    1920 لم يلتقطهما YuNet بمرور واحد على الدقة الكاملة — وجه بطاقة
    60–100px صغيرٌ نسبيًا في إطار كامل. التصغير يجعل الوجه أكبر
    نسبيًا للنموذج، والتقطيع 2×2 بتداخل يقرّب كل بطاقة. الصناديق
    تُرجع لإحداثيات الأصل وتُزال مكرراتها بالتداخل.
    """
    import cv2

    height, width = image.shape[:2]
    yield image, 0, 0, 1.0
    # تكبير: وجه أفاتار صغير (~20px في شريط/زاوية، T-15 لقطة 1 على
    # v1.30.25 بقي ظاهرًا) دون حدّ التقاط النموذج بالحجم المطلق؛
    # تكبير الإطار 2× يجعله بحجم وجه بطاقة. سقف العرض يحفظ الأداء.
    if width <= 2000:
        yield cv2.resize(image, (width * 2, height * 2),
                         interpolation=cv2.INTER_CUBIC), 0, 0, 0.5
    # D-304 حيًّا على v1.30.30: أفاتار وجه صغير في لقطة سجّلني نجا
    # من 2× أيضًا. عرض 3× للإطارات الأصغر يجعل وجه ~16px بحجم
    # بطاقة، وعتبة أخفض لهذا العرض وحده (انظر detect_faces).
    if width <= 1400:
        yield cv2.resize(image, (width * 3, height * 3),
                         interpolation=cv2.INTER_CUBIC), 0, 0, 1.0 / 3.0
    for target in (1280, 800):
        if width > target:
            scale = target / width
            resized = cv2.resize(
                image, (target, max(1, int(height * scale))),
                interpolation=cv2.INTER_AREA)
            yield resized, 0, 0, 1.0 / scale
    if width >= 1200 or height >= 900:
        tile_w, tile_h = int(width * 0.62), int(height * 0.62)
        for top in (0, height - tile_h):
            for left in (0, width - tile_w):
                yield image[top:top + tile_h, left:left + tile_w], \
                    left, top, 1.0


def detect_faces(image_path: Path) -> Optional[List[dict]]:
    """صناديق وجوه ``{left, top, width, height}`` أو ``None`` إن تعذّر الفحص.

    ``None`` ≠ «لا وجوه»: النموذج غائب أو الصورة غير مقروءة. المتصل
    يقرّر؛ لا ادّعاء نظافة بلا فحص. الكشف متعدد المقاييس/التقطيع
    (``_views``) لأن مرور الدقة الكاملة وحده فوّت وجهي شبكة حقيقيين.
    """
    detector = _detector()
    if detector is None:
        return None
    try:
        import cv2
        import numpy as np

        data = np.fromfile(str(image_path), dtype=np.uint8)
        image = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if image is None:
            return None
        height, width = image.shape[:2]
        boxes: List[dict] = []
        for view, offset_x, offset_y, back in _views(image):
            # العرض المكبّر وحده بعتبة 0.5: وجه أفاتار صغير مشوّش
            # بالتكبير درجته دون 0.6 (D-304)، وإيجابية كاذبة فيه
            # تُطمس كوجه — أرخص من وجه مكشوف. العروض الأصلية/المصغّرة
            # تبقى 0.6 فلا تتسع الإيجابيات على المحتوى الكبير.
            if back < 1.0 and hasattr(detector, "setScoreThreshold"):
                detector.setScoreThreshold(0.5)
            try:
                found = _detect_in_view(detector, view)
            finally:
                if back < 1.0 and hasattr(detector, "setScoreThreshold"):
                    detector.setScoreThreshold(0.6)
            for face in found:
                box = {
                    "left": max(0, int(offset_x + face[0] * back)),
                    "top": max(0, int(offset_y + face[1] * back)),
                    "width": int(face[2] * back),
                    "height": int(face[3] * back)}
                # وجه أفاتار ~20px على 1920 (1٪) هوية صاحب الجهاز
                # لا أيقونة: حدّ 1.2٪ السابق أسقطه فبقي ظاهرًا
                # (T-15). ما دون 10px ضوضاء كاشف لا وجه يُقرأ.
                if box["width"] < max(10, width * 0.005):
                    continue
                if not any(_overlaps(box, kept) for kept in boxes):
                    boxes.append(box)
        return boxes
    except Exception as exc:                            # noqa: BLE001
        logger.debug(f"تعذّر كشف الوجوه في {Path(image_path).name}: {exc}")
        return None


def _overlaps(a: dict, b: dict) -> bool:
    """تداخل >50٪ من الأصغر = الوجه نفسه من شلالين."""
    x = max(0, min(a["left"] + a["width"], b["left"] + b["width"])
            - max(a["left"], b["left"]))
    y = max(0, min(a["top"] + a["height"], b["top"] + b["height"])
            - max(a["top"], b["top"]))
    smaller = min(a["width"] * a["height"], b["width"] * b["height"]) or 1
    return x * y > 0.5 * smaller


def expand_initials_boxes(boxes: List[dict]) -> List[dict]:
    """توسيع صندوق أحرف كنية قبل الطمس: صندوق OCR يقصّ على الحروف
    نفسها، فهامش سخي (40٪/6px حدًّا أدنى) يمنع بقاء حافة حرف مقروءة."""
    expanded = []
    for box in boxes or []:
        pad_x = max(6, int(box["width"] * 0.4))
        pad_y = max(6, int(box["height"] * 0.4))
        expanded.append({
            "left": max(0, box["left"] - pad_x),
            "top": max(0, box["top"] - pad_y),
            "width": box["width"] + 2 * pad_x,
            "height": box["height"] + 2 * pad_y,
        })
    return expanded


def expand_face_boxes(boxes: List[dict], factor: float = 0.18) -> List[dict]:
    """توسيع صندوق الوجه باعتدال: الكاشف يقصّ على الملامح، فيلزم هامش
    للشعر والذقن، لكن 45٪ كل جهة (كانفا 2026-12-25) غطّت محتوى الشرح
    في 5/6 لقطات. 18٪ أفقيًا و15٪ فوق و28٪ تحت (الذقن/الاسم) تُخفي
    الهوية بنحو نصف المساحة السابقة."""
    expanded = []
    for box in boxes:
        pad_x = int(box["width"] * factor)
        pad_top = int(box["height"] * 0.15)
        pad_bottom = int(box["height"] * 0.28)
        expanded.append({
            "left": max(0, box["left"] - pad_x),
            "top": max(0, box["top"] - pad_top),
            "width": box["width"] + 2 * pad_x,
            "height": box["height"] + pad_top + pad_bottom,
        })
    return expanded


def is_meeting_grid_faces(faces, image_width: int) -> bool:
    """وجها مشاركين كبيرين فأكثر = شبكة؛ وجوه صغيرة متعددة في شاشة
    شرح (قوالب/صور داخل تصميم كانفا) تُطمس فرادى وتبقى اللقطة —
    حجبها كلّها أسقط 18/24 لقطة شرح (2026-12-25). عتبة 6٪ فوّتت
    وجهي شبكة ~90px على 1920 (4.7٪، T-03 v1.30.22) فخُفضت إلى 4٪؛
    وجوه محتوى ~50px (2.6٪) تبقى تُطمس فرادى ولا تُحجب اللقطة."""
    if not faces or len(faces) < 2 or not image_width:
        return False
    large = [f for f in faces if f["width"] >= 0.04 * image_width]
    return len(large) >= 2
