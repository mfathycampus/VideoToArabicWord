"""حارس نظام التصميم (خطة 2026-12-23، ui/DESIGN_SYSTEM.md).

يفشل عند أي خرق جديد حتى لا نعود للتعديلات المتفرقة: لون خارج
الثيم، خط أصغر من 12px أو بوحدة pt، قفل 🔒 وحده بدل شارة باقة،
أو تباين نص تحت AA.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"


def _ui_sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8")
            for p in sorted(UI.glob("*.py"))}


def test_no_hardcoded_colors_outside_theme():
    offenders = []
    for name, text in _ui_sources().items():
        if name == "theme.py":
            continue
        for match in re.finditer(r"#[0-9A-Fa-f]{3,8}\b", text):
            offenders.append(f"{name}: {match.group(0)}")
    assert not offenders, f"ألوان خارج الثيم: {offenders}"


def test_font_scale_px_only_and_minimum_12():
    offenders = []
    for name, text in _ui_sources().items():
        for size, unit in re.findall(r"font-size:\s*(\d+)(px|pt)", text):
            if unit != "px" or int(size) < 12:
                offenders.append(f"{name}: {size}{unit}")
    assert not offenders, f"خطوط خارج المقياس: {offenders}"


def test_no_lock_icon_alone_instead_of_plan_badge():
    offenders = [name for name, text in _ui_sources().items()
                 if "🔒" in text]
    assert not offenders, f"قفل بدل شارة باقة في: {offenders}"


def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
              for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_text_contrast_meets_aa():
    from ui import theme

    pairs = [
        (theme.INK, theme.BACKGROUND),
        (theme.MUTED, theme.BACKGROUND),
        (theme.ACCENT, theme.BACKGROUND),
        ("#FFFFFF", theme.ACCENT),
        (theme.WARNING, theme.WARNING_BG),
        (theme.DANGER, theme.BACKGROUND),
        (theme.SUCCESS, theme.BACKGROUND),
        (theme.ON_INK, theme.INK),
    ]
    weak = [(a, b, round(_contrast(a, b), 2)) for a, b in pairs
            if _contrast(a, b) < 4.5]
    assert not weak, f"تباين تحت AA: {weak}"


def test_design_tokens_exist():
    from ui import theme

    assert theme.FONT_CAPTION >= 12
    assert theme.MIN_TARGET_HEIGHT >= 32
    assert 150 <= theme.MOTION_MS <= 250
    assert theme.PLAN_BADGE
