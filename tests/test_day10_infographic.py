"""اليوم العاشر — الإنفوجرافيك فقط: حذف القديم بعد نجاح الجديد، كتابة
ذرّية، رابط رمزي/مسار، تنقية/تمويه، فيض PNG، أسماء متصادمة.

رسم PNG الفعلي يحتاج Qt؛ حيث تغيب يُتخطّى اختباره صراحة ولا يُدّعى.
بقية المسارات (نشر/تنظيف/تنقية) تُختبر برسم مُستبدَل عند الحاجة.
"""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from screenguide import infographic
from screenguide.infographic import (
    Poster,
    PosterStep,
    _chip_rows,
    _footer_stacked,
    marked,
    poster_html,
    write_infographics,
)


def poster(title="حفظ الملف", steps=2, **kwargs) -> Poster:
    return Poster(title=title,
                  steps=[PosterStep(i + 1, f"اضغط على «زر {i + 1}».")
                         for i in range(steps)],
                  **kwargs)


def guide_with(tmp_path: Path, posters):
    """دليل وهمي: رحلاته ملصقات جاهزة عبر poster_for مستبدَلة."""
    journeys = [SimpleNamespace(poster=p) for p in posters]
    return SimpleNamespace(folder=tmp_path, journeys=lambda: journeys)


@pytest.fixture
def fake_poster_for(monkeypatch):
    monkeypatch.setattr("screenguide.guide.poster_for",
                        lambda guide, journey, **_kw: journey.poster)


def folder_of(tmp_path: Path) -> Path:
    return tmp_path / "infographics"


# ------------------------------------------------- القديم لا يموت قبل الجديد
def test_failure_building_a_poster_keeps_old_outputs(tmp_path, monkeypatch):
    folder = folder_of(tmp_path)
    folder.mkdir()
    (folder / "قديم.html").write_text("old-html", encoding="utf-8")
    (folder / "قديم.png").write_bytes(b"old-png")

    def boom(guide, journey):
        raise RuntimeError("انكسر البناء")

    monkeypatch.setattr("screenguide.guide.poster_for", boom)
    logs = []
    written = write_infographics(guide_with(tmp_path, [poster()]),
                                 log=logs.append)
    assert written == []
    assert (folder / "قديم.html").read_text(encoding="utf-8") == "old-html"
    assert (folder / "قديم.png").read_bytes() == b"old-png"
    assert any("لم تُنظَّف" in line for line in logs)


def test_html_write_failure_keeps_the_old_pair(tmp_path, monkeypatch,
                                               fake_poster_for):
    folder = folder_of(tmp_path)
    folder.mkdir()
    (folder / "حفظ الملف.html").write_text("old-html", encoding="utf-8")
    (folder / "حفظ الملف.png").write_bytes(b"old-png")
    monkeypatch.setattr(infographic, "_qt_ready", lambda: True)
    monkeypatch.setattr(infographic, "render_png",
                        lambda p, path, **kw: Path(path).write_bytes(b"new")
                        or Path(path))

    def fail_html(path, content, encoding="utf-8"):
        if str(path).endswith(".html"):
            raise OSError("امتلأ القرص")
        return Path(path).write_text(content, encoding=encoding) or Path(path)

    monkeypatch.setattr("document.privacy.atomic_write_text", fail_html)
    logs = []
    written = write_infographics(guide_with(tmp_path, [poster()]),
                                 log=logs.append)
    assert written == []
    assert (folder / "حفظ الملف.html").read_text(encoding="utf-8") == "old-html"
    assert (folder / "حفظ الملف.png").read_bytes() == b"old-png"
    assert not list(folder.glob(".infographic-*"))  # لا مرحلي متروك
    assert any("بقي السابق" in line for line in logs)


def test_png_failure_publishes_html_and_drops_stale_png(
        tmp_path, monkeypatch, fake_poster_for):
    folder = folder_of(tmp_path)
    folder.mkdir()
    (folder / "حفظ الملف.png").write_bytes(b"old-png")
    monkeypatch.setattr(infographic, "_qt_ready", lambda: True)

    def fail_render(p, path, **kw):
        raise OSError("لا بيئة رسم")

    monkeypatch.setattr(infographic, "render_png", fail_render)
    logs = []
    written = write_infographics(guide_with(tmp_path, [poster()]),
                                 log=logs.append)
    assert [p.suffix for p in written] == [".html"]
    assert not (folder / "حفظ الملف.png").exists()  # لا قديم بجانب جديد
    assert any("كُتب HTML فقط" in line for line in logs)


def test_no_qt_writes_html_only_and_says_so(tmp_path, monkeypatch,
                                            fake_poster_for):
    monkeypatch.setattr(infographic, "_qt_ready", lambda: False)
    logs = []
    written = write_infographics(guide_with(tmp_path, [poster()]),
                                 log=logs.append)
    assert [p.suffix for p in written] == [".html"]
    assert any("HTML فقط" in line for line in logs)


