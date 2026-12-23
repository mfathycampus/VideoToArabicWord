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
