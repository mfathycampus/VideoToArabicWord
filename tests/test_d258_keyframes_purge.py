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
