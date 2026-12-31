"""النافذة الرئيسية — واجهة عربية RTL بلا أي معالجة داخل خيط الواجهة."""
from __future__ import annotations

import html
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from audio.model_manager import (
    AVAILABLE_MODELS,
    DEFAULT_MODEL,
    ModelManager,
    estimate_total_processing_seconds,
)
from config.profiles import PROFILES, profile_choices
from config.settings import GREEDY_SPEEDUP, AppConfig
from core.pipeline import VideoToDocPipeline
from identity import APP_SLOGAN, APP_SLOGAN_SUB
from ui import file_dialogs, theme
from ui.dialogs import arabic_information, arabic_question, arabic_warning
from ui.jobs_panel import JobsPanelMixin
from ui.rewrite_panel import RewritePanelMixin
from ui.window_geometry import fit_window_size
from ui.worker import (
    AutoUpdateWorker,
    NightBatchWorker,
    PipelineWorker,
    ProviderTestWorker,
    ScreenTermsWorker,
)
from utils import gpu_runtime
from utils.cancellation import CancellationToken
from utils.error_reporting import format_error_for_user
from utils.gpu_manager import GPUManager, cuda_device_count
from utils.media_probe import extract_video_facts, probe_raw
from utils.timestamps import humanize_duration
from version import APP_VERSION


def elapsed_label(seconds: float) -> str:
    """D-247: زمن منقضٍ عربي — نبضٌ يفرّق العمل البطيء من التجمد."""
    total = max(0, int(seconds))
    minutes, secs = divmod(total, 60)
    if minutes:
        return f"منقضٍ {minutes} دقيقة و{secs} ثانية"
    return f"منقضٍ {secs} ثانية"


def days_label(days: int) -> str:
    """«1525 يومًا»، «3 أيام»، «يومان» — صيغة العدد العربية."""
    from utils.arabic_plural import DAYS, count_label

    return count_label(days, DAYS)


def _engine_status(name: str) -> tuple[bool, str]:
    """‏(جاهز؟، السبب) — السبب يُعرض للمستخدم كما هو.

    كان هذا الفحص يبتلع كل استثناء ويعيد ``False`` صامتًا، فيرى مستخدمٌ
    نفّذ أمر التثبيت فعلًا كلمةَ «غير مثبّت» بلا أي دلالة على السبب.
    """
    try:
        from audio.engines.registry import build_engine
        return build_engine(name).diagnose()
    except Exception as exc:
        return (False, f"تعذّر فحص المحرّك: {type(exc).__name__}: "
                       f"{str(exc)[:200]}")


def _engine_ready(name: str) -> bool:
    return _engine_status(name)[0]


VIDEO_FILTER = (
    "ملفات الفيديو (*.mp4 *.mkv *.avi *.mov *.webm *.wmv *.flv *.ts *.m4v *.mpg "
    "*.mpeg *.3gp);;كل الملفات (*)")

# ffmpeg يفكّ ما هو أكثر من ذلك بكثير، والخيار الأخير يترك الباب مفتوحًا
# لأي امتداد — القائمة للتيسير لا للتقييد.
# القائمة تطابق AUDIO_SUFFIXES في core/batch تمامًا: امتداد يظهر هنا
# وتتجاهله الدفعات/المراقب (أو العكس) سلوك متناقض يكتشفه المستخدم
# بالتجربة. ‏.webm امتداد فيديو في الدفعات، فلا يظهر هنا؛ ملف webm
# صوتي خالص يصل عبر «كل الملفات» ويُحكم بمحتواه.
AUDIO_FILTER = (
    "ملفات الصوت (*.mp3 *.m4a *.wav *.aac *.flac *.ogg *.opus *.wma *.aiff "
    "*.aif *.amr *.mka *.oga *.3ga *.caf *.ac3 *.dts *.m4b *.mp2 "
    "*.au *.ra);;كل الملفات (*)")


def _shrinkable(label: QLabel) -> QLabel:
    """نص طويل ملتف لا يفرض عرضه على الصفحة (مسار مجلد على Windows
    كلمة واحدة طويلة كانت تقصّ الرئيسية عند 900)."""
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    label.setSizePolicy(QSizePolicy.Policy.Ignored,
                        QSizePolicy.Policy.Preferred)
    return label


