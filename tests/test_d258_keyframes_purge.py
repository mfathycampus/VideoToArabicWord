"""D-258: لا لقطة خام غير مثبتة الأمان تبقى في مجلد مخرجات العميل.

حيًّا على v1.30.29 (2026-12-26): إعادة بناء Perform أعادت كتابة 16
لقطة مرجعية وبقيت 25 خام قديمة لم تُمسّ في keyframes/.
"""
import hashlib
import json

from config.schemas import REDACTION_ALGORITHM_VERSION
from document.privacy import purge_unproven_keyframe_files


def _entry(name, data, **over):
    entry = {
        "filename": name,
        "privacy_scanned": True,
        "redacted": True,
        "redaction_algorithm": REDACTION_ALGORITHM_VERSION,
        "checksum": hashlib.sha256(data).hexdigest()[:16],
    }
    entry.update(over)
    return entry


def _job(tmp_path, files, entries):
    images = tmp_path / "keyframes"
    images.mkdir()
    for name, data in files.items():
        (images / name).write_bytes(data)
    (tmp_path / "keyframes.json").write_text(
        json.dumps({"schema_version": "1.3", "keyframes": entries}),
        encoding="utf-8")
    return images


def test_purge_removes_raw_unproven_keeps_proven(tmp_path):
    safe = b"safe-bytes"
    images = _job(
        tmp_path,
        {"safe.jpg": safe, "raw-old.jpg": b"raw", "sensitive.jpg": b"s",
         "swapped.jpg": b"original-after-swap"},
        [_entry("safe.jpg", safe),
         _entry("sensitive.jpg", b"s", sensitive=["login"]),
         _entry("swapped.jpg", b"scanned-bytes")])
    purged = purge_unproven_keyframe_files(
        tmp_path, images, anonymize=True, withhold=True)
    assert purged == 3
    assert sorted(p.name for p in images.iterdir()) == ["safe.jpg"]


def test_purge_noop_without_protection(tmp_path):
    images = _job(tmp_path, {"raw.jpg": b"raw"}, [])
    assert purge_unproven_keyframe_files(
        tmp_path, images, anonymize=False, withhold=False) == 0
    assert (images / "raw.jpg").exists()


def test_purge_missing_manifest_deletes_all_images(tmp_path):
    images = tmp_path / "keyframes"
    images.mkdir()
    (images / "a.jpg").write_bytes(b"a")
    (images / "note.txt").write_text("keep", encoding="utf-8")
    assert purge_unproven_keyframe_files(
        tmp_path, images, anonymize=True, withhold=False) == 1
    assert sorted(p.name for p in images.iterdir()) == ["note.txt"]


def test_purge_marks_manifest_so_resume_does_not_reextract(tmp_path):
    """الحذف المقصود يُختم في البيان؛ بلا ختم يعيد الاستئناف
    استخراج اللقطات وبناء الخطة في كل تشغيل ثم يحذفها من جديد."""
    images = _job(
        tmp_path,
        {"raw.jpg": b"raw"},
        [_entry("raw.jpg", b"raw", privacy_scanned=False,
                redacted=False, redaction_algorithm="")])
    assert purge_unproven_keyframe_files(
        tmp_path, images, anonymize=True, withhold=True) == 1
    stored = json.loads(
        (tmp_path / "keyframes.json").read_text(encoding="utf-8"))
    assert stored["keyframes"][0]["purged_unproven"] is True


def test_resume_purged_unscanned_does_not_reextract(tmp_path, monkeypatch):
    import video.ocr as ocr_module
    monkeypatch.setattr(ocr_module, "is_available", lambda: False)
    """لقطة حُذفت مختومة وغير مفحوصة (بلا Tesseract): الاستئناف
    يقبل غيابها ولا يعيد استخراجها فيبطل الخطة كل تشغيل."""
    from types import SimpleNamespace

    from config.schemas import KeyframeMetadata, VideoMetadata
    from config.settings import AppConfig, ClipRange
    from core.job_state import JobManager, Stage
    from core.pipeline import VideoToDocPipeline
    from utils.cancellation import CancellationToken

    job_dir = tmp_path / "job"
    (job_dir / "keyframes").mkdir(parents=True)
    source = tmp_path / "lesson.mp4"
    source.write_bytes(b"x" * 5000)
    job = JobManager.create_or_resume(job_dir, source)
    config = AppConfig()
    config.document.anonymize_names = True
    config.document.withhold_sensitive_screens = True
    fake = SimpleNamespace()
    pipe = VideoToDocPipeline(
        tmp_path, config=config, ffmpeg=fake, transcriber=fake,
        scene_detector=fake, keyframe_selector=fake, model_manager=fake)
    fingerprint = pipe._stage_fp(Stage.KEYFRAMES, source, ClipRange(), None)
    meta = KeyframeMetadata(
        image_id=1, timestamp=4, filename="0001.jpg", scene_id=1,
        change_score=1, width=800, height=450, selection_reason="x",
        privacy_scanned=False, redacted=False, purged_unproven=True)
    job.save_artifact("keyframes", "keyframes.json", json.dumps(
        {"schema_version": "1.3", "keyframes": [meta.model_dump()]},
        ensure_ascii=False), processing_fingerprint=fingerprint)
    job.complete_stage(Stage.KEYFRAMES)
    job.save_artifact("plan", "plan.json", "{}")
    job.complete_stage(Stage.MATCHING)
    resumed = JobManager.create_or_resume(job_dir, source)
    out = pipe._stage_keyframes(
        resumed, source,
        VideoMetadata(filename="lesson.mp4", path=source,
                      duration_seconds=60, width=800, height=450, fps=30,
                      codec="h264", has_audio=True),
        [], job_dir / "keyframes", CancellationToken(),
        lambda *a: None, None, ClipRange())
    assert [k.filename for k in out] == ["0001.jpg"]
    assert resumed.is_stage_complete(Stage.MATCHING), \
        "أُبطلت الخطة رغم حذف مختوم مقصود"
