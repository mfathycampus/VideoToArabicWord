"""إعادة اختبار اليوم 2 — هـ/و/ح: بوابة الخصوصية والمتانة المركزية."""
import hashlib
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PIL import Image

from config.schemas import (REDACTION_ALGORITHM_VERSION, AudioSegment,
                            DocumentBlock, DocumentPlan,
                            DocumentSection, StudyPack, Flashcard,
                            GlossaryTerm, TranscriptionResult, VideoMetadata)
from config.settings import AppConfig, DocumentConfig
from core.exceptions import DocumentGenerationError
from document.exporters import ExportContext, write_exports
from document.privacy import atomic_write_text
from utils.cancellation import CancellationToken
from video.sensitive import scrub_sensitive_text

MARK = "SECRET-ORIGINAL-MARKER-SaraAli"
NAME = "محمد العنزي"


def _img(path: Path, color=(200, 30, 30), exif=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (800, 450), color)
    if exif:
        tags = Image.Exif()
        tags[315] = MARK
        tags[270] = MARK
        image.save(path, exif=tags.tobytes())
    else:
        image.save(path, quality=90)
    return path


def _plan(fig="original.jpg", step=f"اتصل بـ{NAME} ثم اضغط حفظ"):
    return DocumentPlan(
        title=f"دليل {NAME}", subtitle="دليل", abstract=f"شرح {NAME}",
        sections=[DocumentSection(
            title=f"قسم {NAME}", summary=f"ملخص {NAME}", start_timestamp=0,
            blocks=[
                DocumentBlock(kind="step", text=step, segment_ids=[1]),
                DocumentBlock(kind="figure", image_id=1, image_filename=fig,
                              caption=f"شاشة {NAME}",
                              ocr_text=f"{NAME} sara@example.com حفظ",
                              timestamp=4)])],
        total_segments_in=1, total_segments_out=1,
        total_figures_in=1, total_figures_out=1)


def _meta(name="lesson.mp4"):
    return VideoMetadata(filename=name, path=Path("/tmp") / name,
                         duration_seconds=60, width=800, height=450, fps=30,
                         codec="h264", has_audio=True)


def _zip_contains(path, needle):
    if isinstance(needle, str):
        needle = needle.encode()
    with zipfile.ZipFile(path) as archive:
        return any(needle in archive.read(n) for n in archive.namelist())


def _contains(path, needle):
    path = Path(path)
    if path.suffix.lower() in (".docx", ".pptx", ".zip"):
        return _zip_contains(path, needle)
    data = path.read_bytes()
    return (needle.encode() if isinstance(needle, str) else needle) in data


# ---------------------------------------------------------------------
def test_scrub_sensitive_text_common_formats():
    cases = [
        f"قال {NAME} اضغط حفظ", "Ask Sara Alharbi to save",
        "Ask Zxqvian Blorptastic to save", "راسل sara at example dot com",
        "اتصل +966 55 123 4567", "اتصل 0555-123-4567",
        "اتصل (0555) 123 4567", "اتصل ٠٥٥٥ ١٢٣ ٤٥٦٧",
        "حوّل SA4480000000608010167519", "البطاقة 4111-1111-1111-1111",
        "رمز التحقق 483920", "كلمة المرور: hunter2secret",
        "password is hunter2secret",
        "Authorization Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sigpart",
        "افتح https://school.example.com/users/sara.ali?token=abc123secret",
        "افتح https://sara-ali.school.example.com/home",
        r"الملف C:\Users\SaraAli\Documents\grades.xlsx",
        "الملف /home/saraali/documents/grades.xlsx",
        "الفاتورة INV-88412093", "الرقم الوظيفي 884120",
        "المفتاح ghp_abcdefghijklmnopqrstuvwxyz0123456789",
    ]
    for text in cases:
        out = scrub_sensitive_text(text)
        for leak in (NAME, "Sara Alharbi", "Zxqvian", "sara at",
                     "966", "0555", "٠٥٥٥", "SA448000", "4111", "483920",
                     "hunter2secret", "eyJhbG", "sara.ali", "sara-ali",
                     "SaraAli", "saraali", "INV-88412093", "884120",
                     "ghp_"):
            assert leak not in out, (text, out)
    legit = scrub_sensitive_text(
        "السعر 150 ريال في 2026-12-20 والخطوة 3 من 12 وعدد الطلاب 450")
    assert "150" in legit and "2026-12-20" in legit and "450" in legit


