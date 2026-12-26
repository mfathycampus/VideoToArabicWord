"""D-272 — صياغة عدد نتائج بحث HTML عربيًّا لكل الأعداد.

العيب الحي (الجهاز الثالث، v1.30.29، 2026-12-26 18:43–18:47 الرياض):
بحث «حفظ» قال «مطابقات في 3 فقرة» — جمع قلّة 3–10 يأخذ «فقرات»،
والمفرد والمثنى لهما صيغتهما، وما فوق العشرة يعود للمفرد المنصوب.
الاختبار ينفّذ دالة الصياغة نفسها من JS المصدَّر بـNode، لا يطابق نصًّا.
"""
import json
import re
import shutil
import subprocess

import pytest

from document.exporters.html_export import _JS

CASES = {
    0: "لا نتائج.",
    1: "مطابقات في فقرة واحدة",
    2: "مطابقات في فقرتين",
    3: "مطابقات في 3 فقرات",
    7: "مطابقات في 7 فقرات",
    10: "مطابقات في 10 فقرات",
    11: "مطابقات في 11 فقرة",
    99: "مطابقات في 99 فقرة",
    100: "مطابقات في 100 فقرة",
    101: "مطابقات في 101 فقرة",
    102: "مطابقات في 102 فقرة",
    103: "مطابقات في 103 فقرات",
    110: "مطابقات في 110 فقرات",
    111: "مطابقات في 111 فقرة",
    200: "مطابقات في 200 فقرة",
    203: "مطابقات في 203 فقرات",
}


def _hits_note_fn() -> str:
    m = re.search(r"function hitsNote\(hits\)\{.*?\n  \}", _JS, re.S)
    assert m, "دالة hitsNote غير موجودة في JS المصدَّر"
    return m.group(0)


@pytest.mark.skipif(shutil.which("node") is None, reason="node غير متاح")
def test_search_note_arabic_plural_all_counts():
    counts = sorted(CASES)
    script = (
        _hits_note_fn()
        + f"\nconsole.log(JSON.stringify({counts}.map(hitsNote)));"
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert out.returncode == 0, out.stderr
    got = dict(zip(counts, json.loads(out.stdout)))
    assert got == CASES


def test_old_broken_phrasing_gone():
    assert "hits ? ('مطابقات في '" not in _JS
    assert "note.textContent = hitsNote(hits);" in _JS
