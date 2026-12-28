"""T-15 «سجّلني»: تمويه أسماء/وجوه كل لقطة قبل القرص، fail-closed.

مصفوفة معايير القبول 2026-12-25 بأسماء مزروعة مخترعة وOCR/وجوه
محقونة (لا Tesseract ولا جهاز في الوحدوي): التسلسل الكامل نفسه
(OCR محلي ← redact_keyframe strict ← حساس/QR ← وجوه ← حارس جدول)،
والحجب عند تعذّر أي فحص، وصفر اسم مزروع في recording.json/plan.json.
الفحص الحي على جهاز محمد بند منفصل لا يُدّعى هنا.
"""
import json
import sys
import zipfile
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from screenguide import prose
from screenguide.guide import Guide, build_plan, poster_for, write_guide
from screenguide.model import (
    Recording,
    ScreenEvent,
    ScreenEventSource,
    ScreenTarget,
    ScreenWindow,
)
from screenguide.privacy import ShotRedactor
from screenguide.recorder import ScreenGuideRecorder

EXCEL = ScreenWindow(app="Microsoft Excel", title="Budget.xlsx - Excel",
                     process="excel")
INK = (0, 0, 0)
KEEP = (200, 30, 30)


def w(text, left, top, line=1, width=None, height=16):
    return {"text": text, "conf": 95.0, "line": (1, 1, line),
            "left": float(left), "top": float(top),
            "width": float(width or max(24, 9 * len(text))),
            "height": float(height)}


def ui_words():
    return [w("File", 10, 10), w("Save", 90, 10), w("Open", 170, 10)]


def frame(words=(), *, size=(1000, 700), keep_at=(900, 620), extra=()):
    """شاشة اصطناعية: حبر أسود مكان كل كلمة، وعلامة حمراء يجب أن تبقى."""
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    for word in words:
        draw.rectangle([word["left"], word["top"],
                        word["left"] + word["width"],
                        word["top"] + word["height"]], fill=INK)
    for box in extra:
        draw.rectangle([box[0], box[1], box[0] + box[2], box[1] + box[3]],
                       fill=INK)
    draw.rectangle([keep_at[0], keep_at[1], keep_at[0] + 30, keep_at[1] + 20],
                   fill=KEEP)
    return image


def redactor(word_sets, *, faces=(), languages=None, qr=()):
    """OCR محقون يعيد مجموعة كلمات لكل لقطة بالترتيب (الأخيرة تتكرر)."""
    queue = [words if isinstance(words, Exception) else list(words)
             for words in word_sets]

    def ocr(_path):
        words = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(words, Exception):
            raise words
        text = " ".join(word["text"] for word in words)
        return text, list(words)

    return ShotRedactor(
        ocr=ocr,
        # بوابة التمويه تعيد قراءة البايتات المموّهة: المطموس لا
        # يُقرأ، فتبقى كلمات الواجهة النظيفة وحدها.
        final_ocr=lambda _p: ("File Save Open", ui_words()),
        face_detector=(faces if callable(faces) else lambda _p: list(faces)),
        qr_detector=lambda _p: list(qr),
        languages=languages)


class Playback(ScreenEventSource):
    def __init__(self, events, final_frame=None, final_window=EXCEL):
        self._events = list(events)
        self._final_frame = final_frame
        self._final_window = final_window
        self.shown = []

    def next_event(self, timeout=None):
        if self._events:
            return self._events.pop(0)
        return ScreenEvent(kind="finish", frame=self._final_frame,
                           window=self._final_window)

    def show_steps(self, steps):
        self.shown.append(steps)

    def request_finish(self):
        self._events.clear()

    def close(self):
        pass


def click(name, role, box, *, at=1000, window=EXCEL, shot=None, secret=False):
    return ScreenEvent(
        kind="click", at_ms=at, point=(box[0] + box[2] / 2, box[1] + box[3] / 2),
        screen_point=(box[0] + box[2] / 2, box[1] + box[3] / 2),
        frame=shot if shot is not None else frame(ui_words()),
        window=window,
        target=ScreenTarget(name=name, role=role, box=box, secret=secret,
                            editable=role == "textbox"))