def test_cloud_scrubs_system_and_user_names():
    from ai.providers import (ProviderInfo, complete_with_retry,
                              text_part)

    class Fake:
        info = ProviderInfo("fake", "وهمي", False, "")
        seen = None

        def complete(self, system, user, max_tokens=2048, timeout=180):
            self.seen = (system, user)
            return "{}"

    fake = Fake()
    complete_with_retry(
        fake, f"مصطلحات: {NAME} sara@example.com",
        [text_part(f"قال {NAME} وكلمة المرور hunter2secret")])
    blob = fake.seen[0] + fake.seen[1][0]["text"]
    assert NAME not in blob and "hunter2secret" not in blob
    assert "sara@example.com" not in blob


def test_logger_and_audit_scrub():
    from utils.audit import AuditRecord
    from utils.logger import redact_secrets

    out = redact_secrets(
        f"{NAME} sara@example.com 05551234567 "
        r"C:\Users\SaraAli\file.mp4 ghp_abcdefghijklmnopqrstuvwxyz0123456789")
    for leak in (NAME, "sara@example.com", "05551234567", "SaraAli", "ghp_"):
        assert leak not in out
    line = AuditRecord(
        source_name=f"اجتماع {NAME}.mp4",
        job_dir=rf"C:\Users\SaraAli\jobs\اجتماع {NAME}",
        outputs=[f"اجتماع {NAME}.docx"],
        error="فشل sara@example.com 05551234567").as_line()
    blob = json.dumps(line, ensure_ascii=False)
    for leak in (NAME, "SaraAli", "sara@example.com", "05551234567"):
        assert leak not in blob
    assert line["user"].startswith("sha256:")
    assert "egress_categories" in line and "egress_requests" in line


def test_column_name_removed_from_ocr_text_and_glossary():
    from video.redact import find_name_boxes, scrub_person_terms, scrub_text

    def words(texts, line):
        return [{"text": t, "left": float(i * 140), "top": float(line * 30),
                 "width": 120.0, "height": 20.0, "line": (0, 0, line)}
                for i, t in enumerate(texts)]

    rows = (words(["Abdullah", "Omran"], 0) + words(["Afnan", "Alharbi"], 1)
            + words(["Zxqvian", "Blorptastic"], 2))
    _boxes, names = find_name_boxes(rows)
    assert "Zxqvian Blorptastic" in names
    assert "Zxqvian" not in scrub_text(
        "Abdullah Omran\nZxqvian Blorptastic\nحفظ", names)
    terms = scrub_person_terms(
        f"{NAME}، Sara Alharbi، حفظ، Zxqvian Blorptastic، الدرجات")
    assert "Zxqvian" not in terms and NAME not in terms and "حفظ" in terms


# ---------------------------------------------------------------------
def _pipeline(tmp_path, formats=None):
    from core.pipeline import VideoToDocPipeline

    config = AppConfig()
    config.document.anonymize_names = True
    config.document.withhold_sensitive_screens = True
    config.document.export_formats = formats or []
    config.document.export_subtitles = True
    config.document.subtitle_formats = ["srt"]
    fake = SimpleNamespace()
    pipeline = VideoToDocPipeline(
        tmp_path, config=config, ffmpeg=fake, transcriber=fake,
        scene_detector=fake, keyframe_selector=fake, model_manager=fake)
    # محاكاة مراجعة بشرية صريحة قبل التصدير (default-deny بلا مراجعة)
    pipeline.masking_review_callback = lambda *a, **k: True
    return pipeline


