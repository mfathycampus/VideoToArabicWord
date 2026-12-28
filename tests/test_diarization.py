"""تمييز المتحدّثين — ``audio/diarization`` ومرحلته في المسار (1.28.0).

ثلاث طبقات:
* المنطق الصافي: من الأدوار إلى أسماء المقاطع، وأين يبدأ دور جديد.
* المخرجات: الترجمات وملفّات التفريغ والمستند تحمل الاسم عند بداية الدور،
  ولا يتغيّر فيها شيء بلا تمييز.
* الحقيقي: sherpa-onnx بالنموذجين على ملفٍّ مرجعي بأربعة متحدّثين —
  ``VTAD_REQUIRE_DIARIZATION=1`` في CI يحوّل التخطّي إلى إخفاق.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tarfile
from pathlib import Path

import pytest

from audio import diarization as dz
from audio.diarization import Turn
from config.schemas import AudioSegment, TranscriptionResult, WordTimestamp


def _seg(i, start, end, text="كلام", words=None, speaker=None):
    return AudioSegment(id=i, start=start, end=end, text_raw=text, text_clean=text,
                        words=words or [], speaker=speaker)


def _transcript(*segments):
    return TranscriptionResult(language="ar", full_text_raw="", full_text_clean="",
                               segments=list(segments))


# المعلّم يشرح، طالب يسأل، المعلّم يجيب.
LESSON_TURNS = [Turn(0.0, 20.0, 7), Turn(20.5, 24.0, 3), Turn(24.5, 40.0, 7)]


def _lesson():
    return _transcript(
        _seg(1, 0.0, 9.0, "اليوم نشرح الكسور."),
        _seg(2, 9.0, 19.5, "الكسر جزء من كل."),
        _seg(3, 20.6, 23.8, "هل النصف كسر؟"),
        _seg(4, 24.6, 30.0, "نعم، النصف كسر."),
        _seg(5, 30.0, 39.0, "ننتقل الآن إلى الجمع."),
    )


# ── التسمية ──────────────────────────────────────────────────────────
def test_one_voice_gets_no_name():
    assert dz.speaker_labels([Turn(0, 10, 0), Turn(12, 20, 0)]) == {}


def test_the_longest_talker_is_the_teacher():
    labels = dz.speaker_labels(LESSON_TURNS)
    assert labels == {7: "المعلّم", 3: "طالب"}


def test_several_students_are_numbered_by_first_appearance():
    turns = [Turn(0, 30, 5), Turn(31, 33, 9), Turn(34, 36, 2), Turn(37, 39, 9)]
    assert dz.speaker_labels(turns, "المحاضر", "مشارك") == {
        5: "المحاضر", 9: "مشارك 1", 2: "مشارك 2"}


def test_a_tie_goes_to_whoever_spoke_first():
    assert dz.speaker_labels([Turn(0, 5, 1), Turn(5, 10, 0)])[1] == "المعلّم"


# ── الاجتماع والمناظرة: أسماء محايدة (1.28.2) ───────────────────────────
def test_no_dominant_speaker_gets_neutral_names():
    turns = [Turn(0, 40, 4), Turn(41, 70, 2), Turn(71, 100, 9)]   # 40٪ أطولهم
    assert dz.speaker_labels(turns, neutral_label="متحدّث") == {
        4: "متحدّث 1", 2: "متحدّث 2", 9: "متحدّث 3"}


def test_a_dominant_teacher_keeps_teacher_and_student():
    assert dz.speaker_labels(LESSON_TURNS, neutral_label="متحدّث") == {
        7: "المعلّم", 3: "طالب"}


def test_neutral_names_are_opt_in():
    turns = [Turn(0, 40, 4), Turn(41, 70, 2), Turn(71, 100, 9)]
    assert dz.speaker_labels(turns)[4] == "المعلّم"


# ── التشظّي: دمج الضئيلين (1.28.2) ──────────────────────────────────────
def _fragmented():
    """مناظرة: أربعة رئيسيّون، وتسعة «متحدّثين» بثانية أو ثانيتين لكلٍّ."""
    turns = [Turn(0, 60, 0), Turn(60, 120, 1), Turn(120, 180, 2), Turn(180, 240, 3)]
    for n in range(9):
        start = 30.0 + 25 * n
        turns.append(Turn(start, start + 1.5, 10 + n))
    return sorted(turns, key=lambda t: t.start)


def test_minor_speakers_fold_into_the_nearest_major_one():
    folded = dz.fold_minor_speakers(_fragmented())
    assert {t.speaker for t in folded} == {0, 1, 2, 3}
    # دورٌ صغير عند 30 ث يقع داخل كلام المتحدّث 0
    assert next(t for t in folded if t.start == 30.0).speaker == 0
    assert len(folded) == len(_fragmented())                  # لا دور يضيع


def test_a_plausible_count_is_left_alone():
    # معلّم وستّة طلاب، كلٌّ بسؤال قصير: ليس تشظّيًا.
    turns = [Turn(0, 300, 0)] + [Turn(300 + 10 * n, 305 + 10 * n, n + 1)
                                 for n in range(6)]
    assert dz.fold_minor_speakers(turns) == turns


def test_folding_needs_two_major_speakers():
    turns = [Turn(0, 300, 0)] + [Turn(300 + 3 * n, 301 + 3 * n, n + 1) for n in range(9)]
    assert dz.fold_minor_speakers(turns) == turns


# ── الإسناد ──────────────────────────────────────────────────────────
def test_each_segment_takes_the_speaker_it_overlaps_most():
    out = dz.assign_speakers(_lesson(), LESSON_TURNS)
    assert [s.speaker for s in out.segments] == [
        "المعلّم", "المعلّم", "طالب", "المعلّم", "المعلّم"]
    assert out.engine["speakers"] == ["المعلّم", "طالب"]
    # النصّ والتوقيت لا يُمسّان، والأصل لا يتغيّر.
    assert [s.text_clean for s in out.segments] == [s.text_clean for s in _lesson().segments]
    assert _lesson().segments[2].speaker is None


def test_word_timings_decide_a_segment_that_crosses_a_turn():
    # المقطع 18–26 يعبر الحدّ؛ بزمن المقطع وحده يأخذه المعلّم (2+1.5 ث مقابل 3.5).
    # كلماته تقول إن أغلب الكلام بعد 20.5: الطالب.
    words = [WordTimestamp(word="و", start=18.0, end=18.4),
             WordTimestamp(word="هل", start=20.6, end=21.5),
             WordTimestamp(word="هذا", start=21.5, end=22.5),
             WordTimestamp(word="صحيح؟", start=22.5, end=23.9)]
    out = dz.assign_speakers(_transcript(_seg(1, 18.0, 26.0, words=words)), LESSON_TURNS)
    assert out.segments[0].speaker == "طالب"


def test_a_segment_in_a_gap_takes_the_nearest_turn():
    out = dz.assign_speakers(_transcript(_seg(1, 0, 5), _seg(2, 20.3, 20.45)),
                             LESSON_TURNS)
    assert out.segments[1].speaker == "طالب"       # 20.375: الأقرب 20.5 لا 20.0


def test_one_voice_clears_any_old_names():
    stale = _transcript(_seg(1, 0, 5, speaker="طالب"))
    out = dz.assign_speakers(stale, [Turn(0, 10, 0)])
    assert out.segments[0].speaker is None


# ── أين يبدأ الدور ────────────────────────────────────────────────────
def test_turn_starts_mark_each_change_of_voice():
    out = dz.assign_speakers(_lesson(), LESSON_TURNS)
    assert dz.turn_starts(out.segments) == {1, 3, 4}


def test_no_turns_without_two_voices():
    assert dz.turn_starts(_lesson().segments) == set()
    one = [_seg(1, 0, 1, speaker="المعلّم"), _seg(2, 1, 2, speaker="المعلّم")]
    assert dz.turn_starts(one) == set()


def test_an_empty_segment_does_not_start_a_turn():
    segments = [_seg(1, 0, 1, speaker="المعلّم"), _seg(2, 1, 2, "", speaker="طالب"),
                _seg(3, 2, 3, speaker="المعلّم"), _seg(4, 3, 4, speaker="طالب")]
    assert dz.turn_starts(segments) == {1, 4}


def test_prefixes_name_the_speaker_once_per_turn():
    out = dz.with_speaker_prefixes(dz.assign_speakers(_lesson(), LESSON_TURNS))
    texts = [s.text_clean for s in out.segments]
    assert texts[0] == "المعلّم: اليوم نشرح الكسور."
    assert texts[1] == "الكسر جزء من كل."
    assert texts[2] == "طالب: هل النصف كسر؟"
    assert texts[3].startswith("المعلّم: ")
    assert out.segments[2].text_raw == "طالب: هل النصف كسر؟"


def test_prefixes_leave_an_unlabelled_transcript_alone():
    plain = _lesson()
    assert dz.with_speaker_prefixes(plain) is plain


# ── المخرجات ─────────────────────────────────────────────────────────
def test_subtitles_name_the_first_cue_of_each_turn():
    from document.subtitles import render_srt, render_vtt

    labelled = dz.assign_speakers(_lesson(), LESSON_TURNS)
    srt = render_srt(labelled)
    # D-307: الجملة الكاملة بطاقة واحدة ولو طال نطقها، والاسم أولها.
    assert "المعلّم: اليوم نشرح الكسور." in srt
    assert "طالب: هل النصف كسر؟" in srt
    assert srt.count("المعلّم:") == 2                # بداية الدورين فقط
    assert "طالب: هل النصف كسر؟" in render_vtt(labelled)
    assert "المعلّم" not in render_srt(_lesson())


def test_transcript_paragraphs_break_at_each_turn():
    from document.transcript_export import render_markdown, render_text

    text = render_text(dz.assign_speakers(_lesson(), LESSON_TURNS))
    paragraphs = text.strip().split("\n\n")
    assert paragraphs == ["المعلّم: اليوم نشرح الكسور. الكسر جزء من كل.",
                          "طالب: هل النصف كسر؟",
                          "المعلّم: نعم، النصف كسر. ننتقل الآن إلى الجمع."]
    assert "طالب: هل النصف كسر؟" in render_markdown(
        dz.assign_speakers(_lesson(), LESSON_TURNS), "درس")
    # بلا تمييز: فقرة واحدة كما كانت (لا فجوة ≥ 2.5 ث).
    assert render_text(_lesson()).count("\n\n") == 0


def test_the_document_plan_gives_the_question_its_own_paragraph():
    from document.planner import TimelinePlanner

    transcript = dz.with_speaker_prefixes(dz.assign_speakers(_lesson(), LESSON_TURNS))
    plan = TimelinePlanner().build(transcript, [], "درس")
    paragraphs = [b.text for s in plan.sections for b in s.blocks if b.kind == "paragraph"]
    assert "طالب: هل النصف كسر؟" in paragraphs
    assert any(p.startswith("المعلّم: نعم") for p in paragraphs)
    assert plan.total_segments_in == plan.total_segments_out == 5

    plain = TimelinePlanner().build(_lesson(), [], "درس")
    assert not any("طالب" in b.text for s in plain.sections for b in s.blocks)


# ── النماذج ──────────────────────────────────────────────────────────
def test_no_download_without_permission(tmp_path):
    with pytest.raises(dz.DiarizationUnavailable, match="47MB"):
        dz.ensure_models(False, root=tmp_path)
    assert list(tmp_path.iterdir()) == []


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _fake_models(monkeypatch, onnx=b"weights", archive_member="pkg/model.onnx"):
    """نموذجان مزيّفان: ملف مباشر وأرشيف — بتجزئتيهما الصحيحتين."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:bz2") as bundle:
        info = tarfile.TarInfo(archive_member)
        info.size = len(b"segmentation")
        bundle.addfile(info, io.BytesIO(b"segmentation"))
    archive = buffer.getvalue()
    seg = dz.ModelFile("seg.onnx", "https://x/seg.tar.bz2",
                       hashlib.sha256(archive).hexdigest(), 1.0, member="pkg/model.onnx")
    emb = dz.ModelFile("emb.onnx", "https://x/emb.onnx",
                       hashlib.sha256(b"weights").hexdigest(), 2.0)
    monkeypatch.setattr(dz, "MODELS", (seg, emb))
    bodies = {seg.url: archive, emb.url: onnx}
    calls = []

    def opener(request, timeout):
        calls.append((request.full_url, request.get_header("User-agent")))
        return _Response(bodies[request.full_url])

    return opener, calls


