"""خط الإنتاج الموحّد مع الاستئناف الكامل.

كل مرحلة تحفظ ناتجها على القرص وتُسجَّل بـ checksum. إعادة تشغيل مهمة
متوقفة تتخطى المراحل التي ما زال ناتجها صالحًا (انظر ``core/job_state``).
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from audio.embedded_subtitles import EMBEDDED_SUBTITLES_ALGORITHM
from audio.engines.base import ASREngine
from audio.model_manager import ModelManager
from config.profiles import apply_profile
from config.schemas import (
    REDACTION_ALGORITHM_VERSION,
    DocumentPlan,
    TranscriptionCheckpoint,
    TranscriptionResult,
    VideoMetadata,
)
from config.settings import AppConfig, ClipRange
from core.exceptions import (
    ArtifactMissingError,
    DocumentGenerationError,
    ModelUnavailableError,
    PipelineCancelledError,
)
from core.job_state import JobManager, Stage, atomic_write_text
from core.pipeline_media import (
    MIN_JOB_NAME_CHARS,
    OUTPUT_PATH_RESERVE,
    WINDOWS_PATH_BUDGET,
    MediaStagesMixin,
    fit_output_stem,
    path_units,
    validate_output_path,
)
from core.pipeline_outputs import OutputsMixin
from core.pipeline_speakers import SpeakersMixin
from document.planner import TimelinePlanner
from document.word_generator import DocumentGenerator
from utils.cancellation import CancellationToken
from utils.ffmpeg_service import FFmpegService
from utils.fingerprints import (
    config_fingerprint,
    processing_fingerprint,
    source_fingerprint,
)
from utils.format_labels import format_label
from utils.frames import resolve_rotation_plan
from utils.heartbeat import heartbeat_action
from utils.logger import logger
from utils.media_probe import extract_video_facts, probe_raw
from utils.power import keep_awake
from utils.timestamps import humanize_title, seconds_to_display
from video.keyframe_selector import KeyframeSelector
from video.scene_detector import SceneDetector

ProgressFn = Callable[[float, str], None]

#: تُرفع عند تغيير ما تُنتجه المرحلة بالإعداد نفسه، فلا يُعاد استعمال
#: مخرجٍ قديم عند الاستئناف. 1.14.1: قصّ منصّة الاجتماع وتمويه الأسماء
#: المقصوصة (اللقطات)، والتعافي من ردود النموذج المقطوعة (الخطة).
# نسخة مرحلة اللقطات هي نسخة خوارزمية التمويه نفسها بمصدر واحد:
# رفعها يُبطل بصمة المرحلة (إعادة استخراج من الفيديو عند المعالجة
# الكاملة) ويُبطل إثبات البيان عند إعادة البناء/التصدير معًا، فلا
# ينفصل المساران كما حدث حين غيّر PR #129 الحرّاس بلا رفع نسخة.
KEYFRAMES_ALGORITHM = REDACTION_ALGORITHM_VERSION
MATCHING_ALGORITHM = "2.0.0"    # تدقيق اليوم 2: ترتيب خطوات/لقطات

# أقل مساحة حرة مطلوبة قبل بدء المهمة — تعيش مع ``_validate_input``
from core.pipeline_media import _MIN_FREE_BYTES  # noqa: E402,F401


def _has_meaningful_speech(transcript: TranscriptionResult) -> bool:
    """كلمة واحدة حقيقية على الأقل في المقاطع أو النص النظيف.

    نغمة/ضجيج بلا كلام يخرج من التفريغ فارغًا (أو بعلامات ترقيم
    وحدها)؛ عدّ الحروف والأرقام وحدها يفرّق الكلام عن الفراغ دون
    رفض مقطع قصير مشروع فيه كلمة واحدة.
    """
    texts = [transcript.full_text_clean or ""]
    texts.extend(segment.text_clean or "" for segment in transcript.segments)
    return any(ch.isalnum() for text in texts for ch in text)


def _shift_transcript(transcript: TranscriptionResult,
                      offset: float) -> TranscriptionResult:
    """يزيح كل توقيتات التفريغ بمقدار بداية المقطع.

    بلا هذا، مقطع يبدأ عند الدقيقة 30 تخرج توقيتاته من الصفر، فتصير
    تسميات الأشكال وملفات الترجمة مضلِّلة تمامًا.
    """
    if offset <= 0:
        return transcript

    shifted = transcript.model_copy(deep=True)
    # الكلمة الواحدة مشتركة بين ``segment.words`` والقائمة العليا
    # ``transcript.words`` — ونسخ pydantic العميق يحفظ هذا الاشتراك.
    # إزاحة القائمتين بلا حراسة تُزيح كل كلمة **مرتين**.
    seen: set[int] = set()

    def shift_word(word) -> None:
        if id(word) in seen:
            return
        seen.add(id(word))
        word.start += offset
        word.end += offset

    for segment in shifted.segments:
        segment.start += offset
        segment.end += offset
        for word in segment.words:
            shift_word(word)
    for word in shifted.words:
        shift_word(word)
    return shifted


def _legacy_job_dir_matches(legacy_dir: Path, video_path: Path) -> bool:
    """مجلد مهمة بالاسم القديم (بلا بصمة) يُستأنف منه فقط لو أُنشئ لنفس
    الملف بالضبط — أي تطابق حرفي مع ``video_path`` المخزَّن في حالته.

    الشرط صارم عمدًا: تطابق تقريبي هنا هو بالضبط التصادم الذي نتجنّبه.
    """
    state_path = legacy_dir / JobManager.STATE_FILENAME
    if not state_path.exists():
        return False
    try:
        stored = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return stored.get("video_path") == str(video_path)


class VideoToDocPipeline(MediaStagesMixin, OutputsMixin, SpeakersMixin):
    """يقبل محرّكاته بالحقن (ADR-008) ليكون قابلًا للاختبار والاستبدال."""

    def __init__(
        self,
        output_base_dir: Path,
        config: Optional[AppConfig] = None,
        ffmpeg: Optional[FFmpegService] = None,
        transcriber: Optional[ASREngine] = None,
        scene_detector: Optional[SceneDetector] = None,
        keyframe_selector: Optional[KeyframeSelector] = None,
        planner: Optional[TimelinePlanner] = None,
        document_generator: Optional[DocumentGenerator] = None,
        model_manager: Optional[ModelManager] = None,
    ) -> None:
        # ملفّ المحتوى يُطبَّق هنا، مرّة واحدة وفي أبكر موضع ممكن: كل ما
        # بعده — المحرّكات وبصمات المراحل — يُبنى من القيم المُطبَّقة،
        # فتغيير الملفّ يُبطل المشاهد والصور المخزّنة تلقائيًا. وهو
        # السلوك الصحيح، لأن الملفّ يغيّرها فعلًا.
        base = config or AppConfig()
        self.config = apply_profile(base, base.application.content_profile)
        self._widen_candidates_for_vision()
        self.output_base_dir = output_base_dir
        self.ffmpeg = ffmpeg or FFmpegService()
        self.transcriber = transcriber or self._build_transcriber()
        self.scene_detector = scene_detector or SceneDetector(self.config.scene_detection)
        self.keyframe_selector = keyframe_selector or KeyframeSelector(self.config.frames)
        self.planner = planner or TimelinePlanner(
            section_minutes=self.config.document.section_minutes,
            paragraph_max_chars=self.config.document.paragraph_max_chars,
            adaptive_sections=self.config.document.adaptive_sections,
            screen_text_titles=self.config.document.screen_text_titles)
        self.document_generator = document_generator or DocumentGenerator(self.config.document)
        self.model_manager = model_manager or ModelManager(self.config.whisper.download_root)
        #: رد نداء مراجعة بشرية قبل التصدير (D-404) تضبطه الواجهة
        #: التفاعلية؛ None في الدفعات/الليلي = لا ادعاء مراجعة.
        self.masking_review_callback: Any = None
        self._autofilled_glossary: Optional[str] = None
        self._fingerprint_glossary: Optional[str] = None
        self._subject_glossary = ""
        self._screen_terms: list = []

    # ------------------------------------------------------------------
    def _widen_candidates_for_vision(self) -> None:
        """مرشّحو لقطات أوسع حين يختار نموذجٌ مرئيّ ما يدخل المستند.

        قيود الاختيار الصارمة (تشابه 0.93) صُمّمت لمستندٍ يطبع كل لقطة
        مختارة. حين يكتب المستندَ المؤلّفُ المرئي المحلي، هو من يستبعد
        المكرّر ويعلن ذلك؛ وتضييق المرشّحين قبله يُسقط الخطوات نفسها.
        للمزوّد السحابي لا توسيع: الصور لا تخرج، وكل لقطة مختارة تدخل
        المستند المحلي كما هي.
        """
        from ai.providers import settings_is_local

        rewrite = self.config.rewrite
        if not (rewrite.enabled and getattr(rewrite, "send_images", False)
                and settings_is_local(rewrite)):
            return
        frames = self.config.frames
        self.config.frames = frames.model_copy(update={
            "dedup_similarity": max(frames.dedup_similarity,
                                    frames.vision_dedup_similarity),
            "relative_score_floor": min(frames.relative_score_floor,
                                        frames.vision_relative_score_floor),
        })

    def _whisper_fingerprint_config(self) -> dict:
        """إعداد التفريغ للبصمة — بقاموس بداية التشغيل لا بعد حقن الشاشة."""
        data = self.config.whisper.model_dump(mode="json", exclude={"hf_token"})
        stable = getattr(self, "_fingerprint_glossary", None)
        if stable is not None:
            data["glossary"] = stable
        return data

    def _source_fp(self, video_path: Path) -> str:
        """Source identity shared by all stage reuse decisions."""
        return source_fingerprint(video_path)

    #: حقول لا تغيّر ناتج المرحلة دلاليًا (مسارات/سرعة/واجهة/تنبيهات):
    #: تغييرها لا يجوز أن يُبطل كاشًا كلّف ساعات.
    _NON_SEMANTIC = {
        "whisper": {"hf_token", "show_optional_engines", "device",
                    "compute_type", "batch_size", "cpu_threads",
                    "download_root"},
        "rewrite": {"api_key", "timeout_seconds", "saved_profiles",
                    "api_key_env", "workspace_id"},
        "document": {"logo_path"},
    }

    def _stage_config(self, stage: Stage, *, legacy: bool = False):
        """إعداد مرحلة واحدة فقط — لا خريطة المراحل كلها.

        العطل المشخّص: البصمة كانت تحسب ``config_fingerprint`` على
        خريطة إعدادات كل المراحل، فتغيير خط المستند أو إخفاء شريط
        ترقية أبطل التفريغ نفسه وأعاد ساعات عمل. الآن كل مرحلة
        تُبصم بإعدادها وحدها، وبلا الحقول غير الدلالية.
        ``legacy`` يعيد الشكل القديم حرفيًا لقبول بصمة محفوظة مرة
        واحدة ثم ترحيلها (انظر ``_artifact_reusable``).
        """
        app = self.config.application
        if legacy:
            return {
                Stage.METADATA: app.model_dump(mode="json"),
                Stage.AUDIO_EXTRACTION: {"denoise_audio": app.denoise_audio},
                Stage.TRANSCRIPTION: self._whisper_fingerprint_config(),
                Stage.SCENE_DETECTION:
                    self.config.scene_detection.model_dump(mode="json"),
                Stage.KEYFRAMES: {
                    "frames": self.config.frames.model_dump(mode="json"),
                    # البصمة القديمة بمعناها القديم لقبول الكاش مرة واحدة.
                    "redact": bool(
                        self.config.rewrite.enabled
                        and getattr(self.config.rewrite, "send_images", False)
                        and getattr(self.config.document,
                                    "anonymize_names", False)),
                    "anonymize_names": getattr(
                        self.config.document, "anonymize_names", False),
                    "withhold_sensitive": getattr(
                        self.config.document, "withhold_sensitive_screens",
                        False),
                    "algorithm": KEYFRAMES_ALGORITHM},
                Stage.MATCHING: {
                    "document": self.config.document.model_dump(mode="json"),
                    "rewrite": self.config.rewrite.model_dump(
                        mode="json", exclude={"api_key"}),
                    "algorithm": MATCHING_ALGORITHM,
                },
                Stage.DOCUMENT: self.config.document.model_dump(mode="json"),
            }
        whisper = {k: v for k, v in
                   self._whisper_fingerprint_config().items()
                   if k not in self._NON_SEMANTIC["whisper"]}
        rewrite = self.config.rewrite.model_dump(
            mode="json", exclude=self._NON_SEMANTIC["rewrite"])
        document = self.config.document.model_dump(
            mode="json", exclude=self._NON_SEMANTIC["document"])
        return {
            # الميتاداتا حقائق فحص للملف وحده؛ إعداد التطبيق لا يغيّرها.
            Stage.METADATA: {},
            Stage.AUDIO_EXTRACTION: {
                "denoise_audio": app.denoise_audio,
                "normalize_audio": getattr(app, "normalize_audio", True)},
            Stage.TRANSCRIPTION: {
                **whisper,
                # H35: الترجمة المدمجة مصدر نص؛ رفع نسختها أو تبديل
                # إخفاء الأسماء يبطل تفريغًا صامتًا محفوظًا قبلها.
                "embedded_subtitles": EMBEDDED_SUBTITLES_ALGORITHM,
                "anonymize_names": getattr(
                    self.config.document, "anonymize_names", False)},
            Stage.SCENE_DETECTION:
                self.config.scene_detection.model_dump(mode="json"),
            Stage.KEYFRAMES: {
                "frames": self.config.frames.model_dump(mode="json"),
                "redact": self._screen_text_needed(),
                "anonymize_names": getattr(
                    self.config.document, "anonymize_names", False),
                "withhold_sensitive": getattr(
                    self.config.document, "withhold_sensitive_screens",
                    False),
                "algorithm": KEYFRAMES_ALGORITHM},
            Stage.MATCHING: {
                "document": document,
                "rewrite": rewrite,
                "algorithm": MATCHING_ALGORITHM,
            },
            Stage.DOCUMENT: document,
        }[stage]

    def _stage_fp(self, stage: Stage, video_path: Path, clip: Optional[ClipRange],
                  *dependencies, legacy: bool = False) -> str:
        """بصمة مدخلات/إعداد مرحلة بعينها واعتمادياتها فقط."""
        source_fp = self._source_fp(video_path)
        clip_data = clip.model_dump(mode="json") if clip is not None else None
        if legacy:
            # الاعتماديات بصيغتها القديمة أيضًا: مرحلة رُحّلت بصمتها
            # قبل قليل لا تُبطل ما بُني عليها قبل الترحيل.
            back = getattr(self, "_fp_legacy_of", {})
            dependencies = tuple(back.get(d, d) for d in dependencies)
            return processing_fingerprint(
                stage.value, source_fp, clip_data,
                config_fingerprint(self._stage_config(stage, legacy=True)),
                *dependencies)
        return processing_fingerprint(
            stage.value, source_fp, clip_data,
            config_fingerprint(self._stage_config(stage)), *dependencies)

    _STAGE_LABELS_AR = {
        Stage.METADATA: "بيانات الفيديو",
        Stage.AUDIO_EXTRACTION: "استخراج الصوت",
        Stage.TRANSCRIPTION: "التفريغ",
        Stage.SCENE_DETECTION: "تحليل المشاهد",
        Stage.KEYFRAMES: "اللقطات",
        Stage.MATCHING: "خطة المستند",
        Stage.DOCUMENT: "المستند",
    }

    def _artifact_reusable(self, job, key: str, stage: Stage,
                           video_path: Path, clip, fingerprint: str,
                           *dependencies, emit=None) -> bool:
        """ناتج محفوظ صالح للاستعمال؟ مع قبول البصمة القديمة مرة واحدة.

        بصمة ما قبل الإصلاح (خريطة كل المراحل) تُقبل مرة واحدة ثم
        تُرحَّل في السجل إلى البصمة الجديدة، فلا يُعاد عملٌ سليم عند
        الترقية ولا يبقى القبول القديم بابًا مفتوحًا. وعند الإبطال
        الحقيقي تصل المستخدم رسالة سبب بدل إعادة صامتة.
        """
        if job.has_artifact(key, fingerprint):
            return True
        legacy_fp = self._stage_fp(stage, video_path, clip, *dependencies,
                                   legacy=True)
        if legacy_fp != fingerprint and job.has_artifact(key, legacy_fp):
            job.migrate_artifact_fingerprint(key, fingerprint)
            if not hasattr(self, "_fp_legacy_of"):
                self._fp_legacy_of = {}
            self._fp_legacy_of[fingerprint] = legacy_fp
            logger.info(
                f"قُبل ناتج {self._STAGE_LABELS_AR.get(stage, stage.value)} "
                "المحفوظ ببصمته القديمة مرة واحدة ورُحّلت البصمة.")
            return True
        if stage is Stage.TRANSCRIPTION and key == "transcription":
            if self._transcription_trusted(job, fingerprint, emit=emit,
                                          video_path=video_path):
                return True
        if job.state.artifacts.get(key) is not None:
            reason = (f"أُعيدت مرحلة "
                      f"{self._STAGE_LABELS_AR.get(stage, stage.value)} "
                      "لأن إعداداتها أو مدخلاتها تغيّرت منذ التشغيل "
                      "السابق — الناتج المحفوظ لم يعد مطابقًا.")
            logger.info(reason)
            if emit is not None:
                emit(stage, 0.01, reason)
        return False


    def _transcription_trusted(self, job, fingerprint: str, emit=None,
                               video_path=None) -> bool:
        """تفريغ محفوظ يُقبل رغم اختلاف البصمة إن ثبت أنه لنفس العمل.

        العطل المقيس 2026-12-24: محاضرة فُرّغت في 5.6 ساعة على إصدار،
        ثم أُعيد تفريغها من الصفر على الإصدار التالي. قبول البصمة
        القديمة كان مشروطًا بتطابقها محسوبةً من إعداد **اليوم** كاملًا،
        فأي انحراف — حقل جديد في الترقية، إغلاق شريط تنبيه، إعادة كتابة
        الواجهة لملف الإعداد — كسر القبول وأبطل ساعات عمل. عند التجربة
        هذا وحده يُفشّل العميل.

        القبول هنا بهوية العمل لا بالبصمة: نفس مجلد المهمة (مصدره
        متحقق عند الاستئناف)، ملف سليم البصمة الداخلية، مقاطع موجودة،
        ونفس المحرّك والنموذج واللغة. وإن وُجدت لقطة إعداد محفوظة
        قورنت دلاليًا: حقل مضاف/محذوف انحراف ترقية يُقبل، وقيمة متغيرة
        في حقل مشترك تغيير مقصود يُعيد التفريغ. عند القبول تُرحَّل
        البصمة واللقطة إلى الحاليتين ويُقال للمستخدم صراحة.
        """
        if not job.has_artifact("transcription"):
            return False
        try:
            data = job.load_artifact("transcription")
        except Exception:  # noqa: BLE001 — ناتج تالف لا يُوثق به
            return False
        if not isinstance(data, dict):
            return False
        engine = data.get("engine") or {}
        if not data.get("segments") and engine.get("reason") not in (
                "no_audio_stream", "silent_audio"):
            return False
        if (not data.get("segments") and video_path is not None
                and engine.get("name") != "embedded_subtitles"):
            # H35: تفريغ «صامت» حُفظ قبل دعم الترجمة المدمجة لا يبقى
            # حاكمًا على مصدر يحمل ترجمة نصية — يُعاد التفريغ فيلتقطها.
            from audio.embedded_subtitles import extract_embedded_cues

            cues, _info = extract_embedded_cues(
                self.ffmpeg, video_path,
                getattr(self.config.whisper, "language", ""))
            if cues:
                logger.info(
                    "أُعيد التفريغ: المصدر يحمل ترجمة مدمجة لم يلتقطها "
                    "التفريغ الصامت المحفوظ.")
                return False
        whisper = self.config.whisper
        if engine.get("name") not in (None, "none", whisper.engine):
            return False
        if engine.get("model") not in (None, whisper.model_size):
            return False
        language = (whisper.language or "").strip()
        if language and language != "auto" and data.get("language") not in (
                None, "", language):
            return False
        current_config = self._stage_config(Stage.TRANSCRIPTION)
        ref = job.state.artifacts.get("transcription")
        snapshot = getattr(ref, "fingerprint_config", None) if ref else None
        if isinstance(snapshot, dict) and snapshot:
            changed = [k for k in snapshot.keys() & current_config.keys()
                       if snapshot[k] != current_config[k]]
            if changed:
                logger.info(
                    "أُعيد التفريغ: تغيّرت قيم دلالية في إعداده منذ "
                    f"التشغيل السابق ({', '.join(sorted(changed))}).")
                return False
        job.migrate_artifact_fingerprint(
            "transcription", fingerprint, fingerprint_config=current_config)
        # نقطة حفظ جزئية من محاولة إعادة سابقة لا معنى لها فوق تفريغ تام.
        self._checkpoint_path(job).unlink(missing_ok=True)
        message = ("استُخدم التفريغ المحفوظ كما هو — نفس النموذج واللغة، "
                   "فلا إعادة تفريغ رغم تغيّر بصمة الإعدادات.")
        logger.info(message)
        if emit is not None:
            emit(Stage.TRANSCRIPTION, 0.01, message)
        return True

    # ------------------------------------------------------------------
    def _build_transcriber(self):
        """ينشئ محرّك التفريغ المختار (ADR-017).

        السقوط إلى الافتراضي عند فشل بناء محرّك اختياري: مستخدم اختار
        Cohere ثم أزال PyTorch يجب ألا تتعطّل عليه الأداة كليًا.
        """
        from audio.engines.registry import build_engine

        name = (self.config.whisper.engine or "faster-whisper").strip()
        try:
            engine = build_engine(name, config=self.config.whisper)
            if not engine.is_available():
                hint = engine.info.install_hint
                if not hint and name == "faster-whisper":
                    hint = "ثبّته عبر: pip install faster-whisper"
                from utils.bundle import user_hint
                hint = user_hint(hint) if hint else hint
                raise ModelUnavailableError(
                    f"محرّك «{engine.info.label_ar}» غير مثبّت. {hint or 'شغّل Doctor لمعرفة طريقة التثبيت.'}")
            return engine
        except ModuleNotFoundError as exc:
            # faster-whisper نفسه (المحرّك الافتراضي الوحيد) غير مثبَّت.
            # بلا هذا الالتقاط، يتسرّب ModuleNotFoundError الخام حتى
            # الواجهة — رسالة تقنية بلا سبب ولا حل. هذا بالضبط ما تصفه
            # ``available_engines()`` بصمت لو استُدعيت بدل بناء محرّك
            # صريح (تُعيد قائمة فارغة عبر ``except Exception: continue``).
            if name == "faster-whisper":
                from utils.bundle import user_hint
                raise ModelUnavailableError(
                    "faster-whisper غير مثبَّت. " + user_hint(
                        "ثبّته عبر: pip install faster-whisper")) from exc
            logger.warning(
                f"تعذّر تجهيز محرّك «{name}» ({exc}) — "
                "العودة إلى faster-whisper.")
            return build_engine("faster-whisper", config=self.config.whisper)
        except Exception as exc:
            if name == "faster-whisper":
                raise
            logger.warning(
                f"تعذّر تجهيز محرّك «{name}» ({exc}) — "
                "العودة إلى faster-whisper.")
            return build_engine("faster-whisper", config=self.config.whisper)

    def job_dir_for(self, video_path: Path,
                    clip: Optional[ClipRange] = None) -> Path:
        """مجلد المهمة. نطاق زمني مختلف ⇒ مهمة مختلفة، ومصدر مختلف ⇒ مهمة مختلفة.

        بلا هذا التمييز، تجربة على أول خمس دقائق تُفسد نواتج المعالجة
        الكاملة لنفس الملف — أو تُستأنف فوقها بنواتج لا تخصّها.

        الاسم وحده لا يكفي كهوية: ملفان بنفس الاسم من مجلدين مختلفين (أو
        بامتدادين مختلفين) كانا ينتهيان إلى مجلد مهمة واحد، فيُفسد أحدهما
        نواتج الآخر صامتًا. لذلك يُلحَق بالاسم بصمة مصدر قصيرة
        (``_source_fingerprint``) من المسار المطلق + الحجم + وقت التعديل.
        مهمة قديمة أُنشئت قبل هذا الإصلاح (اسمها بلا بصمة) تبقى قابلة
        للاستئناف من مكانها إن كانت لنفس الملف بالضبط — انظر
        ``_legacy_job_dir_matches``.
        """
        safe = "".join(c for c in video_path.stem if c not in '<>:"/\\|?*').strip()
        label = clip.label() if clip else ""
        suffix = f" [{label}]" if label else ""
        fingerprint = source_fingerprint(video_path)
        # اسم طويل صالح في مجلده قد يكسر حدود مسار ويندوز داخل
        # الإخراج (D-198): القصّ 80 ثابتًا لا يكفي مع قاعدة إخراج
        # عميقة، فيُحسب السقف من طول القاعدة مع حجز جذع مخرج معقول
        # وأعمق لاحقة. البصمة تبقى هوية التمييز فلا تصادم بالقصّ،
        # والقواعد العادية تبقى عند 80 كما كانت (استئناف بلا كسر).
        name_cap = min(80, max(MIN_JOB_NAME_CHARS, WINDOWS_PATH_BUDGET
                               - path_units(str(self.output_base_dir))
                               - 1 - 2 - len(fingerprint) - len(suffix)
                               - 1 - OUTPUT_PATH_RESERVE - 48))
        name = (safe[:name_cap].strip() or "job")

        legacy_dir = self.output_base_dir / f"{name}{suffix}"
        if _legacy_job_dir_matches(legacy_dir, video_path):
            return legacy_dir

        return self.output_base_dir / f"{name}__{fingerprint}{suffix}"

    #: صيغة التصدير ← لاحقة ملفها بجوار المستند (T-17).
    _REBUILD_FORMAT_SUFFIXES = {
        "html": ".html", "pdf": ".pdf", "pptx": ".pptx",
        "chapters": ".chapters.txt", "txt": ".txt", "md": ".md",
        "study": ".study.html", "flashcards": ".flashcards.csv",
        "infographic": ".infographic.html", "scorm": ".scorm.zip",
    }

    def _repair_keyframe_manifest_for_rebuild(
            self, plan, job_dir: Path, *, anonymize: bool,
            withhold: bool) -> int:
        """يبني إثبات فحص اللقطات قبل بوابة إعادة البناء — أو يعدّ العاجز.

        يعيد عدد لقطات الخطة التي بقيت بلا إثبات صالح لسبب غير
        حساسية مثبتة (ملف مفقود، بيان غائب/مكرّر/قديم بلا أعلام،
        بصمة غير مطابقة، فحص غير حاسم). اللقطة الحساسة المثبتة
        (``sensitive``/``redaction_failed`` بعد فحص حقيقي) ليست
        عجزًا: تحجبها البوابة وحدها ويستمر البناء ببقية اللقطات.

        الإصلاح إعادة فحص فعلية بـ``_run_ocr`` (OCR محلي + تمويه
        أسماء/وجوه + بصمة بايتات ما بعد التمويه) لا تصديق أعلام
        قديمة ولا فتح fail-open: لقطة بُدّلت بالأصل تُموَّه من جديد
        قبل أن تمرّ، ولقطة لم تُفحص أصلًا تُفحص الآن.
        """
        if not (anonymize or withhold) or plan is None:
            return 0
        from config.schemas import KeyframeMetadata
        from document.privacy import atomic_write_text as _atomic_write_text
        from document.privacy import (
            figure_is_safe,
            load_keyframe_manifest,
            safe_image_path,
        )

        images_dir = job_dir / "keyframes"
        figures: dict = {}
        for section in plan.sections:
            for block in section.blocks:
                if block.kind == "figure" and block.image_filename:
                    figures.setdefault(
                        Path(block.image_filename).name, block)
        if not figures:
            return 0

        def _legitimately_withheld(entry) -> bool:
            # الحجب المثبت يُصدَّق فقط بختم الخوارزمية الحالية: حجب
            # قديم قد يكون إيجابية كاذبة أصلحها حارس اليوم (خطوة
            # Seven في حاسبة T-15 حُجبت «شبكة اجتماع») فيُعاد فحصها
            # لتحسم من جديد، لا تُحبس للأبد بعلامة أمس.
            return bool(entry and entry.get("privacy_scanned")
                        and str(entry.get("redaction_algorithm") or "")
                        == REDACTION_ALGORITHM_VERSION and (
                            entry.get("sensitive")
                            or entry.get("redaction_failed")))

        manifest = load_keyframe_manifest(job_dir)
        entries = dict(manifest or {})
        unsafe = []
        missing = 0
        for name in figures:
            path = safe_image_path(images_dir, name)
            if path is None:
                missing += 1
                continue
            entry = entries.get(name)
            if figure_is_safe(entry, path, anonymize=anonymize,
                              withhold=withhold):
                continue
            if _legitimately_withheld(entry):
                continue
            unsafe.append(name)
        if unsafe:
            keyframes = []
            for index, name in enumerate(unsafe, start=1):
                entry = dict(entries.get(name) or {})
                block = figures[name]
                entry.setdefault("image_id", block.image_id or index)
                entry.setdefault("timestamp", block.timestamp or 0.0)
                entry["filename"] = name
                entry.setdefault("scene_id", 1)
                entry.setdefault("change_score", 0.0)
                entry.setdefault("width", 0)
                entry.setdefault("height", 0)
                entry.setdefault("selection_reason", "rebuild-rescan")
                try:
                    keyframes.append(KeyframeMetadata(**entry))
                except Exception:               # noqa: BLE001
                    keyframes.append(KeyframeMetadata(
                        image_id=block.image_id or index,
                        timestamp=block.timestamp or 0.0,
                        filename=name, scene_id=1, change_score=0.0,
                        width=0, height=0,
                        selection_reason="rebuild-rescan"))
            logger.warning(
                f"إعادة البناء: {len(keyframes)} لقطة بلا إثبات فحص "
                "صالح — إعادة فحصها وتمويهها قبل البوابة بدل حجبها "
                "كلها أو تمريرها بلا فحص.")
            self._run_ocr(keyframes, images_dir, CancellationToken(),
                          lambda *args, **kwargs: None)
            scanned = [kf for kf in keyframes if kf.privacy_scanned]
            if scanned:
                for kf in scanned:
                    entries[Path(kf.filename).name] = kf.model_dump()
                _atomic_write_text(
                    job_dir / "keyframes.json",
                    json.dumps(
                        {"schema_version": "1.3",
                         "keyframes": list(entries.values())},
                        ensure_ascii=False, indent=2))
        # الحكم النهائي بنفس معيار البوابة، لا بافتراض نجاح الفحص.
        manifest = load_keyframe_manifest(job_dir)
        entries = dict(manifest or {})
        unproven = missing
        for name in figures:
            path = safe_image_path(images_dir, name)
            if path is None:
                continue
            entry = entries.get(name)
            if figure_is_safe(entry, path, anonymize=anonymize,
                              withhold=withhold):
                continue
            if _legitimately_withheld(entry):
                continue
            unproven += 1
        return unproven

    @heartbeat_action('rebuild')
    def rebuild_document(self, job_dir: Path,
                         output_path: Optional[Path] = None) -> Path:
        """يعيد توليد كل المخرجات المفعّلة من الخطة المحفوظة — ذرّيًا.

        T-17 (2026-12-25): النسخة السابقة ولّدت فوق المخرجات القائمة،
        ثم استدعت ``JobManager.create_or_resume`` لمجرد تحديث بصمة
        بيان اللقطات؛ فعند اختلاف بصمة المصدر/فساد الحالة عزلت الدالة
        كل المخرجات والخطة واللقطات إلى ``stale-<وقت>/`` وبدأت حالة
        ``queued`` بلا artifacts، ثم كُتبت ملفات صغيرة بلا صور وقيل
        «تم». العقد الآن:

        * التوليد كله في مجلد staging بجوار الوجهة؛ لا يُنقل ولا
          يُحذف ولا يُستبدل مخرج قائم قبل اكتمال بديله والتحقق منه.
        * كل صيغة مفعّلة قابلة للإنتاج — وكل صيغة لها مخرج قائم —
          يجب أن تُعاد (Word/PDF/HTML/PowerPoint/SCORM/إنفوجرافيك/
          بطاقات/دراسة/TXT/Markdown/فصول/SRT/VTT) من plan/keyframes/
          study الأصلية؛ أي فشل جزئي يوقف الاستبدال كله، يبقي الأصل
          كما هو، ويرفع خطأ عربيًا صادقًا يسمّي الصيغة وسببها.
        * ``job_state.json`` يُحدَّث بقراءة الحالة مباشرة (لا
          ``create_or_resume`` أبدًا هنا): حالة ``completed`` وartifacts
          ببصمات الملفات الحقيقية بعد الاستبدال، ولو كانت الحالة
          السابقة تالفة/queued أُعيد بناؤها من الملفات الموجودة فعلًا
          دون عزل أي مخرج.
        """
        import uuid

        job_dir = Path(job_dir)
        plan_path = job_dir / "plan.json"
        metadata_path = job_dir / "metadata.json"
        if plan_path.is_symlink() or metadata_path.is_symlink() \
                or not plan_path.exists() or not metadata_path.exists():
            raise ArtifactMissingError(
                f"لا توجد خطة محفوظة في {job_dir.name}. "
                "شغّل المعالجة كاملةً مرة واحدة أولًا.")

        manifest_path = job_dir / "keyframes.json"
        manifest_before = (manifest_path.read_bytes()
                           if manifest_path.is_file()
                           and not manifest_path.is_symlink() else None)
        staging: Optional[Path] = None
        try:
            try:
                plan = DocumentPlan(
                    **json.loads(plan_path.read_text(encoding="utf-8")))
                metadata = VideoMetadata(
                    **json.loads(metadata_path.read_text(encoding="utf-8")))
            except Exception as exc:              # noqa: BLE001
                raise DocumentGenerationError(
                    "تعذّرت إعادة البناء: الخطة أو بيانات التسجيل المحفوظة "
                    "تالفة — لم تُمسّ أي مخرجات قائمة. أعد المعالجة "
                    "كاملة على الملف نفسه ثم أعد البناء.") from exc
            # بوابة الخصوصية المركزية: غياب keyframes.json أو تلفه أو
            # تكراره أو بصمة غير مطابقة يحجب اللقطات (fail-closed)،
            # ونصّ الخطة يُنقّى ولو حُجبت اللقطة.
            from document.privacy import (
                gate_plan_figures,
                purge_unproven_keyframe_files,
                sanitized_output_stem,
                scrub_metadata,
                scrub_plan,
                scrub_transcript,
            )

            anonymize = getattr(self.config.document, "anonymize_names", False)
            withhold = getattr(self.config.document,
                               "withhold_sensitive_screens", False)
            plan = scrub_plan(plan, anonymize=anonymize)
            # حيًّا على v1.30.23 (2026-12-25): إعادة بناء مهمة قائمة
            # نجحت كتابةً لكنها أسقطت كل اللقطات (docx من 2.78MB إلى
            # 47KB بصفر صورة وكل الصيغ كذلك) واستبدلت مخرجات غنية
            # بالصور بنسخ بلا صور بصمت. السبب: بوابة إعادة البناء
            # manifest_required=True تحجب جماعيًّا متى غاب إثبات
            # الفحص — بيان مفقود/مكرّر/قديم بلا أعلام فحص أو بصمة،
            # أو بصمة لم تعد تطابق بايتات أُعيد ترميزها — بينما
            # مسار التوليد الأصلي لا يحجب جماعيًّا عند غياب البيان،
            # فخرجت المخرجات الأصلية بالصور ثم محتها إعادة البناء.
            # الحل الجذري لا فتح البوابة: إعادة فحص اللقطات غير
            # المثبتة الآن (OCR + تمويه + حراسة وجوه عبر _run_ocr
            # نفسه) لبناء الإثبات وبصمته، ثم البوابة كما هي. وإن
            # بقي حجبٌ لغير سبب حساسية مثبت (مفقودة/غير مفحوصة/
            # فحص غير حاسم) توقّفت إعادة البناء قبل لمس أي مخرج —
            # لا استبدال صامت لمخرجات بالصور بنسخ بلا صور أبدًا.
            unproven = self._repair_keyframe_manifest_for_rebuild(
                plan, job_dir, anonymize=anonymize, withhold=withhold)
            if unproven:
                raise DocumentGenerationError(
                    "تعذّرت إعادة البناء ولم تُمسّ المخرجات القائمة: "
                    f"{unproven} لقطة في الخطة بلا إثبات فحص خصوصية "
                    "صالح (بيان قديم/مفقود أو بصمة غير مطابقة) وتعذّر "
                    "إعادة فحصها الآن — تحقق من Tesseract ثم أعد "
                    "المعالجة كاملة على الملف نفسه لفحص اللقطات، "
                    "ثم أعد البناء.")
            plan, dropped = gate_plan_figures(
                plan, job_dir, job_dir / "keyframes",
                anonymize=anonymize, withhold=withhold,
                manifest_required=True,
                show_screen_text=bool(getattr(
                    self.config.document, "show_screen_text", False)))
            if dropped:
                logger.warning(
                    f"إعادة البناء: حُجبت {dropped} لقطة حساسة مثبتة "
                    "ببوابة الخصوصية.")
            # D-258: البوابة تحكم ما يدخل المستند لا ما يبقى خامًا
            # في مجلد العميل — كل ملف لقطة غير مثبت الأمان يُحذف.
            purge_unproven_keyframe_files(
                job_dir, job_dir / "keyframes",
                anonymize=anonymize, withhold=withhold)
            metadata = scrub_metadata(metadata, anonymize=anonymize)
            # مستند قائم في مجلد المهمة يُستبدل في مكانه باسمه نفسه:
            # اشتقاق جذع أقصر بميزانية D-198 كان سيترك المخرجات
            # القديمة يتيمة بجوار الجديدة. الجديد وحده يُختصر.
            _existing = [p for p in sorted(job_dir.glob("*.docx"))
                         if p.is_file() and not p.is_symlink()]
            target = output_path or (
                _existing[0] if len(_existing) == 1 else
                job_dir / f"{fit_output_stem(job_dir, sanitized_output_stem(Path(metadata.filename).stem, anonymize=anonymize))}.docx")
            target = Path(target)
            dest_dir = target.parent
            stem = target.stem
            # مستند قائم باسمه نفسه في مجلد منقول/عميق: يُفحص كما
            # هو قبل أي توليد، فلا يفشل الحفظ متأخرًا ولا تُيتّم
            # المخرجات القائمة (ملحوظة ب في مراجعة D-198).
            # أعمق لاحقة فعلية لهذه المهمة: أطول صيغة أو
            # ``<stem>_files/<أطول صورة في الخطة>``.
            _reserve = max(
                [17] + [7 + path_units(Path(block.image_filename).name)
                        for section in plan.sections
                        for block in section.blocks
                        if getattr(block, "image_filename", None)])
            validate_output_path(dest_dir, stem, existing=True,
                                 reserve=_reserve)
            dest_dir.mkdir(parents=True, exist_ok=True)

            # التفريغ وحزمة الدراسة من ملفاتهما الأصلية — تلفهما خطأ
            # صريح قبل لمس أي مخرج، لا تخطٍّ صامت يفقد TXT/SRT/البطاقات.
            transcript = None
            transcription_path = job_dir / "transcription.json"
            if transcription_path.is_file() \
                    and not transcription_path.is_symlink():
                try:
                    transcript = scrub_transcript(
                        TranscriptionResult(**json.loads(
                            transcription_path.read_text(encoding="utf-8"))),
                        anonymize=anonymize)
                except Exception as exc:          # noqa: BLE001
                    raise DocumentGenerationError(
                        "تعذّرت إعادة البناء: ملف التفريغ المحفوظ تالف "
                        "— لم تُمسّ أي مخرجات قائمة. أعد المعالجة "
                        "كاملة على الملف نفسه ثم أعد البناء.") from exc
            study_pack = None
            study_path = job_dir / "study.json"
            if study_path.is_file() and not study_path.is_symlink():
                try:
                    from config.schemas import StudyPack

                    study_pack = StudyPack(**json.loads(
                        study_path.read_text(encoding="utf-8")))
                except Exception as exc:          # noqa: BLE001
                    raise DocumentGenerationError(
                        "تعذّرت إعادة البناء: ملف حزمة الدراسة المحفوظ "
                        "تالف — لم تُمسّ أي مخرجات قائمة. أعد المعالجة "
                        "كاملة على الملف نفسه ثم أعد البناء.") from exc

            enabled = list(dict.fromkeys(
                str(f).strip().lower().lstrip(".")
                for f in (getattr(self.config.document, "export_formats", [])
                          or []) if str(f).strip()))
            prior = {
                fmt: dest_dir / f"{stem}{suffix}"
                for fmt, suffix in self._REBUILD_FORMAT_SUFFIXES.items()
                if (dest_dir / f"{stem}{suffix}").is_file()}
            prior_subtitles = {
                fmt: dest_dir / f"{stem}.{fmt}"
                for fmt in ("srt", "vtt")
                if (dest_dir / f"{stem}.{fmt}").is_file()}

            # ما يجب أن يخرج فعلًا: أي صيغة لها مخرج قائم (اختفاؤها
            # خسارة لا «تخطٍّ»)، وصيغ المحتوى متى وُجد محتواها.
            # بقية المفعّل (افتراضيات D-250 كل الصيغ المعلنة) تُنتج
            # متى أمكن، وفشلها لغياب اعتماد أو قلة محتوى تنبيه لا
            # إسقاط لإعادة البناء كلها — وإلا فشلت إعادة بناء أي
            # خطة صغيرة بلا محتوى كافٍ لـTXT/MD.
            required: set = set()
            for fmt in enabled:
                if fmt in prior:
                    required.add(fmt)
                elif fmt == "study":
                    if study_pack is not None and not study_pack.is_empty():
                        required.add(fmt)
                elif fmt == "flashcards":
                    if study_pack is not None and study_pack.flashcards:
                        required.add(fmt)
                elif fmt == "chapters":
                    from document.exporters.chapters_export import (
                        build_chapters,
                    )

                    if build_chapters(plan, metadata.duration_seconds):
                        required.add(fmt)

            subtitle_requested: List[str] = []
            subtitle_required: set = set()
            problems: List[str] = []
            if getattr(self.config.document, "export_subtitles", True):
                from document.subtitles import normalize_subtitle_formats

                try:
                    subtitle_requested = normalize_subtitle_formats(
                        self.config.document.subtitle_formats)
                except Exception as exc:          # noqa: BLE001
                    problems.append(f"إعداد صيغ الترجمة: {exc}")
                allowed_subs = self._allowed_formats(subtitle_requested)
                for fmt in subtitle_requested:
                    if fmt not in allowed_subs:
                        if fmt in prior_subtitles:
                            problems.append(
                                f"{format_label(fmt)}: خارج الباقة الحالية "
                                "ولها ملف قائم لن يُستبدل")
                    elif transcript is not None and transcript.segments:
                        subtitle_required.add(fmt)
                    elif fmt in prior_subtitles:
                        problems.append(
                            f"{format_label(fmt)}: لا تفريغ محفوظًا لإعادة "
                            "توليدها ولها ملف قائم لن يُستبدل")
            if problems:
                raise DocumentGenerationError(
                    "تعذّرت إعادة البناء ولم تُمسّ المخرجات القائمة — "
                    + "؛ ".join(problems))

            # ---- التوليد الكامل في staging ----
            # T-17 حيًّا على v1.30.22: staging بطول 27 حرفًا + مؤقّت
            # يكرّر اسم الملف العربي الطويل تجاوزا حدّ ويندوز MAX_PATH
            # ففشلت الكتابة بـErrno 2 وبقيت المخرجات القديمة (الذرّية
            # صمدت، الإنتاج لا). staging الآن 11 حرفًا، والمؤقّتات
            # قصيرة (document.privacy)، وإن اقترب أطول مسار مُصيَّر
            # من الحدّ صُيّر بجذع داخلي قصير «m» ثم أُعيدت الأسماء
            # النهائية عند الاستبدال — فلا يطول أي مسار وسيط عن
            # المسار النهائي نفسه.
            for _attempt in range(20):
                staging = dest_dir / f".r-{uuid.uuid4().hex[:8]}"
                try:
                    staging.mkdir(parents=True)
                    break
                except FileExistsError:
                    staging = None
            if staging is None:
                raise DocumentGenerationError(
                    "تعذّرت إعادة البناء: تعذّر إنشاء مجلد عمل مؤقّت "
                    "بجوار المخرجات — لم تُمسّ أي مخرجات قائمة.")
            longest_name = max(
                [target.name]
                + [f"{stem}{suffix}" for suffix in
                   self._REBUILD_FORMAT_SUFFIXES.values()]
                + [f"{stem}.infographic.png", f"{stem}.srt",
                   f"{stem}.vtt"], key=len)
            projected = (len(os.path.abspath(dest_dir)) + 1
                         + len(staging.name) + 1 + len(longest_name))
            short_staged_stem = projected > 240
            staged_target_name = (
                f"m{target.suffix}" if short_staged_stem else target.name)
            generator = DocumentGenerator(self.config.document)
            main_staged = self._generate_document(
                plan, metadata, job_dir / "keyframes",
                staging / staged_target_name,
                generator=generator)
            main_staged = Path(main_staged)
            if not main_staged.is_file() or main_staged.stat().st_size == 0:
                raise DocumentGenerationError(
                    "تعذّرت إعادة البناء: لم يُنتج المستند الرئيسي — "
                    "لم تُمسّ أي مخرجات قائمة.")

            if subtitle_required and transcript is not None:
                from document.subtitles import write_subtitles

                written_subs = write_subtitles(
                    transcript, main_staged, sorted(subtitle_required),
                    anonymize=anonymize)
                got_subs = {p.suffix.lstrip(".").lower()
                            for p in written_subs}
                for fmt in sorted(subtitle_required - got_subs):
                    problems.append(f"{format_label(fmt)}: لم يُكتب ملف الترجمة")

            export_formats = list(enabled)
            if main_staged.suffix.lower() == ".pdf" \
                    and "pdf" in export_formats:
                # PDF الرئيسي نفسه هو صيغة PDF؛ لا تحويل ثانٍ من DOCX غائب.
                export_formats.remove("pdf")
                required.discard("pdf")
            report: dict = {}
            try:
                # مسار مصدر طويل/منقول: is_file قد ترمي OSError طولًا
                # بدل False؛ غياب المصدر لا يوقف إعادة البناء.
                source_media = (Path(metadata.path)
                                if Path(metadata.path).is_file() else None)
            except (OSError, ValueError):
                source_media = None
            self._write_exports(
                plan, metadata, job_dir / "keyframes", main_staged, None,
                docx_path=(main_staged
                           if main_staged.suffix.lower() == ".docx"
                           else None),
                transcript=transcript,
                source_media=source_media,
                study_pack=study_pack,
                formats_override=export_formats, strict_report=report)

            for fmt in report.get("failures", []):
                reason = (report.get("failure_reasons") or {}).get(fmt, "")
                if fmt in required or fmt not in self._REBUILD_FORMAT_SUFFIXES:
                    problems.append(
                        f"{format_label(fmt)}: تعذّر إخراجها"
                        + (f" ({reason})" if reason else ""))
                else:
                    logger.warning(
                        f"إعادة البناء: تعذّر إخراج {format_label(fmt)}"
                        + (f" ({reason})" if reason else "")
                        + " — صيغة مفعّلة بلا مخرج قائم، تنبيه لا فشل.")
            for fmt, reason in (report.get("unavailable") or {}).items():
                if fmt in required:
                    problems.append(f"{format_label(fmt)}: {reason}")
            for fmt, reason in (report.get("skipped") or {}).items():
                if fmt in required:
                    problems.append(f"{format_label(fmt)}: {reason}")

            staged_files = [p for p in staging.iterdir() if p.is_file()]
            staged_names = {p.name for p in staged_files}
            staged_stem = main_staged.stem
            for fmt in sorted(required):
                suffix = self._REBUILD_FORMAT_SUFFIXES.get(fmt)
                if suffix is None:
                    if fmt not in (report.get("failures") or []):
                        problems.append(f"{format_label(fmt)}: صيغة غير معروفة")
                    continue
                name = f"{staged_stem}{suffix}"
                path = staging / name
                if name not in staged_names or path.stat().st_size == 0:
                    if not any(p.startswith(format_label(fmt) + ":")
                               for p in problems):
                        problems.append(
                            f"{format_label(fmt)}: لم تُنتج الصيغة المفعّلة")
            if "infographic" in required:
                # الواجهة تعد بصورة PNG + HTML؛ فشل الرسم كان يُبتلع
                # ويبقى HTML وحده مع رسالة «تم» (T-17).
                from screenguide.infographic import _qt_ready

                png_name = f"{staged_stem}.infographic.png"
                if _qt_ready() and png_name not in staged_names:
                    problems.append(
                        "INFOGRAPHIC: تعذّر رسم صورة PNG للإنفوجرافيك")
            if problems:
                raise DocumentGenerationError(
                    "تعذّرت إعادة البناء ولم تُمسّ المخرجات القائمة — "
                    + "؛ ".join(dict.fromkeys(problems)))

            # بوابة Q8 (2026-12-28): حضور محتوى الخطة كاملًا في
            # البدائل المجهّزة بلا فقد/تكرار قبل استبدال أي أصل —
            # وجود الملف وحجمه لا يكفيان دليل محتوى.
            from core.feature_gates import verify_rebuilt_content

            content_problems = verify_rebuilt_content(plan, staged_files)
            if content_problems:
                raise DocumentGenerationError(
                    "بوابة إعادة البناء: محتوى البدائل المجهّزة غير "
                    "مكتمل ولم تُمسّ المخرجات القائمة — "
                    + "؛ ".join(dict.fromkeys(content_problems)))

            # ---- الاستبدال مع تراجع كامل عند أي فشل ----
            committed = self._commit_rebuilt_outputs(
                staging, staged_files, dest_dir,
                staged_stem=staged_stem if short_staged_stem else None,
                final_stem=stem if short_staged_stem else None)
            final = dest_dir / (
                f"{stem}{main_staged.name[len(staged_stem):]}"
                if short_staged_stem else main_staged.name)
            try:
                self._update_job_state_after_rebuild(
                    job_dir, metadata, committed, final)
            except Exception as exc:              # noqa: BLE001
                raise DocumentGenerationError(
                    "استُبدلت المخرجات بنسخ جديدة كاملة، لكن تعذّر تحديث "
                    "حالة المهمّة — الملفات الجديدة في مكانها، وأعد فتح "
                    "«المهام السابقة» للتحقق من حالتها.") from exc
            logger.info(
                f"أُعيد بناء المستند وكل الصيغ المفعّلة: {final} "
                f"({len(committed)} ملفًا)")
            return final
        except BaseException:
            # بيان اللقطات قد تعيد بوابة الخصوصية كتابته أثناء التوليد؛
            # عند الفشل يعود كما كان حتى تبقى الحالة والمخرجات متسقة.
            try:
                if manifest_before is None:
                    if manifest_path.is_file() \
                            and not manifest_path.is_symlink():
                        manifest_path.unlink()
                elif not manifest_path.is_file() \
                        or manifest_path.read_bytes() != manifest_before:
                    atomic_write_text(
                        manifest_path, manifest_before.decode("utf-8"))
            except Exception as exc:              # noqa: BLE001
                logger.warning(f"تعذّرت استعادة بيان اللقطات: {exc}")
            raise
        finally:
            if staging is not None and staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    @staticmethod
    def _commit_rebuilt_outputs(staging: Path, staged_files: List[Path],
                                dest_dir: Path,
                                staged_stem: Optional[str] = None,
                                final_stem: Optional[str] = None
                                ) -> Dict[str, Path]:
        """يستبدل المخرجات بالبدائل المكتملة، ويتراجع كليًا عند الفشل.

        الأصول القائمة تُنقل أولًا إلى نسخة احتياطية داخل staging
        (نفس القرص)؛ فشل نقل أيٍّ منها — كملف مقفول في Word — يوقف
        العملية قبل استبدال أي ملف ويعيد ما نُقل. فشل أثناء إدخال
        الجدد يحذف ما دخل ويعيد الأصول كلها.

        أسماء النسخ الاحتياطية مرقّمة قصيرة (``.b/0``…) لا أسماء
        المخرجات الطويلة، و``staged_stem``/``final_stem`` يعيدان
        الجذع الداخلي القصير إلى الاسم النهائي عند الاستبدال فقط
        (T-17: لا مسار وسيط أطول من النهائي على ويندوز).
        """

        def dest_name(staged: Path) -> str:
            if staged_stem and final_stem \
                    and staged.name.startswith(staged_stem):
                return final_stem + staged.name[len(staged_stem):]
            return staged.name

        backup_dir = staging / ".b"
        backup_dir.mkdir(exist_ok=True)
        backed_up: List = []          # (dest, backup) بترتيب النقل
        committed: Dict[str, Path] = {}
        current_dest: Optional[Path] = None   # لتسمية الملف المقفول Q8
        try:
            for index, staged in enumerate(staged_files):
                dest = dest_dir / dest_name(staged)
                current_dest = dest
                if dest.exists():
                    if not dest.is_file() or dest.is_symlink():
                        raise DocumentGenerationError(
                            f"تعذّرت إعادة البناء: «{dest.name}» ليس ملفًا "
                            "عاديًا — لم تُمسّ المخرجات القائمة.")
                    backup = backup_dir / str(index)
                    dest.replace(backup)
                    backed_up.append((dest, backup))
            for staged in staged_files:
                name = dest_name(staged)
                dest = dest_dir / name
                current_dest = dest
                staged.replace(dest)
                committed[name] = dest
        except BaseException as exc:
            for dest in committed.values():
                dest.unlink(missing_ok=True)
            for dest, backup in backed_up:
                if backup.exists() and not dest.exists():
                    backup.replace(dest)
            if isinstance(exc, DocumentGenerationError):
                raise
            # D-267: التفصيل التقني في السجلّ وحده؛ العميل يرى عربية
            # نظيفة بلا اسم استثناء ولا مسار داخلي مؤقّت.
            logger.warning("فشل استبدال مخرجات إعادة البناء: %r", exc)
            if isinstance(exc, PermissionError):
                locked = (f"«{current_dest.name}» " if current_dest
                          else "أحد ملفاتها ")
                raise DocumentGenerationError(
                    f"تعذّر استبدال المخرجات لأن {locked}مقفول/مفتوح "
                    "في برنامج آخر — أُعيدت المخرجات القائمة كما "
                    "كانت. أغلق هذا الملف في Word أو أي برنامج "
                    "يفتحه ثم أعد البناء.") from exc
            raise DocumentGenerationError(
                "تعذّر استبدال المخرجات بالنسخ الجديدة — أُعيدت "
                "المخرجات القائمة كما كانت. تحقّق أن مجلد الحفظ "
                "قابل للكتابة وأن لا ملف مفتوحًا منه، ثم أعد "
                "البناء.") from exc
        return committed

    @staticmethod
    def _update_job_state_after_rebuild(job_dir: Path, metadata,
                                        committed: Dict[str, Path],
                                        final: Path) -> None:
        """حالة حقيقية بعد إعادة البناء — بلا ``create_or_resume``.

        تلك الدالة تعزل المخرجات إلى ``stale-*`` عند اختلاف بصمة
        المصدر أو فساد الحالة (سبب T-17)، فلا تُستدعى هنا أبدًا.
        الحالة الصالحة تُحفظ بهويتها وبصماتها، والتالفة/الغائبة تُبنى
        من الملفات الموجودة فعلًا: ``completed`` وartifacts ببصمات
        حقيقية، لا ``queued`` فارغة فوق مخرجات كاملة.
        """
        from datetime import datetime, timezone

        from core.job_state import (
            ArtifactRef,
            JobState,
            JobStatus,
            file_checksum,
        )

        state_path = job_dir / JobManager.STATE_FILENAME
        raw: dict = {}
        state = None
        if state_path.is_file() and not state_path.is_symlink():
            try:
                raw = json.loads(state_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    state = JobState(**raw)
            except Exception:                     # noqa: BLE001
                state = None
        if state is None:
            source = Path(metadata.path)
            state = JobState(
                job_id=str(raw.get("job_id") or job_dir.name),
                video_path=str(raw.get("video_path") or metadata.path),
                source_fingerprint=(
                    raw.get("source_fingerprint")
                    or (source_fingerprint(source)
                        if source.is_file() else None)))
        state.status = JobStatus.COMPLETED
        state.stage = None
        state.progress = 100.0
        state.last_error = None
        state.last_error_timestamp = None

        evidenced = {Stage.METADATA, Stage.MATCHING, Stage.DOCUMENT}
        if (job_dir / "transcription.json").is_file():
            evidenced.add(Stage.TRANSCRIPTION)
        if (job_dir / "keyframes.json").is_file():
            evidenced.add(Stage.KEYFRAMES)
        done = set(state.completed_stages) | evidenced
        state.completed_stages = [s for s in Stage if s in done]

        # artifacts حقيقية فقط: مرجع لملف اختفى يُحذف، وكل ملف موجود
        # يُسجَّل ببصمته الحالية مع حفظ بصمة معالجته السابقة إن وُجدت.
        artifacts: Dict[str, ArtifactRef] = {}

        def register(key: str, path: Path) -> None:
            if not path.is_file() or path.is_symlink():
                return
            old = state.artifacts.get(key)
            artifacts[key] = ArtifactRef(
                filename=(str(path.relative_to(job_dir))
                          if path.is_relative_to(job_dir) else str(path)),
                checksum=file_checksum(path),
                created_at=datetime.now(timezone.utc).isoformat(),
                processing_fingerprint=(
                    old.processing_fingerprint if old else None),
                fingerprint_config=old.fingerprint_config if old else None)

        for key, filename in (
                ("metadata", "metadata.json"),
                ("transcription", "transcription.json"),
                ("scenes", "scenes.json"),
                ("keyframes", "keyframes.json"),
                ("plan", "plan.json"),
                ("study", "study.json"),
                ("quality", "quality.json"),
                ("audio", "audio.wav")):
            register(key, job_dir / filename)
        stem = final.stem
        for name, path in sorted(committed.items()):
            if path == final:
                register("document", path)
            elif name in (f"{stem}.srt", f"{stem}.vtt"):
                register(f"subtitles_{path.suffix.lstrip('.')}", path)
            else:
                suffix = name[len(stem) + 1:] if name.startswith(
                    stem + ".") else path.suffix.lstrip(".")
                register(f"export_{suffix.replace('.', '_')}", path)
        # مخرجات قائمة لم تشملها إعادة البناء (صيغة عُطّلت لاحقًا)
        # تبقى مسجّلة ما دامت موجودة فعلًا.
        for key, ref in state.artifacts.items():
            if key in artifacts:
                continue
            raw_path = Path(ref.filename)
            path = raw_path if raw_path.is_absolute() else job_dir / raw_path
            if path.is_file() and not path.is_symlink() \
                    and file_checksum(path) == ref.checksum:
                artifacts[key] = ref
        state.artifacts = artifacts
        JobManager(job_dir, state).persist()


    @heartbeat_action('merge')
    def merge_documents(self, job_dirs: List[Path], output_path: Path,
                        title: str = "") -> Path:
        """يدمج مهامًّا منتهية في مستند واحد بفهرس وترقيم أشكال متصلين.

        بوابة Q7 (2026-12-28): الاختيار والترتيب مقصودان من
        المستدعي (الواجهة تعرض اختيارًا وترتيبًا صريحين)؛ هنا
        يُتحقق قبل أي كتابة: مهمتان فأكثر، صفر تكرار/خلط، وكل
        مختارة بخطة محفوظة. الدمج بلا خصم دقائق أصلًا.
        """
        from core.feature_gates import validate_merge_selection
        from document.merge import collect_images, load_part, merge_plans

        job_dirs = validate_merge_selection(job_dirs)
        validate_output_path(Path(output_path).parent,
                             Path(output_path).stem)

        anonymize = getattr(self.config.document, "anonymize_names", False)
        withhold = getattr(self.config.document,
                           "withhold_sensitive_screens", False)
        parts = [load_part(job_dir, prefix=f"p{index:02d}",
                           title=humanize_title(job_dir.name),
                           anonymize=anonymize, withhold=withhold)
                 for index, job_dir in enumerate(job_dirs, start=1)]

        merge_dir = output_path.parent / f"{output_path.stem}_merged"
        images_dir = merge_dir / "keyframes"
        # مجلد دمج مولّد: صور دمج سابق لا تبقى لتُستعمل/تُوزَّع خطأً.
        if images_dir.is_dir() and not images_dir.is_symlink():
            for stale in images_dir.iterdir():
                if stale.is_file() or stale.is_symlink():
                    stale.unlink(missing_ok=True)
        collect_images(parts, images_dir, anonymize=anonymize,
                       withhold=withhold)

        from document.privacy import atomic_write_text, scrub_plan, scrub_value

        plan = merge_plans(
            parts, scrub_value(title or humanize_title(output_path.stem),
                               detect_names=anonymize))
        plan = scrub_plan(plan, anonymize=anonymize)
        merge_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(merge_dir / "plan.json",
                          plan.model_dump_json(indent=2))
        # بيان الدمج: لقطات المجلد الموحّد مجرّدة ومفحوصة في مهامها؛
        # يُكتب بيان ببصماتها حتى تمرّ إعادة بناء/تصدير لاحقة بالبوابة.
        import hashlib as _hashlib

        derived_entries: list[dict] = []
        for image in sorted(images_dir.glob("*")) if images_dir.exists() else []:
            if image.is_file() and not image.is_symlink():
                derived_entries.append({
                    "image_id": len(derived_entries) + 1,
                    "timestamp": 0, "filename": image.name, "scene_id": 1,
                    "change_score": 0, "width": 0, "height": 0,
                    "selection_reason": "merge", "ocr_text": "",
                    "checksum": _hashlib.sha256(
                        image.read_bytes()).hexdigest()[:16],
                    "redacted": True, "sensitive": [],
                    "privacy_scanned": True, "redaction_failed": False,
                    "ocr_inconclusive": False,
                    # نُسخت بعد بوابة الخوارزمية الحالية في مهامها
                    # (collect_images) فختمها الحالي صادق.
                    "redaction_algorithm": REDACTION_ALGORITHM_VERSION})
        atomic_write_text(merge_dir / "keyframes.json", json.dumps(
            {"schema_version": "1.3", "keyframes": derived_entries},
            ensure_ascii=False, indent=2))

        # ميتاداتا تمثيلية: المدة مجموع الأجزاء، ولا أبعاد لمصدر مركّب
        metadata = VideoMetadata(
            filename=" + ".join(p.title for p in parts)[:200],
            path=output_path,
            duration_seconds=max(1.0, sum(
                (s.start_timestamp or 0.0) for p in parts
                for s in p.plan.sections[-1:])),
            width=0, height=0, fps=0.0, codec="merged",
            has_audio=True, has_video=False)

        final = self._generate_document(
            plan, metadata, images_dir, output_path,
            generator=DocumentGenerator(self.config.document))
        logger.info(f"مستند مدموج من {len(parts)} أجزاء: {final}")
        return final

    def run(
        self,
        video_path: Path,
        cancel_token: Optional[CancellationToken] = None,
        progress_callback: Optional[ProgressFn] = None,
        allow_model_download: bool = False,
        allow_audio_only: bool = False,
        clip: Optional[ClipRange] = None,
        transcript_only: bool = False,
    ) -> Path:
        """يعالج مصدرًا حتى مستند Word.

        ``allow_audio_only``: يقبل ملفًا صوتيًا خالصًا (‏mp3، m4a، wav…)
        وينتج مستندًا نصّيًا منسّقًا بلا لقطات. الافتراضي مرفوض حتى يبقى
        اختيار ملف صوتي بالخطأ في منتقي الفيديو خطأً واضحًا.
        """
        cancel_token = cancel_token or CancellationToken()
        from ai.providers import clear_sensitive_names, set_cancel_token

        # سياسة الجهاز تمنع تنزيل النماذج: تُفرض هنا في كل مدخل
        # (واجهة/دفعات/مجلد ليلي) لا في سؤال الواجهة وحده.
        if "allow_model_download" in (
                getattr(self.config, "policy_locked", {}) or {}):
            allow_model_download = False

        clear_sensitive_names()
        set_cancel_token(cancel_token)
        clip = clip or ClipRange()
        # ملاحظات هذه المهمّة وحدها (يقرؤها العامل بعد الانتهاء).
        self.last_notes = []
        job_dir = self.job_dir_for(video_path, clip)
        # قاعدة عميقة جدًّا: إيقاف صريح قبل إنشاء المهمة والمعالجة
        # بدل فشل حفظ متأخر (مراجعة D-198).
        validate_output_path(job_dir)
        job = JobManager.create_or_resume(job_dir, video_path)
        emit = self._make_emitter(progress_callback, cancel_token)

        # سجلّ حفظ دفعات الذكاء الاصطناعي لهذه المهمة: مفتاح منع
        # تكرار حتمي من هوية المهمة الثابتة عبر الاستئناف (بصمة
        # المصدر + معرّف المهمة + مجلدها بنطاقه الزمني) ونتيجة كل
        # دفعة محفوظة محليًا فور عودتها — انقطاع كهرباء/شبكة أو قتل
        # العملية لا يعيد دفع دفعة خُصمت ولا يضيّع نتيجتها.
        from ai.checkpoint import AICheckpointStore
        from ai.providers import reset_ai_checkpoint_store, set_ai_checkpoint_store

        checkpoint_scope = "\0".join((
            str(job.state.source_fingerprint or ""),
            str(job.state.job_id or ""), job_dir.name))
        checkpoint_token = set_ai_checkpoint_store(AICheckpointStore(
            job_dir / "ai_checkpoints", checkpoint_scope))

        # سجلّ التدقيق يلفّ المهمّة كلّها من هنا: ``finally`` بداخله
        # يكتب السطر مهما كانت النهاية — نجاحًا أو إلغاءً أو سقوطًا.
        # سجلٌّ لا يحوي إلا النجاحات لا يصلح للتدقيق أصلًا.
        from core import stats as usage_stats
        from utils import audit as audit_module

        # إحصاء الصفحة الرئيسية: سطرٌ لكل مهمّة مهما كانت نهايتها (core/stats).
        started = time.monotonic()
        outcome = "failed"
        try:
            with audit_module.record_job(
                    self.config, video_path, job_dir,
                    enabled=bool(getattr(self.config.application,
                                         "audit_log", False))) as audit:
                result = self._run_guarded(job, video_path, cancel_token, emit,
                                           allow_model_download, allow_audio_only,
                                           clip, transcript_only, audit)
            outcome = "completed"
            return result
        except BaseException as exc:
            if type(exc).__name__ == "PipelineCancelledError":
                outcome = "cancelled"
            raise
        finally:
            reset_ai_checkpoint_store(checkpoint_token)
            usage_stats.record_job(self.config, job_dir, outcome,
                                   time.monotonic() - started, allow_audio_only,
                                   clip=clip)

    def _run_guarded(self, job, video_path, cancel_token, emit,
                     allow_model_download, allow_audio_only, clip,
                     transcript_only, audit=None) -> Path:
        # مصطلحات الشاشة الممسوحة تخصّ هذا الملفّ وحده، فتُعاد الخانة
        # إلى ما تركها عليه المستخدم عند انتهائه — نجح أو فشل أو أُلغي.
        #
        # ``self.config`` هو كائن الإعداد نفسه الذي تعرضه الواجهة
        # (``main_window`` يقرأ ``glossary`` في الخانة ويحفظها في
        # ``config.yaml``). فبلا هذه الإعادة يجد المعلّم بعد تشغيلٍ واحد
        # مصطلحاتٍ لم يكتبها في خانته — وهي مقروءة من شاشته، فقد تحمل
        # أسماء زملاء وطلّاب ظهرت في واجهة Teams أو PowerSchool. قياس
        # 17 نوفمبر 2026 أخرج فعلًا أسماء أشخاص واسم مدرسة كاملًا.
        #
        # وما تحتاجه مراحلُ التشغيل نفسها لا يضيع: الإعادة بعد انتهاء
        # المهمة كلها، فيرى التفريغُ وإعادةُ الصياغة القاموسَ كما كان.
        user_glossary = self.config.whisper.glossary
        # 1.26.0: قاموس المادة المختار يُدمج مع الخانة لهذا التشغيل وحده،
        # ويُعاد كل شيء في ``finally`` كما تُعاد مصطلحات الشاشة.
        self._subject_glossary = self._load_subject_glossary()
        if self._subject_glossary:
            from core.glossary_store import merge

            self.config.whisper.glossary = merge(user_glossary, self._subject_glossary)
            if not (user_glossary or "").strip():
                # لم يكتب المستخدم شيئًا: المسح يضيف إلى قاموس المادة لا يُتخطّى.
                self._autofilled_glossary = self.config.whisper.glossary
        # 1.26.1: البصمات تُحسب على القاموس كما بدأ به التشغيل، لا بعد
        # حقن مصطلحات الشاشة. التفريغ تُحسب بصمته قبل الحقن والمراحل بعده
        # بعد الحقن، فاختلفت في كل إعادة: التفريغ محفوظ فلا مسح ولا حقن،
        # فتغيّرت بصمة المشاهد وأُعيد المسار البصري كلّه لكل محاضرة على
        # شاشتها نصّ مقروء. والمصطلحات مشتقّة من الفيديو، وهو في البصمة أصلًا.
        self._fingerprint_glossary = self.config.whisper.glossary
        self._screen_terms = []
        try:
            # ساعةٌ من المعالجة بلا لمس لوحة المفاتيح تُنيم ويندوز
            # بسياسته الافتراضية، فيقف التنفيذ بلا خطأ ولا تفسير.
            with keep_awake(f"معالجة {video_path.name}"):
                result = self._execute(job, video_path, cancel_token, emit,
                                       allow_model_download, allow_audio_only,
                                       clip, transcript_only)
            job.finish()
            self._keep_glossary_candidates(job.job_dir)
            if not self.config.application.keep_temp_on_success:
                self._cleanup_temp(getattr(job, "job_dir", None))
            emit(Stage.DOCUMENT, 1.0, "اكتملت المعالجة بنجاح.")
            self._fill_audit(audit, job)
            return result
        except PipelineCancelledError:
            job.cancel()
            if not self.config.application.keep_temp_on_error:
                self._cleanup_temp(getattr(job, "job_dir", None))
            logger.info("أُلغيت المهمة بطلب المستخدم.")
            raise
        except Exception as exc:
            if not self.config.application.keep_temp_on_error:
                self._cleanup_temp(getattr(job, "job_dir", None))
            try:
                from utils.heartbeat import recorder
                stage = getattr(getattr(job, "state", None), "stage", None)
                recorder().step_failed(
                    getattr(stage, "value", "document"), exc)
            except Exception:  # noqa: BLE001 — النبض لا يحجب الخطأ الأصلي
                pass
            job.fail(f"{type(exc).__name__}: {exc}")
            logger.exception("فشل الـ pipeline")
            raise
        finally:
            self.config.whisper.glossary = user_glossary
            self._autofilled_glossary = None
            self._subject_glossary = ""
            self._fingerprint_glossary = None
            self._screen_terms = []

    def _load_subject_glossary(self) -> str:
        """مصطلحات قاموس المادة المختار — فارغ إن لم يُختر أو تعذّرت قراءته."""
        name = (getattr(self.config.whisper, "subject_glossary", "") or "").strip()
        if not name:
            return ""
        try:
            from core.glossary_store import GlossaryStore

            return GlossaryStore().hotwords(name)
        except Exception as exc:                        # noqa: BLE001
            # قاموسٌ حُذف أو ملفٌّ تالف لا يُسقط معالجةً: يُقال ويُكمَل بدونه.
            logger.warning(f"تعذّر تحميل قاموس المادة «{name}»: {exc}")
            return ""

    def _keep_glossary_candidates(self, job_dir: Path) -> None:
        """مصطلحات الشاشة لهذا الملف تبقى **اقتراحًا** في مجلد المهمّة."""
        terms = getattr(self, "_screen_terms", None)
        if not terms:
            return
        try:
            from core.glossary_store import save_screen_candidates

            save_screen_candidates(job_dir, terms)
        except Exception as exc:                        # noqa: BLE001
            logger.warning(f"تعذّر حفظ اقتراحات القاموس: {exc}")


    @staticmethod
    def _fill_audit(audit, job) -> None:
        """يملأ ما لا يُعرف إلا بعد انتهاء المهمّة — ولا يرمي أبدًا.

        المدّة تُقرأ من ``metadata.json`` لا من حقلٍ في الكائن: المهمّة
        المستأنَفة قد تتخطّى مرحلة الميتاداتا كلّها، فالقيمة في الذاكرة
        تبقى صفرًا بينما الملفّ على القرص صحيح.
        """
        if audit is None:
            return
        try:
            audit.job_dir = str(job.job_dir)
            audit.stage_seconds = dict(job.state.stage_seconds)
            audit.outputs = sorted(
                path.name for path in job.job_dir.iterdir() if path.is_file())
            metadata_path = job.job_dir / "metadata.json"
            if metadata_path.is_file():
                facts = json.loads(
                    metadata_path.read_text(encoding="utf-8"))
                audit.duration_seconds = float(
                    facts.get("duration_seconds") or 0.0)
                audit.source_type = (
                    "video" if facts.get("has_video") else "audio")
        except Exception as exc:
            logger.warning(f"تعذّر استكمال سطر التدقيق: {exc}")

    # ------------------------------------------------------------------
    def _make_emitter(self, progress_callback: Optional[ProgressFn],
                      cancel_token=None):
        from core.feature_gates import ProgressGate
        from core.job_state import STAGE_PROGRESS

        # Q11/Q12: التقدّم ثابت أثناء الإيقاف ولا يرجع للخلف عند
        # الاستئناف — بوابة واحدة لكل مراحل المهمة.
        gate = ProgressGate(progress_callback, cancel_token)

        def emit(stage: Stage, fraction: float, message: str) -> None:
            low, high = STAGE_PROGRESS[stage]
            pct = low + max(0.0, min(1.0, fraction)) * (high - low)
            gate.emit(pct, message)

        return emit

    def _require_transcription_model(self, allow_download: bool) -> None:
        """يسقط فورًا إن كان النموذج غائبًا أو ناقصًا — لا بعد الاستخراج.

        لا يُنزّل شيئًا: التنزيل يبقى في مرحلة التفريغ بتقدّمه ورسائله.
        هذا فحصٌ على القرص وحده، ثمنه أجزاء من الثانية.
        """
        engine = (self.config.whisper.engine or "faster-whisper").strip()
        if not engine.startswith("faster-whisper"):
            return                      # محرّك آخر: أوزان Whisper لا تعنيه
        name = self.config.whisper.model_size
        # فحصٌ **مبكّر لا بوّابة**: البوّابة تبقى ``ensure_available`` في
        # مرحلة التفريغ. ومدير نماذج مُحقَن (ADR-008) قد لا يعرض
        # ``is_available`` أصلًا — فلا يُسقَط عمل المستخدم على واجهة
        # ناقصة في مُحقَنٍ بديل، بل يمضي إلى البوّابة الحقيقية.
        available = getattr(self.model_manager, "is_available", None)
        if allow_download or available is None or available(name):
            return
        # يرفع ``ModelUnavailableError`` بنصٍّ عربيّ يفرّق بين «غير مثبّت»
        # و«مثبّت ناقص»، ويقول ما ينقص وأين.
        self.model_manager.ensure_available(name, allow_download=False)

    def _cleanup_temp(self, job_dir) -> None:
        if not job_dir:
            return
        temp = job_dir / "temp"
        if temp.exists():
            shutil.rmtree(temp, ignore_errors=True)

    # ------------------------------------------------------------------
    def _execute(self, job: JobManager, video_path: Path,
                 cancel_token: CancellationToken, emit,
                 allow_model_download: bool,
                 allow_audio_only: bool = False,
                 clip: Optional[ClipRange] = None,
                 transcript_only: bool = False) -> Path:
        job_dir = job.job_dir
        temp_dir = job_dir / "temp"
        images_dir = job_dir / "keyframes"
        from document.privacy import sanitized_output_stem

        output_docx = job_dir / (
            f"{fit_output_stem(job_dir, sanitized_output_stem(video_path.stem, anonymize=getattr(self.config.document, 'anonymize_names', False)))}.docx")

        # ---------- 1. التحقق ----------
        job.begin_stage(Stage.VALIDATION)
        emit(Stage.VALIDATION, 0.1,
             "التحقق من الملف الصوتي…" if allow_audio_only
             else "التحقق من ملف الفيديو…")
        self._validate_input(video_path, allow_audio_only)
        # نموذج التفريغ يُفحص **هنا**، قبل استخراج الصوت. كان يُفحص عند
        # بداية مرحلة التفريغ، فيقضي المستخدم دقائق في الاستخراج ثم يسقط
        # العمل على نموذجٍ كان غيابه معلومًا من الثانية الأولى.
        self._require_transcription_model(allow_model_download)
        cancel_token.raise_if_cancelled()
        job.complete_stage(Stage.VALIDATION)

        # ---------- 2. الميتاداتا ----------
        # قرار الصوت/الفيديو جزء من البصمة: إعادة التشغيل بالزر الآخر
        # لا ترث has_video من تشغيل سابق.
        metadata_fp = self._stage_fp(
            Stage.METADATA, video_path, clip,
            "audio" if allow_audio_only else "video")
        if (job.is_stage_complete(Stage.METADATA)
                and self._artifact_reusable(
                    job, "metadata", Stage.METADATA, video_path, clip,
                    metadata_fp, "audio" if allow_audio_only else "video",
                    emit=emit)):
            metadata = VideoMetadata(**job.load_artifact("metadata"))
            logger.info("تخطي الميتاداتا — ناتج صالح موجود.")
        else:
            job.begin_stage(Stage.METADATA)
            emit(Stage.METADATA, 0.3, "قراءة بيانات الفيديو…")
            facts = extract_video_facts(probe_raw(video_path),
                                        allow_audio_only=allow_audio_only)
            metadata = VideoMetadata(filename=video_path.name, path=video_path,
                                     **facts)
            job.save_artifact("metadata", "metadata.json",
                              metadata.model_dump_json(indent=2),
                              processing_fingerprint=metadata_fp)
            job.complete_stage(Stage.METADATA)
        cancel_token.raise_if_cancelled()
        self._audio_stream_index = getattr(
            metadata, "audio_stream_index", 0)
        if metadata.has_video:
            logger.info(
                f"الفيديو: {metadata.width}×{metadata.height} @ "
                f"{metadata.fps:.2f}fps, {metadata.duration_seconds:.1f}s, "
                f"دوران={metadata.rotation}°, صوت={metadata.has_audio}")
        else:
            logger.info(f"مصدر صوتي: {metadata.codec}, "
                        f"{metadata.duration_seconds:.1f}s, "
                        f"{metadata.audio_sample_rate or '?'}Hz")

        clip = clip or ClipRange()
        if clip.is_partial:
            end_label = ("النهاية" if clip.end_seconds is None
                         else seconds_to_display(clip.end_seconds))
            logger.info(f"نطاق جزئي: من {seconds_to_display(clip.start_seconds)}"
                        f" إلى {end_label}")

        # ---------- 3. الصوت + التفريغ ----------
        transcript = self._stage_transcription(
            job, video_path, metadata, temp_dir, cancel_token, emit,
            allow_model_download, clip)
        # ---------- 3ب. تمييز المتحدّثين (اختياري، لا يُفشل المهمّة) ----------
        transcript, speakers_fp = self._stage_speakers(
            job, transcript, video_path, temp_dir, cancel_token, emit,
            allow_model_download, clip)
        cancel_token.raise_if_cancelled()

        # ---------- وضع «تفريغ فقط»: نقف هنا ----------
        if transcript_only:
            self.last_notes = list(self._speaker_notes)
            emit(Stage.DOCUMENT, 0.5, "كتابة ملفات التفريغ…")
            from document.privacy import (
                sanitized_output_stem,
                scrub_transcript,
                scrub_value,
            )

            _anon = getattr(self.config.document, "anonymize_names", False)
            outputs = self._write_transcript_files(
                scrub_transcript(transcript, anonymize=_anon),
                job_dir / fit_output_stem(job_dir, sanitized_output_stem(
                    video_path.stem, anonymize=_anon)),
                scrub_value(humanize_title(video_path.stem),
                            detect_names=_anon),
                cancel_token=cancel_token)
            if not outputs:
                raise DocumentGenerationError(
                    "لا يوجد نص لتصديره — تحقّق من وجود كلام في المصدر.")
            for path in outputs:
                job.register_artifact(f"transcript_{path.suffix.lstrip('.')}",
                                      path)
            job.complete_stage(Stage.SCENE_DETECTION)
            job.complete_stage(Stage.KEYFRAMES)
            job.complete_stage(Stage.MATCHING)
            job.complete_stage(Stage.DOCUMENT)
            logger.info("ملفات التفريغ: "
                        + "، ".join(p.name for p in outputs))
            return outputs[0]

        # ---------- 4-6. المسار البصري — يُتخطّى كليًا لمصدر صوتي ----------
        if metadata.has_video:
            self._prepare_screen_crop(video_path, metadata)
            rotation_plan = resolve_rotation_plan(
                video_path, metadata.rotation,
                metadata.stored_width or metadata.width,
                metadata.stored_height or metadata.height,
                metadata.width, metadata.height, ffmpeg=self.ffmpeg,
                temp_dir=temp_dir)
            if metadata.rotation:
                logger.info(f"خطة الدوران: تصحيح {rotation_plan.correction}° "
                            f"({rotation_plan.reason})")

            scenes = self._stage_scenes(job, video_path, metadata,
                                        cancel_token, emit, rotation_plan,
                                        clip)
            keyframes = self._stage_keyframes(
                job, video_path, metadata, scenes, images_dir, cancel_token,
                emit, rotation_plan, clip)
        else:
            # لا مشاهد ولا لقطات في مصدر صوتي — نُعلّم المرحلتين مكتملتين
            # حتى يبقى التقدّم متّسقًا والاستئناف صحيحًا.
            keyframes = []
            emit(Stage.SCENE_DETECTION, 1.0, "مصدر صوتي — لا تحليل بصري.")
            job.complete_stage(Stage.SCENE_DETECTION)
            job.complete_stage(Stage.KEYFRAMES)

        # ---------- 7. خطة المستند ----------
        # الخطة تُعاد إن تغيّرت طريقة بنائها. بدون هذا الفحص، تشغيل
        # سابق بلا صياغة يترك خطة مكتملة، فيتخطّى الاستئناف مرحلة
        # البناء ولا تُستدعى الصياغة إطلاقًا رغم تفعيلها — والمستخدم
        # يرى مستندًا خامًا دون أي رسالة خطأ.
        expected = self._expected_plan_source()
        transcript_ref = job.state.artifacts.get("transcription")
        keyframes_ref = job.state.artifacts.get("keyframes")
        plan_fp = self._stage_fp(
            Stage.MATCHING, video_path, clip,
            transcript_ref.processing_fingerprint if transcript_ref else None,
            keyframes_ref.processing_fingerprint if keyframes_ref else None,
            expected,
            # يُضاف حين يُفعَّل وحده: بصمات المهامّ المحفوظة لا تتغيّر بالترقية.
            *([speakers_fp] if speakers_fp else []))
        reusable = (job.is_stage_complete(Stage.MATCHING)
                    and self._artifact_reusable(
                        job, "plan", Stage.MATCHING, video_path, clip,
                        plan_fp,
                        transcript_ref.processing_fingerprint
                        if transcript_ref else None,
                        keyframes_ref.processing_fingerprint
                        if keyframes_ref else None,
                        expected,
                        *([speakers_fp] if speakers_fp else []),
                        emit=emit))
        if reusable:
            stored = DocumentPlan(**job.load_artifact("plan"))
            failed_ai = any(
                str(w).startswith(("ai_raw_batches", "ai_unavailable"))
                for w in (stored.quality_warnings or []))
            if failed_ai:
                # خطة موسومة ``ai:`` لكن نصّها خام لأن النداءات فشلت: لا تُعاد
                # استعمالها، وإلا خرج الملف نفسه بلا تعديل كلما أُعيد التشغيل.
                logger.info("الخطة المحفوظة سقطت فيها الصياغة — إعادة البناء.")
                reusable = False
            elif self._plan_matches(stored.generated_by, expected):
                plan = stored
            else:
                logger.info(
                    f"تغيّرت طريقة بناء الوثيقة "
                    f"({stored.generated_by} ← {expected}) — إعادة البناء.")
                reusable = False
        if not reusable:
            job.begin_stage(Stage.MATCHING)
            from audio.diarization import with_speaker_prefixes

            # المستند يرى «طالب: …» عند بداية كل دور، فيعرف المخطّط والصياغة
            # أن السطر سؤالٌ لا شرح. الترجمات تقرأ حقل ``speaker`` نفسه.
            plan = self._build_plan(with_speaker_prefixes(transcript), keyframes, video_path,
                                    metadata, emit, images_dir=images_dir,
                                    cancel_token=cancel_token)
            from document.quality import assert_quality_gate, evaluate
            clip_start = clip.start_seconds or 0.0
            clip_end = clip.end_seconds or metadata.duration_seconds
            quality = evaluate(plan, keyframes,
                               segments=transcript.segments,
                               duration_seconds=max(0.0, clip_end - clip_start),
                               start_offset=clip_start,
                               transcript_gaps=(transcript.engine or {}).get("gaps"))
            # البوابة تفشل على الخلل البنيوي وحده. درجة قابلية القراءة
            # تُسجَّل وتُتابَع ولا تُفرَض بعد: المخرج الحالي ضعيف فيها
            # بحكم تصميمه، ففرض عتبة اليوم يُسقط كل مهمة عقابًا على عيب
            # لم يُصلَح. انظر ``document/quality.assert_quality_gate``.
            assert_quality_gate(quality)
            notes = (list(getattr(self, "_plan_notes", []) or [])
                     + list(getattr(self, "_speaker_notes", []) or []))
            #: يقرؤها العامل بعد الانتهاء فتصل المستخدم — كانت تمرّ شريط حالةٍ
            #: عابرًا ثم يُستبدل بـ«اكتملت»، فيخرج مستندٌ خام بلا أيّ تفسير.
            self.last_notes = list(notes) + list(quality.warnings)
            plan.quality_score = quality.overall
            plan.quality_warnings = list(quality.warnings) + notes
            # مدة المقطع المعالج قبل حفظ الخطة (مراجعة Q22): ضبطها
            # بعد الحفظ جعل إعادة البناء من plan.json تعيد مدة الملف.
            plan.processed_duration_seconds = max(
                0.0, min(clip_end, metadata.duration_seconds) - clip_start)
            job.save_artifact("plan", "plan.json", plan.model_dump_json(indent=2),
                              processing_fingerprint=plan_fp)
            quality_dict = quality.as_dict()
            if notes:
                quality_dict["warnings"] = list(quality_dict.get("warnings", [])) + notes
            job.save_artifact("quality", "quality.json",
                              json.dumps(quality_dict, ensure_ascii=False, indent=2),
                              processing_fingerprint=plan_fp)
            if quality.warnings or notes:
                logger.warning("بوابة الجودة: "
                               + " | ".join(list(quality.warnings) + notes))
                for note in notes:
                    emit(Stage.MATCHING, 0.99, "⚠ " + note.split(": ", 1)[-1][:160])
            if quality.overall is not None:
                readable = ", ".join(
                    f"{m.name}={m.value:.0f}%"
                    for m in quality.metrics if m.applicable)
                logger.info("قابلية القراءة: %.1f%%  (%s)",
                            quality.overall, readable)
            job.complete_stage(Stage.MATCHING)
        cancel_token.raise_if_cancelled()

        # خطة مستأنفة قديمة بلا مدة معالجة: تُستكمل هنا للغلاف.
        if not getattr(plan, "processed_duration_seconds", 0.0):
            _cs = clip.start_seconds or 0.0
            _ce = clip.end_seconds or metadata.duration_seconds
            plan.processed_duration_seconds = max(
                0.0, min(_ce, metadata.duration_seconds) - _cs)
        # ---------- 8. المستند ----------
        job.begin_stage(Stage.DOCUMENT)

        # الحزمة التعليمية قبل المستند: هي المسار الوحيد هنا الذي قد
        # يستغرق دقائق أو يكلّف مالًا، وتقديمها يجعل الإلغاء أثناءها
        # لا يُضيّع مستندًا مكتوبًا بالفعل.
        cancel_token.raise_if_cancelled()
        # حدّ التصدير الواحد: خطة/تفريغ/ميتاداتا منقّاة قبل الحزمة
        # والمستند والترجمات والصيغ — نموذج أعاد الاسم أو خطة محلية
        # خام لا تخرج كما هي ولو حُجبت اللقطة.
        from document.privacy import (
            gate_plan_figures,
            scrub_metadata,
            scrub_plan,
            scrub_transcript,
        )

        _anonymize = getattr(self.config.document, "anonymize_names", False)
        _withhold = getattr(self.config.document,
                            "withhold_sensitive_screens", False)
        plan = scrub_plan(plan, anonymize=_anonymize)
        plan, _dropped = gate_plan_figures(
            plan, job_dir, images_dir, anonymize=_anonymize,
            withhold=_withhold, manifest_required=bool(keyframes),
            show_screen_text=bool(getattr(
                self.config.document, "show_screen_text", False)))
        transcript = scrub_transcript(transcript, anonymize=_anonymize)
        metadata = scrub_metadata(metadata, anonymize=_anonymize)
        # بوابات Q1/Q6/Q9 الصارمة قبل أي تصيير أو حزمة: مخرج مخالف
        # (تغطية/عناوين مكررة/لقطة بلا تعليق/فجوة صامتة/اختراع صامت)
        # يُمنع هنا بسبب مسمّى، ولو جاءت الخطة مستأنفة من تشغيل سابق.
        from core.feature_gates import assert_plan_gate, has_meaningful_speech

        if metadata.has_video and not has_meaningful_speech(transcript):
            declaration = ("تنبيه: لا كلام مسموع في هذا المصدر — "
                           "المستند مبني على الشاشة وحدها.")
            if declaration not in (plan.abstract or ""):
                plan.abstract = (declaration + " "
                                 + (plan.abstract or "")).strip()
        _gate_start = clip.start_seconds or 0.0
        _gate_end = min(clip.end_seconds or metadata.duration_seconds,
                        metadata.duration_seconds)
        assert_plan_gate(
            plan, transcript, keyframes,
            duration_seconds=max(0.0, _gate_end - _gate_start),
            start_offset=_gate_start,
            has_video=bool(metadata.has_video),
            privacy_guarded=bool(_anonymize or _withhold),
            notes=(list(getattr(self, "last_notes", []) or [])
                   + list(plan.quality_warnings or [])))
        study_pack = self._build_study_pack(
            plan, transcript, keyframes, job, emit,
            cancel_token=cancel_token)

        cancel_token.raise_if_cancelled()
        emit(Stage.DOCUMENT, 0.5, "كتابة المستند…")
        output_docx = self._generate_document(
            plan, metadata, images_dir, output_docx)
        # ركيزة Word/PDF: الملف نفسه يحمل عناوين الخطة وخطواتها ونصها،
        # لا بنية سليمة بمحتوى فارغ (عطل PDF v1.30.32).
        from core.feature_gates import assert_document_gate

        assert_document_gate(output_docx, plan)
        # التجريد داخل _generate_document أعاد كتابة keyframes.json:
        # حدّث بصمة سجلّها وإلا أُعيدت اللقطات والخطة في كل استئناف.
        job.refresh_artifact_checksum("keyframes")
        plan_artifact = job.state.artifacts.get("plan")
        document_fp = self._stage_fp(
            Stage.DOCUMENT, video_path, clip,
            plan_artifact.processing_fingerprint if plan_artifact else None,
            self.config.document.subtitle_formats if self.config.document.export_subtitles else None)
        job.register_artifact("document", output_docx, document_fp)

        if output_docx.suffix.lower() == ".docx" and (
                not metadata.has_video
                and not _has_meaningful_speech(transcript)):
            # مصدر صوتي بلا كلام (نغمة ثانية واحدة، T-36 v1.30.27):
            # المستند الرئيسي يعلن «لا كلام في المصدر» وهو عقد مقصود،
            # لكن توليد منظومة الصيغ كاملة (PDF/HTML/PowerPoint/
            # إنفوجرافيك/SCORM…) من فراغ يوهم بمحتوى ويهدر وقتًا.
            # تُتخطى الصيغ والترجمات بتنبيه صريح يصل المستخدم، لا صمتًا.
            # الفيديو بلا كلام لا يدخل هنا: شاشته مصدر محتوى مشروع.
            self._note_output_failure(
                "output: لم يُكتشف كلام في الملف الصوتي — كُتب مستند "
                "يعلن ذلك فقط، ولم تُولَّد الصيغ الإضافية من فراغ. "
                "إن كان فيه كلام فعلًا، تحقق من مستوى الصوت وأعد المحاولة.")
            emit(Stage.DOCUMENT, 0.93, "لا كلام مكتشف — مستند إعلان فقط.")
        elif output_docx.suffix.lower() == ".docx":
            # Q13: بقايا صيغة عُطّلت في الإعدادات تُزال قبل الكتابة،
            # وبعدها بوابة حضور/غياب قبل إعلان الاكتمال.
            self._purge_disabled_outputs(output_docx)
            emit(Stage.DOCUMENT, 0.85, "كتابة ملفات الترجمة…")
            self._write_subtitles(transcript, output_docx, job,
                                  cancel_token=cancel_token)

            self._write_translations(
                transcript, output_docx, job, cancel_token=cancel_token,
                progress=lambda done, total, language: emit(
                    Stage.DOCUMENT,
                    0.86 + 0.06 * (done / max(1, total)),
                    f"ترجمة ملفات الترجمة إلى {language}… "
                    f"({done + 1}/{total})"))

            emit(Stage.DOCUMENT, 0.93, "تصيير الصيغ الإضافية…")
            self._write_exports(plan, metadata, images_dir, output_docx, job,
                                docx_path=output_docx, transcript=transcript,
                                source_media=video_path, study_pack=study_pack,
                                cancel_token=cancel_token)
            self._assert_output_formats(output_docx, transcript)
        else:
            # مستند رئيسي غير Word: لا ترجمات ولا صيغ إضافية بجوارها.
            emit(Stage.DOCUMENT, 0.93, "كُتب PDF…")

        job.complete_stage(Stage.DOCUMENT)
        return output_docx


    def _stage_transcription(self, job, video_path, metadata, temp_dir,
                             cancel_token, emit, allow_model_download,
                             clip: Optional[ClipRange] = None
                             ) -> TranscriptionResult:
        transcription_fp = self._stage_fp(Stage.TRANSCRIPTION, video_path, clip)
        clip = clip or ClipRange()
        if (job.is_stage_complete(Stage.TRANSCRIPTION)
                and self._artifact_reusable(
                    job, "transcription", Stage.TRANSCRIPTION, video_path,
                    clip, transcription_fp, emit=emit)):
            logger.info("تخطي التفريغ — ناتج صالح موجود.")
            cached = TranscriptionResult(
                **job.load_artifact("transcription"))
            # W32: كاش كلام حُفظ قبل التقاط الترجمة المدمجة (أو قبل
            # إصلاح دمج المتداخل المختلف) لا يحجب soft subs للأبد عند
            # إعادة التشغيل على مجلد المخرج نفسه. تُدمج الإشارات في
            # الكاش محليًا بلا إعادة تفريغ، والدمج عديم التكرار فلا
            # يتغير كاش سليم. إن أُضيف شيء أُبطلت الخطة/المستند وحدهما.
            from audio.embedded_subtitles import (
                extract_embedded_cues,
                merge_cues_into_speech,
            )

            _cues, _info = extract_embedded_cues(
                self.ffmpeg, video_path,
                getattr(self.config.whisper, "language", ""))
            if _cues:
                before = len(cached.segments)
                cached = merge_cues_into_speech(
                    cached, _cues, _info,
                    anonymize=bool(getattr(
                        self.config.document, "anonymize_names", False)),
                    clip_start=clip.start_seconds or 0.0,
                    clip_end=clip.end_seconds)
                if len(cached.segments) != before:
                    logger.info(
                        "دُمجت ترجمة مدمجة في تفريغ محفوظ بلا إعادة "
                        f"تفريغ: {len(cached.segments) - before} مقطعًا.")
                    job.save_artifact(
                        "transcription", "transcription.json",
                        cached.model_dump_json(indent=2),
                        processing_fingerprint=transcription_fp,
                        fingerprint_config=self._stage_config(
                            Stage.TRANSCRIPTION))
                    job.invalidate_from(Stage.MATCHING)
            return cached

        def _embedded_only(audio_reason: str, gaps=None):
            """تفريغ من الترجمة المدمجة وحدها إن وُجدت — H35."""
            from audio.embedded_subtitles import (
                cues_to_transcript,
                extract_embedded_cues,
            )

            cues, info = extract_embedded_cues(
                self.ffmpeg, video_path,
                getattr(self.config.whisper, "language", ""))
            if not cues:
                return None
            built = cues_to_transcript(
                cues, info, language=self.config.whisper.language,
                anonymize=bool(getattr(
                    self.config.document, "anonymize_names", False)),
                clip_start=clip.start_seconds or 0.0,
                clip_end=clip.end_seconds)
            if built is None:
                return None
            built.engine["audio_reason"] = audio_reason
            if gaps:
                built.engine["gaps"] = gaps
            logger.info(
                f"استُخرجت ترجمة مدمجة ({info.get('codec')}) "
                f"{len(built.segments)} مقطعًا بتوقيتاتها بدل إعلان "
                "لا كلام.")
            job.begin_stage(Stage.TRANSCRIPTION)
            job.save_artifact("transcription", "transcription.json",
                              built.model_dump_json(indent=2),
                              processing_fingerprint=transcription_fp,
                              fingerprint_config=self._stage_config(
                                  Stage.TRANSCRIPTION))
            job.complete_stage(Stage.AUDIO_EXTRACTION)
            job.complete_stage(Stage.TRANSCRIPTION)
            return built

        if not metadata.has_audio:
            embedded = _embedded_only("no_audio_stream")
            if embedded is not None:
                return embedded
            logger.warning("لا يوجد مسار صوتي — سيُنتَج مستند بالصور فقط.")
            transcript = TranscriptionResult(
                language=self.config.whisper.language,
                full_text_raw="", full_text_clean="", segments=[], words=[],
                engine={"name": "none", "reason": "no_audio_stream"})
            job.save_artifact("transcription", "transcription.json",
                              transcript.model_dump_json(indent=2),
                              processing_fingerprint=transcription_fp,
                              fingerprint_config=self._stage_config(
                                  Stage.TRANSCRIPTION))
            job.complete_stage(Stage.AUDIO_EXTRACTION)
            job.complete_stage(Stage.TRANSCRIPTION)
            return transcript

        # استخراج الصوت
        audio_path = temp_dir / "audio_16k.wav"
        audio_fp = self._stage_fp(Stage.AUDIO_EXTRACTION, video_path, clip)
        peak_db: Optional[float] = None
        normalize = getattr(self.config.application, "normalize_audio", True)
        if not (job.is_stage_complete(Stage.AUDIO_EXTRACTION)
                and self._artifact_reusable(
                    job, "audio", Stage.AUDIO_EXTRACTION, video_path, clip,
                    audio_fp, emit=emit)
                and audio_path.exists()):
            job.begin_stage(Stage.AUDIO_EXTRACTION)
            denoise = self.config.application.denoise_audio
            emit(Stage.AUDIO_EXTRACTION, 0.2,
                 "استخراج المسار الصوتي وتنظيفه…" if denoise
                 else "استخراج المسار الصوتي…")
            self.ffmpeg.extract_audio(
                video_path, audio_path,
                start_seconds=clip.start_seconds,
                end_seconds=clip.end_seconds,
                denoise=denoise, normalize=normalize,
                audio_index=getattr(metadata, "audio_stream_index", 0))
            audio_fp = self._stage_fp(Stage.AUDIO_EXTRACTION, video_path, clip)
            job.register_artifact("audio", audio_path, audio_fp)
            job.complete_stage(Stage.AUDIO_EXTRACTION)
        cancel_token.raise_if_cancelled()
        # القياس على المقطع المحدد والمسار المختار، وفي كل تشغيل:
        # كان على الملف كله، وكان يُتجاوز عند الاستئناف بناتج محفوظ
        # فيُشغَّل Whisper على صمت.
        peak_db = self._report_audio_level(
            video_path, normalize,
            audio_index=getattr(metadata, "audio_stream_index", 0),
            clip=clip)
        silent_db = getattr(self.ffmpeg, "SILENT_PEAK_DBFS", None)
        if (peak_db is not None and silent_db is not None
                and peak_db < silent_db):
            # مسار صوتيّ صامت: Whisper لن يجد كلامًا، وتشغيله يكلّف نصف
            # دقيقة إلى دقائق. التفريغ الفارغ بفجوة «صمت» واحدة يقول للبوابة
            # إن المستند من الشاشة عمدًا لا لأن الكلام ضاع.
            full = metadata.duration_seconds
            end = clip.end_seconds if clip.end_seconds is not None else full
            span = max(0.0, min(end, full) - clip.start_seconds)
            embedded = _embedded_only(
                "silent_audio",
                gaps=[{"start": round(clip.start_seconds, 1),
                       "end": round(clip.start_seconds + span, 1),
                       "level_dbfs": round(peak_db, 1),
                       "reason": "silent"}])
            if embedded is not None:
                return embedded
            job.begin_stage(Stage.TRANSCRIPTION)
            transcript = TranscriptionResult(
                language=self.config.whisper.language,
                full_text_raw="", full_text_clean="", segments=[], words=[],
                engine={"name": "none", "reason": "silent_audio",
                        "gaps": [{"start": round(clip.start_seconds, 1),
                                  "end": round(clip.start_seconds + span, 1),
                                  "level_dbfs": round(peak_db, 1),
                                  "reason": "silent"}]})
            job.save_artifact("transcription", "transcription.json",
                              transcript.model_dump_json(indent=2),
                              processing_fingerprint=transcription_fp,
                              fingerprint_config=self._stage_config(
                                  Stage.TRANSCRIPTION))
            job.complete_stage(Stage.TRANSCRIPTION)
            return transcript

        # النموذج
        job.begin_stage(Stage.TRANSCRIPTION)
        self._autofill_screen_glossary(video_path, metadata, emit)
        emit(Stage.TRANSCRIPTION, 0.02, "تجهيز نموذج التفريغ…")
        # الإذن يُمرَّر إلى المحرّك أيضًا، لا إلى مدير النماذج وحده:
        # هو الحاجز الذي يمنع التنزيل فعليًا داخل faster-whisper.
        self.transcriber.allow_download = allow_model_download

        engine_label = getattr(getattr(self.transcriber, "info", None),
                               "name", "faster-whisper")
        # أوزان Whisper تخصّ محرّك Whisper وحده. كان هذا الفحص يُنفَّذ
        # بلا شرط، فأيّ محرّك آخر — أو محرّك مُحقَن في اختبار — يسقط
        # بـ ``ModelUnavailableError`` يطالب بـ 1.7GB لا يستعملها.
        # الشرط على المحرّك لا على الإعداد: ``engine_label`` هو ما يعمل
        # فعلًا، بينما ``config.engine`` قد يكون قديمًا بعد حقن محرّك.
        if engine_label.startswith("faster-whisper"):
            self.model_manager.ensure_available(
                self.config.whisper.model_size,
                allow_download=allow_model_download,
                progress_callback=lambda m: emit(Stage.TRANSCRIPTION, 0.03, m))
        logger.info(f"محرّك التفريغ: {engine_label} · "
                    f"النموذج {self.config.whisper.model_size}")

        # ── الاستئناف داخل التفريغ ────────────────────────────────────
        # المرحلة تستغرق 85٪ من زمن التشغيل — أربع ساعات ونصف على
        # محاضرة ثلاث ساعات. وكان الاستئناف على مستوى المرحلة وحدها:
        # انقطاعٌ في الساعة الرابعة يبدأ من الصفر.
        full = metadata.duration_seconds
        end = clip.end_seconds if clip.end_seconds is not None else full
        audio_seconds = max(0.0, min(end, full) - clip.start_seconds)

        resume = self._load_checkpoint(
            job, transcription_fp,
            legacy_fingerprint=self._stage_fp(
                Stage.TRANSCRIPTION, video_path, clip, legacy=True))
        transcribe_from = audio_path
        if resume is not None:
            emit(Stage.TRANSCRIPTION, 0.04,
                 f"استئناف التفريغ من {seconds_to_display(resume.resume_at)}…")
            logger.info(
                f"استئناف تفريغ محفوظ: {len(resume.segments)} مقطعًا حتى "
                f"{seconds_to_display(resume.resume_at)}.")
            # قصٌّ دقيق عند حدّ المقطع: ملف PCM، فـ``-ss`` عليه ليس
            # بحثًا تقريبيًّا إلى إطار مفتاحي. لا تكرار ولا سقوط.
            transcribe_from = temp_dir / "audio_resume.wav"
            # بلا تطبيع: ``audio_path`` مطبَّع أصلًا، وتطبيعه ثانيةً
            # يجعل الجزء المستأنَف بمستوى مختلف عن أوّل الملفّ —
            # فيتغيّر سلوك VAD عند حدّ الاستئناف بالضبط.
            self.ffmpeg.extract_audio(audio_path, transcribe_from,
                                      start_seconds=resume.resume_at,
                                      normalize=False)

        transcript = self._transcribe_with_fallback(
            transcribe_from, cancel_token, emit, engine_label,
            checkpoint=self._checkpoint_writer(
                job, transcription_fp, audio_seconds),
            resume=resume)
        # الصوت المستخرج يبدأ من الصفر؛ توقيتات المستند يجب أن تبقى
        # مطلقة بزمن المصدر الأصلي وإلا تعذّر الرجوع إلى الفيديو.
        transcript = _shift_transcript(transcript, clip.start_seconds)
        from audio.embedded_subtitles import (
            extract_embedded_cues,
            merge_cues_into_speech,
        )

        _cues, _info = extract_embedded_cues(
            self.ffmpeg, video_path,
            getattr(self.config.whisper, "language", ""))
        if _cues:
            transcript = merge_cues_into_speech(
                transcript, _cues, _info,
                anonymize=bool(getattr(
                    self.config.document, "anonymize_names", False)),
                clip_start=clip.start_seconds or 0.0,
                clip_end=clip.end_seconds)
        job.save_artifact("transcription", "transcription.json",
                          transcript.model_dump_json(indent=2),
                          processing_fingerprint=transcription_fp,
                          fingerprint_config=self._stage_config(
                              Stage.TRANSCRIPTION))
        # اكتمل، فلا معنى لبقاء نقطة الحفظ: وجودها بعد النجاح يعني
        # استئنافًا من منتصف عملٍ تامّ عند إعادة تشغيل لاحقة.
        self._checkpoint_path(job).unlink(missing_ok=True)
        job.complete_stage(Stage.TRANSCRIPTION)
        return transcript

    # ------------------------------------------------------------------
    @staticmethod
    def _checkpoint_path(job) -> Path:
        return job.job_dir / "transcription.partial.json"

    def _load_checkpoint(self, job, fingerprint: str,
                         legacy_fingerprint: Optional[str] = None
                         ) -> Optional[TranscriptionCheckpoint]:
        """نقطة حفظٍ صالحة، أو ``None``.

        ثلاثة أسباب للرفض، وكلّها تُسجَّل ولا يفشل بها التشغيل — نقطة
        الحفظ تسريعٌ لا شرطُ صحّة:

        * المحرّك لا يستأنف (``supports_resume``).
        * البصمة مختلفة: تغيّر الإعداد أو المصدر، فالمقاطع المحفوظة
          نتاج إعدادٍ آخر ولا يجوز خلطها بمقاطع الإعداد الجديد.
        * الملف تالف أو مقطوع — وهو ما يحدث بالضبط عند الانقطاع الذي
          وُجدت له نقطة الحفظ.
        """
        if not getattr(self.transcriber, "supports_resume", False):
            return None
        path = self._checkpoint_path(job)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            checkpoint = TranscriptionCheckpoint(**data)
        except Exception as exc:                            # noqa: BLE001
            logger.info(f"نقطة حفظ التفريغ غير صالحة ({exc}) — تُتجاهَل.")
            path.unlink(missing_ok=True)
            return None

        if checkpoint.processing_fingerprint != fingerprint:
            if (legacy_fingerprint
                    and checkpoint.processing_fingerprint
                    == legacy_fingerprint):
                # بصمة ما قبل الإصلاح: تُقبل مرة واحدة وتُرحَّل في
                # الملف نفسه فلا يتكرر القبول القديم.
                checkpoint.processing_fingerprint = fingerprint
                try:
                    atomic_write_text(
                        path, checkpoint.model_dump_json())
                except Exception:  # noqa: BLE001
                    pass
                logger.info(
                    "قُبلت نقطة حفظ التفريغ ببصمتها القديمة مرة واحدة "
                    "ورُحّلت البصمة.")
            else:
                logger.info(
                    "أُعيد التفريغ من البداية لأن إعدادات التفريغ أو "
                    "مدخلاته تغيّرت — نقطة الحفظ المحفوظة لم تعد "
                    "مطابقة وتُتجاهَل.")
                path.unlink(missing_ok=True)
                return None
        import math

        if (not math.isfinite(checkpoint.resume_at)
                or checkpoint.resume_at <= 0
                or not checkpoint.segments
                or (checkpoint.audio_seconds > 0
                    and checkpoint.resume_at > checkpoint.audio_seconds)):
            # قيم فاسدة (NaN/أبعد من مدة الصوت) تُتجاهل ويبدأ نظيفًا،
            # لا تُسقط المهمة عند قصّ الاستئناف.
            logger.info("نقطة حفظ التفريغ بقيم غير صالحة — تُتجاهَل.")
            path.unlink(missing_ok=True)
            return None
        # Q11/Q12: استئناف من الموضع بلا تكرار مقاطع ولا حدّ كاذب —
        # نقطة مخالفة تُرفض بسبب مسمّى ويبدأ التفريغ نظيفًا بدل
        # محتوى/خصم مضاعف صامت.
        from core.feature_gates import checkpoint_violations

        violations = checkpoint_violations(checkpoint)
        if violations:
            logger.info("نقطة حفظ التفريغ مرفوضة: " + "؛ ".join(violations))
            path.unlink(missing_ok=True)
            return None
        return checkpoint

    def _checkpoint_writer(self, job, fingerprint: str, audio_seconds: float):
        """يُعيد دالّةً تكتب نقطة الحفظ، أو ``None`` إن كان المحرّك لا يستأنف.

        ``None`` صريحة لا دالّة فارغة: كتابة نقاطٍ لا يقرؤها أحد تُوهم
        المستخدم بأمانٍ لا وجود له.
        """
        if not getattr(self.transcriber, "supports_resume", False):
            return None

        path = self._checkpoint_path(job)
        last_resume = [0.0]

        def write(segments, words, resume_at: float) -> None:
            # Q11/Q12: موضع الاستئناف لا يرجع للخلف أبدًا — كتابة
            # متراجعة تعني إعادة تفريغ/خصم ما أُنجز.
            if resume_at < last_resume[0]:
                logger.debug(
                    f"نقطة حفظ متراجعة ({resume_at} < {last_resume[0]}) "
                    "— تُتجاهَل.")
                return
            last_resume[0] = resume_at
            checkpoint = TranscriptionCheckpoint(
                processing_fingerprint=fingerprint,
                audio_seconds=audio_seconds,
                resume_at=resume_at,
                segments=segments,
                words=words,
            )
            try:
                atomic_write_text(path, checkpoint.model_dump_json())
            except Exception as exc:                        # noqa: BLE001
                # قرصٌ ممتلئ أو مجلّد مقفل لا يجوز أن يُسقط تفريغًا
                # جاريًا منذ ساعات — أسوأ ما يحدث فقدان الاستئناف.
                logger.debug(f"تعذّرت كتابة نقطة حفظ التفريغ: {exc}")

        return write

    def _transcribe_with_fallback(self, audio_path, cancel_token, emit,
                                  engine_label: str, checkpoint=None,
                                  resume=None):
        """يفرّغ بالمحرّك المختار، ويسقط إلى الافتراضي إن فشل **أثناء التنفيذ**.

        فحص ``is_available`` يغطي وجود الحزم فقط. المحرّك الاختياري قد
        ينجح في الفحص ثم يفشل عند تحميل أوزانه — نموذج مقيّد الوصول على
        HuggingFace، أو ذاكرة غير كافية، أو انقطاع تنزيل. كانت النتيجة
        فشل المهمة كلها بعد دقائق من العمل، وقد نجحت مراحلها السابقة.

        هذا هو بالضبط نمط العطل الذي أُصلح في السقوط من CUDA إلى المعالج
        (يغطي التحميل **والتنفيذ**)، وفي إعادة الصياغة (فشلها لا يُفشل
        المهمة). المحرّك الاختياري يتبع القاعدة نفسها الآن.
        """
        progress = lambda f, m: emit(Stage.TRANSCRIPTION, f, m)  # noqa: E731
        # الوسيطان يُمرَّران **فقط** لمن أعلن أنه يستأنف. محرّك قديم أو
        # مُحقَن في اختبار يبقى بتوقيعه الثلاثي ولا ينكسر — وهو ما
        # انكسر فعلًا عند أول تمرير غير مشروط.
        extra = {}
        if getattr(self.transcriber, "supports_resume", False):
            extra = {"checkpoint": checkpoint, "resume": resume}
        try:
            return self.transcriber.transcribe(audio_path, cancel_token,
                                               progress, **extra)
        except PipelineCancelledError:
            raise
        except Exception as exc:
            if engine_label == "faster-whisper":
                raise      # الافتراضي نفسه فشل: لا بديل نسقط إليه

            logger.warning(
                f"فشل محرّك «{engine_label}» أثناء التنفيذ ({exc}) — "
                "المتابعة بمحرّك Whisper الافتراضي.")
            emit(Stage.TRANSCRIPTION, 0.02,
                 f"تعذّر محرّك {engine_label} — المتابعة بـ Whisper")

            from audio.engines.registry import build_engine

            fallback = build_engine("faster-whisper",
                                    config=self.config.whisper)
            fallback.allow_download = self.transcriber.allow_download
            self.transcriber = fallback
            # بلا نقطة حفظ ولا استئناف هنا عن قصد: هذا المسار لا يُبلَغ
            # إلا من محرّك لا يستأنف، فـ``resume`` صفرٌ حتمًا و
            # ``audio_path`` الصوت كاملًا. تمريرُ نقطة حفظ لمحرّكٍ بديل
            # بدأ من الصفر يكتب تقدّمًا لا يطابق ما على القرص.
            return fallback.transcribe(audio_path, cancel_token, progress)


