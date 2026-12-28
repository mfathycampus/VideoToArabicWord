"""نقطة الدخول."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# ── حارس OpenMP ─────────────────────────────────────────────────────
# يجب أن يسبق أي استيراد لمكتبة حسابية. ‏CTranslate2 (محرّك التفريغ)
# يوزّع عمله على أنوية المعالج عبر OpenMP. إن حُمّلت في العملية نفسها
# مكتبة أخرى تحمل بيئة OpenMP خاصة بها — PyTorch مثلًا — تنازعت
# البيئتان الأنويةَ وتضاعف زمن التفريغ.
#
# الحلّ الأساسي ألّا يُحمَّل PyTorch أصلًا (فحص المحرّكات صار
# ``find_spec`` بلا استيراد)، وهذا حزام أمان إضافي: نثبّت عدد خيوط
# OpenMP على أنوية المعالج ناقص واحدة إن لم يضبطها المستخدم.
if "OMP_NUM_THREADS" not in os.environ:
    _cores = os.cpu_count() or 4
    os.environ["OMP_NUM_THREADS"] = str(max(1, _cores - 1)
                                        if _cores > 2 else _cores)

from utils.bundle import bundled_dir, is_frozen  # noqa: E402
from utils.console import enable_utf8_console  # noqa: E402
from utils.deps import diagnose, fix_commands, format_report  # noqa: E402
from version import APP_VERSION  # noqa: E402

APP_TITLE = "معين"


def _show_failure_dialog(report: str, commands: list[str]) -> bool:
    """يعرض تشخيص البيئة في نافذة. يُعيد False إن تعذّر بناء النافذة.

    سبب وجود هذه الدالة: الحزمة تُبنى بـ ``console=False``، فلا طرفية
    تستقبل أي طباعة. كان الفشل يُرفَع كـ ``SystemExit`` برسالة نصّية
    تذهب إلى العدم — المستخدم ينقر مرّتين ولا يحدث **شيء**: لا نافذة
    ولا رسالة ولا مؤشّر انتظار. أسوأ سلوك ممكن لأول تشغيل.

    النافذة تُبنى قبل أي استيراد ثقيل، ولا تعتمد على شيء من التطبيق سوى
    PyQt6 — وإن كان هو نفسه المفقود سقطنا إلى مسار آخر في ``main``.
    """
    try:
        from PyQt6.QtWidgets import QApplication, QMessageBox
    except Exception:
        return False

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)

    box = QMessageBox()
    box.setWindowTitle(f"{APP_TITLE} — البيئة غير جاهزة")
    box.setIcon(QMessageBox.Icon.Critical)
    box.setText("التطبيق لا يستطيع الإقلاع.")
    box.setInformativeText(
        "الفحص التالي يوضّح السبب. اضغط «نسخ التقرير» وأرسله إن احتجت مساعدة."
        + ("\n\nأوامر الإصلاح:\n" + "\n".join(commands) if commands else ""))
    box.setDetailedText(report)
    copy_button = box.addButton("نسخ التقرير", QMessageBox.ButtonRole.ActionRole)
    box.addButton("إغلاق", QMessageBox.ButtonRole.RejectRole)
    box.exec()

    if box.clickedButton() is copy_button:
        clipboard = app.clipboard()
        if clipboard is not None:
            clipboard.setText(report)
            # نافذة ثانية قصيرة: بلا تأكيد لا يعرف المستخدم أن النسخ حدث.
            QMessageBox.information(None, APP_TITLE, "نُسخ التقرير إلى الحافظة.")
    return True


def _show_failure_message_box_win32(report: str) -> bool:
    """آخر ملاذ على ويندوز: نافذة النظام نفسها، بلا Qt ولا طرفية."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None, report, f"{APP_TITLE} — البيئة غير جاهزة", 0x10)
        return True
    except Exception:
        return False


def _report_startup_failure(report: str, commands: list[str]) -> int:
    """يُوصل التشخيص بأفضل وسيلة متاحة، ويُعيد رمز الخروج."""
    print(report)                       # الطرفية حين توجد
    if _show_failure_dialog(report, commands):
        return 1
    if _show_failure_message_box_win32(report):
        return 1
    return 1


