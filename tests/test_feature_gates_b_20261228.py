"""بوابات Q2/Q5/Q7/Q8/Q10 — معايير محمد المكتوبة قبل الكود 2026-12-28.

مخرج يخالف معياره لا يخرج كمكتمل: يوقف أو يُحجب بسبب مسمى،
ولا تحذير صامت. كل بوابة هنا بمثال فشل ومثال نظيف يمر.
"""
from __future__ import annotations

import os
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# ------------------------------------------------------------------ Q10
def test_q10_compound_label_and_license_kinds():
    from video.masking_gate import scan_final_text

    kinds = lambda text: {h.kind for h in scan_final_text(text)}  # noqa: E731
    assert "labelled_name" in kinds("Instructor Name: Test Person")
    assert "secret" in kinds("License Key: MAEEN-ABCD-1234-EFGH")
    assert "secret" in kinds("كود التفعيل: ABCD-1234-EFGH")
    assert "secret" in kinds("Password: hunter2secret")
    assert "username" in kinds("Username: ahmed123")
    # نظيف لا يُحجب كذبًا.
    assert kinds("License: MIT") == set()
    assert kinds("Password: Required") == set()
    assert kinds("Course Code: CS-101") == set()
    assert kinds("Teacher Guide and Student Workbook") == set()


# ------------------------------------------------------------------- Q7
def _job(tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()
    (folder / "plan.json").write_text("{}", encoding="utf-8")
    return folder


def test_q7_merge_selection_gate(tmp_path):
    from core.exceptions import FeatureGateError
    from core.feature_gates import validate_merge_selection

    a, b, c = _job(tmp_path, "a"), _job(tmp_path, "b"), _job(tmp_path, "c")
    # الترتيب المقصود يبقى حرفيًا، وغير المختار لا يدخل.
    assert validate_merge_selection([b, a]) == [b, a]
    with pytest.raises(FeatureGateError, match="مهمتين"):
        validate_merge_selection([a])
    with pytest.raises(FeatureGateError, match="مرتين"):
        validate_merge_selection([a, b, a])
    missing = tmp_path / "gone"
    with pytest.raises(FeatureGateError, match="gone"):
        validate_merge_selection([a, missing])
    assert c.exists()   # لم يُمسّ غير المختار


def test_q7_merge_dialog_no_silent_all():
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QApplication
    except ImportError as exc:      # بيئة بلا مكتبات Qt النظامية
        pytest.skip(f"PyQt6 غير قابلة للاستيراد هنا: {exc}")

    from ui.dialogs import MergeSelectionDialog

    app = QApplication.instance() or QApplication([])
    jobs = [SimpleNamespace(name=f"درس {i}") for i in range(3)]
    dialog = MergeSelectionDialog(None, jobs)
    # لا اختيار افتراضي وزر الدمج معطّل: صفر دمج الكل صامتًا.
    assert dialog.selected_jobs() == []
    assert not dialog.merge_button.isEnabled()
    dialog.list.item(2).setCheckState(Qt.CheckState.Checked)
    assert not dialog.merge_button.isEnabled()
    dialog.list.item(0).setCheckState(Qt.CheckState.Checked)
    assert dialog.merge_button.isEnabled()
    assert dialog.selected_jobs() == [jobs[0], jobs[2]]
    # الترتيب مقصود: رفع الثالثة فوق الأولى يغيّر ترتيب الدمج.
    dialog.list.setCurrentRow(2)
    dialog._move(-1)
    dialog._move(-1)
    assert dialog.selected_jobs() == [jobs[2], jobs[0]]
    app.processEvents()


# ------------------------------------------------------------------- Q5
def _plan(blocks, title="قسم"):
    from config.schemas import DocumentPlan, DocumentSection

    return DocumentPlan(title="دليل", sections=[
        DocumentSection(title=title, level=1, blocks=blocks)])


def test_q5_maeen_ui_detection():
    from core.feature_gates import is_maeen_ui_text, partition_maeen_ui_frames

    assert is_maeen_ui_text("معين — سجّلني — ادمج مهامّ في مستند واحد")
    assert is_maeen_ui_text("حمّل من getmaeen.com واكتب «تجربة»")
    assert not is_maeen_ui_text("شرح الدرس الأول: مقدمة في الفيزياء")
    assert not is_maeen_ui_text("معين الطالب على فهم الدرس")
    frames = [SimpleNamespace(filename="a.jpg", ocr_text="درس فيزياء"),
              SimpleNamespace(filename="b.jpg",
                              ocr_text="معين سجّلني الخطة المجانية")]
    clean, contaminated = partition_maeen_ui_frames(frames)
    assert [f.filename for f in clean] == ["a.jpg"]
    assert [f.filename for f in contaminated] == ["b.jpg"]


def test_q5_no_speech_declaration_and_contaminated_figure():
    from config.schemas import DocumentBlock
    from core.exceptions import FeatureGateError
    from core.feature_gates import screen_recording_gate

    plan = _plan([DocumentBlock(kind="figure", image_id=1,
                                image_filename="scene.jpg",
                                caption="لقطة عند 00:00:05")])
    notes = screen_recording_gate(
        plan, has_video=True, has_speech=False,
        clean_frame_filenames=["scene.jpg"], contaminated_count=1)
    text = " ".join(b.text for s in plan.sections for b in s.blocks)
    assert "إعلان غياب كلام" in text          # إعلان صريح داخل المستند
    assert any("واجهة" in n for n in notes)    # الحجب مسمى لا صامت

    dirty = _plan([DocumentBlock(kind="figure", image_id=1,
                                 image_filename="maeen-ui.jpg")])
    with pytest.raises(FeatureGateError, match="maeen-ui.jpg"):
        screen_recording_gate(dirty, has_video=True, has_speech=True,
                              clean_frame_filenames=["scene.jpg"])

    empty = _plan([])
    with pytest.raises(FeatureGateError, match="بلا خطوة أو لقطة"):
        screen_recording_gate(empty, has_video=True, has_speech=True,
                              clean_frame_filenames=[])


# ------------------------------------------------------------------- Q8
def _docx(path: Path, text: str, media: int = 0) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            f"<w:document><w:t>{text}</w:t></w:document>")
        for index in range(media):
            archive.writestr(f"word/media/image{index}.png", b"png")
    return path


