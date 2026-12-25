"""قرار 2026-12-25: اللقطات لا تغادر الجهاز إلا بموافقة صريحة."""
from types import SimpleNamespace

from config.settings import AppConfig, drop_superseded_defaults, send_images_opted_in
from utils.egress_notice import describe_egress


def test_images_are_off_by_default_and_egress_is_text_and_local_ocr_only():
    config = AppConfig()
    assert config.rewrite.send_images is False
    assert config.rewrite.send_images_opt_in is False
    assert send_images_opted_in(config.rewrite) is False
    text = describe_egress(config, "معين المُدار")
    assert "نص الشاشة المقروء محليًا" in text
    assert "لا يُرسل الفيديو ولا الصوت ولا لقطات الشاشة" in text
    assert "لقطات الشاشة المختارة (الوضع المرئي)" not in text


def test_legacy_true_without_explicit_opt_in_is_migrated_off():
    data = {"rewrite": {"send_images": True}}
    dropped = drop_superseded_defaults(data)
    assert data["rewrite"]["send_images"] is False
    assert any("send_images" in item for item in dropped)


def test_explicit_opt_in_is_preserved_and_disclosed():
    data = {"rewrite": {"send_images": True, "send_images_opt_in": True}}
    assert drop_superseded_defaults(data) == []
    assert data["rewrite"]["send_images"] is True
    config = AppConfig()
    config.rewrite.send_images = True
    config.rewrite.send_images_opt_in = True
    assert send_images_opted_in(config.rewrite) is True
    assert "لقطات الشاشة المختارة (الوضع المرئي)" in describe_egress(
        config, "معين المُدار")


def test_programmatic_legacy_flag_alone_never_authorizes_images():
    rewrite = SimpleNamespace(send_images=True)
    assert send_images_opted_in(rewrite) is False