def test_models_are_fetched_verified_and_unpacked(tmp_path, monkeypatch):
    opener, calls = _fake_models(monkeypatch)
    said = []
    root = dz.ensure_models(True, root=tmp_path / "m", opener=opener, progress=said.append)
    assert (root / "seg.onnx").read_bytes() == b"segmentation"
    assert (root / "emb.onnx").read_bytes() == b"weights"
    assert len(said) == 2 and all("تمييز المتحدّثين" in s for s in said)
    # بلا User-Agent تحجب شبكاتٌ مقيّدة الطلب (انظر ai/providers).
    assert all(agent.startswith("Maeen/") for _, agent in calls)
    assert dz.models_present(root) and dz.download_megabytes(root) == 0
    # التشغيل الثاني لا ينزّل شيئًا.
    dz.ensure_models(False, root=root, opener=opener)
    assert len(calls) == 2


def test_a_tampered_download_is_deleted(tmp_path, monkeypatch):
    opener, _ = _fake_models(monkeypatch, onnx=b"tampered")
    with pytest.raises(dz.DiarizationFailed, match="تجزئة"):
        dz.ensure_models(True, root=tmp_path, opener=opener)
    assert not (tmp_path / "emb.onnx").exists()
    assert not list(tmp_path.glob("*.part"))