def _rebuild_plan():
    from config.schemas import DocumentBlock

    return _plan([
        DocumentBlock(kind="step", text="افتح قائمة ملف ثم اختر حفظ"),
        DocumentBlock(kind="paragraph",
                      text="شرح مفصل لخطوات الحفظ في النظام"),
        DocumentBlock(kind="figure", image_id=1,
                      image_filename="kf1.jpg", caption="لقطة"),
    ], title="حفظ الملف")


def test_q8_rebuilt_content_complete_passes(tmp_path):
    from core.feature_gates import verify_rebuilt_content

    staged = _docx(tmp_path / "out.docx",
                   "حفظ الملف افتح قائمة ملف ثم اختر حفظ "
                   "شرح مفصل لخطوات الحفظ في النظام", media=1)
    assert verify_rebuilt_content(_rebuild_plan(), [staged]) == []


def test_q8_rebuilt_content_loss_and_duplication_block(tmp_path):
    from core.feature_gates import verify_rebuilt_content

    lost = _docx(tmp_path / "lost.docx", "حفظ الملف فقط", media=0)
    problems = verify_rebuilt_content(_rebuild_plan(), [lost])
    assert any("غائبة" in p for p in problems)
    assert any("صور" in p for p in problems)

    dup_text = ("حفظ الملف افتح قائمة ملف ثم اختر حفظ " * 3
                + "شرح مفصل لخطوات الحفظ في النظام")
    dup = _docx(tmp_path / "dup.docx", dup_text, media=1)
    problems = verify_rebuilt_content(_rebuild_plan(), [dup])
    assert any("مكررة" in p for p in problems)


