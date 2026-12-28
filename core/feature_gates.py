"""بوابات feature صارمة — موجة 2026-12-28 الموحّدة (A+B).

القاعدة الحاكمة: مخرج يخالف معياره لا يخرج كمكتمل؛ يوقف أو يُحجب
قبل خروجه/استبداله/إعلان اكتماله بسبب مسمّى (``FeatureGateError``)،
ولا تحذير صامت. فحوص نقية قابلة لاختبار مستهدف، وتستدعيها مواضع
الخروج الفعلية في ``core/pipeline`` و``core/pipeline_outputs``:

* A — Q1 طويل/Q6 صوت/Q9 صامت/Q11-Q12 إيقاف واستئناف/Q13 إعدادات
  والركائز (دليل مرقّم، Word/PDF): تغطية زمنية، عناوين غير مكررة،
  تعليق لكل لقطة، SRT/VTT داخل المدة، صيغة معطّلة غائبة والمفعّل
  حاضر، تقدّم ثابت أثناء الإيقاف وخصم مرة واحدة.
* B — Q5 تسجيل شاشة (واجهة «معين» لا تخرج كمخرج، خطوات أو إعلان
  غياب كلام)، Q7 دمج (مهمتان فأكثر بترتيب مقصود، صفر دمج «الكل»
  صامتًا/تكرار/خصم)، Q8 إعادة بناء (حضور المحتوى كاملًا بلا فقد أو
  تكرار في staging قبل استبدال أي مخرج؛ قفل ملف سببه مسمى والأصل
  يبقى في ``_commit_rebuilt_outputs``).

Q2 سجّلني في ``screenguide/guide.py``، Q3/Q4 دفعات في
``core/batch.py`` و``core/night_batch.py`` و``core/watcher.py``،
وQ10 التمويه في ``video/masking_gate.py``.

ما لا تستطيع هذه الوحدة فرضه محليًا ويُقال صراحة: الخصم المُدار
خادمي (لا قراءة رصيد قبل/بعد داخل المهمة)؛ ``charge_violations``
عقد الفحص لمن يملك القراءتين (مراجع/جهاز)، والفرض المحلي هنا هو
إعلان الصامت وخطوات مصدرها الشاشة (لا منع صياغته النصية من OCR:
قرار النص-فقط 2026-12-25) ومنع مضاعفة العمل عند الاستئناف.
"""
from __future__ import annotations

import math
import re
import zipfile
from collections import Counter
from html import unescape
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from config.schemas import (
    DocumentPlan,
    KeyframeMetadata,
    TranscriptionCheckpoint,
    TranscriptionResult,
)
from core.exceptions import FeatureGateError
from utils.logger import logger

# ================================================================ A: Q1/Q6/Q9/Q11-Q13
#: مصدر «طويل» Q1: نصف ساعة فأكثر تُفرض عليه تغطية زمنية صارمة.
LONG_SOURCE_SECONDS = 1800.0
#: فجوة تفريغ بهذا الطول بلا سبب معلن = فجوة صامتة ممنوعة.
SILENT_GAP_SECONDS = 60.0
#: تسامح توقيت (تقريب محرّك التفريغ) لا يُعدّ تجاوزًا للمدة.
TIME_TOLERANCE_SECONDS = 2.0

_SILENT_DECLARATIONS = (
    "لا كلام", "بلا كلام", "لا يوجد كلام", "لم يُستخرج تفريغ",
    "لم يستخرج تفريغ", "بلا تفريغ صوتي", "لا كلام مسموع",
    "silent_source", "no speech",
)

#: صيغة الإعداد -> لواحق ملفاتها بجوار المستند الرئيسي (Q13).
FORMAT_SUFFIXES: dict[str, tuple[str, ...]] = {
    "html": (".html",),
    "pdf": (".pdf",),
    "pptx": (".pptx",),
    "chapters": (".chapters.txt",),
    "txt": (".txt",),
    "md": (".md",),
    "study": (".study.html",),
    "flashcards": (".flashcards.csv",),
    "infographic": (".infographic.html", ".infographic.png"),
    "scorm": (".scorm.zip",),
    "srt": (".srt",),
    "vtt": (".vtt",),
}

_TITLE_PREFIX = re.compile(
    r"^\s*(?:القسم|الجزء|المحور|section|part)?\s*"
    r"(?:\d+|[٠-٩]+)?\s*[:：.\-–—)]?\s*", re.IGNORECASE)
_NON_WORD = re.compile(r"[^\w\u0600-\u06FF]+", re.UNICODE)


