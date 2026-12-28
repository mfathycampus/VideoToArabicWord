from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from pydantic import BaseModel, Field, field_validator, model_validator


class SceneDetectionConfig(BaseModel):
    """إعدادات كشف المشاهد.

    ملاحظة معايرة مُلزِمة: القيم أدناه مشتقّة من قياس فعلي على انتقالات
    شرائح اصطناعية وحقيقية. لا تُغيَّر بالتخمين — استخدم أداة المعايرة
    ``tools/calibrate_scenes.py`` على عينة من فيديوهاتك.
    """
    analysis_fps: float = Field(3.0, gt=0)
    minimum_gap_seconds: float = Field(3.0, ge=0)

    # الإشارات: كلها مطبّعة إلى [0, 1]
    ssim_weight: float = 0.30
    histogram_weight: float = 0.20
    pixel_weight: float = 0.25
    edge_weight: float = 0.25

    # --- العتبة التكيّفية (تحلّ محل الأرقام المطلقة) ---
    # العتبة = max(absolute_floor, median + k * MAD_scaled)
    adaptive_k: float = Field(6.0, gt=0)
    absolute_floor: float = Field(0.045, ge=0)
    # القطع الحاد: نسبة من العتبة المحسوبة، يتجاوز قاعدة الفجوة الزمنية
    major_multiplier: float = Field(2.5, ge=1.0)
    allow_major_change_before_gap: bool = True

    # دقة التحليل الداخلية (تصغير الإطار للسرعة)
    analysis_width: int = 480
    analysis_height: int = 270
    # عتبة اعتبار البكسل "متغيرًا" ضمن pixel_ratio
    pixel_change_threshold: int = 25

    max_scenes: int = Field(400, gt=0)  # سقف أمان للفيديوهات الطويلة
    # تغطية الخطوات: مشهد أطول من هذا يُقسَّم عند أقوى تغيّر محلي داخل
    # النافذة، فخطوات الشاشة الصغيرة (قائمة/فلتر/تبويب) تحت عتبة القطع
    # لا تختفي من الدليل. المكرّر الحقيقي يُحذف لاحقًا ببصمة الإطار.
    max_scene_seconds: float = Field(180.0, gt=0)


class KeyframeConfig(BaseModel):
    """اختيار الصور وضغطها.

    الافتراضيات مشتقّة من فحص مخرج حقيقي (تسجيل شاشة 88 ثانية) أنتج
    13 صورة بحجم 8.5 ميجابايت، ثلاث منها فارغة تمامًا.
    """
    # JPEG بدل PNG: نفس التسجيل ينزل من 8.5MB إلى أقل من ميجابايت،
    # ومحاضرة ساعة كانت ستنتج مستندًا يتجاوز 300MB يتعذّر فتحه.
    format: str = "jpg"
    jpg_quality: int = 88
    max_width: int = 1920          # نصّ الواجهة الصغير يضيع عند 1366

    min_brightness: float = 12.0
    # حدّ رمزي فقط: يمسك الإطار المنعدم التفاصيل. القيمة العالية كانت
    # ترفض فيديو مضغوطًا بشدة أو مكبَّرًا من دقة أقل — وكلاهما محتوى سليم.
    # الترتيب النسبي يتكفّل بالتفضيل بين الإطارات.
    min_variance: float = 2.0

    # --- رفض الإطارات الفارغة وشاشات التحميل ---
    # حدّ مطلق منخفض عمدًا: يمسك الإطار الفارغ فعليًا فقط. شريحة عرض
    # بسيطة (عنوان وثلاث نقاط) كثافتها منخفضة أيضًا، ورفضها بحدّ عالٍ
    # يُفقد المستند محتوى سليمًا. التمييز الحقيقي يتم بالعتبة النسبية
    # أدناه، على غرار ADR-011.
    min_content_density: float = 0.0025
    # عالٍ عمدًا: يمسك الإطار شبه المنتظم تمامًا فقط. شريحة بيضاء عليها
    # عنوان وثلاث نقاط لونها الغالب ~94% وهي محتوى سليم. القياس أثبت أن
    # كثافة الحواف وحدها هي المميِّز الموثوق (فارغ 1.0-1.3% مقابل مفيد 2%+)،
    # بينما اللون الغالب للإطارات الفارغة تراوح بين 12% و87% — إشارة
    # غير موثوقة منفردة.
    max_dominant_color_ratio: float = 0.985

    # --- انتظار استقرار الشاشة بعد الانتقال ---
    settle_probe_seconds: float = 0.8    # مسافة إطار المقارنة القريب
    max_instability: float = 0.012       # فرق أعلى منه = الشاشة لم تستقر
    candidates_per_scene: int = 5        # عدد اللحظات المجرَّبة داخل المشهد

    # --- منع التكرار ببصمة إدراكية عبر كل الصور المحفوظة ---
    dedup_similarity: float = 0.93
    min_seconds_between_keyframes: float = 2.0
    max_keyframes: int = 150             # سقف لمنع مستند لا يُقرأ

    # عتبة نسبية بدل رقم مطلق (نفس فلسفة ADR-011): تُسقَط الصور التي
    # تقل درجتها كثيرًا عن وسيط بقية الصور — تمسك شاشة تحميل نجت من
    # الفحص المطلق بفارق ضئيل، وتتكيّف مع طبيعة كل فيديو.
    relative_score_floor: float = 0.75

    #: حين يكتب المستندَ نموذجٌ محلي يرى الصور (``rewrite.send_images``)
    #: تُمرَّر إليه مجموعة مرشّحين أوسع وهو يختار ويستبعد بإعلان. مقيس على تسجيل
    #: «متابعة تحضير المعلمين» (64 مشهدًا): بالقيم أعلاه 7–8 لقطات فقط،
    #: وسقطت كخلٍ «مكرّرة» لقطاتُ القوائم المنسدلة — أي الخطوات نفسها
    #: (قائمة المدارس، تبويب Not Met، البحث عن معلّمة) لأن القائمة المفتوحة
    #: تغيّر جزءًا صغيرًا من الشاشة. بهاتين القيمتين 22 لقطة فيها كل خطوة.
    vision_dedup_similarity: float = 0.97
    vision_relative_score_floor: float = 0.5

    # OCR على كل لقطة مختارة عبر Tesseract (ثنائي خارجي منفصل يُكتشف
    # بنفس نمط ffmpeg — انظر video/ocr.py وtools/doctor.py). معطّل
    # افتراضيًا: يضيف وقت معالجة ملموسًا لكل لقطة، ويتطلّب تثبيتًا
    # يدويًا لا يملكه كل مستخدم. غيابه لا يوقف المعالجة إطلاقًا — فقط
    # يترك نص الشاشة فارغًا.
    enable_ocr: bool = False
    #: قصّ زينة الشاشة (شريط المتصفّح وشريط المهام) من كل لقطة.
    #: **مُفعَّل افتراضيًّا**: رُصد على مخرج حقيقي أن اللقطات تحمل رابط
    #: النظام بمعرّفاته ومفضّلات المحاضر وتطبيقاته المفتوحة وموقعه —
    #: في مستندٍ يُوزَّع على طلاب. انظر ``video/screen_crop``.
    crop_screen_chrome: bool = True
    #: قصّ يدويّ بالنِّسب حين يُفضَّل على الاستنتاج. أي قيمة موجبة هنا
    #: تُلغي الكشف التلقائي.
    crop_top_ratio: float = 0.0
    crop_bottom_ratio: float = 0.0