def test_an_archive_without_the_model_fails(tmp_path, monkeypatch):
    opener, _ = _fake_models(monkeypatch, archive_member="other/file.onnx")
    with pytest.raises(dz.DiarizationFailed, match="غير موجود"):
        dz.ensure_models(True, root=tmp_path, opener=opener)


def test_engine_reports_what_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(dz, "engine_installed", lambda: False)
    with pytest.raises(dz.DiarizationUnavailable, match="sherpa-onnx"):
        dz.run_diarization(tmp_path / "a.wav")
    monkeypatch.setattr(dz, "engine_installed", lambda: True)
    with pytest.raises(dz.DiarizationUnavailable, match="غير مثبّت"):
        dz.run_diarization(tmp_path / "a.wav", root=tmp_path)


# ── العملية المنفصلة ──────────────────────────────────────────────────
def test_the_command_runs_the_app_itself(monkeypatch, tmp_path):
    import utils.bundle

    monkeypatch.setattr(utils.bundle, "is_frozen", lambda: False)
    command = dz.diarize_command(tmp_path / "a.wav", tmp_path / "o.json", 2, 0.6)
    assert command[1].endswith("app.py")
    assert command[2:] == ["--diarize", str(tmp_path / "a.wav"), str(tmp_path / "o.json"),
                           "--speakers", "2", "--threshold", "0.6"]
    monkeypatch.setattr(utils.bundle, "is_frozen", lambda: True)
    assert dz.diarize_command(tmp_path / "a.wav", tmp_path / "o.json", 0, 0.5)[1] == "--diarize"


