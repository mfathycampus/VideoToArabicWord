"""حوار «الدفعات الليلية» (D-251) — عربي بالكامل، RTL.

يضبط مجلد الوارد ووقت التشغيل والتفعيل، ويعرض الحالة وآخر تشغيل
والتشغيل التالي. التشغيل نفسه عند النافذة الرئيسية (بوابات الباقة
والترخيص والرصيد والخيوط عندها)، فالحوار يطلب ولا يعالج.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtCore import Qt, QTime
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTimeEdit,
    QVBoxLayout,
)

from core.night_batch import (
    first_eligible_date,
    next_run_label,
    parse_run_time,
    validate_inbox,
)
from ui import file_dialogs
from ui.dialogs import arabic_warning


class NightBatchDialog(QDialog):
    def __init__(self, config, parent=None, *,
                 save_config: Optional[Callable[[], None]] = None,
                 confirm_egress: Optional[Callable[[], tuple]] = None,
                 run_now: Optional[Callable[[bool], bool]] = None,
                 now_fn: Callable[[], datetime] = datetime.now) -> None:
        super().__init__(parent)
        self.config = config
        self._save_config = save_config or (lambda: None)
        self._confirm_egress = confirm_egress or (lambda: (True, ""))
        self._run_now = run_now
        self._now_fn = now_fn
        self.setWindowTitle("الدفعات الليلية")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumWidth(560)
        self._build()
        self._refresh_status()

    # ------------------------------------------------------------------
    def _build(self) -> None:
        night = self.config.night_batch
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        intro = QLabel(
            "ضع ملفات الوسائط الجديدة في مجلد الوارد، فيعالجها معين "
            "تلقائيًا في الوقت الذي تختاره — مرة واحدة لكل ملف، وفشل "
            "ملف لا يوقف البقية، والمكرر لا يُعالج مرتين. تختلف عن "
            "«مجلد كامل» الفوري بأنها تعمل وحدها في وقتها كل يوم.\n"
            "تعمل ومعين مفتوح؛ إن كان مغلقًا عند الوقت بدأت عند أول "
            "فتح بعده في اليوم نفسه. المستوى الأول من المجلد فقط، "
            "وملفات المصدر تبقى مكانها لا تُحذف ولا تُنقل.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        inbox_row = QHBoxLayout()
        inbox_row.addWidget(QLabel("مجلد الوارد:"))
        self.inbox_label = QLabel(night.inbox_dir or "لم يُختَر بعد")
        self.inbox_label.setWordWrap(True)
        self.inbox_label.setAccessibleName("مجلد وارد الدفعات الليلية")
        inbox_row.addWidget(self.inbox_label, 1)
        self.choose_button = QPushButton("اختيار مجلد…")
        self.choose_button.setAccessibleName("اختيار مجلد وارد الدفعات الليلية")
        self.choose_button.clicked.connect(self._choose_inbox)
        inbox_row.addWidget(self.choose_button)
        self.clear_button = QPushButton("مسح")
        self.clear_button.setAccessibleName("مسح مجلد وارد الدفعات الليلية")
        self.clear_button.clicked.connect(self._clear_inbox)
        inbox_row.addWidget(self.clear_button)
        layout.addLayout(inbox_row)
        self._inbox = night.inbox_dir or ""

        time_row = QHBoxLayout()
        time_row.addWidget(QLabel("وقت التشغيل اليومي:"))
        self.time_edit = QTimeEdit()
        self.time_edit.setDisplayFormat("HH:mm")
        parsed = parse_run_time(night.run_time)
        self.time_edit.setTime(
            QTime(parsed.hour, parsed.minute) if parsed else QTime(2, 0))
        self.time_edit.setAccessibleName("وقت تشغيل الدفعات الليلية")
        time_row.addWidget(self.time_edit)
        time_row.addStretch(1)
        layout.addLayout(time_row)

        self.enabled_check = QCheckBox("تفعيل الدفعات الليلية")
        self.enabled_check.setChecked(bool(night.enabled))
        self.enabled_check.setAccessibleName("تفعيل الدفعات الليلية")
        layout.addWidget(self.enabled_check)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setAccessibleName("حالة الدفعات الليلية")
        layout.addWidget(self.status_label)

        actions = QHBoxLayout()
        self.run_button = QPushButton("تشغيل الآن")
        self.run_button.setAccessibleName("تشغيل الدفعة الليلية الآن")
        self.run_button.setToolTip(
            "يعالج الجديد في مجلد الوارد فورًا بنفس الحواجز، ولا "
            "يلغي تشغيل الليلة إن لم يحن وقته بعد.")
        self.run_button.clicked.connect(lambda: self._start_now(False))
        actions.addWidget(self.run_button)
        self.retry_button = QPushButton("إعادة محاولة الفاشلة")
        self.retry_button.setAccessibleName(
            "إعادة محاولة الملفات الفاشلة في الدفعات الليلية")
        self.retry_button.setToolTip(
            "بعد إصلاح سبب فشل ملف: يعيد فتح الفاشلة وحدها ويشغّل "
            "الدفعة الآن. الناجح والمكرر لا يُعادان.")
        self.retry_button.clicked.connect(lambda: self._start_now(True))
        actions.addWidget(self.retry_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.save_button = QPushButton("حفظ")
        self.save_button.setAccessibleName("حفظ إعدادات الدفعات الليلية")
        self.save_button.clicked.connect(self._save_and_close)
        buttons.addWidget(self.save_button)
        self.close_button = QPushButton("إغلاق")
        self.close_button.setAccessibleName("إغلاق حوار الدفعات الليلية")
        self.close_button.clicked.connect(self.reject)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    # ------------------------------------------------------------------
    def _choose_inbox(self) -> None:
        start = self._inbox or str(Path.home())
        folder = file_dialogs.existing_directory(
            self, "اختر مجلد وارد الدفعات الليلية", start)
        if folder:
            self._inbox = folder
            self.inbox_label.setText(folder)

    def _clear_inbox(self) -> None:
        self._inbox = ""
        self.inbox_label.setText("لم يُختَر بعد")

    def _pending_label(self) -> str:
        night = self.config.night_batch
        if not night.inbox_dir:
            return ""
        try:
            from core.watcher import WatchState, pending_files

            inbox = Path(night.inbox_dir)
            if not inbox.is_dir():
                return " مجلد الوارد غير موجود الآن."
            pending = pending_files(inbox, WatchState.load(inbox))
            return f" ينتظر الآن {len(pending)} ملفًا جديدًا."
        except Exception:                              # noqa: BLE001
            return " تعذّرت قراءة سجل الوارد الآن."

    def _refresh_status(self) -> None:
        night = self.config.night_batch
        now = self._now_fn()
        state = "مفعّلة" if night.enabled else "موقوفة"
        last = ""
        if night.last_run_at:
            last = (f"\nآخر تشغيل: {night.last_run_at} — "
                    f"{night.last_summary or 'بلا ملخص محفوظ'}")
        self.status_label.setText(
            f"الحالة: {state}. {next_run_label(night, now)}"
            f"{self._pending_label()}{last}")

    # ------------------------------------------------------------------
    def apply_settings(self) -> bool:
        """يحفظ الحقول في الإعداد. ``False`` = رفض عربي معروض، لا حفظ."""
        night = self.config.night_batch
        run_time = self.time_edit.time().toString("HH:mm")
        enabled = self.enabled_check.isChecked()
        if enabled or self._inbox:
            error = validate_inbox(
                self._inbox, self.config.application.output_dir)
            if error:
                arabic_warning(self, "الدفعات الليلية", error)
                return False
        was_enabled = bool(night.enabled)
        time_changed = run_time != night.run_time
        fingerprint = night.egress_consent_fingerprint
        if enabled:
            # موافقة خروج البيانات عند التفعيل وعند تغيّر وجهتها:
            # النافذة تعيد البصمة المحفوظة صامتة إن لم يتغير النطاق،
            # وتسأل إن تغيّر. الرفض يبقيها موقوفة.
            ok, fingerprint = self._confirm_egress()
            if not ok:
                self.enabled_check.setChecked(False)
                arabic_warning(
                    self, "الدفعات الليلية",
                    "لم تُفعَّل الدفعات الليلية لأن موافقة إرسال النص "
                    "إلى خدمة المعالجة الخارجية لم تُعطَ. فعّلها من "
                    "جديد ووافق، أو اختر المعالجة المحلية/بمفتاحك.")
                enabled = False
                fingerprint = night.egress_consent_fingerprint
        night.inbox_dir = self._inbox
        night.run_time = run_time
        night.enabled = enabled
        night.egress_consent_fingerprint = fingerprint
        if enabled and (not was_enabled or time_changed):
            night.not_before_date = first_eligible_date(
                run_time, self._now_fn()).isoformat()
        self._save_config()
        self._refresh_status()
        return True

    def _save_and_close(self) -> None:
        if self.apply_settings():
            self.accept()

    def _start_now(self, retry_failed: bool) -> None:
        if not self.apply_settings():
            return
        if self._run_now is None:
            arabic_warning(
                self, "الدفعات الليلية",
                "التشغيل الفوري غير متاح من هذه النافذة الآن.")
            return
        if self._run_now(retry_failed):
            self.accept()
