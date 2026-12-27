"""تفسير غياب اللقطات داخل المستند نفسه (D-306).

حين تُحجب اللقطة الوحيدة حمايةً للخصوصية كان Word وHTML يخرجان
بصفر لقطات وبلا أي تفسير داخل الملف: العميل يفتح مستندًا نصيًّا
من تسجيل مرئي فيظنّ الصيغة مكسورة، والتفسير الوحيد سطرٌ في سجلّ
تقني لا يراه. التفسير هنا نصٌّ واحد تشترك فيه الصيغ، ويُبنى من
الخطة نفسها بعد بوابة الخصوصية لا من ملاحظات داخلية تحمل مفاتيح
إعدادات لا تعني القارئ.
"""
from __future__ import annotations


def plan_has_figures(plan) -> bool:
    return any(
        block.kind == "figure" and (block.image_filename or "").strip()
        for section in (getattr(plan, "sections", None) or [])
        for block in section.blocks)


def no_figures_notice(plan, *, has_video: bool = True) -> str:
    """نص التفسير إن خرج المستند بلا لقطات، وإلا ``""``.

    المستند الصوتي لا لقطات فيه بطبيعته فلا تفسير. أما المرئي بلا
    لقطة واحدة — حُجبت كلّها أو لم تصلح أيٌّ منها — فيُقال ذلك
    صراحةً حيث يراه القارئ، مع ما يفعله إن احتاج اللقطات.
    """
    if plan_has_figures(plan):
        return ""
    if not has_video and getattr(plan, "generated_by", "") != "recording":
        return ""
    if not (getattr(plan, "sections", None) or []):
        return ""
    return (
        "لا لقطات شاشة في هذا المستند: اللقطات المتاحة حُجبت حمايةً "
        "للخصوصية أو لم تجتز فحص الأمان والجودة، فخرج المحتوى نصًّا "
        "وحده. إن كانت اللقطات آمنة وتحتاجها، راجع إعدادات الخصوصية "
        "في معين ثم أعد المعالجة.")
