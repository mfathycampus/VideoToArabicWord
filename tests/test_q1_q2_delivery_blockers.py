"""مانعا التسليم Q-1/Q-2 (سبرنت تكثيف الجودة، 2026-12-24).

العينات حرفية من مخرج اجتماع 2026-12-23 الذي راجعه محمد: عنوان
«@ = Firefox Edit View History Bookmarks»، فقرة إنجليزية خام،
ولقطات شبكة اجتماع بوجوه وأحرف أسماء مشاركين.
"""
import json
from pathlib import Path
from types import SimpleNamespace

from config.schemas import (
    AudioSegment,
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    KeyframeMetadata,
)
from document.privacy import scrub_plan
from document.titles import (
    clean_title_candidate,
    is_garbage_title,
    looks_like_raw_latin,
    title_defects,
)
from video.faces import meeting_grid_evidence

GARBAGE_TITLE = "@ = Firefox Edit View History Bookmarks"
RAW_ENGLISH = (
    "So basically what we need to do here is to go through the whole "
    "report again and make sure that every single number is correct "
    "before we send it to the client tomorrow morning.")


# ── Q-2: عنوان قمامة ────────────────────────────────────────────────
def test_firefox_menu_bar_title_is_garbage():
    assert "شريط متصفّح" in title_defects(GARBAGE_TITLE)
    assert is_garbage_title(GARBAGE_TITLE)
    assert clean_title_candidate(GARBAGE_TITLE) == ""


def test_menu_bar_variants_are_garbage_but_real_titles_pass():
    for garbage in ("Edit View History Bookmarks Tools Help",
                    "Firefox Edit View",
                    "File Edit View Insert Format"):
        assert is_garbage_title(garbage), garbage
    for real in ("History of the Ottoman Empire",
                 "مراجعة خطة التسويق الربعية",
                 "Edit Profile Settings for Teachers",
                 "إعداد الاستمارات في بيرفورم"):
        assert not is_garbage_title(real), real


# ── Q-2: فقرة خام ────────────────────────────────────────────────────
def test_raw_english_paragraph_detected_arabic_with_buttons_passes():
    assert looks_like_raw_latin(RAW_ENGLISH)
    assert not looks_like_raw_latin(
        "اضغط Save Draft ثم راجع Settings قبل إرسال التقرير إلى العميل "
        "وتأكد من حفظ كل التعديلات التي أجريتها على الصفحة.")
    assert not looks_like_raw_latin("Save Draft")


def _arabic_plan() -> DocumentPlan:
    return DocumentPlan(
        title="محضر اجتماع مراجعة التقرير",
        abstract="ملخص عربي لما دار في الاجتماع حول مراجعة التقرير الشهري.",
        sections=[
            DocumentSection(
                title="مراجعة أرقام التقرير", start_timestamp=0.0,
                summary="ناقش الفريق أرقام التقرير الشهري وخطوات التحقق منها.",
                blocks=[DocumentBlock(
                    kind="paragraph",
                    text="شرح الفريق كيفية مراجعة الأرقام قبل إرسال التقرير.")]),
            DocumentSection(
                title=GARBAGE_TITLE, start_timestamp=600.0,
                blocks=[
                    DocumentBlock(kind="paragraph", text=RAW_ENGLISH),
                    DocumentBlock(kind="figure", image_id=1,
                                  image_filename="grid.jpg",
                                  caption=GARBAGE_TITLE, timestamp=610.0),
                ]),
        ])


def test_export_gate_replaces_garbage_title_and_raw_paragraph():
    """خطة قديمة تُعاد بناؤها: البوابة الأخيرة تنظّف كل صيغة."""
    clean = scrub_plan(_arabic_plan())
    section = clean.sections[1]
    assert section.title.startswith("القسم الثاني")
    assert RAW_ENGLISH not in section.blocks[0].text
    assert "حُذف مقطع" in section.blocks[0].text
    assert section.blocks[1].caption.startswith("لقطة عند")
    # القسم السليم لا يُمسّ.
    assert clean.sections[0].title == "مراجعة أرقام التقرير"


