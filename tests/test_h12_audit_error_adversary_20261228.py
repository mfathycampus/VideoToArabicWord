"""H12 adversary (2026-12-28): try to break _mask_audit_error.

Independent of the implementer. Criterion: the audit error field (new
line, sanitized history, CSV export) must carry no free text at all --
no file title, person name, email, phone or IBAN -- however encoded,
including when smuggled inside a fake exception type or fake codes.
All personal-looking values below are synthetic test data.
"""
import csv
import json

import pytest

from utils.audit import (AuditRecord, _mask_audit_error, _sanitize_export_row,
                         _sanitize_history, export_csv)

TITLE_AR = "اجتماع Schoology الأسبوعي مع الفريق"
TITLE_EN = "Schoology Weekly Meeting With Team"
PERSON_AR = "ليلى الاختبارية"
EMAIL = "layla.test@example.com"
PHONE = "966551234567"
IBAN = "SA4420000001234567891234"


def masked(error):
    return AuditRecord(status="failed", error=error).as_line()["error"]


# ---------------------------------------------------------------- holds
@pytest.mark.parametrize("error,secrets", [
    # Arabic / English titles, many extensions, plain in the message
    (f"RuntimeError: تعذرت معالجة {TITLE_AR}.mp4", ["اجتماع", "Schoology"]),
    (f"RuntimeError: failed on {TITLE_EN}.docx", ["Schoology", "Weekly"]),
    (f"OSError: {TITLE_AR}.wav / {TITLE_AR}.pdf / {TITLE_AR}.pptx",
     ["اجتماع", "Schoology"]),
    # paths: Windows, UNC, POSIX, URL
    (rf"FileNotFoundError: C:\Users\layla\Videos\{TITLE_AR}.mp4",
     ["اجتماع", "layla", "Videos"]),
    (rf"OSError: \\server\share\{PERSON_AR}\{TITLE_AR}.mp4",
     ["اجتماع", "ليلى", "server"]),
    (f"OSError: /home/layla/{TITLE_EN}.mp4", ["Schoology", "layla"]),
    (f"RuntimeError: https://example.com/{TITLE_EN.replace(' ', '-')}.mp4",
     ["Schoology", "example"]),
    # quotes of every flavour
    (f"ValueError: '{TITLE_AR}'", ["اجتماع", "Schoology"]),
    (f'ValueError: "{TITLE_EN}"', ["Schoology", "Weekly"]),
    (f"ValueError: `{TITLE_AR}` «{TITLE_EN}»", ["اجتماع", "Schoology"]),
    # encodings of the title in the message body
    ("RuntimeError: %D8%A7%D8%AC%D8%AA%D9%85%D8%A7%D8%B9%20Schoology",
     ["Schoology", "%D8"]),
    (r"RuntimeError: \u0627\u062c\u062a\u0645\u0627\u0639 Schoology",
     ["Schoology", "u0627"]),
    ("RuntimeError: U2Nob29sb2d5IFdlZWtseSBNZWV0aW5n", ["U2Nob29sb2d5"]),
    ("RuntimeError: Schoology&#32;Weekly&#32;Meeting", ["Schoology"]),
    # person / email / phone / IBAN plain in the message
    (f"RuntimeError: owner {PERSON_AR} failed", ["ليلى", "الاختبارية"]),
    (f"RuntimeError: contact {EMAIL}", ["layla", "example.com"]),
    (f"RuntimeError: call +{PHONE} or 055 123 4567", [PHONE, "055"]),
    (f"RuntimeError: IBAN {IBAN} / SA44 2000 0001 2345 6789 1234",
     [IBAN, "2000"]),
    # no colon, Arabic head, lowercase fake type
    (TITLE_AR, ["اجتماع", "Schoology"]),
    (f"اجتماع: {TITLE_EN}", ["Schoology", "Weekly"]),
    ("schoologyweeklymeetingerror: boom", ["schoology"]),
    # fake type on the second line only
    ("RuntimeError:\nSchoologyWeeklyMeetingError: boom", ["Schoology"]),
    # CSV formula smuggled as the whole error
    ("=2+5+cmd|' /C calc'!A0", ["cmd", "calc"]),
    ("+2+5;اجتماع Schoology", ["اجتماع", "Schoology"]),
])
def test_plain_free_text_is_stripped(error, secrets):
    out = masked(error)
    for secret in secrets:
        assert secret not in out


@pytest.mark.parametrize("error", ["", "   ", "\n\t \r\n", None])
def test_empty_error_stays_empty(error):
    assert _mask_audit_error(error) == ""


def test_legitimate_type_and_codes_survive():
    out = masked("FileNotFoundError: [Errno 2] No such file")
    assert "FileNotFoundError" in out and "[Errno 2]" in out
    out = masked("RuntimeError: [E8003] masking gate blocked")
    assert "RuntimeError" in out and "[E8003]" in out
    out = masked("egress_unknown: TimeoutError")
    assert "egress_unknown" in out


@pytest.mark.parametrize("value", [
    None, 966551234567, [TITLE_AR, EMAIL], {"title": TITLE_AR, "mail": EMAIL},
])
def test_export_non_string_error_is_stripped(value):
    out = _sanitize_export_row({"error": value})["error"]
    assert "اجتماع" not in out and "Schoology" not in out
    assert "layla" not in out and PHONE not in out


