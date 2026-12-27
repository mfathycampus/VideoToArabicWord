"""إنفوجرافيك من تسجيل فيديو/اجتماع — قسمٌ لكل بطاقة بلقطته.

كان الإنفوجرافيك حبيس «سجّلني» وحده، فمن يعالج تسجيلًا لا يجده في
خيارات التصدير ولا يخرج له واحد. هذا المُصيِّر فوق ``DocumentPlan``
نفسه: كل قسم بطاقة مرقّمة بعنوانه وخلاصته وأول لقطة فيه، ويعيد
استعمال رسم «سجّلني» (``screenguide.infographic``) فالشكل واحد.
يخرج HTML دائمًا، وPNG حين يوجد ``QGuiApplication`` قائم (الواجهة).
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from config.schemas import DocumentPlan
from document.exporters import ExportContext, register, sanitized_context
from utils.logger import logger

#: سقف البطاقات: ملصقٌ بأكثر من ذلك لا يُقرأ. الفائض يُقال في السجلّ.
MAX_CARDS = 24
MAX_TEXT = 220


def _clip(text: str, limit: int = MAX_TEXT) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _section_text(section) -> str:
    if (section.summary or "").strip():
        return _clip(section.summary)
    for block in section.blocks:
        if block.kind in ("step", "paragraph", "note") and block.text.strip():
            return _clip(block.text)
        if block.bullets:
            return _clip("؛ ".join(block.bullets[:3]))
    return ""


def _section_pictures(section, images_dir: Path) -> List[bytes]:
    """كل لقطات القسم السليمة بترتيبها، مجرّدة EXIF."""
    pictures: List[bytes] = []
    for block in section.blocks:
        if block.kind == "figure" and block.image_filename:
            # اسم ملف فقط، لا مسار: لقطة خارج مجلد الصور لا تُضمَّن.
            path = Path(images_dir) / Path(block.image_filename).name
            if path.is_file():
                # إعادة ترميز بلا EXIF كما بقية المصدّرات، لا بايتات خام.
                from document.privacy import stripped_image_bytes

                picture = stripped_image_bytes(path)
                if picture:
                    pictures.append(picture)
                # لقطة تالفة لا تحجب سليمة بعدها في القسم نفسه.
    return pictures


def _section_picture(section, images_dir: Path) -> Optional[bytes]:
    pictures = _section_pictures(section, images_dir)
    return pictures[0] if pictures else None


def build_poster(plan: DocumentPlan, images_dir: Path):
    """يبني ``Poster`` من أقسام الخطة ولقطاتها، أو ``None`` بلا أقسام."""
    from screenguide.infographic import Poster, PosterStep

    sections = [s for s in plan.sections if (s.title or "").strip()]
    if not sections:
        return None
    if len(sections) > MAX_CARDS:
        logger.info(
            f"الإنفوجرافيك: {len(sections)} قسمًا، يُعرض أول {MAX_CARDS} "
            "في الملصق والمستند يحتفظ بالكل.")
        sections = sections[:MAX_CARDS]
    # D-311: الاستعارة من الجار كرّرت اللقطة نفسها على كل البطاقات
    # (5 خطوات بلقطة واحدة على v1.30.30) فبدت الخطوات متطابقة.
    # التوزيع الآن من مخزون كل لقطات الخطة: كل قسم لقطته الأولى
    # غير المستعملة، والقسم بلا لقطة يأخذ لقطة فائضة غير مستعملة
    # من قسم آخر؛ وإن نفد المخزون تبقى بطاقته نصية — بطاقة نصية
    # صادقة خير من لقطة مكررة توهم أنها خطوتها.
    import hashlib

    pools = [_section_pictures(section, images_dir)
             for section in sections]
    used: set = set()
    pictures: List[Optional[bytes]] = [None] * len(sections)

    def _take(pool: List[bytes]) -> Optional[bytes]:
        for picture in pool:
            key = hashlib.sha256(picture).hexdigest()
            if key not in used:
                used.add(key)
                return picture
        return None

    for index, pool in enumerate(pools):
        pictures[index] = _take(pool)
    surplus = [picture for pool in pools for picture in pool]
    for index in range(len(sections)):
        if pictures[index] is None:
            pictures[index] = _take(surplus)
    steps: List[PosterStep] = []
    for index, section in enumerate(sections, start=1):
        title = _clip(section.title, 90)
        text = _section_text(section)
        instruction = f"{title} — {text}" if text else title
        steps.append(PosterStep(
            number=index, instruction=instruction,
            picture=pictures[index - 1]))
    return Poster(title=_clip(plan.title, 120) or "إنفوجرافيك",
                  steps=steps, results=[_clip(p, 160)
                                        for p in plan.key_points[:3]])


def export(ctx: ExportContext) -> Optional[Path]:
    from document.privacy import atomic_write_text, check_cancel
    from screenguide.infographic import _qt_ready, poster_html, render_png

    check_cancel(ctx.cancel_token)
    ctx = sanitized_context(ctx)
    poster = build_poster(ctx.plan, Path(ctx.images_dir))
    if poster is not None:
        # D-262/D-311: نفس شعار بقية المخرجات مضمَّنًا بلا EXIF،
        # وغياب إعداد المستند لا يعني غياب الشعار — الافتراضي علامة
        # معين كما في Word، واختيار «بلا شعار» وحده يخفيه.
        from document.branding import logo_data_uri

        config = ctx.document_config
        if config is None:
            from config.settings import DocumentConfig

            config = DocumentConfig()
        poster.logo_data_uri = logo_data_uri(config, dark=True)
    if poster is None:
        logger.info("لا أقسام في الخطة — يُتخطّى الإنفوجرافيك.")
        return None
    html_path = ctx.sibling(".infographic.html")
    atomic_write_text(html_path, poster_html(poster))
    if _qt_ready():
        try:
            return render_png(poster, ctx.sibling(".infographic.png"))
        except Exception as exc:  # HTML كُتب؛ PNG إضافي لا شرط نجاح
            logger.warning(f"تعذّر رسم PNG للإنفوجرافيك، بقي HTML: {exc}")
    return html_path


register("infographic", export)