def _norm(text: str) -> str:
    return " ".join(_NON_WORD.sub(" ", (text or "").lower()).split())


def _title_core(title: str) -> str:
    return _norm(_TITLE_PREFIX.sub("", title or "", count=1))


def has_meaningful_speech(transcript: TranscriptionResult) -> bool:
    texts = [transcript.full_text_clean or ""]
    texts.extend(s.text_clean or s.text_raw or "" for s in transcript.segments)
    return any(ch.isalnum() for text in texts for ch in text)


def _stamp(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60}:{total % 60:02d}"


def plan_violations(
    plan: DocumentPlan,
    transcript: TranscriptionResult,
    keyframes: Sequence[KeyframeMetadata] = (),
    *,
    duration_seconds: float = 0.0,
    start_offset: float = 0.0,
    has_video: bool = True,
    notes: Iterable[str] = (),
    privacy_guarded: bool = True,
) -> list[str]:
    """مخالفات Q1/Q6/Q9 في الخطة قبل أي تصيير — قائمة فارغة = اجتياز."""
    violations: list[str] = []
    speech = has_meaningful_speech(transcript)
    end = start_offset + duration_seconds if duration_seconds > 0 else None
    notes_text = "\n".join(str(n) for n in notes)
    plan_text = "\n".join(
        [plan.abstract or ""]
        + [s.title for s in plan.sections]
        + [b.text for s in plan.sections for b in s.blocks])
    declared_silent = any(d in plan_text or d in notes_text
                          for d in _SILENT_DECLARATIONS)

    # ── عناوين وأقسام (Q1/Q6): غير فارغة، غير مكررة بجوهرها ──────────
    if (speech or keyframes) and not plan.sections:
        violations.append("الخطة بلا أقسام رغم وجود مصدر")
    seen_titles: dict[str, str] = {}
    for section in plan.sections:
        core = _title_core(section.title)
        if not core:
            violations.append("قسم بعنوان فارغ أو ترقيمي فقط")
        elif core in seen_titles:
            violations.append(
                f"عنوان قسم مكرر: «{section.title}» يكرر «{seen_titles[core]}»")
        else:
            seen_titles[core] = section.title
        if not section.blocks:
            violations.append(f"قسم فارغ بلا محتوى: «{section.title}»")

    figures = [b for s in plan.sections for b in s.blocks
               if b.image_id is not None or b.kind == "figure"]
    steps = [b for s in plan.sections for b in s.blocks if b.kind == "step"]
    texts = [b for s in plan.sections for b in s.blocks
             if b.kind in ("paragraph", "bullets", "quote")
             and (b.text.strip() or b.bullets)]
    keyframe_by_id = {k.image_id: k for k in keyframes}

    # ── لقطات: تعليق لكل لقطة، ولا لقطة مخترعة (Q1/Q6/Q9) ───────────
    for block in figures:
        if not (block.caption or "").strip() and block.timestamp is None:
            violations.append(
                f"لقطة بلا تعليق ولا توقيت (image_id={block.image_id})")
        if not has_video:
            violations.append(
                f"مصدر صوتي فيه لقطة مخترعة (image_id={block.image_id})")
        elif block.image_id is not None and block.image_id not in keyframe_by_id:
            violations.append(
                f"لقطة لا أصل لها في لقطات المصدر (image_id={block.image_id})")

    # ── تفريغ: حدود المدة وترتيب وفجوات صامتة (Q1/Q6) ───────────────
    segments = sorted(transcript.segments, key=lambda s: s.start)
    for seg in segments:
        if not (math.isfinite(seg.start) and math.isfinite(seg.end)):
            violations.append(f"مقطع تفريغ بتوقيت غير صالح (id={seg.id})")
        elif end is not None and seg.end > end + TIME_TOLERANCE_SECONDS:
            violations.append(
                f"مقطع تفريغ ينتهي بعد مدة المصدر "
                f"({_stamp(seg.end)} > {_stamp(end)}) — ترجمة خارج المدة")
        elif seg.start < start_offset - TIME_TOLERANCE_SECONDS:
            violations.append(
                f"مقطع تفريغ يبدأ قبل نطاق المعالجة ({_stamp(seg.start)})")
    gaps = [g for g in (transcript.engine or {}).get("gaps") or []
            if isinstance(g, dict)]
    for gap in gaps:
        try:
            gap_len = float(gap.get("end", 0)) - float(gap.get("start", 0))
        except (TypeError, ValueError):
            continue
        if gap_len < SILENT_GAP_SECONDS:
            continue
        reason = str(gap.get("reason") or "unknown")
        if reason == "audible_untranscribed":
            violations.append(
                f"فجوة تفريغ فيها صوت لم يُفرَّغ "
                f"({_stamp(float(gap.get('start', 0)))}–"
                f"{_stamp(float(gap.get('end', 0)))})")
        elif reason == "unknown" and not declared_silent:
            violations.append(
                f"فجوة تفريغ صامتة بلا سبب معلن "
                f"({_stamp(float(gap.get('start', 0)))}–"
                f"{_stamp(float(gap.get('end', 0)))})")

    # ── Q1 طويل: تغطية عبر المدة لا في أولها فقط ─────────────────────
    if duration_seconds >= LONG_SOURCE_SECONDS and end is not None:
        tail_allowance = max(300.0, 0.20 * duration_seconds)
        if speech and segments:
            if segments[-1].end < end - tail_allowance and not any(
                    str(g.get("reason")) == "silent"
                    and float(g.get("end", 0)) >= end - TIME_TOLERANCE_SECONDS
                    for g in gaps):
                violations.append(
                    f"تغطية التفريغ تقف عند {_stamp(segments[-1].end)} "
                    f"من {_stamp(end)} بلا إعلان صمت في الذيل")
            if segments[0].start > start_offset + tail_allowance:
                violations.append(
                    f"التفريغ يبدأ متأخرًا عند {_stamp(segments[0].start)} "
                    f"بلا إعلان سبب")
        if has_video and keyframes:
            usable = [k for k in keyframes
                      if not k.sensitive and not k.redaction_failed]
            figure_times = [b.timestamp for b in figures
                            if b.timestamp is not None]
            if usable and not figures:
                violations.append(
                    "مصدر مرئي طويل بلا أي لقطة في المستند رغم لقطات صالحة")
            elif usable and figure_times:
                last_usable = max(k.timestamp for k in usable)
                if (last_usable > end - tail_allowance
                        and max(figure_times) < end - tail_allowance):
                    violations.append(
                        f"لقطات المستند تقف عند {_stamp(max(figure_times))} "
                        f"رغم لقطات صالحة حتى {_stamp(last_usable)}")

    # ── Q6 صوت: أقسام وخطوات/نص مرقّم التقديم، صفر لقطات ────────────
    if not has_video and speech:
        if not plan.sections:
            violations.append("مستند صوتي بلا أقسام")
        if not steps and not texts:
            violations.append("مستند صوتي بلا خطوات ولا نص من التفريغ")

    # ── Q9 صامت: إعلان، صفر اختراع، لقطات نظيفة أو سبب حجب ──────────
    if not speech and has_video:
        if not declared_silent:
            violations.append(
                "مصدر بلا كلام والمستند لا يعلن غياب الكلام صراحة")
        for block in steps:
            sourced = (block.source in ("screen", "both")
                       or bool(block.evidence_images))
            if not sourced:
                violations.append(
                    "خطوة في مصدر صامت بلا مصدر شاشة مثبت — اختراع ممنوع: "
                    f"«{(block.text or '')[:60]}»")
        # نظافة اللقطة وعدُ حماية الخصوصية: متى أطفأ المستخدم إخفاء
        # الأسماء وحجب الشاشات الحساسة صراحةً فخروجها اختياره، كما في
        # figure_is_safe وبوابة التمويه — لا منع كلي للمهمة بلا OCR.
        for block in figures if privacy_guarded else []:
            kf = keyframe_by_id.get(block.image_id) if block.image_id else None
            if kf is not None and (kf.sensitive or kf.redaction_failed
                                   or not (kf.privacy_scanned or kf.redacted)):
                violations.append(
                    f"لقطة صامت غير مثبتة النظافة دخلت المستند "
                    f"(image_id={kf.image_id} عند {_stamp(kf.timestamp)})")
        if keyframes and not figures and not any(
                token in notes_text for token in ("حُجبت", "حجبت", "privacy")):
            violations.append(
                "كل لقطات الصامت غائبة بلا سبب حجب مسمّى لكل لقطة")
    return violations


