"""D-246: النافذة الابتدائية لا تتجاوز منطقة عمل الشاشة."""
from ui.window_geometry import fit_window_size


def test_third_device_1366x768_work_area_728():
    # الجهاز الثالث حيًا: شاشة 1366×768 ومنطقة عمل ارتفاعها 728؛
    # الحجم الثابت القديم 1180×820 كان يُقصّ الصف السفلي.
    width, height = fit_window_size(1366, 728)
    assert width <= 1366
    assert height <= 728
    assert (width, height) == (1180, 712)


def test_large_screen_keeps_preferred_size():
    assert fit_window_size(1920, 1040) == (1180, 820)


def test_small_screen_never_below_minimum():
    assert fit_window_size(800, 500) == (784, 484)
    assert fit_window_size(640, 400) == (720, 480)