class ClipRange(BaseModel):
    """نطاق زمني جزئي من المصدر.

    وجودها يجعل تجربة الإعدادات رخيصة: ضبط النموذج أو القالب أو الصياغة
    على محاضرة ثلاث ساعات كان يكلّف ساعات انتظار لكل تجربة. خمس دقائق
    تكفي للحكم.

    التوقيتات في المستند تبقى **مطلقة** (بزمن المصدر الأصلي) لا نسبية
    للمقطع، وإلا صار الرجوع إلى الفيديو مستحيلًا.
    """
    start_seconds: float = Field(0.0, ge=0)
    end_seconds: float | None = None

    @property
    def is_partial(self) -> bool:
        return self.start_seconds > 0 or self.end_seconds is not None

    @property
    def duration(self) -> float | None:
        if self.end_seconds is None:
            return None
        return max(0.0, self.end_seconds - self.start_seconds)

    def label(self) -> str:
        """لاحقة قصيرة تميّز مجلد المهمة — نطاقان مختلفان مهمتان مختلفتان."""
        if not self.is_partial:
            return ""
        end = ("end" if self.end_seconds is None
               else f"{int(self.end_seconds)}")
        return f"clip-{int(self.start_seconds)}-{end}"

    @classmethod
    def parse(cls, start: str | float | None,
              end: str | float | None) -> "ClipRange":
        """يقبل ثوانيَ أو ``MM:SS`` أو ``HH:MM:SS``."""
        from utils.timestamps import timestamp_to_seconds

        def to_seconds(value):
            if value is None or value == "":
                return None
            if isinstance(value, (int, float)):
                return float(value)
            return timestamp_to_seconds(str(value))

        start_value = to_seconds(start) or 0.0
        end_value = to_seconds(end)
        if end_value is not None and end_value <= start_value:
            raise ValueError("نهاية المقطع يجب أن تكون بعد بدايته.")
        return cls(start_seconds=start_value, end_seconds=end_value)


class ApplicationConfig(BaseModel):
    language: str = "ar"
    output_dir: Path = Field(default_factory=lambda: Path.home() / "VideoToDocOutput")
    keep_temp_on_error: bool = False
    keep_temp_on_success: bool = False
    max_retries: int = 3
    # تنظيف الصوت قبل التفريغ (مرشّحات ffmpeg، بلا اعتمادية جديدة).
    # تقرير القبول: «صوت نظيف — الأثر الأكبر منفردًا» على الدقة.
    denoise_audio: bool = False
    #: توحيد مستوى الصوت قبل التفريغ. **مُفعَّل افتراضيًّا** — انظر
    #: ``FFmpegService.LOUDNORM_FILTER``: تسجيلٌ أهدأ من اللازم بـ15 dB
    #: أضاع 75٪ من كلامه في قياس حقيقي. تعطيله خيار من يعرف ما يفعل.
    normalize_audio: bool = True
    # نوع المحتوى — يحدّد استراتيجية كشف المشاهد واختيار الصور.
    #
    # كانت استراتيجية واحدة تُطبَّق على كل شيء، وهي معايرة على محاضرة
    # بشرائح. القياس أثبت أنها لا تصلح لغيرها: تسجيل شرح برنامج مدّته
    # 8.5 دقائق أعطى 131 مشهدًا و35 صورة بالإعدادات نفسها التي تعطي
    # خمسة مشاهد على شريحة.
    #
    # القيم في ``config/profiles.py``. الاختيار صريح لا تلقائي: مُصنِّف
    # يخطئ يُفسد المخرج بلا أن يعرف أحد لماذا.
    content_profile: str = "slides"
    #: سجلّ تدقيق إلحاقي لكل مهمّة — انظر ``utils/audit``. معطّل
    #: افتراضيًا: المعلّم الفرد لا يحتاجه، والمؤسسة تُلزمه بسياسة
    #: الجهاز (``require_audit_log``) فلا يستطيع المستخدم تعطيله.
    audit_log: bool = False
    #: إرسال أعداد الاستخدام المجمّعة (لا أسماء ولا نصوص) لمسؤول الترخيص —
    #: انظر ``core/stats.to_payload`` و``utils/stats_report``. تمنعه سياسة
    #: الجهاز ``allow_usage_stats: false``.
    #:
    #: 1.20.0: **بموافقة لا افتراضيًّا.** كان ``True`` ويُرسل عند فتح الواجهة
    #: قبل أن يرى المستخدم الإعلان — والوعد أن الاتصال الوحيد افتراضيًّا هو
    #: تنزيل النموذج بإذن. لا يُرسل شيء قبل ``usage_stats_asked`` (سؤالٌ مرّة
    #: واحدة في الواجهة، أو تغيير الخيار يدويًّا).
    share_usage_stats: bool = False
    usage_stats_asked: bool = False
    #: تقارير أعطال تقنية مصغرة (خطوة/نوع خطأ/إصدار فقط، بلا محتوى أو
    #: أسماء ملفات). السجل المحلي دائم؛ الإرسال بموافقة صريحة فقط
    #: ويمكن إيقافه من الإعدادات في أي وقت.
    share_diagnostics: bool = False
    diagnostics_asked: bool = False
    #: معالج أول تشغيل (``ui/first_run``) عُرض أو لم يعد لازمًا. لا يُعرض
    #: لمن عنده النموذج المضبوط مثبّتًا — مستخدمٌ قديم لا يحتاج ترحيبًا.
    first_run_done: bool = False
    #: «لا تذكّرني» على شريط ترقية النموذج بعد أول مستند.
    upgrade_offer_dismissed: bool = False
    #: «لا تذكّرني» على شريط تسريع كرت NVIDIA (``utils/gpu_runtime``).
    gpu_offer_dismissed: bool = False


