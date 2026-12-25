"""تقرير المقرّر — من مجلد مهامّ إلى صورة واحدة عمّا أُنجز وما ينقص.

**المشكلة تظهر عند الملفّ العشرين لا الأول.** المعلّم الذي عالج مقرّرًا
كاملًا يملك عشرين مجلد مهمّة متشابه الأسماء، وليس عنده وسيلة ليعرف: أي
محاضرة لم تكتمل؟ أيّها بلا حزمة تعليمية؟ أيّها خرج بجودة قراءة منخفضة
ويستحقّ إعادة بناء؟ الجواب اليوم يحتاج فتح عشرين مجلدًا.

**والبيانات كلّها موجودة ولا تُقرأ معًا:** ``job_state.json`` يقول الحالة
والمرحلة، و``metadata.json`` المدّة، و``plan.json`` درجة قابلية القراءة
وتحذيرات بوابة الجودة، و``study.json`` عدد الأسئلة. هذه الوحدة تقرؤها
جميعًا وتُخرج صفًّا لكل محاضرة و**تقرير تغطية** يقول لكل نقصٍ أمرَ
الإصلاح الذي يزيله.

**ولا تعالج شيئًا ولا تغيّر شيئًا** — قراءة محضة. تقريرٌ يُصلح ما يجده
من تلقاء نفسه يصير خطِرًا: يكفي أن يُشغَّل على مجلد خاطئ.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from core.job_registry import JobSummary, list_jobs, sort_key
from utils.logger import logger

#: ``الامتداد: (التسمية، أمر الإصلاح)`` — ما نتوقّع وجوده بجوار كل مستند.
#: الأمر لا التسمية هو المهمّ: تقريرٌ يقول «ينقص كذا» بلا أن يقول كيف
#: يُستدرَك يترك القارئ حيث وجده.
EXPECTED_OUTPUTS: Dict[str, tuple] = {
    ".docx": ("مستند Word", "أعد بناء المستند من «المهام السابقة» في الواجهة"),
    ".html": ("صفحة تفاعلية", "python -m tools.run_pipeline --rebuild <مجلد المهمة> --export html"),
    ".pdf": ("ملف PDF", "python -m tools.run_pipeline --rebuild <مجلد المهمة> --export pdf"),
    ".pptx": ("شرائح", "python -m tools.run_pipeline --rebuild <مجلد المهمة> --export pptx"),
    ".srt": ("ترجمة", "أعد بناء المستند من «المهام السابقة» في الواجهة"),
    ".scorm.zip": ("حزمة SCORM", "python -m tools.run_pipeline --rebuild <مجلد المهمة> --export scorm"),
    ".study.html": ("دليل مذاكرة", "فعّل الحزمة التعليمية وأعد معالجة الملف (لا تُبنى من إعادة البناء وحدها)"),
    ".flashcards.csv": ("بطاقات", "فعّل بطاقات المراجعة وأعد معالجة الملف (لا تُبنى من إعادة البناء وحدها)"),
    # ‏.chapters.txt قبل .txt في المطابقة الأطول أولًا: ملف الفصول
    # لا يغطّي غياب التفريغ النصي الكامل، والعكس.
    ".chapters.txt": ("فصول الفيديو", "python -m tools.run_pipeline --rebuild <مجلد المهمة> --export chapters"),
    ".txt": ("تفريغ نصي", "python -m tools.run_pipeline --rebuild <مجلد المهمة> --export txt"),
    ".md": ("تفريغ Markdown", "python -m tools.run_pipeline --rebuild <مجلد المهمة> --export md"),
}


@dataclass
class LectureRow:
    """صفّ محاضرة واحدة في التقرير."""
    name: str
    job_dir: Path
    status: str
    status_label: str
    progress: float = 0.0
    #: آخر مرحلة بلغتها المهمّة (``Stage.value``) — تُعرض مع الفشل بدل نسبة.
    stage: str = ""
    duration_seconds: float = 0.0
    sections: int = 0
    figures: int = 0
    quality_score: Optional[float] = None
    quality_warnings: List[str] = field(default_factory=list)
    questions: int = 0
    glossary: int = 0
    outputs: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    last_error: str = ""

    @property
    def is_complete(self) -> bool:
        return self.status == "completed"


@dataclass
class CourseReport:
    title: str = ""
    output_dir: Path = Path(".")
    lectures: List[LectureRow] = field(default_factory=list)
    #: ``أمر الإصلاح: عدد المحاضرات التي ينقصها`` — أساس تقرير التغطية.
    remedies: Dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.lectures)

    @property
    def completed(self) -> int:
        return sum(1 for row in self.lectures if row.is_complete)

    @property
    def incomplete(self) -> List[LectureRow]:
        return [row for row in self.lectures if not row.is_complete]

    @property
    def total_seconds(self) -> float:
        return sum(row.duration_seconds for row in self.lectures)

    @property
    def total_questions(self) -> int:
        return sum(row.questions for row in self.lectures)

    @property
    def average_quality(self) -> Optional[float]:
        scores = [row.quality_score for row in self.lectures
                  if row.quality_score is not None]
        return sum(scores) / len(scores) if scores else None


def _read_json(path: Path) -> Optional[dict]:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning(f"تعذّرت قراءة {path.name}: {exc}")
        return None
    if not isinstance(data, dict):
        logger.warning(f"بنية {path.name} ليست قاموسًا، تُتجاهل.")
        return None
    return data


def _as_float(value) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _as_list(value) -> list:
    return value if isinstance(value, list) else []


def expected_outputs_for(config=None) -> Dict[str, tuple]:
    """ما يُحسب نقصُه: بما اختاره المستخدم وتسمح به باقته فقط.

    القائمة الثابتة كانت تطالب كل محاضرة بـSCORM وشرائح ودليل
    مذاكرة ولو باقتها لا تسمح أو لم يخترها صاحبها، فيبدو مقرّر
    مكتمل ناقصًا دائمًا ويُطلب منه ما لا يستطيع تنفيذه.
    """
    from licensing import app_gate

    document = getattr(config, "document", None)
    formats = {str(f).strip().lower()
               for f in (getattr(document, "export_formats", None)
                         or ["html", "pdf"])}
    study_on = bool(getattr(getattr(config, "study", None),
                            "enabled", False))
    wanted = {".srt"}
    if app_gate.export_allowed("docx"):
        wanted.add(".docx")
    for fmt, suffix in (("html", ".html"), ("pdf", ".pdf"),
                        ("pptx", ".pptx"), ("chapters", ".chapters.txt"),
                        ("txt", ".txt"), ("md", ".md")):
        if fmt in formats and app_gate.export_allowed(fmt):
            wanted.add(suffix)
    if "scorm" in formats and app_gate.export_allowed("scorm"):
        wanted.add(".scorm.zip")
    if study_on and app_gate.export_allowed("study"):
        wanted.add(".study.html")
    if study_on and app_gate.export_allowed("flashcards"):
        wanted.add(".flashcards.csv")
    return {s: EXPECTED_OUTPUTS[s] for s in EXPECTED_OUTPUTS
            if s in wanted}


def _present_outputs(job_dir: Path) -> List[str]:
    """الامتدادات الموجودة فعلًا. تُطابَق من الأطول لتفوز المركّبة.

    ``.study.html`` و``.html`` كلاهما ينتهي بـ``.html``؛ الترتيب بالطول
    يمنع احتساب دليل المذاكرة صفحةً تفاعلية.
    """
    found: List[str] = []
    try:
        paths = [path for path in job_dir.iterdir() if path.is_file()]
    except OSError:
        return found
    # فارغ أو ترجمة بلغة أخرى (.en.srt) لا يغطي غياب الأصل،
    # والامتداد بحروف كبيرة على ويندوز موجود لا مفقود.
    import re as _re

    names = []
    for path in paths:
        try:
            if path.stat().st_size == 0:
                continue
        except OSError:
            continue
        if _re.search(r"\.[a-z]{2}\.srt$", path.name.lower()):
            continue
        names.append(path.name.lower())
    for suffix in sorted(EXPECTED_OUTPUTS, key=len, reverse=True):
        matched = [name for name in names if name.endswith(suffix)]
        if matched:
            found.append(suffix)
            names = [name for name in names if name not in matched]
    return found


def _row_from_job(job: JobSummary,
                  expected: Optional[Dict[str, tuple]] = None) -> LectureRow:
    row = LectureRow(
        name=job.name, job_dir=job.job_dir, status=job.status,
        status_label=job.status_label, progress=job.progress,
        stage=job.stage or "", last_error=job.last_error or "")

    metadata = _read_json(job.job_dir / "metadata.json") or {}
    row.duration_seconds = _as_float(metadata.get("duration_seconds"))

    plan = _read_json(job.job_dir / "plan.json") or {}
    sections = [s for s in _as_list(plan.get("sections"))
                if isinstance(s, dict)]
    row.sections = len(sections)
    row.figures = sum(1 for section in sections
                      for block in _as_list(section.get("blocks"))
                      if isinstance(block, dict)
                      and block.get("kind") == "figure")
    score = plan.get("quality_score")
    row.quality_score = _as_float(score) if score is not None else None
    row.quality_warnings = [str(w) for w in
                            _as_list(plan.get("quality_warnings"))]

    study = _read_json(job.job_dir / "study.json") or {}
    row.questions = len(_as_list(study.get("questions")))
    row.glossary = len(_as_list(study.get("glossary")))

    row.outputs = _present_outputs(job.job_dir)
    # النقص يُحسب للمكتملة وحدها: محاضرةٌ توقّفت في التفريغ ينقصها كل
    # شيء، وإدراج ذلك في التغطية يُغرق التقرير بضجيج نعرف سببه أصلًا.
    if row.is_complete:
        row.missing = [s for s in (expected or EXPECTED_OUTPUTS)
                       if s not in row.outputs]
    return row


def build_report(output_dir: Path, title: str = "", config=None,
                 expected: Optional[Dict[str, tuple]] = None) -> CourseReport:
    """يقرأ كل مهامّ مجلد الإخراج ويبني التقرير. لا يعالج ولا يغيّر شيئًا."""
    output_dir = Path(output_dir)
    report = CourseReport(title=title or output_dir.name,
                          output_dir=output_dir)

    jobs = list_jobs(output_dir)
    if not jobs:
        logger.info(f"لا مهامّ في {output_dir}")
        return report

    # الأقدم أولًا: ترتيب المقرّر زمنيّ، و``list_jobs`` يعيد الأحدث أولًا
    # لأن غرضها لوحة «المهام السابقة» لا الفهرس.
    #
    # والاسم فاصلٌ عند تساوي الوقت: دفعةٌ تُعالَج آليًّا تكتب حالاتها في
    # الثانية نفسها، فترتيبٌ يعتمد على الوقت وحده يتبدّل بين تشغيلين
    # ويجعل «المحاضرة الثالثة» تظهر أولًا بلا سبب.
    jobs.sort(key=lambda job: (sort_key(job.updated_at), job.name))
    expected = expected if expected is not None else expected_outputs_for(config)
    report.lectures = [_row_from_job(job, expected) for job in jobs]

    for row in report.lectures:
        if not row.is_complete:
            key = ("تابع المهمّة من «المهام السابقة…»" if row.status != "failed"
                   else "أعد تشغيل الملفّ — راجع الخطأ")
            report.remedies[key] = report.remedies.get(key, 0) + 1
            continue
        # العدد عدد **محاضرات** لا عدد مخرجات ناقصة: أمرٌ واحد
        # (``--study``) يُخرج الدليل والبطاقات معًا، فاحتسابه مرّتين
        # يقول لقارئ التقرير إن محاضرتين تنقصانه وهي واحدة.
        for remedy in {EXPECTED_OUTPUTS[s][1] for s in row.missing
                       if EXPECTED_OUTPUTS[s][1]}:
            report.remedies[remedy] = report.remedies.get(remedy, 0) + 1
    return report
