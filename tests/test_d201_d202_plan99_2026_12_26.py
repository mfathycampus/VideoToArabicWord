"""انحدار D-201/D-202 — حسم محمد 2026-12-26.

D-202: باقة الذكاء الاصطناعي (99) كل شيء مفتوح عدا SCORM ودعم الأولوية
(600 دقيقة، جهازان، «سجّلني»/دليل مذاكرة/أسئلة مفتوحة، SCORM مقفول
برسالة ترقية للتعليمية والفرق). الأساسية (70) تبقى مقفولة
SCORM/الدليل/«سجّلني»، والتعليمية (199) كل شيء 1800 دقيقة و5 أجهزة.
D-201: صياغة المجانية في رسائل الترقية مقيدة حرفيًا
«30 دقيقة معالجة بالذكاء الاصطناعي كل شهر» لا «معالجة شهريًا».
"""
import pytest

from licensing.entitlements import (ALL_EXPORTS, can_export, feature_allowed,
                                    resolve, upgrade_message)

FREE_PHRASE = "30 دقيقة معالجة بالذكاء الاصطناعي كل شهر"


def test_managed_99_everything_except_scorm():
    ent = resolve("managed")
    assert ent["managed_minutes"] == 600 and ent["devices"] == 2
    for fmt in ALL_EXPORTS:
        assert can_export(ent, fmt) is (fmt != "scorm"), fmt
    for feature in ("study", "education", "flashcards", "batch",
                    "translation", "screen_guide"):
        assert feature_allowed(ent, feature), feature
    assert not feature_allowed(ent, "scorm")
    assert not feature_allowed(ent, "priority_support")  # 199 وحدها
    assert not ent["watermark"]


def test_managed_signed_contract_cannot_open_scorm_or_widen():
    ent = resolve("managed", {"entitlements": {
        "exports": ["scorm"], "scorm": True, "devices": 99,
        "managed_minutes": 99999, "screen_guide": False, "study": False}})
    assert ent == resolve("managed")
    assert not can_export(ent, "scorm")


def test_solo_70_still_locked_and_education_199_full():
    solo = resolve("solo")
    for feature in ("scorm", "study", "education", "screen_guide"):
        assert not feature_allowed(solo, feature), feature
    assert not can_export(solo, "scorm") and not can_export(solo, "study")
    edu = resolve("education")
    assert edu["managed_minutes"] == 1800 and edu["devices"] == 5
    assert all(can_export(edu, fmt) for fmt in ALL_EXPORTS)


@pytest.mark.parametrize("feature", ["scorm", "study", "screen_guide",
                                     "education", "priority_support",
                                     "flashcards", "batch", "translation",
                                     "unknown-format"])
def test_upgrade_messages_free_phrase_restricted_d201(feature):
    msg = upgrade_message(feature)
    assert "30 دقيقة معالجة شهريًا" not in msg
    if feature not in ("flashcards", "batch", "translation", "priority_support"):
        assert FREE_PHRASE in msg, feature


def test_scorm_upgrade_message_names_education_plan_only():
    msg = upgrade_message("scorm")
    assert "التعليمية والفرق" in msg and FREE_PHRASE in msg
    for feature in ("study", "screen_guide", "education"):
        msg = upgrade_message(feature)
        assert "الذكاء الاصطناعي" in msg, feature
        assert "متاحة في باقة «الأساسية»" not in msg, feature
