"""شعار معين المعتمد (محمد، 2026-12-25) في أسطح التطبيق.

«غِب، وشرحك حاضر» وتحته «معين يحوّل تسجيلك لمنظومة معرفية متكاملة».
الغاية: ألّا تعود صياغات تصغّر المنتج إلى «مستند جاهز» أو «الفيديو إلى
مستند Word» في الواجهة أو الترحيب أو قسم التصدير، وألّا تتفرّق صياغة
الشعار بين سطح وآخر — مصدره الواحد ``identity.APP_SLOGAN``.

أسماء الصيغ نفسها (Word وPDF وغيرها) ووظائف المستندات خارج هذا الحظر:
المستند جزء من المنظومة لا كلّها.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from identity import APP_SLOGAN, APP_SLOGAN_SUB

ROOT = Path(__file__).resolve().parents[1]

#: عبارات تصغّر المنتج لمستند واحد — ممنوعة في أسطح التطبيق.
SHRINKING = ("مستند جاهز", "الفيديو إلى مستند Word",
             "إلى مستند Word عربي منسّق", "استلم مستندك")

USER_FACING = ("ui/main_window.py", "ui/first_run.py")


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8-sig")


def test_the_approved_slogan_wording():
    assert APP_SLOGAN == "غِب، وشرحك حاضر"
    assert APP_SLOGAN_SUB == "معين يحوّل تسجيلك لمنظومة معرفية متكاملة"


@pytest.mark.parametrize("rel", USER_FACING)
def test_surfaces_use_the_single_slogan_source(rel):
    text = _text(rel)
    assert "APP_SLOGAN" in text and "APP_SLOGAN_SUB" in text
    # لا نسخة مكتوبة يدويًا من الشعار قد تنحرف عن المصدر.
    assert APP_SLOGAN not in text
    assert APP_SLOGAN_SUB not in text


@pytest.mark.parametrize("rel", USER_FACING)
@pytest.mark.parametrize("phrase", SHRINKING)
def test_no_shrinking_wording_in_the_app(rel, phrase):
    assert phrase not in _text(rel), f"«{phrase}» ما زالت في {rel}"
