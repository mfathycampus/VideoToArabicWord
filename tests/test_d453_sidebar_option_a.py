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
    # الحد الأدنى نفسه، مع نصوص طويلة ظاهرة داخل بطاقة الحالة.
    window.resize(720, 480)
    window.license_badge.setText("الترخيص: حتى 2027-12-31 — 365 يومًا")
    window.license_badge.setVisible(True)
    window.update_status.setText("تعذّر فحص التحديث — تحقق من الاتصال ثم حاول مرة أخرى")
    window.show()
    qapp.processEvents()

    card = window.sidebar_status_card
    assert window.privacy_header.parentWidget() is card
    assert window.license_badge.parentWidget() is card
    assert window.update_status.parentWidget() is card
    assert window.update_status.isVisible()
    assert window.update_check_button.property("sidebarAction") == "true"
    assert window.help_button.property("sidebarAction") == "true"
    assert "\n" not in window.help_button.text()
    assert window.help_button.accessibleName() == "المساعدة والدعم وحول معين"

    chain = [card, window.sidebar_divider_top, window.update_check_button,
             window.help_button, window.sidebar_divider_bottom,
             window.sidebar_version]
    for upper, lower in zip(chain, chain[1:]):
        assert upper.geometry().bottom() < lower.geometry().top(), (
            upper.objectName(), lower.objectName())
    sidebar = card.parentWidget()
    assert window.sidebar_version.geometry().bottom() <= sidebar.height()
    window.close()