def _job(tmp_path, tag, keyframes="missing", fig="original.jpg"):
    job = tmp_path / tag
    _img(job / "keyframes" / "original.jpg", exif=True)
    _img(job / "keyframes" / "redacted.jpg", color=(38, 42, 52))
    (job / "plan.json").write_text(
        _plan(fig=fig).model_dump_json(indent=2), encoding="utf-8")
    (job / "metadata.json").write_text(
        _meta().model_dump_json(indent=2), encoding="utf-8")
    transcript = TranscriptionResult(
        language="ar", full_text_raw="", full_text_clean="",
        segments=[AudioSegment(
            id=1, start=0, end=4, text_raw=f"أنا {NAME} 05551234567",
            text_clean=f"أنا {NAME} 05551234567")])
    (job / "transcription.json").write_text(
        transcript.model_dump_json(indent=2), encoding="utf-8")
    if keyframes == "unsafe":
        entry = {"image_id": 1, "timestamp": 4, "filename": fig,
                 "scene_id": 1, "change_score": 1, "width": 800,
                 "height": 450, "selection_reason": "x",
                 "ocr_text": NAME, "redacted": False, "sensitive": [],
                 "privacy_scanned": False, "redaction_failed": False,
                 "ocr_inconclusive": False}
        (job / "keyframes.json").write_text(json.dumps(
            {"schema_version": "1.3", "keyframes": [entry]},
            ensure_ascii=False), encoding="utf-8")
    elif keyframes == "corrupt":
        (job / "keyframes.json").write_text("{broken", encoding="utf-8")
    elif keyframes == "safe":
        image = job / "keyframes" / fig
        entry = {"image_id": 1, "timestamp": 4, "filename": fig,
                 "scene_id": 1, "change_score": 1, "width": 800,
                 "height": 450, "selection_reason": "x", "ocr_text": "حفظ",
                 "checksum": hashlib.sha256(
                     image.read_bytes()).hexdigest()[:16],
                 "redacted": True, "sensitive": [],
                 "privacy_scanned": True, "redaction_failed": False,
                 "ocr_inconclusive": False,
                 "redaction_algorithm": REDACTION_ALGORITHM_VERSION}
        (job / "keyframes.json").write_text(json.dumps(
            {"schema_version": "1.3", "keyframes": [entry]},
            ensure_ascii=False), encoding="utf-8")
    return job


@pytest.mark.parametrize("keyframes", ["missing", "unsafe", "corrupt"])
def test_rebuild_fail_closed_without_safe_manifest(
        tmp_path, keyframes, monkeypatch):
    # عقد PR #130: بلا إثبات فحص تُعاد إعادة فحص اللقطة قبل البوابة؛
    # وإن تعذّر الإثبات (هنا فحص لا يثبت شيئًا، كما عند غياب
    # Tesseract) تتوقف إعادة البناء صراحة قبل لمس أي مخرج — لا
    # نجاح صامت بمخرجات بلا صور، ولا تمرير للقطة غير مفحوصة.
    # تثبيت الفحص بمحاكاة يجعل الحكم مستقلًا عن توفر Tesseract على
    # منصة CI (كان ينجح على Ubuntu ويفشل على Windows).
    from core.pipeline import VideoToDocPipeline

    monkeypatch.setattr(
        VideoToDocPipeline, "_run_ocr",
        lambda self, keyframes_, images_dir, cancel_token, emit: None)
    job = _job(tmp_path, "job", keyframes)
    original = (job / "keyframes" / "original.jpg").read_bytes()
    with pytest.raises(DocumentGenerationError) as excinfo:
        _pipeline(tmp_path).rebuild_document(job)
    assert "لم تُمسّ المخرجات القائمة" in str(excinfo.value)
    assert "إثبات فحص" in str(excinfo.value)
    # لا مخرج جديد أُنشئ، واللقطة الأصلية كما هي على القرص.
    assert not list(job.glob("*.docx"))
    assert not list(job.glob("*.srt"))
    assert (job / "keyframes" / "original.jpg").read_bytes() == original


