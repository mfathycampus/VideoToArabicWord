"""1.16.2: التفريغ يحمّل النموذج من مجلده المحلي لا من مخبأ huggingface_hub.

في 1.16.1 فشل التفريغ بـ E4001 «The cached snapshot … is incomplete» على
نموذجٍ كامل: ‏huggingface_hub 2.x رأى روابط اللقطة الرمزية مفقودة. المجلد
المحلي يُمرَّر إلى faster-whisper مباشرةً فلا يمرّ بالمخبأ أصلًا.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from audio.model_manager import ModelManager

REPO = "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo"
FILES = ("model.bin", "config.json", "tokenizer.json", "vocabulary.json",
         "preprocessor_config.json")


def _hf_cache(root: Path, commit: str = "0a363e9161cbc7ed", *, links: bool = True,
              main: bool = True, missing: tuple = ()) -> Path:
    repo = root / REPO
    snapshot = repo / "snapshots" / commit
    snapshot.mkdir(parents=True)
    (repo / "blobs").mkdir(exist_ok=True)
    for index, name in enumerate(FILES):
        if name in missing:
            continue
        blob = repo / "blobs" / f"{commit}{index}"
        blob.write_bytes(b"x" * 8)
        if links:
            try:
                os.symlink(os.path.relpath(blob, snapshot), snapshot / name)
            except OSError:
                pytest.skip("لا صلاحية لإنشاء روابط رمزية")
        else:
            (snapshot / name).write_bytes(blob.read_bytes())
    if main:
        (repo / "refs").mkdir(exist_ok=True)
        (repo / "refs" / "main").write_text(commit, encoding="utf-8")
    return snapshot


def test_the_model_folder_is_found_through_the_cache_links(tmp_path):
    snapshot = _hf_cache(tmp_path)
    assert ModelManager(tmp_path).local_path("large-v3-turbo") == snapshot


def test_a_plain_copy_without_links_is_found_too(tmp_path):
    snapshot = _hf_cache(tmp_path, links=False)
    assert ModelManager(tmp_path).local_path("large-v3-turbo") == snapshot


def test_large_v3_is_not_mistaken_for_turbo(tmp_path):
    _hf_cache(tmp_path)
    assert ModelManager(tmp_path).local_path("large-v3") is None


def test_an_incomplete_folder_is_not_used(tmp_path):
    _hf_cache(tmp_path, missing=("tokenizer.json",))
    assert ModelManager(tmp_path).local_path("large-v3-turbo") is None


def test_the_snapshot_main_points_to_wins(tmp_path):
    _hf_cache(tmp_path, commit="old", main=False)
    current = _hf_cache(tmp_path, commit="new")
    assert ModelManager(tmp_path).local_path("large-v3-turbo") == current


def test_the_transcriber_loads_the_folder_not_the_name(tmp_path, monkeypatch):
    pytest.importorskip("faster_whisper")
    from audio import transcriber as module
    from config.settings import TranscriptionConfig

    snapshot = _hf_cache(tmp_path)
    seen = {}

    class FakeModel:
        def __init__(self, reference, **kwargs):
            seen["reference"] = reference
            seen["local_files_only"] = kwargs.get("local_files_only")

    monkeypatch.setattr(module, "WhisperModel", FakeModel)
    config = TranscriptionConfig(model_size="large-v3-turbo", download_root=tmp_path)
    module.TranscriptionEngine(config)._load_model("cpu", "int8")
    assert Path(seen["reference"]) == snapshot
    assert seen["local_files_only"] is True


# ---------------------------------------------------------------------
# 1.22.10: لقطة ناقصة = غير متوفّرة. تعريفٌ واحدٌ لـ«متوفّر»
# ---------------------------------------------------------------------
# العطل كما وقع عند المالك (18 نوفمبر 2026): ``is_available`` كانت تكتفي
# بوجود ``model.bin``، و``local_path`` تشترط ``config.json`` و
# ``tokenizer.json`` معه. فحين نقصت اللقطة قالت الأولى «متوفّر محليًا»
# فلم يُنزَّل شيء، ثم عادت الثانية بـ ``None`` فسقط التحميل إلى الاسم،
# فرمى huggingface_hub بالإنجليزية:
#   E4001 … The cached snapshot … is incomplete: 5 file(s) are missing
# بعد أن استُخرج الصوت وضاع وقت المستخدم.

def test_an_incomplete_snapshot_is_not_available(tmp_path):
    _hf_cache(tmp_path, links=False, missing=("config.json", "tokenizer.json"))
    manager = ModelManager(tmp_path)
    assert manager.is_available("large-v3-turbo") is False
    assert manager.local_path("large-v3-turbo") is None


def test_an_incomplete_snapshot_is_named_as_such_not_as_missing(tmp_path):
    """«ناقص» و«غير مثبّت» حالتان مختلفتان: إكمالٌ مقابل تنزيلٍ كامل."""
    from core.exceptions import ModelUnavailableError

    snapshot = _hf_cache(tmp_path, links=False,
                         missing=("config.json", "tokenizer.json"))
    manager = ModelManager(tmp_path)
    assert manager.incomplete_path("large-v3-turbo") == snapshot
    assert manager.missing_files(snapshot) == ["config.json", "tokenizer.json"]

    with pytest.raises(ModelUnavailableError) as excinfo:
        manager.ensure_available("large-v3-turbo", allow_download=False)
    text = str(excinfo.value)
    assert "ناقصة" in text and "config.json" in text
    assert str(snapshot) in text                      # أين، لا «في مكان ما»


def test_an_incomplete_snapshot_is_completed_with_permission(tmp_path, monkeypatch):
    """بإذن التنزيل تُكمَل اللقطة الناقصة عند المعالجة، لا عند الإقلاع."""
    snapshot = _hf_cache(tmp_path, links=False,
                         missing=("config.json", "tokenizer.json"))
    manager = ModelManager(tmp_path)
    monkeypatch.setattr(manager, "free_space_gb", lambda: 100.0)

    def fake_download(name):
        for missing in ("config.json", "tokenizer.json"):
            (snapshot / missing).write_bytes(b"x" * 8)

    monkeypatch.setattr(manager, "_download", fake_download)
    manager.ensure_available("large-v3-turbo", allow_download=True)
    assert manager.is_available("large-v3-turbo") is True
    assert manager.local_path("large-v3-turbo") == snapshot


def test_a_complete_snapshot_stays_available(tmp_path):
    _hf_cache(tmp_path, links=False)
    manager = ModelManager(tmp_path)
    assert manager.is_available("large-v3-turbo") is True
    assert manager.incomplete_path("large-v3-turbo") is None


def test_the_doctor_reports_an_incomplete_model(tmp_path, monkeypatch):
    """نموذج ناقص عند الإقلاع: تحذير يُسمّي الناقص، لا منعٌ من البدء.

    رُصد عند المالك (21 ديسمبر 2026): كل تثبيت جديد يفتح تلقائيًا على
    «1 problem blocking startup» للقطة مخبأ ناقصة، فلا يصل إلى
    البرنامج — مع أن إكمال النموذج يحدث داخله بإذن عند أول معالجة.
    منع الإقلاع يمنع الوصول إلى الإصلاح نفسه.
    """
    import audio.model_manager as mm
    from utils.deps import check_transcription_model

    _hf_cache(tmp_path, links=False, missing=("config.json",))
    monkeypatch.setattr(mm, "default_cache_root", lambda: tmp_path)
    result = check_transcription_model()
    assert result.ok is True                            # لا يمنع البدء
    assert "config.json" in result.detail and str(tmp_path) in result.detail
    assert result.fix                                   # يقول ماذا يفعل


def test_an_incomplete_model_does_not_block_startup(tmp_path, monkeypatch):
    """تشخيص كامل بلقطة ناقصة وحدها = بيئة جاهزة للإقلاع.

    بقية الفحوصات تُستبدل بنتائج سليمة حتى يكون النموذج الناقص هو
    المتغيّر الوحيد — كما في لقطة المالك: كل شيء [OK] إلا النموذج.
    """
    import audio.model_manager as mm
    from utils import deps

    # لقطة المالك حرفيًا: الملفّات الثلاثة روابط رمزية مكسورة، فالناقص
    # model.bin وconfig.json وtokenizer.json معًا.
    snapshot = _hf_cache(tmp_path, links=True)
    for blob in (tmp_path / REPO / "blobs").iterdir():
        blob.unlink()
    assert not (snapshot / "model.bin").is_file()
    monkeypatch.setattr(mm, "default_cache_root", lambda: tmp_path)
    def healthy(name):
        return lambda *a, **k: deps.CheckResult(name, True, "")
    for attr in ("check_python_version", "check_environment_isolation",
                 "check_docx_package", "check_vad_asset",
                 "check_license_verifier", "check_ocr_binary",
                 "check_disk_space", "check_write_access"):
        monkeypatch.setattr(deps, attr, healthy(attr))
    for attr in ("check_imports", "check_binaries", "check_export_extras"):
        monkeypatch.setattr(deps, attr, lambda *a, **k: [])
    diagnosis = deps.diagnose()
    assert diagnosis.ok is True
    assert diagnosis.failures == []
    assert "blocking startup" not in deps.format_report(diagnosis)


def test_the_doctor_is_quiet_about_a_model_not_downloaded_yet(tmp_path, monkeypatch):
    """الغياب التامّ ليس عطلًا: أوّل تشغيلٍ ينزّله بإذن المستخدم."""
    import audio.model_manager as mm
    from utils.deps import check_transcription_model

    monkeypatch.setattr(mm, "default_cache_root", lambda: tmp_path)
    assert check_transcription_model().ok is True


def test_a_missing_model_is_not_called_incomplete(tmp_path):
    manager = ModelManager(tmp_path)
    assert manager.is_available("large-v3-turbo") is False
    assert manager.incomplete_path("large-v3-turbo") is None


def test_the_pipeline_checks_the_model_before_extracting_audio(tmp_path):
    """فحصُ النموذج في مرحلة التحقّق، لا بعد دقائق من الاستخراج."""
    from core.exceptions import ModelUnavailableError
    from core.pipeline import VideoToDocPipeline

    _hf_cache(tmp_path, links=False, missing=("config.json",))
    pipeline = VideoToDocPipeline.__new__(VideoToDocPipeline)
    pipeline.model_manager = ModelManager(tmp_path)

    class _Whisper:
        engine = "faster-whisper"
        model_size = "large-v3-turbo"

    pipeline.config = type("C", (), {"whisper": _Whisper()})()
    with pytest.raises(ModelUnavailableError):
        pipeline._require_transcription_model(allow_download=False)
    # بإذن التنزيل تمضي المرحلة: الإكمال شأن مرحلة التفريغ بتقدّمها.
    pipeline._require_transcription_model(allow_download=True)


def test_an_injected_model_manager_without_the_check_is_not_a_failure():
    """فحصٌ مبكّر لا بوّابة: البوّابة ``ensure_available`` في مرحلة التفريغ.

    مديرُ نماذج مُحقَن (ADR-008) قد لا يعرض ``is_available``؛ وإسقاطُ عمل
    المستخدم على واجهةٍ ناقصة في مُحقَنٍ بديل خطأ، فيمضي إلى البوّابة.
    """
    from core.pipeline import VideoToDocPipeline

    class _OldStub:
        def ensure_available(self, *a, **k): ...

    pipeline = VideoToDocPipeline.__new__(VideoToDocPipeline)
    pipeline.model_manager = _OldStub()

    class _Whisper:
        engine = "faster-whisper"
        model_size = "large-v3-turbo"

    pipeline.config = type("C", (), {"whisper": _Whisper()})()
    pipeline._require_transcription_model(allow_download=False)   # لا يرفع


def test_without_a_local_folder_the_name_is_used(tmp_path, monkeypatch):
    pytest.importorskip("faster_whisper")
    from audio import transcriber as module
    from config.settings import TranscriptionConfig

    seen = {}
    monkeypatch.setattr(module, "WhisperModel",
                        lambda reference, **_: seen.setdefault("reference", reference))
    config = TranscriptionConfig(model_size="large-v3-turbo", download_root=tmp_path)
    module.TranscriptionEngine(config)._load_model("cpu", "int8")
    assert seen["reference"] == "large-v3-turbo"


# ---------------------------------------------------------------------
# 24 ديسمبر 2026: روابط لقطة مكسورة وبياناتها في blobs
# ---------------------------------------------------------------------
# العطل عند المالك على v1.30.4: التصميم الجديد وصل، وعند إعادة نفس
# المحاضرة طلب البرنامج تنزيل النموذج رغم أنه منزَّل، ثم فشل التنزيل
# بـ Unable to open file 'model.bin' في مجلد اللقطة. snapshot_download
# يرى الرابط المكسور موجودًا فيتخطّاه، فلا يُصلح التنزيل شيئًا.

def _break_links(snapshot: Path, root: Path) -> None:
    """روابط تشير إلى أسماء blobs حقيقية لكن بمسار لا يُفتح."""
    for entry in snapshot.iterdir():
        if entry.is_symlink():
            blob_name = Path(os.readlink(entry)).name
            entry.unlink()
            os.symlink(str(root / "gone" / blob_name), entry)


def test_broken_snapshot_links_are_repaired_from_blobs_without_download(
        tmp_path, monkeypatch):
    snapshot = _hf_cache(tmp_path, links=True)
    _break_links(snapshot, tmp_path)
    manager = ModelManager(tmp_path)
    assert manager.is_available("large-v3-turbo") is False

    def no_download(name):  # الإصلاح محلي: أي تنزيل هنا فشل اختبار
        raise AssertionError("نُزّل رغم وجود البيانات في blobs")

    monkeypatch.setattr(manager, "_download", no_download)
    manager.ensure_available("large-v3-turbo", allow_download=True)
    assert manager.is_available("large-v3-turbo") is True
    assert manager.local_path("large-v3-turbo") == snapshot
    assert (snapshot / "model.bin").read_bytes() == b"x" * 8


def test_broken_links_with_missing_blobs_are_cleared_for_redownload(
        tmp_path, monkeypatch):
    snapshot = _hf_cache(tmp_path, links=True)
    for blob in (tmp_path / REPO / "blobs").iterdir():
        blob.unlink()
    manager = ModelManager(tmp_path)
    monkeypatch.setattr(manager, "free_space_gb", lambda: 100.0)

    def fake_download(name):
        # ما يفعله snapshot_download بعد زوال الروابط المكسورة:
        # يعيد إنشاء ملفّات اللقطة (من blobs جديدة أو الشبكة).
        for file_name in FILES:
            target = snapshot / file_name
            if target.is_symlink() or not target.exists():
                if target.is_symlink():
                    target.unlink()
                target.write_bytes(b"x" * 8)

    monkeypatch.setattr(manager, "_download", fake_download)
    manager.ensure_available("large-v3-turbo", allow_download=True)
    assert manager.is_available("large-v3-turbo") is True


def test_repair_never_touches_healthy_files_or_other_models(tmp_path):
    snapshot = _hf_cache(tmp_path, links=False)
    manager = ModelManager(tmp_path)
    assert manager.repair_broken_links("large-v3-turbo") == 0
    assert (snapshot / "model.bin").read_bytes() == b"x" * 8
    # نموذج آخر لا يمسّ لقطات هذا النموذج ولو كُسرت روابطها.
    _hf_cache(tmp_path, commit="other", links=True)
    assert manager.repair_broken_links("large-v3") == 0


def test_a_download_that_leaves_the_model_unopenable_is_not_success(
        tmp_path, monkeypatch):
    manager = ModelManager(tmp_path)
    monkeypatch.setattr(manager, "free_space_gb", lambda: 100.0)
    monkeypatch.setattr(manager, "_download", lambda name: None)
    from core.exceptions import ModelUnavailableError

    with pytest.raises(ModelUnavailableError, match="غير قابلة للفتح"):
        manager.ensure_available("large-v3-turbo", allow_download=True)
