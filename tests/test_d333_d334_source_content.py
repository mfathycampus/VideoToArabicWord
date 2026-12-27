"""D-333/D-334: محتوى المصدر يُفحص عند الاختيار لا الامتداد وحده.

حيًا على v1.30.30 (T-65/T-36): ملف نصي باسم ‎.mp4‎ وصوت صفر
ثانية (78 بايت) قُبلا «جاهز» وفُعّل «ابدأ المعالجة» بلا تحذير،
لأن فحص المحتوى كان داخل تقدير المدة ويُبتلع خطؤه. الحكم الآن
في ``probe_source_content`` قبل أي تفعيل، برسالة عربية بالحلّ
وبلا رسالة أداة إنجليزية أو مسار ملف.
"""
import shutil
import subprocess
import wave

import pytest

from core.batch import probe_source_content, source_selection_error
from utils.media_probe import resolve_ffmpeg, resolve_ffprobe

pytestmark = pytest.mark.skipif(
    not (resolve_ffprobe() or shutil.which("ffmpeg")),
    reason="لا ffprobe/ffmpeg لفحص المحتوى")


def _wav(path, frames):
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * frames)
    return path


def test_text_file_named_mp4_rejected_at_selection(tmp_path):
    source = tmp_path / "text-not-video.mp4"
    source.write_bytes(b"this is plain text, not a video\n" * 3)
    # الامتداد والحجم سليمان ظاهريًا — العيب كان قبوله هنا.
    assert source_selection_error(source, audio_only=False) is None
    error, duration = probe_source_content(source, audio_only=False)
    assert duration is None
    assert error is not None and "ليس ملف فيديو سليمًا" in error
    assert "MP4 (H.264)" in error          # الحلّ مسمّى
    assert str(tmp_path) not in error       # لا مسار على العميل
    assert "moov" not in error and "Invalid" not in error


def test_zero_second_wav_rejected_at_selection(tmp_path):
    source = _wav(tmp_path / "zero-second.wav", frames=0)
    assert source.stat().st_size > 0        # ليس صفر بايت
    assert source_selection_error(source, audio_only=True) is None
    error, duration = probe_source_content(source, audio_only=True)
    assert duration is None
    assert error is not None and "صفر ثانية" in error
    assert "MP3" in error


def test_valid_wav_accepted_with_duration(tmp_path):
    source = _wav(tmp_path / "short-1s.wav", frames=16000)
    error, duration = probe_source_content(source, audio_only=True)
    assert error is None
    assert duration is not None and 0.9 < duration < 1.1


def test_audio_content_via_video_button_rejected(tmp_path):
    source = _wav(tmp_path / "talk.wav", frames=16000)
    error, duration = probe_source_content(source, audio_only=False)
    assert duration is None
    assert error is not None and "لا يوجد مسار فيديو" in error


@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="لا ffmpeg لتوليد عينة فيديو سليمة")
def test_valid_mp4_accepted_with_duration(tmp_path):
    source = tmp_path / "درس.mp4"
    subprocess.run(
        [resolve_ffmpeg(), "-v", "error", "-y", "-f", "lavfi",
         "-i", "testsrc=duration=1:size=64x64:rate=5",
         "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
         "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(source)],
        check=True, capture_output=True)
    error, duration = probe_source_content(source, audio_only=False)
    assert error is None
    assert duration is not None and duration > 0


def test_missing_file_not_judged_by_content(tmp_path):
    # وجوده يبلّغه مسار البدء؛ الاختيار لا يخترع حكم محتوى لغائب.
    assert probe_source_content(
        tmp_path / "later.mp4", audio_only=False) == (None, None)
