"""T-36 (v1.30.27): ملف صوتي قصير بلا كلام.

عيبان رُصدا حيًا 2026-12-26: توليد منظومة مخرجات كاملة (13 ملفًا)
من نغمة ثانية واحدة، ثم تعليق الواجهة خلف حوار اكتمال modal.
العقد بعد الإصلاح: مستند رئيسي يعلن «لا كلام» فقط بلا صيغ إضافية
وبتنبيه صريح، وحوار اكتمال/خطأ غير modal لا يحبس الواجهة.
"""
import shutil
import subprocess

import pytest

from config.schemas import AudioSegment, TranscriptionResult
from config.settings import AppConfig
from core.pipeline import _has_meaningful_speech


def _transcript(text=""):
    segments = ([AudioSegment(id=1, start=0.0, end=1.0,
                              text_raw=text, text_clean=text)]
                if text else [])
    return TranscriptionResult(language="ar", full_text_raw=text,
                               full_text_clean=text, segments=segments)


def test_meaningful_speech_gate():
    assert not _has_meaningful_speech(_transcript(""))
    assert not _has_meaningful_speech(_transcript("… ؟ !"))
    # كلمة واحدة مشروعة لا تُرفض.
    assert _has_meaningful_speech(_transcript("شكرًا"))


def _ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-y", "-v", "error", *args],
                          capture_output=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg غير متاح")
def test_no_speech_audio_writes_no_extra_exports(tmp_path):
    source = tmp_path / "tone-1s.wav"
    made = _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                   "-c:a", "pcm_s16le", str(source))
    if made.returncode != 0:
        pytest.skip("تعذّر توليد نغمة الاختبار")

    from core.pipeline import VideoToDocPipeline

    class EmptyTranscriber:
        info = type("I", (), {"name": "fake"})()
        allow_download = False

        def transcribe(self, *_a, **_k):
            return _transcript("")

    class Models:
        def ensure_available(self, *_a, **_k):
            return None

        def is_available(self, *_a, **_k):
            return True

    config = AppConfig()
    config.document.export_formats = [
        "html", "pdf", "pptx", "infographic", "scorm", "txt", "md"]
    pipeline = VideoToDocPipeline(tmp_path / "out", config,
                                  transcriber=EmptyTranscriber(),
                                  model_manager=Models())
    docx = pipeline.run(source, allow_audio_only=True)
    assert docx.exists()
    produced = {p.name for p in docx.parent.iterdir() if p.is_file()}
    extra = {n for n in produced
             if n.endswith((".html", ".pdf", ".pptx", ".zip",
                            ".txt", ".md", ".srt", ".vtt"))}
    assert extra == set(), f"صيغ إضافية من فراغ: {sorted(extra)}"
    assert any("لم يُكتشف كلام" in n for n in pipeline.last_notes)


def test_completion_dialog_is_not_modal():
    # فحص مصدر: بيئة الفحص قد تفتقد PyQt6، والعقد بنيوي — لا حوار
    # modal في مسار الاكتمال/الخطأ يحبس الواجهة (T-36).
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1]
              / "ui" / "main_window.py").read_text(encoding="utf-8")
    completed = source.split("def on_completed", 1)[1].split(
        "def on_failed", 1)[0]
    assert "QMessageBox.warning(" not in completed
    assert "QMessageBox.information(" not in completed
    assert "setModal(False)" in completed
    failed = source.split("def on_failed", 1)[1].split(
        "def _topup_target", 1)[0]
    assert "box.exec()" not in failed
    assert "setModal(False)" in failed
