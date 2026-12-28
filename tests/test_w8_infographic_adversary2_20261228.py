"""خصم مستقل ثانٍ W8 (2026-12-28): كسر إصلاح فصل col_w عن بطاقة الشعار
بحالات لم يكتبها المنفذ: أرقام خطوات كبيرة تفيض عن الدائرة، لقطة شديدة
الطول تسحق مقياس الملصق كله، نتيجة HTML برابط لا يُكسر، ترويسة/مجموعات/
بداية/نتيجة/تذييل متطرفة، شعارات متطرفة، 1 و25 و150 خطوة، نص فارغ/
مقتبس غير قابل للكسر/عربي بلا مسافات/مختلط الاتجاه مع توقيت.

المعيار: صفر حبر نص (داكن/رمادي/فيروزي) ملاصق لخلفية الصفحة، صفر رقم
أبيض خارج قرصه الأحمر، اللقطة داخل بطاقتها بلا فراغ طويل تحتها، ومقياس
الرسم لا ينهار تحت 1.5 بسبب لقطة واحدة (نص 22px يبقى مقروءًا)."""
import base64
import re

import pytest

from test_w8_infographic_layout_20261228 import (
    _card_band, _logo_uri, _png_bytes)


def _render(tmp_path, poster):
    # uint8 لا int64: ملصق طويل بمصفوفة int يفجّر الذاكرة قبل الحكم.
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PIL import Image
    from PyQt6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])  # noqa: F841
    from screenguide.infographic import render_png

    out = tmp_path / "infographic.png"
    render_png(poster, out)
    return np.asarray(Image.open(out).convert("RGB"))

np = pytest.importorskip("numpy")

LONG_AR = ("افتح «إعدادات النظام» ثم راجع كل حساب عند 00:00:51 قبل الحفظ "
           "ولا تعتمد أي تغيير حتى تتحقق من الصلاحيات واحدًا واحدًا. ")
URL = "https://example.com/" + "verylongsegment/" * 12 + "settings?x=1"


def _poster(steps, **kw):
    from screenguide.infographic import Poster

    return Poster(title=kw.pop("title", "دليل"), steps=steps, **kw)


def _steps(n, text, **kw):
    from screenguide.infographic import PosterStep

    picture = kw.pop("picture", None)
    return [PosterStep(i + 1, text, picture=picture, **kw)
            for i in range(n)]


def _assert_contained(img, steps=2):
    """حبر نص بألوانه الثلاثة لا يلامس خلفية الصفحة داخل نطاق البطاقات."""
    from screenguide.infographic import columns_for

    scale = img.shape[1] / 1600
    white, top, bottom = _card_band(img)
    # أعلى البطاقات لا أعلى الترويسة: عنوان أبيض طويل أو بطاقة شعار
    # قد يبدآن نطاق البياض، وحافة التدرج الداكنة ليست فيض نص.
    cols = columns_for(steps)
    col_w = (1600 - 2 * 56 - (cols - 1) * 28) / cols
    for y in range(top, bottom + 1):
        xs = np.flatnonzero(white[y])
        if len(xs) <= img.shape[1] * 0.45:
            continue
        breaks = np.flatnonzero(np.diff(xs) > 1)
        starts = [xs[0], *xs[breaks + 1]]
        ends = [*xs[breaks], xs[-1]]
        if max(e - a + 1 for a, e in zip(starts, ends)) >= 0.8 * col_w * scale:
            top = y
            break
    # داكن التعليمات، رمادي النتيجة، فيروزي المقتبس/العناوين — لا لقطة
    # زرقاء (b عالٍ) ولا قرص أحمر (r عالٍ) ولا ظل البطاقة الفاتح.
    ink = (img.max(axis=2) < 135) & (img[:, :, 2] < 150) \
        & (img[:, :, 0] < 150)
    bg = (np.abs(img.astype(np.int16) - np.array([238, 245, 243], np.int16)) <= 2).all(axis=2)
    # تنعيم حواف الحبر الفيروزي/الرمادي على الأبيض يمرّ بلون الخلفية
    # نفسه كبكسلات معزولة؛ خلفية الصفحة الحقيقية مساحة متصلة فتنجو
    # من التآكل والمعزول يموت.
    core = bg.copy()
    for shift in (1, 2):
        core[shift:, :] &= bg[:-shift, :]
        core[:-shift, :] &= bg[shift:, :]
        core[:, shift:] &= bg[:, :-shift]
        core[:, :-shift] &= bg[:, shift:]
    bg = core
    near_bg = bg.copy()
    reach = max(1, int(3 * scale))
    for shift in range(1, reach + 1):
        near_bg[shift:, :] |= bg[:-shift, :]
        near_bg[:-shift, :] |= bg[shift:, :]
        near_bg[:, shift:] |= bg[:, :-shift]
        near_bg[:, :-shift] |= bg[:, shift:]
    overflow = int((ink[top:bottom + 1] & near_bg[top:bottom + 1]).sum())
    assert overflow == 0, f"{overflow} بكسل حبر نص على خلفية الصفحة"


