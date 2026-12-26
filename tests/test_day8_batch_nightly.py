"""اليوم الثامن: دفعات ومجلد ليلي وتقرير مقرر."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from core.batch import BatchResult, batch_estimate, iter_media, process_folder
from core.course import build_report, expected_outputs_for
from core.watcher import (
    LEDGER_FILENAME,
    LOCK_FILENAME,
    LedgerCorruptError,
    WatchState,
    WatcherAlreadyRunning,
    _acquire_lock,
    fingerprint,
    watch,
)


def test_corrupt_ledger_stops_and_preserves_file(tmp_path):
    (tmp_path / LEDGER_FILENAME).write_text("[1,2]", encoding="utf-8")
    with pytest.raises(LedgerCorruptError):
        WatchState.load(tmp_path)
    assert (tmp_path / LEDGER_FILENAME).read_text(encoding="utf-8") == "[1,2]"


def test_ledger_save_is_atomic_and_retry_failed_clears_only_failures(tmp_path):
    state = WatchState.load(tmp_path)
    state.mark("a", ok=True, name="أ.mp4")
    state.mark("b", ok=False, name="ب.mp4", error="تالف")
    state.mark("c", ok=False, name="ج.xyz", ignored=True)
    assert not list(tmp_path.glob("*.tmp"))
    assert state.clear_failed() == 1
    reloaded = WatchState.load(tmp_path)
    assert set(reloaded.entries) == {"a", "c"}


def test_second_watcher_is_refused(tmp_path):
    lock = _acquire_lock(tmp_path)
    try:
        with pytest.raises(WatcherAlreadyRunning):
            _acquire_lock(tmp_path)
    finally:
        lock.unlink()
    assert not (tmp_path / LOCK_FILENAME).exists()


def test_watch_refuses_inbox_equal_output(tmp_path):
    with pytest.raises(ValueError):
        watch(tmp_path, tmp_path, max_cycles=1)


def test_recursive_walk_does_not_follow_symlinked_dirs(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "غريب.mp4").write_bytes(b"x")
    inbox = tmp_path / "in"
    inbox.mkdir()
    (inbox / "داخلي.mp4").write_bytes(b"x")
    try:
        (inbox / "رابط").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink غير متاح")
    assert [p.name for p in iter_media(inbox, recursive=True)] == ["داخلي.mp4"]


def test_batch_estimate_counts_and_sizes(tmp_path):
    a = tmp_path / "أ.mp4"
    a.write_bytes(b"x" * 10)
    assert batch_estimate([a, tmp_path / "غائب.mp4"]) == (2, 10)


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


def test_fatal_credit_stops_batch_and_rest_not_attempted(tmp_path, monkeypatch):
    from ai.providers import CreditExhaustedError

    sources = []
    for name in ("أ.mp4", "ب.mp4", "ج.mp4"):
        path = tmp_path / name
        path.write_bytes(name.encode())  # محتوى مختلف: لا مكرر
        sources.append(path)

    def behavior(source):
        if source.name == "ب.mp4":
            raise CreditExhaustedError()
        return tmp_path / f"{source.stem}.docx"

    _fake_pipeline(monkeypatch, behavior)
    out = tmp_path / "out"
    results = process_folder(sources, out)
    assert [r.ok for r in results] == [True, False, False]
    assert "لم يُحاوَل" in results[2].error
    summary = (out / "ملخص-الدفعة.txt").read_text(encoding="utf-8")
    assert "نجح 1 من 3" in summary and "ج.mp4" in summary


def test_one_failure_does_not_stop_batch(tmp_path, monkeypatch):
    sources = []
    for name in ("أ.mp4", "تالف.mp4", "ج.mp4"):
        path = tmp_path / name
        path.write_bytes(name.encode())  # محتوى مختلف: لا مكرر
        sources.append(path)

    def behavior(source):
        if source.name == "تالف.mp4":
            raise ValueError("ملف تالف")
        return tmp_path / f"{source.stem}.docx"

    _fake_pipeline(monkeypatch, behavior)
    results = process_folder(sources, tmp_path / "out")
    assert [r.ok for r in results] == [True, False, True]


def test_cli_gates_batch_and_egress(monkeypatch):
    from config.settings import AppConfig
    from licensing import cli_gate

    monkeypatch.setattr(
        "licensing.app_gate.feature_allowed", lambda feature: False)
    assert "الأساسية" in cli_gate.batch_gate_error()

    config = AppConfig()
    config.rewrite.enabled = True
    config.rewrite.provider = "anthropic"
    error = cli_gate.egress_consent_error(config, allowed=False)
    # لا اسم مزوّد للعميل (محمد 2026-12-25): الوجهة موصوفة بنوعها.
    assert "anthropic" not in error
    assert "خدمة معالجة بالذكاء الاصطناعي بمفتاحك" in error
    assert "--allow-cloud-egress" in error
    assert cli_gate.egress_consent_error(config, allowed=True) == ""


def _job(root, name, outputs=(), status="completed"):
    job = root / name
    job.mkdir(parents=True)
    (job / "job_state.json").write_text(json.dumps({
        "status": status, "stage": "document", "progress": 100.0,
        "updated_at": "2026-09-15T10:00:00", "artifacts": {},
    }), encoding="utf-8")
    (job / "metadata.json").write_text(
        json.dumps({"duration_seconds": "ليس رقمًا"}), encoding="utf-8")
    (job / "plan.json").write_text(json.dumps({
        "sections": "ليست قائمة", "quality_score": "عالية",
    }, ensure_ascii=False), encoding="utf-8")
    for suffix in outputs:
        (job / f"{name}{suffix}").write_bytes(b"x")
    return job


def test_course_missing_follows_config_not_fixed_list(tmp_path):
    from config.settings import AppConfig

    _job(tmp_path, "أ", outputs=(".docx", ".html", ".pdf", ".srt"))
    config = AppConfig()
    config.document.export_formats = ["html", "pdf"]
    config.study.enabled = False
    report = build_report(tmp_path, config=config)
    assert report.lectures[0].missing == []
    assert ".scorm.zip" not in expected_outputs_for(config)


def test_course_ignores_empty_and_translated_outputs_and_bad_types(tmp_path):
    job = _job(tmp_path, "أ", outputs=(".docx",))
    (job / "أ.pdf").write_bytes(b"")            # فارغ لا يُحتسب
    (job / "أ.en.srt").write_bytes(b"x")        # ترجمة لا تغطي الأصل
    (job / "أ.HTML").write_bytes(b"x")          # حروف كبيرة موجودة
    report = build_report(tmp_path)
    row = report.lectures[0]
    assert ".pdf" in row.missing and ".srt" in row.missing
    assert ".html" in row.outputs
    assert row.duration_seconds == 0.0 and row.sections == 0


def test_course_html_escapes_and_quotes_href(tmp_path):
    from document.course_report import render_html

    # < و> مستحيلان في اسم مجلد على Windows؛ نفحص هروبهما عبر عنوان
    # المقرر (نص لا مسار)، وترميز href بحروف صالحة على Windows تحتاج
    # ترميزًا (& و# والمسافة) واسمًا معروضًا يحتاج هروب HTML (&).
    _job(tmp_path, "أ & ب # ج", outputs=(".docx",))
    page = render_html(
        build_report(tmp_path, "<script>مقرر</script>"), tmp_path)
    assert "<script>" not in page
    assert "&lt;script&gt;مقرر&lt;/script&gt;" in page
    assert "أ &amp; ب # ج" in page
    assert "%20%26%20" in page and "%20%23%20" in page


def test_ledger_stores_no_absolute_output_path(tmp_path, monkeypatch):
    import core.watcher as watcher

    inbox, out = tmp_path / "in", tmp_path / "out"
    inbox.mkdir()
    (inbox / "درس.mp4").write_bytes(b"x" * 10)
    monkeypatch.setattr(watcher, "is_stable", lambda *a, **k: True)
    monkeypatch.setattr(
        "core.batch.process_folder",
        lambda sources, *a, **k: [BatchResult(
            source=s, ok=True, output=out / "درس.docx") for s in sources])
    assert watcher.process_once(inbox, out) != []
    entry = next(iter(WatchState.load(inbox).entries.values()))
    assert entry["output"] == "درس.docx"
    assert str(tmp_path) not in json.dumps(entry, ensure_ascii=False)


def test_fingerprint_key_uses_name_size_mtime(tmp_path):
    path = tmp_path / "درس.mp4"
    path.write_bytes(b"xyz")
    assert fingerprint(path).startswith("درس.mp4|3|")


def test_fatal_result_is_not_poisoned_in_ledger(tmp_path, monkeypatch):
    """نفاد رصيد ليلًا لا يسمّم الباقي فاشلًا نهائيًا بعد الشحن."""
    import core.watcher as watcher

    inbox, out = tmp_path / "in", tmp_path / "out"
    inbox.mkdir()
    (inbox / "درس.mp4").write_bytes(b"x" * 10)
    monkeypatch.setattr(watcher, "is_stable", lambda *a, **k: True)
    monkeypatch.setattr(
        "core.batch.process_folder",
        lambda sources, *a, **k: [BatchResult(
            source=s, ok=False, fatal=True,
            error="CreditExhaustedError: نفد الرصيد") for s in sources])
    assert watcher.process_once(inbox, out) == []
    assert WatchState.load(inbox).entries == {}
