"""لوحة إعادة الصياغة والحزمة التعليمية ومفتاح المزوّد — منقولة من ``ui/main_window.py``.

مزيج يرثه ``MainWindow``؛ لا تغيير في السلوك.
"""
from __future__ import annotations

from typing import Any

from PyQt6.QtCore import Qt, QThread
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSizePolicy,
    QWidget,
)

from ui.dialogs import (
    arabic_critical,
    arabic_information,
    arabic_question,
    arabic_warning,
)
from ui.worker import (
    BalanceWorker,
    ManagedCheckWorker,
    ProviderTestWorker,
    UsageWorker,
)

#: دقائق أقل من هذا تُنبّه المستخدم أن الرصيد يوشك على النفاد.
LOW_CREDIT_MINUTES = 5  # المجانية سقفها 30 فلا تحذير دائم


def format_usage_rows(info: dict) -> str:
    """نصّ سجل الاستهلاك للعرض: الرصيد ثم آخر العمليات (الأحدث أولًا).

    قيمة شاذة (سالبة/NaN/ناقصة) تُعرض «غير معروف» ولا تنهار ولا
    تصير صفرًا؛ عملية بدقائق شاذة تُستبعد من المجموع وتُوسم.
    """
    from datetime import datetime

    from licensing.client import format_credit_minutes, valid_credit_minutes

    info = info if isinstance(info, dict) else {}
    lines = [f"الرصيد المتبقي: "
             f"{format_credit_minutes(info.get('credit_minutes'))} دقيقة"]
    reset = info.get("reset_date")
    if isinstance(reset, (int, float)) and not isinstance(reset, bool) \
            and reset > 0:
        lines.append("يتجدد رصيد الخطة المجانية في: " + datetime.fromtimestamp(
            int(reset)).strftime("%Y-%m-%d"))
    calls = [c for c in (info.get("calls") or []) if isinstance(c, dict)]
    valid = [valid_credit_minutes(c.get("minutes")) for c in calls]
    total = sum(v for v in valid if v is not None)
    lines.append(f"عدد العمليات المسجّلة: {len(calls)} · "
                 f"مجموعها: {total:.2f} دقيقة\n")
    for call, minutes in reversed(list(zip(calls, valid))[-60:]):
        at = call.get("at")
        stamp = datetime.fromtimestamp(
            int(at) if isinstance(at, (int, float))
            and not isinstance(at, bool) and at > 0 else 0).strftime(
            "%Y-%m-%d %H:%M")
        shown = f"{minutes:.2f}" if minutes is not None else "غير معروف"
        lines.append(f"{stamp}   {shown} دقيقة")
    return "\n".join(lines)


