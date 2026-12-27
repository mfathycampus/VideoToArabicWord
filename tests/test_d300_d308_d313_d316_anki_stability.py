"""D-300/D-308/D-313/D-316 — بطاقات Anki وحارس التحديث وانهيار الإغلاق.

الأدلة حية على v1.30.30 (جهاز البيت والجهاز الثالث): 3 بطاقات من
6 مفاهيم ووجهان مصطلح مفرد وSourceTime ساقط وDefault بلا وسم
ومحلي صفر بطاقات وتكرار مضمون وYes/No؛ تحديث أثناء معالجة انهار
وفقد المهمة؛ إغلاق عادي انهار وتنبيهات بأكواد صيغ إنجليزية.
"""
import csv
import io
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from ai.providers import LLMProvider, ProviderInfo
from ai.study_builder import StudyBuilder, StudyConfig, build_without_model
from ai.study_verify import question_front, verify
from config.schemas import (
    AudioSegment,
    DocumentPlan,
    DocumentSection,
    Flashcard,
    StudyPack,
    TranscriptionResult,
    VideoMetadata,
)
from utils.format_labels import FORMAT_LABELS_AR, format_label

CONCEPTS = [
    "صندوق الطوارئ", "قاعدة الميزانية", "التنويع", "الفائدة المركبة",
    "التضخم", "السيولة",
]


def _transcript() -> TranscriptionResult:
    segments = [
        AudioSegment(
            id=i + 1, start=float(i * 15), end=float(i * 15 + 14),
            text_raw=f"{term} مفهوم مهم في الدرس وشرحه واضح هنا",
            text_clean=f"{term} مفهوم مهم في الدرس وشرحه واضح هنا")
        for i, term in enumerate(CONCEPTS)]
    body = " ".join(s.text_clean for s in segments)
    return TranscriptionResult(language="ar", full_text_raw=body,
                               full_text_clean=body, segments=segments)


def _plan() -> DocumentPlan:
    return DocumentPlan(
        title="درس المال الشخصي",
        sections=[DocumentSection(title="المفاهيم", start_timestamp=0.0)])


class _Provider(LLMProvider):
    info = ProviderInfo(name="fake", label_ar="وهمي", is_local=True,
                        privacy_note="")

    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    def is_available(self):
        return True

    def complete(self, system_prompt, user_prompt, max_tokens=2048,
                 timeout=180):
        self.prompts.append((system_prompt, user_prompt))
        return json.dumps(self.reply, ensure_ascii=False)


# ---------------------------------------------------------------- بطاقات
def test_question_front_turns_a_bare_term_into_a_question():
    assert question_front("التنويع") == "ما المقصود بـ«التنويع»؟"
    assert question_front("قاعدة 50-30-20") == \
        "ما المقصود بـ«قاعدة 50-30-20»؟"
    assert question_front("كم شهرًا يغطي صندوق الطوارئ؟") == \
        "كم شهرًا يغطي صندوق الطوارئ؟"


def test_card_per_defined_concept_not_three_of_six():
    """النموذج عرّف ستة مفاهيم وكتب ثلاث بطاقات — تكتمل من المسرد."""
    reply = {
        "objectives": [], "questions": [],
        "glossary": [{"term": term, "definition": f"شرح {term} في الدرس",
                      "s": [i + 1]} for i, term in enumerate(CONCEPTS)],
        "flashcards": [
            {"front": "صندوق الطوارئ - كم شهرًا يُنصح أن يغطي؟",
             "back": "من ثلاثة إلى ستة أشهر", "s": [1]},
            {"front": "قاعدة الميزانية", "back": "تقسيم الدخل", "s": [2]},
            {"front": "التنويع", "back": "توزيع المخاطر", "s": [3]},
        ],
    }
    provider = _Provider(reply)
    pack = StudyBuilder(provider, StudyConfig(batch_chars=100_000)).build(
        _plan(), _transcript())
    assert len(pack.flashcards) == 6
    assert all(card.front.endswith("؟") for card in pack.flashcards)
    assert all(card.source_start is not None for card in pack.flashcards)
    system, user = provider.prompts[0]
    assert "بطاقة واحدة لكل مفهوم" in system
    assert "لكل مفهوم أو مصطلح رئيسي" in user
    assert "8 بطاقات" in user