def test_cli_writes_the_turns(monkeypatch, tmp_path):
    seen = {}

    def fake(wav, num, threshold):
        seen.update(wav=wav, num=num, threshold=threshold)
        return LESSON_TURNS

    monkeypatch.setattr(dz, "run_diarization", fake)
    out = tmp_path / "o.json"
    assert dz.cli(["--diarize", "a.wav", str(out), "--speakers", "3"]) == 0
    assert dz.turns_from_json(out.read_text()) == LESSON_TURNS
    assert seen == {"wav": Path("a.wav"), "num": 3, "threshold": 0.5}
    assert dz.cli(["--diarize", "a.wav"]) == 2


def test_cli_failure_prints_the_reason(monkeypatch, tmp_path, capsys):
    def boom(*a):
        raise dz.DiarizationFailed("ملف تالف")

    monkeypatch.setattr(dz, "run_diarization", boom)
    assert dz.cli(["--diarize", "a.wav", str(tmp_path / "o.json")]) == 1
    assert "ملف تالف" in capsys.readouterr().out


def _scripted(monkeypatch, script):
    monkeypatch.setattr(dz, "diarize_command",
                        lambda wav, out, n, t: [sys.executable, "-c", script, str(out)])


def test_diarize_reads_what_the_process_wrote(monkeypatch, tmp_path):
    _scripted(monkeypatch, "import sys; open(sys.argv[1], 'w').write('[[0, 1.5, 2]]')")
    assert dz.diarize(tmp_path / "a.wav") == [Turn(0.0, 1.5, 2)]


