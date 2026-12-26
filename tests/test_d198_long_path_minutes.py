"""D-198 (حيًّا v1.30.27، 2026-12-26): اسم Teams طويل + دقائق صفر.

(1) ملف اجتماع باسم طويل نمط Teams سقط «مسار الحفظ طويل جدًّا»
قبل المعالجة وبشريط 96% مضلل: قصّ البايتات (180) لا يحرس المسار
الكلي (MAX_PATH=260)، ومجلد مهمة 80 + جذع 180 + قاعدة عادية
يتجاوز الحدّ. الإصلاح ميزانية مسار كلية تختصر الجذع (ومجلد المهمة
عند قاعدة عميقة) تلقائيًا بذيل بصمة، وتصفير الشريط عند الفشل.

(2) صفر خصم لدقيقتين محليتين: الخصم خادمي للمعالجة بالذكاء
الاصطناعي المُدارة فقط بمصفوفة الباقات (solo صفر دقائق ومحلي
كامل؛ نفاد الرصيد لا يقفل المحلي)، فالصفر صحيح والعرض كان
المضلل: التسمية الآن «دقائق الذكاء الاصطناعي» وسجلّ المهمة
المحلية يقول صراحة إنه لا خصم.
"""
from pathlib import Path

from config.settings import AppConfig
from core.pipeline_media import (
    OUTPUT_PATH_RESERVE,
    WINDOWS_PATH_BUDGET,
    fit_output_stem,
    path_units,
    safe_output_stem,
)

TEAMS_STEM = (
    "PowerSchool SIS Training Day 3 - Morning Session Recording "
    "with the Implementation Team and School Administrators "
    "2026-12-20 06-35-56 Meeting Recording"
)


def test_teams_long_name_fits_windows_path_budget(tmp_path):
    from core.pipeline import VideoToDocPipeline

    assert len(TEAMS_STEM) > 130  # عينة فيها المشكلة فعلًا
    source = tmp_path / f"{TEAMS_STEM}.mp4"
    source.write_bytes(b"x" * 2048)
    # قاعدة إخراج ويندوز عادية الطول (الفواصل لا تغيّر العدّ).
    base = Path("C:/Users/TestUser/VideoToDocOutput")
    pipeline = VideoToDocPipeline(base, AppConfig())
    job_dir = pipeline.job_dir_for(source)
    stem = fit_output_stem(job_dir, TEAMS_STEM)
    deepest = f"{job_dir}/{stem}" + "x" * OUTPUT_PATH_RESERVE
    assert path_units(deepest) <= WINDOWS_PATH_BUDGET
    assert path_units(f"{job_dir}/{stem}.docx") <= WINDOWS_PATH_BUDGET
    # قبل الإصلاح كان الجذع 180 بايتًا فيتجاوز المسار حدّ 260.
    old = f"{job_dir}/{safe_output_stem(TEAMS_STEM)}.docx"
    assert path_units(old) > 260


def test_long_names_stay_distinct_after_shortening():
    job_dir = Path("C:/Users/TestUser/VideoToDocOutput/" + "مجلد" * 20)
    a = fit_output_stem(job_dir, TEAMS_STEM + " أ")
    b = fit_output_stem(job_dir, TEAMS_STEM + " ب")
    assert a != b
    assert path_units(f"{job_dir}/{a}.chapters.txt") <= WINDOWS_PATH_BUDGET


def test_short_name_unchanged_and_deep_base_shortens_job_dir(tmp_path):
    from core.pipeline import VideoToDocPipeline

    assert fit_output_stem(Path("C:/out/job"), "درس قصير") == "درس قصير"
    source = tmp_path / f"{TEAMS_STEM}.mp4"
    source.write_bytes(b"x" * 2048)
    deep = Path("C:/Users/TestUser/OneDrive - School District/"
                "Documents/Maeen Outputs/Term One Recordings Archive")
    pipeline = VideoToDocPipeline(deep, AppConfig())
    job_dir = pipeline.job_dir_for(source)
    stem = fit_output_stem(job_dir, TEAMS_STEM)
    assert path_units(f"{job_dir}/{stem}.docx") <= WINDOWS_PATH_BUDGET
    # هوية المهمة بالبصمة باقية رغم قصّ الاسم.
    assert job_dir == pipeline.job_dir_for(source)


def test_failure_and_cancel_reset_progress_bar():
    src = Path("ui/main_window.py").read_text(encoding="utf-8")
    for handler in ("def on_failed", "def on_cancelled"):
        body = src.split(handler, 1)[1][:400]
        assert "self.progress.setValue(0)" in body, handler


