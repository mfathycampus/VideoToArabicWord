"""P-21/W38 على v1.30.39: كاش لقطات فارغ قديم يتجاوز إصلاح PR #144.

حيًّا على جهاز الشغل 2026-12-29 01:33: نفس عينة W38 المربعة أُعيدت
على v1.30.39 (فيه شبكة أمان PR #144) فخرج Word بلا لقطات و
keyframes.json فارغًا بتاريخ قديم لم يتجدد. الجذر: PR #144 غيّر
منطق اختيار اللقطات بلا رفع نسخة/ختم، فبصمة مرحلة اللقطات لم
تتغير، والمخرج الفارغ المحفوظ من تشغيل سابق بنفس مجلد hash
يُعاد استعماله كما هو ولا يُعاد الاستخراج أبدًا.

القبول: كاش فارغ غير مختوم بنسخة الاختيار الحالية يُعاد استخراجه
مرة واحدة؛ فارغ حقيقي (بلا محتوى) بعد إعادة الاستخراج يُختم فلا
حلقة إعادة في كل تشغيل؛ وكاش غير فارغ سليم يُعاد استعماله بلا
مساس بخط الأساس الشغال.
"""
import hashlib
import json
from types import SimpleNamespace

import cv2
import numpy as np
from PIL import Image

from config.schemas import REDACTION_ALGORITHM_VERSION, VideoMetadata
from config.settings import AppConfig, ClipRange
from core.job_state import JobManager, Stage
from core.pipeline import VideoToDocPipeline
from utils.cancellation import CancellationToken
from video.keyframe_selector import KeyframeSelector
from video.scene_detector import SceneDetector

SLIDES = ["Blue Boat 246", "Small Garden 357", "Red Lamp 468"]


def _write_video(path, frames, fps=10):
    height, width = frames[0].shape[:2]
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    assert writer.isOpened()
    for frame in frames:
        writer.write(frame)
    writer.release()
    return path