class TranscriptionConfig(BaseModel):
    # محرّك التفريغ (ADR-017). القيم: faster-whisper | cohere-arabic
    engine: str = "faster-whisper"
    # إظهار المحرّكات الاختيارية في الواجهة.
    # معطّل افتراضيًا عمدًا: تلك المحرّكات تجرّ PyTorch، ومجرّد فحص
    # توفّرها كان يُحمّله في العملية فتتنازع بيئتا OpenMP الأنويةَ
    # ويتضاعف زمن التفريغ — بلا أن يختار المستخدم المحرّك.
    show_optional_engines: bool = False
    model_size: str = "large-v3-turbo"   # الأدق والأسرع — انظر model_manager
    language: str = "ar"
    device: str = "auto"
    compute_type: str = "auto"
    vad_filter: bool = True
    # ── ضبط VAD ──────────────────────────────────────────────────────
    # كان يعمل بقيم المكتبة الافتراضية بلا أي ضبط ولا أي وسيلة لضبطه.
    #
    # **القيم أدناه مطابقة لافتراضيات المكتبة عمدًا**، فلا تغيير في
    # السلوك بمجرّد الترقية. غايتها أن تصير قابلة للضبط والقياس: أثر
    # هذه المعاملات على معدّل الخطأ لا يُخمَّن، والقيمة الخاطئة تُسوّئ
    # النتيجة. اضبطها على مجموعة تقييم من محاضراتك بـ
    # ``tools/measure_wer.py``، لا على الحدس.
    #
    # اتجاه الضبط حين تقيس:
    #   * ``speech_pad_ms`` — حشو حول كل مقطع كلام. رفعه (600–800)
    #     يستعيد بدايات ونهايات الكلمات المقصوصة عند الحواف؛ الإفراط
    #     يُدخل ضجيجًا وصمتًا يُغري النموذج بالهلوسة.
    #   * ``min_speech_duration_ms`` — رفعه (~250) يُسقط النقرات
    #     والأنفاس التي تُنتج رموزًا عشوائية.
    #   * ``min_silence_duration_ms`` — خفضه يفصل الجمل عند الوقفات
    #     القصيرة بدل دمجها.
    #   * ``max_speech_duration_s`` — 0 يعني بلا حدّ (افتراضي المكتبة).
    vad_speech_pad_ms: int = 400
    vad_min_speech_duration_ms: int = 0
    vad_min_silence_duration_ms: int = 2000
    vad_threshold: float = 0.5
    vad_max_speech_duration_s: float = 0.0
    word_timestamps: bool = True
    # 5 = بحث شعاعي، 1 = جشع. **والرقم الذي كان هنا خطأ**: قال
    # «أسرع بمرّة ونصف إلى مرّتين… ساعة ونصف مقابل ثلاث ساعات»، وهو
    # ادّعاء لم يُقَس على مادّة عربية بنموذج الإنتاج.
    #
    # القياس (‏tools/bench_beam.py، دقيقتان من شرح عربي حقيقي،
    # ‏large-v3-turbo/int8، ثلاث تكرارات، والمحرّك محمَّل قبل التوقيت):
    #
    #     beam=5   وسيط 83.1 ث   تشتّت 4.0 ث   RTF 0.692
    #     beam=1   وسيط 66.8 ث   تشتّت 2.5 ث   RTF 0.557
    #
    # أي **×1.24 لا ×2**. على محاضرة ثلاث ساعات: 4.4 ساعة بدل 5.5،
    # لا 2.75. والفرق في النصّ 3.7٪ من الكلمات (نحو كلمة من كل 27)،
    # ولا مرجع مصحَّح يقول أيّهما أصحّ — فالافتراض يبقى على البحث
    # الشعاعي، وهو ما وُجد ليختار تسلسلًا أفضل.
    #
    # ملاحظة على نطاق القياس: جرى على آلة تدعم AVX-512؛ توزّع الوقت
    # على آلة AVX2 قد يختلف، والنسبة وحدها هي المنقولة.
    beam_size: int = 5
    # حاسم للعربية: يمنع حلقات التكرار الهلوسي على فترات الصمت
    condition_on_previous_text: bool = False
    no_speech_threshold: float = 0.6
    compression_ratio_threshold: float = 2.4
    # ثوانٍ من الصمت يُسقَط بعدها النصّ المُختلَق. المعامل موجود في
    # المكتبة ومعطّل افتراضيًا (``None``)، وشرطه ``word_timestamps``
    # مُفعَّل عندنا أصلًا. تفعيله يمنع أشهر عطل عربي: حلقة «شكرًا لكم»
    # تملأ صفحة فوق موسيقى أو تصفيق. صفر أثر على صوت نظيف.
    hallucination_silence_threshold: float | None = 2.0
    # سدّ الفجوات: كل فجوة بلا تفريغ أطول من ``gap_refill_min_seconds``
    # وفيها طاقة صوتية تُعاد بلا VAD، على تلك الفجوة وحدها.
    #
    # **مقيس** على «متابعة تحضير المعلمين» (5:12، صوتٌ مُطبَّع):
    #
    #     الإعداد              تغطية   ك/د    أطول فجوة   زمن
    #     الحالي (VAD 0.5)     25.5٪   23.4   88.9 ث     147 ث
    #     VAD 0.35             31.5٪   30.9   86.5 ث     195 ث
    #     بلا hallucination    25.5٪   23.4   88.9 ث     144 ث
    #     beam 5               26.0٪   25.1   88.9 ث     154 ث
    #     VAD معطَّل           63.7٪   61.8   11.8 ث     366 ث
    #     VAD + سدّ الفجوات    47.4٪   45.3   22.8 ث     430 ث
    #
    # السدّ يسترجع 3:13–4:42 كلامًا حقيقيًّا بلا حلقات هلوسة (الـ63.7٪
    # بلا VAD تشمل حلقتين مطويّتين). كلفته تتبع حجم الفجوات: ملفّ يلتقط
    # فيه VAD الكلام جيدًا لا يدفع شيئًا تقريبًا، وتسجيلٌ هادئ كهذا
    # يدفع ~×3 من زمن التفريغ — ثمن ثلاثة أرباع المحاضرة.
    #
    # أي أن Silero VAD نفسه هو ما يبتلع الكلام — لا الهلوسة ولا beam —
    # ونصّ الفجوة 3:13–4:42 بلا VAD كلامٌ حقيقي. وتعطيله للجميع يضاعف
    # الزمن ×2.5 ويفتح الصمت الطويل للهلوسة، فيُعاد ما فاته وحده.
    #: أقصى عدد لمصطلحات الشاشة المُحقنة hotwords. ‏0 = كلها. يُضبط
    #: بعد قياس ``tools/sweep_transcription.py --screen-glossary``.
    max_screen_terms: int = 0
    gap_refill: bool = True
    gap_refill_min_seconds: float = 12.0
    #: فجوةٌ أهدأ من هذا صمتٌ حقيقي — لا تُعاد، فلا يُختلق فوقها نصّ.
    gap_refill_min_rms_dbfs: float = -45.0
    # عدد نوافذ الصوت التي تُفكّ معًا. **1 = متسلسل، وهو الافتراضي**.
    # 0 = تلقائي (8 على المعالج، 16 على البطاقة).
    #
    # الافتراضي متسلسل بناءً على قياس، لا على توقّع. القياس الأول كان
    # على 132 ثانية من كلام **إنجليزي** بنموذج ``tiny`` فأعطى 2.3–6.6×
    # لصالح التجميع. والقياس على المادّة الحقيقية — 8.5 دقائق شرح عربي
    # بنموذج الإنتاج ``large-v3-turbo`` — قلب النتيجة:
    #
    #     متسلسل    182.7 ث   RTF 0.357   175 مقطعًا   3791 حرفًا
    #     مُجمَّع 8   217.7 ث   RTF 0.425    52 مقطعًا   3727 حرفًا
    #
    # أي **أبطأ بـ19٪** لا أسرع. والأمانة تقتضي إضافة أن تشتّت القياس
    # على هذه الآلة واسع (ثلاث تشغيلات متكافئة: 182.7 و193.9 و250.8
    # ثانية)، ففرق الـ19٪ داخل الضجيج. الخلاصة ليست «التجميع أبطأ» بل
    # **«لا مكسب مقيسًا»** — ومعه تغيّر في حدود المقاطع وفي النصّ.
    #
    # تغييرٌ بلا مكسب مُثبَت ليس افتراضيًا صالحًا. يبقى التجميع متاحًا
    # لمن يقيسه على عتاده: ``batch_size: 8``، ويُقاس بـ
    # ``tools/benchmark_asr.py``. على بطاقة رسومية قد تختلف الصورة
    # تمامًا — ولم يُقَس ذلك بعد.
    #
    # يشترط ``vad_filter``: المسار المُجمَّع يبني دفعاته من مقاطع الكلام
    # التي يكشفها. عند تعطيله نسقط إلى المتسلسل تلقائيًا.
    batch_size: int = 1
    initial_prompt: str | None = (
        "هذه محاضرة تعليمية باللغة العربية الفصحى. النص مكتوب بعلامات ترقيم صحيحة."
    )
    # مصطلحات مادتك وأسماء الأعلام فيها، مفصولة بفواصل أو أسطر.
    # تُمرَّر كـ ``hotwords`` فتُحقَن في موجّه **كل** نافذة تفريغ.
    #
    # كانت تُدمج في ``initial_prompt``، وهو ما لا يعمل: المكتبة تُصفّر
    # الموجّه بعد كل نافذة ما دام ``condition_on_previous_text=False``،
    # فكانت المصطلحات تصل أول ~30 ثانية فقط — 0.3٪ من محاضرة ثلاث ساعات.
    #
    # تقرير القبول أثبت أن الأخطاء شبه محصورة في أسماء الأعلام المنقولة
    # («كازا برانكا» ← «كذابرانكا»)، وهذا أرخص علاج لها.
    glossary: str = ""
    #: اسم قاموس المادة المختار (``core/glossary_store``) — يُدمج مع ``glossary``
    #: في كل تشغيل ولا يُكتب فيها. فارغ = بلا قاموس مادة.
    subject_glossary: str = ""
    #: مسحٌ تلقائي لنصّ الشاشة قبل التفريغ، وحقنُ ما يُستخرج في
    #: ``glossary`` حين يتركها المستخدم فارغة.
    #:
    #: الأثر مقيس في ``video/screen_terms``: ملء الخانة رفع استرجاع
    #: أسماء القوائم الإنجليزية من **صفر من 12 إلى 8 من 12** على تسجيل
    #: حقيقي. وكانت المصطلحات تُستخرج فعلًا في مرحلة اللقطات — أي
    #: **بعد** التفريغ، فلا تنفعه. المسح هنا يسبقه.
    auto_screen_glossary: bool = True
    # 0 = اكتشاف تلقائي من عدد أنوية المعالج. الرقم الثابت 4 كان يترك
    # نصف الأداء على جهاز بثمانية أنوية، ويُثقِل جهازًا بنواتين.
    cpu_threads: int = 0
    download_root: Path | None = None
    # رمز HuggingFace — يلزم للنماذج مقيّدة الوصول (محرّك Cohere مثلًا).
    # بديل عن متغيّر البيئة HF_TOKEN فلا يحتاج setx ولا إعادة فتح البرنامج.
    # يُحفظ في ملف الإعداد مشفَّرًا بمفتاح محلي مولَّد على جهازك (انظر
    # utils/secret_store.py) — لم يعد نصًا صريحًا قابلًا للقراءة المباشرة.
    # المفتاح ملف منفصل بجواره؛ نسخ الملفين معًا لجهاز آخر يفكّ التشفير
    # هناك أيضًا، فـ«جهازك الشخصي فقط» يبقى النطاق الآمن الفعلي.
    hf_token: str = ""