def assert_plan_gate(plan: DocumentPlan,
                     transcript: TranscriptionResult,
                     keyframes: Sequence[KeyframeMetadata] = (),
                     **kwargs) -> None:
    violations = plan_violations(plan, transcript, keyframes, **kwargs)
    if violations:
        raise FeatureGateError(
            "بوابة feature منعت المخرج قبل اكتماله: "
            + "؛ ".join(violations))


# ── ركائز Word/PDF: المحتوى نفسه داخل الملف لا بنيته فقط ─────────────

def docx_text(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml").decode("utf-8", "ignore")
    except Exception:
        return ""
    return " ".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))


def docx_violations(path: Path, plan: DocumentPlan) -> list[str]:
    """Word يحمل عناوين الخطة وخطواتها ونصها فعلًا (لا غلافًا فارغًا)."""
    if not Path(path).is_file() or Path(path).stat().st_size == 0:
        return [f"مستند Word غائب أو فارغ: {Path(path).name}"]
    body = _norm(docx_text(Path(path)))
    if len(body) < 10:
        return ["مستند Word بلا نص يُقرأ (صور وفراغ فقط)"]
    violations: list[str] = []
    for section in plan.sections:
        core = _title_core(section.title)
        if core and core not in body:
            violations.append(f"عنوان قسم غائب من Word: «{section.title}»")
    steps = [b.text for s in plan.sections for b in s.blocks
             if b.kind == "step" and b.text.strip()]
    if steps:
        present = sum(1 for t in steps if _norm(t)[:80] in body)
        if present < len(steps):
            violations.append(
                f"خطوات غائبة من Word: {len(steps) - present} من {len(steps)}")
    paragraphs = [b.text for s in plan.sections for b in s.blocks
                  if b.kind == "paragraph" and len(b.text.strip()) >= 40]
    if paragraphs and not steps:
        present = sum(1 for t in paragraphs if _norm(t)[:80] in body)
        if present == 0:
            violations.append("نص التفريغ غائب كله من Word")
    return violations


