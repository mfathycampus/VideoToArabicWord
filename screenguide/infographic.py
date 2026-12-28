"""رحلةٌ واحدة، صورةٌ واحدة: الإجراء إنفوجرافيكًا.

الشكل الذي تتناقله المدارس على واتساب — صورة طويلة واحدة، شريط عنوان،
خطواتٌ مرقّمة كلٌّ منها بالجزء الذي يهمّ من الشاشة، مجمّعةٌ بالنظام الذي
تقع فيه («أولاً: في «نور»») — مصنوعًا مما سُجّل فعلًا لا من لقطاتٍ ملصوقة
باليد. منقولٌ من WebDoc (``documentation/infographic.py``).

شيئان يُبقيانه حادًّا:

* صورة كل خطوة تُقصّ من اللقطة **الأصلية** بدقّتها حول العنصر، ثم تُصغَّر —
  لا مصغّرة من مصغّرة (``pictures.step_picture``).
* الصفحة تُرسم بمحرّك نصوص حقيقي يشكّل العربية ويرتّبها (Qt)، بضعف الكثافة
  — لا حرفًا حرفًا على صورة.

WebDoc يصوّر صفحة HTML بمتصفّحه المدمج؛ معين لا يشحن متصفّحًا، فالتخطيط
نفسه يُرسم بـ ``QPainter``، وتُكتب نسخة HTML بجانب الصورة للطباعة والمشاركة.
"""
from __future__ import annotations

import base64
import html
import io
import json
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Sequence, Tuple

if TYPE_CHECKING:  # pragma: no cover
    from screenguide.guide import Guide

ORDINALS_AR = ("أولاً", "ثانياً", "ثالثاً", "رابعاً", "خامساً", "سادساً", "سابعاً",
               "ثامناً", "تاسعاً", "عاشراً")

#: ألوان معين (ui/theme): حبر الشعار والفيروزي.
INK = "#0B2E2A"
DEEP = "#115E59"
ACCENT = "#0F766E"
LIGHT = "#5EEAD4"
MUTED = "#475569"
LINE = "#E2E8F0"
BG = "#EEF5F3"
BADGE = "#DC2626"
OK = "#047857"

#: عرض الصفحة بالبكسل المنطقي، ومضاعف الكثافة عند الرسم.
PAGE_WIDTH = 1600
SCALE = 2


@dataclass
class PosterStep:
    number: int
    instruction: str
    result: Optional[str] = None
    #: بايتات PNG لصورة الخطوة، مقصوصة ومعلَّمة (``pictures.step_picture``).
    picture: Optional[bytes] = None
    #: النظام أو البرنامج الذي تقع فيه الخطوة.
    group: Optional[str] = None


@dataclass
class Poster:
    title: str
    steps: List[PosterStep]
    language: str = "ar"
    #: الدليل الذي جاء منه، يظهر شريحةً تحت العنوان.
    source: str = ""
    #: النظام الوحيد الذي تقع فيه الرحلة كلّها.
    system: str = ""
    start: List[str] = field(default_factory=list)
    results: List[str] = field(default_factory=list)
    footer: str = ""
    #: D-262: شعار المخرجات المختار مضمَّنًا — الإنفوجرافيك كان
    #: المخرج الوحيد بلا شعار فعلي رغم وعد «شعار المستندات والمخرجات».
    logo_data_uri: str = ""
    version: str = ""
    made_on: Optional[date] = None
    #: نُقّي بهذا الإعداد أصلًا فلا تُعاد تنقيته (صور ونصوص) كل مخرج.
    _scrubbed_for: Optional[bool] = field(default=None, repr=False,
                                          compare=False)


#: رموز تحكّم/اتجاه لا مكان لها في صورة قابلة للمشاركة: تُقلب ترتيب
#: النص أو تُخفيه. ‏ZWNJ/ZWJ (200C/200D) تبقى — العربية والفارسية تحتاجها.
_CONTROL = re.compile(
    "[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def _clean_text(text: Optional[str], *, anonymize: bool = True) -> str:
    """نصٌّ كما يخرج في الإنفوجرافيك: بلا رموز تحكّم، ومنقّى كالمستند.

    الإنفوجرافيك أكثر مخرج يُشارَك (واتساب/طباعة)، فلا يجوز أن يتسرّب
    فيه بريد أو سرّ أو اسم مُوّه في الدليل نفسه. التنقية هي نفسها
    (``document.privacy.scrub_value``) وبنفس افتراضي إخفاء الأسماء.
    """
    from document.privacy import scrub_value

    plain = _CONTROL.sub(" ", str(text or ""))
    return scrub_value(plain, detect_names=anonymize)


def _clean_picture(picture: Optional[bytes]) -> Optional[bytes]:
    """لقطة الخطوة معاد ترميزها: بلا EXIF/نصوص PNG وصفية، أو لا صورة.

    التالف أو ما تعذّر التحقق منه يخرج ببطاقة نصية نظيفة (fail-closed)
    لا بصورة مكسورة ولا ببيانات وصفية لم يرها الدليل.
    """
    if not picture:
        return None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(picture)) as raw:
            raw.load()
            image = raw.convert("RGB")
        out = io.BytesIO()
        image.save(out, format="PNG", optimize=True)
        return out.getvalue()
    except Exception:
        return None


