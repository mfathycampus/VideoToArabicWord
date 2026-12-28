"""حالة المهمة والاستئناف — الوحدة المفقودة كليًا من الحزمة الأصلية.

المواصفة v1.0 تُفصّل Job State (قسم 8) والاستئناف (قسم 24) وعقود البيانات
(أقسام 4–7)، لكن الحزمة التنفيذية **لا تكتب أيًا منها**: ``pipeline.py``
يمرّر كائنات في الذاكرة فقط. بلا هذه الوحدة:

    * لا استئناف — مستخدم يفرّغ محاضرتين على CPU ويفشل عند 90% يبدأ من الصفر
    * لا اختبار مستقل لأي مرحلة — لا توجد artifacts لتغذيتها
    * لا تشخيص بعد الانهيار

لذلك تنتقل هذه الوحدة من Sprint 6 إلى Sprint 1: هي بنية تحتية لا ميزة.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field

from core.exceptions import ArtifactMissingError
from utils.fingerprints import source_fingerprint
from utils.logger import bind_job, clear_job, logger
from version import JOB_SCHEMA_VERSION

SCHEMA_VERSION = JOB_SCHEMA_VERSION


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"
    RECOVERABLE = "recoverable"


class Stage(str, Enum):
    VALIDATION = "validation"
    METADATA = "metadata"
    AUDIO_EXTRACTION = "audio_extraction"
    TRANSCRIPTION = "transcription"
    SCENE_DETECTION = "scene_detection"
    KEYFRAMES = "keyframes"
    MATCHING = "matching"
    DOCUMENT = "document"


# نطاقات التقدّم لكل مرحلة — مصدر وحيد للحقيقة
STAGE_PROGRESS: Dict[Stage, tuple[float, float]] = {
    Stage.VALIDATION: (0.0, 5.0),
    Stage.METADATA: (5.0, 10.0),
    Stage.AUDIO_EXTRACTION: (10.0, 20.0),
    Stage.TRANSCRIPTION: (20.0, 55.0),
    Stage.SCENE_DETECTION: (55.0, 75.0),
    Stage.KEYFRAMES: (75.0, 85.0),
    Stage.MATCHING: (85.0, 92.0),
    Stage.DOCUMENT: (92.0, 100.0),
}


def file_checksum(path: Path, chunk_size: int = 1 << 20) -> str:
    """SHA-256 مقصوص إلى 16 حرفًا — كافٍ للتحقق من الصلاحية لا للأمان."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]


