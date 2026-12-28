"""جرد المهام السابقة في مجلد الإخراج.

الاستئناف مبنيّ ومختبَر منذ الإصدار 1.2، لكن المستخدم لا يصل إليه إلا
بالصدفة: بإعادة اختيار نفس الملف. لا شيء يعرض له ما عالجه، ولا ما توقّف
عند 60%، ولا أين ذهب المستند. هذه الوحدة تقرأ ``job_state.json`` في كل
مجلد مهمة وتعطي الواجهة ما تعرضه.

القراءة فقط: لا تكتب شيئًا ولا تُصلح حالة — التشخيص لا يغيّر ما يشخّصه.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from utils.timestamps import strip_source_fingerprint

STATUS_LABELS = {
    "queued": "في الانتظار",
    "running": "قيد التشغيل",
    "paused": "متوقّفة مؤقتًا",
    "cancel_requested": "طُلب الإلغاء",
    "cancelled": "أُلغيت",
    "completed": "اكتملت",
    "failed": "فشلت",
    "recoverable": "قابلة للاستئناف",
}

#: D-335: المرحلة تُحفظ بمفتاحها الإنجليزي في الحالة وتُعرض عربيًّا —
#: العميل كان يرى «transcription/validation» خامًا في عمود المرحلة.
STAGE_LABELS = {
    "validation": "فحص الملف",
    "metadata": "قراءة بيانات الملف",
    "audio_extraction": "استخراج الصوت",
    "transcription": "التفريغ الصوتي",
    "scene_detection": "رصد المشاهد",
    "keyframes": "اللقطات المفتاحية",
    "matching": "مطابقة اللقطات بالنص",
    "document": "بناء المستند",
}

#: بادئة اسم صنف الاستثناء في الخطأ المحفوظ («MediaValidationError: …»)
#: تفصيلٌ داخلي لا يراه العميل؛ الرسالة العربية بعدها هي ما يُعرض.
_ERROR_PREFIX = re.compile(r"^[A-Za-z_][\w.]*?(?:Error|Exception):\s*")


@dataclass
class JobSummary:
    job_dir: Path
    name: str
    status: str
    status_label: str
    stage: Optional[str]
    progress: float
    source: Optional[Path]
    document: Optional[Path]
    updated_at: Optional[datetime]
    last_error: Optional[str]
    #: ‏``video`` مهمة معالجة عادية · ``guide`` دليل «سجّلني» (``screenguide``).
    kind: str = "video"
    #: عنوان الدليل كما سمّاه صاحبه (للأدلة وحدها) — به يُفتح للمراجعة.
    guide_title: str = ""

    @property
    def stage_label(self) -> str:
        """المرحلة كما تُعرض: عربيًّا، والدليل نصّه العربي كما هو."""
        if not self.stage:
            return "—"
        return STAGE_LABELS.get(self.stage, self.stage)

    @property
    def last_error_label(self) -> Optional[str]:
        if not self.last_error:
            return None
        return _ERROR_PREFIX.sub("", self.last_error.splitlines()[0])[:160]

    @property
    def is_guide(self) -> bool:
        return self.kind == "guide"

    @property
    def is_complete(self) -> bool:
        return self.status == "completed"

    @property
    def is_cancelled(self) -> bool:
        return self.status in ("cancelled", "cancel_requested")

    @property
    def can_resume(self) -> bool:
        """قابلة للمتابعة: توقّفت قبل الاكتمال ومصدرها ما زال موجودًا.

        D-252: الملغاة لا تُستأنف ولا تُبنى ولا تُصحَّح من «المهام
        السابقة» — أزرارها كانت مفعّلة عند 5% فتوحي بعملٍ ممكن.
        """
        return (not self.is_guide and not self.is_complete
                and not self.is_cancelled
                and self.source is not None and self.source.exists())

    @property
    def can_edit_transcript(self) -> bool:
        """لها تفريغٌ محفوظ يُصحَّح ثم يُعاد البناء منه (1.25.0)."""
        return (not self.is_guide and not self.is_cancelled
                and (self.job_dir / "transcription.json").exists())

    @property
    def can_rebuild(self) -> bool:
        """يمكن إعادة بناء مستندها من الخطة المحفوظة بلا إعادة معالجة.

        الدليل يُعاد إخراجه من نافذة مراجعته (تعديلات الخطوات وأسماء الأنظمة).
        """
        if self.is_guide:
            return (self.job_dir / "guide.json").exists()
        return not self.is_cancelled and (self.job_dir / "plan.json").exists()


#: ما يُرتَّب به ما لا وقت له: أقدم من أي مهمة.
_NEVER = datetime.min.replace(tzinfo=timezone.utc)


def sort_key(moment: Optional[datetime]) -> datetime:
    """وقتٌ قابل للمقارنة دائمًا.

    ‏``job_state.json`` يكتب الوقت بمنطقته (UTC)، ووقت الملف بلا منطقة.
    مقارنة النوعين ترفع ``TypeError`` — وفي 1.16.0 أغلق ذلك البرنامج كلّه
    عند «كل المهام…» على جهازٍ فيه دليل «سجّلني» ومهامّ فيديو معًا. الوقت
    بلا منطقة يُعدّ محلّيًّا.
    """
    if moment is None:
        return _NEVER
    if moment.tzinfo is None:
        return moment.astimezone()
    return moment


def _first_existing(job_dir: Path, suffixes: tuple[str, ...]) -> Optional[Path]:
    for candidate in sorted(job_dir.iterdir()):
        if candidate.is_file() and candidate.suffix.lower() in suffixes:
            return candidate
    return None


def read_job(job_dir: Path) -> Optional[JobSummary]:
    """يقرأ مهمة واحدة، أو ``None`` إن لم يكن المجلد مهمة."""
    job_dir = Path(job_dir)
    state_path = job_dir / "job_state.json"
    if not state_path.exists():
        return None
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        # حالة تالفة: نعرضها كمهمة مجهولة بدل إخفائها
        return JobSummary(job_dir=job_dir, name=strip_source_fingerprint(job_dir.name),
                          status="failed",
                          status_label="حالة تالفة", stage=None, progress=0.0,
                          source=None, document=None, updated_at=None,
                          last_error="تعذّرت قراءة job_state.json")

    if not isinstance(state, dict):
        return JobSummary(job_dir=job_dir, name=strip_source_fingerprint(job_dir.name),
                          status="failed", status_label="حالة تالفة",
                          stage=None, progress=0.0, source=None,
                          document=None, updated_at=None,
                          last_error="بنية job_state.json ليست قاموسًا")
    status = str(state.get("status", "queued"))
    source = state.get("video_path")
    updated = state.get("updated_at")
    try:
        updated_at = datetime.fromisoformat(updated) if updated else None
    except ValueError:
        updated_at = None
    if updated_at is not None and updated_at.tzinfo is not None:
        # D-252: الحالة تُكتب UTC والعرض كان يطبعها خامًا فتأخرت
        # «آخر تحديث» 3 ساعات عن الرياض — تُحوَّل لمحلي الجهاز.
        updated_at = updated_at.astimezone()

    document = None
    artifacts = state.get("artifacts")
    reference = artifacts.get("document") if isinstance(artifacts, dict) else None
    if (isinstance(reference, dict) and reference.get("filename")
            and (job_dir / str(reference["filename"])).exists()):
        document = job_dir / str(reference["filename"])
    elif job_dir.exists():
        document = _first_existing(job_dir, (".docx",)) or _first_existing(
            job_dir, (".md", ".txt"))

    return JobSummary(
        job_dir=job_dir,
        name=strip_source_fingerprint(job_dir.name),
        status=status,
        status_label=STATUS_LABELS.get(status, status),
        stage=state.get("stage"),
        progress=(float(state["progress"])
                  if isinstance(state.get("progress"), (int, float))
                  else 0.0),
        source=Path(source) if source else None,
        document=document,
        updated_at=updated_at,
        last_error=str(state["last_error"]) if state.get("last_error") else None,
    )


def read_guide(guide_dir: Path) -> Optional[JobSummary]:
    """دليل «سجّلني» واحد كمهمة، أو ``None`` إن لم يكن المجلد دليلًا.

    الدليل لا ``job_state.json`` له: يُكتب كاملًا في كل مرة من رحلاته
    المحفوظة، فهو «مكتمل» ما دام مستنده موجودًا.
    """
    guide_dir = Path(guide_dir)
    state_path = guide_dir / "guide.json"
    if not state_path.exists():
        return None
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        state = {}
    if not isinstance(state, dict):
        state = {}
    title = str(state.get("title") or guide_dir.name)
    journeys = len(state.get("journeys") or [])
    document = _first_existing(guide_dir, (".docx", ".pdf"))
    stamps = [p.stat().st_mtime for p in (state_path, document) if p is not None]
    return JobSummary(
        job_dir=guide_dir,
        name=f"دليل: {title}",
        status="completed" if document else "queued",
        status_label="اكتمل" if document else "بلا مستند بعد",
        stage=f"سجّلني · {journeys} إجراء",
        progress=100.0 if document else 0.0,
        source=None,
        document=document,
        updated_at=(datetime.fromtimestamp(max(stamps)).astimezone()
                    if stamps else None),
        last_error=None,
        kind="guide",
        guide_title=title,
    )


def list_guides(output_dir: Path) -> List[JobSummary]:
    """أدلة «سجّلني» في مجلد الإخراج (``أدلة خطوة بخطوة/``)."""
    from screenguide.guide import guides_root

    root = guides_root(Path(output_dir))
    if not root.is_dir():
        return []
    out: List[JobSummary] = []
    for child in root.iterdir():
        if child.is_dir():
            summary = read_guide(child)
            if summary is not None:
                out.append(summary)
    return out


def list_jobs(output_dir: Path, *, include_guides: bool = False) -> List[JobSummary]:
    """كل المهام في مجلد الإخراج، الأحدث أولًا.

    ``include_guides`` يضيف أدلة «سجّلني» — للوحة «المهام السابقة» وحدها:
    الدمج وفهرس المقرّر والإحصاءات تقرأ مهامّ الفيديو فقط.
    """
    output_dir = Path(output_dir)
    if not output_dir.is_dir():
        return []
    jobs: List[JobSummary] = []
    for child in output_dir.iterdir():
        if not child.is_dir():
            continue
        summary = read_job(child)
        if summary is not None:
            jobs.append(summary)
    try:
        if include_guides:
            jobs.extend(list_guides(output_dir))
    except Exception:                                  # noqa: BLE001
        pass   # دليلٌ تالف لا يُخفي المهام العادية
    jobs.sort(key=lambda j: sort_key(j.updated_at), reverse=True)
    return jobs


def latest_completed_document(output_dir: Path) -> Optional[Path]:
    """آخر مستند مكتمل فعليًا وموجود في مجلد الحفظ، أو ``None``.

    H20 (2026-12-28): زر «فتح المستند» في الرئيسية كان يُفعَّل فقط
    داخل الجلسة عند اكتمال مهمة، فبعد إعادة فتح البرنامج بقي معطّلًا
    بلا تفسير رغم اكتمالات قديمة. هذه الدالة مصدر الاستعادة الوحيد:
    مهمة مكتملة (أو دليل «سجّلني» مكتمل) مستندها ملف موجود غير فارغ
    داخل مجلد مهمتها نفسه. مستند مهمة فاشلة/ملغاة الجزئي، والمحذوف،
    والصفر بايت، ومسار ``artifacts`` الهارب خارج مجلد المهمة، كلها
    لا تُفتح ولا تحجب الأقدم الصالح. لا انتهاء لقدم الاكتمال.
    """
    best: Optional[Path] = None
    best_key = _NEVER
    for job in list_jobs(Path(output_dir), include_guides=True):
        document = job.document
        if not job.is_complete or document is None:
            continue
        try:
            if not document.is_file() or document.stat().st_size <= 0:
                continue
            # المستند داخل مجلد مهمته حصرًا: filename هارب في الحالة
            # (``../../x.docx``) لا يحوّل الزر لفتح ملف غريب.
            document.resolve().relative_to(job.job_dir.resolve())
            modified = datetime.fromtimestamp(
                document.stat().st_mtime).astimezone()
        except (OSError, ValueError):
            continue
        # «الآخر» بوقت اكتمال المهمة المحفوظ؛ لمس مستند قديم في
        # Word لا يجعله آخر اكتمال. وقت كتابة المستند بديل فقط
        # عند غياب وقت الحالة.
        key = sort_key(job.updated_at) if job.updated_at else modified
        if best is None or key > best_key:
            best, best_key = document, key
    return best