def pdf_violations(path: Path) -> list[str]:
    path = Path(path)
    if not path.is_file() or path.stat().st_size < 8:
        return [f"ملف PDF غائب أو فارغ: {path.name}"]
    data = path.read_bytes()
    violations: list[str] = []
    if not data.startswith(b"%PDF-"):
        violations.append("ملف PDF بلا ترويسة PDF")
    if b"%%EOF" not in data[-1024:]:
        violations.append("ملف PDF بلا خاتمة — تحويل ناقص")
    if b"/Type /Page" not in data and b"/Type/Page" not in data:
        violations.append("ملف PDF بلا صفحة واحدة مثبتة")
    return violations


def assert_document_gate(path: Path, plan: DocumentPlan) -> None:
    suffix = Path(path).suffix.lower()
    if suffix == ".docx":
        violations = docx_violations(Path(path), plan)
    elif suffix == ".pdf":
        violations = pdf_violations(Path(path))
    else:
        violations = [f"مستند رئيسي بصيغة غير متوقعة: {suffix or 'بلا امتداد'}"]
    if violations:
        raise FeatureGateError(
            "بوابة Word/PDF منعت إعلان الاكتمال: " + "؛ ".join(violations))


# ── Q13 إعدادات: المفعّل حاضر والمعطّل غائب في مجلد العميل ───────────

def _format_files(base_path: Path, name: str) -> list[Path]:
    stem = Path(base_path).with_suffix("")
    return [Path(str(stem) + suffix)
            for suffix in FORMAT_SUFFIXES.get(name, (f".{name}",))]


def purge_disabled_format_files(base_path: Path,
                                enabled: Iterable[str],
                                *, keep_suffix: str = "") -> list[Path]:
    """يزيل بقايا صيغ عطّلها المستخدم من مجلد المهمة (Q13).

    بلا هذا يبقى PDF تشغيل سابق في المجلد بعد تعطيله فيراه العميل
    مخرجًا للتشغيل الحالي. لا يمسّ المستند الرئيسي (``keep_suffix``)
    ولا صيغة مفعّلة، ولا ملفًا خارج نمط اسم المهمة نفسه.
    """
    enabled_set = {str(f).strip().lower().lstrip(".") for f in enabled}
    removed: list[Path] = []
    for name in FORMAT_SUFFIXES:
        if name in enabled_set:
            continue
        for candidate in _format_files(Path(base_path), name):
            if keep_suffix and candidate.suffix.lower() == keep_suffix.lower():
                continue
            if candidate.is_file():
                candidate.unlink()
                removed.append(candidate)
    return removed


