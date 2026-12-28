"""W8 (2026-12-28): إنفوجرافيك جهاز الشغل FAIL exit2 — نص بطاقة الخطوة 1
يفيض خارج البطاقة ويتداخل مع «00:00:51» ودائرة الرقم 1، وبطاقة 2 طويلة
شبه فارغة بلقطة صغيرة (حكم مراجع مستقل 07:22 الرياض، v1.30.35).

اختبار قبول هندسي على PNG المرسوم نفسه كما يراه العميل: حبر النص داخل
بطاقات بيضاء فقط، عرض البطاقة = عرض العمود المحسوب، اللقطة تملأ عرض
البطاقة وتنتهي قرب قاعها (لا فراغ طويل تحتها)، وصفر حبر داخل دائرة
الرقم. الحالة تعكس W8: شعار مؤسسة ظاهر + خطوتان، الأولى نص عربي طويل
فيه توقيت، والثانية نص قصير بلقطة.
"""
import base64
import io
import os

import pytest

pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)
np = pytest.importorskip("numpy")
from PIL import Image  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _png_bytes(size, color):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


def _logo_uri():
    # شعار عريض كشعار المؤسسة في W8: بطاقته البيضاء في الترويسة.
    return ("data:image/png;base64,"
            + base64.b64encode(_png_bytes((600, 160), (94, 234, 212))).decode())


def _render(tmp_path, poster):
    from PyQt6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])  # noqa: F841
    from screenguide.infographic import render_png

    out = tmp_path / "infographic.png"
    render_png(poster, out)
    return np.asarray(Image.open(out).convert("RGB")).astype(int)


def _card_band(img):
    """صفوف البطاقات: بياض عريض متصل أسفل الترويسة (لا بطاقة الشعار)."""
    white = (img > 250).all(axis=2)
    wide = white.sum(axis=1) > img.shape[1] * 0.3
    rows = np.flatnonzero(wide)
    assert len(rows), "لا بطاقات بيضاء في الصورة"
    # أطول مقطع متصل هو البطاقات؛ بطاقة الشعار في الترويسة قد
    # تتجاوز 30% عرضًا بخطوط Windows فلا تُحسب بطاقة خطوة.
    breaks = np.flatnonzero(np.diff(rows) > 1)
    starts = [rows[0], *rows[breaks + 1]]
    ends = [*rows[breaks], rows[-1]]
    top, bottom = max(zip(starts, ends), key=lambda se: se[1] - se[0])
    return white, int(top), int(bottom)


def _assert_layout(img, steps):
    from screenguide.infographic import PAGE_WIDTH, columns_for

    scale = img.shape[1] / PAGE_WIDTH
    white, top, bottom = _card_band(img)
    cols = columns_for(steps)
    col_w = (PAGE_WIDTH - 2 * 56 - (cols - 1) * 28) / cols

    # عرض البطاقة المرسومة = عرض العمود المحسوب، لا عرض بطاقة الشعار.
    runs = []
    for y in range(top, bottom + 1):
        xs = np.flatnonzero(white[y])
        if len(xs):
            breaks = np.flatnonzero(np.diff(xs) > 1)
            starts = [xs[0], *xs[breaks + 1]]
            ends = [*xs[breaks], xs[-1]]
            runs += [e - s + 1 for s, e in zip(starts, ends)]
    widest = max(runs) / scale
    assert widest == pytest.approx(col_w, abs=6), (
        f"عرض البطاقة {widest:.0f} لا يساوي عرض العمود {col_w:.0f}")

    # حبر النص ملاصق لخلفية الصفحة = فيض خارج البطاقة؛ داخل البطاقة
    # يحيط بالحبر بياضٌ دائمًا وهامش النص عن حافتها 24px منطقية.
    ink = img.max(axis=2) < 80
    bg = (np.abs(img - np.array([238, 245, 243])) <= 2).all(axis=2)
    near_bg = bg.copy()
    reach = max(1, int(3 * scale))
    for shift in range(1, reach + 1):
        near_bg[shift:, :] |= bg[:-shift, :]
        near_bg[:-shift, :] |= bg[shift:, :]
        near_bg[:, shift:] |= bg[:, :-shift]
        near_bg[:, :-shift] |= bg[:, shift:]
    overflow = int((ink[top:bottom + 1] & near_bg[top:bottom + 1]).sum())
    assert overflow == 0, f"{overflow} بكسل حبر على خلفية الصفحة (فيض نص)"

    # صفر حبر داخل دائرة الرقم الحمراء (تداخل النص مع الرقم).
    red = (img[:, :, 0] > 180) & (img[:, :, 1] < 90) & (img[:, :, 2] < 90)
    ys, xs = np.nonzero(red[top:bottom + 1])
    if len(xs):
        # كل دائرة على حدة بعناقيد x المنفصلة بفجوة كبيرة.
        order = np.argsort(xs)
        xs_s, ys_s = xs[order], ys[order]
        cuts = np.flatnonzero(np.diff(xs_s) > 40 * scale)
        groups = np.split(np.arange(len(xs_s)), cuts + 1)
        for g in groups:
            x0, x1 = xs_s[g].min() + 4, xs_s[g].max() - 4
            y0, y1 = ys_s[g].min() + top + 4, ys_s[g].max() + top - 4
            inside = ink[y0:y1 + 1, x0:x1 + 1].sum()
            assert inside == 0, f"{inside} بكسل حبر داخل دائرة الرقم"


def _w8_poster():
    from screenguide.infographic import Poster, PosterStep

    return Poster(
        title="maeen work w1",
        logo_data_uri=_logo_uri(),
        steps=[
            PosterStep(1, "القسم الأول — من 00:00:00 — تحديد هدفاً واحداً "
                          "واضحاً لكل جلسة مذاكرة قبل أن تبدأ، وراجع الهدف "
                          "عند 00:00:51 حتى لا تتشتت بين الموضوعات الكثيرة "
                          "وتضيع الجلسة كلها في التنقل بلا نتيجة واضحة."),
            PosterStep(2, "القسم الثاني — من 00:00:51 — راجع ما أنجزته.",
                        picture=_png_bytes((1280, 720), (0, 90, 200))),
        ])


def test_w8_text_contained_and_cards_balanced(tmp_path):
    img = _render(tmp_path, _w8_poster())
    _assert_layout(img, steps=2)

    # اللقطة تملأ عرض بطاقتها وتنتهي قرب قاعها — لا بطاقة طويلة فارغة.
    scale = img.shape[1] / 1600
    blue = (img[:, :, 2] > 150) & (img[:, :, 0] < 60) & (img[:, :, 1] > 50) \
        & (img[:, :, 1] < 140)
    ys, xs = np.nonzero(blue)
    assert len(xs), "اللقطة غائبة"
    shot_w = (xs.max() - xs.min() + 1) / scale
    assert shot_w == pytest.approx(730 - 40, abs=8), (
        f"عرض اللقطة {shot_w:.0f} لا يملأ البطاقة {730 - 40}")
    _, _, bottom = _card_band(img)
    gap_below = (bottom - ys.max()) / scale
    assert gap_below <= 40, f"فراغ {gap_below:.0f}px تحت اللقطة داخل البطاقة"
