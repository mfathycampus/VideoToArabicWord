"""D-266/D-267: مسودة تصحيح التفريغ ورسالة إعادة بناء نظيفة.

حيًّا على v1.30.29 (2026-12-26 18:00–18:07): الاستبدال حُفظ تلقائيًا
وزر «حفظ» معطّل وأزرار Yes/No إنجليزية، وإعادة البناء نفّذت فورًا
ورسالة قفل Word كشفت PermissionError ومسارًا داخليًا مؤقّتًا وزر OK.
"""
from pathlib import Path

import pytest

from core import transcript_edit as te
from core.exceptions import DocumentGenerationError
from core.pipeline import VideoToDocPipeline


def test_replace_in_texts_is_pure_and_whole_word():
    texts = {1: "الخطوة الأولى", 2: "خطوة بخطوة", 3: "الخطوات"}
    edits = te.replace_in_texts(texts, "الخطوة", "المرحلة")
    assert edits == {1: "المرحلة الأولى"}
    assert texts[1] == "الخطوة الأولى"          # الأصل لم يُمسّ


def test_replace_in_texts_rejects_empty_find():
    with pytest.raises(te.TranscriptEditError):
        te.replace_in_texts({1: "نص"}, "  ", "بديل")


def test_commit_locked_file_error_is_clean_arabic(tmp_path, monkeypatch):
    staging = tmp_path / ".r-test"
    staging.mkdir()
    staged = staging / "doc.docx"
    staged.write_bytes(b"new")
    dest_dir = tmp_path / "out"
    dest_dir.mkdir()
    (dest_dir / "doc.docx").write_bytes(b"old")

    real_replace = Path.replace

    def locked(self, target):
        if self == dest_dir / "doc.docx":
            raise PermissionError(
                32, "The process cannot access the file because it is "
                    "being used by another process",
                str(self), str(target))
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(DocumentGenerationError) as caught:
        VideoToDocPipeline._commit_rebuilt_outputs(
            staging, [staged], dest_dir)
    message = str(caught.value)
    assert "Word" in message and "أُعيدت المخرجات القائمة" in message
    for leak in ("PermissionError", "WinError", ".r-test", str(tmp_path)):
        assert leak not in message
    assert (dest_dir / "doc.docx").read_bytes() == b"old"