def format_violations(base_path: Path,
                      enabled: Iterable[str],
                      *,
                      excused: Iterable[str] = (),
                      keep_suffix: str = "") -> list[str]:
    """المفعّل المتاح حاضر فعلًا، والمعطّل غائب فعلًا (Q13).

    ``excused`` صيغ أُعلن سبب غيابها للمستخدم (اعتماد غائب/خارج الباقة)
    فلا تُحسب غيابًا صامتًا؛ ما عداها غيابه مخالفة تمنع الاكتمال.
    """
    enabled_set = {str(f).strip().lower().lstrip(".") for f in enabled if f}
    excused_set = {str(f).strip().lower().lstrip(".") for f in excused}
    violations: list[str] = []
    for name in sorted(enabled_set - excused_set):
        files = _format_files(Path(base_path), name)
        if not any(f.is_file() and f.stat().st_size > 0 for f in files):
            violations.append(f"صيغة مفعّلة في الإعدادات غائبة من المخرجات: {name}")
    for name in sorted(set(FORMAT_SUFFIXES) - enabled_set):
        for candidate in _format_files(Path(base_path), name):
            if keep_suffix and candidate.suffix.lower() == keep_suffix.lower():
                continue
            if candidate.is_file():
                violations.append(
                    f"صيغة معطّلة في الإعدادات حاضرة في المخرجات: "
                    f"{name} ({candidate.name})")
                break
    return violations


def assert_format_gate(base_path: Path, enabled: Iterable[str],
                       **kwargs) -> None:
    violations = format_violations(base_path, enabled, **kwargs)
    if violations:
        raise FeatureGateError(
            "بوابة إعدادات الصيغ منعت إعلان الاكتمال: "
            + "؛ ".join(violations))


# ── Q11/Q12 إيقاف واستئناف ────────────────────────────────────────────

class ProgressGate:
    """تقدّم لا يتحرك أثناء الإيقاف ولا يرجع للخلف عند الاستئناف."""

    def __init__(self, callback, cancel_token=None) -> None:
        self._callback = callback
        self._token = cancel_token
        self._last = 0.0

    def emit(self, pct: float, message: str) -> None:
        if self._token is not None and self._token.is_paused():
            return                      # ثابت أثناء الإيقاف (Q11)
        pct = max(self._last, min(100.0, max(0.0, float(pct))))
        self._last = pct                # الاستئناف من الموضع لا من الصفر
        if self._callback is not None:
            self._callback(pct, message)


def checkpoint_violations(checkpoint: TranscriptionCheckpoint) -> list[str]:
    """نقطة حفظ تستأنف من موضعها فعلًا: مرتبة، بلا تكرار، حدّها صادق."""
    violations: list[str] = []
    if not math.isfinite(checkpoint.resume_at) or checkpoint.resume_at <= 0:
        violations.append("موضع استئناف غير صالح")
    if (checkpoint.audio_seconds > 0
            and checkpoint.resume_at > checkpoint.audio_seconds
            + TIME_TOLERANCE_SECONDS):
        violations.append("موضع الاستئناف بعد نهاية الصوت")
    ids = [s.id for s in checkpoint.segments]
    if len(ids) != len(set(ids)):
        violations.append("مقاطع مكررة في نقطة الحفظ — خصم/محتوى مضاعف")
    starts = [s.start for s in checkpoint.segments]
    if starts != sorted(starts):
        violations.append("مقاطع نقطة الحفظ غير مرتبة زمنيًا")
    for seg in checkpoint.segments:
        if seg.end > checkpoint.resume_at + TIME_TOLERANCE_SECONDS:
            violations.append(
                f"مقطع محفوظ ينتهي بعد موضع الاستئناف (id={seg.id})")
            break
        if seg.start < 0:
            violations.append(f"مقطع محفوظ يبدأ قبل الصفر (id={seg.id})")
            break
    return violations


# ── خصم: عقد فحص لمن يملك قراءة الرصيد قبل/بعد ───────────────────────

def charge_violations(before_minutes: float, after_minutes: float,
                      duration_seconds: float, *,
                      silent: bool = False,
                      managed: bool = True,
                      tolerance_minutes: float = 0.02) -> list[str]:
    """خصم = مدة المصدر مرة واحدة؛ صامت/محلي = صفر (Q6/Q9/Q11)."""
    deducted = before_minutes - after_minutes
    expected = 0.0 if (silent or not managed) else duration_seconds / 60.0
    if deducted < -tolerance_minutes:
        return [f"الرصيد زاد أثناء المعالجة ({deducted:.2f} دقيقة)"]
    if abs(deducted - expected) > tolerance_minutes:
        return [f"الخصم {deducted:.2f} دقيقة والمتوقع {expected:.2f} "
                f"(مدة المصدر مرة واحدة"
                f"{'، وصامت/محلي صفر' if expected == 0 else ''})"]
    return []