def test_rebuild_safe_figure_stripped_of_exif(tmp_path):
    job = _job(tmp_path, "job", "safe")
    out = _pipeline(tmp_path, formats=["html", "pptx", "scorm"]) \
        .rebuild_document(job)
    for path in [out, *job.glob("*.html"), *job.glob("*.pptx"),
                 *job.glob("*.scorm.zip")]:
        assert not _contains(path, MARK), path
        assert not _contains(path, NAME), path


def test_merge_gate_and_stale_destination(tmp_path):
    jobs = [_job(tmp_path, "m1", "unsafe"),
            _job(tmp_path, "m2", "safe", fig="redacted.jpg")]
    original = (jobs[0] / "keyframes" / "original.jpg").read_bytes()
    out = _pipeline(tmp_path).merge_documents(
        jobs, tmp_path / "merged.docx", title="دمج")
    assert not _contains(out, original)
    assert not _contains(out, MARK)
    assert not _contains(out, NAME)
    merged_images = list((tmp_path / "merged_merged" / "keyframes").glob("*"))
    assert [p.name for p in merged_images] == ["p02_redacted.jpg"]


def _symlink_or_skip(link: Path, target: Path) -> None:
    # إنشاء رابط رمزي على Windows يحتاج صلاحية/وضع مطوّر — غيابها
    # تخطٍّ لا فشل (نفس نمط test_model_local_path وtest_release_1_23_0).
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("لا صلاحية لإنشاء رابط رمزي هنا")


def test_collect_images_replaces_stale_and_rejects_symlink(tmp_path):
    from document.merge import MergePart, collect_images

    images = tmp_path / "keyframes"
    _img(images / "used.jpg", color=(10, 20, 30))
    outside = _img(tmp_path / "outside.jpg", exif=True)
    _symlink_or_skip(images / "linked.jpg", outside)
    plan = DocumentPlan(title="t", sections=[DocumentSection(
        title="s", blocks=[
            DocumentBlock(kind="figure", image_id=1,
                          image_filename="used.jpg"),
            DocumentBlock(kind="figure", image_id=2,
                          image_filename="linked.jpg")])])
    target = tmp_path / "target"
    _img(target / "p01_used.jpg", color=(250, 0, 0), exif=True)
    copied = collect_images(
        [MergePart(plan=plan, title="t", images_dir=images, prefix="p01")],
        target)
    assert copied == 1
    assert MARK.encode() not in (target / "p01_used.jpg").read_bytes()
    assert not (target / "p01_linked.jpg").exists()


def test_exporters_strip_exif_symlink_and_traversal(tmp_path):
    images = tmp_path / "keyframes"
    _img(images / "original.jpg", exif=True)
    outside = _img(tmp_path / "outside.jpg", exif=True)
    _symlink_or_skip(images / "linked.jpg", outside)
    from document.exporters.html_export import _render_figure

    traversal = _render_figure(
        DocumentBlock(kind="figure", image_id=1,
                      image_filename="../images/original.jpg",
                      caption="x", ocr_text="حفظ"), images, False)
    assert "../" not in traversal
    assert "keyframes/original.jpg" in traversal
    linked = _render_figure(
        DocumentBlock(kind="figure", image_id=1,
                      image_filename="linked.jpg", caption="x",
                      ocr_text="حفظ"), images, True)
    assert linked == ""
    ctx = ExportContext(
        plan=_plan(), metadata=_meta(f"اجتماع {NAME}.mp4"),
        images_dir=images, base_path=tmp_path / "guide.docx",
        document_config=DocumentConfig())
    written = write_exports(ctx, ["html", "pptx", "scorm", "chapters"])
    assert written
    for path in written:
        assert not _contains(path, MARK), path
        assert not _contains(path, NAME), path


