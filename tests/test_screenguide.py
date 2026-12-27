"""«سجّلني — دليل خطوة بخطوة»: كل نقرة في أي برنامج خطوةٌ مرقّمة بصورتها.

منقولة من اختبارات WebDoc (``test_screen_recording.py``) بمصدرٍ يعيد تشغيل ما
فعله شخص — نقرة في Excel، كتابة في حقل، حوار يُفتح، اختصار — ثم يُفحص الدليل
كما يفحصه قارئ: الخطوات خطواته بترتيبه، مسمّاة بأسماء البرنامج نفسه، لكلٍّ
صورتها ورقمها، ولا شيء مما كتبه فيه.
"""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from typing import List, Optional

import pytest
from PIL import Image

from screenguide import prose
from screenguide.guide import Guide, build_plan, list_guides, poster_for, write_guide
from screenguide.model import (
    CHECK,
    SUBMIT,
    TYPE,
    UNCHECK,
    RecordedStep,
    Recording,
    ScreenEvent,
    ScreenEventSource,
    ScreenTarget,
    ScreenWindow,
)
from screenguide.privacy import ShotRedactor
from screenguide.recorder import ScreenGuideRecorder


def _clean_redactor() -> ShotRedactor:
    """فحص خصوصية نظيف محقون: اختبارات الترقيم لا تعتمد على Tesseract.

    شاشة واجهة عادية بلا أسماء/وجوه؛ حالات التمويه والحجب في
    ``test_screenguide_redact.py`` بمصفوفتها الخاصة.
    """
    words = [{"text": t, "conf": 95.0, "line": (1, 1, 1),
              "left": float(10 + 70 * i), "top": 10.0,
              "width": 50.0, "height": 16.0}
             for i, t in enumerate(["File", "Save", "Open"])]
    return ShotRedactor(ocr=lambda _path: ("File Save Open", list(words)),
                        face_detector=lambda _path: [],
                        qr_detector=lambda _path: [])

EXCEL = ScreenWindow(app="Microsoft Excel", title="Budget.xlsx - Excel", process="excel")
SAVE_AS = ScreenWindow(app="Microsoft Excel", title="Save As", process="excel", dialog=True)
ADMIN = ScreenWindow(app="Registry Editor", title="Registry Editor", process="regedit",
                     protected=True)


def frame(colour: str = "white") -> Image.Image:
    return Image.new("RGB", (800, 600), colour)


def marked_frame() -> Image.Image:
    """إطار أبيض بعلامة سوداء أعلى يسار: القناع يطليها بلون المحيط
    (وسيط الحلقة، D-304) فتختفي، والهدف المحمي يبقى كما هو."""
    from PIL import ImageDraw

    image = frame()
    ImageDraw.Draw(image).rectangle([10, 10, 30, 30], fill=(0, 0, 0))
    return image


def click(name: str, role: str, box, *, at: int, window: ScreenWindow = EXCEL,
          button: str = "left", checked=None, point=None) -> ScreenEvent:
    x, y = point or (box[0] + box[2] / 2, box[1] + box[3] / 2)
    return ScreenEvent(
        kind="click", at_ms=at, button=button, point=(x, y), screen_point=(x, y),
        frame=frame(), window=window,
        target=ScreenTarget(name=name, role=role, box=box, checked=checked,
                            editable=role == "textbox"))


class Playback(ScreenEventSource):
    """جلسة شخص تُعاد حدثًا حدثًا."""

    def __init__(self, events: List[ScreenEvent], *, final: Optional[ScreenWindow] = EXCEL):
        self._events = list(events)
        self._final = final
        self.shown: List[int] = []
        self.closed = False

    def next_event(self, timeout=None):
        if self._events:
            return self._events.pop(0)
        if self._final is None:
            return ScreenEvent(kind="finish")
        return ScreenEvent(kind="finish", frame=frame("lightgrey"), window=self._final)

    def show_steps(self, steps: int) -> None:
        self.shown.append(steps)

    def request_finish(self) -> None:
        self._events.clear()

    def close(self) -> None:
        self.closed = True


def record(tmp_path: Path, events, *, language="ar", final=EXCEL, title="حفظ الملف باسم جديد"):
    source = Playback(events, final=final)
    folder = tmp_path / "journey"
    recording = ScreenGuideRecorder(redactor=_clean_redactor()).record(
        source, title=title, folder=folder, language=language)
    return recording, source, folder


