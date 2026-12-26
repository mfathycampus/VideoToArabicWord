"""D-271: رفض الامتداد غير المدعوم وصفر بايت عند الاختيار (T-51/T-36).

حيًا على v1.30.29: ‎.xyz‎ قُبل ووُسم «فيديو» وفُعّل البدء ثم انهار
البرنامج كاملًا عند البدء بلا رسالة وفُقد الاختيار، وملف صفر بايت لم
يُرفض إلا عند البدء. الحكم الآن عند الاختيار برسالة عربية تسمّي
الصيغ المدعومة، والرفض لا يمسّ اختيارًا سابقًا صالحًا.
"""
from pathlib import Path

from core.batch import source_selection_error


def test_xyz_rejected_at_selection_naming_video_formats(tmp_path):
    source = tmp_path / "QA51-clean.xyz"
    source.write_bytes(b"x" * 37)
    error = source_selection_error(source, audio_only=False)
    assert error is not None
    assert ".xyz" in error and "غير مدعوم" in error
    for fmt in (".mp4", ".mkv", ".mov", ".webm"):
        assert fmt in error


def test_txt_rejected_with_formats_not_convert_to_mp4_only(tmp_path):
    source = tmp_path / "notes.txt"
    source.write_bytes(b"hello")
    error = source_selection_error(source, audio_only=False)
    assert error is not None and ".txt" in error and ".mp4" in error


def test_zero_byte_video_rejected_at_selection(tmp_path):
    source = tmp_path / "QA36-zero.mp4"
    source.write_bytes(b"")
    error = source_selection_error(source, audio_only=False)
    assert error is not None and "فارغ (0 بايت)" in error


def test_zero_byte_audio_rejected_at_selection(tmp_path):
    source = tmp_path / "empty.mp3"
    source.write_bytes(b"")
    error = source_selection_error(source, audio_only=True)
    assert error is not None and "فارغ (0 بايت)" in error


def test_supported_video_and_audio_accepted(tmp_path):
    video = tmp_path / "درس.MP4"
    video.write_bytes(b"x" * 10)
    assert source_selection_error(video, audio_only=False) is None
    audio = tmp_path / "درس.mp3"
    audio.write_bytes(b"x" * 10)
    assert source_selection_error(audio, audio_only=True) is None


def test_audio_via_video_button_points_to_audio_button(tmp_path):
    source = tmp_path / "درس.mp3"
    source.write_bytes(b"x" * 10)
    error = source_selection_error(source, audio_only=False)
    assert error is not None and "ملف صوتي" in error


def test_video_via_audio_button_points_to_video_button(tmp_path):
    source = tmp_path / "درس.mp4"
    source.write_bytes(b"x" * 10)
    error = source_selection_error(source, audio_only=True)
    assert error is not None and "اختيار فيديو" in error
    assert ".mp3" in error  # صيغ الصوت مسماة


def test_no_extension_rejected(tmp_path):
    source = tmp_path / "recording"
    source.write_bytes(b"x" * 10)
    error = source_selection_error(source, audio_only=False)
    assert error is not None and "بلا امتداد" in error


def test_missing_supported_file_not_judged_by_size(tmp_path):
    # وجود الملف يحكم عليه مسار البدء/الـpipeline؛ الاختيار لا يخترع
    # حكم حجم لملف غير موجود (تسجيل لم يُكتب بعد مثلًا).
    assert source_selection_error(
        Path(tmp_path / "later.mkv"), audio_only=False) is None