def test_near_duplicate_same_answer_dropped_legitimate_kept():
    pack = StudyPack(flashcards=[
        Flashcard(front="ما أول خطوة في فتح صفحة الإعدادات؟",
                  back="فتح صفحة الإعدادات من القائمة الرئيسية",
                  segment_ids=[1]),
        Flashcard(front="ما الخطوة الأولى لفتح الإعدادات؟",
                  back="فتح صفحة الإعدادات من القائمة الرئيسية",
                  segment_ids=[1]),
        Flashcard(front="أين يقع برج إيفل؟", back="باريس", segment_ids=[2]),
        Flashcard(front="ما عاصمة فرنسا؟", back="باريس", segment_ids=[2]),
    ])
    result = verify(pack, _transcript())
    fronts = [c.front for c in result.flashcards]
    assert len(fronts) == 3
    assert any("شبه مكرّرة" in reason for reason in result.dropped)


def test_local_without_model_generates_cards_with_source_time():
    pack = build_without_model(_plan(), _transcript())
    assert pack.flashcards, "المحلي بلا نموذج لا يخرج صفر بطاقات"
    assert all(c.front.endswith("؟") for c in pack.flashcards)
    assert all(c.source_start is not None for c in pack.flashcards)
    assert all(c.back for c in pack.flashcards)


def test_anki_export_deck_tag_source_time_and_dedup(tmp_path):
    from config.settings import DocumentConfig
    from document.exporters import ExportContext
    from document.exporters.study_export import export_flashcards

    pack = StudyPack(title="درس المال الشخصي", flashcards=[
        Flashcard(front="التنويع", back="توزيع المخاطر",
                  segment_ids=[3], source_start=30.0, source_end=44.0),
        Flashcard(front="ما أول خطوة في فتح صفحة الإعدادات؟",
                  back="فتح صفحة الإعدادات من القائمة الرئيسية",
                  segment_ids=[1], source_start=0.0),
        Flashcard(front="ما الخطوة الأولى لفتح الإعدادات؟",
                  back="فتح صفحة الإعدادات من القائمة الرئيسية",
                  segment_ids=[1], source_start=0.0),
    ])
    ctx = ExportContext(
        plan=_plan(),
        metadata=VideoMetadata(
            filename="lesson.mp4", path=tmp_path / "lesson.mp4",
            duration_seconds=90.0, width=1280, height=720, fps=30.0,
            codec="h264", has_audio=True, has_video=True),
        images_dir=tmp_path, base_path=tmp_path / "درس.docx",
        document_config=DocumentConfig(), options={"study_pack": pack})
    path = export_flashcards(ctx)
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    assert "#deck:معين::درس المال الشخصي" in lines
    assert "#tags column:3" in lines and "#deck column:4" in lines
    assert "#columns:Front,Back,Tags,Deck" in lines
    rows = list(csv.reader(io.StringIO(
        "\n".join(line for line in lines if not line.startswith("#")))))
    assert len(rows) == 2, "التكرار القريب يُحذف عند التصدير أيضًا"
    front, back, tags, deck = rows[0]
    assert front == "ما المقصود بـ«التنويع»؟"
    assert "وقت المصدر في التسجيل: 00:00:30" in back
    assert "معين::درس_المال_الشخصي" in tags
    assert "معين::وقت-المصدر-00-00-30" in tags
    assert deck == "معين::درس المال الشخصي"


# ------------------------------------------------------- أكواد الصيغ/Yes-No
def test_format_labels_are_arabic_for_every_announced_format():
    for code in ("chapters", "txt", "md", "study", "flashcards",
                 "html", "pdf", "pptx", "infographic", "scorm",
                 "srt", "vtt"):
        label = format_label(code)
        assert label == FORMAT_LABELS_AR[code]
        assert label != code.upper()


def test_no_english_standard_buttons_left_in_ui():
    ui = Path(__file__).resolve().parents[1] / "ui"
    offenders = []
    for path in ui.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        for needle in ("QMessageBox.question(", "QMessageBox.information(",
                       "QMessageBox.warning(", "QMessageBox.critical(",
                       "StandardButton.Yes", "StandardButton.No"):
            if needle in source:
                offenders.append(f"{path.name}:{needle}")
    assert offenders == []


# ------------------------------------------------------------------- واجهة
try:
    from PyQt6.QtCore import QThread
    from PyQt6.QtWidgets import QApplication, QMessageBox
    HAS_QT = True