def atomic_write_text(path: Path, content: str) -> None:
    """كتابة ذرّية: ملف مؤقت ثم ``os.replace``.

    بدونها، انقطاع كهرباء أثناء حفظ الحالة يترك ملف JSON مقطوعًا،
    فيفشل الاستئناف بالضبط في الحالة التي وُجد من أجلها.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class ArtifactRef(BaseModel):
    filename: str
    checksum: str
    created_at: str
    # Fingerprint of the inputs/configuration that produced this artifact.
    # Optional for backward compatibility with pre-1.4 jobs.
    processing_fingerprint: Optional[str] = None
    # لقطة إعداد المرحلة وقت إنتاج الناتج. بها يُفرَّق عند الاستئناف بين
    # انحراف ترقية (حقل جديد/محذوف) وتغيير دلالي مقصود — بصمة وحدها
    # لا تقول أيّهما حدث، فكان أي انحراف يُعيد التفريغ ساعاتٍ كاملة.
    fingerprint_config: Optional[Dict[str, Any]] = None


class JobState(BaseModel):
    schema_version: str = SCHEMA_VERSION
    job_id: str
    video_path: str
    source_fingerprint: Optional[str] = None
    status: JobStatus = JobStatus.QUEUED
    stage: Optional[Stage] = None
    progress: float = 0.0
    completed_stages: list[Stage] = Field(default_factory=list)
    artifacts: Dict[str, ArtifactRef] = Field(default_factory=dict)
    #: زمن آخر تنفيذٍ فعلي لكل مرحلة (ثوانٍ). المرحلة المتخطّاة عند
    #: الاستئناف تحتفظ بزمنها السابق.
    stage_seconds: Dict[str, float] = Field(default_factory=dict)
    retry_count: int = 0
    max_retries: int = 3
    last_error: Optional[str] = None
    last_error_timestamp: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def _quarantine_stale_outputs(job_dir: Path) -> None:
    """ينقل مخرجات مهمة سابقة إلى ``stale-<وقت>/`` عند فساد الحالة."""
    patterns = ("*.docx", "*.pdf", "*.html", "*.pptx", "*.scorm.zip",
                "*.srt", "*.vtt", "*.txt", "*.md", "*.csv",
                "plan.json", "study.json", "keyframes.json",
                "transcription.json", "metadata.json", "quality.json")
    stale: list[Path] = []
    for pattern in patterns:
        stale.extend(p for p in job_dir.glob(pattern) if p.is_file())
    keyframes = job_dir / "keyframes"
    if not stale and not (keyframes.is_dir() and any(keyframes.iterdir())):
        return
    target = job_dir / ("stale-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    try:
        target.mkdir(parents=True, exist_ok=True)
        for path in stale:
            path.replace(target / path.name)
        if keyframes.is_dir() and any(keyframes.iterdir()):
            keyframes.replace(target / "keyframes")
        logger.warning(
            f"حالة مهمة غير صالحة للاستئناف — عُزلت المخرجات القديمة في "
            f"{target.name} بدل أن تبدو نهائية.")
    except OSError as exc:
        logger.warning(f"تعذّر عزل مخرجات قديمة: {exc}")


class JobManager:
    """يملك دورة حياة المهمة على القرص.

    الاستخدام:
        job = JobManager.create_or_resume(job_dir, video_path)
        if not job.is_stage_complete(Stage.TRANSCRIPTION):
            result = transcribe(...)
            job.save_artifact("transcription", "transcription.json",
                              result.model_dump_json(indent=2))
            job.complete_stage(Stage.TRANSCRIPTION)
        else:
            result = TranscriptionResult(**job.load_artifact("transcription"))
    """

    STATE_FILENAME = "job_state.json"

    def __init__(self, job_dir: Path, state: JobState) -> None:
        self.job_dir = job_dir
        self.state = state
        self._stage_started_at: Optional[float] = None
        bind_job(state.job_id, state.stage.value if state.stage else "-")

    # ------------------------------------------------------------------
    @classmethod
    def create_or_resume(cls, job_dir: Path, video_path: Path,
                         job_id: Optional[str] = None) -> "JobManager":
        job_dir.mkdir(parents=True, exist_ok=True)
        state_path = job_dir / cls.STATE_FILENAME

        if state_path.exists():
            try:
                stored = json.loads(state_path.read_text(encoding="utf-8"))
                # حالة من إصدار أقدم: أسماء النواتج وبنيتها قد تكون تغيّرت،
                # فاستئنافها ينهار على ناتج لم يعد له وجود. نبدأ من الصفر
                # بدل الانهيار (قاعدة رفع schema_version).
                stored_version = str(stored.get("schema_version", "1.0"))
                if stored_version not in {"1.3", SCHEMA_VERSION}:
                    logger.info(
                        f"حالة مهمة بإصدار غير مدعوم ({stored_version}) — إعادة البدء من الصفر.")
                    raise ValueError("schema version mismatch")
                state = JobState(**stored)
                current_source_fp = source_fingerprint(video_path)
                if state.source_fingerprint and state.source_fingerprint != current_source_fp:
                    logger.warning("تغيّر مصدر المهمة فعليًا — لا يمكن الاستئناف فوق نواتج قديمة.")
                    raise ValueError("source fingerprint mismatch")
                state.source_fingerprint = current_source_fp
                state.schema_version = SCHEMA_VERSION
                # نفس المحتوى بمسار منقول يستأنف: الهوية بصمة المحتوى
                # لا المسار (OneDrive/نقل مجلد).
                state.video_path = str(video_path)
                manager = cls(job_dir, state)
                manager._invalidate_missing_artifacts()
                manager.persist()
                return manager
            except Exception:
                # حالة تالفة/مصدر مختلف: مخرجات قديمة تبدو نهائية تُعزل
                # قبل البدء من الصفر، لا تبقى بجوار مهمة جديدة.
                _quarantine_stale_outputs(job_dir)

        state = JobState(
            job_id=job_id or datetime.now().strftime("%Y%m%d-%H%M%S"),
            video_path=str(video_path),
            source_fingerprint=source_fingerprint(video_path),
        )
        manager = cls(job_dir, state)
        manager.persist()
        return manager

    # ------------------------------------------------------------------
    def persist(self) -> None:
        self.state.updated_at = datetime.now(timezone.utc).isoformat()
        atomic_write_text(
            self.job_dir / self.STATE_FILENAME,
            self.state.model_dump_json(indent=2),
        )

    def invalidate_from(self, stage: Stage) -> None:
        """يُسقط ``stage`` وكل ما يليها من المراحل المكتملة.

        لمن غيّر ناتجًا سابقًا بعد اكتماله — كفحص الخصوصية عند الاستئناف:
        خطةٌ بُنيت من لقطاتٍ لم تُفحص لا يجوز أن تُعاد كما هي.
        """
        order = list(Stage)
        cut = order.index(stage)
        kept = [s for s in self.state.completed_stages if order.index(s) < cut]
        if kept != self.state.completed_stages:
            self.state.completed_stages = kept
            self.persist()

    def _invalidate_missing_artifacts(self) -> None:
        """يُسقط أي مرحلة اختفى أو تغيّر ناتجها على القرص.

        هذا ما يجعل الاستئناف *آمنًا*: وجود اسم المرحلة في
        ``completed_stages`` لا يكفي — يجب أن يوجد الملف وأن يطابق checksum.
        """
        stage_artifact = {
            Stage.METADATA: "metadata",
            Stage.TRANSCRIPTION: "transcription",
            Stage.SCENE_DETECTION: "scenes",
            Stage.KEYFRAMES: "keyframes",
            Stage.MATCHING: "plan",
            Stage.DOCUMENT: "document",
        }
        invalid: set[Stage] = set()
        for stage, key in stage_artifact.items():
            if stage not in self.state.completed_stages:
                continue
            ref = self.state.artifacts.get(key)
            if ref is None:
                invalid.add(stage)
                continue
            path = self._artifact_path(key, ref)
            if (path is None or not path.is_file()
                    or file_checksum(path) != ref.checksum):
                invalid.add(stage)
                self.state.artifacts.pop(key, None)

        if invalid:
            # إسقاط المرحلة التالفة وكل ما يليها (التبعية تسلسلية)
            order = list(Stage)
            earliest = min(order.index(s) for s in invalid)
            self.state.completed_stages = [
                s for s in self.state.completed_stages if order.index(s) < earliest
            ]
            self.persist()

    # ------------------------------------------------------------------
    def is_stage_complete(self, stage: Stage) -> bool:
        return stage in self.state.completed_stages

    def begin_stage(self, stage: Stage) -> None:
        self.state.stage = stage
        self.state.status = JobStatus.RUNNING
        self.state.progress = STAGE_PROGRESS[stage][0]
        bind_job(self.state.job_id, stage.value)
        self._stage_started_at = time.monotonic()
        try:
            from utils.heartbeat import recorder
            recorder().step_started(stage.value)
        except Exception:  # noqa: BLE001 — النبض لا يعطل المعالجة
            pass
        self.persist()

    def complete_stage(self, stage: Stage) -> None:
        if stage not in self.state.completed_stages:
            self.state.completed_stages.append(stage)
        self.state.progress = STAGE_PROGRESS[stage][1]
        # مدة المرحلة جزء من عقد السجلّات (§25) ولم تكن تُسجَّل إطلاقًا
        started = getattr(self, "_stage_started_at", None)
        elapsed = 0.0
        if started is not None:
            elapsed = time.monotonic() - started
            self.state.stage_seconds[stage.value] = round(elapsed, 1)
            logger.info(f"اكتملت المرحلة {stage.value} في {elapsed:.1f}s")
            self._stage_started_at = None
        try:
            from utils.heartbeat import recorder
            recorder().step_completed(stage.value, elapsed)
        except Exception:  # noqa: BLE001 — النبض لا يعطل المعالجة
            pass
        self.persist()

    def stage_progress(self, stage: Stage, fraction: float) -> float:
        """يحوّل تقدّمًا داخليًا [0,1] إلى النسبة الكلية للمهمة."""
        low, high = STAGE_PROGRESS[stage]
        return low + max(0.0, min(1.0, fraction)) * (high - low)

    # ------------------------------------------------------------------
    def save_artifact(self, key: str, filename: str, content: str,
                      processing_fingerprint: Optional[str] = None,
                      fingerprint_config: Optional[Dict[str, Any]] = None) -> Path:
        path = self.job_dir / filename
        atomic_write_text(path, content)
        self.state.artifacts[key] = ArtifactRef(
            filename=filename,
            checksum=file_checksum(path),
            created_at=datetime.now(timezone.utc).isoformat(),
            processing_fingerprint=processing_fingerprint,
            fingerprint_config=fingerprint_config,
        )
        self.persist()
        return path

    def register_artifact(self, key: str, path: Path,
                          processing_fingerprint: Optional[str] = None,
                          fingerprint_config: Optional[Dict[str, Any]] = None) -> None:
        """يسجّل ناتجًا كُتب خارجيًا (صورة، docx، wav)."""
        self.state.artifacts[key] = ArtifactRef(
            filename=str(path.relative_to(self.job_dir))
            if path.is_relative_to(self.job_dir) else str(path),
            checksum=file_checksum(path),
            created_at=datetime.now(timezone.utc).isoformat(),
            processing_fingerprint=processing_fingerprint,
            fingerprint_config=fingerprint_config,
        )
        self.persist()

    def refresh_artifact_checksum(self, key: str) -> None:
        """يحدّث بصمة ناتج أُعيدت كتابته عمدًا بعد تسجيله.

        تجريد EXIF اللقطات في مرحلة المستند يعيد كتابة ``keyframes.json``
        ببصمات الصور المجرّدة، فتبقى بصمة السجلّ للنسخة قبل التجريد:
        عند الاستئناف يُعدّ الناتج تالفًا فتُسقَط اللقطات والخطة
        والمستند وتُعاد كلها في كل تشغيل بلا أي تغيير.
        """
        ref = self.state.artifacts.get(key)
        if ref is None:
            return
        path = self._artifact_path(key, ref)
        if path is None or not path.is_file():
            return
        ref.checksum = file_checksum(path)
        self.persist()

    #: نواتج تكتبها المهمّة داخل مجلدها دائمًا (‏``save_artifact`` والصوت).
    #: لا يجوز أن يشير سجلّها إلى خارجه. ما عداها (المستند، الترجمات،
    #: الترجمة المرئية…) يُسجَّل بمسار مطلق عمدًا في مجلد الإخراج.
    INTERNAL_ARTIFACTS = frozenset({
        "metadata", "transcription", "scenes", "keyframes", "plan",
        "quality", "audio"})

    def _artifact_path(self, key: str, ref: ArtifactRef,
                       internal: Optional[bool] = None) -> Optional[Path]:
        """المسار الآمن لناتج مسجّل، أو ``None`` إن كان سجلّه مريبًا.

        1.23.0: فحص الاحتواء كان في ``load_artifact`` وحده؛ ``has_artifact``
        والتحقق عند الفتح كانا يحسبان checksum لأي مسار في ملف حالة معدَّل
        (``..``، مسار مطلق، رابط رمزي/junction إلى قرص آخر) — قراءة ملف خارجي
        كبير قد تعطّل الاستئناف. يُفحص الآن **قبل** أي ``exists/stat/hash/read``.
        """
        if internal is None:
            internal = key in self.INTERNAL_ARTIFACTS
        raw = Path(ref.filename)
        if raw.is_absolute() or raw.drive or raw.anchor:
            # مطلق: مقبول لناتج خارجي سُجّل كذلك، مرفوض لناتج داخلي.
            return None if internal else raw
        path = self.job_dir / raw
        try:
            # ``resolve`` يتبع الروابط الرمزية وjunction — فيُكشف ما يخرج بها.
            inside = path.resolve().is_relative_to(self.job_dir.resolve())
        except (OSError, RuntimeError, ValueError):
            inside = False
        return path if inside else None

    def migrate_artifact_fingerprint(
            self, key: str, fingerprint: str,
            fingerprint_config: Optional[Dict[str, Any]] = None) -> None:
        """يرحّل بصمة ناتج مقبول بصيغة قديمة إلى الصيغة الحالية.

        القبول القديم مرة واحدة: بعد الترحيل لا يعود السجل يحمل
        البصمة القديمة، فأي تغيير دلالي لاحق يُبطل كالمعتاد.
        """
        ref = self.state.artifacts.get(key)
        if ref is None:
            return
        ref.processing_fingerprint = fingerprint
        if fingerprint_config is not None:
            ref.fingerprint_config = fingerprint_config
        self.persist()

    def has_artifact(self, key: str, expected_processing_fingerprint: Optional[str] = None) -> bool:
        ref = self.state.artifacts.get(key)
        if not ref:
            return False
        path = self._artifact_path(key, ref)
        if path is None or not path.is_file():
            return False
        if file_checksum(path) != ref.checksum:
            return False
        if expected_processing_fingerprint is not None:
            return ref.processing_fingerprint == expected_processing_fingerprint
        return True

    def load_artifact(self, key: str) -> Any:
        """يقرأ ناتجًا محفوظًا.

        ``KeyError`` هنا يعني حالة مهمة تشير إلى ناتج غير موجود — عطل
        استئناف لا عطل بيانات. نرفعه كخطأ مفهوم بدل تسريب KeyError خام
        إلى واجهة المستخدم.
        """
        ref = self.state.artifacts.get(key)
        if ref is None:
            raise ArtifactMissingError(
                f"الناتج «{key}» غير مسجّل في حالة المهمة. "
                "احذف مجلد المهمة وأعد التشغيل.")
        # 1.22.3: ما يُحمَّل هنا JSON تكتبه ``save_artifact`` داخل مجلد المهمة
        # دائمًا. ملف حالة معدَّل أو منقول (‏``..`` أو مسار مطلق) كان يجعل
        # الاستئناف يقرأ ملفًا آخر من الجهاز. (المستند والترجمات تُسجَّل
        # بمسار مطلق عمدًا — خارج المجلد — ولا تُحمَّل بهذه الدالة.)
        path = self._artifact_path(key, ref, internal=True)
        if path is None:
            raise ArtifactMissingError(
                f"الناتج «{key}» يشير إلى خارج مجلد المهمة — احذف مجلد المهمة "
                "وأعد التشغيل.")
        if not path.exists():
            raise ArtifactMissingError(f"ملف الناتج مفقود: {path.name}")
        return json.loads(path.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    def fail(self, error: str) -> None:
        from utils.logger import redact_secrets

        error = redact_secrets(error)
        logger.error(f"فشل بعد {self.state.retry_count} محاولة: {error[:200]}")
        self.state.status = (
            JobStatus.RECOVERABLE
            if self.state.retry_count < self.state.max_retries
            else JobStatus.FAILED
        )
        self.state.retry_count += 1
        self.state.last_error = error[:2000]
        self.state.last_error_timestamp = datetime.now(timezone.utc).isoformat()
        self.persist()

    def cancel(self) -> None:
        self.state.status = JobStatus.CANCELLED
        self.persist()

    def finish(self) -> None:
        self.state.status = JobStatus.COMPLETED
        self.state.stage = None
        self.state.progress = 100.0
        self.state.last_error = None
        self.persist()
        clear_job()
