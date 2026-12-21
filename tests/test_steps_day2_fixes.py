"""إصلاحات عيوب الخطوات من إعادة فحص اليوم 2 — المسارات الثلاثة.

التصحيح الذاتي متناقضًا، والمخترع برقم أو زرّ، وعدد خطوات الملخّص،
والمحلي بلا AI (لهجة وترقيم منطوق وإعلان)، والتكرار والترقيم المزدوج
والعناوين العامة وباسم شخص، والتحذير خطوةً، والتوقيتات المخترعة.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.schemas import (
    AudioSegment,
    DocumentBlock,
    DocumentPlan,
    DocumentSection,
    KeyframeMetadata,
    TranscriptionResult,
)
from document.planner import (
    TimelinePlanner,
    assert_lossless,
    clean_step_sequence,
    correct_step_count,
    strip_enumeration,
)
from document.quality import evaluate, step_support, unsupported_in_text


def _seg(i, start, text):
    return AudioSegment(id=i, start=start, end=start + 8,
                        text_raw=text, text_clean=text)


def _transcript(segments):
    return TranscriptionResult(
        language="ar", full_text_raw="", full_text_clean="",
        segments=segments)


SEGMENTS = [
    _seg(1, 0, "أهلًا بالجميع، يعني طيب قبل ما نبدأ حد عنده سؤال عن الإجازة؟"),
    _seg(2, 10, "افتح «Settings» ثم اختر «Users» ثم اضغط «Add User» "
                "ثم اكتب البريد ثم اضغط «Save Draft»."),
    _seg(3, 30, "دوس على زر «Add User» مرة ثانية لو ما فتحت الصفحة."),
    _seg(4, 50, "قم بإدخال عدد المقاعد 25 في حقل Seats."),
    _seg(5, 90, "اكتب السعر 1,250.50 في حقل Price ثم اضغط «Save Draft»."),
    _seg(6, 120, "اضغط «Delete» لحذف المسودة. لا، اضغط «Archive» بدل "
                 "«Delete» عشان ما تنحذف نهائيًا."),
    _seg(7, 150, "انتبه: لا تضغط «Publish» قبل مراجعة السعر، لأن النشر "
                 "يرسل إشعارًا لكل المستخدمين."),
    _seg(8, 205, "تحذير: تجاوز الحد 100 يوقف الحفظ تلقائيًا."),
    _seg(9, 220, "راجع نسبة الخصم 12.5 بالمئة. اضغط «Save Draft»."),
    _seg(10, 260, "اضغط «Save Draft»."),
    _seg(11, 300, "حرّك الماوس فوق الزر. مرّر للأسفل قليلًا."),
    _seg(12, 325, "١. اضغط «Publish» الآن."),
    _seg(13, 345, "2- اختر «Export CSV» بعد النشر."),
    _seg(14, 420, "اضغط «Archive» لأرشفة النسخة القديمة."),
    _seg(15, 455, "وبكذا خلصنا، شكرًا لكم جميعًا."),
]

KEYFRAMES = [
    KeyframeMetadata(
        image_id=i + 1, timestamp=t, filename=f"shot{i + 1}.jpg",
        scene_id=i + 1, change_score=1.0, width=1280, height=720,
        selection_reason="audit", ocr_text=ocr)
    for i, (t, ocr) in enumerate([
        (12.0, "Settings Users Add User"),
        (95.0, "Seats 25 Price 1,250.50 Save Draft Publish Archive Delete"),
        (210.0, "Review Discount 12.5 Limit 100 Save Draft Publish"),
        (330.0, "Done Archive Export CSV"),
        (430.0, "Reports Export CSV Print"),
    ])]


def _steps(plan):
    return [b for s in plan.sections for b in s.blocks if b.kind == "step"]


def _texts(plan, kind=None):
    return [b.text for s in plan.sections for b in s.blocks
            if kind is None or b.kind == kind]


# ── طبقة التنظيف المشتركة ────────────────────────────────────────────

def test_enumeration_variants_are_stripped():
    for raw, expected in [
            ("1. افتح «Settings».", "افتح «Settings»."),
            ("١. اضغط «Publish».", "اضغط «Publish»."),
            ("2- اختر «Export CSV».", "اختر «Export CSV»."),
            ("(2) تأكد من الحد.", "تأكد من الحد."),
            ("الخطوة 1: راجع الخصم.", "راجع الخصم."),
            ("الخطوة الثانية: اختر «Users».", "اختر «Users»."),
            ("أولًا: افتح «Settings».", "افتح «Settings»."),
            ("1. الخطوة 1: راجع الخصم.", "راجع الخصم.")]:
        assert strip_enumeration(raw) == expected


def test_clean_sequence_correction_warning_dedup_and_split():
    items = [
        {"kind": "step",
         "text": "اختر «Users» ثم اضغط «Add User» ثم اكتب البريد."},
        {"kind": "step", "text": "اضغط «Delete» لحذف المسودة."},
        {"kind": "step",
         "text": "لا، اضغط «Archive» بدل «Delete» حتى لا تُحذف."},
        {"kind": "step", "text": "لا تضغط «Publish» قبل مراجعة السعر."},
        {"kind": "step", "text": "اضغط «Save Draft»."},
        {"kind": "step", "text": "اضغط زر «Save Draft» لحفظ المسودة."},
        {"kind": "note", "text": "1. تنبيه مرقّم داخل ملاحظة."},
        {"kind": "bullets", "items": ["1. المقاعد 25", "2. السعر 1,250.50"]},
    ]
    cleaned = clean_step_sequence(items)
    steps = [i["text"] for i in cleaned if i["kind"] == "step"]
    notes = [i["text"] for i in cleaned if i["kind"] == "note"]
    assert steps == ["اختر «Users».", "اضغط «Add User».", "اكتب البريد.",
                     "اضغط «Archive» حتى لا تُحذف.", "اضغط «Save Draft»."]
    assert notes == ["لا تضغط «Publish» قبل مراجعة السعر.",
                     "تنبيه مرقّم داخل ملاحظة."]
    bullets = next(i for i in cleaned if i["kind"] == "bullets")
    assert bullets["items"] == ["المقاعد 25", "السعر 1,250.50"]


def test_step_count_claim_is_corrected_not_warned():
    assert correct_step_count("دليل من 12 خطوة", 13) == "دليل من 13 خطوة"
    assert correct_step_count("دليل في 4 خطوات", 6) == "دليل في 6 خطوات"
    assert correct_step_count("دليل في 6 خطوات", 6) == "دليل في 6 خطوات"


def test_support_verdicts_block_mark_and_pass():
    corpus = "قم بإدخال عدد المقاعد 25 في حقل Seats. راجع نسبة الخصم 12.5"
    verdict, flagged = step_support(
        "اكتب 99 في حقل Seats واضغط «Export All».", corpus)
    assert verdict == "blocked" and "99" in flagged
    assert "Export All" in flagged
    verdict, _ = step_support("أعد تشغيل الخادم بعد الحفظ مباشرة.", corpus)
    assert verdict == "marked"
    verdict, _ = step_support("اكتب 25 في حقل Seats.", corpus)
    assert verdict == "supported"
    # عدد خطوات المستند نفسه ليس رقمًا مخترعًا.
    assert unsupported_in_text("دليل من 12 خطوة", corpus)["numbers"] == []


# ── المحلي بلا AI ────────────────────────────────────────────────────

def test_local_plan_patterns_announcement_and_correction():
    plan = TimelinePlanner(screen_text_titles=False).build(
        _transcript(SEGMENTS), KEYFRAMES, "إضافة مستخدم وضبط المقاعد")
    assert_lossless(plan)
    steps = [b.text for b in _steps(plan)]
    # لهجة و«قم بـ» وترقيم منطوق خطوات، وكل خطوة فعل واحد.
    assert "دوس على زر «Add User» مرة ثانية لو ما فتحت الصفحة." in steps
    assert "قم بإدخال عدد المقاعد 25 في حقل Seats." in steps
    assert "اضغط «Publish» الآن." in steps
    assert "اختر «Export CSV» بعد النشر." in steps
    assert steps[:5] == ["افتح «Settings».", "اختر «Users».",
                         "اضغط «Add User».", "اكتب البريد.",
                         "اضغط «Save Draft»."]
    # التصحيح بصورته النهائية وحدها، والتحذير ملاحظة، والتكرار محذوف.
    assert not any("Delete" in text for text in steps)
    assert any("Archive" in text for text in steps)
    notes = _texts(plan, "note")
    assert any("لا تضغط «Publish»" in text for text in notes)
    assert any("تجاوز الحد 100" in text for text in notes)
    assert steps.count("اضغط «Save Draft».") == 3  # مراحل مختلفة لا تتالي
    consecutive = [a for a, b in zip(steps, steps[1:]) if a == b]
    assert consecutive == []
    # لا فقرة يتيمة «١.» ولا تحية ولا ختام.
    assert "١." not in _texts(plan, "paragraph")
    assert not any("الإجازة" in text for text in _texts(plan))
    assert not any("شكرًا" in text for text in _texts(plan))
    # الحركة التافهة فقرة لا خطوة، بحدّ واحد للاثنتين.
    assert not any("حرّك الماوس" in text or "مرّر للأسفل" in text
                   for text in steps)
    # إعلان المحلي وقاعدة الترقيم داخل المستند، وعناوين من المراحل.
    assert "محليًا" in plan.abstract
    assert "دون إعادة صياغة بالذكاء الاصطناعي" in plan.abstract
    assert "يبدأ من 1 في كل قسم" in plan.abstract
    assert plan.sections[0].title == "فتح Settings"
    assert not any(title.startswith("القسم") for title in
                   (s.title for s in plan.sections))
    # زمن كل خطوة زمن مقطعها، وتعليق الشكل كامل بلا تكرار توقيت.
    publish = next(b for b in _steps(plan) if "Publish" in b.text)
    assert publish.timestamp == 325.0
    captions = [b.caption for s in plan.sections for b in s.blocks
                if b.kind == "figure"]
    assert "Done Archive Export CSV" in captions
    assert not any("00:0" in caption for caption in captions)


# ── المؤلّف المرئي ───────────────────────────────────────────────────

def _visual_authored():
    from ai.visual_author import VisualAuthor, _Chunk

    author = VisualAuthor.__new__(VisualAuthor)
    sent = {k.image_id: k for k in KEYFRAMES}
    chunk = _Chunk(KEYFRAMES, SEGMENTS, 0.0, 470.0)
    data = {
        "doc_type": "procedure",
        "title": "إضافة مستخدم وضبط المقاعد والسعر",
        "abstract": "دليل من 12 خطوة لضبط 25 مقعدًا.",
        "key_points": ["ضبط 25 مقعدًا"],
        "sections": [
            {"title": "الجزء الأول", "summary": "", "blocks": [
                {"type": "paragraph",
                 "text": "يعني طيب أهلًا بالجميع، حد عنده سؤال عن الإجازة؟",
                 "src": {"s": [1]}},
                {"type": "step", "text": "1. افتح «Settings».",
                 "src": {"s": [2], "img": [1]}},
                {"type": "step",
                 "text": "اختر «Users» ثم اضغط «Add User» ثم اكتب البريد.",
                 "src": {"s": [2]}},
                {"type": "step",
                 "text": "اكتب 99 في حقل Seats واضغط «Export All».",
                 "src": {"s": [4], "img": [2]}},
                {"type": "step", "text": "اضغط «Delete» لحذف المسودة.",
                 "src": {"s": [6]}},
                {"type": "step",
                 "text": "اضغط «Archive» بدل «Delete» حتى لا تُحذف.",
                 "src": {"s": [6]}},
                {"type": "step", "text": "لا تضغط «Publish» قبل مراجعة السعر.",
                 "src": {"s": [7]}},
                {"type": "step", "text": "أعد تشغيل الخادم بعد الحفظ.",
                 "src": {"s": [9]}},
                {"type": "figure", "id": 1, "caption": "قائمة Settings",
                 "screen_text": "Settings Users Add User"},
                {"type": "figure", "id": 2, "caption": "نموذج المقاعد 25",
                 "screen_text": "Seats 25 Save Draft"},
            ]},
            {"title": "محمد العنزي", "summary": "", "blocks": [
                {"type": "step", "text": "الخطوة 1: راجع نسبة الخصم 12.5.",
                 "src": {"s": [9], "img": [3]}},
                {"type": "figure", "id": 3, "caption": "شاشة المراجعة",
                 "screen_text": "Review Discount 12.5"},
            ]},
        ],
        "omit": [4, 5],
    }
    return author._validate(data, sent, chunk)


def test_visual_validate_blocks_invented_and_marks_unsupported():
    authored = _visual_authored()
    blocks = [b for s in authored.sections for b in s["blocks"]]
    steps = [b["text"] for b in blocks if b["kind"] == "step"]
    notes = [b["text"] for b in blocks if b["kind"] == "note"]
    assert "افتح «Settings»." in steps
    assert steps[1:4] == ["اختر «Users».", "اضغط «Add User».",
                          "اكتب البريد."]
    # المخترع محجوب عن الترقيم ملاحظةَ مراجعة صريحة.
    assert not any("99" in text or "Export All" in text for text in steps)
    assert any(text.startswith("يحتاج مراجعة") and "99" in text
               for text in notes)
    # التصحيح نهائي وحده، والتحذير ملاحظة، والحشو محذوف.
    assert not any("Delete" in text for text in steps)
    assert any("لا تضغط «Publish»" in text for text in notes)
    assert not any("الإجازة" in (b.get("text") or "") for b in blocks)
    # خطوة مخترعة تستشهد بمقطع حقيقي تُوسم بلا مصدر (مقترحة).
    server = next(b for b in blocks
                  if "الخادم" in (b.get("text") or ""))
    assert server["s"] == [] and server["img"] == []
    # عناوين عامة وباسم شخص تُستبدل بمشتقة من الخطوات.
    titles = [s["title"] for s in authored.sections]
    assert titles[0] == "فتح Settings"
    assert "محمد العنزي" not in titles
    # عدد خطوات الملخّص مصحّح إلى الفعلي وقاعدة الترقيم معلنة.
    actual = len(steps)
    assert f"{actual} خطوة" in authored.abstract or \
        f"{actual} خطوات" in authored.abstract
    assert "12 خطوة" not in authored.abstract
    assert "يبدأ من 1 في كل قسم" in authored.abstract


def test_visual_section_order_with_undated_section():
    from ai.visual_author import VisualAuthor, _Chunk

    author = VisualAuthor.__new__(VisualAuthor)
    sent = {k.image_id: k for k in KEYFRAMES}
    chunk = _Chunk(KEYFRAMES, SEGMENTS, 0.0, 470.0)
    data = {"sections": [
        {"title": "متأخر", "blocks": [
            {"type": "step", "text": "اضغط «Publish».", "src": {"s": [12]}}]},
        {"title": "بلا دليل", "blocks": [
            {"type": "step", "text": "خطوة مستنتجة.", "src": {}}]},
        {"title": "مبكر", "blocks": [
            {"type": "step", "text": "افتح «Settings».", "src": {"s": [2]}}]},
    ], "omit": [1, 2, 3, 4, 5]}
    authored = author._validate(data, sent, chunk)
    assert [s["title"] for s in authored.sections] == [
        "مبكر", "متأخر", "بلا دليل"]


def test_visual_duplicate_across_sections_removed():
    from ai.visual_author import VisualAuthor, _Chunk

    author = VisualAuthor.__new__(VisualAuthor)
    sent = {k.image_id: k for k in KEYFRAMES}
    chunk = _Chunk(KEYFRAMES, SEGMENTS, 0.0, 470.0)
    data = {"sections": [
        {"title": "الإعداد", "blocks": [
            {"type": "step", "text": "اضغط «Save Draft».",
             "src": {"s": [9]}}]},
        {"title": "المراجعة النهائية", "blocks": [
            {"type": "step", "text": "اضغط «Save Draft».",
             "src": {"s": [10]}}]},
    ], "omit": [1, 2, 3, 4, 5]}
    authored = author._validate(data, sent, chunk)
    steps = [b["text"] for s in authored.sections for b in s["blocks"]
             if b["kind"] == "step"]
    assert steps == ["اضغط «Save Draft»."]


# ── إعادة الصياغة النصية ─────────────────────────────────────────────

def test_rewrite_correction_warning_count_and_timestamps():
    from ai.providers import LLMProvider, ProviderInfo
    from ai.rewriter import RewriteConfig, TranscriptRewriter

    class FakeProvider(LLMProvider):
        info = ProviderInfo(name="fake", label_ar="وهمي", is_local=True,
                            privacy_note="محاكاة")

        def is_available(self):
            return True

        def complete(self, system_prompt, user_prompt, max_tokens=2048,
                     timeout=180):
            if "عناوين أقسام وثيقة" in system_prompt:
                return json.dumps(
                    {"title": "إضافة مستخدم", "abstract": "دليل في 4 خطوات.",
                     "key_points": ["المقاعد 25"]}, ensure_ascii=False)
            return json.dumps({
                "title": "إضافة المستخدم وضبط السعر",
                "summary": "إضافة مستخدم وضبط المقاعد والسعر.",
                "paragraphs": [
                    "يُفتح قسم Settings ثم يُختار Users ويُضغط Add User، "
                    "ويُكتب البريد ثم يُحفظ بـSave Draft. تُضبط المقاعد "
                    "على 25 والسعر على 1,250.50، ولا يُضغط Publish قبل "
                    "مراجعة السعر."],
                "steps": ["1. افتح «Settings» ثم اختر «Users».",
                          "٢- اضغط «Add User» واكتب البريد.",
                          "اكتب 25 في حقل Seats والسعر 1,250.50 في Price.",
                          "اضغط «Delete».",
                          "اضغط «Archive» بدل «Delete».",
                          "لا تضغط «Publish» قبل مراجعة السعر."],
                "figures": [{"t": "00:01:35",
                             "caption": "نموذج المقاعد 25 والسعر 1,250.50"}],
            }, ensure_ascii=False)

    segments = SEGMENTS[:7]
    plan = TranscriptRewriter(
        FakeProvider(), RewriteConfig(enabled=True)).build_plan(
            _transcript(segments), KEYFRAMES[:2], "إضافة مستخدم")
    assert_lossless(plan)
    steps = _steps(plan)
    texts = [b.text for b in steps]
    assert texts == ["افتح «Settings».", "اختر «Users».",
                     "اضغط «Add User».", "اكتب البريد.",
                     "اكتب 25 في حقل Seats والسعر 1,250.50 في Price.",
                     "اضغط «Archive»."]
    notes = _texts(plan, "note")
    assert notes == ["لا تضغط «Publish» قبل مراجعة السعر."]
    # الفقرة المكرّرة للخطوات محذوفة، وعدد الملخّص مصحّح.
    assert _texts(plan, "paragraph") == []
    assert "6 خطوات" in plan.abstract and "4 خطوات" not in plan.abstract
    # توقيتات مطابقة للمقاطع لا توزيع متساوٍ مخترع، والشكل لا يفصل
    # زوج تصحيح (لا زوج أصلًا) ويجاور خطوته.
    assert [b.timestamp for b in steps] == [10.0, 10.0, 10.0, 10.0, 90.0,
                                            120.0]
    kinds = [b.kind for s in plan.sections for b in s.blocks]
    assert kinds.index("figure") < kinds.index("note")


# ── الجودة تكشف ما يتجاوز البناة ─────────────────────────────────────

def test_quality_flags_step_defects_and_generic_titles():
    plan = DocumentPlan(title="دليل", generated_by="ai:fake/x", sections=[
        DocumentSection(title="الجزء الأول", blocks=[
            DocumentBlock(kind="step", text="1. اضغط «Save Draft»."),
            DocumentBlock(kind="step", text="اضغط «Save Draft»."),
            DocumentBlock(kind="step",
                          text="لا تضغط «Publish» قبل المراجعة."),
        ]),
        DocumentSection(title="محمد العنزي", blocks=[
            DocumentBlock(kind="paragraph", text="نص.", segment_ids=[1])]),
    ])
    report = evaluate(plan)
    joined = " ".join(report.warnings)
    assert "ترقيمًا مدمجًا" in joined
    assert "تحذير خرج خطوة" in joined
    assert "مكرّرة" in joined
    assert "الجزء الأول" in joined and "محمد العنزي" in joined
    assert report.get("section_titling") == 0.0
