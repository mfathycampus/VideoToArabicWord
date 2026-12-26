"""إصلاحات Q21/Q22/Q24 التصحيحية — 2026-12-26 (أمر محمد «طبق»)."""
from types import SimpleNamespace

from audio.model_manager import estimate_total_processing_seconds
from core.stats import JobFact, measured_processing_ratio


def test_short_clip_estimate_never_promises_a_second():
    """Q21/Q22: مقطع دقيقة قُدّر «~ثانية» وأخذ 63.4 ثانية."""
    seconds = estimate_total_processing_seconds(
        "large-v3-turbo", 60, beam_size=1, speakers_enabled=False,
        measured_ratio=0.043)  # النسبة الملوثة المقيسة فعليًا
    assert seconds >= 54, seconds


def test_poisoned_ratios_excluded_from_measured_speed():
    """مهام مقصوصة سجلت مدة ملفها الكاملة لا تسمم الوسيط."""
    facts = [
        JobFact(key=str(i), at="2026-12-26T07:00:00", status="completed",
                duration_seconds=1463.0, elapsed_seconds=63.0,
                engine="faster-whisper", model="large-v3-turbo")
        for i in range(5)
    ]
    assert measured_processing_ratio(
        facts, engine="faster-whisper", model="large-v3-turbo") is None


def test_cover_shows_processed_clip_duration():
    """Q21/Q24: غلاف مقطع دقيقة من ملف 24 دقيقة لا يقول «المدة 24»."""
    from document.word_generator import DocumentGenerator

    gen = DocumentGenerator.__new__(DocumentGenerator)
    plan = SimpleNamespace(generated_by="timeline",
                           processed_duration_seconds=60.0)
    metadata = SimpleNamespace(filename="canva.mp4",
                               duration_seconds=1463.64)
    facts = dict(gen._cover_facts(plan, metadata))
    assert "مدة المقطع المعالج" in facts
    assert "دقيقة" in facts["مدة المقطع المعالج"]
    assert "24" in facts["مدة الملف الأصلي"]


def test_update_dismiss_and_remind_suppress_only_that_version(tmp_path):
    """Q22: «لا تذكّرني» و«لاحقًا» يكتمـان الإصدار نفسه لا الأحدث."""
    import time

    from utils.updater import (dismiss_version, remind_later, should_attempt,
                               update_suppressed)

    state = tmp_path / "update_state.json"
    dismiss_version(state, "1.31.0")
    assert update_suppressed(state, "1.31.0")
    assert not should_attempt(state, "1.31.0")
    assert should_attempt(state, "1.32.0")

    remind_later(state, "1.32.0", hours=24)
    assert update_suppressed(state, "1.32.0")
    assert not update_suppressed(
        state, "1.32.0", now=time.time() + 25 * 3600)
    # الكتم السابق لا يُمحى بالتأجيل
    assert update_suppressed(state, "1.31.0")


def test_second_instance_is_refused_and_first_notified():
    """Q22/T-45: نسخة ثانية لا تفتح؛ الأولى تُعلم لترفع نافذتها."""
    import uuid

    from PyQt6.QtCore import QCoreApplication

    from utils.single_instance import SingleInstanceGuard

    app = QCoreApplication.instance() or QCoreApplication([])
    name = f"maeen-test-{uuid.uuid4().hex}"
    first = SingleInstanceGuard(name)
    assert first.acquire()
    seen = []
    first.second_instance.connect(lambda: seen.append(True))
    second = SingleInstanceGuard(name)
    assert not second.acquire()
    # أنبوب ويندوز المسمّى غير متزامن: processEvents واحدة قد تسبق
    # وصول الاتصال، فانتظر بمهلة بدل افتراض التسليم الفوري.
    import time

    deadline = time.time() + 5
    while not seen and time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
    assert seen
