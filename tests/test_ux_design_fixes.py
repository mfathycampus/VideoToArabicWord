"""مراجعة تصميم المشروع 2026-12-23: قصّ أفقي، إحصاءات طاغية،
مداخل مصدر متساوية، مصطلحات تقنية للعميل."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from config.settings import AppConfig  # noqa: E402


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    from ui.main_window import MainWindow
    config = AppConfig()
    config.application.output_dir = tmp_path / "out"
    config.recording.output_dir = tmp_path / "recordings"
    win = MainWindow(config, tmp_path / "config.json")
    win.dashboard.wait()
    yield win
    win.dashboard.wait()
    win.close()


def test_no_horizontal_clipping_at_narrow_width(app, window):
    """المحتوى لا يتجاوز عرض منطقة العرض عند 900 و1200."""
    for width in (900, 1200):
        window.resize(width, 760)
        window.show()
        for index in (0, 1):
            window.show_page(index)
            app.processEvents()
            page = window.pages.widget(index)
            inner = page.widget()
            widest = sorted(
                inner.findChildren(QWidget),
                key=lambda w: w.minimumSizeHint().width(),
                reverse=True)[:8]
            detail = "; ".join(
                f"{type(w).__name__}:{w.minimumSizeHint().width()}:"
                f"{getattr(w, 'text', lambda: '')()[:40]!r}"
                for w in widest)
            assert inner.minimumSizeHint().width() <= page.viewport().width() + 2, (
                f"قصّ أفقي عند {width} صفحة {index}: "
                f"{inner.minimumSizeHint().width()} > {page.viewport().width()} "
                f"| widest: {detail}")


def test_export_and_toggles_use_grids(app, window):
    # ثماني صيغ موزعة على أكثر من صف (صفحة الإعدادات ظاهرة للقياس)
    window.resize(900, 760)
    window.show()
    window.show_page(1)
    app.processEvents()
    rows = {window.export_checks[k].geometry().y()
            for k in window.export_checks}
    assert len(rows) >= 2


def test_dashboard_collapsed_by_default(window):
    assert not window.dashboard.toggle.isChecked()
    assert not window.dashboard.content.isVisibleTo(window.dashboard)


def test_primary_source_and_start_hint(window):
    assert window.browse_button.property("sourcePrimary") == "true"
    assert "اختر" in window.start_button.toolTip()


def test_customer_language_no_technical_terms(window):
    texts = [window.beam_combo.itemText(i)
             for i in range(window.beam_combo.count())]
    texts += [window.model_combo.itemText(i)
              for i in range(window.model_combo.count())]
    texts.append(window.ocr_check.text())
    texts.append(window.engine_note.text())
    joined = " ".join(texts)
    for term in ("فكّ التشفير", "بحث شعاعي", "جشع", "OCR", "PyTorch",
                 "large-v3", "medium", "small"):
        assert term not in joined, term