def test_stale_generated_removed_but_user_file_kept(
        tmp_path, monkeypatch, fake_poster_for):
    monkeypatch.setattr(infographic, "_qt_ready", lambda: False)
    write_infographics(guide_with(tmp_path, [poster("إجراء أول")]))
    folder = folder_of(tmp_path)
    (folder / "ملاحظاتي.html").write_text("mine", encoding="utf-8")
    # إعادة توليد بإجراء مختلف: القديم المولَّد يزول، وملف المستخدم يبقى.
    written = write_infographics(guide_with(tmp_path, [poster("إجراء ثانٍ")]))
    assert [p.name for p in written] == ["إجراء ثانٍ.html"]
    assert not (folder / "إجراء أول.html").exists()
    assert (folder / "ملاحظاتي.html").read_text(encoding="utf-8") == "mine"


def test_legacy_outputs_without_manifest_are_cleaned(
        tmp_path, monkeypatch, fake_poster_for):
    folder = folder_of(tmp_path)
    folder.mkdir()
    (folder / "من إصدار قديم.html").write_text("old", encoding="utf-8")
    (folder / "من إصدار قديم.png").write_bytes(b"old")
    monkeypatch.setattr(infographic, "_qt_ready", lambda: False)
    write_infographics(guide_with(tmp_path, [poster()]))
    assert not (folder / "من إصدار قديم.html").exists()
    assert not (folder / "من إصدار قديم.png").exists()


def test_corrupt_manifest_deletes_nothing(tmp_path, monkeypatch,
                                          fake_poster_for):
    folder = folder_of(tmp_path)
    folder.mkdir()
    (folder / ".maeen-infographics.json").write_text("{تالف", encoding="utf-8")
    (folder / "ربما ملفي.html").write_text("mine?", encoding="utf-8")
    monkeypatch.setattr(infographic, "_qt_ready", lambda: False)
    logs = []
    write_infographics(guide_with(tmp_path, [poster()]), log=logs.append)
    assert (folder / "ربما ملفي.html").exists()
    assert any("تالف" in line for line in logs)


def test_empty_guide_removes_old_and_says_so(tmp_path, monkeypatch,
                                             fake_poster_for):
    monkeypatch.setattr(infographic, "_qt_ready", lambda: False)
    write_infographics(guide_with(tmp_path, [poster()]))
    logs = []
    written = write_infographics(
        guide_with(tmp_path, [poster(steps=0)]), log=logs.append)
    assert written == []
    assert not list(folder_of(tmp_path).glob("*.html"))
    assert any("لا إجراءات" in line for line in logs)


def test_manifest_cannot_point_outside_the_folder(tmp_path, monkeypatch,
                                                  fake_poster_for):
    outside = tmp_path / "خارجي.html"
    outside.write_text("keep", encoding="utf-8")
    folder = folder_of(tmp_path)
    folder.mkdir()
    (folder / ".maeen-infographics.json").write_text(
        json.dumps({"files": ["../خارجي.html", "/etc/passwd.html"]}),
        encoding="utf-8")
    monkeypatch.setattr(infographic, "_qt_ready", lambda: False)
    write_infographics(guide_with(tmp_path, [poster()]))
    assert outside.read_text(encoding="utf-8") == "keep"


