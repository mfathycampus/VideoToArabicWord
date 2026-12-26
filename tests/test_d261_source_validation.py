"""D-261: TXT كان يُقبل كفيديو ويُفعّل البدء بلا رسالة عربية ولا مسح."""
from pathlib import Path

from core.batch import source_rejection


def test_txt_rejected_as_video_with_arabic_solution():
    message = source_rejection(Path("ملاحظات.txt"), audio_only=False)
    assert message is not None
    assert "ليس فيديو" in message
    assert "MP4" in message


def test_document_and_image_rejected_in_both_modes():
    for name in ("تقرير.pdf", "لقطة.png", "أرشيف.zip", "ترجمة.srt"):
        assert source_rejection(Path(name), audio_only=False)
        assert source_rejection(Path(name), audio_only=True)


def test_audio_file_in_video_picker_redirected_to_audio_card():
    message = source_rejection(Path("محاضرة.mp3"), audio_only=False)
    assert message is not None and "ملف صوتي" in message


def test_video_file_in_audio_picker_redirected_to_video_button():
    message = source_rejection(Path("شرح.mp4"), audio_only=True)
    assert message is not None and "ملف فيديو" in message


def test_valid_and_unknown_extensions_still_accepted():
    # المجهول يبقى مقبولًا: ffmpeg يفكّ أكثر من قائمتنا، والحكم للمحتوى.
    assert source_rejection(Path("شرح.mp4"), audio_only=False) is None
    assert source_rejection(Path("محاضرة.mp3"), audio_only=True) is None
    assert source_rejection(Path("تسجيل.xyz"), audio_only=False) is None
    assert source_rejection(Path("شرح.MP4"), audio_only=False) is None


def test_window_gates_set_source_and_offers_clear():
    source = (Path(__file__).resolve().parents[1]
              / "ui" / "main_window.py").read_text(encoding="utf-8")
    # عند ضم الحزمة حلّت بوابة D-271 الأشمل (كل امتداد خارج صيغ
    # الزر + صفر بايت، بعد انهيار .xyz حيًا) محل بوابة D-261 في
    # الواجهة، وبقي زر مسح الاختيار من D-261.
    assert "source_selection_error(path, audio_only)" in source
    assert "self.clear_source_button.setEnabled(True)" in source
    assert "مسح الاختيار" in source
    assert "def _clear_source" in source