except Exception:                                      # noqa: BLE001
    # مكتبات Qt النظامية غائبة محليًّا (libEGL) — CI يشغّلها؛
    # اختبارات البطاقات أعلاه لا تحتاجها فلا تسقط معها.
    HAS_QT = False

from config.settings import AppConfig  # noqa: E402


@pytest.fixture(scope="module")
def app():
    if not HAS_QT:
        pytest.skip("PyQt6 system libraries unavailable")
    return QApplication.instance() or QApplication([])


def _window(app):
    from ui.main_window import MainWindow
    return MainWindow(AppConfig())


class _FakeThread:
    def __init__(self, running=True):
        self._running = running

    def isRunning(self):
        return self._running

    def quit(self):
        self._running = False


class _DeletedThread:
    def isRunning(self):
        raise RuntimeError("wrapped C/C++ object has been deleted")


def test_update_install_blocked_and_deferred_while_processing(
        app, monkeypatch):
    window = _window(app)
    try:
        launched = []
        monkeypatch.setattr("utils.updater.launch_installer",
                            lambda installer: launched.append(installer))
        monkeypatch.setattr("utils.updater.record_attempt",
                            lambda *a: None)
        window.thread = _FakeThread(running=True)
        window._processing = True
        assert window._processing_active()

        class _Result:
            latest = "1.30.31"
            current = "1.30.30"

        # تنزيل اكتمل أثناء معالجة: لا مثبِّت فوقها، يُحفظ لما بعدها.
        window._on_auto_update_ready(_Result(), Path("setup.exe"))
        assert launched == []
        assert window._pending_update_install is not None
        assert "بعد اكتمال المعالجة" in window.update_status.text()
        # «تثبيت الآن» يدويًا أثناءها ممنوع أيضًا بلا خيط تنزيل.
        window._auto_update_check(download_check=_Result())
        assert window._update_thread is None
        assert "مؤجل" in window.update_status.text()
        # اكتملت المعالجة: يُثبَّت المحفوظ.
        window.thread = None
        window._processing = False
        window._maybe_launch_pending_update()
        assert launched == [Path("setup.exe")]
        assert window._pending_update_install is None
    finally:
        window.thread = None
        window._processing = False
        window._pending_update_install = None
        window.close()


def test_manual_update_dialog_disables_install_while_processing(
        app, monkeypatch):
    window = _window(app)
    try:
        seen = {}

        def fake_exec(box):
            seen["buttons"] = {b.text(): b.isEnabled()
                               for b in box.buttons()}
            seen["info"] = box.informativeText()
            next(b for b in box.buttons() if b.text() == "لاحقًا").click()
            return 0

        monkeypatch.setattr(QMessageBox, "exec", fake_exec)
        window.thread = _FakeThread(running=True)
        window._processing = True

        class _Result:
            error = ""
            available = True
            installer_url = "https://example.invalid/setup.exe"
            latest = "1.30.31"
            current = "1.30.30"

        window._on_manual_update_checked(_Result())
        assert seen["buttons"]["تثبيت الآن"] is False
        assert "معالجة جارية" in seen["info"]
    finally:
        window.thread = None
        window._processing = False
        window.close()


def test_close_survives_deleted_thread_and_finds_child_threads(app):
    window = _window(app)
    try:
        child = QThread(window)          # خيط ابن غير مسجّل في القائمة
        known = {id(t) for t, _ in window._known_threads()}
        assert id(child) in known
        # خيط أنهى وحُذف غلافه أثناء انتظار الإغلاق: لا انهيار.
        window._shutting_down = True
        window._shutdown_threads = [_DeletedThread()]
        window._shutdown_ticks = 0
        window._poll_shutdown()
        assert window._shutdown_complete is True
    finally:
        window._shutting_down = False
        window.close()


def test_local_study_unavailable_detected_before_start(app, monkeypatch):
    window = _window(app)
    try:
        window.config.study.enabled = True
        window.config.study.provider = "ollama"
        window.config.document.export_formats = ["flashcards"]
        window.config.rewrite.enabled = False

        class _Local:
            class info:
                is_local = True

            def is_available(self):
                return False

        monkeypatch.setattr("ai.providers.provider_from_settings",
                            lambda settings: _Local())
        assert window._local_study_unavailable() is True
        # تحذير قبل البدء: «لا» تلغي البدء.
        monkeypatch.setattr("ui.main_window.arabic_question",
                            lambda *a, **k: False)
        assert window._confirm_egress() is False
    finally:
        window.close()
