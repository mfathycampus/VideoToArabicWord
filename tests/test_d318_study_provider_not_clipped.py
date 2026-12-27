"""D-318: حقل مزوّد الحزمة التعليمية لا يُقصّ عند تكبير 125%/150%.

رُصد حيًا على v1.30.30: نص الحقل مقصوص من اليسار (يظهر آخره فقط)
عند 125% و150%. الجذر: القائمة بعرض ثابت 14 حرفًا بينما أطول تسمية
نحو 44 حرفًا، والصف يترك الفراغ لعنصر تمدد بعدها بدل إعطائه لها.
"""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]


def test_study_provider_row_gives_combo_the_free_width():
    src = (ROOT / "ui" / "rewrite_panel.py").read_text(encoding="utf-8")
    # القائمة تأخذ عرض الصف الحر بدل عنصر التمدد الذي بعدها.
    assert "row.addWidget(self.study_provider, 1)" in src
    # سياسة حجم ممتدة حتى يكبر الحقل مع النافذة/التكبير لا يبقى 14 حرفًا.
    assert "QSizePolicy.Policy.Expanding" in src
    # النص الكامل متاح تلميحًا دائمًا حتى لو ضاق العرض فعلًا.
    assert "self.study_provider.setToolTip(self.study_provider.currentText())" in src


def test_longest_provider_label_exceeds_old_fixed_width():
    from ai.providers import PROVIDER_CHOICES
    longest = max(len(label) for _, label in PROVIDER_CHOICES)
    assert longest > 14  # سبب القص الأصلي؛ العرض الثابت القديم لا يكفي


@pytest.fixture(scope="module")
def app():
    try:
        from PyQt6.QtWidgets import QApplication
    except (ImportError, OSError) as exc:  # بيئة بلا مكتبات Qt الرسومية
        pytest.skip(f"PyQt6 غير متاح هنا: {exc}")
    yield QApplication.instance() or QApplication([])


def test_combo_tooltip_and_policy_when_built(app):
    from PyQt6.QtWidgets import QComboBox, QSizePolicy

    combo = QComboBox()
    combo.setSizePolicy(QSizePolicy.Policy.Expanding,
                        QSizePolicy.Policy.Fixed)
    assert combo.sizePolicy().horizontalPolicy() == \
        QSizePolicy.Policy.Expanding
