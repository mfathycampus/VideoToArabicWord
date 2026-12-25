"""التفريغ الكامل نصًّا (TXT) وMarkdown — صيغتا تصدير عاديتان.

قرار محمد 2026-12-25: المُرسِّمات كانت محبوسة في وضع «تفريغ فقط»،
فمن يعالج اجتماعًا عاديًّا ويختار «كل الصيغ» لا يجد ``.md`` أصلًا
وTXT الوحيد عنده ``chapters.txt`` (فصول لا تفريغ). هنا تُسجَّل
الصيغتان في المسار العادي نفسه كبقية المُصيِّرات: خيارا واجهة،
وبوابة الباقة نفسها، ومحتوى هو التفريغ كاملًا بفقراته وتوقيتاته
ومتحدّثيه — لا عناوين الفصول وحدها.

التنقية والبوابة هنا أيضًا لا في ``write_exports`` وحده: استدعاء
مباشر للمصدّر لا يفتح الصيغة خارج الباقة ولا يسرّب اسمًا كان
السياق المنقّى سيحجبه، كما يفعل مصدّر الفصول.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from document.exporters import ExportContext, register, sanitized_context
from utils.logger import logger


def _export(ctx: ExportContext, fmt: str) -> Optional[Path]:
    from document.privacy import atomic_write_text, check_cancel
    from document.transcript_export import render_markdown, render_text
    from licensing.app_gate import export_allowed, upgrade_message

    check_cancel(ctx.cancel_token)
    if not export_allowed(fmt):
        logger.info(f"تصدير «{fmt}» خارج الباقة: {upgrade_message(fmt)}")
        return None
    ctx = sanitized_context(ctx)
    transcript = ctx.transcript
    if transcript is None or not transcript.segments:
        # بلا تفريغ لا ملف فارغ يوهم العميل أن الصيغة خرجت؛
        # ``write_exports`` يعلن التخطّي في ملاحظات النهاية.
        logger.info(f"تصدير «{fmt}»: لا تفريغ في السياق — تُخطّى الصيغة.")
        return None
    if fmt == "md":
        title = (getattr(ctx.plan, "title", "") or "").strip()
        if not title:
            filename = getattr(ctx.metadata, "filename", "") or ""
            title = Path(filename).stem or ctx.base_path.stem
        content = render_markdown(transcript, title)
    else:
        # التوقيتات ظاهرة في المسار العادي: الملف مرجعٌ يُبحث فيه
        # ويُقارن بالتسجيل، لا نسخٌ للصق وحده كما في «تفريغ فقط».
        content = render_text(transcript, with_timecodes=True)
    if not content.strip():
        return None
    check_cancel(ctx.cancel_token)
    path = ctx.sibling(f".{fmt}")
    atomic_write_text(path, content)
    return path


def export_txt(ctx: ExportContext) -> Optional[Path]:
    return _export(ctx, "txt")


def export_md(ctx: ExportContext) -> Optional[Path]:
    return _export(ctx, "md")


register("txt", export_txt)
register("md", export_md)
