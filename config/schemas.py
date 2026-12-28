"""عقود البيانات. أي تغيير غير متوافق يستوجب رفع ``schema_version`` + ADR."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from pydantic import (
    BaseModel,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from version import CONFIG_SCHEMA_VERSION

SCHEMA_VERSION = CONFIG_SCHEMA_VERSION

#: نسخة خوارزمية فحص/تمويه اللقطات (أسماء/وجوه/شبكة/شريط أحمر/حساس).
#: تُختم في بيان كل لقطة عند فحصها (``redaction_algorithm``) وتشترطها
#: بوابة الخروج حرفيًا: بيانٌ خُتم بنسخة أقدم — أو بلا ختم أصلًا كما
#: كل مهام ما قبل هذا الحقل — إثباتُه باطل ولو تطابقت بصمة بايتاته
#: وأعلامه، لأن خوارزمية الأمس فوّتت ما تلتقطه اليوم (T-03 حيًّا على
#: v1.30.25: إعادة بناء وثقت بعلامة redacted قديمة فخرج وجهان واسم
#: شريط أحمر رغم إصلاح PR #129؛ وv1.30.26: قطعة عنابية جزئية وأحرف
#: أفاتار شبكة/حساب نجت من حرّاس 4.0.0؛ وv1.30.27: أفاتار أحرف
#: أولى في شبكة مشاركين نجا لأن كشفه كان مشروطًا بقراءة OCR بشكل
#: [A-Z]{2,3}). أي تغيير في حرّاس التمويه يرفع هذه النسخة فيُعاد
#: فحص/تمويه اللقطات القائمة أو تُحجب.
#: ‏6.0.0 (2026-12-26): طرفا الشريط العلوي دائمًا (شارة RTL يسارًا
#: بلا قطعة انتحال) وفشل فتح الصورة يرمي في strict بدل التخطي الصامت.
#: ‏7.0.0 (2026-12-26): أفاتار قرص فاتح صغير في شبكة مشاركين
#: (T-03 v1.30.27) — حافة شعاعية خفيفة التباين ورمز 1–3 أحرف بأي
#: حالة؛ لقطات مختومة 6.0.0 تُعاد فحصها عند إعادة البناء.
#: ‏8.0.0 (2026-12-26 مراجعة مستقلة): عتبة حافة القرص 8 لا 14
#: (قرص أضعف من عينة الجهاز كان يسرّب) وأحرف بارتفاع 8px فأكثر
#: لا 12 (شبكة كثيفة)؛ ختم 7.0.0 باطل كسابقيه.
#: ‏9.0.0 (2026-12-26 تكامل 05:13): توحيد حمايتي فرعين متوازيين —
#: كشف قرص بكسلي مستقل عن OCR وإزاحات مركز القراءة المقسومة، مع
#: الحافة الشعاعية بعتبة 8 وأحرف 1–3 بأي حالة من 8.0.0؛ أي ختم
#: أقدم (بما فيه 8.0.0 و6.0.0 المتوازية) باطل فيُعاد الفحص/التمويه.
#: ‏11.0.0 (2026-12-26، حزمة D-234+D-244): شريط اسم نصي ملاصق لأفاتار صغير
#: يُغطّى بالبكسل ولو فات OCR قراءته (T-60 على v1.30.29: الاسم
#: كاملًا ظاهر والأحرف مموّهة) ووسوم دور عربية («المقدم…»)؛
#: ختم 9.0.0 باطل فيُعاد فحص/تمويه اللقطات القائمة.
#: ولوحة اسم سفلية (D-244، دُمجت مع D-234 في 11.0.0): لوحة اسم سفلية داكنة بنص فاتح تُغطّى
#: بكسليًا بلا اعتماد على قراءة OCR لأبيض على أسود (جهاز ثالث
#: v1.30.29: «المقدم أحمد التجريبي» خرج غير مموه في DOCX)؛ ختم
#: 9.0.0 باطل فيُعاد فحص اللقطات القائمة عند إعادة البناء.
#: ‏12.0.0 (2026-12-26، D-302/D-304): وسم دور + اسم مشوّه خارج القوائم
#: يُحذف نصًا وهندسةً بترتيب RTL، وأفاتار صغير (قطر 40+) بحرف عربي
#: يُغطّى كاملًا بحافته، وكشف وجه أفاتار صغير بتكبير 3×؛ ختم 11.0.0
#: باطل فيُعاد فحص/تمويه اللقطات القائمة.
#: ‏13.0.0 (2026-12-27، D-372): قرص أفاتار أصغر من 40 أو مقصوص
#: بحافة الإطار أسفل يسار نجا بحافته وحرفه على v1.30.31؛ الحدّ 28
#: وهندسة القصّ مرخاة وهامش الصندوق 14٪/6px؛ ختم 12.0.0 باطل.
#: ‏14.0.0 (2026-12-27، D-389/B1): شريط وسم دور قصير على لوحة
#: فاتحة («ت | سات | المقدمة») نجا بحافة قرصه الصغير وحرفه والوسم
#: على v1.30.32؛ الشريط كله بصندوق اتحاد موسّع وscrub بأي ترتيب
#: بصري؛ ختم 13.0.0 باطل فيُعاد فحص اللقطات القائمة.
#: ‏15.0.0 (2026-12-28، بوابة التمويه الصلبة بأمر محمد): وسوم دور
#: إنجليزية (Instructor/Student/Presenter…) في التمويه الأول، ثم
#: فحص OCR أخير على اللقطة النهائية بعد التمويه يمنع خروج المخرج
#: كله إن بقي اسم/رقم/بريد/هاتف مقروءًا (Q10 على v1.30.33)،
#: وتنقية ocr_text بالكاشف نفسه (B1 «سات»)؛ ختم 14.0.0 باطل
#: فيُعاد فحص/تمويه اللقطات القائمة وبوابتها.
REDACTION_ALGORITHM_VERSION = "15.0.0"


class VideoMetadata(BaseModel):
    """ميتاداتا المصدر — فيديو أو صوت.

    ``has_video=False`` يصف ملفًا صوتيًا خالصًا (‏mp3، m4a، wav…). عندها
    تكون الأبعاد ومعدّل الإطارات أصفارًا بلا معنى، ويتخطّى الـ pipeline
    كشف المشاهد واستخراج الصور، فيخرج مستند نصّي منسّق بلا لقطات.
    القيود الموجبة تبقى مفروضة على الفيديو حيث تعني شيئًا.
    """
    schema_version: str = SCHEMA_VERSION
    filename: str
    path: Path
    duration_seconds: float = Field(..., gt=0)
    width: int = Field(..., ge=0)
    height: int = Field(..., ge=0)
    fps: float = Field(..., ge=0)
    codec: str
    has_audio: bool
    has_video: bool = True
    audio_sample_rate: Optional[int] = None
    #: عدد المسارات الصوتية؛ الاستخراج يأخذ الأول ويُعلن ذلك إن تعددت.
    audio_streams: int = 1
    #: ترتيب المسار الصوتي المختار بين المسارات الصوتية (الافتراضي).
    audio_stream_index: int = 0
    # الدوران المصرَّح به في الحاوية؛ OpenCV يتجاهله فنصححه يدويًا
    rotation: int = 0
    stored_width: Optional[int] = None
    stored_height: Optional[int] = None
    nb_frames: Optional[int] = None

    @model_validator(mode="after")
    def _video_dimensions_are_positive(self) -> "VideoMetadata":
        """الأبعاد ومعدّل الإطارات إلزامية موجبة **للفيديو فقط**.

        إسقاط القيد كليًا كان سيسمح بفيديو أبعاده صفر يمرّ إلى كاشف
        المشاهد؛ وإبقاؤه مطلقًا يمنع الملفات الصوتية. الشرط هنا يفرّق.
        """
        if self.has_video and not (self.width > 0 and self.height > 0
                                   and self.fps > 0):
            raise ValueError(
                "أبعاد الفيديو ومعدّل إطاراته يجب أن تكون موجبة "
                "(أو اضبط has_video=False لمصدر صوتي).")
        return self

    # JSON يحمل str؛ الذاكرة تحمل Path — كما تنص ملاحظة v1.1
    @field_validator("path", mode="before")
    @classmethod
    def _coerce_path(cls, v: Any) -> Path:
        return Path(v) if not isinstance(v, Path) else v

    @field_serializer("path")
    def _dump_path(self, v: Path) -> str:
        return str(v)


class WordTimestamp(BaseModel):
    word: str
    start: float
    end: float
    probability: Optional[float] = None


class AudioSegment(BaseModel):
    id: int
    start: float
    end: float
    text_raw: str
    text_clean: str
    words: List[WordTimestamp] = Field(default_factory=list)
    #: اسم المتحدّث المعروض («المعلّم»، «طالب 1») — 1.28.0، ``audio/diarization``.
    #: ``None`` حين لا يُفعَّل التمييز أو لم يُعثر إلا على صوت واحد.
    speaker: Optional[str] = None

    @field_validator("end")
    @classmethod
    def _end_after_start(cls, v: float, info) -> float:
        start = info.data.get("start")
        if start is not None and v < start:
            raise ValueError(f"end ({v}) يجب ألا يسبق start ({start})")
        return v


class TranscriptionCheckpoint(BaseModel):
    """تقدّمُ تفريغٍ لم يكتمل، محفوظًا على القرص.

    سبب وجوده مقيس: التفريغ 85٪ من زمن التشغيل، ومحاضرة ثلاث ساعات
    تستغرق نحو أربع ساعات ونصف على جهاز المستخدم. والاستئناف اليوم على
    مستوى **المرحلة** لا داخلها — أي أن انقطاع كهرباء أو إعادة تشغيل
    ويندوز في الساعة الرابعة يُضيع الأربع كلّها ويبدأ من الصفر.

    ما يُحفظ هو المقاطع **الخام قبل إعادة التشكيل**: الطيّ والقسمة
    يُطبَّقان على القائمة المجموعة في النهاية لا على كل جزء وحده، وإلا
    فاتت حلقةُ تكرار تقع على حدّ الاستئناف بالضبط.

    ``resume_at`` نهاية آخر مقطع محفوظ، وهي حدّ قطعٍ **دقيق**: الصوت
    يُقصّ عندها تمامًا، فلا يتكرّر مقطع ولا يسقط — وهو شرط ADR-010.
    """
    schema_version: str = SCHEMA_VERSION
    processing_fingerprint: str = ""
    #: مدة الصوت الكاملة — التقدّم بعد الاستئناف يُحسب عليها لا على البقية.
    audio_seconds: float = 0.0
    resume_at: float = 0.0
    segments: List[AudioSegment] = Field(default_factory=list)
    words: List[WordTimestamp] = Field(default_factory=list)


class TranscriptionResult(BaseModel):
    schema_version: str = SCHEMA_VERSION
    language: str
    full_text_raw: str
    full_text_clean: str
    segments: List[AudioSegment] = Field(default_factory=list)
    words: List[WordTimestamp] = Field(default_factory=list)
    engine: Dict[str, Any] = Field(default_factory=dict)


class KeyframeMetadata(BaseModel):
    image_id: int
    timestamp: float
    filename: str
    scene_id: int
    change_score: float
    width: int
    height: int
    selection_reason: str
    checksum: Optional[str] = None
    # نص الشاشة عبر OCR (video/ocr.py) — اختياري، فارغ إن كان معطّلًا في
    # الإعداد أو Tesseract غير مثبَّت أو لم يُعثر على نص. حقل جديد بقيمة
    # افتراضية: مهمة قديمة تُستأنف من keyframes.json محفوظ قبله تُحمَّل
    # بلا مشكلة، وحقلها هذا فارغ ببساطة.
    ocr_text: str = ""
    #: مرّت اللقطة بإخفاء الأسماء (``video/redact``) — وإن لم يُعثر فيها
    #: على اسم. شرطٌ لإرسالها إلى مزوّد سحابي حين يُطلب الإخفاء.
    redacted: bool = False
    #: ما طُمس فيها حسب النوع: ``{"name": 3, "id_row": 6, "url": 1}``.
    #: ``redacted: true`` وحده لا يقول للمراجع ماذا حُجب ولا كم.
    redactions: Dict[str, int] = Field(default_factory=dict)
    #: محتوى حساس في اللقطة كلّها (``video/sensitive.classify_screen``):
    #: ``["login"]`` لشاشة دخول. تُحجب عن السحابة والمستند افتراضيًّا.
    sensitive: List[str] = Field(default_factory=list)
    #: مرّت اللقطة بفحص الخصوصية (OCR ثم ``classify_screen`` والطمس). ‏``False``
    #: = لم تُقرأ أصلًا (Tesseract غير مثبّت، أو مهمّة قبل 1.19.1): ``sensitive``
    #: الفارغ عندها لا يعني «آمنة» بل «لم تُفحص».
    privacy_scanned: bool = False
    #: قُرئت اللقطة ووُجد فيها ما يُطمس، لكن الطمس فشل (قراءة/كتابة الصورة).
    #: تُحجب عن السحابة والمستند متى فُعّلت الحماية — 1.20.0.
    redaction_failed: bool = False
    #: نجح Tesseract ولم يقرأ **أيّ** كلمة — ولو بثقة منخفضة. غياب الكلمات
    #: ليس دليلًا على خلوّ الصورة من بيانات حساسة (نصّ صغير/ضبابي/غير لاتيني)،
    #: فالحالة «غير حاسمة» لا «نظيفة»: لا تُرسل إلى مزوّد سحابي متى فُعّلت
    #: الحماية، وتُحجب عن المستند مع إخفاء الأسماء — 1.23.0.
    ocr_inconclusive: bool = False
    #: نسخة خوارزمية التمويه التي فحصت هذه اللقطة فعلًا
    #: (``REDACTION_ALGORITHM_VERSION`` وقت الفحص). فارغة = بيان قديم
    #: قبل الختم أو لم تُفحص؛ البوابة تعاملها كإثبات باطل fail-closed.
    redaction_algorithm: str = ""
    #: حُذف ملفها الخام قصدًا fail-closed (D-258) لأنه غير مثبت
    #: الأمان. غياب الملف عند الاستئناف عندها حالة مقصودة مسجّلة،
    #: لا «صور مفقودة» تُعيد الاستخراج والخطة في كل تشغيل.
    purged_unproven: bool = False
    #: بصمة بايتات اللقطة حين مرّت بوابة التمويه الصلبة (فحص OCR
    #: أخير بعد التمويه، video/masking_gate). مطابقة البصمة الحالية
    #: وحدها تسمح بتخطي إعادة القراءة؛ تغيّر البايتات يبطلها.
    gate_checksum: str = ""

    @property
    def scan_status(self) -> str:
        """``scanned`` أو ``inconclusive`` أو ``failed`` أو ``unscanned``."""
        if self.redaction_failed:
            return "failed"
        if self.ocr_inconclusive:
            return "inconclusive"
        if self.privacy_scanned or self.redacted:
            return "scanned"
        return "unscanned"


# ملاحظة: ``TimelineMatchResult`` من الإصدار 1.1 حُذف. حلّ محلّه
# ``DocumentPlan`` أدناه، وهو أغنى (أقسام وكتل لا عناصر مسطّحة) ويحمل
# ثوابت التحقق نفسها. لم يكن العقد القديم مُنتَجًا ولا مُستهلَكًا في أي
# وحدة — بقايا إعادة هيكلة.


# ---------------------------------------------------------------------
# خطة المستند — الطبقة التي تفصل *بنية* الوثيقة عن *تصييرها*
# ---------------------------------------------------------------------

class DocumentBlock(BaseModel):
    """كتلة محتوى داخل قسم."""
    #: ‏``step`` خطوة إجرائية مرقّمة (دليل استخدام نظام)، و``note`` تنبيه
    #: أو ملاحظة في إطار. كلاهما يُنتجه المؤلّف المرئيّ (ai/visual_author)،
    #: والمُصيِّر الذي لا يعرفهما يعاملهما فقرةً — لا يضيع نصّ.
    kind: Literal["paragraph", "figure", "bullets", "quote", "step", "note"]
    text: str = ""
    bullets: List[str] = Field(default_factory=list)
    timestamp: Optional[float] = None
    image_id: Optional[int] = None
    image_filename: Optional[str] = None
    caption: str = ""
    # نص الشاشة عبر OCR، منسوخ من KeyframeMetadata.ocr_text عند بناء
    # كتلة الشكل (document/planner.py وai/rewriter.py كلاهما). منفصل عن
    # ``caption`` عمدًا: الأول ما يُحسب من الكلام المصاحب، هذا ما يظهر
    # فعليًا مكتوبًا على الشاشة — مصدران مختلفان لا يجوز خلطهما.
    ocr_text: str = ""
    # مراجع المقاطع الأصلية — تضمن إمكانية التتبّع للنص الخام
    segment_ids: List[int] = Field(default_factory=list)
    # Provenance: نطاق المصدر الذي بُنيت منه الكتلة، إن أمكن.
    source_start: Optional[float] = None
    source_end: Optional[float] = None
    #: مصدر الكتلة النصّية كما استشهد به المؤلّف المرئي وتحقّق منه البرنامج:
    #: ``transcript`` (قيلت) · ``screen`` (تُرى في لقطة) · ``both`` ·
    #: ``inferred`` (لا هذا ولا ذاك — تُعرض «مقترحة — راجعها») · ``""`` غير
    #: معروف (المخطّط الزمني والصياغة النصّية: مصدرهما ``segment_ids``).
    source: str = ""
    #: أدلّة الكتلة — منفصلة عن ``segment_ids`` لأن ADR-010 يفرض ورود كل
    #: مقطع مرّة واحدة في الخطة، وخطوتان قد تستندان إلى المقطع نفسه.
    evidence_segments: List[int] = Field(default_factory=list)
    evidence_images: List[int] = Field(default_factory=list)


class DocumentSection(BaseModel):
    title: str
    level: int = 1
    summary: str = ""
    start_timestamp: Optional[float] = None
    blocks: List[DocumentBlock] = Field(default_factory=list)


class DocumentPlan(BaseModel):
    """بنية الوثيقة النهائية، مستقلة عن صيغة الإخراج.

    تُنتَج إما من مُخطِّط زمني بسيط أو من وحدة إعادة الصياغة بالذكاء
    الاصطناعي. المولّد يصيّرها على القالب دون أن يعرف مصدرها — فصلٌ
    يسمح باستبدال أيّ من الطرفين وحده.
    """
    schema_version: str = SCHEMA_VERSION
    title: str
    subtitle: str = ""
    abstract: str = ""
    key_points: List[str] = Field(default_factory=list)
    sections: List[DocumentSection] = Field(default_factory=list)
    generated_by: str = "timeline"     # timeline | ai:<provider>/<model>
    # ثوابت تحقق: تُفحص في بوابات الجودة
    total_segments_in: int = 0
    total_segments_out: int = 0
    total_figures_in: int = 0
    total_figures_out: int = 0
    #: لقطات استبعدها المؤلّف المرئيّ **عمدًا** لأنها مكرّرة أو خارج
    #: الموضوع (نافذة أخرى، شاشة تحميل). تُسجَّل بمعرّفها فيبقى الحساب
    #: صادقًا: الداخل = المستعمل + المستبعد، ولا ضياع صامت (ADR-010).
    figures_omitted: List[int] = Field(default_factory=list)
    # تقرير جودة آخر بناء محفوظ داخل الخطة، اختياري للتوافق مع الخطط القديمة.
    quality_score: Optional[float] = None
    quality_warnings: List[str] = Field(default_factory=list)
    #: مدة المقطع المعالج فعلًا بالثواني (0 = غير معروف/خطة قديمة).
    #: الغلاف يعرضها لا مدة الملف الكاملة حين قُصّ النطاق (Q21/Q24).
    processed_duration_seconds: float = 0.0


# ---------------------------------------------------------------------
# الحزمة التعليمية — طبقة مشتقّة من الخطة والتفريغ، لا بديلة عنهما
# ---------------------------------------------------------------------
# ADR-018 · **كل مخرج تعليمي يُثبت مصدره أو يُسقَط.**
#
# مولّد الأسئلة العام يكتب سؤالًا معقولًا عن موضوع المحاضرة. وهذا لا
# يكفي في صفّ: المعلّم الذي لا يستطيع التحقّق من أن السؤال يخصّ ما قاله
# **هو** لن يستعمل الأداة مرّتين. ولذلك يحمل كل عنصر هنا ``segment_ids``
# تشير إلى مقاطع ``TranscriptionResult`` التي بُني منها، ويُفحص وجودها
# فعليًّا قبل القبول (``ai/study_verify``).
#
# والفائدة مزدوجة: ما لا يُثبت مصدره يُسقَط، وما يُقبل يصير قابلًا
# للنقر — من السؤال إلى لحظته في التسجيل.

class StudyItem(BaseModel):
    """أصلٌ مشترك: كل عنصر تعليمي يعرف من أين جاء."""
    #: مقاطع التفريغ التي بُني منها العنصر. فارغة = غير مُتتبَّع، ولا
    #: تُقبل إلا للعناصر المشتقّة إحصائيًّا من نصّ الشاشة.
    segment_ids: List[int] = Field(default_factory=list)
    source_start: Optional[float] = None
    source_end: Optional[float] = None


class LearningObjective(StudyItem):
    """هدف تعلّم واحد — ما يُفترض أن يقدر عليه الطالب بعد المحاضرة."""
    text: str


class GlossaryTerm(StudyItem):
    term: str
    definition: str = ""
    #: ``ai`` من نموذج لغوي · ``screen`` من نصّ الشاشة عبر OCR ·
    #: ``frequency`` من تكرار المصطلح في التفريغ. الأخيران يعملان بلا
    #: أي نموذج، وهما مسار من لا يملك واحدًا.
    origin: Literal["ai", "screen", "frequency"] = "ai"
    occurrences: int = 0


class QuizQuestion(StudyItem):
    kind: Literal["mcq", "true_false", "short"] = "mcq"
    question: str
    #: خيارات الاختيار من متعدد. فارغة لغير ``mcq``.
    options: List[str] = Field(default_factory=list)
    answer: str
    explanation: str = ""
    difficulty: Literal["easy", "medium", "hard"] = "medium"


class Flashcard(StudyItem):
    front: str
    back: str


class StudyPack(BaseModel):
    """حزمة المذاكرة كاملةً — تُحفظ في ``study.json`` بجوار ``plan.json``.

    حفظها مستقلّةً ليس ترتيبًا: توليدها هو الخطوة **الوحيدة** في
    البرنامج التي قد تكلّف مالًا أو دقائق انتظار عند مزوّد. وحفظها
    يعني أن ``--rebuild`` يُعيد تصيير كل الصيغ منها بلا استدعاء واحد
    للنموذج — كما يفعل ``plan.json`` مع المستند تمامًا.
    """
    schema_version: str = SCHEMA_VERSION
    title: str = ""
    #: ``none`` بلا نموذج · ``ai:<مزوّد>/<نموذج>`` · ``screen`` إحصائي
    generated_by: str = "none"
    objectives: List[LearningObjective] = Field(default_factory=list)
    glossary: List[GlossaryTerm] = Field(default_factory=list)
    questions: List[QuizQuestion] = Field(default_factory=list)
    flashcards: List[Flashcard] = Field(default_factory=list)
    #: ما أسقطته طبقة التحقّق وسببه. يُعرض في السجلّ وفي دليل المذاكرة.
    #: إخفاؤه يجعل حزمةً نصفُها مرفوض تبدو حزمةً صغيرة بلا سبب ظاهر.
    dropped: List[str] = Field(default_factory=list)
    #: دفعاتٌ تعذّر توليدها عند المزوّد (ردّ مقطوع، مهلة، رفض) وسببها.
    #: تختلف عن ``dropped``: هناك رفض التحقّقُ ما كُتب، وهنا لم يُكتب شيء.
    #: بدونها تبدو حزمةٌ لم تُطلب أسئلتها أصلًا كأنها «لا أسئلة موثّقة».
    failures: List[str] = Field(default_factory=list)
    #: بصمة ما بُنيت منه الحزمة (التفريغ، الخطة، الإعداد، الموجّه، المزوّد) —
    #: شرط إعادة استعمالها. انظر ``OutputsMixin._study_fingerprint``.
    fingerprint: str = ""

    def has_learning_items(self) -> bool:
        """فيها ما يُذاكَر — لا مسرد مصطلحات وحده."""
        return bool(self.objectives or self.questions or self.flashcards)

    def is_empty(self) -> bool:
        return not (self.objectives or self.glossary
                    or self.questions or self.flashcards)