def _run_selftest() -> int:
    """يفحص البيئة ويخرج، بلا أي واجهة — للتحقّق الآلي من الحزمة.

    سبب وجوده: عطل الإقلاع الذي شلّ الحزمة المغلَّفة لم يكن لـ CI أن
    يراه، لأن خطوة البناء تتحقّق من **وجود** الملف التنفيذي ولا تشغّله
    إطلاقًا. والتشغيل الكامل مستحيل على عدّاء بلا واجهة رسومية.

    هذا الوضع يشغّل الحزمة الحقيقية — بمساراتها المجمّدة وثنائياتها
    المشحونة — ويُعيد رمز خروج. صار عندنا فحص يفشل يوم يقع العطل.

        VideoToArabicWord.exe --selftest
    """
    diagnosis = diagnose()
    print(format_report(diagnosis))
    print(f"\nAPP_VERSION={APP_VERSION}  frozen={is_frozen()}"
          f"  bundled_dir={bundled_dir()}")
    return 0 if diagnosis.ok else 1


def _download_model(argv: list[str]) -> int:
    """ينزّل نموذجًا ويخرج — تستدعيه الواجهة عمليةً منفصلة.

        VideoToArabicWord.exe --download-model large-v3-turbo

    **لماذا عملية منفصلة:** التنزيل داخل البرنامج لا يُلغى (انظر
    ``ModelManager._download_with_progress``). في عملية مستقلّة يصير
    الإلغاء إنهاءها، وما نزل يبقى أجزاءً ``.incomplete`` يستأنف منها
    التنزيل التالي — فلا يضيع على المعلّم ما دفع ثمنه من باقته.
    """
    index = argv.index("--download-model")
    if index + 1 >= len(argv):
        print("الاستخدام: --download-model <اسم النموذج>")
        return 2
    from audio.model_manager import ModelManager
    from core.exceptions import ModelUnavailableError

    try:
        ModelManager().ensure_available(argv[index + 1], allow_download=True)
    except ModelUnavailableError as exc:
        print(str(exc))
        return 1
    except Exception as exc:                      # noqa: BLE001 — الشبكة
        print(f"تعذّر التنزيل: {exc}")
        return 1
    return 0


def _download_gpu() -> int:
    """ينزّل مكتبات NVIDIA ويخرج — عملية منفصلة ليُلغى التنزيل ويُستأنف."""
    from utils.gpu_runtime import GpuRuntimeError, install

    try:
        install()
    except GpuRuntimeError as exc:
        print(str(exc))
        return 1
    return 0


ALREADY_RUNNING_TITLE = "معين مفتوح أصلًا"
ALREADY_RUNNING_TEXT = (
    "معين مفتوح أصلًا، فلم تُفتح نسخة ثانية. أُعلمت النافذة القائمة "
    "لتظهر في المقدمة؛ إن لم ترها فابحث عن أيقونة معين في شريط المهام."
)


def _show_already_running_dialog(dialog=None) -> None:
    """D-326/T-45: الفتح الثاني لا يختفي صامتًا أمام العميل.

    النسخة الثانية نفسها تعرض الرسالة العربية قبل خروجها، فلا
    تُقاطع الأولى (وربما معالجة جارية فيها) بحوار مشروط، ولا يبقى
    المنع سطرًا في سجل لا يراه العميل. ``dialog`` قابل للحقن للفحص.
    """
    if dialog is None:
        from ui.dialogs import arabic_information

        dialog = arabic_information
    dialog(None, ALREADY_RUNNING_TITLE, ALREADY_RUNNING_TEXT)