# ================================================================ B: Q5/Q7/Q8
# ---------------------------------------------------------------- Q7 دمج
def validate_merge_selection(job_dirs: Sequence[Path]) -> List[Path]:
    """اختيار دمج مقصود: مهمتان فأكثر، بلا تكرار، وكلها بخطة محفوظة.

    الترتيب كما اختاره المستخدم حرفيًا (لا إعادة فرز). أي خلل يوقف
    قبل كتابة أي ملف، مسميًا المهمة وسببه.
    """
    dirs = [Path(d) for d in job_dirs]
    if len(dirs) < 2:
        raise FeatureGateError(
            "بوابة الدمج: اختر مهمتين منتهيتين على الأقل وحدّد "
            "ترتيبهما قبل الدمج — لا يُدمج «الكل» تلقائيًا.")
    seen: dict = {}
    for job_dir in dirs:
        key = str(job_dir.resolve()) if job_dir.exists() else str(job_dir)
        if key in seen:
            raise FeatureGateError(
                f"بوابة الدمج: المهمة «{job_dir.name}» مختارة مرتين — "
                "التكرار يخلط المحتوى ويكرّره؛ اختر كل مهمة مرة "
                "واحدة بترتيب مقصود.")
        seen[key] = job_dir
        if not job_dir.is_dir() or not (job_dir / "plan.json").is_file():
            raise FeatureGateError(
                f"بوابة الدمج: المهمة «{job_dir.name}» بلا خطة محفوظة "
                "(plan.json) — عالِجها كاملة أولًا أو أزلها من "
                "الاختيار؛ لم يُكتب أي مخرج.")
    return dirs


# ------------------------------------------------------- Q5 تسجيل شاشة
#: عبارات واجهة «معين» المميزة: واحدة قوية تكفي، أو اثنتان معًا.
#: «معين» وحدها لا تكفي (درس عن معين أو كلمة عربية شائعة).
_MAEEN_UI_STRONG = (
    "getmaeen.com", "@getmaeen", "غِب، وشرحك حاضر", "غب، وشرحك حاضر",
    "ادمج مهامّ في مستند واحد", "ادمج مهام في مستند واحد",
)
_MAEEN_UI_PHRASES = (
    "سجّلني", "سجلني", "أعد بناء المستند", "اعادة بناء المستند",
    "إعادة بناء المستند", "الخطة المجانية", "30 دقيقة معالجة",
    "حوّل تسجيلك", "حول تسجيلك", "منظومة معرفية متكاملة",
    "الدفعات الليلية", "اكتب «تجربة»", 'اكتب "تجربة"',
)
_NO_SPEECH_MARKERS = (
    "لا كلام", "غياب كلام", "بلا كلام", "no speech", "no spoken",
)
NO_SPEECH_DECLARATION = (
    "إعلان غياب كلام: لا كلام مسموع في هذا التسجيل — المحتوى مبني "
    "على لقطات الشاشة ونصها المقروء محليًا فقط، بلا خطوات منطوقة "
    "مخترعة.")


def is_maeen_ui_text(ocr_text: str) -> bool:
    """هل نص اللقطة واجهة «معين» نفسها (تلوث) لا مشهدًا فعليًا؟"""
    text = " ".join((ocr_text or "").split())
    if not text:
        return False
    lowered = text.lower()
    if any(marker in lowered for marker in _MAEEN_UI_STRONG):
        return True
    hits = sum(1 for phrase in _MAEEN_UI_PHRASES if phrase in text)
    if hits >= 2:
        return True
    return hits >= 1 and "معين" in text


def partition_maeen_ui_frames(keyframes: Sequence) -> tuple:
    """يفصل لقطات واجهة معين عن لقطات المشهد الفعلي.

    يعيد ``(نظيفة, ملوثة)``. الملوثة لا تدخل خطة ولا إرسالًا ولا
    نص شاشة؛ حجبها يُسمى في ملاحظات الخطة عند المستدعي.
    """
    clean, contaminated = [], []
    for frame in keyframes:
        if is_maeen_ui_text(getattr(frame, "ocr_text", "") or ""):
            contaminated.append(frame)
        else:
            clean.append(frame)
    return clean, contaminated


def _plan_text(plan) -> str:
    parts = [plan.title or "", plan.subtitle or "", plan.abstract or ""]
    parts.extend(plan.key_points or [])
    parts.extend(plan.quality_warnings or [])
    for section in plan.sections:
        parts.append(section.title or "")
        parts.append(section.summary or "")
        for block in section.blocks:
            parts.append(block.text or "")
            parts.append(block.caption or "")
            parts.extend(block.bullets or [])
    return "\n".join(parts)


