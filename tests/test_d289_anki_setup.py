"""D-289: تجهيز Anki بضغطة واحدة وبموافقة — كشف/بصمة/فشل/استئناف."""
import hashlib
import io
import json

import pytest

from core.anki_setup import (AnkiRelease, AnkiSetupError,
                             download_verified, ensure_anki_and_open,
                             find_anki, install_msi, pick_windows_msi)

MSI = b"fake-msi-bytes"
SHA = hashlib.sha256(MSI).hexdigest()


def _release(sha=SHA):
    return {"tag_name": "26.11", "assets": [
        {"name": "anki-26.11-windows-x64.msi",
         "browser_download_url": "https://example.invalid/anki.msi",
         "digest": f"sha256:{sha}", "size": len(MSI)},
        {"name": "anki-26.11-mac.dmg",
         "browser_download_url": "https://example.invalid/anki.dmg",
         "digest": f"sha256:{sha}", "size": 1}]}


def test_pick_official_windows_msi_with_digest():
    rel = pick_windows_msi(_release())
    assert rel.version == "26.11" and rel.sha256 == SHA
    assert rel.url.endswith("anki.msi")


def test_pick_refuses_release_without_digest():
    bad = _release()
    bad["assets"][0]["digest"] = ""
    with pytest.raises(AnkiSetupError):
        pick_windows_msi(bad)


def test_find_anki_in_localappdata(tmp_path):
    exe = tmp_path / "Programs" / "Anki" / "anki.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"x")
    assert find_anki(env={"LOCALAPPDATA": str(tmp_path), "PATH": ""}) == exe
    assert find_anki(env={"LOCALAPPDATA": str(tmp_path / "no"),
                          "PATH": ""}) is None


def test_download_verifies_and_resumes(tmp_path):
    rel = AnkiRelease("26.11", "https://example.invalid/anki.msi",
                      SHA, len(MSI))
    calls = []

    def opener(req, timeout=0):
        calls.append(req.full_url)
        return io.BytesIO(MSI)

    dest = download_verified(rel, tmp_path, opener=opener)
    assert dest.read_bytes() == MSI
    # استئناف: ملف مكتمل متحقق لا يُنزَّل ثانية
    assert download_verified(rel, tmp_path, opener=opener) == dest
    assert len(calls) == 1


def test_download_bad_hash_deletes_and_refuses(tmp_path):
    rel = AnkiRelease("26.11", "https://example.invalid/anki.msi",
                      "0" * 64, len(MSI))
    with pytest.raises(AnkiSetupError):
        download_verified(rel, tmp_path,
                          opener=lambda req, timeout=0: io.BytesIO(MSI))
    assert list(tmp_path.iterdir()) == []


def test_install_failure_is_arabic_and_harmless(tmp_path):
    class Proc:
        returncode = 1602  # رفض العميل صلاحيات ويندوز
    with pytest.raises(AnkiSetupError) as err:
        install_msi(tmp_path / "a.msi", runner=lambda *a, **k: Proc())
    assert "بطاقاتك محفوظة" in str(err.value)


def test_full_flow_installs_then_opens_cards(tmp_path):
    cards = tmp_path / "lesson.flashcards.csv"
    cards.write_text("#separator:Comma\nس,ج\n", encoding="utf-8")
    local = tmp_path / "local"
    opened = []

    def opener(req, timeout=0):
        if "api.github.com" in req.full_url:
            return io.BytesIO(json.dumps(_release()).encode())
        return io.BytesIO(MSI)

    def runner(cmd, **kw):
        exe = local / "Programs" / "Anki" / "anki.exe"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"x")

        class Proc:
            returncode = 0
        return Proc()

    exe = ensure_anki_and_open(
        cards, tmp_path / "cache", opener=opener, runner=runner,
        popen=lambda cmd: opened.append(cmd),
        env={"LOCALAPPDATA": str(local), "PATH": ""})
    assert exe.name == "anki.exe"
    assert opened and opened[0][1] == str(cards)