def test_minutes_labelled_as_ai_minutes_and_local_job_explains_zero():
    panel = Path("ui/rewrite_panel.py").read_text(encoding="utf-8")
    main = Path("ui/main_window.py").read_text(encoding="utf-8")
    assert "دقائق الذكاء الاصطناعي المتبقية:" in panel
    assert "دقائق الذكاء الاصطناعي المتبقية:" in main
    assert "المعالجة المحلية/بمفتاحك لا تخصم من دقائق الباقة" in panel
    assert "_job_was_managed" in panel


def test_managed_minutes_are_the_only_deducted_minutes():
    """مصفوفة الباقات: الدقائق مُدارة فقط، والمحلي لا يُقفل بنفادها."""
    from licensing import app_gate
    from licensing.entitlements import resolve

    assert resolve("education")["managed_minutes"] == 1800
    assert resolve("free")["managed_minutes"] == 30
    # solo بلا أي دقيقة مُدارة ومع ذلك باقة محلية كاملة: إثبات أن
    # الدقائق ليست سقف معالجة محلية.
    assert resolve("solo")["managed_minutes"] == 0
    # وحارس النفاد نفسه موثّق: يمنع معالجة AI جديدة لا المحلية.
    assert "لا المحلية" in app_gate.managed_credit_exhausted.__doc__


# ── مراجعة مستقلة 2026-12-26: سجلّ الدقائق لا يكذب، وعمق القاعدة ──
def _ensure_qt_widgets_importable():
    """بيئة بلا libEGL: بديل شكلي لـQtWidgets فقط حتى تُستورد
    لوحات الواجهة وتُستدعى دوالها الحقيقية سلوكيًا بلا نافذة.
    في CI بمكتبات Qt كاملة يُستعمل الحقيقي."""
    import os
    import sys
    import types

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        import PyQt6.QtWidgets  # noqa: F401
    except ImportError:
        fake = types.ModuleType("PyQt6.QtWidgets")

        class _Dummy:
            pass

        fake.__getattr__ = lambda _name: _Dummy
        sys.modules["PyQt6.QtWidgets"] = fake


def _usage_panel(start, was_managed):
    """لوحة حقيقية بلا نافذة: تُستدعى _emit_job_usage فعليًا."""
    _ensure_qt_widgets_importable()
    from ui.rewrite_panel import RewritePanelMixin

    panel = RewritePanelMixin()
    panel.log_lines = []
    panel.append_log = panel.log_lines.append
    panel._job_credit_start = start
    panel._job_was_managed = was_managed
    panel._job_report_pending = True
    return panel


def test_balance_drop_reported_even_if_managed_flag_false():
    """نزول رصيد فعلي بعلم كاذب/قديم يُبلَّغ استهلاكًا لا «لم تُخصم»."""
    panel = _usage_panel(start=30.0, was_managed=False)
    panel._emit_job_usage(27.5)
    assert len(panel.log_lines) == 1
    assert "استهلكت هذه المهمة نحو 2.5" in panel.log_lines[0]
    assert "لم تُخصم" not in panel.log_lines[0]


def test_managed_with_zero_deduction_says_nothing_deducted():
    panel = _usage_panel(start=30.0, was_managed=True)
    panel._emit_job_usage(30.0)
    assert "لم يُخصم شيء" in panel.log_lines[0]
    assert "استهلكت" not in panel.log_lines[0]
    assert "0.0" not in panel.log_lines[0]


def test_local_with_zero_deduction_keeps_explanation():
    panel = _usage_panel(start=30.0, was_managed=False)
    panel._emit_job_usage(30.0)
    assert "المعالجة المحلية/بمفتاحك لا تخصم" in panel.log_lines[0]


