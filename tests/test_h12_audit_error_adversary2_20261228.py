"""H12 adversary 2 (2026-12-28): break the closure, new angles only.

Adversary 1 covered free text in ``error`` itself (fake types, fake
Errno/E-codes, encodings in the message). This round assumes ``error``
is closed and attacks everything around it: other dict keys
(``egress_categories``), verbatim-kept export fields, fake numeric /
boolean values, allowed types/codes under other encodings, fake
``egress_unknown``, Errno/E boundaries, CSV formulas in other fields
and in the header, and old history rows poisoned in exactly one
surface at a time. Criterion: no audit surface (new line, sanitized
history on disk, CSV export) carries free text, a phone-sized number,
or a spreadsheet formula, and compliance fields keep only their
legitimate values. All personal-looking values are synthetic.
"""
import csv
import json
import math
import re

import pytest

from utils.audit import (AuditRecord, _mask_audit_error,
                         _sanitize_export_row, _sanitize_history,
                         export_csv)

TITLE = "اجتماع Schoology الأسبوعي مع الفريق"
PHONE = "966551234567"
PHONE_INT = 966551234567
FORMULA = "=cmd|' /C calc'!A0"
SHA64 = "a" * 64


def dumped(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def assert_clean(value):
    text = dumped(value)
    assert "Schoology" not in text
    assert "اجتماع" not in text
    assert PHONE not in text
    assert "calc" not in text


# ------------------------------------------------------- legit survives
def test_legitimate_compliance_values_survive_export():
    row = {
        "source_type": "video", "egress_status": "sent",
        "status": "failed", "text_left_device": True,
        "attempted_no_egress": False, "images_left_device": 0,
        "egress_requests": 3, "egress_content_sha256": SHA64,
        "egress_categories": {"names": 2, "emails": 1, "otp": 1},
        "stage_seconds": {"transcription": 12.5, "document": 3.0},
        "source_bytes": 52_000_000, "duration_seconds": 2940.0,
        "elapsed_seconds": 601.2,
    }
    out = _sanitize_export_row(dict(row))
    for key, value in row.items():
        assert out[key] == value, key


def test_errno_and_e_code_boundaries_hold():
    assert "[Errno 200]" in _mask_audit_error("OSError: [Errno 200] x")
    assert "201" not in _mask_audit_error("OSError: [Errno 201] x")
    assert "999" not in _mask_audit_error("OSError: [Errno 999] x")
    out = _mask_audit_error(
        "RuntimeError: [E3001] [E4001] [E5402] [E5403] [E8003]")
    assert len(re.findall(r"\[E\d+\]", out)) <= 2
    # Unicode digits in an E-code do not match the literal allowlist.
    assert "٣٠٠١" not in _mask_audit_error("RuntimeError: [E٣٠٠١] x")


@pytest.mark.parametrize("error", [
    "Runtime\u200dError: " + TITLE,          # ZWJ inside allowed type
    "RuntimeError\u0301: " + TITLE,          # combining acute
    "RuntimeError\uff1a " + TITLE,           # fullwidth colon
    "RuntimeError\u202e: " + TITLE,          # bidi override
    "\ufeffRuntimeError: " + TITLE,          # BOM before allowed type
])
def test_allowed_type_under_other_encodings_carries_no_title(error):
    assert_clean(_mask_audit_error(error))


# ------------------------------------------- egress_unknown: fake / lost
@pytest.mark.parametrize("error", [
    "xegress_unknownx: " + TITLE,
    "egress_unknown2: " + TITLE,
    "not_egress_unknown: " + TITLE,
    TITLE + " egress_unknownish",
])
def test_fake_egress_unknown_must_not_fabricate_the_label(error):
    out = _mask_audit_error(error)
    assert "egress_unknown" not in out
    assert_clean(out)


def test_real_egress_unknown_survives_next_to_original_error():
    # record_job appends the note after the original error; masking
    # must not drop the compliance fact that egress is unknown.
    out = _mask_audit_error(
        "RuntimeError: boom | egress_unknown: TimeoutError")
    assert "RuntimeError" in out
    assert "egress_unknown" in out


@pytest.mark.parametrize("error", [
    "OSError: [Errno ٢٠٠] x",      # Arabic-Indic digits
    "OSError: [Errno ２００] x",    # fullwidth digits
    "OSError: [Errno 2٢] x",       # mixed scripts, one digit each
    "OSError: [Errno २००] x",      # Devanagari digits
])
def test_errno_must_be_canonical_ascii_not_a_digit_script_channel(error):
    out = _mask_audit_error(error)
    for token in re.findall(r"\[Errno [^\]]*\]", out):
        assert re.fullmatch(r"\[Errno [0-9]{1,3}\]", token), token


# ------------------------------------------------- other dict keys/values
@pytest.mark.parametrize("row", [
    {"egress_categories": {TITLE: 3}},
    {"egress_categories": {"names": TITLE}},
    {"egress_categories": {"names": {TITLE: 1}}},
    {"egress_categories": {"names": [TITLE]}},
    {"egress_categories": {FORMULA: 1}},
    {"egress_categories": TITLE},
    {"egress_categories": [TITLE]},
    {"stage_seconds": {"transcription": TITLE}},
    {"stage_seconds": {"transcription": {TITLE: 1}}},
    {"stage_seconds": {"transcription": [TITLE]}},
    {"stage_seconds": TITLE},
    {"stage_seconds": [TITLE]},
])
def test_export_dict_keys_and_values_carry_no_free_text(row):
    assert_clean(_sanitize_export_row(dict(row)))


@pytest.mark.parametrize("kwargs", [
    {"egress_categories": {TITLE: 1}},
    {"egress_categories": {"names": TITLE}},
    {"egress_categories": {PHONE_INT: 1}},
    {"stage_seconds": {TITLE: 1.0}},
    {"stage_seconds": {"transcription": TITLE}},
    {"stage_seconds": {PHONE_INT: 1.0}},
])
def test_new_line_dict_keys_and_values_carry_no_free_text(kwargs):
    assert_clean(AuditRecord(**kwargs).as_line())


# ------------------------------------- verbatim-kept and scalar fields
SCALAR_FIELDS = [
    "at", "app_version", "build", "os", "source_type", "egress_status",
    "egress_content_sha256", "line_hash", "prev_hash", "source_bytes",
    "duration_seconds", "elapsed_seconds", "text_left_device",
    "attempted_no_egress", "images_left_device", "egress_requests",
    "status",
]


@pytest.mark.parametrize("field", SCALAR_FIELDS)
@pytest.mark.parametrize("value", [TITLE, [TITLE], {TITLE: 1}])
def test_export_scalar_field_carries_no_free_text(field, value):
    assert_clean(_sanitize_export_row({field: value}))


@pytest.mark.parametrize("field", [
    "source_type", "egress_status", "status", "egress_content_sha256",
    "text_left_device", "attempted_no_egress", "images_left_device",
    "egress_requests", "source_bytes",
])
def test_new_line_scalar_field_carries_no_free_text(field):
    assert_clean(AuditRecord(**{field: TITLE}).as_line())


@pytest.mark.parametrize("field", [
    "user", "host", "source_name", "job_dir",
])
@pytest.mark.parametrize("value", [
    "sha256:" + TITLE, "sha256:" + "z" * 64, "sha256:" + PHONE,
])
def test_sha256_prefix_does_not_bypass_hashing(field, value):
    assert_clean(_sanitize_export_row({field: value}))


def test_fake_content_sha256_is_not_kept_verbatim():
    for value in (TITLE, PHONE, "abc123", SHA64.upper() + TITLE):
        assert_clean(_sanitize_export_row(
            {"egress_content_sha256": value}))


# ------------------------------------------------ fake numeric / boolean
@pytest.mark.parametrize("row", [
    {"note": PHONE_INT},
    {"note": float(PHONE_INT)},
    {"images_left_device": PHONE_INT},
    {"egress_requests": PHONE_INT},
    {"duration_seconds": float(PHONE_INT)},
    {"elapsed_seconds": float(PHONE_INT)},
    {"stage_seconds": {"transcription": float(PHONE_INT)}},
    {"egress_categories": {"names": PHONE_INT}},
    {"text_left_device": PHONE_INT},
    {"attempted_no_egress": PHONE_INT},
    # Negative counts falsify compliance just as surely.
    {"images_left_device": -5},
    {"egress_requests": -1},
    {"egress_categories": {"names": -3}},
    {"stage_seconds": {"transcription": -PHONE_INT}},
    {"duration_seconds": -float(PHONE_INT)},
])
def test_export_fake_numbers_do_not_survive(row):
    out = _sanitize_export_row(dict(row))
    assert PHONE not in dumped(out)
    for value in out.values():
        values = value.values() if isinstance(value, dict) else [value]
        for item in values:
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                assert item >= 0


def test_export_source_bytes_phone_sized_does_not_survive():
    # ~900 GiB "source file": a phone number wearing a byte count.
    out = _sanitize_export_row({"source_bytes": PHONE_INT})
    assert PHONE not in dumped(out)


@pytest.mark.parametrize("row", [
    {"egress_categories": {"names": True}},
    {"stage_seconds": {"transcription": True}},
    {"images_left_device": True},
    {"egress_requests": False},
    {"source_bytes": True},
])
def test_export_bool_is_not_a_count(row):
    out = _sanitize_export_row(dict(row))
    for value in out.values():
        values = value.values() if isinstance(value, dict) else [value]
        for item in values:
            assert not isinstance(item, bool)


@pytest.mark.parametrize("field,value", [
    ("text_left_device", "false"), ("text_left_device", "true"),
    ("attempted_no_egress", "false"), ("text_left_device", 1),
    ("attempted_no_egress", 0),
])
def test_export_bool_fields_keep_only_real_bools(field, value):
    out = _sanitize_export_row({field: value})
    assert out[field] is None or isinstance(out[field], bool)


def test_unknown_fields_are_not_a_bool_or_number_channel():
    # 40 unknown boolean fields encode 40 bits; unknown numeric
    # fields encode a phone. Neither may ride along.
    row = {f"flag_{i}": bool(i % 2) for i in range(40)}
    row["note"] = PHONE_INT
    out = _sanitize_export_row(row)
    assert PHONE not in dumped(out)
    assert not any(isinstance(v, bool) for v in out.values())


@pytest.mark.parametrize("kwargs", [
    {"duration_seconds": TITLE},
    {"elapsed_seconds": TITLE},
    {"duration_seconds": float("inf")},
    {"duration_seconds": float("nan")},
    {"elapsed_seconds": float("nan")},
    {"source_bytes": float("nan")},
    {"stage_seconds": {"transcription": float("inf")}},
    {"egress_categories": {"names": float("nan")}},
])
def test_new_line_bad_numbers_neither_crash_nor_emit_non_json(kwargs):
    line = AuditRecord(**kwargs).as_line()  # must not raise
    text = json.dumps(line, ensure_ascii=False, allow_nan=False)
    assert_clean(text)
    assert "NaN" not in text and "Infinity" not in text


@pytest.mark.parametrize("row", [
    {"duration_seconds": float("nan")},
    {"note": float("inf")},
    {"stage_seconds": {"transcription": float("inf")}},
])
def test_export_bad_numbers_emit_no_non_json(row):
    out = _sanitize_export_row(dict(row))
    text = json.dumps(out, ensure_ascii=False, allow_nan=False)
    assert "NaN" not in text and "Infinity" not in text
    assert all(math.isfinite(v) for v in out.values()
               if isinstance(v, float))


# ------------------------------------------------------ CSV formulas
FORMULAS = [FORMULA, "=2+5", "+2+5", "-2+5", "@2+5", "|2+5", "%2+5",
            "\t=2+5", "\r=2+5", "  =2+5", "\x0b=2+5"]


@pytest.mark.parametrize("field", SCALAR_FIELDS)
@pytest.mark.parametrize("value", FORMULAS)
def test_csv_formula_in_any_scalar_field_is_neutralized(field, value):
    out = _sanitize_export_row({field: value})
    cell = str(out.get(field, ""))
    assert not cell.lstrip(" \t\r\n\x0b\x0c").startswith(
        ("=", "+", "-", "@", "|", "%")), (field, value, cell)


def test_csv_export_header_and_cells_carry_no_title_or_formula(tmp_path):
    row = {"at": "2026-10-15T10:00:00+0300", "status": "failed",
           "error": "RuntimeError: [تفاصيل محذوفة]",
           "source_type": FORMULA, "egress_status": TITLE,
           "egress_categories": {TITLE: 1},
           TITLE: 1, FORMULA: 2}
    (tmp_path / "audit.jsonl").write_text(
        json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    target = export_csv(tmp_path)
    text = target.read_text(encoding="utf-8-sig")
    assert_clean(text)
    with open(target, encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = reader.fieldnames or []
        rows = list(reader)
    for header in headers:
        assert not header.lstrip(" \t\r\n").startswith(("=", "+", "@"))
    for cells in rows:
        for cell in cells.values():
            assert not str(cell).lstrip(" \t\r\n\x0b\x0c").startswith(
                ("=", "+", "@", "|"))


# ------------------------------------------- old history, one surface
CLEAN_ROW = {
    "at": "2026-10-15T10:00:00+0300", "status": "failed",
    "error": "RuntimeError: [تفاصيل محذوفة]",
    "source_name": "sha256:0123456789ab", "job_dir": "", "outputs": [],
    "user": "sha256:0123456789ab", "host": "sha256:0123456789ab",
}


@pytest.mark.parametrize("poison", [
    {"egress_categories": {TITLE: 1}},
    {"egress_categories": {"names": TITLE}},
    {"stage_seconds": {"transcription": TITLE}},
    {"egress_status": TITLE},
    {"source_type": TITLE},
    {"at": TITLE},
    {"app_version": TITLE},
    {"build": TITLE},
    {"os": TITLE},
    {"egress_content_sha256": TITLE},
    {"line_hash": TITLE},
    {"prev_hash": FORMULA},
    {"source_bytes": TITLE},
    {"text_left_device": TITLE},
    {"status": TITLE},
    {"cloud_providers": [TITLE]},
    {"permitted_providers": [TITLE]},
    {"user": "sha256:" + TITLE},
    {TITLE: 1},
    {"note": PHONE_INT},
    {"images_left_device": PHONE_INT},
])
def test_history_single_poisoned_surface_is_rewritten_clean(
        tmp_path, poison):
    # Everything else already clean: if the dirty-check only watches
    # a few fields, the poisoned surface persists on disk untouched.
    row = {**CLEAN_ROW, **poison}
    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    _sanitize_history(path)
    assert_clean(path.read_text(encoding="utf-8"))


def test_history_duplicate_json_keys_do_not_hide_title(tmp_path):
    # json.loads keeps the last duplicate; the raw first one must
    # not stay on disk just because the parsed row looks clean.
    line = ('{"status": "failed", "error": "RuntimeError: ' + TITLE +
            '", "error": "RuntimeError: [تفاصيل محذوفة]", '
            '"source_name": "", "job_dir": "", "outputs": []}')
    path = tmp_path / "audit.jsonl"
    path.write_text(line + "\n", encoding="utf-8")
    _sanitize_history(path)
    assert_clean(path.read_text(encoding="utf-8"))


def test_history_unicode_escaped_title_in_kept_field(tmp_path):
    row = {**CLEAN_ROW, "egress_status": TITLE}
    path = tmp_path / "audit.jsonl"
    # ensure_ascii=True stores the title as \uXXXX escapes on disk.
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    _sanitize_history(path)
    text = path.read_text(encoding="utf-8")
    assert_clean(text)
    assert "Schoology" not in json.dumps(
        json.loads(text), ensure_ascii=False)