def record(tmp_path, events, guard, *, final_frame=None, final_window=EXCEL,
           anonymize=True, title="إجراء تجريبي"):
    folder = tmp_path / "journey"
    source = Playback(events, final_frame=final_frame,
                      final_window=final_window)
    recording = ScreenGuideRecorder(
        anonymize=anonymize, redactor=guard).record(
            source, title=title, folder=folder, language="ar")
    return recording, folder


def pixel(path, x, y):
    with Image.open(path) as image:
        return image.convert("RGB").getpixel((int(x), int(y)))


def centre(word):
    return word["left"] + word["width"] / 2, word["top"] + word["height"] / 2


def assert_covered(path, word):
    x, y = centre(word)
    assert pixel(path, x, y) != INK, f"بقي حبر ظاهر مكان {word['text']!r}"


def assert_kept(path):
    assert pixel(path, 915, 630) == KEEP


def saved_json(folder):
    return (folder / "recording.json").read_text(encoding="utf-8")


# ------------------------------------------------------------ أسماء منفردة
def test_arabic_triple_name_masked_and_label_generic(tmp_path):
    words = [w("سارة", 700, 100, width=60), w("عبدالله", 580, 100, width=100),
             w("العتيبي", 450, 100, width=110), *ui_words()]
    event = click("سارة عبدالله العتيبي", "link", (450, 95, 310, 26),
                  shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]))
    step = recording.steps[0]
    assert step.shot and step.redacted and step.label_redacted
    shot = folder / step.shot
    for word in words[:3]:
        assert_covered(shot, word)
    assert_kept(shot)
    assert prose.instructions(recording) == ["اضغط على العنصر المحدد في الصورة."]
    raw = saved_json(folder)
    for token in ("سارة", "عبدالله", "العتيبي"):
        assert token not in raw


def test_english_title_and_lowercase_names_masked(tmp_path):
    words = [w("Sara", 60, 100), w("Alotaibi", 130, 100),
             w("sara", 60, 160, line=2), w("alotaibi", 130, 160, line=2),
             *ui_words()]
    event = click("Save", "button", (90, 10, 60, 24), shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]))
    shot = folder / recording.steps[0].shot
    for word in words[:4]:
        assert_covered(shot, word)
    assert recording.steps[0].label == "Save"


def test_name_repeated_and_split_lines_all_masked(tmp_path):
    words = []
    for i, top in enumerate((100, 200, 300)):
        words += [w("Sara", 60, top, line=i + 1),
                  w("Alotaibi", 130, top, line=i + 1)]
    words += [w("Khalid", 60, 420, line=4), w("Alharbi", 60, 450, line=5)]
    event = click("Save", "button", (90, 10, 60, 24), shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]))
    shot = folder / recording.steps[0].shot
    for word in words:
        assert_covered(shot, word)


def test_toast_and_titlebar_name_masked(tmp_path):
    words = [w("Sara", 820, 8), w("Alotaibi", 880, 8),
             w("user@example.com", 700, 640, line=9), *ui_words()]
    event = click("Save", "button", (90, 10, 60, 24), shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]))
    shot = folder / recording.steps[0].shot
    for word in words[:3]:
        assert_covered(shot, word)


# ------------------------------------------------------------ جداول/شهادة
def test_arabic_student_table_column_masked_as_region(tmp_path):
    words = [w("اسم", 760, 80, width=50), w("الطالب", 680, 80, width=70),
             w("الدرجة", 300, 80, width=70)]
    names = [("تولين", "رغيد", "النجار"), ("Z0rvane", "Kellan", ""),
             ("مريم", "خالد", "الحربي"), ("نورة", "سعد", "القحطاني"),
             ("ليان", "فهد", "الشمري"), ("هند", "عمر", "الدوسري")]
    for i, parts in enumerate(names):
        top = 130 + 40 * i
        x = 700
        for part in parts:
            if part:
                words.append(w(part, x, top, line=10 + i, width=80))
                x -= 100
        words.append(w("95", 320, top, line=10 + i, width=30))
    event = click("حفظ", "button", (90, 10, 60, 24), shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]))
    step = recording.steps[0]
    assert step.shot, recording.warnings
    shot = folder / step.shot
    name_words = [x for x in words if x["top"] > 100 and x["left"] > 400]
    for word in name_words:
        assert_covered(shot, word)
    # عمود الدرجات يبقى.
    assert pixel(shot, 335, 138) == INK