def test_batch_start_marks_credit_start(monkeypatch):
    """_start_batch يعلّم بداية الرصيد كالمهمة الواحدة قبل البدء."""
    from types import SimpleNamespace

    _ensure_qt_widgets_importable()
    from licensing import app_gate
    from ui import jobs_panel, worker as worker_module

    monkeypatch.setattr(app_gate, "feature_allowed", lambda _f: True)

    class _Signal:
        def connect(self, _fn):
            pass

    class _FakeWorker:
        def __init__(self, *a, **k):
            self.progress = self.file_done = self.completed = _Signal()
            self.failed = self.finished = _Signal()

        def moveToThread(self, _t):
            pass

        def deleteLater(self):
            pass

        def run(self):
            pass

    class _FakeThread:
        def __init__(self, _parent=None):
            self.started = self.finished = _Signal()

        def start(self):
            pass

        def quit(self):
            pass

        def deleteLater(self):
            pass

    monkeypatch.setattr(worker_module, "BatchWorker", _FakeWorker)
    monkeypatch.setattr(jobs_panel, "QThread", _FakeThread)

    marked = []
    fake = SimpleNamespace(
        _license_allows_processing=lambda: True,
        _managed_selected=lambda: False,
        _current_clip=lambda: None,
        config=SimpleNamespace(application=SimpleNamespace(
            output_dir=Path("C:/out"))),
        transcript_only_check=SimpleNamespace(isChecked=lambda: False),
        mark_job_credit_start=lambda: marked.append(True),
        _set_running=lambda _r: None,
        append_log=lambda _m: None,
        on_progress=lambda *a: None,
        on_batch_file_done=lambda *a: None,
        on_batch_completed=lambda *a: None,
        on_failed=lambda *a: None,
        _reset_buttons=lambda: None,
        cancel_token=None, thread=None, worker=None,
    )
    jobs_panel.JobsPanelMixin._start_batch(fake, [Path("a.mp4")])
    assert marked == [True]


def _base_of_units(units):
    """قاعدة إخراج ويندوز بطول مضبوط بوحدات UTF-16."""
    base = "C:/" + "a" * (units - 3)
    assert path_units(base) == units
    return Path(base)


def test_very_deep_base_fails_early_with_explicit_message(tmp_path):
    """قاعدة 180/210: إيقاف قبل المعالجة برسالة قابلة للتنفيذ."""
    import pytest

    from core.exceptions import MediaValidationError
    from core.pipeline import VideoToDocPipeline
    from core.pipeline_media import validate_output_path

    source = tmp_path / f"{TEAMS_STEM}.mp4"
    source.write_bytes(b"x" * 2048)
    for units in (180, 210):
        pipeline = VideoToDocPipeline(_base_of_units(units), AppConfig())
        job_dir = pipeline.job_dir_for(source)
        with pytest.raises(MediaValidationError,
                           match="اختر مجلد إخراج أقرب للجذر"):
            validate_output_path(job_dir)
        # والمدخل الحقيقي يوقف قبل إنشاء المهمة/المعالجة.
        with pytest.raises(MediaValidationError,
                           match="اختر مجلد إخراج أقرب للجذر"):
            pipeline.run(source)


def test_lowered_floors_extend_feasible_depth(tmp_path):
    """خفض الأرضيتين 16/24 وسّع الملاءمة: قاعدة 160 تدخل الميزانية."""
    from core.pipeline import VideoToDocPipeline
    from core.pipeline_media import validate_output_path

    source = tmp_path / f"{TEAMS_STEM}.mp4"
    source.write_bytes(b"x" * 2048)
    pipeline = VideoToDocPipeline(_base_of_units(160), AppConfig())
    job_dir = pipeline.job_dir_for(source)
    validate_output_path(job_dir)  # لا يرفع
    stem = fit_output_stem(job_dir, TEAMS_STEM)
    deepest = f"{job_dir}/{stem}" + "x" * OUTPUT_PATH_RESERVE
    assert path_units(deepest) <= WINDOWS_PATH_BUDGET


def test_tiny_stem_budget_never_exceeds_cap_and_stays_distinct():
    a = safe_output_stem(TEAMS_STEM + " أ", max_chars=12)
    b = safe_output_stem(TEAMS_STEM + " ب", max_chars=12)
    assert path_units(a) <= 12 and path_units(b) <= 12 and a != b
    c = safe_output_stem(TEAMS_STEM, max_chars=8)
    assert path_units(c) <= 8


def test_existing_stem_beyond_hard_limit_fails_early():
    """ملحوظة ب: مستند قائم في مجلد منقول عميق يوقف مبكرًا صريحًا،
    وداخل حدّ ويندوز الفعلي يمرّ (لا كسر لإعادة بناء T-17)."""
    import pytest

    from core.exceptions import MediaValidationError
    from core.pipeline_media import validate_output_path

    validate_output_path(_base_of_units(140), "x" * 90, existing=True,
                         reserve=17)
    with pytest.raises(MediaValidationError,
                       match="اختر مجلد إخراج أقرب للجذر"):
        validate_output_path(_base_of_units(180), "x" * 90,
                             existing=True, reserve=17)