JOURNEY = [
    click("File", "menuitem", (10, 10, 40, 20), at=1000),
    click("Save As", "menuitem", (10, 120, 120, 24), at=3000),
    click("File name", "textbox", (200, 400, 300, 24), at=5000, window=SAVE_AS),
    ScreenEvent(kind="type", at_ms=5600, frame=frame(), window=SAVE_AS,
                target=ScreenTarget(name="File name", role="textbox")),
    click("Save", "button", (600, 540, 80, 28), at=8000, window=SAVE_AS),
]


# ------------------------------------------------------------------ التسجيل
def test_every_click_in_any_program_is_a_numbered_step(tmp_path):
    recording, source, folder = record(tmp_path, JOURNEY)
    steps = recording.steps
    assert [s.index for s in steps] == [1, 2, 3, 4]
    assert [s.label for s in steps] == ["File", "Save As", "File name", "Save"]
    # انقر الحقل ثم اكتب: خطوة واحدة «أدخل البيانات في حقل File name».
    assert steps[2].action == TYPE
    assert all(s.shot and (folder / s.shot).is_file() for s in steps)
    assert all(s.box for s in steps)
    assert all(s.app == "Microsoft Excel" for s in steps)
    assert source.shown[-1] == 4
    # «Save As» فتح حوارًا: إليه قادت الخطوة 2.
    assert steps[1].moved and steps[1].arrived_at == "Save As"
    assert steps[1].arrived_kind == "dialog"
    # و«Save» أغلقه عائدًا إلى Excel — باسم البرنامج لا اسم الملف.
    assert steps[3].arrived_at == "Microsoft Excel"
    assert recording.final_shot and (folder / recording.final_shot).is_file()
    # الرحلة محفوظة وتُقرأ كما كُتبت.
    again = Recording.load(folder)
    assert [s.to_dict() for s in again.steps] == [s.to_dict() for s in steps]


def test_the_guide_reads_like_the_journey(tmp_path):
    recording, _, _ = record(tmp_path, [JOURNEY[0], JOURNEY[1], JOURNEY[4]])
    texts = prose.instructions(recording)
    assert texts[0] == "اختر «File» من القائمة في «Microsoft Excel»."
    # البرنامج يُذكر مرةً حيث تدخله الرحلة، لا في كل سطر.
    assert texts[1] == "اختر «Save As» من القائمة."
    assert texts[2] == "اضغط على «Save»."
    assert prose.outcome(recording.steps[1], "ar") == "تظهر نافذة «Save As»."
    assert "على الجهاز" in prose.description(recording)
    assert prose.start_line(recording) == "ابدأ من نافذة «Microsoft Excel»."


def test_double_click_right_click_and_drag_are_one_step_each(tmp_path):
    icon = (100, 100, 64, 64)
    events = [
        click("Report.docx", "option", icon, at=1000),
        click("Report.docx", "option", icon, at=1200),       # الضغطة الثانية: مزدوجة
        click("Report.docx", "option", icon, at=4000, button="right"),
        click("Sheet1", "tab", (20, 560, 60, 20), at=7000),
        ScreenEvent(kind="up", at_ms=7400, button="left", screen_point=(300.0, 570.0)),
    ]
    recording, _, _ = record(tmp_path, events, language="en")
    steps = recording.steps
    assert [s.gesture for s in steps] == ["double", "right", "drag"]
    assert prose.instruction(steps[0], "en") == "Double-click “Report.docx”."
    assert prose.instruction(steps[1], "ar") == "انقر بزر الفأرة الأيمن على «Report.docx»."
    assert prose.instruction(steps[2], "en") == "Drag “Sheet1” to its new place."


def test_two_slow_clicks_are_two_steps(tmp_path):
    button = (10, 10, 80, 24)
    events = [click("Bold", "button", button, at=1000), click("Bold", "button", button, at=2500)]
    recording, _, _ = record(tmp_path, events)
    assert len(recording.steps) == 2
    assert all(s.gesture is None for s in recording.steps)


