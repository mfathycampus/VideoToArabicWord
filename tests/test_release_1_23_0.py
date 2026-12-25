"""1.23.0 — المرحلة 0 من خطة 18 نوفمبر: إغلاق حالات عدم اليقين في الخصوصية.

1. OCR ناجح بلا كلمة واحدة ليس «فُحصت ونظيفة» بل «غير حاسم».
2. كل وصول إلى ناتج مسجّل يُفحص احتواؤه قبل ``exists/stat/hash/read``.
3. نصّ الموافقة لا يَعِد بصور مطموسة كلّها والاستثناء مفعّل.
4. سجلّ التدقيق يحمل ``egress_status`` ثلاثيًّا صريحًا.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ai.providers import ProviderInfo


# ── 1. الحالة الثلاثية لفحص اللقطة ───────────────────────────────────
def _frame(image_id, **flags):
    from config.schemas import REDACTION_ALGORITHM_VERSION, KeyframeMetadata
    if flags.get("privacy_scanned") or flags.get("redacted"):
        flags.setdefault("redaction_algorithm",
                         REDACTION_ALGORITHM_VERSION)
    return KeyframeMetadata(image_id=image_id, timestamp=10.0 * image_id,
                            filename=f"{image_id:04d}.jpg", scene_id=image_id,
                            change_score=0.5, width=10, height=10,
                            selection_reason="stable_frame", **flags)


def test_scan_status_is_explicit():
    assert _frame(1).scan_status == "unscanned"
    assert _frame(1, privacy_scanned=True).scan_status == "scanned"
    assert _frame(1, privacy_scanned=True,
                  ocr_inconclusive=True).scan_status == "inconclusive"
    assert _frame(1, privacy_scanned=True,
                  redaction_failed=True).scan_status == "failed"


def test_old_keyframes_load_as_not_inconclusive():
    from config.schemas import KeyframeMetadata
    raw = _frame(1, privacy_scanned=True).model_dump()
    raw.pop("ocr_inconclusive")
    assert KeyframeMetadata(**raw).ocr_inconclusive is False


class _Doc:
    def __init__(self, **kw):
        self.withhold_sensitive_screens = True
        self.anonymize_names = False
        self.__dict__.update(kw)


def _media_host(**document):
    from config.settings import AppConfig
    from core.pipeline_media import MediaStagesMixin

    host = MediaStagesMixin.__new__(MediaStagesMixin)
    host.config = AppConfig()
    for key, value in document.items():
        setattr(host.config.document, key, value)
    return host


class _Token:
    def raise_if_cancelled(self):
        pass


@pytest.mark.parametrize("anonymize", [False, True])
def test_ocr_with_zero_words_is_inconclusive(tmp_path, monkeypatch, anonymize):
    import video.ocr as ocr
    from PIL import Image

    monkeypatch.setattr(ocr, "is_available", lambda: True)
    monkeypatch.setattr(ocr, "_ocr_tsv",
                        lambda path, timeout, **_kw: ("", 1.0))
    frames = [_frame(1)]
    Image.new("RGB", (40, 40), (0, 0, 0)).save(tmp_path / frames[0].filename)
    host = _media_host(anonymize_names=anonymize)
    host._run_ocr(frames, tmp_path, _Token(), lambda *a: None)
    assert frames[0].privacy_scanned and frames[0].ocr_inconclusive
    assert frames[0].scan_status == "inconclusive"


def test_ocr_with_words_is_not_inconclusive(tmp_path, monkeypatch):
    import video.ocr as ocr

    monkeypatch.setattr(ocr, "is_available", lambda: True)
    words = [{"text": "Lesson", "conf": 90.0, "line": (1, 1, 1),
              "left": 0, "top": 0, "width": 5, "height": 5}]
    monkeypatch.setattr(ocr, "extract_text_and_words",
                        lambda path, timeout_seconds=20.0: ocr.OcrResult(("Lesson", words)))
    frames = [_frame(1)]
    from PIL import Image

    Image.new("RGB", (40, 40), (0, 0, 0)).save(tmp_path / frames[0].filename)
    host = _media_host(anonymize_names=False)
    host._run_ocr(frames, tmp_path, _Token(), lambda *a: None)
    assert frames[0].scan_status == "scanned"


def _outputs(**document):
    from config.settings import AppConfig
    from core.pipeline_outputs import OutputsMixin

    host = OutputsMixin.__new__(OutputsMixin)
    host.config = AppConfig()
    for key, value in document.items():
        setattr(host.config.document, key, value)
    host._plan_notes = []
    return host


def test_inconclusive_frames_are_withheld_with_anonymization():
    host = _outputs(anonymize_names=True)
    frames = [_frame(1, redacted=True, privacy_scanned=True),
              _frame(2, redacted=True, privacy_scanned=True, ocr_inconclusive=True)]
    kept = host._withhold_sensitive(frames)
    assert [k.image_id for k in kept] == [1]
    assert any("غير حاسم" in n for n in host._plan_notes)


def test_inconclusive_frames_stay_locally_without_anonymization():
    """صورةٌ بلا نصّ غالبًا مخطّط أو وجه المحاضر — تبقى في المستند المحلي."""
    host = _outputs(anonymize_names=False)
    frames = [_frame(1, privacy_scanned=True),
              _frame(2, privacy_scanned=True, ocr_inconclusive=True)]
    assert host._withhold_sensitive(frames) == frames


def test_org_override_keeps_inconclusive_frames():
    host = _outputs(anonymize_names=True)
    host.config.rewrite.send_unredacted_images = True
    frames = [_frame(1, redacted=True, privacy_scanned=True, ocr_inconclusive=True)]
    assert host._withhold_sensitive(frames) == frames


def _vision_plan(tmp_path, monkeypatch, *, is_local, inconclusive_ids):
    from ai import providers
    from config.settings import AppConfig
    from core.pipeline_outputs import OutputsMixin
    from tests.test_visual_author import REPLY, FakeVision, _frames, _transcript

    frames = _frames(tmp_path, 3)
    from config.schemas import REDACTION_ALGORITHM_VERSION

    for frame in frames:
        frame.privacy_scanned = True
        frame.redaction_algorithm = REDACTION_ALGORITHM_VERSION
        frame.ocr_inconclusive = frame.image_id in inconclusive_ids
    fake = FakeVision([REPLY] + [{"title": "قسم", "summary": "",
                                  "paragraphs": ["فقرة."]}] * 5)
    fake.info = ProviderInfo(name="anthropic", label_ar="Claude", is_local=is_local,
                             privacy_note="")
    monkeypatch.setattr(providers, "provider_from_settings", lambda s: fake)

    class Host(OutputsMixin):
        def __init__(self):
            self.config = AppConfig()
            self.config.rewrite.enabled = True
            self.config.rewrite.send_images = True
            self.config.rewrite.send_images_opt_in = True
            # الحجب وحده: الإخفاء يحجب «غير الحاسم» عن المستند كلّه (أعلاه).
            self.config.document.anonymize_names = False
            self.config.document.withhold_sensitive_screens = True

    class Meta:
        has_video = True
        duration_seconds = 60.0

    host = Host()
    host._build_plan(_transcript([(1.0, "نص")]), frames, tmp_path / "ملف.mp4",
                     Meta(), lambda *a: None, images_dir=tmp_path)
    images = sum(1 for _system, prompt in fake.calls if isinstance(prompt, list)
                 for part in prompt if part.get("type") == "image")
    return host, images


def test_no_frames_reach_a_cloud_provider(tmp_path, monkeypatch):
    """قرار النص-فقط: صفر صورة سحابيًا، لا «غير الحاسم» وحده."""
    host, images = _vision_plan(tmp_path, monkeypatch, is_local=False,
                                inconclusive_ids={2})
    assert images == 0


def test_local_provider_still_sees_inconclusive_frames(tmp_path, monkeypatch):
    host, images = _vision_plan(tmp_path, monkeypatch, is_local=True,
                                inconclusive_ids={2})
    assert images == 3
    assert not any("غير حاسم" in n for n in host._plan_notes)


# ── 2. احتواء مسارات النواتج ─────────────────────────────────────────
def _ref(filename, path):
    from core.job_state import ArtifactRef, file_checksum

    return ArtifactRef(filename=filename, checksum=file_checksum(path),
                       created_at="2026-11-30T00:00:00+00:00")


def _tamper(job, key, filename):
    target = Path(filename)
    target_path = target if target.is_absolute() else job.job_dir / target
    job.state.artifacts[key] = _ref(filename, target_path)


def _new_job(tmp_path):
    from core.job_state import JobManager

    source = tmp_path / "v.mp4"
    source.write_bytes(b"x")
    return JobManager.create_or_resume(tmp_path / "job", source)


@pytest.mark.parametrize("escape", ["../outside.json", "ABS"])
def test_internal_artifact_outside_job_dir_is_never_hashed(tmp_path, monkeypatch,
                                                         escape):
    from core import job_state
    from core.job_state import ArtifactMissingError

    job = _new_job(tmp_path)
    job.save_artifact("plan", "plan.json", json.dumps({"ok": 1}))
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"secret": 1}), encoding="utf-8")
    _tamper(job, "plan", str(outside) if escape == "ABS" else escape)

    hashed = []
    real = job_state.file_checksum
    monkeypatch.setattr(job_state, "file_checksum",
                        lambda p: hashed.append(Path(p)) or real(p))
    assert job.has_artifact("plan") is False
    with pytest.raises(ArtifactMissingError):
        job.load_artifact("plan")
    assert outside not in [Path(p).resolve() for p in hashed]


def test_symlink_escaping_job_dir_is_rejected(tmp_path):
    job = _new_job(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    link = job.job_dir / "plan.json"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("لا صلاحية لإنشاء رابط رمزي هنا")
    job.state.artifacts["plan"] = _ref("plan.json", outside)
    assert job.has_artifact("plan") is False


def test_external_outputs_registered_absolute_still_resume(tmp_path):
    """المستند يُسجَّل بمسار مطلق في مجلد الإخراج عمدًا — لا يُكسر الاستئناف."""
    job = _new_job(tmp_path)
    docx = tmp_path / "out" / "د.docx"
    docx.parent.mkdir()
    docx.write_bytes(b"PK")
    job.register_artifact("document", docx)
    assert job.has_artifact("document") is True


def test_inside_artifacts_still_load(tmp_path):
    job = _new_job(tmp_path)
    job.save_artifact("plan", "plan.json", json.dumps({"ok": 1}))
    assert job.has_artifact("plan") and job.load_artifact("plan") == {"ok": 1}


# ── 3. نصّ الموافقة ─────────────────────────────────────────────────
def _egress_config(**rewrite):
    from config.settings import AppConfig

    config = AppConfig()
    config.rewrite.send_images = True
    config.rewrite.send_images_opt_in = True
    config.document.anonymize_names = True
    for key, value in rewrite.items():
        setattr(config.rewrite, key, value)
    return config


def test_consent_promises_blurred_images_only_without_override():
    from utils.egress_notice import describe_egress

    text = describe_egress(_egress_config(), "Claude")
    assert "النسخ المطموسة نفسها" in text


def test_consent_does_not_contradict_the_override_warning():
    from utils.egress_notice import describe_egress

    text = describe_egress(_egress_config(send_unredacted_images=True), "Claude")
    assert "النسخ المطموسة نفسها" not in text
    assert "send_unredacted_images" in text and "راجعها قبل التوزيع" in text


# ── 4. حالة الخروج الثلاثية ─────────────────────────────────────────
def _audit_line(tmp_path, monkeypatch, *, provider, egress):
    from ai import providers
    from config.settings import AppConfig
    from utils import audit

    monkeypatch.setenv("VTAD_AUDIT_DIR", str(tmp_path / "central"))
    if isinstance(egress, Exception):
        def broken():
            raise egress
        monkeypatch.setattr(providers, "egress_report", broken)
    else:
        monkeypatch.setattr(providers, "egress_report", lambda: egress)
    config = AppConfig()
    if provider:
        config.rewrite.enabled = True
        config.rewrite.provider = provider
    source = tmp_path / "د.mp4"
    source.write_bytes(b"x")
    with audit.record_job(config, source, tmp_path / "job", enabled=True):
        pass
    return json.loads((tmp_path / "central" / audit.AUDIT_FILENAME)
                      .read_text(encoding="utf-8").strip().splitlines()[-1])


def test_egress_status_sent(tmp_path, monkeypatch):
    line = _audit_line(tmp_path, monkeypatch, provider="anthropic",
                       egress={"sent": True, "providers": ["anthropic"],
                               "attempts": ["anthropic"], "images": 0})
    assert line["egress_status"] == "sent"


def test_egress_status_not_sent_despite_permitted_provider(tmp_path, monkeypatch):
    line = _audit_line(tmp_path, monkeypatch, provider="anthropic",
                       egress={"sent": False, "providers": [],
                               "attempts": [], "images": 0})
    assert line["egress_status"] == "not_sent"
    assert line["text_left_device"] is False


def test_egress_status_unknown_when_report_fails(tmp_path, monkeypatch):
    line = _audit_line(tmp_path, monkeypatch, provider="anthropic",
                       egress=RuntimeError("x"))
    assert line["egress_status"] == "unknown"
    # التوافق: الحقل القديم يبقى تقديرًا تحفّظيًّا لا نفيًا.
    assert line["text_left_device"] is True


def test_egress_status_not_sent_when_no_cloud_was_permitted(tmp_path, monkeypatch):
    line = _audit_line(tmp_path, monkeypatch, provider=None,
                       egress=RuntimeError("x"))
    assert line["egress_status"] == "not_sent"
    assert line["text_left_device"] is False