def test_english_student_table_and_id_masked_grades_kept(tmp_path):
    words = [w("STUDENT", 60, 80), w("(6)", 160, 80), w("ID", 460, 80),
             w("Grade", 800, 80)]
    rows = [("Zorvane,", "Kellan"), ("Morvane,", "Sorin"),
            ("Vexley,", "Talia"), ("Renwick,", "Ondine"),
            ("Kestrel,", "Miran"), ("Halloway,", "Petra")]
    for i, (surname, first) in enumerate(rows):
        top = 130 + 40 * i
        words += [w(str(i + 1), 30, top, line=10 + i, width=16),
                  w(surname, 60, top, line=10 + i),
                  w(first, 190, top, line=10 + i),
                  w("1234567890", 430, top, line=10 + i, width=100),
                  w("95", 810, top, line=10 + i, width=30)]
    event = click("Save", "button", (90, 10, 60, 24), shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]))
    step = recording.steps[0]
    assert step.shot, recording.warnings
    shot = folder / step.shot
    for word in words:
        if word["top"] > 100 and word["left"] < 560:
            assert_covered(shot, word)
    assert pixel(shot, 825, 138) == INK      # الدرجة باقية
    assert pixel(shot, 100, 88) == INK       # الترويسة باقية


def test_student_header_without_rows_withholds_picture(tmp_path):
    words = [w("STUDENT", 60, 80), w("(22)", 160, 80),
             w("Save", 60, 200, line=2)]
    event = click("Save", "button", (60, 195, 60, 24), shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]))
    step = recording.steps[0]
    assert step.shot is None and step.index == 1
    assert len(recording.warnings) == 1
    assert not list((folder / "shots").glob("0*.png"))


def test_certificate_arabic_name_band_masked(tmp_path):
    words = [w("شهادة", 700, 80, width=120, height=40),
             w("تقدير", 560, 80, width=100, height=40),
             w("الطالبة", 900, 300, line=3, width=90, height=30),
             w("تولين", 760, 300, line=3, width=80, height=30),
             w("رغيد", 660, 300, line=3, width=70, height=30),
             w("النجار", 540, 300, line=3, width=90, height=30)]
    event = click("حفظ", "button", (90, 10, 60, 24), shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]))
    step = recording.steps[0]
    assert step.shot, recording.warnings
    shot = folder / step.shot
    for word in words[2:]:
        assert_covered(shot, word)
    raw = saved_json(folder)
    assert "تولين" not in raw and "النجار" not in raw


def test_side_panel_name_and_avatar_masked(tmp_path):
    words = [w("Sara", 800, 100), w("Alotaibi", 870, 100),
             w("Settings", 800, 180, line=2), *ui_words()]
    avatar = (740, 92, 44, 44)
    event = click("Settings", "link", (800, 175, 90, 24),
                  shot=frame(words, extra=[avatar]))
    recording, folder = record(tmp_path, [event], redactor([words]))
    shot = folder / recording.steps[0].shot
    assert_covered(shot, words[0])
    assert_covered(shot, words[1])
    assert pixel(shot, 762, 114) != INK      # الأفاتار الملاصق
    assert pixel(shot, *centre(words[2])) == INK   # وسم الإعدادات باقٍ


# ------------------------------------------------------------ وجوه/شبكة
def test_one_face_blurred_expanded(tmp_path):
    face = {"left": 400, "top": 200, "width": 120, "height": 120}
    shot_frame = frame(ui_words(), extra=[(400, 200, 120, 120)])
    event = click("Save", "button", (90, 10, 60, 24), shot=shot_frame)
    recording, folder = record(
        tmp_path, [event], redactor([ui_words()], faces=[face]))
    step = recording.steps[0]
    assert step.shot and step.redacted
    shot = folder / step.shot
    assert pixel(shot, 460, 260) != INK
    assert pixel(shot, 380, 260) != INK      # التوسيع 0.45 حول الوجه
    assert_kept(shot)


def test_two_faces_withhold_picture_step_remains(tmp_path):
    faces = [{"left": 100, "top": 100, "width": 100, "height": 100},
             {"left": 400, "top": 100, "width": 100, "height": 100}]
    event = click("Save", "button", (90, 10, 60, 24))
    recording, folder = record(
        tmp_path, [event], redactor([ui_words()], faces=faces))
    step = recording.steps[0]
    assert step.shot is None and step.label == "Save" and step.index == 1
    assert len(recording.warnings) == 1
    assert prose.instructions(recording) == [
        "اضغط على «Save» في «Microsoft Excel»."]