def screen_recording_gate(plan, *, has_video: bool, has_speech: bool,
                          clean_frame_filenames: Iterable[str],
                          contaminated_count: int = 0) -> List[str]:
    """بوابة Q5 على الخطة قبل خروجها: مشهد نظيف ومحتوى أو إعلان.

    * شكل يشير إلى لقطة ليست من المشهد النظيف (واجهة معين/محجوبة)
      يوقف المخرج مسميًا الملف.
    * فيديو بلا كلام: إعلان غياب كلام صريح داخل المستند نفسه —
      يُضاف إن غاب، ولا خطوات مخترعة.
    * خطة بلا أي محتوى (لا خطوة/فقرة ولا لقطة) لا تخرج كمكتملة.
    يعيد ملاحظات مسماة تُلحق بتحذيرات الجودة.
    """
    notes: List[str] = []
    clean = {Path(name).name for name in clean_frame_filenames}
    for section in plan.sections:
        for block in section.blocks:
            if block.kind == "figure" and block.image_filename:
                if Path(block.image_filename).name not in clean:
                    raise FeatureGateError(
                        "بوابة تسجيل الشاشة: لقطة «"
                        f"{Path(block.image_filename).name}» ليست من "
                        "لقطات المشهد النظيفة (واجهة معين أو محجوبة) "
                        "ومع ذلك دخلت الخطة — مُنع خروج المخرج حتى "
                        "لا تخرج واجهة معين كمخرج.")
    if contaminated_count:
        notes.append(
            f"screen_gate: حُجبت {contaminated_count} لقطة واجهة "
            "«معين» عن المخرج — لقطات المشهد الفعلي النظيفة وحدها "
            "تدخل المستند")
    content_blocks = [
        block for section in plan.sections for block in section.blocks
        if (block.kind in ("step", "paragraph", "bullets", "note")
            and ((block.text or "").strip() or block.bullets))
        or block.kind == "figure"]
    if has_video and not has_speech:
        if not any(marker in _plan_text(plan)
                   for marker in _NO_SPEECH_MARKERS):
            from config.schemas import DocumentBlock, DocumentSection

            declaration = DocumentBlock(kind="note",
                                        text=NO_SPEECH_DECLARATION)
            if plan.sections:
                plan.sections[0].blocks.insert(0, declaration)
            else:
                plan.sections.append(DocumentSection(
                    title="تسجيل شاشة بلا كلام", level=1,
                    blocks=[declaration]))
            notes.append(
                "screen_gate: أُضيف إعلان غياب كلام صريح إلى "
                "المستند — لا خطوات مخترعة من صمت")
    if not content_blocks and not plan.sections:
        raise FeatureGateError(
            "بوابة تسجيل الشاشة: لا محتوى في الخطة (لا خطوات ولا "
            "لقطات مشهد) — لا يخرج مخرج فارغ كمكتمل؛ تحقق من "
            "المصدر ثم أعد المعالجة.")
    if has_video and not content_blocks:
        raise FeatureGateError(
            "بوابة تسجيل الشاشة: تسجيل مرئي بلا خطوة أو لقطة مشهد "
            "واحدة في الخطة — لا يخرج مخرج فارغ كمكتمل.")
    for note in notes:
        if note not in plan.quality_warnings:
            plan.quality_warnings.append(note)
    return notes


# ------------------------------------------------------ Q8 إعادة بناء
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def _normalize(text: str) -> str:
    return _WS.sub(" ", unescape(text or "")).strip().casefold()


def _zip_xml_text(path: Path, members: Sequence[str]) -> str:
    chunks: List[str] = []
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        for member in members:
            if member in names:
                xml = archive.read(member).decode("utf-8", "replace")
                chunks.append(_TAG.sub(" ", xml))
        if not chunks:      # pptx: كل شرائحها
            for name in sorted(names):
                if name.startswith("ppt/slides/slide") \
                        and name.endswith(".xml"):
                    xml = archive.read(name).decode("utf-8", "replace")
                    chunks.append(_TAG.sub(" ", xml))
    return "\n".join(chunks)


