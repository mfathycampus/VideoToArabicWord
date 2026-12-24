"""بصمة كل مرحلة من إعدادها فقط: تغيير مرحلة لا يُبطل غيرها."""
from __future__ import annotations

import json

from config.settings import AppConfig, ClipRange
from core.job_state import JobManager, Stage
from core.pipeline import VideoToDocPipeline


def _pipeline(tmp_path, config):
    return VideoToDocPipeline(tmp_path / "out", config=config,
                              transcriber=object(), model_manager=object())


def _fps(pipeline, video):
    return {stage: pipeline._stage_fp(stage, video, ClipRange())
            for stage in (Stage.METADATA, Stage.AUDIO_EXTRACTION,
                          Stage.TRANSCRIPTION, Stage.SCENE_DETECTION,
                          Stage.KEYFRAMES, Stage.MATCHING, Stage.DOCUMENT)}


def test_document_change_does_not_invalidate_transcription(tmp_path):
    video = tmp_path / "lecture.mp4"; video.write_bytes(b"sample")
    config = AppConfig(); pipeline = _pipeline(tmp_path, config)
    before = _fps(pipeline, video)
    config.document.font_family = "Tahoma"
    after = _fps(pipeline, video)
    assert after[Stage.TRANSCRIPTION] == before[Stage.TRANSCRIPTION]
    assert after[Stage.SCENE_DETECTION] == before[Stage.SCENE_DETECTION]
    assert after[Stage.KEYFRAMES] == before[Stage.KEYFRAMES]
    assert after[Stage.DOCUMENT] != before[Stage.DOCUMENT]


def test_non_semantic_fields_do_not_invalidate(tmp_path):
    video = tmp_path / "lecture.mp4"; video.write_bytes(b"sample")
    config = AppConfig(); pipeline = _pipeline(tmp_path, config)
    before = _fps(pipeline, video)
    config.application.gpu_offer_dismissed = True
    config.application.output_dir = tmp_path / "elsewhere"
    config.whisper.device = "cuda"
    config.whisper.cpu_threads = 8
    config.rewrite.timeout_seconds = 999
    assert _fps(pipeline, video) == before


def test_semantic_change_invalidates_only_its_stage(tmp_path):
    video = tmp_path / "lecture.mp4"; video.write_bytes(b"sample")
    config = AppConfig(); pipeline = _pipeline(tmp_path, config)
    before = _fps(pipeline, video)
    config.whisper.beam_size += 1
    after = _fps(pipeline, video)
    assert after[Stage.TRANSCRIPTION] != before[Stage.TRANSCRIPTION]
    assert after[Stage.SCENE_DETECTION] == before[Stage.SCENE_DETECTION]
    assert after[Stage.METADATA] == before[Stage.METADATA]


def test_legacy_fingerprint_accepted_once_and_migrated(tmp_path):
    video = tmp_path / "lecture.mp4"; video.write_bytes(b"sample")
    config = AppConfig(); pipeline = _pipeline(tmp_path, config)
    clip = ClipRange()
    legacy = pipeline._stage_fp(Stage.TRANSCRIPTION, video, clip, legacy=True)
    current = pipeline._stage_fp(Stage.TRANSCRIPTION, video, clip)
    assert legacy != current
    job = JobManager.create_or_resume(tmp_path / "job", video)
    job.save_artifact("transcription", "transcription.json",
                      json.dumps({"ok": True}), legacy)
    job.complete_stage(Stage.TRANSCRIPTION)
    assert pipeline._artifact_reusable(
        job, "transcription", Stage.TRANSCRIPTION, video, clip, current)
    # رُحّلت: السجل يحمل الجديدة، والقديمة لم تعد مقبولة بذاتها
    assert job.state.artifacts["transcription"].processing_fingerprint == current
    assert not job.has_artifact("transcription", legacy)