def test_a_password_is_never_shown_and_never_written(tmp_path):
    field = (200, 200, 240, 24)
    events = [
        ScreenEvent(kind="click", at_ms=1000, point=(250, 210), screen_point=(250, 210),
                    frame=frame(), window=EXCEL,
                    target=ScreenTarget(name="Password", role="textbox", box=field,
                                        secret=True, editable=True)),
        ScreenEvent(kind="type", at_ms=1500, frame=frame(), window=EXCEL,
                    target=ScreenTarget(name="Password", role="textbox", secret=True)),
    ]
    recording, _, folder = record(tmp_path, events)
    step = recording.steps[0]
    assert step.action == TYPE and step.secret
    assert prose.instruction(step, "ar") == "أدخل كلمة المرور في حقل «Password»."
    assert prose.instruction(step, "ar", app="Microsoft Excel") == \
        "أدخل كلمة المرور في حقل «Password» في «Microsoft Excel»."
    image = Image.open(folder / step.shot)
    assert image.getpixel((210, 210)) == (32, 32, 32)      # مطليّ في الصورة المحفوظة
    assert image.getpixel((100, 100)) == (255, 255, 255)
    # ولا قيمة مكتوبة في أي مكان من الرحلة المحفوظة.
    assert "value" not in (folder / "recording.json").read_text(encoding="utf-8")


def test_shortcuts_are_steps_by_name(tmp_path):
    events = [
        ScreenEvent(kind="shortcut", keys="Ctrl+S", at_ms=1000, frame=frame(), window=EXCEL),
        ScreenEvent(kind="enter", at_ms=2000, frame=frame(), window=EXCEL,
                    target=ScreenTarget(name="Name Box", role="combobox",
                                        box=(5, 30, 80, 20))),
    ]
    recording, _, _ = record(tmp_path, events)
    first, second = recording.steps
    assert first.role == "shortcut" and first.label == "Ctrl+S"
    assert prose.instruction(first, "ar", app="Microsoft Excel") == \
        "اضغط مفاتيح الاختصار «Ctrl+S» في «Microsoft Excel»."
    assert second.action == SUBMIT
    assert prose.instruction(second, "en") == "Press Enter in “Name Box”."


def test_a_program_running_as_administrator_is_named_by_its_window(tmp_path):
    events = [ScreenEvent(kind="click", at_ms=1000, point=(400, 300),
                          screen_point=(400, 300), frame=frame(), window=ADMIN)]
    recording, _, _ = record(tmp_path, events)
    step = recording.steps[0]
    assert step.label == "Registry Editor" and step.role == "pane"
    assert step.box == (382.0, 282.0, 36.0, 36.0)
    assert prose.instruction(step, "ar") == \
        "اضغط على الموضع المحدد في الصورة داخل «Registry Editor»."


def test_a_huge_control_marks_the_spot_not_the_whole_grid(tmp_path):
    events = [click("Grid", "cell", (0, 100, 800, 500), at=1000, point=(420, 330))]
    recording, _, _ = record(tmp_path, events)
    assert recording.steps[0].box == (402.0, 312.0, 36.0, 36.0)


def test_checkbox_state_decides_check_or_uncheck(tmp_path):
    events = [
        click("Show gridlines", "checkbox", (40, 40, 16, 16), at=1000, checked=True),
        click("Wrap text", "checkbox", (40, 80, 16, 16), at=3000, checked=False),
    ]
    recording, _, _ = record(tmp_path, events)
    assert [s.action for s in recording.steps] == [UNCHECK, CHECK]


def test_undo_drops_the_last_step_and_its_picture(tmp_path):
    events = [
        click("File", "menuitem", (10, 10, 40, 20), at=1000),
        click("Close", "menuitem", (10, 200, 80, 24), at=3000),
        ScreenEvent(kind="undo"),
        click("Save", "menuitem", (10, 100, 80, 24), at=6000),
    ]
    recording, source, folder = record(tmp_path, events)
    assert [s.label for s in recording.steps] == ["File", "Save"]
    assert [s.index for s in recording.steps] == [1, 2]
    assert source.shown == [1, 2, 1, 2]
    assert len(list((folder / "shots").glob("0*.png"))) == 2


def test_cancel_raises_and_writes_no_journey(tmp_path):
    from screenguide.recorder import RecordingCancelled

    with pytest.raises(RecordingCancelled):
        ScreenGuideRecorder(redactor=_clean_redactor()).record(Playback(JOURNEY), title="x", folder=tmp_path / "j",
                                     should_stop=lambda: True)
    assert not (tmp_path / "j" / "recording.json").exists()