def extract_output_text(path: Path) -> Optional[str]:
    """نص مخرج مجهّز للتحقق، أو ``None`` لصيغة لا تُقرأ نصيًا محليًا
    (PDF وحده: يُتحقق من وجوده وحجمه ببوابة الصيغ القائمة)."""
    suffix = path.suffix.lower()
    try:
        if suffix == ".docx":
            return _zip_xml_text(path, ["word/document.xml"])
        if suffix == ".pptx":
            return _zip_xml_text(path, [])
        if suffix in (".html", ".htm"):
            return _TAG.sub(" ", path.read_text(encoding="utf-8",
                                                 errors="replace"))
        if suffix in (".txt", ".md", ".srt", ".vtt"):
            return path.read_text(encoding="utf-8", errors="replace")
    except Exception:                               # noqa: BLE001
        logger.warning("بوابة إعادة البناء: تعذّرت قراءة %s", path.name)
        return ""
    return None


def _docx_media_count(path: Path) -> int:
    try:
        with zipfile.ZipFile(path) as archive:
            return sum(1 for name in archive.namelist()
                       if name.startswith("word/media/"))
    except Exception:                               # noqa: BLE001
        return 0


def verify_rebuilt_content(plan, staged_files: Sequence[Path]
                           ) -> List[str]:
    """حضور محتوى الخطة كاملًا في البدائل قبل الاستبدال (Q8).

    يفحص المخرج الرئيسي القابل للقراءة (Word ثم HTML ثم نص):
    كل عنوان قسم وكل كتلة نصية حاضرة، بلا تكرار زائد عن الخطة
    (+واحد لفهرس/تعليق شكل يعيد النص)، وعدد صور Word لا يقل عن
    أشكال الخطة المميزة. يعيد مشكلات مسماة؛ فارغة = يصح الاستبدال.
    """
    problems: List[str] = []
    by_suffix: dict = {}
    for path in staged_files:
        by_suffix.setdefault(path.suffix.lower(), []).append(Path(path))
    main: Optional[Path] = None
    for suffix in (".docx", ".html", ".htm", ".txt", ".md"):
        if by_suffix.get(suffix):
            main = by_suffix[suffix][0]
            break
    if main is None:
        # PDF/صيغ ثنائية وحدها: لا قارئ نص محلي — بوابة الصيغ
        # والحجم القائمة تحكمها، ولا ادعاء تحقق محتوى هنا.
        logger.warning(
            "بوابة إعادة البناء: لا مخرج نصي قابل للقراءة للتحقق "
            "من المحتوى (PDF وحده غالبًا) — تُركت لبوابة الصيغ.")
        return problems
    raw = extract_output_text(main)
    if not raw or not raw.strip():
        return [f"{main.name}: مخرج مجهّز بلا نص قابل للقراءة — "
                "لن يُستبدل به الأصل"]
    haystack = _normalize(raw)

    expected: Counter = Counter()
    labels: dict = {}
    for section in plan.sections:
        title = _normalize(section.title or "")
        if len(title) >= 4:
            expected[title] += 1
            labels[title] = f"عنوان قسم «{(section.title or '')[:60]}»"
        for block in section.blocks:
            texts = [block.text or ""] + list(block.bullets or [])
            for text in texts:
                norm = _normalize(text)
                if len(norm) >= 12:
                    expected[norm] += 1
                    labels[norm] = (
                        f"كتلة {block.kind} «{text.strip()[:60]}»")
    for norm, count in expected.items():
        # كتلة طويلة قد تُقسّم/تُرقّم في التصيير: حضور مطلعها
        # المميز دليل حضورها، وغيابه فقدٌ مسمى.
        probe = norm[:80]
        found = haystack.count(probe)
        if found == 0:
            problems.append(
                f"{labels[norm]}: غائبة من {main.name} المجهّز — "
                "لن يُستبدل الأصل بنسخة ناقصة")
        elif len(norm) >= 20 and found > count + 1:
            problems.append(
                f"{labels[norm]}: مكررة {found} مرات في {main.name} "
                f"مقابل {count} في الخطة — لن يُستبدل الأصل "
                "بنسخة مكررة المحتوى")
    figures = {Path(block.image_filename).name
               for section in plan.sections for block in section.blocks
               if block.kind == "figure" and block.image_filename}
    if figures and main.suffix.lower() == ".docx":
        media = _docx_media_count(main)
        if media < len(figures):
            problems.append(
                f"صور Word المجهّز {media} أقل من أشكال الخطة "
                f"{len(figures)} — لن يُستبدل الأصل بنسخة فاقدة "
                "للصور")
    # PowerPoint مختصر بتصميمه: لا اكتمال نصي، لكن لا فارغ.
    for pptx in by_suffix.get(".pptx", []):
        text = extract_output_text(pptx)
        if expected and not (text or "").strip():
            problems.append(
                f"{pptx.name}: عرض مجهّز بلا أي نص — لن يُستبدل "
                "به الأصل")
    return problems
