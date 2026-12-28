"""خصم W8: تخطيط الإنفوجرافيك تحت نص طويل/قصير، عربي/لاتيني، خطوات
كثيرة وقليلة، شعار بأحجام مختلفة، أسماء مقتبسة وكلمات لا تُكسر، ولقطات
طويلة وعريضة. المعيار نفسه: صفر حبر على خلفية الصفحة أو داخل دائرة
الرقم، عرض البطاقة = عرض العمود، واللقطة تملأ بطاقتها."""
import base64

import pytest

from test_w8_infographic_layout_20261228 import (
    _assert_layout, _card_band, _logo_uri, _png_bytes, _render)

LONG_AR = ("افتح «إعدادات النظام» ثم اختر «إدارة المستخدمين والصلاحيات» "
           "وراجع كل حساب عند 00:00:51 قبل الحفظ، ولا تعتمد أي تغيير "
           "حتى تتحقق من الصلاحيات كلها واحدًا واحدًا بلا استعجال. ") * 3
LONG_EN = ("Open the system settings panel, choose user management and "
           "review every account at 00:00:51 before saving any change "
           "to permissions or roles in the workspace. ") * 3


def _poster(steps, **kw):
    from screenguide.infographic import Poster

    return Poster(title=kw.pop("title", "دليل"), steps=steps, **kw)


def _steps(n, text, picture=False, **kw):
    from screenguide.infographic import PosterStep

    return [PosterStep(i + 1, text,
                       picture=_png_bytes((1280, 720), (0, 90, 200))
                       if picture else None, **kw)
            for i in range(n)]


def _blue_width(img):
    import numpy as np

    blue = (img[:, :, 2] > 150) & (img[:, :, 0] < 60) \
        & (img[:, :, 1] > 50) & (img[:, :, 1] < 140)
    ys, xs = np.nonzero(blue)
    assert len(xs), "اللقطة غائبة"
    return (xs.max() - xs.min() + 1) / (img.shape[1] / 1600), ys.max()


CASES = [
    ("long-ar-12-logo", lambda: _poster(
        _steps(12, LONG_AR, picture=True), logo_data_uri=_logo_uri())),
    ("short-1-logo", lambda: _poster(
        _steps(1, "اضغط حفظ.", picture=True), logo_data_uri=_logo_uri())),
    ("long-en-2-logo", lambda: _poster(
        _steps(2, LONG_EN, picture=True), language="en",
        title="maeen work w1", logo_data_uri=_logo_uri())),
    ("long-ar-no-logo", lambda: _poster(_steps(2, LONG_AR))),
    ("many-24-logo", lambda: _poster(
        _steps(24, "خطوة قصيرة للمراجعة والتحقق."), logo_data_uri=_logo_uri())),
    ("quoted-name-3col", lambda: _poster(_steps(
        6, "اضغط على «إدارة المستخدمين والصلاحيات المتقدمة» ثم احفظ."),
        logo_data_uri=_logo_uri())),
    ("unbreakable-word", lambda: _poster(_steps(
        2, "افتح https://example.com/very/long/path/without/any/spaces"
           "/at/all/to/review/settings/page/now ثم تابع."),
        logo_data_uri=_logo_uri())),
    ("long-result", lambda: _poster(_steps(
        2, "احفظ التغييرات.", result=LONG_AR), logo_data_uri=_logo_uri())),
    ("empty-and-short", lambda: _poster(
        _steps(2, ""), logo_data_uri=_logo_uri())),
    ("square-logo", lambda: _poster(
        _steps(2, LONG_AR, picture=True),
        logo_data_uri="data:image/png;base64," + base64.b64encode(
            _png_bytes((200, 200), (94, 234, 212))).decode())),
    ("groups", lambda: _poster(
        _steps(2, LONG_AR, group="نور") + _steps(2, LONG_AR, group="فارس"),
        logo_data_uri=_logo_uri())),
]


@pytest.mark.parametrize("name,make", CASES, ids=[c[0] for c in CASES])
def test_adversary_layout_contained(tmp_path, name, make):
    poster = make()
    img = _render(tmp_path, poster)
    _assert_layout(img, steps=len(poster.steps))


@pytest.mark.parametrize("size", [(720, 1280), (2560, 360), (400, 400)])
def test_adversary_picture_fills_card(tmp_path, size):
    from screenguide.infographic import PosterStep

    poster = _poster(
        [PosterStep(1, "راجع اللقطة.", picture=_png_bytes(size, (0, 90, 200))),
         PosterStep(2, "خطوة ثانية قصيرة.")],
        logo_data_uri=_logo_uri())
    img = _render(tmp_path, poster)
    _assert_layout(img, steps=2)
    width, blue_bottom = _blue_width(img)
    assert width == pytest.approx(730 - 40, abs=8)
    _, _, bottom = _card_band(img)
    gap = (bottom - blue_bottom) / (img.shape[1] / 1600)
    assert gap <= 40, f"فراغ {gap:.0f}px تحت اللقطة"
