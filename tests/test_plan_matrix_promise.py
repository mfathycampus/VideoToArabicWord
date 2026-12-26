"""مصفوفة الباقات المعلنة وحدودها المستقلة الصارمة (حسم 2026-12-25)."""
import time

import pytest

from licensing import app_gate
from licensing.entitlements import can_export, feature_allowed, resolve
from licensing.lease import Lease
from licensing.signing import generate_keypair, sign
from licensing.state import StateStore

DAY = 86400
_REAL_LEASE_USABLE = app_gate._lease_usable
MATRIX = {
    # tier: devices, minutes, flashcards, scorm, study/education/guide, extra, priority
    # D-202 (2026-12-26): الذكاء (99) كل شيء عدا SCORM؛ 600د وجهازان.
    "free": (1, 30, True, True, True, 0, False),
    "solo": (2, 0, True, False, False, 0, False),
    "managed": (2, 600, True, False, True, 9, False),
    "education": (5, 1800, True, True, True, 9, True),
}


@pytest.mark.parametrize("tier,expected", MATRIX.items())
def test_plan_matrix_exact(tier, expected):
    devices, minutes, cards, scorm, edu, extra, priority = expected
    ent = resolve(tier)
    assert ent["devices"] == devices
    assert ent["managed_minutes"] == minutes
    assert ent["flashcards"] is cards and can_export(ent, "flashcards")
    assert ent["scorm"] is scorm and can_export(ent, "scorm") is scorm
    assert can_export(ent, "study") is edu
    assert ent["education"] is edu
    assert ent["screen_guide"] is edu
    assert ent["extra_hour_price_sar"] == extra
    assert ent["priority_support"] is priority
    for fmt in ("docx", "pdf", "html", "pptx", "chapters", "srt", "vtt",
                "txt", "md", "infographic"):
        assert can_export(ent, fmt), (tier, fmt)


@pytest.mark.parametrize("tier", MATRIX)
def test_signed_contract_cannot_widen_or_narrow_known_plan(tier):
    """فتح الخصائص لا يوسّع وقتًا/أجهزة، وحدّ لا يقفل وعدًا."""
    ent = resolve(tier, {"entitlements": {
        "exports": ["pdf", "scorm", "study"], "scorm": True,
        "education": True, "flashcards": False, "screen_guide": True,
        "devices": 99, "managed_minutes": 99999,
        "extra_hour_price_sar": 1, "priority_support": True,
        "watermark": True}})
    assert ent == resolve(tier)


@pytest.fixture
def gate(tmp_path, monkeypatch):
    private, public = generate_keypair()
    monkeypatch.setattr("licensing.keys.PUBLIC_KEY_B64", public)
    monkeypatch.setattr(app_gate, "_lease_usable", _REAL_LEASE_USABLE)
    monkeypatch.setattr(app_gate, "_device", "dev-1")
    monkeypatch.setattr(app_gate, "_legacy", ())
    monkeypatch.setattr(app_gate, "_store", StateStore(
        "dev-1", [tmp_path / "a.json", tmp_path / "b.json"],
        use_registry=False))
    return private


def _install(private, tier, *, expires_days=30, device="dev-1"):
    now = int(time.time())
    lease = sign(Lease(
        code=f"VTAW-{tier.upper()}", device=device, issued_at=now,
        expires_at=now + expires_days * DAY, max_days=max(1, expires_days),
        recheck_at=now + 7 * DAY, grace_days=7, plan=tier,
        extra={"tier": tier}), private)
    return app_gate.install_lease(lease)


def test_expired_code_locks_every_feature(gate):
    verdict = _install(gate, "education", expires_days=-1)
    assert not verdict.can_process
    for fmt in ("docx", "pdf", "flashcards", "scorm", "study"):
        assert not app_gate.export_allowed(fmt), fmt
    for feature in ("flashcards", "education", "screen_guide", "batch"):
        assert not app_gate.feature_allowed(feature), feature
    assert app_gate.screen_guide_status() == (False, False)
    assert not app_gate.managed_allowed()
    assert app_gate.entitlements()["exports"] == []


def test_revoked_or_cleared_code_locks_every_feature(gate):
    assert _install(gate, "education").can_process
    assert app_gate.export_allowed("flashcards")
    state = app_gate.store().read()
    state.update({"lease": "", "days": []})  # ما يفعله رفض الخادم/الإلغاء
    app_gate.store().write(state)
    assert not app_gate.check().can_process
    assert not app_gate.export_allowed("flashcards")
    assert not app_gate.feature_allowed("education")


def test_switching_code_replaces_limits_without_leakage(gate):
    assert _install(gate, "education").can_process
    assert app_gate.export_allowed("scorm")
    assert _install(gate, "solo").can_process
    assert app_gate.current_tier() == "solo"
    assert app_gate.export_allowed("flashcards")
    assert not app_gate.export_allowed("scorm")
    assert not app_gate.feature_allowed("screen_guide")
    assert app_gate.entitlements()["devices"] == 2
    assert _install(gate, "free").can_process
    assert app_gate.entitlements()["devices"] == 1
    assert app_gate.entitlements()["managed_minutes"] == 30
    assert app_gate.export_allowed("scorm")


@pytest.mark.parametrize("tier", ["free", "managed", "education"])
def test_zero_known_managed_minutes_blocks_new_ai_processing(gate, tier):
    assert _install(gate, tier).can_process
    assert app_gate.managed_credit_exhausted(0)
    assert app_gate.managed_credit_exhausted(0.0)
    assert not app_gate.managed_credit_exhausted(0.01)
    assert app_gate.managed_credit_exhausted(None)   # D-214 fail-closed


def test_solo_has_no_managed_credit_to_exhaust(gate):
    assert _install(gate, "solo").can_process
    assert not app_gate.managed_credit_exhausted(0)
    assert not app_gate.managed_allowed()


def test_basic_study_pack_generation_allowed_for_flashcards_only(
        gate, monkeypatch):
    """الأساسية تبني بطاقاتها؛ تصدير دليل المذاكرة يبقى مقفلًا."""
    from types import SimpleNamespace

    from config.settings import AppConfig
    from core.pipeline_outputs import OutputsMixin

    assert _install(gate, "solo").can_process

    class Host(OutputsMixin):
        def __init__(self):
            self.config = AppConfig()
            self.config.study.enabled = True
            self.notes = []

        def _note_output_failure(self, note):
            self.notes.append(note)

    host = Host()
    # بلا مقاطع يعود None قبل أي نموذج، لكن دون رسالة قفل تعليمية:
    # دليل أن بوابة التوليد لم تعد education.
    assert host._build_study_pack(
        None, SimpleNamespace(segments=[]), [], None,
        lambda *a: None) is None
    assert host.notes == []
    assert app_gate.export_allowed("flashcards")
    assert not app_gate.export_allowed("study")