def _assert_digits_inside_discs(img):
    """أبيض الرقم لا يخرج عن القرص الأحمر إلى الهالة الوردية/البطاقة."""
    scale = img.shape[1] / 1600
    red = (img[:, :, 0] > 180) & (img[:, :, 1] < 90) & (img[:, :, 2] < 90)
    ys, xs = np.nonzero(red)
    assert len(xs), "لا أقراص أرقام"
    # عناقيد الأقراص: صفوف ثم أعمدة بفجوات أكبر من قطر القرص.
    # مكوّنات حمراء بترميز أطوال الصفوف (BFS بكسلًا بطيء مع 150 قرصًا).
    parent = []

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    runs = []  # (y, x0, x1, label)
    prev = []
    for y in range(red.shape[0]):
        xs = np.flatnonzero(red[y])
        cur = []
        if len(xs):
            breaks = np.flatnonzero(np.diff(xs) > 1)
            starts = [xs[0], *xs[breaks + 1]]
            ends = [*xs[breaks], xs[-1]]
            for a, b in zip(starts, ends):
                label = len(parent)
                parent.append(label)
                for _py, pa, pb, pl in prev:
                    if pa <= b + 1 and a <= pb + 1:
                        ra, rb = find(label), find(pl)
                        if ra != rb:
                            parent[ra] = rb
                cur.append((y, int(a), int(b), label))
        runs += cur
        prev = cur
    boxes = {}
    for y, a, b, label in runs:
        root = find(label)
        box = boxes.setdefault(root, [y, y, a, b, 0])
        box[0] = min(box[0], y); box[1] = max(box[1], y)
        box[2] = min(box[2], a); box[3] = max(box[3], b)
        box[4] += b - a + 1
    # جزيرة حمراء داخل حلقة رقم (6/8/9/0) ليست قرصًا: القرص قطره 54.
    discs = [box for box in boxes.values()
             if box[1] - box[0] > 40 * scale and box[3] - box[2] > 40 * scale]
    assert discs, "لا أقراص أرقام مكتملة"
    white = (img > 248).all(axis=2)
    for y_min, y_max, x_min, x_max, _area in discs:
        cy, cx = (y_min + y_max) / 2, (x_min + x_max) / 2
        r = max(y_max - y_min, x_max - x_min) / 2
        y0, y1 = int(cy - r - 5 * scale), int(cy + r + 5 * scale)
        x0, x1 = int(cx - r - 5 * scale), int(cx + r + 5 * scale)
        yy, xx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
        dist = np.hypot(yy - cy, xx - cx)
        annulus = (dist > r + 2 * scale) & (dist < r + 3.5 * scale)
        leaked = int((white[y0:y1 + 1, x0:x1 + 1] & annulus).sum())
        assert leaked == 0, f"{leaked} بكسل رقم أبيض خارج قرصه"


