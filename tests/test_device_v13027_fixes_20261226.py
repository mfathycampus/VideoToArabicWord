"""عيوب جهاز محمد على v1.30.27 (2026-12-26 00:26) — عينات اصطناعية
فيها المشكلة فعلًا، بلا اسم/وجه حقيقي:

1. T-03: أحرف أولى في أفاتار دائري فاتح صغير أسفل يسار شبكة
   مشاركين على بلاطة فاتحة ظاهرة في DOCX/HTML/SCORM/PDF؛ PPTX بلا
   لقطة شبكة أصلًا (سقف اختيار الشرائح لا حجب خصوصية).
2. T-15/T-16/T-61: حاسبة نظيفة 760×900 حُجبت كل صورها «شبكة
   اجتماع» — أزرار ذاكرة رمادية فاتها OCR وصفوف أرقام مدمجة.
3. T-61: كتابة «+3» و«9» لم تُمثَّل كتابةً وظهرت نقرة Seven زائدة،
   وEsc مفقودة، وسحب مسمى بتعبير العرض «77+3=80».
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from config.schemas import REDACTION_ALGORITHM_VERSION
from video.redact import avatar_initials_boxes, redact_keyframe


def w(text, left, top, width=None, height=18, line=1):
    return {"text": text, "conf": 95.0, "line": (1, 1, line),
            "left": float(left), "top": float(top),
            "width": float(width or max(18, 11 * len(text))),
            "height": float(height)}


def light_grid(path):
    """بلاطة مشارك فاتحة + قرص أفاتار فاتح صغير أسفل يسارها."""
    image = Image.new("RGB", (1366, 641), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    draw.rectangle([40, 320, 640, 620], fill=(238, 238, 240))
    draw.ellipse([70, 520, 130, 580], fill=(222, 228, 242))
    draw.text((88, 542), "ZQ", fill=(70, 80, 110))
    draw.rectangle([700, 320, 1300, 620], fill=(40, 40, 40))
    draw.text((760, 360), "Shared content stays", fill=(255, 255, 255))
    image.save(path)
    return path


# ------------------------------------------------------------ 1) أفاتار الشبكة
def test_light_disc_avatar_initials_masked(tmp_path):
    path = light_grid(tmp_path / "grid.png")
    for token, left, width in (("ZQ", 88, 24), ("Zq", 88, 24),
                               ("Z", 95, 12)):
        boxes = avatar_initials_boxes(
            path, [w(token, left, 542, width, 16)])
        assert boxes, token
        box = boxes[0]
        # الصندوق يغطي القرص كله (70..130 × 520..580) لا الأحرف وحدها.
        assert box["left"] <= 70 and box["top"] <= 520
        assert box["left"] + box["width"] >= 130
        assert box["top"] + box["height"] >= 580
    redact_keyframe(path, [w("ZQ", 88, 542, 24, 16)], "ZQ", strict=True)
    with Image.open(path) as out:
        assert out.getpixel((100, 550)) != (222, 228, 242)
        assert out.getpixel((1000, 470)) == (40, 40, 40)  # المحتوى باقٍ


def test_slide_acronym_still_untouched(tmp_path):
    """اختصار كبير على خلفية واحدة: لا حافة قرص حوله فلا يُمسّ."""
    path = tmp_path / "slide.png"
    image = Image.new("RGB", (1280, 800), (255, 255, 255))
    ImageDraw.Draw(image).text((300, 250), "AI", fill=(20, 20, 20))
    image.save(path)
    before = path.read_bytes()
    words = [w("AI", 300, 250, 60, 48), w("Dashboard", 300, 400, 140, 28)]
    assert avatar_initials_boxes(path, words) == []
    redact_keyframe(path, words, "AI Dashboard", strict=True)
    assert path.read_bytes() == before


def test_stale_algorithm_stamp_withheld_every_format(tmp_path):
    """ختم 6.0.0 باطل بعد إصلاح الأفاتار: اللقطة لا تخرج في أي صيغة
    (بوابة figure_is_safe المشتركة) حتى تُعاد فحصها بالخوارزمية 7."""
    from document.privacy import figure_is_safe, image_checksum

    assert int(REDACTION_ALGORITHM_VERSION.split(".")[0]) >= 7
    path = light_grid(tmp_path / "grid.png")
    entry = {"sensitive": [], "privacy_scanned": True, "redacted": True,
             "redaction_algorithm": "6.0.0",
             "checksum": image_checksum(path)}
    assert figure_is_safe(entry, path, anonymize=True,
                          withhold=True) is False
    entry["redaction_algorithm"] = REDACTION_ALGORITHM_VERSION
    assert figure_is_safe(entry, path, anonymize=True,
                          withhold=True) is True


def test_pptx_grid_absence_is_slide_cap_not_privacy():
    """سبب غياب لقطة الشبكة من PPTX على الجهاز: العرض ملخص بسقف
    لقطتين للقسم و20 شريحة إجمالًا وأول لقطة للغلاف — لقطة شبكة
    متأخرة في قسم مزدحم لا تُختار أصلًا، لا أنها حُجبت خصوصيةً.
    التمويه نفسه مشترك قبل كل الصيغ فلا صيغة تستثنى منه."""
    from document.exporters.pptx_export import (
        MAX_FIGURES_PER_SECTION,
        MAX_TOTAL_SLIDES,
        deck_groups,
    )

    assert MAX_FIGURES_PER_SECTION == 2 and MAX_TOTAL_SLIDES == 20
    groups = deck_groups(10, [15] * 10, overhead=4)
    allowances = [allowance for _indices, allowance in groups]
    assert sum(allowances) < 15  # لا مكان لكل لقطات قسم واحد حتى


# ------------------------------------------------- 2) حجب صور سجّلني الكاذب
def small_calculator_words():
    """حاسبة 760×900 كما يقرأها OCR: MC/MR الرمادية فائتة، بقية
    الذاكرة MS وCE، وصفوف الأرقام مدمجة «789» لا رموزًا منفردة."""
    return [w("Standard", 40, 40, 90, 17), w("History", 600, 40, 60, 17),
            w("12", 650, 120, 40, 34),
            w("MS", 300, 300, 24, 15), w("CE", 90, 360, 26, 18),
            w("789", 90, 420, 80, 24), w("456", 90, 480, 80, 24),
            w("123", 90, 540, 80, 24), w("0", 90, 600, 20, 24),
            w("=", 300, 600, 20, 24), w("+", 300, 420, 20, 24)]


def test_small_calculator_is_not_meeting_grid():
    from video.faces import meeting_grid_evidence

    evidence = meeting_grid_evidence(small_calculator_words())
    assert evidence["calculator_context"] is True, evidence
    assert evidence["grid"] is False, evidence
    assert evidence["initials"] == 0, evidence


def test_small_calculator_shot_kept_in_screenguide(tmp_path):
    """لقطة الحاسبة النظيفة تبقى بصورتها في «سجّلني» لا تُحجب كلها."""
    import io

    from screenguide.privacy import ShotRedactor

    words = small_calculator_words()
    text = " ".join(word["text"] for word in words)
    image = Image.new("RGB", (760, 900), (245, 245, 245))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    redactor = ShotRedactor(
        ocr=lambda _path: (text, list(words)),
        face_detector=lambda _path: [],
        qr_detector=lambda _path: [])
    out, outcome = redactor.redact_bytes(buffer.getvalue())
    assert outcome.ok, outcome
    assert out and len(out) > 1000


def test_calculator_context_does_not_whitewash_real_grid():
    """سياق الحاسبة يستبعد أزرارها وحدها: أحرف بطاقات حقيقية معها
    تبقى شبكة محجوبة، وشبكة بلا حاسبة تبقى محجوبة كما كانت."""
    from video.faces import meeting_grid_evidence

    words = small_calculator_words() + [
        w("MH", 300, 250, 110, 76), w("ZA", 1200, 250, 110, 76),
        w("Hanaa...", 260, 400, 120, 20)]
    assert meeting_grid_evidence(words)["grid"] is True
    meeting = [w("MH", 300, 250, 110, 76), w("ZA", 1200, 250, 110, 76),
               w("Report", 850, 980, 90, 20)]
    assert meeting_grid_evidence(meeting)["grid"] is True


# ------------------------------------------------------------ 3) T-61 متقدم
def test_t61_calculator_journey_steps_as_done(tmp_path):
    """رحلة T-61 نفسها: نقر مزدوج Seven، كتابة +3، Enter، نقر أيمن،
    Esc، سحب عبر العرض، كتابة 9، Ctrl+Z — كل فعل خطوته باسمه،
    بلا خطوة Seven زائدة وبلا سحب مسمى بتعبير العرض."""
    from screenguide import prose
    from screenguide.model import (
        ScreenEvent,
        ScreenEventSource,
        ScreenTarget,
        ScreenWindow,
    )
    from screenguide.recorder import ScreenGuideRecorder

    calc = ScreenWindow(app="Calculator", title="Calculator",
                        process="calculator")
    img = Image.new("RGB", (760, 900), "white")

    def click(name, role, at, button="left", point=(100.0, 100.0)):
        return ScreenEvent(
            kind="click", button=button, at_ms=at, frame=img, window=calc,
            point=point, screen_point=point,
            target=ScreenTarget(name=name, role=role,
                                box=(80, 80, 60, 40)))

    events = [
        click("Seven", "button", 1000),
        click("Seven", "button", 1200),                      # مزدوجة
        ScreenEvent(kind="type", at_ms=2000, frame=img, window=calc,
                    target=ScreenTarget(name="Seven", role="button")),
        ScreenEvent(kind="enter", at_ms=3000, frame=img, window=calc,
                    target=ScreenTarget(name="Seven", role="button")),
        click("77+3=80", "button", 4000, button="right",
              point=(300.0, 200.0)),
        ScreenEvent(kind="shortcut", keys="Esc", at_ms=5000, frame=img,
                    window=calc),
        click("77+3=80", "button", 6000, point=(200.0, 150.0)),
        ScreenEvent(kind="up", button="left", at_ms=6500,
                    screen_point=(420.0, 150.0)),
        ScreenEvent(kind="type", at_ms=7000, frame=img, window=calc,
                    target=ScreenTarget(name="77+3=80", role="button")),
        ScreenEvent(kind="shortcut", keys="Ctrl+Z", at_ms=8000,
                    frame=img, window=calc),
        ScreenEvent(kind="finish", at_ms=9000, frame=img, window=calc),
    ]

    class Playback(ScreenEventSource):
        def __init__(self):
            self._events = iter(events)

        def next_event(self, timeout=None):
            return next(self._events, None)

        def show_steps(self, steps):
            pass

        def request_finish(self):
            pass

        def close(self):
            pass

    recording = ScreenGuideRecorder(anonymize=False).record(
        Playback(), title="أفعال متقدمة", folder=tmp_path / "t61",
        language="ar")
    lines = prose.instructions(recording)
    assert len(lines) == 8, lines
    assert "نقرًا مزدوجًا" in lines[0] and "Seven" in lines[0]
    assert lines[1].startswith("أدخل البيانات"), lines  # كتابة +3
    assert "Seven" not in lines[1] and "Seven" not in lines[2]
    assert "Enter" in lines[2] and "حقل" not in lines[2]
    assert "الأيمن" in lines[3] and "77+3=80" not in lines[3]
    assert "Esc" in lines[4]                            # إغلاق القائمة
    assert lines[5].startswith("اسحب من الموضع المحدد"), lines
    assert "77+3=80" not in lines[5]
    assert lines[6].startswith("أدخل البيانات"), lines  # كتابة 9
    assert "Ctrl+Z" in lines[7]
    assert not any("اضغط على «Seven»" in line for line in lines)


def test_weaker_light_disc_and_tiny_initials_masked(tmp_path):
    """مراجعة مستقلة 2026-12-26: قرص أضعف من عينة الجهاز (مسافة
    لون ~9.8) وأحرف شبكة كثيفة بارتفاع 8–11px كانا يسرّبان رغم
    إصلاح 7.0.0؛ اختصار مسطّح صغير بلا قرص يبقى بلا مساس."""
    path = tmp_path / "weak.png"
    image = Image.new("RGB", (900, 700), (238, 238, 240))
    draw = ImageDraw.Draw(image)
    draw.ellipse([270, 270, 330, 330], fill=(230, 234, 244))
    draw.ellipse([570, 270, 602, 302], fill=(200, 212, 232))
    image.save(path)
    assert avatar_initials_boxes(path, [w("Zq", 289, 292, 22, 16)])
    assert avatar_initials_boxes(path, [w("Zq", 580, 281, 12, 10)])
    flat = tmp_path / "flat.png"
    Image.new("RGB", (900, 700), (255, 255, 255)).save(flat)
    assert avatar_initials_boxes(flat, [w("AI", 289, 295, 14, 10)]) == []
