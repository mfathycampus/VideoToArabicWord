"""D-474: زر البدء ثابت ظاهر بلا تمرير والخدمات الخمس واضحة.

عيب حي 2026-12-31 في v1.30.46: بعد اختيار الفيديو كان زر
«ابدأ المعالجة» أسفل منطقة التمرير فدور عليه محمد، وتوزيع
الخدمات تحت منطقة الاختيار غير واضح. التصميم المعتمد: شريط
سفلي ثابت خارج QScrollArea وخدمات 3+2 بعنوان ووصف و«ابدأ الخدمة».
"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")


@pytest.fixture(scope="module")
def app():
    from PyQt6.QtWidgets import QApplication

    application = QApplication.instance() or QApplication([])
    yield application


@pytest.fixture
def window(app):
    from config.settings import AppConfig
    from ui.main_window import MainWindow

    win = MainWindow(AppConfig())
    win.show()
    yield win
    win.close()
    app.processEvents()


@pytest.mark.parametrize("size", [(900, 560), (1280, 860)])
def test_start_button_visible_without_scrolling(app, window, size, tmp_path,
                                               monkeypatch):
    import core.batch

    monkeypatch.setattr(core.batch, "probe_source_content",
                        lambda *a, **k: (None, 60.0))
    window.resize(*size)
    window.show_page(0)
    app.processEvents()

    home_scroll = window.pages.widget(0)
    assert not home_scroll.isAncestorOf(window.start_button), (
        "زر البدء رجع داخل منطقة التمرير")
    assert window.sticky_action_bar.isVisible()
    assert window.start_button.isVisible()
    # الزر داخل حدود النافذة فعليًا بلا أي تمرير.
    pos = window.start_button.mapTo(window, window.start_button.rect().topLeft())
    assert 0 <= pos.y() and pos.y() + window.start_button.height() <= window.height()

    good = tmp_path / "lesson.mp4"
    good.write_bytes(b"x" * 10)
    assert window._set_source(good, audio_only=False) is True
    app.processEvents()
    assert window.start_button.isEnabled() and window.start_button.isVisible()
    assert "تم اختيار ملف" in window.readiness_hint.text()
    assert window.browse_button.text() == "اختيار فيديو آخر…"

    window.show_page(1)
    app.processEvents()
    assert not window.sticky_action_bar.isVisible(), (
        "شريط البدء يظهر في الإعدادات")
    window.show_page(0)
    app.processEvents()
    assert window.sticky_action_bar.isVisible()


def test_five_services_clear_and_balanced(app, window):
    from PyQt6.QtWidgets import QLabel

    labels = {lbl.text() for lbl in window.findChildren(QLabel)}
    assert "أو اختر خدمة أخرى" in labels
    assert "اضغط أي خدمة لتبدأ مباشرة" in labels
    services = [window.batch_button, window.record_button,
                window.screen_guide_button, window.night_batch_button]
    # زر الصوت بلا مرجع محفوظ؛ يُوجد بنصه.
    from PyQt6.QtWidgets import QPushButton

    audio = [b for b in window.findChildren(QPushButton)
             if b.text().startswith("ملف صوتي")]
    assert len(audio) == 1
    services.append(audio[0])
    for btn in services:
        assert "ابدأ الخدمة" in btn.text(), btn.text()
        assert len(btn.text().splitlines()) >= 3, btn.text()
        assert btn.minimumHeight() >= 74
    # الصف الثاني بعرضين متساويين تقريبًا: سجّلني والدفعات الليلية.
    window.resize(1280, 860)
    app.processEvents()
    assert abs(window.screen_guide_button.width()
               - window.night_batch_button.width()) <= 2


def test_large_second_row_output_and_open_hint_fully_visible(app, window):
    """مراجعة مستقلة FAIL: الصف الثاني والحفظ والتلميح كانوا مقصوصين."""
    window.resize(1280, 860)
    window.show_page(0)
    app.processEvents()
    for widget in (window.screen_guide_button, window.night_batch_button,
                   window.output_label, window.open_hint_label):
        top = widget.mapTo(window, widget.rect().topLeft())
        assert top.y() + widget.height() <= window.height(), (
            f"{widget} مقصوص أسفل النافذة")
    assert window.open_hint_label.height() >= 28


def test_small_open_hint_has_bottom_margin(app, window):
    """إعادة مراجعة: تلميح الفتح في الصغير كان ملتصقًا بالحافة."""
    window.resize(900, 560)
    window.show_page(0)
    app.processEvents()
    hint = window.open_hint_label
    bottom = hint.mapTo(window, hint.rect().bottomLeft()).y()
    assert hint.height() >= 28
    assert window.height() - bottom >= 4, "تلميح فتح المستند مقصوص الهامش"
