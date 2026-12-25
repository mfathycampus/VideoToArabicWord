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


def _tokens(words: list[dict], text: str) -> List[str]:
    tokens = [str(w.get("text", "")).strip("،,;:|()[]{}") for w in words or []]
    tokens = [t for t in tokens if t]
    if not tokens and text:
        tokens = [t.strip("،,;:|()[]{}") for t in text.split()]
    return [t for t in tokens if t]


def meeting_grid_evidence(words: list[dict], text: str = "") -> dict:
    """دليل شبكة مشاركين من كلمات OCR — ``{"grid": bool, ...}``.

    العتبات: اسمان مقصوصان فأكثر، أو ثلاثة أحرف كنية فأكثر، أو
    (اسم مقصوص + حرفا كنية)، أو اسما شخص معروفان مع كلمتي واجهة
    اجتماع. اسم مقصوص واحد قد يكون قائمة أسماء عادية يموّهها
    ``redact``؛ التعدّد هو علامة الشبكة.
    """
    tokens = _tokens(words, text)
    truncated = [t for t in tokens if _TRUNCATED_TILE.match(t)]
    initials = [t for t in tokens if _INITIALS.match(t)]
    ui = {t.lower() for t in tokens} & _MEETING_UI
    from video.redact import looks_like_person_name

    names = [t for t in tokens if looks_like_person_name(t)]
    # T-03 على v1.30.21: شبكة تسرّب منها وجه وأحرف كنية واحدة مقروءة؛
    # العتبات القديمة (3 أحرف) اشترطت دليلًا أكمل مما يقرأه OCR فعلًا.
    grid = (
        len(truncated) >= 2
        or len(initials) >= 2
        or (len(truncated) >= 1 and len(initials) >= 1)
        or (len(names) >= 2 and len(ui) >= 2)
        or (len(truncated) >= 1 and len(ui) >= 2)
    )
    return {"grid": grid, "truncated": len(truncated),
            "initials": len(initials), "meeting_ui": len(ui),
            "names": len(names)}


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


def detect_faces(image_path: Path) -> Optional[List[dict]]:
    """صناديق وجوه ``{left, top, width, height}`` أو ``None`` إن تعذّر الفحص.

    ``None`` ≠ «لا وجوه»: النموذج غائب أو الصورة غير مقروءة. المتصل
    يقرّر؛ لا ادّعاء نظافة بلا فحص.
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
        detector.setInputSize((width, height))
        _, faces = detector.detect(image)
        boxes: List[dict] = []
        for face in faces if faces is not None else []:
            box = {"left": max(0, int(face[0])), "top": max(0, int(face[1])),
                   "width": int(face[2]), "height": int(face[3])}
            # وجه أصغر من 1.5٪ من عرض اللقطة غالبًا أيقونة/صورة داخل
            # شريحة؛ بطاقة مشارك حقيقية أكبر من ذلك في شبكة اجتماع.
            if box["width"] < max(16, width * 0.015):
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
    حجبها كلّها أسقط 18/24 لقطة شرح (2026-12-25). بطاقة مشارك حقيقية
    عادة ≥6٪ من عرض اللقطة."""
    if not faces or len(faces) < 2 or not image_width:
        return False
    large = [f for f in faces if f["width"] >= 0.06 * image_width]
    return len(large) >= 2