# --------------------------------------------------------------------- الدليل
def _guide_with(tmp_path: Path, title: str, events, guide_title="دليل Excel") -> Guide:
    guide = Guide.open(tmp_path, guide_title, "ar")
    recording, _, folder = record(tmp_path / "raw" / title, events, title=title)
    target = guide.new_journey_folder(recording.id)
    target.parent.mkdir(parents=True, exist_ok=True)
    folder.rename(target)
    guide.add(recording)
    return guide


def test_a_second_journey_adds_a_procedure_and_the_same_name_replaces(tmp_path):
    guide = _guide_with(tmp_path, "حفظ الملف", JOURNEY)
    guide = _guide_with(tmp_path, "طباعة الملف", JOURNEY[:2])
    assert [j.recording.title for j in guide.journeys()] == ["حفظ الملف", "طباعة الملف"]
    old_id = guide.journeys()[0].id
    guide = _guide_with(tmp_path, "حفظ  الملف", JOURNEY[:1])
    titles = [j.recording.title for j in guide.journeys()]
    assert titles == ["طباعة الملف", "حفظ  الملف"]
    assert not guide.new_journey_folder(old_id).exists()
    assert list_guides(tmp_path) == ["دليل Excel"]


def test_edits_survive_and_apply_in_every_format(tmp_path):
    guide = _guide_with(tmp_path, "حفظ الملف", JOURNEY)
    jid = guide.journeys()[0].id
    guide.edit(jid, 1).text = "افتح قائمة «ملف»."
    guide.edit(jid, 2).no_picture = True
    guide.edit(jid, 3).deleted = True
    guide.systems["Microsoft Excel"] = "إكسل"
    guide.save()

    guide = Guide.open(tmp_path, "دليل Excel")
    steps = guide.steps(guide.journeys()[0])
    assert [s.number for s in steps] == [1, 2, 3]          # أُعيد الترقيم بعد الحذف
    assert steps[0].text == "افتح قائمة «ملف»." and steps[0].edited
    assert steps[1].picture is None
    assert steps[2].text == "اضغط على «Save»."
    assert steps[0].group == "إكسل"

    plan, total = build_plan(guide, guide.folder / "keyframes")
    assert total == 3
    texts = [b.text for b in plan.sections[0].blocks if b.kind == "step"]
    assert texts[0] == "افتح قائمة «ملف»."
    assert plan.sections[0].blocks[0].text == "ابدأ من نافذة «إكسل»."
    figures = [b for b in plan.sections[0].blocks if b.kind == "figure"]
    # خطوتان بصورة (الثانية بلا صورة) + صورة النتيجة.
    assert len(figures) == 3 and figures[-1].caption.startswith("النتيجة")
    assert plan.total_figures_in == plan.total_figures_out == 3


def test_the_numbered_picture_marks_the_control(tmp_path):
    from screenguide.pictures import BADGE, annotate

    shot = tmp_path / "s.png"
    Image.new("RGB", (1600, 900), "white").save(shot)
    out = annotate(shot, (700, 400, 120, 40), 3, tmp_path / "o.png")
    image = Image.open(out).convert("RGB")
    colours = set(image.getdata())
    assert BADGE in colours                       # رقم الخطوة مرسوم
    assert any(c[1] > c[0] + 40 and c[2] > c[0] + 40 for c in colours)  # إطار فيروزي


def test_write_guide_makes_word_html_and_an_infographic(tmp_path):
    from config.settings import AppConfig

    guide = _guide_with(tmp_path, "حفظ الملف", JOURNEY)
    config = AppConfig()
    outputs = write_guide(guide, config, formats=["html"], infographics=True)
    assert outputs.docx is not None and outputs.docx.is_file()
    assert outputs.procedures == 1 and outputs.steps == 4
    with zipfile.ZipFile(outputs.docx) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
        body = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))
        media = [n for n in archive.namelist() if n.startswith("word/media/")]
    assert "حفظ الملف" in body and "«Save As»" in body
    assert "دليل إجرائي مصوّر" in body
    assert len(media) >= 5                       # 4 خطوات + النتيجة (+ الشعار)
    html_page = next(p for p in outputs.others if p.suffix == ".html")
    text = html_page.read_text(encoding="utf-8")
    assert "الخطوات: 4" in text and 'id="vid"' not in text
    posters = [p for p in outputs.infographics if p.suffix == ".html"]
    assert len(posters) == 1 and "«Save&nbsp;As»" in posters[0].read_text(encoding="utf-8")
    assert (guide.folder / "plan.json").is_file()


