import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config.schemas import QuizQuestion, StudyPack
from document.exporters.scorm_export import _render_quiz, build_manifest
from document.exporters.study_export import _csv_safe
from licensing.entitlements import can_export, resolve, upgrade_message

def test_mcq_answer_outside_options_dropped():
    pack = StudyPack(questions=[QuizQuestion(kind="mcq", question="س؟",
        options=["أ", "ب"], answer="ج")])
    html, graded = _render_quiz(pack)
    assert graded == 0

def test_true_false_normalized():
    pack = StudyPack(questions=[QuizQuestion(kind="true_false",
        question="س؟", answer="true")])
    html, graded = _render_quiz(pack)
    assert graded == 1 and 'data-answer="صح"' in html

def test_manifest_identifier_escaped():
    xml = build_manifest("عنوان", ["index.html"], identifier='x"y')
    assert 'identifier="x&quot;y"' in xml

def test_csv_formula_neutralized():
    assert _csv_safe("=SUM(A1)") == "'=SUM(A1)"
    assert _csv_safe("نص عادي") == "نص عادي"

def test_signed_wider_contract_capped_for_solo():
    ent = resolve("solo", {"entitlements": {
        "exports": ["scorm", "study", "flashcards", "pdf"],
        "scorm": True, "education": True}})
    assert not ent["education"] and not ent["scorm"]
    assert not can_export(ent, "scorm")
    assert not can_export(ent, "study")
    assert can_export(ent, "flashcards")
    assert can_export(ent, "pdf")
    managed = resolve("managed", {"entitlements": {
        "exports": ["scorm", "study", "flashcards"],
        "scorm": True, "education": True}})
    # D-202 (2026-12-26): الذكاء (99) كل شيء عدا SCORM — عقد موقّع أوسع
    # لا يفتح SCORM، ودليل المذاكرة مفتوح أصلًا في المصفوفة.
    assert managed["education"] and not managed["scorm"]
    assert "flashcards" in managed["exports"]
    assert "scorm" not in managed["exports"]
    assert "study" in managed["exports"]

def test_study_upgrade_message_names_education_plan():
    # D-202: الدليل يفتح من الذكاء (99)؛ SCORM وحده يسمي التعليمية.
    assert "الذكاء الاصطناعي" in upgrade_message("study")
    assert "التعليمية والفرق" in upgrade_message("scorm")
    assert "الأساسية" in upgrade_message("flashcards")
