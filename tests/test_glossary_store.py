"""قواميس المواد — ``core/glossary_store`` (المرحلة 3، البند 2)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import glossary_store as gs


@pytest.fixture
def store(tmp_path):
    s = gs.GlossaryStore(tmp_path / "glossaries.json")
    s.create("تدريب PowerSchool")
    return s


# ── القاموس ──────────────────────────────────────────────────────────
def test_terms_are_stored_with_their_source_and_survive_reload(store, tmp_path):
    result = store.add("تدريب PowerSchool", ["PowerSchool، Gradebook"], source="user")
    assert result.added == ["PowerSchool", "Gradebook"]
    reloaded = gs.GlossaryStore(tmp_path / "glossaries.json")
    terms = reloaded.terms("تدريب PowerSchool")
    assert [(t.text, t.source) for t in terms] == [("PowerSchool", "user"),
                                                   ("Gradebook", "user")]
    assert reloaded.hotwords("تدريب PowerSchool") == "PowerSchool، Gradebook"


def test_person_names_emails_and_sentences_are_refused_with_a_reason(store):
    result = store.add("تدريب PowerSchool",
                       ["Sara Alharbi", "noura@school.example", "x" * 70, "Attendance"],
                       source="screen")
    assert result.added == ["Attendance"]
    reasons = dict(result.rejected)
    assert "اسم شخص" in reasons["Sara Alharbi"]
    assert reasons["noura@school.example"] == "بريد إلكتروني"
    assert "جملة" in reasons["x" * 70]


def test_duplicates_ignore_case(store):
    store.add("تدريب PowerSchool", ["PowerSchool"])
    result = store.add("تدريب PowerSchool", ["powerschool"])
    assert result.added == [] and result.rejected == [("powerschool", "موجود في القاموس")]


def test_undo_reverses_the_last_add_then_the_last_remove(store):
    store.add("تدريب PowerSchool", ["A1 Term", "Gradebook"])
    store.add("تدريب PowerSchool", ["Schoology"])
    assert store.undo("تدريب PowerSchool") == "أُلغيت إضافة 1 مصطلحًا"
    assert [t.text for t in store.terms("تدريب PowerSchool")] == ["A1 Term", "Gradebook"]
    store.remove("تدريب PowerSchool", ["gradebook"])
    assert [t.text for t in store.terms("تدريب PowerSchool")] == ["A1 Term"]
    assert "أُعيد 1" in store.undo("تدريب PowerSchool")
    assert {t.text for t in store.terms("تدريب PowerSchool")} == {"A1 Term", "Gradebook"}
    store.undo("تدريب PowerSchool")
    assert store.undo("تدريب PowerSchool") is None


def test_glossaries_are_independent(store):
    store.create("رياضيات ٣")
    store.add("رياضيات ٣", ["GeoGebra"])
    store.add("تدريب PowerSchool", ["Gradebook"])
    assert store.hotwords("رياضيات ٣") == "GeoGebra"
    assert store.names() == ["تدريب PowerSchool", "رياضيات ٣"]


def test_names_and_errors(store):
    with pytest.raises(gs.GlossaryError):
        store.create("تدريب PowerSchool")
    with pytest.raises(gs.GlossaryError):
        store.create("   ")
    with pytest.raises(gs.GlossaryError):
        store.terms("غير موجود")
    store.delete("تدريب PowerSchool")
    assert store.names() == []


def test_a_corrupt_store_is_reported_not_overwritten(tmp_path):
    path = tmp_path / "glossaries.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(gs.GlossaryError):
        gs.GlossaryStore(path)
    assert path.read_text(encoding="utf-8") == "{not json"


def test_merge_keeps_order_and_drops_duplicates():
    assert gs.merge("PowerSchool، Gradebook", "gradebook, Attendance", "") == \
        "PowerSchool، Gradebook، Attendance"


# ── الاقتراحات ───────────────────────────────────────────────────────
def test_correction_terms_are_the_latin_phrases_the_teacher_introduced():
    assert gs.correction_terms("نفتح باور سكول", "نفتح PowerSchool") == ["PowerSchool"]
    assert gs.correction_terms("افتح Gradebook", "افتح Gradebook الآن") == []
    assert gs.correction_terms("الصفحة", "صفحة Assign Course Staff.") == [
        "Assign Course Staff"]


def test_candidates_combine_screen_and_corrections_without_known_terms(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    gs.save_screen_candidates(job_dir, [("Gradebook", 4), ("Sara Alharbi", 2),
                                        ("PowerSchool", 1), ("Attendance", 3)])
    (job_dir / "transcript_edits").mkdir()
    (job_dir / "transcript_edits" / "history.jsonl").write_text(
        json.dumps({"segment": 2, "before": "نفتح باور سكول", "after": "نفتح PowerSchool"},
                   ensure_ascii=False) + "\n", encoding="utf-8")

    candidates = gs.candidates_for_job(job_dir, existing=["attendance"])
    by_text = {c.text: c for c in candidates}
    assert "Attendance" not in by_text                        # موجود في القاموس
    assert by_text["PowerSchool"].source == "correction"       # التصحيح يغلب الشاشة
    assert by_text["Gradebook"].source == "screen" and by_text["Gradebook"].count == 4
    # تدقيق اليوم 2: اسم الشخص لا يُحفظ مرشّحًا أصلًا — لا في القائمة
    # ولا في ملف المرشّحات على القرص.
    assert "Sara Alharbi" not in by_text
    assert "Sara" not in (job_dir / gs.CANDIDATES_FILE).read_text(
        encoding="utf-8")
    assert candidates[0].text == "PowerSchool"


def test_a_job_without_suggestions_has_none(tmp_path):
    assert gs.candidates_for_job(tmp_path) == []


# ── داخل خطّ المعالجة ────────────────────────────────────────────────
class _Host:
    """أقلّ ما يلزم لـ ``_autofill_screen_glossary`` مع قاموس مادة."""

    from core.pipeline_media import MediaStagesMixin
    _autofill_screen_glossary = MediaStagesMixin._autofill_screen_glossary

    def __init__(self, config, subject=""):
        self.config = config
        self.ffmpeg = None
        self._subject_glossary = subject
        self._autofilled_glossary = None


def _scan(host, monkeypatch, terms):
    import video.screen_terms as screen_terms

    monkeypatch.setattr(screen_terms, "scan_video",
                        lambda *a, **k: [(t, 1) for t in terms])
    host._autofill_screen_glossary(Path("v.mkv"), SimpleNamespace(
        has_video=True, duration_seconds=120.0), lambda *a, **k: None)
    return host.config.whisper.glossary


def test_screen_terms_are_added_to_the_subject_glossary_not_replacing_it(monkeypatch):
    from config.settings import AppConfig

    config = AppConfig()
    config.whisper.glossary = "GeoGebra"            # كما يدمجها ``_run_guarded``
    host = _Host(config, subject="GeoGebra")
    host._autofilled_glossary = "GeoGebra"
    assert _scan(host, monkeypatch, ["Gradebook"]) == "GeoGebra، Gradebook"
    assert host._screen_terms == [("Gradebook", 1)]


def test_subject_glossary_is_merged_for_the_run_and_restored_after(tmp_path, monkeypatch):
    from config.settings import AppConfig
    from core.pipeline import VideoToDocPipeline

    store = gs.GlossaryStore(tmp_path / "g.json")
    store.create("رياضيات ٣")
    store.add("رياضيات ٣", ["GeoGebra"])
    monkeypatch.setattr(gs, "default_store_path", lambda: tmp_path / "g.json")

    config = AppConfig()
    config.whisper.glossary = "مصطلحاتي"
    config.whisper.subject_glossary = "رياضيات ٣"
    pipeline = VideoToDocPipeline.__new__(VideoToDocPipeline)
    pipeline.config = config
    seen = {}

    class _Job:
        job_dir = tmp_path / "job"
        def finish(self): pass
        def fail(self, _): pass

    def _execute(*a, **k):
        seen["glossary"] = config.whisper.glossary
        pipeline._screen_terms = [("Gradebook", 2)]
        return tmp_path / "out.docx"

    (tmp_path / "job").mkdir()
    pipeline._execute = _execute
    pipeline._fill_audit = lambda *a: None
    config.application.keep_temp_on_success = True
    pipeline._run_guarded(_Job(), Path("v.mkv"), None, lambda *a, **k: None,
                          False, False, None, False)
    assert seen["glossary"] == "مصطلحاتي، GeoGebra"
    assert config.whisper.glossary == "مصطلحاتي"          # لا يُكتب في خانة المستخدم
    saved = json.loads((tmp_path / "job" / gs.CANDIDATES_FILE).read_text(encoding="utf-8"))
    assert saved == {"screen": [["Gradebook", 2]]}


def test_a_missing_subject_glossary_does_not_stop_the_run(tmp_path, monkeypatch):
    from config.settings import AppConfig
    from core.pipeline import VideoToDocPipeline

    monkeypatch.setattr(gs, "default_store_path", lambda: tmp_path / "none.json")
    config = AppConfig()
    config.whisper.subject_glossary = "محذوف"
    pipeline = VideoToDocPipeline.__new__(VideoToDocPipeline)
    pipeline.config = config
    assert pipeline._load_subject_glossary() == ""


def test_a_batch_does_not_carry_one_files_screen_terms_into_the_next(tmp_path, monkeypatch):
    """الدفعة تبني pipeline واحدًا: الملف الثاني يرى قاموس المادة ومصطلحات شاشته
    هو وحده — لا شاشة الأول، ولا تُحفظ له اقتراحات الأول."""
    from config.settings import AppConfig
    from core.pipeline import VideoToDocPipeline

    store = gs.GlossaryStore(tmp_path / "g.json")
    store.create("رياضيات ٣")
    store.add("رياضيات ٣", ["GeoGebra"])
    monkeypatch.setattr(gs, "default_store_path", lambda: tmp_path / "g.json")
    import video.screen_terms as screen_terms

    config = AppConfig()
    config.whisper.subject_glossary = "رياضيات ٣"
    config.application.keep_temp_on_success = True
    pipeline = VideoToDocPipeline.__new__(VideoToDocPipeline)
    pipeline.config = config
    pipeline.ffmpeg = None
    pipeline._fill_audit = lambda *a: None
    screens = iter([["Gradebook"], []])
    seen = []

    def _execute(*a, **k):
        terms = next(screens)
        monkeypatch.setattr(screen_terms, "scan_video",
                            lambda *a, **k: [(t, 1) for t in terms])
        pipeline._autofill_screen_glossary(Path("v.mkv"), SimpleNamespace(
            has_video=True, duration_seconds=60.0), lambda *a, **k: None)
        seen.append(config.whisper.glossary)
        return tmp_path / "out.docx"

    pipeline._execute = _execute
    for name in ("one", "two"):
        job = SimpleNamespace(job_dir=tmp_path / name, finish=lambda: None,
                              fail=lambda _e: None)
        job.job_dir.mkdir()
        pipeline._run_guarded(job, Path(f"{name}.mkv"), None, lambda *a, **k: None,
                              False, False, None, False)
    assert seen == ["GeoGebra، Gradebook", "GeoGebra"]
    assert (tmp_path / "one" / gs.CANDIDATES_FILE).exists()
    assert not (tmp_path / "two" / gs.CANDIDATES_FILE).exists()
    assert config.whisper.glossary == ""