def _slide(text, size=1080):
    frame = np.full((size, size, 3), 255, np.uint8)
    (text_w, text_h), _ = cv2.getTextSize(
        text, cv2.FONT_HERSHEY_SIMPLEX, 2.0, 4)
    cv2.putText(frame, text, ((size - text_w) // 2, (size + text_h) // 2),
                cv2.FONT_HERSHEY_SIMPLEX, 2.0, (0, 0, 0), 4, cv2.LINE_AA)
    return frame


class _CountingSelector:
    def __init__(self, inner):
        self.inner = inner
        self.calls = 0

    def extract(self, *args, **kwargs):
        self.calls += 1
        return self.inner.extract(*args, **kwargs)


def _pipeline(tmp_path, selector):
    config = AppConfig()
    config.document.anonymize_names = False
    config.document.withhold_sensitive_screens = False
    config.frames.enable_ocr = False
    fake = SimpleNamespace()
    return VideoToDocPipeline(
        tmp_path, config=config, ffmpeg=fake, transcriber=fake,
        scene_detector=fake, keyframe_selector=selector,
        model_manager=fake)


def _seed_empty_cache(tmp_path, pipe, source):
    """مجلد مهمة سابق: keyframes=[] محفوظ ومكتمل بنفس البصمة الحالية."""
    job_dir = tmp_path / "job"
    (job_dir / "keyframes").mkdir(parents=True)
    job = JobManager.create_or_resume(job_dir, source)
    fingerprint = pipe._stage_fp(Stage.KEYFRAMES, source, ClipRange(), None)
    job.save_artifact("keyframes", "keyframes.json", json.dumps(
        {"schema_version": "1.3", "keyframes": []}, ensure_ascii=False),
        processing_fingerprint=fingerprint)
    job.complete_stage(Stage.KEYFRAMES)
    job.save_artifact("plan", "plan.json", "{}")
    job.complete_stage(Stage.MATCHING)
    job.complete_stage(Stage.DOCUMENT)
    return job_dir


def _run_stage(pipe, job_dir, source, scenes):
    resumed = JobManager.create_or_resume(job_dir, source)
    return pipe._stage_keyframes(
        resumed, source,
        VideoMetadata(filename=source.name, path=source,
                      duration_seconds=15, width=1080, height=1080, fps=10,
                      codec="h264", has_audio=True),
        scenes, job_dir / "keyframes", CancellationToken(),
        lambda *a: None, None, ClipRange())


def test_stale_empty_cache_does_not_bypass_square_rescue(tmp_path):
    frames = [frame for text in SLIDES for frame in [_slide(text)] * 50]
    source = _write_video(tmp_path / "w38-square.mp4", frames)
    selector = _CountingSelector(KeyframeSelector())
    pipe = _pipeline(tmp_path, selector)
    job_dir = _seed_empty_cache(tmp_path, pipe, source)
    scenes = SceneDetector().detect(source)

    out = _run_stage(pipe, job_dir, source, scenes)

    assert selector.calls == 1, \
        "كاش فارغ قديم أُعيد استعماله بلا إعادة استخراج (جذر W38)"
    assert out, "عينة مربعة ذات محتوى خرجت بلا لقطة رغم إعادة الاستخراج"
    for kf in out:
        with Image.open(job_dir / "keyframes" / kf.filename) as image:
            assert image.width == image.height
    # خطة بُنيت على صفر لقطات لا تبقى مكتملة وإلا خرج المستند
    # نفسه بلا لقطات رغم إعادة الاستخراج (بصمة الخطة لا تتغير).
    resumed = JobManager.create_or_resume(job_dir, source)
    assert not resumed.is_stage_complete(Stage.MATCHING)
    assert not resumed.is_stage_complete(Stage.DOCUMENT)


def test_genuinely_blank_empty_is_stamped_no_reextract_loop(tmp_path):
    frames = [np.full((1080, 1080, 3), 235, np.uint8)] * 50
    source = _write_video(tmp_path / "blank.mp4", frames)
    selector = _CountingSelector(KeyframeSelector())
    pipe = _pipeline(tmp_path, selector)
    job_dir = _seed_empty_cache(tmp_path, pipe, source)
    scenes = SceneDetector().detect(source)

    assert _run_stage(pipe, job_dir, source, scenes) == []
    assert selector.calls == 1
    # التشغيل التالي: الفارغ الحقيقي مختوم بنسخة الاختيار الحالية
    # فلا إعادة استخراج في كل مرة (لا حلقة).
    assert _run_stage(pipe, job_dir, source, scenes) == []
    assert selector.calls == 1, "فارغ حقيقي يُعاد استخراجه في كل تشغيل"


def test_nonempty_cache_reused_without_reextract(tmp_path):
    source = tmp_path / "lesson.mp4"
    source.write_bytes(b"x" * 5000)

    class _ExplodingSelector:
        def extract(self, *args, **kwargs):
            raise AssertionError("أُعيد استخراج كاش غير فارغ سليم")

    pipe = _pipeline(tmp_path, _ExplodingSelector())
    job_dir = tmp_path / "job"
    (job_dir / "keyframes").mkdir(parents=True)
    data = b"safe-bytes"
    (job_dir / "keyframes" / "0001.jpg").write_bytes(data)
    job = JobManager.create_or_resume(job_dir, source)
    fingerprint = pipe._stage_fp(Stage.KEYFRAMES, source, ClipRange(), None)
    entry = {
        "image_id": 1, "timestamp": 4, "filename": "0001.jpg",
        "scene_id": 1, "change_score": 1, "width": 800, "height": 450,
        "selection_reason": "x", "privacy_scanned": True,
        "redacted": True,
        "redaction_algorithm": REDACTION_ALGORITHM_VERSION,
        "checksum": hashlib.sha256(data).hexdigest()[:16],
    }
    job.save_artifact("keyframes", "keyframes.json", json.dumps(
        {"schema_version": "1.3", "keyframes": [entry]},
        ensure_ascii=False), processing_fingerprint=fingerprint)
    job.complete_stage(Stage.KEYFRAMES)

    out = _run_stage(pipe, job_dir, source, [])
    assert [k.filename for k in out] == ["0001.jpg"]


def test_corrupt_manifest_structure_reextracts_not_crashes(tmp_path):
    """بيان JSON صالح تالف البنية (keyframes: null بختم حالي) كان
    يرمي بدل إعادة الاستخراج — خصم مستقل 2026-12-29."""
    from video.keyframe_selector import KEYFRAME_SELECTION_ALGORITHM

    frames = [frame for text in SLIDES for frame in [_slide(text)] * 50]
    source = _write_video(tmp_path / "w38-square.mp4", frames)
    selector = _CountingSelector(KeyframeSelector())
    pipe = _pipeline(tmp_path, selector)
    job_dir = tmp_path / "job"
    (job_dir / "keyframes").mkdir(parents=True)
    job = JobManager.create_or_resume(job_dir, source)
    fingerprint = pipe._stage_fp(Stage.KEYFRAMES, source, ClipRange(), None)
    job.save_artifact("keyframes", "keyframes.json", json.dumps(
        {"schema_version": "1.3", "keyframes": None,
         "selection_algorithm": KEYFRAME_SELECTION_ALGORITHM},
        ensure_ascii=False), processing_fingerprint=fingerprint)
    job.complete_stage(Stage.KEYFRAMES)
    scenes = SceneDetector().detect(source)

    out = _run_stage(pipe, job_dir, source, scenes)
    assert selector.calls == 1
    assert out