def test_study_pack_export_scrubbed(tmp_path):
    images = tmp_path / "keyframes"
    images.mkdir()
    pack = StudyPack(
        title=f"حزمة {NAME}",
        glossary=[GlossaryTerm(term=NAME, definition="sara@example.com")],
        flashcards=[Flashcard(front=f"من {NAME}؟", back="05551234567")])
    ctx = ExportContext(
        plan=_plan(fig="missing.jpg"), metadata=_meta(), images_dir=images,
        base_path=tmp_path / "guide.docx", document_config=DocumentConfig(),
        options={"study_pack": pack})
    for path in write_exports(ctx, ["study", "flashcards", "scorm"]):
        assert not _contains(path, NAME), path
        assert not _contains(path, "05551234567"), path
        assert not _contains(path, "sara@example.com"), path


def test_cancel_before_exports_writes_nothing(tmp_path):
    images = tmp_path / "keyframes"
    _img(images / "redacted.jpg", color=(38, 42, 52))
    token = CancellationToken()
    token.cancel()
    ctx = ExportContext(
        plan=_plan(fig="redacted.jpg"), metadata=_meta(),
        images_dir=images, base_path=tmp_path / "guide.docx",
        document_config=DocumentConfig(), cancel_token=token)
    with pytest.raises(Exception) as info:
        write_exports(ctx, ["html", "scorm"])
    assert type(info.value).__name__ == "PipelineCancelledError"
    assert not (tmp_path / "guide.html").exists()