def test_one_journey_one_poster_grouped_by_system(tmp_path):
    from screenguide.infographic import groups_of, poster_html

    noor = ScreenWindow(app="Google Chrome", title="نور", process="chrome")
    events = [click("الطلاب", "link", (10, 10, 80, 20), at=1000, window=noor),
              *JOURNEY[:2]]
    guide = _guide_with(tmp_path, "تصدير الدرجات", events)
    guide.systems["Google Chrome"] = "نظام نور"
    guide.poster_titles[guide.journeys()[0].id] = "تصدير درجات الطلاب"
    poster = poster_for(guide, guide.journeys()[0])
    assert poster.title == "تصدير درجات الطلاب"
    assert [g for g, _ in groups_of(poster.steps)] == ["نظام نور", "Microsoft Excel"]
    page = poster_html(poster)
    assert "أولاً: في «نظام نور»" in page and "ثانياً: في «Microsoft Excel»" in page
    assert all(s.picture for s in poster.steps)


def test_poster_png_is_drawn_with_qt(tmp_path):
    # ‏QtGui يحتاج مكتبات رسومية (libEGL) قد تغيب عن خادم اختبار بلا شاشة.
    pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    from screenguide.infographic import render_png

    _app = QApplication.instance() or QApplication([])
    guide = _guide_with(tmp_path, "حفظ الملف", JOURNEY)
    out = render_png(poster_for(guide, guide.journeys()[0]), tmp_path / "p.png")
    image = Image.open(out)
    assert image.width == 3200 and image.height > 1500


# ---------------------------------------------------------------- السياسة
def test_screen_guide_is_refused_where_it_cannot_work(monkeypatch):
    import screenguide

    monkeypatch.setattr(screenguide.sys, "platform", "linux")
    assert screenguide.screen_guide_supported() is False
    with pytest.raises(RuntimeError):
        screenguide.open_screen_recorder()


def test_an_administrator_can_switch_it_off(monkeypatch, tmp_path):
    import screenguide
    from config import policy as policy_module
    from config.settings import AppConfig

    monkeypatch.setattr(screenguide.sys, "platform", "win32")
    monkeypatch.setenv("MOEEN_SCREEN_GUIDE", "0")
    assert screenguide.screen_guide_supported() is False

    path = tmp_path / "policy.yaml"
    path.write_text("allow_screen_guide: false\n", encoding="utf-8")
    config = AppConfig()
    policy = policy_module.apply(config, policy_module.load(path))
    assert config.screen_guide.enabled is False
    assert "allow_screen_guide" in policy.locked


def test_recording_round_trips_through_json():
    step = RecordedStep(index=1, action=TYPE, label="Name", role="textbox", secret=True,
                        shot="shots/0001.png", box=(1.0, 2.0, 3.0, 4.0),
                        screen_before="excel/microsoft-excel", screen_after="excel/save-as",
                        arrived_at="Save As", arrived_kind="dialog", gesture=None,
                        app="Microsoft Excel", window="Microsoft Excel", at_seconds=1.5)
    raw = json.loads(json.dumps(Recording(title="t", steps=[step]).to_dict()))
    again = Recording.from_dict(raw)
    assert again.steps[0] == step


@pytest.mark.parametrize(("vk", "mods", "expected"), [
    (0x53, {"ctrl": True}, "Ctrl+S"),
    (0x74, {}, "F5"),
    (0x41, {"ctrl": True, "alt": True}, None),     # AltGr: كتابة لا اختصار
    (0x09, {"alt": True}, None),                   # Alt+Tab: تنقّل بين البرامج
    (0x41, {"shift": True}, None),                 # حرف كبير
    (0x2E, {"ctrl": True, "shift": True}, "Ctrl+Shift+Delete"),
    (0x79, {}, None),                              # F10 وحدها: إنهاء لا خطوة
    (0x79, {"ctrl": True, "shift": True}, None),   # Ctrl+Shift+F10
    (0x77, {"ctrl": True, "shift": True}, None),   # Ctrl+Shift+F8 تراجع
    (0x78, {}, None),                              # F9 إيقاف
    (0x79, {"shift": True}, "Shift+F10"),          # اختصار البرنامج نفسه
])
def test_shortcuts_are_named_as_a_reader_presses_them(vk, mods, expected):
    import sys

    if sys.platform != "win32":
        pytest.skip("windows_source يحمّل مكتبات ويندوز")
    from screenguide.windows_source import _shortcut

    flags = {"ctrl": False, "alt": False, "shift": False, "win": False, **mods}
    assert _shortcut(vk, **flags) == expected