class RewritePanelMixin:
    # يملكها الصنف المضيف؛ تُعلَن هنا لفحص الأنواع (تعليقات أنواع بلا قيم، لا أثر لها وقت التشغيل).
    _save_config: Any
    api_key_input: Any
    append_log: Any
    check_button: Any
    config: Any
    config_path: Any
    key_row: Any
    provider_combo: Any
    provider_row: Any
    rewrite_check: Any
    rewrite_note: Any
    test_button: Any
    workspace_input: Any
    workspace_row: Any
    _test_worker: Any

    # ------------------------------------------------------------------
    # 1.21.0: مزوّدٌ بمفتاح الجهة — كل شيء من الواجهة، لا من ملف الإعداد.
    _PROFILE_FIELDS = ("api_key", "model", "base_url", "preset", "api_version",
                       "model_supports_images",
                       "model_supports_images_confirmed", "workspace_id")

    def _build_compat_box(self, layout) -> None:
        from PyQt6.QtWidgets import QFormLayout

        from ai.providers import COMPAT_PRESETS, guess_preset

        rewrite = self.config.rewrite
        if rewrite.provider == "openai_compatible" and not rewrite.preset:
            rewrite.preset = guess_preset(rewrite.base_url)

        self.compat_box = QWidget()
        form = QFormLayout(self.compat_box)
        form.setContentsMargins(0, 0, 0, 0)

        self.preset_combo = QComboBox()
        self.preset_combo.setMinimumContentsLength(16)
        self.preset_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for preset in COMPAT_PRESETS:
            self.preset_combo.addItem(preset.label, preset.key)
        index = self.preset_combo.findData(rewrite.preset or "openai")
        self.preset_combo.setCurrentIndex(max(0, index))
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        self.preset_label = QLabel("المزوّد:")
        form.addRow(self.preset_label, self.preset_combo)

        self.base_url_input = QLineEdit(rewrite.base_url)
        self.base_url_input.textChanged.connect(
            lambda t: self._set_rewrite_field("base_url", t.strip()))
        self.base_url_label = QLabel("عنوان الخادم:")
        form.addRow(self.base_url_label, self.base_url_input)

        self.model_input = QLineEdit(rewrite.model)
        self.model_input.textChanged.connect(
            lambda t: self._set_rewrite_field("model", t.strip()))
        self.model_label = QLabel("النموذج:")
        form.addRow(self.model_label, self.model_input)

        self.api_version_input = QLineEdit(rewrite.api_version)
        self.api_version_input.setPlaceholderText("2024-10-21  (اتركه فارغًا للافتراضي)")
        self.api_version_input.textChanged.connect(
            lambda t: self._set_rewrite_field("api_version", t.strip()))
        self.api_version_label = QLabel("إصدار الواجهة:")
        form.addRow(self.api_version_label, self.api_version_input)

        self.model_vision_check = QCheckBox(
            "النموذج يقرأ الصور — معطّل افتراضيًا؛ تفعيله يعني إرسال لقطات الشاشة إلى خادم الجهة")
        # D-336: حالة محفوظة مفعّلة بلا تأكيد صريح تُطفأ عند الوصول.
        if not getattr(rewrite, "model_supports_images_confirmed", False):
            rewrite.model_supports_images = False
            rewrite.model_supports_images_confirmed = False
        self.model_vision_check.setChecked(
            bool(rewrite.model_supports_images
                 and rewrite.model_supports_images_confirmed))
        self.model_vision_check.toggled.connect(self._on_model_vision_toggled)
        form.addRow("", self.model_vision_check)
        layout.addWidget(self.compat_box)
        self._build_anthropic_model_box(layout)

    def _on_model_vision_toggled(self, on: bool) -> None:
        """D-336: التفعيل قرار صريح بعد تحذير اللقطات، لا نقرة عابرة."""
        if getattr(self, "_loading_profile", False):
            return
        rewrite = self.config.rewrite
        if on and not getattr(rewrite, "model_supports_images_confirmed",
                              False):
            confirmed = arabic_question(
                self, "تفعيل قراءة الصور؟",
                "«النموذج يقرأ الصور» معطّل افتراضيًا. تفعيله يعني أن "
                "لقطات الشاشة قد تُرسل إلى خادم الجهة الذي ضبطتَه "
                "ليقرأها النموذج، بدل النص فقط.\n\n"
                "لقطات الشاشة لا تُرسل إلى خادم سحابي؛ القراءة المرئية "
                "تعمل لخادم الجهة المحلي على جهازك وحده، وإلا يُرسل "
                "النص فقط.\n\nهل تؤكّد تفعيل قراءة الصور صراحة؟",
                yes="أؤكّد التفعيل", no="إبقاؤها معطّلة")
            if not confirmed:
                rewrite.model_supports_images = False
                rewrite.model_supports_images_confirmed = False
                self.model_vision_check.blockSignals(True)
                self.model_vision_check.setChecked(False)
                self.model_vision_check.blockSignals(False)
                self._update_rewrite_note()
                return
            rewrite.model_supports_images_confirmed = True
        rewrite.model_supports_images = bool(on)
        if not on:
            rewrite.model_supports_images_confirmed = False
        self._update_rewrite_note()

    def _build_anthropic_model_box(self, layout) -> None:
        """قائمة «نموذج المعالجة» لمزوّد Anthropic المباشر وحده.

        الافتراضي Sonnet (قيمة فارغة، لا تغيير سلوك) وخيار Haiku
        للاختبار على هذا الجهاز فقط. «معين المُدار» لا يرى القائمة
        ولا يتأثر بها؛ نموذجه قرار خادم.
        """
        from PyQt6.QtWidgets import QFormLayout

        from ai.providers import ANTHROPIC_MODEL_CHOICES

        self.anthropic_model_box = QWidget()
        form = QFormLayout(self.anthropic_model_box)
        form.setContentsMargins(0, 0, 0, 0)
        self.anthropic_model_combo = QComboBox()
        self.anthropic_model_combo.setMaximumWidth(520)
        self.anthropic_model_combo.setMinimumContentsLength(16)
        self.anthropic_model_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for value, label in ANTHROPIC_MODEL_CHOICES:
            self.anthropic_model_combo.addItem(label, value)
        self._sync_anthropic_model_combo()
        self.anthropic_model_combo.currentIndexChanged.connect(
            self._on_anthropic_model_changed)
        form.addRow(QLabel("نموذج المعالجة:"), self.anthropic_model_combo)
        self.anthropic_model_note = QLabel(
            "النموذج الأخف للاختبار والمقارنة فقط على هذا الجهاز. الجودة غير "
            "مثبتة بعد؛ لا يُستخدم لتسليم عميل قبل اجتياز بوابة المقارنة.")
        self.anthropic_model_note.setWordWrap(True)
        form.addRow("", self.anthropic_model_note)
        layout.addWidget(self.anthropic_model_box)

    def _sync_anthropic_model_combo(self) -> None:
        """يعكس rewrite.model على القائمة دون إطلاق حدث تغيير."""
        combo = getattr(self, "anthropic_model_combo", None)
        if combo is None:
            return
        model = (self.config.rewrite.model or "").strip()
        index = combo.findData(model)
        if index < 0:
            # نموذج مخصّص في ملف الإعداد: قيمته تُحفظ ولا يُعرض اسمه (T-56).
            combo.addItem("مخصّص (من ملف الإعداد)", model)
            index = combo.count() - 1
        combo.blockSignals(True)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def _on_anthropic_model_changed(self) -> None:
        value = self.anthropic_model_combo.currentData() or ""
        self._set_rewrite_field("model", value)
        if hasattr(self, "model_input"):
            self.model_input.blockSignals(True)
            self.model_input.setText(value)
            self.model_input.blockSignals(False)

    def _set_rewrite_field(self, name: str, value) -> None:
        if getattr(self, "_loading_profile", False):
            return
        setattr(self.config.rewrite, name, value)
        self._update_rewrite_note()

    def _on_preset_changed(self) -> None:
        from ai.providers import COMPAT_PRESETS, compat_preset

        preset = compat_preset(self.preset_combo.currentData())
        if preset is None:
            return
        self.config.rewrite.preset = preset.key
        if preset.base_url:
            self.base_url_input.setText(preset.base_url)
        elif self.base_url_input.text().strip() in {p.base_url for p in COMPAT_PRESETS}:
            self.base_url_input.clear()          # «مخصّص»: لا يبقى عنوان مزوّدٍ آخر
        self.model_vision_check.setChecked(preset.vision)
        self._sync_compat_box()

    def _sync_compat_box(self) -> None:
        """يُظهر الحقول اللازمة للمزوّد المختار ويضبط تسمياتها وأمثلتها."""
        from ai.providers import (
            CONFIGURABLE_PROVIDERS,
            api_key_placeholder,
            compat_preset,
        )

        name = self.provider_combo.currentData()
        enabled = self.rewrite_check.isChecked()
        self.compat_box.setVisible(enabled and name in CONFIGURABLE_PROVIDERS)
        if hasattr(self, "anthropic_model_box"):
            self.anthropic_model_box.setVisible(
                enabled and name == "anthropic")
            if name == "anthropic":
                self._sync_anthropic_model_combo()
        azure = name == "azure_openai"
        for widget in (self.preset_label, self.preset_combo):
            widget.setVisible(not azure)
        for widget in (self.api_version_label, self.api_version_input):
            widget.setVisible(azure)
        if azure:
            self.base_url_label.setText("عنوان المورد (Endpoint):")
            self.base_url_input.setPlaceholderText("https://اسم-المورد.نطاق-الجهة")
            self.base_url_input.setReadOnly(False)
            self.model_label.setText("اسم النشر (Deployment):")
            self.model_input.setPlaceholderText("الاسم الذي أعطته الجهة للنموذج")
            self.api_key_input.setPlaceholderText(api_key_placeholder(name))
            return
        preset = compat_preset(self.preset_combo.currentData())
        custom = preset is None or not preset.base_url
        self.base_url_label.setText("عنوان الخادم:")
        self.base_url_input.setReadOnly(not custom)
        self.base_url_input.setPlaceholderText(
            "https://خادم-الجهة/v1" if custom else "")
        self.model_label.setText("النموذج:")
        hint = preset.model_hint if preset else ""
        self.model_input.setPlaceholderText(
            f"مثال: {hint}" if hint else "اسم النموذج كما في حساب الجهة")
        key_hint = preset.key_hint if preset else ""
        # بلا شرط: التبديل من مسار الجهة لمسار آخر يعيد النص العام،
        # فلا تبقى بادئة مفتاح الجهة ظاهرة في حقل مفتاح الوصول (T-56).
        self.api_key_input.setPlaceholderText(api_key_placeholder(name, key_hint))

    def _missing_compat_fields(self) -> list:
        from ai.providers import CONFIGURABLE_PROVIDERS

        rewrite = self.config.rewrite
        if rewrite.provider not in CONFIGURABLE_PROVIDERS:
            return []
        azure = rewrite.provider == "azure_openai"
        missing = []
        if not rewrite.base_url.strip():
            missing.append("عنوان المورد" if azure else "عنوان الخادم")
        openai_default = (not azure and "api.openai.com" in (rewrite.base_url or ""))
        if not rewrite.model.strip() and not openai_default:
            missing.append("اسم النشر" if azure else "اسم النموذج")
        if not rewrite.api_key.strip():
            missing.append("مفتاح الوصول")
        return missing

    def _switch_provider_profile(self, old: str, new: str) -> None:
        """يحفظ إعداد المزوّد السابق ويستعيد إعداد الجديد (أو يبدأه نظيفًا).

        الحقول مشتركة بين المزوّدين: بلا هذا كان عنوان Gemini يُرسَل إليه
        طلب Claude، ومفتاح OpenAI يُجرَّب على Anthropic.
        """
        rewrite = self.config.rewrite
        if old:
            # D-336: لا تُحفظ حالة مفعّلة بلا تأكيد صريح في ملف المزوّد.
            if not getattr(rewrite, "model_supports_images_confirmed", False):
                rewrite.model_supports_images = False
            rewrite.saved_profiles[old] = {
                f: getattr(rewrite, f, False) for f in self._PROFILE_FIELDS}
        saved = dict(rewrite.saved_profiles.get(new) or {})
        if not saved.get("model_supports_images_confirmed"):
            saved["model_supports_images"] = False
            saved["model_supports_images_confirmed"] = False
        defaults = type(rewrite)()
        for field in self._PROFILE_FIELDS:
            setattr(rewrite, field, saved.get(field, getattr(defaults, field)))
        if new == "openai_compatible" and not rewrite.preset:
            rewrite.preset = "openai"
            rewrite.base_url = rewrite.base_url or "https://api.openai.com/v1"
        self._loading_profile = True
        try:
            self.api_key_input.setText(rewrite.api_key)
            self.workspace_input.setText(rewrite.workspace_id)
            if hasattr(self, "compat_box"):
                index = self.preset_combo.findData(rewrite.preset or "openai")
                self.preset_combo.blockSignals(True)
                self.preset_combo.setCurrentIndex(max(0, index))
                self.preset_combo.blockSignals(False)
                self.base_url_input.setText(rewrite.base_url)
                self.model_input.setText(rewrite.model)
                self._sync_anthropic_model_combo()
                self.api_version_input.setText(rewrite.api_version)
                self.model_vision_check.setChecked(bool(
                    rewrite.model_supports_images
                    and rewrite.model_supports_images_confirmed))
        finally:
            self._loading_profile = False

    # ------------------------------------------------------------------
    # موافقة الخصوصية للباقة المُدارة: مرّة واحدة قبل أول إرسال. ‏v3:
    # قرار النص-فقط (الصور لا تخرج) غيّر النطاق، فيُسأل من وافق على v2.
    def _managed_consent_given(self) -> bool:
        from PyQt6.QtCore import QSettings

        return QSettings("VideoToArabicWord", "app").value(
            "managed_consent_v3", False, type=bool)

    def ensure_managed_consent(self) -> bool:
        """يعرض ما يُرسَل وما لا يُرسَل ويطلب الموافقة. يعيد False عند الرفض."""
        if (not self.rewrite_check.isChecked()
                or self.provider_combo.currentData() != "maeen_managed"
                or self._managed_consent_given()):
            return True
        from PyQt6.QtCore import QSettings

        box = QMessageBox(self)
        box.setWindowTitle("الباقة المُدارة — الخصوصية")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(
            "للمعالجة بالذكاء الاصطناعي يُرسَل النص فقط إلى خادم «معين» "
            "ثم إلى مزوّد المعالجة:\n"
            "• نصّ التفريغ كاملًا ونصّ الشاشة المقروء محليًا من اللقطات "
            "(OCR) — بعد تنقية الأسرار وإخفاء الأسماء المعروفة وحجب "
            "شاشات الدخول والحساسة.\n\n"
            "لا يُرسَل الفيديو ولا الصوت ولا صور الشاشة أبدًا — الصور "
            "تُقرأ على جهازك ويُرسل نصّها فقط. يسجّل الخادم وقت العملية "
            "وحجمها لخصم الرصيد.\n\n"
            "إن كانت المادة سرّية فاختر النموذج المحلي فلا يغادر "
            "النصّ جهازك.\n\n"
            "سياسة الخصوصية والشروط في صفحتي /privacy و/terms على الخادم "
            "(تصلك من مزوّد الخدمة).")
        agree = box.addButton("أوافق وأتابع", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("إلغاء", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not agree:
            return False
        QSettings("VideoToArabicWord", "app").setValue("managed_consent_v3", True)
        return True

    # ------------------------------------------------------------------
    # استهلاك المهمة الواحدة: الفرق بين الرصيد قبلها وبعدها.
    def mark_job_credit_start(self) -> None:
        self._job_credit_start = getattr(self, "_credit_minutes", None)
        # هل المهمة على المسار المُدار أصلًا؟ الخصم خادمي للمعالجة
        # بالذكاء الاصطناعي المُدارة فقط؛ المحلي/بمفتاح العميل لا
        # يخصم من رصيد الباقة (مصفوفة الباقات: solo صفر دقائق
        # ومحلي كامل، ونفاد الرصيد لا يقفل المحلي) — D-198.
        selected = getattr(self, "_managed_selected", None)
        self._job_was_managed = bool(selected()) if selected else False
        # بداية جديدة تلغي أي تقرير معلّق من مهمة سابقة: لا يُنسب
        # نزول رصيد قديم لهذه المهمة ولا العكس.
        self._job_report_pending = False

    def report_job_usage(self) -> None:
        """بعد كل مهمة: قراءة رصيد جديدة من الخادم وتحديث أعلى النافذة."""
        if not self._managed_allowed():
            return
        self._job_report_pending = (
            getattr(self, "_job_credit_start", None) is not None)
        self._credit_busy = False
        self._fetch_credit()

    def _emit_job_usage(self, minutes: float) -> None:
        start = getattr(self, "_job_credit_start", None)
        if start is None or not getattr(self, "_job_report_pending", False):
            return
        self._job_report_pending = False
        self._job_credit_start = None
        from licensing.client import format_credit_minutes

        used = max(0.0, start - minutes)
        was_managed = getattr(self, "_job_was_managed", False)
        self._job_was_managed = False
        # حقيقة الرصيد تتغلب على العلم (مراجعة D-198 المستقلة):
        # نزول فعلي يُبلَّغ استهلاكًا ولو كان العلم كاذبًا/قديمًا
        # (دفعة خُصمت ثم فشلت، أو مسار تبدّل أثناء المهمة)، فلا
        # يقول السجلّ «لم تُخصم» والرصيد نزل فعلًا.
        if used > 0:
            amount = f"{used:.1f}" if used >= 0.05 else "أقل من 0.1"
            self.append_log(
                f"استهلكت هذه المهمة نحو {amount} دقيقة ذكاء اصطناعي "
                f"من رصيدك (المتبقي {format_credit_minutes(minutes)}).")
            return
        if was_managed:
            # مُدار بلا خصم (بديل بمفتاح العميل/فشل/تراجع للنص
            # الخام): «استهلكت 0.0» إيهام، والصريح أنه لم يُخصم شيء.
            self.append_log(
                "لم يُخصم شيء من رصيد دقائق الذكاء الاصطناعي في هذه "
                f"المهمة (المتبقي {format_credit_minutes(minutes)} دقيقة).")
            return
        # صفر هنا ليس عيب خصم: لا مسار مُدار في هذه المهمة،
        # وقول «استهلكت 0.0» وحده أوهم أن الخصم تعطّل (D-198).
        self.append_log(
            "لم تُخصم دقائق ذكاء اصطناعي من رصيدك في هذه المهمة "
            "(المعالجة المحلية/بمفتاحك لا تخصم من دقائق الباقة؛ "
            f"المتبقي {format_credit_minutes(minutes)} دقيقة).")

    def show_usage_dialog(self) -> None:
        thread = QThread(self)
        worker = UsageWorker()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.succeeded.connect(self._display_usage)
        worker.failed.connect(self._usage_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._usage_thread = thread
        thread.start()

    def check_managed_connection(self) -> None:
        self.check_button.setEnabled(False)
        self.check_button.setText("جارٍ الفحص…")
        thread = QThread(self)
        worker = ManagedCheckWorker()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.line.connect(self._managed_check_line)
        worker.report.connect(self._show_managed_report)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._reset_check_button)
        self._check_thread = thread
        thread.start()

    def _reset_check_button(self) -> None:
        self.check_button.setEnabled(True)
        self.check_button.setText("فحص الاتصال")

    def _managed_check_line(self, text: str) -> None:
        self.append_log("فحص: " + text)          # تظهر الخطوات فور حدوثها

    def _show_managed_report(self, text: str) -> None:
        arabic_information(self, "فحص الباقة المُدارة", text or "لا نتيجة.")

    def _usage_failed(self, message: str) -> None:
        # دالة مرتبطة بالنافذة لا lambda: الـlambda تُنفَّذ في خيط العامل
        # فتُنشأ نافذة خارج خيط الواجهة ولا تظهر شيئًا (رُصد: الزرّ صامت).
        arabic_warning(self, "سجل الاستهلاك",
                            message or "تعذّرت قراءة سجل الاستهلاك.")

    def _display_usage(self, info: dict) -> None:
        arabic_information(self, "سجل الاستهلاك", format_usage_rows(info))

    def _build_study_row(self):
        """تفعيل الحزمة التعليمية واختيار مزوّدها.

        المزوّد الافتراضي محلّي (‏Ollama) عمدًا: ميزةٌ يُفترض أن
        يجرّبها كل معلّم لا يصحّ أن تكون تجربتها مشروطة بمفتاح مدفوع.
        """
        from ai.providers import provider_choices

        row = QHBoxLayout()
        self.study_check = QCheckBox("بطاقات المراجعة والحزمة التعليمية")
        self.study_check.setToolTip(
            "أهداف · مسرد · أسئلة · بطاقات. "
            "يقرأ التفريغ ويكتب أهداف تعلّم وأسئلة تقييم ومسردًا وبطاقات\n"
            "مراجعة. كل عنصر يحمل مرجعه إلى المقطع الذي بُني منه، وما لا\n"
            "يُثبت مصدره يُسقَط.\n\n"
            "النموذج المحلي مجاني ولا يغادر النصّ جهازك.\n"
            "وبلا أي مزوّد تخرج قائمة مصطلحات وحدها — مفيدة للمراجعة\n"
            "ولخانة «مصطلحات المادة».")
        self.study_check.setChecked(self.config.study.enabled)
        self.study_check.stateChanged.connect(self._on_study_toggled)
        row.addWidget(self.study_check)

        row.addWidget(QLabel("المزوّد:"))
        self.study_provider = QComboBox()
        # D-318: كان العرض ثابتًا 14 حرفًا وأطول تسمية نحو 44 حرفًا
        # فانقصّ النص من اليسار عند تكبير 125%/150% رغم فراغ الصف.
        # الحقل يأخذ عرض الصف الحر كله ويمتد مع النافذة، والحد الأدنى
        # وحده لا يفرض أطول اسم على عرض الصف عند النوافذ الضيقة.
        self.study_provider.setMinimumContentsLength(20)
        self.study_provider.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.study_provider.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for key, label in provider_choices(self._managed_allowed()):
            self.study_provider.addItem(label, key)
        index = self.study_provider.findData(self.config.study.provider)
        if index < 0:
            index = max(0, self.study_provider.findData("ollama"))
            self.config.study.provider = self.study_provider.itemData(index)
        self.study_provider.setCurrentIndex(index)
        self._sync_study_provider_tooltip()
        self.study_provider.currentIndexChanged.connect(
            self._sync_study_provider_tooltip)
        self.study_provider.currentIndexChanged.connect(self._on_study_toggled)
        row.addWidget(self.study_provider, 1)

        cloud_locked = self._policy_reason("allow_cloud_ai")
        if cloud_locked:
            # لا يكفي إسقاط الاختيار في الإعداد: مربّعٌ يعرض «Claude API»
            # ويُنتج تشغيلًا محليًّا كذبٌ في الواجهة. تُحذف الخيارات
            # السحابية من القائمة أصلًا ويُعلَن السبب.
            for position in range(self.study_provider.count() - 1, -1, -1):
                if self.study_provider.itemData(position) != "ollama":
                    self.study_provider.removeItem(position)
            note = QLabel("مقفل بسياسة الجهاز")
            note.setToolTip(cloud_locked)
            row.addWidget(note)

        # لا عنصر تمدد بعد القائمة: الفراغ كله لها حتى لا يُقصّ نصها (D-318).
        self._sync_study_provider_tooltip()
        self._refresh_study_row()
        return row

    def _sync_study_provider_tooltip(self) -> None:
        """D-318: النص الكامل متاح تلميحًا حتى لو ضاق عرض الحقل فعلًا."""
        self.study_provider.setToolTip(self.study_provider.currentText())

    def _on_study_toggled(self) -> None:
        if (self.study_check.isChecked()
                and not getattr(self, "_applying_entitlement_locks", False)):
            from licensing import app_gate

            if not app_gate.feature_allowed("flashcards"):
                self._applying_entitlement_locks = True
                try:
                    self.study_check.setChecked(False)
                finally:
                    self._applying_entitlement_locks = False
                show = getattr(self, "_show_upgrade", None)
                if show:
                    show("flashcards")
                return
        self.config.study.enabled = self.study_check.isChecked()
        self.config.study.provider = (
            self.study_provider.currentData() or "ollama")
        self._refresh_study_row()
        self._save_config()

    def _refresh_study_row(self) -> None:
        from licensing import app_gate

        allowed = app_gate.feature_allowed("flashcards")
        self.study_provider.setEnabled(
            allowed and self.study_check.isChecked())
        if not allowed:
            self.study_check.setToolTip(app_gate.upgrade_message("flashcards"))

    def _on_rewrite_toggled(self) -> None:
        enabled = self.rewrite_check.isChecked()
        self.config.rewrite.enabled = enabled
        new_provider = self.provider_combo.currentData()
        if new_provider != self.config.rewrite.provider:
            self._switch_provider_profile(self.config.rewrite.provider, new_provider)
        self.config.rewrite.provider = new_provider
        self.provider_combo.setEnabled(enabled)
        if hasattr(self, "vision_check"):
            self.vision_check.setVisible(enabled)
        self._update_rewrite_note()

    def _on_key_typed(self, text: str) -> None:
        self.config.rewrite.api_key = text.strip()

    def _needs_key(self) -> bool:
        return self.provider_combo.currentData() not in ("ollama", "maeen_managed")

    def test_and_save_key(self) -> None:
        """يختبر المفتاح باستدعاء حقيقي قصير ثم يحفظه.

        فحص وجود المفتاح وحده لا يكفي: مفتاح خاطئ يبدو «جاهزًا» حتى أول
        استدعاء بعد ساعة من التفريغ. الاختبار هنا يكشفه في ثانيتين.
        """
        from ai.providers import provider_from_settings

        self.config.rewrite.api_key = self.api_key_input.text().strip()
        self.config.rewrite.provider = self.provider_combo.currentData()
        self.config.rewrite.workspace_id = self.workspace_input.text().strip()
        provider = provider_from_settings(self.config.rewrite)

        if not provider.is_available():
            missing = self._missing_compat_fields()
            arabic_warning(
                self, "إعداد ناقص",
                ("أكمل: " + "، ".join(missing)) if missing
                else "ألصق المفتاح في الحقل أولًا.")
            return

        # الاختبار على خيط خلفي: نداء الشبكة بمهلة 30 ثانية داخل معالج
        # الزر كان يجمّد الواجهة فعليًا (ADR-001 والمواصفة §15).
        self.test_button.setEnabled(False)
        self.test_button.setText("جارٍ الاختبار…")
        self.append_log("جارٍ اختبار الاتصال بالمزوّد…")

        self._test_thread = QThread(self)
        self._test_worker = ProviderTestWorker(provider)
        self._test_worker.moveToThread(self._test_thread)
        self._test_thread.started.connect(self._test_worker.run)
        self._test_worker.succeeded.connect(self._on_key_test_ok)
        self._test_worker.failed.connect(self._on_key_test_failed)
        self._test_worker.finished.connect(self._test_thread.quit)
        self._test_worker.finished.connect(self._test_worker.deleteLater)
        self._test_thread.finished.connect(self._test_thread.deleteLater)
        self._test_thread.finished.connect(self._reset_test_button)
        self._test_thread.start()

    def _on_key_test_ok(self, reply: str) -> None:
        self._save_config()
        arabic_information(
            self, "نجح الاتصال",
            f"المزوّد يعمل ورد بـ: {reply}\n\n"
            f"حُفظ المفتاح في:\n{self.config_path}")
        self.append_log("تم التحقق من المفتاح وحفظه.")

    def _on_key_test_failed(self, error: str) -> None:
        arabic_critical(self, "فشل الاتصال", error)
        self.append_log(f"فشل اختبار المفتاح: {error}")

    def _reset_test_button(self) -> None:
        self.test_button.setEnabled(True)
        self.test_button.setText("اختبار وحفظ")
        self._update_rewrite_note()

    def _update_rewrite_note(self) -> None:
        """يوضّح أثر الخيار على الخصوصية قبل تفعيله، لا بعده."""
        refresh = getattr(self, "_refresh_privacy_header", None)
        if refresh is not None:
            refresh()
        if not self.rewrite_check.isChecked():
            self.rewrite_note.setText(
                "معطّل — يُكتب نص التفريغ كما هو، ولا تُرسل الصياغة لأي مزوّد.")
            # الإخفاء لا التعطيل: العنصر المعطّل يشغل ارتفاعه كاملًا،
            # وثلاثة صفوف معطّلة تدفع بقية الواجهة خارج الشاشة.
            self.provider_row.setVisible(False)
            self.key_row.setVisible(False)
            self.workspace_row.setVisible(False)
            if hasattr(self, "compat_box"):
                self.compat_box.setVisible(False)
            if hasattr(self, "anthropic_model_box"):
                self.anthropic_model_box.setVisible(False)
            return
        needs_key = self._needs_key()
        if hasattr(self, "compat_box"):
            self._sync_compat_box()
        self.provider_row.setVisible(True)
        self.key_row.setVisible(needs_key)
        self.workspace_row.setVisible(
            needs_key and self.provider_combo.currentData() == "anthropic")
        self.api_key_input.setEnabled(needs_key)
        self.test_button.setEnabled(True)
        name = self.provider_combo.currentData()
        available = False
        try:
            from ai.providers import provider_from_settings
            provider = provider_from_settings(self.config.rewrite)
            available = provider.is_available()
            status = "جاهز ✓" if available else "غير مهيّأ ✗"
            note = provider.info.privacy_note
            hint = ""
            if not available:
                if name == "ollama":
                    hint = "\nثبّت النموذج المحلي على جهازك ثم أعد فتح هذه اللوحة."
                elif name == "maeen_managed":
                    hint = ("\nفعّل كودًا من باقة «مُدار» من نافذة التفعيل، "
                            "ثم أعد فتح هذه اللوحة.")
                else:
                    missing = self._missing_compat_fields()
                    hint = (("\nأكمل: " + "، ".join(missing)) if missing else
                            "\nألصق المفتاح في الحقل أعلاه ثم اضغط «اختبار وحفظ».")
            # T-56: اسم النموذج/المزوّد لا يظهر للعميل؛ الحالة والخصوصية فقط.
            model_line = ""
        except Exception as exc:
            status, note, hint, model_line = f"خطأ: {exc}", "", "", ""
        self._sync_credit(name, available)
        self.rewrite_note.setText(
            f"{status} · {note}{model_line}{hint}{self._credit_line()}\n"
            "النص الخام يُحفظ دائمًا، ويمكن توليد المستند منه لاحقًا.")

    # ------------------------------------------------------------------
    def _auto_pick_managed(self) -> None:
        """يختار «معين المُدار» وحده إن كان الكود المفعّل من باقة مُدار.

        الشرط: لا مفتاح محفوظ، والمزوّد الحالي ليس المُدار ولا المحلي، وثمّة
        كود مفعّل. التحقق بقراءة الرصيد من الخادم (لا تستهلك شيئًا)؛ نجاحها
        يعني أن الكود مُدار فعلًا، وفشلها يترك اختيار المستخدم كما هو.
        """
        try:
            from licensing import app_gate

            if (self.provider_combo.currentData() in ("maeen_managed", "ollama")
                    or self.config.rewrite.api_key.strip()
                    or not app_gate.current_code()
                    or not app_gate.managed_allowed()):
                return
        except Exception:                              # noqa: BLE001
            return
        thread = QThread(self)
        worker = BalanceWorker()
        self._probe_worker = worker  # مرجع قوي حتى ينتهي (انظر _fetch_credit)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.succeeded.connect(self._select_managed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._probe_thread = thread
        thread.start()

    # ------------------------------------------------------------------
    # «معين المُدار» يظهر فقط لكود تفعيل أُصدر من باقة «مُدار».
    @staticmethod
    def _managed_allowed() -> bool:
        try:
            from licensing import app_gate

            return app_gate.managed_allowed()
        except Exception:                              # noqa: BLE001
            return False

    def _sync_managed_choice(self) -> None:
        """يضيف «معين المُدار» أو يزيله بعد تغيّر الترخيص (تفعيل كود جديد)."""
        from ai.providers import PROVIDER_CHOICES

        allowed = self._managed_allowed()
        label = dict(PROVIDER_CHOICES)["maeen_managed"]
        added = False
        for name, fallback, section, on_change in (
                ("provider_combo", "anthropic", "rewrite", "_on_rewrite_toggled"),
                ("study_provider", "ollama", "study", "_on_study_toggled")):
            combo = getattr(self, name, None)
            if combo is None:
                continue
            index = combo.findData("maeen_managed")
            if allowed and index < 0:
                if combo.findData("anthropic") < 0:     # السحابة مقفلة بالسياسة
                    continue
                combo.blockSignals(True)
                combo.insertItem(0, label, "maeen_managed")
                combo.blockSignals(False)
                added = added or name == "provider_combo"
            elif not allowed and index >= 0:
                was_current = combo.currentIndex() == index
                combo.blockSignals(True)
                combo.removeItem(index)
                if was_current:
                    combo.setCurrentIndex(max(0, combo.findData(fallback)))
                combo.blockSignals(False)
                if was_current:
                    getattr(self.config, section).provider = combo.currentData()
                    getattr(self, on_change)()
                    self._save_config()
        if added:                                      # كود مُدار فُعِّل للتوّ
            self._auto_pick_managed()

    def _select_managed(self, _minutes: float, _code: str = "") -> None:
        index = self.provider_combo.findData("maeen_managed")
        if index >= 0 and self.provider_combo.currentIndex() != index:
            self.provider_combo.setCurrentIndex(index)   # يحفظ ويحدّث الواجهة
            self.append_log("كودك من باقة «مُدار»: اختير «معين المُدار» تلقائيًا.")

    # ------------------------------------------------------------------
    # الرصيد المتبقي (باقة «مُدار») — يُقرأ دون استهلاك، خارج خيط الواجهة.
    def _credit_line(self) -> str:
        text = getattr(self, "_credit_text", "")
        return f"\n{text}" if text else ""

    def _sync_credit_tracking(self) -> None:
        """تتبّع الدقائق لباقة لها رصيد (مجانية/مُدارة/تعليمية) أيًّا كان
        المزوّد المختار: كانت الدقائق تختفي من أعلى النافذة ما لم يُختَر
        «معين المُدار» وتُفعَّل إعادة الصياغة."""
        self._sync_credit("maeen_managed", self._managed_allowed())

    def _sync_credit(self, provider_name: str, available: bool) -> None:
        """يبدأ تتبّع الرصيد لباقة مُدارة الرصيد، ويوقفه لغيرها."""
        if not self._managed_allowed():
            self._credit_text = ""
            self._credit_for = None
            self._credit_minutes = None
            self._credit_stale = False
            self._refresh_header_credit()
            return
        if getattr(self, "_credit_timer", None) is None:
            from PyQt6.QtCore import QTimer

            self._credit_timer = QTimer(self)
            self._credit_timer.setInterval(4000)
            self._credit_timer.timeout.connect(self._credit_tick)
            self._credit_timer.start()
            self._credit_ticks = 0
            self._credit_seen = 0.0
        from licensing import app_gate

        code = (app_gate.current_code() or "").strip().upper() or None
        if getattr(self, "_credit_for", None) != code:
            # كود جديد: رقم الكود السابق يُمحى فورًا لا يبقى معروضًا
            # حتى تصل قراءة الجديد، وقراءة متأخرة للسابق تُرفض بهويتها.
            self._credit_for = code
            self._credit_minutes = None
            self._credit_text = ""
            self._credit_stale = False
            self._credit_seen = 0.0
            self._refresh_header_credit()
            self._fetch_credit()

    def _credit_tick(self) -> None:
        """كل 4 ثوانٍ: آخر رصيد التقطه المزوّد بعد نداء، وكل دقيقة قراءة من الخادم."""
        from ai.providers import managed_credit_state

        if not self._managed_allowed():
            return
        # هوية الكود شرط: حالة التقطها نداء كودٍ سابق لا تُطبَّق هنا.
        state = managed_credit_state(getattr(self, "_credit_for", None) or "")
        if state and state.get("at") != self._credit_seen:
            self._credit_seen = state["at"]
            self._set_credit(state["minutes"])
        self._credit_ticks += 1
        if self._credit_ticks % 15 == 0:
            self._fetch_credit()

    def _fetch_credit(self) -> None:
        if getattr(self, "_credit_busy", False) or not self._managed_allowed():
            return
        self._credit_busy = True
        thread = QThread(self)
        worker = BalanceWorker()
        # مرجع قوي في النافذة: عاملٌ محلي يُجمع قبل أن يعمل فلا يصل رصيد.
        self._credit_worker_ref = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        # رقم تسلسل: قراءة قديمة تصل متأخرة لا تطغى على أحدث منها.
        self._credit_seq = getattr(self, "_credit_seq", 0) + 1
        seq = self._credit_seq
        worker.succeeded.connect(
            lambda minutes, code, seq=seq:
                self._set_credit_latest(minutes, code, seq),
            Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(
            lambda error, code, seq=seq:
                self._credit_failed_latest(error, code, seq),
            Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._credit_done)
        self._credit_thread = thread
        thread.start()

    def _credit_done(self) -> None:
        self._credit_busy = False

    def _refresh_header_credit(self) -> None:
        """يُعيد رسم شريط الترخيص أعلى النافذة ليشمل الرصيد المتبقي."""
        refresh = getattr(self, "_refresh_license_badge", None)
        if refresh:
            refresh()

    def _credit_is_current(self, code: str, seq: int) -> bool:
        """أحدث قراءة **وللكود الحالي بعينه**: متأخرة أو لكود سابق تُرفض."""
        return (seq == getattr(self, "_credit_seq", None)
                and (code or "").strip().upper()
                == (getattr(self, "_credit_for", None) or ""))

    def _set_credit_latest(self, minutes: float, code: str, seq: int) -> None:
        if self._credit_is_current(code, seq):
            self._set_credit(minutes)

    def _credit_failed_latest(self, error: str, code: str, seq: int) -> None:
        if self._credit_is_current(code, seq):
            self._credit_failed(error)

    def _set_credit(self, minutes: float) -> None:
        from licensing.client import format_credit_minutes, valid_credit_minutes

        valid = valid_credit_minutes(minutes)
        if valid is None:
            # قيمة شاذة لا تمحو آخر معروف ولا تُعرض؛ تُعامل كفشل قراءة.
            self._credit_failed("ردّ غير مفهوم عن الرصيد.")
            return
        minutes = valid
        self._credit_minutes = minutes
        self._credit_stale = False
        self._emit_job_usage(minutes)
        self._refresh_header_credit()
        if minutes <= 0:
            text = ("دقائق الذكاء الاصطناعي المتبقية: نفدت ✗ — اشحن الرصيد (يظهر زرّ «شحن الرصيد» "
                    "عند بدء معالجة بلا رصيد).")
        elif minutes < LOW_CREDIT_MINUTES:
            text = (f"دقائق الذكاء الاصطناعي المتبقية: {format_credit_minutes(minutes)} "
                    "دقيقة ⚠ توشك على النفاد.")
        else:
            text = f"دقائق الذكاء الاصطناعي المتبقية: {format_credit_minutes(minutes)} دقيقة"
        self._apply_credit_text(text)

    def _credit_failed(self, error: str) -> None:
        """فشل القراءة لا يمحو آخر رقم معروف: يبقى موسومًا كآخر معروف
        مع سبب الفشل، بدل أن يختفي أو يصير صفرًا (بنود 41، 44، 78)."""
        from licensing.client import format_credit_minutes

        self._credit_stale = True
        self._refresh_header_credit()
        known = getattr(self, "_credit_minutes", None)
        if known is not None:
            text = (f"دقائق الذكاء الاصطناعي المتبقية: {format_credit_minutes(known)} دقيقة "
                    f"(آخر معروف — تعذّرت قراءة حديثة: {error[:70]})")
        else:
            text = f"تعذّرت قراءة الرصيد: {error[:90]}"
        self._apply_credit_text(text)

    def _apply_credit_text(self, text: str) -> None:
        if getattr(self, "_credit_text", "") == text:
            return
        self._credit_text = text
        self._update_rewrite_note()