def test_atomic_write_enospc_keeps_previous(tmp_path, monkeypatch):
    import document.privacy as privacy

    target = tmp_path / "guide.html"
    target.write_text("OLD-COMPLETE", encoding="utf-8")
    real_replace = privacy.os.replace

    def boom(*_args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(privacy.os, "replace", boom)
    with pytest.raises(OSError) as info:
        atomic_write_text(target, "PARTIAL")
    monkeypatch.setattr(privacy.os, "replace", real_replace)
    assert "امتلأ القرص" in str(info.value)
    assert target.read_text(encoding="utf-8") == "OLD-COMPLETE"
    assert not list(tmp_path.glob("*.part"))


def test_source_fingerprint_middle_edit_differs(tmp_path):
    from utils.fingerprints import source_fingerprint

    head, tail = b"H" * (1 << 20), b"T" * (1 << 20)
    paths = []
    for name, middle in (("a", b"A" * 100000), ("b", b"B" * 100000)):
        folder = tmp_path / name
        folder.mkdir()
        path = folder / "lesson.mp4"
        path.write_bytes(head + middle + tail)
        paths.append(path)
    assert source_fingerprint(paths[0]) != source_fingerprint(paths[1])


def test_resume_swapped_keyframe_not_trusted(tmp_path):
    from config.schemas import KeyframeMetadata
    from config.settings import ClipRange
    from core.job_state import JobManager, Stage

    job_dir = tmp_path / "job"
    _img(job_dir / "keyframes" / "0001.jpg", color=(38, 42, 52))
    source = tmp_path / "lesson.mp4"
    source.write_bytes(b"x" * 5000)
    job = JobManager.create_or_resume(job_dir, source)
    pipe = _pipeline(tmp_path)
    fingerprint = pipe._stage_fp(Stage.KEYFRAMES, source, ClipRange(), None)
    meta = KeyframeMetadata(
        image_id=1, timestamp=4, filename="0001.jpg", scene_id=1,
        change_score=1, width=800, height=450, selection_reason="x",
        checksum=hashlib.sha256(
            (job_dir / "keyframes" / "0001.jpg").read_bytes()
        ).hexdigest()[:16],
        redacted=True, privacy_scanned=True, ocr_text="حفظ",
        redaction_algorithm=REDACTION_ALGORITHM_VERSION)
    job.save_artifact("keyframes", "keyframes.json", json.dumps(
        {"schema_version": "1.3", "keyframes": [meta.model_dump()]},
        ensure_ascii=False), processing_fingerprint=fingerprint)
    job.complete_stage(Stage.KEYFRAMES)
    _img(job_dir / "keyframes" / "0001.jpg", exif=True)  # تبديل بالأصل
    job2 = JobManager.create_or_resume(job_dir, source)
    with pytest.raises(Exception):
        # منتقي وهمي بلا extract: المهم ألا تعود اللقطة المبدّلة موثوقة
        pipe._stage_keyframes(
            job2, source, _meta(), [], job_dir / "keyframes",
            CancellationToken(), lambda *a: None, None, ClipRange())


def test_corrupt_state_quarantines_stale_outputs(tmp_path):
    from core.job_state import JobManager

    job_dir = tmp_path / "job"
    _img(job_dir / "keyframes" / "0001.jpg", exif=True)
    (job_dir / "guide.docx").write_bytes(b"OLD-FINAL")
    (job_dir / "plan.json").write_text("{}", encoding="utf-8")
    (job_dir / "job_state.json").write_text("{broken", encoding="utf-8")
    source = tmp_path / "lesson.mp4"
    source.write_bytes(b"x" * 100)
    JobManager.create_or_resume(job_dir, source)
    assert not (job_dir / "guide.docx").exists()
    assert list(job_dir.glob("stale-*/guide.docx"))


def test_translation_and_study_balance_surface():
    from ai.providers import CreditExhaustedError, ProviderInfo
    from ai.study_builder import StudyBuilder, StudyConfig
    from ai.translator import TranslationConfig, translate_cues

    class Broke:
        info = ProviderInfo("fake", "وهمي", False, "")

        def complete(self, *_a, **_k):
            raise CreditExhaustedError()

    with pytest.raises(CreditExhaustedError):
        translate_cues([(0, 4, "اضغط حفظ")], Broke(), TranslationConfig())
    transcript = TranscriptionResult(
        language="ar", full_text_raw="", full_text_clean="",
        segments=[AudioSegment(id=1, start=0, end=4, text_raw="اضغط حفظ",
                               text_clean="اضغط حفظ")])
    with pytest.raises(CreditExhaustedError):
        StudyBuilder(Broke(), StudyConfig()).build(
            _plan(fig="x.jpg"), transcript, [])


def test_translation_cancel_and_scrub():
    from ai.providers import ProviderInfo
    from ai.translator import TranslationConfig, translate_cues

    class Echo:
        info = ProviderInfo("fake", "وهمي", False, "")

        def complete(self, _s, user, **_k):
            return "\n".join(
                f"{line.split('|')[0]}|{NAME} 05551234567"
                for line in user.splitlines())

    out = translate_cues(
        [(0, 4, "اضغط حفظ")], Echo(),
        TranslationConfig(anonymize_names=True))
    assert NAME not in out[0][2] and "05551234567" not in out[0][2]
    token = CancellationToken()
    token.cancel()
    with pytest.raises(Exception) as info:
        translate_cues([(0, 4, "x")], Echo(), TranslationConfig(),
                       cancel_token=token)
    assert type(info.value).__name__ == "PipelineCancelledError"


def test_direct_document_generator_strips_exif_and_source_name(tmp_path):
    """استدعاء مباشر خارج pipeline: لا EXIF ولا اسم مصدر شخصي في DOCX."""
    from document.word_generator import DocumentGenerator

    images = tmp_path / "keyframes"
    _img(images / "original.jpg", exif=True)
    plan = _plan()
    metadata = _meta(name=f"اجتماع {NAME}.mp4")
    out = tmp_path / "دليل.docx"
    DocumentGenerator(DocumentConfig()).generate(plan, metadata, images, out)
    with zipfile.ZipFile(out) as archive:
        blob = b"".join(archive.read(name) for name in archive.namelist())
    assert MARK.encode() not in blob
    assert NAME.encode("utf-8") not in blob
    # أصل المستدعي لا يُمسّ: التنقية على نسخة داخل المولّد.
    assert NAME in plan.title and NAME in metadata.filename
