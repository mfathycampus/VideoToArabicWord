"""فحوص متوازية 2026-12-25: مصفوفة T-24..T-27/T-67/D-87 وتقدير T-63.

تُشغَّل محليًا دون جهاز محمد ودون شبكة:
    python -m pytest tests/test_parallel_packages_2026_12_25.py -q
"""
import pytest

from audio.model_manager import estimate_total_processing_seconds
from licensing import app_gate
from licensing.entitlements import feature_allowed, resolve, upgrade_message

MATRIX = {
    # tier: devices, minutes, study/guide, flashcards, priority, extra, scorm
    # D-202 (2026-12-26): الذكاء (99) كل شيء عدا SCORM وحده.
    "free": (1, 30, True, True, False, 0, True),
    "solo": (2, 0, False, True, False, 0, False),
    "managed": (2, 600, True, True, False, 9, False),
    "education": (5, 1800, True, True, True, 9, True),
}


@pytest.mark.parametrize("tier,expected", MATRIX.items())
def test_study_is_a_real_feature_gate(tier, expected):
    """study خاصية صريحة: لا False دائمًا يقفل المجانية/التعليمية."""
    ent = resolve(tier)
    assert ent["study"] is expected[2]
    assert feature_allowed(ent, "study") is expected[2]
    assert feature_allowed(ent, "scorm") is expected[6]
    assert feature_allowed(ent, "screen_guide") is expected[2]
    assert feature_allowed(ent, "flashcards") is expected[3]
    assert ent["devices"] == expected[0]
    assert ent["managed_minutes"] == expected[1]
    assert ent["priority_support"] is expected[4]
    assert ent["extra_hour_price_sar"] == expected[5]
    assert ent["watermark"] is False


def test_study_falls_back_to_export_for_old_dicts():
    old = {k: v for k, v in resolve("education").items() if k != "study"}
    assert feature_allowed(old, "study") is True
    old_solo = {k: v for k, v in resolve("solo").items() if k != "study"}
    assert feature_allowed(old_solo, "study") is False


@pytest.mark.parametrize("feature,plan", [
    ("scorm", "التعليمية والفرق"), ("study", "الذكاء الاصطناعي"),
    ("screen_guide", "الذكاء الاصطناعي"), ("education", "الذكاء الاصطناعي"),
    ("priority_support", "التعليمية والفرق")])
def test_upgrade_message_never_promises_basic_opens_education(feature, plan):
    # D-202: SCORM ودعم الأولوية للتعليمية وحدها؛ الباقي من الذكاء (99).
    msg = upgrade_message(feature)
    assert plan in msg
    if feature == "priority_support":
        assert "الذكاء الاصطناعي" not in msg and "المجانية" not in msg
    assert "يفتحه الاشتراك في «الأساسية»" not in msg
    assert "متاحة في باقة «الأساسية»" not in msg


def test_upgrade_message_flashcards_points_to_basic():
    assert "الأساسية" in upgrade_message("flashcards")


@pytest.fixture
def tier(monkeypatch):
    def _set(name):
        monkeypatch.setattr(app_gate, "current_tier", lambda: name)
    return _set


@pytest.mark.parametrize("name", ["free", "managed", "education"])
def test_insufficient_known_credit_blocks_before_start(tier, name):
    tier(name)
    assert app_gate.managed_credit_insufficient(5, 24.4)   # كانفا على مجانية
    assert app_gate.managed_credit_insufficient(0, 1)
    assert not app_gate.managed_credit_insufficient(30, 24.4)
    assert not app_gate.managed_credit_insufficient(24.4, 24.4)
    # D-214 fail-closed: رصيد غير مقروء أو مدة مجهولة يمنعان البدء
    assert app_gate.managed_credit_insufficient(None, 24.4)
    assert app_gate.managed_credit_insufficient(5, None)
    assert app_gate.managed_credit_insufficient(30, 5, stale=True)


def test_solo_is_never_blocked_by_managed_credit_guard(tier):
    tier("solo")
    assert not app_gate.managed_credit_insufficient(0, 999)


def test_canva_estimate_regression_t63():
    """كانفا 24:23 أخذت ~46د وقُدّرت ~15د: التقدير الكلي قرب الفعلي."""
    seconds = estimate_total_processing_seconds(
        "large-v3-turbo", 24 * 60 + 23, beam_size=1,
        speakers_enabled=True, speakers_count=0)
    assert 40 * 60 < seconds < 52 * 60, seconds / 60


def test_gpu_still_pays_cpu_diarization_overhead():
    with_speakers = estimate_total_processing_seconds(
        "large-v3-turbo", 3600, on_gpu=True, speakers_enabled=True,
        speakers_count=0)
    one_speaker = estimate_total_processing_seconds(
        "large-v3-turbo", 3600, on_gpu=True, speakers_enabled=True,
        speakers_count=1)
    assert with_speakers - one_speaker == pytest.approx(0.65 * 3600)


def test_measured_ratio_is_full_job_not_doubled():
    seconds = estimate_total_processing_seconds(
        "large-v3-turbo", 1000, speakers_enabled=True, measured_ratio=1.9)
    assert seconds == pytest.approx(1900)


def test_transcript_only_skips_overhead():
    seconds = estimate_total_processing_seconds(
        "large-v3-turbo", 1000, transcript_only=True)
    assert seconds == pytest.approx(1000 * 1.28 * 0.9)