def _scrubbed_poster(poster: Poster, *, anonymize: bool = True) -> Poster:
    """نسخة منقّاة كاملة — الأصل لا يُمسّ، ولا حقل يخرج خامًا."""
    if poster._scrubbed_for is anonymize:
        return poster
    clean = lambda text: _clean_text(text, anonymize=anonymize)  # noqa: E731
    return replace(
        poster,
        _scrubbed_for=anonymize,
        title=clean(poster.title),
        source=clean(poster.source),
        system=clean(poster.system),
        start=[text for text in map(clean, poster.start) if text],
        results=[text for text in map(clean, poster.results) if text],
        footer=clean(poster.footer),
        version=clean(poster.version),
        steps=[replace(step,
                       instruction=clean(step.instruction),
                       result=clean(step.result) if step.result else None,
                       picture=_clean_picture(step.picture),
                       group=clean(step.group) if step.group else None)
               for step in poster.steps],
    )


def columns_for(count: int) -> int:
    if count <= 4:
        return 2
    if count <= 24:
        return 3
    return 4


def groups_of(steps: Sequence[PosterStep]) -> List[Tuple[Optional[str], List[PosterStep]]]:
    """الخطوات المتتالية في النظام نفسه معًا، بترتيب وقوعها.

    خطوةٌ لا يُعرف نظامها تبقى مع التي قبلها.
    """
    out: List[Tuple[Optional[str], List[PosterStep]]] = []
    for step in steps:
        key = step.group or None
        if out and (key is None or key == out[-1][0]):
            out[-1][1].append(step)
        elif out and out[-1][0] is None:
            out[-1] = (key, [*out[-1][1], step])
        else:
            out.append((key, [step]))
    return out


def count_label(n: int, ar: bool) -> str:
    if not ar:
        return f"{n} step" if n == 1 else f"{n} steps"
    if n == 1:
        return "خطوة واحدة"
    if n == 2:
        return "خطوتان"
    return f"{n} خطوات" if 3 <= n <= 10 else f"{n} خطوة"


def _q(text: str, ar: bool) -> str:
    return f"«{text}»" if ar else f"“{text}”"


def _e(text: str) -> str:
    return html.escape(text or "", quote=True)


_QUOTED = re.compile(r"(«[^»]{1,80}»|“[^”]{1,80}”)")


def marked(text: Optional[str], color: str = DEEP) -> str:
    """مُهرَّب، وأسماء العناصر بين «» بالخط العريض — ما تبحث عنه العين."""
    if not text:
        return ""
    # الاسم بين «» لا يُكسر على سطرين: «File» آخر سطر و«name» أول التالي
    # يقرؤه القارئ اسمين. المسافات داخله غير قابلة للكسر — ما لم يطل
    # الاسم فيفيض عن البطاقة، فحينها الكسر عند مسافة أهون من الفيض.
    return "".join(
        f'<b style="color:{color}">'
        f'{_e(part).replace(" ", "&nbsp;") if len(part) <= 48 else _e(part)}</b>'
        if _QUOTED.fullmatch(part) else _e(part)
        for part in _QUOTED.split(text))


def _brand(ar: bool) -> str:
    return "أُعدّ بواسطة معين من تسجيل فعلي" if ar else "Made with Moeen from a real recording"


def _chips(poster: Poster, ar: bool, show_groups: bool) -> List[str]:
    chips = [poster.source] if poster.source else []
    if poster.system and not show_groups:
        chips.append(("في " if ar else "In ") + _q(poster.system, ar))
    chips.append(count_label(len(poster.steps), ar))
    return chips


def _group_heading(index: int, group: str, ar: bool) -> str:
    ordinal = ORDINALS_AR[index] if ar and index < len(ORDINALS_AR) else f"{index + 1}"
    return f"{ordinal}: في {_q(group, ar)}" if ar else f"{ordinal}. In {_q(group, ar)}"


def _footer(poster: Poster) -> str:
    made = (poster.made_on or date.today()).isoformat()
    bits = [b for b in (poster.footer, f"v{poster.version}" if poster.version else "", made) if b]
    return " · ".join(bits)


def _chip_rows(widths: Sequence[float], max_width: float,
               gap: float = 12.0) -> List[List[int]]:
    """شرائح الترويسة صفوفًا لا تفيض: شريحة أطول من الصف تأخذ صفًّا وحدها
    (ونصّها يُقصّ بعلامة حذف عند الرسم لا يخرج عن الصفحة)."""
    rows: List[List[int]] = []
    used = 0.0
    for index, width in enumerate(widths):
        width = min(float(width), max_width)
        if rows and used + gap + width > max_width:
            rows.append([])
            used = 0.0
        if not rows:
            rows.append([])
        if rows[-1]:
            used += gap
        rows[-1].append(index)
        used += width
    return rows


def _footer_stacked(footer_width: float, brand_width: float,
                    max_width: float, gap: float = 24.0) -> bool:
    """تذييلٌ طويل وسطر العلامة لا يتداخلان: يُكدَّسان سطرين عند الحاجة."""
    return footer_width + gap + brand_width > max_width


