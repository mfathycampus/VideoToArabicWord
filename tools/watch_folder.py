"""خدمة المجلد الوارد.

    python -m tools.watch_folder --inbox "\\\\srv\\محاضرات\\وارد" --output D:\\مخرجات

يُسقط المعلّم تسجيله في مجلد الوارد وينصرف؛ يعالجه هذا الجهاز ويكتب
مخرجاته في مجلد الإخراج، ويحدّث تقرير المقرّر بعد كل ملفّ.

للتشغيل ليلًا وحده:  ``--once`` مع مهمّة مجدولة في ويندوز عند 11 مساءً.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.settings import AppConfig, default_config_path  # noqa: E402
from utils.cancellation import CancellationToken            # noqa: E402
from utils.console import enable_utf8_console               # noqa: E402
from utils.logger import setup_logger                       # noqa: E402


def main() -> int:
    enable_utf8_console()
    parser = argparse.ArgumentParser(description="معالجة تلقائية لمجلد وارد")
    parser.add_argument("--inbox", type=Path, required=True,
                        help="المجلد الذي يُسقط فيه المعلّمون تسجيلاتهم")
    parser.add_argument("--output", type=Path, required=True,
                        help="مجلد المخرجات")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--once", action="store_true",
                        help="دورة واحدة ثم خروج (لمهمّة مجدولة ليلية)")
    parser.add_argument("--poll", type=float, default=20.0,
                        help="ثوانٍ بين دورات الفحص (الافتراضي 20)")
    parser.add_argument("--study", action="store_true",
                        help="ولّد الحزمة التعليمية لكل ملفّ")
    parser.add_argument("--export", default=None,
                        help="صيغ الإخراج مفصولة بفواصل")
    parser.add_argument("--allow-download", action="store_true",
                        help="اسمح بتنزيل النموذج عند أول تشغيل")
    parser.add_argument("--no-report", action="store_true",
                        help="لا تُحدِّث تقرير المقرّر بعد كل دورة")
    parser.add_argument("--allow-cloud-egress", action="store_true",
                        help="موافقة صريحة على الإرسال السحابي الليلي "
                             "إلى وجهات الإعداد. بلا هذا العلم يتوقف "
                             "المراقب قبل أي إرسال ويسمّي الوجهات")
    parser.add_argument("--retry-failed", action="store_true",
                        help="أعد محاولة الملفات المسجّلة فاشلة بعد "
                             "إصلاح سبب فشلها")
    parser.add_argument("--stable-seconds", type=float, default=10.0,
                        help="مهلة ثبات حجم الملف قبل التقاطه "
                             "(الافتراضي 10؛ ارفعها لشبكة بطيئة)")
    args = parser.parse_args()
    if args.poll < 1:
        parser.error("--poll يجب أن يكون ثانية واحدة على الأقل")
    if args.stable_seconds < 0:
        parser.error("--stable-seconds لا يكون سالبًا")

    if not args.inbox.is_dir():
        print(f"مجلد الوارد غير موجود: {args.inbox} — أنشئه أولًا "
              "حتى لا يراقب الأمر مجلدًا أُنشئ بالخطأ الإملائي.",
              file=sys.stderr)
        return 2
    setup_logger(args.output / "logs")
    config = AppConfig.load(args.config or default_config_path())
    if config.load_error:
        print(config.load_error, file=sys.stderr)
    if args.study:
        config.study.enabled = True
    if args.export is not None:
        chosen = [f.strip().lower() for f in args.export.split(",") if f.strip()]
        config.document.export_formats = [] if chosen == ["none"] else chosen
    config.application.output_dir = args.output
    # الخدمة تعمل بلا مشرف: السجلّ هو الأثر الوحيد لما جرى ليلًا.
    config.application.audit_log = True
    from licensing.cli_gate import reapply_policy

    reapply_policy(config)

    from licensing.cli_gate import batch_gate_error, egress_consent_error

    gate = batch_gate_error()
    if gate:
        print(gate, file=sys.stderr)
        return 1
    consent = egress_consent_error(config, args.allow_cloud_egress)
    if consent:
        print(consent, file=sys.stderr)
        return 1

    from core.watcher import LedgerCorruptError, WatcherAlreadyRunning, watch

    token = CancellationToken()
    try:
        processed = watch(
            args.inbox, args.output, config,
            allow_model_download=args.allow_download,
            poll_seconds=args.poll,
            max_cycles=1 if args.once else None,
            cancel_token=token,
            stable_seconds=args.stable_seconds,
            retry_failed=args.retry_failed,
            on_event=lambda message: print(message, flush=True))
    except (LedgerCorruptError, WatcherAlreadyRunning, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        # ‏Ctrl+C على خدمة تعمل ليلًا ليس عطلًا — هو طريقة إيقافها.
        print("\nأُوقفت المراقبة.")
        if not args.no_report:
            _write_report(args.output, config)
        return 0

    # التقرير يُحدَّث حتى لو فشل كل شيء: ليلة فشل كامل بتقرير قديم
    # صامت أسوأ من لا تقرير.
    if not args.no_report:
        _write_report(args.output, config)
    print(f"عولج {processed} ملفًّا.")
    # مهمة مجدولة ترى صفرًا ولو فشل كل شيء = نجاح وهمي.
    try:
        from core.watcher import WatchState

        failed = sum(1 for v in WatchState.load(args.inbox).entries.values()
                     if not v.get("ok") and not v.get("ignored"))
    except Exception:
        failed = 0
    if failed:
        print(f"في السجل {failed} ملفًا فاشلًا — راجع تقرير المقرّر، "
              "وبعد إصلاح السبب شغّل بـ--retry-failed.", file=sys.stderr)
        return 1
    return 0


def _write_report(output_dir: Path, config=None) -> None:
    try:
        from core.course import build_report
        from document.course_report import render_html

        report = build_report(output_dir, config=config)
        target = output_dir / "تقرير المقرّر.html"
        import os

        tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        tmp.write_text(render_html(report, output_dir), encoding="utf-8")
        os.replace(tmp, target)
        print(f"حُدِّث التقرير: {target}")
    except Exception as exc:
        # التقرير مخرج إضافي لا شرط نجاح — عقد المُصيِّرات نفسه.
        print(f"تعذّر تحديث التقرير: {exc}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
