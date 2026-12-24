"""سقف اللقطات: اجتماع 85 دقيقة لا يخرج بـ150 صورة (2026-12-24)."""
import pytest

from video.keyframe_selector import effective_keyframe_limit


@pytest.mark.parametrize("duration,max_keyframes,expected", [
    (85 * 60, 150, 43),     # اجتماع اليوم: 43 لا 150
    (85 * 60, 12, 12),      # ملف الاجتماع بسقفه قصدًا
    (10 * 60, 150, 24),     # شرح قصير كثيف: الأرضية
    (2 * 3600, 150, 60),    # سقف صلب
    (4 * 3600, 150, 60),
    (0, 150, 24),
])
def test_effective_keyframe_limit(duration, max_keyframes, expected):
    assert effective_keyframe_limit(duration, max_keyframes) == expected