# ======================================================================== HTML
def poster_html(poster: Poster, *, anonymize: bool = True) -> str:
    """الإنفوجرافيك صفحةً واحدة — للطباعة أو الفتح في أي متصفّح."""
    poster = _scrubbed_poster(poster, anonymize=anonymize)
    ar = poster.language.startswith("ar")
    groups = groups_of(poster.steps)
    show_groups = len([g for g, _ in groups if g]) > 1
    cols = columns_for(len(poster.steps))
    chips = "".join(f'<span class="chip">{_e(c)}</span>' for c in _chips(poster, ar, show_groups))
    start = "".join(f"<li>{marked(item, '#fff')}</li>" for item in poster.start)

    sections: List[str] = []
    for index, (group, steps) in enumerate(groups):
        heading = ""
        if show_groups and group:
            arrow = "◀" if ar else "▶"
            heading = (f'<h2 class="group"><span class="arrow">{arrow}</span>'
                       f'{_e(_group_heading(index, group, ar))}</h2>')
        cards = "".join(_card(step) for step in steps)
        sections.append(f'<section>{heading}<div class="grid">{cards}</div></section>')

    results = ""
    if poster.results:
        label = "النتيجة" if ar else "Result"
        items = "".join(f"<li>{marked(r)}</li>" for r in poster.results)
        results = (f'<div class="outcome"><span class="tick">✓</span>'
                   f'<div><strong>{label}</strong><ul>{items}</ul></div></div>')

    return f"""<!doctype html>
<html lang="{'ar' if ar else 'en'}" dir="{'rtl' if ar else 'ltr'}">
<head><meta charset="utf-8"><title>{_e(poster.title)}</title>
<style>{_CSS.replace('__COLS__', str(cols))}</style></head>
<body><div class="poster">
<header>
  {f'<img class="logo" src="{poster.logo_data_uri}" alt="">' if poster.logo_data_uri.startswith("data:image/") else ''}
  <div class="kicker">{'دليل خطوة بخطوة' if ar else 'Step-by-step guide'}</div>
  <h1>{_e(poster.title)}</h1>
  <div class="chips">{chips}</div>
  {f'<ul class="start">{start}</ul>' if start else ''}
</header>
<main>{''.join(sections)}{results}</main>
<footer><span>{_e(_footer(poster))}</span><span class="brand">{_e(_brand(ar))}</span></footer>
</div></body></html>"""


def _card(step: PosterStep) -> str:
    picture = ""
    if step.picture:
        data = base64.b64encode(step.picture).decode("ascii")
        alt = _e(f"الخطوة {step.number}: {step.instruction}")
        picture = f'<div class="shot"><img src="data:image/png;base64,{data}" alt="{alt}"></div>'
    result = f'<div class="result">{marked(step.result)}</div>' if step.result else ""
    # رقم كبير لا يفيض عن دائرة 54px: الخط يصغر بقدر طول الرقم.
    num_px = {1: 26, 2: 26, 3: 19, 4: 15}.get(len(str(step.number)), 12)
    return (f'<article class="card">'
            f'<div class="head"><span class="num" '
            f'style="font-size:{num_px}px">{step.number}</span>'
            f'<div><div class="text">{marked(step.instruction)}</div>{result}</div></div>'
            f'{picture}</article>')


_CSS = f"""
* {{ box-sizing:border-box; margin:0; padding:0; }}
html, body {{ background:{BG}; }}
body {{ max-width:1600px; margin:0 auto; color:#0f172a;
       font-family:"Segoe UI","Tahoma","Noto Sans Arabic","Arial",sans-serif; }}
.poster {{ padding-bottom:36px; }}
header {{ position:relative; overflow:hidden; color:#fff; padding:54px 72px 58px;
         background:linear-gradient(135deg,{INK} 0%,{DEEP} 45%,{ACCENT} 75%,#14B8A6 100%); }}
.kicker {{ font-size:20px; font-weight:600; opacity:.85; }}
.logo {{ display:block; max-height:84px; max-width:320px; margin-bottom:18px;
         background:rgba(255,255,255,.92); border-radius:14px; padding:8px 14px; }}
h1 {{ font-size:54px; font-weight:800; line-height:1.3; margin-top:8px; overflow-wrap:anywhere; }}
.chips {{ display:flex; flex-wrap:wrap; gap:12px; margin-top:20px; }}
.chip {{ font-size:20px; padding:7px 18px; border-radius:999px; max-width:100%;
        overflow-wrap:anywhere;
        background:rgba(255,255,255,.15); border:1px solid rgba(255,255,255,.35); }}
.start {{ list-style:none; margin-top:18px; font-size:21px; opacity:.95;
         overflow-wrap:anywhere; }}
.start li::before {{ content:"●"; margin-inline-end:10px; color:{LIGHT}; }}
main {{ padding:12px 56px 0; }}
section {{ margin-top:34px; }}
h2.group {{ display:inline-flex; align-items:center; gap:14px; font-size:30px; font-weight:800;
           max-width:100%; overflow-wrap:anywhere;
           color:{DEEP}; background:#fff; padding:12px 30px; border-radius:16px;
           border:2px solid #99F6E4; margin-bottom:22px; }}
h2.group .arrow {{ font-size:18px; color:{ACCENT}; }}
.grid {{ display:flex; flex-wrap:wrap; justify-content:center; align-items:flex-start; gap:28px; }}
.grid > .card {{ width:calc((100% - (__COLS__ - 1) * 28px) / __COLS__); }}
.card {{ background:#fff; border-radius:22px; border:1px solid {LINE}; overflow:hidden;
        box-shadow:0 1px 2px rgba(15,23,42,.05), 0 10px 28px rgba(15,23,42,.08); }}
.head {{ display:flex; gap:16px; align-items:flex-start; padding:22px 24px 18px; }}
.num {{ flex:none; width:54px; height:54px; border-radius:50%; display:grid; place-items:center;
       color:#fff; font-size:26px; font-weight:800; background:{BADGE};
       box-shadow:0 0 0 4px #fee2e2; }}
.text {{ font-size:22px; font-weight:600; line-height:1.6; padding-top:8px; overflow-wrap:anywhere; }}
.result {{ margin-top:6px; font-size:18px; color:{MUTED}; line-height:1.5;
         overflow-wrap:anywhere; }}
.shot {{ margin:0 20px 20px; border-radius:16px; overflow:hidden; border:1px solid {LINE}; }}
.shot img {{ display:block; width:100%; height:auto; max-height:1380px;
           object-fit:contain; }}
.outcome {{ display:flex; gap:18px; align-items:flex-start; margin-top:34px; padding:24px 30px;
           border-radius:20px; background:#ecfdf5; border:2px solid #a7f3d0; color:#064e3b; }}
.outcome .tick {{ flex:none; width:46px; height:46px; border-radius:50%; display:grid;
                 place-items:center; background:{OK}; color:#fff; font-size:26px; font-weight:800; }}
.outcome strong {{ font-size:24px; }}
.outcome ul {{ list-style:none; margin-top:6px; font-size:21px; line-height:1.6;
              overflow-wrap:anywhere; }}
footer {{ display:flex; flex-wrap:wrap; justify-content:space-between; gap:8px 20px;
         margin:38px 56px 0; overflow-wrap:anywhere;
         padding-top:18px; border-top:1px solid #cbd5e1; color:{MUTED}; font-size:17px; }}
footer .brand {{ font-weight:600; }}
@media print {{ body {{ max-width:none; }} }}
"""


