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
    REDACTION_ALGORITHM_VERSION,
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
             "redaction_failed": False, "ocr_inconclusive": False,
             "redaction_algorithm": REDACTION_ALGORITHM_VERSION}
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
    pipeline = VideoToDocPipeline(
        tmp_path, config=config, ffmpeg=fake, transcriber=fake,
        scene_detector=fake, keyframe_selector=fake, model_manager=fake)
    # محاكاة مراجعة بشرية صريحة قبل التصدير (default-deny بلا مراجعة)
    pipeline.masking_review_callback = lambda *a, **k: True
    return pipeline


def test_rebuild_regenerates_every_format_without_stale_quarantine(tmp_path):
    job = _job(tmp_path)
    result = _pipeline(tmp_path).rebuild_document(job)

    assert result == job / "game.docx"
    assert not list(job.glob("stale-*")), "عُزلت المخرجات إلى stale-*"
    assert not list(job.glob(".r-*")), "بقي مجلد staging"
    assert not list(job.glob(".maeen-rebuild-*"))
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
    assert "الإنفوجرافيك" in message and "لم تُمسّ" in message
    assert not list(job.glob("stale-*"))
    assert not list(job.glob(".r-*"))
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
    assert "bogusfmt" in str(excinfo.value)
    for name, content in before.items():
        assert (job / name).read_bytes() == content, name
    assert not list(job.glob("stale-*"))


def test_atomic_temp_name_is_short_and_hides_filename(tmp_path, monkeypatch):
    """T-17 على v1.30.22: مؤقّت يكرّر الاسم العربي الطويل = Errno 2."""
    import document.privacy as privacy

    seen = {}
    real_mkstemp = privacy.tempfile.mkstemp

    def recording_mkstemp(*args, **kwargs):
        seen.update(kwargs)
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(privacy.tempfile, "mkstemp", recording_mkstemp)
    long_name = "لعبة-العجلة-" * 8 + ".infographic.html"
    target = tmp_path / long_name
    privacy.atomic_write_text(target, "محتوى")
    assert target.read_text(encoding="utf-8") == "محتوى"
    # لا اسم ملف في البادئة، والمكوّن المؤقّت كله قصير ثابت.
    assert long_name not in seen["prefix"]
    assert len(seen["prefix"]) + 8 + len(seen["suffix"]) <= 16
    assert not list(tmp_path.glob("*.part"))


