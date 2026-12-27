"""إنفوجرافيك تصدير الفيديو: خيار ظاهر ومُصيِّر من أقسام الدليل ولقطاته."""
from pathlib import Path

from config.schemas import DocumentBlock, DocumentPlan, DocumentSection, VideoMetadata
from document.exporters import ExportContext, available_formats, write_exports
from document.exporters.infographic_export import MAX_CARDS, build_poster


def _plan(tmp_path: Path, sections: int = 3) -> DocumentPlan:
    from PIL import Image

    Image.new("RGB", (64, 36), (10, 80, 70)).save(tmp_path / "shot1.png")
    return DocumentPlan(
        title="شرح نظام PowerSchool",
        key_points=["نقطة أساسية"],
        sections=[
            DocumentSection(
                title=f"القسم {i}", summary=f"خلاصة القسم {i}",
                blocks=[DocumentBlock(kind="figure",
                                      image_filename="shot1.png")])
            for i in range(1, sections + 1)])


def test_infographic_is_a_registered_format():
    assert "infographic" in available_formats()


def test_poster_cards_come_from_sections_with_screenshots(tmp_path):
    poster = build_poster(_plan(tmp_path), tmp_path)
    assert poster is not None
    assert [s.number for s in poster.steps] == [1, 2, 3]
    assert "القسم 1" in poster.steps[0].instruction
    assert "خلاصة القسم 1" in poster.steps[0].instruction
    assert poster.steps[0].picture[:2] == b"\xff\xd8"  # JPEG بلا EXIF
    assert poster.results == ["نقطة أساسية"]


def test_poster_caps_cards_and_skips_empty_plan(tmp_path):
    poster = build_poster(_plan(tmp_path, MAX_CARDS + 5), tmp_path)
    assert len(poster.steps) == MAX_CARDS
    assert build_poster(DocumentPlan(title="فارغ"), tmp_path) is None


def test_write_exports_produces_infographic_html(tmp_path):
    ctx = ExportContext(
        plan=_plan(tmp_path),
        metadata=VideoMetadata(filename="a.mp4", path=tmp_path / "a.mp4",
                               duration_seconds=600.0, width=1, height=1,
                               fps=1.0, codec="h264", has_audio=True,
                               has_video=True),
        images_dir=tmp_path, base_path=tmp_path / "دليل.docx")
    written = write_exports(ctx, ["infographic"])
    assert len(written) == 1
    html = (tmp_path / "دليل.infographic.html").read_text(encoding="utf-8")
    assert "شرح نظام PowerSchool" in html
    assert "القسم 2" in html
    assert "data:image/png;base64" in html  # وسم البطاقة ثابت


def test_export_choice_is_visible_in_main_window():
    source = (Path(__file__).resolve().parents[1]
              / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert '("infographic", "إنفوجرافيك"' in source


def test_infographic_allowed_on_all_plans_including_free():
    from licensing.entitlements import resolve

    assert "infographic" in resolve("solo")["exports"]
    assert "infographic" in resolve("free")["exports"]


def test_card_without_screenshot_never_repeats_neighbour(tmp_path):
    """D-311: الاستعارة كرّرت اللقطة نفسها على كل البطاقات؛ قسم بلا
    لقطة يأخذ فائضة فريدة إن وُجدت، وإلا بطاقة نصية بلا تكرار."""
    plan = _plan(tmp_path)
    plan.sections[1].blocks = [DocumentBlock(kind="paragraph",
                                             text="شرح بلا لقطة")]
    poster = build_poster(plan, tmp_path)
    assert poster is not None
    pictures = [step.picture for step in poster.steps if step.picture]
    assert len(pictures) == len(set(pictures)) == 1


def test_corrupt_first_figure_does_not_block_second(tmp_path):
    (tmp_path / "bad.png").write_bytes(b"not an image")
    plan = _plan(tmp_path, sections=1)
    plan.sections[0].blocks.insert(
        0, DocumentBlock(kind="figure", image_filename="bad.png"))
    poster = build_poster(plan, tmp_path)
    assert poster is not None and poster.steps[0].picture
