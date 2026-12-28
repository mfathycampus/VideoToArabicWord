"""تصحيح التفريغ وإعادة البناء — ``core/transcript_edit`` (المرحلة 3، البند 1)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from config.schemas import AudioSegment, TranscriptionResult, WordTimestamp
from core import transcript_edit as te
from core.job_state import JobManager, Stage

CORPUS = Path(__file__).resolve().parents[1] / "testdata" / "corpus"
VIDEO = CORPUS / "h264_mp4.mp4"


def _job(tmp_path, complete=(Stage.TRANSCRIPTION, Stage.MATCHING, Stage.DOCUMENT)):
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = tmp_path / "درس.mp4"
    source.write_bytes(b"x")
    job = JobManager.create_or_resume(tmp_path / "job", source)
    segments = [
        AudioSegment(id=1, start=0.0, end=4.0, text_raw="السلام عليكم", text_clean="السلام عليكم"),
        AudioSegment(id=2, start=4.0, end=30.0, text_raw="نفتح باور سكول ثم الدرجات",
                     text_clean="نفتح باور سكول ثم الدرجات",
                     words=[WordTimestamp(word="نفتح", start=4.0, end=5.0, probability=0.9)]),
        AudioSegment(id=3, start=30.0, end=34.0, text_raw="باور سكول مرة أخرى",
                     text_clean="باور سكول مرة أخرى"),
    ]
    transcript = TranscriptionResult(language="ar", full_text_raw="", full_text_clean="",
                                     segments=segments, words=[], engine={"name": "stub"})
    job.save_artifact("transcription", "transcription.json",
                      transcript.model_dump_json(), processing_fingerprint="fp-asr")
    # كل مرحلة مكتملة بناتجها — وإلا أسقطها التحقق عند الفتح لا التصحيح.
    job.save_artifact("plan", "plan.json", "{}", processing_fingerprint="fp-plan")
    job.save_artifact("document", "doc.json", "{}")
    for stage in complete:
        job.complete_stage(stage)
    return job


def _saved(job):
    return TranscriptionResult(**json.loads(
        (job.job_dir / "transcription.json").read_text(encoding="utf-8")))


def _reloaded(job):
    return JobManager.create_or_resume(job.job_dir, Path(job.state.video_path))


def test_edit_keeps_the_transcription_stage_and_invalidates_the_plan(tmp_path):
    job = _job(tmp_path)
    assert te.apply_edits(job.job_dir, {2: "نفتح PowerSchool ثم الدرجات"}) == 1

    resumed = _reloaded(job)
    # التفريغ صالح ببصمته ⇒ لا يُعاد. الخطة والمستند يُعادان من النصّ المصحَّح.
    assert resumed.is_stage_complete(Stage.TRANSCRIPTION)
    assert resumed.has_artifact("transcription", "fp-asr")
    assert not resumed.is_stage_complete(Stage.MATCHING)
    assert not resumed.is_stage_complete(Stage.DOCUMENT)

    segment = _saved(job).segments[1]
    assert segment.text_clean == "نفتح PowerSchool ثم الدرجات"
    assert segment.text_raw == "نفتح باور سكول ثم الدرجات"       # ما كتبه النموذج
    assert segment.words == []                    # الترجمات تُبنى من النصّ المصحَّح
    assert "PowerSchool" in _saved(job).full_text_clean


def test_unchanged_text_is_not_an_edit(tmp_path):
    job = _job(tmp_path)
    assert te.apply_edits(job.job_dir, {1: "  السلام   عليكم "}) == 0
    assert _reloaded(job).is_stage_complete(Stage.MATCHING)
    assert te.history(job.job_dir) == []


def test_unknown_segments_and_unfinished_jobs_are_refused(tmp_path):
    job = _job(tmp_path)
    with pytest.raises(te.TranscriptEditError):
        te.apply_edits(job.job_dir, {99: "نص"})
    early = _job(tmp_path / "early", complete=())
    with pytest.raises(te.TranscriptEditError):
        te.load_segments(early.job_dir)
    with pytest.raises(te.TranscriptEditError):
        te.load_segments(tmp_path / "nothing")


def test_history_records_before_after_and_the_model_original(tmp_path):
    job = _job(tmp_path)
    te.apply_edits(job.job_dir, {2: "نفتح PowerSchool"}, editor="معلّم")
    te.apply_edits(job.job_dir, {2: "نفتح PowerSchool ثم الدرجات"})
    first, second = te.history(job.job_dir)
    assert first["before"] == "نفتح باور سكول ثم الدرجات" and first["editor"] == "معلّم"
    assert second["before"] == "نفتح PowerSchool"
    assert second["original"] == "نفتح باور سكول ثم الدرجات"
    original = json.loads((job.job_dir / te.EDITS_DIR / te.ORIGINAL_FILE)
                          .read_text(encoding="utf-8"))
    assert original["segments"][1]["text_clean"] == "نفتح باور سكول ثم الدرجات"


def test_rows_mark_what_differs_from_the_model(tmp_path):
    job = _job(tmp_path)
    te.apply_edits(job.job_dir, {2: "نفتح PowerSchool", 3: "تعديل"})
    te.apply_edits(job.job_dir, {3: "باور سكول مرة أخرى"})        # عاد كما كان
    rows = {row.id: row for row in te.load_segments(job.job_dir)}
    assert rows[2].edited and not rows[3].edited and not rows[1].edited


def test_replace_everywhere_fixes_a_term_across_the_lecture(tmp_path):
    job = _job(tmp_path)
    assert te.replace_everywhere(job.job_dir, "باور سكول", "PowerSchool") == 2
    texts = [s.text_clean for s in _saved(job).segments]
    assert texts[1] == "نفتح PowerSchool ثم الدرجات"
    assert texts[2] == "PowerSchool مرة أخرى"
    with pytest.raises(te.TranscriptEditError):
        te.replace_everywhere(job.job_dir, "  ", "x")


def test_replace_respects_word_boundaries(tmp_path):
    job = _job(tmp_path)
    assert te.replace_everywhere(job.job_dir, "سكو", "X") == 0
    assert te.replace_everywhere(job.job_dir, "سكو", "X", whole_word=False) == 2


def test_revert_restores_the_model_text_and_word_timings(tmp_path):
    job = _job(tmp_path)
    assert te.revert_all(job.job_dir) is False
    te.apply_edits(job.job_dir, {2: "نص آخر"})
    _reloaded(job).complete_stage(Stage.MATCHING)        # أُعيد البناء بعد التصحيح
    assert te.revert_all(job.job_dir) is True
    segment = _saved(job).segments[1]
    assert segment.text_clean == "نفتح باور سكول ثم الدرجات" and segment.words
    assert not _reloaded(job).is_stage_complete(Stage.MATCHING)
    assert not any(row.edited for row in te.load_segments(job.job_dir))


def test_bidi_marks_from_copy_paste_are_stripped(tmp_path):
    job = _job(tmp_path)
    te.apply_edits(job.job_dir, {1: "‏السلام عليكم‏ ورحمة الله"})
    assert _saved(job).segments[0].text_clean == "السلام عليكم ورحمة الله"


def test_source_media_is_none_when_the_file_moved(tmp_path):
    job = _job(tmp_path)
    assert te.source_media(job.job_dir) == Path(job.state.video_path)
    Path(job.state.video_path).unlink()
    assert te.source_media(job.job_dir) is None


# ── من الطرف إلى الطرف: التصحيح يصل المستند دون إعادة التفريغ ──────────
def test_correction_reaches_the_document_without_re_transcribing(tmp_path):
    if not VIDEO.exists():
        pytest.skip("testdata/corpus غير مولَّد")
    from docx import Document

    from config.settings import AppConfig
    from core.pipeline import VideoToDocPipeline
    from tests.test_corpus_matrix import StubModelManager, StubTranscriber

    calls = []

    class CountingTranscriber(StubTranscriber):
        def transcribe(self, *args, **kwargs):
            calls.append(1)
            return super().transcribe(*args, **kwargs)

    config = AppConfig()
    config.document.export_subtitles = True
    pipeline = VideoToDocPipeline(tmp_path / "out", config,
                                  transcriber=CountingTranscriber(),
                                  model_manager=StubModelManager())
    pipeline.masking_review_callback = lambda *a, **k: True
    pipeline.run(VIDEO)
    job_dir = pipeline.job_dir_for(VIDEO)
    assert calls == [1]

    target = next(r for r in te.load_segments(job_dir) if "الثالثة" in r.text)
    te.apply_edits(job_dir, {target.id: "شرح الشريحة الثالثة عن PowerSchool"})
    result = pipeline.run(VIDEO)

    assert calls == [1], "أُعيد التفريغ فوق التصحيح"
    body = "\n".join(p.text for p in Document(str(result)).paragraphs)
    assert "PowerSchool" in body
    srt = next(Path(result).parent.glob("*.srt"))
    assert "PowerSchool" in srt.read_text(encoding="utf-8")