def test_meeting_grid_text_evidence_withholds(tmp_path):
    words = [w("Hanaa...", 100, 100), w("Shoub...", 400, 100),
             w("Mute", 100, 600, line=9), w("Leave", 200, 600, line=9)]
    event = click("Save", "button", (90, 10, 60, 24), shot=frame(words))
    recording, _folder = record(tmp_path, [event], redactor([words]))
    assert recording.steps[0].shot is None
    assert len(recording.warnings) == 1


# ------------------------------------------------------------ سرّي/حساس
def test_secret_field_and_visible_password_value_masked(tmp_path):
    words = [w("Password:", 60, 100, width=90),
             w("hunter2secret", 180, 100, width=130), *ui_words()]
    event = click("Password", "textbox", (180, 95, 140, 26),
                  shot=frame(words), secret=True)
    recording, folder = record(tmp_path, [event], redactor([words]))
    step = recording.steps[0]
    assert step.shot and step.secret
    assert_covered(folder / step.shot, words[1])
    assert "hunter2secret" not in saved_json(folder)


def test_secret_without_box_has_no_picture(tmp_path):
    event = ScreenEvent(
        kind="type", at_ms=1000, frame=frame(ui_words()), window=EXCEL,
        target=ScreenTarget(name="", role="textbox", secret=True))
    recording, _folder = record(tmp_path, [event], redactor([ui_words()]))
    assert recording.steps[0].shot is None
    assert recording.warnings


def test_sensitive_panel_masked_ordinary_numbers_kept(tmp_path):
    words = [w("user@example.com", 60, 100, width=160),
             w("0551234567", 60, 160, line=2, width=110),
             w("1234567890", 60, 220, line=3, width=110),
             w("SA0380000000608010167519", 60, 280, line=4, width=230),
             w("Date", 600, 340, line=5, width=50),
             w("2026-12-25", 670, 340, line=5, width=110),
             w("INV-1001", 670, 400, line=6, width=90), *ui_words()]
    event = click("Save", "button", (90, 10, 60, 24), shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]))
    shot = folder / recording.steps[0].shot
    for word in words[:4]:
        assert_covered(shot, word)
    assert pixel(shot, *centre(words[5])) == INK   # تاريخ عادي
    assert pixel(shot, *centre(words[6])) == INK   # رقم فاتورة عادي
    raw = saved_json(folder)
    assert "user@example.com" not in raw and "0551234567" not in raw


def test_qr_box_masked(tmp_path):
    qr = [{"left": 500.0, "top": 300.0, "width": 120.0, "height": 120.0}]
    shot_frame = frame(ui_words(), extra=[(500, 300, 120, 120)])
    event = click("Save", "button", (90, 10, 60, 24), shot=shot_frame)
    recording, folder = record(
        tmp_path, [event], redactor([ui_words()], qr=qr))
    shot = folder / recording.steps[0].shot
    assert pixel(shot, 560, 360) != INK


# ------------------------------------------------------------ نظيف/فشل فحص
def test_clean_screen_not_masked_text_unchanged(tmp_path):
    words = [w("حفظ", 700, 100, width=50), w("إعدادات", 600, 100, width=80),
             w("تقارير", 450, 100, width=70), w("الطلاب", 360, 100, width=70),
             w("الرياضيات", 200, 100, width=90), *ui_words()]
    event = click("حفظ", "button", (700, 95, 60, 24), shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]))
    step = recording.steps[0]
    assert step.shot and step.redacted and not step.label_redacted
    assert step.label == "حفظ" and recording.warnings == []
    shot = folder / step.shot
    for word in words:
        assert pixel(shot, *centre(word)) == INK


def test_ocr_failure_empty_arabic_missing_and_face_detector_withhold(tmp_path):
    cases = [
        ("ocr_failed", redactor([RuntimeError("tesseract died")])),
        ("ocr_empty", redactor([[]])),
        ("arabic_missing", redactor([ui_words()],
                                    languages=lambda: ["eng"])),
        ("face_unavailable", redactor([ui_words()], faces=lambda _p: None)),
    ]
    for name, guard in cases:
        recording, folder = record(
            tmp_path / name, [click("Save", "button", (90, 10, 60, 24))],
            guard)
        step = recording.steps[0]
        assert step.shot is None, name
        assert step.index == 1 and step.label == "Save", name
        # arabic_missing يُعلن قبل البدء (preflight) وعند حجب الصورة.
        assert len(recording.warnings) == (2 if name == "arabic_missing" else 1), name
        assert not list((folder / "shots").glob("*.png")), name