# ======================================================================== PNG
def render_png(poster: Poster, path: Path, *, anonymize: bool = True) -> Path:
    """يرسم الإنفوجرافيك صورة PNG بـ Qt (يحتاج ``QGuiApplication`` قائمًا).

    الكتابة ذرّية: تُرسم الصورة بايتاتٍ في الذاكرة ثم تُستبدل دفعةً
    واحدة، فلا يبقى PNG نصف مكتوب ولا يُفقد السابق السليم عند الفشل.
    """
    poster = _scrubbed_poster(poster, anonymize=anonymize)
    from PyQt6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
    from PyQt6.QtGui import (
        QBrush,
        QColor,
        QFont,
        QImage,
        QLinearGradient,
        QPainter,
        QPainterPath,
        QPen,
        QTextDocument,
        QTextOption,
    )

    ar = poster.language.startswith("ar")
    direction = Qt.LayoutDirection.RightToLeft if ar else Qt.LayoutDirection.LeftToRight
    families = ["Segoe UI", "Tahoma", "Noto Sans Arabic", "DejaVu Sans", "Arial"]

    def font(px: float, weight: int = 400) -> QFont:
        f = QFont()
        f.setFamilies(families)
        f.setPixelSize(int(px))
        f.setWeight(QFont.Weight(weight))
        return f

    def doc(html_text: str, width: float, px: float, color: str, weight: int = 400,
            line: float = 1.55) -> QTextDocument:
        d = QTextDocument()
        d.setDocumentMargin(0)
        d.setDefaultFont(font(px, weight))
        option = QTextOption()
        option.setTextDirection(direction)
        option.setAlignment(Qt.AlignmentFlag.AlignRight if ar else Qt.AlignmentFlag.AlignLeft)
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        d.setDefaultTextOption(option)
        align = "right" if ar else "left"
        dir_ = "rtl" if ar else "ltr"
        d.setHtml(f'<div dir="{dir_}" align="{align}" style="color:{color};'
                  f'line-height:{int(line * 100)}%">{html_text}</div>')
        d.setTextWidth(width)
        return d

    def draw_doc(p: QPainter, d: QTextDocument, x: float, y: float) -> None:
        # قصّ على مستطيل المستند: حبر خطوط المنصة (إيموجي/CJK على
        # Windows) لا يفيض خارج البطاقة بنيويًا (فن المتاح).
        p.save()
        p.translate(x, y)
        size = d.size()
        p.setClipRect(QRectF(0, 0, size.width(), size.height()))
        d.drawContents(p)
        p.restore()

    groups = groups_of(poster.steps)
    show_groups = len([g for g, _ in groups if g]) > 1
    cols = columns_for(len(poster.steps))
    W = PAGE_WIDTH
    pad_x = 56
    gap = 28
    col_w = (W - 2 * pad_x - (cols - 1) * gap) / cols

    # ---------------------------------------------------------- القياس أولًا
    header_pad = 72
    inner = W - 2 * header_pad
    kicker = doc(_e("دليل خطوة بخطوة" if ar else "Step-by-step guide"), inner, 20,
                 "#CCFBF1", 600)
    title = doc(_e(poster.title), inner, 54, "#ffffff", 800, 1.3)
    chips = _chips(poster, ar, show_groups)
    start_docs = [doc("● " + marked(s, "#ffffff"), inner, 21, "#E6FFFA") for s in poster.start]
    chip_font = font(20)
    from PyQt6.QtGui import QFontMetricsF

    chip_metrics = QFontMetricsF(chip_font)
    chip_h = 40.0
    # شريحة أطول من الترويسة تُقصّ بعلامة حذف، والشرائح تلتف صفوفًا —
    # مصدر/نظام طويل لا يفيض أفقيًا عن الصفحة ولا يخرج منها.
    chips = [chip_metrics.elidedText(chip, Qt.TextElideMode.ElideRight,
                                     inner - 36) for chip in chips]
    chip_widths = [min(inner, chip_metrics.horizontalAdvance(chip) + 36)
                   for chip in chips]
    chip_rows = _chip_rows(chip_widths, inner)
    chips_h = len(chip_rows) * chip_h + max(0, len(chip_rows) - 1) * 10
    # D-311: الشعار كان في HTML وحده؛ رسم PNG لم يقرأ logo_data_uri
    # أصلًا فخرج الملصق المشارَك بتذييل نصي فقط. يُفكّ هنا ويُحجز له
    # ارتفاعه في الترويسة قبل القياس، على بطاقة بيضاء كـHTML.
    logo_image = QImage()
    if poster.logo_data_uri.startswith("data:image/") and "," in (
            poster.logo_data_uri):
        try:
            logo_image.loadFromData(base64.b64decode(
                poster.logo_data_uri.split(",", 1)[1]))
        except Exception:
            logo_image = QImage()
    logo_h = 0.0
    logo_w = 0.0
    if not logo_image.isNull():
        logo_h = min(84.0, float(logo_image.height()))
        logo_w = min(320.0, logo_h * logo_image.width()
                     / max(1, logo_image.height()))
        logo_h = logo_w * logo_image.height() / max(1, logo_image.width())
    header_h = 54 + kicker.size().height() + 8 + title.size().height() + 20 + chips_h
    if logo_h:
        header_h += logo_h + 18 + 16
    if start_docs:
        header_h += 18 + sum(d.size().height() + 4 for d in start_docs)
    header_h += 58

    def shot_box(image) -> Tuple[float, float]:
        # لقطة شديدة الطول لا تبتلع البطاقة ولا تسحق مقياس الملصق
        # كله: تُحتوى كاملة داخل صندوق أقصى ارتفاعه ضعف عرضه (لقطة هاتف طولية تسعه) وتتوسط
        # البطاقة، فلا يُقصّ منها شيء ولا يطول فراغ تحتها.
        max_w = col_w - 40
        max_h = max_w * 2.0
        w = max_w
        h = w * image.height() / max(1, image.width())
        if h > max_h:
            h = max_h
            w = h * image.width() / max(1, image.height())
        return w, h

    cards = []  # (step, head_doc, result_doc, image, height)
    for step in poster.steps:
        text_w = col_w - 24 * 2 - 54 - 16
        head = doc(marked(step.instruction), text_w, 22, "#0f172a", 600, 1.6)
        res = doc(marked(step.result), text_w, 18, MUTED) if step.result else None
        image = QImage()
        if step.picture:
            image.loadFromData(step.picture)
        text_h = 8 + head.size().height() + ((6 + res.size().height()) if res else 0)
        h = 22 + max(54.0, text_h) + 18
        if not image.isNull():
            h += shot_box(image)[1] + 20
        cards.append((step, head, res, image, h))
    # بالهوية لا بالرقم: رقمان مكرران لا يطغى أحدهما على بطاقة الآخر.
    by_step = {id(c[0]): c for c in cards}

    layout: List[Tuple[str, Any, float]] = []  # (kind, payload, height)
    y = header_h + 12
    for index, (group, steps) in enumerate(groups):
        y += 34
        if show_groups and group:
            heading = _group_heading(index, group, ar)
            layout.append(("group", (heading, y), 0))
            y += 30 * 1.6 + 24 + 22
        rows = [steps[i:i + cols] for i in range(0, len(steps), cols)]
        for row in rows:
            row_h = max(by_step[id(s)][4] for s in row)
            layout.append(("row", (row, y), row_h))
            y += row_h + gap
        y -= gap
    result_docs = [doc("• " + marked(r), W - 2 * pad_x - 30 * 2 - 46 - 18, 21, "#064e3b")
                   for r in poster.results]
    if result_docs:
        y += 34
        outcome_h = 24 + 34 + 6 + sum(d.size().height() for d in result_docs) + 24
        layout.append(("outcome", y, outcome_h))
        y += outcome_h
    footer_y = y + 38
    footer_text = QFontMetricsF(font(17)).elidedText(
        _footer(poster), Qt.TextElideMode.ElideRight, W - 2 * pad_x)
    brand_text = _brand(ar)
    footer_stacked = _footer_stacked(
        QFontMetricsF(font(17)).horizontalAdvance(footer_text),
        QFontMetricsF(font(17, 600)).horizontalAdvance(brand_text),
        W - 2 * pad_x)
    height = int(footer_y + 18 + 30 * (2 if footer_stacked else 1) + 36)

    # --------------------------------------------------------------- الرسم
    scale = float(SCALE)
    if W * height * scale * scale > 120_000_000:
        scale = max(0.25, (120_000_000 / max(1, W * height)) ** 0.5)
    # سقف أبعاد Qt/المشاركة: ملصق شديد الطول يُصغَّر بدل أن يفشل الرسم.
    scale = min(scale, 30000 / max(1, W), 30000 / max(1, height))
    image = QImage(max(1, int(W * scale)), max(1, int(height * scale)),
                   QImage.Format.Format_ARGB32)
    if image.isNull():
        raise OSError("تعذّر تخصيص صورة الإنفوجرافيك في الذاكرة")
    image.fill(QColor(BG))
    p = QPainter(image)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                     | QPainter.RenderHint.SmoothPixmapTransform)
    p.scale(scale, scale)
    p.setLayoutDirection(direction)

    gradient = QLinearGradient(QPointF(0, 0), QPointF(W, header_h))
    for stop, color in ((0.0, INK), (0.45, DEEP), (0.75, ACCENT), (1.0, "#14B8A6")):
        gradient.setColorAt(stop, QColor(color))
    p.fillRect(QRectF(0, 0, W, header_h), QBrush(gradient))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 18))
    p.drawEllipse(QPointF(W - 100 if ar else 100, -10), 260, 260)
    p.drawEllipse(QPointF(80 if ar else W - 80, header_h + 30), 170, 170)

    hy = 54.0
    if logo_h and not logo_image.isNull():
        # بطاقة بيضاء خلف الشعار فيُقرأ الملوّن على الترويسة الداكنة،
        # عند بداية السطر (يمين العربية) كموضعه في HTML.
        # W8: بطاقة الشعار لا تشارك اسم عرض عمود البطاقات؛ مشاركته
        # طغت على col_w ففاض نص البطاقة وتصغّرت لقطتها وبقي ارتفاعها.
        logo_plate_w, logo_plate_h = logo_w + 28, logo_h + 16
        card_x = W - header_pad - logo_plate_w if ar else header_pad
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 235))
        p.drawRoundedRect(QRectF(card_x, hy, logo_plate_w, logo_plate_h), 14, 14)
        p.drawImage(QRectF(card_x + 14, hy + 8, logo_w, logo_h), logo_image)
        hy += logo_plate_h + 18
    draw_doc(p, kicker, header_pad, hy)
    hy += kicker.size().height() + 8
    draw_doc(p, title, header_pad, hy)
    hy += title.size().height() + 20
    p.setFont(chip_font)
    for row_indexes in chip_rows:
        cx = W - header_pad if ar else header_pad
        for index in row_indexes:
            tw = chip_widths[index]
            rect = QRectF(cx - tw if ar else cx, hy, tw, chip_h)
            p.setPen(QPen(QColor(255, 255, 255, 90), 1))
            p.setBrush(QColor(255, 255, 255, 38))
            p.drawRoundedRect(rect, chip_h / 2, chip_h / 2)
            p.setPen(QColor("#ffffff"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, chips[index])
            cx = cx - tw - 12 if ar else cx + tw + 12
        hy += chip_h + 10
    hy -= 10
    if start_docs:
        hy += 18
        for d in start_docs:
            draw_doc(p, d, header_pad, hy)
            hy += d.size().height() + 4

    def x_for(col: int, count: int) -> float:
        row_w = count * col_w + (count - 1) * gap
        left = pad_x + (W - 2 * pad_x - row_w) / 2
        index = (count - 1 - col) if ar else col
        return left + index * (col_w + gap)

    for kind, payload, h in layout:
        if kind == "group":
            text, gy = payload
            gfont = font(30, 800)
            metrics = QFontMetricsF(gfont)
            arrow = "◀ " if ar else "▶ "
            # عنوان مجموعة طويل يُقصّ داخل الصفحة لا يفيض عنها.
            text = metrics.elidedText(arrow + text, Qt.TextElideMode.ElideRight,
                                      W - 2 * pad_x - 60)
            tw = min(W - 2 * pad_x, metrics.horizontalAdvance(text) + 60)
            gh = 30 * 1.6 + 24
            rect = QRectF(W - pad_x - tw if ar else pad_x, gy, tw, gh)
            p.setPen(QPen(QColor("#99F6E4"), 2))
            p.setBrush(QColor("#ffffff"))
            p.drawRoundedRect(rect, 16, 16)
            p.setFont(gfont)
            p.setPen(QColor(DEEP))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        elif kind == "row":
            row, ry = payload
            for col, step in enumerate(row):
                _, head, res, picture, card_h = by_step[id(step)]
                x = x_for(col, len(row))
                rect = QRectF(x, ry, col_w, card_h)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(15, 23, 42, 14))
                p.drawRoundedRect(rect.translated(0, 6), 22, 22)
                p.setPen(QPen(QColor(LINE), 1))
                p.setBrush(QColor("#ffffff"))
                p.drawRoundedRect(rect, 22, 22)
                # قصّ محتوى البطاقة كله على حدودها: لا حبر يفيض
                # لخلفية الصفحة مهما اختلفت خطوط المنصة.
                p.save()
                card_clip = QPainterPath()
                card_clip.addRoundedRect(rect, 22, 22)
                p.setClipPath(card_clip)
                # الرقم
                disc_x = x + col_w - 24 - 54 if ar else x + 24
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#FEE2E2"))
                p.drawEllipse(QRectF(disc_x - 4, ry + 22 - 4, 62, 62))
                p.setBrush(QColor(BADGE))
                p.drawEllipse(QRectF(disc_x, ry + 22, 54, 54))
                # رقم كبير (1000+) بخط 26 يفيض أبيضه عن القرص إلى
                # الهالة فيختفي: الخط يصغر حتى يسع القرص بهامشه.
                num_px = 26.0
                while num_px > 10 and QFontMetricsF(
                        font(num_px, 800)).horizontalAdvance(
                        str(step.number)) > 44:
                    num_px -= 1
                p.setFont(font(num_px, 800))
                p.setPen(QColor("#ffffff"))
                p.save()
                disc_path = QPainterPath()
                disc_path.addEllipse(QRectF(disc_x, ry + 22, 54, 54))
                p.setClipPath(disc_path)
                p.drawText(QRectF(disc_x, ry + 22, 54, 54), Qt.AlignmentFlag.AlignCenter,
                           str(step.number))
                p.restore()
                text_x = x + 24 if ar else x + 24 + 54 + 16
                ty = ry + 22 + 8
                draw_doc(p, head, text_x, ty)
                ty += head.size().height()
                if res is not None:
                    draw_doc(p, res, text_x, ty + 6)
                    ty += 6 + res.size().height()
                if not picture.isNull():
                    shot_w, shot_h = shot_box(picture)
                    # اللقطة ملتصقة بقاع البطاقة: بطاقة جارة أطول
                    # نصًا (خطوط Windows) لا تترك فراغًا تحتها.
                    top = ry + card_h - 18 - shot_h
                    target = QRectF(x + (col_w - shot_w) / 2, top,
                                    shot_w, shot_h)
                    clip = QPainterPath()
                    clip.addRoundedRect(target, 16, 16)
                    p.save()
                    p.setClipPath(clip)
                    p.drawImage(target, picture)
                    p.restore()
                    p.setPen(QPen(QColor(LINE), 1))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRoundedRect(target, 16, 16)
                p.restore()
        elif kind == "outcome":
            oy = payload
            rect = QRectF(pad_x, oy, W - 2 * pad_x, h)
            p.setPen(QPen(QColor("#a7f3d0"), 2))
            p.setBrush(QColor("#ecfdf5"))
            p.drawRoundedRect(rect, 20, 20)
            tick_x = rect.right() - 30 - 46 if ar else rect.left() + 30
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(OK))
            p.drawEllipse(QRectF(tick_x, oy + 24, 46, 46))
            p.setFont(font(26, 800))
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(tick_x, oy + 24, 46, 46), Qt.AlignmentFlag.AlignCenter, "✓")
            text_x = rect.left() + 30 if ar else tick_x + 46 + 18
            text_w = rect.width() - 30 * 2 - 46 - 18
            p.setFont(font(24, 700))
            p.setPen(QColor("#064e3b"))
            align = Qt.AlignmentFlag.AlignLeading
            p.drawText(QRectF(text_x, oy + 24, text_w, 34),
                       align | Qt.AlignmentFlag.AlignVCenter, "النتيجة" if ar else "Result")
            ty = oy + 24 + 34 + 6
            for d in result_docs:
                draw_doc(p, d, text_x, ty)
                ty += d.size().height()

    p.setPen(QPen(QColor("#cbd5e1"), 1))
    p.drawLine(QPointF(pad_x, footer_y), QPointF(W - pad_x, footer_y))
    p.setFont(font(17))
    p.setPen(QColor(MUTED))
    row = QRectF(pad_x, footer_y + 18, W - 2 * pad_x, 30)
    start_align = Qt.AlignmentFlag.AlignLeading
    end_align = Qt.AlignmentFlag.AlignTrailing
    p.drawText(row, start_align | Qt.AlignmentFlag.AlignVCenter, footer_text)
    p.setFont(font(17, 600))
    brand_row = row.translated(0, 30) if footer_stacked else row
    p.drawText(brand_row, end_align | Qt.AlignmentFlag.AlignVCenter, brand_text)
    p.end()

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    saved = image.save(buffer, "PNG")
    data = bytes(buffer.data())
    buffer.close()
    if not saved or not data:
        raise OSError("تعذّر حفظ الإنفوجرافيك PNG")
    from document.privacy import atomic_write_bytes

    return atomic_write_bytes(Path(path), data)