class DocumentConfig(BaseModel):
    #: يطبع نصّ الشاشة المقروء (OCR) كاملًا تحت كل صورة. معطَّل افتراضيًّا:
    #: بعد تحسين OCR صار يُخرج عشرات الأسطر لكل لقطة — قوائم وأزرار
    #: وأسماء معلّمات وحالات أدائهن — كتلةً تحت الصورة لا تفيد قارئًا
    #: والصورة فوقها، وتنشر أسماء أشخاص. النصّ يبقى مستعملًا حيث ينفع:
    #: سياق الصياغة، والتعليق، والمصطلحات.
    show_screen_text: bool = False
    #: يموّه أسماء الأشخاص في اللقطات، ويحذفها من نصّ الشاشة، ويطلب من
    #: الصياغة والحزمة التعليمية وصف الدور بدل الاسم. انظر video/redact.py
    #: لحدود الكشف (الأسماء اللاتينية والبريد؛ لا العربية على الشاشة).
    anonymize_names: bool = True
    #: شاشات الدخول (``video/sensitive.classify_screen``) لا تُرسل إلى أي
    #: مزوّد ولا تدخل المستند ولا صيغه. تبقى في مجلد المهمة على الجهاز.
    #: رُصد: أربع شاشات دخول Microsoft في دليلٍ حقيقي، فيها اقتراحات مدير
    #: كلمات المرور، أُرسلت إلى نموذج الرؤية ووُضعت في المستند.
    withhold_sensitive_screens: bool = True
    font_family: str = "Arial"
    body_size_pt: float = 12.0
    heading_size_pt: float = 17.0
    enable_toc: bool = True
    #: شعار المخرجات كلّها (Word وPDF وصفحة الويب والشرائح) — انظر
    #: ``document/branding.py``: ‏app · wordmark · custom · none.
    logo_choice: str = "app"
    #: صورة الشعار المخصّص (نسخةٌ في مجلّد الإعداد) حين ``logo_choice=custom``.
    logo_path: Path | None = None
    logo_width_inches: float = 2.1
    show_timecodes: bool = True
    section_minutes: float = 5.0
    # هل يُشتقّ عنوان القسم من نصّ الشاشة (OCR)؟
    # على شريحة، أعلى الصورة عنوانها حرفيًا فالجواب نعم. وعلى تسجيل
    # شاشة، أعلاها شريط تبويبات المتصفّح — فأنتج «Googke Chrome»
    # عنوانًا لقسم. يضبطه ملفّ المحتوى، والبديل عنوان ترتيبي.
    screen_text_titles: bool = True
    adaptive_sections: bool = True      # اشتقاق طول القسم من مدة الفيديو
    paragraph_max_chars: int = 700      # تجميع مقاطع Whisper في فقرات
    max_image_width_inches: float = 5.9
    # سقف الارتفاع: صورة عمودية (فيديو هاتف) بعرض ثابت تتجاوز
    # ارتفاع الصفحة فتُدفع خارجها ويظهر المستند بلا صور
    # سقف يسمح بشكلين في الصفحة للصور الأفقية المعتادة
    max_image_height_inches: float = 4.0
    enable_page_numbers: bool = True
    footer_text: str = "تقرير تفريغ الفيديو"
    # ملفات ترجمة بجوار المستند. مجانية عمليًا: توقيت الكلمات محفوظ
    # أصلًا في transcription.json ولم يكن يُقرأ.
    export_subtitles: bool = True
    subtitle_formats: list[str] = Field(default_factory=lambda: ["srt", "vtt"])
    # فهرس الأشكال بعد جدول المحتويات
    enable_figure_index: bool = True
    #: رموز لغات تُترجَم إليها ملفّات الترجمة (``en``، ``fr``…).
    #: فارغة = بلا ترجمة. تحتاج مزوّدًا — تستعمل مزوّد الحزمة التعليمية
    #: نفسه، فلا إعداد ثانٍ ولا مفتاح ثانٍ.
    translate_to: list[str] = Field(default_factory=list)

    #: صيغ إخراج إضافية تُصيَّر من ``plan.json`` بعد مستند Word.
    #:
    #: الافتراضي يضمّ ما لا يكلّف شيئًا ولا يحتاج اعتمادًا خارجيًّا:
    #: صفحة HTML (بحث ومزامنة مع الفيديو) وقائمة فصول. و``pdf``
    #: يحتاج Microsoft Word أو LibreOffice و``pptx`` يحتاج python-pptx،
    #: فيبقيان اختيارًا
    #: صريحًا — تشغيلهما افتراضيًّا يعني سطر تحذير في سجلّ كل مستخدم
    #: لا يملك الاعتمادين، وهو ضجيج بلا فائدة.
    #:
    #: و``study`` و``flashcards`` يتخطّيان أنفسهما بصمت حين تكون
    #: الحزمة التعليمية معطّلة، فوجودهما في الافتراضي بلا كلفة: من
    #: يفعّلها يجد دليله ولا يبحث عن مربّع ثانٍ يفعّله.
    #:
    #: الصيغ المتاحة: html · pdf · pptx · chapters · txt · md · study · flashcards · infographic · scorm
    # D-250/D-256: الافتراضي يطابق المعلن — أول مهمة تخرج بكل
    # الصيغ المعلنة لباقة العميل (بوابات الباقة تُسقط ما لا تسمح به،
    # وغياب اعتماد PDF يُقال تنبيهًا لا صمتًا) بدل أن يكتشف العميل
    # غياب PDF/PPTX/TXT/MD/إنفوجرافيك/SCORM من أول مجلد.
    export_formats: list[str] = Field(
        default_factory=lambda: ["html", "chapters", "txt", "md", "pdf",
                                 "pptx", "study", "flashcards",
                                 "infographic", "scorm"])
    #: درجة النجاح التي تُبلَّغ لمنصّة التعلّم في حزمة SCORM (1–100). قيمةٌ
    #: خارج المدى تعود إلى 70 بدل أن تُسقط تحميل الإعداد كلّه: إعدادٌ
    #: معطوب لا يجوز أن يمنع فتح البرنامج.
    scorm_mastery: int = 70

    @field_validator("logo_choice", mode="before")
    @classmethod
    def _valid_logo_choice(cls, value):
        from document.branding import CHOICES, DEFAULT_CHOICE

        value = str(value or "").strip().lower()
        return value if value in CHOICES else DEFAULT_CHOICE

    def model_post_init(self, __context) -> None:
        # إعدادٌ من إصدارٍ سابق فيه مسار شعار بلا «اختيار»: هو مخصّص.
        if self.logo_path and self.logo_choice == "app" \
                and "logo_choice" not in self.model_fields_set:
            self.logo_choice = "custom"

    @field_validator("scorm_mastery", mode="before")
    @classmethod
    def _valid_mastery(cls, value):
        try:
            number = int(value)
        except (TypeError, ValueError):
            return 70
        return number if 1 <= number <= 100 else 70


