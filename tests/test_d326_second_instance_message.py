"""D-326/T-45: الفتح الثاني يعرض رسالة عربية صريحة ولا يختفي صامتًا.

حيًّا على v1.30.30: الفتح الثاني مُنع فعليًّا (نافذة واحدة) لكن بلا
أي رسالة كما يراها العميل — المنع كان سطر سجل فقط.
"""
import inspect

import app as app_module


def test_already_running_dialog_is_explicit_arabic():
    seen = []
    app_module._show_already_running_dialog(
        dialog=lambda parent, title, text: seen.append((parent, title, text)))
    assert len(seen) == 1
    parent, title, text = seen[0]
    assert parent is None
    assert title == "معين مفتوح أصلًا"
    assert "لم تُفتح نسخة ثانية" in text
    assert "شريط المهام" in text


def test_second_instance_path_shows_dialog_before_exit():
    source = inspect.getsource(app_module.main)
    guard_fail = source.index("if not guard.acquire():")
    dialog = source.index("_show_already_running_dialog()", guard_fail)
    exit_after = source.index("return 0", dialog)
    assert guard_fail < dialog < exit_after
