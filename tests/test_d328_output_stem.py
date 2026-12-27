"""D-328: اسم مخرج SCORM انتهى «-محذوف.scorm.zip» حيًا على v1.30.30.

الجذر: ``sanitized_output_stem`` كان يستبدل علامة الحجب «[اسم محذوف]»
بكلمة «محذوف» نفسها، فتخرج علامة التنقية الداخلية في اسم الملف الذي
يراه العميل. الصحيح: حذف العلامة وفواصلها المعلّقة كليًا، لا ترك أثرها.
"""
from document.privacy import sanitized_output_stem


def test_redaction_placeholder_leaves_no_trace_in_filename():
    assert sanitized_output_stem("شرح-[اسم محذوف]") == "شرح"
    assert sanitized_output_stem("شرح [اسم محذوف] الدرس") == "شرح الدرس"
    assert sanitized_output_stem("[بريد محذوف] درس") == "درس"
    assert sanitized_output_stem("درس-[سر محذوف]-كامل") == "درس كامل"


def test_all_redacted_stem_falls_back_to_generic_name():
    assert sanitized_output_stem("[اسم محذوف]") == "دليل"
    assert sanitized_output_stem("[اسم محذوف] [رقم محذوف]") == "دليل"


def test_legitimate_stems_unchanged():
    assert sanitized_output_stem("درس عادي") == "درس عادي"
    # «محذوفة» كلمة مشروعة في عنوان، ليست علامة حجب.
    assert sanitized_output_stem("استعادة الملفات المحذوفة") == \
        "استعادة الملفات المحذوفة"
    assert sanitized_output_stem("شرح-الدرس_الأول") == "شرح-الدرس_الأول"


def test_anonymize_off_returns_stem_verbatim():
    assert sanitized_output_stem("شرح-[اسم محذوف]", anonymize=False) == \
        "شرح-[اسم محذوف]"
