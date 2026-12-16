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
    KeyframeMetadata,
)
from config.settings import ClipRange
from core.exceptions import (
    InsufficientDiskSpaceError,
    MediaValidationError,
)
from core.job_state import Stage
from utils.cancellation import CancellationToken
from utils.logger import logger
from video.scene_detector import Scene

#: أدنى مساحة حرّة قبل البدء — منقولة مع ``_validate_input``.
_MIN_FREE_BYTES = 2 * 1024 ** 3


class MediaStagesMixin:
    # يملكها الصنف المضيف؛ تُعلَن هنا لفحص الأنواع (تعليقات أنواع بلا قيم، لا أثر لها وقت التشغيل).
    _stage_fp: Any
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
                logger.info(
                    f"مصطلحات من الشاشة ({len(terms)}): {glossary[:160]}")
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

    def _report_audio_level(self, media_path: Path, normalized: bool
                            ) -> Optional[float]:
        """يقيس مستوى الصوت ويقول للمستخدم إن كان هادئًا — تشخيص لا قرار.

        القرار (التطبيع) يقع دائمًا. وهذا السطر يجيب على السؤال الذي
        كان بلا جواب: «لماذا خرج تفريغي ناقصًا؟» — سطرٌ في السجلّ يقول
        إن المصدر أهدأ من اللازم أنفع من تخمين المستخدم.

        يعيد الذروة المقيسة (أو ``None``) ليعرف التفريغ أن المسار صامت.
        """
        try:
            levels = self.ffmpeg.audio_levels(media_path)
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
                f"المسار الصوتي صامت ({detail}): لا كلام لتفريغه. "
                "يُبنى المستند من الشاشة وحدها.")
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
            raise MediaValidationError(f"الملف غير موجود: {video_path}")
        if video_path.stat().st_size == 0:
            raise MediaValidationError("الملف فارغ (0 بايت).")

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
            logger.warning(f"تعذّر التحقق المسبق من فك الترميز: {exc}")

        free = shutil.disk_usage(_nearest_existing(self.output_base_dir)).free
        if free < _MIN_FREE_BYTES:
            raise InsufficientDiskSpaceError(
                f"المساحة الحرة غير كافية: {free / 1024**3:.1f}GB "
                f"(المطلوب {_MIN_FREE_BYTES / 1024**3:.0f}GB على الأقل).")

    def _stage_scenes(self, job, video_path, metadata, cancel_token, emit,
                      rotation_plan, clip: Optional[ClipRange] = None
                      ) -> List[Scene]:
        scenes_fp = self._stage_fp(Stage.SCENE_DETECTION, video_path, clip)
        if (job.is_stage_complete(Stage.SCENE_DETECTION)
                and job.has_artifact("scenes", scenes_fp)):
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

    def _stage_keyframes(self, job, video_path, metadata, scenes, images_dir,
                         cancel_token, emit, rotation_plan, clip: Optional[ClipRange] = None
                         ) -> List[KeyframeMetadata]:
        scenes_ref = job.state.artifacts.get("scenes")
        scenes_artifact_fp = scenes_ref.processing_fingerprint if scenes_ref else None
        keyframes_fp = self._stage_fp(Stage.KEYFRAMES, video_path, clip, scenes_artifact_fp)
        if (job.is_stage_complete(Stage.KEYFRAMES)
                and job.has_artifact("keyframes", keyframes_fp)):
            raw = job.load_artifact("keyframes")
            keyframes = [KeyframeMetadata(**k) for k in raw["keyframes"]]
            if all((images_dir / k.filename).exists() for k in keyframes):
                # مهمّة مستأنفة من قبل 1.19.1 (أو بلا Tesseract حينها): لقطاتها
                # لم تُفحص. تُفحص الآن بدل أن يُعاد استعمالها كما هي.
                unscanned = [k for k in keyframes
                             if not (k.privacy_scanned or k.redacted)]
                if unscanned and self._privacy_scan_required():
                    self._run_ocr(unscanned, images_dir, cancel_token, emit)
                    if any(k.privacy_scanned for k in unscanned):
                        job.save_artifact("keyframes", "keyframes.json", json.dumps(
                            {"schema_version": "1.3",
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

        # الإخفاء يحتاج OCR ليجد الأسماء، فيُشغَّل ولو كان نصّ الشاشة
        # معطّلًا متى كانت اللقطات ستغادر الجهاز إلى نموذجٍ مرئيّ. كان
        # الإخفاء حبيس ``enable_ocr`` (المعطّل افتراضيًّا)، أي أن
        # ``anonymize_names`` المفعّل افتراضيًّا لم يكن يموّه شيئًا.
        #
        # ولا يكفي ذلك: فحص الخصوصية (شاشات الدخول، أرقام الهوية، الأسماء)
        # وعدٌ للمستند المحلي أيضًا. رُصد في مراجعة 1.19.0: مستندٌ محلي بلا
        # إرسال صور ولا OCR يُدخل شاشة الدخول رغم ``withhold_sensitive_screens``.
        if (self.config.frames.enable_ocr or self._images_may_leave()
                or self._privacy_scan_required()):
            self._run_ocr(keyframes, images_dir, cancel_token, emit)

        job.save_artifact("keyframes", "keyframes.json", json.dumps(
            {"schema_version": "1.3",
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

    def _images_may_leave(self) -> bool:
        """هل قد تُرسَل اللقطات إلى نموذج مرئي مع طلب إخفاء الأسماء؟"""
        rewrite = self.config.rewrite
        return bool(rewrite.enabled and getattr(rewrite, "send_images", False)
                    and getattr(self.config.document, "anonymize_names", False))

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
        for index, kf in enumerate(keyframes):
            cancel_token.raise_if_cancelled()
            emit(Stage.KEYFRAMES, 0.85 + 0.15 * (index / total),
                f"استخراج نص الشاشة… ({index + 1}/{total})")
            path = images_dir / kf.filename
            # العلامات تُرفع بعد النجاح لا قبله (1.20.0): كانت ``privacy_scanned``
            # تُضبط قبل القراءة، و``redacted`` بعد طمسٍ فشل، فتُعدّ اللقطة آمنة.
            kf.privacy_scanned = kf.redacted = kf.redaction_failed = False
            kf.ocr_inconclusive = False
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
                try:
                    kf.ocr_text, names = redact_keyframe(path, words, text, strict=True)
                except Exception:                     # noqa: BLE001 - سُجّل في redact
                    from video.redact import find_name_boxes, scrub_text
                    names = find_name_boxes(words)[1]
                    kf.ocr_text = scrub_text(text, names)
                    blur_ok = False
                boxes, counts, tokens = find_sensitive_boxes(words)
                if boxes:
                    try:
                        blur_boxes(path, boxes)
                    except Exception as exc:          # noqa: BLE001
                        logger.warning(f"تعذّر طمس {path.name}: {exc}")
                        blur_ok = False
                    kf.ocr_text = scrub_screen_text(kf.ocr_text, tokens)
                kf.redactions = dict(counts)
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
        logins = [k for k in keyframes if "login" in k.sensitive]
        if logins:
            logger.info("شاشات دخول: " + "، ".join(
                f"{k.image_id}@{int(k.timestamp) // 60}:{int(k.timestamp) % 60:02d}"
                for k in logins))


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