def test_invalidation_emits_reason(tmp_path):
    video = tmp_path / "lecture.mp4"; video.write_bytes(b"sample")
    config = AppConfig(); pipeline = _pipeline(tmp_path, config)
    clip = ClipRange()
    job = JobManager.create_or_resume(tmp_path / "job", video)
    job.save_artifact("transcription", "transcription.json",
                      json.dumps({"ok": True}), "stale-fingerprint")
    messages = []
    current = pipeline._stage_fp(Stage.TRANSCRIPTION, video, clip)
    assert not pipeline._artifact_reusable(
        job, "transcription", Stage.TRANSCRIPTION, video, clip, current,
        emit=lambda stage, frac, msg: messages.append(msg))
    assert messages and "تغيّرت" in messages[0]


def _saved_transcription(tmp_path, pipeline, video, *, fingerprint="stale",
                         model=None, language="ar", snapshot=None):
    job = JobManager.create_or_resume(tmp_path / "job", video)
    data = {"language": language,
            "segments": [{"start": 0.0, "end": 1.0, "text_raw": "سلام"}],
            "engine": {"name": "faster-whisper",
                       "model": model or pipeline.config.whisper.model_size}}
    job.save_artifact("transcription", "transcription.json",
                      json.dumps(data, ensure_ascii=False), fingerprint,
                      fingerprint_config=snapshot)
    job.complete_stage(Stage.TRANSCRIPTION)
    return job


def test_transcription_survives_config_drift_after_upgrade(tmp_path):
    """عطل 2026-12-24: ترقية/انحراف إعداد أعاد تفريغ 5.6 ساعة من الصفر."""
    video = tmp_path / "lecture.mp4"; video.write_bytes(b"sample")
    config = AppConfig(); pipeline = _pipeline(tmp_path, config)
    job = _saved_transcription(tmp_path, pipeline, video)
    # انحرافات لا تغيّر التفريغ: إغلاق تنبيهات واجهة وحقل ترقية جديد
    config.application.gpu_offer_dismissed = True
    config.application.first_run_done = True
    current = pipeline._stage_fp(Stage.TRANSCRIPTION, video, ClipRange())
    messages = []
    assert pipeline._artifact_reusable(
        job, "transcription", Stage.TRANSCRIPTION, video, ClipRange(),
        current, emit=lambda s, f, m: messages.append(m))
    ref = job.state.artifacts["transcription"]
    assert ref.processing_fingerprint == current
    assert ref.fingerprint_config  # لقطة للمرة التالية
    assert messages and "المحفوظ" in messages[0]


def test_transcription_not_trusted_for_other_model_or_language(tmp_path):
    video = tmp_path / "lecture.mp4"; video.write_bytes(b"sample")
    config = AppConfig(); pipeline = _pipeline(tmp_path, config)
    current = pipeline._stage_fp(Stage.TRANSCRIPTION, video, ClipRange())
    job = _saved_transcription(tmp_path, pipeline, video, model="tiny")
    assert not pipeline._artifact_reusable(
        job, "transcription", Stage.TRANSCRIPTION, video, ClipRange(), current)
    job = _saved_transcription(tmp_path, pipeline, video, language="en")
    assert not pipeline._artifact_reusable(
        job, "transcription", Stage.TRANSCRIPTION, video, ClipRange(), current)


def test_snapshot_semantic_change_redoes_but_field_drift_does_not(tmp_path):
    video = tmp_path / "lecture.mp4"; video.write_bytes(b"sample")
    config = AppConfig(); pipeline = _pipeline(tmp_path, config)
    snapshot = dict(pipeline._stage_config(Stage.TRANSCRIPTION))
    snapshot["removed_in_upgrade"] = True
    del snapshot["beam_size"]  # حقل لم يكن موجودًا وقت الحفظ
    job = _saved_transcription(tmp_path, pipeline, video, snapshot=snapshot)
    current = pipeline._stage_fp(Stage.TRANSCRIPTION, video, ClipRange())
    assert pipeline._artifact_reusable(
        job, "transcription", Stage.TRANSCRIPTION, video, ClipRange(), current)
    # قيمة دلالية متغيرة في حقل مشترك = تغيير مقصود يعيد التفريغ
    snapshot = dict(pipeline._stage_config(Stage.TRANSCRIPTION))
    snapshot["beam_size"] = snapshot["beam_size"] + 1
    job = _saved_transcription(tmp_path, pipeline, video, snapshot=snapshot)
    assert not pipeline._artifact_reusable(
        job, "transcription", Stage.TRANSCRIPTION, video, ClipRange(), current)
