"""مُصيِّرات إضافية فوق ``plan.json`` — صيغة إخراج لكل جمهور.

**لماذا هنا بالضبط.** ``DocumentPlan`` عقدٌ مستقل عن صيغة الإخراج
(انظر ``config/schemas``): أقسامٌ وعناوين وملخّصات وكتلٌ نصّية وصور
بتوقيتاتها، مع ``segment_ids`` لكل كتلة. مولّد Word ليس إلا **مُصيِّرًا
واحدًا** لهذا العقد. فكل صيغة أخرى — صفحة ويب، شرائح، فصول فيديو —
مُصيِّرٌ آخر فوق البيانات نفسها، لا مسارًا جديدًا في الـ pipeline.

النتيجة العملية: إضافة صيغة لا تلمس التفريغ ولا كشف المشاهد ولا
المُخطِّط، و``--rebuild`` يُنتجها كلّها في ثوانٍ من خطة محفوظة بدل
ساعات إعادة معالجة.

**عقد الفشل — منقول حرفيًا من ``document/subtitles``:** هذه مخرجات
إضافية لا شروط نجاح. مُصيِّر يسقط يُسجَّل ويُتخطّى، والبقية تُكتب،
والمهمة تنجح. مستند Word وحده هو المخرج الذي يُفشل فشلُه المهمة.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from config.schemas import DocumentPlan, TranscriptionResult, VideoMetadata
from utils.logger import logger


@dataclass
class ExportContext:
    """كل ما قد يحتاجه أي مُصيِّر — يُبنى مرة ويُمرَّر للجميع.

    ``base_path`` مسار مستند Word نفسه، ومنه تُشتقّ أسماء الأخوة
    بـ ``with_suffix``. هذا يضمن أن كل مخرجات المهمة تحمل الاسم نفسه
    باختلاف الامتداد وحده — كما تفعل ملفات الترجمة اليوم.
    """
    plan: DocumentPlan
    metadata: VideoMetadata
    images_dir: Path
    base_path: Path
    #: مستند Word المولَّد. مصدرُ مُصيِّر PDF، وقد يغيب في مسار
    #: ``--transcript-only`` فيتخطّى نفسه بدل أن يسقط.
    docx_path: Optional[Path] = None
    #: التفريغ الخام. ``None`` مقبول: المُصيِّر الذي يحتاجه يتخطّى نفسه.
    transcript: Optional[TranscriptionResult] = None
    #: ملف المصدر الأصلي — يستعمله مُصيِّر HTML لربط المشغّل بالتوقيتات.
    source_media: Optional[Path] = None
    #: ``config.document`` كما هو. الخط والشعار وإظهار التوقيتات
    #: قرارات عرضٍ يشترك فيها كل المُصيِّرات.
    document_config: object = None
    options: Dict[str, object] = field(default_factory=dict)
    #: توكن إلغاء المهمة: يُفحص قبل كل صيغة وداخل المصدّرات الطويلة.
    cancel_token: object = None

    @property
    def anonymize(self) -> bool:
        return bool(getattr(self.document_config, "anonymize_names", True))

    @property
    def show_screen_text(self) -> bool:
        # D-234: HTML كان يعرض «نصّ الشاشة» دائمًا متجاهلًا المفتاح
        # الذي يحترمه Word — إطفاؤه يعني صفر نص شاشة في كل صيغة.
        return bool(getattr(self.document_config,
                            "show_screen_text", False))

    @property
    def withhold(self) -> bool:
        return bool(getattr(self.document_config,
                            "withhold_sensitive_screens", True))

    def sibling(self, suffix: str) -> Path:
        """مسار أخٍ للمستند بامتداد آخر: ``محاضرة.docx`` ⇒ ``محاضرة.html``."""
        return self.base_path.with_suffix(suffix if suffix.startswith(".")
                                          else f".{suffix}")


def sanitized_context(ctx: "ExportContext") -> "ExportContext":
    """سياق منقّى النصّ ومحروس اللقطات — حدّ كل مصدّر ولو استُدعي مباشرة.

    البيان يُفرض إن وُجد بجوار مجلد الصور، أو دائمًا حين يطلب المستدعي
    ``options["privacy_manifest_required"]`` (مهمة/إعادة بناء/دمج).
    """
    from dataclasses import replace

    from document.privacy import (
        gate_plan_figures,
        scrub_metadata,
        scrub_plan,
        scrub_study_pack,
        scrub_transcript,
    )

    if ctx.options.get("_sanitized"):
        return ctx
    # خطة/ميتاداتا غائبة: المُصيِّر الذي يحتاجها يسقط معزولًا كعقد
    # الفشل، لا أن تسقط التنقيةُ كلَّ الصيغ قبل بدء أيٍّ منها.
    plan = (scrub_plan(ctx.plan, anonymize=ctx.anonymize)
            if ctx.plan is not None else None)
    if plan is not None:
        job_dir = Path(ctx.images_dir).parent
        plan, _dropped = gate_plan_figures(
            plan, job_dir, Path(ctx.images_dir),
            anonymize=ctx.anonymize, withhold=ctx.withhold,
            manifest_required=bool(
                ctx.options.get("privacy_manifest_required")),
            show_screen_text=ctx.show_screen_text)
    options = dict(ctx.options)
    options["_sanitized"] = True
    if options.get("study_pack") is not None:
        options["study_pack"] = scrub_study_pack(
            options["study_pack"], anonymize=ctx.anonymize)
    return replace(
        ctx, plan=plan, options=options,
        metadata=(scrub_metadata(ctx.metadata, anonymize=ctx.anonymize)
                  if ctx.metadata is not None else None),
        transcript=(scrub_transcript(ctx.transcript,
                                     anonymize=ctx.anonymize)
                    if ctx.transcript is not None else None))


#: ``اسم الصيغة -> دالة تكتب الملف وتعيد مساره (أو None إن تخطّت نفسها)``
Exporter = Callable[[ExportContext], Optional[Path]]

_REGISTRY: Dict[str, Exporter] = {}


def register(name: str, exporter: Exporter) -> None:
    _REGISTRY[name.lower()] = exporter


def unavailable_reason(name: str) -> str:
    """لماذا لا تُخرَج هذه الصيغة على هذا الجهاز — أو "" إن كانت متاحة.

    1.26.1: صيغتان تعتمدان على ما هو خارج البرنامج (‏PDF على Word أو
    LibreOffice، والشرائح على python-pptx). غيابه كان يُرجع ``None`` بصمت:
    المعلّم اختار الصيغة فلم يجد ملفها ولا سببًا خارج السجلّ التقني. هذا
    الفحص مصدرٌ واحد تسأله الواجهة عند العرض والمعالجةُ عند الإخراج.

    كل مُصيِّر يعلن شرطه بنفسه (خاصية ``unavailable_reason`` على دالّته)،
    فمُصيِّرٌ يُسجَّل لاحقًا بلا اعتماد خارجي لا يُتخطّى بالاسم. الفحص رخيص
    عمدًا (مسارات وسجلّ ويندوز) لأنه يُستدعى عند بناء النافذة.
    """
    _load_builtins()
    key = (name or "").strip().lower().lstrip(".")
    if key not in _REGISTRY:
        return f"صيغة إخراج غير معروفة: {key or 'فارغة'}"
    return _exporter_unavailable(_REGISTRY.get(key))


def _exporter_unavailable(exporter: Optional[Exporter]) -> str:
    check = getattr(exporter, "unavailable_reason", None)
    if check is None:
        return ""
    try:
        return check() or ""
    except Exception as exc:
        # فحصٌ معطوب لا يمنع المحاولة: المُصيِّر نفسه معزول أصلًا
        logger.debug(f"تعذّر فحص توفّر الصيغة: {exc}")
        return ""


def available_formats() -> List[str]:
    _load_builtins()
    return sorted(_REGISTRY)


_LOADED = False


def _load_builtins() -> None:
    """يستورد المُصيِّرات المدمجة عند أول حاجة.

    الاستيراد كسولٌ عمدًا: ``python-pptx`` قد تكون غائبة، و``lxml``
    ثقيلة. استيرادها عند الإقلاع يُبطئ فتح البرنامج لمن لا يستعمل هذه
    الصيغ أصلًا — وهو الحال الافتراضي.
    """
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    from document.exporters import (  # noqa: F401
        chapters_export,
        html_export,
        infographic_export,
        pdf_export,
        pptx_export,
        scorm_export,
        study_export,
        transcript_text_export,
    )


def write_exports(ctx: ExportContext,
                  formats: List[str],
                  failures: Optional[List[str]] = None,
                  unavailable: Optional[Dict[str, str]] = None,
                  failure_reasons: Optional[Dict[str, str]] = None,
                  skipped: Optional[Dict[str, str]] = None
                  ) -> List[Path]:
    """يشغّل المُصيِّرات المطلوبة ويعيد مسارات ما كُتب فعلًا.

    كل مُصيِّر معزول: استثناؤه يُسجَّل ولا يتسرّب. الترتيب محفوظ كما
    طلبه المستخدم، والتكرار يُسقَط. ``failures`` (اختياري) يُجمَع فيه اسم
    كل صيغة تعذّرت، فيُقال للمستخدم بدل أن يبقى في السجلّ التقني وحده.
    ``unavailable`` (اختياري) يُجمَع فيه ‏``{الصيغة: السبب}`` لكل صيغة
    يغيب اعتمادها الخارجي — تُتخطّى ولا تُعدّ عطلًا، لكن سببها يصل.
    """
    _load_builtins()
    from document.privacy import check_cancel

    if getattr(ctx, "cancel_token", None) is None:
        try:
            from ai.providers import current_cancel_token
            ctx.cancel_token = current_cancel_token()
        except Exception:
            pass
    check_cancel(ctx.cancel_token)
    ctx = sanitized_context(ctx)
    written: List[Path] = []
    seen: set[str] = set()
    for raw in formats or []:
        name = (raw or "").strip().lower().lstrip(".")
        if not name or name in seen:
            continue
        seen.add(name)
        check_cancel(ctx.cancel_token)
        exporter = _REGISTRY.get(name)
        if exporter is None:
            logger.warning(f"صيغة إخراج غير معروفة، تُخطّت: {name}")
            if failures is not None:
                failures.append(name)
            if failure_reasons is not None:
                failure_reasons[name] = "صيغة إخراج غير معروفة"
            continue
        from licensing.app_gate import export_allowed, upgrade_message

        if not export_allowed(name):
            reason = upgrade_message(name)
            logger.info(f"صيغة «{name}» خارج الباقة: {reason}")
            if unavailable is not None:
                unavailable[name] = reason
            continue
        reason = _exporter_unavailable(exporter)
        if reason:
            logger.info(f"صيغة «{name}» غير متاحة على هذا الجهاز: {reason}")
            if unavailable is not None:
                unavailable[name] = reason
            continue
        path = None
        try:
            path = exporter(ctx)
            check_cancel(ctx.cancel_token)
        except Exception as exc:
            if type(exc).__name__ == "PipelineCancelledError":
                if path is not None:
                    from document.trial_mark import requires_mark
                    if requires_mark(Path(path)):
                        Path(path).unlink(missing_ok=True)
                raise
            # مخرج إضافي لا شرط نجاح — انظر عقد الفشل في مقدّمة الوحدة.
            logger.warning(f"تعذّر إخراج «{name}»: {exc}")
            if failures is not None:
                failures.append(name)
            if failure_reasons is not None:
                failure_reasons[name] = str(exc)
            continue
        if path is None and skipped is not None:
            # تخطٍّ صامت (فصول أقل من 3، بلا أقسام…) يُعلن للمستخدم
            # بدل أن يبحث عن ملف لم يُكتب.
            skipped[name] = "لا محتوى كافٍ لهذه الصيغة في هذا المستند"
        if path is not None:
            from document.trial_mark import mark_file, requires_mark

            # fail-closed: باقة موسومة وفشل الوسم = لا تسليم. كان
            # الفشل يُبتلع ويخرج HTML/PPTX/SCORM نظيفًا بلا علامة.
            if requires_mark(Path(path)) and not mark_file(Path(path)):
                logger.warning(
                    f"حُجب مخرج «{name}»: تعذّر وضع العلامة المائية "
                    "المطلوبة لباقة المستخدم.")
                Path(path).unlink(missing_ok=True)
                if failures is not None:
                    failures.append(name)
                continue
            written.append(Path(path))
    if written:
        logger.info("مخرجات إضافية: " + "، ".join(p.name for p in written))
    return written

