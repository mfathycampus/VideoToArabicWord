"""بوابات Q3/Q4 (2026-12-28): دفعات ليلية وbulk مختلط.

المعيار: تقرير لكل ملف بالاسم؛ الفاسد فشل لا تأجيل؛ المكرر
مسمّى بمصدره؛ النجاح باسم الصالح ومخرجه؛ صفر خصم فاسد/مكرر
وخصم الصالح بمدته وحده.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.settings import AppConfig
from core.batch import batch_credit_minutes, process_folder
from core.night_batch import run_night_batch
from core.watcher import WatchState


def _fake_pipeline(monkeypatch, calls, fail_names=()):
    import core.pipeline as pipeline_mod

    class Fake:
        transcriber = None

        def __init__(self, output_dir, config):
            self.output_dir = Path(output_dir)

        def job_dir_for(self, source, clip=None):
            return self.output_dir / Path(source).stem

        def run(self, source, **kwargs):
            calls.append(Path(source).name)
            if Path(source).name in fail_names:
                raise ValueError("ملف تالف لا يُفكّ")
            return self.output_dir / f"{Path(source).stem}.docx"

    monkeypatch.setattr(pipeline_mod, "VideoToDocPipeline", Fake)


def test_q3_night_mixed_report_by_name_corrupt_fails_not_deferred(
        tmp_path, monkeypatch):
    inbox, out = tmp_path / "in", tmp_path / "out"
    inbox.mkdir()
    (inbox / "صالح.mp4").write_bytes(b"valid-content")
    (inbox / "مكرر.mp4").write_bytes(b"valid-content")
    (inbox / "تالف.mp4").write_bytes(b"broken-content")
    (inbox / "فارغ.mp4").write_bytes(b"")          # صفر بايت ثابت
    calls = []
    _fake_pipeline(monkeypatch, calls, fail_names={"تالف.mp4"})

    summary = run_night_batch(
        inbox, out, AppConfig(), stable_seconds=0)

    assert (summary.succeeded, summary.failed,
            summary.skipped, summary.deferred) == (1, 2, 1, 0)
    # المكرر والفارغ لم يدخلا المعالجة أصلًا: صفر خصم عنهما.
    assert sorted(calls) == ["تالف.mp4", "صالح.mp4"]
    report = summary.message()
    for name in ("صالح.mp4", "مكرر.mp4", "تالف.mp4", "فارغ.mp4"):
        assert name in report
    assert "✓ صالح.mp4 — صالح.docx" in report
    assert "مكرر مطابق بالمحتوى لـ«صالح.mp4»" in report
    assert "✗ فارغ.mp4" in report and "0 بايت" in report
    assert "يُؤجَّل" not in report

    # الفارغ مسجّل فشلًا قابلًا لإعادة الفتح، لا ignored ولا غائب:
    # الليلة التالية لا إعادة صامتة، وretry_failed يفتح الفاشلين.
    entries = WatchState.load(inbox).entries
    empty = [e for e in entries.values() if e.get("name") == "فارغ.mp4"]
    assert len(empty) == 1
    assert empty[0]["ok"] is False and not empty[0].get("ignored")
    again = run_night_batch(inbox, out, AppConfig(), stable_seconds=0)
    assert again.total_seen == 0

    calls.clear()
    _fake_pipeline(monkeypatch, calls)   # أُصلح التالف، الفارغ باقٍ
    retried = run_night_batch(
        inbox, out, AppConfig(), retry_failed=True, stable_seconds=0)
    assert retried.retried == 2
    assert (retried.succeeded, retried.failed,
            retried.deferred) == (1, 1, 0)
    assert calls == ["تالف.mp4"]         # الفارغ فشل بلا معالجة/خصم


def test_q4_bulk_mixed_report_by_name(tmp_path, monkeypatch):
    valid = tmp_path / "valid.mp4"
    valid.write_bytes(b"valid-content")
    duplicate = tmp_path / "valid-copy.mp4"
    duplicate.write_bytes(b"valid-content")
    corrupt = tmp_path / "corrupt.mp4"
    corrupt.write_bytes(b"broken!")
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    calls = []
    _fake_pipeline(monkeypatch, calls, fail_names={"corrupt.mp4"})
    done = []
    out = tmp_path / "out"
    results = process_folder(
        [valid, duplicate, corrupt, empty], out,
        on_file_done=done.append)

    assert calls == ["valid.mp4", "corrupt.mp4"]
    assert [r.ok for r in results] == [True, False, False, False]
    assert results[1].skipped_duplicate
    assert results[1].duplicate_of == valid
    assert "valid.mp4" in results[1].error
    assert "0 بايت" in results[3].error and not results[3].fatal
    assert done == results
    summary = (out / "ملخص-الدفعة.txt").read_text(encoding="utf-8")
    assert "✓ valid.mp4 — valid.docx" in summary
    assert "⏭ valid-copy.mp4" in summary
    assert "✗ corrupt.mp4" in summary
    assert "✗ empty.mp4" in summary


def test_q4_corrupt_and_duplicate_named_even_after_fatal_stop(
        tmp_path, monkeypatch):
    from ai.providers import CreditExhaustedError

    first = tmp_path / "first.mp4"
    first.write_bytes(b"same-content")
    duplicate = tmp_path / "copy.mp4"
    duplicate.write_bytes(b"same-content")
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    later = tmp_path / "later.mp4"
    later.write_bytes(b"later-content")
    calls = []

    def behavior(source):
        calls.append(source.name)
        raise CreditExhaustedError()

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
    results = process_folder(
        [first, duplicate, empty, later], tmp_path / "out")

    assert calls == ["first.mp4"]
    # المكرر والفارغ بحقيقتهما مسمّيين، لا «لم يُحاوَل» مؤجلين.
    assert results[1].skipped_duplicate and not results[1].fatal
    assert "0 بايت" in results[2].error and not results[2].fatal
    assert "لم يُحاوَل" not in results[1].error
    assert "لم يُحاوَل" not in results[2].error
    # الصالح اللاحق وحده مؤجل بسبب منهجي مسمّى.
    assert results[3].fatal and "لم يُحاوَل" in results[3].error


def test_q3_q4_credit_only_valid_duration(tmp_path, monkeypatch):
    import utils.media_probe as media_probe
    from core.exceptions import FFmpegExecutionError

    def fake_probe_raw(path):
        return {"name": path.name}

    def fake_facts(data, allow_audio_only=False):
        if data["name"].startswith("corrupt"):
            raise FFmpegExecutionError("invalid data")
        return {"duration_seconds": 120}

    monkeypatch.setattr(media_probe, "probe_raw", fake_probe_raw)
    monkeypatch.setattr(media_probe, "extract_video_facts", fake_facts)

    valid = tmp_path / "valid.mp4"
    valid.write_bytes(b"valid-content")
    duplicate = tmp_path / "copy.mp4"
    duplicate.write_bytes(b"valid-content")
    corrupt = tmp_path / "corrupt.mp4"
    corrupt.write_bytes(b"not media")
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")   # حتى لو أعاد الفحص مدة، صفر خصم

    needed, unknown, excluded = batch_credit_minutes(
        [valid, duplicate, corrupt, empty])
    assert needed == pytest.approx(2.0)   # مدة الصالح وحده
    assert unknown == 0
    assert excluded == 3                  # مكرر + تالف + فارغ