CASES = [
    ("one-step-logo", lambda: _poster(
        _steps(1, LONG_AR * 2, picture=_png_bytes((1280, 720), (0, 90, 200))),
        logo_data_uri=_logo_uri())),
    ("one-step-no-logo-empty", lambda: _poster(_steps(1, ""))),
    ("25-steps-4col-long-ar-url-timing", lambda: _poster(
        _steps(25, LONG_AR + URL + " ثم تابع عند 00:01:02."),
        logo_data_uri=_logo_uri())),
    ("60-steps-en-long", lambda: _poster(
        _steps(60, "Open settings and review every account at 00:00:51 "
                   "before saving any permission change in the system. " * 2),
        language="en", title="Guide", logo_data_uri=_logo_uri())),
    ("whitespace-and-result-only", lambda: _poster(
        _steps(2, "   ", result=LONG_AR * 2), logo_data_uri=_logo_uri())),
    ("unbreakable-arabic-300", lambda: _poster(
        _steps(6, "افتح" + "الإعداداتالمتقدمةللمستخدمين" * 12 + "ثماحفظ"),
        logo_data_uri=_logo_uri())),
    ("quoted-nbsp-4col", lambda: _poster(
        _steps(25, "اضغط «إدارة المستخدمين والصلاحيات المتقدمة جدًا» ثم احفظ."),
        logo_data_uri=_logo_uri())),
    ("mixed-bidi-emoji-cjk", lambda: _poster(
        _steps(6, "افتح Settings ⚙️ ثم 设定 عند 00:00:51 واضغط Save حفظًا "
                   "نهائيًا قبل الخروج من النظام كله."),
        logo_data_uri=_logo_uri())),
    ("header-extremes", lambda: _poster(
        _steps(2, LONG_AR), title="عنوان" + "طويلجدًا" * 30,
        source=URL, system="نظام" + "طويل" * 40,
        start=[URL, LONG_AR * 2], results=[URL, LONG_AR],
        footer=URL, version="9" * 40, logo_data_uri=_logo_uri())),
    ("many-groups-long-names", lambda: _poster(
        sum((_steps(2, LONG_AR, group=f"نظام{i}" + "طويل" * 20)
             for i in range(12)), []),
        logo_data_uri=_logo_uri())),
    ("tall-logo", lambda: _poster(
        _steps(2, LONG_AR, picture=_png_bytes((1280, 720), (0, 90, 200))),
        logo_data_uri="data:image/png;base64," + base64.b64encode(
            _png_bytes((60, 3000), (94, 234, 212))).decode())),
    ("wide-logo", lambda: _poster(
        _steps(2, LONG_AR, picture=_png_bytes((1280, 720), (0, 90, 200))),
        logo_data_uri="data:image/png;base64," + base64.b64encode(
            _png_bytes((4000, 60), (94, 234, 212))).decode())),
    ("tiny-logo", lambda: _poster(
        _steps(2, LONG_AR),
        logo_data_uri="data:image/png;base64," + base64.b64encode(
            _png_bytes((8, 8), (94, 234, 212))).decode())),
    ("corrupt-logo", lambda: _poster(
        _steps(2, LONG_AR),
        logo_data_uri="data:image/png;base64,!!!not-base64!!!")),
    ("uneven-row", lambda: _poster(
        _steps(1, LONG_AR * 4)
        + _steps(1, "قصير.", picture=_png_bytes((1280, 720), (0, 90, 200))),
        logo_data_uri=_logo_uri())),
]


@pytest.mark.parametrize("name,make", CASES, ids=[c[0] for c in CASES])
def test_adversary2_contained(tmp_path, name, make):
    poster = make()
    img = _render(tmp_path, poster)
    _assert_contained(img, steps=len(poster.steps))
    _assert_digits_inside_discs(img)


def test_adversary2_step_numbers_100_to_150(tmp_path):
    img = _render(tmp_path, _poster(_steps(150, "راجع ثم احفظ."),
                                     logo_data_uri=_logo_uri()))
    _assert_contained(img, steps=150)
    _assert_digits_inside_discs(img)


