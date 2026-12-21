"""``tools/eval_redaction.py`` — قياس الطمس على شاشات اصطناعية.

الذراع oracle (كلمات الرسم نفسها) تُختبر دائمًا: هي حدّ الكاشف الأعلى، وأيّ
تراجعٍ فيها عطلٌ في ``video/redact`` أو ``video/sensitive`` لا في OCR. ذراع
Tesseract تُختبر على شاشة نظيفة كبيرة الخطّ فقط، حيث يُتوقَّع طمسٌ كامل.
"""
from __future__ import annotations

import pytest

from tools import eval_redaction as ev


def _small_matrix():
    return ev.build_matrix(seed=7, sizes=(14,), blurs=(0.0,), themes=("light",))


def test_matrix_is_reproducible_and_covers_every_kind():
    first = _small_matrix()
    again = _small_matrix()
    assert [t.text for t in first[0][0].targets] == [t.text for t in again[0][0].targets]
    kinds = {t.kind for screen, _ in first for t in screen.targets}
    assert kinds == set(ev.KINDS)
    assert {s.login for s, _ in first if s.name.startswith(("login", "notlogin"))} == {
        True, False}


def test_coverage_is_area_based_and_honours_the_blur_padding():
    target = (100.0, 100.0, 50.0, 10.0)
    assert ev.coverage(target, []) == 0.0
    assert ev.coverage(target, [{"left": 100, "top": 100, "width": 50, "height": 10}]) == 1.0
    half = ev.coverage(target, [{"left": 100, "top": 100, "width": 22, "height": 10}])
    assert 0.4 < half < 0.7                     # 22 + هامش 3 ≈ نصف العرض
    # ‏``blur_boxes`` يوسّع بـ PAD: مستطيلٌ ينقص بكسلين ما زال يغطّي.
    assert ev.coverage(target, [{"left": 102, "top": 102, "width": 46, "height": 6}]) == 1.0


def test_oracle_arm_hides_every_latin_and_arabic_target(tmp_path):
    report = ev.evaluate(_small_matrix(), None, tmp_path, log=lambda *_: None)
    oracle = report["oracle"]
    assert oracle["recall_latin"] == 1.0
    assert oracle["by_kind"]["name_ar"] == 1.0       # أُغلقت فجوة العربية في تدقيق اليوم 2
    assert oracle["login_recall"] == 1.0 and oracle["login_false_alarm"] == 0.0
    assert "ocr" not in report


def test_a_detector_regression_shows_up_as_a_named_false_negative(tmp_path, monkeypatch):
    from video import sensitive

    monkeypatch.setattr(sensitive, "_continues", lambda prev, token: False)
    monkeypatch.setattr(sensitive, "_PATH", sensitive.re.compile(r"(?!x)x"))
    report = ev.evaluate(_small_matrix(), None, tmp_path, log=lambda *_: None)
    missed = {fn["kind"] for fn in report["oracle"]["false_negatives"]}
    assert "path" in missed


def test_ocr_arm_separates_reading_misses_from_detector_misses(tmp_path):
    """OCR مزيّف يقرأ كل شيء إلا ذيل الرابط: الفائت يُنسب إلى القراءة.

    كان البريد هو المثال، لكن استنتاج الوسم/الأفاتار صار يغطيه ولو لم
    يُقرأ (إصلاحات قسم د) فلم يعد فائت قراءةٍ صافيًا.
    """
    matrix = _small_matrix()
    by_path = {}
    for screen, _image in matrix:
        by_path[f"{screen.name}.png"] = screen

    def fake_ocr(path):
        screen = by_path[path.name]
        words = [w for w in screen.words if "://" not in w["text"]
                 and "/course/" not in w["text"]]
        return "\n".join(w["text"] for w in words), words

    report = ev.evaluate(matrix, fake_ocr, tmp_path, log=lambda *_: None)
    assert report["ocr"]["by_kind"]["url_tail"] == 0.0
    missed = [fn for fn in report["ocr"]["false_negatives"]
              if fn["kind"] == "url_tail"]
    assert missed and report["missed_because_of_ocr"] >= len(missed)
    assert not list(tmp_path.glob("*.png"))          # الصور لا تبقى بلا --save-misses


def test_tesseract_hides_everything_latin_on_a_clean_large_screen(tmp_path, tesseract):
    from video.ocr import extract_text_and_words

    matrix = [ev.build_gradebook(24, 0.0, "light", ev.random.Random(3))]
    report = ev.evaluate(matrix, extract_text_and_words, tmp_path, log=lambda *_: None)
    assert report["ocr"]["recall_latin"] == 1.0, report["ocr"]["false_negatives"]


def test_without_libraqm_arabic_is_drawn_unshaped_instead_of_crashing(tmp_path, monkeypatch):
    """Pillow على مشغّلات ويندوز في CI بلا libraqm: ``direction="rtl"`` يرمي
    KeyError فسقطت المصفوفة كلها. بلاها يُرسم العربي بلا تشكيل ويُقاس الباقي."""
    monkeypatch.setattr(ev, "_HAS_RAQM", False)
    report = ev.evaluate(_small_matrix(), None, tmp_path, log=lambda *_: None)
    assert report["arabic_shaped"] is False
    assert report["oracle"]["recall_latin"] == 1.0
