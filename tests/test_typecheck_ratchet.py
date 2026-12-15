"""مسنّنة فحص الأنواع: لا تمرّ زيادة، ولا يمرّ تحسّن غير محفوظ."""
from collections import Counter

from tools.typecheck import ERROR_LINE, compare


def test_new_error_in_known_file_is_worse():
    worse, better = compare(Counter({"ui/a.py": 3}), {"ui/a.py": 2})
    assert worse == [("ui/a.py", 2, 3)] and not better


def test_error_in_clean_file_is_worse():
    worse, _ = compare(Counter({"core/new.py": 1}), {"ui/a.py": 2})
    assert ("core/new.py", 0, 1) in worse


def test_fixed_errors_are_reported_as_better():
    worse, better = compare(Counter({"ui/a.py": 1}), {"ui/a.py": 2,
                                                       "core/b.py": 4})
    assert not worse
    assert better == [("core/b.py", 4, 0), ("ui/a.py", 2, 1)]


def test_error_line_matches_both_path_styles():
    for line in ("ui/main_window.py:12: error: x  [attr-defined]",
                 "ui\\main_window.py:12:5: error: x  [attr-defined]"):
        assert ERROR_LINE.match(line)
    assert not ERROR_LINE.match("ui/main_window.py:12: note: y")


def test_windows_only_modules_declare_their_platform():
    """فحص linux يتخطّاها بهذا التأكيد وحده؛ بدونه تعود أخطاؤها الكاذبة."""
    from pathlib import Path

    from tools.typecheck import ROOT, WINDOWS_ONLY

    for rel in WINDOWS_ONLY:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert 'assert sys.platform == "win32"' in text, rel