def test_export_gate_keeps_english_document():
    plan = DocumentPlan(
        title="Quarterly Report Review",
        sections=[DocumentSection(
            title="Reviewing the Numbers",
            blocks=[DocumentBlock(kind="paragraph", text=RAW_ENGLISH)])])
    clean = scrub_plan(plan)
    assert clean.sections[0].blocks[0].text == RAW_ENGLISH


def test_infographic_cards_have_no_garbage_or_raw(tmp_path):
    from document.exporters.infographic_export import build_poster

    poster = build_poster(scrub_plan(_arabic_plan()), tmp_path)
    text = " ".join(step.instruction for step in poster.steps)
    assert "Firefox" not in text
    assert "basically" not in text


# ── Q-2: الصياغة عند المنبع ──────────────────────────────────────────
def _rewriter(replies):
    from ai.rewriter import RewriteConfig, TranscriptRewriter

    calls = {"n": 0}

    def fake_complete(self, system_prompt, user_prompt, max_tokens=2048):
        reply = replies[min(calls["n"], len(replies) - 1)]
        calls["n"] += 1
        return reply

    rw = TranscriptRewriter(provider=None,
                            config=RewriteConfig(enabled=True))
    rw._complete_with_retry = fake_complete.__get__(rw)
    return rw


def _segment():
    return AudioSegment(id=1, start=0.0, end=60.0,
                        text_raw=RAW_ENGLISH, text_clean=RAW_ENGLISH)


def test_rewriter_retries_when_model_returns_raw_english():
    replies = [
        json.dumps({"title": GARBAGE_TITLE, "paragraphs": [RAW_ENGLISH]}),
        json.dumps({"title": "مراجعة أرقام التقرير",
                    "paragraphs": ["راجع الفريق أرقام التقرير قبل إرساله."]},
                   ensure_ascii=False),
    ]
    out = _rewriter(replies)._rewrite_batch([_segment()], [])
    assert out["failed"] is False
    assert out["title"] == "مراجعة أرقام التقرير"
    assert out["paragraphs"] == ["راجع الفريق أرقام التقرير قبل إرساله."]


def test_rewriter_failed_batch_is_arabic_notice_not_raw():
    replies = [json.dumps({"title": GARBAGE_TITLE,
                           "paragraphs": [RAW_ENGLISH]})]
    out = _rewriter(replies)._rewrite_batch([_segment()], [])
    assert out["failed"] is True
    assert "Firefox" not in out["title"]
    assert all("basically" not in p for p in out["paragraphs"])
    assert "تعذّرت إعادة صياغة" in out["paragraphs"][0]


# ── Q-1: شبكة اجتماع ووجوه ───────────────────────────────────────────
def _words(*tokens):
    return [{"text": t, "left": i * 100, "top": 0, "width": 80,
             "height": 20, "line": 0} for i, t in enumerate(tokens)]


def test_meeting_grid_evidence_from_tile_names_and_initials():
    evidence = meeting_grid_evidence(
        _words("Hanaa...", "MH", "Shoub...", "ZA", "Participants", "Mute"))
    assert evidence["grid"] is True
    assert evidence["truncated"] == 2


def test_meeting_grid_evidence_from_initials_alone():
    assert meeting_grid_evidence(_words("MH", "ZA", "KA", "Report"))["grid"]


def test_normal_screen_is_not_a_meeting_grid():
    evidence = meeting_grid_evidence(
        _words("Quarterly", "Report", "Settings", "Save", "Draft"))
    assert evidence["grid"] is False
    # اسم مقصوص واحد في قائمة أسماء يموّهه redact — لا حجب للقطة كلها.
    assert meeting_grid_evidence(_words("Hanaa...", "Lessons"))["grid"] is False


def _keyframe():
    return KeyframeMetadata(
        image_id=1, timestamp=10.0, filename="grid.jpg", scene_id=1,
        change_score=0.5, width=1280, height=720,
        selection_reason="test", sensitive=[])


def test_guard_faces_withholds_grid_frame(tmp_path):
    from PIL import Image

    from core.pipeline_media import MediaStagesMixin

    # لقطة حقيقية قابلة للفحص: ملف مفقود صار fail-closed (وجوه غير
    # معروفة تُحجب) ولا يختبر دليل الشبكة النصّي نفسه.
    path = tmp_path / "grid.jpg"
    Image.new("RGB", (640, 360), (255, 255, 255)).save(path)
    kf = _keyframe()
    ok, blurred = MediaStagesMixin._guard_faces(
        kf, path,
        _words("Hanaa...", "MH", "Shoub...", "ZA"), "")
    assert ok is True and blurred == 0
    assert "meeting_grid" in kf.sensitive