def _qt_ready() -> bool:
    try:
        from PyQt6.QtGui import QGuiApplication
    except Exception:
        return False
    return QGuiApplication.instance() is not None


#: سجلّ ما ولّده البرنامج في ``infographics/`` — التنظيف يحذف منه فقط،
#: فملف وضعه المستخدم بنفسه في المجلد لا يُمسّ.
_MANIFEST = ".maeen-infographics.json"


def _manifest_names(folder: Path) -> Tuple[Optional[set], bool]:
    """``(أسماء المولَّد سابقًا، هل السجلّ تالف)``.

    الغياب (``None``) يعني مخرجات من إصدار قبل السجلّ (تُعامل كل
    HTML/PNG قديمة كمولَّدة، كالسلوك السابق)؛ التلف يعني لا حذف أصلًا —
    ملف مستخدم أهون من مخرج قديم يبقى معلنًا في السجلّ.
    """
    path = folder / _MANIFEST
    if not path.exists() and not path.is_symlink():
        return None, False
    if path.is_symlink() or not path.is_file():
        return set(), True
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        names = raw.get("files") if isinstance(raw, dict) else None
        if not isinstance(names, list):
            return set(), True
    except Exception:
        return set(), True
    out = set()
    for name in names:
        name = str(name)
        # اسم ملف فقط داخل المجلد: لا عبور ولا مسار مطلق من سجلّ معدَّل.
        if (name and Path(name).name == name
                and Path(name).suffix.lower() in (".html", ".png")):
            out.add(name)
    return out, False


