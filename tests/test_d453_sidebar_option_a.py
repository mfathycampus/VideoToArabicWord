"""D-453: خيار أ المعتمد — بطاقة حالة وصفّا تنقّل بلا تداخل."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


def test_sidebar_option_a_layout_has_no_overlap(qapp, tmp_path):
    from config.settings import AppConfig
    from ui.main_window import MainWindow

    config = AppConfig()
    config.application.output_dir = tmp_path
    window = MainWindow(config)
    window.resize(1100, 760)
    window.show()
    qapp.processEvents()

    card = window.sidebar_status_title.parentWidget()
    assert window.privacy_header.parentWidget() is card
    assert window.license_badge.parentWidget() is card
    assert window.update_status.parentWidget() is card
    assert window.update_check_button.property("sidebarAction") == "true"
    assert window.help_button.property("sidebarAction") == "true"
    assert "\n" not in window.help_button.text()
    assert window.help_button.accessibleName() == "المساعدة والدعم وحول معين"

    # مناطق مستقلة بترتيب عمودي وفواصل حقيقية، لا نص خلف زر.
    assert card.geometry().bottom() < window.update_check_button.geometry().top()
    assert (window.update_check_button.geometry().bottom()
            < window.help_button.geometry().top())
    window.close()
