"""حساب حجم النافذة الابتدائي بحيث لا تتجاوز منطقة عمل الشاشة (D-246).

دالة نقية بلا Qt ليتسنى اختبارها في أي بيئة: على شاشة 1366×768
(منطقة عمل 728 ارتفاعًا بعد شريط المهام) كان الحجم الثابت 1180×820
يُقصّ الصف السفلي وزر البدء حتى التكبير اليدوي، ويعود مقصوصًا عند
كل إعادة فتح.
"""
from __future__ import annotations

PREFERRED_WIDTH = 1180
PREFERRED_HEIGHT = 820
MIN_WIDTH = 720
MIN_HEIGHT = 480
#: هامش لإطار النافذة وشريط عنوانها حتى لا يلتصق الحجم بحد الشاشة.
FRAME_MARGIN = 16


def fit_window_size(
    available_width: int,
    available_height: int,
    preferred_width: int = PREFERRED_WIDTH,
    preferred_height: int = PREFERRED_HEIGHT,
) -> tuple[int, int]:
    """أكبر حجم مفضّل لا يتجاوز منطقة العمل، ولا ينزل عن الحد الأدنى.

    إن كانت منطقة العمل أصغر من الحد الأدنى نفسه (شاشة بالغة الصغر)
    يُعاد الحد الأدنى؛ التمرير الداخلي يتكفّل بالباقي.
    """
    width = min(preferred_width, max(MIN_WIDTH, available_width - FRAME_MARGIN))
    height = min(preferred_height, max(MIN_HEIGHT, available_height - FRAME_MARGIN))
    return width, height
