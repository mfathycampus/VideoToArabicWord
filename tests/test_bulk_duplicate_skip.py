"""bulk مختلط: الملف المطابق بالمحتوى لا يُعالج مرتين.

حيًّا على v1.30.29 (2026-12-26): نسخة مطابقة باسم آخر عولجت
كاملة مرة ثانية بلا كشف ولا تنبيه. الإصلاح: كشف بالهاش داخل
الدفعة وتخطٍّ برسالة عربية، بلا إيقاف البقية.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.batch import find_duplicates, process_folder


def _fake_pipeline(monkeypatch, calls):
    import core.pipeline as pipeline_mod

    class Fake:
        transcriber = None

        def __init__(self, output_dir, config):
            self.output_dir = Path(output_dir)

        def job_dir_for(self, source, clip=None):
            return self.output_dir / Path(source).stem

        def run(self, source, **kwargs):
            calls.append(Path(source).name)
            if Path(source).name == "تالف.mp4":
                raise ValueError("ملف تالف")
            return self.output_dir / f"{Path(source).stem}.docx"

    monkeypatch.setattr(pipeline_mod, "VideoToDocPipeline", Fake)


def test_find_duplicates_by_content_not_name(tmp_path):
    a = tmp_path / "أ.mp4"
    a.write_bytes(b"same-content")
    copy = tmp_path / "نسخة.mp4"
    copy.write_bytes(b"same-content")
    same_size = tmp_path / "آخر.mp4"
    same_size.write_bytes(b"diff-content")
    assert find_duplicates([a, copy, same_size]) == {copy: a}


def test_duplicate_skipped_rest_continues(tmp_path, monkeypatch):
    first = tmp_path / "clean.mp4"
    first.write_bytes(b"clean-bytes")
    duplicate = tmp_path / "clean-duplicate.mp4"
    duplicate.write_bytes(b"clean-bytes")
    corrupt = tmp_path / "تالف.mp4"
    corrupt.write_bytes(b"broken!")
    calls = []
    _fake_pipeline(monkeypatch, calls)
    done = []
    out = tmp_path / "out"
    results = process_folder(
        [first, duplicate, corrupt], out, on_file_done=done.append)

    assert calls == ["clean.mp4", "تالف.mp4"]  # المكرر لم يُعالج
    assert [r.ok for r in results] == [True, False, False]
    skipped = results[1]
    assert skipped.skipped_duplicate and not skipped.fatal
    assert skipped.duplicate_of == first
    assert "مكرر مطابق بالمحتوى" in skipped.error
    assert "clean.mp4" in skipped.error
    assert done == results
    summary = (out / "ملخص-الدفعة.txt").read_text(encoding="utf-8")
    assert "نجح 1 من 3" in summary
    assert "تُخطي 1 مكررًا" in summary
    assert "clean-duplicate.mp4" in summary


def test_third_copy_also_skipped(tmp_path, monkeypatch):
    sources = []
    for name in ("أ.mp4", "ب.mp4", "ج.mp4"):
        path = tmp_path / name
        path.write_bytes(b"identical")
        sources.append(path)
    calls = []
    _fake_pipeline(monkeypatch, calls)
    results = process_folder(sources, tmp_path / "out")
    assert calls == ["أ.mp4"]
    assert [r.skipped_duplicate for r in results] == [False, True, True]
