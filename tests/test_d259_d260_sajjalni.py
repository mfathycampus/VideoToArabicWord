"""D-259/D-260: عيوب «سجّلني» T-61/T-16 على v1.30.29.

حجب «شبكة اجتماع» كاذب على حاسبة نظيفة، أفاتار وشريط مهام في
اللقطة، عنوان إجراء مقصوص بتنقية الأسماء، وعدّ مراجعة لا يطابق
المحفوظ. الإصلاحات: التقاط منطقة العمل، سياق حاسبة بلا واجهة
اجتماع لا يُحجب بأحرف الشريط، وعنوان صاحبه بلا تخمين أسماء.
"""
from screenguide.model import capture_rect
from screenguide.privacy import scrub_title
from video.faces import meeting_grid_evidence

MONITOR = (0, 0, 1920, 1080)
WORK = (0, 0, 1920, 1032)          # شريط مهام سفلي 48px


def test_capture_excludes_taskbar():
    assert capture_rect(MONITOR, WORK) == WORK
    assert capture_rect(MONITOR, WORK, point=(960, 500)) == WORK


def test_capture_taskbar_action_uses_full_monitor():
    # فعلٌ على الشريط نفسه: هدفه خارج منطقة العمل فلا يُقصّ منها.
    assert capture_rect(MONITOR, WORK, point=(960, 1060)) == MONITOR


def test_capture_falls_back_without_work_area():
    assert capture_rect(MONITOR, None) == MONITOR
    assert capture_rect(MONITOR, (0, 0, 0, 0)) == MONITOR


def _words(tokens, height=28):
    return [{"text": t, "height": height, "left": i * 60, "top": 100,
             "width": 50} for i, t in enumerate(tokens)]


def test_calculator_with_taskbar_initials_is_not_a_grid():
    # حاسبة مكبّرة + بقايا شريط مهام: أحرف منفردة واسم مقصوص،
    # صفر واجهة اجتماع — لا حجب (T-61/T-16 v1.30.29).
    tokens = ("Calculator 77 MC MR M+ M- MS CE C 7 8 9 + 4 5 6 - "
              "1 2 3 = 0 . AB CD Micro...").split()
    evidence = meeting_grid_evidence(_words(tokens))
    assert evidence["calculator_context"] is True
    assert evidence["meeting_ui"] == 0
    assert evidence["grid"] is False


def test_meeting_ui_restores_grid_verdict():
    # واجهة اجتماع حاضرة: الحكم الكامل يعود ولو بجانب حاسبة.
    tokens = ("Calculator 77 MC MR M+ MS CE 7 8 9 + = "
              "Participants Mute Leave AB CD").split()
    evidence = meeting_grid_evidence(_words(tokens))
    assert evidence["meeting_ui"] >= 2
    assert evidence["grid"] is True


def test_grid_without_calculator_still_withheld():
    tokens = "Hanaa... Mohame... AB CD".split()
    assert meeting_grid_evidence(_words(tokens))["grid"] is True


def test_user_title_not_eaten_by_name_guessing():
    # «أيمن» اسم وكلمة وصف: عنوان صاحبه يبقى كاملًا (D-259).
    assert scrub_title("نقر مزدوج وأيمن واختصار نظيف", []) == \
        "نقر مزدوج وأيمن واختصار نظيف"


def test_user_title_still_scrubs_known_names_and_sensitive():
    title = scrub_title("إجراء أحمد التجريبي على a@b.com",
                        ["أحمد التجريبي"])
    assert "أحمد" not in title
    assert "a@b.com" not in title