def test_diarize_reports_the_process_error(monkeypatch, tmp_path):
    _scripted(monkeypatch, "print('تعذّر: نموذج تالف'); raise SystemExit(1)")
    with pytest.raises(dz.DiarizationFailed, match="نموذج تالف"):
        dz.diarize(tmp_path / "a.wav")


def test_diarize_cancel_ends_the_process(monkeypatch, tmp_path):
    _scripted(monkeypatch, "import time; time.sleep(30)")
    with pytest.raises(InterruptedError):
        dz.diarize(tmp_path / "a.wav", cancel_check=lambda: True)


def test_cli_recreates_a_vanished_output_dir(monkeypatch, tmp_path):
    # عطل محمد 2026-12-24: مجلد الناتج اختفى أثناء تمييز طويل فانهارت
    # الكتابة بـFileNotFoundError وضاعت النتيجة. الآن يُعاد إنشاء المجلد.
    monkeypatch.setattr(dz, "run_diarization", lambda *a: LESSON_TURNS)
    out = tmp_path / "gone" / "turns.json"
    assert dz.cli(["--diarize", "a.wav", str(out)]) == 0
    assert dz.turns_from_json(out.read_text()) == LESSON_TURNS


def test_cli_write_failure_is_a_message_not_a_crash(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(dz, "run_diarization", lambda *a: LESSON_TURNS)
    blocker = tmp_path / "blocker"
    blocker.write_text("x")          # مجلد الإخراج ملف: الكتابة مستحيلة
    assert dz.cli(["--diarize", "a.wav", str(blocker / "turns.json")]) == 1
    assert "تعذّرت كتابة" in capsys.readouterr().out


def test_diarize_turns_file_lives_beside_the_wav_and_is_cleaned(monkeypatch, tmp_path):
    seen = {}

    def command(wav, out, n, t):
        seen["out"] = out
        return [sys.executable, "-c",
                "import sys; open(sys.argv[1], 'w').write('[[0, 1.5, 2]]')", str(out)]

    monkeypatch.setattr(dz, "diarize_command", command)
    assert dz.diarize(tmp_path / "a.wav") == [Turn(0.0, 1.5, 2)]
    assert seen["out"].parent == tmp_path      # مجلد المهمة لا %TEMP%
    assert not seen["out"].exists()            # ونُظّف بعد القراءة


def test_engine_check(capsys, monkeypatch):
    if dz.engine_installed():
        assert dz.engine_check() == 0
        assert "تعمل" in capsys.readouterr().out
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
    assert dz.engine_check() == 1


# ── المسار ───────────────────────────────────────────────────────────
CORPUS = Path(__file__).resolve().parents[1] / "testdata" / "corpus"
VIDEO = CORPUS / "h264_mp4.mp4"


@pytest.fixture
def pipeline_factory(tmp_path):
    if not VIDEO.exists():
        pytest.skip("testdata/corpus غير مولَّد")
    from config.settings import AppConfig
    from core.pipeline import VideoToDocPipeline
    from tests.test_corpus_matrix import StubModelManager, StubTranscriber

    calls = []

    def runner(wav, num_speakers, threshold):
        calls.append((Path(wav).name, num_speakers, threshold))
        assert Path(wav).exists()
        # «جملة تعبر حد شريحتين» (5–13 ث) سؤال طالب.
        return [Turn(0.0, 4.5, 0), Turn(5.0, 13.0, 1), Turn(13.5, 18.0, 0)]

    def make(enabled=True, transcriber=None):
        config = AppConfig()
        config.document.export_subtitles = True
        config.speakers.enabled = enabled
        config.speakers.count = 2
        # هذه الاختبارات عن وصول الأسماء لا عن اختيارها: النصيبان هنا متقاربان
        # (9 ث مقابل 8)، فالتسمية المحايدة كانت ستختار «متحدّث 1/2».
        config.speakers.neutral_label = ""
        pipeline = VideoToDocPipeline(tmp_path / "out", config,
                                      transcriber=transcriber or StubTranscriber(),
                                      model_manager=StubModelManager())
        pipeline.diarization_runner = runner
        # محاكاة مستخدم تفاعلي يؤكد مراجعة اللقطات المموهة قبل التصدير
        pipeline.masking_review_callback = lambda *a, **k: True
        return pipeline

    make.calls = calls
    return make


def test_names_reach_the_document_and_subtitles(pipeline_factory):
    from docx import Document

    pipeline = pipeline_factory()
    result = pipeline.run(VIDEO)
    assert pipeline_factory.calls == [("audio_16k.wav", 2, 0.5)]
    body = "\n".join(p.text for p in Document(str(result)).paragraphs)
    assert "طالب: جملة تعبر حد شريحتين" in body
    srt = next(Path(result).parent.glob("*.srt")).read_text(encoding="utf-8")
    assert "طالب: جملة تعبر\n" in srt
    assert "المعلّم: مقدمة قبل أول شريحة" in srt
    # التفريغ المحفوظ بلا أسماء: التصحيح والاستئناف يقرآنه كما كان.
    job_dir = pipeline.job_dir_for(VIDEO)
    saved = json.loads((job_dir / "transcription.json").read_text(encoding="utf-8"))
    assert all(s.get("speaker") is None for s in saved["segments"])
    assert json.loads((job_dir / "speakers.json").read_text())["turns"][1] == [5.0, 13.0, 1]


def test_turning_it_on_later_does_not_re_transcribe(pipeline_factory):
    from tests.test_corpus_matrix import StubTranscriber

    transcribed = []

    class Counting(StubTranscriber):
        def transcribe(self, *a, **k):
            transcribed.append(1)
            return super().transcribe(*a, **k)

    pipeline_factory(enabled=False, transcriber=Counting()).run(VIDEO)
    assert pipeline_factory.calls == []
    pipeline = pipeline_factory(enabled=True, transcriber=Counting())
    pipeline.run(VIDEO)
    assert transcribed == [1], "تفعيل التمييز أعاد التفريغ"
    assert len(pipeline_factory.calls) == 1
    # تشغيلٌ ثالث بالإعداد نفسه يعيد استعمال التمييز المحفوظ.
    pipeline.run(VIDEO)
    assert len(pipeline_factory.calls) == 1


def test_a_failure_is_a_note_not_a_failed_job(pipeline_factory):
    from docx import Document

    pipeline = pipeline_factory()

    def broken(*a, **k):
        raise dz.DiarizationFailed("انهارت العملية")

    pipeline.diarization_runner = broken
    result = pipeline.run(VIDEO)
    assert result.exists()
    assert any("انهارت العملية" in note for note in pipeline.last_notes)
    body = "\n".join(p.text for p in Document(str(result)).paragraphs)
    assert "طالب:" not in body


def test_transcript_only_carries_names(pipeline_factory):
    pipeline = pipeline_factory()
    result = pipeline.run(VIDEO, transcript_only=True)
    text = result.read_text(encoding="utf-8")
    assert "طالب: جملة تعبر حد شريحتين" in text


def test_missing_model_without_permission_is_a_note(pipeline_factory, monkeypatch, tmp_path):
    monkeypatch.setenv("VIDEO_AI_DOC_DIARIZATION", str(tmp_path / "no-models"))
    monkeypatch.setattr(dz, "engine_installed", lambda: True)
    pipeline = pipeline_factory()
    pipeline.diarization_runner = None
    pipeline.run(VIDEO)
    assert any("غير مثبّت" in note for note in pipeline.last_notes)


# ── الحقيقي ──────────────────────────────────────────────────────────
def test_real_engine_on_four_speakers():
    """sherpa-onnx بالنموذجين على الملف المرجعي: الأدوار العشرة وأربعة متحدّثين."""
    reference = dz.model_path(dz.REFERENCE_WAV)
    ready = dz.engine_installed() and dz.models_present() and reference.exists()
    if not ready:
        if os.environ.get("VTAD_REQUIRE_DIARIZATION") == "1":
            pytest.fail("نماذج تمييز المتحدّثين غير مثبّتة و VTAD_REQUIRE_DIARIZATION=1 "
                        "— شغّل tools/setup_diarization.py --reference")
        pytest.skip("نماذج تمييز المتحدّثين غير مثبّتة")

    turns = dz.diarize(reference)              # عبر العملية المنفصلة، كما في الإنتاج
    expected = [(0.32, 6.87), (7.02, 10.75), (11.46, 13.63), (13.75, 17.04),
                (22.14, 24.84), (27.64, 29.48), (30.00, 31.55), (33.68, 37.93),
                (48.04, 50.47), (52.53, 54.61)]
    got = [edge for t in turns for edge in (t.start, t.end)]
    assert got == pytest.approx([edge for pair in expected for edge in pair], abs=0.3)
    # المرجع: 1=4=10، 2=3، 4=9، 6=7=8.
    ids = [t.speaker for t in turns]
    assert len(set(ids)) == 4
    assert ids[0] == ids[4] == ids[9] and ids[1] == ids[2]
    assert ids[3] == ids[8] and ids[5] == ids[6] == ids[7]


# ── الواجهة: إذن تنزيل النموذج ────────────────────────────────────────
@pytest.fixture
def started(tmp_path, monkeypatch):
    """يشغّل ``start()`` في النافذة حتى إنشاء العامل، ويعيد ما مُرِّر إليه."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QApplication, QMessageBox

    from config.settings import AppConfig
    from ui import main_window

    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("VIDEO_AI_DOC_DIARIZATION", str(tmp_path / "models"))
    monkeypatch.setattr(dz, "engine_installed", lambda: True)
    asked: list = []
    answer = {"value": True}

    def question(parent, title, text, *a, **k):
        asked.append(title)
        return answer["value"]

    monkeypatch.setattr(main_window, "arabic_question", question)
    created: list = []

    class Stop(Exception):
        pass

    def fake_worker(pipeline, video, token, allow_download, **kw):
        created.append(allow_download)
        raise Stop

    monkeypatch.setattr(main_window, "PipelineWorker", fake_worker)
    monkeypatch.setattr(main_window, "VideoToDocPipeline", lambda *a, **k: object())

    def run(enabled=True):
        config = AppConfig()
        config.application.output_dir = tmp_path / "out"
        config.recording.output_dir = tmp_path / "rec"
        config.speakers.enabled = enabled
        win = main_window.MainWindow(config, tmp_path / "config.json")
        win.dashboard.wait()
        app.processEvents()
        win.video_path = tmp_path / "lecture.mp4"
        monkeypatch.setattr(win, "_license_allows_processing", lambda: True)
        monkeypatch.setattr(win, "ensure_managed_consent", lambda: True)
        monkeypatch.setattr(win.model_manager, "is_available", lambda *a: True)
        win.rewrite_check.setChecked(False)
        try:
            win.start()
        except Stop:
            pass
        finally:
            win.dashboard.wait()
            win.close()
        return created[-1] if created else None

    run.asked, run.answer = asked, answer
    return run


def test_start_asks_to_download_the_speaker_model(started):
    assert started() is True
    assert started.asked == ["تنزيل نموذج تمييز المتحدّثين"]


def test_declining_the_download_still_processes(started):
    started.answer["value"] = False
    assert started() is False


def test_no_question_when_speakers_are_off(started):
    assert started(enabled=False) is False
    assert started.asked == []


def test_auto_count_folds_fragments_and_says_so(pipeline_factory):
    pipeline = pipeline_factory()
    pipeline.config.speakers.count = 0
    pipeline.diarization_runner = lambda *a, **k: _fragmented_short()
    pipeline.run(VIDEO)
    assert any("دُمج الضئيلون" in note for note in pipeline.last_notes)


def _fragmented_short():
    """مثل ``_fragmented`` على طول فيديو الاختبار (18 ث)."""
    turns = [Turn(0.0, 4.5, 0), Turn(5.0, 13.0, 1), Turn(13.5, 18.0, 0)]
    for n in range(9):
        turns.append(Turn(1.0 + 1.8 * n, 1.2 + 1.8 * n, 10 + n))
    return sorted(turns, key=lambda t: t.start)


# ── الكشف السريع عن صوت واحد ────────────────────────────────────────
def test_probe_windows_spread_over_speech_not_wall_clock():
    # كلام 30 دقيقة في مقاطع متصلة: 28 عيّنة موزّعة على المدى كلّه.
    windows = dz.probe_windows([(0.0, 1800.0)])
    assert len(windows) == dz.PROBE_MAX_SAMPLES
    assert windows[0][0] < 60 and windows[-1][1] > 1740
    assert all(abs((b - a) - dz.PROBE_WINDOW_SECONDS) < 1e-9 for a, b in windows)


def test_probe_windows_skip_short_speech():
    assert dz.probe_windows([(0.0, 60.0)]) == []
    assert dz.probe_windows([]) == []


def test_probe_verdict_one_voice_and_two():
    same = [[1.0, 0.1], [0.95, 0.2], [1.0, -0.05], [0.9, 0.15]]
    single, worst = dz.probe_verdict(same)
    assert single and worst >= dz.PROBE_SAME_SPEAKER_COSINE
    mixed = same + [[0.05, 1.0]]
    single, worst = dz.probe_verdict(mixed)
    assert not single and worst < dz.PROBE_SAME_SPEAKER_COSINE
    assert dz.probe_verdict([[1.0, 0.0]]) == (False, 0.0)


def test_known_single_speaker_skips_diarization_entirely(pipeline_factory):
    pipeline = pipeline_factory()
    pipeline.config.speakers.count = 1
    pipeline.run(VIDEO)
    assert pipeline_factory.calls == []
    assert any("تُخطّي التمييز" in note for note in pipeline.last_notes)


def test_probe_cli_writes_verdict(tmp_path, monkeypatch):
    monkeypatch.setattr(dz, "run_probe", lambda wav, windows: (True, 0.71))
    out = tmp_path / "probe.json"
    code = dz.cli(["app.py", "--diarize-probe", "x.wav", str(out),
                   "--windows", "[[0,6],[60,66]]"])
    assert code == 0
    assert json.loads(out.read_text(encoding="utf-8")) == {"single": True, "worst": 0.71}