def test_final_frame_full_sequence_and_withhold(tmp_path):
    name_words = [w("Sara", 60, 100), w("Alotaibi", 130, 100), *ui_words()]
    event = click("Save", "button", (90, 10, 60, 24))
    recording, folder = record(
        tmp_path / "ok", [event], redactor([ui_words(), name_words]),
        final_frame=frame(name_words))
    assert recording.final_shot and recording.final_redacted
    final = folder / recording.final_shot
    assert_covered(final, name_words[0])
    assert_covered(final, name_words[1])

    recording, folder = record(
        tmp_path / "fail", [click("Save", "button", (90, 10, 60, 24))],
        redactor([ui_words(), []]),
        final_frame=frame(ui_words(), keep_at=(850, 620)))
    assert recording.final_shot is None
    assert recording.steps[0].shot is not None
    assert len(recording.warnings) == 1


def test_typed_name_masked_in_next_step_and_final(tmp_path):
    name_words = [w("سارة", 300, 200, width=60),
                  w("العتيبي", 180, 200, width=100), *ui_words()]
    events = [
        click("اسم الطالب", "textbox", (180, 195, 220, 26), at=1000),
        click("حفظ", "button", (700, 600, 60, 24), at=3000,
              shot=frame(name_words)),
    ]
    recording, folder = record(
        tmp_path, events,
        redactor([ui_words(), name_words, name_words]),
        final_frame=frame(name_words))
    assert_covered(folder / recording.steps[1].shot, name_words[0])
    assert_covered(folder / recording.final_shot, name_words[1])
    assert "سارة" not in saved_json(folder)


# ------------------------------------------------------------ نصوص/تسرب
def test_person_window_and_file_title_scrubbed_everywhere(tmp_path):
    window = ScreenWindow(app="Microsoft Excel",
                          title="سارة العتيبي - Excel", process="excel",
                          dialog=True)
    words = [w("سارة", 700, 100, width=60), w("العتيبي", 580, 100, width=100),
             *ui_words()]
    event = click("سارة العتيبي", "link", (580, 95, 180, 26),
                  window=window, shot=frame(words))
    recording, folder = record(
        tmp_path, [event], redactor([words, words]),
        final_frame=frame(words), final_window=window,
        title="إضافة سارة العتيبي")
    raw = saved_json(folder)
    assert "سارة" not in raw and "العتيبي" not in raw
    step = recording.steps[0]
    assert step.label_redacted and step.window == "النافذة"
    assert "سارة" not in step.screen_before
    assert prose.start_line(recording) is None


def test_anonymize_off_warns_and_does_not_claim_redaction(tmp_path):
    words = [w("Sara", 60, 100), w("Alotaibi", 130, 100), *ui_words()]
    event = click("Sara Alotaibi", "link", (60, 95, 160, 26),
                  shot=frame(words))
    recording, folder = record(tmp_path, [event], redactor([words]),
                               anonymize=False)
    step = recording.steps[0]
    assert step.shot and not step.redacted and not step.label_redacted
    assert any("مطفأ" in warning for warning in recording.warnings)
    assert pixel(folder / step.shot, *centre(words[0])) == INK

    from config.settings import AppConfig
    assert AppConfig().document.anonymize_names is True


def test_undo_withheld_step_withdraws_its_warning(tmp_path):
    events = [click("Save", "button", (90, 10, 60, 24), at=1000),
              ScreenEvent(kind="undo", at_ms=2000),
              click("Open", "button", (170, 10, 60, 24), at=3000,
                    shot=frame(ui_words(), keep_at=(850, 620)))]
    recording, _folder = record(
        tmp_path, events, redactor([[], ui_words(), ui_words()]))
    assert [s.label for s in recording.steps] == ["Open"]
    assert recording.warnings == []


def test_two_hundred_steps_no_collapse(tmp_path):
    events = [click("Save", "button", (90, 10, 60, 24), at=1000 + i * 1000)
              for i in range(200)]
    recording, folder = record(tmp_path, events, redactor([ui_words()]))
    assert len(recording.steps) == 200
    assert [s.index for s in recording.steps] == list(range(1, 201))
    assert all(s.shot and s.redacted for s in recording.steps)
    assert len(list((folder / "shots").glob("0*.png"))) == 200


