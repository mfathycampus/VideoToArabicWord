"""D-237: تلميح PDF يقول «Word أو LibreOffice» لا LibreOffice وحده.

حيًّا على v1.30.29 خرج PDF عبر Microsoft Word وLibreOffice غائب،
بينما تلميح الواجهة كان يقول «يحتاج LibreOffice مثبَّتًا… غيابه
يتخطّى هذه الصيغة» — رسالة عميل مضللة. المنطق نفسه كان سليمًا
(``convert`` يجرّب LibreOffice ثم Word، و``unavailable_reason``
يسأل عنهما معًا)؛ العيب في الصياغات الموجهة للعميل، فيحرسها هذا
الاختبار، ويثبت محاكاة غياب الاثنين معًا (تخطٍّ/رسالة صريحة تسمي
الاثنين) ووجود أيٍّ منهما وحده (متاح).
"""
import zipfile
from pathlib import Path

import pytest

from document.exporters import pdf_export, unavailable_reason

ROOT = Path(__file__).resolve().parent.parent

#: صياغات مضللة لا يجوز أن تعود في أي سطح موجه للعميل.
FORBIDDEN = (
    "يحتاج LibreOffice مثبَّتًا",
    "pdf يحتاج LibreOffice،",
    "ثبّت LibreOffice ثم أعد المعالجة",
    "تحقّق من تثبيت LibreOffice ثم",
    "يحتاج LibreOffice و``pptx``",
)
CUSTOMER_SURFACES = (
    "ui/main_window.py",
    "tools/run_pipeline.py",
    "document/exporters/pdf_export.py",
    "config/settings.py",
)


def test_no_customer_surface_claims_libreoffice_alone():
    for rel in CUSTOMER_SURFACES:
        text = (ROOT / rel).read_text(encoding="utf-8")
        for phrase in FORBIDDEN:
            assert phrase not in text, f"{rel}: {phrase}"


def test_ui_pdf_tip_names_word_or_libreoffice_and_both_absent():
    # مصدر التلميح نفسه يُفحص دائمًا؛ استيراد الواجهة يحتاج مكتبات Qt
    # نظامية قد تغيب عن بيئة الاختبار المحلية (libEGL) فلا يُسقط الفحص.
    source = (ROOT / "ui/main_window.py").read_text(encoding="utf-8")
    assert "يحتاج Microsoft Word أو LibreOffice مثبَّتًا" in source
    assert "غيابهما معًا يتخطّى هذه الصيغة" in source
    try:
        from ui.main_window import MainWindow
    except ImportError as exc:
        pytest.skip(f"Qt غير متاحة في هذه البيئة: {exc}")

    tip = dict((key, tip) for key, _label, tip in MainWindow.EXPORT_CHOICES)["pdf"]
    assert "Microsoft Word أو LibreOffice" in tip
    assert "غيابهما معًا يتخطّى هذه الصيغة" in tip


@pytest.mark.parametrize("soffice,word", [(True, False), (False, True),
                                          (True, True)])
def test_pdf_available_with_either_converter(monkeypatch, soffice, word):
    monkeypatch.setattr(pdf_export, "find_soffice",
                        lambda: Path("/usr/bin/soffice") if soffice else None)
    monkeypatch.setattr(pdf_export, "word_installed", lambda: word)
    assert unavailable_reason("pdf") == ""


def test_pdf_absent_both_names_both_and_free_option(monkeypatch):
    monkeypatch.setattr(pdf_export, "find_soffice", lambda: None)
    monkeypatch.setattr(pdf_export, "word_installed", lambda: False)
    reason = unavailable_reason("pdf")
    assert reason == pdf_export.INSTALL_HINT
    assert "Microsoft Word" in reason and "LibreOffice" in reason
    assert "مجاني" in reason


def _valid_docx(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<w:document/>")
    return path


def test_convert_with_neither_converter_skips_without_pdf(monkeypatch, tmp_path):
    """محاكاة غياب الاثنين: تخطٍّ صريح بلا ملف وبلا مساس بسابق صالح."""
    monkeypatch.setattr(pdf_export, "find_soffice", lambda: None)
    monkeypatch.setattr(pdf_export, "convert_with_word",
                        lambda docx, target: None)
    docx = _valid_docx(tmp_path / "a.docx")
    previous = tmp_path / "a.pdf"
    previous.write_bytes(b"%PDF-1.4 previous %%EOF")
    assert pdf_export.convert(docx, tmp_path) is None
    assert previous.read_bytes() == b"%PDF-1.4 previous %%EOF"


def test_pdf_only_absent_both_error_names_both_remedies(monkeypatch, tmp_path):
    monkeypatch.setattr(pdf_export, "find_soffice", lambda: None)
    monkeypatch.setattr(pdf_export, "word_installed", lambda: False)
    target = tmp_path / "a.docx"
    target.write_bytes(b"stale")
    with pytest.raises(pdf_export.PdfOnlyError) as excinfo:
        pdf_export.generate_pdf_only(None, None, tmp_path, target, None)
    message = str(excinfo.value)
    assert "Microsoft Word" in message and "LibreOffice" in message
    assert "ثبّت Microsoft Word أو LibreOffice" in message
    assert not target.exists()          # لا Word بديل يُسلَّم