def test_rebuild_long_arabic_name_deep_path_windows_budget(tmp_path):
    """مسار عميق + اسم عربي عند سقف 180 بايت: القديم يكسر MAX_PATH.

    الحساب صريح لأن لينكس لا يفرض حدّ ويندوز: المسار النهائي نفسه
    صالح (<259)، لكن staging القديم (27) + مؤقّت يكرّر الاسم كانا
    يتجاوزانه — وهو فشل Errno 2 الحي مرتين على جهاز محمد. الجديد
    يصيّر بجذع داخلي قصير ويعيد الاسم النهائي الطويل كما هو.
    """
    from core.pipeline_media import safe_output_stem
    from document.privacy import sanitized_output_stem

    parent = tmp_path
    while len(str(parent / "job")) < 135:
        parent = parent / "مهام"
    parent.mkdir(parents=True)
    job = _job(parent)
    long_stem = ("لعبة-العجلة-الدليل-الكامل-لإنشاء-اللعبة-وتشغيلها-"
                 "وحفظ-التقدم-") * 2
    metadata = json.loads((job / "metadata.json").read_text(encoding="utf-8"))
    metadata["filename"] = f"{long_stem}.mp4"
    (job / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    stem = safe_output_stem(sanitized_output_stem(long_stem, anonymize=True))
    assert len(stem.encode("utf-8")) >= 170        # عند السقف فعلًا
    suffixes = [".docx", ".html", ".infographic.html", ".txt", ".md",
                ".srt", ".vtt"]
    for name in EXPECTED:
        (job / name).unlink(missing_ok=True)
    for suffix in suffixes:
        (job / f"{stem}{suffix}").write_bytes(b"OLD")

    longest = f"{stem}.infographic.html"
    final_len = len(str(job)) + 1 + len(longest)
    old_temp_len = (len(str(job)) + 1 + len(".maeen-rebuild-") + 12 + 1
                    + 1 + len(longest) + 1 + 8 + len(".part"))
    assert final_len < 259, final_len              # النهائي صالح لويندوز
    assert old_temp_len > 259, old_temp_len        # والقديم كان يكسره

    result = _pipeline(tmp_path, formats=["html", "infographic",
                                          "txt", "md"]).rebuild_document(job)

    assert result == job / f"{stem}.docx"
    for suffix in suffixes:
        path = job / f"{stem}{suffix}"
        assert path.is_file() and path.stat().st_size > 0, suffix
        assert path.read_bytes() != b"OLD", suffix
    assert "القسم 1" in (job / f"{stem}.infographic.html").read_text(
        encoding="utf-8")
    assert not list(job.glob(".r-*")), "بقي مجلد staging"
    assert not list(job.glob("*.part")), "بقي ملف مؤقّت"
    state = json.loads((job / "job_state.json").read_text(encoding="utf-8"))
    assert state["status"] == "completed"
    assert state["artifacts"]["document"]["filename"] == f"{stem}.docx"
    assert state["artifacts"]["export_infographic_html"]["filename"] == \
        f"{stem}.infographic.html"


# ---------------------------------------------------------------------
# v1.30.23 حيًّا (2026-12-25 19:29): إعادة بناء لعبة العجلة نجحت
# كتابةً وأسقطت كل اللقطات — docx ‏2,787,638→47,772 بصفر صورة،
# وhtml/pptx/pdf/scorm كذلك — واستبدلت مخرجات غنية بالصور بنسخ
# بلا صور بصمت. السبب: بوابة إعادة البناء تحجب جماعيًّا عند غياب
# إثبات الفحص (بيان قديم/مفقود/بصمة غير مطابقة) بينما التوليد
# الأصلي لا يحجب جماعيًّا عند غياب البيان. العقد الآن: إعادة فحص
# اللقطات لبناء الإثبات قبل البوابة، وإن تعذّر الإثبات توقّف صريح
# يحفظ المخرجات القائمة حرفيًّا — لا نسخ بلا صور فوق نسخ بالصور.
# ---------------------------------------------------------------------

def _fake_scan(self, keyframes, images_dir, cancel_token, emit):
    """محاكاة فحص OCR ناجح: أعلام + بصمة بايتات ما بعد الفحص.

    الفحص الحقيقي (_run_ocr) يحتاج Tesseract؛ ما يُختبر هنا عقد
    إعادة البناء: طلب الفحص قبل البوابة، حفظ بيانه، وبقاء الصور
    في كل صيغة — لا جودة OCR نفسها (لها اختباراتها).
    """
    for kf in keyframes:
        kf.privacy_scanned = True
        kf.redacted = True
        kf.redaction_failed = False
        kf.ocr_inconclusive = False
        kf.sensitive = []
        kf.redaction_algorithm = REDACTION_ALGORITHM_VERSION
        kf.checksum = hashlib.sha256(
            (Path(images_dir) / kf.filename).read_bytes()
        ).hexdigest()[:16]


def _assert_images_everywhere(job: Path) -> None:
    import zipfile

    with zipfile.ZipFile(job / "game.docx") as archive:
        assert [n for n in archive.namelist()
                if n.startswith("word/media/")], "docx بلا صور"
    assert "data:image" in (job / "game.html").read_text(
        encoding="utf-8"), "html بلا صور"
    with zipfile.ZipFile(job / "game.pptx") as archive:
        assert [n for n in archive.namelist()
                if n.startswith("ppt/media/")], "pptx بلا صور"
    with zipfile.ZipFile(job / "game.scorm.zip") as archive:
        assert [n for n in archive.namelist()
                if n.startswith("media/")], "scorm بلا صور"
    assert "data:image" in (job / "game.infographic.html").read_text(
        encoding="utf-8"), "إنفوجرافيك بلا صور"


def test_rebuild_legacy_manifest_without_proof_rescans_and_keeps_images(
        tmp_path, monkeypatch):
    """بيان مهمة قديمة: لا أعلام فحص ولا بصمة — كان يحجب الكل."""
    job = _job(tmp_path)
    payload = json.loads((job / "keyframes.json").read_text(
        encoding="utf-8"))
    for entry in payload["keyframes"]:
        for key in ("checksum", "redacted", "privacy_scanned",
                    "redaction_failed", "ocr_inconclusive", "sensitive"):
            entry.pop(key, None)
    (job / "keyframes.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    from core.pipeline import VideoToDocPipeline

    monkeypatch.setattr(VideoToDocPipeline, "_run_ocr", _fake_scan)
    result = _pipeline(tmp_path).rebuild_document(job)

    assert result == job / "game.docx"
    _assert_images_everywhere(job)
    # الإثبات الجديد محفوظ في البيان لبناء لاحق بلا إعادة فحص.
    saved = json.loads((job / "keyframes.json").read_text(
        encoding="utf-8"))["keyframes"][0]
    assert saved["privacy_scanned"] and saved["redacted"]
    assert saved["checksum"]


def test_rebuild_missing_manifest_rescans_and_keeps_images(
        tmp_path, monkeypatch):
    """لا بيان أصلًا: التوليد الأصلي أخرج الصور، وإعادة البناء كانت تمحوها."""
    job = _job(tmp_path)
    (job / "keyframes.json").unlink()

    from core.pipeline import VideoToDocPipeline

    monkeypatch.setattr(VideoToDocPipeline, "_run_ocr", _fake_scan)
    _pipeline(tmp_path).rebuild_document(job)

    _assert_images_everywhere(job)
    assert (job / "keyframes.json").is_file()


def test_rebuild_unprovable_figures_abort_and_preserve_originals(
        tmp_path, monkeypatch):
    """تعذّر الفحص (لا Tesseract): إيقاف صريح، والأصول كما هي حرفيًّا."""
    job = _job(tmp_path)
    (job / "keyframes.json").unlink()
    before = {name: (job / name).read_bytes() for name in EXPECTED}
    state_before = (job / "job_state.json").read_bytes()

    from core.pipeline import VideoToDocPipeline

    # فحص لا يثبت شيئًا — كما يحدث عند غياب Tesseract.
    monkeypatch.setattr(
        VideoToDocPipeline, "_run_ocr",
        lambda self, keyframes, images_dir, cancel_token, emit: None)
    with pytest.raises(DocumentGenerationError) as excinfo:
        _pipeline(tmp_path).rebuild_document(job)

    assert "لم تُمسّ المخرجات القائمة" in str(excinfo.value)
    assert "إثبات فحص" in str(excinfo.value)
    for name, content in before.items():
        assert (job / name).read_bytes() == content, name
    assert (job / "job_state.json").read_bytes() == state_before
    assert not list(job.glob(".r-*")), "بقي مجلد staging"
    assert not list(job.glob("stale-*"))


def test_rebuild_proven_sensitive_figure_still_withheld_alone(
        tmp_path):
    """حساسية مثبتة بفحص حقيقي: تُحجب وحدها ولا توقف البناء ولا تتسرب."""
    import base64
    import io
    import re
    import zipfile

    job = _job(tmp_path)
    payload = json.loads((job / "keyframes.json").read_text(
        encoding="utf-8"))
    payload["keyframes"][0]["sensitive"] = ["login"]
    (job / "keyframes.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    _pipeline(tmp_path).rebuild_document(job)

    # لوجو «معين» صورة مشروعة في الغلاف؛ الممنوع هو لقطة الاختبار
    # الحساسة نفسها (800×450)، لا كل صورة في المخرج.
    with zipfile.ZipFile(job / "game.docx") as archive:
        sizes = [Image.open(io.BytesIO(archive.read(name))).size
                 for name in archive.namelist()
                 if name.startswith("word/media/")]
    assert (800, 450) not in sizes
    html = (job / "game.html").read_text(encoding="utf-8")
    html_sizes = [
        Image.open(io.BytesIO(base64.b64decode(data))).size
        for data in re.findall(
            r"data:image/[^;]+;base64,([A-Za-z0-9+/=]+)", html)]
    assert (800, 450) not in html_sizes
