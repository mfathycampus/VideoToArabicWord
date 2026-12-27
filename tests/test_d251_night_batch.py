"""D-251 الدفعات الليلية: إعداد واستحقاق وتشغيل وحوار وزر ومؤقّت."""
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.settings import AppConfig, NightBatchConfig
from core.night_batch import (
    first_eligible_date,
    is_due,
    next_run_label,
    parse_run_time,
    run_night_batch,
    validate_inbox,
)
from core.watcher import LEDGER_FILENAME, LOCK_FILENAME, _acquire_lock


def _night(**kw):
    base = dict(enabled=True, inbox_dir="/tmp/inbox", run_time="02:00")
    base.update(kw)
    return NightBatchConfig(**base)


# ----------------------------------------------------------------------
# الإعداد
def test_old_config_without_night_section_opens_disabled(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("application:\n  language: ar\n", encoding="utf-8")
    config = AppConfig.load(path)
    assert config.night_batch.enabled is False
    assert config.night_batch.run_time == "02:00"
    assert config.night_batch.inbox_dir == ""


def test_corrupt_run_time_falls_back_without_crashing():
    assert NightBatchConfig(run_time="25:99").run_time == "02:00"
    assert NightBatchConfig(run_time="فجرًا").run_time == "02:00"
    assert NightBatchConfig(run_time="2:5").run_time == "02:05"
    assert parse_run_time("23:59") is not None
    assert parse_run_time("24:00") is None
    assert parse_run_time("2:00") is None


def test_night_settings_survive_save_and_reload(tmp_path):
    config = AppConfig()
    config.night_batch = _night(
        inbox_dir=str(tmp_path / "in"), last_run_date="2026-12-26",
        last_summary="نجح 2، فشل 0، تُخطي 1، غير مدعوم 0، أُجّل 0.")
    path = tmp_path / "config.yaml"
    config.save(path)
    loaded = AppConfig.load(path)
    assert loaded.night_batch.enabled is True
    assert loaded.night_batch.inbox_dir == str(tmp_path / "in")
    assert loaded.night_batch.last_run_date == "2026-12-26"
    assert "نجح 2" in loaded.night_batch.last_summary


# ----------------------------------------------------------------------
# الاستحقاق
def test_due_matrix():
    before = datetime(2026, 12, 26, 1, 59)
    at = datetime(2026, 12, 26, 2, 0)
    after = datetime(2026, 12, 26, 9, 30)   # فتح بعد الوقت: تعويض
    assert not is_due(_night(), before)
    assert is_due(_night(), at)
    assert is_due(_night(), after)
    assert not is_due(_night(enabled=False), after)
    assert not is_due(_night(inbox_dir=""), after)
    assert not is_due(_night(last_run_date="2026-12-26"), after)
    assert is_due(_night(last_run_date="2026-12-25"), after)


def test_enabling_after_todays_time_starts_tomorrow_not_immediately():
    now = datetime(2026, 12, 26, 21, 0)
    first = first_eligible_date("02:00", now)
    assert first.isoformat() == "2026-12-27"
    config = _night(not_before_date=first.isoformat())
    assert not is_due(config, now)
    assert is_due(config, datetime(2026, 12, 27, 2, 0))
    assert first_eligible_date(
        "23:00", now).isoformat() == "2026-12-26"
    assert "غدًا" in next_run_label(config, now)
    assert "موقوفة" in next_run_label(_night(enabled=False), now)


# ----------------------------------------------------------------------
# تحقق المجلد
def test_validate_inbox_rejections_are_arabic_with_solution(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    inbox = tmp_path / "in"
    inbox.mkdir()
    assert validate_inbox(inbox, out) is None
    assert "اختر مجلد الوارد" in validate_inbox("", out)
    assert "غير موجود" in validate_inbox(tmp_path / "غائب", out)
    a_file = tmp_path / "ملف.mp4"
    a_file.write_bytes(b"x")
    assert "ملف لا مجلد" in validate_inbox(a_file, out)
    assert "هو مجلد الحفظ نفسه" in validate_inbox(out, out)
    inside = out / "وارد"
    inside.mkdir()
    assert "داخل مجلد الحفظ" in validate_inbox(inside, out)
    assert "لا يحتوي مجلد الحفظ" in validate_inbox(tmp_path, out)


# ----------------------------------------------------------------------
# التشغيل عبر المراقب الموجود بمعالجة وهمية
def _fake_pipeline(monkeypatch, behavior):
    import core.pipeline as pipeline_mod

    class Fake:
        transcriber = None

        def __init__(self, output_dir, config):
            self.output_dir = Path(output_dir)

        def job_dir_for(self, source, clip=None):
            return self.output_dir / Path(source).stem

        def run(self, source, **kwargs):
            return behavior(Path(source))

    monkeypatch.setattr(pipeline_mod, "VideoToDocPipeline", Fake)


def test_run_once_counts_and_never_repeats(tmp_path, monkeypatch):
    inbox, out = tmp_path / "in", tmp_path / "out"
    inbox.mkdir()
    (inbox / "أ.mp4").write_bytes(b"same-content")
    (inbox / "نسخة.mp4").write_bytes(b"same-content")   # مكرر بالمحتوى
    (inbox / "تالف.mp4").write_bytes(b"broken-content")
    (inbox / "ملاحظة.xyz").write_bytes(b"nope")          # غير مدعوم
    outside = tmp_path / "خارجي.mp4"
    outside.write_bytes(b"outside")
    try:
        (inbox / "رابط.mp4").symlink_to(outside)
    except OSError:
        pass

    def behavior(source):
        if source.name == "تالف.mp4":
            raise ValueError("ملف تالف")
        return out / f"{source.stem}.docx"

    _fake_pipeline(monkeypatch, behavior)
    events = []
    summary = run_night_batch(
        inbox, out, AppConfig(), on_event=events.append,
        stable_seconds=0)
    assert summary.succeeded == 1
    assert summary.failed == 1
    assert summary.skipped >= 1          # المكرر (+ الرابط إن أمكن)
    assert summary.unsupported == 1
    assert "نجح 1" in summary.message() and "فشل 1" in summary.message()
    assert not (inbox / LOCK_FILENAME).exists()

    # الليلة التالية: لا إعادة للمنجز ولا للفاشل ولا لغير المدعوم.
    again = run_night_batch(inbox, out, AppConfig(), stable_seconds=0)
    assert again.total_seen == 0
    assert "لا ملفات جديدة" in again.message()

    # طريق إعادة الفاشلة المعلن بعد إصلاح سببها.
    _fake_pipeline(monkeypatch, lambda s: out / f"{s.stem}.docx")
    retried = run_night_batch(
        inbox, out, AppConfig(), retry_failed=True, stable_seconds=0)
    assert retried.retried == 1
    assert retried.succeeded == 1


def test_run_blocked_by_lock_and_corrupt_ledger(tmp_path):
    inbox, out = tmp_path / "in", tmp_path / "out"
    inbox.mkdir()
    lock = _acquire_lock(inbox)
    try:
        summary = run_night_batch(inbox, out, AppConfig())
        assert "مراقب آخر" in summary.blocked
    finally:
        lock.unlink()
    (inbox / LEDGER_FILENAME).write_text("[1,2]", encoding="utf-8")
    summary = run_night_batch(inbox, out, AppConfig())
    assert "سجلّ وارد" in summary.blocked
    assert "أعد تسمية" in summary.blocked
    # السجل التالف لا يُمسّ: لا إعادة معالجة صامتة لكل شيء.
    assert (inbox / LEDGER_FILENAME).read_text(
        encoding="utf-8") == "[1,2]"


def test_empty_inbox_is_explicit_no_new_files(tmp_path):
    inbox, out = tmp_path / "in", tmp_path / "out"
    inbox.mkdir()
    summary = run_night_batch(inbox, out, AppConfig(), stable_seconds=0)
    assert summary.total_seen == 0 and not summary.blocked
    assert "لا ملفات جديدة" in summary.message()


# ----------------------------------------------------------------------
# الحوار والواجهة بلا شاشة
try:
    from PyQt6.QtWidgets import QApplication
    _HAS_QT = True
except ImportError:            # بيئة بلا مكتبات Qt نظامية (libEGL)
    QApplication = None        # type: ignore[assignment]
    _HAS_QT = False

needs_qt = pytest.mark.skipif(
    not _HAS_QT, reason="PyQt6/QtWidgets غير متاح في هذه البيئة")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@needs_qt
def test_dialog_enable_after_time_and_egress_refusal(app, tmp_path,
                                                      monkeypatch):
    import ui.night_batch_dialog as dialog_mod
    from ui.night_batch_dialog import NightBatchDialog

    warnings = []
    monkeypatch.setattr(
        dialog_mod, "arabic_warning",
        lambda parent, title, text: warnings.append(text))
    config = AppConfig()
    config.application.output_dir = tmp_path / "out"
    inbox = tmp_path / "in"
    inbox.mkdir()
    now = datetime(2026, 12, 26, 21, 0)
    saves = []
    dialog = NightBatchDialog(
        config, save_config=lambda: saves.append(1),
        confirm_egress=lambda: (False, ""),
        now_fn=lambda: now)
    dialog._inbox = str(inbox)
    dialog.inbox_label.setText(str(inbox))
    dialog.enabled_check.setChecked(True)
    assert dialog.apply_settings() is True
    # رفض موافقة الخروج يبقيها موقوفة، والمجلد/الوقت محفوظان.
    assert config.night_batch.enabled is False
    assert config.night_batch.inbox_dir == str(inbox)
    assert any("لم تُفعَّل" in w for w in warnings)
    assert dialog.time_edit.accessibleName()
    assert dialog.enabled_check.accessibleName()
    assert "موقوفة" in dialog.status_label.text()

    dialog2 = NightBatchDialog(
        config, save_config=lambda: saves.append(1),
        confirm_egress=lambda: (True, "fp-1"),
        now_fn=lambda: now)
    dialog2.enabled_check.setChecked(True)
    assert dialog2.apply_settings() is True
    assert config.night_batch.enabled is True
    assert config.night_batch.egress_consent_fingerprint == "fp-1"
    # فُعّلت 21:00 ووقتها 02:00: تبدأ غدًا لا فورًا.
    assert config.night_batch.not_before_date == "2026-12-27"
    assert "غدًا" in dialog2.status_label.text()


@needs_qt
def test_dialog_refuses_inbox_equal_output(app, tmp_path, monkeypatch):
    import ui.night_batch_dialog as dialog_mod
    from ui.night_batch_dialog import NightBatchDialog

    warnings = []
    monkeypatch.setattr(
        dialog_mod, "arabic_warning",
        lambda parent, title, text: warnings.append(text))
    config = AppConfig()
    config.application.output_dir = tmp_path / "out"
    (tmp_path / "out").mkdir()
    dialog = NightBatchDialog(config)
    dialog._inbox = str(tmp_path / "out")
    dialog.enabled_check.setChecked(True)
    assert dialog.apply_settings() is False
    assert any("مجلد الحفظ نفسه" in w for w in warnings)
    assert config.night_batch.enabled is False


@pytest.fixture
def window(app, tmp_path):
    from ui.main_window import MainWindow

    config = AppConfig()
    config.application.output_dir = tmp_path / "out"
    config.recording.output_dir = tmp_path / "recordings"
    win = MainWindow(config, tmp_path / "config.yaml")
    win.dashboard.wait()
    app.processEvents()
    yield win
    win.dashboard.wait()
    win.close()
    app.processEvents()


def _wait_night_done(app, window):
    for _ in range(200):
        app.processEvents()
        if window._night_thread is None:
            return
        import time
        time.sleep(0.02)
    raise AssertionError("خيط الدفعة الليلية لم ينتهِ")


@needs_qt
def test_main_window_button_timer_and_threads(window):
    assert "الدفعات الليلية" in window.night_batch_button.text()
    assert window._night_timer.isActive()
    assert window._night_timer.interval() == 30 * 1000
    assert any(t is None for t, _ in window._known_threads())


@needs_qt
def test_due_check_defers_while_busy_and_plan_gate_blocks(window, tmp_path,
                                                           monkeypatch):
    inbox = tmp_path / "in"
    inbox.mkdir()
    night = window.config.night_batch
    night.enabled = True
    night.inbox_dir = str(inbox)
    night.run_time = "00:00"
    night.not_before_date = "2020-01-01"
    window.thread = object()          # مهمة يدوية جارية
    try:
        window._check_night_batch_due()
    finally:
        window.thread = None
    assert window._night_thread is None
    assert "مؤجلة" in window.status_label.text()

    monkeypatch.setattr(
        "licensing.app_gate.feature_allowed", lambda feature: False)
    assert window._start_night_batch(manual=False) is False
    assert window._night_thread is None
    assert "باقتك الحالية لا تفتح" in window.log.toPlainText()


@needs_qt
def test_auto_run_marks_scheduled_day_manual_early_does_not(
        app, window, tmp_path, monkeypatch):
    # بلا عقد ترخيص (CI) يفتح التشغيل اليدوي حوار التفعيل المشروط
    # فيعلّق الاختبار للأبد؛ البوابة مختبرة في مواضعها، وهنا التاريخ.
    from licensing.gate import Status, Verdict

    monkeypatch.setattr(window, "_license_allows_processing", lambda: True)
    monkeypatch.setattr(
        "licensing.app_gate.check",
        lambda *a, **k: Verdict(Status.ACTIVE, "اختبار.", None, 10 ** 6, 0))
    inbox = tmp_path / "in"
    inbox.mkdir()
    night = window.config.night_batch
    night.enabled = True
    night.inbox_dir = str(inbox)
    night.run_time = "00:00"
    night.not_before_date = (
        datetime.now().date() + timedelta(days=1)).isoformat()
    # تشغيل الآن قبل الاستحقاق: لا يعلّم اليوم منجزًا.
    assert window._start_night_batch(manual=True) is True
    _wait_night_done(app, window)
    assert night.last_run_date == ""
    assert "لا ملفات جديدة" in night.last_summary
    assert night.last_run_at
    # مستحقة الآن: التشغيل التلقائي يعلّم اليوم.
    night.not_before_date = "2020-01-01"
    window._check_night_batch_due()
    _wait_night_done(app, window)
    assert night.last_run_date == datetime.now().date().isoformat()