# ------------------------------------------------------------ قديم/تصدير
def _legacy_guide(tmp_path, words, *, label="Sara Alotaibi"):
    guide = Guide.open(tmp_path, "دليل قديم", "ar")
    folder = guide.new_journey_folder("legacy1")
    (folder / "shots").mkdir(parents=True)
    frame(words).save(folder / "shots" / "0001.png")
    frame(words).save(folder / "shots" / "final.png")
    from screenguide.model import RecordedStep

    recording = Recording(
        title="إجراء قديم", id="legacy1", final_shot="shots/final.png",
        steps=[RecordedStep(index=1, action="click", label=label, role="link",
                            shot="shots/0001.png", box=(60.0, 95.0, 160.0, 26.0),
                            app="Microsoft Excel", window="Microsoft Excel")])
    recording.save(folder)
    guide.order.append("legacy1")
    guide.save()
    return guide, folder


def test_legacy_raw_journey_redacted_on_rebuild_and_plan_scrubbed(tmp_path):
    words = [w("Sara", 60, 100), w("Alotaibi", 130, 100), *ui_words()]
    guide, folder = _legacy_guide(tmp_path, words)
    plan, total = build_plan(guide, guide.folder / "keyframes",
                             redactor=redactor([words]))
    assert total == 1
    figures = [b for b in plan.sections[0].blocks if b.kind == "figure"]
    assert len(figures) == 2            # خطوة + نتيجة، بعد التمويه
    keyframe = guide.folder / "keyframes" / figures[0].image_filename
    assert pixel(keyframe, *centre(words[0])) != INK
    # الأصل القديم صار مموّهًا ومعلّمًا، فلا خام يبقى في مجلد الرحلة.
    assert_covered(folder / "shots" / "0001.png", words[0])
    again = Recording.load(folder)
    assert again.steps[0].redacted and again.final_redacted
    plan_text = plan.model_dump_json()
    assert "Sara" not in plan_text and "Alotaibi" not in plan_text


def test_legacy_journey_ocr_failure_withholds_figures(tmp_path):
    words = [w("Sara", 60, 100), w("Alotaibi", 130, 100), *ui_words()]
    guide, _folder = _legacy_guide(tmp_path, words)
    logs: List[str] = []
    plan, total = build_plan(guide, guide.folder / "keyframes",
                             log=logs.append, redactor=redactor([[]]))
    assert total == 1
    blocks = plan.sections[0].blocks
    assert [b for b in blocks if b.kind == "figure"] == []
    assert any(b.kind == "step" for b in blocks)
    assert len(logs) == 2               # صورة خطوة + صورة نتيجة
    assert "Sara" not in plan.model_dump_json()


def test_legacy_poster_picture_gated(tmp_path):
    words = [w("Sara", 60, 100), w("Alotaibi", 130, 100), *ui_words()]
    guide, _folder = _legacy_guide(tmp_path, words)
    poster = poster_for(guide, guide.journeys()[0],
                        redactor=redactor([[]]))
    assert poster.steps[0].picture is None
    assert "Sara" not in poster.steps[0].instruction

    guide, _folder = _legacy_guide(tmp_path / "b", words)
    poster = poster_for(guide, guide.journeys()[0],
                        redactor=redactor([words]))
    assert poster.steps[0].picture
    assert "Sara" not in poster.steps[0].instruction


def test_write_guide_plan_json_and_docx_have_no_planted_name(tmp_path):
    from config.settings import AppConfig

    words = [w("Sara", 60, 100), w("Alotaibi", 130, 100), *ui_words()]
    guide, _folder = _legacy_guide(tmp_path, words)
    outputs = write_guide(guide, AppConfig(), formats=["html"],
                          infographics=False, redactor=redactor([words]))
    plan_json = (guide.folder / "plan.json").read_text(encoding="utf-8")
    assert "Sara" not in plan_json and "Alotaibi" not in plan_json
    with zipfile.ZipFile(outputs.docx) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "Sara" not in xml and "Alotaibi" not in xml
    html = outputs.others[0].read_text(encoding="utf-8")
    assert "Sara" not in html and "Alotaibi" not in html
