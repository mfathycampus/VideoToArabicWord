"""قرار محمد 2026-12-25 (D-29) يلغي opt-in اللقطات في #107.

الصوت والفيديو والصور لا تخرج أبدًا، حتى لو حمل ملف إعداد قديم
``send_images`` و``send_images_opt_in`` معًا: الصور تُقرأ محليًا،
وللمعالجة يخرج النص فقط.
"""
from types import SimpleNamespace

from config.settings import AppConfig
from utils.egress_notice import describe_egress


def test_egress_is_text_and_local_ocr_only():
    config = AppConfig()
    text = describe_egress(config, "معين المُدار")
    assert "نصّ الشاشة المقروء محليًا" in text
    assert "لا يُرسل الفيديو ولا الصوت ولا صور الشاشة" in text
    assert "لقطات الشاشة المختارة (الوضع المرئي)" not in text


def test_legacy_opt_in_never_authorizes_cloud_images():
    config = AppConfig()
    config.rewrite.send_images = True
    config.rewrite.send_images_opt_in = True
    text = describe_egress(config, "معين المُدار")
    assert "لا يُرسل الفيديو ولا الصوت ولا صور الشاشة" in text
    assert "لقطات الشاشة المختارة (الوضع المرئي)" not in text


def test_legacy_flag_alone_never_authorizes_images():
    config = AppConfig()
    config.rewrite = SimpleNamespace(send_images=True,
                                     send_images_opt_in=True)
    assert "لا يُرسل الفيديو ولا الصوت ولا صور الشاشة" in describe_egress(
        config, "معين المُدار")
