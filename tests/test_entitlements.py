"""صلاحيات الباقات: المجانية كاملة بلا علامة بسقف 30 دقيقة وجهاز."""
from licensing.entitlements import (can_export, feature_allowed, resolve,
                                    upgrade_message)


def test_free_is_full_trial_no_watermark():
    # قرار محمد 2026-12-24: كل الخصائص والتصديرات مفتوحة بلا علامة،
    # والسقف 30 دقيقة شهريًا وجهاز واحد فقط.
    ent = resolve("free")
    for fmt in ("docx", "word", "pdf", "html", "pptx", "scorm", "study",
                "flashcards", "infographic", "srt", "txt", "md"):
        assert can_export(ent, fmt), fmt
    assert not ent["watermark"] and ent["devices"] == 1
    assert ent["managed_minutes"] == 30
    for feature in ("scorm", "education", "batch", "translation",
                    "screen_guide"):
        assert feature_allowed(ent, feature), feature


def test_basic_all_exports_but_no_education():
    ent = resolve("solo")
    for fmt in ("docx", "pdf", "html", "pptx", "chapters", "flashcards",
                "infographic", "txt", "md"):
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


def test_signed_entitlements_cannot_change_known_plan():
    # عقد قديم أضيق/أوسع لا يقفل وعد الأساسية ولا يوسّع أجهزتها.
    ent = resolve("solo", {"entitlements": {"exports": ["docx"],
                                            "devices": 3}})
    assert can_export(ent, "pdf") and can_export(ent, "flashcards")
    assert ent["devices"] == 2 and not ent["watermark"]


def test_free_old_signed_contract_cannot_narrow_or_widen():
    # عقد مجاني قديم وقّع PDF فقط بعلامة وأجهزة أكثر: لا يضيّق التجربة
    # الكاملة ولا يوسّع سقف الدقائق/الأجهزة.
    ent = resolve("free", {"entitlements": {
        "exports": ["pdf"], "scorm": False, "education": False,
        "batch": False, "translation": False, "screen_guide": False,
        "watermark": True, "devices": 9, "managed_minutes": 999},
        "watermark": True})
    assert can_export(ent, "docx") and can_export(ent, "scorm")
    assert not ent["watermark"]
    assert ent["devices"] == 1 and ent["managed_minutes"] == 30
    for feature in ("scorm", "education", "batch", "translation",
                    "screen_guide"):
        assert feature_allowed(ent, feature), feature


def test_legacy_lease_stays_open():
    ent = resolve("")
    assert can_export(ent, "scorm") and not ent["watermark"]


def test_upgrade_message_names_plan():
    assert "التعليمية والفرق" in upgrade_message("scorm")
    assert "الأساسية" in upgrade_message("pdf")


def test_screen_guide_open_in_free_and_education_only_paid():
    # D-202 (2026-12-26): «سجّلني» مفتوحة في الذكاء الاصطناعي (99) أيضًا؛
    # المقفولة فيها SCORM وحده. الأساسية (70) وحدها المدفوعة المقفولة.
    assert feature_allowed(resolve("free"), "screen_guide")
    ent = resolve("solo")
    assert not feature_allowed(ent, "screen_guide")
    assert ent["screen_guide_trial_uses"] == 0
    assert feature_allowed(resolve("managed"), "screen_guide")
    assert feature_allowed(resolve("education"), "screen_guide")


def test_old_codes_stay_full_until_expiry():
    # أكواد التجربة/الفريق القديمة والعقود بلا طبقة: كل شيء مفتوح كما كان.
    for tier in ("trial", "team", ""):
        ent = resolve(tier)
        for feature in ("scorm", "education", "batch", "translation",
                        "screen_guide"):
            assert feature_allowed(ent, feature), (tier, feature)
        assert can_export(ent, "scorm") and not ent["watermark"]


def test_upgrade_message_screen_guide_and_url():
    msg = upgrade_message("screen_guide")
    assert "سجّلني" in msg and "الذكاء الاصطناعي" in msg
    assert "https://getmaeen.com" not in msg and "رقِّ" not in msg
    assert "الأساسية" in upgrade_message("batch")
    assert "الأساسية" in upgrade_message("translation")
