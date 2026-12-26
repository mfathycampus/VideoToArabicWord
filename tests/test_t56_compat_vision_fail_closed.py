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
