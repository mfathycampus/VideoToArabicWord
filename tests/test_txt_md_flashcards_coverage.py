"""قرار محمد 2026-12-25: TXT/Markdown صيغتان عاديتان، وبطاقات
بمعاينة موزّعة تشمل الاجتماع كله بنفس سقف النداءات تقريبًا.

قبل الإصلاح: مخرج اجتماع 85:33 على v1.30.10 صفر ``.md`` وTXT
الوحيد ``chapters.txt``، والبطاقات العشرون حتى 00:31:29 فقط مع
5 انعكاسات زمنية — لأن الحلقة تمشي من الأول وتتوقّف عند سقف
الأسئلة. هذه الاختبارات تحاكي الاجتماع الطويل بمزوّد وهمي:
لا نداء مدفوع، وعدد النداءات نفسه يُقاس ويُثبَّت.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai.providers import LLMProvider, ProviderInfo
from ai.study_builder import StudyBuilder, StudyConfig
from config.schemas import (
    AudioSegment,
    DocumentPlan,
    DocumentSection,
    Flashcard,
    StudyPack,
    TranscriptionResult,
    VideoMetadata,
)
from config.settings import DocumentConfig
from document.exporters import ExportContext, available_formats, write_exports
from licensing.entitlements import ALL_EXPORTS, can_export, resolve


# ---------------------------------------------------------------------
# تجهيزات
# ---------------------------------------------------------------------
def _transcript() -> TranscriptionResult:
    segments = [
        AudioSegment(id=1, start=0.0, end=30.0, speaker="المدير",
                     text_raw="نبدأ الاجتماع بمراجعة خطة الربع الأول كاملة",
                     text_clean="نبدأ الاجتماع بمراجعة خطة الربع الأول كاملة"),
        AudioSegment(id=2, start=1800.0, end=1830.0, speaker="المحاسب",
                     text_raw="في المنتصف نعرض أرقام المبيعات والتكاليف بالتفصيل",
                     text_clean="في المنتصف نعرض أرقام المبيعات والتكاليف بالتفصيل"),
        AudioSegment(id=3, start=5100.0, end=5130.0, speaker="المدير",
                     text_raw="ونختم بقرارات التوظيف ومواعيد التسليم النهائية",
                     text_clean="ونختم بقرارات التوظيف ومواعيد التسليم النهائية"),
    ]
    body = " ".join(s.text_clean for s in segments)
    return TranscriptionResult(language="ar", full_text_raw=body,
                               full_text_clean=body, segments=segments)


def _ctx(tmp_path: Path) -> ExportContext:
    images = tmp_path / "keyframes"
    images.mkdir(exist_ok=True)
    plan = DocumentPlan(
        title="اجتماع الربع الأول",
        sections=[DocumentSection(title=f"القسم {i}",
                                  start_timestamp=float(i * 1800))
                  for i in range(3)])
    metadata = VideoMetadata(
        filename="meeting.mp4", path=tmp_path / "meeting.mp4",
        duration_seconds=5133.0, width=1920, height=1080, fps=30.0,
        codec="h264", has_audio=True, has_video=True)
    return ExportContext(
        plan=plan, metadata=metadata, images_dir=images,
        base_path=tmp_path / "meeting.docx", transcript=_transcript(),
        document_config=DocumentConfig())


# ---------------------------------------------------------------------
# TXT / Markdown في المسار العادي
# ---------------------------------------------------------------------
def test_txt_and_md_are_registered_normal_formats():
    assert {"txt", "md"} <= set(available_formats())


def test_txt_and_md_export_full_transcript_from_normal_path(tmp_path):
    written = write_exports(_ctx(tmp_path), ["txt", "md", "chapters"])
    names = {p.name for p in written}
    assert {"meeting.txt", "meeting.md", "meeting.chapters.txt"} <= names

    txt = (tmp_path / "meeting.txt").read_text(encoding="utf-8")
    # تفريغ كامل: بداية ووسط ونهاية، بمتحدّثين وتوقيتات — لا فصول فقط
    for marker in ("خطة الربع الأول", "أرقام المبيعات",
                   "قرارات التوظيف", "المدير:", "المحاسب:"):
        assert marker in txt
    assert "[00:00:00]" in txt and "01:25:00" in txt

    md = (tmp_path / "meeting.md").read_text(encoding="utf-8")
    assert md.startswith("# اجتماع الربع الأول")
    for marker in ("خطة الربع الأول", "أرقام المبيعات", "قرارات التوظيف"):
        assert marker in md
    assert "## 01:25:00" in md

    chapters = (tmp_path / "meeting.chapters.txt").read_text(
        encoding="utf-8")
    assert "قرارات التوظيف" not in chapters  # الفصول تبقى فصولًا وحدها


def test_txt_md_in_every_plan_and_all_formats_selection(tmp_path,
                                                         monkeypatch):
    # الصلاحيات: المجانية المفتوحة بسقفها والأساسية والتعليمية كلها
    # تشمل الصيغتين كبقية الصيغ.
    for tier in ("free", "solo", "managed", "education"):
        ent = resolve(tier)
        assert can_export(ent, "txt") and can_export(ent, "md"), tier

    # اختيار «كل الصيغ» في باقة مقفلة عن التعليمية: txt/md تخرجان
    # البطاقات وعد الأساسية فتخرج؛ SCORM/المذاكرة وحدهما مقفلتان.
    ent = resolve("solo")
    monkeypatch.setattr("licensing.app_gate.export_allowed",
                        lambda fmt: can_export(ent, fmt))
    unavailable: dict = {}
    formats = [f for f in ALL_EXPORTS
               if f not in ("docx", "srt", "vtt")]
    written = write_exports(_ctx(tmp_path), formats,
                            unavailable=unavailable)
    names = {p.name for p in written}
    assert {"meeting.txt", "meeting.md"} <= names
    assert {"scorm", "study"} <= set(unavailable)
    assert "flashcards" not in unavailable


def test_txt_md_direct_exporter_respects_plan_gate(tmp_path, monkeypatch):
    from document.exporters.transcript_text_export import export_md, export_txt

    monkeypatch.setattr("licensing.app_gate.export_allowed",
                        lambda fmt: False)
    assert export_txt(_ctx(tmp_path)) is None
    assert export_md(_ctx(tmp_path)) is None
    assert not (tmp_path / "meeting.txt").exists()
    assert not (tmp_path / "meeting.md").exists()


def test_ui_offers_txt_and_md_where_exports_are_chosen():
    import pytest

    try:
        from ui.main_window import MainWindow
    except ImportError as exc:  # مكتبات Qt النظامية غائبة محليًّا
        pytest.skip(f"واجهة Qt غير قابلة للاستيراد هنا: {exc}")

    keys = [key for key, _label, _tip in MainWindow.EXPORT_CHOICES]
    assert "txt" in keys and "md" in keys


def test_srt_vtt_unchanged_alongside_txt_md(tmp_path):
    from document.subtitles import write_subtitles

    write_exports(_ctx(tmp_path), ["txt", "md"])
    written = write_subtitles(_transcript(), tmp_path / "meeting.docx",
                              ("srt", "vtt"))
    assert {p.suffix for p in written} == {".srt", ".vtt"}
    srt = (tmp_path / "meeting.srt").read_text(encoding="utf-8")
    assert "الربع" in srt and "التوظيف" in srt


# ---------------------------------------------------------------------
# البطاقات: معاينة موزّعة على كامل الاجتماع
# ---------------------------------------------------------------------
class _EchoProvider(LLMProvider):
    """يردّ من أول مقطع في الدفعة: 3 أسئلة و3 بطاقات كما يُطلب منه."""

    info = ProviderInfo(name="fake", label_ar="وهمي", is_local=True,
                        privacy_note="")

    def __init__(self, questions_per_call: int = 3):
        self.calls = 0
        self.questions_per_call = questions_per_call

    def is_available(self) -> bool:
        return True

    def complete(self, system_prompt, user_prompt, max_tokens=2048,
                 timeout=180) -> str:
        self.calls += 1
        ids = [int(m) for m in re.findall(r"\[(\d+)\]", user_prompt)]
        first = ids[0] if ids else 1
        reply = {
            "objectives": [{"text": f"يشرح مفهوم المقطع {first} شرحًا وافيًا",
                            "s": [first]}],
            "glossary": [],
            "questions": [
                {"kind": "short",
                 "q": f"ما مفهوم المقطع {first} رقم {n} في الاجتماع؟",
                 "answer": f"مفهوم{first}", "s": [first]}
                for n in range(self.questions_per_call)],
            "flashcards": [
                {"front": f"بطاقة المقطع {first} رقم {n}",
                 "back": f"شرح مفهوم{first} رقم {n}", "s": [first]}
                for n in range(3)],
        }
        return json.dumps(reply, ensure_ascii=False)


def _long_meeting(minutes: int = 85) -> TranscriptionResult:
    """اجتماع محاكى: مقطع كل دقيقة، نصّه يملأ دفعات كثيرة."""
    segments = []
    for i in range(minutes):
        text = (f"مفهوم{i + 1} " + "شرح تفصيلي للمفهوم وتطبيقاته العملية "
                * 18).strip()
        segments.append(AudioSegment(
            id=i + 1, start=float(i * 60), end=float(i * 60 + 55),
            text_raw=text, text_clean=text))
    body = " ".join(s.text_clean for s in segments)
    return TranscriptionResult(language="ar", full_text_raw=body,
                               full_text_clean=body, segments=segments)


def _plan() -> DocumentPlan:
    return DocumentPlan(title="اجتماع طويل",
                        sections=[DocumentSection(title="القسم")])


def test_long_meeting_flashcards_cover_last_third_same_calls():
    provider = _EchoProvider()
    pack = StudyBuilder(provider, StudyConfig()).build(
        _plan(), _long_meeting(85))

    # نفس سقف النداءات كما قبل: سقف 20 سؤالًا ÷ 3 في الدفعة = 7 دفعات
    assert provider.calls == 7
    assert len(pack.questions) == 20
    assert pack.flashcards

    starts = [c.source_start for c in pack.flashcards]
    assert starts == sorted(starts)          # صفر انعكاس زمني
    duration = 85 * 60.0
    assert min(starts) < duration / 3        # البداية
    assert any(duration / 3 <= s < 2 * duration / 3 for s in starts)
    assert max(starts) >= 2 * duration / 3   # الثلث الأخير مغطّى
    q_starts = [q.source_start for q in pack.questions]
    assert q_starts == sorted(q_starts)
    assert max(q_starts) >= 2 * duration / 3


def test_short_meeting_all_batches_still_processed():
    provider = _EchoProvider()
    pack = StudyBuilder(provider, StudyConfig()).build(
        _plan(), _long_meeting(3))
    assert provider.calls == 1               # دفعة واحدة كما كان
    assert len(pack.flashcards) == 3
    assert [c.source_start for c in pack.flashcards] == [0.0, 0.0, 0.0]


def test_under_delivering_model_still_fills_to_cap():
    # نموذج يردّ بسؤال واحد في الدفعة: تُستكمل دفعات حتى السقف
    # كما كان قبل المعاينة، فلا تنكمش الحزمة.
    provider = _EchoProvider(questions_per_call=1)
    pack = StudyBuilder(provider, StudyConfig()).build(
        _plan(), _long_meeting(85))
    assert len(pack.questions) == 20
    assert provider.calls == 20
    starts = [c.source_start for c in pack.flashcards]
    assert starts == sorted(starts)
    assert max(starts) >= 2 * 85 * 60.0 / 3


def test_flashcards_sorted_and_near_duplicates_dropped():
    from ai.study_verify import verify

    transcript = _long_meeting(10)
    pack = StudyPack(flashcards=[
        Flashcard(front="ما تعريف بروتوكول الشبكة الموثوق؟",
                  back="بروتوكول يضمن الوصول", segment_ids=[9]),
        Flashcard(front="ما تعريف بروتوكول الشبكة الموثوق تمامًا؟",
                  back="بروتوكول يضمن الوصول", segment_ids=[9]),
        Flashcard(front="ما تعريف بروتوكول الشبكة السريع؟",
                  back="بروتوكول بلا ضمان", segment_ids=[2]),
    ])
    result = verify(pack, transcript)
    assert [c.source_start for c in result.flashcards] == [60.0, 480.0]
    assert any("شبه مكرّرة" in reason for reason in result.dropped)