def test_guard_faces_withholds_two_faces_and_blurs_one(tmp_path, monkeypatch):
    from PIL import Image

    import video.faces as faces
    from core.pipeline_media import MediaStagesMixin

    path = tmp_path / "shot.png"
    from PIL import ImageDraw
    canvas = Image.new("RGB", (400, 300), (240, 240, 240))
    ImageDraw.Draw(canvas).rectangle([110, 90, 150, 130], fill=(0, 0, 0))
    canvas.save(path)
    box = {"left": 100, "top": 80, "width": 60, "height": 60}

    monkeypatch.setattr(faces, "detect_faces", lambda p: [box, dict(box, left=250)])
    kf = _keyframe()
    ok, _ = MediaStagesMixin._guard_faces(kf, path, [], "")
    assert ok is True and "meeting_grid" in kf.sensitive

    monkeypatch.setattr(faces, "detect_faces", lambda p: [box])
    kf = _keyframe()
    ok, blurred = MediaStagesMixin._guard_faces(kf, path, [], "")
    assert ok is True and blurred == 1 and kf.sensitive == []
    with Image.open(path) as image:
        # مركز الوجه صار بلون الخلفية: المحتوى اختفى بلا كتلة سوداء.
        assert image.convert("RGB").getpixel((130, 110)) == (240, 240, 240)


def test_grid_frame_blocked_by_export_figure_gate(tmp_path):
    """لقطة الشبكة المحجوبة لا تخرج في أي صيغة عبر بوابة اللقطات."""
    import hashlib

    from config.schemas import REDACTION_ALGORITHM_VERSION
    from document.privacy import figure_is_safe

    path = tmp_path / "grid.jpg"
    path.write_bytes(b"fake-jpeg-bytes")
    entry = {"filename": "grid.jpg", "privacy_scanned": True,
             "redacted": True, "sensitive": ["meeting_grid"],
             "redaction_algorithm": REDACTION_ALGORITHM_VERSION,
             "checksum": hashlib.sha256(b"fake-jpeg-bytes").hexdigest()[:16]}
    assert figure_is_safe(entry, path, anonymize=True, withhold=True) is False
    entry["sensitive"] = []
    assert figure_is_safe(entry, path, anonymize=True, withhold=True) is True


def test_detect_faces_unknown_when_image_missing(tmp_path):
    from video.faces import detect_faces

    assert detect_faces(tmp_path / "missing.png") is None


def test_blank_screen_has_no_faces(tmp_path):
    from PIL import Image

    from video.faces import detect_faces

    path = tmp_path / "blank.png"
    Image.new("RGB", (640, 360), (255, 255, 255)).save(path)
    assert detect_faces(path) == []


def test_small_faces_in_tutorial_screen_blurred_not_withheld(tmp_path, monkeypatch):
    """كانفا 2026-12-25: وجوه صغيرة في قوالب الشرح حجبت 18/24 لقطة."""
    from PIL import Image

    import video.faces as faces
    from core.pipeline_media import MediaStagesMixin

    path = tmp_path / "shot.png"
    Image.new("RGB", (1280, 720), (240, 240, 240)).save(path)
    small = {"left": 100, "top": 80, "width": 40, "height": 40}
    monkeypatch.setattr(
        faces, "detect_faces",
        lambda p: [small, dict(small, left=300), dict(small, left=500)])
    kf = _keyframe()
    ok, blurred = MediaStagesMixin._guard_faces(kf, path, [], "")
    assert ok is True and blurred == 3 and kf.sensitive == []


def test_face_box_expansion_is_moderate():
    from video.faces import expand_face_boxes

    (box,) = expand_face_boxes(
        [{"left": 100, "top": 100, "width": 100, "height": 100}])
    assert box["width"] <= 140 and box["height"] <= 150
    assert box["left"] >= 80 and box["top"] >= 80