class MainWindow(RewritePanelMixin, JobsPanelMixin, QMainWindow):
    _open_missing_result: tuple = (None, None)
    # خطأ تشغيل المثبّت من خيط جانبي يصل الواجهة بإشارة مقيدة
    # بالطابور — Popen على خيط الواجهة حجبها >10 ثوانٍ حيًّا.
    _installer_launch_failed = pyqtSignal(str)
    def __init__(self, config: Optional[AppConfig] = None,
                 config_path: Optional[Path] = None) -> None:
        super().__init__()
        self.config = config or AppConfig()
        from config.settings import default_config_path
        self.config_path = config_path or default_config_path()
        self.model_manager = ModelManager(self.config.whisper.download_root)
        self.video_path: Optional[Path] = None
        # هل المصدر المختار ملف صوتي خالص؟ يحدّده الزر الذي اختِير منه.
        self.audio_only: bool = False
        self.thread: Optional[QThread] = None
        self.worker: Optional[PipelineWorker] = None
        self.cancel_token: Optional[CancellationToken] = None
        self.result_path: Optional[Path] = None
        self._test_thread: Optional[QThread] = None
        self._test_worker: Optional[ProviderTestWorker] = None
        self._terms_thread: Optional[QThread] = None
        self._terms_worker: Optional[ScreenTermsWorker] = None
        self._update_thread: Optional[QThread] = None
        self._update_worker: Optional[AutoUpdateWorker] = None
        # حالة الإغلاق معرّفة منذ الولادة: قارئ مباشر قبل أول start()
        # كان ينهار بـAttributeError (فشل CI ويندوز PR 135).
        self._shutting_down = False
        self._shutdown_complete = False
        self._shutdown_threads: list = []
        self._shutdown_ticks = 0
        # مثبِّت تحديث نزل أثناء معالجة: يُثبَّت بعد انتهائها (D-300).
        self._pending_update_install: Optional[tuple] = None
        self._night_thread: Optional[QThread] = None
        self._night_worker: Optional[NightBatchWorker] = None
        self._night_deferred_key: str = ""
        self._night_blocked_at: Optional[datetime] = None
        self._build_ui()
        self._refresh_entitlement_locks()
        self._apply_accessibility()
        # H20: آخر مستند مكتمل من جلسات سابقة يُستعاد عند الفتح،
        # أو يظهر سبب التعطيل — لا زر معطّل صامت رغم اكتمالات قديمة.
        self._refresh_open_button()
        self._refresh_profile_notice()
        self._warn_if_config_failed_to_load()
        # إبلاغٌ دوريّ مقيَّد بالوقت (مرّة كل 6 ساعات على الأكثر) — انظر
        # ``utils/stats_report``. لا شيء قبل موافقة المستخدم (1.20.0)، ولا
        # شيء إن عطّله أو منعته السياسة. السؤال بعد ظهور النافذة.
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(0, self._ask_usage_stats_then_report)
        # تحديث تلقائي عند الفتح (قرار محمد): فحص GitHub في الخلفية بعد
        # ظهور النافذة، بلا زر يدوي وبلا تعطيل الفتح عند فشل الشبكة.
        QTimer.singleShot(1500, self._auto_update_check)
        QTimer.singleShot(0, self._refresh_gpu_offer)
        # وبرنامج يبقى مفتوحًا أيامًا لا يفوته إصدار جديد: إعادة فحص
        # كل 6 ساعات ما دام يعمل.
        self._update_timer = QTimer(self)
        self._update_timer.timeout.connect(self._auto_update_check)
        self._update_timer.start(6 * 60 * 60 * 1000)
        # مطالبة استرداد ظاهرة عند إعادة الفتح (Q22/T-44): مهمة
        # توقفت قبل اكتمالها لا تختفي بصمت.
        QTimer.singleShot(800, self._offer_recovery)
        # الدفعات الليلية (D-251): فحص استحقاق عند الفتح (تعويض
        # اليوم نفسه إن فات الوقت ومعين مغلق) ثم كل 30 ثانية.
        self._night_timer = QTimer(self)
        self._night_timer.timeout.connect(self._check_night_batch_due)
        self._night_timer.start(30 * 1000)
        QTimer.singleShot(1200, self._check_night_batch_due)

    # ------------------------------------------------------------------
    #: 1.22.5 — الاسم الذي ينطقه قارئ الشاشة لكل حقل بلا نصّ عليه. تسميةٌ
    #: (``QLabel``) تجاور الحقل ولا تُربط به لا يقرؤها القارئ: كان 17 حقلًا من
    #: 59 عنصرًا تفاعليًّا تُنطق «مربّع تحرير» أو «قائمة» بلا اسم. الاسم هنا
    #: نصّ التسمية الظاهرة نفسه، و``test_release_1_22_5`` يفشل إن أُضيف حقل
    #: جديد بلا اسم.
    ACCESSIBLE_NAMES = {
        "profile_combo": "نوع التسجيل",
        "model_combo": "نموذج التفريغ",
        "beam_combo": "أسلوب التفريغ",
        "hf_token_input": "رمز HuggingFace",
        "provider_combo": "مزوّد إعادة الصياغة",
        "anthropic_model_combo": "نموذج المعالجة",
        "api_key_input": "مفتاح الوصول",
        "preset_combo": "المزوّد المتوافق",
        "base_url_input": "عنوان الخادم",
        "model_input": "اسم النموذج لدى المزوّد",
        "api_version_input": "إصدار الواجهة",
        "workspace_input": "معرّف مساحة العمل",
        "logo_combo": "شعار المستندات والمخرجات",
        "clip_start_input": "عالج من (بداية المقطع)",
        "clip_end_input": "عالج إلى (نهاية المقطع)",
        "glossary_input": "مصطلحات المادة وأسماء الأعلام",
        "study_provider": "مزوّد الحزمة التعليمية",
        "timeout_spin": "مهلة انتظار ردّ النموذج",
        "speakers_count_spin": "عدد المتحدّثين (صفر = تلقائي)",
        "log": "سجلّ المعالجة",
    }

    #: اختصارات المسار الأساسي: اختر ← ابدأ ← افتح. «إلغاء» بلا اختصار عمدًا —
    #: ضغطةٌ بالخطأ تُضيع ساعات معالجة.
    SHORTCUTS = (
        ("browse_button", "Ctrl+O"),
        ("start_button", "Ctrl+Return"),
        ("pause_button", "Ctrl+P"),
        ("open_button", "Ctrl+Shift+O"),
        ("log_toggle", "Ctrl+L"),
    )

    def _apply_accessibility(self) -> None:
        from ui.a11y import apply_accessible_names

        apply_accessible_names(self)
        for attr, name in self.ACCESSIBLE_NAMES.items():
            widget = getattr(self, attr, None)
            if widget is not None and not widget.accessibleName():
                widget.setAccessibleName(name)
        for attr, keys in self.SHORTCUTS:
            button = getattr(self, attr, None)
            if button is None:
                continue
            # ``QShortcut`` على النافذة لا ``setShortcut`` على الزرّ: أزرارٌ هنا
            # يتبدّل نصّها («إيقاف مؤقت»/«استئناف»)، وتبديل النصّ قد يمسح
            # اختصار الزرّ. و``click`` لا يفعل شيئًا والزرّ معطَّل.
            sequence = QKeySequence(keys)
            shortcut = QShortcut(sequence, self)
            shortcut.activated.connect(button.click)
            hint = sequence.toString(QKeySequence.SequenceFormat.NativeText)
            tip = button.toolTip()
            button.setToolTip(f"{tip}\n({hint})" if tip else f"({hint})")

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.setWindowTitle(f"معين — {APP_SLOGAN}")
        # الحد الأدنى يكفي أضيق مجموعة؛ الباقي يتكفّل به التمرير
        self.setMinimumSize(720, 480)
        # D-246: الحجم الثابت 1180×820 كان يتجاوز منطقة عمل شاشة
        # 1366×768 (728) فيُقصّ الصف السفلي عند كل فتح؛ يُقاس على
        # منطقة عمل الشاشة الحالية ولا يتجاوزها.
        screen = self.screen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(*fit_window_size(available.width(), available.height()))
        else:
            self.resize(1180, 820)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

        # منطقة تمرير حول المحتوى كله.
        #
        # بدونها ينهار التصميم: ‏QVBoxLayout عندما يقلّ ارتفاع النافذة عن
        # مجموع الارتفاعات الدنيا للمجموعات يضغطها فوق بعضها، فتُرسم
        # الصفوف على بعضها ويصير النص غير مقروء. ومع نمو الواجهة
        # (خيارات متقدّمة، محرّكات، مفاتيح) صار المجموع يتجاوز شاشات
        # كثيرة. التمرير يجعل الانهيار مستحيلًا مهما أُضيف لاحقًا.
        #
        # صفحتان (1.15): «الرئيسية» فيها ما يتغيّر في كل مهمّة — المصدر
        # ومجلد الحفظ والتشغيل — ثم إحصاءات المستخدم؛ و«الإعدادات» فيها
        # كل ما يُضبط مرّة ويُنسى. ``layout`` هو الرئيسية و``settings_layout``
        # الإعدادات، وأسماء العناصر لم تتغيّر.
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(20, 4, 20, 12)
        layout.setSpacing(20)
        settings_root = QWidget()
        settings_layout = QVBoxLayout(settings_root)
        settings_layout.setContentsMargins(20, 4, 20, 28)
        settings_layout.setSpacing(20)

        layout.addWidget(self._build_upgrade_banner())
        layout.addWidget(self._build_gpu_banner())
        self._build_source_section(layout)

        self._build_model_section(settings_layout)

        self._build_rewrite_section(settings_layout)

        self._build_advanced_section(settings_layout)

        self._build_run_section(layout)

        # --- الإحصاءات ---
        from ui.dashboard import StatsDashboard
        self.dashboard = StatsDashboard(self._collect_stats, self.show_jobs)
        layout.addWidget(self.dashboard)
        layout.addStretch(1)

        # --- الخصوصية والإحصاءات (الإعدادات) ---
        settings_layout.addWidget(self._build_privacy_box())
        from licensing import app_gate as _gate
        if _gate.licensing_enabled():
            settings_layout.addWidget(self._build_license_box())
        settings_layout.addStretch(1)

        self.pages = QStackedWidget()
        for page in (root, settings_root):
            scroll = QScrollArea()
            scroll.setWidget(page)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.pages.addWidget(scroll)

        # هيكل إعادة التصميم: شريط جانبي داكن بكامل الارتفاع يحمل
        # الهوية والتنقّل والترخيص، ومحتوى فاتح بترويسة صفحة واضحة.
        shell = QWidget()
        shell_layout = QHBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        shell_layout.addWidget(self._build_sidebar())
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(self._build_header())
        content_layout.addWidget(self.pages, 1)
        # D-474: شريط بدء ثابت خارج منطقة التمرير — زر المعالجة ظاهر
        # دائمًا في الرئيسية بلا نزول، ويختفي في الإعدادات.
        content_layout.addWidget(self.sticky_action_bar)
        shell_layout.addWidget(content, 1)
        self.setCentralWidget(shell)
        self.show_page(0)
        self.dashboard.refresh()

        # Initialize UI state after all widgets are created
        self._on_engine_changed()

    def _build_source_section(self, layout: QVBoxLayout) -> None:
        """بطاقة البدء: عنوان وعد، منطقة اختيار كبيرة، ومصادر بديلة.

        إعادة تصميم 2026-12-23: فعل أساسي واحد ظاهر (اختيار فيديو داخل
        منطقة الاختيار)، والبقية بطاقات مصدر هادئة — لا خمسة أزرار
        متساوية الوزن تتنافس على العين.
        """
        card = QFrame()
        card.setObjectName("card")
        theme.shadow(card)
        box = QVBoxLayout(card)
        box.setContentsMargins(24, 14, 24, 14)
        box.setSpacing(10)

        title = QLabel(APP_SLOGAN)
        title.setObjectName("heroTitle")
        box.addWidget(title)
        subtitle = QLabel(
            f"{APP_SLOGAN_SUB} — فيديو شرح أو اجتماع أو محاضرة صوتية "
            "يصير دليلًا مرقّمًا بلقطات وخطوات، وبطاقات وشرائح وصيغًا "
            "متعددة، والمعالجة على جهازك.")
        subtitle.setObjectName("heroSubtitle")
        subtitle.setWordWrap(True)
        subtitle.setMinimumWidth(0)
        subtitle.setSizePolicy(QSizePolicy.Policy.Expanding,
                               QSizePolicy.Policy.Preferred)
        box.addWidget(subtitle)

        # منطقة الاختيار: إطار متقطّع كبير، اسم الملف وزر الاختيار.
        drop = QFrame()
        drop.setObjectName("dropZone")
        drop_layout = QVBoxLayout(drop)
        drop_layout.setContentsMargins(24, 14, 24, 14)
        drop_layout.setSpacing(8)
        drop_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.file_label = QLabel("لم يُختَر ملف بعد")
        self.file_label.setObjectName("fileName")
        self.file_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _shrinkable(self.file_label)
        drop_layout.addWidget(self.file_label)
        hint = QLabel("ابدأ باختيار فيديو شرح أو اجتماع")
        hint.setObjectName("fileHint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.file_hint = hint
        drop_layout.addWidget(hint)
        browse = QPushButton("اختيار فيديو…")
        browse.setProperty("primary", "true")
        browse.setProperty("sourcePrimary", "true")
        browse.setCursor(Qt.CursorShape.PointingHandCursor)
        browse.setToolTip("المسار الأساسي: فيديو شرح أو اجتماع يصير منظومة معرفية بلقطات وخطوات وصيغ متعددة.")
        browse.clicked.connect(self.choose_file)
        self.browse_button = browse
        self.clear_source_button = QPushButton("مسح الاختيار")
        self.clear_source_button.setCursor(
            Qt.CursorShape.PointingHandCursor)
        self.clear_source_button.setToolTip(
            "يمسح الملف المختار ويعطّل «ابدأ المعالجة» حتى تختار غيره.")
        self.clear_source_button.clicked.connect(self._clear_source)
        self.clear_source_button.setEnabled(False)
        browse_row = QHBoxLayout()
        browse_row.addStretch(1)
        browse_row.addWidget(browse)
        browse_row.addWidget(self.clear_source_button)
        browse_row.addStretch(1)
        drop_layout.addLayout(browse_row)
        box.addWidget(drop)

        self._build_services(box)

        output_row = QHBoxLayout()
        output_row.setSpacing(8)
        output_caption = QLabel("مجلد الحفظ")
        output_caption.setObjectName("sectionHint")
        output_row.addWidget(output_caption)
        self.output_label = QLabel(str(self.config.application.output_dir))
        _shrinkable(self.output_label)
        self.output_label.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        change_output = QPushButton("تغيير…")
        change_output.setProperty("ghost", "true")
        change_output.clicked.connect(self.choose_output_dir)
        output_row.addWidget(self.output_label, 1)
        output_row.addWidget(change_output)
        box.addLayout(output_row)

        layout.addWidget(card)

    def _build_services(self, box: QVBoxLayout) -> None:
        """D-474: الخدمات الخمس 3+2 بعنوان ووصف و«ابدأ الخدمة»."""
        # مصادر بديلة كبطاقات هادئة.
        browse_audio = QPushButton("ملف صوتي\nمحاضرة أو مقابلة\nمنظومة معرفية بلا لقطات\nابدأ الخدمة")
        browse_audio.setToolTip(
            "يقبل أي امتداد صوتي يفكّه ffmpeg — mp3، m4a، wav، flac، opus…\n"
            "المخرج منظومة معرفية منسّقة بالكامل بلا لقطات شاشة.")
        browse_audio.clicked.connect(self.choose_audio_file)
        browse_folder = QPushButton("مجلد كامل\nملفات وسائط تباعًا\nكل ملف واحدًا بعد الآخر\nابدأ الخدمة")
        browse_folder.setToolTip(
            "يعالج كل ملفات الوسائط في مجلد، واحدًا تلو الآخر.\n"
            "فشل ملف لا يوقف البقية.")
        browse_folder.clicked.connect(self.choose_folder)
        self.batch_button = browse_folder
        self.record_button = QPushButton("تسجيل الشاشة\nشرح أو اجتماع مباشر\nيسجّل ثم يعالج التسجيل\nابدأ الخدمة")
        self.record_button.setToolTip(
            "يسجّل شاشتك وصوت الجهاز والميكروفون أثناء أي شرح أو اجتماع "
            "(Teams أو Zoom أو Meet أو بدونها)، ثم يعالج التسجيل كأي فيديو.\n"
            "يشترط إقرارك بعلم المشاركين وموافقتهم.")
        self.record_button.clicked.connect(self.record_meeting)
        if not self.config.recording.enabled:
            self.record_button.setEnabled(False)
            self.record_button.setToolTip(
                self._policy_reason("allow_meeting_recording")
                or "تسجيل الشاشة معطّل.")
        from screenguide import screen_guide_supported
        self.screen_guide_button = QPushButton(
            "سجّلني: دليل خطوة بخطوة\nكل نقرة تصبح خطوة مرقّمة بصورتها في دليل جاهز\nابدأ الخدمة")
        self.screen_guide_button.setToolTip(
            "تنفّذ الإجراء بنفسك في أي برنامج، وكل نقرة تصبح خطوة مرقّمة بصورتها،\n"
            "ثم يُكتب دليل مصوّر (Word وPDF وصفحة ويب) وإنفوجرافيك لكل إجراء.\n"
            "ما تكتبه لا يُسجَّل أبدًا.")
        self.screen_guide_button.clicked.connect(self.open_screen_guide)
        if not self.config.screen_guide.enabled:
            self.screen_guide_button.setEnabled(False)
            self.screen_guide_button.setToolTip(
                self._policy_reason("allow_screen_guide") or "«سجّلني» معطّل.")
        elif not screen_guide_supported():
            self.screen_guide_button.setEnabled(False)
            self.screen_guide_button.setToolTip("يحتاج معين على Windows.")
        for btn in (browse_audio, browse_folder, self.record_button):
            btn.setProperty("sourceCard", "true")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.screen_guide_button.setProperty("featured", "true")
        self.screen_guide_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.screen_guide_button.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft)
        services_head = QHBoxLayout()
        services_head.setSpacing(12)
        services_title = QLabel("أو اختر خدمة أخرى")
        services_title.setObjectName("sectionTitle")
        services_head.addWidget(services_title)
        services_hint = QLabel("اضغط أي خدمة لتبدأ مباشرة")
        services_hint.setObjectName("sectionHint")
        services_head.addWidget(services_hint)
        services_head.addStretch(1)
        box.addLayout(services_head)
        for btn in (browse_audio, browse_folder, self.record_button,
                    self.screen_guide_button):
            btn.setMinimumHeight(74)
            btn.setMinimumWidth(0)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored,
                              QSizePolicy.Policy.Preferred)
        alt = QGridLayout()
        alt.setSpacing(12)
        for i, btn in enumerate((browse_audio, browse_folder,
                                 self.record_button)):
            alt.addWidget(btn, 0, i)
            alt.setColumnStretch(i, 1)
        box.addLayout(alt)
        # الدفعات الليلية (D-251): مدخل ظاهر بجانب مصادر البدء،
        # مفرّق عن «مجلد كامل» الفوري بأنه يعمل وحده في وقته.
        self.night_batch_button = QPushButton(
            "الدفعات الليلية\nكل ملف جديد يُعالج تلقائيًا مرة واحدة في وقته\nابدأ الخدمة")
        self.night_batch_button.setProperty("sourceCard", "true")
        self.night_batch_button.setCursor(
            Qt.CursorShape.PointingHandCursor)
        self.night_batch_button.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft)
        self.night_batch_button.setToolTip(
            "اختر مجلد وارد ووقتًا: كل ملف جديد فيه يُعالج مرة واحدة "
            "في الوقت المحدد ومعين مفتوح، وإن كان مغلقًا عند الوقت "
            "بدأ عند أول فتح بعده في اليوم نفسه.")
        self.night_batch_button.clicked.connect(self.open_night_batch)
        self.night_batch_button.setMinimumHeight(74)
        self.night_batch_button.setMinimumWidth(0)
        self.night_batch_button.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        second_row = QHBoxLayout()
        second_row.setSpacing(12)
        second_row.addWidget(self.screen_guide_button, 1)
        second_row.addWidget(self.night_batch_button, 1)
        box.addLayout(second_row)

    def _build_model_section(self, settings_layout: QVBoxLayout) -> None:
        """قسم «نموذج التفريغ» — جزء من ``_build_ui`` (1.22.7)."""
        # --- النموذج ---
        model_box = QGroupBox("نموذج التفريغ")
        model_layout = QVBoxLayout(model_box)
        model_layout.setSpacing(14)

        # محرّك التفريغ (ADR-017). لا تُعرض القائمة حين لا يوجد خيار
        # فعلي — صفٌّ بخيار وحيد ضجيج بصري لا معلومة.
        from audio.engines.registry import available_engines, listed_engines

        show_optional = bool(
            getattr(self.config.whisper, "show_optional_engines", False))
        names = listed_engines(show_optional)
        infos = {i.name: i for i in available_engines(show_optional)}

        self.engine_combo = QComboBox()
        self.engine_combo.setMaximumWidth(520)
        self.engine_combo.setMinimumContentsLength(16)
        self.engine_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for name in names:
            info = infos.get(name)
            if info is None:
                continue
            # الفحص هنا لا يستورد شيئًا (‏find_spec)، فلا يُحمّل PyTorch
            mark = "" if _engine_ready(name) else "  (غير مثبّت)"
            self.engine_combo.addItem(f"{info.label_ar}{mark}", name)
        index = self.engine_combo.findData(self.config.whisper.engine)
        if index >= 0:
            self.engine_combo.setCurrentIndex(index)
        self.engine_combo.currentIndexChanged.connect(self._on_engine_changed)

        if self.engine_combo.count() > 1:
            engine_row = QHBoxLayout()
            engine_row.addWidget(QLabel("المحرّك:"))
            engine_row.addWidget(self.engine_combo, 1)
            model_layout.addLayout(engine_row)
        else:
            self.engine_combo.hide()

        # ── نوع المحتوى ──────────────────────────────────────────
        # أهمّ اختيار في الشاشة، ولذلك يسبق كل ما يتعلّق بالنموذج:
        # مجموعة إعدادات واحدة معايرة على محاضرة بشرائح كانت تُطبَّق على
        # كل شيء. تسجيل شرح برنامج مدّته 8.5 دقائق أعطى 131 مشهدًا و35
        # صورة بها؛ وبملفّه الصحيح 30 مشهدًا و15 صورة، ودرجة قابلية
        # القراءة من 13 إلى 39.
        profile_row = QHBoxLayout()
        self.profile_combo = QComboBox()
        self.profile_combo.setMaximumWidth(520)
        self.profile_combo.setMinimumContentsLength(16)
        self.profile_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for key, label in profile_choices():
            profile = PROFILES[key]
            suffix = "" if profile.measured else "  (قيم مبدئية)"
            self.profile_combo.addItem(f"{label}{suffix}", key)
            self.profile_combo.setItemData(
                self.profile_combo.count() - 1,
                profile.description, Qt.ItemDataRole.ToolTipRole)
        index = self.profile_combo.findData(
            self.config.application.content_profile)
        self.profile_combo.setCurrentIndex(index if index >= 0 else 0)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        profile_row.addWidget(QLabel("نوع التسجيل:"))
        profile_row.addWidget(self.profile_combo, 1)
        profile_row.addStretch(1)
        model_layout.addLayout(profile_row)

        # تحذير OCR يظهر تحت القائمة مباشرةً — عند الاختيار لا بعد ساعة.
        self.profile_notice = QLabel("")
        self.profile_notice.setWordWrap(True)
        self.profile_notice.setStyleSheet(f"color: {theme.WARNING};")
        # نصٌّ غنيّ ورابطٌ يُفتَح مباشرةً: انظر ``_refresh_profile_notice``.
        self.profile_notice.setTextFormat(Qt.TextFormat.RichText)
        self.profile_notice.setOpenExternalLinks(True)
        self.profile_notice.setVisible(False)
        model_layout.addWidget(self.profile_notice)

        model_row = QHBoxLayout()
        self.model_combo = QComboBox()
        self.model_combo.setMaximumWidth(520)
        self.model_combo.setMinimumContentsLength(16)
        self.model_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for spec in AVAILABLE_MODELS:
            self.model_combo.addItem(self._model_item_text(spec), spec.name)
        # يُستعاد المحفوظ قبل ربط الإشارة: كانت القائمة تبدأ دائمًا بأوّل
        # نموذج، و``start()`` يكتب اختيارها فوق الإعداد — فيضيع اختيار
        # المعلّم (ومعالج أول تشغيل) عند كل إقلاع.
        saved = self.model_combo.findData(self.config.whisper.model_size)
        if saved >= 0:
            self.model_combo.setCurrentIndex(saved)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        model_row.addWidget(QLabel("النموذج:"))
        model_row.addWidget(self.model_combo, 1)
        # باقٍ بعد «لا تذكّرني»: من رفض اليوم يجد الزرّ هنا غدًا.
        self.gpu_button = QPushButton("تسريع كرت الشاشة…")
        self.gpu_button.setToolTip("تنزيل مكتبات NVIDIA مرّة واحدة لتسريع التفريغ.")
        self.gpu_button.clicked.connect(self._download_gpu_runtime)
        self.gpu_button.setVisible(False)
        model_row.addWidget(self.gpu_button)
        model_row.addStretch(1)

        model_layout.addLayout(model_row)
        # أسلوب التفريغ في صفٍّ مستقل: مشاركته صفَّ النموذج كانت تقصّ
        # عناصر يسار الإعدادات عند عرض 1200px (مراجعة تصميم 2026-12-23).
        beam_row = QHBoxLayout()
        beam_row.addWidget(QLabel("أسلوب التفريغ:"))
        self.beam_combo = QComboBox()
        self.beam_combo.setMaximumWidth(520)
        self.beam_combo.setMinimumContentsLength(16)
        self.beam_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.beam_combo.addItem("دقيق (الافتراضي)", 5)
        self.beam_combo.addItem(
            f"سريع — أسرع ~{GREEDY_SPEEDUP:.2f}×", 1)
        self.beam_combo.setToolTip(
            "الدقيق يراجع بدائل الكلمات قبل اختيارها، والسريع يختار أول\n"
            f"بديل: أسرع بـ{GREEDY_SPEEDUP:.2f}× ويغيّر نحو 3.7٪ من الكلمات\n"
            "(مقيس على شرح عربي). اتركه دقيقًا إلا إن ضاق الوقت.")
        index = self.beam_combo.findData(self.config.whisper.beam_size)
        self.beam_combo.setCurrentIndex(index if index >= 0 else 0)
        self.beam_combo.currentIndexChanged.connect(self._on_beam_changed)
        beam_row.addWidget(self.beam_combo, 1)
        beam_row.addStretch(1)
        model_layout.addLayout(beam_row)

        # رمز HuggingFace — النماذج مقيّدة الوصول تحتاجه. الحقل هنا بدل
        # setx: ذاك لا يؤثر على البرامج المفتوحة، فيضبطه المستخدم ويظل
        # يرى «مقيّد الوصول» بلا أن يفهم السبب.
        self.hf_row = QWidget()
        hf_layout = QHBoxLayout(self.hf_row)
        hf_layout.setContentsMargins(0, 0, 0, 0)
        hf_layout.addWidget(QLabel("رمز HuggingFace:"))
        self.hf_token_input = QLineEdit()
        self.hf_token_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.hf_token_input.setPlaceholderText(
            "hf_…  (يلزم للنماذج مقيّدة الوصول · يُحفظ على جهازك)")
        self.hf_token_input.setMinimumWidth(0)
        self.hf_token_input.setSizePolicy(QSizePolicy.Policy.Ignored,
                                          QSizePolicy.Policy.Preferred)
        self.hf_token_input.setText(self.config.whisper.hf_token)
        self.hf_token_input.textChanged.connect(self._on_hf_token_typed)
        hf_layout.addWidget(self.hf_token_input, 1)
        self.hf_help_button = QPushButton("كيف أحصل عليه؟")
        self.hf_help_button.clicked.connect(self.show_hf_help)
        hf_layout.addWidget(self.hf_help_button)
        model_layout.addWidget(self.hf_row)

        self.engine_note = QLabel("")
        self.engine_note.setWordWrap(True)
        self.engine_note.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        model_layout.addWidget(self.engine_note)
        settings_layout.addWidget(model_box)

    def _build_rewrite_section(self, settings_layout: QVBoxLayout) -> None:
        """قسم «صياغة النص» — جزء من ``_build_ui`` (1.22.7)."""
        # --- صياغة النص ---
        rewrite_box = QGroupBox("صياغة النص (اختياري)")
        rewrite_layout = QVBoxLayout(rewrite_box)
        rewrite_layout.setSpacing(14)
        self.rewrite_check = QCheckBox(
            "إعادة صياغة التفريغ إلى نص وثيقة احترافي بالذكاء الاصطناعي")
        self.rewrite_check.setChecked(self.config.rewrite.enabled)
        self.rewrite_check.stateChanged.connect(self._on_rewrite_toggled)
        rewrite_layout.addWidget(self.rewrite_check)

        provider_row = QHBoxLayout()
        provider_row.addWidget(QLabel("المزوّد:"))
        self.provider_combo = QComboBox()
        self.provider_combo.setMaximumWidth(520)
        self.provider_combo.setMinimumContentsLength(16)
        self.provider_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        from ai.providers import GENERIC_API_KEY_PLACEHOLDER, provider_choices
        for value, label in provider_choices(self._managed_allowed()):
            self.provider_combo.addItem(label, value)
        current = self.provider_combo.findData(self.config.rewrite.provider)
        if current < 0:
            # مزوّد محفوظ لم يعد متاحًا (مثل «المُدار» بكود غير مُدار).
            current = max(0, self.provider_combo.findData("anthropic"))
            self.config.rewrite.provider = self.provider_combo.itemData(current)
        self.provider_combo.setCurrentIndex(current)
        self.provider_combo.currentIndexChanged.connect(self._on_rewrite_toggled)
        provider_row.addWidget(self.provider_combo, 1)
        self.usage_button = QPushButton("سجل الاستهلاك")
        self.usage_button.clicked.connect(self.show_usage_dialog)
        provider_row.addWidget(self.usage_button)
        self.check_button = QPushButton("فحص الاتصال")
        self.check_button.setToolTip(
            "يفحص الكود والخادم وارتباط الجهاز ونداء المعالجة بالذكاء الاصطناعي خطوةً خطوة\n"
            "(يستهلك أقل من دقيقة رصيد) — لتشخيص جهازٍ لا تعمل عليه الصياغة.")
        self.check_button.clicked.connect(self.check_managed_connection)
        provider_row.addWidget(self.check_button)
        provider_row.addStretch(1)
        self.provider_row = QWidget()
        self.provider_row.setLayout(provider_row)
        rewrite_layout.addWidget(self.provider_row)

        self.key_row = QWidget()
        key_row = QHBoxLayout(self.key_row)
        key_row.setContentsMargins(0, 0, 0, 0)
        key_row.addWidget(QLabel("مفتاح الوصول:"))
        self.api_key_input = QLineEdit()
        self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_input.setPlaceholderText(GENERIC_API_KEY_PLACEHOLDER)
        self.api_key_input.setText(self.config.rewrite.api_key)
        self.api_key_input.textChanged.connect(self._on_key_typed)
        key_row.addWidget(self.api_key_input, 1)
        self.test_button = QPushButton("اختبار وحفظ")
        self.test_button.clicked.connect(self.test_and_save_key)
        key_row.addWidget(self.test_button)
        rewrite_layout.addWidget(self.key_row)

        self._build_compat_box(rewrite_layout)

        self.workspace_row = QWidget()
        workspace_row = QHBoxLayout(self.workspace_row)
        workspace_row.setContentsMargins(0, 0, 0, 0)
        workspace_row.addWidget(QLabel("معرّف مساحة العمل:"))
        self.workspace_input = QLineEdit()
        self.workspace_input.setPlaceholderText(
            "اتركه فارغًا إلا إن طلبه الخطأ")
        self.workspace_input.setText(self.config.rewrite.workspace_id)
        self.workspace_input.textChanged.connect(
            lambda t: setattr(self.config.rewrite, "workspace_id", t.strip()))
        workspace_row.addWidget(self.workspace_input, 1)
        rewrite_layout.addWidget(self.workspace_row)

        # 1.22.7: كانت في ملف الإعداد وحده — وكل إعداد من الواجهة. نموذج محلّي
        # كبير على معالج بطيء يتجاوز ثلاث دقائق للدفعة فيفشل بلا سبيل للتعديل.
        timeout_row = QHBoxLayout()
        timeout_row.addWidget(QLabel("مهلة انتظار ردّ النموذج:"))
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(self.TIMEOUT_RANGE[0], self.TIMEOUT_RANGE[1])
        self.timeout_spin.setSingleStep(30)
        self.timeout_spin.setSuffix(" ثانية")
        self.timeout_spin.setValue(max(self.TIMEOUT_RANGE[0], min(
            self.TIMEOUT_RANGE[1], int(self.config.rewrite.timeout_seconds or 180))))
        self.timeout_spin.setToolTip(
            "كم ينتظر البرنامج ردّ النموذج على الدفعة الواحدة قبل أن يعيد المحاولة.\n"
            "ارفعها إن كان النموذج محلّيًّا على جهاز بلا كرت شاشة.\n"
            "تسري على إعادة الصياغة والحزمة التعليمية. «معين المُدار» لا ينتظر\n"
            "أقل من 320 ثانية أيًّا كانت القيمة.")
        self.timeout_spin.valueChanged.connect(self._on_timeout_changed)
        timeout_row.addWidget(self.timeout_spin)
        timeout_row.addStretch(1)
        rewrite_layout.addLayout(timeout_row)

        # الوضع المرئي المحلي: اللقطات صورًا لنموذج على الجهاز وحده.
        # الصور لا تخرج أبدًا؛ للسحابة يذهب نص التفريغ ونص OCR فقط.
        self.vision_check = QCheckBox(
            "كتابة المستند من لقطات الشاشة والكلام معًا (محليًا فقط)")
        self.vision_check.setChecked(bool(getattr(self.config.rewrite, "send_images", True)))
        self.vision_check.setToolTip(
            "يعمل مع نموذج مرئي محلي على جهازك نفسه: يرى "
            "الشاشة فيسمّي القوائم والأزرار كما تظهر. الصور لا تُرسل إلى "
            "أي مزوّد سحابي أبدًا — عند المعالجة السحابية تُقرأ اللقطات "
            "محليًا ويُرسل نصّها (OCR) مع نص التفريغ فقط.")
        def _vision_toggled(state) -> None:
            self.config.rewrite.send_images = self.vision_check.isChecked()
            self._refresh_privacy_header()
        self.vision_check.stateChanged.connect(_vision_toggled)
        reason = self._policy_reason("allow_cloud_images")
        if reason:
            self.vision_check.setEnabled(False)
            self.vision_check.setToolTip(reason)
        rewrite_layout.addWidget(self.vision_check)

        self.rewrite_note = QLabel("")
        self.rewrite_note.setWordWrap(True)
        self.rewrite_note.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        rewrite_layout.addWidget(self.rewrite_note)
        settings_layout.addWidget(rewrite_box)
        self._update_rewrite_note()
        # كود «مُدار» مفعّل ولا مفتاح محفوظ؟ اختر المزوّد المُدار تلقائيًا.
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(800, self._auto_pick_managed)

    def _build_advanced_section(self, settings_layout: QVBoxLayout) -> None:
        """قسم «خيارات متقدّمة» — جزء من ``_build_ui`` (1.22.7)."""
        # --- خيارات متقدّمة ---
        advanced = QGroupBox("خيارات متقدّمة")
        advanced_layout = QVBoxLayout(advanced)
        advanced_layout.setSpacing(14)

        # نطاق المعالجة: أرخص طريقة لتجربة إعداد على محاضرة طويلة
        clip_row = QHBoxLayout()
        clip_row.addWidget(QLabel("عالج من:"))
        self.clip_start_input = QLineEdit()
        self.clip_start_input.setPlaceholderText("00:00  (اتركه فارغًا للبداية)")
        self.clip_start_input.setMaximumWidth(160)
        clip_row.addWidget(self.clip_start_input)
        clip_row.addWidget(QLabel("إلى:"))
        self.clip_end_input = QLineEdit()
        self.clip_end_input.setPlaceholderText("05:00  (اتركه فارغًا للنهاية)")
        self.clip_end_input.setMaximumWidth(160)
        clip_row.addWidget(self.clip_end_input)
        self.clip_hint = QLabel(
            "لتجربة الإعدادات بسرعة قبل معالجة الملف كاملًا")
        _shrinkable(self.clip_hint)
        self.clip_hint.setStyleSheet(
            f"color: {theme.MUTED}; font-size: 12px;")
        clip_row.addWidget(self.clip_hint, 1)
        for field in (self.clip_start_input, self.clip_end_input):
            field.textChanged.connect(self._refresh_estimate)
        advanced_layout.addLayout(clip_row)

        # مصطلحات المادة: أرخص رفع للدقة على أسماء الأعلام
        advanced_layout.addWidget(QLabel("مصطلحات المادة وأسماء الأعلام فيها:"))
        self.glossary_input = QTextEdit()
        self.glossary_input.setPlaceholderText(
            "مثال: بوذا، اليوغا، كازابلانكا، PowerSchool، Schoology…\n"
            "تُمرَّر إلى النموذج فيتعرّف عليها بدل تخمين إملائها.")
        self.glossary_input.setMaximumHeight(70)
        self.glossary_input.setPlainText(self.config.whisper.glossary)
        self.glossary_input.textChanged.connect(self._on_glossary_changed)
        advanced_layout.addWidget(self.glossary_input)

        # 1.26.0: قاموس المادة — يُدمج مع الخانة أعلاه في كل تشغيل.
        subject_row = QHBoxLayout()
        self.subject_glossary_label = QLabel("")
        self.subject_glossary_label.setStyleSheet(
            f"color: {theme.MUTED}; font-size: 12px;")
        self.subject_glossary_button = QPushButton("قواميس المواد…")
        self.subject_glossary_button.setToolTip(
            "قاموسٌ لكل مادة يُدمج مع المصطلحات أعلاه، ويُبنى من تصحيحاتك "
            "ومن نصّ الشاشة بعد موافقتك.")
        self.subject_glossary_button.clicked.connect(self._open_glossaries)
        subject_row.addWidget(self.subject_glossary_button)
        subject_row.addWidget(self.subject_glossary_label, 1)
        advanced_layout.addLayout(subject_row)
        self._refresh_subject_glossary_label()

        # اقتراح المصطلحات من الشاشة — انظر ``video/screen_terms.py``
        # لسبب أنه يقترح ولا يحقن.
        terms_row = QHBoxLayout()
        self.scan_terms_button = QPushButton("اقترح مصطلحات من الشاشة")
        self.scan_terms_button.setToolTip(
            "يقرأ نصّ الشاشة من إطارات موزّعة على الفيديو ويقترح ما وجده "
            "من أسماء قوائم وأزرار. راجِعها واحذف ما لا يُنطق في التسجيل.")
        self.scan_terms_button.clicked.connect(self._scan_screen_terms)
        terms_row.addWidget(self.scan_terms_button)
        self.scan_terms_status = QLabel("")
        self.scan_terms_status.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        terms_row.addWidget(self.scan_terms_status, 1)
        advanced_layout.addLayout(terms_row)

        # شبكة عمودين: صفٌّ واحد بستة عناصر كان يُقصّ أفقيًّا.
        toggles = QGridLayout()
        self.denoise_check = QCheckBox("تنظيف الصوت قبل التفريغ")
        self.denoise_check.setToolTip(
            "مرشّحات ffmpeg: قطع الهدير، خفض الضوضاء، توحيد المستوى.\n"
            "نظافة الصوت هي الأثر الأكبر منفردًا على دقة التفريغ.")
        self.denoise_check.setChecked(self.config.application.denoise_audio)
        self.denoise_check.stateChanged.connect(
            lambda: setattr(self.config.application, "denoise_audio",
                            self.denoise_check.isChecked()))
        toggles.addWidget(self.denoise_check, 0, 0)

        self.transcript_only_check = QCheckBox("تفريغ فقط (بلا مستند Word)")
        self.transcript_only_check.setToolTip(
            "يقف عند التفريغ ويُخرج txt و md و srt و vtt — أسرع بكثير.")
        self.transcript_only_check.toggled.connect(
            self._on_transcript_only_toggled)
        toggles.addWidget(self.transcript_only_check, 0, 1)

        # 1.28.0: تمييز المتحدّثين — انظر ``audio/diarization``.
        self.speakers_check = QCheckBox("تمييز المتحدّثين")
        self.speakers_check.setToolTip(
            "يسمّي كل دور كلام: في الحصّة الأطول كلامًا «المعلّم» والبقية «طالب»،\n"
            "وفي الاجتماع أو المناظرة «متحدّث 1»، «متحدّث 2»…\n"
            "يظهر الاسم في المستند والترجمات وملفّات التفريغ. يعمل على جهازك\n"
            "بلا إرسال شيء، ويحتاج نموذجًا 47MB يُنزَّل مرّة بإذنك.")
        self.speakers_check.setChecked(self.config.speakers.enabled)
        toggles.addWidget(self.speakers_check, 1, 0)

        # 1.28.2: العدد المعروف أدقّ من التقدير — مناظرة بأربعة قُدّرت 17.
        self.speakers_count_spin = QSpinBox()
        self.speakers_count_spin.setRange(0, 20)
        self.speakers_count_spin.setSpecialValueText("العدد: تلقائي")
        self.speakers_count_spin.setPrefix("العدد: ")
        self.speakers_count_spin.setValue(int(self.config.speakers.count or 0))
        self.speakers_count_spin.setToolTip(
            "عدد المتحدّثين إن كنت تعرفه — أدقّ بكثير من التقدير في المكالمات\n"
            "والنقاشات المتداخلة. «تلقائي» يقدّره من الصوت، ويكشف سريعًا إن\n"
            "كان صوتًا واحدًا فيتخطّى التمييز الطويل. و«1» يتخطّاه فورًا.")
        self.speakers_count_spin.valueChanged.connect(
            lambda value: setattr(self.config.speakers, "count", int(value)))
        toggles.addWidget(self.speakers_count_spin, 1, 1)

        def _speakers_toggled() -> None:
            self.config.speakers.enabled = self.speakers_check.isChecked()
            self.speakers_count_spin.setEnabled(self.speakers_check.isChecked()
                                                and self.speakers_check.isEnabled())

        self.speakers_check.stateChanged.connect(_speakers_toggled)
        from audio.diarization import engine_installed
        if not engine_installed():
            self.speakers_check.setEnabled(False)
            self.speakers_check.setToolTip(
                "مكتبة تمييز المتحدّثين (sherpa-onnx) غير مثبّتة في هذه النسخة.")
        _speakers_toggled()

        self.ocr_check = QCheckBox("قراءة نص الشاشة من الصور")
        self.ocr_check.setToolTip(
            "يقرأ النص الظاهر فعليًا على الشاشة (عناوين، جداول، تعريفات)\n"
            "لكل صورة مختارة، ويُدرجه تحتها في المستند. يحتاج تثبيت\n"
            "Tesseract منفصلًا (مثل ffmpeg تمامًا) — شغّل tools/doctor.py\n"
            "للتحقّق. يضيف وقت معالجة لكل صورة.")
        self.ocr_check.setChecked(self.config.frames.enable_ocr)
        self._audit_locked = self._policy_reason("require_audit_log")
        self.ocr_check.stateChanged.connect(
            lambda: setattr(self.config.frames, "enable_ocr",
                            self.ocr_check.isChecked()))
        toggles.addWidget(self.ocr_check, 2, 0)

        self.audit_check = QCheckBox("سجلّ تدقيق")
        self.audit_check.setToolTip(
            "سطرٌ لكل مهمّة: من ومتى وأي ملف وكم استغرق وما المخرجات —\n"
            "وأهمّ حقل فيه: هل غادر نصّ التفريغ هذا الجهاز وإلى أي مزوّد.\n"
            "لا يحوي السجلّ نصّ المحاضرة إطلاقًا."
            + (f"\n\nمقفل بسياسة الجهاز: {self._audit_locked}" if self._audit_locked else ""))
        self.audit_check.setChecked(self.config.application.audit_log)
        self.audit_check.setEnabled(not self._audit_locked)
        self.audit_check.stateChanged.connect(self._on_audit_toggled)
        toggles.addWidget(self.audit_check, 2, 1)
        self._add_audit_buttons(toggles)
        self._add_privacy_toggles(toggles)
        advanced_layout.addLayout(toggles)

        self.export_section_label = QLabel("صيغ إضافية تكمل مستند Word ضمن منظومتك المعرفية:")
        advanced_layout.addWidget(self.export_section_label)
        advanced_layout.addLayout(self._build_export_toggles())
        advanced_layout.addLayout(self._build_study_row())
        advanced_layout.addLayout(self._build_translation_row())
        settings_layout.addWidget(self._build_logo_box())
        settings_layout.addWidget(advanced)

    def _on_audit_toggled(self, _state: int = 0) -> None:
        self.config.application.audit_log = self.audit_check.isChecked()
        self._save_config()

    def _on_privacy_toggled(self, field: str, checked: bool) -> None:
        setattr(self.config.document, field, checked)
        self._save_config()

    def _add_audit_buttons(self, toggles) -> None:
        """زرا فتح سجل التدقيق وتصديره CSV (اليوم السابع)."""
        audit_open = QPushButton("فتح سجل التدقيق")
        audit_open.setToolTip("يفتح مجلد سجل التدقيق (audit.jsonl).")
        audit_open.clicked.connect(self._open_audit_log)
        toggles.addWidget(audit_open, 3, 0)
        audit_export = QPushButton("تصدير CSV")
        audit_export.setToolTip("ينشئ audit.csv بجوار السجل لمراجعة الامتثال.")
        audit_export.clicked.connect(self._export_audit_csv)
        toggles.addWidget(audit_export, 3, 1)

    def _add_privacy_toggles(self, toggles) -> None:
        """مفاتيح الخصوصية الثلاثة ظاهرة تعمل (Q21/T-60).

        الإعدادات كانت موجودة في ``DocumentConfig`` وتعمل في خط
        المعالجة، لكن بلا أي مفتاح في الواجهة: مصفوفة خصوصية معلنة
        لا يراها العميل ولا يستطيع تغييرها. كل مفتاح هنا مربوط
        بإعداده مباشرة ويُحفظ فورًا.
        """
        doc = self.config.document
        specs = [
            ("anonymize_check", "تمويه أسماء الأشخاص في اللقطات",
             "anonymize_names",
             "يموّه أسماء الأشخاص في اللقطات ويحذفها من نص الشاشة،\n"
             "ويطلب من الصياغة وصف الدور بدل الاسم. أداة مساعدة لا\n"
             "ضمان: راجع لقطاتك قبل المشاركة."),
            ("withhold_check", "حجب شاشات الدخول الحساسة",
             "withhold_sensitive_screens",
             "شاشات تسجيل الدخول وكلمات المرور لا تدخل المستند ولا\n"
             "صيغه ولا تُرسل لأي خدمة؛ تبقى في مجلد المهمة على جهازك."),
            ("screen_text_check", "إظهار نص الشاشة تحت اللقطات",
             "show_screen_text",
             "يطبع نص الشاشة المقروء محليًا كاملًا تحت كل لقطة في\n"
             "المستند. معطّل افتراضيًا لأنه قد يحمل أسماء أشخاص."),
        ]
        row = 4
        for attr, label, field, tip in specs:
            check = QCheckBox(label)
            check.setToolTip(tip)
            check.setChecked(bool(getattr(doc, field, False)))
            check.stateChanged.connect(
                lambda _state, f=field, c=check:
                self._on_privacy_toggled(f, c.isChecked()))
            setattr(self, attr, check)
            toggles.addWidget(check, row, 0, 1, 2)
            row += 1

    def _build_run_section(self, layout: QVBoxLayout) -> None:
        """بطاقة المعالجة: زر أساسي كبير، أفعال ثانوية هادئة، تقدّم وحالة."""
        card = QFrame()
        card.setObjectName("card")
        theme.shadow(card)
        run_layout = QVBoxLayout(card)
        run_layout.setContentsMargins(24, 22, 24, 22)
        run_layout.setSpacing(14)

        head = QHBoxLayout()
        title = QLabel("المعالجة")
        title.setObjectName("sectionTitle")
        head.addWidget(title)
        head.addStretch(1)
        run_layout.addLayout(head)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFormat("%p%")
        self.progress.setVisible(False)
        run_layout.addWidget(self.progress)

        self.estimate_label = QLabel("")
        _shrinkable(self.estimate_label)
        self.estimate_label.setVisible(False)
        self.estimate_label.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        run_layout.addWidget(self.estimate_label)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.start_button = QPushButton("ابدأ المعالجة")
        self.start_button.setProperty("primary", "true")
        self.start_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_button.clicked.connect(self.start)
        self.start_button.setEnabled(False)
        self.start_button.setToolTip(
            "اختر فيديو أو ملفًا صوتيًّا أولًا، ثم اضغط هنا لبدء المعالجة.")
        self.pause_button = QPushButton("إيقاف مؤقت")
        self.pause_button.clicked.connect(self.toggle_pause)
        self.pause_button.setEnabled(False)
        self.pause_button.setVisible(False)
        self.cancel_button = QPushButton("إلغاء")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        self.cancel_button.setVisible(False)
        self.rebuild_button = QPushButton("أعد بناء المستند")
        self.rebuild_button.setToolTip(
            "يعيد توليد ملف Word من الخطة المحفوظة بالإعدادات الحالية — "
            "بلا إعادة تفريغ أو تحليل.")
        self.rebuild_button.clicked.connect(self.rebuild_document)
        self.rebuild_button.setEnabled(False)
        self.rebuild_button.setVisible(False)
        self.open_button = QPushButton("فتح المستند")
        self.open_button.clicked.connect(self.open_result)
        self.open_button.setEnabled(False)
        # H20: تعطيل صامت بلا تفسير كان العيب — التسمية بجانب الزر
        # تسمّي المستند المقصود أو سبب التعطيل ظاهرًا دائمًا.
        self.open_hint_label = QLabel("")
        _shrinkable(self.open_hint_label)
        self.open_hint_label.setStyleSheet(
            f"color: {theme.MUTED}; font-size: 12px;")
        actions.addStretch(1)
        for btn in (self.pause_button, self.cancel_button, self.rebuild_button):
            btn.setProperty("ghost", "true")
            actions.addWidget(btn)
        run_layout.addLayout(actions)

        tools_row = QHBoxLayout()
        tools_row.setSpacing(8)
        jobs_button = QPushButton("المهام السابقة…")
        jobs_button.setToolTip("كل ما عالجته وحالته — مع فتح واستئناف وإعادة بناء.")
        jobs_button.clicked.connect(self.show_jobs)
        merge_button = QPushButton("ادمج مهامّ في مستند واحد…")
        merge_button.setToolTip(
            "محاضرة مقسّمة إلى أجزاء تصير وثيقة واحدة بفهرس\n"
            "وترقيم أشكال متصلين.")
        merge_button.clicked.connect(self.merge_jobs)
        self.log_toggle = QPushButton("إظهار السجلّ")
        self.log_toggle.setCheckable(True)
        self.log_toggle.toggled.connect(self._set_log_visible)
        for btn in (jobs_button, merge_button, self.log_toggle):
            btn.setProperty("ghost", "true")
            tools_row.addWidget(btn)
        tools_row.addStretch(1)
        run_layout.addLayout(tools_row)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(120)
        self.log.setMaximumHeight(200)
        run_layout.addWidget(self.log)
        self.log.setVisible(False)
        layout.addWidget(card)

        # D-474 (اعتماد محمد 2026-12-31): شريط سفلي ثابت خارج
        # QScrollArea. الحالة يمينًا، زر بدء كبير في المنتصف، وفتح
        # المستند ثانويًا مع تفسير حالته ظاهرًا بجانبه/تحته.
        self.sticky_action_bar = QFrame()
        self.sticky_action_bar.setObjectName("stickyActionBar")
        self.sticky_action_bar.setFixedHeight(88)
        bar = QHBoxLayout(self.sticky_action_bar)
        bar.setContentsMargins(20, 6, 20, 6)
        bar.setSpacing(16)
        status_box = QVBoxLayout()
        status_box.setSpacing(2)
        self.status_label = QLabel("جاهز")
        self.status_label.setObjectName("statusLabel")
        status_box.addWidget(self.status_label)
        self.readiness_hint = QLabel("اختر فيديو أو ملفًا صوتيًا أولًا")
        self.readiness_hint.setObjectName("sectionHint")
        self.readiness_hint.setWordWrap(True)
        _shrinkable(self.readiness_hint)
        status_box.addWidget(self.readiness_hint)
        bar.addLayout(status_box, 1)
        self.start_button.setProperty("startAction", "true")
        self.start_button.setMinimumSize(320, 56)
        bar.addWidget(self.start_button)
        # الإيقاف/الإلغاء بجانب البدء: لا بحث عنهما بالتمرير أثناء المعالجة.
        bar.addWidget(self.pause_button)
        bar.addWidget(self.cancel_button)
        open_box = QVBoxLayout()
        open_box.setSpacing(2)
        self.open_button.setMinimumHeight(34)
        open_box.addWidget(self.open_button)
        self.open_hint_label.setWordWrap(True)
        self.open_hint_label.setMaximumWidth(280)
        self.open_hint_label.setMaximumHeight(34)
        open_box.addWidget(self.open_hint_label)
        bar.addLayout(open_box, 1)

    # ------------------------------------------------------------------
    #: ``مفتاح الصيغة: (التسمية، التلميح)``. التلميح يقول الاعتماد
    #: الخارجي صراحةً: مربّعٌ يُفعَّل ثم لا يُنتج شيئًا بلا سبب ظاهر
    #: أسوأ من مربّع غائب.
    EXPORT_CHOICES = (
        ("html", "صفحة ويب تفاعلية",
         "ملف واحد يُفتح على أي جهاز بلا تثبيت: بحث فوري في كل الكلام،\n"
         "فهرس جانبي، ونقرة على أي توقيت تقفز إليه في الفيديو.\n"
         "يُطبع إلى PDF من المتصفّح بضغطة. بلا أي اعتماد خارجي."),
        ("chapters", "فصول الفيديو",
         "قائمة توقيتات تُلصق في وصف الفيديو على يوتيوب فيصير شريط\n"
         "التقدّم فهرسًا قابلًا للنقر. بلا أي اعتماد خارجي."),
        ("txt", "تفريغ نصي TXT",
         "التفريغ كاملًا في ملف نصي بفقراته وتوقيتاته ومتحدّثيه،\n"
         "يُفتح في أي مكان ويُبحث فيه ويُنسخ منه. بلا أي اعتماد خارجي."),
        ("md", "تفريغ Markdown",
         "التفريغ كاملًا بعناوين زمنية بصيغة Markdown، صالح للويكي\n"
         "وتطبيقات الملاحظات. بلا أي اعتماد خارجي."),
        ("pdf", "ملف PDF",
         "يحوّل مستند Word نفسه، فيخرج مطابقًا له تمامًا.\n"
         "يحتاج Microsoft Word أو LibreOffice مثبَّتًا (LibreOffice\n"
         "مجاني). غيابهما معًا يتخطّى هذه الصيغة وحدها ولا يؤثّر\n"
         "على شيء آخر."),
        ("pptx", "شرائح عرض",
         "شريحة لكل قسم بنقاطه المكثّفة، وشريحة لكل لقطة شاشة،\n"
         "والنصّ الكامل في ملاحظات المتحدّث. يحتاج python-pptx."),
        ("study", "دليل مذاكرة",
         "أهداف التعلّم والمسرد والأسئلة في صفحة واحدة، وبجوار كل\n"
         "سؤال توقيتٌ يقفز إلى المقطع الذي بُني منه. للتعليمية والفرق\n"
         "والمجانية، ويحتاج تفعيل البطاقات/الحزمة أدناه."),
        ("flashcards", "بطاقات مراجعة",
         "ملف CSV يستورده Anki مباشرةً، ويفتحه Excel سليمًا.\n"
         "متاحة في الأساسية فأعلى والمجانية، وتحتاج تفعيلها أدناه."),
        ("infographic", "إنفوجرافيك",
         "صورة واحدة مرقّمة بأقسام الدليل ولقطاتها، جاهزة للواتساب\n"
         "والطباعة، ونسخة HTML بجانبها. بلا أي اعتماد خارجي."),
        ("scorm", "حزمة SCORM",
         "ملف ZIP تُرفع كوحدة تعلّم في Moodle أو Blackboard أو\n"
         "Schoology أو Canvas. المنصّة تسجّل من أتمّها وبأي درجة.\n"
         "المحتوى كلّه داخل الحزمة — تعمل بلا إنترنت."),
    )

    def _build_export_toggles(self):
        """مربّعات الصيغ الإضافية — تُكتب مباشرةً في ``export_formats``.

        الترتيب المحفوظ هو ترتيب ``EXPORT_CHOICES`` لا ترتيب النقر،
        فلا تتبدّل بصمة مرحلة المستند لمجرّد أن المستخدم أعاد تفعيل
        مربّعين بترتيب مختلف — وإلا أُبطلت المرحلة بلا سبب حقيقي.
        """
        # شبكة: الصيغ في صفٍّ واحد كانت أوسع من الشاشة وتُقصّ.
        row = QGridLayout()
        self.export_checks = {}
        self._export_base = {}
        active = {str(f).lower()
                  for f in (self.config.document.export_formats or [])}
        locked = self._policy_reason("lock_export_formats")
        for i, (key, label, tip) in enumerate(self.EXPORT_CHOICES):
            missing = self._export_unavailable(key)
            if missing:
                # 1.26.1: يبقى مفعَّلًا (اختيار المعلّم المحفوظ لا يُمسح، وقد
                # يثبّت الاعتماد لاحقًا) لكنه يقول سلفًا إنه لن يُخرج شيئًا
                # ولماذا — والمعالجة تكرّر السبب في ملاحظات النهاية.
                label = f"{label} ⚠"
                tip = f"{tip}\n\n⚠ غير متاح على هذا الجهاز الآن:\n{missing}"
            box = QCheckBox(label)
            self._export_base[key] = (label, tip)
            box.setToolTip(tip if not locked else f"{tip}\n\nمقفل بسياسة الجهاز: {locked}")
            box.setChecked(key in active)
            # المقفل يظهر **معطَّلًا مع سببه** لا مخفيًّا: المستخدم الذي
            # لا يجد الخيار يفتح بلاغًا، والذي يراه معطَّلًا يعرف أن
            # جهة عمله قرّرت ذلك.
            box.setEnabled(not locked)
            box.toggled.connect(
                lambda checked, k=key: self._on_export_toggled(k, checked))
            self.export_checks[key] = box
            # عمودان لا ثلاثة: بثلاثة فرضت أطول التسميات (مع «باقة
            # مدفوعة») عرض الصفحة كله وقُصّت عند 900 بخطوط CI الأوسع.
            row.addWidget(box, i // 2, i % 2)
        return row

    @staticmethod
    def _export_unavailable(key: str) -> str:
        """سبب غياب اعتماد الصيغة، أو "" — وفحصٌ معطوب لا يمنع فتح النافذة."""
        try:
            from document.exporters import unavailable_reason

            return unavailable_reason(key)
        except Exception:
            return ""

    def _policy_reason(self, field: str) -> str:
        """سبب قفل حقلٍ بسياسة الجهاز، أو سلسلة فارغة إن لم يكن مقفلًا."""
        return (getattr(self.config, "policy_locked", {}) or {}).get(field, "")

    def _on_exports_changed(self) -> None:
        self.config.document.export_formats = [
            key for key, _, _ in self.EXPORT_CHOICES
            if self.export_checks[key].isChecked()]
        self._save_config()

    #: لغات ترجمة ملفات الترجمة المعروضة — نفس ``ai.translator.LANGUAGES``
    #: بلا استيراد محرك الترجمة عند بناء النافذة.
    TRANSLATION_CHOICES = (
        ("", "بلا ترجمة"),
        ("en", "الإنجليزية"),
        ("fr", "الفرنسية"),
        ("es", "الإسبانية"),
        ("de", "الألمانية"),
        ("tr", "التركية"),
        ("ur", "الأردية"),
        ("id", "الإندونيسية"),
        ("hi", "الهندية"),
    )

    def _build_translation_row(self):
        """اختيار لغة ترجمة ملفات الترجمة (SRT/VTT) من الواجهة.

        كانت ``document.translate_to`` تُضبط من CLI والإعدادات فقط،
        فالترجمة المعلنة بلا سطح عميل. الاختيار الواحد هنا يكتب
        ``translate_to`` (قائمة بلغة واحدة أو فارغة) ويحفظ فورًا؛
        تعدد اللغات يبقى متاحًا من ملف الإعدادات/CLI كما كان.
        الترجمة تستعمل خدمتها الفعلية (D-273: حزمة تعليمية ← صياغة
        مفعّلة ← «معين المُدار» برصيد الباقة)، وغيابها يُحذَّر منه
        قبل بدء المعالجة بخطوة إصلاح عربية لا بعد اكتمالها.
        """
        row = QHBoxLayout()
        row.addWidget(QLabel("ترجمة ملفات الترجمة إلى:"))
        self.translation_combo = QComboBox()
        self.translation_combo.setMinimumContentsLength(14)
        self.translation_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for code, label in self.TRANSLATION_CHOICES:
            self.translation_combo.addItem(label, code)
        current = [str(t).strip().lower() for t in
                   (getattr(self.config.document, "translate_to", []) or [])
                   if str(t).strip()]
        index = (self.translation_combo.findData(current[0])
                 if current else 0)
        self.translation_combo.setCurrentIndex(max(0, index))
        self.translation_combo.setToolTip(
            "يخرج ملف SRT/VTT مترجم بجوار الأصلي بالتوقيتات نفسها.\n"
            "ترجمة ملفات الترجمة فقط، لا المستند كاملًا.\n"
            "تستعمل خدمة المعالجة المهيّأة عندك (نموذج محلي أو رصيد\n"
            "باقتك أو مفتاحك): يُرسل نص البطاقات فقط بعد موافقتك،\n"
            "ولا صوت ولا صورة.")
        self.translation_combo.currentIndexChanged.connect(
            self._on_translation_changed)
        row.addWidget(self.translation_combo)
        row.addStretch(1)
        return row

    def _on_translation_changed(self) -> None:
        code = self.translation_combo.currentData() or ""
        if code and not getattr(self, "_applying_entitlement_locks", False):
            from licensing import app_gate

            if not app_gate.feature_allowed("translation"):
                self._applying_entitlement_locks = True
                try:
                    self.translation_combo.setCurrentIndex(0)
                finally:
                    self._applying_entitlement_locks = False
                self._show_upgrade("translation")
                return
        self.config.document.translate_to = [code] if code else []
        self._save_config()
        if hasattr(self, "_refresh_privacy_header"):
            self._refresh_privacy_header()

    def _on_export_toggled(self, key: str, checked: bool) -> None:
        """محاولة تفعيل صيغة خارج الباقة: تُرفض برسالة ترقية واضحة."""
        if checked and not getattr(self, "_applying_entitlement_locks", False):
            from licensing import app_gate

            if not app_gate.export_allowed(key):
                self._applying_entitlement_locks = True
                try:
                    self.export_checks[key].setChecked(False)
                finally:
                    self._applying_entitlement_locks = False
                self._show_upgrade(key)
                return
        self._on_exports_changed()

    def _on_transcript_only_toggled(self, checked: bool) -> None:
        if checked and not getattr(self, "_applying_entitlement_locks", False):
            from licensing import app_gate

            if not app_gate.export_allowed("txt"):
                self._applying_entitlement_locks = True
                try:
                    self.transcript_only_check.setChecked(False)
                finally:
                    self._applying_entitlement_locks = False
                self._show_upgrade("txt")
                return
        self._refresh_estimate()

    def _refresh_entitlement_locks(self) -> None:
        """يلزم الواجهة بصلاحيات العقد: ما خارج الباقة مقفل ومُعلَّم.

        كانت المربّعات تُبنى من الإعداد المحفوظ وسياسة الجهاز فقط، فظهرت
        كل المخرجات مفعّلة رغم أن العقد أضيق. يُستدعى عند
        البناء وعند كل تغيّر ترخيص، فيُطفأ ما لا تفتحه الباقة ويُحذف من
        الإعداد، ومحاولة تفعيله تعرض رسالة الترقية.
        """
        try:
            from licensing import app_gate

            self._applying_entitlement_locks = True
            try:
                changed = False
                pdf_only = (app_gate.export_allowed("pdf")
                            and not app_gate.export_allowed("docx"))
                section = getattr(self, "export_section_label", None)
                if section is not None:
                    section.setText(
                        "المخرج: PDF فقط بعلامة مائية — باقي الصيغ مقفلة:"
                        if pdf_only else "صيغ إضافية تكمل مستند Word ضمن منظومتك المعرفية:")
                for key, box in getattr(self, "export_checks", {}).items():
                    label, tip = self._export_base.get(key, (box.text(), ""))
                    if pdf_only and key == "pdf":
                        # المخرج الوحيد للمجانية: مفعّل دائمًا ولا يُطفأ.
                        box.setChecked(True)
                        box.setText("ملف PDF فقط (بعلامة مائية)")
                        box.setToolTip(
                            "مخرج الخطة المجانية الوحيد: PDF بعلامة مائية، "
                            "بلا مستند Word قابل للتحرير. يحتاج LibreOffice "
                            "أو Microsoft Word للتحويل.")
                        box.setEnabled(False)
                    elif app_gate.export_allowed(key):
                        box.setText(label)
                        locked = self._policy_reason("lock_export_formats")
                        box.setToolTip(
                            tip if not locked else f"{tip}\n\nمقفل بسياسة الجهاز: {locked}")
                        box.setEnabled(not locked)
                    else:
                        if box.isChecked():
                            box.setChecked(False)
                            changed = True
                        box.setText(f"{label} — {theme.PLAN_BADGE}")
                        box.setToolTip(
                            f"{tip}\n\n{theme.PLAN_BADGE}: {app_gate.upgrade_message(key)}")
                        box.setEnabled(True)  # المحاولة تعرض رسالة الترقية
                if changed:
                    self._on_exports_changed()
                study = getattr(self, "study_check", None)
                if study is not None:
                    allowed = app_gate.feature_allowed("flashcards")
                    if not allowed and study.isChecked():
                        study.setChecked(False)
                        self.config.study.enabled = False
                        self._save_config()
                    label = ("الحزمة التعليمية والبطاقات"
                             if app_gate.feature_allowed("education")
                             else "بطاقات المراجعة")
                    study.setText(
                        label if allowed else f"{label} — {theme.PLAN_BADGE}")
                    if hasattr(self, "_refresh_study_row"):
                        self._refresh_study_row()
                translation = getattr(self, "translation_combo", None)
                if translation is not None:
                    allowed = app_gate.feature_allowed("translation")
                    if not allowed and translation.currentData():
                        translation.setCurrentIndex(0)
                        self.config.document.translate_to = []
                        changed = True
                    translation.setToolTip(
                        translation.toolTip() if allowed else
                        app_gate.upgrade_message("translation"))
                transcript_only = getattr(self, "transcript_only_check", None)
                if transcript_only is not None:
                    allowed = app_gate.export_allowed("txt")
                    if not allowed and transcript_only.isChecked():
                        transcript_only.setChecked(False)
                    transcript_only.setText(
                        "تفريغ فقط (بلا مستند Word)" if allowed
                        else f"تفريغ فقط (بلا مستند Word) — {theme.PLAN_BADGE}")
                batch = getattr(self, "batch_button", None)
                if batch is not None:
                    allowed = app_gate.feature_allowed("batch")
                    batch.setText(
                        "مجلد كامل\nملفات وسائط تباعًا\n"
                        "كل ملف واحدًا بعد الآخر\nابدأ الخدمة" if allowed
                        else f"مجلد كامل — {theme.PLAN_BADGE}\n"
                             "ملفات وسائط تباعًا\n"
                             "كل ملف واحدًا بعد الآخر\nابدأ الخدمة")
                    if not allowed:
                        batch.setToolTip(app_gate.upgrade_message("batch"))
                night = getattr(self, "night_batch_button", None)
                if night is not None:
                    # الدفعات الليلية ترث بوابة «مجلد كامل» نفسها
                    # (feature batch) — لا خاصية باقة جديدة مخترعة.
                    allowed = app_gate.feature_allowed("batch")
                    night.setText(
                        "الدفعات الليلية\n"
                        "كل ملف جديد يُعالج تلقائيًا مرة واحدة في وقته\n"
                        "ابدأ الخدمة"
                        if allowed else
                        f"الدفعات الليلية — {theme.PLAN_BADGE}\n"
                        "كل ملف جديد يُعالج تلقائيًا مرة واحدة في وقته\n"
                        "ابدأ الخدمة")
                    if not allowed:
                        night.setToolTip(app_gate.upgrade_message("batch"))
                guide = getattr(self, "screen_guide_button", None)
                if guide is not None:
                    allowed, trial = app_gate.screen_guide_status()
                    if allowed and trial:
                        guide.setText("سجّلني: تجربة مرة واحدة\nكل نقرة تصبح خطوة مرقّمة بصورتها في دليل جاهز\nابدأ الخدمة")
                    elif allowed:
                        guide.setText("سجّلني: دليل خطوة بخطوة\nكل نقرة تصبح خطوة مرقّمة بصورتها في دليل جاهز\nابدأ الخدمة")
                    else:
                        guide.setText(f"سجّلني: دليل خطوة بخطوة ({theme.PLAN_BADGE})\nكل نقرة تصبح خطوة مرقّمة بصورتها في دليل جاهز\nابدأ الخدمة")
                        if guide.isEnabled():
                            guide.setToolTip(
                                app_gate.upgrade_message("screen_guide"))
            finally:
                self._applying_entitlement_locks = False
        except Exception:                              # noqa: BLE001
            self._applying_entitlement_locks = False
        if hasattr(self, "_sync_managed_choice"):
            self._sync_managed_choice()
        if hasattr(self, "_sync_credit_tracking"):
            self._sync_credit_tracking()


    #: حدود «مهلة انتظار ردّ النموذج» بالثواني.
    TIMEOUT_RANGE = (60, 1800)

    def _on_timeout_changed(self, seconds: int) -> None:
        self.config.rewrite.timeout_seconds = int(seconds)
        self.config.study.timeout_seconds = int(seconds)
        self._save_config()

    def _save_config(self) -> None:
        try:
            self.config.save(self.config_path)
        except Exception as exc:
            self.append_log(f"تعذّر حفظ الإعداد: {exc}")


    def _model_item_text(self, spec) -> str:
        status = ("✓ مثبّت" if self.model_manager.is_available(spec.name)
                  else f"يحتاج تنزيل نحو {spec.approx_size_gb:.1f} غيغابايت")
        return f"{spec.label_ar}  ({status})"

    def _refresh_model_items(self) -> None:
        for index, spec in enumerate(AVAILABLE_MODELS):
            self.model_combo.setItemText(index, self._model_item_text(spec))

    def _on_model_changed(self) -> None:
        self.config.whisper.model_size = self.model_combo.currentData()
        self._save_config()
        self._refresh_estimate()
        self._refresh_upgrade_banner(after_job=False)

    # ---- شريط ترقية النموذج (بعد أول مستند) ----------------------------
    def _build_upgrade_banner(self) -> QFrame:
        """عرضٌ بعد مستندٍ أُنجز بنموذج أخفّ: نزّل الدقيق حين تشاء.

        لا ينزّل شيئًا بنفسه (ADR-014): المعلّم يضغط، فتُفتح نافذة تنزيل
        بتقدّم وإلغاء. «لاحقًا» تخفيه حتى المستند التالي، و«لا تذكّرني»
        تخفيه نهائيًا.
        """
        banner = QFrame()
        banner.setObjectName("upgradeBanner")
        banner.setStyleSheet(
            f"#upgradeBanner {{ background: {theme.WARNING_BG};"
            f" border: 1px solid {theme.WARNING_BORDER}; border-radius: 8px; }}")
        row = QHBoxLayout(banner)
        self.upgrade_label = QLabel("")
        _shrinkable(self.upgrade_label)
        row.addWidget(self.upgrade_label, 1)
        spec = self.model_manager.spec(DEFAULT_MODEL)
        self.upgrade_download_button = QPushButton(
            f"نزّل النموذج الدقيق الآن ({spec.approx_size_gb:.1f}GB)")
        self.upgrade_download_button.clicked.connect(self._download_accurate_model)
        self.upgrade_later_button = QPushButton("لاحقًا")
        self.upgrade_later_button.clicked.connect(lambda: banner.setVisible(False))
        self.upgrade_never_button = QPushButton("لا تذكّرني")
        self.upgrade_never_button.clicked.connect(self._dismiss_upgrade_offer)
        for button in (self.upgrade_download_button, self.upgrade_later_button,
                       self.upgrade_never_button):
            row.addWidget(button)
        banner.setVisible(False)
        self.upgrade_banner = banner
        return banner

    # ---- تسريع كرت NVIDIA (1.30.0) ---------------------------------------
    def _build_gpu_banner(self) -> QFrame:
        """يظهر لصاحب كرت NVIDIA مناسب وحده، وحتى يُنزّل المكتبات أو يرفض."""
        banner = QFrame()
        banner.setObjectName("gpuBanner")
        banner.setStyleSheet(
            f"#gpuBanner {{ background: {theme.WARNING_BG};"
            f" border: 1px solid {theme.WARNING_BORDER}; border-radius: 8px; }}")
        row = QHBoxLayout(banner)
        self.gpu_label = QLabel("")
        _shrinkable(self.gpu_label)
        row.addWidget(self.gpu_label, 1)
        size = gpu_runtime.download_bytes() / gpu_runtime.GIB
        download = QPushButton(f"فعّل التسريع ({size:.1f}GB)")
        download.clicked.connect(self._download_gpu_runtime)
        later = QPushButton("لاحقًا")
        later.clicked.connect(lambda: banner.setVisible(False))
        never = QPushButton("لا تذكّرني")
        never.clicked.connect(self._dismiss_gpu_offer)
        for button in (download, later, never):
            row.addWidget(button)
        banner.setVisible(False)
        self.gpu_banner = banner
        return banner

    def _refresh_gpu_offer(self) -> None:
        offer = (not self._policy_reason("allow_model_download")
                 and gpu_runtime.should_offer(cuda_device_count()))
        self.gpu_button.setVisible(offer)
        info = gpu_runtime.gpu_info() if offer else None
        if info is not None:
            self.gpu_label.setText(
                f"في جهازك كرت {info.name}. تنزيلٌ واحد لمكتبات NVIDIA يسرّع "
                "التفريغ عليه، وبدونه يعمل البرنامج على المعالج كالمعتاد.")
        self.gpu_banner.setVisible(
            offer and not self.config.application.gpu_offer_dismissed)

    def _dismiss_gpu_offer(self) -> None:
        self.config.application.gpu_offer_dismissed = True
        self._save_config()
        self.gpu_banner.setVisible(False)

    def _download_gpu_runtime(self) -> None:
        from ui.model_download import GpuDownloadDialog
        dialog = GpuDownloadDialog(self)
        dialog.exec()
        self._refresh_gpu_offer()
        if dialog.succeeded:
            self._refresh_estimate()
            self.append_log("ثُبّتت مكتبات كرت الشاشة. يُفحص الكرت عند أول "
                            "معالجة، وإن لم يصلح يكمل البرنامج على المعالج.")

    def _should_offer_upgrade(self) -> bool:
        if self.config.application.upgrade_offer_dismissed:
            return False
        if (self.engine_combo.currentData() or "faster-whisper") != "faster-whisper":
            return False
        if self.model_combo.currentData() == DEFAULT_MODEL:
            return False
        return not self.model_manager.is_available(DEFAULT_MODEL)

    def _refresh_upgrade_banner(self, after_job: bool) -> None:
        """يظهر بعد مستند فقط، ويختفي متى زال سببه."""
        if not hasattr(self, "upgrade_banner"):
            return
        if not self._should_offer_upgrade():
            self.upgrade_banner.setVisible(False)
            return
        if after_job:
            current = self.model_manager.spec(self.model_combo.currentData())
            self.upgrade_label.setText(
                f"هذا المستند فُرّغ بنموذج «{current.label_ar}». النموذج "
                f"الدقيق: {self.model_manager.spec(DEFAULT_MODEL).quality_note}.")
            self.upgrade_banner.setVisible(True)

    def _dismiss_upgrade_offer(self) -> None:
        self.config.application.upgrade_offer_dismissed = True
        self._save_config()
        self.upgrade_banner.setVisible(False)

    def _download_accurate_model(self) -> None:
        from ui.model_download import ModelDownloadDialog
        dialog = ModelDownloadDialog(self.model_manager, DEFAULT_MODEL, self)
        dialog.exec()
        self._refresh_model_items()
        if not dialog.succeeded:
            return
        self.model_combo.setCurrentIndex(self.model_combo.findData(DEFAULT_MODEL))
        self.upgrade_banner.setVisible(False)
        self.append_log("نُزّل النموذج الدقيق وصار المختار للمهامّ القادمة.")

    def _on_profile_changed(self) -> None:
        """نوع التسجيل يغيّر كشف المشاهد واختيار الصور — لا التفريغ.

        تغييره يُبطل المشاهد والصور المخزّنة عبر بصمة المرحلة، فمهمة
        سبق تشغيلها تُعاد معالجتها بصريًا عند التبديل. وهو المطلوب.
        """
        self.config.application.content_profile = (
            self.profile_combo.currentData() or "slides")
        self._refresh_profile_notice()

    def _refresh_profile_notice(self) -> None:
        """يقول عند الاختيار إن كان الملفّ يحتاج Tesseract وهو غائب.

        عطلٌ حقيقي وقع على تشغيل فعلي: اختار المستخدم «شرح برنامج»،
        وهو الملفّ الوحيد الذي يفعّل OCR، وانتظر المعالجة كاملة، ثم
        لم يجد تحت الصور إلا «لقطة عند 00:00:17» — و``figure_captioning``
        صفرًا. والسبب كان سطرًا **في السجلّ**: «OCR مفعَّل في الإعداد
        لكن Tesseract غير مثبَّت». والمعلّم لا يقرأ السجلّات.

        الوقت الصحيح للقول هو لحظة الاختيار، لا بعد ساعة من المعالجة.
        وليس منعًا: المستند يخرج صحيحًا بلا OCR، وينقصه وصف الصور فقط.
        """
        from config.profiles import PROFILES
        from video.ocr import has_arabic, install_hint_html, refresh

        key = self.profile_combo.currentData() or ""
        profile = PROFILES.get(key)
        wants_ocr = bool(profile and profile.overrides
                         .get("frames", {}).get("enable_ocr"))
        if not wants_ocr:
            self.profile_notice.setVisible(False)
            return

        # ``refresh`` لا ``is_available``: من ثبّت Tesseract والبرنامج
        # مفتوح يستحقّ أن يراه فور تبديل نوع التسجيل، بلا إعادة تشغيل.
        if refresh() is None and profile is not None:
            label = html.escape(profile.label)
            self.profile_notice.setText(
                f"⚠ «{label}» يقرأ نصّ الشاشة، و‏Tesseract غير "
                "مثبَّت. المعالجة تعمل، لكن الصور ستخرج بلا تعليق يصفها.<br>"
                f"للتثبيت: {install_hint_html()}")
            self.profile_notice.setVisible(True)
            return

        if not has_arabic():
            # ثنائيّ موجود بلا حزمة عربية: يقرأ الإنجليزية وحدها ويُخرج
            # من الشرائح العربية حروفًا مبعثرة — عطبٌ أخفى من الغياب.
            self.profile_notice.setText(
                "⚠ ‏Tesseract مثبَّت لكن بلا حزمة اللغة العربية. نصّ "
                "الشرائح العربية سيخرج مبعثرًا.<br>"
                "أعد تشغيل المثبِّت واختر Arabic ضمن Additional language "
                "data.")
            self.profile_notice.setVisible(True)
            return

        self.profile_notice.setVisible(False)

    def _on_beam_changed(self) -> None:
        self.config.whisper.beam_size = int(self.beam_combo.currentData() or 5)
        self._refresh_estimate()

    def _on_hf_token_typed(self, text: str) -> None:
        self.config.whisper.hf_token = text.strip()

    def _scan_screen_terms(self) -> None:
        """يقترح مصطلحات من نصّ شاشة الفيديو، ويتركها للمراجعة.

        **يُدمج ولا يستبدل.** ما كتبه المستخدم بيده أثمن مما يقرؤه
        الـOCR، فالمقترَح يُضاف بعده ولا يمحوه.
        """
        if self._thread_running(getattr(self, "_terms_thread", None)):
            return
        if self.video_path is None:
            arabic_information(
                self, "لا ملف", "اختر ملف الفيديو أولًا.")
            return

        # الملف الصوتي لا شاشة فيه. بلا هذا السطر يمسح البرنامج
        # أربعة عشر إطارًا سوداء ثم يقول «لم يُعثر على مصطلحات» —
        # جوابٌ صحيح لسؤال خاطئ.
        if self.audio_only:
            arabic_information(
                self, "ملف صوتي",
                "المصطلحات تُقرأ من صورة الفيديو، ولا صورة في ملف صوتي.")
            return

        from video.ocr import install_hint_html, refresh
        if refresh() is None:
            # ‏QMessageBox يفتح رابط <a href> تلقائيًّا حين يكون نصّها غنيًّا.
            arabic_information(
                self, "‏Tesseract غير مثبَّت",
                "قراءة نصّ الشاشة تحتاج Tesseract.<br><br>" + install_hint_html())
            return

        try:
            duration = self._source_duration_seconds()
        except Exception as exc:                            # noqa: BLE001
            arabic_warning(self, "تعذّر قراءة الملف",
                                format_error_for_user(exc))
            return

        self.scan_terms_button.setEnabled(False)
        self.scan_terms_status.setText("جارٍ المسح…")

        self._terms_thread = QThread(self)
        self._terms_worker = ScreenTermsWorker(self.video_path, duration)
        self._terms_worker.moveToThread(self._terms_thread)
        self._terms_thread.started.connect(self._terms_worker.run)
        self._terms_worker.progressed.connect(self._on_terms_progress)
        self._terms_worker.succeeded.connect(self._on_terms_found)
        self._terms_worker.failed.connect(
            lambda message: self.scan_terms_status.setText(message[:80]))
        self._terms_worker.finished.connect(self._terms_thread.quit)
        terms_thread, terms_worker = self._terms_thread, self._terms_worker
        self._terms_thread.finished.connect(
            lambda t=terms_thread, w=terms_worker:
            self._terms_thread_finished(t, w))
        self._terms_thread.start()

    def _terms_thread_finished(self, thread, worker) -> None:
        # المراجع لا تُمسح ولا يُعاد استعمالها قبل انتهاء الخيط فعلًا
        # (D-243): الكتابة فوق مرجع عامل/خيط لم يُنظَّف بعد سباق حذف.
        if self._terms_thread is thread:
            self._terms_thread = None
        if self._terms_worker is worker:
            self._terms_worker = None
        worker.deleteLater()
        thread.deleteLater()
        self.scan_terms_button.setEnabled(True)

    def _on_terms_progress(self, done: int, total: int) -> None:
        self.scan_terms_status.setText(f"جارٍ المسح… {done} من {total} إطارًا")

    def _on_terms_found(self, terms: list) -> None:
        if not terms:
            self.scan_terms_status.setText(
                "لم يُعثر على مصطلحات إنجليزية على الشاشة.")
            return

        from video.screen_terms import as_glossary
        suggested = as_glossary(terms)
        existing = self.glossary_input.toPlainText().strip()
        if existing:
            known = {part.strip().lower()
                     for part in existing.replace(",", "،").split("،")}
            fresh = [phrase for phrase, _n in terms
                     if phrase.lower() not in known]
            if not fresh:
                self.scan_terms_status.setText("لا جديد فوق ما كتبتَه.")
                return
            suggested = existing + "، " + as_glossary(
                [(phrase, 0) for phrase in fresh])

        self.glossary_input.setPlainText(suggested)
        self.scan_terms_status.setText(
            f"اقتُرح {len(terms)} مصطلحًا — احذف ما لا يُنطق في التسجيل.")

    #: صفحات الشريط الجانبي بترتيب ``self.pages``.
    PAGE_TITLES = ("الرئيسية", "الإعدادات")

    def _build_sidebar(self) -> QWidget:
        """شريط جانبي داكن: هوية، تنقّل، وترخيص وإصدار في الأسفل."""
        from PyQt6.QtGui import QPixmap

        bar = QWidget()
        bar.setObjectName("sidebar")
        bar.setFixedWidth(196)
        column = QVBoxLayout(bar)
        column.setContentsMargins(16, 20, 16, 12)
        column.setSpacing(4)

        assets = Path(__file__).resolve().parents[1] / "assets"
        wordmark = assets / "logo_wordmark_light.png"
        logo = wordmark if wordmark.is_file() else assets / "logo_light.png"
        if not logo.is_file():
            logo = assets / "logo.png"
        mark = QLabel()
        if logo.is_file():
            mark.setPixmap(QPixmap(str(logo)).scaledToHeight(
                46 if wordmark.is_file() else 36,
                Qt.TransformationMode.SmoothTransformation))
        mark.setAccessibleName("معين")
        column.addWidget(mark)
        tagline = QLabel(f"{APP_SLOGAN}\n{APP_SLOGAN_SUB}")
        tagline.setObjectName("sidebarTagline")
        tagline.setWordWrap(True)
        column.addWidget(tagline)
        column.addSpacing(14)

        self.nav_buttons = []
        for index, title in enumerate(self.PAGE_TITLES):
            button = QPushButton(title)
            button.setCheckable(True)
            button.setProperty("nav", "true")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, i=index: self.show_page(i))
            column.addWidget(button)
            self.nav_buttons.append(button)
        column.addStretch(1)

        # D-453 خيار أ المعتمد: بطاقة حالة مستقلة، ثم فاصل حقيقي،
        # ثم صفّا تنقّل شبحيّان، ثم فاصل وإصدار. لا نص خلف زر.
        self.sidebar_status_card = QFrame()
        status_card = self.sidebar_status_card
        status_card.setObjectName("sidebarStatusCard")
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(14, 10, 14, 10)
        status_layout.setSpacing(3)
        self.sidebar_status_title = QLabel("●  على جهازك")
        self.sidebar_status_title.setObjectName("sidebarStatusTitle")
        status_layout.addWidget(self.sidebar_status_title)
        self.privacy_header = QLabel("")
        self.privacy_header.setObjectName("sidebarFoot")
        self.privacy_header.setWordWrap(True)
        status_layout.addWidget(self.privacy_header)
        self._refresh_privacy_header()
        self.license_badge = QLabel("")
        self.license_badge.setObjectName("sidebarFoot")
        self.license_badge.setWordWrap(True)
        self.license_badge.setVisible(False)
        self.license_badge.setCursor(Qt.CursorShape.PointingHandCursor)
        self.license_badge.setToolTip("اضغط لتغيير كود التفعيل")
        self.license_badge.mousePressEvent = lambda _e: self.change_license_code()
        status_layout.addWidget(self.license_badge)
        self.update_status = QLabel("")
        self.update_status.setObjectName("sidebarFoot")
        self.update_status.setWordWrap(True)
        self.update_status.setToolTip(
            "يتحقق البرنامج عند فتحه من أحدث إصدار على GitHub ويثبّته "
            "تلقائيًا إن وُجد، مع إشعارك قبل التثبيت.")
        self.update_status.setVisible(False)
        _set_update_text = self.update_status.setText
        def _show_update_text(text, _set=_set_update_text):
            _set(text)
            self.update_status.setVisible(bool(text.strip()))
        self.update_status.setText = _show_update_text
        status_layout.addWidget(self.update_status)
        column.addWidget(status_card)
        column.addSpacing(8)
        self.sidebar_divider_top = QFrame()
        self.sidebar_divider_top.setObjectName("sidebarDivider")
        self.sidebar_divider_top.setFrameShape(QFrame.Shape.HLine)
        column.addWidget(self.sidebar_divider_top)
        column.addSpacing(8)
        self.update_check_button = QPushButton("↻  فحص التحديث")
        self.update_check_button.setProperty("sidebarAction", "true")
        self.update_check_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_check_button.setToolTip(
            "يتحقق الآن من وجود إصدار أحدث، ويسألك قبل أي تنزيل: "
            "تثبيت الآن أو لاحقًا أو لا تذكّرني بهذا الإصدار.")
        self.update_check_button.clicked.connect(
            lambda: self._auto_update_check(manual=True))
        column.addWidget(self.update_check_button)
        # مساعدة/دعم/حول: سطر واحد على الزر، والاسم الكامل مقروء.
        self.help_button = QPushButton("؟  المساعدة والدعم")
        self.help_button.setProperty("sidebarAction", "true")
        self.help_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.help_button.setAccessibleName("المساعدة والدعم وحول معين")
        self.help_button.setToolTip(
            "إصدار معين وعناوين الدعم الرسمية والموقع")
        self.help_button.clicked.connect(self.show_help_dialog)
        column.addWidget(self.help_button)
        column.addSpacing(8)
        self.sidebar_divider_bottom = QFrame()
        self.sidebar_divider_bottom.setObjectName("sidebarDivider")
        self.sidebar_divider_bottom.setFrameShape(QFrame.Shape.HLine)
        column.addWidget(self.sidebar_divider_bottom)
        column.addSpacing(6)
        self.sidebar_version = QLabel(f"الإصدار {APP_VERSION}")
        self.sidebar_version.setObjectName("sidebarFoot")
        column.addWidget(self.sidebar_version)
        return bar

    PAGE_SUBTITLES = ("اختر مصدرك، وابدأ المعالجة، واستلم منظومتك المعرفية.",
                      "كل ما يُضبط مرّة ويُنسى — النموذج والصياغة والخصوصية.")

    def show_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        if hasattr(self, "page_title"):
            self.page_title.setText(self.PAGE_TITLES[index])
            self.page_subtitle.setText(self.PAGE_SUBTITLES[index])
        for i, button in enumerate(self.nav_buttons):
            button.setChecked(i == index)
        if hasattr(self, "sticky_action_bar"):
            self.sticky_action_bar.setVisible(index == 0)
        if index == 0 and hasattr(self, "dashboard"):
            self.dashboard.refresh()

    def _set_log_visible(self, visible: bool) -> None:
        self.log.setVisible(visible)
        self.log_toggle.setChecked(visible)
        self.log_toggle.setText("إخفاء السجلّ" if visible else "إظهار السجلّ")

    def _after_job(self) -> None:
        """بعد كل مهمّة: تحديث الإحصاءات، وإبلاغ المسؤول إن كان مسموحًا."""
        self.dashboard.refresh()
        from utils import stats_report
        stats_report.report_in_background(self.config, force=True)

    def _collect_stats(self):
        from core import stats
        # يُقرأ في خيط الجمع: علمٌ بسيط لا عنصر واجهة.
        return stats.collect(self.config, busy=getattr(self, "_processing", False))

    def _build_privacy_box(self) -> QGroupBox:
        """إعلان إحصاءات الاستخدام: ما يُرسل، ولمن، وكيف يُوقف."""
        box = QGroupBox("الخصوصية والإحصاءات")
        column = QVBoxLayout(box)
        column.setSpacing(12)
        self.share_stats_check = QCheckBox(
            "مشاركة إحصاءات استخدام مجمّعة مع مسؤول الترخيص")
        self.share_stats_check.setChecked(
            bool(self.config.application.share_usage_stats))
        self.share_stats_check.toggled.connect(self._on_share_stats_toggled)
        reason = self._policy_reason("allow_usage_stats")
        if reason:
            self.share_stats_check.setEnabled(False)
            self.share_stats_check.setToolTip(reason)
        column.addWidget(self.share_stats_check)
        note = QLabel(
            "يُرسل أعدادًا فقط مع كود التفعيل: عدد المهام والمكتمل منها، ودقائق "
            "الفيديو، ومتوسط الجودة، والصيغ والميزات المستعملة. لا تُرسل أسماء "
            "ملفات ولا نصوص ولا صور ولا تسجيلات — المعالجة نفسها على جهازك "
            "بالكامل. الإحصاءات في الصفحة الرئيسية تُحسب على جهازك دائمًا.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        column.addWidget(note)
        self.share_diagnostics_check = QCheckBox(
            "إرسال تقارير أعطال تقنية تلقائيًا لتحسين معين")
        self.share_diagnostics_check.setChecked(
            bool(getattr(self.config.application, "share_diagnostics", False)))
        self.share_diagnostics_check.toggled.connect(
            self._on_share_diagnostics_toggled)
        column.addWidget(self.share_diagnostics_check)
        diag_note = QLabel(
            "عند عطل أو تهنيجة يُرسل فقط: الخطوة، نوع الخطأ أو رمزه، "
            "إصدار معين ونظام التشغيل ومدة تقريبية. لا يُرسل محتوى ولا "
            "أسماء أو مسارات ملفات ولا صور ولا تسجيلات ولا نصوص. "
            "النبض يُسجل محليًا على جهازك دائمًا، ويمكنك إيقاف الإرسال "
            "من هنا في أي وقت.")
        diag_note.setWordWrap(True)
        diag_note.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        column.addWidget(diag_note)
        return box

    def _build_license_box(self) -> QGroupBox:
        """الترخيص في الإعدادات: الباقة والأجهزة والكود مقنّعًا وتغييره.

        D-325/D-345: كان زر التغيير وحده، فالعميل لا يعرف باقته ولا حد
        أجهزته. الكود الصريح لا يُعرض؛ النسخ بزر صريح وحده (للدعم).
        """
        box = QGroupBox("الترخيص")
        column = QVBoxLayout(box)
        column.setSpacing(12)
        # H30: اسم الباقة سطر بارز وحده — كان مدفونًا أول سطر في نص
        # متعدد الأسطر واسمه المقروء عنوانًا عامًا يحجب النص كله.
        self.license_plan_label = QLabel("")
        self.license_plan_label.setWordWrap(True)
        self.license_plan_label.setStyleSheet(
            "font-weight: 700; font-size: 15px;")
        column.addWidget(self.license_plan_label)
        self.license_details_label = QLabel("")
        self.license_details_label.setWordWrap(True)
        column.addWidget(self.license_details_label)
        self._refresh_license_details()
        self.license_copy_button = QPushButton("نسخ كود التفعيل")
        self.license_copy_button.clicked.connect(self._copy_license_code)
        column.addWidget(self.license_copy_button)
        self.license_change_button = QPushButton("تغيير كود التفعيل…")
        self.license_change_button.clicked.connect(self.change_license_code)
        column.addWidget(self.license_change_button)
        hint = QLabel("الكود الجديد يحلّ محلّ الحالي فورًا وتبدأ مدّته من لحظة "
                      "تفعيله. «معين المُدار» يظهر فقط إن كان الكود من باقة مُدارة.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        column.addWidget(hint)
        # التحديث الأول جرى قبل وجود زر النسخ فبقي مفعّلًا بلا عقد؛
        # إعادة أخيرة بعد اكتمال العناصر تضبط حالته من العقد نفسه.
        self._refresh_license_details()
        return box

    def _refresh_license_details(self) -> None:
        """يُعيد رسم تفاصيل الباقة من العقد الحالي — بلا كود صريح."""
        label = getattr(self, "license_details_label", None)
        if label is None:
            return
        from licensing import app_gate

        try:
            lease = app_gate.current_lease()
        except Exception:                              # noqa: BLE001
            lease = None
        details = app_gate.license_details_text(lease)
        label.setText(details)
        # الاسم المقروء هو النص الفعلي — عنوان عام كان يحجب التفاصيل
        # كلها عن قارئ الشاشة/UIA فلا اسم باقة يصل (H30).
        label.setAccessibleName(details)
        plan_label = getattr(self, "license_plan_label", None)
        if plan_label is not None:
            plan = app_gate.plan_label(lease)
            text = f"الباقة: {plan}" if plan else "الباقة: لا كود مفعّل بعد"
            plan_label.setText(text)
            plan_label.setAccessibleName(text)
        button = getattr(self, "license_copy_button", None)
        if button is not None:
            button.setText("نسخ كود التفعيل")
            has_code = bool(lease and getattr(lease, "code", ""))
            button.setEnabled(has_code)
            button.setToolTip("" if has_code else "لا كود مفعّل على هذا الجهاز لنسخه.")

    def show_help_dialog(self) -> None:
        """«المساعدة والدعم وحول معين»: إصدار وعناوين رسمية، بلا إرسال."""
        from ui.help_dialog import HelpDialog

        HelpDialog(self).exec()

    def _copy_license_code(self) -> None:
        """نسخ صريح بضغطة العميل وحده؛ العرض يبقى مقنّعًا."""
        from PyQt6.QtWidgets import QApplication

        from licensing import app_gate

        code = app_gate.current_code()
        if not code:
            return
        QApplication.clipboard().setText(code)
        self.license_copy_button.setText("نُسخ كود التفعيل ✓")

    def change_license_code(self) -> None:
        """يفتح حوار التفعيل في وضع الاستبدال، ثم يُلزم الواجهة بالكود الجديد."""
        from licensing import app_gate
        if not app_gate.licensing_enabled():
            return
        from ui.license_dialog import LicenseDialog

        before = app_gate.current_code()
        current = self.license_verdict or app_gate.check(APP_VERSION)
        dialog = LicenseDialog(current, APP_VERSION, self, replacing=True)
        dialog.exec()
        if app_gate.current_code() == before:
            return
        # الباقة تغيّرت: الشريط، و«معين المُدار» (يظهر/يختفي)، والرصيد.
        self._credit_for = None
        self._credit_minutes = None
        self._credit_stale = False
        self.license_verdict = app_gate.check(APP_VERSION)
        tier = app_gate.current_tier()
        if tier in ("managed", "free", "education"):
            note = ("«معين المُدار» متاح في قائمة المزوّدين، والدقائق "
                    "المتبقية أعلى النافذة.")
        else:
            note = "الباقة ليست مُدارة: أُزيل «معين المُدار» من قائمة المزوّدين."
        self.append_log(f"تغيّر كود التفعيل — {self.license_verdict.message} {note}")
        if hasattr(self, "_update_rewrite_note"):
            self._update_rewrite_note()

    def _on_share_stats_toggled(self, checked: bool) -> None:
        self.config.application.share_usage_stats = bool(checked)
        self.config.application.usage_stats_asked = True   # قرارٌ صريح
        self._save_config()

    def _on_share_diagnostics_toggled(self, checked: bool) -> None:
        self.config.application.share_diagnostics = bool(checked)
        self.config.application.diagnostics_asked = True   # قرارٌ صريح
        self._save_config()

    def _ask_usage_stats_then_report(self) -> None:
        """يسأل مرّةً واحدة قبل أول إرسال، ثم يرسل إن وافق المستخدم."""
        from utils import stats_report
        if stats_report.should_ask(self.config):
            answer = arabic_question(
                self, "إحصاءات الاستخدام",
                "هل تسمح بإرسال أعداد استخدام مجمّعة إلى مسؤول الترخيص؟\n\n"
                "يُرسل مع كود التفعيل: عدد المهام والمكتمل منها، ودقائق الفيديو، "
                "ومتوسط الجودة، والصيغ والميزات المستعملة. لا أسماء ملفات ولا "
                "نصوص ولا صور ولا تسجيلات.\n\n"
                "يمكنك تغيير ذلك في أي وقت من «الإعدادات ← الخصوصية والإحصاءات».")
            agreed = answer
            self.config.application.share_usage_stats = agreed
            self.config.application.usage_stats_asked = True
            self._save_config()
            if hasattr(self, "share_stats_check"):
                self.share_stats_check.blockSignals(True)
                self.share_stats_check.setChecked(agreed)
                self.share_stats_check.blockSignals(False)
        stats_report.report_in_background(self.config)

    def _build_header(self) -> QWidget:
        """ترويسة المحتوى: عنوان الصفحة ووصفها — الهوية في الشريط الجانبي."""
        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(20, 28, 20, 8)
        row.setSpacing(12)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.page_title = QLabel(self.PAGE_TITLES[0])
        self.page_title.setObjectName("pageTitle")
        self.page_subtitle = QLabel(self.PAGE_SUBTITLES[0])
        self.page_subtitle.setObjectName("pageSubtitle")
        titles.addWidget(self.page_title)
        titles.addWidget(self.page_subtitle)
        row.addLayout(titles)
        row.addStretch(1)
        return bar

    # ------------------------------------------------------------------
    @property
    def license_verdict(self):
        return getattr(self, "_license_verdict", None)

    @license_verdict.setter
    def license_verdict(self, verdict) -> None:
        # خاصيّة لا حقل عادي: كل من يضبط الحكم — ``app.py`` عند الإقلاع،
        # و``_license_allows_processing`` عند كل بدء معالجة — يحدّث
        # الشريط تلقائيًّا بلا استدعاء إضافي يُنسى.
        self._license_verdict = verdict
        self._refresh_license_badge()
        self._refresh_entitlement_locks()

    def _refresh_license_badge(self) -> None:
        """يعرض تاريخ انتهاء الترخيص أعلى النافذة، لا داخل حوار التفعيل وحده.

        قبل هذا كانت المدّة المتبقية تُرى مرّةً واحدة عند التفعيل، وحوار
        التفعيل لا يُفتح ثانيةً ما دام البرنامج يعمل ويسمح بالمعالجة.
        معلّمٌ فعّل كودًا لأسبوع وترك البرنامج مفتوحًا لا وسيلة له يعرف
        متى تنتهي مدّته إلا بإغلاقه وإعادة فتحه. هذا الشريط يبقى ظاهرًا
        طوال الجلسة، ويُعاد رسمه تلقائيًّا كلما تغيّر ``license_verdict``.
        """
        # تفاصيل الإعدادات تتبع كل تغيّر حكم (تبديل كود/انتهاء) أيضًا.
        self._refresh_license_details()
        badge = getattr(self, "license_badge", None)
        if badge is None:
            return

        verdict = self.license_verdict
        if verdict is None or verdict.lease is None:
            # لا عقد بعد، أو نسخة تطوير بلا ترخيص أصلًا — لا داعي للشريط.
            badge.setVisible(False)
            return

        from licensing.gate import Status

        lease = verdict.lease
        expiry = ""
        if lease.expires_at:
            expiry = (datetime.fromtimestamp(lease.expires_at, tz=timezone.utc)
                      .astimezone().strftime("%Y-%m-%d"))

        if verdict.status in (Status.ACTIVE, Status.NEEDS_RECHECK):
            urgent = bool(expiry) and 0 < verdict.days_left <= 3
            if expiry:
                # أيامٌ تقويمية حتى التاريخ المعروض بجانبها: العقد ينتهي آخر
                # يومه، فـ«الأيام المتبقّية» بالتقريب للأعلى كانت تزيد يومًا
                # على ما يحسبه القارئ من التاريخ نفسه (1526 لا 1525).
                from datetime import date

                days = (date.fromisoformat(expiry) - date.today()).days
                text = f"الترخيص: حتى {expiry} — {days_label(max(0, days))}"
            else:
                text = "الترخيص: فعّال"
            # H30: اسم الباقة ظاهر في الشارة نفسها لا في الإعدادات فقط.
            from licensing import app_gate as _app_gate

            plan = _app_gate.plan_label(lease)
            if plan:
                text = f"باقة {plan} · {text}"
            from licensing.client import format_credit_minutes, valid_credit_minutes

            credit = valid_credit_minutes(
                getattr(self, "_credit_minutes", None))
            from_lease = False
            if credit is None:
                # قبل أول قراءة من الخادم: رصيد العقد كما وقّعه، موسومًا
                # كآخر معروف لا كقراءة حالية؛ وقيمة شاذة فيه لا تُعرض.
                extra = getattr(lease, "extra", None) or {}
                credit = valid_credit_minutes(extra.get("managed_remaining"))
                from_lease = credit is not None
            if credit is not None:
                stale = from_lease or getattr(self, "_credit_stale", False)
                text += (f"  ·  دقائق الذكاء الاصطناعي المتبقية: "
                         f"{format_credit_minutes(credit)} دقيقة"
                         + (" (آخر معروف)" if stale else "")
                         + (" ⚠" if credit < 5 else ""))
            if urgent:
                text = f"⚠ {text} (على وشك الانتهاء)"
            color = theme.ACCENT_LIGHT if urgent else theme.ON_INK_MUTED
        else:
            # ‏EXPIRED / BLOCKED / CLOCK_TAMPERED / DEVICE_MISMATCH…
            text = f"⚠ الترخيص: {verdict.message}"
            color = theme.ON_INK

        badge.setText(text)
        badge.setAccessibleName(text)
        badge.setStyleSheet(f"color: {color}; font-size: 12px;")
        badge.setToolTip(verdict.message)
        badge.setVisible(True)

    # ------------------------------------------------------------------
    @staticmethod
    def _thread_running(thread) -> bool:
        """``isRunning`` آمنة على خيط حُذف غلافه (D-316)."""
        if thread is None:
            return False
        try:
            return bool(thread.isRunning())
        except RuntimeError:
            return False

    def _processing_active(self) -> bool:
        """معالجة أو إعادة بناء جارية الآن — حارس تثبيت التحديث (D-300)."""
        return bool(
            getattr(self, "_processing", False)
            or self._thread_running(getattr(self, "thread", None))
            or self._thread_running(getattr(self, "_rebuild_thread", None)))

    def _auto_update_check(self, manual: bool = False,
                           download_check=None) -> None:
        """فحص تحديث: تلقائي عند الفتح، أو يدوي بزر «فحص التحديث».

        اليدوي (Q22) لا ينزّل شيئًا قبل سؤال المستخدم: تثبيت الآن /
        لاحقًا / لا تذكّرني بهذا الإصدار. التلقائي يحترم الكتم
        والتأجيل المحفوظين في حالة التحديث.
        """
        import sys

        from utils.bundle import is_frozen

        if self._thread_running(self._update_thread):
            if download_check is not None:
                # خيط الفحص اليدوي يلفظ أنفاسه الأخيرة: أعد المحاولة
                # بعد قليل بدل ابتلاع اختيار «تثبيت الآن» صامتًا.
                QTimer.singleShot(
                    300, lambda: self._auto_update_check(
                        download_check=download_check))
            elif manual:
                self.update_status.setText("فحص التحديث جارٍ بالفعل…")
            return
        if download_check is not None and self._processing_active():
            # D-300 حيًّا: «تثبيت الآن» أثناء معالجة أغلق البرنامج
            # وانهار وفقدت المهمة. لا تنزيل/تثبيت فوق معالجة جارية.
            self.update_status.setText(
                "التحديث مؤجل — معالجة جارية الآن؛ ثبّته بعد اكتمالها.")
            self.append_log(
                "أُجّل تثبيت التحديث: معالجة جارية الآن، والتثبيت "
                "يغلق البرنامج فيفقدها. بعد اكتمالها اضغط «فحص "
                "التحديث» مرة أخرى.")
            return
        if not (sys.platform.startswith("win") and is_frozen()):
            if manual:
                self.update_status.setText(
                    "فحص التحديث متاح في نسخة Windows المثبَّتة.")
            return
        if not manual and getattr(self, "_update_dialog_open", False):
            return
        if manual and download_check is None:
            self.update_status.setText("جارٍ فحص التحديث…")
        state_path = self.config_path.parent / "update_state.json"
        download_dir = self.config_path.parent / "updates"
        self._update_thread = QThread(self)
        self._update_worker = AutoUpdateWorker(
            state_path, download_dir, manual=manual,
            download_check=download_check)
        self._update_worker.moveToThread(self._update_thread)
        self._update_thread.started.connect(self._update_worker.run)
        self._update_worker.checked.connect(self._on_manual_update_checked)
        self._update_worker.found.connect(self._on_auto_update_found)
        self._update_worker.progress.connect(self._on_auto_update_progress)
        self._update_worker.ready.connect(self._on_auto_update_ready)
        self._update_worker.failed.connect(self._on_auto_update_failed)
        self._update_worker.finished.connect(self._update_thread.quit)
        self._update_worker.finished.connect(self._update_worker.deleteLater)
        self._update_thread.finished.connect(self._update_thread.deleteLater)
        self._update_thread.finished.connect(self._reset_auto_update)
        self._update_thread.start()

    def _on_manual_update_checked(self, result) -> None:
        """نتيجة الفحص اليدوي: سؤال صريح قبل أي تنزيل (Q22)."""
        from utils.updater import dismiss_version, remind_later

        state_path = self.config_path.parent / "update_state.json"
        if result.error:
            self.update_status.setText("تعذّر فحص التحديث — تحقق من الاتصال.")
            self.append_log(f"فحص التحديث اليدوي تعذّر: {result.error}")
            return
        if not result.available:
            self.update_status.setText(
                f"أنت على أحدث إصدار ({result.current}).")
            return
        if not result.installer_url:
            self.update_status.setText(
                f"صدر الإصدار {result.latest} بلا مثبِّت متاح بعد.")
            return
        busy = self._processing_active()
        box = QMessageBox(self)
        box.setWindowTitle("تحديث متاح")
        box.setText(f"صدر الإصدار {result.latest} وأنت على {result.current}.")
        box.setInformativeText(
            "⚠ هناك معالجة جارية الآن، والتثبيت يغلق البرنامج "
            "فيفقدها — لذلك «تثبيت الآن» معطّل حتى تكتمل المعالجة. "
            "اختر «لاحقًا» وثبّت التحديث بعد اكتمالها؛ عملك الجاري "
            "لن يُمسّ."
            if busy else
            "التثبيت ينزّل المثبِّت ثم يغلق البرنامج ويعيد فتحه "
            "بالإصدار الجديد؛ إعداداتك والنماذج تبقى كما هي.")
        install = box.addButton("تثبيت الآن",
                                QMessageBox.ButtonRole.AcceptRole)
        install.setEnabled(not busy)
        later = box.addButton("لاحقًا", QMessageBox.ButtonRole.RejectRole)
        never = box.addButton("لا تذكّرني بهذا الإصدار",
                              QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(later if busy else install)
        self._update_dialog_open = True
        try:
            box.exec()
        finally:
            self._update_dialog_open = False
        clicked = box.clickedButton()
        if clicked is install and self._processing_active():
            self.update_status.setText(
                "التحديث مؤجل — معالجة جارية الآن؛ ثبّته بعد اكتمالها.")
        elif clicked is install:
            self._auto_update_check(download_check=result)
        elif clicked is never:
            dismiss_version(state_path, result.latest)
            self.update_status.setText(
                f"لن نذكّرك بالإصدار {result.latest} مرة أخرى.")
        else:
            remind_later(state_path, result.latest)
            self.update_status.setText(
                f"سنذكّرك بالإصدار {result.latest} لاحقًا.")

    def _on_auto_update_found(self, result) -> None:
        # إشعار غير حاجب: نافذة حوارية هنا كانت توقف التثبيت حتى يضغط
        # المستخدم «موافق»، فمن ترك البرنامج مفتوحًا وغاب لا يُحدَّث.
        self.update_status.setText(f"تحديث {result.latest}: جارٍ التنزيل…")
        self.append_log(
            f"صدر الإصدار {result.latest} وأنت على {result.current} — "
            "يُنزَّل ويُثبَّت تلقائيًا، وإعداداتك والنماذج تبقى كما هي.")

    def _on_auto_update_progress(self, percent: int) -> None:
        self.update_status.setText(f"تنزيل التحديث… {percent}%")

    def _on_auto_update_ready(self, result, installer) -> None:
        if self._processing_active():
            # D-300: التنزيل اكتمل أثناء معالجة (فحص دوري أو يدوي
            # بدأ قبلها) — لا يُشغَّل المثبِّت فوقها أبدًا؛ يُحفظ
            # ويُثبَّت فور انتهائها بلا فقد ولا انهيار.
            self._pending_update_install = (result, installer)
            self.update_status.setText(
                f"نزل التحديث {result.latest} — سيُثبَّت بعد اكتمال "
                "المعالجة الجارية.")
            self.append_log(
                f"اكتمل تنزيل الإصدار {result.latest} أثناء معالجة "
                "جارية، فأُجّل التثبيت حتى تكتمل؛ لن تُفقد المعالجة.")
            QTimer.singleShot(5000, self._maybe_launch_pending_update)
            return
        self._launch_update_installer(result, installer)

    def _maybe_launch_pending_update(self) -> None:
        pending = getattr(self, "_pending_update_install", None)
        if pending is None or getattr(self, "_shutting_down", False):
            return
        if self._processing_active():
            QTimer.singleShot(5000, self._maybe_launch_pending_update)
            return
        self._pending_update_install = None
        self._launch_update_installer(*pending)

    def _launch_update_installer(self, result, installer) -> None:
        from utils.updater import launch_installer_async, record_attempt

        self.update_status.setText(f"تثبيت التحديث {result.latest}…")
        self.append_log(
            f"اكتمل تنزيل الإصدار {result.latest} — يُثبَّت الآن: "
            "سيُغلق البرنامج ثم يعيد فتح نفسه بالإصدار الجديد.")
        record_attempt(
            self.config_path.parent / "update_state.json", result.latest)
        if not getattr(self, "_installer_signal_connected", False):
            self._installer_signal_connected = True
            self._installer_launch_failed.connect(
                self._on_installer_launch_failed)
        # خارج خيط الواجهة: Popen لمثبّت كبير حجبها >10 ثوانٍ
        # حيًّا على جهاز معين (ui-hang.log) فبدت «لا تستجيب».
        launch_installer_async(
            installer,
            on_error=lambda exc: self._installer_launch_failed.emit(
                str(exc)))
        self.append_log(f"بدأ تثبيت التحديث {result.latest} تلقائيًا.")

    def _on_installer_launch_failed(self, error: str) -> None:
        self.append_log(f"تعذّر تشغيل مثبِّت التحديث: {error}")
        self.update_status.setText("تعذّر تثبيت التحديث تلقائيًا")

    def _on_auto_update_failed(self, error: str) -> None:
        # لا يعطّل الفتح، لكنه لا يختفي بصمت أيضًا: الحالة ظاهرة في
        # الشريط حتى يعرف المستخدم أن نسخته قديمة ولماذا لم تُحدَّث.
        # السبب نفسه في الشريط لا رسالة عامة: «تعذّر التحديث» وحدها
        # لا تقول للمستخدم ولا لنا أين وقف (تنزيل؟ محاولة سابقة؟).
        reason = (error or "").strip().splitlines()[0] if error else ""
        self.update_status.setText(
            f"تعذّر التحديث التلقائي — {reason}" if reason
            else "تعذّر التحديث التلقائي — سيُعاد لاحقًا")
        self.append_log(f"التحديث التلقائي لم يكتمل: {error}")

    def _reset_auto_update(self) -> None:
        self._update_thread = None
        self._update_worker = None

    def _cloud_study_label(self):
        """وصف وجهة الحزمة التعليمية إن كانت سحابية — بلا اسم مزوّد."""
        study = getattr(self.config, "study", None)
        if study is None or not getattr(study, "enabled", False):
            return None
        from utils.egress_notice import _settings_label
        return _settings_label(study)

    def _refresh_privacy_header(self) -> None:
        """الوعد في الشريط العلوي يطابق ما يحدث فعلًا.

        النص وحده قد يخرج لمزوّد سحابي عند تفعيل المعالجة؛ الصوت
        والفيديو والصور لا تخرج أبدًا، والشريط يقول ذلك كما هو.
        """
        label = getattr(self, "privacy_header", None)
        if label is None:
            return
        from utils.egress_notice import cloud_egress_labels
        labels = cloud_egress_labels(self.config)
        parts = []
        if labels["rewrite"]:
            parts.append("نص الصياغة")
        if labels["study"]:
            parts.append("الحزمة التعليمية")
        if labels["translation"]:
            parts.append("الترجمة")
        if not parts:
            label.setText("التفريغ والمعالجة على جهازك")
            label.setToolTip(
                "لا نص ولا لقطات لمزوّد سحابي في الإعداد الحالي. "
                "اتصالات الترخيص والتحديث والتنزيلات بإذنها مذكورة "
                "في سياسة الخصوصية.")
        else:
            label.setText("التفريغ على جهازك · " + " و".join(parts)
                          + " إلى مزوّد سحابي")
            label.setToolTip(
                "يُرسل نص التفريغ ونص الشاشة المقروء محليًا بعد تنقية "
                "الأسرار. لا يُرسل الفيديو ولا الصوت ولا صور الشاشة.")

    def _build_logo_box(self) -> QGroupBox:
        """شعار المخرجات: Word وPDF وصفحة الويب والشرائح — اختيارٌ واحد.

        كان زرًّا مدفونًا في «خيارات متقدّمة» يحفظ مسار الصورة كما هو،
        ولا يسري إلا على Word. انظر ``document/branding.py``.
        """
        from document.branding import CHOICES, normalize_choice

        box = QGroupBox("شعار المستندات والمخرجات")
        layout = QVBoxLayout(box)
        layout.setSpacing(14)
        row = QHBoxLayout()
        self.logo_combo = QComboBox()
        self.logo_combo.setMaximumWidth(520)
        self.logo_combo.setMinimumContentsLength(16)
        self.logo_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for key, (label, _light, _dark) in CHOICES.items():
            self.logo_combo.addItem(label, key)
        row.addWidget(self.logo_combo, 1)
        self.logo_choose_button = QPushButton("اختيار صورة…")
        self.logo_choose_button.setToolTip(
            "PNG أو JPG — تُنسخ إلى إعدادات البرنامج، فلا يضيع الشعار إن "
            "نقلت الصورة أو حذفتها.")
        self.logo_choose_button.clicked.connect(self._choose_logo)
        row.addWidget(self.logo_choose_button)
        row.addStretch(1)
        layout.addLayout(row)

        preview_row = QHBoxLayout()
        self.logo_preview = QLabel("")
        self.logo_preview.setFixedSize(150, 56)
        self.logo_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo_preview.setStyleSheet(
            f"background: {theme.SURFACE}; border: 1px solid {theme.BORDER_SOFT};"
            " border-radius: 8px;")
        preview_row.addWidget(self.logo_preview)
        self.logo_label = QLabel("")
        self.logo_label.setWordWrap(True)
        self.logo_label.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        preview_row.addWidget(self.logo_label, 1)
        layout.addLayout(preview_row)

        choice = normalize_choice(self.config.document.logo_choice,
                                  self.config.document.logo_path)
        self.logo_combo.setCurrentIndex(max(0, self.logo_combo.findData(choice)))
        self.logo_combo.currentIndexChanged.connect(self._on_logo_choice)
        self._refresh_logo_label()
        return box

    def _on_logo_choice(self) -> None:
        choice = self.logo_combo.currentData()
        if choice == "custom" and not (self.config.document.logo_path
                                       and Path(self.config.document.logo_path).is_file()):
            # «شعار مؤسّستي» بلا صورة بعد: يُطلب اختيارها فورًا.
            if not self._choose_logo():
                previous = self.config.document.logo_choice
                self.logo_combo.blockSignals(True)
                self.logo_combo.setCurrentIndex(
                    max(0, self.logo_combo.findData(previous)))
                self.logo_combo.blockSignals(False)
                return
        self.config.document.logo_choice = choice
        self._refresh_logo_label()
        self._save_config()

    def _choose_logo(self) -> bool:
        """يختار صورة الشعار، وينسخها إلى مجلّد الإعداد، ويعتمدها."""
        from document.branding import import_custom_logo

        path = file_dialogs.open_file(
            self, "اختر شعار المدرسة أو الجهة", "",
            "الصور (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not path:
            return False
        try:
            copy = import_custom_logo(Path(path))
        except ValueError as exc:
            arabic_warning(self, "الشعار", str(exc))
            return False
        self.config.document.logo_path = copy
        self.config.document.logo_choice = "custom"
        self.logo_combo.blockSignals(True)
        self.logo_combo.setCurrentIndex(max(0, self.logo_combo.findData("custom")))
        self.logo_combo.blockSignals(False)
        self._refresh_logo_label()
        self._save_config()
        self.append_log(f"اعتُمد شعار المؤسّسة: {Path(path).name}")
        return True

    def _clear_logo(self) -> None:
        self.config.document.logo_choice = "app"
        self.logo_combo.setCurrentIndex(max(0, self.logo_combo.findData("app")))
        self._refresh_logo_label()

    def _refresh_logo_label(self) -> None:
        from PyQt6.QtGui import QPixmap

        from document.branding import resolve_logo

        logo = resolve_logo(self.config.document)
        choice = self.logo_combo.currentData() if hasattr(self, "logo_combo") else ""
        if logo is None:
            self.logo_preview.setPixmap(QPixmap())
            self.logo_preview.setText("بلا شعار")
        else:
            pixmap = QPixmap(str(logo))
            self.logo_preview.setText("")
            self.logo_preview.setPixmap(pixmap.scaled(
                140, 46, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        self.logo_label.setText(
            "يظهر على غلاف مستند Word وفي ترويسة كل صفحة، وفي PDF وصفحة "
            "الويب وغلاف الشرائح والإنفوجرافيك." if logo is not None else
            "تخرج المستندات بلا شعار.")
        if hasattr(self, "logo_choose_button"):
            self.logo_choose_button.setText(
                "تغيير الصورة…" if choice == "custom" else "اختيار صورة…")
            # D-262: اختيار صورة مفعّل في غير وضعه كان يبدّل الاختيار
            # ضمنيًا — يُفعَّل في وضع «شعار مؤسّستي» وحده.
            self.logo_choose_button.setEnabled(choice == "custom")

    def _refresh_subject_glossary_label(self) -> None:
        name = getattr(self.config.whisper, "subject_glossary", "") or ""
        self.subject_glossary_label.setText(
            f"قاموس المادة: {name}" if name else "بلا قاموس مادة")

    def _open_glossaries(self) -> None:
        from core.glossary_store import GlossaryError
        from ui.glossary_dialog import GlossaryDialog

        try:
            dialog = GlossaryDialog(self.config, self, on_change=self._save_config)
        except GlossaryError as exc:
            arabic_warning(self, "قواميس المواد", str(exc))
            return
        dialog.exec()
        self._refresh_subject_glossary_label()

    def _on_glossary_changed(self) -> None:
        self.config.whisper.glossary = \
            self.glossary_input.toPlainText().strip()

    def _current_clip(self):
        """يقرأ نطاق المعالجة من الحقلين، أو ``None`` إن كانا فارغين."""
        from config.settings import ClipRange

        start = self.clip_start_input.text().strip()
        end = self.clip_end_input.text().strip()
        if not start and not end:
            return None
        return ClipRange.parse(start or None, end or None)

    def show_hf_help(self) -> None:
        """يشرح إنشاء الرمز بخطوات مرقّمة، ويفتح الصفحتين في المتصفّح."""
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices

        model_url = "https://huggingface.co/CohereLabs/cohere-transcribe-arabic-07-2026"
        token_url = "https://huggingface.co/settings/tokens"

        box = QMessageBox(self)
        box.setWindowTitle("كيف أحصل على رمز HuggingFace")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(
            "الرمز مجاني، والخطوات ثلاث:\n\n"
            "١ · أنشئ حسابًا على huggingface.co إن لم يكن لديك.\n\n"
            "٢ · افتح صفحة النموذج واضغط زر طلب الوصول\n"
            "     (Agree and access repository) — الموافقة فورية.\n\n"
            "٣ · من صفحة الرموز اضغط New token، واختر النوع Read،\n"
            "     سمِّه أي اسم، ثم انسخ الرمز الذي يبدأ بـ hf_\n"
            "     وألصقه في الحقل أعلاه.\n\n"
            "الرمز يُعرض **مرة واحدة فقط** عند إنشائه — انسخه فورًا.\n\n"
            "اضغط «فتح الصفحتين» ليفتحهما المتصفّح لك.")
        open_button = box.addButton("فتح الصفحتين",
                                    QMessageBox.ButtonRole.ActionRole)
        box.addButton("إغلاق", QMessageBox.ButtonRole.RejectRole)
        box.exec()

        if box.clickedButton() is open_button:
            QDesktopServices.openUrl(QUrl(model_url))
            QDesktopServices.openUrl(QUrl(token_url))
            self.append_log("فُتحت صفحتا النموذج والرموز في المتصفّح.")

    def _on_engine_changed(self) -> None:
        """يبدّل المحرّك ويوضّح حالته وأثره على قائمة النماذج."""
        name = self.engine_combo.currentData() or "faster-whisper"
        self.config.whisper.engine = name
        # الرمز لا معنى له لمحرّك Whisper المحلي
        self.hf_row.setVisible(name != "faster-whisper")
        ready, reason = _engine_status(name)
        # قائمة نماذج Whisper تبقى فعّالة ما لم يكن محرّك آخر **جاهزًا**
        # فعلًا: عند اختيار محرّك غير مثبّت ستتم المعالجة بـ Whisper،
        # فتعطيل اختيار نموذجه يحرم المستخدم من ضبط ما سيعمل حقًا.
        self.model_combo.setEnabled(name == "faster-whisper" or not ready)
        if name == "faster-whisper":
            self.engine_note.setText(
                "يعمل على جهازك بالكامل — الافتراضي الموصى به.")
        elif ready:
            self.engine_note.setText(
                f"جاهز ✓ — يعمل محليًا أيضًا، وأدق على اللهجات، لكنه أثقل.\n"
                f"{reason}")
        else:
            # السبب الفعلي لا كلمة «غير مثبّت» وحدها
            self.engine_note.setText(
                f"غير جاهز ✗\n{reason}\n"
                "حتى ذلك الحين ستتم المعالجة بـ faster-whisper.")
        self._refresh_estimate()

    def _license_allows_processing(self) -> bool:
        """حارسٌ ثانٍ عند بدء المعالجة لا عند الإقلاع وحده.

        برنامجٌ فُتح قبل انتهاء المدّة وبقي مفتوحًا أسبوعًا يجب أن يتوقّف
        عند أوّل مهمّة جديدة بعد الانتهاء — لا أن يعمل إلى أن يُغلق.
        """
        from licensing import app_gate

        verdict = app_gate.check(APP_VERSION)
        self.license_verdict = verdict
        if verdict.can_process:
            return True

        from ui.license_dialog import LicenseDialog

        dialog = LicenseDialog(verdict, APP_VERSION, self)
        dialog.exec()
        self.license_verdict = dialog.verdict
        if not dialog.verdict.can_process:
            self.append_log(f"الترخيص: {dialog.verdict.message}")
        return dialog.verdict.can_process

    def choose_output_dir(self) -> None:
        path = file_dialogs.existing_directory(
            self, "اختر مجلد الحفظ",
            str(self.config.application.output_dir))
        if path:
            self.config.application.output_dir = Path(path)
            self.output_label.setText(path)
            self.append_log(f"مجلد الحفظ: {path}")
            self._save_config()
            # H20: مستند المجلد السابق لا يبقى مقصودًا بالزر؛
            # يُبحث عن آخر مكتمل في المجلد الجديد أو يُفسَّر الغياب.
            if self.result_path is not None:
                try:
                    self.result_path.resolve().relative_to(
                        Path(path).resolve())
                except (OSError, ValueError):
                    self.result_path = None
            self._refresh_open_button()

    def append_log(self, message: str) -> None:
        self.log.append(message)

    def choose_file(self) -> None:
        self._pick_source("اختر ملف فيديو", VIDEO_FILTER, audio_only=False)

    def choose_audio_file(self) -> None:
        self._pick_source("اختر ملفًا صوتيًا", AUDIO_FILTER, audio_only=True)

    def _pick_source(self, title: str, file_filter: str,
                     audio_only: bool) -> None:
        path = file_dialogs.open_file(
            self, title, str(Path.home()), file_filter)
        if not path:
            return
        self._set_source(Path(path), audio_only)

    def record_meeting(self) -> None:
        """يفتح نافذة التسجيل؛ الناتج يصير مصدر المعالجة."""
        if not self._license_allows_processing():
            return
        from ui.recording_dialog import RecordingDialog

        dialog = RecordingDialog(self.config, self)
        dialog.log_event.connect(self.append_log)
        dialog.exec()
        if dialog.result_path is not None:
            self._set_source(dialog.result_path, audio_only=False)

    def _show_upgrade(self, feature: str) -> None:
        """رسالة توفر الميزة في البيتا، بلا دعوة شراء أو فتح موقع."""
        from licensing import app_gate
        box = QMessageBox(self)
        box.setWindowTitle("غير متاحة في النسخة التجريبية")
        box.setText(app_gate.upgrade_message(feature))
        box.addButton("إغلاق", QMessageBox.ButtonRole.RejectRole)
        box.exec()

    def open_screen_guide(self) -> None:
        """«سجّلني — دليل خطوة بخطوة»: نافذة التسجيل والمراجعة."""
        if not self._license_allows_processing():
            return
        from licensing import app_gate
        allowed, _trial = app_gate.screen_guide_status()
        if not allowed:
            self._show_upgrade("screen_guide")
            return
        from ui.screenguide_dialog import ScreenGuideDialog

        dialog = ScreenGuideDialog(self.config, self, save_config=self._save_config)
        dialog.log_event.connect(self.append_log)
        dialog.exec()

    # ------------------------------------------------------------------
    # الدفعات الليلية (D-251)
    def open_night_batch(self) -> None:
        from licensing import app_gate
        if not app_gate.feature_allowed("batch"):
            self._show_upgrade("batch")
            return
        from ui.night_batch_dialog import NightBatchDialog

        dialog = NightBatchDialog(
            self.config, self, save_config=self._save_config,
            confirm_egress=lambda: self._confirm_night_egress(),
            run_now=lambda retry: self._start_night_batch(
                manual=True, retry_failed=retry))
        dialog.exec()

    def _confirm_night_egress(self, force: bool = False) -> tuple:
        """موافقة خروج بيانات الدفعات الليلية بنص الإشعار نفسه.

        تعيد ``(وافق؟، بصمة النطاق)``. بلا مسار سحابي لا سؤال.
        موافقة التفعيل تغطي النطاق نفسه؛ تغيّر الوجهة يعيد السؤال،
        والرفض يبقي الدفعات موقوفة ولا يعطّل إعدادات الصياغة.
        """
        from utils.egress_notice import (
            cloud_egress_labels,
            describe_egress,
            egress_fingerprint,
        )

        labels = cloud_egress_labels(self.config)
        if not any(labels.values()):
            return (True, "")
        fingerprint = egress_fingerprint(self.config, labels)
        stored = self.config.night_batch.egress_consent_fingerprint
        managed_only = all(
            v in (None, "معين المُدار") for v in labels.values())
        if not force and stored == fingerprint:
            return (True, fingerprint)
        if managed_only:
            from PyQt6.QtCore import QSettings
            remembered = QSettings("VideoToArabicWord", "app").value(
                "managed_consent_scope", "", type=str)
            if remembered == fingerprint:
                return (True, fingerprint)
        if not arabic_question(
                self, "تأكيد الإرسال إلى خدمة خارجية",
                describe_egress(self.config, labels["rewrite"],
                                labels["study"], labels["translation"])
                + "\n\nهذا للدفعات الليلية: ستعمل تلقائيًا في وقتها "
                  "بهذا النطاق نفسه، وإن تغيّرت وجهة المعالجة توقّفت "
                  "حتى توافق من جديد."):
            return (False, stored)
        if managed_only:
            from PyQt6.QtCore import QSettings
            QSettings("VideoToArabicWord", "app").setValue(
                "managed_consent_scope", fingerprint)
        return (True, fingerprint)

    def _night_running(self) -> bool:
        thread = getattr(self, "_night_thread", None)
        return thread is not None and thread.isRunning()

    def _processing_busy(self) -> bool:
        """مهمة/دفعة/إعادة بناء/دفعة ليلية جارية — لا تزامن معها."""
        if self.thread is not None:
            return True
        if self._night_running():
            return True
        rebuild = getattr(self, "_rebuild_thread", None)
        return rebuild is not None and rebuild.isRunning()

    def _check_night_batch_due(self) -> None:
        """مؤقّت الاستحقاق: يبدأ مرة واحدة عند الوقت، ويؤجّل معلنًا."""
        if getattr(self, "_shutting_down", False):
            return
        from core.night_batch import is_due

        night = self.config.night_batch
        now = datetime.now()
        if not is_due(night, now):
            return
        blocked_at = getattr(self, "_night_blocked_at", None)
        if blocked_at is not None and (
                now - blocked_at).total_seconds() < 600:
            return   # منع بوابة حديث: إعادة بعد 10 دقائق لا كل 30 ثانية
        if self._processing_busy():
            key = f"{now.date()}|busy"
            if self._night_deferred_key != key:
                self._night_deferred_key = key
                self.append_log(
                    "الدفعات الليلية مستحقة الآن لكن مهمة أخرى جارية "
                    "— تُؤجَّل وتبدأ بعد انتهائها في اليوم نفسه.")
                self.status_label.setText(
                    "الدفعات الليلية مؤجلة حتى تنتهي المهمة الجارية.")
            return
        self._start_night_batch(manual=False)

    def _night_blocked(self, manual: bool, reason: str,
                       title: str = "الدفعات الليلية") -> bool:
        """منع بوابة: يدويًا بحوار، وتلقائيًا بسجل/حالة مرة في اليوم."""
        if manual:
            arabic_warning(self, title, reason)
        else:
            self._night_blocked_at = datetime.now()
            key = f"{datetime.now().date()}|{reason}"
            if self._night_deferred_key != key:
                self._night_deferred_key = key
                self.append_log(f"لم تبدأ الدفعة الليلية: {reason}")
                self.status_label.setText(
                    "الدفعات الليلية لم تبدأ — راجع السجل.")
        return False

    def _start_night_batch(self, manual: bool,
                           retry_failed: bool = False) -> bool:
        """بوابات الباقة/الترخيص/egress/الرصيد ثم خيط خلفي واحد."""
        from core.night_batch import is_due, validate_inbox
        from licensing import app_gate

        night = self.config.night_batch
        now = datetime.now()
        if self._processing_busy():
            return self._night_blocked(
                manual,
                "مهمة أخرى جارية الآن، فلا تبدأ الدفعة الليلية فوقها. "
                "انتظر انتهاءها ثم أعد المحاولة.")
        error = validate_inbox(
            night.inbox_dir, self.config.application.output_dir)
        if error:
            return self._night_blocked(manual, error)
        if not app_gate.feature_allowed("batch"):
            if manual:
                self._show_upgrade("batch")
                return False
            return self._night_blocked(
                manual,
                "باقتك الحالية لا تفتح الدفعات، فلم تعمل الدفعة "
                "الليلية تلقائيًا. أوقف التفعيل من "
                "«الدفعات الليلية».")
        if manual:
            if not self._license_allows_processing():
                return False
        else:
            # تلقائيًا لا حوار ترخيص في الثانية فجرًا: فحص صامت
            # وحالة معلنة، واليدوي يفتح حوار التفعيل كالمعتاد.
            verdict = app_gate.check(APP_VERSION)
            self.license_verdict = verdict
            if not verdict.can_process:
                return self._night_blocked(
                    manual,
                    f"الترخيص لا يسمح بالمعالجة الآن ({verdict.message}) "
                    "فعّل الكود ثم ستعمل الدفعة في موعدها التالي أو "
                    "بـ«تشغيل الآن».")
        ok, fingerprint = (self._confirm_night_egress()
                           if manual else (None, None))
        if manual:
            if not ok:
                return self._night_blocked(
                    manual,
                    "لم تبدأ الدفعة الليلية لأن موافقة إرسال النص "
                    "إلى خدمة المعالجة الخارجية لم تُعطَ.")
            if fingerprint != night.egress_consent_fingerprint:
                night.egress_consent_fingerprint = fingerprint
                self._save_config()
        else:
            from utils.egress_notice import (
                cloud_egress_labels,
                egress_fingerprint,
            )

            labels = cloud_egress_labels(self.config)
            if any(labels.values()) and egress_fingerprint(
                    self.config, labels) != (
                    night.egress_consent_fingerprint):
                return self._night_blocked(
                    manual,
                    "تغيّرت وجهة المعالجة بالذكاء الاصطناعي منذ "
                    "موافقتك عند التفعيل، فلم تبدأ الدفعة تلقائيًا. "
                    "افتح «الدفعات الليلية» ووافق على النطاق الجديد.")
        # حارس الرصيد كالدفعة اليدوية (D-214 fail-closed): معروف
        # صفر/غير كافٍ/غير معروف/قديم يمنع البدء بلا خصم. المحلي
        # وبمفتاح العميل لا يحجبه حارس رصيد مُدار لا يخصه.
        if self._managed_selected():
            pending = []
            try:
                from core.watcher import WatchState, pending_files

                inbox = Path(night.inbox_dir)
                pending = pending_files(inbox, WatchState.load(inbox))
            except Exception:                          # noqa: BLE001
                pending = []   # سجل تالف: العامل يبلّغه بمنع صريح
            if pending or retry_failed:
                known = getattr(self, "_credit_minutes", None)
                stale = bool(getattr(self, "_credit_stale", False))
                needed, unknown, _excluded = \
                    self._batch_media_minutes(pending)
                if unknown or not pending:
                    needed = None
                # D-327: صفر قابل للخصم بلا إعادة فاشل لا يوقفه حارس
                # رصيد؛ إعادة الفاشل مدتها غير معدودة هنا فتبقى محروسة.
                if (needed != 0 or retry_failed) and (
                        app_gate.managed_credit_exhausted(known, stale)
                        or app_gate.managed_credit_insufficient(
                            known, needed, stale)):
                    if app_gate.managed_credit_unknown(known, stale):
                        fetch = getattr(self, "_fetch_credit", None)
                        if fetch is not None:
                            fetch()
                        return self._night_blocked(
                            manual,
                            "تعذّرت قراءة حديثة لرصيد دقائق المعالجة "
                            "بالذكاء الاصطناعي، فلن تبدأ الدفعة "
                            "الليلية المُدارة حتى تنجح القراءة — بلا "
                            "أي خصم. تحقّق من الإنترنت، أو اختر "
                            "المعالجة المحلية/بمفتاحك إن كانت باقتك "
                            "تسمح.",
                            title="تعذّرت قراءة رصيد الدقائق")
                    detail = ""
                    if known is not None and needed:
                        from licensing.client import format_credit_minutes

                        detail = (
                            f" المتبقي {format_credit_minutes(known)} "
                            f"دقيقة والمطلوب للملفات القابلة للمعالجة "
                            f"نحو {format_credit_minutes(needed)} دقيقة.")
                    return self._night_blocked(
                        manual,
                        "رصيد دقائق المعالجة بالذكاء الاصطناعي لا "
                        f"يكفي هذه الدفعة، فلن تبدأ.{detail} قلّل الملفات أو اختر المعالجة "
                        "المحلية/بمفتاحك إن كانت باقتك تسمح.",
                        title="رصيد الدقائق لا يكفي")
        self._shutdown_complete = False
        self._shutting_down = False
        self._night_due_at_start = bool(is_due(night, now))
        self._night_start_date = now.date().isoformat()
        self.cancel_token = CancellationToken()
        self._night_thread = QThread(self)
        self._night_worker = NightBatchWorker(
            Path(night.inbox_dir),
            self.config.application.output_dir, self.config,
            self.cancel_token, retry_failed=retry_failed)
        self._night_worker.moveToThread(self._night_thread)
        self._night_thread.started.connect(self._night_worker.run)
        self._night_worker.log_event.connect(self._on_night_event)
        self._night_worker.completed.connect(self._on_night_completed)
        self._night_worker.failed.connect(self._on_night_failed)
        self._night_worker.finished.connect(self._night_thread.quit)
        night_thread, night_worker = self._night_thread, self._night_worker
        self._night_thread.finished.connect(
            lambda t=night_thread, w=night_worker:
            self._night_thread_finished(t, w))
        self.mark_job_credit_start()
        self._set_running(True)
        self.progress.setRange(0, 0)
        self.status_label.setText("الدفعات الليلية تعمل…")
        self.append_log("بدأت الدفعة الليلية على مجلد الوارد…")
        self._night_thread.start()
        return True

    def _on_night_event(self, message: str) -> None:
        self.append_log(message)
        self.status_label.setText(f"الدفعات الليلية: {message}")

    def _record_night_result(self, summary_text: str,
                             mark_scheduled: bool) -> None:
        night = self.config.night_batch
        night.last_run_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        night.last_summary = summary_text
        if mark_scheduled and getattr(self, "_night_due_at_start", False):
            night.last_run_date = getattr(
                self, "_night_start_date", datetime.now().date().isoformat())
        self._save_config()

    def _on_night_completed(self, summary) -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        # منع قبل البدء (قفل/سجل تالف) لا يعلّم اليوم منجزًا:
        # إصلاح سببه يعيد المحاولة في اليوم نفسه بالمؤقّت — لكن
        # بمهلة 10 دقائق كمنع البوابة، لا كل 30 ثانية: على جهاز
        # معين دارت الدفعة المحجوبة 191 مرة في heartbeat بلا
        # backoff فأثقلت الواجهة والسجل وحفظ الإعداد كل نصف دقيقة.
        if summary.blocked:
            self._night_blocked_at = datetime.now()
        self._record_night_result(
            summary.message(), mark_scheduled=not summary.blocked)
        self.report_job_usage()
        self.status_label.setText(f"الدفعات الليلية: {summary.message()}")
        self.append_log(f"انتهت الدفعة الليلية: {summary.message()}")
        if summary.succeeded:
            self.result_path = self.config.application.output_dir
            self._refresh_open_button()

    def _on_night_failed(self, message: str) -> None:
        self.progress.setRange(0, 100)
        self._record_night_result(message, mark_scheduled=True)
        self.report_job_usage()
        self.status_label.setText(f"الدفعات الليلية: {message}")
        self.append_log(f"فشلت الدفعة الليلية: {message}")

    def _night_thread_finished(self, thread, worker) -> None:
        if self._night_thread is thread:
            self._night_thread = None
        if self._night_worker is worker:
            self._night_worker = None
        worker.deleteLater()
        thread.deleteLater()
        self._reset_buttons()

    def _set_source(self, path: Path, audio_only: bool) -> bool:
        # D-271+D-261: الرفض عند الاختيار لا عند البدء — ‎.xyz‎ وTXT
        # كانا يُقبلان ويُوسمان «فيديو» (T-51/T-17)، وصفر بايت كان
        # ينتظر البدء (T-36). بوابة D-271 أشمل (كل امتداد خارج صيغ
        # الزر + صفر بايت) فتحل محل بوابة D-261 هنا، والرفض لا يمسّ
        # اختيارًا سابقًا صالحًا ولا يفعّل البدء لملف مرفوض.
        from core.batch import probe_source_content, source_selection_error

        error = source_selection_error(path, audio_only)
        duration = None
        if error is None:
            # D-333/D-334: الامتداد السليم لا يعني محتوى سليمًا —
            # نصي باسم .mp4 وصوت صفر ثانية قُبلا «جاهز» وفُعّل
            # البدء لأن فحص المحتوى كان داخل تقدير المدة ويُبتلع
            # خطؤه. الفحص هنا قبل أي تفعيل، ومدته تُخزَّن فلا
            # يُعاد فحص الملف نفسه في التقدير.
            error, duration = probe_source_content(path, audio_only)
        if error is not None:
            arabic_warning(self, "ملف غير مدعوم", error)
            self.append_log(error)
            return False
        self.video_path = path
        self.audio_only = audio_only
        if duration is not None:
            try:
                stat = path.stat()
                self._duration_cache = (
                    (str(path), stat.st_size, stat.st_mtime_ns,
                     bool(audio_only)), duration)
            except OSError:
                pass
        kind = "صوت" if audio_only else "فيديو"
        self.file_label.setText(f"{self.video_path.name}   ({kind})")
        self.file_hint.setText("تم اختيار الملف: جاهز للمعالجة")
        self.browse_button.setText("اختيار فيديو آخر…")
        if hasattr(self, "readiness_hint"):
            self.readiness_hint.setText(
                "جاهز: تم اختيار ملف — اضغط «ابدأ المعالجة» للمتابعة")
        self.start_button.setEnabled(True)
        # حالة مهمة سابقة («فشلت/اكتملت») لا تبقى فوق اختيار جديد.
        self.status_label.setText("جاهز")
        self.clear_source_button.setEnabled(True)
        self.append_log(f"تم اختيار ملف {kind}: {self.video_path.name}")
        self._refresh_estimate()
        self._refresh_rebuild_button()
        return True

    def _clear_source(self) -> None:
        """مسح الاختيار: لا ملف، لا بدء، لا تقدير قديم (D-261)."""
        self.video_path = None
        self.audio_only = False
        self.file_label.setText("لم يُختَر ملف بعد")
        self.file_hint.setText("ابدأ باختيار فيديو شرح أو اجتماع")
        self.browse_button.setText("اختيار فيديو…")
        if hasattr(self, "readiness_hint"):
            self.readiness_hint.setText("اختر فيديو أو ملفًا صوتيًا أولًا")
        self.start_button.setEnabled(False)
        self.clear_source_button.setEnabled(False)
        self._set_estimate("")
        self._refresh_rebuild_button()
        self.append_log("مُسح اختيار الملف.")

    def _source_duration_seconds(self) -> float:
        """مدة الملف المختار بالثواني.

        دالّة واحدة لأن نسختين افترقتا: ``_refresh_estimate`` كانت
        تستدعي ``extract_video_facts(probe_raw(path))`` صحيحةً، ونسخة
        ``_scan_screen_terms`` مرّرت المسار نفسه — فانفجر الزرّ عند
        أوّل ضغطة بـ``'WindowsPath' object has no attribute 'get'``.
        ``extract_video_facts`` تأخذ خرج ffprobe لا مسارًا.
        """
        if self.video_path is None:
            raise ValueError("لم يُختَر ملف بعد.")
        # كاش بهوية الملف: _reset_buttons بعد كل مهمة يستدعي
        # _refresh_estimate على خيط الواجهة، وprobe_raw عملية ffprobe
        # متزامنة بمهلة 60 ثانية — إعادة تشغيلها على الملف نفسه بعد
        # الاكتمال تجميدٌ بلا معلومة جديدة (T-36). تغيّر الحجم أو
        # وقت التعديل يُبطل الكاش فورًا.
        try:
            stat = self.video_path.stat()
            key = (str(self.video_path), stat.st_size, stat.st_mtime_ns,
                   bool(self.audio_only))
        except OSError:
            key = None
        cached = getattr(self, "_duration_cache", None)
        if key is not None and cached is not None and cached[0] == key:
            return cached[1]
        facts = extract_video_facts(probe_raw(self.video_path),
                                    allow_audio_only=self.audio_only)
        duration = float(facts["duration_seconds"])
        if key is not None:
            self._duration_cache = (key, duration)
        return duration

    def _set_estimate(self, text: str) -> None:
        """سطر التقدير يظهر فقط حين له نص — فراغه كان يطيل بطاقة المعالجة."""
        self.estimate_label.setText(text)
        self.estimate_label.setVisible(bool(text))

    def _refresh_estimate(self) -> None:
        """يعرض المدة المتوقعة قبل الضغط على «ابدأ».

        تفريغ محاضرة ساعة على المعالج يستغرق ساعات. بلا هذا التقدير يظن
        المستخدم أن البرنامج متجمد ويلغي عملًا سليمًا.
        """
        # D-263: نطاق قص غير صالح يعطّل «ابدأ المعالجة» ويُحذَّر منه
        # في الإعدادات نفسها؛ كان الزر يبقى مفعّلًا والحالة «جاهز».
        try:
            clip = self._current_clip()
        except ValueError:
            hint = getattr(self, "clip_hint", None)
            if hint is not None:
                hint.setText(
                    "⚠ نطاق غير صالح: النهاية يجب أن تكون بعد البداية "
                    "— صحّح الحقلين أو فرّغهما.")
            if hasattr(self, "start_button"):
                self.start_button.setEnabled(False)
            self._set_estimate(
                "نطاق غير صالح: النهاية يجب أن تكون بعد البداية.")
            return
        hint = getattr(self, "clip_hint", None)
        if hint is not None:
            hint.setText("لتجربة الإعدادات بسرعة قبل معالجة الملف كاملًا")
        if (hasattr(self, "start_button")
                and not getattr(self, "_processing", False)):
            self.start_button.setEnabled(self.video_path is not None)
        if self.video_path is None:
            self._set_estimate("")
            return
        try:
            full_duration = self._source_duration_seconds()
        except Exception:
            self._set_estimate("")
            return

        duration = full_duration
        clip_note = ""
        if clip is not None:
            end = clip.end_seconds if clip.end_seconds is not None else full_duration
            duration = max(0.0, min(end, full_duration) - clip.start_seconds)
            clip_note = (f" (مقطع {humanize_duration(duration)} "
                         f"من أصل {humanize_duration(full_duration)})")
        if duration <= 0:
            if hasattr(self, "start_button"):
                self.start_button.setEnabled(False)
            self._set_estimate("النطاق المحدّد خارج مدة الملف.")
            return

        on_gpu = (GPUManager.is_cuda_available()
                  and gpu_runtime.trusted(self._model_reference()))
        device = "كرت الشاشة" if on_gpu else "المعالج"

        # الأرقام المقاسة تخصّ Whisper وحده. عرضها لمحرّك آخر يعطي
        # المستخدم توقّعًا مختلقًا — والمحرّك الثقيل على المعالج قد
        # يستغرق أضعافها.
        engine = self.engine_combo.currentData() or "faster-whisper"
        if engine != "faster-whisper":
            self._set_estimate(
                f"سيُعالَج {humanize_duration(duration)}{clip_note} — "
                f"لا يوجد تقدير مقاس لمحرّك «{engine}»؛ "
                f"على {device} توقّع مدة أطول بكثير من Whisper.")
            return

        model = self.model_combo.currentData()
        measured = self._measured_speed(engine, model, on_gpu)
        speakers = getattr(self.config, "speakers", None)
        # دالة واحدة مختبرة (T-63): زمن المهمة كاملة لا التفريغ وحده؛
        # كانفا 24:23 قُدّرت ~15د وأخذت ~46 قبل إدخال التمييز والأعباء.
        seconds = estimate_total_processing_seconds(
            model, duration, on_gpu=on_gpu,
            beam_size=int(self.beam_combo.currentData() or 5),
            speakers_enabled=bool(speakers and speakers.enabled),
            speakers_count=int(getattr(speakers, "count", 0) or 0),
            transcript_only=self.transcript_only_check.isChecked(),
            measured_ratio=measured.ratio if measured else None,
            greedy_speedup=GREEDY_SPEEDUP)
        if measured is not None:
            from utils.arabic_plural import TASKS_AFTER_PREPOSITION, count_label
            basis = (f" (بسرعة هذا الجهاز في آخر "
                     f"{count_label(measured.jobs, TASKS_AFTER_PREPOSITION)})")
        else:
            basis = (" (تقدير عام شاملًا التمييز واللقطات والصياغة — "
                     "يدقّ بعد أول مهمّة على هذا الجهاز)")
        self._set_estimate(
            f"سيُعالَج {humanize_duration(duration)}{clip_note} — "
            f"المعالجة على {device} تستغرق ~{humanize_duration(seconds)}{basis}")

    def _model_reference(self) -> str:
        """مرجع النموذج كما يستعمله التفريغ: مجلده المحلي، وإلا اسمه."""
        name = str(self.model_combo.currentData() or "")
        return str(self.model_manager.local_path(name) or name)

    @staticmethod
    def _measured_speed(engine: str, model: str, on_gpu: bool = False):
        """سرعة المعالجة المقيسة على هذا الجهاز، أو ``None`` (لا يرمي)."""
        try:
            from core import stats
            return stats.measured_processing_ratio(
                stats.load_facts(), engine=str(engine or ""), model=str(model or ""),
                on_gpu=on_gpu)
        except Exception:                             # noqa: BLE001
            return None

    def _open_audit_log(self) -> None:
        from utils.audit import default_audit_dir
        folder = default_audit_dir()
        folder.mkdir(parents=True, exist_ok=True)
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _export_audit_csv(self) -> None:
        from utils.audit import export_csv
        path = export_csv()
        if path is None:
            arabic_information(
                self, "سجل التدقيق", "لا يوجد سجل تدقيق بعد.")
            return
        self.append_log(f"صُدّر سجل التدقيق: {path}")
        arabic_information(
            self, "سجل التدقيق", f"صُدّر إلى:\n{path}")

    def _local_study_unavailable(self) -> bool:
        """بطاقات مطلوبة بمزوّد محلي غير مشغّل ولا بديل صياغة متاح."""
        study = getattr(self.config, "study", None)
        if study is None or not getattr(study, "enabled", False):
            return False
        formats = getattr(self.config.document, "export_formats", []) or []
        if not ({"flashcards", "study"} & {str(f).lower() for f in formats}):
            return False
        try:
            from ai.providers import provider_from_settings

            provider = provider_from_settings(study)
            if not provider.info.is_local or provider.is_available():
                return False
            rewrite = self.config.rewrite
            if (getattr(study, "use_rewrite_provider_as_fallback", True)
                    and rewrite.enabled and rewrite.provider):
                substitute = provider_from_settings(rewrite)
                if substitute.is_available():
                    return False
            return True
        except Exception:                              # noqa: BLE001
            return False

    def _confirm_egress(self) -> bool:
        """موافقة واحدة تغطي كل مسار سحابي: صياغة ودراسة وترجمة.

        المُدار وحده يُتذكّر بنطاقه (بصمة الوجهات وأنواع البيانات)؛
        أي وجهة جديدة أو تفعيل لقطات يعيد السؤال. مزوّد المستخدم
        يُسأل كل مهمة. الرفض يعطّل المسارات السحابية لهذه المهمة.
        """
        # D-273: ترجمة مطلوبة بلا خدمة متاحة تُحذَّر قبل البدء،
        # لا تُكتشف بعد اكتمال المعالجة 100% بلا ملف مترجم.
        from ai.translation_provider import (
            resolve_translation_service,
            translation_requested,
        )

        if translation_requested(self.config):
            service = resolve_translation_service(self.config)
            if not service.available:
                answer = arabic_question(
                    self, "ترجمة ملفات الترجمة غير مهيّأة",
                    service.unavailable_reason_ar
                    + "\n\nهل تتابع المعالجة الآن بلا ترجمة؟ "
                    "اختر «لا» لإلغاء البدء وإصلاح الإعداد أولًا.")
                if not answer:
                    self.append_log(
                        "لم تبدأ المعالجة: ترجمة ملفات الترجمة مطلوبة "
                        "وخدمتها غير مهيّأة.")
                    return False
                self.config.document.translate_to = []
                combo = getattr(self, "translation_combo", None)
                if combo is not None:
                    combo.setCurrentIndex(0)
                self.append_log(
                    "ستتم المعالجة بلا ترجمة ملفات الترجمة — خدمتها "
                    "غير مهيّأة على هذا الجهاز.")
        # D-308: محلي غير مشغّل وبطاقات مطلوبة يُحذَّر قبل البدء لا
        # يُكتشف صفر بطاقات بعد الاكتمال. المتابعة تولّد بطاقات
        # استخراجية من التفريغ نفسه؛ «لا» تلغي البدء لإصلاح الإعداد.
        if self._local_study_unavailable():
            answer = arabic_question(
                self, "النموذج المحلي غير متاح",
                "بطاقات المراجعة والحزمة التعليمية مضبوطة على نموذج "
                "محلي غير مشغّل أو غير مثبّت على هذا الجهاز.\n\n"
                "إن تابعت الآن ستُولَّد بطاقات استخراجية من نصّ "
                "التفريغ نفسه بلا نموذج، بجودة أقل من بطاقات النموذج. "
                "اختر «لا» لإلغاء البدء وتشغيل النموذج المحلي أو "
                "اختيار مزوّد آخر أولًا.\n\nهل تتابع الآن؟")
            if not answer:
                self.append_log(
                    "لم تبدأ المعالجة: النموذج المحلي لبطاقات المراجعة "
                    "غير متاح.")
                return False
            self.append_log(
                "ستُولَّد بطاقات المراجعة استخراجيًا من التفريغ — "
                "النموذج المحلي غير متاح على هذا الجهاز.")
        from utils.egress_notice import (
            cloud_egress_labels,
            describe_egress,
            egress_fingerprint,
        )
        labels = cloud_egress_labels(self.config)
        if not any(labels.values()):
            return True
        managed_only = all(
            v in (None, "معين المُدار") for v in labels.values())
        fingerprint = egress_fingerprint(self.config, labels)
        if managed_only:
            from PyQt6.QtCore import QSettings
            remembered = QSettings("VideoToArabicWord", "app").value(
                "managed_consent_scope", "", type=str)
            if remembered == fingerprint:
                return True
        answer = arabic_question(
            self, "تأكيد الإرسال إلى خدمة خارجية",
            describe_egress(self.config, labels["rewrite"],
                            labels["study"], labels["translation"]))
        if answer:
            if managed_only:
                from PyQt6.QtCore import QSettings
                QSettings("VideoToArabicWord", "app").setValue(
                    "managed_consent_scope", fingerprint)
            return True
        if labels["rewrite"]:
            self.config.rewrite.enabled = False
            self.rewrite_check.setChecked(False)
        if labels["study"]:
            self.config.study.enabled = False
        if labels["translation"]:
            self.config.document.translate_to = []
        self.append_log(
            "رُفض الإرسال الخارجي — عُطّلت المسارات السحابية لهذه "
            "المهمة والمتابعة محليًا.")
        return True

    def _managed_selected(self) -> bool:
        """هل مسار مُدار سيُستعمل فعلًا (صياغة/حزمة/ترجمة D-273)؟"""
        if bool(
                (self.rewrite_check.isChecked()
                 and self.provider_combo.currentData() == "maeen_managed")
                or (getattr(self, "study_check", None) is not None
                    and self.study_check.isChecked()
                    and self.study_provider.currentData()
                    == "maeen_managed")):
            return True
        # ترجمة وحدها قد تستهلك رصيد الباقة؛ حارس الرصيد وتقرير
        # الاستهلاك يجب أن يرياها وإلا بدأت ثم رفضها الخادم.
        try:
            from ai.translation_provider import (
                resolve_translation_service,
                translation_requested,
            )

            return bool(
                translation_requested(self.config)
                and resolve_translation_service(self.config).source
                == "managed")
        except Exception:                              # noqa: BLE001
            return False

    def _job_media_minutes(self):
        """دقائق وسائط المهمة (بالمقطع المحدد) أو ``None`` إن تعذّر."""
        try:
            full = self._source_duration_seconds()
            clip = self._current_clip()
            if clip is None:
                return full / 60.0
            end = clip.end_seconds if clip.end_seconds is not None else full
            return max(0.0, min(end, full) - clip.start_seconds) / 60.0
        except Exception:                              # noqa: BLE001
            return None

    # ------------------------------------------------------------------
    def start(self) -> None:
        if self.thread is not None:
            # D-243/Q22: مهمة ثانية لا تبدأ فوق خيط سابق لم ينتهِ
            # تنظيفه. المرجع يُمسح في _pipeline_thread_finished وحده؛
            # الكتابة فوقه هنا كانت تُسقط عاملًا/خيطًا لم يُحذف بعد
            # فينهار البرنامج أصليًّا ويضيع اختيار الملف.
            self.status_label.setText(
                "جارٍ إنهاء المهمة السابقة — انتظر لحظة ثم اضغط "
                "«ابدأ المعالجة» على الملف نفسه.")
            self.append_log(
                "لم تبدأ مهمة جديدة: خيط المهمة السابقة لم ينتهِ بعد. "
                "اختيار الملف محفوظ.")
            return
        if self._night_running():
            # D-251: لا مهمة يدوية فوق دفعة ليلية جارية.
            self.status_label.setText(
                "الدفعات الليلية تعمل الآن — انتظر انتهاءها أو "
                "ألغها ثم ابدأ مهمتك.")
            self.append_log(
                "لم تبدأ المهمة: الدفعة الليلية جارية. اختيار "
                "الملف محفوظ.")
            return
        self._shutdown_complete = False
        self._shutting_down = False
        if self.video_path is None:
            return
        # D-271 دفاع ثانٍ: الملف قد يتغيّر بعد اختياره (يُفرَّغ أو
        # يُستبدل) — إعادة التحقق قبل أي خيط/فك ترميز، والاختيار
        # يبقى كما هو عند الرفض فلا يضيع ولا ينهار البرنامج.
        from core.batch import probe_source_content, source_selection_error

        error = source_selection_error(self.video_path, self.audio_only)
        if error is None:
            # D-333/D-334: استُبدل الملف بعد اختياره بمضلل/صفر
            # ثانية؟ كاش المدة بهوية الملف (حجم+وقت تعديل) يثبت
            # أنه المفحوص نفسه فلا إعادة فحص، وغيره يُفحص الآن.
            try:
                stat = self.video_path.stat()
                key = (str(self.video_path), stat.st_size,
                       stat.st_mtime_ns, bool(self.audio_only))
            except OSError:
                key = None
            cached = getattr(self, "_duration_cache", None)
            if key is None or cached is None or cached[0] != key:
                error, _duration = probe_source_content(
                    self.video_path, self.audio_only)
        if error is not None:
            arabic_warning(self, "ملف غير مدعوم", error)
            self.append_log(error)
            self.status_label.setText("جاهز")
            return
        if not self._license_allows_processing():
            return
        from licensing import app_gate
        known = getattr(self, "_credit_minutes", None)
        stale = bool(getattr(self, "_credit_stale", False))
        needed = self._job_media_minutes()
        if self._managed_selected() and (
                app_gate.managed_credit_exhausted(known, stale)
                or app_gate.managed_credit_insufficient(known, needed, stale)):
            # D-214 fail-closed: رصيد غير مقروء/آخر معروف قديم يمنع
            # البدء صفر خصم، وتُطلب قراءة حديثة فورًا لإعادة المحاولة.
            if app_gate.managed_credit_unknown(known, stale):
                fetch = getattr(self, "_fetch_credit", None)
                if fetch is not None:
                    fetch()
                arabic_warning(
                    self, "تعذّرت قراءة رصيد الدقائق",
                    "تعذّرت قراءة حديثة لرصيد دقائق المعالجة بالذكاء "
                    "الاصطناعي، فلن تبدأ المهمة المُدارة حتى تنجح "
                    "القراءة — بلا أي خصم. تحقّق من الإنترنت وأعد "
                    "المحاولة بعد لحظات، أو اختر المعالجة "
                    "المحلية/بمفتاحك إن كانت باقتك تسمح.")
                return
            detail = ""
            if known is not None and needed:
                detail = (f" المتبقي {float(known):.0f} دقيقة والمهمة "
                          f"نحو {needed:.0f} دقيقة.")
            arabic_warning(
                self, "رصيد الدقائق لا يكفي",
                "رصيد دقائق المعالجة بالذكاء الاصطناعي في باقتك لا "
                f"يكفي هذه المهمة، فلن تبدأ ثم تنقطع في المنتصف.{detail} "
                "قصّر المقطع أو انتظر تجدد الدقائق، "
                "أو اختر المعالجة المحلية/بمفتاحك إن كانت باقتك تسمح.")
            return
        model_name = self.model_combo.currentData()
        allow_download = False

        # روابط لقطة مخبأ مكسورة وبياناتها في blobs تُصلح محليًا قبل
        # سؤال التنزيل: بلا هذا يُطلب تنزيل نموذج منزَّل أصلًا ثم يفشل
        # بـ Unable to open file 'model.bin' (المالك، 24 ديسمبر 2026).
        repair = getattr(self.model_manager, "repair_broken_links", None)
        if repair is not None:
            repair(model_name)

        if not self.model_manager.is_available(model_name):
            spec = self.model_manager.spec(model_name)
            answer = arabic_question(
                self, "تنزيل النموذج",
                f"النموذج «{spec.label_ar}» غير مثبّت.\n\n"
                f"الحجم: ~{spec.approx_size_gb:.1f} جيجابايت\n"
                f"المسار: {self.model_manager.cache_root}\n\n"
                "يُنزَّل من HuggingFace مرة واحدة ويعمل التفريغ بعدها "
                "على جهازك. اتصالات أخرى (ترخيص وتحديث ومعالجة "
                "سحابية اختيارية) مذكورة في سياسة الخصوصية."
                "\n\nهل تسمح بالتنزيل الآن؟", default_yes=True)
            if not answer:
                self.append_log("أُلغي التنزيل — لا يمكن المتابعة بلا نموذج.")
                return
            # نافذة التنزيل نفسها (تقدّم وإلغاء يستأنف) بدل التنزيل داخل
            # المهمّة؛ ويبقى الإذن احتياطًا إن نقص ملفّ بعد اكتماله.
            from ui.model_download import ModelDownloadDialog
            dialog = ModelDownloadDialog(self.model_manager, model_name, self)
            dialog.exec()
            self._refresh_model_items()
            if not dialog.succeeded:
                self.append_log("لم يكتمل تنزيل النموذج — لا يمكن المتابعة بلا نموذج.")
                return
            allow_download = True

        # 1.28.0: نموذج تمييز المتحدّثين (47MB) يُسأل عنه هنا كنموذج التفريغ.
        # بلا هذا لا يُنزَّل أبدًا لمن نموذج تفريغه مثبّت (الإذن أعلاه وحده).
        if self.config.speakers.enabled and not allow_download:
            from audio import diarization
            if diarization.engine_installed() and not diarization.models_present():
                answer = arabic_question(
                    self, "تنزيل نموذج تمييز المتحدّثين",
                    "تمييز المتحدّثين يحتاج نموذجًا صغيرًا غير مثبّت.\n\n"
                    f"الحجم: ~{diarization.download_megabytes():.0f} ميغابايت\n"
                    f"المسار: {diarization.models_dir()}\n\n"
                    "يُنزَّل مرّة واحدة من GitHub (مشروع sherpa-onnx)، "
                    "ثم يعمل على جهازك ولا يُرسل الصوت إلى أي جهة."
                    "\n\nهل تسمح بالتنزيل الآن؟", default_yes=True)
                if answer:
                    allow_download = True
                else:
                    self.append_log("تمييز المتحدّثين: لم يُسمح بالتنزيل — "
                                    "سيخرج المستند بلا أسماء.")

        self.config.whisper.model_size = model_name
        self.config.rewrite.enabled = self.rewrite_check.isChecked()
        self.config.rewrite.provider = self.provider_combo.currentData()
        self.config.rewrite.api_key = self.api_key_input.text().strip()

        if self.config.rewrite.enabled:
            from ai.providers import provider_from_settings
            provider = provider_from_settings(self.config.rewrite)
            if not provider.is_available():
                arabic_warning(
                    self, "مزوّد غير مهيّأ",
                    f"«{provider.info.label_ar}» غير جاهز.\n\n"
                    "ألصق مفتاح الوصول في حقل «مفتاح الوصول» أعلاه، "
                    "ثم اضغط «اختبار وحفظ».\n\n"
                    "ستتم المعالجة الآن بالنص الخام دون إعادة صياغة.")
        try:
            clip = self._current_clip()
        except ValueError as exc:
            arabic_warning(self, "نطاق غير صالح", str(exc))
            return

        if not self._confirm_egress():
            return
        self.mark_job_credit_start()
        self.cancel_token = CancellationToken()
        pipeline = VideoToDocPipeline(
            self.config.application.output_dir, self.config)

        self.thread = QThread(self)
        self.worker = PipelineWorker(
            pipeline, self.video_path, self.cancel_token, allow_download,
            allow_audio_only=self.audio_only, clip=clip,
            transcript_only=self.transcript_only_check.isChecked())
        self.worker.moveToThread(self.thread)

        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.on_progress)
        self._job_warnings: list[str] = []
        self.worker.warned.connect(self.on_warned)
        self.worker.masking_review_requested.connect(
            self.on_masking_review_requested)
        self.worker.completed.connect(self.on_completed)
        self.worker.failed.connect(self.on_failed)
        self.worker.cancelled.connect(self.on_cancelled)
        self.worker.finished.connect(self.thread.quit)
        pipeline_thread, pipeline_worker = self.thread, self.worker
        self.thread.finished.connect(
            lambda t=pipeline_thread, w=pipeline_worker:
            self._pipeline_thread_finished(t, w))

        self._set_running(True)
        self.append_log("بدأت المعالجة…")
        if self.estimate_label.text():
            self.append_log(self.estimate_label.text())
            # أثناء العمل يحسب الشريط المتبقّي من السرعة الفعلية؛ رقمان
            # بلا وسم بدَوَا متناقضَين (1.19.4). يعود التقدير عند الانتهاء.
            self.estimate_label.setText(
                f"التقدير قبل البدء: {self.estimate_label.text()}")
        self.append_log("يمكنك الإيقاف المؤقت أو الإلغاء في أي وقت — "
                        "المراحل المكتملة تُحفظ وتُستأنف لاحقًا.")
        self.thread.start()


    def _pipeline_thread_finished(self, thread, worker) -> None:
        """تنظيف ما بعد المهمة — بعد انتهاء الخيط فعلًا لا قبله.

        كان ``worker.deleteLater`` مربوطًا بإشارة انتهاء العامل وسباقًا
        مع ``thread.quit``، ومرجعا الخيط/العامل يبقيان مشيرين إلى
        محذوفَين حتى تكتب المهمة التالية فوقهما (D-243 انهيار البدء
        الثاني) أو تُدمَّر النافذة فوقهما (D-254 انهيار الإغلاق).
        هنا وحده تُمسح المراجع وتعود الأزرار، فلا بدء ثانٍ قبلها.
        """
        if self.thread is thread:
            self.thread = None
        if self.worker is worker:
            self.worker = None
        worker.deleteLater()
        thread.deleteLater()
        self._reset_buttons()

    def _set_running(self, running: bool) -> None:
        # الإحصاءات تعرض المهمّة الجارية «قيد المعالجة» لا «لم تكتمل».
        self._processing = running
        if running:
            import time as _time

            self._job_started_monotonic = _time.monotonic()
        if running and hasattr(self, "dashboard"):
            self.dashboard.refresh()
        self.start_button.setEnabled(not running)
        if hasattr(self, "readiness_hint"):
            self.readiness_hint.setText(
                "المعالجة جارية — يمكنك الإيقاف المؤقت أو الإلغاء"
                if running else
                "جاهز: تم اختيار ملف — اضغط «ابدأ المعالجة» للمتابعة"
                if self.video_path is not None
                else "اختر فيديو أو ملفًا صوتيًا أولًا")
        # مفاتيح الخصوصية لا تتغير منتصف مهمة (مراجعة Q22): config
        # مشترك مع خيط المعالجة، وتفعيل التمويه بعد اللقطات يوحي
        # بحماية لم تحدث.
        for attr in ("anonymize_check", "withhold_check",
                     "screen_text_check"):
            check = getattr(self, attr, None)
            if check is not None:
                check.setEnabled(not running)
        self.pause_button.setEnabled(running)
        self.cancel_button.setEnabled(running)
        self.pause_button.setVisible(running)
        self.cancel_button.setVisible(running)
        self.progress.setVisible(running or self.progress.value() > 0)
        if running:
            self._refresh_open_button()
            self.rebuild_button.setEnabled(False)
            self.progress.setValue(0)

    def _refresh_open_button(self) -> None:
        """حالة «فتح المستند» الوحيدة: مفعّل لآخر مكتمل فعليًا أو مفسَّر.

        H20 (2026-12-28): كان الزر يُفعَّل داخل الجلسة فقط، فبعد
        إعادة الفتح — أو بدء مهمة جديدة فشلت — بقي معطّلًا بلا أي
        تفسير رغم اكتمالات قديمة. الآن: نتيجة الجلسة الموجودة أولًا،
        وإلا آخر مستند مكتمل في مجلد الحفظ (``latest_completed_document``)،
        وإلا تعطيل بتفسير ظاهر بجانب الزر وتلميح. أثناء المعالجة
        تعطيل مفسَّر أيضًا، ويعود بعده تلقائيًا عبر ``_reset_buttons``.
        """
        if not hasattr(self, "open_button"):
            return
        shortcut = "\n(Ctrl+Shift+O)"
        if getattr(self, "_processing", False):
            reason = ("المعالجة جارية — يُفتح آخر مستند مكتمل "
                      "بعد انتهائها.")
            self.open_button.setEnabled(False)
            self.open_button.setToolTip(reason + shortcut)
            self.open_hint_label.setText(
                "المعالجة جارية — يُفتح بعد انتهائها.")
            return
        # مستند سقط لبديل أقدم عند غيابه ثم عاد لمكانه يستعيد الزر؛
        # أي نتيجة جلسة أحدث من الخارج تلغي هذا التتبّع.
        missing, fallback_used = getattr(
            self, "_open_missing_result", (None, None))
        if missing is not None:
            if self.result_path not in (missing, fallback_used):
                self._open_missing_result = (None, None)
            elif (missing.is_file() and missing.stat().st_size > 0):
                self.result_path = missing
                self._open_missing_result = (None, None)
        result = self.result_path
        if result is not None and (not result.exists()
                                   or (result.is_file()
                                       and result.stat().st_size <= 0)):
            # حُذف/نُقل بعد اكتماله: بديل أقدم صالح أو تفسير صريح.
            from core.job_registry import latest_completed_document

            fallback = latest_completed_document(
                self.config.application.output_dir)
            if fallback is None:
                # يُبقى المسار: إن عاد الملف لمكانه (قرص شبكة/نقل
                # مؤقت) يعاد التفعيل عند التحديث التالي بلا فقد.
                reason = (f"المستند الأخير «{result.name}» لم يعد "
                          "موجودًا في مكانه، ولا مستند مكتمل آخر في "
                          "مجلد الحفظ — عالج ملفًا أو افتح «المهام "
                          "السابقة».")
                self.open_button.setEnabled(False)
                self.open_button.setToolTip(reason + shortcut)
                self.open_hint_label.setText(
                    f"المستند الأخير «{result.name}» لم يعد موجودًا.")
                return
            self._open_missing_result = (result, fallback)
            self.result_path = result = fallback
        if result is None:
            from core.job_registry import latest_completed_document

            result = latest_completed_document(
                self.config.application.output_dir)
            self.result_path = result
        if result is None:
            reason = ("لا مستند مكتمل بعد في مجلد الحفظ — عالج "
                      "ملفًا أولًا، أو غيّر مجلد الحفظ إن كانت "
                      "مستنداتك في مكان آخر.")
            self.open_button.setEnabled(False)
            self.open_button.setToolTip(reason + shortcut)
            self.open_hint_label.setText(
                "لا مستند مكتمل بعد — عالج ملفًا أولًا.")
            return
        label = (f"آخر مستند مكتمل: {result.name}"
                 if result.is_file() else f"مجلد المخرجات: {result}")
        self.open_button.setEnabled(True)
        self.open_button.setToolTip(f"يفتح: {result}" + shortcut)
        self.open_hint_label.setText(label)

    def _reset_buttons(self) -> None:
        self._set_running(False)
        self._refresh_open_button()
        self._refresh_estimate()
        self.start_button.setEnabled(self.video_path is not None)
        self.pause_button.setText("إيقاف مؤقت")
        self.pause_button.setAccessibleName("إيقاف مؤقت")
        self._refresh_rebuild_button()

    def toggle_pause(self) -> None:
        if self.cancel_token is None:
            return
        if self.cancel_token.is_paused():
            self.cancel_token.resume()
            self.pause_button.setText("إيقاف مؤقت")
            self.pause_button.setAccessibleName("إيقاف مؤقت")
            self.status_label.setText("استُؤنفت المعالجة…")
            self.append_log("استُؤنفت المعالجة.")
        else:
            self.cancel_token.pause()
            self.pause_button.setText("▶ استئناف")
            # الاسم المنطوق كان يُشتق مرة عند الإقلاع فيبقى «إيقاف
            # مؤقت» أثناء الإيقاف (T-18) — يُزامَن مع النص دائمًا.
            self.pause_button.setAccessibleName("استئناف")
            self.status_label.setText(
                "⏸ موقوف مؤقتًا — التقدم محفوظ، اضغط «استئناف» للمتابعة")
            self.append_log("أُوقفت المعالجة مؤقتًا.")

    def cancel(self) -> None:
        if self.cancel_token is not None:
            self.cancel_token.cancel()
            self.status_label.setText("جارٍ الإلغاء…")

    # ------------------------------------------------------------------
    def on_progress(self, percent: float, message: str) -> None:
        self.progress.setValue(int(percent))
        started = getattr(self, "_job_started_monotonic", None)
        if started is not None:
            import time as _time

            message = f"{message} ({elapsed_label(_time.monotonic() - started)})"
        if self.cancel_token is not None and self.cancel_token.is_paused():
            # لا يمحو تقدّمٌ متأخر حالةَ الإيقاف الظاهرة (كانفا 2026-12-25).
            self.status_label.setText(
                f"⏸ موقوف مؤقتًا عند {int(percent)}٪ — {message}")
        else:
            self.status_label.setText(message)

    def on_masking_review_requested(self, paths: list, summary: dict,
                                    holder: dict) -> None:
        """مراجعة بشرية للقطات المموّهة قبل التصدير (D-404).

        العامل الخلفي منتظر القرار؛ أي تعذر هنا رفض لا تصدير.
        """
        try:
            from ui.masking_review_dialog import confirm_masked_frames

            holder["approved"] = confirm_masked_frames(
                self, [Path(p) for p in paths], summary)
        except Exception:                       # noqa: BLE001
            self.append_log("تعذّر حوار مراجعة التمويه — لم يُصدَّر شيء.")
            holder["approved"] = False
        finally:
            holder["event"].set()

    def on_warned(self, notes: list) -> None:
        self._job_warnings = [str(n).split(": ", 1)[-1] for n in notes]
        for text in self._job_warnings:
            self.append_log(f"⚠ {text}")

    def on_completed(self, path: str) -> None:
        self.result_path = Path(path)
        self.progress.setVisible(True)
        self.progress.setValue(100)
        # D-249: حالة صادقة — «بنجاح» مع تنبيهات جوهرية تكذب على العميل.
        warnings_now = getattr(self, "_job_warnings", [])
        self.status_label.setText(
            "اكتملت المعالجة مع تنبيهات — راجعها قبل الاعتماد."
            if warnings_now else "اكتملت المعالجة بنجاح.")
        self._refresh_open_button()
        self.append_log(f"تم إنشاء المستند: {path}")
        self.report_job_usage()
        self._after_job()
        self._refresh_upgrade_banner(after_job=True)
        warnings = getattr(self, "_job_warnings", [])
        # حوار غير modal عمدًا (T-36، v1.30.27): الحوار modal السابق
        # كان يُفتح داخل on_completed قبل معالجة finished، فتدخل
        # إعادة ضبط الأزرار والتقدير (ffprobe متزامن) حلقته المتداخلة
        # وتبقى الواجهة كلها أسيرة الحوار؛ علّقت واجهة حقيقية بعد
        # اكتمال ملف صوتي قصير بلا كلام وبقيت >338 ثانية لا تستجيب.
        # النتيجة معروضة أصلًا في شريط الحالة والسجل وزر الفتح، فلا
        # حاجة لحبس الواجهة خلف إقرار. مرجع قوي حتى الإغلاق.
        if warnings:
            box = QMessageBox(
                QMessageBox.Icon.Warning, "اكتملت المعالجة — مع تنبيه",
                f"تم إنشاء المستند:\n{path}\n\n"
                "تنبيهات:\n• " + "\n• ".join(warnings), parent=self)
        else:
            box = QMessageBox(
                QMessageBox.Icon.Information, "اكتملت المعالجة",
                f"تم إنشاء المستند:\n{path}", parent=self)
        # زر عربي صريح: بلا addButton يعرض Qt زر OK بلغة النظام (D-313).
        box.addButton("حسنًا", QMessageBox.ButtonRole.AcceptRole)
        # D-289: بطاقات بجانب المستند؟ زر واحد يفتحها في Anki،
        # وإن غاب Anki يعرض تثبيته الرسمي بموافقة صريحة — العميل
        # لا يُقال له «ثبّت بنفسك».
        cards = Path(path).with_suffix("").with_suffix(".flashcards.csv")
        if not cards.is_file():
            sibs = list(Path(path).parent.glob("*.flashcards.csv"))
            cards = sibs[0] if sibs else cards
        if cards.is_file():
            anki_btn = box.addButton(
                "افتح البطاقات في Anki",
                QMessageBox.ButtonRole.ActionRole)
            def _open_anki(_checked=False, _cards=cards):
                from ui.anki_dialog import offer_anki
                offer_anki(
                    self, _cards,
                    Path.home() / ".maeen" / "anki-setup",
                    self.status_label.setText)
            anki_btn.clicked.connect(_open_anki)
        box.setModal(False)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._completion_box = box
        box.show()
        box.raise_()
        box.activateWindow()

    def on_failed(self, error: str) -> None:
        # شريط عند 96% بعد فشل مضلل (D-198 حيًّا): الفشل ليس
        # اكتمالًا وشيكًا، فيُصفَّر الشريط ويبقى سبب الفشل وحده.
        self.progress.setValue(0)
        self.status_label.setText("فشلت المعالجة.")
        self.append_log(f"خطأ: {error}")
        self.report_job_usage()
        self._set_log_visible(True)
        self._after_job()
        target = self._topup_target(error)
        if target is None:
            # غير modal كحوار الاكتمال: الخطأ في السجل وشريط الحالة،
            # وحبس الواجهة خلف إقرار لا يضيف شيئًا (T-36).
            box = QMessageBox(QMessageBox.Icon.Critical, "خطأ", error,
                              parent=self)
            box.addButton("حسنًا", QMessageBox.ButtonRole.AcceptRole)
            box.setModal(False)
            box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self._completion_box = box
            box.show()
            box.raise_()
            box.activateWindow()
            return
        label, url = target
        box = QMessageBox(QMessageBox.Icon.Critical, "الرصيد لا يكفي", error,
                          parent=self)
        topup = box.addButton(label, QMessageBox.ButtonRole.AcceptRole)
        box.addButton("إغلاق", QMessageBox.ButtonRole.RejectRole)
        box.setModal(False)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._completion_box = box
        box.buttonClicked.connect(
            lambda clicked, _topup=topup, _url=url:
            self._open_topup(_url) if clicked is _topup else None)
        box.show()
        box.raise_()
        box.activateWindow()

    def _topup_target(self, error: str):
        """زر مراجعة حساب مزوّد العميل وحده عند E5403.

        نفاد دقائق معين المُدارة في البيتا لا يعرض طلب شراء أو شحن؛
        يبقى حوار الخطأ العادي برسالة التجدد/المعالجة المحلية.
        """
        if "[E5403]" in error:
            from ai.providers import billing_url
            url = billing_url(self.config.rewrite)
            return ("مراجعة حساب المزوّد", url) if url else None
        return None

    def _open_topup(self, url: str) -> None:
        if not url:
            return
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(url))
        self.append_log(f"فُتحت صفحة حساب المزوّد: {url}")

    def on_cancelled(self) -> None:
        self.progress.setValue(0)
        self.status_label.setText("أُلغيت المعالجة. يمكن استئنافها لاحقًا.")
        self.append_log("أُلغيت المعالجة — المراحل المكتملة محفوظة.")
        self.report_job_usage()
        self._after_job()


    def _warn_if_config_failed_to_load(self) -> None:
        """إعدادٌ تالف يُعاد إلى الافتراضيات — والمستخدم يستحقّ أن يعرف.

        ``AppConfig.load`` تحتفظ بالسبب في ``load_error`` منذ جولة سابقة،
        وكان **سطر الأوامر وحده** يعرضه (``tools/run_pipeline.py:78``).
        والمعلّم لا يستعمل سطر الأوامر: يفتح البرنامج فيجد نموذجه ومحرّكه
        ومفاتيحه عادت إلى الافتراضي بلا سبب ظاهر، ويظنّ البرنامج نسي.
        """
        message = getattr(self.config, "load_error", "")
        if not message:
            return
        arabic_warning(self, "تعذّرت قراءة الإعدادات", message)

    def _confirm_close_while_running(self) -> bool:
        """هل يؤكّد المستخدم إغلاق النافذة ومهمّة جارية؟

        كان الإغلاق يُلغي بصمت. محاضرة ثلاث ساعات تُفرَّغ في نحو ساعة،
        ونقرةٌ على «×» كانت تُلغيها بلا سؤال. والمراحل المكتملة محفوظة
        فعلًا، فالسؤال يقول ذلك بدل أن يخوّف.
        """
        answer = arabic_question(
            self, "المعالجة ما تزال جارية",
            "هناك معالجة جارية. الإغلاق الآن يوقفها.\n\n"
            "المراحل المكتملة محفوظة، وإعادة التشغيل على الملف نفسه "
            "تُكمل من حيث توقّفت.\n\nهل تريد الإغلاق؟")
        return answer

    def _known_threads(self):
        """كل خيوط QThread ابن النافذة ومهلة إيقاف كلٍّ منها.

        القائمة اليدوية وحدها فاتها خيط لم يُسجَّل فيها (حوار تسجيل/
        دليل ابن النافذة مثلًا) فتُدمَّر النافذة فوقه حيًّا وينهار
        البرنامج أصليًّا عند إغلاق عادي (D-254/D-316). الآن تُجمع
        كل خيوط الأبناء فعليًّا بـ``findChildren`` وتُدمج مع المعروفة
        بلا تكرار؛ خيط محذوف غلافه يُعامل واقفًا لا استثناءً.
        """
        pairs = [
            (self.thread, 10000),
            (getattr(self, "_test_thread", None), 3000),
            (getattr(self, "_terms_thread", None), 3000),
            (getattr(self, "_update_thread", None), 3000),
            (getattr(self, "_credit_thread", None), 16000),
            (getattr(self, "_usage_thread", None), 3000),
            (getattr(self, "_check_thread", None), 3000),
            (getattr(self, "_probe_thread", None), 3000),
            (getattr(self, "_rebuild_thread", None), 10000),
            (getattr(self, "_night_thread", None), 10000),
        ]
        seen = {id(thread) for thread, _ in pairs if thread is not None}
        try:
            children = self.findChildren(QThread)
        except Exception:                              # noqa: BLE001
            children = []
        for child in children:
            if id(child) not in seen:
                seen.add(id(child))
                pairs.append((child, 3000))
        return pairs

    def closeEvent(self, event) -> None:
        """إغلاق نظيف بلا تجميد ولا تدمير فوق خيط حي (Q22/D-254).

        تأكيد، حفظ، إلغاء تعاوني، إخفاء النافذة، وانتظار كل
        الخيوط المعروفة بمؤقّت لا يحجب حلقة الأحداث بسقف 20
        ثانية. إن بقي خيط حيًّا بعد السقف لا يُفرض الإغلاق:
        تعود النافذة ظاهرة ويُقال للمستخدم أن يغلق مرة أخرى،
        فلا تُدمَّر النافذة فوق خيط حي فينهار البرنامج أصليًّا.
        """
        if getattr(self, "_shutdown_complete", False):
            event.accept()
            return
        if getattr(self, "_shutting_down", False):
            # إغلاق ثانٍ أثناء انتظار الخيوط: المؤقّت الجاري يكمله؛
            # إعادة البدء كانت تصفّر العدّ وتكرّر الإخفاء (D-316).
            event.ignore()
            return
        running = (self._thread_running(getattr(self, "thread", None))
                   or self._night_running())
        if running and not self._confirm_close_while_running():
            event.ignore()
            return
        self._save_config()
        for timer_name in ("_update_timer", "_night_timer"):
            timer = getattr(self, timer_name, None)
            if timer is not None:
                timer.stop()
        threads = [t for t, _timeout in self._known_threads()
                   if self._thread_running(t)]
        if not threads:
            self._pending_update_install = None
            self._release_shared_model()
            event.accept()
            return
        event.ignore()
        self._shutting_down = True
        if running and self.cancel_token is not None:
            self.cancel_token.cancel()
        for thread in threads:
            try:
                thread.quit()
            except RuntimeError:
                pass          # حُذف غلافه بين الجمع والطلب: واقف
        self._shutdown_threads = threads
        self._shutdown_ticks = 0
        self.status_label.setText(
            "جارٍ إنهاء العمل الخلفي قبل الإغلاق — عملك محفوظ.")
        self.hide()
        QTimer.singleShot(200, self._poll_shutdown)

    def _release_shared_model(self) -> None:
        """تحرير نموذج التفريغ المشترك صراحة بعد وقوف كل خيط."""
        try:
            from audio.transcriber import TranscriptionEngine

            TranscriptionEngine.release_shared_model()
        except Exception:                              # noqa: BLE001
            pass

    def _poll_shutdown(self) -> None:
        if not getattr(self, "_shutting_down", False):
            # مؤقّت متأخر بعد إجهاض الإغلاق: لا يُعيد إظهار نافذة أُغلقت.
            return
        self._shutdown_ticks += 1
        # خيط أنهى وحُذف بـdeleteLater أثناء الانتظار: isRunning على
        # غلاف محذوف ترمي RuntimeError داخل مؤقّت فينهار الإغلاق
        # العادي نفسه (D-316) — المحذوف واقف بالتعريف.
        alive = [t for t in self._shutdown_threads
                 if self._thread_running(t)]
        if alive and self._shutdown_ticks < 100:  # 20 ثانية بسقف
            QTimer.singleShot(200, self._poll_shutdown)
            return
        if alive:
            # D-254: لا إغلاق قسري فوق خيط حي مهما طال الانتظار.
            self._shutting_down = False
            self.show()
            self.status_label.setText(
                "لم يُغلق «معين» بعد — عمل خلفي ما زال يُنهي نفسه. "
                "انتظر لحظات ثم أغلق مرة أخرى؛ عملك محفوظ.")
            self.append_log(
                "أُجّل الإغلاق: خيط خلفي لم يقف في مهلته، "
                "فلم تُدمَّر النافذة فوقه.")
            return
        self._release_shared_model()
        self._shutdown_complete = True
        self.close()

    def _offer_recovery(self) -> None:
        """يعرض استئناف أحدث مهمة توقفت قبل اكتمالها (Q22/T-44).

        وعد حوار الإغلاق «إعادة التشغيل تُكمل من حيث توقفت» كان
        بلا أي مطالبة عند إعادة الفتح. الاستئناف نفسه مبني: إعادة
        اختيار المصدر ونطاق المقطع والبدء يكملان من المراحل
        المحفوظة. «تجاهل» يُسجَّل و«لاحقًا» يؤجل يومًا، فلا تتكرر
        المطالبة لنفس المهمة كل فتح، ولا تحجب مهمة متجاهلة أقدم منها.
        """
        import json
        import time

        if getattr(self, "_shutting_down", False):
            return
        if not self.isVisible():
            # نافذة لم تُعرض بعد (أو اختبار يبنيها مخفية): مطالبة
            # حوارية هنا تحجب بلا مستخدم يراها.
            return
        if self._thread_running(getattr(self, "thread", None)):
            return
        try:
            from core.job_registry import list_jobs

            jobs = [j for j in list_jobs(self.config.application.output_dir)
                    if j.can_resume and j.status in (
                        "running", "cancel_requested", "paused",
                        "recoverable", "cancelled", "failed")]
        except Exception:  # noqa: BLE001 — الاسترداد لا يعطّل الفتح
            return
        if not jobs:
            return
        dismissed_path = self.config_path.parent / "recovery_dismissed.json"
        try:
            raw = json.loads(dismissed_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            raw = []
        dismissed: list[str] = []
        later_map: dict[str, float] = {}
        if isinstance(raw, list):
            dismissed = [str(x) for x in raw]
        elif isinstance(raw, dict):
            dismissed = [x for x in raw.get("dismissed", [])
                         if isinstance(x, str)]
            raw_later = raw.get("later")
            if isinstance(raw_later, dict):
                for k, v in raw_later.items():
                    try:
                        later_map[str(k)] = float(v)
                    except (TypeError, ValueError):
                        continue
        now = time.time()
        job = key = None
        for candidate in jobs:
            stamp = (candidate.updated_at.isoformat()
                     if candidate.updated_at else "")
            candidate_key = f"{candidate.job_dir.name}|{stamp}"
            if candidate_key in dismissed:
                continue
            try:
                if later_map.get(candidate_key, 0.0) > now:
                    continue
            except (TypeError, ValueError):
                pass
            job, key = candidate, candidate_key
            break
        if job is None:
            return
        box = QMessageBox(self)
        box.setWindowTitle("مهمة لم تكتمل")
        box.setText(
            f"«{job.name}» توقفت قبل اكتمالها "
            f"({job.status_label}، {job.progress:.0f}٪).")
        box.setInformativeText(
            "المراحل المكتملة محفوظة. الاستئناف الآن يكمل من حيث "
            "توقفت على الملف نفسه وبنطاقه نفسه.")
        resume = box.addButton("استئناف الآن",
                               QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton("لاحقًا", QMessageBox.ButtonRole.RejectRole)
        ignore = box.addButton("تجاهل",
                               QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(resume)
        box.exec()
        clicked = box.clickedButton()
        if clicked is resume:
            self._resume_job(job)
            return
        if clicked is ignore and key is not None:
            dismissed.append(key)
        elif clicked is later and key is not None:
            later_map[key] = now + 24 * 3600
        else:
            return
        try:
            dismissed_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = dismissed_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"dismissed": dismissed,
                                       "later": later_map},
                                      ensure_ascii=False),
                           encoding="utf-8")
            tmp.replace(dismissed_path)
        except OSError:
            pass
