"""رفع الإصدار التلقائي يكتب الرقم ومدخل CHANGELOG معًا."""
from __future__ import annotations

import importlib.util
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "bump_release", ROOT / "scripts" / "bump_release.py")
bump_release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bump_release)


def _fixture(tmp_path: Path) -> Path:
    (tmp_path / "version.py").write_text(
        'APP_VERSION = "1.29.9"\n', encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text(
        "## 1.29.9 — سابق\n\n- شيء.\n", encoding="utf-8")
    return tmp_path


def test_bump_writes_version_and_changelog_entry_together(tmp_path):
    root = _fixture(tmp_path)
    assert bump_release.bump(root, "1.29.10", "اليوم العاشر", date(2026, 12, 23))
    assert 'APP_VERSION = "1.29.10"' in (root / "version.py").read_text(
        encoding="utf-8")
    headings = re.findall(r"^## (\d+\.\d+\.\d+)",
                          (root / "CHANGELOG.md").read_text(encoding="utf-8"),
                          re.M)
    assert headings[0] == "1.29.10"
    assert "اليوم العاشر" in (root / "CHANGELOG.md").read_text(encoding="utf-8")


def test_bump_is_idempotent_and_never_duplicates_the_entry(tmp_path):
    root = _fixture(tmp_path)
    bump_release.bump(root, "1.29.10", "اليوم العاشر", date(2026, 12, 23))
    assert not bump_release.bump(root, "1.29.10", "أخرى", date(2026, 12, 23))
    log = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert log.count("## 1.29.10") == 1


def test_build_workflow_uses_the_bump_script_and_commits_both_files():
    workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text(
        encoding="utf-8")
    assert "scripts/bump_release.py" in workflow
    assert "git add version.py CHANGELOG.md" in workflow
