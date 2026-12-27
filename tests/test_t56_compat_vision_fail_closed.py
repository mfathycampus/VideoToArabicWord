"""T-56 (2026-12-26): قائمة «المزوّد المتوافق» بلا اسم مزوّد أجنبي،
و«النموذج يقرأ الصور» معطّل افتراضيًا fail-closed لمزوّد سحابي."""
import re

from ai.providers import COMPAT_PRESETS
from config.settings import RewriteSettings


def test_preset_labels_generic_no_brand():
    for preset in COMPAT_PRESETS:
        assert not re.search(r"[A-Za-z]", preset.label), preset
        assert preset.model_hint == ""
        assert preset.key_hint == ""


def test_preset_vision_fail_closed():
    assert all(preset.vision is False for preset in COMPAT_PRESETS)


def test_model_supports_images_default_off():
    assert RewriteSettings().model_supports_images is False


def test_saved_enabled_without_explicit_confirmation_is_turned_off():
    """D-336 عينة T-56: حالة محفوظة مفعّلة في المتوافق والسحابي معًا."""
    settings = RewriteSettings(
        provider="openai_compatible", model_supports_images=True,
        saved_profiles={
            "openai_compatible": {"model_supports_images": True},
            "azure_openai": {"model_supports_images": True},
        })
    assert settings.model_supports_images is False
    assert settings.model_supports_images_confirmed is False
    for profile in settings.saved_profiles.values():
        assert profile["model_supports_images"] is False
        assert profile["model_supports_images_confirmed"] is False


def test_explicitly_confirmed_vision_survives_load():
    settings = RewriteSettings(
        model_supports_images=True, model_supports_images_confirmed=True,
        saved_profiles={"azure_openai": {
            "model_supports_images": True,
            "model_supports_images_confirmed": True}})
    assert settings.model_supports_images is True
    assert settings.saved_profiles["azure_openai"][
        "model_supports_images"] is True


def test_provider_defaults_and_settings_gate_fail_closed():
    from ai.providers import build_provider, provider_from_settings

    assert build_provider("openai_compatible").supports_vision is False
    assert build_provider("azure_openai").supports_vision is False
    for name in ("openai_compatible", "azure_openai"):
        settings = RewriteSettings(
            provider=name, model="m", base_url="https://example.invalid")
        # تفعيل في الذاكرة بلا تأكيد (حالة قديمة) لا يفتح القراءة.
        settings.model_supports_images = True
        provider = provider_from_settings(settings)
        assert provider.supports_vision is False
        assert "الصور لا تُرسل" in provider.info.privacy_note
        settings.model_supports_images_confirmed = True
        provider = provider_from_settings(settings)
        assert provider.supports_vision is True
        # رسالة الحدود تذكر اللقطات صراحة إن فُعّلت بقرار العميل،
        # ولا تدّعي إرسالها سحابيًا (قرار النص-فقط قائم).
        assert "لقطات الشاشة" in provider.info.privacy_note
        assert "لا تُرسل إلى خادم سحابي" in provider.info.privacy_note


def test_local_entity_server_note_mentions_screenshots_when_enabled():
    from ai.providers import OpenAICompatibleProvider

    provider = OpenAICompatibleProvider(
        model="m", base_url="http://127.0.0.1:1234/v1", vision=True)
    assert provider.info.is_local is True
    assert "لقطات الشاشة" in provider.info.privacy_note
    assert "خادم الجهة المحلي" in provider.info.privacy_note


def test_ui_toggle_requires_explicit_confirmation(monkeypatch):
    """D-336: رفض التأكيد يعيد الخيار معطّلًا؛ قبوله وحده يفعّل."""
    pytest = __import__("pytest")
    pytest.importorskip("PyQt6")
    from types import SimpleNamespace

    try:
        from ui import rewrite_panel
    except ImportError as exc:  # بيئة فحص بلا libEGL؛ CI يشغّلها
        pytest.skip(f"Qt غير متاح في بيئة الفحص: {exc}")

    class _Check:
        def __init__(self):
            self.checked = True

        def blockSignals(self, _block):
            pass

        def setChecked(self, value):
            self.checked = value

    panel = rewrite_panel.RewritePanelMixin.__new__(
        rewrite_panel.RewritePanelMixin)
    panel.config = SimpleNamespace(rewrite=RewriteSettings())
    panel.model_vision_check = _Check()
    panel._update_rewrite_note = lambda: None

    monkeypatch.setattr(rewrite_panel, "arabic_question",
                        lambda *a, **k: False)
    panel._on_model_vision_toggled(True)
    assert panel.config.rewrite.model_supports_images is False
    assert panel.config.rewrite.model_supports_images_confirmed is False
    assert panel.model_vision_check.checked is False

    monkeypatch.setattr(rewrite_panel, "arabic_question",
                        lambda *a, **k: True)
    panel._on_model_vision_toggled(True)
    assert panel.config.rewrite.model_supports_images is True
    assert panel.config.rewrite.model_supports_images_confirmed is True

    panel._on_model_vision_toggled(False)
    assert panel.config.rewrite.model_supports_images is False
    assert panel.config.rewrite.model_supports_images_confirmed is False
