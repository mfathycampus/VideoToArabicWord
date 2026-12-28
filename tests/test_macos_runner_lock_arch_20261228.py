"""اختبار قبول D-404 (2026-12-28): عدّاء macOS يجب أن تطابق معماريته
عجلات ملف القفل. cryptography==50.0.2 وonnxruntime==1.31.1 بلا أي
wheel لـmacOS x86_64 (تحقق حي بـpip download --platform macosx_*_x86_64:
«No matching distribution»)، فعدّاء Intel يسقط في pip install خلال
ثوانٍ (PR #141: macos failure بعد 27 ثانية مرتين). البناء يكون arm64.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_macos_runner_is_arm64_not_intel():
    build = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    lock = (ROOT / "requirements.lock.txt").read_text(encoding="utf-8")
    # شرط القفل الذي يجعل Intel مستحيلًا ما زال قائمًا
    assert re.search(r"^cryptography==50\.", lock, re.M)
    assert re.search(r"^onnxruntime==1\.31\.", lock, re.M)
    macos_job = build.split("\n  macos:", 1)[1]
    runs_on = re.search(r"runs-on:\s*(\S+)", macos_job).group(1)
    assert "intel" not in runs_on, f"عدّاء Intel بلا عجلات قفل: {runs_on}"
    assert runs_on in {"macos-15", "macos-26", "macos-latest"}
    assert "macos-x86_64.dmg" not in macos_job