# ------------------------------------------------------- رابط رمزي ومسار
def test_symlinked_infographics_folder_is_not_followed(
        tmp_path, monkeypatch, fake_poster_for):
    outside = tmp_path / "outside"
    outside.mkdir()
    guide_folder = tmp_path / "guide"
    guide_folder.mkdir()
    try:
        os.symlink(outside, guide_folder / "infographics",
                   target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("إنشاء رابط رمزي غير متاح في هذه البيئة")
    guide = guide_with(guide_folder, [poster()])
    logs = []
    assert write_infographics(guide, log=logs.append) == []
    assert list(outside.iterdir()) == []  # لم يُكتب شيء خارج الدليل
    assert any("رابط رمزي" in line for line in logs)


def test_traversal_title_stays_inside_the_folder(tmp_path, monkeypatch,
                                                 fake_poster_for):
    monkeypatch.setattr(infographic, "_qt_ready", lambda: False)
    written = write_infographics(
        guide_with(tmp_path, [poster("../../شرير"), poster("C:\\Windows\\x")]))
    folder = folder_of(tmp_path)
    assert written
    assert all(p.parent == folder for p in written)
    assert not (tmp_path / "شرير.html").exists()


# ------------------------------------------------------------ أسماء متصادمة
def test_colliding_names_never_overwrite_each_other(
        tmp_path, monkeypatch, fake_poster_for):
    monkeypatch.setattr(infographic, "_qt_ready", lambda: False)
    titles = ["Save", "save", "SAVE", "حفظ الملف", "حفظ الملف",
              "CON", "aux.html", "عنوان طويل جدًا " + "أ" * 90,
              "عنوان طويل جدًا " + "أ" * 90 + " مختلف في الآخر"]
    written = write_infographics(
        guide_with(tmp_path, [poster(t) for t in titles]))
    names = [p.name for p in written]
    assert len(names) == len(titles)
    assert len({n.casefold() for n in names}) == len(names)
    assert all(p.is_file() for p in written)


# --------------------------------------------------------- تنقية وتمويه
SECRET_POSTER = Poster(
    title="إرسال إلى ahmed@example.com",
    source="دليل محمد أحمد 0551234567",
    system="نظام كلمة المرور: hunter2secret",
    start=["ابدأ من نافذة «حساب ahmed@example.com»."],
    results=["تصل إلى «صفحة محمد أحمد»."],
    footer="أعدّه ahmed@example.com",
    steps=[PosterStep(1, "أدخل كلمة المرور: hunter2secret في «الحقل».",
                      result="يظهر بريد ahmed@example.com.",
                      group="مجموعة محمد أحمد"),
           PosterStep(2, "اضغط على «Save As».")])


def test_html_and_filename_carry_no_secret_or_name(
        tmp_path, monkeypatch, fake_poster_for):
    monkeypatch.setattr(infographic, "_qt_ready", lambda: False)
    written = write_infographics(guide_with(tmp_path, [SECRET_POSTER]))
    page = written[0].read_text(encoding="utf-8")
    for leaked in ("ahmed@example.com", "hunter2secret", "0551234567",
                   "محمد", "أحمد"):
        assert leaked not in page
        assert leaked not in written[0].name
    assert "«Save&nbsp;As»" in page  # اسم عنصر مشروع لا يُمسّ


def test_html_injection_and_bidi_controls_are_neutralised():
    evil = Poster(
        title="<script>alert(1)</script>\u202eمقلوب",
        steps=[PosterStep(1, 'اضغط <img src=x onerror=alert(1)> «زر».')])
    page = poster_html(evil)
    assert "<script>alert" not in page
    assert "onerror=alert(1)>" not in page.replace("&gt;", ">") or \
        "&lt;img" in page
    assert "\u202e" not in page


def test_picture_metadata_is_stripped_and_corrupt_picture_dropped():
    info = PngInfo()
    info.add_text("Comment", "ahmed@example.com hunter2secret")
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buf, format="PNG",
                                             pnginfo=info)
    page = poster_html(Poster(title="إجراء", steps=[
        PosterStep(1, "خطوة بصورة.", picture=buf.getvalue()),
        PosterStep(2, "خطوة بصورة تالفة.", picture=b"not-a-png")]))
    assert page.count("<img") == 1  # التالفة بطاقة نصية نظيفة
    embedded = page.split("base64,", 1)[1].split('"', 1)[0]
    assert b"ahmed@example.com" not in base64.b64decode(embedded)
    assert b"hunter2secret" not in base64.b64decode(embedded)


def test_anonymize_off_still_scrubs_secrets():
    page = poster_html(SECRET_POSTER, anonymize=False)
    assert "ahmed@example.com" not in page
    assert "hunter2secret" not in page


# ---------------------------------------------------------------- فيض PNG
def test_chip_rows_wrap_instead_of_overflowing():
    assert _chip_rows([100, 100, 100], 250) == [[0, 1], [2]]
    assert _chip_rows([900], 250) == [[0]]          # أطول من الصف وحده
    assert _chip_rows([200, 900, 100], 250) == [[0], [1], [2]]
    assert _chip_rows([], 250) == []


def test_footer_stacks_when_it_would_overlap():
    assert _footer_stacked(900, 400, 1488) is False
    assert _footer_stacked(1200, 400, 1488) is True


def test_long_quoted_name_may_wrap_short_one_may_not():
    assert "&nbsp;" in marked("اضغط على «Save As».")
    long_name = "«" + " ".join(["كلمة"] * 20) + "»"
    assert "&nbsp;" not in marked(f"اضغط على {long_name}.")


def test_html_css_guards_against_overflow():
    page = poster_html(poster())
    assert "overflow-wrap:anywhere" in page
    assert "flex-wrap:wrap" in page


@pytest.mark.parametrize("count", [1, 3, 4, 12, 24, 25])
def test_png_renders_for_varied_step_counts(tmp_path, count):
    # ‏QtGui يحتاج مكتبات رسومية قد تغيب؛ غيابها تخطٍّ معلن لا نجاح مدّعى.
    pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])
    long_poster = Poster(
        title="عنوان طويل جدًا " * 6,
        source="مصدر طويل جدًا " * 10,
        system="نظام طويل جدًا " * 10,
        footer="تذييل طويل جدًا " * 12,
        steps=[PosterStep(i + 1, "اضغط على «" + "اسم عنصر طويل " * 6 + "».",
                          group="مجموعة طويلة جدًا " * 8 if i % 2 else "أخرى")
               for i in range(count)])
    out = tmp_path / "p.png"
    out.write_bytes(b"previous")
    from screenguide.infographic import render_png

    render_png(long_poster, out)
    image = Image.open(out)
    assert image.width > 0 and image.height > 0
    assert not list(tmp_path.glob(".*.part"))  # كتابة ذرية بلا بقايا