class RewriteSettings(BaseModel):
    """إعادة الصياغة — معطّلة افتراضيًا (ADR-016)."""
    enabled: bool = False
    provider: str = "anthropic"       # anthropic | ollama | openai_compatible | azure_openai
    model: str = ""                   # فارغ = افتراضي المزوّد؛ لـAzure: اسم النشر
    base_url: str = ""                # لـAzure: عنوان المورد (Endpoint)
    #: 1.21.0 — كلّها من الواجهة لا من الملف. ``preset``: مزوّدٌ شائع بواجهة
    #: OpenAI (‏``ai.providers.COMPAT_PRESETS``) يملأ العنوان.
    preset: str = ""
    api_version: str = ""             # Azure وحده؛ فارغ = افتراضي المزوّد
    #: النموذج يقرأ الصور؟ ``False`` ⇒ صياغة نصّية بلا محاولة مرئية.
    model_supports_images: bool = False  # T-56/D-336 fail-closed
    #: تأكيد صريح من العميل في الواجهة بعد تحذير اللقطات. حالة مفعّلة
    #: محفوظة من إصدار أقدم بلا هذا التأكيد تُطفأ عند التحميل (D-336):
    #: التفعيل وحده في ملف قديم ليس موافقة مستنيرة.
    model_supports_images_confirmed: bool = False
    #: إعداد كل مزوّد محفوظًا حين يُبدَّل إلى غيره، فيعود كما كان. الحقول
    #: أعلاه هي النشطة وحدها. المفاتيح هنا تُشفَّر عند الحفظ كـ``api_key``.
    saved_profiles: Dict[str, Dict[str, Any]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _vision_fail_closed(self):
        """D-336: لا قراءة صور محفوظة بلا تأكيد صريح — نشطة أو في ملف مزوّد."""
        if not self.model_supports_images_confirmed:
            self.model_supports_images = False
        elif not self.model_supports_images:
            self.model_supports_images_confirmed = False
        for profile in self.saved_profiles.values():
            if not isinstance(profile, dict):
                continue
            if not profile.get("model_supports_images_confirmed"):
                profile["model_supports_images"] = False
                profile["model_supports_images_confirmed"] = False
            elif not profile.get("model_supports_images"):
                profile["model_supports_images_confirmed"] = False
        return self
    api_key_env: str = ""             # فارغ = افتراضي المزوّد
    # بديل عن متغيّر البيئة: يُقرأ من ملف الإعداد مباشرةً فلا يحتاج
    # إعادة فتح البرنامج بعد setx. يُحفظ مشفَّرًا بمفتاح محلي — انظر
    # utils/secret_store.py وتعليق hf_token أعلاه لنفس الحدود والنطاق.
    api_key: str = ""
    # إلزامي للمفاتيح المرتبطة بهوية لدى Anthropic (يبدأ بـ wrkspc_)
    workspace_id: str = ""
    batch_chars: int = 3500
    make_outline: bool = True
    timeout_seconds: int = 180
    #: الوضع المرئي **المحلي**: تُمرَّر لقطات الشاشة المختارة مع التفريغ
    #: إلى نموذجٍ يقرأ الصور **على الجهاز نفسه فقط**، فيُكتب المستند من
    #: الشاشة والكلام معًا. قرار الخصوصية 2026-12-25: الصور لا تخرج
    #: أبدًا؛ للمزوّد السحابي يذهب النص وحده (تفريغ + نص OCR) مهما
    #: كانت قيمة هذا الحقل المحفوظة من إصدار أقدم. الاسم التاريخي
    #: ``send_images`` باقٍ لتوافق ملفات الإعداد.
    send_images: bool = True
    #: حقل #107 الملغي بقرار محمد 2026-12-25 (D-29): كان opt-in
    #: لإرسال اللقطات سحابيًا؛ يبقى لتوافق ملفات الإعداد فقط ولا
    #: يفتح أي إرسال — الصور لا تخرج أبدًا مهما كانت قيمته.
    send_images_opt_in: bool = False
    #: سقف اللقطات في النداء الواحد؛ التسجيل الأطول يُقسَّم أجزاءً.
    #: كان 20 فقُطع ردّ Claude عند سقف الرموز على تسجيل حقيقي من 81
    #: دقيقة — انظر ``ai/visual_author.VisualAuthorConfig``.
    max_images_per_call: int = 12
    #: حين يُطلب إخفاء الأسماء (``document.anonymize_names``) ولم تُموَّه
    #: اللقطات (‏Tesseract غير مثبَّت)، تُحجب اللقطات غير المفحوصة عن
    #: المستند افتراضيًّا. ‏``True`` يُبقيها في المستند المحلي كما هي —
    #: قرارٌ للجهة لا للبرنامج، ولا يمرّ صامتًا: يُعلن في تحذيرات
    #: المستند وإشعار الموافقة. **لا يفتح إرسال الصور سحابيًا أبدًا**:
    #: الصور لا تخرج بقرار الخصوصية، وهذا الحقل للمستند وحده.
    send_unredacted_images: bool = False


class StudySettings(BaseModel):
    """الحزمة التعليمية — معطّلة افتراضيًا (ADR-018).

    والمزوّد الافتراضي **محلّي** خلافًا لإعادة الصياغة. السبب أن هذه
    ميزة يُفترض أن يجرّبها كل معلّم، وجعلُ التجربة مشروطة بمفتاح مدفوع
    يعني أن أحدًا لن يجرّبها. ``ollama`` مجاني ويعمل بلا إنترنت، ومن
    يملك مفتاح Claude يبدّل حقلًا واحدًا.
    """
    enabled: bool = False
    provider: str = "ollama"          # ollama | anthropic | openai_compatible
    model: str = ""                   # فارغ = افتراضي المزوّد
    base_url: str = ""
    api_key_env: str = ""
    #: يُحفظ مشفَّرًا بمفتاح محلي — انظر utils/secret_store.py
    api_key: str = ""
    workspace_id: str = ""
    timeout_seconds: int = 180
    batch_chars: int = 2500
    questions_per_batch: int = 3
    max_questions: int = 20
    max_objectives: int = 8
    max_glossary: int = 25
    max_flashcards: int = 30
    flashcards_per_batch: int = 8
    augment_glossary: bool = True
    #: عند تعذّر المزوّد: أخرج قائمة مصطلحات إحصائية بدل لا شيء.
    #: ‏False يجعل غياب المزوّد يعني غياب الحزمة كلّها.
    fallback_without_model: bool = True
    #: إن تعذّر مزوّد الحزمة واستُعمل مزوّدٌ متاح لإعادة الصياغة في المهمة
    #: نفسها، تُبنى الحزمة به. رُصد: «ollama غير متاح» ⇒ 0 أهداف و0 أسئلة،
    #: بينما Claude يعمل في المهمة ذاتها. السياسة تُطبَّق على مزوّد الصياغة
    #: عند التحميل (``config/policy.py``)، فالبديل لا يتجاوزها.
    use_rewrite_provider_as_fallback: bool = True


#: قيمٌ كانت افتراضياتٍ ثم استُبدلت بأفضل منها.
#:
#: سبب وجود هذا الجدول عطلٌ صامت رأيتُه في سجلّ المستخدم: التفريغ يعمل
#: على **أربعة خيوط** على معالج بأربع أنوية وثمانية خيوط. والافتراضي في
#: الشيفرة صار ``0`` (اشتقاق من عدد الأنوية) منذ دفعة 582b812 — لكن ملف
#: الإعداد المحفوظ يحمل ``4`` من قبلها، والمحفوظ يفوز على الافتراضي.
#:
#: أي أن كل ضبطٍ أحسّنتُه لا يصل إلى **من يستعمل البرنامج أصلًا**، ويصل
#: إلى المستخدم الجديد وحده. وهذا معكوس الترتيب الصحيح.
#:
#: **والحدّ هنا ضيّق عمدًا:** نُسقط فقط ما يساوي افتراضًا سابقًا بعينه
#: مذكورًا هنا بقيمته. أي قيمة أخرى — حتى لو بدت سيّئة — اختيارُ
#: المستخدم ولا تُمسّ. والثمن المقبول أن من اختار ``4`` بيده يعود إلى
#: التلقائي؛ يراه في السجلّ ويعيده إن أراد.
SUPERSEDED_DEFAULTS: dict[str, dict[str, list]] = {
    "whisper": {
        "cpu_threads": [4],
    },
    "rewrite": {
        "max_images_per_call": [20],
    },
}


def drop_superseded_defaults(data: dict) -> list[str]:
    """يُسقط من بيانات الملف كل قيمة موروثة من افتراضٍ قديم.

    يُعيد أسماء ما أُسقط ليُسجَّل — تغييرٌ صامت في إعداد المستخدم لا
    يجوز أن يمرّ بلا أثر يمكن الرجوع إليه.
    """
    dropped: list[str] = []
    for section, fields in SUPERSEDED_DEFAULTS.items():
        saved = data.get(section)
        if not isinstance(saved, dict):
            continue
        for field, old_values in fields.items():
            if field in saved and saved[field] in old_values:
                saved.pop(field)
                dropped.append(f"{section}.{field}")
    return dropped


#: كم يوفّر فكّ التشفير الجشع (``beam_size=1``) من الزمن. **مقيس** —
#: انظر تعليق ``beam_size`` أعلاه. كان 1.7 مُقدَّرًا في حاسبة التقدير،
#: فكان التقدير المعروض للمستخدم أقصر من الواقع بنحو الثلث.
GREEDY_SPEEDUP = 1.24


def default_config_path() -> Path:
    """مسار ملف الإعداد — مصدر واحد للحقيقة لكل من يحتاجه."""
    return Path.home() / ".config" / "video_ai_doc" / "config.yaml"


class RecordingConfig(BaseModel):
    """تسجيل الشاشة عبر OBS Studio المحمول (انظر ``recording/``).

    كل الحقول افتراضها آمن: لا تنزيل ولا تسجيل يحدث بلا ضغطة صريحة
    وإقرار موافقة المشاركين في الواجهة.
    """
    enabled: bool = True
    #: ``False`` بسياسة الجهاز يمنع تنزيل OBS تلقائيًا؛ يبقى مسار يدوي.
    allow_download: bool = True
    #: مسار obs64.exe مثبَّت مسبقًا (أجهزة تديرها تقنية المعلومات).
    #: فارغ = النسخة المحمولة التي ينزّلها البرنامج.
    obs_path: str = ""
    #: مجلد حفظ التسجيلات؛ ``None`` = ``~/Videos/Maeen Recordings``.
    output_dir: Path | None = None
    capture_system_audio: bool = True
    capture_microphone: bool = True
    #: عرض الفيديو المسجَّل. 1600 يُبقي نصّ الشاشة مقروءًا دون ضخامة الملف.
    video_width: int = Field(1600, ge=640, le=3840)
    #: 10 إطارات/ث تكفي لشرائح وشرح شاشة (يحلّل البرنامج بـ3 إطارات/ث).
    video_fps: int = Field(10, ge=1, le=30)
    #: أقل مساحة حرة (جيجابايت) في مجلد الحفظ لبدء التسجيل.
    min_free_gb: float = Field(2.0, ge=0.1)

    def resolved_output_dir(self) -> Path:
        return self.output_dir or (Path.home() / "Videos" / "Maeen Recordings")


class ScreenGuideConfig(BaseModel):
    """«سجّلني — دليل خطوة بخطوة» (انظر ``screenguide/``).

    لا شيء يُسجَّل بلا ضغطة صريحة، وما يُكتب لا يُسجَّل أبدًا.
    """
    #: ``False`` (أو سياسة الجهاز ``allow_screen_guide: false``) يعطّل الزرّ.
    enabled: bool = True
    #: صورة إنفوجرافيك (ونسخة HTML) لكل إجراء، في ``infographics/``.
    infographic: bool = True
    #: صيغٌ بجانب Word: ‏html · pdf (‏pdf يحتاج Word أو LibreOffice).
    export_formats: list[str] = Field(default_factory=lambda: ["html", "pdf"])
    #: سقف الخطوات في إجراءٍ واحد.
    max_steps: int = Field(200, ge=5, le=1000)
    #: آخر دليلٍ ولغةٍ استُعملا — تُقترح في المرة القادمة.
    last_guide: str = ""
    language: str = "ar"


class SpeakersConfig(BaseModel):
    """تمييز المتحدّثين (1.28.0) — انظر ``audio/diarization``.

    قسمٌ مستقلّ لا حقلٌ في ``whisper`` عمدًا: إعداد التفريغ كلّه في بصمته،
    فتفعيل التمييز هناك كان سيعيد تفريغ كل محاضرة محفوظة (85٪ من الزمن)
    بلا سبب. هنا يُعاد التمييز وحده وما بعده.
    """
    enabled: bool = False
    #: عدد المتحدّثين إن كان معروفًا؛ 0 = يُقدَّر من الصوت.
    count: int = Field(default=0, ge=0, le=20)
    #: عتبة جمع الأدوار في متحدّث واحد. أعلى = متحدّثون أقلّ (توثيق sherpa-onnx:
    #: «A larger cluster_threshold leads to fewer clusters»).
    threshold: float = Field(default=0.5, gt=0.0, lt=1.0)
    #: المتحدّث الأطول كلامًا.
    main_label: str = "المعلّم"
    #: البقية، مرقّمين إن كانوا أكثر من واحد.
    other_label: str = "طالب"
    #: حين لا يأخذ الأطول كلامًا أغلب الوقت (اجتماع، مناظرة): «متحدّث 1»…
    #: فارغ = «معلّم/طالب» دائمًا كما في 1.28.0.
    neutral_label: str = "متحدّث"


class NightBatchConfig(BaseModel):
    """الدفعات الليلية (D-251): مجلد وارد يعمل في وقت محدد ومعين مفتوح.

    الافتراضي موقوف تمامًا، فإعداد قديم بلا هذا القسم يفتح كما كان.
    لا خدمة خلفية ولا مجدول نظام: إن كان معين مغلقًا عند الوقت بدأ
    التشغيل المستحق عند أول فتح بعده في اليوم نفسه.
    """
    enabled: bool = False
    #: مجلد الوارد الذي تُسقط فيه الملفات الجديدة؛ فارغ = لم يُختَر.
    inbox_dir: str = ""
    #: وقت التشغيل اليومي بصيغة HH:MM (24 ساعة).
    run_time: str = "02:00"
    #: أول تاريخ يستحق فيه التشغيل التلقائي. التفعيل بعد مرور وقت
    #: اليوم يجعله غدًا فلا يبدأ فورًا على غير توقع.
    not_before_date: str = ""
    #: تاريخ آخر تشغيل تلقائي مستحق اكتملت محاولته (YYYY-MM-DD).
    #: «تشغيل الآن» قبل الموعد لا يكتبه، فلا يلغي تشغيل الليلة.
    last_run_date: str = ""
    #: وقت آخر تشغيل فعلي (تلقائي أو يدوي) للعرض.
    last_run_at: str = ""
    #: ملخص عربي لآخر تشغيل: ناجح/فاشل/متخطى بأعدادها.
    last_summary: str = ""
    #: بصمة نطاق موافقة خروج البيانات وقت التفعيل. تغيّر وجهة
    #: المعالجة السحابية بعدها يوقف التشغيل التلقائي حتى موافقة جديدة.
    egress_consent_fingerprint: str = ""

    @field_validator("run_time", mode="before")
    @classmethod
    def _valid_run_time(cls, value):
        # وقت تالف في ملف محفوظ لا يسقط تحميل الإعداد كله: يعود
        # للافتراضي الآمن وتبقى الدفعات كما هي (موقوفة إن لم تفعّل).
        text = str(value or "").strip()
        parts = text.split(":")
        if len(parts) == 2 and all(p.isdigit() for p in parts):
            hour, minute = int(parts[0]), int(parts[1])
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return f"{hour:02d}:{minute:02d}"
        return "02:00"

    @field_validator("inbox_dir", "not_before_date", "last_run_date",
                     "last_run_at", "last_summary",
                     "egress_consent_fingerprint", mode="before")
    @classmethod
    def _text(cls, value):
        return str(value or "").strip()[:500]


class AppConfig(BaseModel):
    """الإعداد الجذر — يُحمَّل من YAML ويُحقن في الـ Pipeline."""
    application: ApplicationConfig = Field(default_factory=ApplicationConfig)
    whisper: TranscriptionConfig = Field(default_factory=TranscriptionConfig)
    scene_detection: SceneDetectionConfig = Field(default_factory=SceneDetectionConfig)
    frames: KeyframeConfig = Field(default_factory=KeyframeConfig)
    document: DocumentConfig = Field(default_factory=DocumentConfig)
    rewrite: RewriteSettings = Field(default_factory=RewriteSettings)
    study: StudySettings = Field(default_factory=StudySettings)
    recording: RecordingConfig = Field(default_factory=RecordingConfig)
    screen_guide: ScreenGuideConfig = Field(default_factory=ScreenGuideConfig)
    speakers: SpeakersConfig = Field(default_factory=SpeakersConfig)
    night_batch: NightBatchConfig = Field(default_factory=NightBatchConfig)

    # آخر خطأ تحميل — تقرؤه الواجهة لتُعلم المستخدم بدل ابتلاعه
    load_error: str = ""
    #: ``اسم الحقل: سبب القفل`` من سياسة الجهاز. تقرؤه الواجهة لتعطّل
    #: الحقل **مع بيان السبب**. فارغ = لا سياسة.
    policy_locked: dict = Field(default_factory=dict)
    policy_notice: str = ""

    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        """يحمّل الإعداد من YAML إن وُجد، وإلا يعيد الافتراضيات.

        إعداد تالف يجب ألا يمنع التشغيل — لكن الصمت التام عنه كان يجعل
        المستخدم يفقد كل خياراته بلا أن يعرف السبب. الآن نواصل بالافتراضيات
        **ونحتفظ بالسبب** في ``load_error`` لتعرضه الواجهة والسجلّ.
        """
        if path is None or not Path(path).exists():
            return _with_policy(cls())
        try:
            import yaml
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}

            from utils.secret_store import decrypt_field
            config_dir = Path(path).parent
            whisper_data = data.get("whisper") or {}
            if whisper_data.get("hf_token"):
                whisper_data["hf_token"] = decrypt_field(
                    whisper_data["hf_token"], config_dir)
            rewrite_data = data.get("rewrite") or {}
            if rewrite_data.get("api_key"):
                rewrite_data["api_key"] = decrypt_field(
                    rewrite_data["api_key"], config_dir)
            for profile in (rewrite_data.get("saved_profiles") or {}).values():
                if isinstance(profile, dict) and profile.get("api_key"):
                    profile["api_key"] = decrypt_field(profile["api_key"], config_dir)
            study_data = data.get("study") or {}
            if study_data.get("api_key"):
                study_data["api_key"] = decrypt_field(
                    study_data["api_key"], config_dir)

            dropped = drop_superseded_defaults(data)
            if dropped:
                from utils.logger import logger
                logger.info(
                    "أُعيدت إلى التلقائي قيمٌ موروثة من افتراضات قديمة: "
                    + "، ".join(dropped))

            return _with_policy(cls(**data))
        except Exception as exc:
            from utils.logger import logger
            message = (f"تعذّرت قراءة ملف الإعداد {path} ({exc}) — "
                       "استُخدمت القيم الافتراضية.")
            logger.warning(message)
            fallback = cls()
            fallback.load_error = message
            return _with_policy(fallback)

    def save(self, path: Path) -> None:
        import yaml
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.loads(self.model_dump_json())
        data.pop("load_error", None)   # حقل تشخيصي، لا يُحفظ

        # الأسرار تُشفَّر بمفتاح محلي قبل الكتابة — انظر utils/secret_store.
        # ``self.whisper.hf_token`` و``self.rewrite.api_key`` في الذاكرة
        # يبقيان نصًا صريحًا؛ التشفير عند حدود التسلسل فقط (هذا القاموس)
        # فلا يتأثر أي كود آخر يقرأ الإعداد أثناء التشغيل.
        from utils.secret_store import encrypt_field
        if data.get("whisper", {}).get("hf_token"):
            data["whisper"]["hf_token"] = encrypt_field(
                data["whisper"]["hf_token"], path.parent)
        if data.get("rewrite", {}).get("api_key"):
            data["rewrite"]["api_key"] = encrypt_field(
                data["rewrite"]["api_key"], path.parent)
        for profile in (data.get("rewrite", {}).get("saved_profiles") or {}).values():
            if isinstance(profile, dict) and profile.get("api_key"):
                profile["api_key"] = encrypt_field(profile["api_key"], path.parent)
        if data.get("study", {}).get("api_key"):
            data["study"]["api_key"] = encrypt_field(
                data["study"]["api_key"], path.parent)

        serialized = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(serialized, encoding="utf-8")
        tmp.replace(path)


