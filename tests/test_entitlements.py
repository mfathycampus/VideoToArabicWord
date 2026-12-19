"""صلاحيات الباقات: المجانية Word فقط، والتعليمية وحدها SCORM."""
from licensing.entitlements import (can_export, feature_allowed, resolve,
                                    upgrade_message)


def test_free_is_word_only_watermarked():
    ent = resolve("free")
    assert can_export(ent, "docx") and can_export(ent, "word")
    for fmt in ("pdf", "html", "pptx", "scorm", "study", "flashcards"):
        assert not can_export(ent, fmt), fmt
    assert ent["watermark"] and ent["devices"] == 1
    assert ent["managed_minutes"] == 30
    for feature in ("scorm", "education", "batch", "translation"):
        assert not feature_allowed(ent, feature), feature


def test_basic_all_exports_but_no_education():
    ent = resolve("solo")
    for fmt in ("docx", "pdf", "html", "pptx", "chapters"):
        assert can_export(ent, fmt), fmt
    assert not can_export(ent, "scorm")
    assert not ent["watermark"] and ent["devices"] == 2
    assert feature_allowed(ent, "batch")


def test_managed_and_education():
    assert resolve("managed")["managed_minutes"] == 600
    ent = resolve("education")
    assert can_export(ent, "scorm") and can_export(ent, "flashcards")
    assert feature_allowed(ent, "education")
    assert ent["managed_minutes"] == 1800 and not ent["watermark"]


def test_signed_entitlements_override_defaults():
    ent = resolve("free", {"entitlements": {"exports": ["docx", "pdf"],
                                            "devices": 3}})
    assert can_export(ent, "pdf") and ent["devices"] == 3
    assert ent["watermark"]  # ما لم يوقّعه الخادم يبقى على افتراضي الطبقة


def test_legacy_lease_stays_open():
    ent = resolve("")
    assert can_export(ent, "scorm") and not ent["watermark"]


def test_upgrade_message_names_plan():
    assert "التعليمية والفرق" in upgrade_message("scorm")
    assert "الأساسية" in upgrade_message("pdf")