# ------------------------------------------------------------ المهام السابقة
def test_a_guide_is_listed_with_the_previous_jobs(tmp_path):
    from config.settings import AppConfig
    from core.job_registry import list_jobs

    guide = _guide_with(tmp_path, "حفظ الملف", JOURNEY)
    write_guide(guide, AppConfig(), formats=[], infographics=False)
    jobs = list_jobs(tmp_path, include_guides=True)
    assert len(jobs) == 1
    job = jobs[0]
    assert job.is_guide and job.guide_title == "دليل Excel"
    assert job.name == "دليل: دليل Excel" and job.is_complete
    assert job.document is not None and job.document.suffix == ".docx"
    assert job.can_rebuild and not job.can_resume
    # الدمج وفهرس المقرّر والإحصاءات لا يرونه.
    assert list_jobs(tmp_path) == []


def test_guides_and_video_jobs_sort_together_without_crashing(tmp_path):
    """1.16.0: «كل المهام…» أغلق البرنامج — وقت المهمة بمنطقة (UTC) ووقت
    الدليل بلا منطقة، ومقارنتهما ``TypeError`` داخل الواجهة."""
    from datetime import datetime, timezone

    from config.settings import AppConfig
    from core.job_registry import list_jobs

    guide = _guide_with(tmp_path, "حفظ الملف", JOURNEY)
    write_guide(guide, AppConfig(), formats=[], infographics=False)
    for name, stamp in (("محاضرة", datetime.now(timezone.utc).isoformat()),
                        ("تالفة الوقت", None)):
        job = tmp_path / name
        job.mkdir()
        (job / "job_state.json").write_text(
            json.dumps({"status": "completed", "updated_at": stamp}), encoding="utf-8")
    jobs = list_jobs(tmp_path, include_guides=True)
    assert len(jobs) == 3
    assert jobs[-1].name == "تالفة الوقت"           # بلا وقت: الأقدم


def test_the_jobs_dialog_opens_with_guides_and_videos(tmp_path):
    pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)
    import os
    from datetime import datetime, timezone

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    from config.settings import AppConfig
    from ui.jobs_dialog import JobsDialog

    _app = QApplication.instance() or QApplication([])
    guide = _guide_with(tmp_path, "حفظ الملف", JOURNEY)
    write_guide(guide, AppConfig(), formats=[], infographics=False)
    job = tmp_path / "محاضرة"
    job.mkdir()
    (job / "job_state.json").write_text(json.dumps(
        {"status": "completed", "updated_at": datetime.now(timezone.utc).isoformat()}),
        encoding="utf-8")
    dialog = JobsDialog(tmp_path)
    assert dialog.table.rowCount() == 2
    assert dialog.selected() is not None


# ------------------------------------------------- مراجعة سجّلني المتنوعة
def test_secret_without_box_and_final_frame_are_fail_closed(tmp_path):
    secret = ScreenEvent(
        kind="type", at_ms=1000, frame=frame("red"), window=EXCEL,
        target=ScreenTarget(name="", role="textbox", secret=True))
    recording, _, folder = record(tmp_path, [secret])
    assert recording.steps[0].shot is None
    assert recording.final_shot is None
    assert recording.warnings
    assert "كلمة المرور" in prose.instructions(recording)[0]


def test_cap_and_repeat_shortcut_are_announced_not_silent(tmp_path):
    events = [click(f"زر {i}", "button", (10 + i * 90, 10, 80, 24), at=1000 + i * 1000)
              for i in range(4)]
    source = Playback(events)
    recording = ScreenGuideRecorder(max_steps=2, redactor=_clean_redactor()).record(
        source, title="سقف", folder=tmp_path / "cap", language="ar")
    assert len(recording.steps) == 2 and any("سقف" in w for w in recording.warnings)
    keys = [ScreenEvent(kind="shortcut", at_ms=1000 + i * 40, keys="Ctrl+S",
                        frame=frame(), window=EXCEL) for i in range(5)]
    recording2, _, _ = record(tmp_path / "b", keys)
    assert len(recording2.steps) == 1


