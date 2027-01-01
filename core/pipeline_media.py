"""مراحل الوسائط في خط المعالجة: التحقّق، ومصطلحات الشاشة، والمشاهد، واللقطات، وOCR.

منقولة من ``core/pipeline.py`` كما هي (مزيج يرثه ``VideoToDocPipeline``) —
الملف تجاوز 1300 سطر يجمع كل مرحلة. لا تغيير في السلوك.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any, List, Optional

from config.schemas import (
    REDACTION_ALGORITHM_VERSION,
    KeyframeMetadata,
)
from config.settings import ClipRange
from core.exceptions import (
    InsufficientDiskSpaceError,
    MediaValidationError,
)
from core.job_state import Stage
from utils.cancellation import CancellationToken
from utils.heartbeat import heartbeat_action
from utils.logger import logger
from video.keyframe_selector import KEYFRAME_SELECTION_ALGORITHM
from video.scene_detector import Scene

#: أدنى مساحة حرّة قبل البدء — منقولة مع ``_validate_input``.
_MIN_FREE_BYTES = 2 * 1024 ** 3


#: حدّ مسار ويندوز الكلاسيكي MAX_PATH=260 وحدة UTF-16؛ نعمل بهامش
#: أمان لأن أعمق مخرج ليس المستند نفسه بل لواحقه ومجلداته الفرعية
#: (``.chapters.txt`` و``<stem>_files/<صورة>`` ومؤقّتات ذرّية).
WINDOWS_PATH_BUDGET = 240
#: ما يُحجز بعد جذع الاسم لأطول لاحقة/تفرّع معروف.
OUTPUT_PATH_RESERVE = 36
#: أدنى جذع مخرج مقبول (٣ أحرف + ذيل بصمة ٩): الأرضية القديمة ٢٤
#: كانت تكسر الميزانية صامتًا عند قاعدة عميقة بدل تقصير الجذع.
MIN_OUTPUT_STEM_UNITS = 12
#: أدنى اسم مجلد مهمة (البصمة ٢٠ حرفًا هي الهوية): الأرضية
#: القديمة ١٦ كانت تكسر الميزانية صامتًا عند قاعدة عميقة.
MIN_JOB_NAME_CHARS = 4
#: حدّ ويندوز الفعلي القابل للاستعمال، وأعمق لاحقة حقيقية لمستند
#: قائم (``.infographic.html`` ١٧، ``_files/<صورة>`` نحو ٢٤):
#: إعادة بناء مستند قائم باسمه تُفحص بهذا لا بميزانية الأمان ٢٤٠،
#: فلا تُكسر إعادة بناء صالحة على ويندوز (مثبتة باختبار T-17).
WINDOWS_MAX_PATH = 259
EXISTING_OUTPUT_RESERVE = 24


def path_units(text: str) -> int:
    """طول النص بوحدات UTF-16 كما يحسبه ويندوز في MAX_PATH."""
    return len(str(text).encode("utf-16-le")) // 2


def safe_output_stem(stem: str, max_bytes: int = 180,
                     max_chars: int | None = None) -> str:
    """اسم مستند لا يكسر حدّ مكوّن المسار (255 بايت) ولا ويندوز.

    مجلد المهمة يُقصّ إلى 80 حرفًا، لكن اسم المستند كان يُبنى من
    ``video_path.stem`` بلا قصّ: اسم مصدر عربي قرب الحدّ (الحرف
    بايتان) يكسر الحفظ في آخر مرحلة بعد معالجة كاملة. القصّ بالبايت
    لا بالحرف، وبذيل بصمة قصير حتى لا يتصادم اسمان قصّا للبادئة
    نفسها. الأسماء العادية تُعاد كما هي.

    ``max_chars`` سقف إضافي بوحدات UTF-16 يفرضه طول المسار الكلي
    (D-198 حيًّا 2026-12-26: اسم Teams طويل ~150 حرفًا + مجلد مهمة
    80 + قاعدة إخراج عادية تجاوز 260 فسقط الحفظ رغم قصّ البايتات
    إلى 180 — البايت سقف مكوّن، والمسار الكلي سقف آخر مستقل).
    """
    encoded = stem.encode("utf-8")
    if len(encoded) <= max_bytes and (
            max_chars is None or path_units(stem) <= max_chars):
        return stem
    digest = hashlib.sha1(encoded).hexdigest()
    suffix = "-" + digest[:8]
    if max_chars is not None and max_chars <= len(suffix):
        # ميزانية أضيق من ذيل البصمة نفسه: بصمة خالصة بطول
        # الميزانية تبقى مميِّزة ولا تتجاوز السقف أبدًا.
        return digest[:max(1, max_chars)]
    budget = max_bytes - len(suffix.encode("utf-8"))
    trimmed = encoded[:budget].decode("utf-8", errors="ignore").rstrip(" .-_")
    if max_chars is not None:
        char_budget = max(1, max_chars - len(suffix))
        while trimmed and path_units(trimmed) > char_budget:
            trimmed = trimmed[:-1].rstrip(" .-_")
    return (trimmed or "مستند") + suffix


def fit_output_stem(job_dir: Path, stem: str) -> str:
    """جذع مخرج يُبقي أعمق مسار معروف داخل ميزانية ويندوز.

    يُحسب من طول مجلد المهمة الفعلي لا من ثابت: قاعدة إخراج عميقة
    أو مجلد مهمة طويل يقصّان الجذع أكثر، واسم Teams الطويل يُختصر
    تلقائيًا بذيل بصمة بدل أن يفشل الحفظ ويطلب إعادة تسمية يدوية.
    """
    budget = (WINDOWS_PATH_BUDGET - path_units(str(job_dir))
              - 1 - OUTPUT_PATH_RESERVE)
    return safe_output_stem(stem, max_chars=max(MIN_OUTPUT_STEM_UNITS, budget))


def validate_output_path(job_dir: Path, stem: str | None = None,
                         *, existing: bool = False,
                         reserve: int | None = None) -> None:
    """فحص عمق مبكر قبل المعالجة (مراجعة D-198، D-92).

    قاعدة إخراج عميقة جدًّا لا ينقذها أي تقصير (بصمة مجلد المهمة
    ٢٠ حرفًا + أدنى جذع + حجز أعمق لاحقة): كانت تفشل عند الحفظ
    بعد معالجة كاملة. الآن توقف قبل البدء برسالة صريحة قابلة
    للتنفيذ. ``stem`` فعلي يُفحص كما هو لا بأدنى جذع؛ و``existing``
    (مستند قائم يُعاد بناؤه باسمه، ملحوظة ب) يُفحص بحدّ ويندوز
    الفعلي وأعمق لاحقة حقيقية لا بميزانية أمان الأسماء الجديدة،
    فإن تجاوز الحدّ الفعلي أوقف مبكرًا بالرسالة نفسها.
    """
    stem_units = (path_units(stem) if stem is not None
                  else MIN_OUTPUT_STEM_UNITS)
    if reserve is None:
        reserve = (EXISTING_OUTPUT_RESERVE if existing
                   else OUTPUT_PATH_RESERVE)
    limit = WINDOWS_MAX_PATH if existing else WINDOWS_PATH_BUDGET
    deepest = path_units(str(job_dir)) + 1 + stem_units + reserve
    if deepest > limit:
        raise MediaValidationError(
            "مسار مجلد الإخراج طويل جدًّا لحفظ المخرجات بأمان على "
            "ويندوز — اختر مجلد إخراج أقرب للجذر (مثل "
            "C:\\MaeenOutput) ثم أعد المحاولة. لم تبدأ المعالجة "
            "ولم يُفقد شيء.")


class MediaStagesMixin:
    # يملكها الصنف المضيف؛ تُعلَن هنا لفحص الأنواع (تعليقات أنواع بلا قيم، لا أثر لها وقت التشغيل).
    _stage_fp: Any
    _artifact_reusable: Any
    config: Any
    ffmpeg: Any
    keyframe_selector: Any
    output_base_dir: Any
    scene_detector: Any

    def _autofill_screen_glossary(self, video_path: Path, metadata,
                                  emit) -> None:
        """يملأ «مصطلحات المادة» من نصّ الشاشة قبل التفريغ — إن كانت فارغة.

        الترتيب هو كل الفكرة: نصّ الشاشة كان يُستخرج في مرحلة اللقطات،
        أي **بعد** التفريغ بمرحلتين — فيُعرَض في المستند ولا ينفع الدقّة
        التي كان يستطيع رفعها. والمسح هنا أربعةَ عشر إطارًا فقط، ثوانٍ
        أمام ساعات التفريغ.

        ولا يُلمس ما كتبه المستخدم بيده: اختياره يفوز دائمًا.

        **ما يملؤه هذا المسح ليس «ما كتبه المستخدم».** الإعداد مشترك بين
        الملفّات: ``core/batch`` يبني ``pipeline`` واحدًا للدفعة كلها
        (ليُبقي الأوزان في الذاكرة)، وواجهة البرنامج تمرّر كائن الإعداد
        نفسه. فكان أوّل ملفّ يملأ الخانة، ثمّ يراها كلّ ملفّ بعده غير
        فارغة فيتخطّى مسحَ شاشته — وتُحقَن مصطلحاتُ الفيديو الأوّل في
        تفريغ البقيّة. دفعةٌ من عشرين محاضرة تُفرَّغ تسعَ عشرةَ منها
        بقاموس محاضرةٍ أخرى، وهذا أسوأ من بلا قاموس: الـ``hotwords``
        تميل بالنموذج نحو كلمات ليست في الصوت.

        فما مسحناه نحن يُستبدَل بمسح الملفّ الحالي؛ وما كتبه المستخدم
        وحده هو الذي يفوز.
        """
        settings = self.config.whisper
        if not getattr(settings, "auto_screen_glossary", True):
            return
        current = (settings.glossary or "").strip()
        if current and current != getattr(self, "_autofilled_glossary", None):
            return
        if not metadata.has_video or metadata.duration_seconds <= 0:
            return
        try:
            from video.screen_terms import as_glossary, scan_video

            emit(Stage.TRANSCRIPTION, 0.01,
                 "مسح مصطلحات الشاشة قبل التفريغ…")
            terms = scan_video(video_path, self.ffmpeg,
                               metadata.duration_seconds)
            cap = int(getattr(settings, "max_screen_terms", 0) or 0)
            if cap > 0:
                terms = terms[:cap]
            glossary = as_glossary(terms)
            self._screen_terms = list(terms)
            subject = getattr(self, "_subject_glossary", "") or ""
            if glossary and subject:
                # 1.26.0: مصطلحات الشاشة تُضاف إلى قاموس المادة ولا تحلّ محلّه.
                from core.glossary_store import merge

                glossary = merge(subject, glossary)
            if glossary:
                settings.glossary = glossary
                self._autofilled_glossary = glossary
                # لا تُطبع المصطلحات نفسها: قد تحمل أسماء من الشاشة.
                logger.info(f"مصطلحات من الشاشة: {len(terms)} مصطلحًا")
        except Exception as exc:
            # اقتراحٌ مساعد لا شرط تشغيل — فشلُه لا يمسّ التفريغ.
            logger.warning(f"تعذّر مسح مصطلحات الشاشة: {exc}")

    def _prepare_screen_crop(self, video_path: Path, metadata) -> None:
        """يستنتج صندوق قصّ زينة الشاشة ويحقنه في منتقي اللقطات.

        يقع قبل كشف المشاهد فيسري على كل إطار يُقرأ بعده — بما فيه
        إطارات المقارنة. وفشلُه لا يُفشل شيئًا: لقطةٌ بشريطٍ زائد أهون
        من مهمّة ساقطة.
        """
        frames_config = self.config.frames
        if not getattr(frames_config, "crop_screen_chrome", True):
            return
        try:
            from video.screen_crop import detect_from_video, manual_box

            top = float(getattr(frames_config, "crop_top_ratio", 0.0) or 0.0)
            bottom = float(getattr(frames_config, "crop_bottom_ratio", 0.0) or 0.0)
            if top > 0 or bottom > 0:
                # اليدويّ يُلغي الاستنتاج: من ضبط النسب يعرف شاشته.
                box = manual_box(metadata.height or 0, top, bottom)
                logger.info(f"قصّ يدويّ لزينة الشاشة: {box.describe()}")
            else:
                box = detect_from_video(video_path,
                                        metadata.duration_seconds, self.ffmpeg)
            self.keyframe_selector.crop_box = box
        except Exception as exc:
            logger.warning(f"تعذّر كشف زينة الشاشة: {exc}")

    def _report_audio_level(self, media_path: Path, normalized: bool,
                            audio_index: int = 0,
                            clip=None
                            ) -> Optional[float]:
        """يقيس مستوى الصوت ويقول للمستخدم إن كان هادئًا — تشخيص لا قرار.

        القرار (التطبيع) يقع دائمًا. وهذا السطر يجيب على السؤال الذي
        كان بلا جواب: «لماذا خرج تفريغي ناقصًا؟» — سطرٌ في السجلّ يقول
        إن المصدر أهدأ من اللازم أنفع من تخمين المستخدم.

        يعيد الذروة المقيسة (أو ``None``) ليعرف التفريغ أن المسار صامت.
        """
        try:
            levels = self.ffmpeg.audio_levels(
                media_path, audio_index=audio_index,
                start_seconds=(clip.start_seconds if clip else 0.0),
                end_seconds=(clip.end_seconds if clip else None))
        except Exception as exc:
            logger.debug(f"تعذّر قياس مستوى الصوت: {exc}")
            return None
        if not levels or "peak_db" not in levels:
            logger.debug("قياس مستوى الصوت لم يُرجع قيمًا.")
            return None
        peak = levels["peak_db"]
        mean = levels.get("mean_db")
        detail = f"ذروة {peak:.1f} dBFS" + (
            f" · متوسّط {mean:.1f} dBFS" if mean is not None else "")
        silent = getattr(self.ffmpeg, "SILENT_PEAK_DBFS", None)
        if silent is not None and peak < silent:
            logger.warning(
                f"المسار الصوتي صامت ({detail}): لا كلام لتفريغه.")
        elif peak < self.ffmpeg.QUIET_PEAK_DBFS:
            logger.warning(
                f"المصدر هادئ ({detail}). "
                + ("أُطبّق توحيد المستوى قبل التفريغ."
                   if normalized else
                   "توحيد المستوى معطَّل — متوقَّعٌ ضياع مقاطع من التفريغ."))
        else:
            logger.info(f"مستوى الصوت: {detail}")
        return float(peak)

    # ------------------------------------------------------------------
    def _validate_input(self, video_path: Path,
                        allow_audio_only: bool = False) -> None:
        if not video_path.exists():
            raise MediaValidationError(
                f"الملف غير موجود: {video_path} — تأكد من المسار أو "
                "اختر الملف من جديد.")
        if video_path.is_dir():
            raise MediaValidationError(
                "المختار مجلد لا ملف فيديو — اختر ملفًا واحدًا، أو "
                "استخدم معالجة المجلد للدفعات.")
        if video_path.stat().st_size == 0:
            raise MediaValidationError(
                "الملف فارغ (0 بايت) — لم يكتمل نسخه أو تصديره على "
                "الأرجح؛ انسخه من جديد ثم حاول مجددًا.")

        # D-271: امتداد غير مدعوم يُرفض هنا قبل أي فك ترميز، لا
        # يُترك للمحتوى — ‎.xyz‎ نصي أسقط البرنامج كاملًا عند البدء
        # بلا رسالة (T-51 حيًا)، والواجهة ترفضه عند الاختيار أصلًا؛
        # هذا دفاع لمن وصل الـpipeline من مسار آخر. الرسالة تسمّي
        # الصيغ المدعومة بحسب نوع المصدر.
        from core.batch import source_selection_error

        selection_error = source_selection_error(
            video_path, audio_only=allow_audio_only)
        if selection_error is not None:
            raise MediaValidationError(selection_error)
        if len(video_path.stem.encode("utf-8")) > 180:
            # لا طلب إعادة تسمية يدوية (D-198): اسم مخرج مختصر
            # تلقائيًا بميزانية المسار الكلي في fit_output_stem.
            logger.info(
                "اسم الملف طويل؛ سيُختصر اسم المستند الناتج تلقائيًا "
                "ليبقى مسار الحفظ داخل حدّ ويندوز.")

        # فحص فك الترميز فعليًا قبل بدء العمل (المواصفة §22: "Invalid video
        # → Fail before pipeline"). ``validate_readable`` كانت مكتوبة ولا
        # تُستدعى، فملف يقرأ ffprobe رأسه ويعجز عن فك إطاراته كان يمرّ
        # حتى مرحلة الصور ثم يفشل بعد دقائق من التفريغ.
        try:
            self.ffmpeg.validate_readable(video_path,
                                          expect_video=not allow_audio_only)
        except MediaValidationError:
            raise
        except Exception as exc:
            # كان يُبتلع تحذيرًا ويُكمل العمل ليفشل لاحقًا برسالة
            # ffprobe إنجليزية بلا حلّ. الفشل هنا مبكرًا وبالعربية.
            logger.warning(f"فشل التحقق المسبق من فك الترميز: {exc}")
            if isinstance(exc, FileNotFoundError):
                raise MediaValidationError(
                    "تعذّر العثور على ffmpeg اللازم لفحص الملف — أعد "
                    "تثبيت البرنامج أو شغّل أداة الفحص (doctor) ثم "
                    "حاول مجددًا.") from exc
            if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
                raise MediaValidationError(
                    "انتهت مهلة فحص الملف قبل فكّ أول إطار — الملف "
                    "قد يكون تالفًا أو على قرص شبكة بطيء. انسخه إلى "
                    "قرص محلي أو حوّله إلى MP4 (H.264) ثم حاول "
                    "مجددًا.") from exc
            raise MediaValidationError(
                "تعذّر التحقق من قابلية فك ترميز الملف — حوّله إلى "
                "MP4 (H.264) ثم حاول مجددًا.") from exc

        free = shutil.disk_usage(_nearest_existing(self.output_base_dir)).free
        if free < _MIN_FREE_BYTES:
            raise InsufficientDiskSpaceError(
                f"المساحة الحرة غير كافية: {free / 1024**3:.1f}GB "
                f"(المطلوب {_MIN_FREE_BYTES / 1024**3:.0f}GB على الأقل) — "
                "حرّر مساحة على قرص الإخراج أو اختر مجلد إخراج على قرص آخر.")

    def _stage_scenes(self, job, video_path, metadata, cancel_token, emit,
                      rotation_plan, clip: Optional[ClipRange] = None
                      ) -> List[Scene]:
        scenes_fp = self._stage_fp(Stage.SCENE_DETECTION, video_path, clip)
        if (job.is_stage_complete(Stage.SCENE_DETECTION)
                and self._artifact_reusable(
                    job, "scenes", Stage.SCENE_DETECTION, video_path, clip,
                    scenes_fp, emit=emit)):
            raw = job.load_artifact("scenes")
            return [Scene(**s) for s in raw["scenes"]]

        job.begin_stage(Stage.SCENE_DETECTION)
        emit(Stage.SCENE_DETECTION, 0.05, "تحليل المشاهد…")
        clip = clip or ClipRange()
        scenes = self.scene_detector.detect(
            video_path, cancel_token,
            lambda pct, msg: emit(Stage.SCENE_DETECTION, pct / 100.0, msg),
            fps_hint=metadata.fps,
            duration_hint=metadata.duration_seconds,
            rotation_plan=rotation_plan,
            start_seconds=clip.start_seconds,
            end_seconds=clip.end_seconds)
        job.save_artifact("scenes", "scenes.json", json.dumps(
            {"schema_version": "1.3",
             "scenes": [s.__dict__ for s in scenes]},
            ensure_ascii=False, indent=2),
            processing_fingerprint=scenes_fp)
        job.complete_stage(Stage.SCENE_DETECTION)
        cancel_token.raise_if_cancelled()
        logger.info(f"اكتُشف {len(scenes)} مشهد.")
        return scenes

    def _stale_empty_keyframes(self, job) -> bool:
        """مخرج لقطات فارغ محفوظ لا يحمل ختم نسخة الاختيار الحالية؟

        الفارغ وحده موضع الشك: منطق اختيار أقدم قد رفض كل المشاهد
        (W38: شرائح مربعة بسيطة)، وبصمة المرحلة لا تتغير بتغيّر
        المنطق وحده فلا يكفي فحصها. غير الفارغ يُعاد استعماله كما
        هو فلا يُمسّ خط الأساس الشغال، وفارغ مختوم بالنسخة
        الحالية فارغ حقيقي (بلا محتوى) فلا حلقة إعادة استخراج.
        """
        try:
            raw = job.load_artifact("keyframes")
        except Exception:  # noqa: BLE001 — بيان تالف يُعاد استخراجه
            logger.warning(
                "بيان اللقطات المحفوظ غير مقروء — إعادة الاستخراج.")
            return True
        if not isinstance(raw, dict) \
                or not isinstance(raw.get("keyframes"), list):
            logger.warning(
                "بيان اللقطات المحفوظ تالف البنية — إعادة الاستخراج.")
            return True
        if raw["keyframes"]:
            return False
        if raw.get("selection_algorithm") == KEYFRAME_SELECTION_ALGORITHM:
            return False
        logger.warning(
            "لقطات محفوظة فارغة بلا ختم نسخة الاختيار الحالية — "
            "إعادة الاستخراج بدل إعادة استعمال صفر قديم.")
        return True

    def _stage_keyframes(self, job, video_path, metadata, scenes, images_dir,
                         cancel_token, emit, rotation_plan, clip: Optional[ClipRange] = None
                         ) -> List[KeyframeMetadata]:
        scenes_ref = job.state.artifacts.get("scenes")
        scenes_artifact_fp = scenes_ref.processing_fingerprint if scenes_ref else None
        keyframes_fp = self._stage_fp(Stage.KEYFRAMES, video_path, clip, scenes_artifact_fp)
        reusable = (job.is_stage_complete(Stage.KEYFRAMES)
                    and self._artifact_reusable(
                        job, "keyframes", Stage.KEYFRAMES, video_path, clip,
                        keyframes_fp, scenes_artifact_fp, emit=emit))
        if reusable and self._stale_empty_keyframes(job):
            # خطة/مستند بُنيا على صفر لقطات لا يُعاد استعمالهما ولو
            # لم تتغير بصمة المرحلة: إسقاط ما بعد اللقطات معها.
            job.invalidate_from(Stage.KEYFRAMES)
            reusable = False
        if reusable:
            raw = job.load_artifact("keyframes")
            keyframes = [KeyframeMetadata(**k) for k in raw["keyframes"]]
            # البايتات لا الأعلام: لقطة بُدّلت بالأصل بعد الفحص بنفس
            # الاسم كانت تعود redacted=True. بصمة غير مطابقة/مكرّرة/
            # رابط رمزي = إعادة استخراج، لا استئناف.
            from document.privacy import safe_image_path

            names = [Path(k.filename).name for k in keyframes]
            bytes_ok = len(names) == len(set(names))
            if bytes_ok:
                for kf in keyframes:
                    if getattr(kf, "purged_unproven", False):
                        # حُذفت fail-closed (D-258) وغيابها مقصود مختوم.
                        # إعادة استخراجها وهي غير مفحوصة وOCR غائب
                        # حلقة لا تنتهي: تُستخرج وتُحذف وتُبطل الخطة
                        # في كل تشغيل. أما إن صار OCR متاحًا الآن فإعادة
                        # الاستخراج وحدها تعيد إمكان فحصها فتُطلب.
                        if not kf.privacy_scanned \
                                and self._privacy_scan_required():
                            from video.ocr import is_available
                            if is_available():
                                bytes_ok = False
                                break
                        continue
                    path = safe_image_path(images_dir, kf.filename)
                    if path is None:
                        bytes_ok = False
                        break
                    if kf.checksum:
                        digest = hashlib.sha256(
                            path.read_bytes()).hexdigest()
                        if not digest.startswith(kf.checksum.lower()):
                            bytes_ok = False
                            break
                    elif kf.privacy_scanned or kf.redacted:
                        # ادّعاء فحص بلا بصمة لا يُصدَّق عند الاستئناف.
                        kf.privacy_scanned = False
                        kf.redacted = False
            if not bytes_ok:
                logger.warning(
                    "لقطات محفوظة لا تطابق بصماتها — إعادة الاستخراج "
                    "بدل استئناف بايتات لم تُفحص.")
                job.invalidate_from(Stage.KEYFRAMES)
            elif all((images_dir / k.filename).exists()
                     or getattr(k, "purged_unproven", False)
                     for k in keyframes):
                # مهمّة مستأنفة من قبل 1.19.1 (أو بلا Tesseract حينها): لقطاتها
                # لم تُفحص. تُفحص الآن بدل أن يُعاد استعمالها كما هي.
                anonymize = getattr(self.config.document,
                                    "anonymize_names", False)
                # ختم خوارزمية أقدم/غائب = لم تُفحص بحرّاس اليوم ولو
                # قالت أعلامها عكس ذلك: تُعاد قراءتها وتمويهها في
                # مكانها (ما بقي ظاهرًا من تسرب أمس يلتقطه اليوم).
                unscanned = [k for k in keyframes
                             if not getattr(k, "purged_unproven", False)
                             and (not k.privacy_scanned
                             or k.redaction_algorithm
                             != REDACTION_ALGORITHM_VERSION
                             or (anonymize and not k.redacted))]
                if unscanned and (self._privacy_scan_required()
                                  or self._screen_text_needed()):
                    self._run_ocr(unscanned, images_dir, cancel_token, emit)
                    if any(k.privacy_scanned for k in unscanned):
                        job.save_artifact("keyframes", "keyframes.json", json.dumps(
                            {"schema_version": "1.3",
                             # إعادة فحص لا إعادة اختيار: الختم
                             # الأصلي يبقى كما هو بلا ادّعاء جديد.
                             "selection_algorithm":
                                 raw.get("selection_algorithm"),
                             "keyframes": [k.model_dump() for k in keyframes]},
                            ensure_ascii=False, indent=2),
                            processing_fingerprint=keyframes_fp)
                        # البصمة لم تتغيّر فالخطة المحفوظة تبدو صالحة — وهي
                        # بُنيت من لقطاتٍ لم تُفحص. تُعاد من بعد اللقطات.
                        job.invalidate_from(Stage.MATCHING)
                return keyframes
            logger.warning("صور مفقودة — إعادة الاستخراج.")

        job.begin_stage(Stage.KEYFRAMES)
        emit(Stage.KEYFRAMES, 0.2, "استخراج الصور الرئيسية…")
        keyframes = self.keyframe_selector.extract(
            video_path, scenes, images_dir, cancel_token,
            fps_hint=metadata.fps, rotation_plan=rotation_plan,
            ffmpeg=self.ffmpeg, temp_dir=job.job_dir / "temp",
            progress_callback=lambda f, m: emit(Stage.KEYFRAMES, f * 0.85, m))

        # الصور تُقرأ محليًا دائمًا متى احتاجها مسارٌ ما: الإخفاء يحتاج
        # OCR ليجد الأسماء، والصياغة (سحابية أو محلية) تحتاج نص الشاشة
        # لأن الصورة نفسها لا تخرج أبدًا. كان الإخفاء حبيس
        # ``enable_ocr`` (المعطّل افتراضيًّا)، أي أن ``anonymize_names``
        # المفعّل افتراضيًّا لم يكن يموّه شيئًا.
        #
        # ولا يكفي ذلك: فحص الخصوصية (شاشات الدخول، أرقام الهوية، الأسماء)
        # وعدٌ للمستند المحلي أيضًا. رُصد في مراجعة 1.19.0: مستندٌ محلي بلا
        # OCR يُدخل شاشة الدخول رغم ``withhold_sensitive_screens``.
        if (self.config.frames.enable_ocr or self._screen_text_needed()
                or self._privacy_scan_required()):
            self._run_ocr(keyframes, images_dir, cancel_token, emit)

        job.save_artifact("keyframes", "keyframes.json", json.dumps(
            {"schema_version": "1.3",
             "selection_algorithm": KEYFRAME_SELECTION_ALGORITHM,
             "keyframes": [k.model_dump() for k in keyframes]},
            ensure_ascii=False, indent=2),
            processing_fingerprint=keyframes_fp)
        job.complete_stage(Stage.KEYFRAMES)
        cancel_token.raise_if_cancelled()
        return keyframes

    def _privacy_scan_required(self) -> bool:
        """هل وعد الإعداد بحماية لا تتحقّق إلا بقراءة اللقطة؟

        ``OCR`` هنا دوران: إثراء المستند (اختياري، ``enable_ocr``) وفحص
        الخصوصية (إلزامي متى فُعّل الحجب أو الإخفاء). كانا مربوطين، فإطفاء
        الأوّل أطفأ الثاني بصمت.
        """
        document = self.config.document
        return bool(getattr(document, "withhold_sensitive_screens", False)
                    or getattr(document, "anonymize_names", False))

    def _screen_text_needed(self) -> bool:
        """هل يحتاج مسارٌ مفعَّل نصَّ الشاشة المقروء محليًا بـOCR؟

        الصياغة والحزمة التعليمية تعملان بالنص وحده (الصور لا تخرج)،
        فبلا قراءة محلية تفقد الشاشةُ صوتَها في المستند — ولو عطّل
        المستخدم الإخفاء والحجب و``enable_ocr`` معًا.
        """
        rewrite = self.config.rewrite
        study = getattr(self.config, "study", None)
        # إظهار نص الشاشة في المستند يحتاج قراءته أصلًا (مراجعة Q22):
        # بلا هذا كان تفعيل المفتاح وحده يخرج بصمت بلا نص.
        return bool(getattr(rewrite, "enabled", False)
                    or getattr(study, "enabled", False)
                    or getattr(self.config.document,
                               "show_screen_text", False))

    @staticmethod
    def _guard_faces(kf, path: Path, words, text,
                     boxes_out: list | None = None) -> tuple:
        """Q-1: شبكة اجتماع تُحجب كلّها، ووجه واحد يُطمس ويبقى المحتوى.

        يعيد ``(نجاح الطمس، عدد الوجوه المطموسة)``. الحجب عبر
        ``kf.sensitive`` فيسري على المستند والسحابة وكل صيغة ببوابات
        قائمة، لا بمسار جديد قد تنساه صيغة.
        """
        from video.faces import (
            FACES,
            MEETING_GRID,
            detect_faces,
            expand_face_boxes,
            expand_initials_boxes,
            is_meeting_grid_faces,
            meeting_grid_evidence,
        )

        evidence = meeting_grid_evidence(words, str(text))
        faces = detect_faces(path)
        if faces is None:
            # غير معروف != لا وجوه (نفس حكم screenguide/privacy.py):
            # لقطة لم تُفحص للوجوه تُحجب عن كل المخرجات fail-closed،
            # ولا تُقدَّم كأنها صفر وجه. إن غاب نموذج YuNet من الحزمة
            # فهذا يكشفه فورًا بدل تسريب صامت — الإصلاح عندها تضمين
            # النموذج، لا إعادة فتح الباب.
            if FACES not in kf.sensitive:
                kf.sensitive = list(kf.sensitive) + [FACES]
            logger.warning(
                f"كاشف الوجوه غير متاح — حُجبت اللقطة {path.name} "
                "عن المخرجات حتى يُفحص وجهها")
            return False, 0
        image_width = 0
        try:
            from PIL import Image
            with Image.open(path) as _img:
                image_width = _img.width
        except Exception:                           # noqa: BLE001
            image_width = int(getattr(kf, "width", 0) or 0)
        # وجه + اسم بطاقة مقصوص = بطاقة مشارك: تُحجب (طمس الوجه وحده
        # يترك الاسم، تسرب image3). أما وجه أفاتار + أحرف منفردة بلا
        # دليل شبكة (حاسبة Seven في T-15: CE/EN مع أفاتار) فحجب
        # اللقطة كلها إيجابية كاذبة: تُطمس الأحرف بصناديقها مع الوجه
        # وتبقى اللقطة؛ أحرف بلا صندوق هندسي لا تُطمس فتُحجب.
        initials_boxes = evidence.get("initials_boxes") or []
        # وجه بحجم بطاقة مشارك (≥4٪ من العرض) مع أحرف = بطاقة تُحجب؛
        # أفاتار صغير مع أحرف واجهة يُطمس معها وتبقى اللقطة (Seven).
        large_face = bool(faces) and (
            not image_width
            or any(f["width"] >= 0.04 * image_width for f in faces))
        unlocatable_initials = bool(faces) and (
            evidence["truncated"] >= 1
            or evidence["large_tile_initials"] >= 1
            or (large_face and evidence["tile_initials"] >= 1)
            or (evidence["tile_initials"] >= 1 and not initials_boxes))
        if (evidence["grid"] or unlocatable_initials
                or is_meeting_grid_faces(faces, image_width)):
            if MEETING_GRID not in kf.sensitive:
                kf.sensitive = list(kf.sensitive) + [MEETING_GRID]
            logger.info(
                f"لقطة شبكة اجتماع حُجبت عن المخرجات: {path.name} "
                f"(دليل نصّي {evidence}، وجوه {len(faces) if faces else 0})")
            return True, 0
        if faces:
            from video.redact import blur_boxes

            try:
                boxes = expand_face_boxes(faces) + \
                    expand_initials_boxes(initials_boxes)
                if blur_boxes(path, boxes):
                    if boxes_out is not None:
                        boxes_out.extend(boxes)
                    return True, len(faces)
            except Exception as exc:                    # noqa: BLE001
                logger.warning(f"تعذّر طمس وجه في {path.name}: {exc}")
            if FACES not in kf.sensitive:
                kf.sensitive = list(kf.sensitive) + [FACES]
            return False, 0
        return True, 0

    @heartbeat_action('ocr')
    def _run_ocr(self, keyframes: List[KeyframeMetadata], images_dir: Path,
                cancel_token: CancellationToken, emit) -> None:
        """يستخرج نص الشاشة لكل لقطة (ADR جديد: OCR اختياري بـ Tesseract،
        انظر video/ocr.py). إثراء لمحتوى المستند لا مرحلة حرجة — غياب
        Tesseract أو فشل صورة بعينها لا يوقف المعالجة، فقط يترك
        ``ocr_text`` فارغًا.
        """
        from video.ocr import is_available

        if not keyframes:
            return
        if not is_available():
            # كل لقطة تبقى ``privacy_scanned=False``، فيُنذر بها عند بناء المستند
            # (``_withhold_sensitive``) بدل أن يُفترض أنها فُحصت.
            logger.warning(
                "Tesseract غير مثبَّت — لم تُفحص اللقطات: لا كشف لشاشات الدخول "
                "ولا طمس للأسماء وأرقام الهوية. شغّل tools/doctor.py للتثبيت.")
            return

        total = len(keyframes)
        hidden = other = 0
        unread: List[str] = []
        unblurred: List[str] = []
        inconclusive: List[str] = []
        # قراءات OCR على بايتات لم يغيّرها طمس: بوابة التمويه تفحصها
        # بالكاشف نفسه بدل إعادة OCR على البايتات عينها (CI ‏#140).
        final_readings: dict = {}
        for index, kf in enumerate(keyframes):
            cancel_token.raise_if_cancelled()
            emit(Stage.KEYFRAMES, 0.85 + 0.15 * (index / total),
                f"استخراج نص الشاشة… ({index + 1}/{total})")
            path = images_dir / kf.filename
            # العلامات تُرفع بعد النجاح لا قبله (1.20.0): كانت ``privacy_scanned``
            # تُضبط قبل القراءة، و``redacted`` بعد طمسٍ فشل، فتُعدّ اللقطة آمنة.
            kf.privacy_scanned = kf.redacted = kf.redaction_failed = False
            kf.ocr_inconclusive = False
            kf.redaction_algorithm = ""
            if getattr(self.config.document, "anonymize_names", False):
                from video.ocr import extract_text_and_words
                from video.redact import blur_boxes, redact_keyframe
                from video.sensitive import (
                    classify_screen,
                    find_sensitive_boxes,
                    scrub_screen_text,
                )

                result = extract_text_and_words(path)
                if getattr(result, "failed", False):
                    unread.append(kf.filename)
                    continue
                text, words = result
                kf.privacy_scanned = True
                if not words and not str(text).strip():
                    # نجاحٌ لم يُقرأ فيه شيء: لا دليل على أن الصورة نظيفة.
                    kf.ocr_inconclusive = True
                    inconclusive.append(kf.filename)
                # التصنيف قبل الطمس: «Password» و«Sign in» قد تُحذف من النصّ.
                kf.sensitive = classify_screen(_privacy_text(text, words))
                blur_ok = True
                blurred_boxes: list = []
                try:
                    kf.ocr_text, names = redact_keyframe(
                        path, words, text, strict=True,
                        boxes_out=blurred_boxes)
                except Exception:                     # noqa: BLE001 - سُجّل في redact
                    from video.redact import find_name_boxes, scrub_text
                    names = find_name_boxes(words)[1]
                    kf.ocr_text = scrub_text(text, names)
                    blur_ok = False
                boxes, counts, tokens = find_sensitive_boxes(words)
                from video.sensitive import find_qr_boxes
                qr_boxes = find_qr_boxes(path)
                if qr_boxes:
                    boxes = boxes + qr_boxes
                    counts["qr"] = len(qr_boxes)
                if boxes:
                    try:
                        blur_boxes(path, boxes)
                        blurred_boxes.extend(boxes)
                    except Exception as exc:          # noqa: BLE001
                        logger.warning(f"تعذّر طمس {path.name}: {exc}")
                        blur_ok = False
                    kf.ocr_text = scrub_screen_text(kf.ocr_text, tokens)
                face_ok, face_count = self._guard_faces(
                    kf, path, words, text, boxes_out=blurred_boxes)
                blur_ok = blur_ok and face_ok
                # P0: جدول طلاب/شهادة تعذّر التأكد من تغطية أسمائه
                # كاملة يُحجب كلّه — منطقة التمويه وحدها لا تكفي
                # دليلًا إن لم تُثبّت حدودها (fail-closed).
                from video.redact import STUDENT_NAMES, student_table_guard
                guard = student_table_guard(words)
                if guard["withhold"]:
                    if STUDENT_NAMES not in kf.sensitive:
                        kf.sensitive = list(kf.sensitive) + [STUDENT_NAMES]
                    blur_ok = False
                    logger.warning(
                        f"لقطة أسماء طلاب حُجبت كلّها عن المخرجات: "
                        f"{path.name} ({guard['reason']})")
                kf.redactions = dict(counts)
                if face_count:
                    kf.redactions["face"] = face_count
                if names:
                    kf.redactions["name"] = len(names)
                kf.redacted = blur_ok
                kf.redaction_failed = not blur_ok
                if not blur_ok:
                    unblurred.append(kf.filename)
                if names or boxes:
                    hidden += len(names)
                    other += sum(counts.values())
                    try:
                        kf.checksum = hashlib.sha256(
                            path.read_bytes()).hexdigest()[:16]
                    except OSError:
                        pass
                # الطمس إزالي فقط (تعبئة صلبة): ما بقي مقروءًا في
                # اللقطة النهائية هو كلمات القراءة الأولى غير المغطاة
                # كليًا بصندوق طمس. البوابة تفحص تلك الكلمات بالكاشف
                # نفسه بدل إعادة OCR على كل لقطة (طبقة البكسل تطمس
                # زوايا الشريط دائمًا فتتغير البايتات ولو لا اسم —
                # إعادة القراءة ضاعفت عدّ OCR في CI ‏PR #140).
                # كلمة فاتها الطمس تبقى في الفحص فتُمسك، وكلمة غُطّيت
                # جزئيًا تبقى fail-closed. فشل طمس = لا قراءة معروفة.
                if blur_ok:
                    try:
                        final_digest = hashlib.sha256(
                            path.read_bytes()).hexdigest()[:16]
                        remaining = [
                            w for w in words
                            if not _fully_covered(w, blurred_boxes)]
                        final_readings[kf.filename] = (
                            final_digest, "", remaining)
                    except OSError:
                        pass
            else:
                from video.ocr import extract_text_and_words
                from video.sensitive import classify_screen

                result = extract_text_and_words(path)
                if getattr(result, "failed", False):
                    unread.append(kf.filename)
                    continue
                text, words = result
                kf.privacy_scanned = True
                if not words and not str(text).strip():
                    # نجاحٌ لم يُقرأ فيه شيء: لا دليل على أن الصورة نظيفة.
                    kf.ocr_inconclusive = True
                    inconclusive.append(kf.filename)
                kf.ocr_text = str(text)
                kf.sensitive = classify_screen(_privacy_text(text, words))
                # حجب الشاشات الحساسة وحده (بلا إخفاء أسماء) يشمل شبكة
                # الاجتماع والوجوه أيضًا — Q-1 لا يرتبط بإخفاء الأسماء.
                if getattr(self.config.document,
                           "withhold_sensitive_screens", True):
                    self._guard_faces(kf, path, words, text)
                    from video.redact import (
                        STUDENT_NAMES,
                        student_table_guard,
                    )
                    guard = student_table_guard(words)
                    if guard["withhold"] \
                            and STUDENT_NAMES not in kf.sensitive:
                        kf.sensitive = list(kf.sensitive) + [STUDENT_NAMES]
                        logger.warning(
                            f"لقطة أسماء طلاب حُجبت كلّها عن المخرجات: "
                            f"{path.name} ({guard['reason']})")
        if unread:
            logger.warning(
                f"تعذّرت قراءة {len(unread)} لقطة (مهلة/خطأ Tesseract) — تُعامل "
                "«غير مفحوصة»: لا تُرسل إلى مزوّد سحابي: " + "، ".join(unread[:8]))
        if inconclusive:
            logger.warning(
                f"{len(inconclusive)} لقطة قُرئت بلا أي كلمة — فحصٌ غير حاسم: لا "
                "تُرسل إلى مزوّد سحابي متى فُعّلت الحماية: " + "، ".join(inconclusive[:8]))
        if unblurred:
            logger.warning(
                f"فشل طمس {len(unblurred)} لقطة — تُحجب عن السحابة والمستند: "
                + "، ".join(unblurred[:8]))
        if hidden:
            logger.info(f"إخفاء الأسماء: مُوِّه {hidden} اسمًا/بريدًا في اللقطات "
                        "وحُذف من نصّ الشاشة.")
        if other:
            logger.info(f"الطمس: {other} منطقة (أرقام هوية بصفوفها، روابط، مسارات).")
        for kf in keyframes:
            if kf.privacy_scanned:
                try:
                    kf.checksum = hashlib.sha256(
                        (images_dir / kf.filename).read_bytes()
                    ).hexdigest()[:16]
                    # الختم مع البصمة بعد اكتمال الفحص والطمس: إثبات
                    # أن بايتات اليوم مرّت بحرّاس هذه النسخة بالذات.
                    kf.redaction_algorithm = REDACTION_ALGORITHM_VERSION
                except OSError:
                    kf.privacy_scanned = False
                    kf.redacted = False
                    kf.redaction_algorithm = ""
        # بوابة التمويه الصلبة (2026-12-28): تنقية ocr_text بالكاشف
        # نفسه قبل حفظه بمجلد العميل (B1 «سات»)، ثم فحص OCR أخير
        # على بايتات كل لقطة خارجة بعد تمويهها — تسريب يُصلح
        # بإعادة تمويه أقوى وتحقق أو تُحجب لقطته وحدها (D-476).
        # البوابة على
        # وعد إخفاء الأسماء؛ إطفاؤه صراحةً اختيار المستخدم إظهارها.
        from video.masking_gate import sanitize_ocr_text

        for kf in keyframes:
            if kf.ocr_text:
                kf.ocr_text = sanitize_ocr_text(kf.ocr_text)
        org_accepts = bool(getattr(getattr(self.config, "rewrite", None),
                                   "send_unredacted_images", False))
        if (getattr(self.config.document, "anonymize_names", False)
                and not org_accepts):
            from video.masking_gate import verify_final_frames

            exit_bound = [kf for kf in keyframes
                          if kf.privacy_scanned and not kf.sensitive
                          and not kf.redaction_failed
                          and not kf.ocr_inconclusive]
            checked = verify_final_frames(
                exit_bound, images_dir,
                cancel_check=cancel_token.raise_if_cancelled,
                known_readings=final_readings)
            blocked_kinds = {id(kf): kinds
                             for kf, kinds in checked.blocked}
            for kf in checked.withheld:
                # D-476: المحجوبة وحدها fail-closed بسبب مسمى؛
                # باقي المخرج يمر ولا تسقط المعالجة كلها.
                kinds = blocked_kinds.get(id(kf), ("ocr_failed",))
                tag = ("masking_gate_unreadable"
                       if kinds == ("ocr_failed",)
                       else "masking_gate")
                if tag not in kf.sensitive:
                    kf.sensitive = list(kf.sensitive) + [tag]
                kf.redaction_failed = True
                logger.warning(
                    "بوابة التمويه: حُجبت %s وحدها عن المخرج (%s) "
                    "ومرّ باقي المعالجة.", kf.filename,
                    ", ".join(kinds))
            if checked.repaired:
                logger.warning(
                    "بوابة التمويه: أُعيد تمويه %d لقطة أقوى "
                    "وأُعيد التحقق منها فنظفت: %s",
                    len(checked.repaired),
                    "، ".join(kf.filename
                              for kf in checked.repaired))
            if checked:
                logger.info(
                    f"بوابة التمويه: فُحصت {checked} لقطة نهائية "
                    f"بعد التمويه؛ محجوبة وحدها {len(checked.withheld)}"
                    f" ومصلحة بإعادة تمويه {len(checked.repaired)}.")
        if not self.config.frames.enable_ocr:
            # D-234 (T-60 على v1.30.29): مفتاح OCR مطفأً كان بلا أثر
            # — القراءة تجري لفحص الخصوصية/الصياغة فيبقى نصّها
            # محفوظًا في keyframes/plan وHTML كأنه مفعّل. الفحص
            # الداخلي يبقى (تمويه/حجب لا يسقطان بإطفاء الإثراء)،
            # لكن النص المقروء لا يُحفظ ولا يخرج: OCR مطفأ = صفر
            # ocr_text في كل مخرج، ولا تعليق/عنوان مشتق منه.
            for kf in keyframes:
                kf.ocr_text = ""
        logins = [k for k in keyframes if "login" in k.sensitive]
        if logins:
            logger.info("شاشات دخول: " + "، ".join(
                f"{k.image_id}@{int(k.timestamp) // 60}:{int(k.timestamp) % 60:02d}"
                for k in logins))
        grids = [k for k in keyframes
                 if "meeting_grid" in k.sensitive or "faces" in k.sensitive]
        if grids:
            logger.info("لقطات شبكة اجتماع/وجوه محجوبة: " + "، ".join(
                f"{k.image_id}@{int(k.timestamp) // 60}:{int(k.timestamp) % 60:02d}"
                for k in grids))


def _fully_covered(word, boxes) -> bool:
    """كلمة غطّاها صندوق طمس كليًا (بهامش الطمس) فلم تعد مقروءة.

    التغطية الجزئية لا تُستبعد: بقية الكلمة قد تُقرأ، فتبقى في
    فحص بوابة التمويه fail-closed.
    """
    try:
        left, top = float(word["left"]), float(word["top"])
        right = left + float(word["width"])
        bottom = top + float(word["height"])
    except (KeyError, TypeError, ValueError):
        return False
    for box in boxes or []:
        try:
            margin = 12.0
            if (float(box["left"]) - margin <= left
                    and float(box["top"]) - margin <= top
                    and right <= float(box["left"])
                    + float(box["width"]) + margin
                    and bottom <= float(box["top"])
                    + float(box["height"]) + margin):
                return True
        except (KeyError, TypeError, ValueError):
            continue
    return False


def _privacy_text(text: str, words) -> str:
    """نصّ فحص الخصوصية: الموثوق **وكل كلمة قُرئت** ولو بثقة منخفضة.

    1.20.1: ``text`` يُسقط الأسطر الضعيفة الثقة (هو ما يُطبع في المستند)،
    فسطر «Password» باهت كان يسقط فلا تُكشف شاشة الدخول. للعرض نريد الدقّة،
    وللحماية نريد الشمول: كشفٌ زائد يحجب صورة، وكشفٌ ناقص يسرّب حسابًا.
    """
    extra = " ".join(str(w.get("text", "")) for w in (words or []))
    return f"{text}\n{extra}" if extra else str(text)


def _nearest_existing(path: Path) -> Path:
    """أقرب مجلد موجود في مسار الإخراج — فيُفحص قرص الإخراج نفسه (1.22.3).

    مجلد إخراج جديد على ``D:`` كان يُفحص بدلًا منه مجلد المنزل على ``C:``.
    """
    current = Path(path)
    try:
        current = current.expanduser().absolute()
    except (OSError, RuntimeError):
        return Path.home()
    for candidate in (current, *current.parents):
        try:
            if candidate.exists():
                return candidate
        except OSError:
            continue
    return Path.home()
