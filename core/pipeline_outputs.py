"""مخرجات خط المعالجة: الخطة والصياغة، والترجمات، والحزمة التعليمية، والصيغ الإضافية.

منقولة من ``core/pipeline.py`` كما هي (مزيج يرثه ``VideoToDocPipeline``). لا تغيير في السلوك.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.schemas import (
    DocumentPlan,
)
from core.job_state import Stage, atomic_write_text
from utils.format_labels import format_label
from utils.heartbeat import heartbeat_action
from utils.logger import logger
from utils.timestamps import humanize_title


def persist_masked_frame_manifest(images_dir: Path, frames) -> int:
    """يحدّث ``keyframes.json`` ببصمات لقطات عدّلها تركيب C في مكانها.

    تركيب C يكتب اللقطة المموّهة فوق ملفها، فبصمة البيان المحفوظة
    قبل التمويه تصير بصمة بايتات لم تعد موجودة: بوابة التصدير
    (``figure_is_safe``) تحجب اللقطة لعدم تطابق البصمة وتطهير
    D-258 يحذف ملفها، بينما الخطة عدّتها شكلًا خارجًا — مستند
    العميل ينقص لقطة مموهة سليمة وبوابة قبول
    ``has_embedded_images`` تسقط (CI ubuntu 3.12 وحده يشغّلها،
    PR #141). التحديث هنا بعد بوابة إعادة OCR النهائية فقط،
    وبنفس نمط ``strip_referenced_images_in_place``: بصمة اليوم
    وأعلام الفحص كما هي على كائن اللقطة. غياب البيان أو تلفه
    لا يخترع إثباتًا — تبقى اللقطة محجوبة fail-closed.
    يعيد عدد القيود المحدّثة.
    """
    frames = [kf for kf in frames
              if not getattr(kf, "sensitive", None)
              and not getattr(kf, "redaction_failed", False)]
    if not frames:
        return 0
    manifest_path = Path(images_dir).parent / "keyframes.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        logger.warning(
            "تركيب C: لا بيان لقطات لتحديث بصمات اللقطات المموّهة — "
            "ستحجبها بوابة التصدير fail-closed.")
        return 0
    by_name = {Path(str(kf.filename)).name: kf for kf in frames}
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        updated = 0
        for entry in payload.get("keyframes", []):
            if not isinstance(entry, dict):
                continue
            kf = by_name.get(Path(str(entry.get("filename", ""))).name)
            if kf is None:
                continue
            entry["checksum"] = str(getattr(kf, "checksum", "") or "")
            entry["redactions"] = dict(getattr(kf, "redactions", {}) or {})
            entry["privacy_scanned"] = bool(
                getattr(kf, "privacy_scanned", False))
            entry["redacted"] = bool(getattr(kf, "redacted", False))
            entry["redaction_algorithm"] = str(
                getattr(kf, "redaction_algorithm", "") or "")
            entry["sensitive"] = list(getattr(kf, "sensitive", []) or [])
            entry["redaction_failed"] = bool(
                getattr(kf, "redaction_failed", False))
            entry["ocr_inconclusive"] = bool(
                getattr(kf, "ocr_inconclusive", False))
            entry["purged_unproven"] = False
            updated += 1
        if updated:
            atomic_write_text(manifest_path, json.dumps(
                payload, ensure_ascii=False, indent=2))
        return updated
    except Exception as exc:                        # noqa: BLE001
        logger.warning(
            f"تركيب C: تعذّر تحديث بيان اللقطات المموّهة: {exc} — "
            "ستحجبها بوابة التصدير fail-closed.")
        return 0


class OutputsMixin:
    # يملكها الصنف المضيف؛ تُعلَن هنا لفحص الأنواع (تعليقات أنواع بلا قيم، لا أثر لها وقت التشغيل).
    config: Any
    planner: Any
    document_generator: Any
    _last_export_report: Dict[str, Any]
    _masking_reviewed_sets: set[tuple[tuple[str, str], ...]]

    # ------------------------------------------------------------------
    @staticmethod
    def _allowed_formats(formats) -> List[str]:
        """الصيغ التي تفتحها الباقة الحالية فقط (المجانية: PDF وحده)."""
        from licensing import app_gate

        return [f for f in (formats or []) if app_gate.export_allowed(str(f))]

    def _enabled_output_formats(self) -> List[str]:
        """صيغ الإعدادات الحالية المسموحة بالباقة (Q13) — تُقرأ كل تشغيل."""
        formats = [str(f).strip().lower().lstrip(".")
                   for f in (getattr(self.config.document,
                                     "export_formats", []) or []) if f]
        if getattr(self.config.document, "export_subtitles", True):
            from document.subtitles import normalize_subtitle_formats

            try:
                formats += normalize_subtitle_formats(
                    self.config.document.subtitle_formats)
            except ValueError:
                pass
        return list(dict.fromkeys(self._allowed_formats(formats)))

    def _purge_disabled_outputs(self, base_path: Path) -> None:
        """Q13 قبل الكتابة: بقايا صيغة عُطّلت لا تبقى في مجلد العميل."""
        from core.feature_gates import purge_disabled_format_files

        removed = purge_disabled_format_files(
            Path(base_path), self._enabled_output_formats(),
            keep_suffix=Path(base_path).suffix)
        if removed:
            logger.info("أُزيلت بقايا صيغ معطّلة: "
                        + "، ".join(p.name for p in removed))

    def _assert_output_formats(self, base_path: Path,
                               transcript=None) -> None:
        """Q13 قبل الاكتمال: المفعّل المتاح حاضر والمعطّل غائب.

        الغياب المعلن سببه للمستخدم (اعتماد غائب/تخطٍّ لقلة محتوى)
        معذور؛ فشل مُصيِّر مفعّل أو غياب صامت يمنع إعلان الاكتمال.
        """
        from core.feature_gates import assert_format_gate

        report = getattr(self, "_last_export_report", {}) or {}
        excused = (set((report.get("unavailable") or {}).keys())
                   | set((report.get("skipped") or {}).keys()))
        if transcript is not None and not transcript.segments:
            # لا كلام = لا ترجمة تُكتب، وسببها معلن في ملاحظات النهاية.
            excused |= {"srt", "vtt"}
        assert_format_gate(Path(base_path), self._enabled_output_formats(),
                           excused=excused,
                           keep_suffix=Path(base_path).suffix)

    def _write_transcript_files(self, transcript, base_path: Path,
                                title: str, cancel_token=None) -> List[Path]:
        """يكتب النص وMarkdown والترجمات — بلا مستند Word.

        كلّها صيغ تصدير تخضع للباقة: المجانية PDF فقط فلا txt/md/srt/vtt.
        """
        from document.transcript_export import write_transcript

        requested = ["txt", "md"]
        if getattr(self.config.document, "export_subtitles", True):
            from document.subtitles import normalize_subtitle_formats

            try:
                requested += normalize_subtitle_formats(
                    self.config.document.subtitle_formats)
            except ValueError:
                pass
        formats = OutputsMixin._allowed_formats(requested)
        if not formats:
            from licensing import app_gate

            raise ValueError(app_gate.upgrade_message("txt"))
        return write_transcript(transcript, base_path, title, formats=formats,
                                cancel_token=cancel_token)

    def _generate_document(self, plan, metadata, images_dir: Path,
                           target_docx: Path, generator=None) -> Path:
        """المستند الرئيسي بحسب الباقة: Word، أو PDF فقط للمجانية.

        المجانية لا تترك DOCX قابلًا للتحرير في مجلد المخرجات (يسهل إزالة
        العلامة منه): يُبنى موسومًا في مجلد مؤقت ويُحوَّل، وغياب المحوّل
        خطأ واضح بلا بديل Word.
        """
        from document.privacy import (
            gate_plan_figures,
            purge_unproven_keyframe_files,
            scrub_metadata,
            scrub_plan,
            strip_referenced_images_in_place,
        )
        from licensing import app_gate

        anonymize = getattr(self.config.document, "anonymize_names", False)
        withhold = getattr(self.config.document,
                           "withhold_sensitive_screens", False)
        if plan is not None:
            plan = scrub_plan(plan, anonymize=anonymize)
            plan, _dropped = gate_plan_figures(
                plan, Path(images_dir).parent, Path(images_dir),
                anonymize=anonymize, withhold=withhold,
                manifest_required=False,
                show_screen_text=bool(getattr(
                    self.config.document, "show_screen_text", False)))
            strip_referenced_images_in_place(plan, Path(images_dir))
            # D-258: لا لقطة خام غير مثبتة تبقى في مجلد المخرجات.
            purge_unproven_keyframe_files(
                Path(images_dir).parent, Path(images_dir),
                anonymize=anonymize, withhold=withhold)
        if metadata is not None:
            metadata = scrub_metadata(metadata, anonymize=anonymize)
        if app_gate.export_allowed("docx"):
            gen = generator or self.document_generator
            # المولّد قد يحفظ باسم بديل إن كان الهدف مقفولًا في Word؛
            # المسار الفعلي هو العقد، لا الهدف المطلوب (T-17).
            return Path(gen.generate(plan, metadata, images_dir, target_docx)
                        or target_docx)
        if not app_gate.export_allowed("pdf"):
            from core.exceptions import DocumentGenerationError

            raise DocumentGenerationError(app_gate.upgrade_message("docx"))
        from core.exceptions import DocumentGenerationError
        from document.exporters.pdf_export import PdfOnlyError, generate_pdf_only

        try:
            return generate_pdf_only(
                plan, metadata, images_dir, Path(target_docx),
                self.config.document, generator=generator)
        except PdfOnlyError as exc:
            raise DocumentGenerationError(str(exc)) from exc

    def _write_subtitles(self, transcript, output_docx: Path, job,
                         cancel_token=None) -> None:
        """يكتب SRT/VTT بجوار المستند من توقيت الكلمات المحفوظ."""
        if not self.config.document.export_subtitles:
            return
        if not transcript.segments:
            self._note_output_failure(
                "output: لم تُكتب ملفات الترجمة — لا كلام في التفريغ.")
            return
        try:
            from document.subtitles import (
                normalize_subtitle_formats,
                write_subtitles,
            )

            requested = normalize_subtitle_formats(
                self.config.document.subtitle_formats)
        except Exception as exc:
            self._note_output_failure(f"output: {exc}")
            return
        formats = self._allowed_formats(requested)
        if not formats:
            from licensing import app_gate

            self._note_output_failure(
                "output: " + app_gate.upgrade_message("srt"))
            return
        if len(formats) < len(requested):
            from licensing import app_gate

            locked = [f for f in requested if f not in formats]
            self._note_output_failure(
                "output: لم تُكتب صيغة الترجمة "
                + "، ".join(locked) + " — "
                + app_gate.upgrade_message(locked[0]))
        try:
            written = write_subtitles(
                transcript, output_docx, formats, cancel_token=cancel_token,
                anonymize=getattr(self.config.document,
                                  "anonymize_names", False),
                on_written=(lambda path: job.register_artifact(
                    f"subtitles_{path.suffix.lstrip('.')}", path))
                if job is not None else None)
            if written:
                logger.info("ملفات الترجمة: "
                            + "، ".join(p.name for p in written))
            else:
                self._note_output_failure(
                    "output: لم تُكتب ملفات الترجمة — لا بطاقات صالحة "
                    "في التفريغ.")
        except Exception as exc:
            if type(exc).__name__ == "PipelineCancelledError":
                raise
            logger.warning(f"تعذّرت كتابة ملفات الترجمة: {exc}")
            self._note_output_failure(
                f"output: تعذّرت كتابة ملفات الترجمة — {exc}")

    def _build_study_pack(self, plan, transcript, keyframes, job, emit,
                          cancel_token=None):
        """يبني حزمة المذاكرة ويحفظها في ``study.json`` — أو يعيد ``None``.

        **لا يُفشل المهمة أبدًا.** الحزمة مخرج إضافي كالترجمات تمامًا:
        غياب المزوّد أو سقوطه يترك المستند كما يخرج اليوم بالضبط.

        **ولا يُستدعى النموذج مرّتين لنفس الخطة.** التوليد هو الخطوة
        الوحيدة في البرنامج التي قد تكلّف مالًا أو دقائق انتظار، فحزمةٌ
        محفوظة بالتوقيع نفسه تُعاد كما هي.
        """
        settings = self.config.study
        if not settings.enabled or not transcript.segments:
            return None
        from licensing import app_gate

        if not (app_gate.feature_allowed("flashcards")
                or app_gate.feature_allowed("education")):
            # البطاقات وعدٌ في الأساسية فأعلى؛ دليل المذاكرة والأسئلة
            # وSCORM للتعليمية. توليد الحزمة لا يفتح تصديرًا مقفلًا.
            self._note_output_failure(
                "output: " + app_gate.upgrade_message("flashcards"))
            return None

        from config.schemas import StudyPack

        fingerprint = self._study_fingerprint(job)
        study_path = job.job_dir / "study.json"
        if study_path.is_file():
            try:
                stored = StudyPack(**json.loads(
                    study_path.read_text(encoding="utf-8")))
                reason = _study_reuse_blocker(stored, fingerprint)
                if reason is None:
                    logger.info("حزمة تعليمية محفوظة بالبصمة نفسها — أُعيد استعمالها.")
                    from document.privacy import scrub_study_pack

                    return scrub_study_pack(
                        stored, anonymize=getattr(
                            self.config.document, "anonymize_names", False))
                logger.info(f"لا تُعاد الحزمة التعليمية المحفوظة: {reason}")
            except Exception as exc:
                logger.warning(f"تعذّرت قراءة study.json المحفوظ: {exc}")

        emit(Stage.DOCUMENT, 0.05, "توليد الحزمة التعليمية…")
        try:
            pack = self._generate_study_pack(plan, transcript, keyframes, emit,
                                             cancel_token=cancel_token)
        except Exception as exc:
            # الرصيد/الإلغاء لا يُبتلعان: رسالة تجدّد واضحة وإيقاف،
            # لا مستند يكتمل بصمت بلا حزمة طلبها المستخدم ودفع لها.
            from ai.providers import FatalProviderError

            if type(exc).__name__ == "PipelineCancelledError" \
                    or isinstance(exc, FatalProviderError):
                raise
            logger.warning(f"تعذّرت الحزمة التعليمية: {exc}")
            self._note_output_failure(
                f"output: تعذّرت الحزمة التعليمية — {exc}")
            return None

        if pack is None or pack.is_empty():
            formats = getattr(self.config.document, "export_formats", []) or []
            if "flashcards" in formats:
                self._note_output_failure(
                    "output: بطاقات المراجعة لم تُولَّد في هذه المهمة — "
                    "تحقق من إعداد الحزمة التعليمية ومزوّدها ثم أعد "
                    "المعالجة.")
            return None
        formats = getattr(self.config.document, "export_formats", []) or []
        if "flashcards" in formats and not pack.flashcards:
            self._note_output_failure(
                "output: بطاقات المراجعة لم تُولَّد في هذه المهمة رغم "
                "طلبها — بقية الحزمة التعليمية خرجت. تحقق من مزوّد "
                "الحزمة ثم أعد المعالجة.")
        from document.privacy import scrub_study_pack

        pack = scrub_study_pack(
            pack, anonymize=getattr(self.config.document,
                                    "anonymize_names", False))
        pack.fingerprint = fingerprint
        try:
            atomic_write_text(study_path, pack.model_dump_json(indent=2))
            job.register_artifact("study", study_path)
        except Exception as exc:
            logger.warning(f"تعذّر حفظ study.json: {exc}")
        return pack

    def _study_fingerprint(self, job) -> str:
        """كل ما يغيّر الحزمة إن تغيّر — لا اسم المزوّد وحده.

        كان الاستعمال يُعاد بتطابق ``ai:{provider}/{model}`` فقط، فتعود حزمةٌ
        بُنيت من تفريغٍ أو خطةٍ أو إعدادٍ أو موجّهٍ آخر (مراجعة 1.19.0).
        """
        import hashlib

        from ai.study_builder import SYSTEM_PROMPT

        settings = self.config.study
        artifacts = job.state.artifacts
        parts = {
            "signature": self._study_signature(),
            "transcription": getattr(artifacts.get("transcription"), "checksum", ""),
            "plan": getattr(artifacts.get("plan"), "checksum", ""),
            "settings": settings.model_dump(exclude={"api_key", "api_key_env",
                                                     "workspace_id", "base_url",
                                                     "timeout_seconds"}),
            "prompt": hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()[:12],
            "anonymize": bool(getattr(self.config.document, "anonymize_names", False)),
        }
        blob = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:20]

    def _study_signature(self) -> str:
        settings = self.config.study
        if not settings.enabled:
            return "none"
        return (f"ai:{settings.provider}"
                + (f"/{settings.model}" if settings.model else ""))

    def _rewrite_provider_for_study(self, study_settings):
        """مزوّد إعادة الصياغة بديلًا للحزمة التعليمية — إن كان متاحًا.

        لا يُستعمل إلا إن فُعّلت الصياغة في هذه المهمة: المستخدم رضي
        بإرسال النص إلى هذا المزوّد أصلًا، فلا يُفتح بابُ خروجٍ جديد.
        """
        rewrite = self.config.rewrite
        # **لا يُشترط أن يختلف اسم المزوّد.** رُصد على تشغيل حقيقي: الصياغة
        # عبر «anthropic» نجحت، والحزمة التعليمية مضبوطة على «anthropic»
        # أيضًا لكن بلا مفتاح (المفتاح محفوظ في إعداد الصياغة وحده)، فكان
        # الشرط ``rewrite.provider != study.provider`` يمنع البديل — وخرجت
        # الحزمة بلا أهداف ولا أسئلة وفي السجلّ «anthropic غير متاح».
        if not (getattr(study_settings, "use_rewrite_provider_as_fallback", True)
                and rewrite.enabled and rewrite.provider):
            return None
        try:
            from ai.providers import provider_from_settings

            provider = provider_from_settings(rewrite)
            if not provider.is_available():
                return None
        except Exception as exc:
            logger.debug(f"مزوّد الصياغة غير صالح بديلًا للحزمة: {exc}")
            return None
        if rewrite.provider == study_settings.provider:
            logger.info(
                f"إعداد الحزمة التعليمية «{study_settings.provider}» بلا مفتاح — "
                "تُبنى الحزمة بإعداد الصياغة (المزوّد نفسه ومفتاحه).")
        else:
            logger.info(
                f"مزوّد الحزمة التعليمية «{study_settings.provider}» غير متاح — "
                f"تُبنى الحزمة بمزوّد الصياغة «{rewrite.provider}».")
        return provider

    def _generate_study_pack(self, plan, transcript, keyframes, emit,
                             cancel_token=None):
        """يختار المسار: نموذج لغوي، أو المسار الإحصائي عند تعذّره."""
        from ai.providers import provider_from_settings
        from ai.study_builder import (
            StudyBuilder,
            StudyConfig,
            build_without_model,
        )

        settings = self.config.study
        config = StudyConfig(**{
            key: getattr(settings, key) for key in StudyConfig.__dataclass_fields__
            if hasattr(settings, key)})
        config.anonymize_names = getattr(self.config.document,
                                         "anonymize_names", False)

        provider = None
        try:
            provider = provider_from_settings(settings)
            available = provider.is_available()
        except Exception as exc:
            logger.warning(f"تعذّر تجهيز مزوّد الحزمة التعليمية: {exc}")
            available = False

        if not available:
            substitute = self._rewrite_provider_for_study(settings)
            if substitute is not None:
                provider = substitute
                available = True
                config.provider = self.config.rewrite.provider
                config.model = self.config.rewrite.model

        if not available:
            if not settings.fallback_without_model:
                logger.warning(
                    f"مزوّد الحزمة التعليمية «{settings.provider}» غير متاح — "
                    "أُلغيت الحزمة.")
                return None
            # صادقٌ ومفيد: قائمة مصطلحات بلا ادّعاء تعريفات، وهي نفسها
            # ما يُلصق في خانة «مصطلحات المادة» فيرفع دقّة المحاضرة التالية.
            logger.info(
                f"مزوّد الحزمة التعليمية «{settings.provider}» غير متاح — "
                "أُخرجت مصطلحات وبطاقات استخراجية من التفريغ.")
            pack = build_without_model(
                plan, transcript, keyframes, limit=settings.max_glossary,
                max_flashcards=settings.max_flashcards)
            # D-308: المحلي غير المتاح لا يعني صفر بطاقات صامتًا —
            # تُولَّد استخراجية ويُقال ذلك، أو يُحذَّر صراحة إن تعذّرت.
            if pack.flashcards:
                self._note_output_failure(
                    "output: مزوّد الحزمة التعليمية غير متاح على هذا "
                    "الجهاز، فوُلّدت بطاقات المراجعة استخراجيًا من نصّ "
                    "التفريغ نفسه بلا نموذج. لجودة أعلى شغّل النموذج "
                    "المحلي أو اختر مزوّدًا متاحًا ثم أعد المعالجة.")
            else:
                self._note_output_failure(
                    "output: بطاقات المراجعة لم تُولَّد — مزوّد الحزمة "
                    "التعليمية غير متاح ولا محتوى كافيًا لبطاقات "
                    "استخراجية. شغّل النموذج المحلي أو اختر مزوّدًا "
                    "متاحًا ثم أعد المعالجة.")
            return pack

        def report(done: int, total: int) -> None:
            emit(Stage.DOCUMENT, 0.05 + 0.35 * (done / max(1, total)),
                 f"توليد الحزمة التعليمية… ({done}/{total})")

        return StudyBuilder(provider, config).build(
            plan, transcript, keyframes, progress=report,
            cancel_token=cancel_token)

    @heartbeat_action('translation')
    def _write_translations(self, transcript, output_docx: Path, job,
                            cancel_token=None, progress=None) -> None:
        """يترجم ملفّات الترجمة إلى اللغات المطلوبة — مخرج إضافي لا شرط.

        يستعمل مزوّد الحزمة التعليمية نفسه: مزوّدٌ ثانٍ بمفتاح ثانٍ
        وإعدادٍ ثانٍ لنفس النوع من العمل تعقيدٌ بلا مقابل.
        """
        raw_targets = [str(t).strip().lower()
                       for t in (getattr(self.config.document,
                                         "translate_to", []) or [])
                       if str(t).strip()]
        # لغة مكررة في الإعداد لا تُترجم ولا تُخصم مرتين.
        targets = list(dict.fromkeys(raw_targets))
        if not targets:
            return
        if not getattr(self.config.document, "export_subtitles", True):
            self._note_output_failure(
                "output: لم تُكتب الترجمة لأن ملفات الترجمة معطّلة "
                "في الإعدادات.")
            return
        if not transcript.segments:
            self._note_output_failure(
                "output: لم تُكتب الترجمة — لا كلام في التفريغ.")
            return

        from ai.translator import LANGUAGES, normalize_language
        from document.subtitles import normalize_subtitle_formats
        from licensing import app_gate

        valid_targets: list = []
        for target in targets:
            try:
                valid_targets.append(normalize_language(target))
            except ValueError as exc:
                self._note_output_failure(f"output: {exc}")
        targets = valid_targets
        if not targets:
            return
        try:
            requested_formats = normalize_subtitle_formats(
                self.config.document.subtitle_formats)
        except ValueError as exc:
            self._note_output_failure(f"output: {exc}")
            return
        if not requested_formats:
            self._note_output_failure(
                "output: لم تُكتب الترجمة — اختر SRT أو VTT أولًا.")
            return
        formats = self._allowed_formats(requested_formats)
        if not formats:
            self._note_output_failure(
                "output: " + app_gate.upgrade_message(requested_formats[0]))
            return
        if len(formats) < len(requested_formats):
            locked = [f for f in requested_formats if f not in formats]
            self._note_output_failure(
                "output: لم تُكتب صيغة الترجمة المترجمة "
                + "، ".join(locked) + " — "
                + app_gate.upgrade_message(locked[0]))
        if not app_gate.feature_allowed("translation"):
            logger.info("الترجمة خارج الباقة الحالية — تُخطّى.")
            self._note_output_failure(
                "output: " + app_gate.upgrade_message("translation"))
            return
        try:
            from ai.translation_provider import resolve_translation_service
            from ai.translator import (
                TranslationConfig,
                TranslationReport,
                translate_subtitles,
            )

            settings = self.config.study
            # D-273: سلسلة واحدة (حزمة تعليمية ← صياغة مفعّلة ←
            # «معين المُدار» برصيد الباقة). كانت الترجمة تقف عند
            # مزوّد الحزمة/الصياغة فلا تعمل أبدًا لعميل بلا مفتاح
            # ولا نموذج محلي رغم رصيد باقته.
            service = resolve_translation_service(self.config)
            provider = service.provider
            if provider is None:
                logger.info(
                    "خدمة الترجمة غير متاحة بأي مسار — تُخطّى الترجمة.")
                self._note_output_failure(
                    f"output: لم تُكتب الترجمة ({'، '.join(LANGUAGES[t][0] for t in targets)}) — "
                    f"{service.unavailable_reason_ar} "
                    "المستند كُتب كاملًا")
                return
        except Exception as exc:
            logger.warning(f"تعذّرت الترجمة: {exc}")
            self._note_output_failure(
                f"output: تعذّرت الترجمة ({'، '.join(LANGUAGES[t][0] for t in targets)}) — "
                f"{str(exc)[:120]}. المستند كُتب كاملًا")
            return

        logger.info(
            "بدء ترجمة ملفات الترجمة إلى "
            + "، ".join(LANGUAGES[t][0] for t in targets)
            + " — قد يستدعي ذلك مزوّد الذكاء الاصطناعي المضبوط.")
        failed: list = []
        for position, target in enumerate(targets):
            if progress is not None:
                progress(position, len(targets), LANGUAGES[target][0])
            report = TranslationReport()
            try:
                written = translate_subtitles(
                    transcript, output_docx, provider,
                    TranslationConfig(
                        target=target,
                        timeout_seconds=settings.timeout_seconds,
                        anonymize_names=getattr(
                            self.config.document, "anonymize_names",
                            False)),
                    formats, cancel_token=cancel_token, report=report,
                    cache_path=(Path(job.job_dir)
                                / f"translation-{target}.json"
                                if job is not None
                                and getattr(job, "job_dir", None)
                                else None),
                    on_written=(lambda path, target=target:
                                job.register_artifact(
                                    f"translation_{target}_"
                                    f"{path.suffix.lstrip('.')}", path))
                    if job is not None else None)
                if not written:
                    failed.append(target)
                    self._note_output_failure(
                        f"output: لم تُكتب ترجمة {LANGUAGES[target][0]} — "
                        "لا بطاقات صالحة في التفريغ.")
                if report.fallback:
                    self._note_output_failure(
                        f"output: ترجمة {LANGUAGES[target][0]} ناقصة: "
                        f"بقيت {report.fallback} بطاقة من {report.total} "
                        "بالعربية لتعذّر ترجمتها؛ راجعها قبل النشر.")
                if report.unreadable:
                    self._note_output_failure(
                        f"output: في ترجمة {LANGUAGES[target][0]} "
                        f"{report.unreadable} بطاقة أطول من حد القراءة "
                        "المريح؛ راجعها قبل النشر.")
            except Exception as exc:
                if type(exc).__name__ == "PipelineCancelledError":
                    raise
                # FatalProviderError (رصيد/مفتاح) يُصيب كل لغة تالية: لا نكرّره.
                logger.warning(f"تعذّرت الترجمة إلى «{target}»: {exc}")
                failed.append(target)
                from ai.providers import CreditExhaustedError, FatalProviderError
                if isinstance(exc, CreditExhaustedError):
                    # نفاد رصيد الترجمة يوقف الترجمة وحدها؛ المستند
                    # وبقية المخرجات لا تسقط معه.
                    self._note_output_failure(f"output: {exc}")
                    failed.extend(targets[position + 1:])
                    break
                if isinstance(exc, FatalProviderError):
                    self._note_output_failure(f"output: {exc}")
                    failed.extend(targets[position + 1:])
                    break
        if failed:
            # 1.22.3: كان الفشل في السجلّ التقني وحده، فيظنّ المستخدم أن
            # المهمّة أخرجت كل ما اختاره.
            self._note_output_failure(
                f"output: تعذّرت الترجمة إلى: {'، '.join(LANGUAGES[t][0] for t in failed)} — المستند "
                "كُتب كاملًا؛ التفاصيل في السجلّ")

    def _note_output_failure(self, note: str) -> None:
        """مخرجٌ اختاره المستخدم ولم يُكتب: يصل إليه في ملاحظات النهاية."""
        notes = list(getattr(self, "last_notes", []) or [])
        notes.append(note)
        self.last_notes = notes

    @heartbeat_action('export')
    def _write_exports(self, plan, metadata, images_dir: Path,
                       base_path: Path, job,
                       docx_path: Optional[Path] = None,
                       transcript=None,
                       source_media: Optional[Path] = None,
                       study_pack=None, cancel_token=None,
                       formats_override: Optional[List[str]] = None,
                       strict_report: Optional[Dict[str, Any]] = None
                       ) -> List[Path]:
        """يصيّر الصيغ الإضافية من الخطة نفسها — بعقد الترجمات ذاته.

        مخرجات إضافية لا شروط نجاح: ``write_exports`` يعزل كل مُصيِّر،
        وهذا الغلاف يعزل الوحدة كلّها. مستند Word وحده هو ما يُفشل
        فشلُه المهمة. الاستثناء إعادة البناء (T-17): تمرّر
        ``strict_report`` فتقرأ الفشل/الغياب/التخطّي وتفشل كليًا قبل
        لمس أي مخرج قائم، بدل «تم» فوق صيغ ناقصة.
        """
        formats = list(formats_override if formats_override is not None
                       else getattr(self.config.document,
                                    "export_formats", []) or [])
        if strict_report is not None:
            strict_report.update({"formats": list(formats), "written": [],
                                  "failures": [], "failure_reasons": {},
                                  "unavailable": {}, "skipped": {}})
        if not formats:
            self._last_export_report = {
                "formats": [], "written": [], "failures": [],
                "unavailable": {}, "skipped": {}}
            return []
        failures: List[str] = []
        failure_reasons: Dict[str, str] = {}
        unavailable: Dict[str, str] = {}
        skipped: Dict[str, str] = {}
        try:
            from document.exporters import ExportContext, write_exports

            written = write_exports(
                ExportContext(
                    plan=plan,
                    metadata=metadata,
                    images_dir=images_dir,
                    base_path=base_path,
                    docx_path=docx_path,
                    transcript=transcript,
                    source_media=source_media,
                    document_config=self.config.document,
                    options={
                        **({"study_pack": study_pack} if study_pack else {}),
                        "scorm_mastery": getattr(
                            self.config.document, "scorm_mastery", 70),
                        "privacy_manifest_required": True,
                    },
                    cancel_token=cancel_token,
                ),
                formats, failures=failures, unavailable=unavailable,
                failure_reasons=failure_reasons, skipped=skipped)
        except Exception as exc:
            if type(exc).__name__ == "PipelineCancelledError":
                raise
            logger.warning(f"تعذّرت الصيغ الإضافية: {exc}")
            self._note_output_failure(
                "output: تعذّرت الصيغ الإضافية ("
                + "، ".join(format_label(f) for f in formats)
                + ") — المستند "
                "كُتب كاملًا؛ التفاصيل في السجلّ")
            if strict_report is not None:
                strict_report["failures"] = list(formats)
                strict_report["failure_reasons"] = {
                    name: str(exc) for name in formats}
            self._last_export_report = {
                "formats": list(formats), "written": [],
                "failures": list(formats), "unavailable": {},
                "skipped": {}}
            return []
        for name, reason in skipped.items():
            self._note_output_failure(
                f"output: لم تُخرَج صيغة {format_label(name)} — {reason}")
        for name, reason in unavailable.items():
            # اعتمادٌ غائب لا عطل: السبب وأمر التثبيت يصلان كما هما
            self._note_output_failure(
                f"output: لم تُخرَج صيغة {format_label(name)} — {reason}")
        if failures:
            reasons = "؛ ".join(
                f"{format_label(name)}: {failure_reasons[name]}"
                for name in failures if failure_reasons.get(name))
            self._note_output_failure(
                f"output: تعذّر إخراج: {'، '.join(format_label(f) for f in failures)} — "
                f"المستند كُتب كاملًا{('؛ ' + reasons) if reasons else ''}")

        # Q13: تقرير الصيغ يقرؤه خط المعالجة قبل إعلان الاكتمال —
        # فشل مُصيِّر مفعّل لم يعد ملاحظة تمرّ بجانب «اكتملت».
        self._last_export_report = {
            "formats": list(formats), "written": list(written),
            "failures": list(failures),
            "unavailable": dict(unavailable), "skipped": dict(skipped)}
        if strict_report is not None:
            strict_report.update({
                "written": list(written), "failures": list(failures),
                "failure_reasons": dict(failure_reasons),
                "unavailable": dict(unavailable), "skipped": dict(skipped)})
        if job is not None:
            for path in written:
                job.register_artifact(
                    f"export_{path.name.split('.', 1)[-1].replace('.', '_')}",
                    path)
        return written

    def _expected_plan_source(self) -> str:
        """توقيع مصدر الخطة حسب الإعداد الحالي."""
        settings = self.config.rewrite
        if not settings.enabled:
            return "timeline"
        return f"ai:{settings.provider}"

    @staticmethod
    def _plan_matches(stored: str, expected: str) -> bool:
        """هل الخطة المحفوظة نتجت عن نفس الإعداد الحالي؟

        ``generated_by`` المحفوظ يحمل النموذج أيضًا (``ai:anthropic/…``)،
        فتُقارَن البادئة لا النص كاملًا.
        """
        if expected == "timeline":
            return stored == "timeline"
        return stored.startswith(expected)

    @heartbeat_action('masking')
    def _withhold_sensitive(self, keyframes):
        kept = self._withhold_sensitive_inner(keyframes)
        # D-305: نص شاشة لقطة محجوبة آمنٌ يبقى للمستند متى فعّل
        # المستخدم إظهاره — الحجب للصورة لا للنص المفحوص المنقّى.
        # شاشة دخول/أسماء طلاب/غير مفحوصة: نصّها لا يخرج أبدًا.
        self._withheld_screen_texts = []
        if getattr(self.config.document, "show_screen_text", False):
            kept_ids = {id(k) for k in kept}
            for kf in keyframes:
                if id(kf) in kept_ids:
                    continue
                sensitive = {str(x) for x in
                             (getattr(kf, "sensitive", None) or [])}
                if not getattr(kf, "privacy_scanned", False):
                    continue
                if not sensitive <= {"faces", "meeting_grid"}:
                    continue
                if (getattr(kf, "ocr_text", "") or "").strip():
                    self._withheld_screen_texts.append(
                        (float(getattr(kf, "timestamp", 0.0) or 0.0),
                         kf.ocr_text))
        return kept

    def _finish_screen_plan(self, plan, transcript, keyframes, metadata,
                            contaminated_count=0):
        """بوابة Q5 عند باب الخطة لكل مسارات البناء (مرئي/صياغة/زمني)."""
        plan = self._attach_withheld_screen_text(plan)
        from core.feature_gates import screen_recording_gate

        has_speech = any(
            (s.text_clean or s.text_raw or "").strip()
            for s in transcript.segments)
        notes = screen_recording_gate(
            plan, has_video=bool(getattr(metadata, "has_video", False)),
            has_speech=has_speech,
            clean_frame_filenames=[
                getattr(kf, "filename", "") for kf in keyframes],
            contaminated_count=contaminated_count)
        self._plan_notes.extend(
            note for note in notes if note not in self._plan_notes)
        return plan

    def _attach_withheld_screen_text(self, plan):
        """يلحق نصوص الشاشة المحجوبة الآمنة ملاحظاتٍ في مواضعها."""
        texts = getattr(self, "_withheld_screen_texts", [])
        if not texts or plan is None or not plan.sections:
            return plan
        from config.schemas import DocumentBlock
        from document.privacy import scrub_value

        anonymize = getattr(self.config.document, "anonymize_names", False)
        for timestamp, raw in texts:
            text = scrub_value(raw, detect_names=anonymize).strip()
            if not text:
                continue
            section = plan.sections[0]
            for candidate in plan.sections:
                start = candidate.start_timestamp
                if start is not None and start <= timestamp:
                    section = candidate
            section.blocks.append(DocumentBlock(
                kind="note", timestamp=timestamp,
                text=(f"نص الشاشة عند {int(timestamp) // 60:02d}:"
                      f"{int(timestamp) % 60:02d} (حُجبت اللقطة): {text}")))
        return plan

    def _withhold_sensitive_inner(self, keyframes):
        """يُسقط شاشات الدخول قبل أي إرسال أو تخطيط — ويقول ذلك للمستخدم.

        موضعٌ واحد يمرّ به كل مسار: المؤلّف المرئي والصياغة النصّية والمخطّط
        الزمني. فلا تُرسل الصورة، ولا تدخل المستند، ولا تُنسخ إلى SCORM/HTML.
        """
        document = self.config.document
        guarded = (getattr(document, "withhold_sensitive_screens", True)
                   or getattr(document, "anonymize_names", False))
        from config.schemas import REDACTION_ALGORITHM_VERSION

        # فحص خوارزمية أقدم لا يُحتسب فحصًا: أعلام أمس قد تخفي تسربًا
        # يلتقطه حارس اليوم، فتُعامل اللقطة غير مفحوصة fail-closed.
        unscanned = [k for k in keyframes
                     if not ((getattr(k, "privacy_scanned", False)
                              or getattr(k, "redacted", False))
                             and getattr(k, "redaction_algorithm", "")
                             == REDACTION_ALGORITHM_VERSION)]
        org_accepts = bool(getattr(getattr(self.config, "rewrite", None),
                                   "send_unredacted_images", False))
        if (org_accepts and not unscanned
                and getattr(document, "anonymize_names", False)
                and any(not getattr(k, "redacted", False)
                        for k in keyframes)):
            # الاستثناء للمستند المحلي وحده ولا يمرّ صامتًا (الصور لا
            # تخرج في أي حال) — كان الإعلان في فرع المؤلّف المرئي
            # السحابي الذي أُلغي، فانتقل إلى هنا.
            unredacted = [k for k in keyframes
                          if not getattr(k, "redacted", False)]
            self._plan_notes.append(
                f"privacy: {len(unredacted)} لقطة لم تُموَّه فيها الأسماء "
                "وبقيت في المستند بإعداد الجهة "
                "(rewrite.send_unredacted_images) — راجع الصور قبل التوزيع")
            logger.warning(
                f"{len(unredacted)} لقطة غير مموّهة بقيت في المستند "
                "بإعداد الجهة.")
        if guarded and unscanned and org_accepts:
            # الجهة قبلت صراحةً لقطاتٍ غير مموّهة: تبقى، ويُقال ذلك.
            self._plan_notes.append(
                f"privacy: لم تُفحص {len(unscanned)} من {len(keyframes)} لقطة وبقيت "
                "في المستند بإعداد الجهة (rewrite.send_unredacted_images) — راجع "
                "الصور قبل التوزيع")
            logger.warning(f"{len(unscanned)} لقطة لم تُفحص — أُبقيت بإعداد الجهة.")
        elif guarded and unscanned:
            # الحماية مفعّلة ولم تُقرأ اللقطات: لا يُفترض أنها آمنة. 1.20.1: كانت
            # تبقى في المستند المحلي مع تحذير — والمستند يُوزَّع، وشاشة الدخول
            # التي لم تُكشف أو الاسم الذي لم يُموَّه يُوزَّع معه. تُحجب الآن عن
            # المستند، وتبقى في مجلد المهمة. الصور لا تخرج أصلًا.
            self._plan_notes.append(
                f"privacy: لم تُفحص {len(unscanned)} من {len(keyframes)} لقطة "
                "(Tesseract غير متاح أو فشلت القراءة) فحُجبت عن المستند — "
                "تبقى في مجلد المهمة. بعد إصلاح Tesseract شغّل «ابدأ المعالجة» على "
                "الملف نفسه: يُعاد الفحص والخطة ويُستعمل التفريغ المحفوظ")
            logger.warning(f"{len(unscanned)} لقطة لم تمرّ بفحص الخصوصية — حُجبت.")
            keyframes = [k for k in keyframes if k not in unscanned]
        failed = [k for k in keyframes if getattr(k, "redaction_failed", False)]
        if guarded and failed:
            # وُجد فيها ما يُطمس وفشل الطمس: الصورة كما هي تحمل الاسم أو
            # الرقم. لا تدخل المستند (1.20.0) — والصور لا تخرج أصلًا.
            self._plan_notes.append(
                f"privacy: فشل طمس {len(failed)} لقطة فحُجبت عن المستند — تبقى في مجلد المهمة")
            keyframes = [k for k in keyframes
                         if not getattr(k, "redaction_failed", False)]
        inconclusive = [k for k in keyframes if getattr(k, "ocr_inconclusive", False)]
        if (guarded and inconclusive and not org_accepts
                and getattr(document, "anonymize_names", False)):
            # 1.23.0: نجاح OCR بلا كلمة كان يُعدّ «فُحصت ونظيفة». مع إخفاء
            # الأسماء لا يُوزَّع ما لم يُثبت خلوّه: تُحجب عن المستند.
            # (الصور لا تخرج أصلًا؛ بلا إخفاء الأسماء تبقى في المستند.)
            self._plan_notes.append(
                f"privacy: {len(inconclusive)} لقطة لم يُقرأ فيها أي نصّ (فحصٌ غير "
                "حاسم) فحُجبت عن المستند مع إخفاء الأسماء — تبقى في مجلد "
                "المهمة؛ راجعها وفعّل rewrite.send_unredacted_images إن كانت آمنة")
            logger.warning(f"{len(inconclusive)} لقطة فحصها غير حاسم — حُجبت.")
            keyframes = [k for k in keyframes
                         if not getattr(k, "ocr_inconclusive", False)]
        if not getattr(document, "withhold_sensitive_screens", True):
            return keyframes
        withheld = [k for k in keyframes if getattr(k, "sensitive", None)]
        if not withheld:
            return keyframes
        stamps = "، ".join(
            f"{int(k.timestamp) // 60}:{int(k.timestamp) % 60:02d}" for k in withheld[:8])
        reasons = "، ".join(sorted({
            {"login": "شاشة دخول", "meeting_grid": "شبكة اجتماع بوجوه/أسماء",
             "faces": "وجوه لم تُطمس",
             "student_names": "أسماء طلاب تعذّر التأكد من تمويهها"
             }.get(kind, kind)
            for k in withheld for kind in (getattr(k, "sensitive", None) or [])}))
        self._plan_notes.append(
            f"privacy: حُجبت {len(withheld)} لقطة حساسة ({reasons}) عن المستند "
            f"({stamps}) — تبقى في مجلد المهمة؛ أعدها بتعطيل "
            "document.withhold_sensitive_screens إن احتجتها")
        logger.info(f"حُجبت {len(withheld)} لقطة حساسة: {stamps}")
        return [k for k in keyframes if not getattr(k, "sensitive", None)]

    def _require_masking_review(self, keyframes, images_dir) -> bool:
        """مراجعة بشرية للقطات المموّهة قبل أي مخرج (D-404).

        True إن أكّد الإنسان صراحة أو لا لقطة قابلة للتصدير.
        رفضه أو تعذر الحوار في المسار التفاعلي يرفع
        ``MaskingGateError`` فلا يخرج مخرج. بلا ردّ نداء (دفعات/
        ليلي غير تفاعلي) لا ادعاء مراجعة: ملاحظة خطة صريحة
        وFalse، والتمويه الآلي وحده حدّ معلن لا ضمان.
        """
        # كل لقطة قابلة للتصدير تُراجع، ولو بلا تمويه مسجل: حبر
        # فاته OCR لا يظهر في redactions (كسور خصم Q10/P-25).
        exportable = [
            kf for kf in keyframes
            if not getattr(kf, "sensitive", None)
            and not getattr(kf, "redaction_failed", False)
            and not getattr(kf, "ocr_inconclusive", False)]
        if not exportable:
            return True
        # المراجعة مربوطة ببصمة مجموعة اللقطات بعينها لا علم عام:
        # دفعة ليلية ثانية بلقطات مختلفة على نفس الكائن تُراجع من
        # جديد، ونفس المجموعة لا تُراجع مرتين.
        import hashlib

        digests: list[tuple[str, str]] = []
        for kf in exportable:
            frame_path = Path(images_dir) / kf.filename
            try:
                digest = hashlib.sha256(
                    frame_path.read_bytes()).hexdigest()
            except OSError:
                digest = "unreadable"
            digests.append((str(kf.filename), digest))
        review_key = tuple(sorted(digests))
        if review_key in getattr(self, "_masking_reviewed_sets", set()):
            return True
        callback = getattr(self, "masking_review_callback", None)
        if callback is None:
            # default-deny: دفعات ليلية/غير تفاعلي بلا مراجعة
            # بشرية لا يخرج مخرجها؛ التمويه الآلي وحده لا يكفي
            # للتصدير (وعد المراجعة الإلزامية قبل التصدير).
            from core.exceptions import MaskingGateError

            raise MaskingGateError(
                "لم تتم مراجعة بشرية للقطات المموّهة (تشغيل غير "
                "تفاعلي/دفعة ليلية)، فمُنع خروج المخرج. افتح "
                "المهمة تفاعليًا وراجع اللقطات وأكّد للتصدير.")
        paths = [Path(images_dir) / kf.filename for kf in exportable]
        summary = {
            "masked_lines": sum(
                int((getattr(kf, "redactions", None) or {}).get(
                    "composite_c") or 0) for kf in exportable),
            "withheld": len(keyframes) - len(exportable),
        }
        from core.exceptions import MaskingGateError

        try:
            approved = callback(paths, summary)
        except Exception as exc:               # noqa: BLE001
            raise MaskingGateError(
                "تعذّرت مراجعة اللقطات المموّهة قبل التصدير، "
                "فمُنع خروج المخرج. أعد المعالجة وراجع اللقطات.") from exc
        if not approved:
            raise MaskingGateError(
                "لم تُؤكَّد مراجعة اللقطات المموّهة، فمُنع خروج "
                "المخرج. راجع اللقطات وأكّد صراحة للتصدير.")
        reviewed = getattr(self, "_masking_reviewed_sets", None)
        if reviewed is None:
            reviewed = self._masking_reviewed_sets = set()
        reviewed.add(review_key)
        return True

    def _require_review_for_images(self, images_dir, keyframes=None):
        """بوابة مراجعة عند التصدير: استئناف/إعادة بناء بلا بناء
        خطة لا يخرجان بلا مراجعة بشرية (خصم Q10)."""
        if not getattr(self.config.document, "anonymize_names", False):
            return True
        if getattr(getattr(self.config, "rewrite", None),
                   "send_unredacted_images", False):
            return True
        frames = list(keyframes or [])
        if not frames and images_dir:
            from types import SimpleNamespace

            manifest = {}
            manifest_path = Path(images_dir).parent / "keyframes.json"
            if not manifest_path.is_file():
                manifest_path = Path(images_dir) / "keyframes.json"
            if manifest_path.is_file():
                try:
                    import json as _json

                    entries = _json.loads(
                        manifest_path.read_text(encoding="utf-8"))
                    if isinstance(entries, dict):
                        entries = entries.get("keyframes", [])
                    manifest = {
                        str(e.get("filename", "")): e
                        for e in entries if isinstance(e, dict)}
                except Exception:               # noqa: BLE001
                    manifest = {"_unreadable": {"redactions": {"x": 1}}}
            frames = []
            for path in sorted(
                    q for q in Path(images_dir).rglob("*")
                    if q.is_file() and not (q.name == "keyframes.json"
                        and q.parent == Path(images_dir))):
                    entry = manifest.get(str(path.relative_to(Path(images_dir))), manifest.get(path.name, {}))
                    frames.append(SimpleNamespace(
                        filename=str(path.relative_to(Path(images_dir))),
                        sensitive=entry.get("sensitive") or [],
                        redaction_failed=bool(
                            entry.get("redaction_failed")),
                        ocr_inconclusive=bool(
                            entry.get("ocr_inconclusive")),
                        redactions=entry.get("redactions") or {}))
        return self._require_masking_review(frames, Path(images_dir))

    def _build_plan(self, transcript, keyframes, video_path, metadata, emit,
                    images_dir=None, cancel_token=None) -> DocumentPlan:
        """يبني بنية الوثيقة — مرئيًّا، أو بإعادة صياغة، وإلا زمنيًا.

        الترتيب من الأغنى إلى الأبسط، وكل فشل يسقط إلى التالي ولا يُفشل
        المهمة: المستند الخام أفضل من لا مستند.

        1. المؤلّف المرئي (‏``ai/visual_author``): اللقطات صورًا + التفريغ
           — لنموذج محلي على الجهاز فقط؛ الصور لا تخرج أبدًا.
        2. الصياغة النصّية (‏``ai/rewriter``): التفريغ + نصّ الشاشة
           المقروء محليًا بـOCR — مسار كل مزوّد سحابي، وبلا كلام
           يُبنى من نص الشاشة وحده.
        3. المخطّط الزمني: التفريغ كما هو بين اللقطات.
        """
        title = humanize_title(video_path.stem)
        # لا نكرّر اسم الملف هنا: هو في جدول الغلاف أصلًا، وتكراره
        # يُطيل العنوان الفرعي بلا فائدة.
        subtitle = ("مستند مُولَّد من تسجيل مرئي" if metadata.has_video
                    else "مستند مُولَّد من تسجيل صوتي")
        settings = self.config.rewrite
        anonymize = getattr(self.config.document, "anonymize_names", False)
        has_text = any((s.text_clean or s.text_raw or "").strip()
                       for s in transcript.segments)
        #: ما يجب أن يعرفه المستخدم عن طريقة بناء المستند — يُلحق بتحذيرات
        #: الجودة. كان سقوط الوضع المرئي و14 دفعة خامًا يمرّان سطرًا في
        #: السجلّ وحده، والمستند يحمل وسم «ai:».
        self._plan_notes = []
        if getattr(metadata, "audio_streams", 1) > 1:
            # الاستخراج يأخذ أول مسار صوتي؛ اختيار صامت قد يضيّع كلام
            # قناة كاملة دون أن يعرف المستخدم.
            self._plan_notes.append(
                f"audio_streams: في المصدر {metadata.audio_streams} "
                "مسارات صوتية — فُرّغ المسار الافتراضي المعلن في "
                "الملف وحده؛ إن كان الكلام في مسار آخر، استخرجه "
                "ملفًا مستقلًا وأعد المعالجة")
        # أسماء مكتشفة من التفريغ والشاشة والعنوان تُحذف عند حدود
        # السحابة ولو لم يعرفها نمط التنقية وحده.
        try:
            from ai.providers import set_sensitive_names
            from video.sensitive import detect_person_names

            detected = detect_person_names(title)
            for segment in transcript.segments:
                detected += detect_person_names(
                    segment.text_clean or segment.text_raw)
            for kf in keyframes:
                detected += detect_person_names(kf.ocr_text or "")
            set_sensitive_names(detected)
        except Exception:                               # noqa: BLE001
            pass
        keyframes = self._withhold_sensitive(keyframes)
        # بوابة التمويه الصلبة عند باب المخرج نفسه (2026-12-28):
        # لقطات مستأنفة لم تمر ببوابة _run_ocr في هذه الجولة
        # (بلا ختم بصمة مطابق) تُعاد قراءتها الآن قبل أي تخطيط أو
        # إرسال أو تصيير؛ تسريب مقروء يمنع المخرج كله.
        org_accepts = bool(getattr(getattr(self.config, "rewrite", None),
                                   "send_unredacted_images", False))
        if anonymize and images_dir and not org_accepts:
            from video.masking_gate import sanitize_ocr_text, verify_final_frames

            for kf in keyframes:
                if getattr(kf, "ocr_text", ""):
                    kf.ocr_text = sanitize_ocr_text(kf.ocr_text)
            # تركيب C (إعادة معايرة D-410 2026-12-28): allowlist
            # تفريغ محاذٍ + كاشفات فئات قائمة + fail-closed، هنا
            # حيث التفريغ واللقطات والمعجم معًا قبل أي مخرج.
            # بلا تفريغ منطوق لا طبقة allowlist (كاشفات+بوابة+
            # مراجعة بشرية وحدها، حد معلن) حتى لا تُطمس الشاشة
            # كلها؛ وفشل قراءة/تركيب لقطة يحجبها لا يمرّرها.
            from video.ocr import is_available as _ocr_available

            composite_modified: list = []
            if has_text and _ocr_available():
                from core.glossary_store import split_terms
                from video.allowlist_masking import (
                    apply_composite_c_to_file,
                )
                from video.ocr import extract_text_and_words

                glossary = split_terms(
                    getattr(self.config.whisper, "glossary", "") or "")
                for kf in keyframes:
                    if (getattr(kf, "sensitive", None)
                            or getattr(kf, "redaction_failed", False)
                            or getattr(kf, "ocr_inconclusive", False)):
                        continue
                    stamp = float(getattr(kf, "timestamp", 0.0) or 0.0)
                    spoken = " ".join(
                        (s.text_clean or s.text_raw or "")
                        for s in transcript.segments
                        if s.start <= stamp + 45 and s.end >= stamp - 45)
                    if not spoken.strip():
                        continue
                    frame_path = Path(images_dir) / kf.filename
                    before_digest = ""
                    masked_lines = 0
                    try:
                        result = extract_text_and_words(frame_path)
                        if getattr(result, "failed", False):
                            raise RuntimeError("ocr_failed")
                        if not list(result[1] or []):
                            # صفر سطور مقروءة: لا قرار allowlist
                            # ممكن، وبوابة التحقق النهائية التالية
                            # هي الحكم fail-closed على البايتات.
                            continue
                        # فن المتاح: تركيب C طبقة إضافية عند وجود
                        # إشارة حساسة فعلية (اسم/قيمة مصنفة أو
                        # تمويه قائم)، لا طمس افتراضي لكل لقطة
                        # نظيفة يكسر المنتج الشغال (CI Ubuntu:
                        # 10 اختبارات pipeline). بلا إشارة: كاشفات
                        # قائمة + بوابة نهائية + مراجعة بشرية.
                        from video.sensitive import (
                            detect_person_names,
                            is_identifier,
                            scrub_sensitive_text,
                        )

                        ocr_text = str(result[0] or "")
                        sensitive_signal = bool(
                            getattr(kf, "redactions", None)
                            or detect_person_names(ocr_text)
                            or scrub_sensitive_text(
                                ocr_text, (), detect_names=False)
                            != ocr_text
                            or any(is_identifier(tok.strip(".,:;()[]"))
                                   for tok in ocr_text.split()))
                        if not sensitive_signal:
                            continue
                        before_digest = hashlib.sha256(
                            frame_path.read_bytes()).hexdigest()[:16]
                        _kept, masked_lines = apply_composite_c_to_file(
                            frame_path, list(result[1] or []),
                            transcript=spoken, glossary=glossary)
                    except Exception:               # noqa: BLE001
                        kf.redaction_failed = True
                        if "masking_gate" not in kf.sensitive:
                            kf.sensitive = list(kf.sensitive) + [
                                "masking_gate"]
                        logger.warning(
                            "تركيب C: حُجبت لقطة %s لتعذر فحصها.",
                            kf.filename)
                        continue
                    # أي تغيّر بايتات — سطور مطموسة أو محو حبر وحده —
                    # يبطل بصمة البيان المحفوظة، فيُسجَّل للتحديث بعد
                    # بوابة إعادة OCR (وإلا حُجبت اللقطة وحُذفت).
                    try:
                        after_digest = hashlib.sha256(
                            frame_path.read_bytes()).hexdigest()[:16]
                    except OSError:
                        kf.redaction_failed = True
                        after_digest = before_digest
                    if after_digest != before_digest:
                        kf.checksum = after_digest
                        kf.redactions = dict(
                            getattr(kf, "redactions", {}) or {},
                            composite_c=masked_lines)
                        composite_modified.append(kf)
            gate = verify_final_frames(keyframes, Path(images_dir),
                                       strict_missing=False,
                                       proven_ok_without_ocr=True)
            if gate.withheld:
                withheld_ids = {id(k) for k in gate.withheld}
                keyframes = [k for k in keyframes
                             if id(k) not in withheld_ids]
                self._plan_notes.append(
                    f"privacy: بوابة التمويه حجبت {len(gate.withheld)} "
                    "لقطة تعذّرت إعادة قراءتها بعد التمويه عن المستند")
            # بصمات اللقطات التي عدّلها تركيب C تُحفظ في البيان بعد
            # نجاح إعادة OCR عليها، وإلا حجبتها بوابة التصدير لعدم
            # تطابق البصمة وحذفها التطهير رغم سلامتها (PR #141).
            surviving = {id(k) for k in keyframes}
            persist_masked_frame_manifest(
                Path(images_dir),
                [k for k in composite_modified if id(k) in surviving])
            # مراجعة بشرية قبل التصدير (تركيب C، D-404): اللقطات
            # بعد كل الطبقات تُعرض على الإنسان ويؤكد صراحة؛ رفض
            # أو تعذر في المسار التفاعلي = لا مخرج.
            self._require_masking_review(keyframes, Path(images_dir))
        # بوابة Q5 (2026-12-28): واجهة «معين» نفسها في تسجيل شاشة
        # تلوث لا مشهد فعلي — لقطاتها تُحجب قبل أي تخطيط/إرسال/
        # نص شاشة، وتُسمى في ملاحظات الخطة؛ وكلها واجهة = منع.
        from core.exceptions import FeatureGateError
        from core.feature_gates import partition_maeen_ui_frames

        keyframes, contaminated = partition_maeen_ui_frames(keyframes)
        contaminated_count = len(contaminated)
        if contaminated_count:
            stamps = "، ".join(
                f"{int(k.timestamp) // 60}:{int(k.timestamp) % 60:02d}"
                for k in contaminated[:8])
            self._plan_notes.append(
                f"screen_gate: حُجبت {contaminated_count} لقطة واجهة "
                f"«معين» عن المخرج ({stamps}) — المشهد الفعلي وحده "
                "يخرج")
            logger.info(
                f"بوابة تسجيل الشاشة: حُجبت {contaminated_count} لقطة "
                f"واجهة معين ({stamps})")
            if not keyframes and getattr(metadata, "has_video", False):
                raise FeatureGateError(
                    "بوابة تسجيل الشاشة: كل لقطات التسجيل واجهة "
                    "«معين» نفسها ولا مشهد فعلي فيها — مُنع خروج "
                    "مخرج ملوث؛ سجّل الشاشة المقصودة ثم أعد "
                    "المعالجة.")
        try:
            from ai.providers import set_response_dump_dir

            set_response_dump_dir(Path(images_dir).parent if images_dir else None)
        except Exception:                                   # noqa: BLE001
            pass

        from ai.providers import FatalProviderError

        if settings.enabled:
            provider = None
            try:
                from ai.providers import provider_from_settings

                provider = provider_from_settings(settings)
                if not provider.is_available():
                    raise RuntimeError(
                        f"المزوّد «{provider.info.label_ar}» غير متاح.")
            except Exception as exc:
                reason = str(exc).strip() or type(exc).__name__
                logger.warning(f"تعذّرت إعادة الصياغة — السبب: {reason}")
                self._plan_notes.append(
                    f"ai_unavailable: تعذّرت إعادة الصياغة ({reason[:160]}) — "
                    "المستند نصٌّ خام")
                emit(Stage.MATCHING, 0.85,
                     f"تعذّرت إعادة الصياغة ({reason[:120]}) — "
                     "المتابعة بالنص الخام")
                provider = None

            if (provider is not None and not provider.info.is_local
                    and getattr(settings, "send_images", False)):
                # إعداد محفوظ من قبل قرار النص-فقط: لا يُحترم سحابيًا.
                logger.info(
                    "الصور لا تُرسل إلى مزوّد سحابي — قُرئت محليًا "
                    "والصياغة من نص التفريغ ونص الشاشة فقط.")
            if (provider is not None and provider.info.is_local
                    and getattr(settings, "send_images", True)
                    and images_dir is not None):
                from ai.visual_author import VisualAuthor, VisualAuthorConfig

                # محلي فقط (شرط الدخول أعلاه): اللقطات لا تغادر الجهاز،
                # فلا حجب إرسال هنا — الحجب عن المستند نفسه تمّ في
                # ``_withhold_sensitive`` قبل هذا الموضع.
                sent = list(keyframes)
                if VisualAuthor.usable(provider, sent):
                    emit(Stage.MATCHING, 0.1, "كتابة المستند من لقطات الشاشة والكلام…")
                    try:
                        author = VisualAuthor(provider, VisualAuthorConfig(
                            max_images_per_call=getattr(settings, "max_images_per_call", 12),
                            # ردٌّ بـ16000 رمز يستغرق دقائق؛ 300 ث كانت تقطعه.
                            timeout_seconds=max(600, settings.timeout_seconds),
                            glossary=self.config.whisper.glossary or "",
                            anonymize_names=anonymize))
                        plan = author.build_plan(
                            transcript, sent, Path(images_dir), title, "",
                            duration_seconds=metadata.duration_seconds,
                            progress_callback=lambda f, m: emit(
                                Stage.MATCHING, 0.1 + f * 0.8, m),
                            cancel_token=cancel_token)
                        logger.info(f"كُتب المستند مرئيًّا محليًّا عبر "
                                    f"{plan.generated_by} "
                                    f"({author.images_sent} لقطة قُرئت على الجهاز)")
                        return self._finish_screen_plan(
                            plan, transcript, keyframes, metadata,
                            contaminated_count)
                    except FatalProviderError:
                        raise               # لا نُكمل بنصّ خام بعد نفاد الرصيد
                    except Exception as exc:
                        if type(exc).__name__ == "PipelineCancelledError":
                            raise           # إلغاء المستخدم لا سقوط لبديل
                        reason = str(exc).strip() or type(exc).__name__
                        if getattr(exc, "provider_unreachable", False):
                            # مصافحة TLS قاطعة: الصياغة النصية بنفس المزوّد
                            # ستفشل بالسبب نفسه في كل دفعة (2026-12-24).
                            # للمخطّط الزمني مباشرة، والسبب معلن لا صامت.
                            logger.warning(
                                f"تعذّر الوضع المرئي والاتصال بالمزوّد مستحيل "
                                f"بهذا الإعداد — بلا صياغة نصية. السبب: {reason}")
                            self._plan_notes.append(
                                f"ai_unavailable: تعذّر الاتصال بالمزوّد "
                                f"({reason[:200]}) — المستند من المخطّط الزمني")
                            emit(Stage.MATCHING, 0.15,
                                 f"تعذّر الاتصال بالمزوّد ({reason[:100]}) — "
                                 "بناء محلي")
                            provider = None
                        else:
                            logger.warning(
                                f"تعذّر الوضع المرئي — المتابعة بالصياغة النصّية. السبب: {reason}")
                            self._plan_notes.append(
                                f"ai_visual: تعذّر الوضع المرئي ({reason[:160]}) — "
                                "كُتب المستند بالصياغة النصّية")
                            emit(Stage.MATCHING, 0.15,
                                 f"تعذّر الوضع المرئي ({reason[:100]}) — صياغة نصّية")
                elif keyframes:
                    logger.info(f"المزوّد المحلي «{provider.info.name}» لا يقرأ "
                                "الصور — صياغة نصّية من التفريغ ونص الشاشة.")

            # بلا كلام مسموع: نص الشاشة المقروء محليًا هو المصدر، فيُبنى
            # منه تفريغٌ اصطناعي بزمن كل لقطة لتصوغه الصياغة النصية —
            # كان هذا المسار حكرًا على المؤلّف المرئي السحابي قبل قرار
            # النص-فقط، ولا يجوز أن يضيع تسجيل الشاشة الصامت معه.
            rewrite_transcript = transcript
            if (provider is not None and not has_text
                    and not provider.info.is_local):
                # Q9: صامت = صفر خصم. إعادة صياغة غير محلية (مُدارة أو
                # بمفتاح سحابي) على مصدر بلا كلام تخصم/تكلّف بلا مقابل
                # معلن — يُبنى من اللقطات محليًا ويُقال ذلك صراحة.
                self._plan_notes.append(
                    "silent_source: لا كلام مسموع — لم تُستعمل إعادة "
                    "الصياغة غير المحلية حتى لا يُخصم عن مصدر صامت؛ "
                    "المستند من اللقطات ونص الشاشة محليًا")
                provider = None
            if provider is not None and not has_text:
                # Q9: صامت = صفر خصم وإعلان صريح وخطوات مصدرها الشاشة،
                # لا منع الصياغة النصية نفسها: قرار النص-فقط 2026-12-25
                # أن خطة التسجيل الصامت تُبنى سحابيًا من نص OCR وحده،
                # ومنعها أسقط العقد وحجب مخرجًا نظيفًا (CI ‏PR #140).
                # صفر الخصم عقدُه charge_violations/الخادم، لا إلغاء
                # المعالجة التي طلبها المستخدم وفعّلها.
                self._plan_notes.append(
                    "silent_source: لا كلام مسموع — الخطة من نص الشاشة "
                    "المقروء محليًا وحده، وصفر خصم عن مصدر صامت")
            if provider is not None and not has_text:
                from config.schemas import AudioSegment, TranscriptionResult

                screen_segments = [
                    AudioSegment(
                        id=index + 1, start=kf.timestamp,
                        end=kf.timestamp + 1.0,
                        text_raw=(kf.ocr_text or "").strip(),
                        text_clean=(kf.ocr_text or "").strip())
                    for index, kf in enumerate(keyframes)
                    if (kf.ocr_text or "").strip()]
                if screen_segments:
                    rewrite_transcript = TranscriptionResult(
                        language=transcript.language or "ar",
                        full_text_raw="\n".join(
                            s.text_raw for s in screen_segments),
                        full_text_clean="\n".join(
                            s.text_clean for s in screen_segments),
                        segments=screen_segments, words=[],
                        engine={"name": "ocr-local"})
                    has_text = True
                    logger.info(
                        "لا كلام مسموع — الصياغة النصية من نص الشاشة "
                        f"المقروء محليًا ({len(screen_segments)} لقطة).")

            if provider is not None and has_text:
                emit(Stage.MATCHING, 0.1, "إعادة صياغة النص…")
                try:
                    from ai.rewriter import RewriteConfig, TranscriptRewriter

                    rewriter = TranscriptRewriter(
                        provider,
                        RewriteConfig(enabled=True, provider=settings.provider,
                                      model=settings.model,
                                      batch_chars=settings.batch_chars,
                                      make_outline=settings.make_outline,
                                      timeout_seconds=settings.timeout_seconds,
                                      glossary=self.config.whisper.glossary or "",
                                      anonymize_names=anonymize))
                    plan = rewriter.build_plan(
                        rewrite_transcript, keyframes, title, subtitle,
                        lambda f, m: emit(Stage.MATCHING, 0.1 + f * 0.8, m),
                        cancel_token=cancel_token)
                    if rewrite_transcript is not transcript:
                        # خطوات الصامت مصدرها نص الشاشة المقروء محليًا
                        # (مقاطع OCR الاصطناعية) — تُختم كذلك لتمييزها
                        # عن خطوة مخترعة في بوابة Q9.
                        for section in plan.sections:
                            for block in section.blocks:
                                if block.kind == "step" and block.segment_ids:
                                    block.source = "screen"
                    logger.info(f"أُعيدت الصياغة عبر {plan.generated_by}")
                    raw, total = rewriter.raw_batches, rewriter.total_batches
                    if raw:
                        self._plan_notes.append(
                            f"ai_raw_batches: {raw} من {total} قسمًا بقي نصًّا خامًا "
                            f"لأن ردّ النموذج لم يُستعمل ({rewriter.last_failure[:120]}) "
                            "— الردود محفوظة في ai_debug")
                    return self._finish_screen_plan(
                        plan, transcript, keyframes, metadata,
                        contaminated_count)
                except FatalProviderError:
                    raise
                except Exception as exc:
                    if type(exc).__name__ == "PipelineCancelledError":
                        raise               # إلغاء المستخدم لا سقوط لبديل
                    # السبب يُعرض في الواجهة لا في السجلّ وحده: المستخدم
                    # الذي يرى «تعذّرت» بلا سبب لا يستطيع فعل شيء، والمستخدم
                    # الذي يرى «مفتاح غير صالح» يُصلحها في دقيقة.
                    reason = str(exc).strip() or type(exc).__name__
                    logger.warning(
                        f"تعذّرت إعادة الصياغة — المتابعة بالنص الخام. السبب: {reason}")
                    self._plan_notes.append(
                        f"ai_unavailable: تعذّرت إعادة الصياغة ({reason[:160]}) — "
                        "المستند نصٌّ خام")
                    emit(Stage.MATCHING, 0.85,
                         f"تعذّرت إعادة الصياغة ({reason[:120]}) — "
                         "المتابعة بالنص الخام")

        emit(Stage.MATCHING, 0.9, "بناء بنية المستند…")
        if not settings.enabled:
            self._plan_notes.append(
                "local_plan: إعادة الصياغة معطّلة — الدليل محلي من "
                + ("التفريغ واللقطات، والخطوات الأمرية مرقّمة كما قيلت"
                   if keyframes else
                   "تفريغ التسجيل الصوتي وحده، والنص كما قيل"))
        return self._finish_screen_plan(
            self.planner.build(transcript, keyframes, title, subtitle),
            transcript, keyframes, metadata, contaminated_count)


def _study_reuse_blocker(stored, fingerprint: str):
    """سبب رفض إعادة استعمال حزمة محفوظة — أو ``None`` إن صلحت.

    الحزمة الناقصة لا تُعاد: تشغيل 1.15.1 خرج بمسردٍ وحده بعد ردٍّ مقطوع،
    وإعادته كما هي تجعل الإصلاح لا يصل أبدًا إلى تلك المهمّة.
    """
    if not stored.fingerprint:
        return "بلا بصمة (قبل 1.19.1)"
    if stored.fingerprint != fingerprint:
        return "تغيّر التفريغ أو الخطة أو الإعداد أو الموجّه"
    if stored.failures:
        return f"ناقصة — تعذّرت {len(stored.failures)} دفعة"
    if stored.is_empty():
        return "فارغة"
    return None