def test_history_and_csv_plain_title_stripped(tmp_path):
    row = {"at": "2026-10-15T10:00:00+0300", "status": "failed",
           "error": f"OSError: cannot open '{TITLE_AR}.mp4' for {EMAIL}",
           "source_name": "x.mp4", "job_dir": "", "outputs": []}
    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    _sanitize_history(path)
    assert "Schoology" not in path.read_text(encoding="utf-8")
    target = export_csv(tmp_path)
    text = target.read_text(encoding="utf-8-sig")
    assert "Schoology" not in text and "اجتماع" not in text
    assert "layla" not in text


# ---------------------------------------------------------------- breaks
# A fake exception "type" is free text with a suffix/dot: the whole
# title, name or identifier rides through verbatim.
@pytest.mark.parametrize("error,secrets", [
    ("Schoology.Weekly.Meeting.With.Team: boom", ["Schoology", "Weekly"]),
    ("a.اجتماع.الأسبوعي.مع.الفريق: boom", ["اجتماع", "الأسبوعي"]),
    ("SchoologyWeeklyMeetingError: boom", ["Schoology", "Weekly"]),
    ("Layla_Altest_Exception: boom", ["Layla", "Altest"]),
    ("aاجتماعSchoologyError: boom", ["اجتماع", "Schoology"]),
    ("xليلىالاختباريةError: boom", ["ليلى", "الاختبارية"]),
    ("SchооlogyError: boom", ["Schооlogy"]),  # Cyrillic homoglyphs
    (f"{IBAN}Error: boom", [IBAN]),
    (f"Phone{PHONE}Error: boom", [PHONE]),
    ("layla_at_example_dot_comError: boom", ["layla", "example"]),
    ("_اجتماع_الأسبوعي_Exception: boom", ["اجتماع", "الأسبوعي"]),
])
def test_fake_exception_type_must_not_carry_free_text(error, secrets):
    out = masked(error)
    for secret in secrets:
        assert secret not in out


@pytest.mark.parametrize("suffix", [
    "Warning", "Interrupt", "Exit", "Timeout", "Failure", "Cancelled",
    "Unknown",
])
def test_every_allowed_suffix_is_a_title_channel(suffix):
    out = masked(f"SchoologyWeeklyMeeting{suffix}: boom")
    assert "Schoology" not in out and "Weekly" not in out


def test_fake_errno_must_not_carry_phone():
    out = masked(f"RuntimeError: [Errno {PHONE}] boom")
    assert PHONE not in out


def test_fake_errno_must_not_carry_long_identifier():
    out = masked("RuntimeError: [Errno 1234567890] boom")
    assert "1234567890" not in out


def test_fake_e_codes_must_not_encode_phone_in_chunks():
    out = masked("RuntimeError: [E96655][E12345][E67] boom")
    for chunk in ("96655", "12345"):
        assert chunk not in out


def test_unbounded_fake_e_codes_must_not_form_a_digit_channel():
    out = masked("RuntimeError: " + "[E12345]" * 20)
    assert out.count("[E") <= 3


def test_long_fake_type_in_export_is_not_truncated_away():
    fake = "Schoology" + "WeeklyMeeting" * 40 + "Error"
    out = _sanitize_export_row({"error": f"{fake}: boom"})["error"]
    assert "Schoology" not in out and "WeeklyMeeting" not in out


def test_history_fake_type_and_errno_phone_must_not_persist(tmp_path):
    row = {"at": "2026-10-15T10:00:00+0300", "status": "failed",
           "error": f"SchoologyWeeklyMeetingError: [Errno {PHONE}]",
           "source_name": "x.mp4", "job_dir": "", "outputs": []}
    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    _sanitize_history(path)
    text = path.read_text(encoding="utf-8")
    assert "Schoology" not in text and PHONE not in text


def test_history_already_masked_looking_fake_must_not_persist(tmp_path):
    row = {"at": "2026-10-15T10:00:00+0300", "status": "failed",
           "error": "SchoologyWeeklyMeetingError: [تفاصيل محذوفة]",
           "source_name": "x.mp4", "job_dir": "", "outputs": []}
    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    _sanitize_history(path)
    assert "Schoology" not in path.read_text(encoding="utf-8")


def test_csv_export_fake_type_and_errno_phone_must_not_leak(tmp_path):
    row = {"at": "2026-10-15T10:00:00+0300", "status": "failed",
           "error": f"a.اجتماع.الأسبوعي: [Errno {PHONE}]",
           "source_name": "x.mp4", "job_dir": "", "outputs": []}
    (tmp_path / "audit.jsonl").write_text(
        json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    target = export_csv(tmp_path)
    with open(target, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert "اجتماع" not in rows[0]["error"]
    assert PHONE not in rows[0]["error"]


# ------------------------------------------------- extra surface findings
# Outside the error field proper: old-row fields the export/history
# sanitizer keeps verbatim or only pattern-scrubs.
def test_extra_export_kept_field_must_not_carry_title():
    out = _sanitize_export_row({"engine": TITLE_AR, "error": ""})
    assert "Schoology" not in str(out["engine"])


def test_extra_export_dict_keys_must_not_carry_title():
    out = _sanitize_export_row(
        {"stage_seconds": {TITLE_AR: 1.0}, "error": ""})
    assert "Schoology" not in json.dumps(out, ensure_ascii=False)


def test_extra_export_unknown_field_must_not_carry_title():
    out = _sanitize_export_row({"note": TITLE_AR, "error": ""})
    assert "note" not in out  # superseded by adversary3: key drops


def test_extra_export_status_must_not_be_csv_formula():
    out = _sanitize_export_row(
        {"status": "=cmd|' /C calc'!A0", "error": ""})
    assert not str(out["status"]).startswith("=")