def test_recorder_control_keys_never_become_steps(tmp_path):
    """B2: F10 مرتين لوّثتا الدليل خطوتين؛ مفاتيح المسجِّل لا خطوات."""
    events = [click("Eight", "button", (300, 200, 80, 60), at=1000)]
    for i, keys in enumerate(("F10", "Ctrl+Shift+F10", "F8", "Ctrl+Shift+F8",
                              "F9", "Ctrl+Shift+F9")):
        events.append(ScreenEvent(kind="shortcut", keys=keys,
                                  at_ms=2000 + i * 1000, frame=frame(),
                                  window=EXCEL))
    events.append(ScreenEvent(kind="shortcut", keys="Ctrl+S", at_ms=9000,
                              frame=frame(), window=EXCEL))
    recording, _, _ = record(tmp_path, events)
    assert [s.label for s in recording.steps] == ["Eight", "Ctrl+S"]


def test_foreign_window_mask_never_covers_the_click_target(tmp_path):
    """B2: قناع غريب غطّى زر Eight فراغًا؛ يُحفر حول الهدف ويبقى ظاهرًا."""
    event = click("Eight", "button", (300, 200, 80, 60), at=1000)
    event.frame = marked_frame()
    event.mask_boxes = ((0.0, 0.0, 800.0, 600.0),)
    recording, _, folder = record(tmp_path, [event])
    image = Image.open(folder / recording.steps[0].shot)
    assert image.getpixel((340, 230)) == (255, 255, 255)   # Eight ظاهر
    assert image.getpixel((20, 20)) == (255, 255, 255)     # العلامة مطليّة


def test_foreign_mask_cannot_empty_the_result_picture(tmp_path):
    """B2: صورة النتيجة شبه فارغة رمادية؛ قناع يغطي الشاشة يُتجاهل ويُعلن."""
    events = [
        click("Equals", "button", (300, 200, 80, 60), at=1000),
        ScreenEvent(kind="finish", frame=frame("lightgrey"), window=EXCEL,
                    mask_boxes=((0.0, 0.0, 800.0, 600.0),)),
    ]
    recording, _, folder = record(tmp_path, events)
    assert recording.final_shot
    image = Image.open(folder / recording.final_shot)
    assert image.getpixel((400, 100)) == (211, 211, 211)   # النتيجة ظاهرة
    assert any("قناع" in w for w in recording.warnings)


def test_moderate_foreign_mask_still_applies_around_result(tmp_path):
    events = [
        click("Equals", "button", (300, 200, 80, 60), at=1000),
        ScreenEvent(kind="finish", frame=marked_frame(), window=EXCEL,
                    mask_boxes=((0.0, 0.0, 800.0, 300.0),)),
    ]
    recording, _, folder = record(tmp_path, events)
    image = Image.open(folder / recording.final_shot)
    assert image.getpixel((340, 230)) == (255, 255, 255)   # موضع النتيجة
    assert image.getpixel((20, 20)) == (255, 255, 255)     # العلامة مطليّة
    assert image.getpixel((400, 500)) == (255, 255, 255)


def test_secret_box_masked_in_result_even_with_foreign_mask(tmp_path):
    field = (200, 200, 240, 24)
    events = [
        ScreenEvent(kind="click", at_ms=1000, point=(250, 210),
                    screen_point=(250, 210), frame=frame(), window=EXCEL,
                    target=ScreenTarget(name="Password", role="textbox",
                                        box=field, secret=True, editable=True)),
        ScreenEvent(kind="finish", frame=marked_frame(), window=EXCEL,
                    mask_boxes=((0.0, 0.0, 100.0, 100.0),)),
    ]
    recording, _, folder = record(tmp_path, events)
    image = Image.open(folder / recording.final_shot)
    assert image.getpixel((210, 210)) == (32, 32, 32)      # السرّي داكن
    assert image.getpixel((20, 20)) == (255, 255, 255)     # والغريب مطليّ