def _with_policy(config: "AppConfig") -> "AppConfig":
    """يطبّق سياسة الجهاز على كل إعداد محمَّل — بلا استثناء.

    الموضع هنا لا في المداخل مقصود. السياسة التي تُطبَّق في الواجهة
    وسطر الأوامر ووضع الدفعات كلٌّ على حدة تبقى صحيحة حتى يُضاف مدخل
    رابع ينساها — وذلك المدخل هو الثغرة التي تُبطل السياسة كلّها.
    وهنا لا يوجد طريق إلى ``AppConfig`` لا يمرّ بهذه الدالة.

    ولا تُفشل السياسة التحميل أبدًا: ملفّ سياسة تالف يترك الإعداد كما
    هو ويُسجَّل، لأن معلّمًا مُوقَفًا عن عمله بسبب ملفّ أخطأ المسؤول في
    كتابته ليس أمنًا.
    """
    try:
        from config.policy import apply

        policy = apply(config)
        config.policy_locked = dict(policy.locked)
        config.policy_notice = policy.notice
    except Exception as exc:
        from utils.logger import logger

        # فشل التطبيق لا يفتح: الأشد تقييدًا مع بقاء العمل المحلي.
        logger.error(f"تعذّر تطبيق سياسة الجهاز: {exc} — طُبّق الأشد تقييدًا")
        for section in ("rewrite", "study"):
            settings = getattr(config, section, None)
            if settings is not None:
                settings.provider = "ollama"
                settings.base_url = "http://127.0.0.1:11434"
                settings.api_key = ""
                settings.send_images = False
        config.application.share_usage_stats = False
        config.application.audit_log = True
        config.policy_locked = {"allow_cloud_ai": "تعذّر تطبيق سياسة الجهاز"}
        config.policy_notice = "تعذّر تطبيق سياسة الجهاز — مُنعت السحابة احتياطًا"
    return config