def test_adversary2_step_number_1000_disc(tmp_path):
    from screenguide.infographic import PosterStep

    img = _render(tmp_path, _poster(
        [PosterStep(1000, "خطوة أخيرة عند 00:00:51."),
         PosterStep(1001, "تابع.")], logo_data_uri=_logo_uri()))
    _assert_contained(img)
    _assert_digits_inside_discs(img)


def test_adversary2_extreme_tall_shot_keeps_poster_readable(tmp_path):
    from screenguide.infographic import PosterStep

    img = _render(tmp_path, _poster(
        [PosterStep(1, "راجع اللقطة الطويلة.",
                    picture=_png_bytes((120, 6000), (0, 90, 200))),
         PosterStep(2, "خطوة قصيرة.")], logo_data_uri=_logo_uri()))
    _assert_contained(img)
    scale = img.shape[1] / 1600
    assert scale >= 1.5, f"مقياس الرسم انهار إلى {scale:.2f} بلقطة واحدة"
    blue = (img[:, :, 2] > 150) & (img[:, :, 0] < 60) \
        & (img[:, :, 1] > 50) & (img[:, :, 1] < 140)
    ys, xs = np.nonzero(blue)
    assert len(xs), "اللقطة غائبة"
    shot_h = (ys.max() - ys.min() + 1) / scale
    assert shot_h <= 1400, f"ارتفاع اللقطة {shot_h:.0f}px يبتلع البطاقة"
    _, _, bottom = _card_band(img)
    gap = (bottom - ys.max()) / scale
    assert gap <= 40, f"فراغ {gap:.0f}px تحت اللقطة داخل البطاقة"


def test_adversary2_extreme_wide_and_tiny_shots(tmp_path):
    from screenguide.infographic import PosterStep

    img = _render(tmp_path, _poster(
        [PosterStep(1, "بانوراما.", picture=_png_bytes((6000, 120), (0, 90, 200))),
         PosterStep(2, "نقطة.", picture=_png_bytes((2, 2), (0, 90, 200)))],
        logo_data_uri=_logo_uri()))
    _assert_contained(img)
    _assert_digits_inside_discs(img)
    _, _, bottom = _card_band(img)
    blue = (img[:, :, 2] > 150) & (img[:, :, 0] < 60) \
        & (img[:, :, 1] > 50) & (img[:, :, 1] < 140)
    ys, _xs = np.nonzero(blue)
    gap = (bottom - ys.max()) / (img.shape[1] / 1600)
    assert gap <= 40, f"فراغ {gap:.0f}px تحت اللقطات داخل البطاقة"


def test_adversary2_html_result_url_and_big_number():
    from screenguide.infographic import PosterStep, poster_html

    html = poster_html(_poster(
        [PosterStep(1000, "احفظ.", result=URL),
         PosterStep(1001, "تابع.")], logo_data_uri=_logo_uri()))
    result_css = re.search(r"\.result\s*\{([^}]*)\}", html).group(1)
    assert "overflow-wrap:anywhere" in result_css.replace(" ", ""), \
        "نتيجة HTML برابط لا يُكسر تُقصّ داخل البطاقة"
    # رقم 1000 لا يفيض عن دائرة 54px بخط 26px في HTML أيضًا.
    num = re.search(r'class="num"[^>]*>1000<', html)
    assert num, "رقم الخطوة غائب من HTML"
    tag = html[max(0, num.start() - 120):num.end()]
    size = re.search(r"font-size:\s*(\d+)px", tag)
    assert size and int(size.group(1)) < 26, \
        "خط رقم 1000 في HTML لم يُصغَّر ليدخل الدائرة"
    shot_css = re.search(r"\.shot img\s*\{([^}]*)\}", html).group(1)
    assert "max-height" in shot_css, \
        "لقطة HTML شديدة الطول بلا سقف ارتفاع تبتلع الصفحة"
