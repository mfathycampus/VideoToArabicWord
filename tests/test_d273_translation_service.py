"""D-273: ترجمة SRT/VTT لا تموت صامتة لعميل برصيد باقة بلا مفتاح.

T-66 حيًا: الإنجليزية مفعّلة، اكتمال 100%، صفر ملف مترجم. السبب أن
الترجمة اعتمدت مزوّد الحزمة التعليمية (محلي افتراضيًا) أو الصياغة
المفعّلة فقط، ولم تصل أبدًا إلى «معين المُدار» برصيد الباقة.
"""
from ai.providers import ProviderInfo
from ai.translation_provider import resolve_translation_service
from config.settings import AppConfig
from utils.egress_notice import cloud_egress_labels


class _Provider:
    info = ProviderInfo("fake", "وهمي", False, "")

    def __init__(self, available=True):
        self._available = available

    def is_available(self):
        return self._available

    def complete(self, _system, user, **_kwargs):
        lines = [line for line in user.splitlines()
                 if line.split("|", 1)[0].isdigit()]
        return "\n".join(
            f"{line.split('|', 1)[0]}|Translated {line.split('|', 1)[0]}"
            for line in lines)


def _config():
    config = AppConfig()
    config.document.translate_to = ["en"]
    config.study.enabled = False
    config.study.provider = "ollama"      # غير مثبّت على جهاز العميل
    config.study.base_url = "http://127.0.0.1:9"
    config.rewrite.enabled = False        # الافتراضي
    return config


def test_managed_credit_is_reached_when_study_and_rewrite_unavailable():
    managed = _Provider()
    service = resolve_translation_service(
        _config(), managed_allowed=True, managed_provider=managed)
    assert service.available and service.source == "managed"
    assert service.provider is managed


def test_no_service_anywhere_gives_arabic_fix_not_silence():
    service = resolve_translation_service(
        _config(), managed_allowed=False)
    assert not service.available
    assert "غير مهيّأة" in service.unavailable_reason_ar
    assert "الإعدادات" in service.unavailable_reason_ar


def test_policy_cloud_lock_blocks_managed_fallback():
    config = _config()
    config.policy_locked = {"allow_cloud_ai": "سياسة الجهاز"}
    service = resolve_translation_service(
        config, managed_allowed=True, managed_provider=_Provider())
    assert not service.available


def test_enabled_rewrite_provider_wins_over_managed(monkeypatch):
    import ai.providers as providers

    rewrite_provider = _Provider()
    monkeypatch.setattr(
        providers, "provider_from_settings",
        lambda settings: rewrite_provider
        if settings.provider == "anthropic" else _Provider(False))
    config = _config()
    config.rewrite.enabled = True
    config.rewrite.provider = "anthropic"
    service = resolve_translation_service(
        config, managed_allowed=True, managed_provider=_Provider())
    assert service.source == "rewrite"


def test_egress_label_names_managed_when_translation_uses_it(monkeypatch):
    import licensing.app_gate as app_gate
    import ai.providers as providers

    monkeypatch.setattr(app_gate, "managed_allowed", lambda: True)
    monkeypatch.setattr(
        providers, "build_provider", lambda _name: _Provider())
    labels = cloud_egress_labels(_config())
    assert labels["translation"] == "معين المُدار"


def test_pipeline_writes_translated_srt_via_managed(tmp_path, monkeypatch):
    import licensing.app_gate as app_gate
    import ai.providers as providers
    from config.schemas import AudioSegment, TranscriptionResult
    from core.pipeline_outputs import OutputsMixin

    monkeypatch.setattr(app_gate, "managed_allowed", lambda: True)
    monkeypatch.setattr(app_gate, "feature_allowed", lambda _f: True)
    monkeypatch.setattr(
        providers, "build_provider", lambda _name: _Provider())

    class Host(OutputsMixin):
        def __init__(self):
            self.config = _config()
            self.config.document.subtitle_formats = ["srt", "vtt"]
            self.last_notes = []

    host = Host()
    transcript = TranscriptionResult(
        language="ar", full_text_raw="", full_text_clean="",
        segments=[AudioSegment(
            id=1, start=0, end=2, text_raw="مرحبًا",
            text_clean="مرحبًا", words=[], speaker=None)])
    host._write_translations(transcript, tmp_path / "درس.docx", None)

    srt = tmp_path / "درس.en.srt"
    vtt = tmp_path / "درس.en.vtt"
    assert srt.is_file() and vtt.is_file()
    assert "Translated 1" in srt.read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:02,000" in srt.read_text(
        encoding="utf-8")
    assert not any("غير متاحة" in note for note in host.last_notes)
