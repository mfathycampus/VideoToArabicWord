"""D-321: Enter يفعّل الزر/التبويب، محطات Tab مسماة بتركيز ظاهر،
وحوارات ملف عربية (لا Open/Cancel إنجليزية).

رُصد حيًا على v1.30.30 ‏(T-40): Enter لا يفتح «الإعدادات»، محطة Tab
مجموعة بلا اسم وبلا تركيز ظاهر، وحوار الملف Open/Cancel بالإنجليزية.
الجذور: Qt لا يفعّل QPushButton بـEnter خارج الحوارات (Space فقط)،
ولا نمط :focus للأزرار/منطقة التمرير في الثيم، ومنطقة التمرير محطة
Tab بلا اسم، وحوار الملف الأصلي يتبع لغة Windows لا لغة التطبيق.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _src(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_enter_activates_focused_button_app_wide():
    src = _src("ui/a11y.py")
    assert "Key.Key_Return" in src and "Key.Key_Enter" in src
    assert "isinstance(obj, QAbstractButton)" in src
    assert "obj.click()" in src


def test_scroll_area_tab_stop_is_named():
    src = _src("ui/a11y.py")
    assert "QScrollArea" in src
    assert "محتوى الصفحة القابل للتمرير" in src


def test_visible_focus_for_buttons_and_scroll_area():
    src = _src("ui/theme.py")
    assert "QPushButton:focus" in src
    assert "QScrollArea:focus" in src
    assert "QCheckBox:focus" in src


def test_file_dialogs_are_arabic_not_native_english():
    helper = _src("ui/file_dialogs.py")
    assert "DontUseNativeDialog" in helper
    assert 'setLabelText(QFileDialog.DialogLabel.Accept' in helper
    assert '"فتح"' in helper and '"إلغاء"' in helper
    # كل مواضع الاختيار تمر بالمساعد العربي، لا QFileDialog مباشرة.
    for rel in ("ui/main_window.py", "ui/jobs_panel.py",
                "ui/night_batch_dialog.py"):
        src = _src(rel)
        assert "QFileDialog.get" not in src, rel
        assert "file_dialogs" in src, rel
