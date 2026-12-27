"""1.26.1: صيغةٌ يغيب اعتمادها الخارجي تقول ذلك — لا تختفي بصمت.

قبله: اختيار PDF بلا Word ولا LibreOffice، أو الشرائح بلا python-pptx،
يُرجع ``None`` فلا ملف ولا سبب خارج السجلّ التقني. الآن يُعلَّم المربّع
في الواجهة بسببه وأمر التثبيت، وتصل الملاحظة نفسها في نهاية المعالجة.
"""
import importlib.util
import os
from pathlib import Path

import pytest

import document.exporters as exporters
from document.exporters import pdf_export, pptx_export, unavailable_reason
from tests.test_exporters import _metadata, _plan


@pytest.fixture
def no_pdf_converter(monkeypatch):
    monkeypatch.setattr(pdf_export, "find_soffice", lambda: None)
    monkeypatch.setattr(pdf_export, "word_installed", lambda: False)


@pytest.fixture
def no_pptx(monkeypatch):
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name, *a: None if name == "pptx" else real(name, *a))


def _ctx(tmp_path):
    return exporters.ExportContext(plan=_plan(), metadata=_metadata(tmp_path),
                                   images_dir=tmp_path,
                                   base_path=tmp_path / "a.docx")


# ---- الفحص ----
def test_pdf_without_word_or_libreoffice_says_why(no_pdf_converter):
    reason = unavailable_reason("pdf")
    assert reason == pdf_export.INSTALL_HINT
    assert "LibreOffice" in reason


@pytest.mark.parametrize("found", ["soffice", "word"])
def test_pdf_is_available_with_either_converter(monkeypatch, found):
    monkeypatch.setattr(pdf_export, "find_soffice",
                        lambda: Path("/usr/bin/soffice") if found == "soffice" else None)
    monkeypatch.setattr(pdf_export, "word_installed", lambda: found == "word")
    assert unavailable_reason("PDF") == ""


def test_pptx_without_python_pptx_gives_the_install_command(no_pptx):
    reason = unavailable_reason(".pptx")
    assert reason == pptx_export.INSTALL_HINT
    assert "python-pptx" in reason


def test_formats_without_external_dependency_are_always_available():
    for name in ("html", "chapters", "study", "flashcards", "scorm"):
        assert unavailable_reason(name) == ""
    assert unavailable_reason("مجهولة")


def test_a_broken_check_does_not_block_the_export(monkeypatch):
    def broken():
        raise OSError("سجلّ ويندوز غير مقروء")

    monkeypatch.setattr(pdf_export.export, "unavailable_reason", broken)
    assert unavailable_reason("pdf") == ""


# ---- الإخراج ----
def test_unavailable_format_is_reported_not_failed(no_pdf_converter, tmp_path):
    failures: list = []
    unavailable: dict = {}
    written = exporters.write_exports(_ctx(tmp_path), ["pdf", "chapters"],
                                      failures=failures, unavailable=unavailable)
    assert unavailable == {"pdf": pdf_export.INSTALL_HINT}
    assert failures == []                      # غياب اعتماد ليس عطلًا
    assert [p.suffix for p in written] == [".txt"]   # الباقي يُكمَل


def test_replacement_exporter_without_requirement_is_not_skipped(
        no_pdf_converter, monkeypatch, tmp_path):
    """الشرط يخصّ المُصيِّر لا اسم الصيغة: بديلٌ بلا اعتماد يعمل."""
    called = []
    exporters._load_builtins()
    monkeypatch.setitem(exporters._REGISTRY, "pdf",
                        lambda ctx: called.append(1))
    unavailable: dict = {}
    exporters.write_exports(_ctx(tmp_path), ["pdf"], unavailable=unavailable)
    assert called and unavailable == {}


def test_pipeline_tells_the_user_why_a_format_is_missing(monkeypatch, tmp_path):
    from config.settings import AppConfig
    from core.pipeline_outputs import OutputsMixin

    def fake_write(ctx, formats, failures=None, unavailable=None,
                   failure_reasons=None, **_kw):
        unavailable["pptx"] = pptx_export.INSTALL_HINT
        return []

    monkeypatch.setattr(exporters, "write_exports", fake_write)

    class Host(OutputsMixin):
        def __init__(self):
            self.config = AppConfig()
            self.config.document.export_formats = ["pptx"]

    host = Host()
    host._write_exports(_plan(), _metadata(tmp_path), tmp_path,
                        tmp_path / "a.docx", None)
    notes = [n for n in host.last_notes if "شرائح العرض" in n]
    assert notes and "python-pptx" in notes[0]
    assert "تعذّر" not in notes[0]             # ليس عطلًا ولا يوصف كذلك


# ---- الواجهة ----
@pytest.fixture
def window(no_pdf_converter, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QApplication

    from config.settings import AppConfig
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    config.application.output_dir = tmp_path / "out"
    config.document.export_formats = ["pdf"]
    win = MainWindow(config, tmp_path / "config.json")
    app.processEvents()
    yield win
    win.dashboard.wait()
    win.close()


def test_unavailable_box_is_marked_with_reason_and_keeps_choice(window):
    box = window.export_checks["pdf"]
    assert "⚠" in box.text()
    assert "LibreOffice" in box.toolTip()
    # اختيار المعلّم المحفوظ لا يُمسح، والمربّع قابل للتغيير
    assert box.isChecked() and box.isEnabled()
    assert window.config.document.export_formats == ["pdf"]


def test_available_box_is_unmarked(window):
    assert "⚠" not in window.export_checks["html"].text()