def test_q8_locked_file_named_and_original_kept(tmp_path, monkeypatch):
    import sys
    import types

    try:
        import cv2  # noqa: F401
    except ImportError:      # بيئة بلا OpenCV: الاستيراد وحده يحتاجه
        class _Stub(types.ModuleType):
            def __getattr__(self, _name):
                return 0

        sys.modules.setdefault("cv2", _Stub("cv2"))
    from core.exceptions import DocumentGenerationError
    from core.pipeline import VideoToDocPipeline

    staging = tmp_path / "staging"
    staging.mkdir()
    staged = staging / "دليل.docx"
    staged.write_bytes(b"new")
    dest_dir = tmp_path / "out"
    dest_dir.mkdir()
    original = dest_dir / "دليل.docx"
    original.write_bytes(b"original")

    real_replace = Path.replace

    def locked(self, target):
        if self == original:
            raise PermissionError("locked")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(DocumentGenerationError) as caught:
        VideoToDocPipeline._commit_rebuilt_outputs(
            staging, [staged], dest_dir)
    assert "دليل.docx" in str(caught.value)     # المقفول مسمى
    assert original.read_bytes() == b"original"  # الأصل باقٍ


# ------------------------------------------------------------------- Q2
def _guide(tmp_path, *, shot_file=True, final=True, edit_text=""):
    from screenguide.guide import Guide
    from screenguide.model import RecordedStep, Recording

    guide = Guide.open(tmp_path, "دليل اختبار", "ar")
    folder = guide.new_journey_folder("j1")
    (folder / "shots").mkdir(parents=True)
    if shot_file:
        Image.new("RGB", (320, 180), "white").save(
            folder / "shots" / "0001.png")
    if final:
        Image.new("RGB", (320, 180), "white").save(
            folder / "shots" / "final.png")
    recording = Recording(
        title="إجراء", id="j1",
        final_shot="shots/final.png" if final else None,
        steps=[RecordedStep(index=1, action="click", label="Save",
                            role="button", shot="shots/0001.png",
                            box=(10.0, 10.0, 50.0, 20.0),
                            app="Excel", window="Excel", redacted=True)],
        final_redacted=True)
    recording.save(folder)
    guide.order.append("j1")
    if edit_text:
        guide.edit("j1", 1).text = edit_text
    guide.save()
    return guide


def test_q2_missing_step_and_result_pictures_named_incomplete(tmp_path):
    from screenguide.guide import build_plan

    guide = _guide(tmp_path, shot_file=False, final=False)
    plan, total = build_plan(guide, guide.folder / "keyframes")
    assert total == 1
    notes = [b.text for s in plan.sections for b in s.blocks
             if b.kind == "note"]
    assert any("صورة الخطوة 1" in n and "مفقود" in n for n in notes)
    assert any("صورة نتيجة" in n for n in notes)
    assert any(w.startswith("gate_q2:") for w in plan.quality_warnings)


def test_q2_clean_guide_complete_and_numbered(tmp_path):
    from screenguide.guide import build_plan

    guide = _guide(tmp_path)
    plan, total = build_plan(guide, guide.folder / "keyframes")
    assert total == 1
    figures = [b for s in plan.sections for b in s.blocks
               if b.kind == "figure"]
    assert len(figures) == 2        # خطوة + نتيجة نظيفة
    assert not [w for w in plan.quality_warnings
                if w.startswith("gate_q2:")]


def test_q2_license_data_in_step_text_blocks_exit(tmp_path):
    from core.exceptions import FeatureGateError
    from screenguide.guide import build_plan

    guide = _guide(tmp_path,
                   edit_text="الصق License Key: ABCD-1234-EFGH هنا")
    with pytest.raises(FeatureGateError) as caught:
        build_plan(guide, guide.folder / "keyframes")
    assert "ترخيص" in str(caught.value)
    assert "ABCD-1234-EFGH" not in str(caught.value)   # القيمة لا تُنشر