def test_typing_after_tab_and_paste_and_button_space(tmp_path):
    events = [
        click("First name", "textbox", (100, 100, 200, 24), at=1000),
        ScreenEvent(kind="type", at_ms=2000, frame=frame(), window=EXCEL,
                    point=(100, 200),
                    target=ScreenTarget(name="", role="textbox")),
        click("Last name", "textbox", (100, 200, 200, 24), at=3000),
        ScreenEvent(kind="shortcut", at_ms=3500, keys="Ctrl+V", frame=frame(),
                    window=EXCEL,
                    target=ScreenTarget(name="Last name", role="textbox")),
        # مسافة على زر: المصدر يسمّيها Space (بلا محتوى) فهي تفعيل
        # لا كتابة — كتابة بلا حقل كحاسبة T-61 خطوة إدخال لا نقرة.
        ScreenEvent(kind="type", keys="Space", at_ms=5000, frame=frame(),
                    window=EXCEL,
                    target=ScreenTarget(name="Save", role="button")),
    ]
    recording, _, _ = record(tmp_path, events)
    assert [s.action for s in recording.steps] == ["click", "type", "type", "click"]
    assert recording.steps[2].label == "Last name"


def test_double_click_checkbox_and_other_window_do_not_merge(tmp_path):
    events = [
        click("تفعيل", "checkbox", (100, 100, 20, 20), at=1000, checked=False),
        click("تفعيل", "checkbox", (100, 100, 20, 20), at=1200, checked=True),
        click("Report", "option", (200, 100, 64, 64), at=3000),
        click("Other", "option", (200, 100, 64, 64), at=3200, window=SAVE_AS),
    ]
    recording, _, _ = record(tmp_path, events)
    assert len(recording.steps) == 4
    assert all(s.gesture != "double" for s in recording.steps)


def test_switch_and_undo_do_not_falsely_attribute_arrival(tmp_path):
    events = [
        click("Save", "button", (100, 100, 80, 24), at=1000),
        ScreenEvent(kind="switch"),
        click("Open", "button", (100, 100, 80, 24), at=3000, window=SAVE_AS),
        ScreenEvent(kind="undo"),
    ]
    recording, _, _ = record(tmp_path, events, final=SAVE_AS)
    assert len(recording.steps) == 1
    assert recording.steps[0].arrived_at is None


def test_model_and_guide_reject_traversal_and_corruption(tmp_path):
    with pytest.raises(ValueError):
        RecordedStep.from_dict({"index": 1, "shot": "../../etc/passwd"})
    with pytest.raises(ValueError):
        Recording.from_dict({"schema_version": "99.0", "steps": []})
    guide = Guide.open(tmp_path, "دليل: نور")
    other = Guide.open(tmp_path, "دليل نور")
    assert guide.folder != other.folder
    from screenguide.guide import safe_name
    assert safe_name("CON") != "CON" and safe_name("PRN.txt").split(".")[0] != "PRN"
    bad = Guide.open(tmp_path, "تالف")
    bad.folder.mkdir(parents=True, exist_ok=True)
    (bad.folder / "guide.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(ValueError):
        Guide.open(tmp_path, "تالف")


def test_deleted_first_last_and_stale_outputs(tmp_path):
    from config.settings import AppConfig
    guide = _guide_with(tmp_path, "حفظ الملف", JOURNEY)
    outputs = write_guide(guide, AppConfig(), formats=["bogus"], infographics=False)
    assert outputs.docx and outputs.docx.is_file()
    journey = guide.journeys()[0]
    guide.edit(journey.id, journey.recording.steps[0].index).deleted = True
    guide.edit(journey.id, journey.recording.steps[-1].index).deleted = True
    guide.save()
    plan, _ = build_plan(guide, tmp_path / "imgs")
    texts = [b.text for s in plan.sections for b in s.blocks if b.text]
    assert not any("ابدأ من" in t for t in texts)
    for step in journey.recording.steps:
        guide.edit(journey.id, step.index).deleted = True
    guide.save()
    write_guide(guide, AppConfig(), formats=[], infographics=False)
    assert not list(guide.folder.glob("*.docx"))


def test_entitlements_screen_guide_free_and_education():
    from licensing.entitlements import resolve
    assert resolve("free")["screen_guide"] is True
    # D-202 (2026-12-26): «سجّلني» مفتوحة في الذكاء (99)؛ الأساسية
    # (70) وحدها المدفوعة المقفولة، وعقد موقّع لا يوسّعها.
    ent = resolve("solo", {"entitlements": {"screen_guide": True,
                                            "screen_guide_trial_uses": 3}})
    assert ent["screen_guide"] is False
    assert ent["screen_guide_trial_uses"] == 0
    assert resolve("managed")["screen_guide"] is True
    assert resolve("education")["screen_guide"] is True
