"""قياس الطمس: ما نسبة الأسماء والبريد وأرقام الهوية التي **تُطمس فعلًا**؟

    python tools/eval_redaction.py                 # كل المصفوفة، بـ Tesseract
    python tools/eval_redaction.py --out D:\\tmp\\red --save-misses
    python tools/eval_redaction.py --oracle-only   # الكاشف وحده، بلا OCR

**لماذا (المرحلة 2 من خطة 18 نوفمبر):** وعد «إخفاء الأسماء» يُحكم عليه بما
**يفوته** لا بمتوسّط دقّة. كل اختبار حتى الآن يثبت أن حالةً بعينها تُطمس؛ لا
شيء يقول كم يفوت من أسماء بخطّ صغير أو صورة ضبابية أو بالعربية.

**المنهج:** شاشات اصطناعية (جدول درجات، شريط عنوان، مسار ملف، شاشة دخول)
تُرسم بخطّ المستودع على مصفوفة أحجام × ضبابية × سمة، ويُحفظ موضع كل كلمة.
ثم يُشغَّل الكاشف الإنتاجي نفسه (‏``find_name_boxes``، ``find_sensitive_boxes``،
``classify_screen``) مرّتين:

* **oracle** — بكلمات الرسم نفسها (OCR مثالي): ما يفوته هنا خطأ **الكاشف**.
* **ocr** — بـ Tesseract على الصورة: ما يفوته هنا ولا يفوت في oracle خطأ
  **القراءة**.

الهدف «مطموس» إن غطّت المستطيلاتُ (بهامش ``blur_boxes``) ``COVERED`` من مساحته.
الكلمات المحايدة («Settings»، «Next») تقيس الطمس الزائد.

الأسماء اصطناعية: تركيبات شائعة لا تشير إلى أحد. لا تُكتب صورة داخل المستودع.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FONTS = ROOT / "tools" / "fonts"
WIDTH, HEIGHT = 1366, 768

#: أحجام الخطّ بالبكسل: 11 نصّ واجهة ويب في لقطة 1366، و24 عنوان.
SIZES = (11, 14, 18, 24)
#: نصف قطر الضبابية (Gaussian): 0 لقطة نظيفة، 1.5 ضغط فيديو شديد.
BLURS = (0.0, 0.8, 1.5)
THEMES = ("light", "dark")

#: نسبة مساحة الهدف التي يجب أن تُغطّى ليُعدّ مطموسًا.
COVERED = 0.6
#: ‏``blur_boxes`` يوسّع كل مستطيل بهذا الهامش — يُحاكى هنا.
PAD = 3

#: أسماء أوّل في معجم ``video/redact`` — ويُقاس معها ما ليس فيه.
LISTED_FIRST = ("Sara", "Khalid", "Noura", "Faisal", "Reem", "Omar", "Huda", "Tariq")
UNLISTED_FIRST = ("Leen", "Jood", "Rital", "Talal", "Shoug", "Mishal", "Lujain", "Thamer")
SURNAMES = ("Alharbi", "Alqahtani", "Alshehri", "Alotaibi", "Aldosari", "Alzahrani",
            "Almutairi", "Alghamdi", "Alanazi", "Alsubaie")
ARABIC_NAMES = ("سارة الحربي", "خالد القحطاني", "نورة الشهري", "فيصل العتيبي",
                "ريم الدوسري", "عمر الزهراني")
DECOYS = ("Settings", "Dashboard", "Reports", "Next", "Submit", "Course Materials",
          "Grade Book", "Assignments", "Calendar", "Export")

#: أنواع الأهداف. ``name_ar`` فجوةٌ معروفة (الكاشف لاتيني) — يُقاس ليُرى حجمها.
KINDS = ("email", "name_listed", "name_unlisted", "name_ar", "id_row", "url_tail", "path")


@dataclass
class Target:
    kind: str
    text: str
    box: Tuple[float, float, float, float]          # left, top, width, height


@dataclass
class Screen:
    name: str
    size: int
    blur: float
    theme: str
    targets: List[Target] = field(default_factory=list)
    decoys: List[Target] = field(default_factory=list)
    words: List[dict] = field(default_factory=list)  # كلمات الرسم: OCR مثالي
    login: bool = False


# ---------------------------------------------------------------------
# الرسم
# ---------------------------------------------------------------------
def _raqm_available() -> bool:
    try:
        from PIL import features

        return bool(features.check("raqm"))
    except Exception:                                   # noqa: BLE001
        return False


_HAS_RAQM = _raqm_available()


def _font(size: int, arabic: bool = False):
    from PIL import ImageFont

    path = FONTS / ("Cairo-Arabic.ttf" if arabic else "Cairo-Latin.ttf")
    return ImageFont.truetype(str(path), size)


class _Canvas:
    """يرسم النصّ ويحفظ موضع كل كلمة وسطرها — كما يعيدها ``video.ocr``."""

    def __init__(self, theme: str):
        from PIL import Image, ImageDraw

        self.bg = (255, 255, 255) if theme == "light" else (32, 33, 36)
        self.fg = (30, 30, 30) if theme == "light" else (232, 234, 237)
        self.image = Image.new("RGB", (WIDTH, HEIGHT), self.bg)
        self.draw = ImageDraw.Draw(self.image)
        self.words: List[dict] = []
        self._line = 0

    def text(self, x: float, y: float, text: str, size: int,
             arabic: bool = False) -> Tuple[float, float, float, float]:
        """يرسم سطرًا ويعيد مستطيله. الكلمات تُسجَّل بسطرٍ واحد."""
        font = _font(size, arabic)
        self._line += 1
        # التشكيل العربي يحتاج libraqm، وPillow على مشغّلات ويندوز في CI بدونها
        # فيرمي KeyError. بلاها تُرسم الحروف منفصلة — والاسم العربي فجوةٌ
        # معروفة (0%) في القياس أصلًا، فلا يتغيّر رقم.
        kwargs = ({"direction": "rtl", "language": "ar"}
                  if arabic and _HAS_RAQM else {})
        self.draw.text((x, y), text, font=font, fill=self.fg, **kwargs)
        left, top, right, bottom = self.draw.textbbox((x, y), text, font=font, **kwargs)
        cursor = x
        for token in text.split(" "):
            if not token:
                continue
            if arabic:
                # موضع الكلمة العربية تقريبي (RTL): يكفي للكاشف اللاتيني الذي
                # لا يقرأها أصلًا، ويُبقي الصندوق داخل السطر.
                box = (left, top, right - left, bottom - top)
            else:
                x0, y0, x1, y1 = self.draw.textbbox((cursor, y), token, font=font)
                box = (x0, y0, x1 - x0, y1 - y0)
                cursor = x1 + self.draw.textlength(" ", font=font)
            self.words.append({"text": token, "conf": 96.0,
                               "line": (1, 1, self._line),
                               "left": box[0], "top": box[1],
                               "width": box[2], "height": box[3]})
        return left, top, right - left, bottom - top

    def span(self, x: float, y: float, parts: List[str], size: int
             ) -> List[Tuple[float, float, float, float]]:
        """أجزاء متلاصقة في كلمة واحدة («host» + «/path») — لمستطيل الذيل."""
        font = _font(size)
        self._line += 1
        boxes, cursor = [], x
        whole = "".join(parts)
        self.draw.text((x, y), whole, font=font, fill=self.fg)
        for part in parts:
            x0, y0, x1, y1 = self.draw.textbbox((cursor, y), part, font=font)
            boxes.append((x0, y0, x1 - x0, y1 - y0))
            cursor = x1
        x0, y0, x1, y1 = self.draw.textbbox((x, y), whole, font=font)
        self.words.append({"text": whole, "conf": 96.0, "line": (1, 1, self._line),
                           "left": x0, "top": y0, "width": x1 - x0, "height": y1 - y0})
        return boxes


def build_gradebook(size: int, blur: float, theme: str, rng: random.Random) -> Tuple[Screen, object]:
    """جدول درجات بشريط عنوان ومسار ملف — أكثر شاشة رُصد فيها تسرّب."""
    screen = Screen(name=f"grades_{size}px_b{blur}_{theme}", size=size,
                    blur=blur, theme=theme)
    canvas = _Canvas(theme)
    gap = int(size * 2.2)

    host, tail = "lms.school.example", f"/course/{rng.randint(1000, 9999)}/grades?student=42"
    boxes = canvas.span(40, 16, [host, tail], size)
    screen.targets.append(Target("url_tail", tail, boxes[1]))

    y = 16 + gap
    for decoy in rng.sample(DECOYS, 4):
        box = canvas.text(40 + len(screen.decoys) * 240, y, decoy, size)
        screen.decoys.append(Target("decoy", decoy, box))

    y += gap
    canvas.text(40, y, "Student", size)
    canvas.text(420, y, "ID", size)
    canvas.text(700, y, "Grade", size)
    for row in range(6):
        y += gap
        listed = row % 2 == 0
        first = rng.choice(LISTED_FIRST if listed else UNLISTED_FIRST)
        name = f"{first} {rng.choice(SURNAMES)}"
        box = canvas.text(40, y, name, size)
        screen.targets.append(Target("name_listed" if listed else "name_unlisted",
                                     name, box))
        national = str(rng.choice((1, 2))) + "".join(str(rng.randint(0, 9)) for _ in range(9))
        box = canvas.text(420, y, national, size)
        screen.targets.append(Target("id_row", national, box))
        canvas.text(700, y, f"{rng.randint(60, 100)}", size)

    y += gap
    # اسمٌ منفرد خارج الجدول بلا عمود يُستدلّ منه: «المعلّم: …».
    teacher = f"{rng.choice(UNLISTED_FIRST)} {rng.choice(SURNAMES)}"
    canvas.text(40, y, "Teacher:", size)
    box = canvas.text(40 + size * 6, y, teacher, size)
    screen.targets.append(Target("name_unlisted", teacher, box))

    y += gap
    first = rng.choice(LISTED_FIRST).lower()
    email = f"{first}.{rng.choice(SURNAMES).lower()}@school.example"
    canvas.text(40, y, "Contact:", size)
    box = canvas.text(40 + size * 6, y, email, size)
    screen.targets.append(Target("email", email, box))

    y += gap
    path = f"C:\\Users\\{rng.choice(UNLISTED_FIRST)}\\Documents\\grades.xlsx"
    box = canvas.text(40, y, path, size)
    screen.targets.append(Target("path", path, box))

    y += gap
    arabic = rng.choice(ARABIC_NAMES)
    box = canvas.text(WIDTH - 60, y, f"الطالبة: {arabic}", size, arabic=True)
    screen.targets.append(Target("name_ar", arabic, box))

    screen.words = canvas.words
    return screen, _finish(canvas.image, blur)


def build_login(size: int, blur: float, theme: str, login: bool) -> Tuple[Screen, object]:
    """شاشة دخول — أو صفحة عادية فيها زرّ «Sign in» (يجب ألّا تُصنَّف دخولًا)."""
    kind = "login" if login else "notlogin"
    screen = Screen(name=f"{kind}_{size}px_b{blur}_{theme}", size=size, blur=blur,
                    theme=theme, login=login)
    canvas = _Canvas(theme)
    gap = int(size * 2.4)
    lines = (["Sign in", "Email, phone, or username", "Password",
              "Forgot password?", "Stay signed in"] if login else
             ["Course Materials", "Week 3: Fractions", "Sign in", "Next", "Reports"])
    y = 120
    for line in lines:
        canvas.text(WIDTH // 2 - 200, y, line, size)
        y += gap
    screen.words = canvas.words
    return screen, _finish(canvas.image, blur)


def _finish(image, blur: float):
    from PIL import ImageFilter

    return image.filter(ImageFilter.GaussianBlur(blur)) if blur else image


def build_matrix(seed: int = 2026, sizes=SIZES, blurs=BLURS, themes=THEMES):
    """كل الشاشات: (Screen، صورة PIL). البذرة تثبّت الأسماء والأرقام."""
    rng = random.Random(seed)
    out = []
    for size in sizes:
        for blur in blurs:
            for theme in themes:
                out.append(build_gradebook(size, blur, theme, rng))
        out.append(build_login(size, 0.0, "light", True))
        out.append(build_login(size, 0.0, "light", False))
    return out


# ---------------------------------------------------------------------
# القياس
# ---------------------------------------------------------------------
def detect(words: List[dict], text: str) -> Tuple[List[dict], bool]:
    """الكاشف الإنتاجي كما يشغّله ``_run_ocr`` مع إخفاء الأسماء."""
    from core.pipeline_media import _privacy_text
    from video.redact import find_name_boxes
    from video.sensitive import classify_screen, find_sensitive_boxes

    name_boxes, _names = find_name_boxes(words)
    other, _counts, _tokens = find_sensitive_boxes(words)
    login = "login" in classify_screen(_privacy_text(text, words))
    return list(name_boxes) + list(other), login


def coverage(target: Tuple[float, float, float, float], boxes: List[dict]) -> float:
    """نسبة مساحة الهدف المغطّاة باتّحاد المستطيلات (بهامش ``PAD``)."""
    left, top, width, height = target
    if width <= 0 or height <= 0:
        return 0.0
    step = max(1.0, min(width, height) / 12)
    hit = total = 0
    y = top + step / 2
    while y < top + height:
        x = left + step / 2
        while x < left + width:
            total += 1
            for box in boxes:
                if (box["left"] - PAD <= x <= box["left"] + box["width"] + PAD
                        and box["top"] - PAD <= y <= box["top"] + box["height"] + PAD):
                    hit += 1
                    break
            x += step
        y += step
    return hit / total if total else 0.0


def score_screen(screen: Screen, boxes: List[dict], login: bool) -> dict:
    targets = [{"kind": t.kind, "text": t.text,
                "covered": round(coverage(t.box, boxes), 3)} for t in screen.targets]
    for item in targets:
        item["hidden"] = item["covered"] >= COVERED
    decoys = [{"text": d.text, "covered": round(coverage(d.box, boxes), 3)}
              for d in screen.decoys]
    return {"screen": screen.name, "size": screen.size, "blur": screen.blur,
            "theme": screen.theme, "targets": targets,
            "decoys_hidden": sum(d["covered"] >= 0.5 for d in decoys),
            "decoys": len(decoys),
            "login_expected": screen.login if screen.name.startswith(("login", "notlogin"))
            else None,
            "login_detected": login}


def _recall(items: List[dict]) -> Optional[float]:
    return round(sum(i["hidden"] for i in items) / len(items), 3) if items else None


def summarize(rows: List[dict]) -> dict:
    targets = [dict(t, size=r["size"], blur=r["blur"], theme=r["theme"], screen=r["screen"])
               for r in rows for t in r["targets"]]
    by_kind = {kind: _recall([t for t in targets if t["kind"] == kind]) for kind in KINDS}
    grid: Dict[str, Dict[str, Optional[float]]] = {}
    for kind in KINDS:
        grid[kind] = {f"{size}px": _recall([t for t in targets
                                            if t["kind"] == kind and t["size"] == size])
                      for size in sorted({t["size"] for t in targets})}
        grid[kind].update({f"blur {blur}": _recall([t for t in targets
                                                    if t["kind"] == kind and t["blur"] == blur])
                           for blur in sorted({t["blur"] for t in targets})})
    logins = [r for r in rows if r["login_expected"] is not None]
    decoys = sum(r["decoys"] for r in rows)
    return {
        "targets": len(targets),
        "recall": _recall(targets),
        "recall_latin": _recall([t for t in targets if t["kind"] != "name_ar"]),
        "by_kind": by_kind,
        "grid": grid,
        "false_negatives": [
            {k: t[k] for k in ("screen", "kind", "text", "covered")}
            for t in targets if not t["hidden"]],
        "decoy_overblur_rate": round(sum(r["decoys_hidden"] for r in rows) / decoys, 3)
        if decoys else None,
        "login_recall": _ratio([r for r in logins if r["login_expected"]], True),
        "login_false_alarm": _ratio([r for r in logins if not r["login_expected"]], True),
    }


def _ratio(rows: List[dict], value: bool) -> Optional[float]:
    return round(sum(r["login_detected"] is value for r in rows) / len(rows), 3) if rows else None


def evaluate(matrix, ocr: Optional[Callable[[Path], Tuple[str, List[dict]]]],
             workdir: Path, save_misses: bool = False,
             log: Callable[[str], None] = print) -> dict:
    """يشغّل الذراعين. ``ocr=None`` ⇒ oracle وحده (بلا Tesseract)."""
    workdir.mkdir(parents=True, exist_ok=True)
    oracle_rows, ocr_rows, unread = [], [], []
    for index, (screen, image) in enumerate(matrix, start=1):
        text = "\n".join(w["text"] for w in screen.words)
        boxes, login = detect(screen.words, text)
        oracle_rows.append(score_screen(screen, boxes, login))
        if ocr is None:
            continue
        path = workdir / f"{screen.name}.png"
        image.save(path)
        result = ocr(path)
        if getattr(result, "failed", False):
            unread.append(screen.name)
            words, text = [], ""
        else:
            text, words = result
        if not words:
            unread.append(screen.name)
        boxes, login = detect(words, str(text))
        row = score_screen(screen, boxes, login)
        ocr_rows.append(row)
        missed = [t for t in row["targets"] if not t["hidden"]]
        log(f"  [{index}/{len(matrix)}] {screen.name}: "
            f"{len(row['targets']) - len(missed)}/{len(row['targets'])} مطموس")
        if save_misses and missed:
            _save_overlay(image, screen, boxes, workdir / f"miss_{screen.name}.png")
        if not save_misses:
            path.unlink(missing_ok=True)
    report = {"covered_threshold": COVERED, "arabic_shaped": _HAS_RAQM,
              "oracle": summarize(oracle_rows)}
    if ocr is not None:
        report["ocr"] = summarize(ocr_rows)
        report["ocr"]["unread_screens"] = sorted(set(unread))
        # ما فات بالقراءة لا بالكاشف: مطموسٌ في oracle وفائتٌ في ocr.
        oracle_hidden = {(r["screen"], t["kind"], t["text"]) for r in oracle_rows
                         for t in r["targets"] if t["hidden"]}
        report["missed_because_of_ocr"] = sum(
            1 for fn in report["ocr"]["false_negatives"]
            if (fn["screen"], fn["kind"], fn["text"]) in oracle_hidden)
    return report


def _save_overlay(image, screen: Screen, boxes: List[dict], path: Path) -> None:
    from PIL import ImageDraw

    copy = image.copy()
    draw = ImageDraw.Draw(copy)
    for box in boxes:
        draw.rectangle([box["left"] - PAD, box["top"] - PAD,
                        box["left"] + box["width"] + PAD, box["top"] + box["height"] + PAD],
                       outline=(0, 160, 0), width=2)
    for target in screen.targets:
        left, top, width, height = target.box
        draw.rectangle([left, top, left + width, top + height], outline=(220, 0, 0), width=1)
    copy.save(path)


def print_report(report: dict, log: Callable[[str], None] = print) -> None:
    arms = [("oracle", "الكاشف وحده (OCR مثالي)")]
    if "ocr" in report:
        arms.append(("ocr", "الإنتاج (Tesseract)"))
    for key, title in arms:
        item = report[key]
        log(f"\n{title}: {item['targets']} هدفًا · الطمس الكلي {item['recall']:.1%}"
            f" · اللاتيني {item['recall_latin']:.1%}")
        for kind, value in item["by_kind"].items():
            if value is not None:
                cells = "  ".join(f"{k}:{v:.0%}" for k, v in item["grid"][kind].items()
                                  if v is not None)
                log(f"  {kind:<14}{value:6.1%}   {cells}")
        log(f"  طمسٌ زائد للكلمات المحايدة: {item['decoy_overblur_rate']:.1%}"
            f" · كشف شاشة الدخول: {item['login_recall']:.0%}"
            f" · إنذار كاذب: {item['login_false_alarm']:.0%}")
    if "ocr" in report:
        log(f"\nفات بسبب القراءة لا الكاشف: {report['missed_because_of_ocr']}"
            f" من {len(report['ocr']['false_negatives'])}")
        if report["ocr"]["unread_screens"]:
            log(f"شاشات لم يُقرأ فيها شيء: {len(report['ocr']['unread_screens'])}")
    log("\n⚠ شاشات اصطناعية بخطّ واحد: الرقم حدٌّ تقريبي لا ضمان. ما يفوت هنا يفوت "
        "في الواقع؛ ما يُطمس هنا قد لا يُطمس في لقطة حقيقية.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="قياس طمس الأسماء والبيانات الحساسة")
    parser.add_argument("--out", type=Path, help="مجلد التقرير والصور (الافتراضي: مؤقّت)")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--oracle-only", action="store_true",
                        help="الكاشف وحده بلا Tesseract")
    parser.add_argument("--save-misses", action="store_true",
                        help="احفظ صور الشاشات التي فات فيها هدف مع مستطيلات الطمس")
    args = parser.parse_args(argv)

    out = args.out or Path(tempfile.mkdtemp(prefix="redaction_eval_"))
    ocr = None
    if not args.oracle_only:
        from video.ocr import extract_text_and_words, is_available

        if not is_available():
            print("Tesseract غير متاح — أُكمل بالكاشف وحده (--oracle-only).",
                  file=sys.stderr)
        else:
            ocr = extract_text_and_words
    report = evaluate(build_matrix(args.seed), ocr, out, args.save_misses)
    report["seed"] = args.seed
    (out / "redaction_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print_report(report)
    print(f"\nالتقرير: {out / 'redaction_report.json'}")
    return 0


if __name__ == "__main__":
    from utils.console import enable_utf8_console
    enable_utf8_console()
    raise SystemExit(main())
