"""D-323: alt DOCX يُقرأ مرة واحدة، وأزرار طوابع HTML بأسماء وصفية.

مثبت حيًا على v1.30.30 (T-64): descr وtitle بالنص نفسه فاسم كل صورة
مكرر مرتين في شجرة وصول Word ‏5/5، وأزرار طوابع HTML أزواج مكررة
بلا aria-label.
"""
import io

from docx import Document
from PIL import Image

from document.exporters.html_export import _stamp_button
from document.word_generator import _set_alt_text


def _picture():
    doc = Document()
    buf = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buf, "PNG")
    buf.seek(0)
    return doc.add_picture(buf)


def test_docx_alt_descr_only_no_duplicate_title():
    pic = _picture()
    pic._inline.docPr.set("title", "عنوان قالب قديم")
    _set_alt_text(pic, "لقطة 1: شاشة الحاسبة")
    assert pic._inline.docPr.get("descr") == "لقطة 1: شاشة الحاسبة"
    assert pic._inline.docPr.get("title") is None


def test_stamp_button_aria_label_descriptive_and_context_unique():
    para = _stamp_button(65, "شرح الجمع")
    figure = _stamp_button(65, "لقطة الحاسبة بعد الجمع")
    assert 'aria-label="اقفز إلى لحظة 00:01:05 في التسجيل: شرح الجمع"' in para
    assert 'aria-label="اقفز إلى لحظة 00:01:05 في التسجيل: لقطة الحاسبة بعد الجمع"' in figure
    assert para != figure  # زوج اللحظة نفسها لم يعد مكرر الاسم


def test_stamp_button_without_context_still_named_and_invalid_empty():
    assert 'aria-label="اقفز إلى لحظة 00:00:05 في التسجيل"' in _stamp_button(5)
    assert _stamp_button(None) == ""
    assert _stamp_button(-1) == ""