def _stem_key(stem: str) -> str:
    """مفتاح تصادم الأسماء كما يراه Windows: بلا حساسية حالة/تركيب."""
    return unicodedata.normalize("NFKC", stem).casefold()


def write_infographics(guide: "Guide", *, log: Optional[Callable[[str], None]] = None,
                       anonymize: bool = True, redactor=None) -> List[Path]:
    """صورةٌ واحدة (ونسخة HTML) لكل رحلة في الدليل، في ``infographics/``.

    القديم لا يُحذف قبل نجاح الجديد: تُبنى كل الملصقات أولًا، ويُرسم
    PNG في ملف مرحلي بجوار هدفه، ولا يُستبدل الزوج (HTML/PNG) إلا بعد
    جاهزيته، وكل كتابة ذرّية. تنظيف مخرجات إجراءات لم تعد موجودة آخر
    خطوة وبعد نجاح الكل، ومن سجلّ المولَّد فقط.
    """
    from document.privacy import atomic_write_text, sanitized_output_stem
    from screenguide.guide import poster_for, safe_name

    say = log or (lambda _m: None)
    folder = Path(guide.folder) / "infographics"
    # رابط رمزي في موضع المجلد قد يكتب خارج مجلد الدليل: لا نتبعه.
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        say("الإنفوجرافيك: مجلد infographics رابط رمزي أو ليس مجلدًا — "
            "لم يُكتب شيء خارجه؛ احذفه وأعد المحاولة.")
        return []
    folder.mkdir(parents=True, exist_ok=True)
    if (folder.is_symlink()
            or folder.resolve().parent != Path(guide.folder).resolve()):
        say("الإنفوجرافيك: تعذّر التحقق أن infographics داخل مجلد الدليل — "
            "لم يُكتب شيء.")
        return []

    # ------------------------------------------------ البناء قبل أي مسّ
    posters: List[Poster] = []
    failures = 0
    for journey in guide.journeys():
        try:
            poster = _scrubbed_poster(
                poster_for(guide, journey, anonymize=anonymize,
                           redactor=redactor),
                anonymize=anonymize)
        except Exception as exc:  # رحلة واحدة لا تُسقط البقية ولا القديم
            failures += 1
            say(f"تعذّر بناء إنفوجرافيك إحدى الرحلات: "
                f"{_clean_text(str(exc), anonymize=anonymize)}")
            continue
        if poster.steps:
            posters.append(poster)

    can_draw = _qt_ready()
    written: List[Path] = []
    current: set = set()
    used: set = set()
    for poster in posters:
        # اسم الملف من العنوان المنقّى: لا سرّ ولا اسم في اسم قابل للمشاركة.
        name = safe_name(sanitized_output_stem(poster.title,
                                               anonymize=anonymize), "إجراء")
        stem, n = name, 2
        while _stem_key(stem) in used:
            stem, n = f"{name} ({n})", n + 1
        used.add(_stem_key(stem))
        html_path = folder / f"{stem}.html"
        png_path = folder / f"{stem}.png"

        staged: Optional[Path] = None
        png_error: Optional[Exception] = None
        if can_draw:
            try:
                fd, tmp = tempfile.mkstemp(dir=str(folder),
                                           prefix=".infographic-",
                                           suffix=".png")
                os.close(fd)
                staged = Path(tmp)
                render_png(poster, staged, anonymize=anonymize)
            except Exception as exc:  # مخرج إضافي لا شرط نجاح
                png_error = exc
                if staged is not None:
                    staged.unlink(missing_ok=True)
                    staged = None
        try:
            atomic_write_text(html_path,
                              poster_html(poster, anonymize=anonymize))
        except Exception as exc:
            # الزوج القديم سليم كما هو: لم يُستبدل HTML ولا PNG.
            failures += 1
            if staged is not None:
                staged.unlink(missing_ok=True)
            say(f"تعذّرت كتابة إنفوجرافيك «{poster.title}»: "
                f"{_clean_text(str(exc), anonymize=anonymize)} — "
                "بقي السابق كما هو.")
            continue
        written.append(html_path)
        current.add(html_path.name)
        if staged is not None:
            try:
                os.replace(staged, png_path)
            except OSError as exc:
                failures += 1
                staged.unlink(missing_ok=True)
                # HTML جديد وPNG قديم زوج مضلّل: يُحذف القديم معلنًا.
                png_path.unlink(missing_ok=True)
                say(f"تعذّر نشر PNG إنفوجرافيك «{poster.title}»: "
                    f"{_clean_text(str(exc), anonymize=anonymize)} — "
                    "كُتب HTML وحُذف PNG السابق حتى لا يُقدَّم كحالي.")
            else:
                written.append(png_path)
                current.add(png_path.name)
        else:
            # بلا PNG جديد (لا بيئة رسم أو فشل الرسم): السابق لا يبقى
            # بجانب HTML جديد فيُقرأ كحالي.
            if png_path.is_symlink() or png_path.is_file():
                png_path.unlink(missing_ok=True)
            if png_error is not None:
                say(f"تعذّر رسم إنفوجرافيك «{poster.title}»: "
                    f"{_clean_text(str(png_error), anonymize=anonymize)} — "
                    "كُتب HTML فقط.")

    # --------------------------------------- تنظيف القديم بعد النجاح
    previous, manifest_corrupt = _manifest_names(folder)
    if failures:
        say("الإنفوجرافيك: لم تُنظَّف المخرجات القديمة لوقوع فشل — "
            "قد تبقى ملفات لإجراءات محذوفة حتى إعادة ناجحة.")
        if previous is None:  # قبل السجلّ: يُسجَّل الموجود ليُنظَّف لاحقًا
            previous = {old.name for old in folder.iterdir()
                        if old.suffix.lower() in (".html", ".png")
                        and (old.is_file() or old.is_symlink())}
        keep = current | previous
    else:
        if previous is None:  # إصدار قبل السجلّ: كل قديم مولَّد
            previous = {old.name for old in folder.iterdir()
                        if old.suffix.lower() in (".html", ".png")
                        and (old.is_file() or old.is_symlink())}
        elif manifest_corrupt:
            say("الإنفوجرافيك: سجلّ المخرجات تالف — لم يُحذف شيء قديم "
                "حتى لا يُمسّ ملف مستخدم.")
        for stale in sorted(previous - current):
            target = folder / stale
            if target.is_symlink() or target.is_file():
                target.unlink(missing_ok=True)
        keep = current
    try:
        atomic_write_text(folder / _MANIFEST, json.dumps(
            {"files": sorted(keep)}, ensure_ascii=False, indent=2))
    except Exception as exc:
        say(f"الإنفوجرافيك: تعذّر حفظ سجلّ المخرجات: "
            f"{_clean_text(str(exc), anonymize=anonymize)}")

    pngs = [p for p in written if p.suffix == ".png"]
    if pngs:
        say(f"الإنفوجرافيك: {len(pngs)} صورة في مجلد infographics")
    elif written:
        say("الإنفوجرافيك: كُتب HTML فقط — تعذّر رسم PNG في هذه البيئة.")
    elif not failures:
        say("الإنفوجرافيك: لا إجراءات بخطوات — لا صورة، وحُذفت "
            "المخرجات القديمة حتى لا تُقدَّم كحالية.")
    return written
