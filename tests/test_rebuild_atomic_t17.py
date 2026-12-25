"""T-17 (2026-12-25): «أعد بناء المستند» أتلف مخرجات مهمة كاملة.

السبب الجذري: إعادة البناء استدعت ``JobManager.create_or_resume``
لمجرد تحديث بصمة بيان اللقطات، فعزلت الدالة كل المخرجات والخطة
واللقطات إلى ``stale-<وقت>/`` عند اختلاف بصمة المصدر، وتركت حالة
``queued`` بلا artifacts وملفات صغيرة بلا صور مع رسالة «تم».

العقد المثبت هنا: توليد كامل في staging لكل الصيغ المفعّلة (ومنها
الإنفوجرافيك والبطاقات) من plan/keyframes/study الأصلية، ولا يُمسّ
مخرج قائم قبل اكتمال بديله، والفشل الجزئي يبقي الأصل ويظهر خطأ
صادقًا، وjob_state بحالة وartifacts حقيقية.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from config.schemas import (
    AudioSegment,
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    Flashcard,
    LearningObjective,
    StudyPack,
    TranscriptionResult,
    VideoMetadata,
)
from config.settings import AppConfig
from core.exceptions import DocumentGenerationError
from core.job_state import file_checksum

FORMATS = ["html", "pptx", "chapters", "txt", "md", "study",
           "flashcards", "infographic", "scorm"]
EXPECTED = ["game.docx", "game.html", "game.pptx", "game.chapters.txt",
            "game.txt", "game.md", "game.study.html",
            "game.flashcards.csv", "game.infographic.html",
            "game.scorm.zip", "game.srt", "game.vtt"]


def _job(tmp_path: Path, *, state: str = "mismatch") -> Path:
    job = tmp_path / "job"
    (job / "keyframes").mkdir(parents=True)
    image = job / "keyframes" / "shot.jpg"
    Image.new("RGB", (800, 450), (30, 90, 160)).save(image, quality=90)
    entry = {"image_id": 1, "timestamp": 4, "filename": "shot.jpg",
             "scene_id": 1, "change_score": 1, "width": 800, "height": 450,
             "selection_reason": "x", "ocr_text": "حفظ",
             "checksum": hashlib.sha256(image.read_bytes()).hexdigest()[:16],
             "redacted": True, "sensitive": [], "privacy_scanned": True,
             "redaction_failed": False, "ocr_inconclusive": False}
    (job / "keyframes.json").write_text(json.dumps(
        {"schema_version": "1.3", "keyframes": [entry]},
        ensure_ascii=False), encoding="utf-8")
    sections = [
        DocumentSection(
            title=f"القسم {i}", summary=f"ملخص القسم {i}",
            start_timestamp=float((i - 1) * 30),
            blocks=[
                DocumentBlock(kind="paragraph",
                              text=f"شرح القسم {i} بالتفصيل.",
                              segment_ids=[i])]
            + ([DocumentBlock(kind="figure", image_id=1,
                              image_filename="shot.jpg",
                              caption="شاشة اللعبة", timestamp=4.0)]
               if i == 1 else []))
        for i in (1, 2, 3)]
    plan = DocumentPlan(title="دليل اللعبة", subtitle="دليل",
                        sections=sections, total_segments_in=3,
                        total_segments_out=3, total_figures_in=1,
                        total_figures_out=1)
    (job / "plan.json").write_text(plan.model_dump_json(indent=2),
                                   encoding="utf-8")
    metadata = VideoMetadata(
        filename="game.mp4", path=tmp_path / "moved-away" / "game.mp4",
        duration_seconds=120.0, width=800, height=450, fps=30.0,
        codec="h264", has_audio=True)
    (job / "metadata.json").write_text(metadata.model_dump_json(indent=2),
                                       encoding="utf-8")
    transcript = TranscriptionResult(
        language="ar", full_text_raw="ابدأ اللعبة ثم احفظ",
        full_text_clean="ابدأ اللعبة ثم احفظ",
        segments=[AudioSegment(id=i, start=(i - 1) * 30, end=(i - 1) * 30 + 5,
                               text_raw=f"كلام القسم {i}",
                               text_clean=f"كلام القسم {i}")
                  for i in (1, 2, 3)])
    (job / "transcription.json").write_text(
        transcript.model_dump_json(indent=2), encoding="utf-8")
    pack = StudyPack(
        title="دليل اللعبة",
        objectives=[LearningObjective(text="يبدأ اللعبة ويحفظ التقدم")],
        flashcards=[Flashcard(front="كيف تبدأ اللعبة؟",
                              back="من زر البدء ثم الحفظ")])
    (job / "study.json").write_text(pack.model_dump_json(indent=2),
                                    encoding="utf-8")
    for name in EXPECTED:
        (job / name).write_bytes(f"OLD-{name}".encode())
    if state == "mismatch":
        # بصمة مصدر لا تطابق المصدر الحالي (نُقل/حُذف): هذا بالضبط ما
        # كان يفجّر عزل stale-* في النسخة السابقة.
        (job / "job_state.json").write_text(json.dumps({
            "schema_version": "1.3", "job_id": "game-job",
            "video_path": str(tmp_path / "old" / "game.mp4"),
            "source_fingerprint": "bogus-fingerprint",
            "status": "completed", "progress": 100.0,
            "completed_stages": ["metadata", "transcription", "keyframes",
                                 "matching", "document"],
            "artifacts": {}}, ensure_ascii=False), encoding="utf-8")
    elif state == "corrupt":
        (job / "job_state.json").write_text("{queued-no-artifacts",
                                           encoding="utf-8")
    return job


def _pipeline(tmp_path: Path, formats=None):
    from core.pipeline import VideoToDocPipeline

    config = AppConfig()
    config.document.export_formats = list(FORMATS if formats is None
                                          else formats)
    config.document.export_subtitles = True
    config.document.subtitle_formats = ["srt", "vtt"]
    fake = SimpleNamespace()
    return VideoToDocPipeline(
        tmp_path, config=config, ffmpeg=fake, transcriber=fake,
        scene_detector=fake, keyframe_selector=fake, model_manager=fake)


def test_rebuild_regenerates_every_format_without_stale_quarantine(tmp_path):
    job = _job(tmp_path)
    result = _pipeline(tmp_path).rebuild_document(job)

    assert result == job / "game.docx"
    assert not list(job.glob("stale-*")), "عُزلت المخرجات إلى stale-*"
    assert not list(job.glob(".maeen-rebuild-*")), "بقي مجلد staging"
    for name in EXPECTED:
        path = job / name
        assert path.is_file() and path.stat().st_size > 0, name
        assert path.read_bytes() != f"OLD-{name}".encode(), name
    # الإنفوجرافيك والبطاقات من الخطة/الحزمة الأصلية، لا ملفات فارغة.
    infographic = (job / "game.infographic.html").read_text(encoding="utf-8")
    assert "القسم 1" in infographic and "data:image" in infographic
    assert "كيف تبدأ اللعبة؟" in (
        job / "game.flashcards.csv").read_text(encoding="utf-8-sig")
    assert "كلام القسم 1" in (job / "game.txt").read_text(encoding="utf-8")
    assert "كلام القسم 1" in (job / "game.srt").read_text(encoding="utf-8")

    state = json.loads((job / "job_state.json").read_text(encoding="utf-8"))
    assert state["status"] == "completed"
    assert state["progress"] == 100.0
    assert state["job_id"] == "game-job"
    artifacts = state["artifacts"]
    for key in ("document", "plan", "metadata", "transcription",
                "keyframes", "study", "subtitles_srt", "subtitles_vtt",
                "export_html", "export_pptx", "export_txt", "export_md",
                "export_study_html", "export_flashcards_csv",
                "export_infographic_html", "export_scorm_zip",
                "export_chapters_txt"):
        assert key in artifacts, key
        ref = artifacts[key]
        path = job / ref["filename"]
        assert path.is_file(), key
        assert ref["checksum"] == file_checksum(path), key


def test_partial_export_failure_preserves_every_original(tmp_path,
                                                         monkeypatch):
    job = _job(tmp_path)
    before = {name: (job / name).read_bytes() for name in EXPECTED}
    state_before = (job / "job_state.json").read_bytes()
    manifest_before = (job / "keyframes.json").read_bytes()

    import document.exporters as exporters

    exporters._load_builtins()

    def boom(ctx):
        raise RuntimeError("infographic renderer exploded")

    monkeypatch.setitem(exporters._REGISTRY, "infographic", boom)
    with pytest.raises(DocumentGenerationError) as excinfo:
        _pipeline(tmp_path).rebuild_document(job)

    message = str(excinfo.value)
    assert "INFOGRAPHIC" in message and "لم تُمسّ" in message
    assert not list(job.glob("stale-*"))
    assert not list(job.glob(".maeen-rebuild-*"))
    for name, content in before.items():
        assert (job / name).read_bytes() == content, name
    assert (job / "job_state.json").read_bytes() == state_before
    assert (job / "keyframes.json").read_bytes() == manifest_before
    assert (job / "plan.json").is_file()
    assert (job / "keyframes" / "shot.jpg").is_file()


def test_corrupt_job_state_is_rebuilt_from_real_files_not_quarantined(
        tmp_path):
    job = _job(tmp_path, state="corrupt")
    result = _pipeline(tmp_path, formats=["html", "infographic",
                                          "flashcards", "txt", "md"]) \
        .rebuild_document(job)

    assert result.is_file()
    assert not list(job.glob("stale-*"))
    state = json.loads((job / "job_state.json").read_text(encoding="utf-8"))
    assert state["status"] == "completed"
    assert state["artifacts"]["document"]["checksum"] == file_checksum(result)
    assert "export_infographic_html" in state["artifacts"]
    assert "export_flashcards_csv" in state["artifacts"]


def test_unknown_enabled_format_fails_honestly_and_preserves(tmp_path):
    job = _job(tmp_path)
    before = {name: (job / name).read_bytes() for name in EXPECTED}
    with pytest.raises(DocumentGenerationError) as excinfo:
        _pipeline(tmp_path, formats=["html", "bogusfmt"]).rebuild_document(job)
    assert "BOGUSFMT" in str(excinfo.value)
    for name, content in before.items():
        assert (job / name).read_bytes() == content, name
    assert not list(job.glob("stale-*"))
