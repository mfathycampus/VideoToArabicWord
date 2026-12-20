"""صلاحيات الباقات: المجانية PDF فقط، والتعليمية وحدها SCORM."""
from licensing.entitlements import (can_export, feature_allowed, resolve,
                                    upgrade_message)


def test_free_is_pdf_only_watermarked():
    ent = resolve("free")
    assert can_export(ent, "pdf")
    assert not can_export(ent, "docx") and not can_export(ent, "word")
    for fmt in ("html", "pptx", "scorm", "study", "flashcards"):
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
    ent = resolve("solo", {"entitlements": {"exports": ["docx"],
                                            "devices": 3}})
    assert not can_export(ent, "pdf") and ent["devices"] == 3
    assert not ent["watermark"]  # ما لم يوقّعه الخادم يبقى على افتراضي الطبقة


def test_free_cap_cannot_be_widened_by_signed_entitlements():
    # عقد مجاني قديم/واسع لا يفتح غير PDF مهما حمل من صلاحيات.
    ent = resolve("free", {"entitlements": {
        "exports": ["docx", "pdf", "scorm"], "scorm": True,
        "education": True, "batch": True, "translation": True,
        "screen_guide": True, "watermark": False, "devices": 9},
        "watermark": False})
    assert ent["exports"] == ["pdf"] and ent["watermark"]
    assert ent["devices"] == 1 and ent["screen_guide_trial_uses"] == 0
    for feature in ("scorm", "education", "batch", "translation",
                    "screen_guide"):
        assert not feature_allowed(ent, feature), feature


def test_legacy_lease_stays_open():
    ent = resolve("")
    assert can_export(ent, "scorm") and not ent["watermark"]


def test_upgrade_message_names_plan():
    assert "التعليمية والفرق" in upgrade_message("scorm")
    assert "الأساسية" in upgrade_message("pdf")


def test_screen_guide_education_only_no_free_trial():
    free = resolve("free")
    assert not feature_allowed(free, "screen_guide")
    assert free["screen_guide_trial_uses"] == 0
    for tier in ("solo", "managed"):
        ent = resolve(tier)
        assert not feature_allowed(ent, "screen_guide")
        assert ent["screen_guide_trial_uses"] == 0
    assert feature_allowed(resolve("education"), "screen_guide")


def test_old_codes_stay_full_until_expiry():
    # أكواد التجربة/الفريق القديمة والعقود بلا طبقة: كل شيء مفتوح كما كان.
    for tier in ("trial", "team", ""):
        ent = resolve(tier)
        for feature in ("scorm", "education", "batch", "translation",
                        "screen_guide"):
            assert feature_allowed(ent, feature), (tier, feature)
        assert can_export(ent, "scorm")


def test_upgrade_message_screen_guide_and_url():
    msg = upgrade_message("screen_guide")
    assert "سجّلني" in msg and "التعليمية والفرق" in msg
    assert "https://getmaeen.com" in msg
    assert "الأساسية" in upgrade_message("batch")
    assert "الأساسية" in upgrade_message("translation")