def main() -> int:
    enable_utf8_console()

    argv = sys.argv[1:]
    if "--version" in argv:
        print(f"{APP_TITLE} {APP_VERSION}")
        return 0
    if "--selftest" in argv:
        return _run_selftest()
    if "--download-model" in argv:
        return _download_model(argv)
    if "--download-gpu" in argv:
        return _download_gpu()
    if "--gpu-check" in argv:
        # فحص كرت الشاشة في عملية منفصلة — انظر ``utils/gpu_runtime``.
        from utils.gpu_runtime import check
        index = argv.index("--gpu-check")
        return check(*argv[index + 1:index + 3]) if len(argv) > index + 2 else 2
    if "--diarize-check" in argv:
        from audio.diarization import engine_check
        return engine_check()
    if "--diarize" in argv or "--diarize-probe" in argv:
        # عملية منفصلة لتمييز المتحدّثين — انظر ``audio/diarization``.
        from audio.diarization import cli
        return cli(argv)

    # يُفحص أولًا: استيراد ناقص ينهار برسالة غامضة بدل رسالة مفهومة.
    diagnosis = diagnose()
    if not diagnosis.ok:
        return _report_startup_failure(format_report(diagnosis),
                                       fix_commands(diagnosis))

    from PyQt6.QtWidgets import QApplication

    from config.settings import AppConfig, default_config_path
    from ui.main_window import MainWindow
    from utils.logger import logger, setup_logger

    config_path = default_config_path()
    config = AppConfig.load(config_path)
    setup_logger(config.application.output_dir / "logs")
    # أول سطر في كل سجلّ: بلا هذا تبدأ كل محادثة دعم بسؤال «أي إصدار؟»
    logger.info("%s %s — %s", APP_TITLE, APP_VERSION,
                "حزمة مجمّدة" if is_frozen() else "تشغيل من المصدر")
    # أيّ مفسّر يشغّل البرنامج؟ رُصد: «python-pptx غير مثبَّتة» والمستخدم
    # ثبّتها — في Python 3.11، بينما الواجهة تعمل على 3.12.
    logger.info("المفسّر: %s (Python %s)", sys.executable, sys.version.split()[0])

    app = QApplication(sys.argv)
    # الثيم على التطبيق لا على النافذة: الحوارات نوافذ مستقلّة،
    # وتطبيقه على النافذة وحدها يترك حوارًا بلون النظام وسطها.
    # قبل حارس النسخة الواحدة كي يخرج حوار «مفتوح أصلًا» (D-326)
    # بالثيم نفسه وباسم منطوق، لا بلون نظام غريب.
    from ui.theme import stylesheet
    app.setStyleSheet(stylesheet())
    # اسم منطوق لكل عنصر تفاعلي في كل نافذة وحوار (خطة التصميم).
    from ui.a11y import install as _install_a11y

    app._a11y_filter = _install_a11y(app)
    # مراقب تهنيجة الواجهة: نبض حلقة الأحداث وتسجيل stack عند التعليق.
    from utils.ui_watchdog import install_ui_watchdog

    install_ui_watchdog(app)
    try:
        from utils.heartbeat import recorder
        recorder(APP_VERSION).step_started("startup")
    except Exception:  # noqa: BLE001 — النبض لا يعطل الإقلاع
        pass
    app.setApplicationName(APP_TITLE)
    app.setApplicationVersion(APP_VERSION)
    # حارس نسخة واحدة (Q22): الثانية تُعلم الأولى وتخرج بدل نسخة
    # كاملة ثانية بنفس الترخيص والدقائق. بعد QApplication لأن
    # المقبس المحلي يحتاج حلقة أحداث، وقبل الترخيص والنافذة.
    from utils.single_instance import SingleInstanceGuard

    guard = SingleInstanceGuard(parent=app)
    if not guard.acquire():
        logger.info("معين يعمل بالفعل — أُعلمت نافذته وأُغلقت هذه النسخة.")
        _show_already_running_dialog()
        return 0
    app._single_instance_guard = guard
    # الترخيص قبل النافذة: شاشةٌ واحدة تكفي المعلّم، ونسخة التطوير
    # (بلا مفتاح عامّ مضمَّن) تمرّ كما هي — انظر licensing/app_gate.
    from ui.license_dialog import ensure_licensed

    verdict = ensure_licensed(APP_VERSION)
    if not verdict.can_process:
        logger.info(f"الإقلاع أُوقف: {verdict.status.value} — {verdict.message}")
        return 0

    # بعد الترخيص وقبل النافذة: قرار النموذج لحظة التثبيت لا بعد «ابدأ».
    try:
        from ui.first_run import run_first_run
        run_first_run(config, config_path, diagnosis=diagnosis)
    except Exception as exc:                      # noqa: BLE001
        logger.warning(f"تعذّر عرض معالج أول تشغيل: {exc}")

    window = MainWindow(config, config_path)
    window.license_verdict = verdict

    def _raise_window() -> None:
        if getattr(window, "_shutting_down", False):
            return
        window.showNormal()
        window.raise_()
        window.activateWindow()

    guard.second_instance.connect(_raise_window)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
